# Phase 4.4 Execution Accounting Audit

**Scope:** Workflow `wf-sdlc-c30fb46663` (*Campus Study Planner — Clean Run*, workspace `E:\Aiver\TORQ-E2E-STUDY-PLANNER`, workflow definition `full_sdlc_v1`) and TORQ STUDIO execution accounting (`src/torq_studio/`).

---

## 1. Root Cause of `Retries: 288` & `Provider Requests: 14`

### 1.1 Legacy Bug in Multi-Turn Agent Accounting
Prior to Phase 4.4, `AgentExecutor` (`src/torq_studio/runtime/executor.py`) and `BaseAgent._accumulate_outcome` (`src/torq_studio/runtime/base_agent.py`) accumulated all `failover_history` entries across every multi-turn loop iteration and computed:

```text
retry_count = max(0, len(attempts) - 1)
```

Because each reasoning/tool-calling turn adds normal `succeeded` provider calls—and pre-Phase-4.3 schema-repair retries occasionally appended duplicate entries—multi-turn `developer_agent` runs accumulated `retry_count` values of `75`, `95`, and `98`. Summing `retry_count` across the 14 persisted `agent_executions` rows for `wf-sdlc-c30fb46663` yielded:

`0 + 2 + 2 + 2 + 2 + 2 + 2 + 1 + 1 + 1 + 5 + 75 + 95 + 98 = 288`

Meanwhile, `views_factory.js` aggregated:
- **Provider Requests = `14`** by counting `agent_executions` rows with a non-empty `requested_provider` or `actual_provider` (1 row = 1 request, ignoring multi-turn HTTP calls).
- **Validations = `14`** by counting rows including `'not_run'`.
- **Failures = `1`** by matching `ex.status === 'failed'` only, omitting `budget_exhausted`, `model_failed`, `validation_failed`, and `authorization_failed`.

### 1.2 Forensic Reconciliation on `wf-sdlc-c30fb46663`
Recomputing from persisted, deduplicated `failover_history` attempts (deduplicating repeated pre-Phase-4.3 `attempt_id` records: `302` raw entries -> `265` unique `attempt_id` records), `workflow_events`, `workflow_stages`, `work_items`, and `artifact_versions` produces:

| Metric | Legacy Displayed | Reconciled Phase 4.4 Count |
|---|---:|---:|
| Agent Executions | 14 | 14 |
| Provider Requests (unique HTTP attempts) | 14 | 265 (86 succeeded, 179 failed) |
| Provider Retry Attempts (same provider/model) | bundled in 288 | 26 (`error_category='retry'`) |
| Provider Fallbacks (provider/model switch) | bundled in 288 | 153 (`error_category='failover'` / route change) |
| Tool Invocations | 144 | 144 |
| Tool Retries | bundled / untracked | 0 |
| Command Executions | bundled / untracked | 10 (3 passed, 6 failed) |
| Command Retries | bundled / untracked | 4 |
| Structured Output Corrections | bundled / untracked | 3 |
| Changeset Validation Attempts | bundled / untracked | 9 |
| Work-Item Attempts | untracked | 14 |
| Worker Dispatch Attempts | untracked | 14 |
| Workflow Stage Retries | untracked | 3 |
| Manual Recovery Attempts | untracked | 1 |
| Cancellations | 0 | 0 |
| Validations (`validation_status != 'not_run'`) | 14 | 11 |
| Failures (all terminal failure classifications) | 1 | 5 (1 failed work item + 4 failed validations) |

On `wf-sdlc-c30fb46663`, Stage 4 (`implementation`) has `retry_count = 3`, `manual_retry_count = 1`, `active_leases = 0`, `running_execs = 0`, and `14` preserved `agent_executions` rows.

---

## 2. Implemented Code Corrections

1. **`src/torq_studio/runtime/executor.py` & `src/torq_studio/runtime/base_agent.py`:**
   - Added `count_provider_retry_metrics(attempts)` returning separated `total_requests`, `succeeded_requests`, `failed_provider_attempts`, `provider_retry_attempts`, and `provider_fallbacks` by deduplicating `attempt_id`s and counting only non-succeeded retries/failovers (`outcome != "succeeded"` and `error_category in {"retry", "failover"}` / switched attempts).
   - Updated `AgentExecutor` to merge `resp.provider_attempts` on every turn (including `TOOL_CALLS` turns) and persist `failed_provider_attempts` in `retry_count`.
   - Updated `BaseAgent._accumulate_outcome` to store `count_provider_retry_metrics(combined_attempts)["failed_provider_attempts"]`.
2. **`src/torq_studio/observability/monitor_service.py`:**
   - Implemented `ExecutionMonitorService` as the single authoritative metrics aggregation and drill-down layer for `/api/execution/monitor` and `/api/execution/monitor/drilldown`.
3. **`src/torq_studio/ui/service_adapter.py`, `src/torq_studio/ui/router.py`, `src/torq_studio/ui/static/{state.js,api.js,workbench_app.js,views_factory.js}`:**
   - Replaced erroneous JS aggregation with backend-computed metrics, separated provider/execution/retry strips, workspace + project + workflow scoping, and interactive metric drill-down inspection.

---

## 3. Verification Summary

All automated checks were executed after final code/test edits in `E:\Aivar\TORQ STUDIO` (`E:\Aivar\TORQ CODE` untouched):
- **Focused Phase 4.4 & concurrency/lease tests** (`tests/unit/test_phase4_4_execution_accounting.py`, `tests/unit/test_lease_heartbeat_and_pool.py`, `tests/unit/test_concurrency_policy_and_resources.py`): **38 passed, 0 failed** (`7.26s`).
- **Full unit suite** (`pytest tests/unit -q`): **662 passed, 0 failed** (`116.35s`).
- **Targeted integration suites** (5 suites): **44 passed, 0 failed** (`21.18s`).
- **Full integration suite** (`pytest tests/integration -q`): **59 passed, 5 failed** (`47.38s`) — the 5 failures are pre-existing Stage 1 setup mismatches (`No pending approval found for workflow ... stage 'requirements_analysis'`) in `test_full_sdlc_e2e_lifecycle.py` (2) and `test_parallel_sdlc_e2e_docker.py` (3).
- **Syntax, lint & type checks:** `python -m compileall -q src tests` (exit 0), `node --check` across `state.js`, `api.js`, `views_factory.js`, `workbench_app.js` (exit 0), `ruff check --ignore E501,S608` across all modified/new observability & runtime modules + test file (exit 0), and `mypy --no-incremental --follow-imports=silent --python-version 3.11` across `observability/__init__.py`, `monitor_service.py`, `executor.py`, `base_agent.py`, `lease_manager.py`, `events.py`, `router.py` (**Success: no issues found in 7 source files**, exit 0).
