/* SVG Workflow Pipeline DAG & Immutable Artifact Lineage Visualizer for TORQ STUDIO */

(function (global) {
  'use strict';

  function stateColors(status) {
    const s = String(status || '').toLowerCase();
    if (['approved', 'succeeded', 'completed', 'valid', 'passed'].includes(s)) {
      return { fill: '#102419', stroke: '#22c55e', text: '#86efac' };
    }
    if (['running', 'ready', 'executing'].includes(s)) {
      return { fill: '#0c2130', stroke: '#38bdf8', text: '#7dd3fc' };
    }
    if (['waiting_for_approval', 'pending', 'paused', 'recovery_required', 'changes_requested'].includes(s)) {
      return { fill: '#251c0c', stroke: '#f59e0b', text: '#fcd34d' };
    }
    if (['rejected', 'failed', 'blocked', 'cancelled', 'invalid'].includes(s)) {
      return { fill: '#291114', stroke: '#ef4444', text: '#fca5a5' };
    }
    if (['skipped'].includes(s)) {
      return { fill: '#17192d', stroke: '#818cf8', text: '#c7d2fe' };
    }
    return { fill: '#13161f', stroke: '#3b4254', text: '#94a3b8' };
  }

  function renderStagePipelineSvg(stages, selectedStageId) {
    const { escapeHtml, statusBadgeHtml } = global.TorqAPI;
    if (!stages || !stages.length) {
      return '<div class="wb-empty">No persisted workflow stages available.</div>';
    }

    const legendItems = [
      { cls: 'succeeded', label: 'Completed' },
      { cls: 'running', label: 'Running / Ready' },
      { cls: 'waiting_for_approval', label: 'Awaiting Approval' },
      { cls: 'failed', label: 'Failed' },
      { cls: 'blocked', label: 'Blocked' },
      { cls: 'cancelled', label: 'Cancelled' },
    ]
      .map(function (item) {
        return (
          '<span class="wb-legend-item">' +
          '<span class="wb-legend-dot wb-status-' + item.cls + '" aria-hidden="true"></span>' +
          '<span>' + escapeHtml(item.label) + '</span>' +
          '</span>'
        );
      })
      .join('');

    const nodesHtml = stages
      .map(function (st, idx) {
        const statusLower = String(st.status || 'pending').toLowerCase();
        const isSel = selectedStageId === st.stage_id;
        const seqNum = String(st.sequence || idx + 1).padStart(2, '0');
        const fullName = st.name || st.stage_id;
        const owner = st.assigned_agent_id || 'Governance Gate';
        const isGate = Boolean(st.requires_approval_gate || st.requires_approval);
        const autoRetry = Number(st.retry_count || 0);
        const manualRetry = Number(st.manual_retry_count || 0);
        const retryMeta = [];
        if (autoRetry > 0) retryMeta.push('Auto ' + autoRetry);
        if (manualRetry > 0) retryMeta.push('Manual ' + manualRetry);

        const nextStage = idx < stages.length - 1 ? stages[idx + 1] : null;
        const isRowEnd4 = (idx + 1) % 4 === 0 && nextStage;

        return (
          '<div class="wb-pipeline-step' + (isRowEnd4 ? ' wb-row-end-4' : '') + '">' +
          '<button type="button" ' +
          'data-stage-select="' + escapeHtml(st.stage_id) + '" ' +
          'aria-pressed="' + (isSel ? 'true' : 'false') + '" ' +
          'aria-label="Stage ' + seqNum + ': ' + escapeHtml(fullName) + ', status ' + escapeHtml(statusLower) + '" ' +
          'class="wb-stage-node wb-node-' + escapeHtml(statusLower) + (isSel ? ' selected' : '') + '">' +
          '<div class="wb-stage-node-head">' +
          '<span class="wb-stage-seq">#' + escapeHtml(seqNum) + '</span>' +
          '<div class="wb-stage-badges">' +
          (isGate
            ? '<span class="wb-gate-chip"><i class="fa-solid fa-shield-halved" aria-hidden="true"></i>Gate</span>'
            : '') +
          statusBadgeHtml(statusLower) +
          '</div>' +
          '</div>' +
          '<div class="wb-stage-title">' + escapeHtml(fullName) + '</div>' +
          '<div class="wb-stage-foot">' +
          '<span class="wb-stage-owner"><i class="fa-solid fa-' + (st.assigned_agent_id ? 'microchip' : 'gavel') + '" aria-hidden="true"></i>' + escapeHtml(owner) + '</span>' +
          (retryMeta.length ? '<span class="wb-stage-retries">' + escapeHtml(retryMeta.join(' · ')) + '</span>' : '') +
          '</div>' +
          '</button>' +
          (nextStage
            ? '<div class="wb-stage-connector' + (isRowEnd4 ? ' wb-conn-wrap' : '') + '" aria-hidden="true">' +
              '<i class="fa-solid fa-arrow-right wb-conn-horiz"></i>' +
              '<i class="fa-solid fa-arrow-down wb-conn-vert"></i>' +
              '</div>'
            : '') +
          '</div>'
        );
      })
      .join('');

    return (
      '<section class="wb-panel wb-pipeline-shell" role="region" aria-label="Full 12-Stage SDLC Process Graph">' +
      '<div class="wb-pipeline-head">' +
      '<div>' +
      '<h2 class="wb-pipeline-heading">12-Stage SDLC Engineering Process</h2>' +
      '<p class="wb-pipeline-sub">Select any stage node to inspect execution provenance, artifacts, and recovery eligibility.</p>' +
      '</div>' +
      '<div class="wb-pipeline-legend" aria-label="Stage status legend">' + legendItems + '</div>' +
      '</div>' +
      '<div class="wb-pipeline-center">' +
      '<div class="wb-pipeline-grid" role="list">' +
      nodesHtml +
      '</div>' +
      '</div>' +
      '</section>'
    );
  }

  function renderArtifactLineageSvg(lineage) {
    const { escapeHtml } = global.TorqAPI;
    const nodes = (lineage && lineage.artifacts) || [];
    if (!nodes.length) {
      return '<div class="wb-empty">No persisted artifact lineage edges recorded yet for this workflow.</div>';
    }

    // Track latest version per artifact_id cleanly
    const maxVer = {};
    nodes.forEach(function (n) {
      const cur = maxVer[n.artifact_id] || 0;
      if (n.version > cur) maxVer[n.artifact_id] = n.version;
    });

    // Group horizontally by stage progression order
    const cols = [];
    const byStage = {};
    nodes.forEach(function (n) {
      if (!byStage[n.stage_id]) {
        byStage[n.stage_id] = [];
        cols.push(n.stage_id);
      }
      byStage[n.stage_id].push(n);
    });

    const nodeW = 200;
    const nodeH = 56;
    const colGap = 48;
    const rowGap = 14;
    const pad = 16;
    let maxRows = 1;
    cols.forEach(function (s) {
      if (byStage[s].length > maxRows) maxRows = byStage[s].length;
    });

    const svgW = Math.max(560, pad * 2 + cols.length * nodeW + Math.max(0, cols.length - 1) * colGap);
    const svgH = Math.max(160, pad * 2 + 24 + maxRows * (nodeH + rowGap));

    const pos = {};
    const stageHeaders = [];
    cols.forEach(function (stId, cIdx) {
      const x = pad + cIdx * (nodeW + colGap);
      stageHeaders.push(
        '<text x="' + x + '" y="' + (pad + 10) + '" fill="#7d8799" font-size="10" font-family="monospace">' +
        escapeHtml(stId).slice(0, 26) +
        '</text>'
      );
      byStage[stId].forEach(function (n, rIdx) {
        const key = n.artifact_id + '@v' + n.version;
        pos[key] = {
          x: x,
          y: pad + 24 + rIdx * (nodeH + rowGap),
          node: n,
        };
      });
    });

    const edgeLines = [];
    nodes.forEach(function (n) {
      const dst = pos[n.artifact_id + '@v' + n.version];
      (n.input_artifact_refs || []).forEach(function (ref) {
        const src = pos[ref.artifact_id + '@v' + ref.version];
        if (!src || !dst) return;
        const x1 = src.x + nodeW;
        const y1 = src.y + nodeH / 2;
        const x2 = dst.x;
        const y2 = dst.y + nodeH / 2;
        const cx = (x1 + x2) / 2;
        edgeLines.push(
          '<path d="M' + x1 + ' ' + y1 + ' C ' + cx + ' ' + y1 + ', ' + cx + ' ' + y2 + ', ' + x2 + ' ' + y2 + '" stroke="#475569" stroke-width="1.3" fill="none" marker-end="url(#wb-lin-arrow)"/>'
        );
      });
    });

    const rects = nodes
      .map(function (n) {
        const p = pos[n.artifact_id + '@v' + n.version];
        const isSuperseded = n.version < (maxVer[n.artifact_id] || n.version);
        const effStatus = n.validation_status !== 'valid' ? 'invalid' : n.approval_status;
        const pal = stateColors(effStatus);
        const tag = isSuperseded ? 'superseded' : n.approval_status;
        return (
          '<g class="cursor-pointer" data-lineage-artifact="' + escapeHtml(n.artifact_id) + '" data-lineage-version="' + escapeHtml(n.version) + '" tabindex="0">' +
          '<rect x="' + p.x + '" y="' + p.y + '" width="' + nodeW + '" height="' + nodeH + '" rx="6" fill="' + pal.fill + '" stroke="' + pal.stroke + '" stroke-width="' + (isSuperseded ? '1' : '1.6') + '" ' + (isSuperseded ? 'stroke-dasharray="4 2"' : '') + '/>' +
          '<text x="' + (p.x + 8) + '" y="' + (p.y + 19) + '" fill="#f1f5f9" font-size="11" font-weight="600" font-family="monospace">' +
          escapeHtml(n.artifact_type).slice(0, 26) +
          '</text>' +
          '<text x="' + (p.x + 8) + '" y="' + (p.y + 35) + '" fill="' + pal.text + '" font-size="10" font-family="monospace">' +
          'v' + escapeHtml(n.version) + ' · ' + escapeHtml(tag) +
          '</text>' +
          '<text x="' + (p.x + 8) + '" y="' + (p.y + 49) + '" fill="#64748b" font-size="9" font-family="monospace">' +
          escapeHtml((n.content_hash || '').slice(0, 16)) +
          '</text></g>'
        );
      })
      .join('');

    return (
      '<div class="wb-panel p-3 overflow-x-auto" role="region" aria-label="Artifact Lineage Graph">' +
      '<div class="flex flex-wrap items-center justify-between gap-2 mb-2 text-[11px] text-slate-400">' +
      '<span>Immutable provenance DAG from <span class="font-mono text-slate-200">ArtifactLineageService</span> (' + nodes.length + ' artifact nodes)</span>' +
      '<span class="font-mono ' + (lineage.lineage_valid ? 'text-emerald-400' : 'text-red-400') + '">' +
      (lineage.lineage_valid ? 'Lineage Integrity: VALID' : 'Lineage Issues: ' + (lineage.lineage_issues || []).length) +
      '</span></div>' +
      '<svg width="' + svgW + '" height="' + svgH + '" viewBox="0 0 ' + svgW + ' ' + svgH + '" style="width:100%;max-width:' + svgW + 'px;height:auto;" class="block">' +
      '<defs><marker id="wb-lin-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#64748b"/></marker></defs>' +
      stageHeaders.join('') +
      edgeLines.join('') +
      rects +
      '</svg></div>'
    );
  }

  global.TorqGraphs = {
    renderStagePipelineSvg: renderStagePipelineSvg,
    renderArtifactLineageSvg: renderArtifactLineageSvg,
  };
})(window);
