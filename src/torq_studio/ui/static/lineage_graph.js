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
    const { escapeHtml } = global.TorqAPI;
    if (!stages || !stages.length) {
      return '<div class="wb-empty">No persisted workflow stages available.</div>';
    }
    const cols = 4;
    const w = 220;
    const h = 58;
    const gx = 26;
    const gy = 22;
    const pad = 16;
    const rows = Math.ceil(stages.length / cols);
    const svgW = pad * 2 + cols * w + (cols - 1) * gx;
    const svgH = pad * 2 + rows * h + (rows - 1) * gy;

    const coords = {};
    stages.forEach(function (st, idx) {
      const col = idx % cols;
      const row = Math.floor(idx / cols);
      coords[st.stage_id] = {
        x: pad + col * (w + gx),
        y: pad + row * (h + gy),
        st: st,
      };
    });

    const edgesSvg = [];
    stages.forEach(function (st) {
      const dst = coords[st.stage_id];
      const deps = st.depends_on || [];
      deps.forEach(function (depId) {
        const src = coords[depId];
        if (!src || !dst) return;
        const x1 = src.x + w;
        const y1 = src.y + h / 2;
        const x2 = dst.x;
        const y2 = dst.y + h / 2;
        if (Math.abs(src.y - dst.y) < 5 && dst.x > src.x) {
          edgesSvg.push(
            '<path d="M' + x1 + ' ' + y1 + ' L' + x2 + ' ' + y2 + '" stroke="#3b455a" stroke-width="1.5" fill="none" marker-end="url(#wb-arrow)"/>'
          );
        } else {
          const mx1 = src.x + w / 2;
          const my1 = src.y + h;
          const mx2 = dst.x + w / 2;
          const my2 = dst.y;
          edgesSvg.push(
            '<path d="M' + mx1 + ' ' + my1 + ' C ' + mx1 + ' ' + ((my1 + my2) / 2) + ', ' + mx2 + ' ' + ((my1 + my2) / 2) + ', ' + mx2 + ' ' + my2 + '" stroke="#333c4f" stroke-width="1.25" stroke-dasharray="3 3" fill="none" marker-end="url(#wb-arrow)"/>'
          );
        }
      });
    });

    const nodesSvg = stages
      .map(function (st) {
        const c = coords[st.stage_id];
        const pal = stateColors(st.status);
        const isSel = selectedStageId === st.stage_id;
        return (
          '<g class="cursor-pointer" data-stage-select="' + escapeHtml(st.stage_id) + '" tabindex="0" role="button" aria-label="Stage ' + escapeHtml(st.name) + ' ' + escapeHtml(st.status) + '">' +
          '<rect x="' + c.x + '" y="' + c.y + '" width="' + w + '" height="' + h + '" rx="6" fill="' + pal.fill + '" stroke="' + (isSel ? '#38bdf8' : pal.stroke) + '" stroke-width="' + (isSel ? '2.2' : '1.3') + '"/>' +
          '<text x="' + (c.x + 10) + '" y="' + (c.y + 20) + '" fill="#f1f5f9" font-size="11.5" font-weight="600" font-family="sans-serif">' +
          escapeHtml((st.sequence || 0) + '. ' + (st.name || st.stage_id)).slice(0, 29) +
          '</text>' +
          '<text x="' + (c.x + 10) + '" y="' + (c.y + 38) + '" fill="' + pal.text + '" font-size="10" font-family="monospace">' +
          escapeHtml(st.status) +
          (st.requires_approval ? ' · gate' : '') +
          '</text></g>'
        );
      })
      .join('');

    return (
      '<div class="wb-panel p-3 overflow-x-auto" role="region" aria-label="Full SDLC Stage Graph">' +
      '<svg width="' + svgW + '" height="' + svgH + '" viewBox="0 0 ' + svgW + ' ' + svgH + '" style="width:100%;min-width:620px;max-width:' + svgW + 'px;height:auto;" class="block mx-auto">' +
      '<defs><marker id="wb-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#475569"/></marker></defs>' +
      edgesSvg.join('') +
      nodesSvg +
      '</svg></div>'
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
