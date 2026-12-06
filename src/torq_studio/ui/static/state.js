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
    activeProjectId: null,
    activeWorkflowId: null,
    selectedStageId: null,
    selectedApprovalId: null,
    selectedArtifactId: null,
    selectedArtifactVersion: null,
    selectedAgentId: null,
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
    workflows: [],
    workflowDetail: null,
    agents: [],
    approvals: [],
    pendingApprovalsCount: 0,
    artifacts: [],
    monitor: null,
    events: [],
    seenEventIds: new Set(),
    workspaceTree: null,
    fileContent: null,
    diffs: null,
    executionOutputs: null,
    settingsData: null,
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
