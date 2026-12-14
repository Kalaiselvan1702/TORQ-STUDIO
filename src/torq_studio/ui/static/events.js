/* Reusable SSE Live Event Client with Reconnect, Workspace Rebinding & Bounded Polling Fallback */

(function (global) {
  'use strict';

  class StudioEventStreamClient {
    constructor(onEvent, onStatusChange) {
      this.onEvent = onEvent;
      this.onStatusChange = onStatusChange;
      this.es = null;
      this.workflowFilter = null;
      this.workspaceRoot = null;
      this.lastEventId = null;
      this.reconnectAttempts = 0;
      this.reconnectTimer = null;
      this.pollTimer = null;
      this.stopped = false;
    }

    start(workflowId, workspaceRoot) {
      this.stopped = false;
      this.workflowFilter = workflowId || null;
      this.workspaceRoot = workspaceRoot || null;
      this.connect();
    }

    stop() {
      this.stopped = true;
      this._clearTimers();
      this._closeSource();
      this._setStatus('disconnected');
    }

    setContext(opts) {
      const nextWf = (opts && opts.workflowId) || null;
      const nextWs = (opts && opts.workspaceRoot) || null;
      const changed = this.workflowFilter !== nextWf || this.workspaceRoot !== nextWs;
      if (!changed && this.es) return;
      this.workflowFilter = nextWf;
      this.workspaceRoot = nextWs;
      this.lastEventId = null;
      this.reconnectAttempts = 0;
      if (!this.stopped) this.connect();
    }

    setWorkflowFilter(workflowId) {
      this.setContext({ workflowId: workflowId, workspaceRoot: this.workspaceRoot });
    }

    _clearTimers() {
      if (this.reconnectTimer) {
        global.clearTimeout(this.reconnectTimer);
        this.reconnectTimer = null;
      }
      if (this.pollTimer) {
        global.clearInterval(this.pollTimer);
        this.pollTimer = null;
      }
    }

    _closeSource() {
      if (this.es) {
        try {
          this.es.close();
        } catch (_e) {}
        this.es = null;
      }
    }

    _setStatus(status) {
      if (this.onStatusChange) this.onStatusChange(status);
    }

    _buildUrl() {
      const params = new URLSearchParams();
      if (this.workflowFilter) params.set('workflow_id', this.workflowFilter);
      if (this.workspaceRoot) params.set('workspace_root', this.workspaceRoot);
      if (this.lastEventId) params.set('last_event_id', this.lastEventId);
      const qs = params.toString();
      return '/api/studio/events/stream' + (qs ? '?' + qs : '');
    }

    connect() {
      if (this.stopped) return;
      this._clearTimers();
      this._closeSource();

      if (typeof global.EventSource === 'undefined') {
        this._startPollingFallback();
        return;
      }

      this._setStatus(this.reconnectAttempts > 0 ? 'reconnecting' : 'connecting');
      const es = new global.EventSource(this._buildUrl());
      this.es = es;

      const self = this;
      es.onopen = function () {
        self.reconnectAttempts = 0;
        self._setStatus('connected');
      };

      es.onmessage = function (msg) {
        if (!msg || !msg.data) return;
        try {
          const payload = JSON.parse(msg.data);
          if (payload && payload.event_id) {
            self.lastEventId = payload.event_id;
          }
          if (self.onEvent) self.onEvent(payload);
        } catch (_e) {}
      };

      es.addEventListener('heartbeat', function () {
        self.reconnectAttempts = 0;
        self._setStatus('connected');
      });

      es.onerror = function () {
        self._closeSource();
        if (self.stopped) return;
        self.reconnectAttempts += 1;
        if (self.reconnectAttempts > 5) {
          self._startPollingFallback();
          return;
        }
        self._setStatus('reconnecting');
        const delayMs = Math.min(12000, 1000 * Math.pow(2, self.reconnectAttempts - 1));
        self.reconnectTimer = global.setTimeout(function () {
          self.connect();
        }, delayMs);
      };
    }

    _startPollingFallback() {
      if (this.stopped) return;
      this._setStatus('polling');
      const self = this;
      async function pollOnce() {
        try {
          const params = new URLSearchParams({ limit: '25' });
          if (self.workflowFilter) params.set('workflow_id', self.workflowFilter);
          if (self.workspaceRoot) {
            params.set('scope', 'active');
            params.set('workspace_root', self.workspaceRoot);
          }
          const data = await global.TorqAPI.requestJson('/api/studio/events?' + params.toString());
          const list = (data && data.events) || [];
          for (let i = list.length - 1; i >= 0; i--) {
            const ev = list[i];
            if (ev && ev.event_id) self.lastEventId = ev.event_id;
            if (self.onEvent) self.onEvent(ev);
          }
        } catch (_err) {
          self._setStatus('disconnected');
        }
      }
      pollOnce();
      this.pollTimer = global.setInterval(pollOnce, 4000);
    }
  }

  global.StudioEventStreamClient = StudioEventStreamClient;
})(window);
