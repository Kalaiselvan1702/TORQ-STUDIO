# Scheduler Mode Consistency Report

**Applies to:** `full_sdlc_v1`, `wf-sdlc-c30fb46663` (*Campus Study Planner — Clean Run*), `ConcurrencyController`, `evaluate_parallel_eligibility`, `ExecutionMonitorService.enrich_batches`, and Workbench Execution Monitor UI.

---

## 1. Discrepancy Investigated

In Workflow View, Stage 4 is named **`Scheduled Sequential Development`** (`stage_id = "implementation"`), while the Execution Monitor previously displayed **`Scheduler: PARALLEL`** and **`Dev Cap: 2` / `Available Slots: 2`**.

---

## 2. Root Cause Analysis

1. **Stale Server + Frontend Fallback to `'PARALLEL'`:**
   - The live UI process (`PID 11504`, started `2026-12-13 22:17:25`) served an older `/api/studio/execution/monitor` schema without `scheduler_summary`.
   - `views_factory.js` line 653 computed:
     ```js
     (sched.scheduler_mode || (util.sequential_fallback_active ? 'sequential' : 'parallel')).toUpperCase()
     ```
     which silently defaulted to **`PARALLEL`** whenever `sched.scheduler_mode` was absent and `sequential_fallback_active` was falsy.
2. **Global Policy Cap (`2`) vs Effective Execution Mode (`1`):**
   - `StudioSettings` defaults to `concurrency_enabled = True`, `max_concurrent_developers = 2`.
   - When executing Stage 4 on `E:\Aiver\TORQ-E2E-STUDY-PLANNER`, `evaluate_parallel_eligibility` in [`policy.py`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/concurrency/policy.py) blocked parallel worktree dispatch (`non_git_workspace`), forcing single-worker sequential dispatch across all **12** batches (`peak_concurrency = 1`, `len(work_item_ids) = 1`, `sequential_fallback_tasks_count = 1`).
   - However, the Execution Monitor only rendered `policy.configured_max_developers` (`2`) without exposing `effective_max_developers` (`1`) or inspecting workflow/workspace eligibility when batches were empty.

---

## 3. Resolution Implemented

1. **Deterministic Scheduler Mode Resolution (`ExecutionMonitorService.enrich_batches`):**
   - `parallel` is reported ONLY when true parallel waves executed (`parallel_mode = True` and `peak_concurrency > 1` or `len(work_item_ids) > 1`) or parallel policy + clean git worktree eligibility actively apply with no sequential stage restriction.
   - `hybrid` is reported if both parallel waves and sequential steps exist in scope.
   - `sequential` is reported cleanly whenever batches ran sequentially (`12/12` sequential steps on `wf-sdlc-c30fb46663`), concurrency is disabled, `max_concurrent_developers <= 1`, Stage 4 specifies sequential mode without parallel eligibility, or `non_git_workspace` blocks worktree isolation.
   - Exposes `configured_mode`, `scheduler_mode`, `effective_max_developers` (`1` vs `2`), `configured_max_developers`, and `mode_reason`.
2. **Zero Client-Side Default to `'PARALLEL'`:**
   - Removed the `'parallel'` JS fallback in [`views_factory.js`](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/ui/static/views_factory.js); if backend `scheduler_summary.scheduler_mode` is missing, the UI explicitly renders **`Scheduler: UNAVAILABLE`**.
3. **Chronological Sequential Step Presentation:**
   - Batches in sequential mode render as `Sequential Step <wave_index> (Attempt #<stage_attempt>)` sorted chronologically instead of grouping retry waves into `Parallel Waves 0/1/2`.
