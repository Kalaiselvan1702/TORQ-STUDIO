# TORQ STUDIO — Phase 4 Developer Execution Root Cause Report

## 1. Incident Summary

- **Project:** Campus Study Planner (`proj-d250662b2a`)
- **Workspace:** `E:\Aiver\TORQ-E2E-STUDY-PLANNER`
- **Workflow ID:** `wf-sdlc-4d9af29135`
- **Stage:** `implementation` (`Scheduled Sequential Development`)
- **Failed Work Item:** `wi-task-002-97381a` (`TASK-002: Implement SQLite Database Engine and Migration DDL`)
- **Preceding Completed Work Item:** `wi-task-001-a5e2b2` (`TASK-001: Initialize Project Workspace and Configuration`, `exec-70ebfb52c603`, `succeeded`)

## 2. Exact Root Causes Established From Persisted Forensics

Inspection of SQLite telemetry (`C:\Users\admin\.torq\studio.db`), immutable Stage 4 artifacts, workflow events, and snapshot manifests proved **five interacting defects**:

### Root Cause 1 — Pre-Existing Corrupted `pyproject.toml` From `TASK-001` Crashed `TASK-002` Validation (`exit_code=4`)
1. During `TASK-001` (`exec-d4af9414f78d`, artifact `art-e98a613171` v1), the model emitted `new_content` for `pyproject.toml` containing double-escaped literal `\\n` sequences instead of real UTF-8 newlines:
   `b'[project]\\nname = "planner"\\nversion = "0.1.0"...'`.
2. `PatchValidator` performed no syntax/format check for `.toml`, `.json`, or `.py` files prior to disk write, so the malformed `pyproject.toml` was persisted.
3. On subsequent correction/retry attempts (`art-e98a613171` v2 and `exec-70ebfb52c603` `art-82c56efd74`), `TASK-001` lacked `expected_outputs` (`app/config.py`) SHA-256 hashes in `_build_bounded_context_items` (because `task_input.target_files` was `[]`), causing a `Concurrent modification conflict` rejection.
4. In `exec-70ebfb52c603` attempt 1, `TASK-001` returned `no_changes_needed=true` with `requested_validation_commands=[]`. Because `commands_total=0` evaluated vacuously to `all_passed=true`, `TASK-001` was marked `succeeded` while `pyproject.toml` remained unparseable.
5. When `TASK-002` (`exec-d052875053b4`) subsequently generated valid `app/repositories/database.py`, `app/repositories/schema.sql`, `app/repositories/__init__.py`, and `tests/test_database.py` (`art-e4b69d808b`) and executed `pytest -v tests/test_database.py` inside Docker sandbox `sbx-38bdc6e995`, pytest aborted immediately with `exit_code=4`:
   `ERROR: /workspace/pyproject.toml: Expected newline or end of document after a statement (at line 1, column 10)`.

### Root Cause 2 — Premature 600-Second Worker Cancellation Cut Off `TASK-002` Bounded Correction
- `TASK-002` (`exec-d052875053b4`) started at `2026-12-11T09:58:12.920634Z`, generated its changeset at `10:05:34.48Z` (~441.6s under local CPU-offloaded `Qwen2.5-Coder:7B` inference), failed pytest at `10:05:36.13Z`, and started bounded correction attempt 1 (`developer.correction_started`, `retry_count=1`).
- At `10:08:12.943Z` — **600.0 seconds** after task start — `ConcurrencyPolicy.task_completion_timeout_seconds` (`600.0` default vs `900s` `max_wall_clock_seconds`) cancelled the worker mid-inference (`sequential.worker_cancelled`).

### Root Cause 3 — Missing `CancelledError` Cleanup Left Orphaned `running` Execution & Unrolled-Back Snapshot
- `DeveloperExecutionManager.execute_task` created the initial `agent_executions` row with `status='running'` and `requested_provider=None, requested_model=None`, without wrapping its correction loop in `except asyncio.CancelledError`.
- When cancelled at 600s, `execute_task` unwound before updating `agent_executions`, before rolling back snapshot `snap_TASK-002_1c559782`, and before emitting `developer_execution_report` / `developer_validation_report`.
- Both `exec-d4af9414f78d` (`2026-12-10`) and `exec-d052875053b4` (`2026-12-11`) remained orphaned as `status='running'` with blank provider telemetry and un-reverted `TASK-002` files on disk.

### Root Cause 4 — Empty `TimeoutError` String Produced Hardcoded `"parallel implementation failed"`
- When `BoundedExecutionPool.run_batch` hit `asyncio.wait_for`, it returned `TimeoutError()`. Because `str(TimeoutError()) == ""`, `ConcurrencyController._execute_wave` set `first_failure = ""`.
- `WorkflowEngine` evaluated `p_outcome.failure_reason or "parallel implementation failed"`, surfacing `"parallel implementation failed"` even though `parallel_mode=false` (`execution_mode="sequential"`, `parallel_batches_count=0`).

### Root Cause 5 — Legacy `prompt_tokens` Observation (28,392 on `exec-70ebfb52c603`)
- `exec-70ebfb52c603` accumulated token usage across a multi-turn correction sequence (`attempt 0` tool/proposal + `attempt 1` correction) after hitting Groq `413`/Gemini `429` and falling back cleanly to `ollama/Qwen2.5-Coder:7B` (`HTTP 200`, `58,374ms`).

## 3. Implemented Architectural Fixes

1. **`src/torq_studio/development/patch_validator.py`**:
   - Added `validate_file_content_integrity` to reject double-escaped literal `\\n` dumps without real newlines in structured/code files, and deterministically validate `.toml` (`tomllib.loads`), `.json` (`json.loads`), and `.py` (`ast.parse`) syntax prior to any disk write.
2. **`src/torq_studio/development/execution_manager.py`**:
   - Pre-resolves `requested_provider` and `requested_model` before inserting initial `"running"` `agent_executions` row.
   - Includes `expected_outputs` & `expected_inputs` SHA-256 hashes in `_build_bounded_context_items` + `workspace_health_alert` pre-scan for broken workspace files.
   - Blocks `no_changes_needed=true` from silently succeeding when existing `.toml`/`.json`/`.py` targets have syntax defects.
   - Wraps the bounded correction loop in `try / except asyncio.CancelledError / except Exception` to roll back `task_snapshot`, finalize `agent_executions` out of `"running"` with provider/duration telemetry, and persist diagnostic execution/validation reports before re-raising `CancelledError`.
3. **`src/torq_studio/agents/developer/prompts.py`**:
   - Instructs DeveloperAgent never to emit double-escaped literal `\\n` sequences and to verify workspace file validity before setting `no_changes_needed=true`.
4. **`src/torq_studio/concurrency/contracts.py`, `src/torq_studio/concurrency/controller.py`, `src/torq_studio/orchestration/workflow_engine.py`, `src/torq_studio/orchestration/scheduler.py`, `src/torq_studio/orchestration/state_machine.py`**:
   - Aligned `task_completion_timeout_seconds` default (`1200.0`s) to accommodate local Ollama inference + sandbox validation within stage budgets.
   - Formatted non-empty `TimeoutError` diagnostics, added `execution_mode` (`"sequential"` vs `"parallel"`) to `ParallelStageOutcome`, replaced hardcoded `"parallel implementation failed"`, wrapped `AgentScheduler` dispatches with `CancelledError`/exception execution cleanup, and permitted `WorkItemStatus.CANCELLED -> WorkItemStatus.READY` during bounded stage retries.
5. **`src/torq_studio/concurrency/recovery.py` & `src/torq_studio/ui/service_adapter.py`**:
   - Added `ConcurrencyRecoveryService.reconcile_orphaned_executions` (invoked on startup crash recovery and prior to stage retry) and enriched execution telemetry fallback display (`telemetry_unavailable`) plus `is_superseded` artifact metadata in `StudioWorkbenchService.get_workflow_detail`.
