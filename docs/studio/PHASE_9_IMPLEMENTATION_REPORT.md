# TORQ STUDIO — Phase 9 Implementation Report
## Factory Workbench: Complete UI/UX Transformation & Real-Time Execution Telemetry

**Programme:** AIVER Mentorship Programme — Project 2  
**Project:** TORQ STUDIO — Agentic Software Factory  
**Repository:** `E:\Aiver\TORQ STUDIO`  
**Branch:** `studio/development`  
**Phase 8 Baseline Commit:** `2134771`  
**Original TORQ CODE Commit (Unmodified):** `8886e2e`  
**Docker Engine Verified:** `29.8.2` (`torq-sandbox:latest`)

---

## 1. Executive Summary

Phase 9 transforms the legacy single-pane chat UI (`src/torq_code/ui/`) into a full-featured, local-first **Agentic Software Factory Workbench** integrated directly with all TORQ STUDIO backend engines from Phases 0–8 (`FullSDLCFactoryService`, `FactoryOrchestrator`, `FactoryStore`, `ArtifactStore`, `AgentRegistry`, `ApprovalManager`, `ConcurrencyController`, `DockerHealthManager`, `PathGuard`/`WorkspaceReader`, and `WorkflowEventBus`).

Rather than replacing the repository's lightweight frontend stack with an external framework or CDN dependency, Phase 9 extends the existing dark charcoal/graphite HTML/CSS/JS shell incrementally using modular vanilla JavaScript, local vendored assets under `/static/vendor/`, offline-safe utility CSS rules in `/studio-assets/workbench.css`, and a Pydantic-validated `/api/studio/*` + Server-Sent Events (`/api/studio/events/stream`) FastAPI router (`src/torq_studio/ui/`). All legacy chat routes (`/api/status`, `/api/settings/offline`, `/api/task`, etc.), localhost/token security middleware (`local_api_security_middleware`), and the signature TORQ T-logo particle disintegration animation (with square mask clipping removed via `.torq-no-square-mask`) remain preserved and functional.

---

## 2. Phase 9 Architecture & Data Flow

```mermaid
flowchart TB
    Browser["Workbench Browser UI (index.html + /studio-assets/*.js + workbench.css)"]
    HTTP["FastAPI App (src/torq_code/ui/app.py)<br/>localhost Host/Origin + X-TORQ-Token Middleware"]
    Router["Studio Workbench Router (src/torq_studio/ui/router.py)<br/>/api/studio/* + /studio-assets"]
    Adapter["StudioWorkbenchService (src/torq_studio/ui/service_adapter.py)"]

    subgraph Backend["Persisted Phase 0-8 Factory Services"]
        Factory["FullSDLCFactoryService / FactoryOrchestrator"]
        Store["FactoryStore SQLite (~/.torq/studio.db)"]
        Artifacts["ArtifactStore + ArtifactLineageService"]
        Registry["AgentRegistry (8 Specialist Agents)"]
        EventBus["WorkflowEventBus (add_listener / remove_listener)"]
        Workspace["WorkspaceReader + PathGuard + Worktrees"]
        Docker["DockerHealthManager"]
    end

    Browser -->|"REST JSON (/api/studio/*)"| HTTP --> Router --> Adapter
    Browser -->|"SSE (EventSource /api/studio/events/stream)"| Router
    Adapter --> Factory
    Adapter --> Store
    Adapter --> Artifacts
    Adapter --> Registry
    Adapter --> Workspace
    Adapter --> Docker
    EventBus -->|"live WorkflowEvent listener"| Adapter
```

### Live Event Streaming & Stale-Approval Guard Sequence

```mermaid
sequenceDiagram
    autonumber
    participant UI as Browser Workbench UI
    participant SSE as /api/studio/events/stream
    participant API as /api/studio/* Router
    participant SVC as StudioWorkbenchService
    participant BUS as WorkflowEventBus / FactoryStore

    UI->>SSE: Connect EventSource (optional ?workflow_id=&last_event_id=)
    SVC->>BUS: Query recent historical events (> since_event_id)
    SSE-->>UI: Replay buffered events + continuous keep-alive / live events

    UI->>API: POST /api/studio/approvals/{approval_id}/approve (expected_artifact_id, expected_artifact_version)
    API->>SVC: approve_gate(approval_id, req)
    SVC->>BUS: Validate pending approval + artifact version match -> ApprovalManager.approve(...)
    BUS-->>SVC: Updated ApprovalRequest + WorkflowEvent emitted
    SVC-->>SSE: Push live event (approval.approved)
    API-->>UI: 200 OK (updated approval + workflow state)
    SSE-->>UI: Deduped live event updates Overview KPI, Approvals badge & Timeline
```

---

## 3. Global Workbench Shell & Navigation

The top-level application shell is defined in [index.html](file:///E:/Aiver/TORQ%20STUDIO/src/torq_code/ui/index.html) and coordinated by [workbench_app.js](file:///E:/Aiver/TORQ%20STUDIO/src/torq_studio/ui/static/workbench_app.js) + [state.js](file:///E:/Aiver/TORQ%20STUDIO/src/torq_studio/ui/static/state.js):

1. **Top Command Bar:** Mobile drawer toggle (`#wb-mobile-rail-toggle`), TORQ STUDIO monogram & version pill, desktop rail collapse toggle (`Ctrl+B`), active project workspace selector, active workflow pill (`#wb-header-wf-pill`), global search launcher (`#wb-header-search-btn`, `Cmd/Ctrl+K`), live approvals counter badge (`#wb-header-apr-count`), SSE status indicator (`#wb-header-sse-dot`, `#wb-header-sse-label`), Working Memory drawer trigger, multi-provider inference cascade indicators, settings modal trigger, and clear conversation action.
2. **Collapsible Left Navigation Rail (`#studio-nav-rail`):** 11 primary destinations with keyboard shortcuts (`Alt+1` through `Alt+0`):
   - `Overview` (`Alt+1`)
   - `Projects` (`Alt+2`)
   - `Project Workbench` (`Alt+3`)
   - `Workflows` (`Alt+4`)
   - `Agents` (`Alt+5`)
   - `Approvals` (`Alt+6`, live pending count badge)
   - `Artifacts` (`Alt+7`)
   - `Execution Monitor` (`Alt+8`, active developer badge)
   - `Activity Timeline` (`Alt+9`)
   - `Settings` (`Alt+0`)
   - `Agent Chat` (switches cleanly to the preserved Ask / Plan / Agent chat workspace while hiding `#studio-workbench-root`)
3. **Bottom IDE Status Bar:** Persistent operational status strip across desktop and mobile viewports.

---

## 4. Studio Workbench Backend (`/api/studio/*`)

Implemented under `src/torq_studio/ui/` with strict separation of concerns—HTTP routing & input validation in `router.py`/`schemas.py`, facade orchestration in `service_adapter.py`, and read pagination helpers in `FactoryStore` (`src/torq_studio/persistence/factory_store.py`).

### Added/Modified Backend Modules

| File | Responsibility |
|---|---|
| `src/torq_studio/ui/__init__.py` | Package exports (`mount_studio_workbench`, `create_studio_router`, `StudioWorkbenchService`) |
| `src/torq_studio/ui/schemas.py` | Pydantic v2 request/response envelopes (`StudioCreateProjectWorkflowRequest`, `StudioWorkflowActionRequest`, `StudioApprovalDecisionRequest`, `StudioAgentToggleRequest`, `StudioErrorResponse`) with identifier validation |
| `src/torq_studio/ui/service_adapter.py` | `StudioWorkbenchService` adapting `FullSDLCFactoryService`, `FactoryStore`, `ArtifactStore`, `AgentRegistry`, `DockerHealthManager`, `PathGuard`/`build_workspace_reader`, and SSE subscriber queues |
| `src/torq_studio/ui/router.py` | FastAPI `/api/studio/*` endpoints, `/studio-assets` static mount, `_safe_id` checks, and scrubbed JSON error mapping (`_raise_studio_http`) |
| `src/torq_studio/persistence/factory_store.py` | Bounded/paginated read helpers (`list_projects`, `list_workflow_runs`, `list_agent_executions`, `list_recent_events`, `list_artifacts_catalog`, `list_worker_heartbeats`, plus optional `workflow_id` filtering on batch/integration/conflict queries) |
| `src/torq_studio/orchestration/events.py` | Listener subscription methods (`add_listener`, `remove_listener`) on `WorkflowEventBus` |
| `src/torq_code/ui/app.py` | Optional `studio_db_path`, `studio_settings`, and `studio_orchestrator` args in `create_ui_app`, calling `mount_studio_workbench` and cleanly shutting down `app.state.studio_service` in `lifespan` |
| `src/torq_studio/cli.py` | Updated `torq-studio ui` command supporting `--db` (`studio_db_path`) and launching `create_ui_app` |

### Implemented `/api/studio/*` Endpoint Inventory

| Group | Method & Path | Purpose |
|---|---|---|
| Overview & Search | `GET /api/studio/overview` | Factory KPIs, configured vs observed resource utilization, Docker health, recent projects/workflows/events |
| Global Search | `GET /api/studio/search` | Bounded query across persisted projects, workflows, agents, artifacts, and approvals |
| Settings | `GET /api/studio/settings` | Redacted Studio configuration and database recovery summary |
| Workspace & Projects | `GET /api/studio/workspaces/roots`, `GET /api/studio/projects`, `POST /api/studio/projects`, `GET /api/studio/projects/{project_id}` | Authorized workspace roots, project creation (with `FullSDLCProjectInput` & idempotency key), and project inspection |
| Workflows | `GET /api/studio/workflows`, `POST /api/studio/workflows`, `GET /api/studio/workflows/{workflow_id}`, `GET /api/studio/workflows/{workflow_id}/stages/{stage_id}` | Listing, creation, stage-by-stage state & transitions inspection |
| Workflow Actions & Provenance | `POST .../start`, `.../pause`, `.../resume`, `.../cancel`, `GET .../lineage`, `GET .../delivery`, `POST /api/studio/workflows/recover` | Lifecycle control, artifact lineage validation (`WorkflowLineageReport`), final delivery report, and recovery sweep |
| Specialist Agents | `GET /api/studio/agents`, `GET /api/studio/agents/{agent_id}`, `POST /api/studio/agents/{agent_id}/toggle` | 8 registered specialists metadata, execution history, and enable/disable toggle |
| Approvals Governance | `GET /api/studio/approvals`, `GET /api/studio/approvals/{approval_id}`, `POST .../approve`, `.../reject`, `.../request-changes` | Gate details, version-pinned stale-approval conflict checking (`409` on mismatch), and decision persistence |
| Artifacts | `GET /api/studio/artifacts`, `GET /api/studio/artifacts/{artifact_id}` | Versioned artifact catalog filtering, schema/JSON inspection, hashes, and parent/child provenance |
| Workspace Explorer & Diffs | `GET /api/studio/workspace/tree`, `GET /api/studio/workspace/file`, `GET /api/studio/workspace/diffs`, `GET /api/studio/workspace/execution-outputs` | `PathGuard`-enforced directory tree & read-only source reading (rejects symlink escapes / traversal / `..`), normalized `CodeChangeSet` diffs, and sandbox execution output |
| Execution & Telemetry | `GET /api/studio/execution/monitor`, `GET /api/studio/events`, `GET /api/studio/events/stream` | Active worker heartbeats, leases, worktrees, conflict reports, event history pagination, and live SSE streaming (`Last-Event-ID` / `last_event_id` resume) |

---

## 5. Workbench Views & Frontend Modules

| Asset (`src/torq_studio/ui/static/`) | Lines | Responsibility |
|---|---:|---|
| `workbench.css` | 600 | Charcoal/graphite IDE design tokens, `.wb-*` components, responsive drawer breakpoints (`max-width: 767.98px`, `1120px`), `.torq-no-square-mask`, offline-safe utility classes |
| `api.js` | 187 | `escapeHtml`, DOMPurify+Marked markdown sanitizer, relative time/duration formatting, semantic status badges, toast/dialog helpers |
| `state.js` | 130 | Reactive client state store with route hash/localStorage persistence and event deduplication (`seenEventIds`) |
| `events.js` | 149 | `StudioEventStreamClient` managing `EventSource` reconnects, deduplication by event ID, and polling fallback |
| `diff_viewer.js` | 167 | Unified & side-by-side diff renderer backed by persisted `CodeChangeSet` artifacts |
| `lineage_graph.js` | 225 | Responsive inline SVG DAGs for the 12-stage Full SDLC workflow and immutable `ArtifactLineageService` provenance graph |
| `views_core.js` | 459 | Overview dashboard, Projects directory, 3-pane Project Workbench IDE (File Explorer + Code/Diff/Artifact Viewer + Sandbox/Test/Changes Bottom Tabs), Workflows DAG & Stage Inspector |
| `views_factory.js` | 515 | Specialist Agents catalog, Human Approvals queue & diff/artifact gate review, Artifact browser, Parallel Execution Monitor, Activity Timeline, Studio Settings |
| `workbench_app.js` | 861 | Navigation rail renderer, route dispatcher, SSE event bindings, keyboard shortcuts (`Ctrl+K`, `Ctrl+B`, `Alt+1..0`, `Esc`), New Project wizard modal |

---

## 6. Security & Isolation Preserved in the UI Layer

- **No Raw Shell Access:** The UI exposes zero host shell or arbitrary command runner endpoints; users inspect read-only workspace files and bounded sandbox test/lint results (`SandboxRunner` / `QATestExecutionReport`).
- **Path Traversal & Symlink Defense:** `GET /api/studio/workspace/tree` and `GET /api/studio/workspace/file` resolve through `build_workspace_reader` / `PathGuard` and reject `..`, root escapes, excluded directories, and symlink junctions (`403 WorkspaceSecurityError` / `400 invalid_identifier`).
- **XSS & Secret Scrubbing:** All rendered JSON/HTML passes through `escapeHtml` or `DOMPurify.sanitize` with forbidden active tags/attributes (`script`, `iframe`, `onerror`, `onclick`, `style`). Server exceptions pass through `scrub_secrets(...)` in `_raise_studio_http` without exposing raw tracebacks.
- **Origin & Token Protection:** All `/api/studio/*` and chat APIs remain protected by `local_api_security_middleware` (`X-TORQ-Token` header auto-injected by `window.fetch` override in `index.html`, localhost `Host`/`Origin` enforcement).

---

## 7. Verification Summary

### Automated Checks (Re-run After All Final Edits)

| Check | Command | Result |
|---|---|---|
| Ruff Linter | `.\.venv\Scripts\python.exe -m ruff check src/torq_studio tests/unit/ui tests/integration/test_workbench_full_sdlc_interactions.py tests/unit/test_phase1_studio_foundation.py` | **Passed** (`All checks passed!`) |
| Mypy Type Checker | `.\.venv\Scripts\python.exe -m mypy src/torq_studio --follow-imports=silent` | **Passed** (`Success: no issues found in 111 source files`) |
| Python Bytecode Compile | `.\.venv\Scripts\python.exe -m compileall -q src` | **Passed** (exit code `0`) |
| Dependency Integrity | `.\.venv\Scripts\python.exe -m pip check` | **Passed** (`No broken requirements found.`) |
| JS Syntax Check | `node --check` on every `.js` file under `src/` | **Passed** (`JS SYNTAX OK`) |
| Full Unit + Integration Suite (Live Docker `29.8.2`) | `.\.venv\Scripts\python.exe -m pytest tests/unit tests/integration -q` | **512 passed, 0 failed, 0 skipped** (1 warning, `147.60s`) |

Phase 9 specific test modules included in the full passing suite:
- `tests/unit/ui/test_workbench_api_projects_and_workflows.py::test_workbench_overview_projects_workflows_and_security`
- `tests/unit/ui/test_workbench_api_agents_approvals_artifacts.py::test_workbench_agents_approvals_stale_guard_and_artifacts`
- `tests/unit/ui/test_workbench_api_workspace_execution_events.py::test_workbench_workspace_security_diffs_monitor_events_and_assets`
- `tests/integration/test_workbench_full_sdlc_interactions.py::test_workbench_full_sdlc_end_to_end_and_rejected_gate`
- `tests/unit/test_ui.py` (18 legacy + shell preservation tests)

### Live Browser Verification (`http://127.0.0.1:8765`, Desktop `1440x900` & Mobile `390x844`)

Live browser verification via headless Playwright inspected all views, verified zero JS console errors and zero failed network responses (`>= 400`) across initial and re-verified runs, exercised real gate approval (`POST /api/studio/approvals/{id}/approve` returning HTTP `200`, updating gate state and clearing pending badge counts), inspected workspace file viewing & `CodeChangeSet` diffs, inspected responsive 12-stage Full SDLC SVG DAG fit, verified `Agent Chat` cleanly hides `#studio-workbench-root`, and verified mobile `390x844` layout has zero horizontal overflow (`390.4px` container width) and clean off-screen navigation drawer open/close behavior.

---

## 8. Repository Integrity Check

- **Active Development Repository (`E:\Aiver\TORQ STUDIO`):** Branch `studio/development`, baseline `2134771`.
- **Inherited Repository (`E:\Aiver\TORQ CODE`):** Unmodified at `8886e2e`.
- **GitHub Remote (`origin`):** `https://github.com/Kalaiselvan1702/TORQ-STUDIO.git` (no remote pushes performed).
