/* TORQ STUDIO Factory Workbench Application Shell & Controller */

(function (global) {
  'use strict';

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
      '<button type="button" id="wb-collapse-rail-btn" class="wb-nav-item" title="Collapse/Expand Navigation">' +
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

    const wfEl = document.getElementById('wb-header-wf-pill');
    if (wfEl) {
      const wf = st.workflowDetail;
      if (wf) {
        wfEl.innerHTML =
          '<span class="font-mono text-[11px] text-sky-300">' +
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
      openNewProjectModal: openNewProjectModal,
      openProjectWorkbench: openProjectWorkbench,
      inspectProject: inspectProject,
      filterProjects: filterProjects,
      openWorkflow: openWorkflow,
      selectStage: selectStage,
      workflowAction: workflowAction,
      inspectAgent: inspectAgent,
      toggleAgent: toggleAgent,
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
      refreshTimeline: loadTimelineEvents,
      recoverWorkflows: recoverWorkflows,
      retryStage: retryStage,
      testProvider: testProvider,
      setPrimaryProvider: setPrimaryProvider,
    };

    const VC = global.TorqViewsCore;
    const VF = global.TorqViewsFactory;

    if (st.route === 'overview') {
      host.innerHTML = VC.renderOverviewView(st.overview, actions);
    } else if (st.route === 'projects') {
      host.innerHTML = VC.renderProjectsView(st.projects, st.selectedProjectDetail, actions);
    } else if (st.route === 'workbench') {
      host.innerHTML = VC.renderProjectWorkbenchView(st, actions);
    } else if (st.route === 'workflows') {
      host.innerHTML = VF.renderWorkflowsView(st, actions);
    } else if (st.route === 'agents') {
      host.innerHTML = VF.renderAgentsView(st.agents, st.selectedAgentDetail, actions);
    } else if (st.route === 'approvals') {
      host.innerHTML = VF.renderApprovalsView(st.approvals, st.selectedApprovalId, actions);
    } else if (st.route === 'artifacts') {
      host.innerHTML = VF.renderArtifactsView(st, actions);
    } else if (st.route === 'monitor') {
      host.innerHTML = VF.renderExecutionMonitorView(st.monitor, actions);
    } else if (st.route === 'timeline') {
      host.innerHTML = VF.renderTimelineView(st.events, st.sseStatus, actions);
    } else if (st.route === 'settings') {
      host.innerHTML = VF.renderSettingsView(st.settingsData, actions);
    }
  }

  // ── Data Loaders (100% Real Service Calls) ───────────────────────

  async function loadOverview() {
    try {
      const data = await global.TorqAPI.requestJson('/api/studio/overview');
      const st = global.TorqWorkbench.state;
      st.overview = data;
      st.pendingApprovalsCount = (data.metrics && data.metrics.pending_approvals) || 0;
      if (!st.activeWorkflowId && data.recent_workflows && data.recent_workflows.length) {
        await loadWorkflowDetail(data.recent_workflows[0].workflow_id);
      }
      renderCurrentView();
    } catch (err) {
      global.TorqAPI.showToast('Failed to load overview: ' + err.message, 'error');
    }
  }

  async function loadProjects(query) {
    try {
      const qs = query ? '?q=' + encodeURIComponent(query) : '';
      const data = await global.TorqAPI.requestJson('/api/studio/projects' + qs);
      global.TorqWorkbench.state.projects = data.projects || [];
      renderCurrentView();
    } catch (err) {
      global.TorqAPI.showToast('Failed to load projects: ' + err.message, 'error');
    }
  }

  function filterProjects(q) {
    if (refreshTimer) global.clearTimeout(refreshTimer);
    refreshTimer = global.setTimeout(function () {
      loadProjects(q);
    }, 220);
  }

  async function inspectProject(projectId) {
    try {
      const data = await global.TorqAPI.requestJson('/api/studio/projects/' + encodeURIComponent(projectId));
      global.TorqWorkbench.state.selectedProjectDetail = data;
      global.TorqWorkbench.state.activeProjectId = projectId;
      renderCurrentView();
    } catch (err) {
      global.TorqAPI.showToast('Failed to inspect project: ' + err.message, 'error');
    }
  }

  async function openProjectWorkbench(projectId) {
    const st = global.TorqWorkbench.state;
    st.activeProjectId = projectId;
    try {
      const detail = await global.TorqAPI.requestJson('/api/studio/projects/' + encodeURIComponent(projectId));
      st.selectedProjectDetail = detail;
      if (detail.workflows && detail.workflows.length) {
        await loadWorkflowDetail(detail.workflows[0].workflow_id);
      }
    } catch (_err) {}
    global.TorqWorkbench.setRoute('workbench');
    await loadWorkbenchAssets();
  }

  async function loadWorkflows() {
    try {
      const data = await global.TorqAPI.requestJson('/api/studio/workflows');
      const st = global.TorqWorkbench.state;
      st.workflows = data.workflows || [];
      if (!st.activeWorkflowId && st.workflows.length) {
        await loadWorkflowDetail(st.workflows[0].workflow_id);
      }
      renderCurrentView();
    } catch (err) {
      global.TorqAPI.showToast('Failed to load workflows: ' + err.message, 'error');
    }
  }

  async function loadWorkflowDetail(workflowId) {
    if (!workflowId) return;
    try {
      const detail = await global.TorqAPI.requestJson('/api/studio/workflows/' + encodeURIComponent(workflowId));
      const st = global.TorqWorkbench.state;
      st.activeWorkflowId = detail.workflow_id;
      if (detail.project && detail.project.project_id) {
        st.activeProjectId = detail.project.project_id;
      }
      st.workflowDetail = detail;
      if (!st.selectedStageId) st.selectedStageId = detail.current_stage_id;
      try {
        st.lineageData = await global.TorqAPI.requestJson('/api/studio/workflows/' + encodeURIComponent(workflowId) + '/lineage');
      } catch (_e) {}
      renderCurrentView();
    } catch (err) {
      global.TorqAPI.showToast('Failed to load workflow: ' + err.message, 'error');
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

  async function retryStage(workflowId, stageId) {
    const api = global.TorqAPI;
    try {
      await api.requestJson(
        '/api/studio/workflows/' + encodeURIComponent(workflowId) + '/stages/' + encodeURIComponent(stageId) + '/retry',
        { method: 'POST', body: { actor_id: 'user' } }
      );
      api.showToast('Retrying stage ' + stageId + '...', 'info');
      await Promise.all([loadWorkflowDetail(workflowId), loadWorkflows(), loadOverview()]);
    } catch (err) {
      api.showToast('Retry failed: ' + err.message, 'error');
    }
  }

  async function loadWorkbenchAssets() {
    const st = global.TorqWorkbench.state;
    try {
      const treeUrl =
        '/api/studio/workspace/tree?' +
        (st.activeProjectId ? 'project_id=' + encodeURIComponent(st.activeProjectId) + '&' : '') +
        (st.activeWorkflowId ? 'workflow_id=' + encodeURIComponent(st.activeWorkflowId) : '');
      const tree = await global.TorqAPI.requestJson(treeUrl);
      st.workspaceTree = tree;
      st._rawWorkspaceFiles = (tree.files || []).slice();
      if (st.activeWorkflowId) {
        const [diffs, outs] = await Promise.all([
          global.TorqAPI.requestJson('/api/studio/workspace/diffs?workflow_id=' + encodeURIComponent(st.activeWorkflowId)),
          global.TorqAPI.requestJson('/api/studio/workspace/execution-outputs?workflow_id=' + encodeURIComponent(st.activeWorkflowId)),
        ]);
        st.diffs = diffs;
        st.executionOutputs = outs;
      }
      renderCurrentView();
    } catch (err) {
      global.TorqAPI.showToast('Workspace inspection error: ' + err.message, 'error');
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
    const st = global.TorqWorkbench.state;
    try {
      const qs =
        '?path=' +
        encodeURIComponent(relativePath) +
        (st.activeProjectId ? '&project_id=' + encodeURIComponent(st.activeProjectId) : '');
      const data = await global.TorqAPI.requestJson('/api/studio/workspace/file' + qs);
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
    try {
      const data = await global.TorqAPI.requestJson('/api/studio/agents');
      global.TorqWorkbench.state.agents = data.agents || [];
      renderCurrentView();
    } catch (err) {
      global.TorqAPI.showToast('Failed to load agents: ' + err.message, 'error');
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
    try {
      const data = await global.TorqAPI.requestJson('/api/studio/approvals');
      const st = global.TorqWorkbench.state;
      st.approvals = data.approvals || [];
      st.pendingApprovalsCount = data.pending_count || 0;
      renderCurrentView();
    } catch (err) {
      global.TorqAPI.showToast('Failed to load approvals: ' + err.message, 'error');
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
    const st = global.TorqWorkbench.state;
    try {
      const qs = query ? '?q=' + encodeURIComponent(query) : '';
      const data = await global.TorqAPI.requestJson('/api/studio/artifacts' + qs);
      st.artifacts = data.artifacts || [];
      if (st.activeWorkflowId && !st.lineageData) {
        try {
          st.lineageData = await global.TorqAPI.requestJson('/api/studio/workflows/' + encodeURIComponent(st.activeWorkflowId) + '/lineage');
        } catch (_e) {}
      }
      renderCurrentView();
    } catch (err) {
      global.TorqAPI.showToast('Failed to load artifacts: ' + err.message, 'error');
    }
  }

  function filterArtifacts(q) {
    global.TorqWorkbench.state.artifactSearch = q;
    if (refreshTimer) global.clearTimeout(refreshTimer);
    refreshTimer = global.setTimeout(function () {
      loadArtifacts(q);
    }, 220);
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

  async function loadExecutionMonitor() {
    try {
      const data = await global.TorqAPI.requestJson('/api/studio/execution/monitor');
      global.TorqWorkbench.state.monitor = data;
      renderCurrentView();
    } catch (err) {
      global.TorqAPI.showToast('Execution monitor error: ' + err.message, 'error');
    }
  }

  async function loadTimelineEvents() {
    try {
      const data = await global.TorqAPI.requestJson('/api/studio/events?limit=150');
      const st = global.TorqWorkbench.state;
      st.events = data.events || [];
      st.seenEventIds = new Set(st.events.map(function (e) { return e.event_id; }));
      renderCurrentView();
    } catch (err) {
      global.TorqAPI.showToast('Failed to load timeline: ' + err.message, 'error');
    }
  }

  async function loadSettings() {
    try {
      const data = await global.TorqAPI.requestJson('/api/studio/settings');
      global.TorqWorkbench.state.settingsData = data;
      renderCurrentView();
    } catch (err) {
      global.TorqAPI.showToast('Failed to load settings: ' + err.message, 'error');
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
        return '<option value="' + api.escapeHtml(c.path) + '">' + api.escapeHtml(c.label + ' — ' + c.path + (c.is_git_repo ? ' [Git]' : '')) + '</option>';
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
        const created = await api.requestJson('/api/studio/projects', {
          method: 'POST',
          body: {
            project_name: modal.querySelector('#wb-np-name').value.trim(),
            project_description: modal.querySelector('#wb-np-desc').value.trim(),
            workspace_root: wsIn.value.trim(),
            technical_constraints: listC,
            auto_start: modal.querySelector('#wb-np-autostart').checked,
          },
        });
        closeModal();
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
      '<input id="wb-gs-input" type="search" placeholder="Search Studio projects, workflows, agents, artifacts, tasks, approvals..." class="flex-1 bg-transparent text-sm text-white focus:outline-none">' +
      '<button type="button" id="wb-gs-close" class="text-xs text-slate-400 hover:text-white font-mono">ESC</button>' +
      '</div>' +
      '<div id="wb-gs-results" class="p-3 max-h-[62vh] overflow-y-auto text-xs text-slate-400">Type at least 1 character to search persisted factory records.</div>' +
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
          const res = await api.requestJson('/api/studio/search?q=' + encodeURIComponent(q));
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
          results.innerHTML = sections.length ? sections.join('') : '<div class="text-slate-500">No matching persisted records.</div>';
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

  async function navigateTo(route) {
    global.TorqWorkbench.state.mobileRailOpen = false;
    global.TorqWorkbench.setRoute(route);
    renderCurrentView();
    if (route === 'overview') await loadOverview();
    else if (route === 'projects') await loadProjects();
    else if (route === 'workbench') await loadWorkbenchAssets();
    else if (route === 'workflows') await loadWorkflows();
    else if (route === 'agents') await loadAgents();
    else if (route === 'approvals') await loadApprovals();
    else if (route === 'artifacts') await loadArtifacts(global.TorqWorkbench.state.artifactSearch);
    else if (route === 'monitor') await loadExecutionMonitor();
    else if (route === 'timeline') await loadTimelineEvents();
    else if (route === 'settings') await loadSettings();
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
      const sModal = document.getElementById('wb-global-search-modal');
      if (sModal) sModal.remove();
      const npModal = document.getElementById('wb-new-project-modal');
      if (npModal) npModal.remove();
    }
  }

  function bootstrapWorkbench() {
    const wb = global.TorqWorkbench;
    document.addEventListener('keydown', handleKeyboard);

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
      },
      function (statusStr) {
        wb.state.sseStatus = statusStr;
        updateHeaderIndicators();
      }
    );
    stream.start(null);
    global.TorqStudioStream = stream;

    global.addEventListener('beforeunload', function () {
      stream.stop();
    });

    navigateTo(wb.state.route);
  }

  global.TorqWorkbenchApp = {
    navigateTo: navigateTo,
    openNewProjectModal: openNewProjectModal,
    openGlobalFactorySearch: openGlobalFactorySearch,
    bootstrapWorkbench: bootstrapWorkbench,
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootstrapWorkbench);
  } else {
    bootstrapWorkbench();
  }
})(window);
