# TORQ STUDIO — Safe Developer Execution Recovery Procedure

This procedure governs recovery of a failed Stage 4 (`implementation`) workflow such as `wf-sdlc-4d9af29135` without resetting audit history, deleting historical executions, or bypassing approval/policy gates.

## 1. Pre-Recovery Safety Invariants (Verified Before Triggering Recovery)

1. **Orphaned Execution Reconciliation:** Verify zero `agent_executions` remain in `status='running'` for `wf-sdlc-4d9af29135` (`ConcurrencyRecoveryService.reconcile_orphaned_executions` runs automatically inside `retry_failed_stage`).
2. **Unvalidated Snapshot Cleanup:** Confirm unvalidated partial files from failed/cancelled tasks are rolled back via `TaskSnapshotRecord` (`snap_TASK-002_1c559782` already cleanly rolled back in `rbk-66d758169b`), preventing false `CREATE rejected: file already exists on disk` errors during retry.
3. **Budget & Consent Separation:**
   - Automatic workflow retries remain bounded (`retry_count=3/3`).
   - Manual recovery uses its separate operator budget (`manual_retry_count=1/5`, `max_manual_stage_retries=5`) and requires explicit operator confirmation (`confirmed=True`).
4. **Approved Upstream Preservation:** Stages 1–3 (`requirements_specification`, `architecture_specification`, `engineering_plan`) and succeeded work items (`wi-task-001-a5e2b2`) remain untouched.

## 2. How Workspace Syntax Defects From Prior Succeeded Tasks Are Handled Safely

- During `wf-sdlc-4d9af29135`, `E:\Aiver\TORQ-E2E-STUDY-PLANNER\pyproject.toml` retains malformed literal `\\n` sequences left by legacy `TASK-001` before `validate_file_content_integrity` existed.
- Under the hardened `DeveloperExecutionManager`:
  1. `_build_bounded_context_items` reads `pyproject.toml` and `expected_outputs` / `expected_inputs` with exact SHA-256 hashes and emits a `workspace_health_alert` context item listing any TOML/JSON/Python syntax defect alongside the exact on-disk SHA-256.
  2. When `TASK-002` runs, the Developer Agent receives that alert + hash, can repair `pyproject.toml` in its `DeveloperChangeProposal` (using `operation='UPDATE'` + `expected_original_sha256`), and cannot accidentally finish with `no_changes_needed=true` over a broken TOML file.
  3. Alternatively, if the operator fixes `E:\Aiver\TORQ-E2E-STUDY-PLANNER\pyproject.toml` manually beforehand, `DeveloperExecutionManager` picks up the refreshed disk SHA-256 automatically on context construction.

## 3. Executing Safe Manual Recovery

Via the TORQ STUDIO Workbench UI:
1. Open `wf-sdlc-4d9af29135` (`Campus Study Planner`).
2. Review **Retry Preflight** (`GET /api/workflows/wf-sdlc-4d9af29135/stages/implementation/retry-preflight`) — verify `manual_recovery_available=true` (`1/5` used) and verify provider availability (Groq / Gemini / Ollama).
3. Select **Manual Recovery** and confirm the modal (`confirmed=True`).
4. `WorkflowEngine.retry_failed_stage(..., manual_recovery=True, confirmed=True)` transitions ONLY failed/cancelled work items (`wi-task-002-97381a`) to `ready`, preserves `wi-task-001-a5e2b2` (`succeeded`), unblocks downstream stages (`code_review` .. `final_delivery`) to `pending`, and starts `TASK-002` under the updated `1200s` worker timeout budget.
