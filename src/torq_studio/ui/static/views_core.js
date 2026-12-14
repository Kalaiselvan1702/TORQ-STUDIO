/* Core Workbench Views: Overview Command Centre, Projects Lifecycle & IDE Project Workbench */

(function (global) {
  'use strict';

  function metricCell(label, value, sub, tone) {
    const { escapeHtml } = global.TorqAPI;
    const toneCls =
      tone === 'warning'
        ? 'text-amber-300'
        : tone === 'danger'
        ? 'text-red-300'
        : tone === 'success'
        ? 'text-emerald-300'
        : tone === 'violet'
        ? 'text-violet-300'
        : tone === 'info'
        ? 'text-sky-300'
        : 'text-slate-100';
    return (
      '<div class="wb-metric-cell">' +
      '<div class="wb-metric-label">' + escapeHtml(label) + '</div>' +
      '<div class="wb-metric-value ' + toneCls + '">' + escapeHtml(value) + '</div>' +
      (sub ? '<div class="wb-metric-sub">' + escapeHtml(sub) + '</div>' : '') +
      '</div>'
    );
  }

  function classifyEventCategory(eventType) {
    const t = String(eventType || '').toLowerCase();
    if (t.includes('failed') || t.includes('error') || t.includes('rejected') || t.includes('conflict')) {
      return { key: 'failure', label: 'Failure' };
    }
    if (t.includes('recover') || t.includes('retry')) {
      return { key: 'recovery', label: 'Recovery' };
    }
    if (t.includes('approval') || t.includes('gate')) {
      return { key: 'approval', label: 'Approval' };
    }
    if (t.includes('provider') || t.includes('model')) {
      return { key: 'provider', label: 'Provider' };
    }
    if (t.includes('agent') || t.includes('execution') || t.includes('tool')) {
      return { key: 'agent', label: 'Agent' };
    }
    if (t.includes('workflow') || t.includes('stage') || t.includes('project')) {
      return { key: 'workflow', label: 'Workflow' };
    }
    return { key: 'system', label: 'System' };
  }

  function renderWorkspaceContextBar(wsCtx, extraHtml) {
    const { escapeHtml } = global.TorqAPI;
    const wsName = (wsCtx && wsCtx.workspace_name) || 'workspace';
    const wsRoot = (wsCtx && wsCtx.workspace_root) || '';
    const isGit = !!(wsCtx && wsCtx.is_git_repo);
    return (
      '<div class="wb-context-bar">' +
      '<div class="flex items-center gap-2.5 min-w-0">' +
      '<span class="w-6 h-6 rounded bg-white/[0.04] border border-white/[0.08] flex items-center justify-center text-sky-300 shrink-0">' +
      '<i class="fa-solid fa-folder text-[11px]" aria-hidden="true"></i>' +
      '</span>' +
      '<div class="min-w-0 flex flex-wrap items-center gap-x-2.5 gap-y-0.5">' +
      '<span class="font-mono text-xs font-semibold text-white">' + escapeHtml(wsName) + '</span>' +
      '<span class="font-mono text-[11px] text-slate-400 truncate max-w-xl" title="' + escapeHtml(wsRoot) + '">' +
      escapeHtml(wsRoot || 'Resolving workspace...') +
      '</span>' +
      '<span class="wb-badge ' + (isGit ? 'wb-badge-success' : 'wb-badge-muted') + '">' +
      (isGit ? 'Git' : 'Sequential') +
      '</span>' +
      '</div></div>' +
      '<div class="flex items-center gap-2 flex-wrap">' +
      (extraHtml || '') +
      '<button type="button" data-wb-switch-ws="1" class="wb-btn text-[11.5px] py-1 px-2.5"><i class="fa-solid fa-repeat text-[10px]"></i>Switch</button>' +
      '</div></div>'
    );
  }

  function renderOverviewView(st, actions) {
    const { escapeHtml, statusBadgeHtml, formatRelativeTime, renderSkeletonBlock, renderErrorBanner } = global.TorqAPI;
    const overview = st.overview;
    if (st.loading && st.loading.overview && !overview) {
      return renderSkeletonBlock(4, 5);
    }
    if (st.errors && st.errors.overview && !overview) {
      setTimeout(function () {
        const rb = document.getElementById('wb-retry-overview');
        if (rb) rb.onclick = actions.refreshOverview;
      }, 0);
      return '<div class="wb-scroll">' + renderErrorBanner('Failed to load Overview', st.errors.overview, 'wb-retry-overview') + '</div>';
    }
    if (!overview) {
      return renderSkeletonBlock(4, 5);
    }

    const wsCtx = overview.active_workspace || {
      workspace_root: st.activeWorkspaceRoot,
      workspace_name: st.activeWorkspaceName,
      is_git_repo: st.activeWorkspaceIsGit,
    };
    const m = overview.metrics || {};
    const hm = overview.historical_metrics || {};
    const res = overview.resources || {};
    const projects = overview.recent_projects || [];
    const workflows = overview.recent_workflows || [];
    const events = overview.recent_events || [];

    const metricStrip =
      '<div class="wb-metric-strip">' +
      metricCell('Workspace Projects', m.total_projects || 0, (m.archived_projects || 0) ? m.archived_projects + ' archived' : 'Active registry', 'info') +
      metricCell('Active Workflows', m.active_workflows || 0, (m.waiting_approval_workflows || 0) + ' waiting gate', (m.active_workflows || 0) > 0 ? 'violet' : '') +
      metricCell('Completed Runs', m.completed_workflows || 0, (m.failed_or_blocked_workflows || 0) + ' failed / recovery', (m.failed_or_blocked_workflows || 0) > 0 ? 'warning' : 'success') +
      metricCell('Pending Approvals', m.pending_approvals || 0, 'Governance gates', (m.pending_approvals || 0) > 0 ? 'warning' : '') +
      metricCell('Executing Tasks', m.executing_tasks || 0, (m.queued_work_items || 0) + ' queued', (m.executing_tasks || 0) > 0 ? 'info' : '') +
      metricCell('Active Specialists', (m.active_agents || 0) + ' / ' + (m.registered_agents || 0), (m.enabled_agents || 0) + ' enabled', '') +
      '</div>';

    const dockerDot = res.docker_available
      ? '<span class="wb-cap-kv"><span class="w-1.5 h-1.5 rounded-full bg-emerald-400"></span><span class="wb-cap-v text-emerald-300">Docker Ready</span></span>'
      : '<span class="wb-cap-kv"><span class="w-1.5 h-1.5 rounded-full bg-amber-400"></span><span class="wb-cap-v text-amber-300">Docker Offline</span></span>';

    const capacityBar =
      '<div class="wb-capacity-bar" aria-label="Execution Capacity">' +
      '<div class="flex flex-wrap items-center gap-x-5 gap-y-1.5">' +
      '<span class="text-[11px] font-medium text-slate-400">Execution Capacity</span>' +
      '<span class="wb-cap-kv"><span class="wb-cap-k">Mode</span><span class="wb-cap-v">' + (res.concurrency_enabled ? 'Parallel' : 'Sequential') + '</span></span>' +
      '<span class="wb-cap-kv"><span class="wb-cap-k">Devs</span><span class="wb-cap-v">' + escapeHtml(res.observed_active_developers || 0) + '/' + escapeHtml(res.configured_max_developers || 1) + '</span></span>' +
      '<span class="wb-cap-kv"><span class="wb-cap-k">Slots</span><span class="wb-cap-v text-emerald-300">' + escapeHtml(res.available_execution_slots || 0) + '</span></span>' +
      '<span class="wb-cap-kv"><span class="wb-cap-k">Leases</span><span class="wb-cap-v">' + escapeHtml(res.active_execution_leases || 0) + '</span></span>' +
      '<span class="wb-cap-kv"><span class="wb-cap-k">Batches</span><span class="wb-cap-v">' + escapeHtml(res.active_integration_batches || 0) + '</span></span>' +
      dockerDot +
      '</div>' +
      '<button type="button" id="wb-ov-go-settings" class="text-[11px] font-mono text-slate-400 hover:text-sky-300 transition">Provider Routing &rarr;</button>' +
      '</div>';

    const projRows = projects.length
      ? '<div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Project</th><th>Stage</th><th>Status</th><th>Delivery</th><th class="text-right">Updated</th></tr></thead><tbody>' +
        projects.map(function (p) {
          const lw = p.latest_workflow;
          return (
            '<tr class="cursor-pointer" data-open-project-wb="' + escapeHtml(p.project_id) + '">' +
            '<td><div class="font-medium text-slate-100">' + escapeHtml(p.name) + '</div><div class="text-[10.5px] font-mono text-slate-500">' + escapeHtml(p.project_id) + '</div></td>' +
            '<td>' + (lw ? '<span class="font-mono text-[11px]">' + escapeHtml(lw.current_stage_id || '—') + '</span>' : '<span class="text-slate-500">—</span>') + '</td>' +
            '<td>' + (lw ? statusBadgeHtml(lw.status) : statusBadgeHtml(p.status)) + '</td>' +
            '<td>' + (lw && lw.final_delivery_status ? statusBadgeHtml(lw.final_delivery_status) : '<span class="text-slate-500">—</span>') + '</td>' +
            '<td class="text-right font-mono text-[11px] text-slate-400">' + escapeHtml(formatRelativeTime(p.updated_at)) + '</td>' +
            '</tr>'
          );
        }).join('') +
        '</tbody></table></div>'
      : '<div class="px-4 py-6 flex items-center justify-between gap-3 text-xs">' +
        '<div class="flex items-center gap-2.5 text-slate-400"><i class="fa-solid fa-folder-plus text-slate-500" aria-hidden="true"></i><span>No projects registered in <span class="font-mono text-slate-200">' + escapeHtml(wsCtx.workspace_name || 'this workspace') + '</span>.</span></div>' +
        '<button type="button" id="wb-ov-empty-new-proj" class="wb-btn py-1 px-2.5 text-[11px]">Create Project</button>' +
        '</div>';

    const wfRows = workflows.length
      ? '<div class="wb-table-wrap"><table class="wb-table"><thead><tr><th>Workflow</th><th>Stage / Agent</th><th>Status</th><th class="text-right">Updated</th></tr></thead><tbody>' +
        workflows.map(function (w) {
          return (
            '<tr class="cursor-pointer" data-open-workflow="' + escapeHtml(w.workflow_id) + '">' +
            '<td><div class="font-mono text-[11px] text-sky-300">' + escapeHtml(w.workflow_id) + '</div><div class="text-[11px] text-slate-400">' + escapeHtml(w.project_name) + '</div></td>' +
            '<td><div class="font-mono text-[11px]">' + escapeHtml(w.current_stage_id || '—') + '</div><div class="text-[10.5px] text-slate-500">' + escapeHtml(w.active_agent || 'unassigned') + '</div></td>' +
            '<td>' + statusBadgeHtml(w.status) + (w.pending_approvals > 0 ? ' <span class="wb-badge wb-badge-warning ml-1">' + w.pending_approvals + ' gate</span>' : '') + '</td>' +
            '<td class="text-right font-mono text-[11px] text-slate-400">' + escapeHtml(formatRelativeTime(w.updated_at)) + '</td>' +
            '</tr>'
          );
        }).join('') +
        '</tbody></table></div>'
      : '<div class="px-4 py-6 flex items-center justify-between gap-3 text-xs text-slate-400">' +
        '<div class="flex items-center gap-2.5"><i class="fa-solid fa-diagram-project text-slate-500" aria-hidden="true"></i><span>No SDLC workflows executed in this workspace.</span></div>' +
        '<span class="font-mono text-[11px] text-slate-500">Initialize via New Project</span>' +
        '</div>';

    const eventItems = events.length
      ? events.slice(0, 12).map(function (ev) {
          const cat = classifyEventCategory(ev.event_type);
          return (
            '<div class="px-3.5 py-2 border-b border-white/[0.04] last:border-none flex items-start justify-between gap-3 text-xs hover:bg-white/[0.02]">' +
            '<div class="flex items-start gap-2.5 min-w-0">' +
            '<span class="wb-tl-dot ' + cat.key + '" title="' + cat.label + '"></span>' +
            '<div class="min-w-0">' +
            '<div class="flex flex-wrap items-center gap-2">' +
            '<span class="text-[10px] uppercase tracking-wider font-mono text-slate-500">' + cat.label + '</span>' +
            '<span class="font-mono text-[11px] text-sky-300">' + escapeHtml(ev.event_type) + '</span>' +
            '<span class="text-slate-200">' + escapeHtml(ev.message) + '</span>' +
            '</div>' +
            '<div class="text-[10.5px] font-mono text-slate-500 mt-0.5">' + escapeHtml(ev.workflow_id || ev.project_id || 'studio') + ' &middot; ' + escapeHtml(ev.actor_id) + '</div>' +
            '</div></div>' +
            '<span class="font-mono text-[10.5px] text-slate-500 shrink-0">' + escapeHtml(formatRelativeTime(ev.timestamp)) + '</span>' +
            '</div>'
          );
        }).join('')
      : '<div class="px-4 py-5 text-xs text-slate-500">No activity recorded in this workspace yet.</div>';

    const histBadge = (hm.other_workspace_projects || 0) > 0
      ? '<button type="button" id="wb-ov-view-hist" class="wb-btn text-[11.5px]"><i class="fa-solid fa-clock-rotate-left text-[10px] text-slate-400"></i>Historical (' + escapeHtml(hm.other_workspace_projects) + ')</button>'
      : '';

    setTimeout(function () {
      const btnNew = document.getElementById('wb-overview-new-project');
      if (btnNew) btnNew.onclick = actions.openNewProjectModal;
      const btnEmptyNew = document.getElementById('wb-ov-empty-new-proj');
      if (btnEmptyNew) btnEmptyNew.onclick = actions.openNewProjectModal;
      const btnHist = document.getElementById('wb-ov-view-hist');
      if (btnHist) btnHist.onclick = function () { actions.openHistoricalProjects(); };
      const btnGoSettings = document.getElementById('wb-ov-go-settings');
      if (btnGoSettings && global.TorqWorkbenchApp) {
        btnGoSettings.onclick = function () { global.TorqWorkbenchApp.navigateTo('settings'); };
      }
      const btnGoProj = document.getElementById('wb-ov-all-projects');
      if (btnGoProj && global.TorqWorkbenchApp) {
        btnGoProj.onclick = function () { global.TorqWorkbenchApp.navigateTo('projects'); };
      }
      const btnGoWf = document.getElementById('wb-ov-all-workflows');
      if (btnGoWf && global.TorqWorkbenchApp) {
        btnGoWf.onclick = function () { global.TorqWorkbenchApp.navigateTo('workflows'); };
      }
      document.querySelectorAll('[data-wb-switch-ws]').forEach(function (el) {
        el.onclick = actions.openWorkspaceSwitcher;
      });
      document.querySelectorAll('[data-open-project-wb]').forEach(function (el) {
        el.onclick = function () { actions.openProjectWorkbench(el.getAttribute('data-open-project-wb')); };
      });
      document.querySelectorAll('[data-open-workflow]').forEach(function (el) {
        el.onclick = function () { actions.openWorkflow(el.getAttribute('data-open-workflow')); };
      });
      const rb = document.getElementById('wb-retry-overview');
      if (rb) rb.onclick = actions.refreshOverview;
    }, 0);

    return (
      '<div class="wb-scroll">' +
      '<div class="flex flex-wrap items-center justify-between gap-2 mb-3">' +
      '<div><h1 class="wb-h1">Factory Overview</h1><p class="wb-subtitle">Operational state for the active workspace.</p></div>' +
      '<div class="flex items-center gap-2 flex-wrap">' +
      histBadge +
      '<button type="button" id="wb-overview-new-project" class="wb-btn wb-btn-primary"><i class="fa-solid fa-plus text-[11px]"></i>New Project</button>' +
      '</div></div>' +
      (st.errors && st.errors.overview ? renderErrorBanner('Overview refresh warning', st.errors.overview, 'wb-retry-overview') : '') +
      renderWorkspaceContextBar(wsCtx, '') +
      metricStrip +
      '<div class="grid grid-cols-1 lg:grid-cols-2 gap-4 mb-4">' +
      '<section class="wb-section overflow-hidden"><div class="wb-section-head"><span class="wb-section-title">Workspace Projects</span><button type="button" id="wb-ov-all-projects" class="text-[11px] font-mono text-slate-400 hover:text-sky-300">Manage &rarr;</button></div>' + projRows + '</section>' +
      '<section class="wb-section overflow-hidden"><div class="wb-section-head"><span class="wb-section-title">Workspace Workflows</span><button type="button" id="wb-ov-all-workflows" class="text-[11px] font-mono text-slate-400 hover:text-sky-300">Pipeline &rarr;</button></div>' + wfRows + '</section>' +
      '</div>' +
      capacityBar +
      '<section class="wb-section overflow-hidden"><div class="wb-section-head"><span class="wb-section-title">Activity Feed</span><span class="font-mono text-[10.5px] text-slate-500">Stream: ' + escapeHtml(st.sseStatus || 'connected') + '</span></div>' + eventItems + '</section>' +
      '</div>'
    );
  }

  function renderProjectsView(st, actions) {
    const { escapeHtml, statusBadgeHtml, formatRelativeTime, renderSkeletonBlock, renderErrorBanner } = global.TorqAPI;

    if (st.loading && st.loading.projects && !(st.projects && st.projects.length)) {
      return renderSkeletonBlock(0, 6);
    }

    const meta = st.projectsMeta || {};
    const wsCtx = {
      workspace_root: meta.active_workspace_root || st.activeWorkspaceRoot || '',
      workspace_name: meta.active_workspace_name || st.activeWorkspaceName || 'workspace',
      is_git_repo: st.activeWorkspaceIsGit,
    };
    const scopeMode = st.projectScope || 'active'; // active | archived | historical
    const isHist = scopeMode === 'historical';
    const isArchived = scopeMode === 'archived';
    const activeCount = meta.active_workspace_project_count || 0;
    const archivedCount = meta.archived_project_count || 0;
    const histCount = meta.historical_project_count || 0;
    const statusFilter = st.projectStatusFilter || 'all';

    const rawProjects = st.projects || [];
    const filteredProjects = rawProjects.filter(function (p) {
      if (statusFilter === 'all') return true;
      const eff = p.latest_workflow ? String(p.latest_workflow.status).toLowerCase() : String(p.status || '').toLowerCase();
      if (statusFilter === 'failed_blocked') return eff === 'failed' || eff === 'blocked' || eff === 'recovery_required';
      return eff === statusFilter;
    });

    let listSection = '';
    if (filteredProjects.length > 0) {
      const rows = filteredProjects.map(function (p) {
        const lw = p.latest_workflow;
        const isSelected = st.activeProjectId === p.project_id;
        const belongs = p.belongs_to_active_workspace !== false && !isHist;
        const projArchived = String(p.status || '').toLowerCase() === 'archived';
        const menuId = 'wb-proj-menu-' + escapeHtml(p.project_id);
        return (
          '<tr class="' + (isSelected ? 'wb-row-selected' : '') + '">' +
          '<td>' +
          '<div class="flex items-center gap-2">' +
          '<button type="button" data-proj-detail="' + escapeHtml(p.project_id) + '" class="font-medium text-white hover:text-sky-300 text-left">' + escapeHtml(p.name) + '</button>' +
          (projArchived
            ? '<span class="wb-badge wb-badge-muted">Archived</span>'
            : (belongs ? '<span class="wb-badge wb-badge-info">Active WS</span>' : '<span class="wb-badge wb-badge-muted">Historical WS</span>')) +
          '</div>' +
          '<div class="text-[10.5px] font-mono text-slate-500">' + escapeHtml(p.project_id) + '</div>' +
          '</td>' +
          '<td class="font-mono text-[11px] text-slate-400 max-w-xs truncate" title="' + escapeHtml(p.workspace_root) + '">' + escapeHtml(p.workspace_root) + '</td>' +
          '<td>' + (lw ? statusBadgeHtml(lw.status) : statusBadgeHtml(p.status)) + (lw && lw.current_stage_id ? '<div class="text-[10.5px] font-mono text-slate-500 mt-0.5">' + escapeHtml(lw.current_stage_id) + '</div>' : '') + '</td>' +
          '<td class="font-mono text-xs tabular-nums">' + escapeHtml(p.workflow_count || 0) + '</td>' +
          '<td class="font-mono text-[11px] text-slate-400">' + escapeHtml(formatRelativeTime(p.last_activity_at || p.updated_at)) + '</td>' +
          '<td class="text-right whitespace-nowrap">' +
          '<div class="inline-flex items-center justify-end gap-1.5">' +
          '<button type="button" data-open-project-wb="' + escapeHtml(p.project_id) + '" class="wb-btn py-1 px-2.5 text-[11.5px]">Open</button>' +
          '<div class="wb-menu-wrap">' +
          '<button type="button" data-proj-menu-toggle="' + menuId + '" aria-haspopup="menu" aria-expanded="false" aria-label="Project actions for ' + escapeHtml(p.name) + '" class="wb-menu-trigger"><i class="fa-solid fa-ellipsis-vertical text-xs"></i></button>' +
          '<div id="' + menuId + '" role="menu" class="wb-menu-popover hidden">' +
          '<button type="button" role="menuitem" data-proj-detail="' + escapeHtml(p.project_id) + '" class="wb-menu-item"><i class="fa-solid fa-circle-info text-[11px] text-slate-400"></i>Inspect Details</button>' +
          '<button type="button" role="menuitem" data-open-project-wb="' + escapeHtml(p.project_id) + '" class="wb-menu-item"><i class="fa-solid fa-code text-[11px] text-slate-400"></i>Open Workbench</button>' +
          '<button type="button" role="menuitem" data-proj-rename="' + escapeHtml(p.project_id) + '" class="wb-menu-item"><i class="fa-solid fa-pen text-[11px] text-slate-400"></i>Rename Project</button>' +
          (projArchived
            ? '<button type="button" role="menuitem" data-proj-restore="' + escapeHtml(p.project_id) + '" class="wb-menu-item"><i class="fa-solid fa-box-open text-[11px] text-emerald-400"></i>Restore Project</button>'
            : '<button type="button" role="menuitem" data-proj-archive="' + escapeHtml(p.project_id) + '" class="wb-menu-item"><i class="fa-solid fa-box-archive text-[11px] text-amber-400"></i>Archive Project</button>') +
          '<div class="wb-menu-divider"></div>' +
          '<button type="button" role="menuitem" data-proj-delete="' + escapeHtml(p.project_id) + '" class="wb-menu-item danger"><i class="fa-solid fa-trash text-[11px]"></i>Delete Project...</button>' +
          '</div></div></div></td></tr>'
        );
      }).join('');
      listSection =
        '<section class="wb-section overflow-visible">' +
        '<div class="wb-table-wrap overflow-visible"><table class="wb-table">' +
        '<thead><tr><th>Project</th><th>Authorized Workspace</th><th>Latest Workflow</th><th>Workflows</th><th>Last Activity</th><th class="text-right">Actions</th></tr></thead>' +
        '<tbody>' + rows + '</tbody></table></div></section>';
    } else if (scopeMode === 'active') {
      listSection =
        '<div class="wb-empty-state">' +
        '<div class="w-9 h-9 rounded-md bg-white/[0.04] border border-white/[0.08] flex items-center justify-center text-sky-300">' +
        '<i class="fa-solid fa-folder-open text-sm" aria-hidden="true"></i></div>' +
        '<div class="space-y-1 max-w-md">' +
        '<h2 class="wb-h2">No Projects in ' + escapeHtml(wsCtx.workspace_name) + '</h2>' +
        '<p class="wb-subtitle">' +
        (rawProjects.length > 0
          ? 'No active projects in this workspace match the current filter.'
          : 'Unrelated historical projects from other workspaces remain isolated.') +
        '</p></div>' +
        '<div class="flex flex-wrap items-center justify-center gap-2 pt-1">' +
        '<button type="button" id="wb-proj-empty-create" class="wb-btn wb-btn-primary"><i class="fa-solid fa-plus text-[11px]"></i>Create Project in ' + escapeHtml(wsCtx.workspace_name) + '</button>' +
        (histCount > 0 ? '<button type="button" id="wb-proj-empty-hist" class="wb-btn"><i class="fa-solid fa-clock-rotate-left text-[11px]"></i>View Historical Projects (' + histCount + ')</button>' : '') +
        '</div></div>';
    } else if (isArchived) {
      listSection = '<div class="wb-empty">No archived projects in ' + escapeHtml(wsCtx.workspace_name) + '.</div>';
    } else {
      listSection = '<div class="wb-empty">No historical projects from other workspaces match the active filter.</div>';
    }

    const selectedDetail = st.selectedProjectDetail;
    let detailHtml = '';
    if (selectedDetail && selectedDetail.project) {
      const sp = selectedDetail.project;
      const wfs = selectedDetail.workflows || [];
      const belongs = selectedDetail.belongs_to_active_workspace !== false;
      const spArchived = String(sp.status || '').toLowerCase() === 'archived';
      detailHtml =
        '<section class="wb-section mt-4 p-4 space-y-3">' +
        '<div class="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.07] pb-2.5">' +
        '<div class="min-w-0">' +
        '<div class="flex items-center gap-2 flex-wrap">' +
        '<h2 class="text-sm font-semibold text-white">' + escapeHtml(sp.name) + '</h2>' +
        (spArchived ? '<span class="wb-badge wb-badge-muted">Archived</span>' : '') +
        (belongs
          ? '<span class="wb-badge wb-badge-info">Active Workspace</span>'
          : '<span class="wb-badge wb-badge-warning">Historical Workspace</span>') +
        '</div>' +
        '<div class="text-[11px] font-mono text-slate-400 truncate mt-0.5">' + escapeHtml(sp.project_id) + ' &middot; ' + escapeHtml(sp.workspace_root) + '</div>' +
        '</div>' +
        '<div class="flex items-center gap-1.5 flex-wrap">' +
        (!belongs ? '<button type="button" data-switch-to-proj-ws="' + escapeHtml(sp.workspace_root) + '" class="wb-btn text-[11px]"><i class="fa-solid fa-repeat text-[10px]"></i>Switch Workspace</button>' : '') +
        '<button type="button" data-proj-rename="' + escapeHtml(sp.project_id) + '" class="wb-btn text-[11px]"><i class="fa-solid fa-pen text-[10px]"></i>Rename</button>' +
        (spArchived
          ? '<button type="button" data-proj-restore="' + escapeHtml(sp.project_id) + '" class="wb-btn wb-btn-success text-[11px]"><i class="fa-solid fa-box-open text-[10px]"></i>Restore</button>'
          : '<button type="button" data-proj-archive="' + escapeHtml(sp.project_id) + '" class="wb-btn text-[11px]"><i class="fa-solid fa-box-archive text-[10px]"></i>Archive</button>') +
        '<button type="button" data-proj-delete="' + escapeHtml(sp.project_id) + '" class="wb-btn wb-btn-danger text-[11px]"><i class="fa-solid fa-trash text-[10px]"></i>Delete</button>' +
        '<button type="button" data-open-project-wb="' + escapeHtml(sp.project_id) + '" class="wb-btn wb-btn-primary text-[11px]">Open Workbench</button>' +
        '</div></div>' +
        (sp.description ? '<p class="text-xs text-slate-300 leading-relaxed">' + escapeHtml(sp.description) + '</p>' : '') +
        '<div class="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">' +
        '<div><div class="text-[10.5px] text-slate-400 uppercase mb-1">Workflow Executions (' + wfs.length + ')</div>' +
        (wfs.length ? wfs.map(function (w) {
          return '<div class="py-1.5 flex items-center justify-between gap-2 border-b border-white/5">' +
            '<div class="min-w-0"><button type="button" data-open-workflow="' + escapeHtml(w.workflow_id) + '" class="font-mono text-sky-300 hover:underline truncate block">' + escapeHtml(w.workflow_id) + '</button>' +
            (w.failure_reason ? '<div class="text-[10px] font-mono text-red-300 truncate" title="' + escapeHtml(w.failure_reason) + '">' + escapeHtml(w.failure_reason) + '</div>' : '') +
            '</div>' + statusBadgeHtml(w.status) + '</div>';
        }).join('') : '<span class="text-slate-500">None</span>') +
        '</div>' +
        '<div><div class="text-[10.5px] text-slate-400 uppercase mb-1">Persisted Artifacts (' + (selectedDetail.artifact_count || 0) + ')</div>' +
        ((selectedDetail.artifacts || []).slice(0, 6).map(function (a) { return '<div class="py-1.5 font-mono text-[11px] text-slate-300 flex justify-between gap-2 border-b border-white/5"><span class="truncate">' + escapeHtml(a.artifact_type) + ' v' + a.version + '</span>' + statusBadgeHtml(a.approval_status) + '</div>'; }).join('') || '<span class="text-slate-500">None</span>') +
        '</div>' +
        '<div><div class="text-[10.5px] text-slate-400 uppercase mb-1">Final Delivery Reports</div>' +
        ((selectedDetail.delivery_reports || []).map(function (d) { return '<div class="py-1.5 text-[11px] font-mono text-emerald-300 border-b border-white/5">' + escapeHtml(d.workflow_id) + ': ' + escapeHtml(d.final_status) + ' (' + (d.completed_task_ids || []).length + ' tasks)</div>'; }).join('') || '<span class="text-slate-500">Not finalized yet</span>') +
        '</div></div></section>';
    }

    setTimeout(function () {
      const btnNew = document.getElementById('wb-proj-create-btn');
      if (btnNew) btnNew.onclick = actions.openNewProjectModal;
      const btnEmptyNew = document.getElementById('wb-proj-empty-create');
      if (btnEmptyNew) btnEmptyNew.onclick = actions.openNewProjectModal;
      const btnEmptyHist = document.getElementById('wb-proj-empty-hist');
      if (btnEmptyHist) btnEmptyHist.onclick = function () { actions.setProjectScope('historical'); };
      document.querySelectorAll('[data-proj-scope]').forEach(function (el) {
        el.onclick = function () { actions.setProjectScope(el.getAttribute('data-proj-scope')); };
      });
      const searchIn = document.getElementById('wb-proj-search');
      if (searchIn) {
        searchIn.oninput = function () { actions.filterProjects(searchIn.value); };
      }
      const stSel = document.getElementById('wb-proj-status-filter');
      if (stSel) {
        stSel.onchange = function () { actions.setProjectStatusFilter(stSel.value); };
      }
      document.querySelectorAll('[data-wb-switch-ws]').forEach(function (el) {
        el.onclick = actions.openWorkspaceSwitcher;
      });
      document.querySelectorAll('[data-switch-to-proj-ws]').forEach(function (el) {
        el.onclick = function () { actions.switchWorkspace(el.getAttribute('data-switch-to-proj-ws')); };
      });
      document.querySelectorAll('[data-proj-detail]').forEach(function (el) {
        el.onclick = function () {
          closeAllProjMenus();
          actions.inspectProject(el.getAttribute('data-proj-detail'));
        };
      });
      document.querySelectorAll('[data-open-project-wb]').forEach(function (el) {
        el.onclick = function () {
          closeAllProjMenus();
          actions.openProjectWorkbench(el.getAttribute('data-open-project-wb'));
        };
      });
      document.querySelectorAll('[data-proj-rename]').forEach(function (el) {
        el.onclick = function () {
          closeAllProjMenus();
          actions.promptRenameProject(el.getAttribute('data-proj-rename'));
        };
      });
      document.querySelectorAll('[data-proj-archive]').forEach(function (el) {
        el.onclick = function () {
          closeAllProjMenus();
          actions.openProjectDeleteDialog(el.getAttribute('data-proj-archive'), 'archive');
        };
      });
      document.querySelectorAll('[data-proj-restore]').forEach(function (el) {
        el.onclick = function () {
          closeAllProjMenus();
          actions.restoreProject(el.getAttribute('data-proj-restore'));
        };
      });
      document.querySelectorAll('[data-proj-delete]').forEach(function (el) {
        el.onclick = function () {
          closeAllProjMenus();
          actions.openProjectDeleteDialog(el.getAttribute('data-proj-delete'), 'permanent');
        };
      });
      document.querySelectorAll('[data-proj-menu-toggle]').forEach(function (btn) {
        btn.onclick = function (e) {
          e.stopPropagation();
          const targetId = btn.getAttribute('data-proj-menu-toggle');
          const menu = document.getElementById(targetId);
          const wasHidden = menu ? menu.classList.contains('hidden') : true;
          closeAllProjMenus();
          if (menu && wasHidden) {
            menu.classList.remove('hidden');
            btn.setAttribute('aria-expanded', 'true');
          }
        };
      });
      document.querySelectorAll('[data-open-workflow]').forEach(function (el) {
        el.onclick = function () { actions.openWorkflow(el.getAttribute('data-open-workflow')); };
      });
      const rb = document.getElementById('wb-retry-projects');
      if (rb) rb.onclick = function () { actions.setProjectScope(st.projectScope); };
    }, 0);

    function closeAllProjMenus() {
      document.querySelectorAll('.wb-menu-popover').forEach(function (m) { m.classList.add('hidden'); });
      document.querySelectorAll('[data-proj-menu-toggle]').forEach(function (b) { b.setAttribute('aria-expanded', 'false'); });
    }

    if (!global._wbMenuOutsideBound) {
      global._wbMenuOutsideBound = true;
      document.addEventListener('click', function () {
        document.querySelectorAll('.wb-menu-popover').forEach(function (m) { m.classList.add('hidden'); });
        document.querySelectorAll('[data-proj-menu-toggle]').forEach(function (b) { b.setAttribute('aria-expanded', 'false'); });
      });
    }

    const scopeTabsHtml =
      '<div class="wb-tabs" role="tablist" aria-label="Project Scope">' +
      '<button type="button" role="tab" aria-selected="' + (scopeMode === 'active') + '" data-proj-scope="active" class="wb-tab ' + (scopeMode === 'active' ? 'active' : '') + '">Active Workspace <span class="font-mono text-[10px] opacity-75">(' + activeCount + ')</span></button>' +
      '<button type="button" role="tab" aria-selected="' + isArchived + '" data-proj-scope="archived" class="wb-tab ' + (isArchived ? 'active' : '') + '">Archived <span class="font-mono text-[10px] opacity-75">(' + archivedCount + ')</span></button>' +
      '<button type="button" role="tab" aria-selected="' + isHist + '" data-proj-scope="historical" class="wb-tab ' + (isHist ? 'active' : '') + '">Historical Workspaces <span class="font-mono text-[10px] opacity-75">(' + histCount + ')</span></button>' +
      '</div>';

    return (
      '<div class="wb-scroll">' +
      '<div class="flex flex-wrap items-center justify-between gap-2 mb-3">' +
      '<div><h1 class="wb-h1">Projects</h1><p class="wb-subtitle">Manage registered factory projects scoped to the active workspace.</p></div>' +
      '<div class="flex flex-wrap items-center gap-2">' +
      '<input id="wb-proj-search" type="search" value="' + escapeHtml(st.projectSearch || '') + '" placeholder="Search projects..." class="wb-input w-48">' +
      '<select id="wb-proj-status-filter" aria-label="Filter by status" class="wb-select text-xs">' +
      '<option value="all"' + (statusFilter === 'all' ? ' selected' : '') + '>All statuses</option>' +
      '<option value="running"' + (statusFilter === 'running' ? ' selected' : '') + '>Running</option>' +
      '<option value="waiting_for_approval"' + (statusFilter === 'waiting_for_approval' ? ' selected' : '') + '>Waiting Approval</option>' +
      '<option value="paused"' + (statusFilter === 'paused' ? ' selected' : '') + '>Paused</option>' +
      '<option value="completed"' + (statusFilter === 'completed' ? ' selected' : '') + '>Completed</option>' +
      '<option value="failed_blocked"' + (statusFilter === 'failed_blocked' ? ' selected' : '') + '>Failed / Blocked</option>' +
      '<option value="cancelled"' + (statusFilter === 'cancelled' ? ' selected' : '') + '>Cancelled</option>' +
      '</select>' +
      '<button type="button" id="wb-proj-create-btn" class="wb-btn wb-btn-primary"><i class="fa-solid fa-plus text-[11px]"></i>New Project</button>' +
      '</div></div>' +
      (st.errors && st.errors.projects ? renderErrorBanner('Could not load projects', st.errors.projects, 'wb-retry-projects') : '') +
      renderWorkspaceContextBar(wsCtx, scopeTabsHtml) +
      listSection +
      detailHtml +
      '</div>'
    );
  }

  function renderProjectWorkbenchView(st, actions) {
    const { escapeHtml, statusBadgeHtml, renderSkeletonBlock, renderErrorBanner } = global.TorqAPI;
    if (st.loading && st.loading.workbench && !st.workspaceTree) {
      return renderSkeletonBlock(0, 8);
    }

    const wf = st.workflowDetail;
    const tree = st.workspaceTree;
    const files = (tree && tree.files) || [];
    const modifiedSet = new Set((tree && tree.modified_paths) || []);
    const ownershipMap = (tree && tree.ownership_by_path) || {};

    const contextHeader =
      '<div class="px-3 py-1.5 bg-[#0e131d] border-b border-white/[0.07] flex flex-wrap items-center justify-between gap-2 text-[11px]">' +
      '<div class="flex items-center gap-2 font-mono min-w-0">' +
      '<span class="text-slate-400">Workspace:</span><span class="text-white truncate">' + escapeHtml(st.activeWorkspaceName || 'workspace') + '</span>' +
      (st.activeProjectName ? '<span class="text-slate-600">/</span><span class="text-sky-300 truncate">' + escapeHtml(st.activeProjectName) + '</span>' : '') +
      (wf ? '<span class="text-slate-600">/</span><span class="text-violet-300">' + escapeHtml(wf.workflow_id) + '</span>' + statusBadgeHtml(wf.status) : '') +
      '</div>' +
      '<div class="flex items-center gap-1.5">' +
      '<button type="button" id="wb-ide-toggle-right" class="wb-btn py-0.5 px-2 text-[10.5px] lg:hidden">Agent Context</button>' +
      '</div></div>';

    const fileTreeHtml = files.length
      ? files
          .map(function (f) {
            const activeCls = st.selectedFilePath === f ? 'bg-sky-500/15 text-sky-200 border-sky-500/30' : 'text-slate-300 border-transparent hover:bg-white/[0.04]';
            const isMod = modifiedSet.has(f);
            const own = ownershipMap[f];
            return (
              '<button type="button" data-wb-open-file="' + escapeHtml(f) + '" class="w-full text-left px-2 py-1 rounded border text-[11.5px] font-mono flex items-center justify-between gap-1 ' + activeCls + '">' +
              '<span class="truncate"><i class="fa-regular fa-file-code text-[10px] mr-1.5 text-slate-500"></i>' + escapeHtml(f) + '</span>' +
              '<span class="shrink-0 flex items-center gap-1">' +
              (isMod ? '<span title="Modified by Changeset" class="text-[9px] px-1 rounded bg-emerald-500/20 text-emerald-300">M</span>' : '') +
              (own ? '<span title="Active Lock: ' + escapeHtml(own.work_item_id) + '" class="text-[9px] px-1 rounded bg-amber-500/20 text-amber-300">L</span>' : '') +
              '</span></button>'
            );
          })
          .join('')
      : '<div class="p-3 text-xs text-slate-500">No permitted text files found under workspace.</div>';

    const tabsHtml = (st.openFileTabs || [])
      .map(function (p) {
        const cur = st.workbenchCenterTab === 'editor' && st.selectedFilePath === p;
        return (
          '<div class="flex items-center gap-1.5 px-2.5 py-1.5 border-r border-white/5 text-[11px] font-mono ' +
          (cur ? 'bg-[#161e2e] text-white border-t-2 border-t-sky-400' : 'text-slate-400 hover:text-slate-200') +
          '">' +
          '<button type="button" data-wb-tab-file="' + escapeHtml(p) + '">' + escapeHtml(p.split('/').pop()) + '</button>' +
          '<button type="button" data-wb-close-tab="' + escapeHtml(p) + '" aria-label="Close tab" class="text-slate-500 hover:text-white">&times;</button>' +
          '</div>'
        );
      })
      .join('');

    let centerBody = '';
    if (st.errors && st.errors.workbench) {
      centerBody = '<div class="p-4">' + renderErrorBanner('Workspace inspection error', st.errors.workbench, 'wb-retry-workbench') + '</div>';
    } else if (st.workbenchCenterTab === 'diff') {
      centerBody = '<div class="p-3 overflow-y-auto flex-1">' + global.TorqDiffViewer.renderDiffList(st.diffs ? st.diffs.diffs : [], st.diffMode, actions.setDiffMode) + '</div>';
    } else if (st.workbenchCenterTab === 'lineage') {
      centerBody = '<div class="p-3 overflow-y-auto flex-1">' + (wf && st.lineageData ? global.TorqGraphs.renderArtifactLineageSvg(st.lineageData) : '<div class="wb-empty">Select a workflow in this workspace to inspect artifact lineage.</div>') + '</div>';
    } else {
      const fc = st.fileContent;
      if (!fc) {
        centerBody =
          '<div class="flex-1 flex flex-col items-center justify-center text-slate-500 p-6 text-center">' +
          '<i class="fa-regular fa-file-code text-2xl mb-2 text-slate-600"></i>' +
          '<p class="text-xs text-slate-300">Select a file from the explorer to inspect verified workspace source (read-only).</p>' +
          '<p class="text-[11px] text-slate-500 mt-1">All modifications execute strictly through <span class="font-mono">DeveloperExecutionManager</span> &amp; <span class="font-mono">ChangeManager</span>.</p>' +
          '</div>';
      } else {
        const lines = String(fc.content || '').split('\n');
        let highlightedLines = null;
        if (typeof global.hljs !== 'undefined') {
          try {
            highlightedLines = global.hljs.highlightAuto(fc.content || '').value.split('\n');
          } catch (_e) {}
        }
        const searchVal = (st.inFileSearch || '').toLowerCase();
        const codeRows = lines
          .map(function (rawLine, idx) {
            const ln = (fc.start_line || 1) + idx;
            const isHit = searchVal && rawLine.toLowerCase().includes(searchVal);
            const htmlLine = highlightedLines && highlightedLines[idx] !== undefined ? highlightedLines[idx] : escapeHtml(rawLine);
            return '<div class="wb-code-line ' + (isHit ? 'match' : '') + '"><span class="wb-ln">' + ln + '</span><span class="whitespace-pre font-mono flex-1">' + htmlLine + '</span></div>';
          })
          .join('');
        centerBody =
          '<div class="px-3 py-1.5 bg-[#0e131d] border-b border-white/5 flex flex-wrap items-center justify-between gap-2 text-[11px]">' +
          '<div class="flex items-center gap-2 font-mono text-slate-300"><span>' + escapeHtml(fc.relative_path) + '</span><span class="wb-badge wb-badge-info">Read-Only (PathGuard)</span><span class="text-slate-500">SHA ' + escapeHtml((fc.sha256 || '').slice(0, 12)) + '</span></div>' +
          '<input id="wb-in-file-search" type="search" value="' + escapeHtml(st.inFileSearch || '') + '" placeholder="Find in file..." class="wb-input py-0.5 px-2 text-[11px] w-44">' +
          '</div>' +
          '<div class="wb-code-viewer py-2">' + codeRows + '</div>';
      }
    }

    const curStageObj = wf && wf.stages ? wf.stages.find(function (s) { return s.stage_id === wf.current_stage_id; }) || wf.stages[wf.stages.length - 1] : null;
    const latestExec = wf && wf.executions && wf.executions.length ? wf.executions[wf.executions.length - 1] : null;
    const agentPanelHtml = wf
      ? '<div class="p-3 space-y-3 overflow-y-auto flex-1 text-xs">' +
        '<div><div class="text-[10px] uppercase text-slate-400">Active Workflow</div><div class="font-mono text-sky-300 mt-0.5">' + escapeHtml(wf.workflow_id) + '</div><div class="mt-1">' + statusBadgeHtml(wf.status) + '</div></div>' +
        (curStageObj
          ? '<div class="wb-panel p-2.5 space-y-1.5">' +
            '<div class="text-[10px] uppercase text-slate-400">Stage &amp; Agent Context</div>' +
            '<div class="font-medium text-white">' + escapeHtml(curStageObj.name) + '</div>' +
            '<div class="font-mono text-[11px] text-sky-300">Agent: ' + escapeHtml(curStageObj.assigned_agent_id || 'Coordinator / Gate') + '</div>' +
            '<div>State: ' + statusBadgeHtml(curStageObj.status) + '</div>' +
            '<div class="text-[11px] text-slate-400">Outputs: ' + ((curStageObj.artifacts || []).length) + ' immutable artifact(s)</div>' +
            '</div>'
          : '') +
        (latestExec
          ? '<div class="wb-panel p-2.5 space-y-1 text-[11px]">' +
            '<div class="text-[10px] uppercase text-slate-400">Last Specialist Execution</div>' +
            '<div class="font-mono text-slate-200">' + escapeHtml(latestExec.agent_id) + '</div>' +
            '<div>' + statusBadgeHtml(latestExec.status) + '</div>' +
            '<div class="font-mono text-slate-400">Model: ' + escapeHtml((latestExec.actual_provider || 'n/a') + ' / ' + (latestExec.actual_model || 'n/a')) + '</div>' +
            '<div class="font-mono text-slate-400">Duration: ' + escapeHtml(global.TorqAPI.formatDurationMs(latestExec.duration_ms)) + '</div>' +
            '</div>'
          : '<div class="text-[11px] text-slate-500">No specialist execution recorded yet for this workflow.</div>') +
        '</div>'
      : '<div class="p-3 text-xs text-slate-500">Select or create a project workflow in this workspace to inspect active stage &amp; agent telemetry.</div>';

    const eo = st.executionOutputs || { commands: [], qa_reports: [], problems: [] };
    let bottomContent = '';
    if (!st.workbenchBottomCollapsed) {
      if (st.workbenchBottomTab === 'tests') {
        bottomContent = (eo.qa_reports || []).length
          ? eo.qa_reports.map(function (qr) {
              return '<div class="p-2 border-b border-white/5 text-xs flex flex-wrap items-center justify-between gap-2"><span class="font-mono text-white">' + escapeHtml(qr.report_id) + '</span>' + statusBadgeHtml(qr.verdict) + '<span class="font-mono text-emerald-300">' + qr.passed_count + ' passed</span><span class="font-mono text-red-300">' + qr.failed_count + ' failed</span></div>';
            }).join('')
          : '<div class="p-3 text-xs text-slate-500">No QA sandbox test reports recorded yet.</div>';
      } else if (st.workbenchBottomTab === 'problems') {
        bottomContent = (eo.problems || []).length
          ? eo.problems.map(function (pr) {
              return '<div class="px-3 py-1.5 border-b border-white/5 text-xs font-mono"><span class="text-amber-300">[' + escapeHtml(pr.source) + ']</span> ' + escapeHtml(pr.message) + '</div>';
            }).join('')
          : '<div class="p-3 text-xs text-slate-500">No problems reported in persisted outputs.</div>';
      } else if (st.workbenchBottomTab === 'changes') {
        const dlist = (st.diffs && st.diffs.diffs) || [];
        bottomContent = dlist.length
          ? dlist.map(function (d) {
              return '<div class="px-3 py-1.5 border-b border-white/5 text-xs font-mono flex justify-between"><span>' + escapeHtml(d.relative_path) + ' (' + escapeHtml(d.operation) + ')</span>' + statusBadgeHtml(d.integration_status || d.validation_status) + '</div>';
            }).join('')
          : '<div class="p-3 text-xs text-slate-500">No persisted changesets yet.</div>';
      } else if (st.workbenchBottomTab === 'logs') {
        bottomContent = (st.events || []).slice(0, 25).map(function (ev) {
          return '<div class="px-3 py-1 border-b border-white/5 text-[11px] font-mono"><span class="text-sky-300">' + escapeHtml(ev.event_type) + '</span> <span class="text-slate-300">' + escapeHtml(ev.message) + '</span></div>';
        }).join('') || '<div class="p-3 text-xs text-slate-500">No workflow logs recorded.</div>';
      } else {
        bottomContent = (eo.commands || []).length
          ? eo.commands.map(function (cmd) {
              return (
                '<div class="p-2.5 border-b border-white/10 font-mono text-[11px]">' +
                '<div class="flex items-center justify-between"><span class="text-sky-300">$ ' + escapeHtml(cmd.executable + ' ' + (cmd.sanitized_arguments || []).join(' ')) + '</span>' + statusBadgeHtml(cmd.validation_passed ? 'passed' : 'failed') + '</div>' +
                (cmd.stdout ? '<pre class="mt-1 text-slate-300 whitespace-pre-wrap max-h-24 overflow-auto">' + escapeHtml(cmd.stdout) + '</pre>' : '') +
                (cmd.stderr ? '<pre class="mt-1 text-red-300 whitespace-pre-wrap max-h-20 overflow-auto">' + escapeHtml(cmd.stderr) + '</pre>' : '') +
                '</div>'
              );
            }).join('')
          : '<div class="p-3 text-xs text-slate-500">No bounded Docker SandboxRunner command executions recorded yet.</div>';
      }
    }

    setTimeout(function () {
      const fSearch = document.getElementById('wb-tree-filter');
      if (fSearch) {
        fSearch.oninput = function () { actions.filterWorkbenchFiles(fSearch.value); };
      }
      const inFile = document.getElementById('wb-in-file-search');
      if (inFile) {
        inFile.oninput = function () { actions.setInFileSearch(inFile.value); };
      }
      document.querySelectorAll('[data-wb-open-file]').forEach(function (btn) {
        btn.onclick = function () { actions.openWorkspaceFile(btn.getAttribute('data-wb-open-file')); };
      });
      document.querySelectorAll('[data-wb-tab-file]').forEach(function (btn) {
        btn.onclick = function () { actions.openWorkspaceFile(btn.getAttribute('data-wb-tab-file')); };
      });
      document.querySelectorAll('[data-wb-close-tab]').forEach(function (btn) {
        btn.onclick = function () { actions.closeWorkspaceTab(btn.getAttribute('data-wb-close-tab')); };
      });
      document.querySelectorAll('[data-wb-center-tab]').forEach(function (btn) {
        btn.onclick = function () { actions.setCenterTab(btn.getAttribute('data-wb-center-tab')); };
      });
      document.querySelectorAll('[data-wb-bottom-tab]').forEach(function (btn) {
        btn.onclick = function () { actions.setBottomTab(btn.getAttribute('data-wb-bottom-tab')); };
      });
      const togBot = document.getElementById('wb-toggle-bottom');
      if (togBot) togBot.onclick = actions.toggleBottomPanel;
      const refTree = document.getElementById('wb-refresh-tree');
      if (refTree) refTree.onclick = actions.refreshWorkspaceTree;
      const rb = document.getElementById('wb-retry-workbench');
      if (rb) rb.onclick = actions.refreshWorkspaceTree;
      const togRight = document.getElementById('wb-ide-toggle-right');
      const rightPane = document.getElementById('wb-ide-right-pane');
      if (togRight && rightPane) {
        togRight.onclick = function () { rightPane.classList.toggle('mobile-open'); };
      }
    }, 0);

    return (
      '<div class="wb-ide-shell">' +
      contextHeader +
      '<div class="wb-ide-columns">' +
      '<section class="wb-ide-pane wb-ide-left" aria-label="Workspace File Explorer">' +
      '<div class="wb-panel-header"><span>Explorer</span><button type="button" id="wb-refresh-tree" title="Refresh workspace tree" class="text-slate-400 hover:text-white"><i class="fa-solid fa-arrows-rotate text-[10px]"></i></button></div>' +
      '<div class="p-2 border-b border-white/5"><input id="wb-tree-filter" type="search" value="' + escapeHtml(st.treeFilter || '') + '" placeholder="Filter files..." class="wb-input w-full py-1 px-2 text-[11px] font-mono"></div>' +
      '<div class="p-1.5 overflow-y-auto flex-1 space-y-0.5">' + fileTreeHtml + '</div>' +
      '</section>' +
      '<section class="wb-ide-pane" aria-label="Source and Diff Viewer">' +
      '<div class="flex items-center justify-between bg-[#0e131d] border-b border-white/10 overflow-x-auto">' +
      '<div class="flex items-center">' + tabsHtml + '</div>' +
      '<div class="flex items-center gap-1 px-2 py-1 shrink-0">' +
      '<button type="button" data-wb-center-tab="editor" class="wb-btn py-0.5 px-2 text-[11px] ' + (st.workbenchCenterTab === 'editor' ? 'wb-btn-primary' : '') + '">Source</button>' +
      '<button type="button" data-wb-center-tab="diff" class="wb-btn py-0.5 px-2 text-[11px] ' + (st.workbenchCenterTab === 'diff' ? 'wb-btn-primary' : '') + '">Diffs</button>' +
      '<button type="button" data-wb-center-tab="lineage" class="wb-btn py-0.5 px-2 text-[11px] ' + (st.workbenchCenterTab === 'lineage' ? 'wb-btn-primary' : '') + '">Lineage</button>' +
      '</div></div>' +
      centerBody +
      '</section>' +
      '<aside id="wb-ide-right-pane" class="wb-ide-pane wb-ide-right" aria-label="Agent Context Panel">' +
      '<div class="wb-panel-header"><span>Agent Context</span></div>' +
      agentPanelHtml +
      '</aside>' +
      '</div>' +
      '<section class="wb-ide-bottom ' + (st.workbenchBottomCollapsed ? 'collapsed' : '') + '" aria-label="Sandbox Execution Output">' +
      '<div class="flex items-center justify-between px-3 py-1 border-b border-white/5 bg-[#111724] text-[11px] overflow-x-auto">' +
      '<div class="flex items-center gap-1">' +
      '<button type="button" data-wb-bottom-tab="commands" class="px-2 py-0.5 rounded whitespace-nowrap ' + (st.workbenchBottomTab === 'commands' ? 'bg-white/10 text-white' : 'text-slate-400 hover:text-white') + '">Sandbox Output (' + (eo.commands || []).length + ')</button>' +
      '<button type="button" data-wb-bottom-tab="tests" class="px-2 py-0.5 rounded whitespace-nowrap ' + (st.workbenchBottomTab === 'tests' ? 'bg-white/10 text-white' : 'text-slate-400 hover:text-white') + '">Test Results (' + (eo.qa_reports || []).length + ')</button>' +
      '<button type="button" data-wb-bottom-tab="changes" class="px-2 py-0.5 rounded whitespace-nowrap ' + (st.workbenchBottomTab === 'changes' ? 'bg-white/10 text-white' : 'text-slate-400 hover:text-white') + '">Changes</button>' +
      '<button type="button" data-wb-bottom-tab="problems" class="px-2 py-0.5 rounded whitespace-nowrap ' + (st.workbenchBottomTab === 'problems' ? 'bg-white/10 text-white' : 'text-slate-400 hover:text-white') + '">Problems (' + (eo.problems || []).length + ')</button>' +
      '<button type="button" data-wb-bottom-tab="logs" class="px-2 py-0.5 rounded whitespace-nowrap ' + (st.workbenchBottomTab === 'logs' ? 'bg-white/10 text-white' : 'text-slate-400 hover:text-white') + '">Execution Logs</button>' +
      '</div>' +
      '<button type="button" id="wb-toggle-bottom" class="text-slate-400 hover:text-white text-[11px] font-mono ml-2 shrink-0">' + (st.workbenchBottomCollapsed ? 'Expand' : 'Collapse') + '</button>' +
      '</div>' +
      '<div class="flex-1 overflow-y-auto">' + bottomContent + '</div>' +
      '</section>' +
      '</div>'
    );
  }

  global.TorqViewsCore = {
    renderOverviewView: renderOverviewView,
    renderProjectsView: renderProjectsView,
    renderProjectWorkbenchView: renderProjectWorkbenchView,
  };
})(window);
