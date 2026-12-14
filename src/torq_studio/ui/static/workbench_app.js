/* TORQ STUDIO Factory Workbench Application Shell, Intro Experience & Context Synchronization */

(function (global) {
  'use strict';

  const INTRO_SEEN_KEY = 'torq_studio_intro_seen';

  const NAV_ITEMS = [
    { id: 'overview', label: 'Overview', icon: 'fa-gauge-high', shortcut: '1' },
    { id: 'projects', label: 'Projects', icon: 'fa-folder-tree', shortcut: '2' },
    { id: 'workbench', label: 'Project Workbench', icon: 'fa-code', shortcut: '3' },
    { id: 'workflows', label: 'Workflows', icon: 'fa-diagram-project', shortcut: '4' },
    { id: 'agents', label: 'Agents', icon: 'fa-robot', shortcut: '5' },
    { id: 'approvals', label: 'Approvals', icon: 'fa-shield-halved', shortcut: '6', badgeKey: 'approvals' },
    { id: 'artifacts', label: 'Artifacts', icon: 'fa-cubes', shortcut: '7' },
    { id: 'monitor', label: 'Execution Monitor', icon: 'fa-microchip', shortcut: '8', badgeKey: 'workers' },
    { id: 'timeline', label: 'Activity Timeline', icon: 'fa-timeline', shortcut: '9' },
    { id: 'settings', label: 'Settings', icon: 'fa-sliders', shortcut: '0' },
    { id: 'chat', label: 'Agent Chat', icon: 'fa-terminal', shortcut: '' },
  ];

  let refreshTimer = null;
  let introTimer = null;

  function dismissIntroOverlay(immediate) {
    const overlay = document.getElementById('torq-intro-overlay');
    if (!overlay) return;
    if (introTimer) {
      global.clearTimeout(introTimer);
      introTimer = null;
    }
    try {
      global.sessionStorage.setItem(INTRO_SEEN_KEY, '1');
    } catch (_e) {}
    if (immediate) {
      overlay.classList.add('hidden');
      return;
    }
    overlay.classList.add('leaving');
    global.setTimeout(function () {
      overlay.classList.add('hidden');
    }, 280);
  }

  function initIntroExperience() {
    const overlay = document.getElementById('torq-intro-overlay');
    if (!overlay) return;

    let alreadySeen = false;
    try {
      alreadySeen = global.sessionStorage.getItem(INTRO_SEEN_KEY) === '1';
    } catch (_e) {}

    const prefersReduced =
      typeof global.matchMedia === 'function' &&
      global.matchMedia('(prefers-reduced-motion: reduce)').matches;

    if (alreadySeen || prefersReduced) {
      overlay.classList.add('hidden');
      return;
    }

    overlay.classList.remove('hidden', 'leaving');
    const skipBtn = document.getElementById('torq-intro-skip-btn');
    if (skipBtn) {
      skipBtn.onclick = function () {
        dismissIntroOverlay(false);
      };
    }

    // Restrained ~1.35s startup intro — never blocks underlying data fetches
    introTimer = global.setTimeout(function () {
      dismissIntroOverlay(false);
    }, 1350);
  }

  function renderNavRail() {
    const rail = document.getElementById('studio-nav-rail');
    if (!rail) return;
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const { escapeHtml } = global.TorqAPI;

    rail.className =
      'wb-nav-rail' +
      (st.railCollapsed ? ' collapsed' : '') +
      (st.mobileRailOpen ? ' mobile-open' : '');

    let backdrop = document.getElementById('wb-rail-backdrop');
    if (!backdrop && st.mobileRailOpen) {
      backdrop = document.createElement('div');
      backdrop.id = 'wb-rail-backdrop';
      backdrop.className = 'wb-rail-backdrop open';
      backdrop.onclick = function () {
        st.mobileRailOpen = false;
        renderNavRail();
      };
      document.body.appendChild(backdrop);
    } else if (backdrop) {
      backdrop.className = 'wb-rail-backdrop' + (st.mobileRailOpen ? ' open' : '');
    }

    const activeWorkers =
      (st.monitor && st.monitor.utilization && st.monitor.utilization.active_developers) ||
      (st.overview && st.overview.resources && st.overview.resources.observed_active_developers) ||
      0;

    const buttonsHtml = NAV_ITEMS.map(function (item) {
      const active = st.route === item.id;
      let badgeHtml = '';
      if (item.badgeKey === 'approvals' && st.pendingApprovalsCount > 0) {
        badgeHtml = '<span class="wb-nav-badge pending">' + st.pendingApprovalsCount + '</span>';
      } else if (item.badgeKey === 'workers' && activeWorkers > 0) {
        badgeHtml = '<span class="wb-nav-badge">' + activeWorkers + '</span>';
      }
      return (
        '<button type="button" data-nav-route="' +
        escapeHtml(item.id) +
        '" title="' +
        escapeHtml(item.label + (item.shortcut ? ' (Alt+' + item.shortcut + ')' : '')) +
        '" class="wb-nav-item ' +
        (active ? 'active' : '') +
        '" ' +
        (active ? 'aria-current="page"' : '') +
        '>' +
        '<i class="fa-solid ' +
        escapeHtml(item.icon) +
        ' w-4 text-center text-[12px]" aria-hidden="true"></i>' +
        '<span class="wb-nav-label truncate">' +
        escapeHtml(item.label) +
        '</span>' +
        badgeHtml +
        '</button>'
      );
    }).join('');

    rail.innerHTML =
      '<div class="p-2 space-y-0.5 flex-1">' +
      '<div class="wb-nav-group-title px-2.5 py-1 text-[10px] uppercase tracking-wider text-slate-500 font-semibold">Factory Workbench</div>' +
      buttonsHtml +
      '</div>' +
      '<div class="p-2 border-t border-white/[0.06] space-y-1.5">' +
      '<div class="wb-nav-footer-meta px-1 flex items-center justify-between text-[10.5px] font-mono text-slate-400">' +
      '<span>SSE Stream</span><span id="wb-rail-sse">' + escapeHtml(st.sseStatus) + '</span>' +
      '</div>' +
      '<button type="button" id="wb-collapse-rail-btn" class="wb-nav-item" title="Collapse/Expand Navigation (Ctrl+B)">' +
      '<i class="fa-solid ' + (st.railCollapsed ? 'fa-angles-right' : 'fa-angles-left') + ' w-4 text-center text-[11px]"></i>' +
      '<span class="wb-nav-label">Collapse Rail</span>' +
      '</button></div>';

    rail.querySelectorAll('[data-nav-route]').forEach(function (btn) {
      btn.onclick = function () {
        navigateTo(btn.getAttribute('data-nav-route'));
      };
    });
    const colBtn = document.getElementById('wb-collapse-rail-btn');
    if (colBtn) {
      colBtn.onclick = function () {
        wb.toggleRail();
        renderNavRail();
      };
    }
  }

  function updateHeaderIndicators() {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const { escapeHtml, statusBadgeHtml } = global.TorqAPI;

    const wsHeaderEl = document.getElementById('header-ws-name');
    if (wsHeaderEl && st.activeWorkspaceName) {
      wsHeaderEl.textContent = st.activeWorkspaceName;
    }

    const projEl = document.getElementById('wb-header-proj-pill');
    if (projEl) {
      if (st.activeProjectName || st.activeProjectId) {
        projEl.classList.remove('hidden');
        projEl.innerHTML =
          '<i class="fa-solid fa-cube text-[9px] text-sky-400" aria-hidden="true"></i>' +
          '<span class="font-mono text-[11px] text-slate-200 truncate max-w-[130px]">' +
          escapeHtml(st.activeProjectName || st.activeProjectId) +
          '</span>';
      } else {
        projEl.classList.add('hidden');
      }
    }

    const wfEl = document.getElementById('wb-header-wf-pill');
    if (wfEl) {
      const wf = st.workflowDetail;
      if (wf) {
        wfEl.innerHTML =
          '<span class="font-mono text-[11px] text-sky-300 truncate max-w-[130px]">' +
          escapeHtml(wf.workflow_id) +
          '</span> ' +
          statusBadgeHtml(wf.status);
      } else {
        wfEl.innerHTML = '<span class="text-[11px] text-slate-500 font-mono">No Active Workflow</span>';
      }
    }

    const aprCountEl = document.getElementById('wb-header-apr-count');
    if (aprCountEl) {
      aprCountEl.textContent = String(st.pendingApprovalsCount || 0);
      aprCountEl.className =
        'px-1.5 py-0.2 rounded font-mono text-[10px] ' +
        (st.pendingApprovalsCount > 0 ? 'bg-amber-500/20 text-amber-300' : 'bg-white/10 text-slate-400');
    }

    const sseDot = document.getElementById('wb-header-sse-dot');
    const sseText = document.getElementById('wb-header-sse-label');
    if (sseDot && sseText) {
      sseText.textContent = st.sseStatus;
      sseDot.className =
        'w-1.5 h-1.5 rounded-full ' +
        (st.sseStatus === 'connected'
          ? 'bg-emerald-400'
          : st.sseStatus === 'reconnecting' || st.sseStatus === 'polling'
          ? 'bg-amber-400'
          : 'bg-red-400');
    }

    const railSse = document.getElementById('wb-rail-sse');
    if (railSse) railSse.textContent = st.sseStatus;
  }

  function syncModeContainers() {
    const st = global.TorqWorkbench.state;
    const wbRoot = document.getElementById('studio-workbench-root');
    const legacySidebar = document.getElementById('sidebar');
    const legacyMain = document.getElementById('main-content');
    const isChat = st.route === 'chat';

    if (wbRoot) wbRoot.classList.toggle('hidden', isChat);
    if (legacySidebar) legacySidebar.classList.toggle('hidden', !isChat);
    if (legacyMain) legacyMain.classList.toggle('hidden', !isChat);

    // Keep header clean by showing Chat-only buttons only in Agent Chat view
    const memBtn = document.getElementById('wb-header-memory-btn');
    const clrBtn = document.getElementById('wb-header-clear-chat-btn');
    if (memBtn) memBtn.classList.toggle('hidden', !isChat);
    if (clrBtn) clrBtn.classList.toggle('hidden', !isChat);
  }

  function renderCurrentView() {
    renderNavRail();
    updateHeaderIndicators();
    syncModeContainers();

    const st = global.TorqWorkbench.state;
    if (st.route === 'chat') return;

    const host = document.getElementById('studio-workbench-view');
    if (!host) return;

    const actions = {
      openWorkspaceSwitcher: function () {
        if (typeof global.openWorkspaceModal === 'function') global.openWorkspaceModal();
      },
      switchWorkspace: switchStudioWorkspace,
      refreshOverview: loadOverview,
      openHistoricalProjects: function () {
        st.projectScope = 'historical';
        navigateTo('projects');
      },
      setProjectScope: function (scope) {
        st.projectScope = (scope === 'historical' || scope === 'archived') ? scope : 'active';
        loadProjects(st.projectSearch);
      },
      setProjectStatusFilter: function (val) {
        st.projectStatusFilter = val || 'all';
        renderCurrentView();
      },
      setWorkflowScope: function (scope) {
        st.workflowScope = scope === 'historical' ? 'historical' : 'active';
        st.activeWorkflowId = null;
        st.workflowDetail = null;
        st.selectedStageId = null;
        loadWorkflows();
      },
      openNewProjectModal: openNewProjectModal,
      openProjectWorkbench: openProjectWorkbench,
      inspectProject: inspectProject,
      promptRenameProject: promptRenameProject,
      openProjectDeleteDialog: openProjectDeleteDialog,
      restoreProject: restoreProject,
      filterProjects: filterProjects,
      openWorkflow: openWorkflow,
      selectStage: selectStage,
      toggleAllStageExecs: function () {
        st.showAllStageExecs = !st.showAllStageExecs;
        renderCurrentView();
      },
      openExecutionDetail: openExecutionDetail,
      closeExecutionDetail: closeExecutionDetail,
      workflowAction: workflowAction,
      refreshAgents: loadAgents,
      inspectAgent: inspectAgent,
      toggleAgent: toggleAgent,
      refreshApprovals: loadApprovals,
      selectApproval: function (id) {
        st.selectedApprovalId = id;
        renderCurrentView();
      },
      decideApproval: decideApproval,
      filterArtifacts: filterArtifacts,
      openArtifact: openArtifact,
      openWorkspaceFile: openWorkspaceFile,
      closeWorkspaceTab: closeWorkspaceTab,
      filterWorkbenchFiles: filterWorkbenchFiles,
      setInFileSearch: function (val) {
        st.inFileSearch = val;
        renderCurrentView();
      },
      setCenterTab: setCenterTab,
      setBottomTab: function (tab) {
        st.workbenchBottomTab = tab;
        st.workbenchBottomCollapsed = false;
        renderCurrentView();
      },
      toggleBottomPanel: function () {
        st.workbenchBottomCollapsed = !st.workbenchBottomCollapsed;
        renderCurrentView();
      },
      refreshWorkspaceTree: function () {
        loadWorkbenchAssets();
      },
      setDiffMode: function (mode) {
        st.diffMode = mode;
        renderCurrentView();
      },
      refreshMonitor: loadExecutionMonitor,
      openMonitorDrilldown: loadMonitorDrilldown,
      setMonitorScope: function (val) {
        st.monitorScope = val || 'auto';
        st.monitorDrilldown = null;
        loadExecutionMonitor();
      },
      setMonitorTimeWindow: function (val) {
        st.monitorTimeWindow = val || 'all';
        st.monitorDrilldown = null;
        loadExecutionMonitor();
      },
      closeMonitorDrilldown: function () {
        st.monitorDrilldown = null;
        renderCurrentView();
      },
      refreshTimeline: loadTimelineEvents,
      setEventTypeFilter: function (val) {
        st.eventTypeFilter = val || 'all';
        renderCurrentView();
      },
      refreshSettings: loadSettings,
      recoverWorkflows: recoverWorkflows,
      retryStage: retryStage,
      testProvider: testProvider,
      setPrimaryProvider: setPrimaryProvider,
    };

    const VC = global.TorqViewsCore;
    const VF = global.TorqViewsFactory;

    if (st.route === 'overview') {
      host.innerHTML = VC.renderOverviewView(st, actions);
    } else if (st.route === 'projects') {
      host.innerHTML = VC.renderProjectsView(st, actions);
    } else if (st.route === 'workbench') {
      host.innerHTML = VC.renderProjectWorkbenchView(st, actions);
    } else if (st.route === 'workflows') {
      host.innerHTML = VF.renderWorkflowsView(st, actions);
    } else if (st.route === 'agents') {
      host.innerHTML = VF.renderAgentsView(st, actions);
    } else if (st.route === 'approvals') {
      host.innerHTML = VF.renderApprovalsView(st, actions);
    } else if (st.route === 'artifacts') {
      host.innerHTML = VF.renderArtifactsView(st, actions);
    } else if (st.route === 'monitor') {
      host.innerHTML = VF.renderExecutionMonitorView(st, actions);
    } else if (st.route === 'timeline') {
      host.innerHTML = VF.renderTimelineView(st, actions);
    } else if (st.route === 'settings') {
      host.innerHTML = VF.renderSettingsView(st, actions);
    }
  }

  function renderIfOnRoute(expectedRoutes) {
    const st = global.TorqWorkbench.state;
    const allowed = Array.isArray(expectedRoutes) ? expectedRoutes : [expectedRoutes];
    if (allowed.indexOf(st.route) !== -1) {
      renderCurrentView();
    } else {
      renderNavRail();
      updateHeaderIndicators();
    }
  }

  // ── Workspace Context Synchronization ────────────────────────────

  function _wsParams(extra) {
    const st = global.TorqWorkbench.state;
    const params = new URLSearchParams(extra || {});
    if (st.activeWorkspaceRoot) {
      params.set('workspace_root', st.activeWorkspaceRoot);
    }
    return params;
  }

  async function syncActiveWorkspaceContext() {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    try {
      const ctx = await global.TorqAPI.requestJson('/api/studio/workspaces/active');
      if (ctx && ctx.workspace_root) {
        st.activeWorkspaceRoot = ctx.workspace_root;
        st.activeWorkspaceName = ctx.workspace_name;
        st.activeWorkspaceIsGit = !!ctx.is_git_repo;
        updateHeaderIndicators();
      }
    } catch (_e) {}
  }

  async function onWorkspaceSwitched(nextRoot, nextName, isGit) {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    if (!nextRoot) {
      await syncActiveWorkspaceContext();
      nextRoot = st.activeWorkspaceRoot;
      nextName = st.activeWorkspaceName;
      isGit = st.activeWorkspaceIsGit;
    }
    const prevKey = String(st.activeWorkspaceRoot || '').trim().toLowerCase();
    const nextKey = String(nextRoot || '').trim().toLowerCase();
    if (prevKey && nextKey && prevKey === nextKey && st.overview) {
      return;
    }

    wb.resetForWorkspaceSwitch(nextRoot, nextName, isGit);
    if (global.TorqStudioStream) {
      global.TorqStudioStream.setContext({
        workflowId: null,
        workspaceRoot: st.activeWorkspaceRoot,
      });
    }
    renderCurrentView();
    if (st.route !== 'chat') {
      await loadRouteData(st.route);
    }
  }

  async function switchStudioWorkspace(path) {
    if (!path) return;
    if (typeof global.switchWorkspace === 'function') {
      await global.switchWorkspace(path);
      return;
    }
    try {
      const res = await global.TorqAPI.requestJson('/api/studio/workspaces/switch', {
        method: 'POST',
        body: { path: path },
      });
      await onWorkspaceSwitched(res.workspace_root, res.workspace_name, res.is_git_repo);
      global.TorqAPI.showToast('Switched workspace to ' + (res.workspace_name || res.workspace_root), 'info');
    } catch (err) {
      global.TorqAPI.showToast('Workspace switch failed: ' + err.message, 'error');
    }
  }

  // ── Data Loaders (Workspace-Scoped & Stale-Response Guarded) ─────

  async function loadOverview() {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const tok = wb.nextRequestToken('overview');
    wb.setLoading('overview', true);
    wb.setError('overview', null);
    renderCurrentView();
    try {
      const params = _wsParams({ scope: 'active' });
      const data = await global.TorqAPI.requestJson('/api/studio/overview?' + params.toString());
      if (!wb.isRequestCurrent('overview', tok)) return;

      st.overview = data;
      if (data.active_workspace) {
        st.activeWorkspaceRoot = data.active_workspace.workspace_root;
        st.activeWorkspaceName = data.active_workspace.workspace_name;
        st.activeWorkspaceIsGit = !!data.active_workspace.is_git_repo;
      }
      st.pendingApprovalsCount = (data.metrics && data.metrics.pending_approvals) || 0;

      // Validate that selected project/workflow actually belongs to active workspace
      const wsProjIds = new Set((data.recent_projects || []).map(function (p) { return p.project_id; }));
      if (st.activeProjectId && data.recent_projects && !wsProjIds.has(st.activeProjectId)) {
        const curDet = st.selectedProjectDetail;
        if (curDet && curDet.belongs_to_active_workspace === false) {
          st.activeProjectId = null;
          st.activeProjectName = null;
          st.selectedProjectDetail = null;
        }
      }
      if (!st.activeWorkflowId && data.recent_workflows && data.recent_workflows.length) {
        await loadWorkflowDetail(data.recent_workflows[0].workflow_id, { silent: true });
      }
    } catch (err) {
      if (!wb.isRequestCurrent('overview', tok)) return;
      wb.setError('overview', err.message);
    } finally {
      if (wb.isRequestCurrent('overview', tok)) {
        wb.setLoading('overview', false);
        renderIfOnRoute('overview');
      }
    }
  }

  async function loadProjects(query) {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const tok = wb.nextRequestToken('projects');
    wb.setLoading('projects', true);
    wb.setError('projects', null);
    st.projectSearch = query || '';
    renderCurrentView();
    try {
      const scopeMode = st.projectScope || 'active';
      const apiScope = scopeMode === 'historical' ? 'historical' : 'active';
      const params = new URLSearchParams({ scope: apiScope });
      if (apiScope === 'active' && st.activeWorkspaceRoot) {
        params.set('workspace_root', st.activeWorkspaceRoot);
        params.set('status', scopeMode === 'archived' ? 'archived' : 'active');
      }
      if (query && query.trim()) {
        params.set('q', query.trim());
      }
      const data = await global.TorqAPI.requestJson('/api/studio/projects?' + params.toString());
      if (!wb.isRequestCurrent('projects', tok)) return;

      st.projects = data.projects || [];
      st.projectsMeta = {
        active_workspace_root: data.active_workspace_root || st.activeWorkspaceRoot || '',
        active_workspace_name: data.active_workspace_name || st.activeWorkspaceName || '',
        active_workspace_project_count: data.active_workspace_project_count || 0,
        archived_project_count: data.archived_project_count || 0,
        historical_project_count: data.historical_project_count || 0,
      };
      if (data.active_workspace_root) {
        st.activeWorkspaceRoot = data.active_workspace_root;
        st.activeWorkspaceName = data.active_workspace_name;
      }

      // Clear stale selected project detail if it no longer belongs to current scope
      if (st.selectedProjectDetail && st.selectedProjectDetail.project) {
        const selId = st.selectedProjectDetail.project.project_id;
        const stillInScope = apiScope === 'historical' || st.selectedProjectDetail.belongs_to_active_workspace !== false;
        const present = st.projects.some(function (p) { return p.project_id === selId; });
        if (!stillInScope && !present) {
          st.selectedProjectDetail = null;
          st.activeProjectId = null;
          st.activeProjectName = null;
        }
      }
    } catch (err) {
      if (!wb.isRequestCurrent('projects', tok)) return;
      wb.setError('projects', err.message);
    } finally {
      if (wb.isRequestCurrent('projects', tok)) {
        wb.setLoading('projects', false);
        renderIfOnRoute('projects');
      }
    }
  }

  function filterProjects(q) {
    global.TorqWorkbench.state.projectSearch = q || '';
    if (refreshTimer) global.clearTimeout(refreshTimer);
    refreshTimer = global.setTimeout(function () {
      loadProjects(q);
    }, 200);
  }

  async function inspectProject(projectId) {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const tok = wb.nextRequestToken('projectDetail');
    try {
      const data = await global.TorqAPI.requestJson('/api/studio/projects/' + encodeURIComponent(projectId));
      if (!wb.isRequestCurrent('projectDetail', tok)) return;
      st.selectedProjectDetail = data;
      st.activeProjectId = projectId;
      st.activeProjectName = data.project ? data.project.name : projectId;
      renderCurrentView();
    } catch (err) {
      global.TorqAPI.showToast('Failed to inspect project: ' + err.message, 'error');
    }
  }

  function _clearRemovedProjectSelection(projectId) {
    const st = global.TorqWorkbench.state;
    if (st.selectedProjectDetail && st.selectedProjectDetail.project && st.selectedProjectDetail.project.project_id === projectId) {
      st.selectedProjectDetail = null;
    }
    if (st.activeProjectId === projectId) {
      st.activeProjectId = null;
      st.activeProjectName = null;
      if (st.workflowDetail && st.workflowDetail.project && st.workflowDetail.project.project_id === projectId) {
        st.activeWorkflowId = null;
        st.workflowDetail = null;
        st.selectedStageId = null;
        st.lineageData = null;
      }
    }
  }

  async function promptRenameProject(projectId) {
    const api = global.TorqAPI;
    const st = global.TorqWorkbench.state;
    const target = (st.projects || []).find(function (p) { return p.project_id === projectId; }) ||
      (st.selectedProjectDetail && st.selectedProjectDetail.project && st.selectedProjectDetail.project.project_id === projectId ? st.selectedProjectDetail.project : null);
    if (!target) {
      api.showToast('Project details unavailable for rename.', 'error');
      return;
    }

    const existing = document.getElementById('wb-proj-rename-modal');
    if (existing) existing.remove();

    const modal = document.createElement('div');
    modal.id = 'wb-proj-rename-modal';
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    modal.setAttribute('aria-label', 'Rename Project');
    modal.className = 'fixed inset-0 modal-backdrop flex items-center justify-center p-4';
    modal.style.zIndex = '75';
    modal.innerHTML =
      '<div class="wb-panel max-w-md w-full p-5 space-y-3 shadow-2xl">' +
      '<div class="flex items-center justify-between border-b border-white/[0.08] pb-2.5">' +
      '<h2 class="text-sm font-semibold text-white">Rename Project</h2>' +
      '<button type="button" id="wb-ren-close" aria-label="Close dialog" class="text-slate-400 hover:text-white">&times;</button>' +
      '</div>' +
      '<div class="text-[11px] font-mono text-slate-400">' + api.escapeHtml(target.project_id) + ' &middot; ' + api.escapeHtml(target.workspace_root) + '</div>' +
      '<div class="space-y-1">' +
      '<label for="wb-ren-name-input" class="text-xs text-slate-300 font-medium">Project Name</label>' +
      '<input id="wb-ren-name-input" type="text" maxlength="120" value="' + api.escapeHtml(target.name) + '" class="wb-input w-full">' +
      '</div>' +
      '<div id="wb-ren-err" class="text-xs text-red-300 font-mono hidden"></div>' +
      '<div class="flex justify-end gap-2 pt-2">' +
      '<button type="button" id="wb-ren-cancel" class="wb-btn">Cancel</button>' +
      '<button type="button" id="wb-ren-save" class="wb-btn wb-btn-primary">Save Name</button>' +
      '</div></div>';
    document.body.appendChild(modal);

    const input = document.getElementById('wb-ren-name-input');
    const errEl = document.getElementById('wb-ren-err');
    const saveBtn = document.getElementById('wb-ren-save');
    document.getElementById('wb-ren-close').onclick = function () { modal.remove(); };
    document.getElementById('wb-ren-cancel').onclick = function () { modal.remove(); };
    modal.onclick = function (e) { if (e.target === modal) modal.remove(); };
    if (input) {
      input.focus();
      input.select();
    }
    saveBtn.onclick = async function () {
      const nextName = input ? input.value.trim() : '';
      if (!nextName) {
        errEl.textContent = 'Project name cannot be blank.';
        errEl.classList.remove('hidden');
        return;
      }
      saveBtn.disabled = true;
      saveBtn.textContent = 'Saving...';
      try {
        await api.requestJson('/api/studio/projects/' + encodeURIComponent(projectId), {
          method: 'PATCH',
          body: {
            name: nextName,
            expected_workspace_root: target.workspace_root,
            actor_id: 'user',
          },
        });
        if (st.activeProjectId === projectId) st.activeProjectName = nextName;
        if (st.selectedProjectDetail && st.selectedProjectDetail.project && st.selectedProjectDetail.project.project_id === projectId) {
          await inspectProject(projectId);
        }
        await loadProjects(st.projectSearch);
        modal.remove();
        loadWorkflows();
        loadOverview();
        api.showToast('Renamed project to "' + nextName + '".', 'info');
      } catch (err) {
        errEl.textContent = err.message;
        errEl.classList.remove('hidden');
        saveBtn.disabled = false;
        saveBtn.textContent = 'Save Name';
      }
    };
  }

  async function restoreProject(projectId) {
    const api = global.TorqAPI;
    const st = global.TorqWorkbench.state;
    const target = (st.projects || []).find(function (p) { return p.project_id === projectId; }) ||
      (st.selectedProjectDetail && st.selectedProjectDetail.project ? st.selectedProjectDetail.project : null);
    try {
      await api.requestJson('/api/studio/projects/' + encodeURIComponent(projectId) + '/restore', {
        method: 'POST',
        body: {
          actor_id: 'user',
          expected_workspace_root: target ? target.workspace_root : st.activeWorkspaceRoot,
        },
      });
      await Promise.all([loadProjects(st.projectSearch), loadOverview()]);
      if (st.selectedProjectDetail && st.selectedProjectDetail.project && st.selectedProjectDetail.project.project_id === projectId) {
        await inspectProject(projectId);
      }
      api.showToast('Project restored to active workspace registry.', 'info');
    } catch (err) {
      api.showToast('Restore failed: ' + err.message, 'error');
    }
  }

  async function openProjectDeleteDialog(projectId, initialMode) {
    const api = global.TorqAPI;
    const st = global.TorqWorkbench.state;
    const target = (st.projects || []).find(function (p) { return p.project_id === projectId; }) ||
      (st.selectedProjectDetail && st.selectedProjectDetail.project && st.selectedProjectDetail.project.project_id === projectId ? st.selectedProjectDetail.project : null);
    const expRoot = target ? target.workspace_root : st.activeWorkspaceRoot;

    const existing = document.getElementById('wb-proj-delete-modal');
    if (existing) existing.remove();

    let preview = null;
    try {
      const q = expRoot ? '?expected_workspace_root=' + encodeURIComponent(expRoot) : '';
      preview = await api.requestJson('/api/studio/projects/' + encodeURIComponent(projectId) + '/deletion-preview' + q);
    } catch (err) {
      api.showToast('Cannot inspect project lifecycle safety: ' + err.message, 'error');
      return;
    }

    const alreadyArchived = String(preview.status || '').toLowerCase() === 'archived';
    let mode = (initialMode === 'permanent' || alreadyArchived) ? 'permanent' : 'archive';
    const counts = preview.counts || {};
    const blockersHtml = preview.blocked
      ? '<div class="wb-error-banner mb-0" role="alert"><div class="space-y-1"><div class="font-semibold text-red-100">Deletion Blocked During Active Execution</div><div class="text-[11px] text-red-200">' + api.escapeHtml((preview.blocker_reasons || []).join('; ')) + '</div><div class="text-[11px] text-red-200/80">Cancel or wait for running workflows, leases, and worktrees to complete before archiving or deleting.</div></div></div>'
      : '';

    const modal = document.createElement('div');
    modal.id = 'wb-proj-delete-modal';
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    modal.setAttribute('aria-label', 'Project Lifecycle & Deletion Confirmation');
    modal.className = 'fixed inset-0 modal-backdrop flex items-center justify-center p-4';
    modal.style.zIndex = '75';

    modal.innerHTML =
      '<div class="wb-panel max-w-lg w-full p-5 space-y-3.5 shadow-2xl max-h-[90vh] overflow-y-auto">' +
      '<div class="flex items-center justify-between border-b border-white/[0.08] pb-2.5">' +
      '<div><h2 class="text-sm font-semibold text-white">Delete Project: ' + api.escapeHtml(preview.project_name) + '</h2>' +
      '<div class="text-[11px] font-mono text-slate-400">' + api.escapeHtml(preview.project_id) + '</div></div>' +
      '<button type="button" id="wb-del-close" aria-label="Close dialog" class="text-slate-400 hover:text-white">&times;</button>' +
      '</div>' +
      '<div class="p-2.5 rounded border border-white/[0.07] bg-white/[0.02] text-xs space-y-1">' +
      '<div class="flex justify-between gap-2"><span class="text-slate-400">Authorized Workspace</span><span class="font-mono text-slate-200 truncate max-w-xs" title="' + api.escapeHtml(preview.workspace_root) + '">' + api.escapeHtml(preview.workspace_root) + '</span></div>' +
      '<div class="flex justify-between gap-2"><span class="text-slate-400">Owned Records</span><span class="font-mono text-slate-200">' + (counts.workflow_count || 0) + ' workflow(s) &middot; ' + (counts.artifact_count || 0) + ' artifact(s) &middot; ' + (counts.execution_count || 0) + ' run(s)</span></div>' +
      '<div class="flex justify-between gap-2"><span class="text-slate-400">Workspace Files on Disk</span><span class="font-mono text-emerald-300">Preserved (never deleted)</span></div>' +
      '</div>' +
      blockersHtml +
      '<div class="space-y-2">' +
      (!alreadyArchived
        ? '<label class="flex items-start gap-2.5 p-2.5 rounded border border-white/[0.08] bg-white/[0.02] cursor-pointer">' +
          '<input type="radio" name="wb-del-mode" value="archive" ' + (mode === 'archive' ? 'checked' : '') + ' class="mt-0.5">' +
          '<div class="text-xs"><div class="font-semibold text-white">Archive Project <span class="wb-badge wb-badge-success ml-1">Safe Default · Reversible</span></div>' +
          '<div class="text-slate-400 mt-0.5">Hides from the active project list while keeping 100% of workflows, immutable SHA-256 artifacts, and audit history.</div></div></label>'
        : '') +
      '<label class="flex items-start gap-2.5 p-2.5 rounded border border-red-500/25 bg-red-950/15 cursor-pointer">' +
      '<input type="radio" name="wb-del-mode" value="permanent" ' + (mode === 'permanent' ? 'checked' : '') + ' class="mt-0.5">' +
      '<div class="text-xs"><div class="font-semibold text-red-200">Permanently Delete Project &amp; Owned Records <span class="wb-badge wb-badge-danger ml-1">Irreversible</span></div>' +
      '<div class="text-slate-400 mt-0.5">Removes this project record and its owned workflows/artifacts/executions from <span class="font-mono">studio.db</span>. Immutable audit log and source files on disk remain untouched.</div></div></label>' +
      '</div>' +
      '<div id="wb-del-confirm-wrap" class="' + (mode === 'permanent' ? '' : 'hidden') + ' space-y-1">' +
      '<label for="wb-del-confirm-input" class="text-xs text-slate-300">Type <span class="font-mono text-white">' + api.escapeHtml(preview.project_name) + '</span> to confirm permanent deletion:</label>' +
      '<input id="wb-del-confirm-input" type="text" placeholder="' + api.escapeHtml(preview.project_name) + '" class="wb-input w-full font-mono">' +
      '</div>' +
      '<div id="wb-del-err" class="text-xs text-red-300 font-mono hidden"></div>' +
      '<div class="flex justify-end gap-2 pt-2 border-t border-white/[0.07]">' +
      '<button type="button" id="wb-del-cancel" class="wb-btn">Cancel</button>' +
      '<button type="button" id="wb-del-submit" class="wb-btn ' + (mode === 'permanent' ? 'wb-btn-danger' : 'wb-btn-primary') + '"' + (preview.blocked ? ' disabled' : '') + '>' + (mode === 'permanent' ? 'Permanently Delete' : 'Archive Project') + '</button>' +
      '</div></div>';

    document.body.appendChild(modal);

    const confirmWrap = document.getElementById('wb-del-confirm-wrap');
    const confirmInput = document.getElementById('wb-del-confirm-input');
    const submitBtn = document.getElementById('wb-del-submit');
    const errEl = document.getElementById('wb-del-err');
    document.getElementById('wb-del-close').onclick = function () { modal.remove(); };
    document.getElementById('wb-del-cancel').onclick = function () { modal.remove(); };
    modal.onclick = function (e) { if (e.target === modal) modal.remove(); };

    modal.querySelectorAll('input[name="wb-del-mode"]').forEach(function (radio) {
      radio.onchange = function () {
        mode = radio.value;
        if (mode === 'permanent') {
          confirmWrap.classList.remove('hidden');
          submitBtn.textContent = 'Permanently Delete';
          submitBtn.className = 'wb-btn wb-btn-danger';
        } else {
          confirmWrap.classList.add('hidden');
          submitBtn.textContent = 'Archive Project';
          submitBtn.className = 'wb-btn wb-btn-primary';
        }
      };
    });

    submitBtn.onclick = async function () {
      if (preview.blocked) return;
      errEl.classList.add('hidden');
      const confirmName = confirmInput ? confirmInput.value.trim() : '';
      if (mode === 'permanent' && confirmName !== preview.project_name) {
        errEl.textContent = 'Enter the exact project name to confirm permanent deletion.';
        errEl.classList.remove('hidden');
        return;
      }
      submitBtn.disabled = true;
      submitBtn.textContent = mode === 'permanent' ? 'Deleting...' : 'Archiving...';
      try {
        await api.requestJson('/api/studio/projects/' + encodeURIComponent(projectId), {
          method: 'DELETE',
          body: {
            mode: mode,
            actor_id: 'user',
            expected_workspace_root: preview.workspace_root,
            confirm_project_name: mode === 'permanent' ? confirmName : null,
            reason: 'user action via Studio Workbench',
          },
        });
        _clearRemovedProjectSelection(projectId);
        await loadProjects(st.projectSearch);
        modal.remove();
        loadWorkflows();
        loadOverview();
        api.showToast(
          mode === 'permanent'
            ? 'Permanently deleted "' + preview.project_name + '" from Studio registry.'
            : 'Archived "' + preview.project_name + '" (workflows & files preserved).',
          'info'
        );
      } catch (err) {
        errEl.textContent = err.message;
        errEl.classList.remove('hidden');
        submitBtn.disabled = false;
        submitBtn.textContent = mode === 'permanent' ? 'Permanently Delete' : 'Archive Project';
      }
    };
  }

  async function openProjectWorkbench(projectId) {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    st.activeProjectId = projectId;
    try {
      const detail = await global.TorqAPI.requestJson('/api/studio/projects/' + encodeURIComponent(projectId));
      st.selectedProjectDetail = detail;
      st.activeProjectName = detail.project ? detail.project.name : projectId;
      if (detail.workflows && detail.workflows.length) {
        await loadWorkflowDetail(detail.workflows[0].workflow_id);
      } else {
        st.activeWorkflowId = null;
        st.workflowDetail = null;
        st.diffs = null;
        st.executionOutputs = null;
      }
    } catch (_err) {}
    wb.setRoute('workbench');
    await loadWorkbenchAssets();
  }

  async function loadWorkflows() {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const tok = wb.nextRequestToken('workflows');
    wb.setLoading('workflows', true);
    wb.setError('workflows', null);
    renderCurrentView();
    try {
      const scope = st.workflowScope === 'historical' ? 'historical' : 'active';
      const params = new URLSearchParams({ scope: scope });
      if (scope === 'active' && st.activeWorkspaceRoot) {
        params.set('workspace_root', st.activeWorkspaceRoot);
      }
      const data = await global.TorqAPI.requestJson('/api/studio/workflows?' + params.toString());
      if (!wb.isRequestCurrent('workflows', tok)) return;
      st.workflows = data.workflows || [];

      if (st.activeWorkflowId && !st.workflows.some(function (w) { return w.workflow_id === st.activeWorkflowId; })) {
        if (st.workflowDetail && st.workflowDetail.belongs_to_active_workspace === false && scope === 'active') {
          st.activeWorkflowId = null;
          st.workflowDetail = null;
          st.selectedStageId = null;
        }
      }
      if (!st.activeWorkflowId && st.workflows.length) {
        await loadWorkflowDetail(st.workflows[0].workflow_id, { silent: st.route !== 'workflows' });
      }
    } catch (err) {
      if (!wb.isRequestCurrent('workflows', tok)) return;
      wb.setError('workflows', err.message);
    } finally {
      if (wb.isRequestCurrent('workflows', tok)) {
        wb.setLoading('workflows', false);
        renderIfOnRoute('workflows');
      }
    }
  }

  async function loadWorkflowDetail(workflowId, opts) {
    if (!workflowId) return;
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const tok = wb.nextRequestToken('workflowDetail');
    try {
      const detail = await global.TorqAPI.requestJson('/api/studio/workflows/' + encodeURIComponent(workflowId));
      if (!wb.isRequestCurrent('workflowDetail', tok)) return;
      st.activeWorkflowId = detail.workflow_id;
      if (detail.project && detail.project.project_id) {
        st.activeProjectId = detail.project.project_id;
        st.activeProjectName = detail.project.name;
      }
      st.workflowDetail = detail;
      if (!st.selectedStageId) st.selectedStageId = detail.current_stage_id;
      try {
        const lin = await global.TorqAPI.requestJson('/api/studio/workflows/' + encodeURIComponent(workflowId) + '/lineage');
        if (wb.isRequestCurrent('workflowDetail', tok)) st.lineageData = lin;
      } catch (_e) {}
      if (opts && opts.silent) {
        renderNavRail();
        updateHeaderIndicators();
      } else {
        renderIfOnRoute(['workflows', 'workbench', 'overview']);
      }
    } catch (err) {
      if (wb.isRequestCurrent('workflowDetail', tok)) {
        global.TorqAPI.showToast('Failed to load workflow: ' + err.message, 'error');
      }
    }
  }

  async function openWorkflow(workflowId) {
    global.TorqWorkbench.setRoute('workflows');
    await Promise.all([loadWorkflows(), loadWorkflowDetail(workflowId)]);
  }

  function selectStage(stageId) {
    global.TorqWorkbench.state.selectedStageId = stageId;
    renderCurrentView();
  }

  let _execReturnFocusEl = null;

  function _bindExecutionDrawerHandlers() {
    const st = global.TorqWorkbench.state;
    const backdrop = document.getElementById('wb-exec-drawer-backdrop');
    if (backdrop) {
      backdrop.onclick = function (e) {
        if (e.target === backdrop) closeExecutionDetail();
      };
    }
    const closeBtn = document.getElementById('wb-exec-drawer-close');
    const drawerEl = document.getElementById('wb-exec-drawer');
    if (closeBtn) {
      closeBtn.onclick = closeExecutionDetail;
      if (!document.activeElement || (drawerEl && !drawerEl.contains(document.activeElement))) {
        closeBtn.focus();
      }
    }
    const copyBtn = document.getElementById('wb-exec-drawer-copy');
    if (copyBtn && st.executionInspector && st.executionInspector.executionId) {
      copyBtn.onclick = async function () {
        const idTxt = st.executionInspector.executionId;
        try {
          if (global.navigator && global.navigator.clipboard && global.navigator.clipboard.writeText) {
            await global.navigator.clipboard.writeText(idTxt);
          }
          global.TorqAPI.showToast('Copied execution ID: ' + idTxt, 'success', { key: 'exec-copy-' + idTxt });
        } catch (_err) {
          global.TorqAPI.showToast('Execution ID: ' + idTxt, 'info');
        }
      };
    }
    const retryBtn = document.getElementById('wb-exec-drawer-retry');
    if (retryBtn && st.executionInspector) {
      retryBtn.onclick = function () {
        if (st.executionInspector.loading) return;
        openExecutionDetail(
          st.executionInspector.executionId,
          st.executionInspector.workflowId,
          null,
          { force: true }
        );
      };
    }
    const wiBtn = document.getElementById('wb-exec-trace-wi');
    if (wiBtn) {
      wiBtn.onclick = function () {
        closeExecutionDetail();
        navigateTo('monitor');
      };
    }
    const provBtn = document.getElementById('wb-exec-trace-prov');
    if (provBtn) {
      provBtn.onclick = function () {
        closeExecutionDetail();
        navigateTo('monitor').then(function () {
          loadMonitorDrilldown('provider_requests');
        });
      };
    }
    document.querySelectorAll('[data-exec-open-art]').forEach(function (el) {
      el.onclick = function () {
        const aid = el.getAttribute('data-exec-open-art');
        const ver = el.getAttribute('data-exec-open-ver');
        closeExecutionDetail();
        openArtifact(aid, ver);
      };
    });
    document.querySelectorAll('[data-exec-tl-filter]').forEach(function (el) {
      el.onclick = function () {
        if (!st.executionInspector) return;
        st.executionInspector.timelineFilter = el.getAttribute('data-exec-tl-filter') || 'all';
        renderExecutionDrawerDom();
      };
    });
  }

  function renderExecutionDrawerDom() {
    const st = global.TorqWorkbench.state;
    let host = document.getElementById('wb-exec-drawer-host');
    if (!st.executionInspector || !st.executionInspector.open) {
      if (host) host.remove();
      return;
    }
    if (!host) {
      host = document.createElement('div');
      host.id = 'wb-exec-drawer-host';
      document.body.appendChild(host);
    }
    const VF = global.TorqViewsFactory;
    host.innerHTML = VF && VF.renderExecutionDetailDrawer ? VF.renderExecutionDetailDrawer(st, {}) : '';
    _bindExecutionDrawerHandlers();
  }

  function closeExecutionDetail() {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    wb.nextRequestToken('executionInspector');
    if (st.executionInspector) {
      st.executionInspector.open = false;
      st.executionInspector.loading = false;
    }
    renderExecutionDrawerDom();
    if (_execReturnFocusEl && typeof _execReturnFocusEl.focus === 'function' && document.contains(_execReturnFocusEl)) {
      _execReturnFocusEl.focus();
    }
    _execReturnFocusEl = null;
  }

  async function openExecutionDetail(executionId, workflowId, triggerEl, opts) {
    if (!executionId) return;
    if (triggerEl) _execReturnFocusEl = triggerEl;
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const wfId = workflowId || (st.workflowDetail && st.workflowDetail.workflow_id) || st.activeWorkflowId || null;
    if (
      !(opts && opts.force) &&
      st.executionInspector &&
      st.executionInspector.open &&
      st.executionInspector.loading &&
      st.executionInspector.executionId === executionId &&
      st.executionInspector.workflowId === wfId
    ) {
      return;
    }
    const tok = wb.nextRequestToken('executionInspector');
    st.executionInspector = {
      open: true,
      loading: true,
      executionId: executionId,
      workflowId: wfId,
      data: null,
      error: null,
      errorStatus: null,
      timelineFilter: 'all',
    };
    renderExecutionDrawerDom();
    try {
      const qs = new global.URLSearchParams();
      const wfScope = st.workflowScope === 'historical' || (st.workflowDetail && st.workflowDetail.belongs_to_active_workspace === false)
        ? 'historical'
        : 'active';
      qs.set('scope', wfScope);
      if (st.activeWorkspaceRoot) {
        qs.set('workspace_root', st.activeWorkspaceRoot);
      }
      const query = qs.toString() ? ('?' + qs.toString()) : '';
      const url = wfId
        ? '/api/studio/workflows/' + encodeURIComponent(wfId) + '/executions/' + encodeURIComponent(executionId) + query
        : '/api/studio/executions/' + encodeURIComponent(executionId) + query;
      const data = await global.TorqAPI.requestJson(url);
      if (!wb.isRequestCurrent('executionInspector', tok)) return;
      if (st.executionInspector && st.executionInspector.open) {
        st.executionInspector.loading = false;
        st.executionInspector.data = data;
        st.executionInspector.error = null;
        st.executionInspector.errorStatus = null;
        renderExecutionDrawerDom();
      }
    } catch (err) {
      if (!wb.isRequestCurrent('executionInspector', tok)) return;
      if (st.executionInspector && st.executionInspector.open) {
        st.executionInspector.loading = false;
        st.executionInspector.error = err.message || 'Unable to load execution details.';
        st.executionInspector.errorStatus = err.status || null;
        renderExecutionDrawerDom();
      }
    }
  }

  async function workflowAction(workflowId, action) {
    const api = global.TorqAPI;
    if (action === 'cancel') {
      const ok = await api.confirmDialog(
        'Cancel SDLC Workflow?',
        'Cancelling workflow ' + workflowId + ' stops pending approvals and active waves cleanly.',
        'Cancel Workflow',
        true
      );
      if (!ok) return;
    }
    try {
      await api.requestJson('/api/studio/workflows/' + encodeURIComponent(workflowId) + '/' + action, {
        method: 'POST',
        body: { actor_id: 'user' },
      });
      api.showToast('Workflow ' + action + ' submitted.', 'info');
      await Promise.all([loadWorkflowDetail(workflowId), loadWorkflows(), loadOverview()]);
    } catch (err) {
      api.showToast('Action failed: ' + err.message, 'error');
    }
  }

  const _retryInFlight = new Set();

  function _openManualRecoveryModal(preflight) {
    const { escapeHtml, statusBadgeHtml } = global.TorqAPI;
    return new Promise(function (resolve) {
      let existing = document.getElementById('wb-manual-recovery-modal');
      if (existing) existing.remove();
      const prevFocus = document.activeElement;
      const modal = document.createElement('div');
      modal.id = 'wb-manual-recovery-modal';
      modal.setAttribute('role', 'dialog');
      modal.setAttribute('aria-modal', 'true');
      modal.setAttribute('aria-labelledby', 'wb-mr-title');
      modal.className = 'fixed inset-0 modal-backdrop flex items-center justify-center p-4';
      modal.style.zIndex = '82';

      const warnings = preflight.warnings || [];
      const providers = preflight.providers || [];
      const providerPills = providers
        .map(function (p) {
          const ok = p.configured && p.inference_permitted && ['Offline', 'Model Missing', 'Invalid Credentials'].indexOf(p.status_label) === -1;
          return '<span class="wb-badge ' + (ok ? 'wb-badge-success' : 'wb-badge-muted') + '">' + escapeHtml(p.provider + ' · ' + p.status_label + ' (' + p.timeout_seconds + 's)') + '</span>';
        })
        .join(' ');

      modal.innerHTML =
        '<div class="wb-panel max-w-lg w-full p-5 space-y-3.5 shadow-2xl border border-white/15">' +
        '<div class="flex items-start justify-between gap-2 border-b border-white/10 pb-2.5">' +
        '<div>' +
        '<div class="text-[10.5px] font-mono uppercase text-amber-300">Bounded Manual Stage Recovery</div>' +
        '<h3 id="wb-mr-title" class="text-sm font-semibold text-white">' + escapeHtml(preflight.stage_name || preflight.stage_id) + '</h3>' +
        '</div>' +
        statusBadgeHtml(preflight.stage_status || 'failed') +
        '</div>' +
        '<div class="space-y-2 text-xs text-slate-300">' +
        '<div class="grid grid-cols-2 gap-2 font-mono text-[11px] bg-black/25 p-2.5 rounded border border-white/10">' +
        '<div>Auto Retries Used: <span class="text-white">' + escapeHtml(preflight.automatic_retries_used + '/' + preflight.max_automatic_retries) + '</span></div>' +
        '<div>Manual Budget: <span class="text-sky-300">' + escapeHtml(preflight.manual_retries_used + '/' + preflight.max_manual_retries) + '</span></div>' +
        '<div class="col-span-2 break-words">Original Failure: <span class="text-red-300">' + escapeHtml(preflight.original_failure || 'Stage failure') + '</span></div>' +
        '<div class="col-span-2">Approved Inputs Reused: <span class="text-slate-200">' + escapeHtml((preflight.reuses_approved_artifacts || []).join(', ') || 'none') + '</span></div>' +
        '</div>' +
        (warnings.length
          ? '<div class="p-2.5 rounded border border-amber-500/35 bg-amber-950/20 text-xs text-amber-200 space-y-1">' +
            warnings.map(function (w) { return '<div class="flex items-start gap-1.5"><i class="fa-solid fa-triangle-exclamation mt-0.5 shrink-0" aria-hidden="true"></i><span>' + escapeHtml(w) + '</span></div>'; }).join('') +
            '</div>'
          : '') +
        '<div><div class="text-[10.5px] uppercase text-slate-400 mb-1">Provider Preflight Status</div><div class="flex flex-wrap gap-1.5">' + (providerPills || '<span class="text-slate-500">No providers listed</span>') + '</div></div>' +
        '<p class="text-[11px] text-slate-400 leading-relaxed">Historical failure telemetry and retry counters remain preserved. A new unique execution attempt will be created while respecting all workspace, approval, and command policies.</p>' +
        '</div>' +
        '<div class="flex justify-end gap-2 pt-2 border-t border-white/10">' +
        '<button type="button" id="wb-mr-cancel" class="wb-btn">Cancel</button>' +
        '<button type="button" id="wb-mr-confirm" class="wb-btn wb-btn-primary"' + (preflight.manual_recovery_available ? '' : ' disabled') + '><i class="fa-solid fa-wrench text-[10px]" aria-hidden="true"></i>Confirm Manual Recovery</button>' +
        '</div></div>';

      document.body.appendChild(modal);
      function cleanup(val) {
        document.removeEventListener('keydown', onKey);
        modal.remove();
        if (prevFocus && typeof prevFocus.focus === 'function') prevFocus.focus();
        resolve(val);
      }
      function onKey(e) {
        if (e.key === 'Escape') cleanup(false);
      }
      document.addEventListener('keydown', onKey);
      modal.onclick = function (e) { if (e.target === modal) cleanup(false); };
      modal.querySelector('#wb-mr-cancel').onclick = function () { cleanup(false); };
      modal.querySelector('#wb-mr-confirm').onclick = function () { cleanup(true); };
      modal.querySelector('#wb-mr-confirm').focus();
    });
  }

  async function retryStage(workflowId, stageId) {
    const api = global.TorqAPI;
    const lockKey = workflowId + '|' + stageId;
    if (_retryInFlight.has(lockKey)) {
      return;
    }
    _retryInFlight.add(lockKey);
    const btn = document.getElementById('wb-stage-retry');
    if (btn) btn.disabled = true;

    try {
      const preflight = await api.requestJson(
        '/api/studio/workflows/' + encodeURIComponent(workflowId) + '/stages/' + encodeURIComponent(stageId) + '/retry-preflight'
      );
      if (preflight.blocked_reasons && preflight.blocked_reasons.length) {
        api.showToast('Recovery blocked: ' + preflight.blocked_reasons[0], 'error', {
          key: 'retry-blocked-' + workflowId + '-' + stageId,
          title: 'Stage Recovery Blocked',
        });
        return;
      }

      const useManual = Boolean(preflight.automatic_retries_exhausted);
      let confirmed = !useManual;
      if (useManual) {
        confirmed = await _openManualRecoveryModal(preflight);
        if (!confirmed) return;
      }

      const idemKey = 'ret_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 8);
      await api.requestJson(
        '/api/studio/workflows/' + encodeURIComponent(workflowId) + '/stages/' + encodeURIComponent(stageId) + '/retry',
        {
          method: 'POST',
          body: {
            actor_id: 'user',
            manual_recovery: useManual,
            confirmed: confirmed,
            idempotency_key: idemKey,
          },
        }
      );
      api.showToast(
        useManual
          ? 'Manual recovery initiated for stage ' + stageId + ' (history preserved).'
          : 'Retrying stage ' + stageId + '...',
        'info',
        { key: 'retry-started-' + workflowId + '-' + stageId }
      );
      await Promise.all([loadWorkflowDetail(workflowId), loadWorkflows(), loadOverview()]);
    } catch (err) {
      api.showToast('Retry failed: ' + err.message, 'error', {
        key: 'retry-error-' + workflowId + '-' + stageId,
        title: err.errorCode || 'Stage Recovery Error',
      });
    } finally {
      _retryInFlight.delete(lockKey);
      const btnNow = document.getElementById('wb-stage-retry');
      if (btnNow && global.TorqWorkbench.state.workflowDetail) renderCurrentView();
    }
  }

  async function loadWorkbenchAssets() {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const tok = wb.nextRequestToken('workbench');
    wb.setLoading('workbench', true);
    wb.setError('workbench', null);
    renderCurrentView();
    try {
      const treeUrl =
        '/api/studio/workspace/tree?' +
        (st.activeProjectId ? 'project_id=' + encodeURIComponent(st.activeProjectId) + '&' : '') +
        (st.activeWorkflowId ? 'workflow_id=' + encodeURIComponent(st.activeWorkflowId) : '');
      const tree = await global.TorqAPI.requestJson(treeUrl);
      if (!wb.isRequestCurrent('workbench', tok)) return;

      st.workspaceTree = tree;
      st._rawWorkspaceFiles = (tree.files || []).slice();
      if (st.activeWorkflowId) {
        const [diffs, outs] = await Promise.all([
          global.TorqAPI.requestJson('/api/studio/workspace/diffs?workflow_id=' + encodeURIComponent(st.activeWorkflowId)),
          global.TorqAPI.requestJson('/api/studio/workspace/execution-outputs?workflow_id=' + encodeURIComponent(st.activeWorkflowId)),
        ]);
        if (!wb.isRequestCurrent('workbench', tok)) return;
        st.diffs = diffs;
        st.executionOutputs = outs;
      } else {
        st.diffs = { diffs: [], total: 0 };
        st.executionOutputs = { commands: [], qa_reports: [], problems: [] };
      }
    } catch (err) {
      if (!wb.isRequestCurrent('workbench', tok)) return;
      wb.setError('workbench', err.message);
    } finally {
      if (wb.isRequestCurrent('workbench', tok)) {
        wb.setLoading('workbench', false);
        renderCurrentView();
      }
    }
  }

  function filterWorkbenchFiles(query) {
    const st = global.TorqWorkbench.state;
    st.treeFilter = query;
    const raw = st._rawWorkspaceFiles || [];
    const q = (query || '').trim().toLowerCase();
    if (st.workspaceTree) {
      st.workspaceTree.files = q ? raw.filter(function (f) { return f.toLowerCase().includes(q); }) : raw;
    }
    renderCurrentView();
  }

  async function openWorkspaceFile(relativePath) {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const tok = wb.nextRequestToken('workspaceFile');
    try {
      const qs =
        '?path=' +
        encodeURIComponent(relativePath) +
        (st.activeProjectId ? '&project_id=' + encodeURIComponent(st.activeProjectId) : '');
      const data = await global.TorqAPI.requestJson('/api/studio/workspace/file' + qs);
      if (!wb.isRequestCurrent('workspaceFile', tok)) return;
      st.fileContent = data;
      st.selectedFilePath = relativePath;
      st.workbenchCenterTab = 'editor';
      if (!st.openFileTabs.includes(relativePath)) {
        st.openFileTabs.push(relativePath);
      }
      renderCurrentView();
    } catch (err) {
      global.TorqAPI.showToast('Cannot open file: ' + err.message, 'error');
    }
  }

  function closeWorkspaceTab(path) {
    const st = global.TorqWorkbench.state;
    st.openFileTabs = st.openFileTabs.filter(function (p) { return p !== path; });
    if (st.selectedFilePath === path) {
      const next = st.openFileTabs[st.openFileTabs.length - 1] || null;
      st.selectedFilePath = next;
      if (next) {
        openWorkspaceFile(next);
        return;
      }
      st.fileContent = null;
    }
    renderCurrentView();
  }

  function setCenterTab(tab) {
    global.TorqWorkbench.state.workbenchCenterTab = tab;
    renderCurrentView();
  }

  async function loadAgents() {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const tok = wb.nextRequestToken('agents');
    wb.setLoading('agents', true);
    wb.setError('agents', null);
    renderCurrentView();
    try {
      const data = await global.TorqAPI.requestJson('/api/studio/agents');
      if (!wb.isRequestCurrent('agents', tok)) return;
      st.agents = data.agents || [];
    } catch (err) {
      if (!wb.isRequestCurrent('agents', tok)) return;
      wb.setError('agents', err.message);
    } finally {
      if (wb.isRequestCurrent('agents', tok)) {
        wb.setLoading('agents', false);
        renderCurrentView();
      }
    }
  }

  async function inspectAgent(agentId) {
    try {
      const data = await global.TorqAPI.requestJson('/api/studio/agents/' + encodeURIComponent(agentId));
      global.TorqWorkbench.state.selectedAgentDetail = data;
      renderCurrentView();
    } catch (err) {
      global.TorqAPI.showToast('Agent detail error: ' + err.message, 'error');
    }
  }

  async function toggleAgent(agentId, nextEnabled) {
    try {
      const res = await global.TorqAPI.requestJson('/api/studio/agents/' + encodeURIComponent(agentId) + '/toggle', {
        method: 'POST',
        body: { enabled: nextEnabled },
      });
      global.TorqWorkbench.state.selectedAgentDetail = res.agent;
      global.TorqAPI.showToast('Agent ' + agentId + (nextEnabled ? ' enabled.' : ' disabled.'), 'info');
      await loadAgents();
    } catch (err) {
      global.TorqAPI.showToast('Cannot update agent: ' + err.message, 'error');
    }
  }

  async function loadApprovals() {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const tok = wb.nextRequestToken('approvals');
    wb.setLoading('approvals', true);
    wb.setError('approvals', null);
    renderCurrentView();
    try {
      const params = _wsParams({ scope: 'active' });
      const data = await global.TorqAPI.requestJson('/api/studio/approvals?' + params.toString());
      if (!wb.isRequestCurrent('approvals', tok)) return;
      st.approvals = data.approvals || [];
      st.pendingApprovalsCount = data.pending_count || 0;
    } catch (err) {
      if (!wb.isRequestCurrent('approvals', tok)) return;
      wb.setError('approvals', err.message);
    } finally {
      if (wb.isRequestCurrent('approvals', tok)) {
        wb.setLoading('approvals', false);
        renderCurrentView();
      }
    }
  }

  async function decideApproval(approvalId, decision, feedback, expArtifactId, expArtifactVersion) {
    const api = global.TorqAPI;
    if (decision === 'request-changes' && (!feedback || !feedback.trim())) {
      api.showToast('Please enter feedback explaining requested changes.', 'warning');
      return;
    }
    if (decision === 'reject') {
      const ok = await api.confirmDialog(
        'Reject Approval Gate?',
        'Rejecting this gate marks the workflow blocked/failed downstream.',
        'Reject Gate',
        true
      );
      if (!ok) return;
    }
    try {
      await api.requestJson('/api/studio/approvals/' + encodeURIComponent(approvalId) + '/' + decision, {
        method: 'POST',
        body: {
          actor_id: 'user',
          feedback: feedback || null,
          expected_artifact_id: expArtifactId,
          expected_artifact_version: expArtifactVersion,
        },
      });
      api.showToast('Approval decision recorded (' + decision + ').', 'info');
      await Promise.all([
        loadApprovals(),
        loadOverview(),
        global.TorqWorkbench.state.activeWorkflowId
          ? loadWorkflowDetail(global.TorqWorkbench.state.activeWorkflowId)
          : Promise.resolve(),
      ]);
    } catch (err) {
      api.showToast('Approval error: ' + err.message, 'error');
    }
  }

  async function loadArtifacts(query) {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const tok = wb.nextRequestToken('artifacts');
    wb.setLoading('artifacts', true);
    wb.setError('artifacts', null);
    renderCurrentView();
    try {
      const params = _wsParams({ scope: 'active' });
      if (query && query.trim()) params.set('q', query.trim());
      const data = await global.TorqAPI.requestJson('/api/studio/artifacts?' + params.toString());
      if (!wb.isRequestCurrent('artifacts', tok)) return;
      st.artifacts = data.artifacts || [];
      if (st.activeWorkflowId && !st.lineageData) {
        try {
          st.lineageData = await global.TorqAPI.requestJson('/api/studio/workflows/' + encodeURIComponent(st.activeWorkflowId) + '/lineage');
        } catch (_e) {}
      }
    } catch (err) {
      if (!wb.isRequestCurrent('artifacts', tok)) return;
      wb.setError('artifacts', err.message);
    } finally {
      if (wb.isRequestCurrent('artifacts', tok)) {
        wb.setLoading('artifacts', false);
        renderCurrentView();
      }
    }
  }

  function filterArtifacts(q) {
    global.TorqWorkbench.state.artifactSearch = q;
    if (refreshTimer) global.clearTimeout(refreshTimer);
    refreshTimer = global.setTimeout(function () {
      loadArtifacts(q);
    }, 200);
  }

  async function openArtifact(artifactId, version) {
    const st = global.TorqWorkbench.state;
    try {
      const qs = version ? '?version=' + encodeURIComponent(version) : '';
      const detail = await global.TorqAPI.requestJson('/api/studio/artifacts/' + encodeURIComponent(artifactId) + qs);
      st.artifactDetail = detail;
      if (detail.workflow_id) {
        st.lineageData = await global.TorqAPI.requestJson('/api/studio/workflows/' + encodeURIComponent(detail.workflow_id) + '/lineage');
      }
      global.TorqWorkbench.setRoute('artifacts');
      await loadArtifacts(st.artifactSearch);
    } catch (err) {
      global.TorqAPI.showToast('Artifact error: ' + err.message, 'error');
    }
  }

  function _buildMonitorQueryParams(extra) {
    const st = global.TorqWorkbench.state;
    const mode = st.monitorScope || 'auto';
    const tw = st.monitorTimeWindow || 'all';
    let params;
    if (mode === 'all') {
      params = new global.URLSearchParams(Object.assign({ scope: 'all', time_window: tw }, extra || {}));
      return params;
    }
    params = _wsParams(Object.assign({ scope: mode === 'workspace' ? 'active' : (mode === 'auto' ? 'active' : mode), time_window: tw }, extra || {}));
    if (mode === 'auto') {
      if (st.activeWorkflowId) params.set('workflow_id', st.activeWorkflowId);
      if (st.activeProjectId) params.set('project_id', st.activeProjectId);
    } else if (mode === 'workflow') {
      if (st.activeWorkflowId) params.set('workflow_id', st.activeWorkflowId);
      if (st.activeProjectId) params.set('project_id', st.activeProjectId);
    } else if (mode === 'project') {
      if (st.activeProjectId) params.set('project_id', st.activeProjectId);
    }
    return params;
  }

  async function loadExecutionMonitor() {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const tok = wb.nextRequestToken('monitor');
    wb.setLoading('monitor', true);
    wb.setError('monitor', null);
    renderCurrentView();
    try {
      const params = _buildMonitorQueryParams({});
      const data = await global.TorqAPI.requestJson('/api/studio/execution/monitor?' + params.toString());
      if (!wb.isRequestCurrent('monitor', tok)) return;
      st.monitor = data;
    } catch (err) {
      if (!wb.isRequestCurrent('monitor', tok)) return;
      wb.setError('monitor', err.message);
    } finally {
      if (wb.isRequestCurrent('monitor', tok)) {
        wb.setLoading('monitor', false);
        renderCurrentView();
      }
    }
  }

  async function loadMonitorDrilldown(metricKey) {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const tok = wb.nextRequestToken('monitorDrilldown');
    st.monitorDrilldown = { loading: true, metric_key: metricKey, records: [], error: null };
    renderCurrentView();
    try {
      const params = _buildMonitorQueryParams({ metric: metricKey });
      const data = await global.TorqAPI.requestJson('/api/studio/execution/monitor/drilldown?' + params.toString());
      if (!wb.isRequestCurrent('monitorDrilldown', tok)) return;
      st.monitorDrilldown = data;
    } catch (err) {
      if (!wb.isRequestCurrent('monitorDrilldown', tok)) return;
      st.monitorDrilldown = { loading: false, metric_key: metricKey, records: [], error: err.message };
    } finally {
      if (wb.isRequestCurrent('monitorDrilldown', tok)) {
        renderCurrentView();
      }
    }
  }

  async function loadTimelineEvents() {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const tok = wb.nextRequestToken('timeline');
    wb.setLoading('timeline', true);
    wb.setError('timeline', null);
    renderCurrentView();
    try {
      const params = _wsParams({ scope: 'active', limit: '150' });
      const data = await global.TorqAPI.requestJson('/api/studio/events?' + params.toString());
      if (!wb.isRequestCurrent('timeline', tok)) return;
      st.events = data.events || [];
      st.seenEventIds = new Set(st.events.map(function (e) { return e.event_id; }));
    } catch (err) {
      if (!wb.isRequestCurrent('timeline', tok)) return;
      wb.setError('timeline', err.message);
    } finally {
      if (wb.isRequestCurrent('timeline', tok)) {
        wb.setLoading('timeline', false);
        renderCurrentView();
      }
    }
  }

  async function loadSettings() {
    const wb = global.TorqWorkbench;
    const st = wb.state;
    const tok = wb.nextRequestToken('settings');
    wb.setLoading('settings', true);
    wb.setError('settings', null);
    renderCurrentView();
    try {
      const data = await global.TorqAPI.requestJson('/api/studio/settings');
      if (!wb.isRequestCurrent('settings', tok)) return;
      st.settingsData = data;
    } catch (err) {
      if (!wb.isRequestCurrent('settings', tok)) return;
      wb.setError('settings', err.message);
    } finally {
      if (wb.isRequestCurrent('settings', tok)) {
        wb.setLoading('settings', false);
        renderCurrentView();
      }
    }
  }

  async function recoverWorkflows() {
    try {
      const res = await global.TorqAPI.requestJson('/api/studio/workflows/recover', { method: 'POST', body: {} });
      global.TorqAPI.showToast('Startup recovery checked: ' + res.recovered_count + ' interrupted run(s).', 'info');
      await Promise.all([loadOverview(), loadExecutionMonitor()]);
    } catch (err) {
      global.TorqAPI.showToast('Recovery error: ' + err.message, 'error');
    }
  }

  async function testProvider(providerName) {
    const api = global.TorqAPI;
    try {
      api.showToast('Testing provider ' + providerName + '...', 'info');
      const res = await api.requestJson('/api/studio/providers/' + encodeURIComponent(providerName) + '/test', {
        method: 'POST',
        body: { live: true },
      });
      const st = global.TorqWorkbench.state;
      st.settingsData = Object.assign({}, st.settingsData || {}, { lastProviderTest: res });
      api.showToast(
        providerName + (res.ok ? ' reachable (' + (res.actual_model || res.model) + ')' : ' test failed: ' + (res.error || res.metadata_detail)),
        res.ok ? 'info' : 'error'
      );
      renderCurrentView();
    } catch (err) {
      api.showToast('Provider test failed: ' + err.message, 'error');
    }
  }

  async function setPrimaryProvider(primaryProvider) {
    const api = global.TorqAPI;
    const base = ['groq', 'gemini', 'ollama'];
    const order = [primaryProvider].concat(base.filter(function (p) { return p !== primaryProvider; }));
    try {
      const data = await api.requestJson('/api/studio/settings/provider', {
        method: 'POST',
        body: { model_provider_order: order },
      });
      global.TorqWorkbench.state.settingsData = data;
      api.showToast('Primary provider updated to ' + primaryProvider + '.', 'info');
      renderCurrentView();
    } catch (err) {
      api.showToast('Provider update failed: ' + err.message, 'error');
    }
  }

  // ── Guided New Project & Workflow Creation Modal ─────────────────

  async function openNewProjectModal() {
    const api = global.TorqAPI;
    let rootsData = { active_workspace_root: '', candidates: [] };
    try {
      rootsData = await api.requestJson('/api/studio/workspaces/roots');
    } catch (_err) {}

    let modal = document.getElementById('wb-new-project-modal');
    if (modal) modal.remove();
    modal = document.createElement('div');
    modal.id = 'wb-new-project-modal';
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    modal.className = 'fixed inset-0 modal-backdrop flex items-center justify-center p-4';
    modal.style.zIndex = '75';

    const candOpts = (rootsData.candidates || [])
      .map(function (c) {
        return '<option value="' + api.escapeHtml(c.path) + '"' + (c.is_active ? ' selected' : '') + '>' + api.escapeHtml(c.label + ' — ' + c.path + (c.is_git_repo ? ' [Git]' : '')) + '</option>';
      })
      .join('');

    modal.innerHTML =
      '<div class="wb-panel max-w-xl w-full p-5 space-y-3 shadow-2xl max-h-[90vh] overflow-y-auto">' +
      '<div class="flex items-center justify-between border-b border-white/10 pb-2">' +
      '<h2 class="text-sm font-semibold text-white">Initialize Studio Project &amp; Full SDLC Workflow</h2>' +
      '<button type="button" id="wb-np-close" aria-label="Close modal" class="text-slate-400 hover:text-white">&times;</button></div>' +
      '<form id="wb-np-form" class="space-y-3 text-xs">' +
      '<div><label for="wb-np-name" class="block text-slate-300 mb-1">Project Name</label><input id="wb-np-name" required maxlength="120" placeholder="e.g. Payments Ledger Service" class="wb-input w-full"></div>' +
      '<div><label for="wb-np-desc" class="block text-slate-300 mb-1">Project Brief / Description</label><textarea id="wb-np-desc" required rows="3" minlength="5" placeholder="Describe core capabilities, architecture expectations, and verification criteria..." class="wb-textarea w-full"></textarea></div>' +
      '<div><label for="wb-np-ws-select" class="block text-slate-300 mb-1">Authorized Workspace Candidate</label><select id="wb-np-ws-select" class="wb-select w-full mb-1.5 font-mono">' + candOpts + '</select>' +
      '<input id="wb-np-ws-input" required value="' + api.escapeHtml(rootsData.active_workspace_root || '') + '" class="wb-input w-full font-mono" placeholder="Workspace path checked by PathGuard & WorkspacePolicy"></div>' +
      '<div><label for="wb-np-constraints" class="block text-slate-300 mb-1">Constraints &amp; Stack (comma-separated, optional)</label><input id="wb-np-constraints" placeholder="e.g. Python 3.12, pytest, FastAPI" class="wb-input w-full"></div>' +
      '<label class="flex items-center gap-2 text-slate-300 cursor-pointer"><input id="wb-np-autostart" type="checkbox"><span>Immediately start Requirements Analysis stage after initialization</span></label>' +
      '<div id="wb-np-error" class="hidden p-2 rounded border border-red-500/40 bg-red-950/25 text-red-200 font-mono text-[11px]"></div>' +
      '<div class="flex justify-end gap-2 pt-2"><button type="button" id="wb-np-cancel" class="wb-btn">Cancel</button><button type="submit" id="wb-np-submit" class="wb-btn wb-btn-primary">Create Project &amp; SDLC Workflow</button></div>' +
      '</form></div>';

    document.body.appendChild(modal);

    const sel = modal.querySelector('#wb-np-ws-select');
    const wsIn = modal.querySelector('#wb-np-ws-input');
    if (sel && wsIn) {
      sel.onchange = function () { wsIn.value = sel.value; };
    }
    function closeModal() { modal.remove(); }
    modal.querySelector('#wb-np-close').onclick = closeModal;
    modal.querySelector('#wb-np-cancel').onclick = closeModal;

    modal.querySelector('#wb-np-form').onsubmit = async function (ev) {
      ev.preventDefault();
      const errBox = modal.querySelector('#wb-np-error');
      const submitBtn = modal.querySelector('#wb-np-submit');
      errBox.classList.add('hidden');
      submitBtn.disabled = true;
      try {
        const rawConstraints = modal.querySelector('#wb-np-constraints').value || '';
        const listC = rawConstraints.split(',').map(function (s) { return s.trim(); }).filter(Boolean);
        const targetWsRoot = wsIn.value.trim();
        const created = await api.requestJson('/api/studio/projects', {
          method: 'POST',
          body: {
            project_name: modal.querySelector('#wb-np-name').value.trim(),
            project_description: modal.querySelector('#wb-np-desc').value.trim(),
            workspace_root: targetWsRoot,
            technical_constraints: listC,
            auto_start: modal.querySelector('#wb-np-autostart').checked,
          },
        });
        closeModal();
        const activeWs = String(global.TorqWorkbench.state.activeWorkspaceRoot || '').toLowerCase();
        if (targetWsRoot && activeWs && targetWsRoot.toLowerCase() !== activeWs) {
          await switchStudioWorkspace(targetWsRoot);
        }
        api.showToast('Created workflow ' + created.workflow.workflow_id, 'info');
        await openWorkflow(created.workflow.workflow_id);
      } catch (err) {
        errBox.textContent = err.message;
        errBox.classList.remove('hidden');
      } finally {
        submitBtn.disabled = false;
      }
    };
  }

  // ── Global Factory Search Modal (Ctrl+K / Cmd+K) ─────────────────

  function openGlobalFactorySearch() {
    const api = global.TorqAPI;
    let modal = document.getElementById('wb-global-search-modal');
    if (modal) modal.remove();
    modal = document.createElement('div');
    modal.id = 'wb-global-search-modal';
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    modal.className = 'fixed inset-0 modal-backdrop flex items-start justify-center pt-16 p-4';
    modal.style.zIndex = '78';
    modal.innerHTML =
      '<div class="wb-panel max-w-2xl w-full overflow-hidden shadow-2xl">' +
      '<div class="flex items-center gap-2 px-3 py-2.5 border-b border-white/10">' +
      '<i class="fa-solid fa-magnifying-glass text-slate-400 text-xs"></i>' +
      '<input id="wb-gs-input" type="search" placeholder="Search active workspace projects, workflows, agents, artifacts..." class="flex-1 bg-transparent text-sm text-white focus:outline-none">' +
      '<button type="button" id="wb-gs-close" class="text-xs text-slate-400 hover:text-white font-mono">ESC</button>' +
      '</div>' +
      '<div id="wb-gs-results" class="p-3 max-h-[62vh] overflow-y-auto text-xs text-slate-400">Type at least 1 character to search active workspace factory records.</div>' +
      '</div>';
    document.body.appendChild(modal);

    const input = modal.querySelector('#wb-gs-input');
    const results = modal.querySelector('#wb-gs-results');
    let t = null;
    function closeSearch() { modal.remove(); }
    modal.querySelector('#wb-gs-close').onclick = closeSearch;
    modal.onclick = function (e) { if (e.target === modal) closeSearch(); };

    input.oninput = function () {
      if (t) global.clearTimeout(t);
      const q = input.value.trim();
      if (!q) {
        results.innerHTML = '<div class="text-slate-500">Type at least 1 character to search.</div>';
        return;
      }
      t = global.setTimeout(async function () {
        try {
          const params = _wsParams({ scope: 'active', q: q });
          const res = await api.requestJson('/api/studio/search?' + params.toString());
          const sections = [];
          (res.projects || []).forEach(function (p) {
            sections.push('<button type="button" data-gs-proj="' + api.escapeHtml(p.project_id) + '" class="w-full text-left px-2.5 py-1.5 rounded hover:bg-white/[0.05] flex justify-between"><span><span class="wb-badge mr-2">project</span>' + api.escapeHtml(p.name) + '</span><span class="font-mono text-slate-500">' + api.escapeHtml(p.project_id) + '</span></button>');
          });
          (res.workflows || []).forEach(function (w) {
            sections.push('<button type="button" data-gs-wf="' + api.escapeHtml(w.workflow_id) + '" class="w-full text-left px-2.5 py-1.5 rounded hover:bg-white/[0.05] flex justify-between"><span><span class="wb-badge mr-2">workflow</span>' + api.escapeHtml(w.workflow_id) + '</span>' + api.statusBadgeHtml(w.status) + '</button>');
          });
          (res.agents || []).forEach(function (a) {
            sections.push('<button type="button" data-gs-agent="' + api.escapeHtml(a.agent_id) + '" class="w-full text-left px-2.5 py-1.5 rounded hover:bg-white/[0.05] flex justify-between"><span><span class="wb-badge mr-2">agent</span>' + api.escapeHtml(a.name) + '</span><span class="font-mono text-slate-500">' + api.escapeHtml(a.agent_id) + '</span></button>');
          });
          (res.artifacts || []).forEach(function (ar) {
            sections.push('<button type="button" data-gs-art="' + api.escapeHtml(ar.artifact_id) + '" data-gs-ver="' + ar.version + '" class="w-full text-left px-2.5 py-1.5 rounded hover:bg-white/[0.05] flex justify-between"><span><span class="wb-badge mr-2">artifact</span>' + api.escapeHtml(ar.artifact_type + ' v' + ar.version) + '</span><span class="font-mono text-slate-500">' + api.escapeHtml(ar.artifact_id) + '</span></button>');
          });
          (res.approvals || []).forEach(function (ap) {
            sections.push('<button type="button" data-gs-apr="' + api.escapeHtml(ap.approval_id) + '" class="w-full text-left px-2.5 py-1.5 rounded hover:bg-white/[0.05] flex justify-between"><span><span class="wb-badge mr-2">approval</span>' + api.escapeHtml(ap.stage_id) + '</span>' + api.statusBadgeHtml(ap.status) + '</button>');
          });
          results.innerHTML = sections.length ? sections.join('') : '<div class="text-slate-500">No matching records in active workspace.</div>';
          results.querySelectorAll('[data-gs-proj]').forEach(function (b) { b.onclick = function () { closeSearch(); openProjectWorkbench(b.getAttribute('data-gs-proj')); }; });
          results.querySelectorAll('[data-gs-wf]').forEach(function (b) { b.onclick = function () { closeSearch(); openWorkflow(b.getAttribute('data-gs-wf')); }; });
          results.querySelectorAll('[data-gs-agent]').forEach(function (b) { b.onclick = function () { closeSearch(); navigateTo('agents'); inspectAgent(b.getAttribute('data-gs-agent')); }; });
          results.querySelectorAll('[data-gs-art]').forEach(function (b) { b.onclick = function () { closeSearch(); openArtifact(b.getAttribute('data-gs-art'), b.getAttribute('data-gs-ver')); }; });
          results.querySelectorAll('[data-gs-apr]').forEach(function (b) { b.onclick = function () { closeSearch(); global.TorqWorkbench.state.selectedApprovalId = b.getAttribute('data-gs-apr'); navigateTo('approvals'); }; });
        } catch (err) {
          results.innerHTML = '<div class="text-red-300">' + api.escapeHtml(err.message) + '</div>';
        }
      }, 180);
    };
    input.focus();
  }

  async function loadRouteData(route) {
    if (route === 'overview') await loadOverview();
    else if (route === 'projects') await loadProjects(global.TorqWorkbench.state.projectSearch);
    else if (route === 'workbench') await loadWorkbenchAssets();
    else if (route === 'workflows') await loadWorkflows();
    else if (route === 'agents') await loadAgents();
    else if (route === 'approvals') await loadApprovals();
    else if (route === 'artifacts') await loadArtifacts(global.TorqWorkbench.state.artifactSearch);
    else if (route === 'monitor') await loadExecutionMonitor();
    else if (route === 'timeline') await loadTimelineEvents();
    else if (route === 'settings') await loadSettings();
  }

  async function navigateTo(route) {
    global.TorqWorkbench.state.mobileRailOpen = false;
    global.TorqWorkbench.setRoute(route);
    renderCurrentView();
    await loadRouteData(route);
  }

  function handleKeyboard(e) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      openGlobalFactorySearch();
      return;
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'b' && global.TorqWorkbench.state.route !== 'chat') {
      e.preventDefault();
      global.TorqWorkbench.toggleRail();
      renderNavRail();
      return;
    }
    if (e.altKey && !e.ctrlKey && !e.metaKey) {
      const match = NAV_ITEMS.find(function (n) { return n.shortcut === e.key; });
      if (match) {
        e.preventDefault();
        navigateTo(match.id);
      }
    }
    if (e.key === 'Escape') {
      const overlay = document.getElementById('torq-intro-overlay');
      if (overlay && !overlay.classList.contains('hidden')) {
        dismissIntroOverlay(false);
      }
      const sModal = document.getElementById('wb-global-search-modal');
      if (sModal) sModal.remove();
      const npModal = document.getElementById('wb-new-project-modal');
      if (npModal) npModal.remove();
      const renModal = document.getElementById('wb-proj-rename-modal');
      if (renModal) renModal.remove();
      const delModal = document.getElementById('wb-proj-delete-modal');
      if (delModal) delModal.remove();
      const mrModal = document.getElementById('wb-manual-recovery-modal');
      if (mrModal) mrModal.remove();
      if (global.TorqWorkbench.state.executionInspector && global.TorqWorkbench.state.executionInspector.open) {
        closeExecutionDetail();
      }
    }
  }

  async function bootstrapWorkbench() {
    const wb = global.TorqWorkbench;
    document.addEventListener('keydown', handleKeyboard);
    initIntroExperience();

    const mobBtn = document.getElementById('wb-mobile-rail-toggle');
    if (mobBtn) {
      mobBtn.onclick = function () {
        wb.state.mobileRailOpen = !wb.state.mobileRailOpen;
        renderNavRail();
      };
    }

    const searchBtn = document.getElementById('wb-header-search-btn');
    if (searchBtn) searchBtn.onclick = openGlobalFactorySearch;

    const aprBtn = document.getElementById('wb-header-approvals-btn');
    if (aprBtn) aprBtn.onclick = function () { navigateTo('approvals'); };

    await syncActiveWorkspaceContext();

    const stream = new global.StudioEventStreamClient(
      function (ev) {
        const added = wb.pushLiveEvent(ev);
        if (!added) return;
        const r = wb.state.route;
        if (r === 'timeline') renderCurrentView();
        if (wb.state.activeWorkflowId && ev.workflow_id === wb.state.activeWorkflowId) {
          if (r === 'workflows' || r === 'workbench') loadWorkflowDetail(ev.workflow_id);
        }
        if (r === 'monitor' && String(ev.event_type || '').match(/concurrency|execution|worktree|integration|parallel|workspace/)) {
          loadExecutionMonitor();
        }
        if (String(ev.event_type || '').startsWith('approval.')) {
          loadApprovals();
          loadOverview();
        }
        if (String(ev.event_type || '').startsWith('project.')) {
          if (r === 'projects') loadProjects(wb.state.projectSearch);
          if (r === 'overview') loadOverview();
        }
      },
      function (statusStr) {
        wb.state.sseStatus = statusStr;
        updateHeaderIndicators();
      }
    );
    stream.start(null, wb.state.activeWorkspaceRoot);
    global.TorqStudioStream = stream;

    global.addEventListener('beforeunload', function () {
      stream.stop();
    });

    await navigateTo(wb.state.route);
  }

  global.TorqWorkbenchApp = {
    navigateTo: navigateTo,
    openNewProjectModal: openNewProjectModal,
    openGlobalFactorySearch: openGlobalFactorySearch,
    onWorkspaceSwitched: onWorkspaceSwitched,
    switchStudioWorkspace: switchStudioWorkspace,
    dismissIntroOverlay: dismissIntroOverlay,
    bootstrapWorkbench: bootstrapWorkbench,
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootstrapWorkbench);
  } else {
    bootstrapWorkbench();
  }
})(window);
