# TORQ STUDIO — Phase 2.1 Critical Remediation Report: Provider Exhaustion, Timeout Precedence & Developer Execution Reliability

**Workflow Investigated:** `wf-sdlc-4d9af29135` (`Campus Study Planner`)  
**Workspace:** `E:\Aiver\TORQ-E2E-STUDY-PLANNER` (non-Git workspace, preserved untouched)  
**Target Stage / Work Item / Agent:** `implementation` / `wi-task-001-a5e2b2` / `developer_agent` (`TASK-001`)  
**Repository:** `E:\Aivar\TORQ STUDIO` (`E:\Aivar\TORQ CODE` untouched)

---

## 1. Executive Summary

Stage 4 (`Scheduled Sequential Development`) on workflow `wf-sdlc-4d9af29135` failed repeatedly across four execution attempts (`exec-d4af9414f78d`, `exec-f441784c4fc7`, `exec-54d2e8d27016`, and `exec-86de31804dd1`) with two distinct classes of defects:

1. **Command Timeout Policy Mismatch (previously remediated and re-verified):** In `exec-f441784c4fc7`, `developer_agent` proposed a `300s` validation command timeout against `CommandPolicy` (`120s` limit), causing `Command policy violation: Command timeout 300s exceeds policy limit 120s.` This contract mismatch was resolved by binding `CommandPolicy` into `build_developer_output_schema`, `DeveloperExecutionManager`, `ValidationRunner`, and `DeveloperAgent` prompts.
2. **Provider Exhaustion, 180s Timeout Override & Context Bloat (remediated in Phase 2.1):** In `exec-54d2e8d27016` and `exec-86de31804dd1`, executions terminated with `All providers exhausted. Last error: ollama request exceeded timeout of 180s` because:
   - `AgentExecutor` pinned `InferenceRequest.timeout_seconds = 180.0` from primary provider `groq`, causing `ModelGateway` to bypass Ollama's `300s` setting (`ollama_request_timeout_seconds = 300`).
   - `ModelGateway._attempt_with_retry` overwrote prior providers' `attempts` in `telemetry_hook` (`attempts 1..12` erased by attempt `#13`) and double-extended `_provider_attempts` on non-alternate re-raises.
   - `DeveloperExecutionManager._build_bounded_context_items` sliced each upstream JSON artifact blindly at `env.content[:6000]` (`18,000` chars of mid-JSON truncation -> ~`6,330` prompt tokens on iteration 1 and `34,325` cumulative prompt tokens in `exec-f441784c4fc7`), exceeding Groq's `8,000` TPM quota and overloading CPU-offloaded local Ollama inference.
   - Local hardware limits (`NVIDIA GeForce RTX 2050`, `4096 MiB` VRAM, `~58–59%` CPU RAM offload on `Qwen2.5-Coder:7B` decoding at `~6.6 tok/s`) meant a large response (`~1,880` completion tokens in `exec-f441784c4fc7`) cannot finish inside the buggy `180s` ceiling.
   - `ConcurrencyController` and `WorkerHeartbeatRunner` emitted `parallel.worker_*` events even when `parallel_mode=False` (triggering misleading `parallel.worker_failed` telemetry during sequential fallback).

---

## 2. Forensic Audit of Persisted Executions (`wf-sdlc-4d9af29135`)

Live database state (`~/.torq/studio.db`, `wf-sdlc-4d9af29135`) remains preserved without altering approved upstream artifacts:

| Artifact ID | Type | Version | Approval Status | Raw Size (chars) |
|---|---|---|---|---|
| `art-ef50a2f197` | `user_project_brief` | `1` | `pending` | `4,487` |
| `art-c502ba91e6` | `requirements_specification` | `1` | `approved` | `14,243` |
| `art-0852458b7d` | `architecture_specification` | `1` | `approved` | `21,122` |
| `art-3c2352fd49` | `engineering_plan` | `1` | `approved` | `36,585` |

Stages `requirements_analysis`, `solution_architecture`, and `engineering_planning` are all `succeeded` (`retry_count=0`). Stage `implementation` is `failed` (`retry_count=3`), and `wi-task-001-a5e2b2` recorded four execution records:

1. **`exec-d4af9414f78d`**: Interrupted (`status='running'`, `lease_generation=1`, lease `revoked`).
2. **`exec-f441784c4fc7`**: `requested_provider='groq'`, `requested_model='qwen/qwen3.8-27b'`, `actual_provider='groq'`, `actual_model='openai/gpt-oss-20b'`, `duration_ms=217027.88`, `prompt_tokens=34325`, `completion_tokens=1880`, `total_tokens=36205`. Attempt 1 (`qwen/qwen3.8-27b`) hit HTTP `413` (`x-ratelimit-limit-tokens: 8000`, `retry-after: 13`); attempt 2 (`openai/gpt-oss-20b`) hit HTTP `429` (`remaining-tokens: 1088`, `retry-after: 51`); attempt 3 succeeded (`200`) and then failed `CommandPolicy` validation (`Command timeout 300s exceeds policy limit 120s.`).
3. **`exec-54d2e8d27016`**: `duration_ms=190049.31` (`~10.03s` across attempts 1–12; attempt 13 `ollama` timed out at `duration_ms=180015.49`), `timeout_stage='gateway_request'`, error `All providers exhausted. Last error: ollama request exceeded timeout of 180s`.
4. **`exec-86de31804dd1`**: `duration_ms=190128.80` (`~10.11s` across attempts 1–12; attempt 13 `ollama` timed out at `duration_ms=180014.32`), `timeout_stage='gateway_request'`, error `All providers exhausted. Last error: ollama request exceeded timeout of 180s`.

---

## 3. Root Cause Analysis Across Subsystems

### 3.1 Timeout Precedence Bug (180s vs 300s)

- `AgentExecutor._build_inference_request` (`src/torq_studio/runtime/executor.py`) previously computed a single scalar `per_attempt_timeout = min(budget_tracker.next_request_timeout(), float(provider_timeout))` using primary provider `groq` (`180s`) and pinned `InferenceRequest.timeout_seconds = 180.0`.
- `BudgetTracker.resolve_provider_request_timeout` (`src/torq_studio/runtime/budget.py`), which was implemented specifically to resolve provider-specific timeouts (`max(budget.request_timeout_seconds, provider_timeout)` capped by `remaining_wall_clock_seconds`), was never invoked.
- When `ModelGateway.complete` (`src/torq_code/gateway/model_gateway.py`) failed over to `ollama`, `if req_timeout is None` evaluated to `False` because `timeout_seconds` was already pinned to `180.0`, silently overriding `ollama_request_timeout_seconds = 300`.
- Similarly, `AgentExecutor._invoke_gateway` calculated `outer_timeout = min(remaining, clamped_attempt_timeout * provider_count)` with `clamped_attempt_timeout = 180.0`, and `OllamaProvider.complete` (`src/torq_code/providers/ollama_provider.py`) passed a raw scalar float instead of `httpx.Timeout(req_timeout, connect=...)` and formatted timeout errors using `self._timeout` rather than the active `req_timeout`.

**Fix Implemented:**
- Added `provider_timeouts: dict[str, float] | None = None` to `InferenceRequest` (`src/torq_code/gateway/__init__.py`).
- Updated `ModelGateway.complete` (`src/torq_code/gateway/model_gateway.py`) to look up `request.provider_timeouts[provider_name.value]` before falling back to `request.timeout_seconds` or `self._settings.get_provider_timeout(...)`.
- Updated `AgentExecutor._build_inference_request` (`src/torq_studio/runtime/executor.py`) to resolve per-provider timeouts via `budget_tracker.resolve_provider_request_timeout(...)` for every provider in `provider_order`, passing `provider_timeouts` (`{"groq": 180.0, "gemini": 180.0, "ollama": 300.0}` within Developer's `max_wall_clock_seconds=900.0`).
- Updated `AgentExecutor._invoke_gateway` to clamp `provider_timeouts` against `remaining_wall_clock_seconds`, compute `outer_timeout` from the cascade's per-provider timeout sum capped by `remaining`, and classify `timeout_stage` accurately.
- Updated `OllamaProvider.complete` to use `httpx.Timeout(req_timeout, connect=min(10.0, req_timeout))`, reject upstream `data["error"]` / empty message content as typed `ProviderTransientError` / `ProviderResponseError`, and report `{eff_timeout:g}s`.

### 3.2 Failover Attempt Telemetry & Double-Extend Fix

- `ModelGateway._attempt_with_retry` previously emitted `"attempts": list(attempts)` per provider, so `AgentExecutor._hook` overwrote `telemetry_sink["failover_history"]` on failover, erasing prior Groq/Gemini failures whenever Ollama was attempted last.
- Furthermore, when no `alt_model` was applicable inside `ModelGateway.complete`, the inner `except ProviderError as first_err:` extended `provider_attempts` and re-raised into the outer `except ProviderError as e:`, which extended `_provider_attempts` a second time.

**Fix Implemented:**
- Passed `prior_attempts=provider_attempts` into `_attempt_with_retry` so `telemetry_hook` emits `[*(prior_attempts or []), *attempts]` on both `provider_attempt_succeeded` and `provider_attempt_failed`.
- Propagated `cancel_event` onto intra-provider `alt_request` copies, attached `provider_attempts` on `ErrorAction.SURFACE` errors, and moved `first_err._provider_attempts` extension below the `not alt_model` guard so attempts are never duplicated.
- Merged `failover_history` in `AgentExecutor._hook` by `attempt_id` and sorted by `attempt_order`.

### 3.3 Provider Health & Live Ollama Hardware Diagnostics

- Live non-destructive provider probes confirmed `allow_cloud_inference=True` and `allow_paid_providers=False`:
  - `groq` (`openai/gpt-oss-120b`, `qwen/qwen3.8-27b`) and fallback `gemini-3.1-flash-lite` responded on minimal prompts; `gemini-3.8-flash` timed out after `15s` on a minimal `"Say OK"` probe (`408`).
- Hardware inspection established `NVIDIA GeForce RTX 2050` (`4096 MiB` VRAM, `3962 MiB` free) running `Qwen2.5-Coder:7B` (`Q4_K_M`, `5.12 GB` model weight, `context_length: 32768`), resulting in `~58–59%` CPU RAM offload and `~6.6 tok/s` decode speed (`~11.2–11.9s` cold load, `~682–699 tok/s` prompt eval).
- Representative bounded live smoke test after context remediation (`Qwen2.5-Coder:7B`, `timeout_cfg=300.0`, `num_ctx=16384`, `prompt_chars=7921`, `prompt_tokens=1740`, `completion_tokens=53`):
  - Completed cleanly in **`19.50s`** (`latency_ms=19498.2`), returning valid JSON with `command_timeout_seconds: 60` (`<= 120`).

### 3.4 Developer Context Size Analysis

- `E:\Aiver\TORQ-E2E-STUDY-PLANNER` contains `.venv` dependencies on disk, which `WorkspaceReader.list_files(".", max_depth=3, max_entries=100)` already filters out (`9` project entries listed).
- Context bloat originated in `DeveloperExecutionManager._build_bounded_context_items` (`src/torq_studio/development/execution_manager.py`), which sliced `env.content[:6000]` across three approved artifacts (`18,000` chars of truncated JSON -> ~`6,330` tokens on iteration 1).

**Fix Implemented:**
- Added `_extract_task_relevant_artifact_context` (`max_chars=2800`) to extract valid, task-scoped JSON for `requirements_specification` (matched `related_requirement_ids`), `architecture_specification` (matched `related_component_ids` / `related_requirement_ids`, compact tech/deploy/API summaries), and `engineering_plan` (active `task_id`, `dependency_edges`, `dependent_tasks`, `testing_strategy`).
- Verified directly against `wf-sdlc-4d9af29135`'s approved artifacts for `wi-task-001-a5e2b2` (`TASK-001`):
  - `art-0852458b7d` (`architecture_specification`): `21,122` raw / `6,000` old slice -> **`2,498`** chars (`valid_json=True`)
  - `art-3c2352fd49` (`engineering_plan`): `36,585` raw / `6,000` old slice -> **`2,545`** chars (`valid_json=True`)
  - `art-c502ba91e6` (`requirements_specification`): `14,243` raw / `6,000` old slice -> **`2,459`** chars (`valid_json=True`)
  - Total artifact payload reduced from **`18,000`** broken slice chars to **`7,502`** valid task-scoped JSON chars (**58.3% reduction**).

### 3.5 Command Policy & Sequential Worker Event Alignment

- Re-verified `CommandPolicy` (`max_timeout_seconds=120`) enforcement across `DeveloperExecutionManager`, `StructuredCommandRequest`, and `build_developer_output_schema`.
- Confirmed `wf-sdlc-4d9af29135` genuinely ran sequentially (`concurrency.batch_created` had `"parallel_mode": false`, `"peak_concurrency": 1`, `"worktree_id": null`).
- Added `EVENT_SEQUENTIAL_WORKER_{STARTED,HEARTBEAT,COMPLETED,FAILED,CANCELLED}` constants to `src/torq_studio/orchestration/events.py`, updated `WorkerHeartbeatRunner` (`src/torq_studio/concurrency/heartbeat.py`) and `ConcurrencyController._execute_wave_workers` (`src/torq_studio/concurrency/controller.py`) to emit `sequential.worker_*` events + `"execution_mode": "sequential"` when `parallel_mode=False`, and updated `_tlCategory` and empty-state text in `src/torq_studio/ui/static/views_factory.js`.

---

## 4. Files Changed

- `src/torq_code/gateway/__init__.py`
- `src/torq_code/gateway/model_gateway.py`
- `src/torq_code/providers/ollama_provider.py`
- `src/torq_studio/runtime/executor.py`
- `src/torq_studio/development/execution_manager.py`
- `src/torq_studio/orchestration/events.py`
- `src/torq_studio/concurrency/heartbeat.py`
- `src/torq_studio/concurrency/controller.py`
- `src/torq_studio/ui/static/views_factory.js`
- `tests/unit/test_phase2_1_provider_timeout_remediation.py` (20 new regression tests)
- `docs/studio/PHASE_2_1_PROVIDER_EXHAUSTION_REMEDIATION.md`

`E:\Aivar\TORQ CODE` remains completely untouched (`git -C "E:\Aivar\TORQ CODE" status -s` clean).

---

## 5. Verification & Test Results

- **Targeted Regression, Pipeline, Isolation, Concurrency & UI Events (`task-1487`, run after final edit):**
  - `pytest` across `test_phase2_1_provider_timeout_remediation.py`, `test_developer_execution_manager.py`, `test_developer_timeout_policy_remediation.py`, `test_model_gateway.py`, `test_provider_and_execution_reliability.py`, `test_concurrency_policy_and_resources.py`, `test_concurrency_scheduler_recovery_and_metrics.py`, `test_workbench_api_workspace_execution_events.py`, `test_developer_execution_pipeline.py`, `test_developer_workspace_isolation.py`, and `test_sdlc_retry_and_groq_pipeline.py`: **`55 passed`** (`0 failed`, `0 skipped`, `33.20s`).
- **Lint & Type Verification (`task-1487`, run after final edit):**
  - `ruff check` on `tests/unit/test_phase2_1_provider_timeout_remediation.py`: **`All checks passed!`** (`0` errors; note repo-wide `ruff check src` still reports pre-existing style diagnostics in untouched modules).
  - `mypy` on `runtime/executor.py`, `orchestration/events.py`, `concurrency/heartbeat.py`, `concurrency/controller.py`: **`Success: no issues found in 4 source files`** (note repo-wide `mypy src` still reports `123` pre-existing errors in `torq_code/ui/app.py` and `torq_code/cli/__init__.py`).
  - `python -m compileall -q src`: **exit 0**.
  - `node --check src/torq_studio/ui/static/views_factory.js`: **exit 0**.
- **Full Unit Suite (`task-1449`, run prior to final line-wrap/import cleanup on `test_phase2_1_provider_timeout_remediation.py` only; all source files unchanged afterward):**
  - `pytest tests/unit -q`: **`548 passed`** (`0 failed`, `0 skipped`, `113.71s`).
- **Full Integration Suite (`task-1478`, run prior to final test-file line-wrap cleanup; all source files unchanged afterward):**
  - `pytest tests/integration -q`: **`21 passed, 5 failed`** (`34.25s`). The `5` failures are pre-existing Stage 1 fixture failures in `test_full_sdlc_e2e_lifecycle.py` (2) and `test_parallel_sdlc_e2e_docker.py` (3) failing with `No pending approval found for stage 'requirements_analysis'`.

---

## 6. Safe Retry Procedure for `wf-sdlc-4d9af29135`

On an isolated temporary copy of `C:\Users\admin\.torq\studio.db`, calling `FactoryOrchestrator.retry_failed_stage("wf-sdlc-4d9af29135", "implementation")` revealed an important persisted safeguard:

- Because earlier pre-remediation runs incremented `implementation` retries to the default ceiling (`retry_count=3` / `max_workflow_retries=3`), default retry rejects with `WorkflowTransitionError: Stage 'implementation' exceeded maximum bounded retries (3/3).`
- Raising the operator retry ceiling (`StudioSettings(max_workflow_retries=5)` / `MAX_WORKFLOW_RETRIES=5` in environment) transitioned `wf-sdlc-4d9af29135` cleanly on the isolated copy:
  - `workflow_run.status -> ready`
  - `stages['implementation'].status -> ready` (`retry_count=4`)
  - Upstream approved stages (`requirements_analysis`, `solution_architecture`, `engineering_planning`) and approved artifacts remained untouched (`succeeded` / `approved`).
  - `wi-task-001-a5e2b2 -> ready`, `wi-task-002..010 -> pending`.

**To safely retry `wf-sdlc-4d9af29135` when ready (not auto-triggered):**
1. Start TORQ STUDIO with `MAX_WORKFLOW_RETRIES=5` (only to permit the post-remediation 4th retry above the `3/3` safety cap).
2. Trigger retry on stage `implementation` (`wf-sdlc-4d9af29135`) via the Workbench UI or `FullSDLCFactoryService.retry_failed_stage` / `resume_workflow`.
3. Upstream stages 1–3 and existing approved artifacts will be reused intact without re-running planning or bypassing approval gates.

---

## 7. Remaining Limitations

1. **Hardware Decode Throughput on Local Fallback:** On the `4096 MiB` `RTX 2050`, `Qwen2.5-Coder:7B` spills ~`58–59%` of layers to system RAM (`~6.6 tok/s` decode). Bounded task context and `300s` per-provider timeout resolve the previous `180s` premature abort, though multi-thousand-token completions on CPU-offloaded local inference remain slower than cloud inference.
2. **Primary Model Timeout Observed on `gemini-3.8-flash`:** Live probe showed `gemini-3.8-flash` timing out (`408`) at `15s` while fallback `gemini-3.1-flash-lite` responded normally; `ModelGateway` handles this automatically via intra-provider alternate model fallback before falling through to Ollama.
3. **Repo-wide Pre-existing Static & E2E Debt:** Pre-existing `ruff` style warnings across untouched modules, pre-existing `mypy` errors in `torq_code/cli/__init__.py` / `torq_code/ui/app.py`, and the 5 Stage 1 fixture failures in `test_full_sdlc_e2e_lifecycle.py` / `test_parallel_sdlc_e2e_docker.py` were outside this Stage 4 remediation scope and preserved untouched.
