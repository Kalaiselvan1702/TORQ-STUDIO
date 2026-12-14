# TORQ STUDIO — Phase 1.5 Product UI/UX Refinement & Project Lifecycle Management Report

## 1. Visual & Engineering Audit

Reviewing the initial Phase 1 Workbench implementation across `1920x1080`, `1440x900`, `1366x768`, and `390x844` identified several characteristics that still felt like a generic AI-generated admin dashboard rather than a mature commercial developer platform:

1. **Card & Border Proliferation:** Overview displayed 6 bordered KPI cards above a large bordered Capacity card containing 3 bordered Provider cards (`groq`, `gemini`, `ollama`), followed by bordered tables. Execution Monitor repeated the same pattern with 13 separate bordered metric boxes.
2. **Overview Signal Noise:** Provider routing details (credentials, alternate models, HTTP metadata) visually dominated `Overview`, competing with workspace projects, workflows, and engineering status.
3. **Verbose Chrome & Dashed Empty Boxes:** Large dashed empty states (`.wb-empty-state`) and uppercase panel strips appeared identically across unrelated views.
4. **Missing Project Lifecycle Controls:** Projects could only be inspected or opened; there was no UI or backend lifecycle support to rename, soft-archive/restore, or safely permanently delete projects without disturbing unrelated workspaces or source files.
5. **Subtle Frontend Runtime & CSS Utility Bugs Found During Validation:**
   - Precompiled static `/static/vendor/tailwind.min.css` lacked `gap-x-*`, `gap-y-*`, and `.overflow-visible` utilities, causing wrapped capacity badges to touch and table dropdown menus to clip.
   - Off-route async calls (`loadOverview()` calling `loadWorkflowDetail()` and `loadWorkflows()`) triggered `renderCurrentView()` after route navigation, detaching open project dropdowns mid-interaction.

---

## 2. Design Decisions & Art Direction

- **Three-Tier Visual Hierarchy:**
  - **Primary:** Active workspace identity, active project/workflow names, tabular numeric values, and a single primary CTA button per screen (`.wb-btn-primary`).
  - **Secondary:** Clean section blocks (`.wb-section`, `.wb-section-head`) in crisp normal/sentence case with hairline `rgba(255, 255, 255, 0.068)` dividers and zero heavy shadows (`--wb-shadow-sm: none`).
  - **Tertiary:** Monospace IDs, relative timestamps, and workspace paths in muted slate (`#7d8aa0`).
- **Architectural Metric Strips (`.wb-metric-strip`):** Replaced 6 individual bordered KPI boxes on Overview and 13 boxes on Execution Monitor with continuous hairline-divided typographic strips featuring `font-variant-numeric: tabular-nums` and responsive 6/7 -> 3 -> 2 column collapses (`@media (max-width: 639.98px)` clears even-column right borders).
- **Overview Command Centre (`views_core.js`):**
  - Streamlined workspace bar showing workspace name, path, sequential/Git indicator, and `Switch` trigger.
  - Replaced noisy Overview provider cards with a compact single-line `.wb-capacity-bar` (`Mode`, `Devs`, `Slots`, `Leases`, `Batches`, `Docker Ready`) plus a quiet `Provider Routing ->` link to `Settings`.
  - Replaced multi-line empty tables with compact single-row action prompts and added color-coded event categorization dots (`workflow`, `agent`, `approval`, `provider`, `recovery`, `failure`, `system`) in the Activity Feed.
- **Per-View Refinement (`views_core.js`, `views_factory.js`):**
  - **Projects:** Three clean scopes (`Active Workspace`, `Archived`, `Historical Workspaces`), primary `Open` row action, and a restrained three-dot `.wb-menu-popover` menu (`Inspect Details`, `Open Workbench`, `Rename Project`, `Archive Project` / `Restore Project`, `Delete Project...`).
  - **Execution Monitor:** 7-column Execution Lifecycle Phase strip (`Agent Executions`, `Provider Requests`, `Tool Executions`, `Validations`, `Retries`, `Failures`, `Cancellations`) distinct from HTTP transport + compact `Concurrency Pool` bar.
  - **Settings:** Organized into `Inference Cascade & Provider Readiness`, `Execution & Sandbox Guardrails`, keyboard shortcut strip, and collapsible `Advanced StudioSettings Reference (Read-Only · Redacted)` (`<details>`), removing raw key-value clutter on default view.
  - **Timeline / Approvals / Artifacts / Agents / Workflows / Workbench / Agent Chat:** Unified hairline section styling, restrained status pills, and preserved existing established TORQ branding (`#torq-intro-overlay` preserved unmodified).
- **Frontend Stability & CSS Fixes (`workbench.css`, `workbench_app.js`):**
  - Added `renderIfOnRoute(expectedRoutes)` and silent `loadWorkflowDetail(..., { silent: true })` so background loaders update header pills without overwriting unrelated active routes or detaching open menus.
  - Deferred modal dismissal in `promptRenameProject` and `openProjectDeleteDialog` until backend confirmation and `await loadProjects(...)` complete.
  - Added `.gap-x-2.5`, `.gap-x-5`, `.gap-y-0.5`, `.gap-y-1.5`, `.overflow-visible`, and `.tabular-nums` in `workbench.css` for full offline styling reliability.

---

## 3. Before / After Visual Evidence (Playwright Screenshots)

Screenshots captured against a live FastAPI/Uvicorn instance in `C:\Users\admin\.gemini\antigravity\brain\45de0b8c-545d-4fb4-89a7-ced69143e5c7\scratch\ui_verify_shots\`:

- **Before Phase 1.5 (`route_overview.png` from Phase 1):** Overview stacked 6 heavy bordered KPI boxes over a bordered Capacity card containing 3 large Provider cards (`groq`, `gemini`, `ollama`), verbose subtitles, and dashed containers.
- **After Phase 1.5 (`campus_overview.png`, `route_overview.png`, `desktop_1440_overview.png`, `laptop_1366_overview.png`, `mobile_390_overview.png`):**
  - Overview renders one hairline-divided typographic metric strip (`2 / 0 / 0 / 0 / 0 / 0 / 8`), aligned Workspace Projects & Workflows tables with inline `Create Project` empty prompt, compact single-line `Execution Capacity` bar (`Mode Parallel  Devs 0/2  Slots 4  Leases 0  Batches 0  Docker Ready`), and categorized `Activity Feed`.
  - `02_campus_projects.png` & `modal_delete_confirm.png`: Clean Projects table with single `Open` action + vertical ellipsis menu, and custom dark safety dialog displaying authorized workspace, owned workflow/artifact/execution counts, `Archive Project` (Safe Default · Reversible) vs. `Permanently Delete` (Irreversible with project-name typed confirmation), and explicit `Preserved (never deleted)` disk file notice.
  - `route_monitor.png` & `route_settings.png`: Execution Monitor cleanly separates lifecycle phases from concurrency pool bars; Settings prioritizes provider readiness & guardrails above a collapsed `<details>` raw configuration reference.

---

## 4. Safe Project Deletion Architecture & Safety Rules

### Backend Persistence (`src/torq_studio/persistence/factory_store.py`)
- Preserved `SCHEMA_VERSION = 3` and added `_AUXILIARY_AUDIT_STATEMENTS` inside `_run_migrations()` to idempotently initialize `project_lifecycle_audit` (no foreign key restriction on `projects`, allowing audit history of `rename`, `archive`, `restore`, and `permanent_delete` to outlive project removal).
- `_inspect_project_blockers_conn(conn, project_id)`: inspects active/in-progress `workflow_runs` (`running`, `waiting_for_approval`, `paused`, `recovery_required`), `running` `agent_executions`, `active` `execution_leases`, `active` `worktree_records`, and `active` `workspace_claims`, returning exact blocker reasons and owned record counts.
- `rename_project_tx`: atomically updates project name/description and writes a `rename` row to `project_lifecycle_audit`.
- `set_project_status_tx`: idempotently toggles `ProjectStatus.ACTIVE` <-> `ProjectStatus.ARCHIVED`, enforcing `_inspect_project_blockers_conn` when archiving (`ConcurrencyError` -> HTTP `409`), writing audit metadata and `archived_at`/`archived_by`.
- `delete_project_permanently_tx`: runs inside an exclusive `BEGIN IMMEDIATE` transaction (`self._lock`):
  1. Checks if already permanently deleted via `project_lifecycle_audit` (returns idempotent `already_deleted: True` if repeated; `WorkflowError` -> HTTP `404` if never existed).
  2. Re-checks `_inspect_project_blockers_conn` atomically to prevent race conditions (`ConcurrencyError` -> HTTP `409`).
  3. Deletes strictly project-owned DB rows in safe FK order (`workspace_claims`, `execution_leases` cascading `worker_heartbeats`, `artifact_versions`, `artifacts`, `agent_executions`, `workflow_runs` cascading stages/items/approvals/events/batches/worktrees/integrations/conflicts/reservations, then `projects`).
  4. Writes immutable `permanent_delete` audit row in the same transaction; any exception triggers `conn.rollback()` cleanly.

### Service & HTTP API (`src/torq_studio/ui/service_adapter.py`, `router.py`, `schemas.py`)
- New endpoints:
  - `PATCH /api/studio/projects/{project_id}` (`StudioProjectUpdateRequest`)
  - `POST /api/studio/projects/{project_id}/archive` (`StudioProjectLifecycleRequest`)
  - `POST /api/studio/projects/{project_id}/restore` (`StudioProjectLifecycleRequest`)
  - `GET /api/studio/projects/{project_id}/deletion-preview`
  - `DELETE /api/studio/projects/{project_id}` (`StudioProjectDeleteRequest`, safe default `mode="archive"`, explicit `mode="permanent"` requiring exact `confirm_project_name`)
- **Enforced Safety Rules:**
  - `validate_safe_identifier` rejects path traversal IDs cleanly.
  - `_validate_project_ownership` rejects symlink/junction workspaces and `expected_workspace_root` mismatches with `WorkspaceSecurityError` (HTTP `403`).
  - `_live_bg_blockers` checks `self._active_tasks` for live background workflow tasks alongside DB blockers.
  - Never deletes `project.workspace_root` or any user workspace files on disk; cleanup touches only isolated project-owned subdirectories verified inside `resolve_studio_worktrees_dir()`.

---

## 5. Files Modified & Added (`TORQ STUDIO`)

| File | Summary of Changes |
|---|---|
| `src/torq_studio/persistence/factory_store.py` | Auxiliary `project_lifecycle_audit` table/index (`SCHEMA_VERSION` preserved at `3`), `_inspect_project_blockers_conn`, `rename_project_tx`, `set_project_status_tx`, `delete_project_permanently_tx`, `list_project_lifecycle_audit` |
| `src/torq_studio/ui/schemas.py` | Added `StudioProjectUpdateRequest`, `StudioProjectLifecycleRequest`, `StudioProjectDeleteRequest` |
| `src/torq_studio/ui/service_adapter.py` | Project status filtering (`active`/`archived`) & counts in `list_projects` and `get_overview`, ownership/active-execution validation, `rename_project`, `archive_project`, `restore_project`, `get_project_deletion_preview`, `delete_project`, SSE lifecycle broadcasts |
| `src/torq_studio/ui/router.py` | Added `status` filter on `GET /projects`, `PATCH /projects/{id}`, `POST /projects/{id}/archive`, `POST /projects/{id}/restore`, `GET /projects/{id}/deletion-preview`, `DELETE /projects/{id}` |
| `src/torq_studio/ui/static/workbench.css` | Refined dark tokens (`--wb-shadow-sm: none`), `.wb-metric-strip`, `.wb-capacity-bar`, `.wb-section` / `.wb-section-head`, three-dot `.wb-menu-popover`, `.wb-tl-dot`, offline `.gap-x-*`/`.gap-y-*`/`.overflow-visible` utilities, mobile grid divider polish |
| `src/torq_studio/ui/static/state.js` | Added `archived_project_count` in `projectsMeta` |
| `src/torq_studio/ui/static/views_core.js` | Redesigned Overview (typographic metric strip, compact capacity bar, quiet empty states, categorized activity feed) and Projects (`Active Workspace` / `Archived` / `Historical Workspaces` tabs, restrained three-dot menu, lifecycle buttons in detail panel) |
| `src/torq_studio/ui/static/views_factory.js` | Unified `.wb-section` styling, 7-column Execution Monitor lifecycle strip + compact pool bar, categorized Activity Timeline, grouped Settings with collapsible advanced config |
| `src/torq_studio/ui/static/workbench_app.js` | Added `promptRenameProject`, `restoreProject`, `openProjectDeleteDialog` with preview + safety confirmation dialog, `_clearRemovedProjectSelection`, `renderIfOnRoute` anti-clobber guard, SSE `project.*` live refresh |
| `tests/unit/ui/test_workbench_project_lifecycle_and_deletion.py` | Regression tests covering rename, archive/restore, active execution/lease blocking (`409`), wrong workspace guard (`403`), missing confirm (`422`), permanent deletion + artifact/sibling isolation, idempotency, transactional rollback, and path-traversal rejection |
| `docs/studio/PHASE_1_5_PRODUCT_UI_REFINEMENT_REPORT.md` | This Phase 1.5 report |

---

## 6. Verification Evidence (Post-Final Edit)

1. **JavaScript Syntax Check (`node --check`):**
   - Command: `Get-ChildItem "E:\Aivar\TORQ STUDIO\src\torq_studio\ui\static\*.js" | ForEach-Object { node --check $_.FullName }`
   - Result: Exit code `0`; all 8 JS files (`api.js`, `diff_viewer.js`, `events.js`, `lineage_graph.js`, `state.js`, `views_core.js`, `views_factory.js`, `workbench_app.js`) passed cleanly.
2. **Backend & Workbench Unit / Integration Pytest Suite:**
   - Command: `& "E:\Aivar\TORQ STUDIO\.venv\Scripts\python.exe" -m pytest "E:\Aivar\TORQ STUDIO\tests\unit" "E:\Aivar\TORQ STUDIO\tests\integration\test_workbench_full_sdlc_interactions.py" -q --tb=short`
   - Result: **`518 passed, 1 warning in 100.96s`** (including `test_workbench_workspace_context_and_ux.py` and `test_workbench_project_lifecycle_and_deletion.py`, plus existing `SCHEMA_VERSION == 3` migration checks; only pre-existing FastAPI `TestClient` `httpx2` deprecation warning).
3. **Live Playwright Chromium Verification (`verify_ui_playwright.py`):**
   - Command: `python "C:\Users\admin\.gemini\antigravity\brain\45de0b8c-545d-4fb4-89a7-ced69143e5c7\scratch\verify_ui_playwright.py"`
   - Result: **`PLAYWRIGHT_VERIFICATION_ALL_PASSED`**, `CONSOLE_ERRORS: []`, `PAGE_ERRORS: []`, `FAILED_HTTP: []`.
   - Exercised: First-load intro overlay auto-dismiss -> Overview -> Projects 3-dot menu (`Rename` -> `Archive` safe default -> `Archived` tab -> `Permanent Delete` confirmation dialog + disk file preservation) -> Workspace Switch (`CAMPUS_WORKSPACE` -> `STUDIO_SAMPLE_TEST`) -> `Historical Workspaces` tab -> all 11 routes at `1920x1080` -> `1440x900`, `1366x768`, `820x1080`, `390x844` zero horizontal overflow checks -> live visual screenshot inspection.
4. **Repository Safety Verification:**
   - `git -C "E:\Aivar\TORQ CODE" status -s`: completely clean (`0` edits).
   - No commits or pushes performed in `E:\Aivar\TORQ STUDIO`.

---

## 7. Remaining Limitations

- Full live-LLM integration suites (`test_full_sdlc_e2e_lifecycle.py`, `test_parallel_sdlc_e2e_docker.py`) were not part of this UI/UX refinement run; testing focused on `tests/unit` + `test_workbench_full_sdlc_interactions.py` (`518 passed`) and live Chromium Playwright tests against FastAPI/Uvicorn.
- Projects in active `running` / `paused` / `waiting_for_approval` states or holding active leases/worktrees intentionally block deletion with HTTP `409` rather than force-cancelling background work silently; users cancel active workflows from `Workflows` before archiving or permanently deleting.
