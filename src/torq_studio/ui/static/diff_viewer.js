/* Safe Persisted Diff Viewer (Unified & Split Modes) for TORQ STUDIO */

(function (global) {
  'use strict';

  function renderUnifiedLines(diffText) {
    const { escapeHtml } = global.TorqAPI;
    const lines = String(diffText || '').split('\n');
    let oldLine = 0;
    let newLine = 0;

    return lines
      .map(function (line) {
        let rowCls = '';
        let oStr = '';
        let nStr = '';
        if (line.startsWith('@@')) {
          rowCls = 'wb-diff-hdr';
          const m = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
          if (m) {
            oldLine = parseInt(m[1], 10);
            newLine = parseInt(m[2], 10);
          }
        } else if (line.startsWith('+++') || line.startsWith('---')) {
          rowCls = 'wb-diff-hdr';
        } else if (line.startsWith('+')) {
          rowCls = 'wb-diff-add';
          nStr = String(newLine || '');
          if (newLine > 0) newLine += 1;
        } else if (line.startsWith('-')) {
          rowCls = 'wb-diff-del';
          oStr = String(oldLine || '');
          if (oldLine > 0) oldLine += 1;
        } else {
          if (oldLine > 0) {
            oStr = String(oldLine);
            oldLine += 1;
          }
          if (newLine > 0) {
            nStr = String(newLine);
            newLine += 1;
          }
        }
        return (
          '<div class="wb-code-line ' +
          rowCls +
          '">' +
          '<span class="wb-ln">' +
          escapeHtml(oStr) +
          '</span>' +
          '<span class="wb-ln">' +
          escapeHtml(nStr) +
          '</span>' +
          '<span class="whitespace-pre font-mono flex-1">' +
          escapeHtml(line) +
          '</span></div>'
        );
      })
      .join('');
  }

  function renderSplitDiff(diffText) {
    const { escapeHtml } = global.TorqAPI;
    const lines = String(diffText || '').split('\n');
    const leftRows = [];
    const rightRows = [];
    lines.forEach(function (line) {
      if (line.startsWith('---') || line.startsWith('+++') || line.startsWith('@@')) {
        leftRows.push('<div class="wb-code-line wb-diff-hdr px-2 font-mono">' + escapeHtml(line) + '</div>');
        rightRows.push('<div class="wb-code-line wb-diff-hdr px-2 font-mono">' + escapeHtml(line) + '</div>');
      } else if (line.startsWith('-')) {
        leftRows.push('<div class="wb-code-line wb-diff-del px-2 font-mono whitespace-pre">' + escapeHtml(line.slice(1)) + '</div>');
        rightRows.push('<div class="wb-code-line px-2 text-slate-600">&nbsp;</div>');
      } else if (line.startsWith('+')) {
        leftRows.push('<div class="wb-code-line px-2 text-slate-600">&nbsp;</div>');
        rightRows.push('<div class="wb-code-line wb-diff-add px-2 font-mono whitespace-pre">' + escapeHtml(line.slice(1)) + '</div>');
      } else {
        const clean = line.startsWith(' ') ? line.slice(1) : line;
        leftRows.push('<div class="wb-code-line px-2 font-mono whitespace-pre">' + escapeHtml(clean) + '</div>');
        rightRows.push('<div class="wb-code-line px-2 font-mono whitespace-pre">' + escapeHtml(clean) + '</div>');
      }
    });
    return (
      '<div class="grid grid-cols-1 md:grid-cols-2 divide-y md:divide-y-0 md:divide-x divide-white/10 text-xs overflow-auto">' +
      '<div><div class="px-2 py-1 text-[10px] font-mono text-slate-400 bg-black/40 border-b border-white/5">BEFORE (BASELINE)</div>' +
      leftRows.join('') +
      '</div>' +
      '<div><div class="px-2 py-1 text-[10px] font-mono text-slate-400 bg-black/40 border-b border-white/5">AFTER (CHANGESET)</div>' +
      rightRows.join('') +
      '</div></div>'
    );
  }

  function renderDiffList(diffs, diffMode, onToggleMode) {
    const { escapeHtml, statusBadgeHtml } = global.TorqAPI;
    if (!diffs || !diffs.length) {
      return '<div class="wb-empty">No persisted developer changesets recorded for this workflow yet.</div>';
    }
    const mode = diffMode === 'split' ? 'split' : 'unified';
    const toggleId = 'wb-diff-mode-toggle';
    const header =
      '<div class="flex items-center justify-between mb-3">' +
      '<div class="text-xs text-slate-400">' +
      diffs.length +
      ' persisted file change(s) from verified <span class="font-mono text-slate-200">CodeChangeSet</span> artifacts' +
      '</div>' +
      '<div class="flex items-center gap-1">' +
      '<button type="button" data-diff-mode="unified" class="wb-btn ' +
      (mode === 'unified' ? 'wb-btn-primary' : '') +
      ' py-1 px-2 text-[11px]">Unified</button>' +
      '<button type="button" data-diff-mode="split" class="wb-btn ' +
      (mode === 'split' ? 'wb-btn-primary' : '') +
      ' py-1 px-2 text-[11px]">Side-by-Side</button>' +
      '</div></div>';

    const items = diffs
      .map(function (d) {
        const diffBody = d.unified_diff
          ? mode === 'split'
            ? renderSplitDiff(d.unified_diff)
            : '<div class="wb-code-viewer py-1">' + renderUnifiedLines(d.unified_diff) + '</div>'
          : '<pre class="p-3 text-xs font-mono text-slate-300 whitespace-pre-wrap">' +
            escapeHtml(d.new_content || '(empty)') +
            '</pre>';
        return (
          '<article class="wb-panel overflow-hidden mb-3">' +
          '<div class="wb-panel-header flex-wrap">' +
          '<div class="flex items-center gap-2 normal-case tracking-normal">' +
          '<span class="font-mono text-sky-300 text-xs">' +
          escapeHtml(d.relative_path) +
          '</span>' +
          '<span class="wb-badge wb-badge-info">' +
          escapeHtml(d.operation) +
          '</span>' +
          statusBadgeHtml(d.integration_status || d.validation_status) +
          '</div>' +
          '<div class="flex items-center gap-2 text-[10.5px] font-mono normal-case text-slate-400">' +
          '<span>Task: ' + escapeHtml(d.task_id) + '</span>' +
          '<span>&middot;</span>' +
          '<span>Changeset v' + escapeHtml(d.artifact_version) + '</span>' +
          '</div></div>' +
          '<div class="px-3 py-1.5 border-b border-white/5 text-[11px] text-slate-400 flex flex-wrap gap-4 bg-black/20 font-mono">' +
          '<span>Prev SHA: ' + escapeHtml((d.previous_sha256 || 'none').slice(0, 14)) + '</span>' +
          '<span>New SHA: ' + escapeHtml((d.new_sha256 || 'none').slice(0, 14)) + '</span>' +
          '<span class="font-sans text-slate-300">Reason: ' + escapeHtml(d.reason) + '</span>' +
          '</div>' +
          diffBody +
          '</article>'
        );
      })
      .join('');

    setTimeout(function () {
      document.querySelectorAll('[data-diff-mode]').forEach(function (btn) {
        btn.onclick = function () {
          if (onToggleMode) onToggleMode(btn.getAttribute('data-diff-mode'));
        };
      });
    }, 0);

    return '<div id="' + toggleId + '">' + header + items + '</div>';
  }

  global.TorqDiffViewer = {
    renderDiffList: renderDiffList,
  };
})(window);
