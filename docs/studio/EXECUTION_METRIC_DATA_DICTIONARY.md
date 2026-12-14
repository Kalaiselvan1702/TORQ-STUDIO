# Execution Metric Data Dictionary

**Contract Version:** `2.0.0`  
**Authoritative Source:** [`src/torq_studio/observability/monitor_service.py`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/observability/monitor_service.py) (`METRIC_DEFINITIONS`, `ExecutionMonitorService`)  
**HTTP API Endpoints:**
- `GET /api/studio/execution/monitor?workflow_id=&project_id=&scope=&workspace_root=&time_window=`
- `GET /api/studio/execution/monitor/drilldown?metric=&workflow_id=&project_id=&scope=&workspace_root=&time_window=`

The frontend (`views_factory.js`) performs **zero client-side metric aggregation** and renders `'Unavailable'` whenever `lifecycle_metrics` is absent or `field_availability[metric] == 'unavailable'`.

---

## 1. Scope & Time-Window Contract (`scope_summary`)

| Scope Mode | Resolution Rule | `scope_type` | `time_window` Options |
|---|---|---|---|
| Selected Workflow | Exact `workflow_id` match | `workflow` | `all`, `1h`, `24h`, `7d`, `30d` |
| Selected Project | All runs matching `project_id` | `project` | `all`, `1h`, `24h`, `7d`, `30d` |
| Active Workspace | Runs for projects owned by `workspace_root` | `workspace` | `all`, `1h`, `24h`, `7d`, `30d` |
| System Totals | All runs across authorized projects | `all` | `all`, `1h`, `24h`, `7d`, `30d` |

When `time_window != "all"`, timestamped records (`agent_executions.started_at`, `command_executions.started_at`, `workflow_events.timestamp`, `parallel_batches.started_at`, `execution_leases.acquired_at`, `artifact_versions.created_at`, `failure_records.occurred_at`, `recovery_attempts.started_at`) are bounded by `dt >= now(UTC) - delta`. Stage retries & manual recoveries switch from cumulative `workflow_stages` counters to in-window `stage.retry_requested` / `stage.manual_recovery_requested` events.

---

## 2. Authoritative Metric Definitions

| Key | Label | Source Table / Events | Exact Formula & Deduplication | Missing-Data Behaviour |
|---|---|---|---|---|
| `agent_executions` | Agent Executions | `agent_executions` | `COUNT(DISTINCT execution_id)` | `0` when empty |
| `agent_reasoning_iterations` | Reasoning Iterations | `agent_executions.iterations_used` | `SUM(iterations_used)` once per execution | `0` when empty |
| `provider_requests` | Provider Requests | `agent_executions.failover_history` | `COUNT(DISTINCT attempt_id)` across multi-turn history | Falls back to 1 per executed legacy row without `failover_history` |
| `provider_retry_attempts` | Provider Retries | `agent_executions.failover_history` | Failed `attempt_id`s where `provider+model` did not switch | `0` if all HTTP requests succeeded |
| `provider_fallbacks` | Provider Fallbacks | `agent_executions.failover_history` | Failed `attempt_id`s with `error_category='failover'` or `provider/model` switch | `0` if no fallbacks triggered |
| `tool_invocations` | Tool Executions | `agent_executions.tool_calls_used` | `SUM(tool_calls_used)` (model read tools only; distinct from Docker commands) | `0` when zero tool calls |
| `tool_retries` | Tool Retries | `timing_breakdown.budgets.duplicate_tool_calls`, `agent.tool_call_completed` | `MAX(SUM(duplicate_tool_calls), COUNT(duplicate=true events))` | Returns `null` (`Unavailable`) if `tool_invocations > 0` without `budgets` or tool-call events |
| `command_executions` | Command Runs | `command_executions` + `developer.command_*` events | `COUNT(DISTINCT command_exec_id)` merged with legacy events keyed by `event_id` | Separates `commands_passed`, `commands_failed`, `commands_aborted_or_rejected` |
| `command_retries` | Command Retries | `command_executions.is_retry` / legacy matched command signatures | `COUNT(is_retry=True)` or repeat count on identical `(execution_id, command_id, executable)` | Never conflated with `correction_cycles` |
| `correction_cycles` | Correction Cycles | `workflow_events (developer.correction_started)` | `COUNT(DISTINCT event_id)` | `0` when tasks pass without correction loops |
| `structured_output_corrections` | Schema Repairs | `budgets.repairs_used` / `validation_status='repaired'` / `agent.output_validation_failed` | Bounded repair passes counted once per execution | `0` when zero repairs ran |
| `changeset_validation_attempts` | Changeset Validations | `workflow_events (developer.change_validated / rejected)` | `COUNT(DISTINCT event_id)` | `0` when none |
| `work_item_attempts` | Work-Item Attempts | `agent_executions` | `COUNT(DISTINCT (work_item_id, execution_id))` | `0` when none |
| `work_item_reexecutions` | Work-Item Re-Executions | `agent_executions` grouped by `work_item_id` | `SUM(MAX(0, attempts_for_wi - 1))` | `0` if each work item ran at most once |
| `worker_dispatch_attempts` | Worker Dispatches | `workflow_events (sequential/parallel.worker_started, agent.dispatched)` | `COUNT(DISTINCT event_id)` | `0` when none |
| `workflow_stage_retries` | Stage Auto-Retries | `workflow_stages.retry_count` / `stage.retry_requested` | Sum of admitted automatic stage retries | Excludes manual recoveries and rejected preflights |
| `manual_recovery_requests` | Manual Recovery Requests | `workflow_events (stage.manual_recovery_requested)` / `workflow_stages.manual_retry_count` | Admitted requests passing preflight | Preflight failures never emitted or counted |
| `manual_recovery_attempts` | Manual Recoveries | `workflow_stages.manual_retry_count` / admitted events | Consumed manual recovery executions | Excludes preflight rejections |
| `cancellations` | Cancellations | `agent_executions`, `work_items`, `workflow_events (*cancel*)` | `COUNT(DISTINCT cancelled entity IDs across layers)` | `0` when none |
| `validations` | Validations | `agent_executions.validation_status`, `developer.validation_*` | Executed validations excluding `not_run` & `pending` | `0` when none ran |
| `failures` | Failures | `agent_executions`, `work_items`, `workflow_stages`, `failure_records` | `failed_execs + unattributed_failed_wis + unattributed_failed_stages` | Domain breakdown exposed separately in `failures_breakdown` |
| `artifacts` | Artifacts | `artifacts` + `artifact_versions` | Reconciles `unique_artifacts` and `total_versions` + status breakdowns | `0` when empty |
