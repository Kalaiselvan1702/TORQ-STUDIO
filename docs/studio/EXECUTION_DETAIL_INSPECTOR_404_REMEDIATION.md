# TORQ STUDIO — Execution Detail Inspector HTTP 404 & Canonical Record Resolution Remediation

## 1. Root Cause Summary

### A. Why Live Browser Requests Returned HTTP 404 on `exec-25dffefe738a`
1. **Stale Server Process vs. Disk Frontend Assets:**
   The live `torq-studio ui` backend running on `127.0.0.1:8000` prior to restart (`PID 8468` / `PID 21368`, started `14-12-2026 12:54:06 AM`) was launched before the Execution Detail Inspector routes were added to `create_studio_router`.
   Inspection of `http://127.0.0.1:8000/openapi.json` before server restart confirmed only:
   - `/api/studio/workspace/execution-outputs`
   - `/api/studio/execution/monitor`
   - `/api/studio/execution/monitor/drilldown`
   Because the browser served updated disk static JS (`views_factory.js`, `workbench_app.js`) that issued `GET /api/studio/workflows/wf-sdlc-c30fb46663/executions/exec-25dffefe738a`, the older server process returned `404 {"detail":"Not Found"}`.
   After restarting `torq-studio ui` (`PID 29676`), `http://127.0.0.1:8000/openapi.json` now exposes both execution detail routes:
   - `/api/studio/workflows/{workflow_id}/executions/{execution_id}`
   - `/api/studio/executions/{execution_id}`

2. **Contract & Error-Semantics Gaps Fixed Across Stack:**
   - **Provider Request vs. Execution ID Mismatch:** Diagnostics can display provider attempt identifiers (`attempt_id`, e.g., `att-ba80607e66`) stored in `agent_executions.attempt_id` or `failover_history_json`, whereas the backend previously only queried `agent_executions.execution_id`.
   - **HTTP Status Semantics (`409` vs `403` vs `404`):** Workflow mismatch and workspace authorization failures were both collapsed or ambiguously mapped; `WorkflowError` conflicts now return `409 Conflict` (`execution workflow conflict`), unauthorized active workspaces return `403 Forbidden`, and nonexistent records return `404 Not Found`.
   - **Historical Scope Access:** Viewing historical workflows with a different active workspace now passes `scope=active|historical` safely so historical workflow inspection succeeds without relaxing active-workspace guards.

---

## 2. Provenance of `exec-25dffefe738a`

Inspected read-only in `C:\Users\admin\.torq\studio.db` for workflow `wf-sdlc-c30fb46663`:
- **Primary Owner Table:** `agent_executions` (`execution_id = 'exec-25dffefe738a'`)
- **Related Persisted References:**
  - `work_items`: `wi-task-007-6a7d8d` (`execution_id = 'exec-25dffefe738a'`)
  - `execution_leases`: 1 row
  - `resource_reservations`: 1 row
  - `worker_heartbeats`: 24 rows
  - `workflow_events`: 56 events (`safe_metadata_json` referencing `exec-25dffefe738a`, ending with `concurrency.slot_released`)
  - `artifact_versions`: 2 output artifacts (`art-7076536602`, `art-1dea361b06`)
- **Execution Telemetry State:**
  - `workflow_id = wf-sdlc-c30fb46663`, `stage_id = implementation`, `agent_id = developer_agent`, `status = budget_exhausted`
  - `requested_provider = groq`, `actual_provider = gemini`
  - `iterations_used = 30`, `tool_calls_used = 30`
  - `failover_history`: 95 persisted provider attempt entries (including `att-ba80607e66`)
  - Historical `tokens` and `budgets` were unrecorded (`None` / `available: false`) and are explicitly reported as unavailable without fabrication.

---

## 3. Files Modified & Added

- [`src/torq_studio/persistence/factory_store.py`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/persistence/factory_store.py)
  - Extracted `_row_to_agent_execution(row)` helper.
  - Added `get_agent_execution(execution_id)` and `resolve_agent_execution_by_identifier(identifier, workflow_id=None)` resolving both direct `execution_id` (`resolved_from="agent_execution"`) and provider `attempt_id` in `agent_executions.attempt_id` or `failover_history_json` (`resolved_from="provider_attempt"` + `matched_attempt`).
- [`src/torq_studio/ui/service_adapter.py`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/ui/service_adapter.py)
  - Updated `StudioWorkbenchService.get_execution_detail(execution_id, *, workflow_id=None, workspace_root=None, scope="active")` to return `requested_identifier`, `resolved_from`, `matched_attempt`, `workflow_status`, `project_name`, parsed `changesets` (`changed_files`), `schema_repairs_count` (`None` when unrecorded), sorted `timeline` preserving `event_id` and `correlation_id` (plus unlinked `command_executions` timestamps without fabricating events), and `traceability`.
  - Enforced `404` (not found), `409` (`execution workflow conflict`), and `403` (unauthorized workspace outside `scope="historical"`).
- [`src/torq_studio/ui/router.py`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/ui/router.py)
  - Updated `GET /api/studio/workflows/{workflow_id}/executions/{execution_id}` and `GET /api/studio/executions/{execution_id}` to forward `scope: str = Query("active")` alongside `workspace_root`.
- [`src/torq_studio/ui/static/workbench_app.js`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/ui/static/workbench_app.js)
  - Updated `openExecutionDetail`, `closeExecutionDetail`, and `_bindExecutionDrawerHandlers` with in-flight GET request deduplication, `scope` + `workspace_root` forwarding, `errorStatus` tracking, GET-only retry (`{ force: true }`), `nextRequestToken('executionInspector')` cancellation on close, and Escape/backdrop/focus restoration.
- [`src/torq_studio/ui/static/views_factory.js`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/ui/static/views_factory.js)
  - Updated `renderExecutionDetailDrawer` with explicit `404` / `403` / `409` diagnostic banners, provider-attempt provenance notice (`resolved_from === 'provider_attempt'`), `Workflow / Project` metadata, `Validation & Repairs` (`schema_repairs_count` or `Unavailable`), `Changesets` table, and `event_id` / `correlation_id` display in timeline entries.
- [`tests/unit/test_execution_detail_inspector.py`](file:///E:/Aivar/TORQ%20STUDIO/tests/unit/test_execution_detail_inspector.py)
  - Regression coverage for valid execution retrieval, provider `attempt_id` parent resolution, `404`/`409`/`403` semantics, `scope=historical` access, unavailable historical telemetry, real `studio.db` read-only copy verification for `exec-25dffefe738a` and `att-ba80607e66`, and static UI drawer/retry/close checks.

---

## 4. Verification Results

All checks below ran after the final edit:

- **Focused Inspector & Telemetry Unit Suites (`pytest tests/unit/test_execution_detail_inspector.py tests/unit/test_phase4_5_telemetry_reconciliation.py tests/unit/test_factory_store.py tests/unit/test_retry_management_and_workbench_ui.py -q`):**
  - `28 passed in 16.52s`
- **Full Unit Test Suite (`pytest tests/unit -q`):**
  - `676 passed, 1 warning in 158.44s`
- **Integration Test Suite (`pytest tests/integration -q`):**
  - `59 passed, 5 failed in 59.41s`
  - Failures observed in live full-SDLC / Docker Stage 1 E2E tests (`test_full_sdlc_e2e_lifecycle.py` × 2, `test_parallel_sdlc_e2e_docker.py` × 3) where `requirements_analysis` did not reach `waiting_for_approval` (`No pending approval found ... stage 'requirements_analysis'`).
- **Static & Syntax Verification:**
  - `python -m compileall -q src tests`: exit code `0`
  - `node --check` on `workbench_app.js`, `views_factory.js`, `api.js`: exit code `0`
  - `mypy --no-incremental --follow-imports=silent --python-version 3.11` on `factory_store.py`, `service_adapter.py`, `router.py`: `Success: no issues found in 3 source files`
  - `ruff check --ignore E501,S608,SIM118,S112,TC004,I001,F841` on `factory_store.py`, `service_adapter.py`, `router.py`, `test_execution_detail_inspector.py`: `All checks passed!`
- **Isolation & State Preservation:**
  - `git -C "E:\Aivar\TORQ CODE" status -s`: clean (no modifications to `TORQ CODE`).
  - Existing workflow `wf-sdlc-c30fb46663` and `exec-25dffefe738a` records in `C:\Users\admin\.torq\studio.db` were preserved unmodified; all DB verification ran against a temporary copy.
