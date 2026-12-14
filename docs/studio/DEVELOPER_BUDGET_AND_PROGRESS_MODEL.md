# TORQ STUDIO — Developer Budget, Progress & Artifact Lifecycle Model

## 1. Separated Execution Budgets (`src/torq_studio/runtime/budget.py`)

Previously, tight read-only tool loops could burn all 30 outer agent iterations without tripping a progress guard or separating model requests, failed tool calls, duplicate reads, and sandbox commands cleanly.

`ExecutionBudget` and `BudgetTracker` now track independent bounds:

| Dimension | `ExecutionBudget` Field (Default) | Tracker Counter | Behavior on Exhaustion |
| :--- | :--- | :--- | :--- |
| **Agent Reasoning Iterations** | `max_iterations` (`30`) | `iterations_used` | Terminates run with `BudgetExhaustedError` (`safe_detail="iteration budget exhausted"`). When `max_iterations >= 4` and `iterations_used >= max_iterations - 2`, tools are disabled on the next turn so the agent synthesizes final JSON instead of looping. |
| **Model Gateway Requests** | `max_model_requests` (`60`) | `model_requests_used` | Charged in `AgentExecutor._invoke_gateway`. Keeps outer reasoning iterations separate from schema-repair calls and inner `ModelGateway` failover attempts (`attempt_id`-deduplicated via `merge_attempt_history`). |
| **Tool Calls** | `max_tool_calls` (`40`) | `tool_calls_used`, `tool_calls_failed` | Charged once per tool invocation inside `AgentExecutor.run`; does **not** increment on inner provider failovers. |
| **Duplicate Tool Reads** | `max_duplicate_tool_calls` (`3`) | `duplicate_tool_calls` | Identical tool+argument signatures (`seen_tool_calls`) return `DUPLICATE_TOOL_CALL` guidance without re-executing `ToolRegistry`. At `duplicate_tool_calls >= 2`, `force_disable_tools=True` forces JSON synthesis on the next turn; reaching `3` raises `BudgetExhaustedError(safe_detail="no_progress_loop")`. |
| **No-Progress Turns** | `max_consecutive_no_progress_turns` (`6`) | `no_progress_turns`, `progress_events` | Duplicate reads or failed tool invocations increment `no_progress_turns`; non-duplicate successful reads/progress reset `no_progress_turns = 0`. Reaching the cap raises `BudgetExhaustedError(safe_detail="no_progress_loop")`. |
| **Sandbox Command Executions** | `max_command_executions` (`20`) | `command_executions_used` | Tracked separately from agent tool calls; `DeveloperExecutionManager` additionally caches identical commands across unchanged workspace hashes (`state_sig`) via `executed_commands_cache`. |
| **Schema Repair Attempts** | `max_schema_repair_attempts` (`2`) | `repairs_used` | Bounded repair cycles in `BaseAgent.execute`, exposed alongside all counters in `AgentExecutionResult.budget_summary` via `BudgetTracker.to_summary()`. |

`ExecutionBudget.clamp_to_global(settings)` continues enforcing Studio global safety caps across all dimensions.

---

## 2. Deterministic Completion & Context Guards (`execution_manager.py`)

1. **False-Success `no_changes_needed=True` Rejection:** Before running or skipping verification when a `DeveloperChangeProposal` has `no_changes_needed=True`, `proposed_changes=[]`, and `requires_human_attention=False`, `DeveloperExecutionManager` verifies concrete `expected_outputs` against the authorized workspace root (`relative_to` + `is_file()`). If files are missing and the proposal cites missing workspace files (`does not exist`, `not found`, `missing`, etc.) or gives an empty `no_changes_reason`, `no_changes_needed=True` is rejected with actionable correction feedback (or transitions the task to `FAILED` if correction attempts are exhausted).
2. **Duplicate Command Suppression:** Validation commands matching `(executable, arguments, working_directory, state_sig)` inside `executed_commands_cache` reuse the previously observed `CommandExecutionResult` instead of launching duplicate Docker containers when cumulative workspace hashes did not change.
3. **Frontend Context Preloading:** `_build_bounded_context_items` detects frontend/static task hints (`static/`, `frontend`, `javascript`, `html`, `app.js`, `client`) and preloads existing `.html`/`.py`/`.js` context files (e.g., `static/index.html`, `app/main.py`) with SHA-256 hashes upfront, complemented by raised `compact_tool_history` bounds (`char_threshold=28_000`, `keep_recent_messages=12`, `max_stale_tool_chars=800`).

---

## 3. Truthful Artifact Lifecycle State Machine (`artifact_store.py` & `execution_manager.py`)

Developer outputs are no longer left in `approval_status='pending'` indefinitely:

- `ArtifactStore.update_lifecycle_status(...)` atomically updates `approval_status`, `validation_status`, and `metadata_json["lifecycle_state"]` while leaving `content` and `content_hash` strictly immutable.
- On `ExecutionOutcomeStatus.SUCCEEDED`:
  - `developer_changeset` -> `approval_status="applied"`, `validation_status="valid"`, `lifecycle_state="applied"`
  - `developer_validation_report` -> `approval_status="validated"`, `validation_status="valid"`, `lifecycle_state="validated"`
  - `developer_execution_report` -> `approval_status="recorded"`, `validation_status="valid"`, `lifecycle_state="succeeded"`
  - Any earlier pending/failed developer artifacts for the same `work_item_id` -> `approval_status="superseded"`, `lifecycle_state="superseded"`
- On failed or cancelled executions:
  - `developer_changeset` -> `approval_status="rolled_back" | "rejected" | "cancelled"` (preserving existing `validation_status="rejected"` where patch validation already rejected an invalid changeset)
  - `developer_validation_report` & `developer_execution_report` -> `approval_status="failed" | "cancelled"`, `lifecycle_state="failed" | "cancelled"`
- During crash/orphan recovery (`ConcurrencyRecoveryService.reconcile_orphaned_executions`), any lingering `"pending"` developer artifacts matching a reconciled orphaned `execution_id` transition to `failed` or `cancelled`.
