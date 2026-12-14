/* Factory Views: Workflows DAG, Agents Registry, Approvals, Artifacts, Execution Monitor, Timeline, Settings */

(function (global) {
  'use strict';

  function renderWorkflowsView(st, actions) {
    const { escapeHtml, statusBadgeHtml, formatRelativeTime, renderSkeletonBlock, renderErrorBanner } = global.TorqAPI;
    if (st.loading && st.loading.workflows && !(st.workflows && st.workflows.length) && !st.workflowDetail) {
      return renderSkeletonBlock(0, 6);
    }

    const list = st.workflows || [];
    const detail = st.workflowDetail;
    const isHist = st.workflowScope === 'historical';

    const scopeTabs =
      '<div class="wb-tabs" role="tablist" aria-label="Workflow Scope">' +
      '<button type="button" role="tab" aria-selected="' + (!isHist) + '" data-wf-scope="active" class="wb-tab ' + (!isHist ? 'active' : '') + '">Active Workspace</button>' +
      '<button type="button" role="tab" aria-selected="' + isHist + '" data-wf-scope="historical" class="wb-tab ' + (isHist ? 'active' : '') + '">Historical Runs</button>' +
      '</div>';

    const selectorHtml = list.length
      ? '<select id="wb-wf-select" aria-label="Select Workflow" class="wb-select font-mono text-xs max-w-xs">' +
        list.map(function (w) {
          return '<option value="' + escapeHtml(w.workflow_id) + '"' + (detail && detail.workflow_id === w.workflow_id ? ' selected' : '') + '>' + escapeHtml(w.workflow_id + ' · ' + w.project_name + ' (' + w.status + ')') + '</option>';
        }).join('') +
        '</select>'
      : '<span class="text-xs text-slate-500">No workflows in this scope</span>';

    if (!detail) {
      setTimeout(function () {
        const sel = document.getElementById('wb-wf-select');
        if (sel) sel.onchange = function () { actions.openWorkflow(sel.value); };
        const nbtn = document.getElementById('wb-wf-new-btn');
        if (nbtn) nbtn.onclick = actions.openNewProjectModal;
        document.querySelectorAll('[data-wf-scope]').forEach(function (el) {
          el.onclick = function () { actions.setWorkflowScope(el.getAttribute('data-wf-scope')); };
        });
        const rb = document.getElementById('wb-retry-workflows');
        if (rb) rb.onclick = function () { actions.setWorkflowScope(st.workflowScope); };
      }, 0);
      return (
        '<div class="wb-scroll">' +
        '<div class="flex flex-wrap items-center justify-between gap-2 mb-4">' +
        '<div><h1 class="wb-h1">SDLC Workflows</h1><p class="wb-subtitle">Workspace: <span class="font-mono text-slate-300">' + escapeHtml(st.activeWorkspaceName || 'active') + '</span></p></div>' +
        '<div class="flex flex-wrap items-center gap-2">' + scopeTabs + selectorHtml + '<button type="button" id="wb-wf-new-btn" class="wb-btn wb-btn-primary">New SDLC Workflow</button></div></div>' +
        (st.errors && st.errors.workflows ? renderErrorBanner('Failed to load workflows', st.errors.workflows, 'wb-retry-workflows') : '') +
        '<div class="wb-empty-state">' +
        '<i class="fa-solid fa-diagram-project text-slate-500 text-lg" aria-hidden="true"></i>' +
        '<div class="text-xs text-slate-300">' +
        (list.length ? 'Select a workflow above to inspect its 12-stage SDLC pipeline.' : 'No SDLC workflows recorded for this workspace yet.') +
        '</div>' +
        (!isHist ? '<button type="button" onclick="window.TorqWorkbenchApp && TorqWorkbenchApp.openNewProjectModal()" class="wb-btn wb-btn-primary">Initialize Project &amp; Workflow</button>' : '') +
        '</div></div>'
      );
    }

    const perm = detail.permitted_actions || {};
    const stages = detail.stages || [];
    const failedStage = stages.find(function (s) { return s.status === 'failed'; }) || null;
    const retryInfo = detail.failed_stage_retry_info || null;
    const selStage = stages.find(function (s) { return s.stage_id === st.selectedStageId; }) || stages.find(function (s) { return s.stage_id === detail.current_stage_id; }) || stages[0];
    const delivery = detail.final_delivery_report;

    function buildRetryCtaHtml(stageObj) {
      if (!stageObj || stageObj.status !== 'failed') return '';
      const info = retryInfo && retryInfo.stage_id === stageObj.stage_id ? retryInfo : null;
      const autoUsed = info ? Number(info.automatic_retries_used || 0) : Number(stageObj.retry_count || 0);
      const autoMax = info ? Number(info.max_automatic_retries || 3) : 3;
      const manUsed = info ? Number(info.manual_retries_used || 0) : Number(stageObj.manual_retry_count || 0);
      const manMax = info ? Number(info.max_manual_retries || 5) : 5;
      const isManual = info ? Boolean(info.automatic_retries_exhausted) : autoUsed >= autoMax;
      const blocked = (info && info.blocked_reason) || (!perm.retry_failed_stage ? 'Retry is not permitted for this stage.' : null) || (detail.is_task_active ? 'Execution currently active.' : null);
      if (blocked) {
        return '<button type="button" id="wb-stage-retry" class="wb-btn" disabled title="' + escapeHtml(blocked) + '"><i class="fa-solid fa-ban text-[10px]" aria-hidden="true"></i>Recovery Blocked</button>';
      }
      if (isManual) {
        return '<button type="button" id="wb-stage-retry" data-retry-mode="manual" class="wb-btn wb-btn-primary py-1.5 px-3 text-xs"><i class="fa-solid fa-wrench text-[10px]" aria-hidden="true"></i>Manual Stage Recovery (' + manUsed + '/' + manMax + ')</button>';
      }
      return '<button type="button" id="wb-stage-retry" data-retry-mode="auto" class="wb-btn wb-btn-primary py-1.5 px-3 text-xs"><i class="fa-solid fa-rotate-right text-[10px]" aria-hidden="true"></i>Retry Failed Stage (' + autoUsed + '/' + autoMax + ')</button>';
    }

    let failureRecoveryPanel = '';
    if (failedStage || detail.failure_reason) {
      const fInfo = retryInfo || {};
      const fExecs = failedStage && failedStage.executions ? failedStage.executions : [];
      const lastExec = fExecs.length ? fExecs[fExecs.length - 1] : null;
      const origErr = fInfo.original_failure || detail.failure_reason || 'Stage execution failed';
      const lastCause = fInfo.last_observed_cause || (lastExec && lastExec.error_summary) || origErr;
      const autoUsed = fInfo.automatic_retries_used !== undefined ? fInfo.automatic_retries_used : (failedStage ? failedStage.retry_count || 0 : 0);
      const autoMax = fInfo.max_automatic_retries !== undefined ? fInfo.max_automatic_retries : 3;
      const manUsed = fInfo.manual_retries_used !== undefined ? fInfo.manual_retries_used : (failedStage ? failedStage.manual_retry_count || 0 : 0);
      const manMax = fInfo.max_manual_retries !== undefined ? fInfo.max_manual_retries : 5;
      const eligText = fInfo.blocked_reason
        ? 'Blocked: ' + fInfo.blocked_reason
        : fInfo.automatic_retries_exhausted
        ? 'Manual recovery available after preflight verification'
        : 'Bounded automatic retry available (' + autoUsed + '/' + autoMax + ')';
      const showingFailedStage = selStage && failedStage && selStage.stage_id === failedStage.stage_id;

      failureRecoveryPanel =
        '<section class="wb-panel wb-failure-summary mb-4" aria-label="Failure and Recovery Diagnostics">' +
        '<div class="wb-failure-head">' +
        '<div class="flex items-center gap-2">' +
        '<i class="fa-solid fa-triangle-exclamation text-red-400" aria-hidden="true"></i>' +
        '<span class="text-xs font-semibold text-white">' +
        escapeHtml(failedStage ? ('Stage ' + (failedStage.sequence || '') + ': ' + failedStage.name + ' (' + failedStage.status + ')') : 'Workflow Failure') +
        '</span>' +
        '</div>' +
        '<div class="flex items-center gap-2">' +
        (!showingFailedStage && failedStage
          ? '<button type="button" id="wb-focus-failed-stage" class="wb-btn py-1 px-2.5 text-[11px]">Inspect Failed Stage</button>'
          : '') +
        '</div>' +
        '</div>' +
        '<div class="wb-failure-grid">' +
        '<div><div class="wb-meta-k">Original Failure</div><div class="wb-meta-v text-red-200 font-mono">' + escapeHtml(origErr) + '</div></div>' +
        '<div><div class="wb-meta-k">Last Observed Cause</div><div class="wb-meta-v text-slate-200 font-mono">' + escapeHtml(lastCause) + '</div></div>' +
        '<div><div class="wb-meta-k">Retry Budgets</div><div class="wb-meta-v font-mono text-slate-200">Auto ' + escapeHtml(autoUsed + '/' + autoMax) + ' &middot; Manual ' + escapeHtml(manUsed + '/' + manMax) + '</div></div>' +
        '<div><div class="wb-meta-k">Recovery Eligibility</div><div class="wb-meta-v ' + (fInfo.blocked_reason ? 'text-red-300' : 'text-amber-200') + '">' + escapeHtml(eligText) + '</div></div>' +
        '</div>' +
        '</section>';
    }

    let stageInspector = '';
    if (selStage) {
      const stageEvs = (st.events || []).filter(function (e) { return e.stage_id === selStage.stage_id && e.workflow_id === detail.workflow_id; });
      const stageExecs = selStage.executions || [];
      const latestExec = stageExecs.length ? stageExecs[stageExecs.length - 1] : null;
      const stageFailures = [];
      (selStage.work_items || []).forEach(function (wi) {
        if (wi.failure_reason) stageFailures.push(wi.title + ': ' + wi.failure_reason);
      });
      if (!stageFailures.length && selStage.status === 'failed') {
        if (latestExec && latestExec.error_summary) stageFailures.push(latestExec.error_summary);
        else if (detail.failure_reason) stageFailures.push(detail.failure_reason);
        else {
          const failEv = stageEvs.find(function (e) { return String(e.event_type || '').indexOf('failed') !== -1 || String(e.event_type || '').indexOf('timed_out') !== -1; });
          if (failEv && failEv.message) stageFailures.push(failEv.message);
        }
      }

      const artifactIndex = {};
      (detail.artifacts || []).forEach(function (a) { artifactIndex[a.artifact_id] = a; });
      const inputArts = (selStage.input_artifact_ids || []).map(function (aid) {
        return artifactIndex[aid] || { artifact_id: aid, artifact_type: 'upstream_artifact', version: 1, approval_status: 'approved' };
      });

      const visibleStageExecs = st.showAllStageExecs ? stageExecs.slice().reverse() : stageExecs.slice(-4).reverse();
      const execHistoryHtml = stageExecs.length
        ? visibleStageExecs.map(function (ex) {
            const reqModel = (ex.requested_provider || '—') + '/' + (ex.requested_model || '—');
            const actModel = (ex.actual_provider || '—') + '/' + (ex.actual_model || '—');
            return (
              '<div class="py-1.5 border-b border-white/5 space-y-0.5">' +
              '<div class="flex items-center justify-between gap-2">' +
              '<button type="button" data-open-execution="' + escapeHtml(ex.execution_id) + '" data-execution-workflow="' + escapeHtml(detail.workflow_id) + '" class="wb-exec-link text-[11px] text-left" title="Inspect execution details &amp; timeline">' + escapeHtml(ex.execution_id) + '</button>' +
              statusBadgeHtml(ex.status) +
              '</div>' +
              '<div class="font-mono text-[10.5px] text-slate-400">' +
              escapeHtml(reqModel) + ' &rarr; ' + escapeHtml(actModel) +
              (ex.duration_ms ? ' &middot; ' + Math.round(ex.duration_ms) + 'ms' : '') +
              (ex.error_category ? ' &middot; ' + escapeHtml(ex.error_category) : '') +
              '</div>' +
              (ex.error_summary ? '<div class="font-mono text-[10.5px] text-red-300 break-words">' + escapeHtml(ex.error_summary) + '</div>' : '') +
              '</div>'
            );
          }).join('') +
          (stageExecs.length > 4
            ? '<button type="button" id="wb-toggle-stage-execs" class="mt-1.5 text-[11px] font-mono text-sky-300 hover:underline focus:outline-none focus:ring-1 focus:ring-sky-400 rounded">' +
              (st.showAllStageExecs ? 'Show latest 4 executions' : ('Show all ' + stageExecs.length + ' executions')) +
              '</button>'
            : '')
        : '<span class="text-slate-500">No executions recorded for this stage yet</span>';

      stageInspector =
        '<section class="wb-panel p-4 space-y-3 mt-4 wb-stage-inspector" aria-label="Selected Stage Details">' +
        '<div class="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 pb-2.5">' +
        '<div>' +
        '<div class="text-[10.5px] font-mono text-sky-300 uppercase tracking-wide">Selected Stage #' + escapeHtml(String(selStage.sequence || '').padStart(2, '0')) + '</div>' +
        '<h2 class="text-sm font-semibold text-white">' + escapeHtml(selStage.name) + '</h2>' +
        '<p class="text-xs text-slate-400">' + escapeHtml(selStage.description || selStage.stage_id) + '</p>' +
        '</div>' +
        '<div class="flex flex-wrap items-center gap-2">' +
        statusBadgeHtml(selStage.status) +
        (selStage.assigned_agent_id ? '<span class="wb-badge wb-badge-violet">' + escapeHtml(selStage.assigned_agent_id) + '</span>' : '<span class="wb-badge wb-badge-muted">Governance Gate</span>') +
        (selStage.requires_approval_gate || selStage.requires_approval ? '<span class="wb-badge wb-badge-warning">Approval Gate</span>' : '') +
        buildRetryCtaHtml(selStage) +
        '</div>' +
        '</div>' +
        (stageFailures.length ? '<div class="p-2.5 rounded border border-red-500/35 bg-red-950/20 text-xs font-mono text-red-200 break-words">' + escapeHtml(stageFailures.join(' | ')) + '</div>' : '') +
        '<div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4 text-xs">' +
        '<div><div class="text-[10px] uppercase text-slate-400 mb-1.5">Execution &amp; Provider Diagnostics (' + stageExecs.length + ')</div>' +
        (latestExec ? '<div class="text-[10.5px] font-mono text-slate-300 mb-1">Latest: <button type="button" data-open-execution="' + escapeHtml(latestExec.execution_id) + '" data-execution-workflow="' + escapeHtml(detail.workflow_id) + '" class="wb-exec-link text-[10.5px]" title="Inspect latest execution details">' + escapeHtml(latestExec.execution_id) + '</button></div>' : '') +
        execHistoryHtml +
        '</div>' +
        '<div><div class="text-[10px] uppercase text-slate-400 mb-1.5">Input &amp; Output Artifacts (' + (inputArts.length + (selStage.artifacts || []).length) + ')</div>' +
        (inputArts.map(function (a) { return '<div class="py-1 border-b border-white/5 flex justify-between gap-1"><button type="button" data-open-artifact="' + escapeHtml(a.artifact_id) + '" data-open-version="' + (a.version || 1) + '" class="font-mono text-slate-300 hover:text-sky-300 hover:underline text-left">In: ' + escapeHtml(a.artifact_type + ' v' + (a.version || 1)) + '</button>' + statusBadgeHtml(a.approval_status || 'approved') + '</div>'; }).join('')) +
        ((selStage.artifacts || []).map(function (a) { return '<div class="py-1 border-b border-white/5 flex justify-between gap-1"><button type="button" data-open-artifact="' + escapeHtml(a.artifact_id) + '" data-open-version="' + a.version + '" class="font-mono text-sky-300 hover:underline text-left">Out: ' + escapeHtml(a.artifact_type + ' v' + a.version) + '</button>' + statusBadgeHtml(a.approval_status) + '</div>'; }).join('')) +
        ((!inputArts.length && !(selStage.artifacts || []).length) ? '<span class="text-slate-500">None linked</span>' : '') +
        '</div>' +
        '<div><div class="text-[10px] uppercase text-slate-400 mb-1.5">Work Items (' + (selStage.work_items || []).length + ')</div>' +
        ((selStage.work_items || []).map(function (wi) { return '<div class="py-1 border-b border-white/5 flex justify-between gap-1"><span class="font-mono break-words">' + escapeHtml(wi.title) + '</span>' + statusBadgeHtml(wi.status) + '</div>'; }).join('') || '<span class="text-slate-500">Single-stage unit</span>') +
        '</div>' +
        '<div><div class="text-[10px] uppercase text-slate-400 mb-1.5">Stage Transitions (' + stageEvs.length + ')</div>' +
        (stageEvs.slice(0, 8).map(function (e) { return '<div class="py-1 border-b border-white/5 font-mono text-[10.5px]"><span class="text-sky-300">' + escapeHtml(e.event_type) + '</span> &middot; ' + escapeHtml(formatRelativeTime(e.timestamp)) + '</div>'; }).join('') || '<span class="text-slate-500">No stage transitions yet</span>') +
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
      document.querySelectorAll('[data-wf-scope]').forEach(function (el) {
        el.onclick = function () { actions.setWorkflowScope(el.getAttribute('data-wf-scope')); };
      });
      document.querySelectorAll('[data-stage-select]').forEach(function (el) {
        el.onclick = function () { actions.selectStage(el.getAttribute('data-stage-select')); };
      });
      document.querySelectorAll('[data-open-execution]').forEach(function (el) {
        el.onclick = function () {
          if (actions.openExecutionDetail) {
            actions.openExecutionDetail(
              el.getAttribute('data-open-execution'),
              el.getAttribute('data-execution-workflow'),
              el
            );
          }
        };
      });
      const toggleExecBtn = document.getElementById('wb-toggle-stage-execs');
      if (toggleExecBtn && actions.toggleAllStageExecs) {
        toggleExecBtn.onclick = actions.toggleAllStageExecs;
      }
      document.querySelectorAll('[data-open-artifact]').forEach(function (el) {
        el.onclick = function () {
          actions.openArtifact(el.getAttribute('data-open-artifact'), el.getAttribute('data-open-version'));
        };
      });
      const bStart = document.getElementById('wb-wf-start');
      const bPause = document.getElementById('wb-wf-pause');
      const bResume = document.getElementById('wb-wf-resume');
      const bStageRetry = document.getElementById('wb-stage-retry');
      const bFocusFailed = document.getElementById('wb-focus-failed-stage');
      const bCancel = document.getElementById('wb-wf-cancel');
      if (bStart) bStart.onclick = function () { actions.workflowAction(detail.workflow_id, 'start'); };
      if (bPause) bPause.onclick = function () { actions.workflowAction(detail.workflow_id, 'pause'); };
      if (bResume) bResume.onclick = function () { actions.workflowAction(detail.workflow_id, 'resume'); };
      if (bStageRetry && selStage) bStageRetry.onclick = function () { actions.retryStage(detail.workflow_id, selStage.stage_id); };
      if (bFocusFailed && failedStage) bFocusFailed.onclick = function () { actions.selectStage(failedStage.stage_id); };
      if (bCancel) bCancel.onclick = function () { actions.workflowAction(detail.workflow_id, 'cancel'); };
    }, 0);

    return (
      '<div class="wb-scroll">' +
      '<div class="flex flex-wrap items-center justify-between gap-2 mb-3">' +
      '<div class="flex flex-wrap items-center gap-2">' + scopeTabs + selectorHtml + statusBadgeHtml(detail.status) +
      (detail.belongs_to_active_workspace === false ? '<span class="wb-badge wb-badge-warning">Historical Workspace</span>' : '') +
      '<span class="text-xs font-mono text-slate-400">Def: ' + escapeHtml(detail.workflow_definition_id) + '</span></div>' +
      '<div class="flex flex-wrap items-center gap-1.5">' +
      '<button type="button" id="wb-wf-start" class="wb-btn wb-btn-primary"' + (perm.start ? '' : ' disabled') + '><i class="fa-solid fa-play text-[10px]" aria-hidden="true"></i>Start</button>' +
      '<button type="button" id="wb-wf-pause" class="wb-btn"' + (perm.pause ? '' : ' disabled') + '><i class="fa-solid fa-pause text-[10px]" aria-hidden="true"></i>Pause</button>' +
      '<button type="button" id="wb-wf-resume" class="wb-btn wb-btn-success"' + (perm.resume ? '' : ' disabled') + '><i class="fa-solid fa-forward-step text-[10px]" aria-hidden="true"></i>Resume</button>' +
      '<button type="button" id="wb-wf-cancel" class="wb-btn wb-btn-danger"' + (perm.cancel ? '' : ' disabled') + '><i class="fa-solid fa-stop text-[10px]" aria-hidden="true"></i>Cancel</button>' +
      '</div></div>' +
      failureRecoveryPanel +
      global.TorqGraphs.renderStagePipelineSvg(stages, selStage ? selStage.stage_id : null) +
      stageInspector +
      deliveryPanel +
      '</div>'
    );
  }

  function renderAgentsView(st, actions) {
    const { escapeHtml, statusBadgeHtml, formatDurationMs, renderSkeletonBlock, renderErrorBanner } = global.TorqAPI;
    const agents = st.agents || [];
    const selectedDetail = st.selectedAgentDetail;
    if (st.loading && st.loading.agents && !agents.length) {
      return renderSkeletonBlock(0, 6);
    }

    const rows = agents
      .map(function (a) {
        const isSel = selectedDetail && selectedDetail.agent_id === a.agent_id;
        return (
          '<tr class="' + (isSel ? 'wb-row-selected' : '') + '">' +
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
        ? '<span class="wb-badge ' + (profObj.read_only ? 'wb-badge-info' : 'wb-badge-warning') + '">' + (profObj.read_only ? 'read-only' : 'scoped write') + '</span>' +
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
          if (ex.error_message) diagParts.push(ex.error_message);
          const diagFull = diagParts.join(' · ') || '—';
          const diagShort = diagFull.length > 110 ? diagFull.slice(0, 107) + '...' : diagFull;
          return '<tr><td class="font-mono text-[11px]">' + escapeHtml(ex.execution_id) + '</td><td class="font-mono text-[11px] text-sky-300">' + escapeHtml(ex.workflow_id || '—') + '</td><td>' + statusBadgeHtml(ex.status) + '</td><td class="font-mono text-[11px]">' + escapeHtml(formatExecutionProviderModel(ex)) + '</td><td class="font-mono text-[11px]">' + escapeHtml(tokStr) + '</td><td class="font-mono text-[10.5px] text-slate-400 max-w-xs truncate" title="' + escapeHtml(diagFull) + '">' + escapeHtml(diagShort) + '</td><td class="font-mono text-[11px]">' + escapeHtml(formatDurationMs(ex.duration_ms)) + '</td></tr>';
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
      const rb = document.getElementById('wb-retry-agents');
      if (rb) rb.onclick = actions.refreshAgents;
    }, 0);

    return (
      '<div class="wb-scroll">' +
      '<div class="mb-4"><h1 class="wb-h1">Specialist Agent Registry</h1><p class="wb-subtitle">Production SDLC specialists with scoped tool permissions and execution telemetry.</p></div>' +
      (st.errors && st.errors.agents ? renderErrorBanner('Failed to load agent registry', st.errors.agents, 'wb-retry-agents') : '') +
      '<section class="wb-section overflow-hidden"><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Agent</th><th>Role</th><th>Runtime State</th><th>Registry</th><th>Recent Runs</th><th class="text-right">Controls</th></tr></thead><tbody>' + rows + '</tbody></table></div></section>' +
      detailHtml +
      '</div>'
    );
  }

  function renderApprovalsView(st, actions) {
    const { escapeHtml, statusBadgeHtml, formatRelativeTime, renderSkeletonBlock, renderErrorBanner } = global.TorqAPI;
    const list = st.approvals || [];
    if (st.loading && st.loading.approvals && !list.length) {
      return renderSkeletonBlock(0, 5);
    }
    const sel = list.find(function (a) { return a.approval_id === st.selectedApprovalId; }) || list[0] || null;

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
      : '<div class="p-6 text-xs text-slate-500 text-center">No approval gates in the active workspace.</div>';

    let detailPane = '<div class="p-6 text-xs text-slate-500 text-center">Select an approval gate from the queue to review its immutable artifact.</div>';
    if (sel) {
      const art = sel.artifact;
      const isPending = sel.status === 'pending';
      const staleWarning = art && !art.is_latest
        ? '<div class="wb-panel p-2.5 border-amber-500/40 bg-amber-950/20 text-xs text-amber-200">Warning: Gate targets artifact v' + art.version + ', latest version is v' + art.latest_version + '.</div>'
        : '';
      const contentView = art
        ? '<pre class="p-3 bg-[#080b12] border border-white/10 rounded-md font-mono text-[11.5px] text-slate-200 overflow-auto max-h-[380px] whitespace-pre-wrap">' + escapeHtml(art.parsed_content ? JSON.stringify(art.parsed_content, null, 2) : art.content) + '</pre>'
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
      const rb = document.getElementById('wb-retry-approvals');
      if (rb) rb.onclick = actions.refreshApprovals;
    }, 0);

    return (
      '<div class="wb-scroll">' +
      '<div class="mb-3"><h1 class="wb-h1">Human Governance Approvals</h1><p class="wb-subtitle">Review stage outputs, immutable artifact versions, and gate implications.</p></div>' +
      (st.errors && st.errors.approvals ? renderErrorBanner('Failed to load approvals', st.errors.approvals, 'wb-retry-approvals') : '') +
      '<div class="grid grid-cols-1 lg:grid-cols-12 gap-4">' +
      '<section class="wb-section lg:col-span-4 overflow-hidden max-h-[640px] overflow-y-auto"><div class="wb-section-head"><span class="wb-section-title">Approval Queue (' + list.length + ')</span></div>' + queueRows + '</section>' +
      '<section class="wb-section lg:col-span-8 overflow-hidden">' + detailPane + '</section>' +
      '</div></div>'
    );
  }

  function renderArtifactsView(st, actions) {
    const { escapeHtml, statusBadgeHtml, formatRelativeTime, renderSkeletonBlock, renderErrorBanner } = global.TorqAPI;
    const items = st.artifacts || [];
    if (st.loading && st.loading.artifacts && !items.length) {
      return renderSkeletonBlock(0, 6);
    }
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
      : '<tr><td colspan="6" class="text-center py-6 text-slate-500">No artifacts match the active workspace or filter.</td></tr>';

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
        '<pre class="p-3 bg-[#080b12] border border-white/10 rounded font-mono text-[11.5px] text-slate-200 max-h-[380px] overflow-auto whitespace-pre-wrap">' + escapeHtml(detail.parsed_content ? JSON.stringify(detail.parsed_content, null, 2) : detail.content) + '</pre>' +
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
      const rb = document.getElementById('wb-retry-artifacts');
      if (rb) rb.onclick = function () { actions.filterArtifacts(st.artifactSearch || ''); };
    }, 0);

    return (
      '<div class="wb-scroll">' +
      '<div class="flex flex-wrap items-center justify-between gap-2 mb-3">' +
      '<div><h1 class="wb-h1">Artifacts &amp; Lineage</h1><p class="wb-subtitle">Immutable SHA-256 verified artifacts and revision provenance.</p></div>' +
      '<input id="wb-art-search" type="search" value="' + escapeHtml(st.artifactSearch || '') + '" placeholder="Filter by type, stage, agent..." class="wb-input w-64">' +
      '</div>' +
      (st.errors && st.errors.artifacts ? renderErrorBanner('Failed to load artifacts', st.errors.artifacts, 'wb-retry-artifacts') : '') +
      '<section class="wb-section overflow-hidden"><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Type</th><th>Artifact / Ver</th><th>Stage</th><th>Agent</th><th>Governance</th><th>Created</th></tr></thead><tbody>' + rows + '</tbody></table></div></section>' +
      detailPanel +
      lineageSection +
      '</div>'
    );
  }

  function renderExecutionMonitorView(st, actions) {
    const { escapeHtml, statusBadgeHtml, formatRelativeTime, renderSkeletonBlock, renderErrorBanner } = global.TorqAPI;
    const mon = st.monitor;
    if (st.loading && st.loading.monitor && !mon) {
      return renderSkeletonBlock(6, 6);
    }
    if (!mon) {
      return (
        '<div class="wb-scroll">' +
        (st.errors && st.errors.monitor ? renderErrorBanner('Execution monitor unavailable', st.errors.monitor, 'wb-retry-monitor') : renderSkeletonBlock(6, 5)) +
        '</div>'
      );
    }

    const pol = mon.policy || {};
    const util = mon.utilization || {};
    const counts = mon.counts || {};
    const lm = mon.lifecycle_metrics || null;
    const mDefs = mon.metric_definitions || {};
    const sched = mon.scheduler_summary || {};
    const scSum = mon.scope_summary || {};
    const availMap = (lm && lm.field_availability) || {};
    const missMap = (lm && lm.missing_reasons) || {};
    const cards = mon.task_cards || [];
    const leases = mon.leases || [];
    const claims = mon.claims || [];
    const worktrees = mon.worktrees || [];
    const batches = mon.batches || [];
    const conflicts = mon.conflicts || [];
    const failureRecords = mon.failure_records || [];
    const recoveryAttempts = mon.recovery_attempts || [];
    const inventory = mon.work_item_inventory || [];
    const rb = (lm && lm.retries_breakdown) || {};

    function readMetric(rawVal, metricKey) {
      if (!lm) {
        return {
          text: 'Unavailable',
          num: null,
          unavailable: true,
          reason: 'Authoritative backend telemetry unavailable (server restart or newer runtime required).',
        };
      }
      if (rawVal === null || rawVal === undefined || availMap[metricKey] === 'unavailable') {
        return {
          text: 'Unavailable',
          num: null,
          unavailable: true,
          reason: missMap[metricKey] || 'Not tracked in historical execution logs.',
        };
      }
      return { text: String(rawVal), num: Number(rawVal), unavailable: false, reason: '' };
    }

    function phaseCell(lbl, rawVal, valCls, metricKey, sub) {
      const m = readMetric(rawVal, metricKey);
      const defObj = (mDefs && metricKey && mDefs[metricKey]) || null;
      const tipParts = [];
      if (defObj) {
        tipParts.push(defObj.definition);
        if (defObj.source) tipParts.push('Source: ' + defObj.source);
        if (defObj.formula) tipParts.push('Formula: ' + defObj.formula);
        if (defObj.time_window_policy) tipParts.push('Window: ' + defObj.time_window_policy);
      } else {
        tipParts.push(lbl);
      }
      if (m.reason) tipParts.push('Status: ' + m.reason);
      const clsAttr = metricKey
        ? ' data-wb-metric="' + escapeHtml(metricKey) + '" title="' + escapeHtml(tipParts.join('\n')) + '" style="cursor:pointer"'
        : '';
      const effectiveCls = m.unavailable
        ? 'text-slate-500 text-xs font-mono'
        : (valCls || 'text-slate-100');
      return (
        '<div class="wb-metric-cell hover:bg-white/[0.03] transition-colors"' + clsAttr + '>' +
        '<div class="wb-metric-label">' + escapeHtml(lbl) + '</div>' +
        '<div class="wb-metric-value ' + effectiveCls + '">' + escapeHtml(m.text) + '</div>' +
        (sub && !m.unavailable ? '<div class="text-[10px] font-mono text-slate-500 mt-0.5">' + escapeHtml(sub) + '</div>' : '') +
        '</div>'
      );
    }

    const reqSub = lm ? (lm.provider_requests_succeeded + ' ok / ' + lm.provider_requests_failed + ' fail') : '';
    const cmdSub = lm
      ? (lm.commands_passed + ' pass · ' + lm.commands_failed + ' fail' + ((lm.commands_aborted_or_rejected || 0) > 0 ? (' · ' + lm.commands_aborted_or_rejected + ' rej') : ''))
      : '';
    const fb = (lm && lm.failures_breakdown) || {};
    const failSub = lm
      ? (fb.work_item_failures + ' wi · ' + fb.stage_failures + ' stage · ' + fb.agent_execution_failures + ' exec')
      : '';
    const scopeLabelTxt = scSum.scope_label || (st.activeWorkspaceName || 'Active Workspace');
    const winLabelTxt = (scSum.time_window || st.monitorTimeWindow || 'all').toUpperCase();
    const contractVer = mon.contract_version || scSum.contract_version || 'legacy';

    const phaseBreakdown =
      (!lm
        ? renderErrorBanner(
            'Backend metric contract mismatch',
            'The running backend did not supply lifecycle_metrics (v2). Restart torq-studio ui so backend telemetry matches the Workbench UI.',
            'wb-retry-monitor'
          )
        : '') +
      '<div class="mb-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">' +
      '<span>Execution Lifecycle Metrics <span class="text-slate-500">(click any metric for underlying DB records)</span></span>' +
      '<span class="font-mono text-slate-300 bg-white/[0.04] px-2 py-0.5 rounded border border-white/[0.08]">' +
      escapeHtml(scopeLabelTxt) + ' &middot; Window: ' + escapeHtml(winLabelTxt) + ' &middot; Contract ' + escapeHtml(contractVer) +
      '</span>' +
      '</div>' +
      '<div class="wb-metric-strip lg:grid-cols-8 mb-2.5">' +
      phaseCell('Agent Executions', lm ? lm.agent_executions : null, 'text-sky-300', 'agent_executions', lm ? (lm.agent_reasoning_iterations + ' turns') : '') +
      phaseCell('Provider Requests', lm ? lm.provider_requests : null, 'text-violet-300', 'provider_requests', reqSub) +
      phaseCell('Tool Executions', lm ? lm.tool_invocations : null, '', 'tool_invocations', 'read/search') +
      phaseCell('Command Runs', lm ? lm.command_executions : null, 'text-sky-200', 'command_executions', cmdSub) +
      phaseCell('Validations', lm ? lm.validations : null, 'text-emerald-300', 'validations', '') +
      phaseCell('Failures', lm ? lm.failures : null, (lm && lm.failures > 0) ? 'text-red-300' : '', 'failures', failSub) +
      phaseCell('Cancellations', lm ? lm.cancellations : null, '', 'cancellations', '') +
      phaseCell('Re-Executions', lm ? lm.work_item_reexecutions : null, (lm && lm.work_item_reexecutions > 0) ? 'text-amber-200' : '', 'work_item_reexecutions', '') +
      '</div>' +
      '<div class="wb-metric-strip lg:grid-cols-8 mb-3">' +
      phaseCell('Provider Retries', lm ? rb.provider_retry_attempts : null, (rb.provider_retry_attempts || 0) > 0 ? 'text-amber-300' : '', 'provider_retry_attempts', '') +
      phaseCell('Provider Fallbacks', lm ? rb.provider_fallbacks : null, (rb.provider_fallbacks || 0) > 0 ? 'text-amber-300' : '', 'provider_fallbacks', '') +
      phaseCell('Tool Retries', lm ? rb.tool_retries : null, (rb.tool_retries || 0) > 0 ? 'text-amber-300' : '', 'tool_retries', '') +
      phaseCell('Command Retries', lm ? rb.command_retries : null, (rb.command_retries || 0) > 0 ? 'text-amber-300' : '', 'command_retries', '') +
      phaseCell('Correction Cycles', lm ? rb.correction_cycles : null, (rb.correction_cycles || 0) > 0 ? 'text-amber-200' : '', 'correction_cycles', '') +
      phaseCell('Schema Repairs', lm ? rb.structured_output_corrections : null, '', 'structured_output_corrections', '') +
      phaseCell('Stage Auto-Retries', lm ? rb.workflow_stage_retries : null, (rb.workflow_stage_retries || 0) > 0 ? 'text-amber-300' : '', 'workflow_stage_retries', '') +
      phaseCell('Manual Recoveries', lm ? rb.manual_recovery_attempts : null, (rb.manual_recovery_attempts || 0) > 0 ? 'text-sky-200' : '', 'manual_recovery_attempts', lm ? ('req: ' + (rb.manual_recovery_requests || 0)) : '') +
      '</div>';

    const dd = st.monitorDrilldown;
    let drilldownHtml = '';
    if (dd) {
      const ddRows = (dd.records || []).slice(0, 30).map(function (r) {
        const primaryId = r.command_exec_id || r.execution_id || r.event_id || r.stage_id || '—';
        const targetWi = r.work_item_id || r.stage_id || '—';
        const statusVal = r.status || r.event_type || '—';
        const detailTxt = r.message || (r.provider_requests !== undefined ? ('reqs=' + r.provider_requests + ', retries=' + r.provider_retry_attempts + ', fallbacks=' + r.provider_fallbacks + ', tools=' + r.tool_calls_used + ', turns=' + (r.iterations_used || 0)) : ('retries=' + (r.retry_count || 0) + ', manual=' + (r.manual_retry_count || 0)));
        return '<tr><td class="font-mono text-[11px]">' + escapeHtml(primaryId) + '</td><td class="font-mono text-[11px]">' + escapeHtml(targetWi) + '</td><td>' + statusBadgeHtml(statusVal) + '</td><td class="font-mono text-[11px] text-slate-300">' + escapeHtml(detailTxt) + '</td></tr>';
      }).join('') || '<tr><td colspan="4" class="text-center py-3 text-slate-500">' + escapeHtml(dd.missing_reason || 'No underlying records recorded for this metric in current scope.') + '</td></tr>';
      drilldownHtml =
        '<section class="wb-section overflow-hidden mb-4">' +
        '<div class="wb-section-head flex items-center justify-between">' +
        '<span class="wb-section-title">Metric Drill-Down: ' + escapeHtml((dd.definition && dd.definition.label) || dd.metric_key) + ' <span class="font-mono text-[11px] text-slate-400">(' + escapeHtml(dd.total || 0) + ' record(s) &middot; ' + escapeHtml((dd.scope_summary && dd.scope_summary.scope_label) || scopeLabelTxt) + ')</span></span>' +
        '<button type="button" id="wb-mon-dd-close" class="wb-btn text-[11px]">Close</button>' +
        '</div>' +
        (dd.definition && dd.definition.definition ? '<div class="px-3.5 py-1.5 text-[11px] text-slate-400 border-b border-white/[0.05]">' + escapeHtml(dd.definition.definition) + (dd.definition.source ? ' &middot; <span class="font-mono text-slate-500">Source: ' + escapeHtml(dd.definition.source) + '</span>' : '') + '</div>' : '') +
        (dd.availability === 'unavailable' ? '<div class="px-3.5 py-2 text-xs text-amber-200 bg-amber-950/20 border-b border-amber-500/20">' + escapeHtml(dd.missing_reason || 'Historical instrumentation unavailable.') + '</div>' : '') +
        (dd.error ? renderErrorBanner('Drill-down query failed', dd.error, null) : '') +
        (dd.loading ? renderSkeletonBlock(0, 3) : '<div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>ID</th><th>Work Item / Stage</th><th>Status / Type</th><th>Details</th></tr></thead><tbody>' + ddRows + '</tbody></table></div>') +
        '</section>';
    }

    const schedModeLabel = sched.scheduler_mode ? String(sched.scheduler_mode).toUpperCase() : 'UNAVAILABLE';
    const artSum = (lm && lm.artifact_summary) || null;
    const artByApp = (artSum && artSum.by_approval_status) || {};
    const artBreakdownTxt = Object.keys(artByApp).length
      ? Object.keys(artByApp).map(function (k) { return k + ':' + artByApp[k]; }).join(' · ')
      : '';
    const artText = !lm
      ? 'Unavailable'
      : (artSum && (artSum.unique_artifacts || artSum.total_versions)
          ? ((artSum.unique_artifacts || 0) + ' artifacts (' + (artSum.total_versions || 0) + 'v)' + (artBreakdownTxt ? ' · ' + artBreakdownTxt : ''))
          : '0');
    const effCap = pol.effective_max_developers !== undefined ? pol.effective_max_developers : (lm ? 1 : '—');
    const cfgCap = pol.configured_max_developers !== undefined ? pol.configured_max_developers : '—';
    const capBar =
      '<div class="wb-capacity-bar" aria-label="Concurrency Pool Utilization">' +
      '<div class="flex flex-wrap items-center gap-x-5 gap-y-1.5">' +
      '<span class="text-[11px] font-medium text-slate-400" title="' + escapeHtml(sched.mode_reason || '') + '">Scheduler: <span class="font-mono ' + (schedModeLabel === 'UNAVAILABLE' ? 'text-slate-500' : 'text-sky-300') + '">' + escapeHtml(schedModeLabel) + '</span></span>' +
      '<span class="wb-cap-kv"><span class="wb-cap-k">Effective / Policy Cap</span><span class="wb-cap-v">' + escapeHtml(effCap) + ' / ' + escapeHtml(cfgCap) + '</span></span>' +
      '<span class="wb-cap-kv"><span class="wb-cap-k">Active Devs</span><span class="wb-cap-v text-sky-300">' + escapeHtml(util.active_developers || 0) + '</span></span>' +
      '<span class="wb-cap-kv"><span class="wb-cap-k">Peak</span><span class="wb-cap-v">' + escapeHtml(util.peak_concurrent_developers || 0) + '</span></span>' +
      '<span class="wb-cap-kv"><span class="wb-cap-k">Available Slots</span><span class="wb-cap-v text-emerald-300">' + escapeHtml(util.available_developer_slots || 0) + '</span></span>' +
      '<span class="wb-cap-kv"><span class="wb-cap-k">Active Leases</span><span class="wb-cap-v">' + escapeHtml(counts.active_leases || 0) + ' <span class="text-slate-500">(' + escapeHtml(counts.released_leases || 0) + ' rel)</span></span></span>' +
      '<span class="wb-cap-kv"><span class="wb-cap-k">Conflicts</span><span class="wb-cap-v ' + ((counts.conflicts || 0) > 0 ? 'text-red-300' : '') + '">' + escapeHtml(counts.conflicts || 0) + '</span></span>' +
      '<span class="wb-cap-kv cursor-pointer hover:underline" data-wb-metric="artifacts" title="Click to inspect scoped artifacts and immutable versions"><span class="wb-cap-k">Artifacts</span><span class="wb-cap-v ' + (!lm ? 'text-slate-500' : 'text-slate-300') + '">' + escapeHtml(artText) + '</span></span>' +
      '</div></div>';

    const fallbackBanner = util.sequential_fallback_active
      ? '<div class="px-3.5 py-2 mb-3 rounded border border-amber-500/30 bg-amber-950/15 text-xs text-amber-200 flex items-center gap-2"><i class="fa-solid fa-shield-halved text-[11px]"></i><span>' + escapeHtml(sched.mode_reason || ((util.fallback_reasons || []).join('; ') || 'Sequential single-worker dispatch active.')) + '</span></div>'
      : '';

    const taskCardsHtml = cards.length
      ? '<div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3 mb-4">' +
        cards.map(function (c) {
          const qState = c.queue_state || c.status;
          const workerTxt = c.worker_id || (qState === 'queued' ? 'queued for dispatch' : (qState === 'blocked_by_stage' ? 'blocked by failed stage' : (qState === 'waiting_dependency' ? 'waiting dependency' : 'idle')));
          return (
            '<div class="wb-section p-3 space-y-1.5 text-xs">' +
            '<div class="flex items-center justify-between gap-2"><span class="font-mono text-sky-300">' + escapeHtml(c.work_item_id) + '</span>' + statusBadgeHtml(qState) + '</div>' +
            '<div class="font-medium text-white truncate">' + escapeHtml(c.title) + '</div>' +
            '<div class="font-mono text-[11px] text-slate-400">Worker: ' + escapeHtml(workerTxt) + ' &middot; Attempts: ' + escapeHtml(c.attempt_count || 0) + ' &middot; Lease: ' + escapeHtml(c.lease_status || 'none') + (c.lease_generation ? ' (gen ' + c.lease_generation + ')' : '') + '</div>' +
            '<div class="font-mono text-[11px] text-slate-400">Stage: ' + escapeHtml(c.stage_id || '—') + ' (' + escapeHtml(c.stage_status || c.status) + ') &middot; Worktree: ' + escapeHtml(c.worktree_id || 'none') + '</div>' +
            '<div class="font-mono text-[10.5px] text-slate-500">Claims: ' + escapeHtml((c.claim_paths || []).join(', ') || 'none') + ' &middot; Elapsed: ' + escapeHtml(c.elapsed_seconds !== null && c.elapsed_seconds !== undefined ? c.elapsed_seconds + 's' : '—') + '</div>' +
            '</div>'
          );
        }).join('') +
        '</div>'
      : '<div class="wb-empty mb-4">No active or queued worker tasks. Completed: ' + escapeHtml(counts.completed_tasks || 0) + ' &middot; Failed: ' + escapeHtml(counts.failed_tasks || 0) + ' &middot; Blocked (Stage/Dep): ' + escapeHtml((counts.blocked_tasks || 0) + (counts.blocked_by_stage_tasks || 0) + (counts.waiting_dependency_tasks || 0)) + '.</div>';

    const leaseRows = leases.slice(0, 15).map(function (l) {
      return '<tr><td class="font-mono text-[11px]">' + escapeHtml(l.lease_id) + '</td><td class="font-mono text-[11px]">' + escapeHtml(l.work_item_id) + '</td><td class="font-mono text-[11px]">gen ' + escapeHtml(l.lease_generation) + '</td><td>' + statusBadgeHtml(l.status) + '</td><td class="font-mono text-[11px] text-slate-400">' + escapeHtml(formatRelativeTime(l.last_heartbeat_at)) + '</td></tr>';
    }).join('') || '<tr><td colspan="5" class="text-center py-4 text-slate-500">No execution leases recorded.</td></tr>';

    const claimRows = claims.slice(0, 15).map(function (cl) {
      return '<tr><td class="font-mono text-[11px]">' + escapeHtml(cl.work_item_id) + '</td><td class="font-mono text-[11px] text-sky-300">' + escapeHtml((cl.relative_paths || []).join(', ')) + '</td><td class="font-mono text-[11px]">' + escapeHtml(cl.claim_mode) + ' (f' + escapeHtml(cl.fencing_token) + ')</td><td>' + statusBadgeHtml(cl.status) + '</td></tr>';
    }).join('') || '<tr><td colspan="4" class="text-center py-4 text-slate-500">No file ownership claims recorded.</td></tr>';

    const wtRows = worktrees.slice(0, 15).map(function (wt) {
      return '<tr><td class="font-mono text-[11px]">' + escapeHtml(wt.worktree_id) + '</td><td class="font-mono text-[11px]">' + escapeHtml(wt.branch_name) + '</td><td>' + statusBadgeHtml(wt.status) + '</td><td class="font-mono text-[11px] text-slate-500">' + escapeHtml((wt.baseline_commit || '').slice(0, 10)) + '</td></tr>';
    }).join('') || '<tr><td colspan="4" class="text-center py-4 text-slate-500">No isolated worktrees created.</td></tr>';

    const batchSectionTitle = sched.scheduler_mode === 'parallel' ? 'Parallel Waves &amp; Integration Batches' : 'Sequential Scheduler Batches (Chronological)';
    const batchRows = batches.slice(0, 20).map(function (b) {
      const label = b.display_label || ('Wave ' + b.wave_index);
      const modeBadge = b.execution_mode ? (' [' + b.execution_mode + ']') : '';
      return '<tr><td class="font-mono text-[11px]">' + escapeHtml(label) + ' <span class="text-slate-500">' + escapeHtml(b.batch_id) + '</span></td><td class="font-mono text-[11px]">' + escapeHtml((b.work_item_ids || []).join(', ')) + '</td><td class="font-mono text-[11px]">' + escapeHtml(b.peak_concurrency) + escapeHtml(modeBadge) + '</td><td>' + statusBadgeHtml(b.status) + '</td></tr>';
    }).join('') || '<tr><td colspan="4" class="text-center py-4 text-slate-500">No execution batches recorded.</td></tr>';

    const invRows = inventory.slice(0, 30).map(function (wi) {
      const qst = wi.queue_state || wi.status;
      return '<tr><td class="font-mono text-[11px] text-sky-300">' + escapeHtml(wi.work_item_id) + '</td><td class="text-xs text-slate-200">' + escapeHtml(wi.title) + '</td><td class="font-mono text-[11px] text-slate-400">' + escapeHtml(wi.stage_id) + '</td><td class="font-mono text-[11px]">' + escapeHtml(wi.attempt_count || 0) + '</td><td>' + statusBadgeHtml(qst) + '</td></tr>';
    }).join('') || '<tr><td colspan="5" class="text-center py-4 text-slate-500">No work items persisted in ' + escapeHtml(scopeLabelTxt) + ' (window: ' + escapeHtml(winLabelTxt) + ').</td></tr>';

    const conflictRows = conflicts.length
      ? conflicts.map(function (cf) {
          return '<tr><td class="font-mono text-[11px] text-red-300">' + escapeHtml(cf.conflict_type) + '</td><td class="font-mono text-[11px]">' + escapeHtml((cf.affected_paths || []).join(', ')) + '</td><td class="text-xs text-slate-300">' + escapeHtml(cf.details) + '</td><td>' + statusBadgeHtml(cf.resolution_status) + '</td></tr>';
        }).join('')
      : '<tr><td colspan="4" class="text-center py-4 text-slate-500">Zero conflicts detected.</td></tr>';

    const failureRows = failureRecords.length
      ? failureRecords.slice(0, 15).map(function (fr) {
          const prov = fr.provider ? (fr.provider + (fr.model ? ' / ' + fr.model : '')) : 'runtime';
          const humanTag = fr.requires_human_intervention ? '<span class="ml-1.5 text-[10px] text-amber-300">Human Gate</span>' : '';
          return (
            '<tr>' +
            '<td class="font-mono text-[11px] text-red-300">' + escapeHtml(fr.error_code) + '<div class="text-[10px] text-slate-500">' + escapeHtml(fr.category) + ' &middot; ' + escapeHtml(prov) + '</div></td>' +
            '<td class="text-xs text-slate-200 max-w-md">' + escapeHtml(fr.summary) + '<details class="mt-1"><summary class="cursor-pointer text-[10.5px] text-slate-500 hover:text-slate-300">Diagnostics</summary><pre class="mt-1 p-2 rounded bg-black/30 font-mono text-[10.5px] text-slate-300 overflow-x-auto">' + escapeHtml(JSON.stringify(fr.safe_diagnostics || {}, null, 2)) + '</pre></details></td>' +
            '<td class="font-mono text-[11px] text-sky-300">' + escapeHtml(fr.recommended_action) + humanTag + '</td>' +
            '<td>' + statusBadgeHtml(fr.severity) + '</td>' +
            '</tr>'
          );
        }).join('')
      : '<tr><td colspan="4" class="text-center py-4 text-slate-500">No classified failures recorded.</td></tr>';

    const recoveryRows = recoveryAttempts.length
      ? recoveryAttempts.slice(0, 15).map(function (ra) {
          const provRoute = (ra.requested_provider || ra.actual_provider)
            ? (escapeHtml(ra.requested_provider || '—') + ' &rarr; ' + escapeHtml(ra.actual_provider || '—'))
            : 'n/a';
          return (
            '<tr>' +
            '<td class="font-mono text-[11px]">' + escapeHtml(ra.action) + ' <span class="text-slate-500">(# ' + escapeHtml(ra.attempt_order) + ')</span></td>' +
            '<td>' + statusBadgeHtml(ra.status) + '</td>' +
            '<td class="font-mono text-[11px] text-slate-300">' + provRoute + '</td>' +
            '<td class="text-xs text-slate-300">' + escapeHtml(ra.verification_result || ra.eligibility_reason || '—') + '</td>' +
            '</tr>'
          );
        }).join('')
      : '<tr><td colspan="4" class="text-center py-4 text-slate-500">No autonomous recovery attempts recorded.</td></tr>';

    setTimeout(function () {
      const refBtn = document.getElementById('wb-mon-refresh');
      if (refBtn) refBtn.onclick = actions.refreshMonitor;
      const rb = document.getElementById('wb-retry-monitor');
      if (rb) rb.onclick = actions.refreshMonitor;
      const scSel = document.getElementById('wb-mon-scope');
      if (scSel && actions.setMonitorScope) scSel.onchange = function () { actions.setMonitorScope(scSel.value); };
      const twSel = document.getElementById('wb-mon-window');
      if (twSel && actions.setMonitorTimeWindow) twSel.onchange = function () { actions.setMonitorTimeWindow(twSel.value); };
      const ddClose = document.getElementById('wb-mon-dd-close');
      if (ddClose && actions.closeMonitorDrilldown) ddClose.onclick = actions.closeMonitorDrilldown;
      document.querySelectorAll('[data-wb-metric]').forEach(function (el) {
        el.onclick = function () {
          const key = el.getAttribute('data-wb-metric');
          if (key && actions.openMonitorDrilldown) actions.openMonitorDrilldown(key);
        };
      });
    }, 0);

    const curScopeOpt = st.monitorScope || 'auto';
    const curWinOpt = st.monitorTimeWindow || 'all';
    function opt(val, label, cur) {
      return '<option value="' + val + '"' + (cur === val ? ' selected' : '') + '>' + escapeHtml(label) + '</option>';
    }

    return (
      '<div class="wb-scroll">' +
      '<div class="flex flex-wrap items-center justify-between gap-2 mb-3">' +
      '<div><h1 class="wb-h1">Execution &amp; Concurrency Monitor</h1><p class="wb-subtitle">Backend-authoritative execution, HTTP requests, separated retry breakdown, commands, leases, and work-item lifecycle.</p></div>' +
      '<div class="flex flex-wrap items-center gap-2">' +
      '<select id="wb-mon-scope" aria-label="Monitor Scope" class="wb-select text-xs py-1">' +
      opt('auto', 'Auto (Selected Context)', curScopeOpt) +
      opt('workflow', 'Selected Workflow', curScopeOpt) +
      opt('project', 'Selected Project', curScopeOpt) +
      opt('workspace', 'Active Workspace', curScopeOpt) +
      opt('all', 'All Workspaces', curScopeOpt) +
      '</select>' +
      '<select id="wb-mon-window" aria-label="Monitor Time Window" class="wb-select text-xs py-1">' +
      opt('all', 'All Time', curWinOpt) +
      opt('1h', 'Last 1h', curWinOpt) +
      opt('24h', 'Last 24h', curWinOpt) +
      opt('7d', 'Last 7d', curWinOpt) +
      opt('30d', 'Last 30d', curWinOpt) +
      '</select>' +
      '<button type="button" id="wb-mon-refresh" class="wb-btn"><i class="fa-solid fa-arrows-rotate text-[11px]"></i>Refresh</button>' +
      '</div>' +
      '</div>' +
      (st.errors && st.errors.monitor ? renderErrorBanner('Execution monitor warning', st.errors.monitor, 'wb-retry-monitor') : '') +
      phaseBreakdown +
      drilldownHtml +
      capBar +
      fallbackBanner +
      taskCardsHtml +
      '<section class="wb-section overflow-hidden mb-4"><div class="wb-section-head"><span class="wb-section-title">Work Item Queue &amp; Lifecycle States</span></div><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Work Item</th><th>Task</th><th>Stage</th><th>Attempts</th><th>Queue State</th></tr></thead><tbody>' + invRows + '</tbody></table></div></section>' +
      '<div class="grid grid-cols-1 lg:grid-cols-2 gap-4 mb-4">' +
      '<section class="wb-section overflow-hidden"><div class="wb-section-head"><span class="wb-section-title">Execution Leases &amp; Heartbeats</span></div><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Lease</th><th>Work Item</th><th>Fencing</th><th>Status</th><th>Heartbeat</th></tr></thead><tbody>' + leaseRows + '</tbody></table></div></section>' +
      '<section class="wb-section overflow-hidden"><div class="wb-section-head"><span class="wb-section-title">File Ownership Claims</span></div><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Work Item</th><th>Paths</th><th>Mode / Fence</th><th>Status</th></tr></thead><tbody>' + claimRows + '</tbody></table></div></section>' +
      '<section class="wb-section overflow-hidden"><div class="wb-section-head"><span class="wb-section-title">Isolated Git Worktrees</span></div><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Worktree</th><th>Branch</th><th>Status</th><th>Baseline</th></tr></thead><tbody>' + wtRows + '</tbody></table></div></section>' +
      '<section class="wb-section overflow-hidden"><div class="wb-section-head"><span class="wb-section-title">' + batchSectionTitle + '</span></div><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Batch / Attempt</th><th>Tasks</th><th>Peak / Mode</th><th>Status</th></tr></thead><tbody>' + batchRows + '</tbody></table></div></section>' +
      '</div>' +
      '<section class="wb-section overflow-hidden mb-4"><div class="wb-section-head"><span class="wb-section-title">Conflict Monitor</span></div><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Conflict Type</th><th>Affected Paths</th><th>Details</th><th>Resolution</th></tr></thead><tbody>' + conflictRows + '</tbody></table></div></section>' +
      '<div class="grid grid-cols-1 lg:grid-cols-2 gap-4">' +
      '<section class="wb-section overflow-hidden"><div class="wb-section-head"><span class="wb-section-title">Classified Failure Intelligence</span></div><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Code / Domain</th><th>Summary &amp; Safe Diagnostics</th><th>Action</th><th>Severity</th></tr></thead><tbody>' + failureRows + '</tbody></table></div></section>' +
      '<section class="wb-section overflow-hidden"><div class="wb-section-head"><span class="wb-section-title">Self-Healing Recovery History</span></div><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Strategy / Attempt</th><th>Outcome</th><th>Provider Route</th><th>Verification / Reason</th></tr></thead><tbody>' + recoveryRows + '</tbody></table></div></section>' +
      '</div>' +
      '</div>'
    );
  }

  function _tlCategory(eventType) {
    const t = String(eventType || '').toLowerCase();
    if (t.includes('failed') || t.includes('error') || t.includes('rejected') || t.includes('conflict')) return 'failure';
    if (t.includes('recover') || t.includes('retry')) return 'recovery';
    if (t.includes('approval') || t.includes('gate')) return 'approval';
    if (t.includes('provider') || t.includes('model')) return 'provider';
    if (t.includes('agent') || t.includes('execution') || t.includes('tool') || t.includes('worker')) return 'agent';
    if (t.includes('workflow') || t.includes('stage') || t.includes('project')) return 'workflow';
    return 'system';
  }

  function renderTimelineView(st, actions) {
    const { escapeHtml, formatRelativeTime, renderSkeletonBlock, renderErrorBanner } = global.TorqAPI;
    const allEvents = st.events || [];
    if (st.loading && st.loading.timeline && !allEvents.length) {
      return renderSkeletonBlock(0, 6);
    }

    const evFilter = st.eventTypeFilter || 'all';
    const events = allEvents.filter(function (ev) {
      if (evFilter === 'all') return true;
      return String(ev.event_type || '').toLowerCase().indexOf(evFilter) !== -1;
    });

    const rows = events.length
      ? '<section class="wb-section overflow-hidden divide-y divide-white/[0.05]">' +
        events.map(function (ev) {
          const cat = _tlCategory(ev.event_type);
          return (
            '<details class="group">' +
            '<summary class="px-3.5 py-2.5 cursor-pointer flex flex-wrap items-center justify-between gap-2 text-xs hover:bg-white/[0.025]">' +
            '<div class="flex items-start gap-2.5 min-w-0">' +
            '<span class="wb-tl-dot ' + cat + '" title="' + cat + '"></span>' +
            '<div class="flex flex-wrap items-center gap-2 min-w-0">' +
            '<span class="font-mono text-[11px] text-sky-300">' + escapeHtml(ev.event_type) + '</span>' +
            '<span class="text-slate-200 truncate">' + escapeHtml(ev.message) + '</span>' +
            '</div></div>' +
            '<div class="flex items-center gap-2.5 font-mono text-[10.5px] text-slate-500 shrink-0">' +
            '<span>' + escapeHtml(ev.workflow_id || ev.project_id || 'studio') + '</span>' +
            '<span>' + escapeHtml(ev.actor_id) + '</span>' +
            '<span>' + escapeHtml(formatRelativeTime(ev.timestamp)) + '</span>' +
            '</div></summary>' +
            '<pre class="px-3.5 py-2.5 border-t border-white/[0.05] bg-black/30 font-mono text-[11px] text-slate-300 overflow-x-auto">' + escapeHtml(JSON.stringify(ev.safe_metadata || {}, null, 2)) + '</pre>' +
            '</details>'
          );
        }).join('') +
        '</section>'
      : '<div class="wb-empty">No workflow lifecycle events recorded for this workspace filter yet.</div>';

    setTimeout(function () {
      const rBtn = document.getElementById('wb-tl-refresh');
      if (rBtn) rBtn.onclick = actions.refreshTimeline;
      const fSel = document.getElementById('wb-tl-filter');
      if (fSel) fSel.onchange = function () { actions.setEventTypeFilter(fSel.value); };
      const rb = document.getElementById('wb-retry-timeline');
      if (rb) rb.onclick = actions.refreshTimeline;
    }, 0);

    return (
      '<div class="wb-scroll">' +
      '<div class="flex flex-wrap items-center justify-between gap-2 mb-3">' +
      '<div><h1 class="wb-h1">Activity Timeline</h1><p class="wb-subtitle">Workspace-bound workflow lifecycle, agent, approval &amp; recovery events &middot; Stream: <span class="font-mono text-sky-300">' + escapeHtml(st.sseStatus) + '</span></p></div>' +
      '<div class="flex items-center gap-2">' +
      '<select id="wb-tl-filter" aria-label="Filter event types" class="wb-select text-xs">' +
      '<option value="all"' + (evFilter === 'all' ? ' selected' : '') + '>All Events</option>' +
      '<option value="workflow"' + (evFilter === 'workflow' ? ' selected' : '') + '>Workflow</option>' +
      '<option value="stage"' + (evFilter === 'stage' ? ' selected' : '') + '>Stage</option>' +
      '<option value="approval"' + (evFilter === 'approval' ? ' selected' : '') + '>Approvals</option>' +
      '<option value="artifact"' + (evFilter === 'artifact' ? ' selected' : '') + '>Artifacts</option>' +
      '<option value="failure."' + (evFilter === 'failure.' ? ' selected' : '') + '>Classified Failures</option>' +
      '<option value="recovery."' + (evFilter === 'recovery.' ? ' selected' : '') + '>Self-Healing Recovery</option>' +
      '<option value="failed"' + (evFilter === 'failed' ? ' selected' : '') + '>All Failed</option>' +
      '</select>' +
      '<button type="button" id="wb-tl-refresh" class="wb-btn"><i class="fa-solid fa-arrows-rotate text-[11px]"></i>Refresh</button>' +
      '</div></div>' +
      (st.errors && st.errors.timeline ? renderErrorBanner('Failed to load timeline', st.errors.timeline, 'wb-retry-timeline') : '') +
      rows +
      '</div>'
    );
  }

  function renderSettingsView(st, actions) {
    const { escapeHtml, renderSkeletonBlock, renderErrorBanner } = global.TorqAPI;
    const settingsData = st.settingsData;
    if (st.loading && st.loading.settings && !settingsData) {
      return renderSkeletonBlock(0, 6);
    }

    const cfg = (settingsData && settingsData.settings) || {};
    const providers = (settingsData && settingsData.providers) || [];
    const lastTest = (settingsData && settingsData.lastProviderTest) || null;
    const docker = (settingsData && settingsData.docker) || {};

    const providerRows = providers.map(function (p) {
      const stLabel = p.status_label || (p.configured ? 'Configured' : 'Not Configured');
      const stClass = stLabel === 'Reachable'
        ? 'wb-badge-success'
        : (stLabel === 'Offline' || stLabel === 'Invalid Credentials' || stLabel === 'Model Missing' || stLabel === 'Model Unavailable'
            ? 'wb-badge-danger'
            : (stLabel === 'Not Configured' || stLabel.indexOf('Disabled') === 0 || stLabel === 'Rate Limited' || stLabel === 'Quota Exhausted'
                ? 'wb-badge-warning'
                : 'wb-badge-info'));
      const installedTxt = Array.isArray(p.installed_models) && p.installed_models.length
        ? ' · installed: ' + p.installed_models.join(', ')
        : '';
      const q = p.last_quota;
      const quotaTxt = q
        ? 'HTTP ' + (q.http_status || '—') + (q.rate_limit && q.rate_limit['x-ratelimit-remaining-tokens'] ? ' · rem tok: ' + q.rate_limit['x-ratelimit-remaining-tokens'] : '')
        : 'unobserved';
      return (
        '<tr>' +
        '<td class="font-mono text-xs text-white">' + escapeHtml(p.priority_rank) + '. ' + escapeHtml(p.provider) + (p.is_primary ? ' <span class="wb-badge wb-badge-success ml-1">Primary</span>' : '') + '</td>' +
        '<td class="font-mono text-[11px] text-sky-300">' + escapeHtml(p.active_model) + (p.fallback_model ? '<div class="text-[10px] text-slate-500">alt: ' + escapeHtml(p.fallback_model) + '</div>' : '') + '</td>' +
        '<td class="text-xs"><span class="wb-badge ' + stClass + '">' + escapeHtml(stLabel) + '</span> <span class="font-mono text-[10.5px] text-slate-400">' + escapeHtml(p.credential_status + installedTxt) + '</span></td>' +
        '<td class="font-mono text-[11px]">' + escapeHtml(p.timeout_seconds) + 's<div class="text-[10px] text-slate-500">' + escapeHtml(quotaTxt) + '</div></td>' +
        '<td class="text-right space-x-1">' +
        '<button type="button" data-test-provider="' + escapeHtml(p.provider) + '" class="wb-btn py-1 px-2 text-[11px]">Test Provider</button>' +
        '</td></tr>'
      );
    }).join('');

    const budgetSummary = [
      ['Concurrency Enabled', String(Boolean(cfg.concurrency_enabled))],
      ['Max Concurrent Developers', String(cfg.max_concurrent_developers || '—')],
      ['Max Concurrent Agents', String(cfg.max_concurrent_agents || '—')],
      ['Workflow Stage Timeout', (cfg.workflow_stage_timeout_seconds || '—') + 's'],
      ['Agent Execution Timeout', (cfg.agent_execution_timeout_seconds || '—') + 's'],
      ['Artifact Storage Relpath', String(cfg.artifact_storage_relpath || '.torq/artifacts')],
      ['Workflow Startup Recovery', cfg.enable_workflow_recovery ? 'Enabled' : 'Disabled'],
      ['Docker Sandbox Status', docker.available ? 'Available' : (docker.status || 'Offline')],
    ].map(function (pair) {
      return (
        '<div class="wb-metric-cell">' +
        '<div class="wb-metric-label">' + escapeHtml(pair[0]) + '</div>' +
        '<div class="text-xs font-mono text-slate-100 mt-1">' + escapeHtml(pair[1]) + '</div>' +
        '</div>'
      );
    }).join('');

    const cfgRows = Object.keys(cfg).sort().map(function (k) {
      return '<tr><td class="font-mono text-[11px] text-sky-300">' + escapeHtml(k) + '</td><td class="font-mono text-[11px] text-slate-200">' + escapeHtml(JSON.stringify(cfg[k])) + '</td></tr>';
    }).join('');

    const testBanner = lastTest
      ? '<div class="wb-section p-3 border ' + (lastTest.ok ? 'border-emerald-500/40 bg-emerald-950/20' : 'border-amber-500/40 bg-amber-950/20') + ' text-xs font-mono">' +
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
      const rb = document.getElementById('wb-retry-settings');
      if (rb) rb.onclick = actions.refreshSettings;
    }, 0);

    const curOrder = Array.isArray(cfg.model_provider_order) ? cfg.model_provider_order : ['groq', 'gemini', 'ollama'];
    const curPrimary = curOrder[0] || 'groq';

    return (
      '<div class="wb-scroll space-y-4">' +
      '<div class="flex flex-wrap items-center justify-between gap-2">' +
      '<div><h1 class="wb-h1">Settings &amp; Provider Routing</h1><p class="wb-subtitle">Inference cascade, concurrency guardrails, and sandbox diagnostics.</p></div>' +
      '<div class="flex flex-wrap items-center gap-2">' +
      '<label for="wb-settings-primary-provider" class="text-xs text-slate-300 font-mono">Primary:</label>' +
      '<select id="wb-settings-primary-provider" class="wb-select text-xs font-mono">' +
      '<option value="groq"' + (curPrimary === 'groq' ? ' selected' : '') + '>groq (default)</option>' +
      '<option value="gemini"' + (curPrimary === 'gemini' ? ' selected' : '') + '>gemini (secondary)</option>' +
      '<option value="ollama"' + (curPrimary === 'ollama' ? ' selected' : '') + '>ollama (local offline)</option>' +
      '</select>' +
      '<button type="button" id="wb-settings-recover" class="wb-btn"><i class="fa-solid fa-rotate text-[11px]"></i>Recovery Check</button>' +
      '<button type="button" id="wb-settings-legacy-diag" class="wb-btn">Provider Diagnostics</button>' +
      '</div></div>' +
      (st.errors && st.errors.settings ? renderErrorBanner('Failed to load settings', st.errors.settings, 'wb-retry-settings') : '') +
      testBanner +
      '<section class="wb-section overflow-hidden"><div class="wb-section-head"><span class="wb-section-title">Inference Cascade &amp; Provider Readiness</span><span class="text-[11px] font-mono text-slate-500">Secrets Masked</span></div><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Provider</th><th>Model</th><th>Readiness</th><th>Timeout</th><th class="text-right">Action</th></tr></thead><tbody>' + providerRows + '</tbody></table></div></section>' +
      '<section><div class="mb-2 text-xs font-medium text-slate-300">Execution &amp; Sandbox Guardrails</div><div class="wb-metric-strip md:grid-cols-4" style="grid-template-columns: repeat(4, minmax(0, 1fr))">' + budgetSummary + '</div></section>' +
      '<details class="wb-section overflow-hidden"><summary class="wb-section-head cursor-pointer hover:bg-white/[0.02]"><span class="wb-section-title">Advanced StudioSettings Reference (Read-Only · Redacted)</span><span class="text-[11px] font-mono text-slate-400">' + Object.keys(cfg).length + ' keys</span></summary><div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Key</th><th>Value</th></tr></thead><tbody>' + cfgRows + '</tbody></table></div></details>' +
      '<div class="wb-capacity-bar text-[11px] font-mono text-slate-400">' +
      '<div class="flex flex-wrap items-center gap-4">' +
      '<span><strong class="text-slate-200">Ctrl+K / Cmd+K</strong> Global Search</span>' +
      '<span><strong class="text-slate-200">Ctrl+B</strong> Toggle Rail</span>' +
      '<span><strong class="text-slate-200">Alt+1..9</strong> Switch Views</span>' +
      '<span><strong class="text-slate-200">Esc</strong> Dismiss Dialog</span>' +
      '</div></div>' +
      '</div>'
    );
  }

  function renderExecutionDetailDrawer(st, actions) {
    const { escapeHtml, statusBadgeHtml, formatDurationMs, renderSkeletonBlock, renderErrorBanner } = global.TorqAPI;
    const insp = st.executionInspector;
    if (!insp || !insp.open) return '';

    const ex = insp.data;
    const tlFilter = insp.timelineFilter || 'all';
    let bodyHtml = '';

    if (insp.loading && !ex) {
      bodyHtml = renderSkeletonBlock(4, 6);
    } else if (insp.error && !ex) {
      const errSt = Number(insp.errorStatus || 0);
      const errTitle = errSt === 404
        ? 'Execution record not found (HTTP 404)'
        : (errSt === 403
            ? 'Access denied for workspace/workflow scope (HTTP 403)'
            : (errSt === 409
                ? 'Conflicting workflow context (HTTP 409)'
                : 'Failed to load execution details'));
      const errHint = errSt === 404
        ? 'If this execution exists in studio.db, verify the running torq-studio ui backend includes /api/studio/executions/{execution_id} (restart torq-studio ui if stale).'
        : 'Retry only reloads this read-only execution record without modifying workflow state.';
      bodyHtml =
        renderErrorBanner(errTitle, insp.error, 'wb-exec-drawer-retry') +
        '<div class="wb-empty mt-3">' + escapeHtml(errHint) + '</div>';
    } else if (!ex) {
      bodyHtml = '<div class="wb-empty">No persisted execution details available.</div>';
    } else {
      const reqStr = (ex.requested_provider || 'telemetry_unavailable') + ' / ' + (ex.requested_model || '—');
      const actStr = (ex.actual_provider || '—') + ' / ' + (ex.actual_model || '—');
      const tok = ex.tokens || {};
      const tokTxt = tok.available
        ? ('in: ' + (tok.prompt_tokens !== null && tok.prompt_tokens !== undefined ? tok.prompt_tokens : '—') +
           ' · out: ' + (tok.completion_tokens !== null && tok.completion_tokens !== undefined ? tok.completion_tokens : '—') +
           ' · total: ' + (tok.total_tokens !== null && tok.total_tokens !== undefined ? tok.total_tokens : '—'))
        : 'Unavailable';
      const bud = ex.budget_consumption || {};
      const budObj = bud.available && bud.budgets ? bud.budgets : null;
      const budSummary = budObj
        ? Object.keys(budObj).map(function (k) { return k + '=' + budObj[k]; }).join(' · ')
        : 'Unavailable';

      const trace = ex.traceability || {};
      const wiInfo = trace.work_item || null;
      const inArts = trace.input_artifacts || [];
      const outArts = trace.output_artifacts || [];
      const failRecs = trace.failure_records || [];
      const fhList = ex.failover_history || [];
      const toolInfo = ex.tool_call_history || {};
      const toolEvs = toolInfo.events || [];
      const cmdRows = ex.command_history || [];
      const valEvs = ex.validation_attempts || [];
      const corEvs = ex.correction_attempts || [];
      const tlAll = ex.timeline || [];
      const tlFiltered = tlFilter === 'all'
        ? tlAll
        : tlAll.filter(function (item) { return item.category === tlFilter; });

      function kv(k, v, cls, titleAttr) {
        return (
          '<div class="p-2 rounded border border-white/[0.06] bg-white/[0.02]"' + (titleAttr ? ' title="' + escapeHtml(titleAttr) + '"' : '') + '>' +
          '<div class="text-[10px] uppercase tracking-wide text-slate-500">' + escapeHtml(k) + '</div>' +
          '<div class="font-mono text-[11px] mt-0.5 break-words ' + (cls || 'text-slate-200') + '">' + escapeHtml(v) + '</div>' +
          '</div>'
        );
      }

      const fhRowsHtml = fhList.length
        ? fhList.map(function (att) {
            return (
              '<tr>' +
              '<td class="font-mono text-[10.5px]">' + escapeHtml(att.attempt_order || '—') + '</td>' +
              '<td class="font-mono text-[10.5px]">' + escapeHtml((att.provider || '—') + '/' + (att.model || '—')) + '</td>' +
              '<td>' + statusBadgeHtml(att.status || 'unknown') + '</td>' +
              '<td class="font-mono text-[10.5px] text-slate-400">' + escapeHtml(att.error_category || att.error_type || '—') + '</td>' +
              '<td class="font-mono text-[10.5px]">' + escapeHtml(att.http_status !== null && att.http_status !== undefined ? att.http_status : '—') + '</td>' +
              '<td class="font-mono text-[10.5px]">' + escapeHtml(att.duration_ms !== null && att.duration_ms !== undefined ? Math.round(att.duration_ms) + 'ms' : '—') + '</td>' +
              '</tr>'
            );
          }).join('')
        : '<tr><td colspan="6" class="text-center py-3 text-slate-500">No provider attempt history persisted.</td></tr>';

      const cmdRowsHtml = cmdRows.length
        ? cmdRows.map(function (c) {
            return (
              '<tr>' +
              '<td class="font-mono text-[10.5px] text-sky-300">' + escapeHtml(c.command_exec_id || c.command_id || '—') + '</td>' +
              '<td class="font-mono text-[10.5px]">' + escapeHtml(c.executable || '—') + '</td>' +
              '<td>' + statusBadgeHtml(c.status || 'unknown') + '</td>' +
              '<td class="font-mono text-[10.5px]">' + escapeHtml(c.exit_code !== null && c.exit_code !== undefined ? c.exit_code : '—') + '</td>' +
              '<td class="font-mono text-[10.5px]">' + escapeHtml(c.duration_ms !== null && c.duration_ms !== undefined ? Math.round(c.duration_ms) + 'ms' : '—') + '</td>' +
              '</tr>'
            );
          }).join('')
        : '<tr><td colspan="5" class="text-center py-3 text-slate-500">No sandbox command executions recorded for this execution.</td></tr>';

      const tlCats = [
        ['all', 'All (' + tlAll.length + ')'],
        ['started', 'Start'],
        ['command', 'Command'],
        ['validation', 'Validation'],
        ['patch', 'Patch'],
        ['retry_fallback', 'Retry/Fallback'],
        ['completed_failed', 'End'],
      ];
      const tlFilterBtns = tlCats.map(function (pair) {
        const active = tlFilter === pair[0];
        return '<button type="button" data-exec-tl-filter="' + pair[0] + '" class="wb-tab text-[10.5px] py-0.5 px-2 ' + (active ? 'active' : '') + '">' + escapeHtml(pair[1]) + '</button>';
      }).join('');

      const tlRowsHtml = tlFiltered.length
        ? tlFiltered.map(function (ev) {
            const metaLineParts = [];
            if (ev.event_id) metaLineParts.push(ev.event_id);
            if (ev.correlation_id) metaLineParts.push('corr:' + ev.correlation_id);
            return (
              '<div class="py-1.5 border-b border-white/5 flex items-start justify-between gap-2 text-[11px]">' +
              '<div class="min-w-0">' +
              '<div class="flex flex-wrap items-center gap-1.5">' +
              '<span class="wb-badge wb-badge-muted text-[9.5px]">' + escapeHtml(ev.category || 'lifecycle') + '</span>' +
              '<span class="font-mono text-sky-300">' + escapeHtml(ev.event_type) + '</span>' +
              '<span class="font-mono text-[10px] text-slate-500">' + escapeHtml(ev.actor_id || '') + '</span>' +
              '</div>' +
              (ev.message ? '<div class="text-slate-300 text-[11px] mt-0.5 break-words">' + escapeHtml(ev.message) + '</div>' : '') +
              (metaLineParts.length ? '<div class="font-mono text-[9.5px] text-slate-500 mt-0.5">' + escapeHtml(metaLineParts.join(' · ')) + '</div>' : '') +
              '</div>' +
              '<span class="font-mono text-[10px] text-slate-500 whitespace-nowrap shrink-0">' + escapeHtml(ev.timestamp || '—') + '</span>' +
              '</div>'
            );
          }).join('')
        : '<div class="text-xs text-slate-500 py-3">No persisted events match this filter for this execution.</div>';

      const chgList = ex.changesets || [];
      const chgHtml = chgList.length
        ? '<div class="p-2.5 border-t border-white/5 space-y-1.5">' +
          '<div class="text-[10.5px] uppercase tracking-wide text-slate-400">Changesets (' + chgList.length + ')</div>' +
          chgList.map(function (ch) {
            return (
              '<div class="flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono">' +
              '<button type="button" data-exec-open-art="' + escapeHtml(ch.artifact_id) + '" data-exec-open-ver="' + escapeHtml(ch.version || 1) + '" class="wb-exec-link text-[11px]">' +
              escapeHtml(ch.artifact_id + ' v' + (ch.version || 1)) + '</button>' +
              '<span class="text-slate-400">' + escapeHtml((ch.changed_files || []).join(', ') || 'no file list') + '</span>' +
              statusBadgeHtml(ch.validation_status || ch.approval_status || 'pending') +
              '</div>'
            );
          }).join('') +
          '</div>'
        : '';

      const provResolveNote = ex.resolved_from === 'provider_attempt' && ex.requested_identifier
        ? '<div class="p-2.5 rounded border border-sky-500/30 bg-sky-950/20 font-mono text-[11px] text-sky-200">' +
          'Resolved provider request <span class="text-white">' + escapeHtml(ex.requested_identifier) + '</span> &rarr; parent agent execution <span class="text-white">' + escapeHtml(ex.execution_id) + '</span>.' +
          '</div>'
        : '';

      const schemaRepairsVal = ex.schema_repairs_count !== null && ex.schema_repairs_count !== undefined
        ? String(ex.schema_repairs_count)
        : 'Unavailable';

      bodyHtml =
        '<div class="space-y-4">' +
        provResolveNote +
        (ex.error_summary || ex.cancellation_reason
          ? '<div class="p-3 rounded border border-red-500/35 bg-red-950/20 text-xs space-y-1">' +
            (ex.error_summary ? '<div class="font-mono text-red-200 break-words"><strong>Error (' + escapeHtml(ex.error_category || ex.status) + '):</strong> ' + escapeHtml(ex.error_summary) + '</div>' : '') +
            (ex.cancellation_reason ? '<div class="font-mono text-amber-200 break-words"><strong>Cancellation:</strong> ' + escapeHtml(ex.cancellation_reason) + '</div>' : '') +
            '</div>'
          : '') +
        '<div class="grid grid-cols-2 sm:grid-cols-3 gap-2">' +
        kv('Workflow / Project', (ex.workflow_id || '—') + (ex.project_name ? (' · ' + ex.project_name) : ''), 'text-sky-300') +
        kv('Stage', (ex.stage_name || ex.stage_id || '—'), '') +
        kv('Work Item', (wiInfo ? (wiInfo.work_item_id + ' (' + (wiInfo.status || '') + ')') : (ex.work_item_id || '—')), '') +
        kv('Agent Identity', ex.agent_id || '—', 'text-violet-300') +
        kv('Started At', ex.started_at || '—', '') +
        kv('Completed At', ex.completed_at || '—', '') +
        kv('Duration', ex.duration_ms !== null && ex.duration_ms !== undefined ? formatDurationMs(ex.duration_ms) + ' (' + Math.round(ex.duration_ms) + 'ms)' : '—', '') +
        kv('Iterations Used', String(ex.iterations_used || 0), 'text-sky-200') +
        kv('Tool Calls Used', String(ex.tool_calls_used || 0), '') +
        kv('Requested Provider', reqStr, '') +
        kv('Actual Provider', actStr, 'text-emerald-300') +
        kv('Provider Calls', ex.provider_requests + ' total (' + ex.provider_requests_succeeded + ' ok · ' + ex.provider_retry_attempts + ' retry · ' + ex.provider_fallbacks + ' fallback)', '') +
        kv('Tokens (In/Out/Total)', tokTxt, tok.available ? '' : 'text-slate-500', tok.missing_reason || '') +
        kv('Budget Consumption', budSummary, budObj ? '' : 'text-slate-500', bud.missing_reason || '') +
        kv('Validation & Repairs', (ex.validation_status || 'not_run') + ' · schema repairs: ' + schemaRepairsVal, '') +
        '</div>' +

        '<section class="wb-section p-3 space-y-2">' +
        '<div class="text-[11px] font-semibold uppercase tracking-wide text-slate-300">Traceability</div>' +
        '<div class="flex flex-wrap items-center gap-1.5 text-xs">' +
        (wiInfo ? '<button type="button" id="wb-exec-trace-wi" class="wb-btn text-[11px] py-1 px-2"><i class="fa-solid fa-list-check text-[10px]"></i>Work Item: ' + escapeHtml(wiInfo.work_item_id) + ' (' + escapeHtml(wiInfo.attempt_count || 1) + ' attempts)</button>' : '') +
        '<button type="button" id="wb-exec-trace-prov" class="wb-btn text-[11px] py-1 px-2"><i class="fa-solid fa-network-wired text-[10px]"></i>Provider Requests (' + escapeHtml(trace.provider_requests_count || ex.provider_requests || 0) + ')</button>' +
        inArts.map(function (a) {
          return '<button type="button" data-exec-open-art="' + escapeHtml(a.artifact_id) + '" data-exec-open-ver="' + escapeHtml(a.version || 1) + '" class="wb-btn text-[11px] py-1 px-2">In: ' + escapeHtml(a.artifact_type + ' v' + (a.version || 1)) + '</button>';
        }).join('') +
        outArts.map(function (a) {
          return '<button type="button" data-exec-open-art="' + escapeHtml(a.artifact_id) + '" data-exec-open-ver="' + escapeHtml(a.version || 1) + '" class="wb-btn wb-btn-primary text-[11px] py-1 px-2">Out: ' + escapeHtml(a.artifact_type + ' v' + (a.version || 1)) + '</button>';
        }).join('') +
        '</div>' +
        (!inArts.length && !outArts.length ? '<div class="text-[11px] text-slate-500">No linked artifacts persisted for this execution.</div>' : '') +
        (failRecs.length
          ? '<div class="mt-2 space-y-1">' + failRecs.map(function (fr) {
              return '<div class="p-2 rounded border border-red-500/30 bg-red-950/15 font-mono text-[10.5px] text-red-200"><strong>' + escapeHtml(fr.error_code) + ':</strong> ' + escapeHtml(fr.summary) + ' &middot; Action: ' + escapeHtml(fr.recommended_action || '—') + '</div>';
            }).join('') + '</div>'
          : '<div class="text-[11px] text-slate-500">Failure Record: None separately persisted in failure_records for this execution.</div>') +
        '</section>' +

        '<section class="wb-section overflow-hidden">' +
        '<div class="wb-section-head flex items-center justify-between"><span class="wb-section-title">Provider Fallback History (' + fhList.length + ')</span><span class="font-mono text-[10.5px] text-slate-400">' + (ex.http_status ? 'Last HTTP ' + ex.http_status : '') + '</span></div>' +
        '<div class="wb-table-wrap max-h-60 overflow-y-auto"><table class="wb-table"><thead><tr><th>#</th><th>Provider / Model</th><th>Status</th><th>Category</th><th>HTTP</th><th>Duration</th></tr></thead><tbody>' + fhRowsHtml + '</tbody></table></div>' +
        '</section>' +

        '<section class="wb-section overflow-hidden">' +
        '<div class="wb-section-head flex items-center justify-between"><span class="wb-section-title">Command, Changeset &amp; Validation History</span><span class="font-mono text-[10.5px] text-slate-400">' + cmdRows.length + ' cmd(s) &middot; ' + chgList.length + ' chg &middot; ' + valEvs.length + ' val &middot; ' + corEvs.length + ' corr</span></div>' +
        '<div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Command ID</th><th>Executable</th><th>Status</th><th>Exit</th><th>Duration</th></tr></thead><tbody>' + cmdRowsHtml + '</tbody></table></div>' +
        chgHtml +
        (toolInfo.available
          ? (toolEvs.length ? '<div class="p-2.5 border-t border-white/5 text-[11px] font-mono text-slate-300">' + toolEvs.length + ' persisted tool event(s).</div>' : '')
          : '<div class="p-2.5 border-t border-white/5 text-[11px] text-slate-400">' + escapeHtml(toolInfo.missing_reason || 'Per-tool call records unavailable for historical execution.') + '</div>') +
        '</section>' +

        '<section class="wb-section overflow-hidden">' +
        '<div class="wb-section-head flex flex-wrap items-center justify-between gap-2"><span class="wb-section-title">Persisted Event Timeline (' + tlAll.length + ')</span><div class="flex flex-wrap gap-1">' + tlFilterBtns + '</div></div>' +
        '<div class="px-3.5 py-2 max-h-72 overflow-y-auto">' + tlRowsHtml + '</div>' +
        '</section>' +
        '</div>';
    }

    return (
      '<div id="wb-exec-drawer-backdrop" class="wb-exec-backdrop">' +
      '<aside id="wb-exec-drawer" class="wb-exec-drawer" role="dialog" aria-modal="true" aria-label="Execution Detail Inspector">' +
      '<div class="wb-exec-drawer-head flex items-center justify-between gap-2">' +
      '<div class="min-w-0">' +
      '<div class="text-[10px] font-mono uppercase tracking-wide text-slate-400">Execution Detail Inspector</div>' +
      '<div class="flex flex-wrap items-center gap-2 mt-0.5">' +
      '<span class="font-mono text-sm font-semibold text-white truncate">' + escapeHtml(insp.executionId || '—') + '</span>' +
      (ex ? statusBadgeHtml(ex.status) : '') +
      '<button type="button" id="wb-exec-drawer-copy" class="wb-btn py-0.5 px-2 text-[10.5px]" title="Copy execution ID"><i class="fa-regular fa-copy text-[10px]"></i>Copy ID</button>' +
      '</div></div>' +
      '<button type="button" id="wb-exec-drawer-close" class="wb-btn py-1 px-2.5 text-xs" aria-label="Close execution inspector">&times; Close</button>' +
      '</div>' +
      '<div class="wb-exec-drawer-body">' + bodyHtml + '</div>' +
      '</aside></div>'
    );
  }

  global.TorqViewsFactory = {
    renderWorkflowsView: renderWorkflowsView,
    renderExecutionDetailDrawer: renderExecutionDetailDrawer,
    renderAgentsView: renderAgentsView,
    renderApprovalsView: renderApprovalsView,
    renderArtifactsView: renderArtifactsView,
    renderExecutionMonitorView: renderExecutionMonitorView,
    renderTimelineView: renderTimelineView,
    renderSettingsView: renderSettingsView,
  };
})(window);
