/* Factory Views: Workflows DAG, Agents Registry, Approvals, Artifacts, Execution Monitor, Timeline, Settings */

(function (global) {
  'use strict';

  function renderWorkflowsView(st, actions) {
    const { escapeHtml, statusBadgeHtml, formatRelativeTime } = global.TorqAPI;
    const list = st.workflows || [];
    const detail = st.workflowDetail;

    const selectorHtml = list.length
      ? '<select id="wb-wf-select" aria-label="Select Workflow" class="wb-select font-mono text-xs">' +
        list.map(function (w) {
          return '<option value="' + escapeHtml(w.workflow_id) + '"' + (detail && detail.workflow_id === w.workflow_id ? ' selected' : '') + '>' + escapeHtml(w.workflow_id + ' · ' + w.project_name + ' (' + w.status + ')') + '</option>';
        }).join('') +
        '</select>'
      : '<span class="text-xs text-slate-500">No workflows persisted</span>';

    if (!detail) {
      setTimeout(function () {
        const sel = document.getElementById('wb-wf-select');
        if (sel) sel.onchange = function () { actions.openWorkflow(sel.value); };
        const nbtn = document.getElementById('wb-wf-new-btn');
        if (nbtn) nbtn.onclick = actions.openNewProjectModal;
      }, 0);
      return (
        '<div class="wb-scroll">' +
        '<div class="flex items-center justify-between mb-4"><h1 class="text-base font-semibold text-white">SDLC Workflows</h1><div class="flex gap-2">' + selectorHtml + '<button type="button" id="wb-wf-new-btn" class="wb-btn wb-btn-primary">New SDLC Workflow</button></div></div>' +
        '<div class="wb-empty">Select or create a workflow to inspect Full SDLC stage states and transitions.</div>' +
        '</div>'
      );
    }

    const perm = detail.permitted_actions || {};
    const stages = detail.stages || [];
    const failedStage = stages.find(function (s) { return s.status === 'failed'; }) || null;
    const selStage = stages.find(function (s) { return s.stage_id === st.selectedStageId; }) || stages.find(function (s) { return s.stage_id === detail.current_stage_id; }) || stages[0];
    const delivery = detail.final_delivery_report;

    const stageCards = stages
      .map(function (s) {
        const isSel = selStage && selStage.stage_id === s.stage_id;
        return (
          '<button type="button" data-stage-select="' + escapeHtml(s.stage_id) + '" class="wb-stage-node ' + (isSel ? 'selected' : '') + '">' +
          '<div class="flex items-center justify-between gap-1 w-full">' +
          '<span class="text-[11px] font-mono text-slate-400">#' + escapeHtml(s.sequence) + '</span>' +
          statusBadgeHtml(s.status) +
          '</div>' +
          '<div class="text-xs font-medium text-white truncate w-full">' + escapeHtml(s.name) + '</div>' +
          '<div class="text-[10.5px] font-mono text-slate-400 truncate w-full">' + escapeHtml(s.assigned_agent_id || 'Governance / Gate') + '</div>' +
          '</button>'
        );
      })
      .join('');

    let stageInspector = '';
    if (selStage) {
      const stageEvs = (st.events || []).filter(function (e) { return e.stage_id === selStage.stage_id && e.workflow_id === detail.workflow_id; });
      stageInspector =
        '<section class="wb-panel p-4 space-y-3 mt-4">' +
        '<div class="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 pb-2">' +
        '<div><h2 class="text-sm font-semibold text-white">' + escapeHtml(selStage.name) + '</h2><p class="text-xs text-slate-400">' + escapeHtml(selStage.description || selStage.stage_id) + '</p></div>' +
        '<div class="flex items-center gap-2">' + statusBadgeHtml(selStage.status) + (selStage.assigned_agent_id ? '<span class="wb-badge wb-badge-info">' + escapeHtml(selStage.assigned_agent_id) + '</span>' : '') + (selStage.status === 'failed' ? '<button type="button" id="wb-stage-retry" class="wb-btn wb-btn-primary py-1 px-2 text-[11px]"><i class="fa-solid fa-rotate-right text-[10px]"></i>Retry Failed Stage</button>' : '') + '</div>' +
        '</div>' +
        '<div class="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">' +
        '<div><div class="text-[10px] uppercase text-slate-400 mb-1">Work Items (' + (selStage.work_items || []).length + ')</div>' +
        ((selStage.work_items || []).map(function (wi) { return '<div class="py-1 border-b border-white/5 flex justify-between gap-1"><span class="font-mono truncate">' + escapeHtml(wi.title) + '</span>' + statusBadgeHtml(wi.status) + '</div>'; }).join('') || '<span class="text-slate-500">Single-stage unit</span>') +
        '</div>' +
        '<div><div class="text-[10px] uppercase text-slate-400 mb-1">Output Artifacts (' + (selStage.artifacts || []).length + ')</div>' +
        ((selStage.artifacts || []).map(function (a) { return '<div class="py-1 border-b border-white/5 flex justify-between"><button type="button" data-open-artifact="' + escapeHtml(a.artifact_id) + '" data-open-version="' + a.version + '" class="font-mono text-sky-300 hover:underline">' + escapeHtml(a.artifact_type + ' v' + a.version) + '</button>' + statusBadgeHtml(a.approval_status) + '</div>'; }).join('') || '<span class="text-slate-500">None emitted</span>') +
        '</div>' +
        '<div><div class="text-[10px] uppercase text-slate-400 mb-1">Stage Transitions (' + stageEvs.length + ')</div>' +
        (stageEvs.slice(0, 6).map(function (e) { return '<div class="py-1 border-b border-white/5 font-mono text-[10.5px]"><span class="text-sky-300">' + escapeHtml(e.event_type) + '</span> &middot; ' + escapeHtml(formatRelativeTime(e.timestamp)) + '</div>'; }).join('') || '<span class="text-slate-500">No stage transitions yet</span>') +
        '</div></div></section>';
    }

    const qRep = delivery && delivery.quality_delivery_report ? delivery.quality_delivery_report : null;
    const deliveryPanel = delivery
      ? '<section class="wb-panel p-4 mt-4 space-y-2 border-emerald-500/30">' +
        '<div class="flex items-center justify-between"><h2 class="text-sm font-semibold text-white">Final Delivery Report</h2>' + statusBadgeHtml(delivery.final_status) + '</div>' +
        '<div class="grid grid-cols-2 md:grid-cols-4 gap-2 text-xs font-mono">' +
        '<div>Tasks Completed: ' + (delivery.completed_task_ids || []).length + '</div>' +
        '<div>Review Verdict: ' + escapeHtml((qRep && qRep.code_review_outcome) || '—') + '</div>' +
        '<div>QA Verdict: ' + escapeHtml((qRep && qRep.qa_outcome) || '—') + '</div>' +
        '<div>Lineage Nodes: ' + (delivery.artifact_lineage || []).length + '</div>' +
        '</div></section>'
      : '';

    setTimeout(function () {
      const sel = document.getElementById('wb-wf-select');
      if (sel) sel.onchange = function () { actions.openWorkflow(sel.value); };
      document.querySelectorAll('[data-stage-select]').forEach(function (el) {
        el.onclick = function () { actions.selectStage(el.getAttribute('data-stage-select')); };
      });
      document.querySelectorAll('[data-open-artifact]').forEach(function (el) {
        el.onclick = function () {
          actions.openArtifact(el.getAttribute('data-open-artifact'), el.getAttribute('data-open-version'));
        };
      });
      const bStart = document.getElementById('wb-wf-start');
      const bPause = document.getElementById('wb-wf-pause');
      const bResume = document.getElementById('wb-wf-resume');
      const bRetry = document.getElementById('wb-wf-retry');
      const bStageRetry = document.getElementById('wb-stage-retry');
      const bCancel = document.getElementById('wb-wf-cancel');
      if (bStart) bStart.onclick = function () { actions.workflowAction(detail.workflow_id, 'start'); };
      if (bPause) bPause.onclick = function () { actions.workflowAction(detail.workflow_id, 'pause'); };
      if (bResume) bResume.onclick = function () { actions.workflowAction(detail.workflow_id, 'resume'); };
      if (bRetry && failedStage) bRetry.onclick = function () { actions.retryStage(detail.workflow_id, failedStage.stage_id); };
      if (bStageRetry && selStage) bStageRetry.onclick = function () { actions.retryStage(detail.workflow_id, selStage.stage_id); };
      if (bCancel) bCancel.onclick = function () { actions.workflowAction(detail.workflow_id, 'cancel'); };
    }, 0);

    return (
      '<div class="wb-scroll">' +
      '<div class="flex flex-wrap items-center justify-between gap-2 mb-3">' +
      '<div class="flex flex-wrap items-center gap-2">' + selectorHtml + statusBadgeHtml(detail.status) + '<span class="text-xs font-mono text-slate-400">Def: ' + escapeHtml(detail.workflow_definition_id) + '</span></div>' +
      '<div class="flex flex-wrap items-center gap-1.5">' +
      '<button type="button" id="wb-wf-start" class="wb-btn wb-btn-primary"' + (perm.start ? '' : ' disabled') + '><i class="fa-solid fa-play text-[10px]"></i>Start</button>' +
      '<button type="button" id="wb-wf-pause" class="wb-btn"' + (perm.pause ? '' : ' disabled') + '><i class="fa-solid fa-pause text-[10px]"></i>Pause</button>' +
      '<button type="button" id="wb-wf-resume" class="wb-btn wb-btn-success"' + (perm.resume ? '' : ' disabled') + '><i class="fa-solid fa-forward-step text-[10px]"></i>Resume</button>' +
      '<button type="button" id="wb-wf-retry" class="wb-btn wb-btn-primary"' + (perm.retry_failed_stage && failedStage ? '' : ' disabled') + '><i class="fa-solid fa-rotate-right text-[10px]"></i>Retry Failed Stage</button>' +
      '<button type="button" id="wb-wf-cancel" class="wb-btn wb-btn-danger"' + (perm.cancel ? '' : ' disabled') + '><i class="fa-solid fa-stop text-[10px]"></i>Cancel</button>' +
      '</div></div>' +
      (detail.failure_reason ? '<div class="wb-panel p-2.5 mb-3 border-red-500/40 bg-red-950/20 text-xs text-red-200 font-mono">Failure: ' + escapeHtml(detail.failure_reason) + '</div>' : '') +
      global.TorqGraphs.renderStagePipelineSvg(stages, selStage ? selStage.stage_id : null) +
      '<div class="wb-stage-grid mt-3">' + stageCards + '</div>' +
      stageInspector +
      deliveryPanel +
      '</div>'
    );
  }

  function renderAgentsView(agents, selectedDetail, actions) {
    const { escapeHtml, statusBadgeHtml, formatDurationMs } = global.TorqAPI;
    const rows = (agents || [])
      .map(function (a) {
        return (
          '<tr>' +
          '<td><div class="font-medium text-white">' + escapeHtml(a.name) + '</div><div class="font-mono text-[10.5px] text-slate-500">' + escapeHtml(a.agent_id) + ' &middot; v' + escapeHtml(a.version) + '</div></td>' +
          '<td class="text-xs text-slate-300">' + escapeHtml(a.role) + '</td>' +
          '<td>' + statusBadgeHtml(a.current_state) + '</td>' +
          '<td>' + (a.enabled ? '<span class="wb-badge wb-badge-success">Enabled</span>' : '<span class="wb-badge wb-badge-danger">Disabled</span>') + '</td>' +
          '<td class="font-mono text-xs">' + escapeHtml(a.total_recent_executions || 0) + '</td>' +
          '<td class="text-right space-x-1 whitespace-nowrap">' +
          '<button type="button" data-agent-inspect="' + escapeHtml(a.agent_id) + '" class="wb-btn py-1 px-2 text-[11px]">Inspect</button>' +
          '<button type="button" data-agent-toggle="' + escapeHtml(a.agent_id) + '" data-next-enabled="' + (!a.enabled) + '" class="wb-btn py-1 px-2 text-[11px]">' + (a.enabled ? 'Disable' : 'Enable') + '</button>' +
          '</td></tr>'
        );
      })
      .join('');

    function formatPermissionSummary(agentObj) {
      if (agentObj.permission_summary) return String(agentObj.permission_summary);
      const prof = agentObj.permission_profile;
      if (prof && typeof prof === 'object') {
        const mode = prof.read_only ? 'Read-only' : 'Scoped read/write';
        const cats = Array.isArray(prof.allowed_categories) && prof.allowed_categories.length
          ? ' · ' + prof.allowed_categories.join(', ')
          : '';
        return (prof.profile_name ? prof.profile_name + ' · ' : '') + mode + cats;
      }
      return String(prof || agentObj.tool_policy_profile || 'scoped');
    }

    function formatExecutionProviderModel(ex) {
      const reqStr = (ex.requested_provider || '—') + '/' + (ex.requested_model || '—');
      const actStr = (ex.actual_provider || '—') + '/' + (ex.actual_model || '—');
      if (ex.actual_provider || ex.actual_model) {
        if ((ex.requested_provider || ex.requested_model) && reqStr !== actStr) {
          return reqStr + ' → ' + actStr;
        }
        return actStr;
      }
      return reqStr;
    }

    let detailHtml = '';
    if (selectedDetail) {
      const execs = selectedDetail.executions || [];
      const profObj = selectedDetail.permission_profile && typeof selectedDetail.permission_profile === 'object'
        ? selectedDetail.permission_profile
        : null;
      const capBadges = profObj
        ? '<span class="wb-badge ' + (profObj.read_only ? 'wb-badge-info' : 'wb-badge-warn') + '">' + (profObj.read_only ? 'read-only' : 'scoped write') + '</span>' +
          (profObj.allowed_categories || []).map(function (c) { return '<span class="wb-badge">' + escapeHtml(c) + '</span>'; }).join('')
        : '';
      const routingStr = (selectedDetail.effective_provider || 'groq') + ' / ' + (selectedDetail.effective_model || 'openai/gpt-oss-120b');
      detailHtml =
        '<section class="wb-panel p-4 mt-4 space-y-3">' +
        '<div class="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 pb-2">' +
        '<div><h2 class="text-sm font-semibold text-white">' + escapeHtml(selectedDetail.name) + '</h2>' +
        '<div class="text-[11px] font-mono text-slate-400">' + escapeHtml(selectedDetail.agent_id) + ' &middot; Permission Profile: ' + escapeHtml(formatPermissionSummary(selectedDetail)) + '</div>' +
        '<div class="flex flex-wrap items-center gap-1.5 mt-1">' + capBadges + '<span class="wb-badge wb-badge-success">Default Routing: ' + escapeHtml(routingStr) + '</span></div></div>' +
        statusBadgeHtml(selectedDetail.current_state) +
        '</div>' +
        '<div class="text-xs text-slate-400 font-mono">Input Contract: ' + escapeHtml(selectedDetail.input_schema_name || 'structured') + ' &rarr; Output Contract: ' + escapeHtml(selectedDetail.output_schema_name || 'structured') + ' &middot; Prompts &amp; credentials intentionally redacted.</div>' +
        '<div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Execution ID</th><th>Workflow</th><th>Status</th><th>Provider / Model</th><th>Tokens</th><th>Diagnostics</th><th>Duration</th></tr></thead><tbody>' +
        (execs.slice(0, 12).map(function (ex) {
          const tokStr = ex.total_tokens !== null && ex.total_tokens !== undefined ? String(ex.total_tokens) : '—';
          const diagParts = [];
          if (ex.timeout_stage) diagParts.push('timeout:' + ex.timeout_stage);
          if (ex.error_category) diagParts.push(ex.error_category);
          if (ex.http_status) diagParts.push('HTTP ' + ex.http_status);
          if (ex.retry_count) diagParts.push('retries:' + ex.retry_count);
          return '<tr><td class="font-mono text-[11px]">' + escapeHtml(ex.execution_id) + '</td><td class="font-mono text-[11px] text-sky-300">' + escapeHtml(ex.workflow_id || '—') + '</td><td>' + statusBadgeHtml(ex.status) + '</td><td class="font-mono text-[11px]">' + escapeHtml(formatExecutionProviderModel(ex)) + '</td><td class="font-mono text-[11px]">' + escapeHtml(tokStr) + '</td><td class="font-mono text-[10.5px] text-slate-400">' + escapeHtml(diagParts.join(' · ') || '—') + '</td><td class="font-mono text-[11px]">' + escapeHtml(formatDurationMs(ex.duration_ms)) + '</td></tr>';
        }).join('') || '<tr><td colspan="7" class="text-center py-4 text-slate-500">No executions persisted yet for this specialist.</td></tr>') +
        '</tbody></table></div></section>';
    }

    setTimeout(function () {
      document.querySelectorAll('[data-agent-inspect]').forEach(function (el) {
        el.onclick = function () { actions.inspectAgent(el.getAttribute('data-agent-inspect')); };
      });
      document.querySelectorAll('[data-agent-toggle]').forEach(function (el) {
        el.onclick = function () {
          actions.toggleAgent(el.getAttribute('data-agent-toggle'), el.getAttribute('data-next-enabled') === 'true');
        };
      });
    }, 0);

    return (
      '<div class="wb-scroll">' +
      '<div class="mb-4"><h1 class="text-base font-semibold text-white">Specialist Agent Registry</h1><p class="text-xs text-slate-400">Eight production SDLC specialists backed live by <span class="font-mono">AgentRegistry</span> and <span class="font-mono">agent_executions</span>.</p></div>' +
      '<section class="wb-panel overflow-hidden"><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Agent</th><th>Role</th><th>Runtime State</th><th>Registry</th><th>Recent Runs</th><th class="text-right">Controls</th></tr></thead><tbody>' + rows + '</tbody></table></div></section>' +
      detailHtml +
      '</div>'
    );
  }

  function renderApprovalsView(approvals, selectedAprId, actions) {
    const { escapeHtml, statusBadgeHtml, formatRelativeTime } = global.TorqAPI;
    const list = approvals || [];
    const sel = list.find(function (a) { return a.approval_id === selectedAprId; }) || list[0] || null;

    const queueRows = list.length
      ? list
          .map(function (a) {
            const isSel = sel && sel.approval_id === a.approval_id;
            return (
              '<button type="button" data-apr-select="' + escapeHtml(a.approval_id) + '" class="w-full text-left p-2.5 border-b border-white/5 hover:bg-white/[0.04] flex flex-col gap-1 ' + (isSel ? 'bg-sky-500/10 border-l-2 border-l-sky-400' : '') + '">' +
              '<div class="flex items-center justify-between gap-2"><span class="font-mono text-[11px] text-sky-300">' + escapeHtml(a.stage_id) + '</span>' + statusBadgeHtml(a.status) + '</div>' +
              '<div class="text-xs text-slate-200">' + escapeHtml(a.project_name || a.project_id || a.workflow_id) + '</div>' +
              '<div class="text-[10.5px] font-mono text-slate-500">' + escapeHtml(a.approval_id) + ' &middot; ' + (a.artifact ? 'v' + a.artifact.version : 'gate') + ' &middot; ' + escapeHtml(formatRelativeTime(a.requested_at)) + '</div>' +
              '</button>'
            );
          })
          .join('')
      : '<div class="p-6 text-xs text-slate-500 text-center">No approval gates found.</div>';

    let detailPane = '<div class="p-6 text-xs text-slate-500 text-center">Select an approval gate from the queue to review its immutable artifact.</div>';
    if (sel) {
      const art = sel.artifact;
      const isPending = sel.status === 'pending';
      const staleWarning = art && !art.is_latest
        ? '<div class="wb-panel p-2.5 border-amber-500/40 bg-amber-950/20 text-xs text-amber-200">Warning: Gate targets artifact v' + art.version + ', latest version is v' + art.latest_version + '.</div>'
        : '';
      const contentView = art
        ? '<pre class="p-3 bg-[#0a0b0f] border border-white/10 rounded-md font-mono text-[11.5px] text-slate-200 overflow-auto max-h-[380px] whitespace-pre-wrap">' + escapeHtml(art.parsed_content ? JSON.stringify(art.parsed_content, null, 2) : art.content) + '</pre>'
        : '<div class="wb-empty">No linked artifact payload.</div>';
      detailPane =
        '<div class="p-4 space-y-3 overflow-y-auto h-full">' +
        '<div class="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 pb-2">' +
        '<div><h2 class="text-sm font-semibold text-white">' + escapeHtml(sel.stage_id) + ' (' + escapeHtml(sel.approval_type) + ')</h2>' +
        '<div class="text-[11px] font-mono text-slate-400">Approval: ' + escapeHtml(sel.approval_id) + ' &middot; Workflow: ' + escapeHtml(sel.workflow_id) + (art ? ' &middot; Artifact: ' + escapeHtml(art.artifact_id) + ' v' + art.version : '') + '</div></div>' +
        statusBadgeHtml(sel.status) +
        '</div>' +
        staleWarning +
        '<div class="space-y-2">' +
        '<label for="wb-apr-feedback" class="block text-[11px] uppercase text-slate-400 font-medium">Review Feedback (Required for Request Changes)</label>' +
        '<textarea id="wb-apr-feedback" rows="2" placeholder="Enter governance notes or revision feedback..." class="wb-textarea w-full"></textarea>' +
        '<div class="flex flex-wrap items-center gap-2">' +
        '<button type="button" id="wb-apr-approve" class="wb-btn wb-btn-success"' + (isPending ? '' : ' disabled') + '><i class="fa-solid fa-check text-[10px]"></i>Approve Gate</button>' +
        '<button type="button" id="wb-apr-changes" class="wb-btn"' + (isPending ? '' : ' disabled') + '><i class="fa-solid fa-pen text-[10px]"></i>Request Changes</button>' +
        '<button type="button" id="wb-apr-reject" class="wb-btn wb-btn-danger"' + (isPending ? '' : ' disabled') + '><i class="fa-solid fa-xmark text-[10px]"></i>Reject</button>' +
        '</div></div>' +
        (sel.feedback ? '<div class="text-xs font-mono text-slate-300 bg-white/[0.03] p-2 rounded border border-white/5">Recorded Decision Feedback: ' + escapeHtml(sel.feedback) + '</div>' : '') +
        contentView +
        '</div>';
    }

    setTimeout(function () {
      document.querySelectorAll('[data-apr-select]').forEach(function (el) {
        el.onclick = function () { actions.selectApproval(el.getAttribute('data-apr-select')); };
      });
      if (sel) {
        const fbEl = document.getElementById('wb-apr-feedback');
        const expId = sel.artifact ? sel.artifact.artifact_id : null;
        const expVer = sel.artifact ? sel.artifact.version : null;
        const bA = document.getElementById('wb-apr-approve');
        const bC = document.getElementById('wb-apr-changes');
        const bR = document.getElementById('wb-apr-reject');
        if (bA) bA.onclick = function () { actions.decideApproval(sel.approval_id, 'approve', fbEl ? fbEl.value : '', expId, expVer); };
        if (bC) bC.onclick = function () { actions.decideApproval(sel.approval_id, 'request-changes', fbEl ? fbEl.value : '', expId, expVer); };
        if (bR) bR.onclick = function () { actions.decideApproval(sel.approval_id, 'reject', fbEl ? fbEl.value : '', expId, expVer); };
      }
    }, 0);

    return (
      '<div class="wb-scroll">' +
      '<div class="mb-3"><h1 class="text-base font-semibold text-white">Human Governance Approvals</h1><p class="text-xs text-slate-400">Validated against exact immutable artifact ID &amp; version via <span class="font-mono">ApprovalManager</span>.</p></div>' +
      '<div class="grid grid-cols-1 lg:grid-cols-12 gap-4">' +
      '<section class="wb-panel lg:col-span-4 overflow-hidden max-h-[640px] overflow-y-auto"><div class="wb-panel-header"><span>Approval Queue (' + list.length + ')</span></div>' + queueRows + '</section>' +
      '<section class="wb-panel lg:col-span-8 overflow-hidden">' + detailPane + '</section>' +
      '</div></div>'
    );
  }

  function renderArtifactsView(st, actions) {
    const { escapeHtml, statusBadgeHtml, formatRelativeTime } = global.TorqAPI;
    const items = st.artifacts || [];
    const detail = st.artifactDetail;

    const rows = items.length
      ? items
          .map(function (a) {
            return (
              '<tr class="cursor-pointer" data-art-id="' + escapeHtml(a.artifact_id) + '" data-art-ver="' + a.version + '">' +
              '<td class="font-mono text-[11px] text-sky-300">' + escapeHtml(a.artifact_type) + '</td>' +
              '<td class="font-mono text-[11px]">' + escapeHtml(a.artifact_id) + ' <span class="text-slate-400">v' + a.version + '</span></td>' +
              '<td class="font-mono text-[11px] text-slate-400">' + escapeHtml(a.stage_id) + '</td>' +
              '<td class="font-mono text-[11px] text-slate-400">' + escapeHtml(a.producer_agent_id) + '</td>' +
              '<td>' + statusBadgeHtml(a.approval_status) + ' ' + (a.is_latest ? '<span class="wb-badge wb-badge-info">latest</span>' : '<span class="wb-badge wb-badge-muted">superseded</span>') + '</td>' +
              '<td class="font-mono text-[11px] text-slate-500">' + escapeHtml(formatRelativeTime(a.created_at)) + '</td>' +
              '</tr>'
            );
          })
          .join('')
      : '<tr><td colspan="6" class="text-center py-6 text-slate-500">No artifacts match the active filter.</td></tr>';

    let detailPanel = '';
    if (detail) {
      const versLinks = (detail.version_history || [])
        .map(function (vh) {
          return '<button type="button" data-art-id="' + escapeHtml(detail.artifact_id) + '" data-art-ver="' + vh.version + '" class="wb-btn py-0.5 px-2 text-[11px] ' + (vh.version === detail.version ? 'wb-btn-primary' : '') + '">v' + vh.version + (vh.is_latest ? ' (current)' : ' (superseded)') + '</button>';
        })
        .join(' ');
      detailPanel =
        '<section class="wb-panel p-4 mt-4 space-y-3">' +
        '<div class="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 pb-2">' +
        '<div><h2 class="text-sm font-semibold text-white font-mono">' + escapeHtml(detail.artifact_type + ' — ' + detail.artifact_id + ' @v' + detail.version) + '</h2>' +
        '<div class="text-[11px] font-mono text-slate-400">Hash: ' + escapeHtml(detail.content_hash) + ' &middot; Producer: ' + escapeHtml(detail.producer_agent_id) + '</div></div>' +
        '<div class="flex gap-1.5">' + statusBadgeHtml(detail.validation_status) + statusBadgeHtml(detail.approval_status) + '</div>' +
        '</div>' +
        '<div class="flex flex-wrap items-center gap-1.5">' + versLinks + '</div>' +
        '<pre class="p-3 bg-[#090a0e] border border-white/10 rounded font-mono text-[11.5px] text-slate-200 max-h-[380px] overflow-auto whitespace-pre-wrap">' + escapeHtml(detail.parsed_content ? JSON.stringify(detail.parsed_content, null, 2) : detail.content) + '</pre>' +
        '</section>';
    }

    const lineageSection = st.lineageData
      ? '<div class="mt-4">' + global.TorqGraphs.renderArtifactLineageSvg(st.lineageData) + '</div>'
      : '';

    setTimeout(function () {
      const qEl = document.getElementById('wb-art-search');
      if (qEl) qEl.oninput = function () { actions.filterArtifacts(qEl.value); };
      document.querySelectorAll('[data-art-id]').forEach(function (el) {
        el.onclick = function () {
          actions.openArtifact(el.getAttribute('data-art-id'), el.getAttribute('data-art-ver'));
        };
      });
      document.querySelectorAll('[data-lineage-artifact]').forEach(function (el) {
        el.onclick = function () {
          actions.openArtifact(el.getAttribute('data-lineage-artifact'), el.getAttribute('data-lineage-version'));
        };
      });
    }, 0);

    return (
      '<div class="wb-scroll">' +
      '<div class="flex flex-wrap items-center justify-between gap-2 mb-3">' +
      '<div><h1 class="text-base font-semibold text-white">Immutable Artifact Explorer &amp; Lineage</h1><p class="text-xs text-slate-400">SHA-256 integrity verified versions from <span class="font-mono">ArtifactStore</span>.</p></div>' +
      '<input id="wb-art-search" type="search" value="' + escapeHtml(st.artifactSearch || '') + '" placeholder="Filter by type, stage, agent..." class="wb-input w-64">' +
      '</div>' +
      '<section class="wb-panel overflow-hidden"><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Type</th><th>Artifact / Ver</th><th>Stage</th><th>Agent</th><th>Governance</th><th>Created</th></tr></thead><tbody>' + rows + '</tbody></table></div></section>' +
      detailPanel +
      lineageSection +
      '</div>'
    );
  }

  function renderExecutionMonitorView(mon, actions) {
    const { escapeHtml, statusBadgeHtml, formatRelativeTime } = global.TorqAPI;
    if (!mon) {
      return '<div class="wb-scroll"><div class="wb-empty">Loading Phase 8 concurrency telemetry...</div></div>';
    }
    const pol = mon.policy || {};
    const util = mon.utilization || {};
    const counts = mon.counts || {};
    const cards = mon.task_cards || [];
    const leases = mon.leases || [];
    const claims = mon.claims || [];
    const worktrees = mon.worktrees || [];
    const batches = mon.batches || [];
    const conflicts = mon.conflicts || [];

    const fallbackBanner = util.sequential_fallback_active
      ? '<div class="wb-panel p-2.5 mb-3 border-amber-500/35 bg-amber-950/15 text-xs text-amber-200 flex items-center gap-2"><i class="fa-solid fa-shield-halved"></i><span>Sequential execution mode active (' + escapeHtml((util.fallback_reasons || []).join('; ') || 'single task or concurrency disabled / non-clean Git baseline') + ').</span></div>'
      : '';

    const capCards =
      '<div class="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-2.5 mb-4">' +
      kpiSmall('Configured Dev Cap', pol.configured_max_developers) +
      kpiSmall('Active Developers', util.active_developers) +
      kpiSmall('Observed Peak Devs', util.peak_concurrent_developers) +
      kpiSmall('Available Slots', util.available_developer_slots) +
      kpiSmall('Active Leases', counts.active_leases) +
      kpiSmall('Conflict Reports', counts.conflicts) +
      '</div>';

    function kpiSmall(lbl, val) {
      return '<div class="wb-panel p-2.5"><div class="text-[10px] uppercase text-slate-400">' + escapeHtml(lbl) + '</div><div class="text-lg font-mono font-semibold text-white mt-0.5">' + escapeHtml(val) + '</div></div>';
    }

    const taskCardsHtml = cards.length
      ? '<div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3 mb-4">' +
        cards.map(function (c) {
          return (
            '<div class="wb-panel p-3 space-y-1.5 text-xs">' +
            '<div class="flex items-center justify-between gap-2"><span class="font-mono text-sky-300">' + escapeHtml(c.work_item_id) + '</span>' + statusBadgeHtml(c.status) + '</div>' +
            '<div class="font-medium text-white truncate">' + escapeHtml(c.title) + '</div>' +
            '<div class="font-mono text-[11px] text-slate-400">Worker: ' + escapeHtml(c.worker_id || 'queued') + ' &middot; Lease: ' + escapeHtml(c.lease_status || 'none') + (c.lease_generation ? ' (gen ' + c.lease_generation + ')' : '') + '</div>' +
            '<div class="font-mono text-[11px] text-slate-400">Worktree: ' + escapeHtml(c.worktree_id || 'none') + ' &middot; Integration: ' + escapeHtml(c.integration_status || 'pending') + '</div>' +
            '<div class="font-mono text-[10.5px] text-slate-500">Claims: ' + escapeHtml((c.claim_paths || []).join(', ') || 'none') + ' &middot; Elapsed: ' + escapeHtml(c.elapsed_seconds !== null && c.elapsed_seconds !== undefined ? c.elapsed_seconds + 's' : '—') + '</div>' +
            '</div>'
          );
        }).join('') +
        '</div>'
      : '<div class="wb-empty mb-4">No active or queued parallel tasks right now. Completed tasks: ' + escapeHtml(counts.completed_tasks) + ', Failed: ' + escapeHtml(counts.failed_tasks) + ', Blocked: ' + escapeHtml(counts.blocked_tasks) + '.</div>';

    const leaseRows = leases.slice(0, 15).map(function (l) {
      return '<tr><td class="font-mono text-[11px]">' + escapeHtml(l.lease_id) + '</td><td class="font-mono text-[11px]">' + escapeHtml(l.work_item_id) + '</td><td class="font-mono text-[11px]">gen ' + escapeHtml(l.lease_generation) + '</td><td>' + statusBadgeHtml(l.status) + '</td><td class="font-mono text-[11px] text-slate-400">' + escapeHtml(formatRelativeTime(l.last_heartbeat_at)) + '</td></tr>';
    }).join('') || '<tr><td colspan="5" class="text-center py-4 text-slate-500">No execution leases recorded.</td></tr>';

    const claimRows = claims.slice(0, 15).map(function (cl) {
      return '<tr><td class="font-mono text-[11px]">' + escapeHtml(cl.work_item_id) + '</td><td class="font-mono text-[11px] text-sky-300">' + escapeHtml((cl.relative_paths || []).join(', ')) + '</td><td class="font-mono text-[11px]">' + escapeHtml(cl.claim_mode) + ' (f' + escapeHtml(cl.fencing_token) + ')</td><td>' + statusBadgeHtml(cl.status) + '</td></tr>';
    }).join('') || '<tr><td colspan="4" class="text-center py-4 text-slate-500">No file ownership claims recorded.</td></tr>';

    const wtRows = worktrees.slice(0, 15).map(function (wt) {
      return '<tr><td class="font-mono text-[11px]">' + escapeHtml(wt.worktree_id) + '</td><td class="font-mono text-[11px]">' + escapeHtml(wt.branch_name) + '</td><td>' + statusBadgeHtml(wt.status) + '</td><td class="font-mono text-[11px] text-slate-500">' + escapeHtml((wt.baseline_commit || '').slice(0, 10)) + '</td></tr>';
    }).join('') || '<tr><td colspan="4" class="text-center py-4 text-slate-500">No isolated worktrees created.</td></tr>';

    const batchRows = batches.slice(0, 15).map(function (b) {
      return '<tr><td class="font-mono text-[11px]">Wave ' + escapeHtml(b.wave_index) + ' (' + escapeHtml(b.batch_id) + ')</td><td class="font-mono text-[11px]">' + escapeHtml((b.work_item_ids || []).join(', ')) + '</td><td class="font-mono text-[11px]">' + escapeHtml(b.peak_concurrency) + '</td><td>' + statusBadgeHtml(b.status) + '</td></tr>';
    }).join('') || '<tr><td colspan="4" class="text-center py-4 text-slate-500">No parallel batches recorded.</td></tr>';

    const conflictRows = conflicts.length
      ? conflicts.map(function (cf) {
          return '<tr><td class="font-mono text-[11px] text-red-300">' + escapeHtml(cf.conflict_type) + '</td><td class="font-mono text-[11px]">' + escapeHtml((cf.affected_paths || []).join(', ')) + '</td><td class="text-xs text-slate-300">' + escapeHtml(cf.details) + '</td><td>' + statusBadgeHtml(cf.resolution_status) + '</td></tr>';
        }).join('')
      : '<tr><td colspan="4" class="text-center py-4 text-slate-500">Zero conflicts detected.</td></tr>';

    setTimeout(function () {
      const refBtn = document.getElementById('wb-mon-refresh');
      if (refBtn) refBtn.onclick = actions.refreshMonitor;
    }, 0);

    return (
      '<div class="wb-scroll">' +
      '<div class="flex items-center justify-between gap-2 mb-3">' +
      '<div><h1 class="text-base font-semibold text-white">Parallel Execution Monitor</h1><p class="text-xs text-slate-400">Real leases, heartbeats, ownership claims, Git worktrees, waves &amp; conflict reports.</p></div>' +
      '<button type="button" id="wb-mon-refresh" class="wb-btn"><i class="fa-solid fa-arrows-rotate text-[11px]"></i>Refresh</button>' +
      '</div>' +
      fallbackBanner +
      capCards +
      taskCardsHtml +
      '<div class="grid grid-cols-1 lg:grid-cols-2 gap-4 mb-4">' +
      '<section class="wb-panel overflow-hidden"><div class="wb-panel-header"><span>Execution Leases &amp; Heartbeats</span></div><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Lease</th><th>Work Item</th><th>Fencing</th><th>Status</th><th>Heartbeat</th></tr></thead><tbody>' + leaseRows + '</tbody></table></div></section>' +
      '<section class="wb-panel overflow-hidden"><div class="wb-panel-header"><span>File Ownership Claims</span></div><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Work Item</th><th>Paths</th><th>Mode / Fence</th><th>Status</th></tr></thead><tbody>' + claimRows + '</tbody></table></div></section>' +
      '<section class="wb-panel overflow-hidden"><div class="wb-panel-header"><span>Isolated Git Worktrees</span></div><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Worktree</th><th>Branch</th><th>Status</th><th>Baseline</th></tr></thead><tbody>' + wtRows + '</tbody></table></div></section>' +
      '<section class="wb-panel overflow-hidden"><div class="wb-panel-header"><span>Parallel Waves &amp; Integration Batches</span></div><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Batch</th><th>Tasks</th><th>Peak Workers</th><th>Status</th></tr></thead><tbody>' + batchRows + '</tbody></table></div></section>' +
      '</div>' +
      '<section class="wb-panel overflow-hidden"><div class="wb-panel-header"><span>Conflict Monitor</span></div><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Conflict Type</th><th>Affected Paths</th><th>Details</th><th>Resolution</th></tr></thead><tbody>' + conflictRows + '</tbody></table></div></section>' +
      '</div>'
    );
  }

  function renderTimelineView(events, sseStatus, actions) {
    const { escapeHtml, formatRelativeTime } = global.TorqAPI;
    const rows = (events || []).length
      ? events
          .map(function (ev) {
            return (
              '<details class="wb-panel mb-1.5 overflow-hidden">' +
              '<summary class="px-3 py-2 cursor-pointer flex flex-wrap items-center justify-between gap-2 text-xs hover:bg-white/[0.03]">' +
              '<div class="flex items-center gap-2 min-w-0">' +
              '<span class="font-mono text-[11px] text-sky-300">' + escapeHtml(ev.event_type) + '</span>' +
              '<span class="text-slate-200 truncate">' + escapeHtml(ev.message) + '</span>' +
              '</div>' +
              '<div class="flex items-center gap-2 font-mono text-[10.5px] text-slate-400 shrink-0">' +
              '<span>' + escapeHtml(ev.workflow_id) + '</span>' +
              '<span>' + escapeHtml(ev.actor_id) + '</span>' +
              '<span>' + escapeHtml(formatRelativeTime(ev.timestamp)) + '</span>' +
              '</div></summary>' +
              '<pre class="px-3 py-2 border-t border-white/5 bg-black/30 font-mono text-[11px] text-slate-300 overflow-x-auto">' + escapeHtml(JSON.stringify(ev.safe_metadata || {}, null, 2)) + '</pre>' +
              '</details>'
            );
          })
          .join('')
      : '<div class="wb-empty">No workflow lifecycle events persisted yet.</div>';

    setTimeout(function () {
      const rBtn = document.getElementById('wb-tl-refresh');
      if (rBtn) rBtn.onclick = actions.refreshTimeline;
    }, 0);

    return (
      '<div class="wb-scroll">' +
      '<div class="flex flex-wrap items-center justify-between gap-2 mb-3">' +
      '<div><h1 class="text-base font-semibold text-white">Activity &amp; Event Timeline</h1><p class="text-xs text-slate-400">Real-time SSE + persisted <span class="font-mono">WorkflowEvent</span> audit log &middot; Stream: <span class="font-mono text-sky-300">' + escapeHtml(sseStatus) + '</span></p></div>' +
      '<button type="button" id="wb-tl-refresh" class="wb-btn"><i class="fa-solid fa-arrows-rotate text-[11px]"></i>Refresh</button>' +
      '</div>' +
      rows +
      '</div>'
    );
  }

  function renderSettingsView(settingsData, actions) {
    const { escapeHtml, statusBadgeHtml } = global.TorqAPI;
    const cfg = (settingsData && settingsData.settings) || {};
    const providers = (settingsData && settingsData.providers) || [];
    const lastTest = (settingsData && settingsData.lastProviderTest) || null;

    const providerRows = providers.map(function (p) {
      return (
        '<tr>' +
        '<td class="font-mono text-xs text-white">' + escapeHtml(p.priority_rank) + '. ' + escapeHtml(p.provider) + (p.is_primary ? ' <span class="wb-badge wb-badge-success">PRIMARY</span>' : '') + '</td>' +
        '<td class="font-mono text-[11px] text-sky-300">' + escapeHtml(p.active_model) + '</td>' +
        '<td class="text-xs">' + (p.configured ? '<span class="wb-badge wb-badge-success">Configured</span>' : '<span class="wb-badge wb-badge-warn">Not Configured</span>') + ' <span class="font-mono text-[10.5px] text-slate-400">' + escapeHtml(p.credential_status) + '</span></td>' +
        '<td class="font-mono text-[11px]">' + escapeHtml(p.timeout_seconds) + 's</td>' +
        '<td class="text-right space-x-1">' +
        '<button type="button" data-test-provider="' + escapeHtml(p.provider) + '" class="wb-btn py-1 px-2 text-[11px]">Test Provider</button>' +
        '</td></tr>'
      );
    }).join('');

    const cfgRows = Object.keys(cfg).sort().map(function (k) {
      return '<tr><td class="font-mono text-[11px] text-sky-300">' + escapeHtml(k) + '</td><td class="font-mono text-[11px] text-slate-200">' + escapeHtml(JSON.stringify(cfg[k])) + '</td></tr>';
    }).join('');

    const testBanner = lastTest
      ? '<div class="wb-panel p-3 border ' + (lastTest.ok ? 'border-emerald-500/40 bg-emerald-950/20' : 'border-amber-500/40 bg-amber-950/20') + ' text-xs font-mono">' +
        '<div><strong>Provider Test (' + escapeHtml(lastTest.provider) + '):</strong> ' + (lastTest.ok ? 'PASS' : 'FAILED') + ' &middot; Model: ' + escapeHtml(lastTest.actual_model || lastTest.model || '—') + (lastTest.latency_ms ? ' &middot; Latency: ' + escapeHtml(lastTest.latency_ms) + 'ms' : '') + (lastTest.http_status ? ' &middot; HTTP ' + escapeHtml(lastTest.http_status) : '') + '</div>' +
        (lastTest.error ? '<div class="text-red-300 mt-1">' + escapeHtml(lastTest.error) + '</div>' : '') +
        (lastTest.rate_limit ? '<div class="text-slate-300 mt-1">Rate limit headers: ' + escapeHtml(JSON.stringify(lastTest.rate_limit)) + '</div>' : '') +
        '</div>'
      : '';

    setTimeout(function () {
      const recBtn = document.getElementById('wb-settings-recover');
      if (recBtn) recBtn.onclick = actions.recoverWorkflows;
      const legBtn = document.getElementById('wb-settings-legacy-diag');
      if (legBtn && typeof global.openConfigModal === 'function') legBtn.onclick = global.openConfigModal;
      document.querySelectorAll('[data-test-provider]').forEach(function (el) {
        el.onclick = function () { actions.testProvider(el.getAttribute('data-test-provider')); };
      });
      const primSel = document.getElementById('wb-settings-primary-provider');
      if (primSel) primSel.onchange = function () { actions.setPrimaryProvider(primSel.value); };
    }, 0);

    const curOrder = Array.isArray(cfg.model_provider_order) ? cfg.model_provider_order : ['groq', 'gemini', 'ollama'];
    const curPrimary = curOrder[0] || 'groq';

    return (
      '<div class="wb-scroll space-y-4">' +
      '<div class="flex flex-wrap items-center justify-between gap-2">' +
      '<div><h1 class="text-base font-semibold text-white">Studio Settings &amp; Provider Routing</h1><p class="text-xs text-slate-400">Groq-first model routing, execution budgets &amp; non-secret runtime settings from <span class="font-mono">StudioSettings</span>.</p></div>' +
      '<div class="flex flex-wrap items-center gap-2">' +
      '<label for="wb-settings-primary-provider" class="text-xs text-slate-300 font-mono">Primary:</label>' +
      '<select id="wb-settings-primary-provider" class="wb-select text-xs font-mono">' +
      '<option value="groq"' + (curPrimary === 'groq' ? ' selected' : '') + '>groq (default)</option>' +
      '<option value="gemini"' + (curPrimary === 'gemini' ? ' selected' : '') + '>gemini (secondary)</option>' +
      '<option value="ollama"' + (curPrimary === 'ollama' ? ' selected' : '') + '>ollama (local offline)</option>' +
      '</select>' +
      '<button type="button" id="wb-settings-recover" class="wb-btn"><i class="fa-solid fa-rotate text-[11px]"></i>Run Startup Recovery Check</button>' +
      '<button type="button" id="wb-settings-legacy-diag" class="wb-btn">Provider &amp; Offline Settings</button>' +
      '</div></div>' +
      testBanner +
      '<section class="wb-panel overflow-hidden"><div class="wb-panel-header"><span>Provider Priority Order &amp; Readiness (Secrets Masked)</span></div><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Provider</th><th>Model</th><th>Credential Status</th><th>Timeout</th><th class="text-right">Action</th></tr></thead><tbody>' + providerRows + '</tbody></table></div></section>' +
      '<section class="wb-panel overflow-hidden"><div class="wb-panel-header"><span>Runtime Budgets &amp; Configuration (Secrets Redacted)</span></div><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Key</th><th>Value</th></tr></thead><tbody>' + cfgRows + '</tbody></table></div></section>' +
      '<section class="wb-panel p-4 text-xs space-y-1.5">' +
      '<div class="font-semibold text-white mb-1">Supported Keyboard Shortcuts</div>' +
      '<div class="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-2 font-mono text-[11px] text-slate-300">' +
      '<div><span class="wb-badge">Ctrl+K / Cmd+K</span> Global Factory Search</div>' +
      '<div><span class="wb-badge">Ctrl+B</span> Collapse / Expand Nav Rail</div>' +
      '<div><span class="wb-badge">Alt+1 .. Alt+9</span> Switch Workbench Views</div>' +
      '<div><span class="wb-badge">Esc</span> Close Active Modal / Drawer</div>' +
      '</div></section>' +
      '</div>'
    );
  }

  global.TorqViewsFactory = {
    renderWorkflowsView: renderWorkflowsView,
    renderAgentsView: renderAgentsView,
    renderApprovalsView: renderApprovalsView,
    renderArtifactsView: renderArtifactsView,
    renderExecutionMonitorView: renderExecutionMonitorView,
    renderTimelineView: renderTimelineView,
    renderSettingsView: renderSettingsView,
  };
})(window);
