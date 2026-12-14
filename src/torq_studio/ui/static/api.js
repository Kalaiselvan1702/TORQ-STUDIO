/* Shared API, HTML sanitization, formatting, Toast, Skeleton, Error & Confirm utilities for TORQ STUDIO */

(function (global) {
  'use strict';

  function escapeHtml(raw) {
    if (raw === null || raw === undefined) return '';
    return String(raw)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function renderSafeMarkdown(rawText) {
    const text = rawText ? String(rawText) : '';
    if (typeof global.marked !== 'undefined' && typeof global.DOMPurify !== 'undefined') {
      const html = global.marked.parse(text, { breaks: true, gfm: true });
      return global.DOMPurify.sanitize(html, {
        USE_PROFILES: { html: true },
        FORBID_TAGS: ['script', 'style', 'iframe', 'object', 'embed', 'form'],
        FORBID_ATTR: ['onerror', 'onload', 'onclick', 'onmouseover', 'style'],
      });
    }
    return '<pre class="whitespace-pre-wrap font-mono text-xs">' + escapeHtml(text) + '</pre>';
  }

  function formatRelativeTime(isoStr) {
    if (!isoStr) return '—';
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return String(isoStr);
    const diffSec = Math.floor((Date.now() - d.getTime()) / 1000);
    if (diffSec < 10) return 'just now';
    if (diffSec < 60) return diffSec + 's ago';
    const diffMin = Math.floor(diffSec / 60);
    if (diffMin < 60) return diffMin + 'm ago';
    const diffHr = Math.floor(diffMin / 60);
    if (diffHr < 24) return diffHr + 'h ago';
    return d.toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
  }

  function formatDurationMs(ms) {
    if (ms === null || ms === undefined || Number.isNaN(Number(ms))) return '—';
    const v = Number(ms);
    if (v < 1000) return Math.round(v) + ' ms';
    return (v / 1000).toFixed(2) + ' s';
  }

  function statusBadgeHtml(statusRaw) {
    const s = String(statusRaw || 'unknown').toLowerCase();
    let cls = 'wb-badge-muted';
    let icon = 'fa-circle';
    if (['succeeded', 'completed', 'approved', 'passed', 'valid', 'validated', 'applied', 'recorded', 'released', 'idle', 'active'].includes(s)) {
      cls = 'wb-badge-success';
      icon = 'fa-circle-check';
    } else if (['running', 'ready', 'executing', 'online'].includes(s)) {
      cls = 'wb-badge-info';
      icon = 'fa-circle-play';
    } else if (['waiting_for_approval', 'waiting_approval', 'waiting_dependency', 'pending', 'paused', 'changes_requested', 'changes_required', 'recovery_required', 'superseded'].includes(s)) {
      cls = 'wb-badge-warning';
      icon = 'fa-clock';
    } else if (['failed', 'blocked', 'blocked_by_stage', 'rejected', 'error', 'expired', 'conflict', 'disabled', 'rolled_back', 'budget_exhausted', 'timed_out'].includes(s)) {
      cls = 'wb-badge-danger';
      icon = 'fa-circle-xmark';
    } else if (['cancelled'].includes(s)) {
      cls = 'wb-badge-muted';
      icon = 'fa-ban';
    } else if (['skipped'].includes(s)) {
      cls = 'wb-badge-violet';
      icon = 'fa-forward';
    }
    return (
      '<span class="wb-badge ' +
      cls +
      '"><i class="fa-solid ' +
      icon +
      ' text-[9px]" aria-hidden="true"></i>' +
      escapeHtml(statusRaw || 'unknown') +
      '</span>'
    );
  }

  function renderSkeletonBlock(cardsCount, rowsCount) {
    const cards = Array.from({ length: cardsCount || 4 })
      .map(function () {
        return '<div class="wb-skeleton wb-skeleton-card"></div>';
      })
      .join('');
    const lines = Array.from({ length: rowsCount || 5 })
      .map(function (_, idx) {
        const w = idx % 2 === 0 ? 'w-full' : 'w-5/6';
        return '<div class="wb-skeleton wb-skeleton-line ' + w + '"></div>';
      })
      .join('');
    return (
      '<div class="wb-scroll space-y-4" aria-busy="true" aria-label="Loading content">' +
      (cardsCount ? '<div class="grid grid-cols-2 md:grid-cols-4 gap-3">' + cards + '</div>' : '') +
      '<div class="wb-panel p-4 space-y-2">' + lines + '</div></div>'
    );
  }

  function renderErrorBanner(title, technicalDetail, retryButtonId) {
    return (
      '<div class="wb-error-banner mb-4" role="alert">' +
      '<div class="flex items-start gap-2.5 min-w-0">' +
      '<i class="fa-solid fa-triangle-exclamation text-red-400 mt-0.5 shrink-0" aria-hidden="true"></i>' +
      '<div class="min-w-0">' +
      '<div class="font-semibold text-red-100">' + escapeHtml(title || 'Request failed') + '</div>' +
      (technicalDetail ? '<div class="font-mono text-[11px] text-red-200/85 mt-0.5 break-all">' + escapeHtml(technicalDetail) + '</div>' : '') +
      '</div></div>' +
      (retryButtonId ? '<button type="button" id="' + escapeHtml(retryButtonId) + '" class="wb-btn wb-btn-danger py-1 px-2.5 text-[11px] shrink-0"><i class="fa-solid fa-rotate-right text-[10px]"></i>Retry</button>' : '') +
      '</div>'
    );
  }

  async function requestJson(url, options) {
    const opts = Object.assign({ method: 'GET' }, options || {});
    opts.headers = Object.assign({ 'Content-Type': 'application/json' }, opts.headers || {});
    if (opts.body && typeof opts.body !== 'string') {
      opts.body = JSON.stringify(opts.body);
    }
    const resp = await global.fetch(url, opts);
    let data = null;
    try {
      data = await resp.json();
    } catch (_err) {
      data = null;
    }
    if (!resp.ok) {
      const detailObj = data && data.detail && typeof data.detail === 'object' ? data.detail : null;
      const detail =
        (detailObj && detailObj.detail) ||
        (data && data.detail) ||
        ('HTTP ' + resp.status);
      const err = new Error(String(detail));
      err.status = resp.status;
      err.payload = data;
      err.errorCode = (detailObj && detailObj.error_code) || null;
      err.safeDetail = (detailObj && detailObj.safe_detail) || null;
      err.extra = (detailObj && detailObj.extra) || {};
      throw err;
    }
    return data;
  }

  const MAX_VISIBLE_TOASTS = 3;
  const _activeToasts = new Map();
  const _toastQueue = [];

  function _ensureToastHost() {
    let host = document.getElementById('wb-toast-host');
    if (!host) {
      host = document.createElement('div');
      host.id = 'wb-toast-host';
      host.className = 'wb-toast-host';
      host.setAttribute('role', 'region');
      host.setAttribute('aria-label', 'Notifications');
      document.body.appendChild(host);
    }
    return host;
  }

  function _syncQueueIndicator(host) {
    let pill = document.getElementById('wb-toast-queue-pill');
    if (_toastQueue.length > 0) {
      if (!pill) {
        pill = document.createElement('div');
        pill.id = 'wb-toast-queue-pill';
        pill.className = 'wb-toast-queue-pill';
      }
      pill.textContent = '+' + _toastQueue.length + ' queued notification' + (_toastQueue.length === 1 ? '' : 's');
      host.appendChild(pill);
    } else if (pill && pill.parentNode) {
      pill.remove();
    }
  }

  function _removeToastEntry(dedupeKey) {
    const entry = _activeToasts.get(dedupeKey);
    if (!entry) return;
    if (entry.timer) {
      global.clearTimeout(entry.timer);
      entry.timer = null;
    }
    if (entry.el && entry.el.parentNode) {
      entry.el.remove();
    }
    _activeToasts.delete(dedupeKey);
    const host = document.getElementById('wb-toast-host');
    if (host && _toastQueue.length > 0 && _activeToasts.size < MAX_VISIBLE_TOASTS) {
      const nextItem = _toastQueue.shift();
      _renderToastEntry(nextItem);
    } else if (host) {
      _syncQueueIndicator(host);
    }
  }

  function _toastMetaForKind(kindRaw) {
    const k = String(kindRaw || 'info').toLowerCase();
    if (k === 'error') {
      return { kind: 'error', icon: 'fa-circle-xmark', role: 'alert', live: 'assertive', persistent: true, duration: 0, label: 'Error' };
    }
    if (k === 'warning') {
      return { kind: 'warning', icon: 'fa-triangle-exclamation', role: 'status', live: 'polite', persistent: false, duration: 8500, label: 'Warning' };
    }
    if (k === 'success') {
      return { kind: 'success', icon: 'fa-circle-check', role: 'status', live: 'polite', persistent: false, duration: 4800, label: 'Success' };
    }
    if (k === 'loading') {
      return { kind: 'loading', icon: 'fa-spinner fa-spin', role: 'status', live: 'polite', persistent: true, duration: 0, label: 'In Progress' };
    }
    return { kind: 'info', icon: 'fa-circle-info', role: 'status', live: 'polite', persistent: false, duration: 5200, label: 'Info' };
  }

  function _renderToastEntry(spec) {
    const host = _ensureToastHost();
    const meta = _toastMetaForKind(spec.kind);
    const toast = document.createElement('div');
    toast.className = 'wb-toast wb-toast-' + meta.kind;
    toast.setAttribute('role', meta.role);
    toast.setAttribute('aria-live', meta.live);
    toast.setAttribute('data-toast-key', spec.key);

    const countBadge = spec.count > 1
      ? '<span class="wb-toast-count" aria-label="Repeated ' + spec.count + ' times">&times;' + spec.count + '</span>'
      : '';
    const titleHtml = spec.title
      ? '<div class="wb-toast-title">' + escapeHtml(spec.title) + countBadge + '</div>'
      : '';
    const inlineCount = !spec.title ? countBadge : '';

    toast.innerHTML =
      '<span class="wb-toast-icon" aria-hidden="true"><i class="fa-solid ' + meta.icon + '"></i></span>' +
      '<div class="wb-toast-body">' +
      titleHtml +
      '<div class="wb-toast-msg">' + escapeHtml(spec.message) + inlineCount + '</div>' +
      '</div>' +
      '<button type="button" aria-label="Dismiss notification" class="wb-toast-dismiss"><i class="fa-solid fa-xmark" aria-hidden="true"></i></button>';

    toast.querySelector('.wb-toast-dismiss').onclick = function () {
      _removeToastEntry(spec.key);
    };

    const existingPill = document.getElementById('wb-toast-queue-pill');
    if (existingPill && existingPill.parentNode === host) {
      host.insertBefore(toast, existingPill);
    } else {
      host.appendChild(toast);
    }

    const persistent = spec.persistent !== undefined ? Boolean(spec.persistent) : meta.persistent;
    const duration = spec.duration !== undefined ? Number(spec.duration) : meta.duration;
    let timer = null;
    if (!persistent && duration > 0) {
      timer = global.setTimeout(function () {
        _removeToastEntry(spec.key);
      }, duration);
    }

    _activeToasts.set(spec.key, { el: toast, count: spec.count, timer: timer, spec: spec });
    _syncQueueIndicator(host);
  }

  function showToast(message, kind, opts) {
    const cleanMsg = String(message || '').trim();
    const meta = _toastMetaForKind(kind);
    const options = opts && typeof opts === 'object' ? opts : {};
    const dedupeKey = String(options.key || (meta.kind + '|' + cleanMsg));

    if (_activeToasts.has(dedupeKey)) {
      const existing = _activeToasts.get(dedupeKey);
      existing.count += 1;
      existing.spec.count = existing.count;
      let countEl = existing.el.querySelector('.wb-toast-count');
      if (!countEl) {
        countEl = document.createElement('span');
        countEl.className = 'wb-toast-count';
        const target = existing.el.querySelector('.wb-toast-title') || existing.el.querySelector('.wb-toast-msg');
        if (target) target.appendChild(countEl);
      }
      countEl.textContent = '\u00d7' + existing.count;
      countEl.setAttribute('aria-label', 'Repeated ' + existing.count + ' times');
      if (existing.timer) {
        global.clearTimeout(existing.timer);
        const dur = options.duration !== undefined ? Number(options.duration) : meta.duration;
        existing.timer = dur > 0 ? global.setTimeout(function () { _removeToastEntry(dedupeKey); }, dur) : null;
      }
      return dedupeKey;
    }

    const queuedExisting = _toastQueue.find(function (q) { return q.key === dedupeKey; });
    if (queuedExisting) {
      queuedExisting.count += 1;
      const host = _ensureToastHost();
      _syncQueueIndicator(host);
      return dedupeKey;
    }

    const spec = {
      key: dedupeKey,
      kind: meta.kind,
      message: cleanMsg,
      title: options.title ? String(options.title) : '',
      count: 1,
      persistent: options.persistent,
      duration: options.duration,
    };

    const host = _ensureToastHost();
    if (_activeToasts.size >= MAX_VISIBLE_TOASTS) {
      _toastQueue.push(spec);
      _syncQueueIndicator(host);
      return dedupeKey;
    }

    _renderToastEntry(spec);
    return dedupeKey;
  }

  function dismissToast(key) {
    _removeToastEntry(key);
  }

  function clearToasts() {
    Array.from(_activeToasts.keys()).forEach(_removeToastEntry);
    _toastQueue.length = 0;
    const host = document.getElementById('wb-toast-host');
    if (host) _syncQueueIndicator(host);
  }

  function confirmDialog(title, message, confirmLabel, dangerous) {
    return new Promise(function (resolve) {
      let backdrop = document.getElementById('wb-confirm-modal');
      if (backdrop) backdrop.remove();
      backdrop = document.createElement('div');
      backdrop.id = 'wb-confirm-modal';
      backdrop.setAttribute('role', 'dialog');
      backdrop.setAttribute('aria-modal', 'true');
      backdrop.className = 'fixed inset-0 modal-backdrop flex items-center justify-center p-4';
      backdrop.style.zIndex = '80';
      const btnCls = dangerous ? 'wb-btn wb-btn-danger' : 'wb-btn wb-btn-primary';
      backdrop.innerHTML =
        '<div class="wb-panel max-w-md w-full p-4 space-y-3 shadow-2xl">' +
        '<h3 class="text-sm font-semibold text-white">' + escapeHtml(title) + '</h3>' +
        '<p class="text-xs text-slate-300 leading-relaxed">' + escapeHtml(message) + '</p>' +
        '<div class="flex justify-end gap-2 pt-2">' +
        '<button type="button" id="wb-confirm-cancel" class="wb-btn">Cancel</button>' +
        '<button type="button" id="wb-confirm-ok" class="' + btnCls + '">' + escapeHtml(confirmLabel || 'Confirm') + '</button>' +
        '</div></div>';
      document.body.appendChild(backdrop);

      function cleanup(ans) {
        document.removeEventListener('keydown', onKey);
        backdrop.remove();
        resolve(ans);
      }
      function onKey(e) {
        if (e.key === 'Escape') cleanup(false);
      }
      document.addEventListener('keydown', onKey);
      backdrop.querySelector('#wb-confirm-cancel').onclick = function () { cleanup(false); };
      backdrop.querySelector('#wb-confirm-ok').onclick = function () { cleanup(true); };
      backdrop.querySelector('#wb-confirm-ok').focus();
    });
  }

  global.TorqAPI = {
    escapeHtml: escapeHtml,
    renderSafeMarkdown: renderSafeMarkdown,
    formatRelativeTime: formatRelativeTime,
    formatDurationMs: formatDurationMs,
    statusBadgeHtml: statusBadgeHtml,
    renderSkeletonBlock: renderSkeletonBlock,
    renderErrorBanner: renderErrorBanner,
    requestJson: requestJson,
    showToast: showToast,
    dismissToast: dismissToast,
    clearToasts: clearToasts,
    confirmDialog: confirmDialog,
  };
})(window);
