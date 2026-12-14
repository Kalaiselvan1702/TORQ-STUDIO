# Phase 4.5 Execution Telemetry Reconciliation Report

**Target System:** `E:\Aivar\TORQ STUDIO` (`E:\Aivar\TORQ CODE` untouched)  
**Reconciled Workflow:** `wf-sdlc-c30fb46663` (*Campus Study Planner — Clean Run*, `proj-430cee1905`, `E:\Aiver\TORQ-E2E-STUDY-PLANNER`)  
**Metric Contract Version:** `2.0.0`

---

## 1. Exact Discrepancies Observed & Root Causes

| Symptom in Monitor Screenshot | Actual Reconciled Value (`wf-sdlc-c30fb46663`) | Root Cause(s) Identified |
|---|---|---|
| `Agent executions: 15`, `Provider requests: 15` | `15` logical executions / **`360` unique HTTP requests** (`116` ok / `244` failed) | Live server (`PID 11504`, started `2026-12-13 22:17:25`) served an older `/api/studio/execution/monitor` payload without `lifecycle_metrics`; `views_factory.js` silently fell back to counting 1 provider request per `agent_executions` row (`wfExecs.filter(...)`). |
| `Provider retries: 0`, `Provider fallbacks: 0`, `Stage retries: 0`, `Manual recoveries: 0` | `32` retries, `212` fallbacks, `3` auto-retries, `2` manual recoveries | When `mon.lifecycle_metrics` was missing, `views_factory.js` fabricated `0` (`rb.* || 0`) instead of displaying `'Unavailable'`. Additionally, `BaseAgent.execute()` `except Exception` still stored `max(0, len(merged_err) - 1)` in `retry_count`. |
| `Command runs: 0` (legacy `10` in Phase 4.4) | **`11` dispatches** (`4` passed, `6` failed, `1` aborted/rejected) | (a) `views_factory.js` fabricated `0` when `lm` was absent; (b) no `command_executions` table existed in `FactoryStore`; (c) Phase 4.4 keyed legacy `developer.command_completed` events by `(execution_id, command_id)`, dropping `pytest` pass on `(exec-cf8af7f904f0, cmd-001)` after earlier `mypy` failure on `cmd-001`. |
| `Command retries` vs `Correction cycles` conflated | `0` command retries, `4` correction cycles | `ExecutionMonitorService` previously assigned `developer.correction_started` (`4`) to `command_retries` rather than tracking `command_retries` separately from task-level `correction_cycles`. |
| `Tool retries: 0` on historical runs | **`Unavailable` (`null`)** | All `15` historical rows in `agent_executions` persisted `timing_breakdown.budgets = null`, `RuntimeEventEmitter` did not persist tool calls to `workflow_events`, and `monitor_service.py` had a dot/underscore typo (`agent.tool_call.completed` vs `agent.tool_call_completed`). Now `tool_retries` returns `None` (`Unavailable`) when historical budgets/events are absent, and `Scheduler`/`DeveloperExecutionManager` persist `budget_summary` into `timing_breakdown_json`. |
| `Scheduler: PARALLEL`, `Dev Cap: 2` | **`SEQUENTIAL` (`effective_max_developers: 1` / policy cap `2`)** | Stale backend omitted `scheduler_summary`, causing `views_factory.js` to default to `'PARALLEL'`. `wf-sdlc-c30fb46663` ran all `12` batches sequentially (`peak_concurrency = 1`, `non_git_workspace`). |
| `Artifacts: none` | **`34` unique artifacts (`37` versions · `3` approved, `31` pending)** | Stale backend omitted `artifact_summary`, causing `views_factory.js` to display `'none'`. Phase 4.5 separates `unique_artifacts` (`34`) from immutable `total_versions` (`37`). |
| `Work Item Queue: No work items in current scope.` | **`17` work items** (`9` succeeded, `1` failed, `1` blocked, `6` `blocked_by_stage`) | Stale backend omitted `work_item_inventory` (and `server --workspace` mismatch returned empty when unscoped). Phase 4.5 adds explicit Scope & Time-Window selectors + `scope_summary` labels. |

---

## 2. Database Migration & Historical Limitations

- **Migration v5 (`SCHEMA_VERSION = 5`)**: Added [`command_executions`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/persistence/factory_store.py) table + `save_command_execution` / `list_command_executions` in `FactoryStore` (preserving `v4` placeholder since historical `C:\Users\admin\.torq\studio.db` already recorded `v4` for lifecycle audit on `2026-12-09`). `list_command_executions` safely falls back to `[]` if queried against an unmigrated DB.
- **Historical Data Preservation**: Existing `studio.db` records and `wf-sdlc-c30fb46663` rows (`retry_count=3`, `manual_retry_count=2`, `15` executions) were **never mutated**. Pre-Phase-4.5 executions remain read-only; missing per-tool duplicate/failure telemetry is surfaced honestly as `Unavailable` (`null`) rather than `0`, and `failure_records` (`0` for `wf-sdlc-c30fb46663`) are augmented cleanly in `failures_breakdown` from persisted execution, work-item, and stage failure records.

---

## 3. Files Modified

- [`factory_store.py`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/persistence/factory_store.py): Schema v5 `command_executions` table, `save_command_execution`, `list_command_executions`.
- [`execution_manager.py`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/development/execution_manager.py): Persists structured `command_executions` rows (`passed|failed|rejected|aborted`, `attempt`, `is_retry`, `sandbox_id`, `exit_code`, `duration_ms`, `safe_output`), merges `budget_summary` into `timing_breakdown`.
- [`base_agent.py`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/runtime/base_agent.py): Fixed `ProviderError` catch block to use `count_provider_retry_metrics(merged_err)["failed_provider_attempts"]`.
- [`scheduler.py`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/orchestration/scheduler.py): Persists `budget_summary` into `timing_breakdown` on agent completion.
- [`monitor_service.py`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/observability/monitor_service.py) & [`observability/__init__.py`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/observability/__init__.py): Added `METRIC_CONTRACT_VERSION = "2.0.0"`, full `METRIC_DEFINITIONS`, `time_window` (`all|1h|24h|7d|30d`), `scope_summary`, `_reconcile_command_records` (event_id legacy keying), `field_availability`/`missing_reasons` (`tool_retries`/`tool_failures` `None` when historical budgets absent), `scheduler_mode`/`effective_max_developers`, `unique_artifacts` vs `total_versions`, and expanded `get_metric_drilldown`.
- [`service_adapter.py`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/ui/service_adapter.py) & [`router.py`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/ui/router.py): Wired `time_window` parameter through monitor & drill-down API endpoints.
- [`state.js`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/ui/static/state.js), [`workbench_app.js`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/ui/static/workbench_app.js), [`views_factory.js`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/ui/static/views_factory.js): Removed all client-side metric fallbacks & hardcoded `'PARALLEL'`, added explicit Scope & Time-Window selectors, `Unavailable` distinction, rich tooltips, and backend-contract mismatch banner.
- Tests: [`test_phase4_5_telemetry_reconciliation.py`](file:///E:/Aivar/TORQ%20STUDIO/tests/unit/test_phase4_5_telemetry_reconciliation.py) plus dynamic `SCHEMA_VERSION` updates in [`test_phase4_4_execution_accounting.py`](file:///E:/Aivar/TORQ%20STUDIO/tests/unit/test_phase4_4_execution_accounting.py), [`test_lease_heartbeat_and_pool.py`](file:///E:/Aivar/TORQ%20STUDIO/tests/unit/test_lease_heartbeat_and_pool.py), [`test_provider_and_execution_reliability.py`](file:///E:/Aivar/TORQ%20STUDIO/tests/unit/test_provider_and_execution_reliability.py), and [`test_phase10_hardening_and_migrations.py`](file:///E:/Aivar/TORQ%20STUDIO/tests/unit/test_phase10_hardening_and_migrations.py).

---

## 4. Verification Results & Operational Note

- **Full Unit Suite (`pytest tests/unit -q`):** **670 passed, 0 failed** (`126.48s`).
- **Integration Suite (`pytest tests/integration -q`):** **59 passed, 5 pre-existing failures** (`51.04s`) — pre-existing Stage 1 failures (`No pending approval found for workflow ... stage 'requirements_analysis'`) in `test_full_sdlc_e2e_lifecycle.py` (2) and `test_parallel_sdlc_e2e_docker.py` (3).
- **Static & Syntax Checks:** `python -m compileall -q src tests` (exit 0), `node --check` on `state.js`, `api.js`, `views_factory.js`, `workbench_app.js` (exit 0), `ruff check --ignore E501,S608` (exit 0), `mypy --no-incremental --follow-imports=silent --python-version 3.11` across observability/runtime/scheduler/router files (**Success: no issues found in 5 source files**, exit 0).
- **Read-Only Live Reconciliation on `C:\Users\admin\.torq\studio.db` (Temp Copy):** Verified exact `wf-sdlc-c30fb46663` output without modifying `studio.db`.
- **Known Operational Requirement:** Live background UI process `PID 11504` (started `2026-12-13 22:17:25` on port `8000`) is running older code in memory; restart `torq-studio ui` so live HTTP responses return contract `v2.0.0`.
