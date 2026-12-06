/* Shared API, HTML sanitization, formatting, Toast & Confirm utilities for TORQ STUDIO */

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
    if (['succeeded', 'completed', 'approved', 'passed', 'valid', 'released', 'idle', 'active'].includes(s)) {
      cls = 'wb-badge-success';
      icon = 'fa-circle-check';
    } else if (['running', 'ready', 'executing', 'online'].includes(s)) {
      cls = 'wb-badge-info';
      icon = 'fa-circle-play';
    } else if (['waiting_for_approval', 'pending', 'paused', 'changes_requested', 'changes_required', 'recovery_required'].includes(s)) {
      cls = 'wb-badge-warning';
      icon = 'fa-clock';
    } else if (['failed', 'blocked', 'rejected', 'error', 'expired', 'conflict', 'disabled', 'cancelled'].includes(s)) {
      cls = 'wb-badge-danger';
      icon = 'fa-circle-xmark';
    } else if (['skipped'].includes(s)) {
      cls = 'wb-badge-indigo';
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
      const detail =
        (data && data.detail && typeof data.detail === 'object' && data.detail.detail) ||
        (data && data.detail) ||
        ('HTTP ' + resp.status);
      const err = new Error(String(detail));
      err.status = resp.status;
      err.payload = data;
      throw err;
    }
    return data;
  }

  function showToast(message, kind) {
    let host = document.getElementById('wb-toast-host');
    if (!host) {
      host = document.createElement('div');
      host.id = 'wb-toast-host';
      host.className = 'fixed bottom-8 right-4 flex flex-col gap-2 max-w-sm pointer-events-none';
      host.style.zIndex = '90';
      document.body.appendChild(host);
    }
    const toast = document.createElement('div');
    const borderCls =
      kind === 'error'
        ? 'border-red-500/45 text-red-200 bg-[#1c1013]'
        : kind === 'warning'
        ? 'border-amber-500/45 text-amber-200 bg-[#19150d]'
        : 'border-sky-500/40 text-slate-100 bg-[#111722]';
    toast.setAttribute('role', 'status');
    toast.className =
      'pointer-events-auto border rounded-md px-3 py-2 text-xs shadow-lg flex items-start gap-2 ' +
      borderCls;
    toast.innerHTML =
      '<span class="flex-1 leading-snug">' +
      escapeHtml(message) +
      '</span>' +
      '<button type="button" aria-label="Dismiss notification" class="text-slate-400 hover:text-white ml-1">&times;</button>';
    toast.querySelector('button').onclick = function () {
      toast.remove();
    };
    host.appendChild(toast);
    global.setTimeout(function () {
      if (toast.parentNode) toast.remove();
    }, 5200);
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
        '<button type="button" id="wb-confirm-cancel" class="wb-btn">Keep Running</button>' +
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
    requestJson: requestJson,
    showToast: showToast,
    confirmDialog: confirmDialog,
  };
})(window);
