# Scheduler and Work-Item Lifecycle Report

**Applies to:** `wf-sdlc-c30fb46663` (*Campus Study Planner — Clean Run*), `ConcurrencyController`, `FactoryStore`, `ExecutionLeaseManager`, `DeveloperExecutionManager`, and `ExecutionMonitorService`.

---

## 1. Root Cause of Repeated Work Items & Misleading Wave 0 / 1 / 2 Display

Inspection of `parallel_batches` in `C:\Users\admin\.torq\studio.db` for `wf-sdlc-c30fb46663` established:
1. All **11** persisted batch rows executed with `peak_concurrency = 1` and `len(work_item_ids_json) == 1`. Zero accidental concurrent double-dispatches occurred.
2. Each time Stage 4 (`implementation`) retried, `ConcurrencyController` started a fresh `wave_index = 0` (`Wave 0`, `Wave 1`, `Wave 2`).
3. `FactoryStore.save_parallel_batch` `ON CONFLICT(batch_id)` previously overwrote `metadata_json` with `{}` whenever a completion/failure update omitted `metadata`, stripping `parallel_mode` and `execution_mode`.
4. `list_parallel_batches` ordered rows by `wave_index ASC, started_at DESC`, merging chronologically separate Stage 4 retry attempts into what appeared to be parallel "Wave 0 / Wave 1 / Wave 2" buckets.

### Repeated Work-Item Trace (`wf-sdlc-c30fb46663`)
Every repeat corresponded to a distinct Stage 4 attempt:
- **`wi-task-006-840443`**: `exec-c2a3ca7a61b5` (`authorization_failed`, `batch-2-3423d494`) -> retried in `exec-5d351144270f` (`succeeded`, `batch-0-55b20eaf`).
- **`wi-task-002-2495a5`**: `exec-9e4f5bcf751d` (`model_failed`, `batch-1-a5204b95`) -> retried in `exec-ae6a9cc5a1f2` (`succeeded` pre-Phase-4.3 no-changes outcome, `batch-0-d5c6d63f`).
- **`wi-task-005-a05afc`**: `exec-20e36a96c2dd` (`validation_failed`, `batch-2-892bcd61`) -> retried in `exec-722ec5d3dc0d` (`succeeded`, `batch-0-52ce024a`).
- **`wi-task-007-6a7d8d`**: `exec-3c29f771bc88` (`budget_exhausted`, `batch-1-9e276c40`) -> retried in `exec-2534f867e822` (`budget_exhausted`, `batch-0-0f9e2f53`).

---

## 2. Downstream Queue Misclassification & Cancellation/Lease Reconciliation

- **`6 queued` Downstream Items:** `service_adapter.py` previously counted all `PENDING`/`READY` work items into `queued_items`, reporting 6 downstream specialist tasks (`wi-cr-d71b7f1b`, `wi-qa-b55faeca`, `wi-dbg-8c68c8dc`, `wi-rem-d4cc8ec9`, `wi-ret-50bc4afe`, `wi-doc-16393fc6`) whose parent stages are `StageStatus.BLOCKED` as `"queued"`. Phase 4.4 introduces `classify_work_items()` separating `blocked_by_stage` (6), `waiting_dependency`, and `queued_ready` (0).
- **Cancellations:** Zero `%cancel%` events exist in `workflow_events` for `wf-sdlc-c30fb46663` (`cancellations = 0`). `ExecutionMonitorService` deduplicates worker/stage/execution cancellation events so one cancellation does not inflate counters.
- **Execution Leases:** All 11 persisted leases for `wf-sdlc-c30fb46663` are `status='released'` (`0` active leases, `0` active worktrees). `ExecutionLeaseManager.release_lease` now emits `EVENT_EXECUTION_LEASE_RELEASED`.
- **Artifact Consistency:** `DeveloperExecutionManager._rollback_if_needed` now returns whether rollback succeeded and passes `rolled_back` into `_finalize_outcome`, transitioning rolled-back new files to `"rolled_back"` rather than leaving `"applied"` artifacts.

---

## 3. Scheduler & Lifecycle Fixes Implemented

- `src/torq_studio/persistence/factory_store.py`: `save_parallel_batch` `ON CONFLICT(batch_id)` preserves existing `metadata_json` when `metadata is None`.
- `src/torq_studio/concurrency/controller.py`:
  - `build_live_snapshot` reports only executable `queued_tasks` belonging to non-blocked stages.
  - Persists `stage_attempt`, `execution_mode`, and `parallel_mode` on all batch updates (`_run_one` enforces idempotency and skips re-dispatching `WorkItemStatus.SUCCEEDED` items).
  - Finalizes any stale `'running'` `agent_executions` row on worker cancellation or exception.
- `src/torq_studio/observability/monitor_service.py`: `enrich_batches()` formats sequential mode runs as `Sequential Step` and parallel runs as `Parallel Wave` ordered chronologically with explicit `stage_attempt` badges.

---

## 4. Safe Recovery Procedure for `wf-sdlc-c30fb46663`

Workflow `wf-sdlc-c30fb46663` and its database/workspace state (`E:\Aiver\TORQ-E2E-STUDY-PLANNER`) remain preserved untouched:
1. Approved artifacts for Stages 1–3 (`requirements_analysis`, `solution_architecture`, `engineering_planning`) and completed implementation work items (`TASK-001` through `TASK-006`) remain intact.
2. Because Stage 4 automatic retries (`3/3`) are exhausted and `c30fb46663` failed at `TASK-007`, recovery should **only** be initiated explicitly by the user via Workbench **Manual Recovery** (which creates a fresh `manual_recovery` stage attempt without deleting prior `agent_executions`, resetting `retry_count`, or re-running `SUCCEEDED` work items due to the Phase 4.4 idempotency guard).
3. Ensure an external or local LLM provider (Groq/Gemini quota or local Ollama timeout headroom) is healthy before triggering Manual Recovery.
