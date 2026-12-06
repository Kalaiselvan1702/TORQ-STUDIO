# TORQ CODE — Project Manager, Workspace Explorer, Switcher & Settings Repair Report

**Status:** Repaired and verified via automated unit/integration tests (`253 passed`) and live Playwright dashboard verification at `http://127.0.0.1:8000`.

---

## 1. Root Causes Found & Repaired

### 1.1 Projects Sidebar & Persistent Registry (`~/.torq/projects.json`)
- **Pytest pollution in user registry:** Automated tests calling `create_ui_app(...)` wrote temporary `pytest-of-admin` paths (`Inventory App`, `sub_project`, `test_ui_create_project_and_per0`, etc.) directly into `C:\Users\admin\.torq\projects.json`.
  - **Fix (`src/torq_code/ui/app.py`):** Added `_is_transient_test_workspace`, `_dedupe_project_paths` (Windows `os.path.normcase` case-insensitivity), explicit `projects_file` / `TORQ_PROJECTS_FILE` override, and automatic pytest isolation in `_get_projects_file()`. In non-pytest launches, `_load_persisted_projects` automatically prunes stale pytest directories and nonexistent paths while preserving real user directories (even if named under `Temp`). Live startup sanitized `C:\Users\admin\.torq\projects.json` down to `["E:\\Aiver\\TORQ\\test_workspace"]`.
- **Incomplete workspace activation & unsafe inline path escaping:** `/api/projects/add` and `DELETE /api/projects` previously did not atomically switch `WorkspaceWatcher`, reset `last_paused_run_id`, or reload `sessions_store`, while `/api/projects/create` used `exist_ok=True` (silently overwriting existing directories) and `index.html` interpolated Windows `\` paths into inline JS `onclick` strings.
  - **Fix:** Added shared `_activate_workspace()` (with `409 Conflict` active-run guard, SQLite session save/reload, `WorkspaceWatcher.switch_workspace()`, and `workspace_switched` SSE broadcast), rejected existing/reserved targets (`409`/`403`/`400`) in `/api/projects/create`, and replaced inline `onclick` path strings in `fetchProjects()` with DOM event listeners.

### 1.2 Workspace Files Explorer
- **Missing lazy nested loading, epoch races, and Windows string-escaping bugs:** Deeply nested directories (`max_depth=4`), `... [truncated]` markers, concurrent fetch races across workspace switches, self-matching `hasLoadedChildren`, silent `previewFile` errors, and inline JS `onclick` path strings broke tree interaction.
  - **Fix (`src/torq_code/ui/app.py`, `src/torq_code/ui/index.html`):**
    - Enhanced `GET /api/workspace` to surface `truncated` cleanly without treating sentinel rows as files, and added `GET /api/workspace/children?path=...` backed by `validate_workspace_access` + `get_workspace_tree`.
    - Fixed `hasLoadedChildren` self-match (`entry !== f`), displayed collapsed chevrons on unexpanded deep folders (`depth >= 3`), and implemented `loadFolderChildren()` with request-epoch / workspace-epoch race guards (`resetWorkspaceScopedState()`).
    - Replaced inline file action `onclick` strings with direct DOM handlers, surfaced non-blocking toast errors (`showToast()`), and kept `handleLiveRunEvent` + `initWorkspaceWatcherStream` debounced and workspace-scoped.

### 1.3 Workspace Management Modal & Native Folder Picker
- **Cross-thread Tkinter & missing writable API token header (`401`):**
  - `_pick_directory_native()` ran `tk.Tk()` inside `asyncio.to_thread` (unsafe cross-thread Tcl on Windows) and `pickFolderNative()` swallowed `data.error`. Replaced with an isolated `subprocess.run([sys.executable, "-c", _TK_PICKER_SCRIPT, ...])` so Tkinter executes safely on a dedicated main thread and errors surface cleanly inline and via toast.
  - **Critical live-browser discovery (`X-TORQ-Token` interceptor bug):** `get_index()` executed `html.replace("__TORQ_API_TOKEN__", api_token)` without `count=1`, replacing *both* `<meta name="torq-api-token">` and the `token !== '__TORQ_API_TOKEN__'` sentinel inside `window.fetch` in `index.html`. That caused `token !== token` to evaluate `false`, omitting `X-TORQ-Token` on every browser `POST`/`DELETE` request (`401 Unauthorized`). Fixed with `placeholderToken = '__TORQ_' + 'API_TOKEN__'` in `index.html` and single-replacement `html.replace("__TORQ_API_TOKEN__", api_token, 1)` in `app.py`.
  - Added busy-run/double-click guards, inline modal error banners, instant `#header-ws-name` / `#capsule-ws-name` updates upon activation, and recent-workspace removal without deleting files on disk.

### 1.4 Settings — Configuration & Health Modal
- **Stuck `"Loading configuration..."` hang & clipped modal footer:**
  - `openConfigModal()` contained `const dsb = ...; const statusColor = ...;` accidentally pasted *inside* a JS template literal string (throwing `ReferenceError` into an empty `catch (err) {}`). Also hardcoded `"Order: Gemini → Groq → Ollama"` and omitted timeout/abort/Retry handling.
  - **Fix (`src/torq_code/ui/app.py`, `src/torq_code/ui/index.html`):** Moved `dsb` / `statusColor` declarations out of the template string, enhanced `GET /api/status` (with `?probe=true` non-destructive Groq ping, `workspace_health`, `api_health`, `provider_order`, `models`, `limits` exposing zero secrets), added `AbortController` 10s timeout + active-sequence guard + explicit loading/error/**Retry**/**Refresh Health** UI, and added `max-h-[90vh] flex-col` scrolling so the `Close` button stays visible on compact viewports.

---

## 2. Modified & Added Files
- `src/torq_code/ui/app.py`: Project registry isolation & cleanup, subprocess native directory picker, shared `_activate_workspace()`, non-overwrite project creation, `GET /api/workspace/children`, enhanced `GET /api/status?probe=...`, `html.replace(..., 1)` fix, and `app.state.state_store`.
- `src/torq_code/ui/index.html`: Fixed `X-TORQ-Token` `window.fetch` interceptor, repaired Settings Configuration & Health modal (abort/timeout/retry/scroll), toast notifications, workspace epoch reset, lazy nested directory loading, DOM event handlers for Windows paths, inline validation, and immediate header synchronization.
- `tests/unit/test_project_workspace_settings_repair.py`: Regression tests covering transient registry filtering, non-overwrite `409` protection, active-project removal preservation, busy-run `409` workspace switch conflict, lazy `/api/workspace/children` traversal security, mocked picker paths/errors, `/api/status?probe=true` secret redaction, and rendered `index.html` integrity.

---

## 3. Verification Summary
- **JS Syntax Check:** `node --check` on extracted `<script>` blocks from `src/torq_code/ui/index.html` passed (`exit code 0`).
- **Automated Test Suite (`pytest tests/unit tests/integration -q`):** **253 passed** in `45.72s` after the final edit, including all 9 tests in `tests/unit/test_project_workspace_settings_repair.py` and all 18 tests in `tests/unit/test_ui.py`.
- **Live Browser Verification (`http://127.0.0.1:8000`):**
  - **Projects Sidebar:** Loaded only `test_workspace` (`pytest-of-admin` entries purged); project switch and hover removal (`✕`) confirmed non-destructive on disk.
  - **Workspace Files Explorer:** Loaded real tree (`4` entries), filter (`calc` -> `calculator.py`), file preview (`#file-modal`), and lazy child loading (`l5/` -> `GET /api/workspace/children?path=l1%2Fl2%2Fl3%2Fl4%2Fl5` -> `leaf.py` preview `LEAF_VALUE = 'lazy-loaded-ok'`).
  - **Workspace Management Modal:** Verified clean `Recent Workspaces`, invalid path inline `400` error, manual switch to `SampleVerifyProj`, creation of `BrowserCreatedProj` with immediate header/capsule update, and `409` duplicate non-overwrite rejection.
  - **Settings Modal:** Loaded real diagnostics cleanly without hanging (`Inference Providers`, `Enabled Models (4)`, `Workspace & Limits`, `Docker Sandbox Environment`, `Privacy & Egress Consent (ADR-003)`), verified `Refresh Health` active probe (`Groq API: Reachable`), and verified `Close` button visibility & dismissal with zero console/page errors.
