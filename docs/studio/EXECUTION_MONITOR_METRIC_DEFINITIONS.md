# Execution Monitor Metric Definitions

**Authoritative Module:** [`src/torq_studio/observability/monitor_service.py`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/observability/monitor_service.py) (`METRIC_DEFINITIONS` and `ExecutionMonitorService`)  
**API Endpoints:** `GET /api/execution/monitor` and `GET /api/execution/monitor/drilldown`

Every Execution Monitor metric is derived from persisted database records using unique identifiers or deduplicated logs so multi-layer instrumentation cannot double-count a single operation.

---

| Metric Key | Label | Category | Exact Formula / Source |
|---|---|---|---|
| `agent_executions` | Agent Executions | `execution` | Count of distinct `agent_executions` rows in scope. |
| `provider_requests` | Provider Requests | `provider` | Count of deduplicated provider HTTP request entries (by `attempt_id`) across `failover_history`, plus legacy rows without `failover_history` that record a `requested_provider`/`actual_provider`. |
| `provider_requests_succeeded` | Provider Succeeded | `provider` | Subset of `provider_requests` with `outcome == "succeeded"`. |
| `provider_requests_failed` | Provider Failed | `provider` | Subset of `provider_requests` with `outcome != "succeeded"`. |
| `provider_retry_attempts` | Provider Retries | `retry` | Failed provider requests on the same provider/model (`error_category == "retry"` or same provider+model retry without switching). |
| `provider_fallbacks` | Provider Fallbacks | `retry` | Failed provider requests that fell back (`error_category == "failover"` or switched provider/model). |
| `tool_invocations` | Tool Invocations | `execution` | Sum of `tool_calls_used` across distinct `agent_executions` rows (fallback to distinct tool invocation events if unset). |
| `tool_retries` | Tool Retries | `retry` | Count of tool retry events emitted in `workflow_events`. |
| `command_executions` | Command Executions | `execution` | Count of command execution records/events (`command.executed`, `command.passed`, `command.failed`). |
| `command_retries` | Command Retries | `retry` | Count of command retry events recorded in `workflow_events`. |
| `structured_output_corrections` | Schema Repairs | `retry` | Count of structured-output schema repair events (`schema.repaired`, `output.repaired`, `structured_output.corrected`, `schema_repair.*`). |
| `changeset_validation_attempts` | Changeset Validations | `validation` | Count of `developer_execution` / changeset validation evaluation records across executions (`validation_status != "not_run"` or changeset validation events). |
| `work_item_attempts` | Work-Item Attempts | `execution` | Count of `developer_agent` execution attempts dispatched against engineering work items. |
| `worker_dispatch_attempts` | Worker Dispatches | `scheduling` | Count of work-item dispatches across `parallel_batches` (`sum(len(work_item_ids))`), falling back to `work_item_attempts`. |
| `workflow_stage_retries` | Stage Auto-Retries | `retry` | Sum of automatic `retry_count` persisted on `workflow_stages`. |
| `manual_recovery_attempts` | Manual Recoveries | `retry` | `max(sum(stage.manual_retry_count), count(manual_recovery events))` across in-scope workflows. |
| `cancellations` | Cancellations | `lifecycle` | Deduplicated count of cancelled entities (`execution_id`, `stage_name`, `workflow_id`) across `workflow_events` (`%cancel%`), `agent_executions` (`status='cancelled'`), `work_items`, `parallel_batches`, and `workflow_stages`. |
| `validations` | Validations | `validation` | Count of `agent_executions` where `validation_status` is populated and not `'not_run'` (plus standalone validation records without execution duplication). |
| `failures` | Total Failures | `lifecycle` | Deduplicated failure count combining failed `work_items`, `validation_failed` statuses (`failed_validations`), and unattributed non-cancelled execution failures (`budget_exhausted`, `model_failed`, `validation_failed`, `authorization_failed`, `failed`). |

---

## Aggregate Retry Accounting Note

Legacy `ExecutionMonitorService` does **not** collapse distinct retry layers into one ambiguous counter. Both the API (`retry_breakdown` + top-level metrics) and the Workbench Execution Monitor separate:
- **Provider Retries** (`provider_retry_attempts`)
- **Provider Fallbacks** (`provider_fallbacks`)
- **Command Retries** (`command_retries`)
- **Tool Retries** (`tool_retries`)
- **Schema Repairs** (`structured_output_corrections`)
- **Stage Auto-Retries** (`workflow_stage_retries`)
- **Manual Recoveries** (`manual_recovery_attempts`)

All metrics support drill-down inspection via `GET /api/execution/monitor/drilldown?metric=<key>` (scoped optionally by `workspace_dir`, `project_id`, and `workflow_id`), returning the exact database rows and `attempt_id` records backing the number.
