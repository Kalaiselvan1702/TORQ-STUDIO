# TORQ STUDIO — UI/UX Redesign, Workspace Context Remediation & Intro Experience Report

## 1. Executive Summary

This report documents the UI/UX audit, workspace/project context bug remediation, cohesive `#0B0F17` developer-platform design system, established TORQ branded startup introduction, and end-to-end Playwright + pytest verification completed exclusively inside `E:\Aivar\TORQ STUDIO`.

- **Source safety:** `E:\Aivar\TORQ CODE` remains completely untouched (verified clean in `git status -s`). Existing Git history, branch state, historical database records, failed workflow statuses, and pre-existing backend/runtime edits in `E:\Aivar\TORQ STUDIO` were preserved without committing or pushing.
- **Verification status (post-final edit):**
  - JavaScript syntax validation (`node --check`): all 8 Workbench JS modules passed (`api.js`, `diff_viewer.js`, `events.js`, `lineage_graph.js`, `state.js`, `views_core.js`, `views_factory.js`, `workbench_app.js`).
  - Backend & UI API unit/integration suite (`tests/unit` + `tests/integration/test_workbench_full_sdlc_interactions.py`): `514 passed, 1 warning in 114.77s`.
  - Live Chromium Playwright E2E suite (`verify_ui_playwright.py`): `PLAYWRIGHT_VERIFICATION_ALL_PASSED` with `CONSOLE_ERRORS: []`, `PAGE_ERRORS: []`, `FAILED_HTTP: []` across `1920x1080`, `1440x900`, `1366x768`, `820x1080`, and `390x844`.

---

## 2. Concise Pre-Implementation UI/UX Audit

Prior inspection of all 11 TORQ STUDIO Workbench views (`Overview`, `Projects`, `Project Workbench`, `Workflows`, `Agents`, `Approvals`, `Artifacts`, `Execution Monitor`, `Activity Timeline`, `Settings`, `Agent Chat`) identified the following systemic issues:

1. **Workspace/Project Context Leaks (Critical):** Switching workspaces in the top header left unrelated projects and stale workflow histories from prior workspaces rendered in `Projects`, `Overview`, and `Workflows`.
2. **Design System & CSS Drift:** Precompiled `/static/vendor/tailwind.min.css` omitted uncompiled arbitrary utility classes (`bg-[#0b0f17]`, layout gaps/grids used dynamically by views), causing transparent header/body backgrounds in the shell chrome (`<header>` rendering over default white canvas before remediation) and inconsistent spacing across the 11 views.
3. **Missing Deliberate View States:** Several views lacked consistent non-blocking skeleton loaders, actionable empty states with contextual next steps, and structured error banners with safe retry triggers.
4. **Telemetry Conflation:** HTTP request success vs. SDLC execution phases (agent execution, provider requests, tool execution, validations, retries, failures, cancellations) lacked explicit separation in the Execution Monitor.
5. **Startup & Brand Alignment:** The Workbench lacked a cohesive, reduced-motion-safe first-load branded introduction featuring the established TORQ emblem (white `T`, `#A855F7 -> #38BDF8` hex outline, left purple motion streaks, unconstrained without a square mask).

---

## 3. Root Causes of the Workspace & Project Context Bug

The workspace-to-project inconsistency traced to three synchronized defects across backend, API routing, and frontend state:

1. **Backend Workspace Sync Gap (`src/torq_code/ui/app.py`):** `_activate_workspace` updated `state_store["ws_root"]` and `sessions_store`, without propagating the active workspace change to `app.state.studio_service`.
2. **Unscoped Backend Queries (`src/torq_studio/ui/service_adapter.py`, `src/torq_studio/ui/router.py`):** `StudioWorkbenchService` queried `studio.db` globally across `get_overview`, `list_projects`, `list_workflows`, `list_approvals`, `list_artifacts`, `get_execution_monitor`, `list_events`, `search_factory`, and `stream_events` with no `workspace_root` scoping or `active`/`historical`/`all` filtering.
3. **Frontend State & SSE Desynchronization (`index.html`, `state.js`, `events.js`, `workbench_app.js`):** Workspace switches in the shell did not clear invalid selected projects/workflows in `TorqWorkbench.state`, lacked per-loader request epoch guards against stale async responses, and did not rebind `StudioEventStreamClient` to the new workspace/workflow context.

### Implemented Context Semantics & Workspace Switching Flow

- **Backend Authoritative Scoping:**
  - `_activate_workspace` in `src/torq_code/ui/app.py` calls `studio_svc.set_active_workspace(target_str)` and exposes `app.state._activate_workspace_cb`.
  - `src/torq_studio/ui/service_adapter.py` implements `_normalize_ws_key`, `_validate_scope`, `get_active_workspace_context`, `set_active_workspace`, `_get_workspace_project_sets`, `belongs_to_active_workspace` enrichment, and `scope` (`active` | `historical` | `all`) + `workspace_root` filtering across overview, search, projects, workflows, approvals, artifacts, execution monitor, recent events, and event streaming.
  - `src/torq_studio/ui/router.py` and `src/torq_studio/ui/schemas.py` expose `scope` & `workspace_root` parameters plus `GET /api/studio/workspaces/active` and `POST /api/studio/workspaces/switch` (`StudioWorkspaceSwitchRequest`).
- **Frontend State, SSE & Async Guards:**
  - `state.js` adds `activeWorkspaceRoot`, `activeWorkspaceName`, `activeWorkspaceIsGit`, `workspaceEpoch`, `projectScope`, `workflowScope`, `projectStatusFilter`, `requestEpochs`, `nextRequestToken`, `isRequestCurrent`, `setLoading`, `setError`, and `resetForWorkspaceSwitch`.
  - `events.js` implements `setContext({ workflowId, workspaceRoot })` so `/api/studio/events/stream` cleanly reconnects on context changes.
  - `workbench_app.js` wires `onWorkspaceSwitched()` and `switchStudioWorkspace()` into both UI workspace switches (`index.html` `switchWorkspace()`) and `workspace_switched` SSE events, clearing invalid selections while preserving all historical database records in `studio.db`.

---

## 4. UI/UX Design System, 11 Views & Startup Intro

### Unified `#0B0F17` Design System (`src/torq_studio/ui/static/workbench.css`)
- Standardized CSS tokens: `--wb-bg-base: #0b0f17`, `--wb-bg-rail: #0e131d`, `--wb-bg-panel: #111724`, `--wb-bg-elevated: #161e2e`, cyan accent (`#38bdf8`), violet orchestration (`#a855f7`), emerald success (`#10b981`), amber warnings/approvals (`#f59e0b`), and red reserved for genuine failures (`#ef4444`).
- Added `.wb-top-header` and `body.wb-shell` dark background rules so the shell chrome never falls back to unstyled white canvas when `/static/vendor/tailwind.min.css` lacks arbitrary hex utility classes.
- Standardized reusable components: `.wb-context-bar`, `.wb-tabs`, `.wb-skeleton`, `.wb-empty-state`, `.wb-error-banner`, accessible `:focus-visible` outlines, and responsive breakpoints down to `390x844`.

### Branded Startup Introduction (`index.html`, `workbench.css`, `workbench_app.js`)
- Built `#torq-intro-overlay` using the established TORQ emblem (`#A855F7 -> #38BDF8` hexagon, left purple motion streaks, crisp white `T`, `.torq-no-square-mask`), `TORQ STUDIO` title, and `Agentic Software Factory` subtitle.
- Non-blocking `~1.35s` first-load experience gated per browser session (`torq_studio_intro_seen` in `sessionStorage`), immediately skippable (`Skip Intro` button or `Esc`), and bypassed under `prefers-reduced-motion: reduce`. Does not block underlying data fetches; slow endpoints (such as `DockerHealthManager` + provider matrix checks on `Overview` / `Settings`) transparently display `.wb-skeleton` states until settled.

### All 11 Views Updated (`views_core.js`, `views_factory.js`, `workbench_app.js`, `api.js`)
- **Overview:** Workspace-scoped KPI strip, active workspace context bar, capacity/provider readiness matrix, active workspace projects/workflows/events, plus historical cross-workspace count link.
- **Projects:** `Active Workspace (N)` vs. `Historical Workspaces (M)` tabs, search + status filter, deliberate empty state (`No Projects in <workspace>`) with Create Project CTA and direct switch-to-historical link.
- **Project Workbench:** Active project/workflow breadcrumb header, responsive file/IDE columns, honest skeletons/error banners.
- **Workflows, Agents, Approvals, Artifacts, Activity Timeline, Settings, Agent Chat:** Consistent dark tables/cards, restrained status badges, event type filtering, provider test/priority controls, and contextual header controls (project pill `#wb-header-proj-pill`; Chat-only tools hidden outside `chat`).
- **Execution Monitor:** Separated `AGENT EXECUTIONS`, `PROVIDER REQUESTS`, `TOOL EXECUTIONS`, `VALIDATIONS`, `RETRIES`, `FAILURES`, and `CANCELLATIONS` metrics distinctly from HTTP transport, alongside lease, file-ownership, Git worktree, batch, and conflict tables.

---

## 5. Changed & Added Files (`TORQ STUDIO` UI & Tests)

| File | Purpose |
|---|---|
| `src/torq_code/ui/app.py` | Propagated `_activate_workspace` to `studio_service.set_active_workspace` & exposed `_activate_workspace_cb` |
| `src/torq_code/ui/index.html` | Added `.wb-top-header` / `bg-canvas` shell classes, `#torq-intro-overlay`, established TORQ header/welcome SVGs, `#wb-header-proj-pill`, and `onWorkspaceSwitched` hooks |
| `src/torq_studio/ui/schemas.py` | Added `StudioWorkspaceSwitchRequest` |
| `src/torq_studio/ui/service_adapter.py` | Workspace normalization, strict `active`/`historical`/`all` scoping, `belongs_to_active_workspace` tagging, active workspace context helpers |
| `src/torq_studio/ui/router.py` | Added `scope`/`workspace_root` query params plus `GET /api/studio/workspaces/active` and `POST /api/studio/workspaces/switch` |
| `src/torq_studio/ui/static/workbench.css` | `#0B0F17` design system tokens, `.wb-top-header`, `.torq-intro-overlay` & reduced-motion CSS, offline utility classes, responsive styles |
| `src/torq_studio/ui/static/state.js` | Workspace context fields, `workspaceEpoch`, `requestEpochs`, `resetForWorkspaceSwitch`, loading/error state helpers |
| `src/torq_studio/ui/static/api.js` | `renderSkeletonBlock`, `renderErrorBanner`, updated `statusBadgeHtml` |
| `src/torq_studio/ui/static/events.js` | `setContext({ workflowId, workspaceRoot })` SSE stream rebinding |
| `src/torq_studio/ui/static/views_core.js` | Overview, Projects (`Active Workspace` vs. `Historical Workspaces` & empty states), Project Workbench |
| `src/torq_studio/ui/static/views_factory.js` | Workflows, Agents, Approvals, Artifacts, Execution Monitor breakdown, Activity Timeline, Settings |
| `src/torq_studio/ui/static/workbench_app.js` | `initIntroExperience()`, `onWorkspaceSwitched()`, `switchStudioWorkspace()`, stale-response token guards |
| `tests/unit/ui/test_workbench_workspace_context_and_ux.py` | Regression tests for backend/router workspace switching, project scoping, invalid selection clearing, historical visibility, and UI markers |
| `docs/studio/PHASE_UIUX_REDESIGN_REPORT.md` | This engineering audit and verification report |

*(Pre-existing uncommitted agent/runtime/config edits in the repository prior to this task remain untouched.)*

---

## 6. Verification Results (Post-Final Edit)

1. **JavaScript Syntax Check (`node --check`):**
   - Command: `Get-ChildItem "E:\Aivar\TORQ STUDIO\src\torq_studio\ui\static\*.js" | ForEach-Object { node --check $_.FullName }`
   - Result: Exit code `0`; all 8 JS files (`api.js`, `diff_viewer.js`, `events.js`, `lineage_graph.js`, `state.js`, `views_core.js`, `views_factory.js`, `workbench_app.js`) passed.
2. **Backend & Workbench Unit / Integration Pytest Suite:**
   - Command: `& "E:\Aivar\TORQ STUDIO\.venv\Scripts\python.exe" -m pytest "E:\Aivar\TORQ STUDIO\tests\unit" "E:\Aivar\TORQ STUDIO\tests\integration\test_workbench_full_sdlc_interactions.py" -q --tb=short`
   - Result: `514 passed, 1 warning in 114.77s` (pre-existing FastAPI `TestClient` `httpx2` deprecation warning only).
3. **Live Browser E2E Verification (Playwright Chromium, fast isolated FastAPI/Uvicorn instance):**
   - Verified first-load intro overlay (`#torq-intro-overlay`) renders cleanly with established TORQ emblem and auto-dismisses within ~1.6s.
   - Verified `CAMPUS_WORKSPACE` (`Campus Event & Club Manager` + `Campus Event & Club Manager Retest` with preserved historical `failed` badge) switches live via the Workspace Modal to `STUDIO_SAMPLE_TEST`, updating `#header-ws-name` to `STUDIO_SAMPLE_TEST`, rendering `"No Projects in STUDIO_SAMPLE_TEST"` with zero Campus leakage, and keeping `Historical Workspaces (2)` accessible under its tab.
   - Verified all 11 routes (`overview`, `projects`, `workbench`, `workflows`, `agents`, `approvals`, `artifacts`, `monitor`, `timeline`, `settings`, `chat`) at `1920x1080`, plus responsive layouts at `1440x900`, `1366x768`, `820x1080`, and `390x844` with zero horizontal overflow, `CONSOLE_ERRORS: []`, `PAGE_ERRORS: []`, and `FAILED_HTTP: []`.
   - Captured screenshots inspected visually: `01_intro_overlay.png`, `02_campus_projects.png`, `03_sample_empty_projects.png`, `route_overview.png`, `route_monitor.png`, `route_agents.png`, `route_workflows.png`, `route_settings.png`, `route_chat.png`, `mobile_390_overview.png`.
4. **Repository Isolation Verification:**
   - `git -C "E:\Aivar\TORQ CODE" status -s`: completely clean (0 modifications).

---

## 7. Known Limitations & Test Scope Notes

- **Pre-existing full-SDLC E2E tests outside this scope:** This phase verified `tests/unit` and `tests/integration/test_workbench_full_sdlc_interactions.py` (`514 passed`), plus live Playwright UI/API interactions against a real `uvicorn` FastAPI server. Full live LLM E2E tests (such as `test_full_sdlc_e2e_lifecycle.py` and `test_parallel_sdlc_e2e_docker.py`, where pre-existing failures from ongoing backend agent edits exist) were not re-executed or modified as part of this UI/UX remediation.
- **Cold-load intro timer vs. slow asset loads:** Under heavy host CPU contention when `window.load` itself exceeds ~1.35s from `DOMContentLoaded`, the first-load startup intro timer (started on `DOMContentLoaded`) may finish dismissing concurrently with initial asset completion rather than extending past `1.35s` (intentionally prioritizing non-blocking Workbench availability).
- **Empty workspace Project Workbench:** When the active workspace has zero registered projects (e.g., `STUDIO_SAMPLE_TEST`), `Project Workbench` remains workspace-scoped and prompts to select/create a project in the active workspace rather than loading historical cross-workspace project artifacts.
