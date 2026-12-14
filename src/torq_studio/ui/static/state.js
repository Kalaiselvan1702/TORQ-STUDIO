/* Shared Client State Store for TORQ STUDIO Factory Workbench */

(function (global) {
  'use strict';

  const STORAGE_NAV_KEY = 'torq_wb_route';
  const STORAGE_RAIL_KEY = 'torq_wb_rail_collapsed';

  const VALID_ROUTES = [
    'overview',
    'projects',
    'workbench',
    'workflows',
    'agents',
    'approvals',
    'artifacts',
    'monitor',
    'timeline',
    'settings',
    'chat',
  ];

  const state = {
    route: 'overview',
    railCollapsed: false,
    mobileRailOpen: false,
    activeWorkspaceRoot: null,
    activeWorkspaceName: null,
    activeWorkspaceIsGit: false,
    workspaceEpoch: 0,
    projectScope: 'active', // active | historical
    projectSearch: '',
    projectStatusFilter: 'all',
    workflowScope: 'active', // active | historical
    activeProjectId: null,
    activeProjectName: null,
    selectedProjectDetail: null,
    activeWorkflowId: null,
    selectedStageId: null,
    selectedApprovalId: null,
    selectedArtifactId: null,
    selectedArtifactVersion: null,
    selectedAgentId: null,
    selectedAgentDetail: null,
    selectedFilePath: null,
    openFileTabs: [],
    workbenchCenterTab: 'editor', // editor | diff | artifact | lineage
    workbenchBottomTab: 'commands', // commands | tests | changes | problems | logs
    workbenchBottomCollapsed: false,
    diffMode: 'unified', // unified | split
    sseStatus: 'connecting', // connected | reconnecting | polling | disconnected
    lastEventId: null,
    overview: null,
    projects: [],
    projectsMeta: {
      active_workspace_project_count: 0,
      archived_project_count: 0,
      historical_project_count: 0,
      active_workspace_root: '',
      active_workspace_name: '',
    },
    workflows: [],
    workflowDetail: null,
    agents: [],
    approvals: [],
    pendingApprovalsCount: 0,
    artifacts: [],
    artifactDetail: null,
    artifactSearch: '',
    lineageData: null,
    monitor: null,
    monitorDrilldown: null,
    monitorScope: 'auto', // auto | workflow | project | workspace | all
    monitorTimeWindow: 'all', // all | 1h | 24h | 7d | 30d
    executionInspector: null,
    showAllStageExecs: false,
    events: [],
    eventTypeFilter: 'all',
    seenEventIds: new Set(),
    workspaceTree: null,
    _rawWorkspaceFiles: [],
    treeFilter: '',
    inFileSearch: '',
    fileContent: null,
    diffs: null,
    executionOutputs: null,
    settingsData: null,
    loading: {},
    errors: {},
    requestEpochs: {},
    listeners: new Set(),
  };

  try {
    const hashRoute = (global.location.hash || '').replace(/^#/, '');
    const savedRoute = hashRoute || global.localStorage.getItem(STORAGE_NAV_KEY) || 'overview';
    if (VALID_ROUTES.includes(savedRoute)) {
      state.route = savedRoute;
    }
    state.railCollapsed = global.localStorage.getItem(STORAGE_RAIL_KEY) === '1';
  } catch (_e) {}

  function emitChange(topic) {
    state.listeners.forEach(function (fn) {
      try {
        fn(topic, state);
      } catch (_err) {}
    });
  }

  function subscribe(fn) {
    state.listeners.add(fn);
    return function () {
      state.listeners.delete(fn);
    };
  }

  function setRoute(routeName) {
    const next = VALID_ROUTES.includes(routeName) ? routeName : 'overview';
    state.route = next;
    state.mobileRailOpen = false;
    try {
      global.localStorage.setItem(STORAGE_NAV_KEY, next);
      if (global.location.hash !== '#' + next) {
        global.history.replaceState(null, '', '#' + next);
      }
    } catch (_e) {}
    emitChange('route');
  }

  function nextRequestToken(key) {
    state.requestEpochs[key] = (state.requestEpochs[key] || 0) + 1;
    return {
      wsEpoch: state.workspaceEpoch,
      reqEpoch: state.requestEpochs[key],
    };
  }

  function isRequestCurrent(key, token) {
    if (!token) return false;
    return token.wsEpoch === state.workspaceEpoch && token.reqEpoch === state.requestEpochs[key];
  }

  function setLoading(key, isBusy) {
    state.loading[key] = !!isBusy;
  }

  function setError(key, message) {
    if (message) {
      state.errors[key] = String(message);
    } else {
      delete state.errors[key];
    }
  }

  function resetForWorkspaceSwitch(nextRoot, nextName, isGit) {
    state.workspaceEpoch += 1;
    state.requestEpochs = {};
    state.activeWorkspaceRoot = nextRoot || state.activeWorkspaceRoot;
    state.activeWorkspaceName = nextName || state.activeWorkspaceName;
    state.activeWorkspaceIsGit = !!isGit;

    // Clear workspace-bound selections & cached records completely
    state.projectScope = 'active';
    state.workflowScope = 'active';
    state.activeProjectId = null;
    state.activeProjectName = null;
    state.selectedProjectDetail = null;
    state.activeWorkflowId = null;
    state.workflowDetail = null;
    state.selectedStageId = null;
    state.selectedApprovalId = null;
    state.selectedArtifactId = null;
    state.selectedArtifactVersion = null;
    state.artifactDetail = null;
    state.lineageData = null;
    state.selectedFilePath = null;
    state.openFileTabs = [];
    state.workspaceTree = null;
    state._rawWorkspaceFiles = [];
    state.treeFilter = '';
    state.inFileSearch = '';
    state.fileContent = null;
    state.diffs = null;
    state.executionOutputs = null;
    state.overview = null;
    state.projects = [];
    state.workflows = [];
    state.approvals = [];
    state.pendingApprovalsCount = 0;
    state.artifacts = [];
    state.monitor = null;
    state.monitorDrilldown = null;
    state.monitorScope = 'auto';
    state.monitorTimeWindow = 'all';
    state.executionInspector = null;
    state.showAllStageExecs = false;
    state.events = [];
    state.seenEventIds = new Set();
    state.lastEventId = null;
    state.loading = {};
    state.errors = {};
    emitChange('workspace_switched');
  }

  function pushLiveEvent(ev) {
    if (!ev || !ev.event_id) return false;
    if (state.seenEventIds.has(ev.event_id)) return false;
    state.seenEventIds.add(ev.event_id);
    if (state.seenEventIds.size > 600) {
      const oldest = state.seenEventIds.values().next().value;
      state.seenEventIds.delete(oldest);
    }
    state.lastEventId = ev.event_id;
    state.events.unshift(ev);
    if (state.events.length > 250) {
      state.events = state.events.slice(0, 250);
    }
    emitChange('live_event');
    return true;
  }

  global.TorqWorkbench = {
    VALID_ROUTES: VALID_ROUTES,
    state: state,
    subscribe: subscribe,
    emitChange: emitChange,
    setRoute: setRoute,
    nextRequestToken: nextRequestToken,
    isRequestCurrent: isRequestCurrent,
    setLoading: setLoading,
    setError: setError,
    resetForWorkspaceSwitch: resetForWorkspaceSwitch,
    pushLiveEvent: pushLiveEvent,
    toggleRail: function () {
      state.railCollapsed = !state.railCollapsed;
      try {
        global.localStorage.setItem(STORAGE_RAIL_KEY, state.railCollapsed ? '1' : '0');
      } catch (_e) {}
      emitChange('rail');
    },
  };
})(window);
