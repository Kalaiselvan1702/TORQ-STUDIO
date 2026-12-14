# TORQ STUDIO — Phase 4.1 Provider Reliability, Quota Classification & Developer Context Report

**Workflow:** `wf-sdlc-c30fb46663` (*Campus Study Planner — Clean Run*)  
**Workspace:** `E:\Aiver\TORQ-E2E-STUDY-PLANNER`  
**Repository Modified:** `E:\Aivar\TORQ STUDIO` only (`E:\Aivar\TORQ CODE` untouched)

---

## 1. Executive Root Cause Summary

Stage 4 (`implementation` / `Scheduled Sequential Development`) on `wf-sdlc-c30fb46663` succeeded on `TASK-001` (`exec-fb24b2659cd8`), `TASK-003` (`exec-cf8af7f904f0`), and `TASK-006` (`exec-5d351144270f` on retry after `CommandPolicy` blocked `exec-c2a3ca7a61b5`), then failed on `TASK-002` (`wi-task-002-2495a5`, `exec-9e4f5bcf751d`, status `model_failed`) after **16 LLM iterations and 19 tool calls** (`duration_ms = 512,238.9ms`) with:

`All providers exhausted. Last error: Gemini quota/rate limit: ClientError`

Forensic inspection of `C:\Users\admin\.torq\studio.db`, source adapters, and redacted live provider checks established **five interacting root causes**:

1. **Gemini (`gemini-3.8-flash`) Daily Quota Exhaustion + Missing Intra-Provider Fallback (`429 RESOURCE_EXHAUSTED`):**
   - Google's Free Tier daily request quota (`generativelanguage.googleapis.com/generate_content_free_tier_requests`, `limit: 20` RPD) was exhausted for `gemini-3.8-flash` (`Please retry in 23h17m8.55s`).
   - Meanwhile `gemini-3.1-flash-lite` (the configured `gemini_fallback_model`) is valid and has an independent quota (`generate_content OK -> text: OK`).
   - **Code Bugs Found:**
     - `ModelGateway.complete()` only tried `gemini_fallback_model` on `(ProviderTransientError, ProviderUnavailableError)`, **not `ProviderQuotaError`**, so Gemini never failed over from `gemini-3.8-flash` to `gemini-3.1-flash-lite`.
     - `GeminiProvider._classify_and_raise()` collapsed Google's `429 RESOURCE_EXHAUSTED` metadata (metric, limit, scope, retryDelay) into `"Gemini quota/rate limit: ClientError"`, did not pass `http_status=429` or `rate_limit` details, and did not handle empty-string `asyncio.TimeoutError` explicitly.
     - `GeminiProvider.health_check()` invoked `generate_content("ping")`, consuming limited daily free-tier RPD quota on health checks instead of using zero-token `models.get`.

2. **Groq Dual-Key TPM (`8,000`), Long Cooldown (`retry-after: 1309`), and `qwen/qwen3.8-27b` Schema Mismatch (`400`/`413`/`429`):**
   - `StudioSettings.resolve_role_model("developer_agent")` routed `developer_agent` to `qwen/qwen3.8-27b` via `GROQ_QWEN_API_KEY` (distinct from `GROQ_API_KEY` for `openai/gpt-oss-120b` / `openai/gpt-oss-20b`). Both keys are valid and currently return `HTTP 200`, each bounded by `8,000` TPM and `1,000` RPD.
   - Across `TASK-001`, `TASK-003`, `TASK-006`, and `TASK-002`, Groq repeatedly returned `HTTP 413` (`TPM/payload limit exceeded`), `HTTP 429` (including **`retry-after: 1309`s / 21.8 min** on `exec-9e4f5bcf751d`), and `HTTP 400` (`Groq tool/JSON schema mismatch` on `qwen/qwen3.8-27b`).
   - **Code Bug Found:** `ModelGateway` only fell back to `groq_fallback_model` (`openai/gpt-oss-20b`) on `HTTP 413`, never on `qwen/qwen3.8-27b` `HTTP 400` tool/schema mismatches, and lacked per-`(provider, model)` `retry_after` cooldown tracking.

3. **Ollama (`Qwen2.5-Coder:7B`) `59% CPU / 41% GPU` Offload & 300s Timeout (`HTTP 408`):**
   - Live `ollama ps` and benchmark measurements showed `Qwen2.5-Coder:7B` (`5.8 GB`, `num_ctx=16384`) runs **59% CPU / 41% GPU** with fast prompt prefill (`620.6 tok/s`) but **`10.5 tok/s` token generation**. Generating large multi-file `DeveloperChangeProposal` payloads (~3,200+ tokens) after 16 tool iterations pushes total generation past `300s` -> `HTTP 408` (`300,006.56ms` in `exec-9e4f5bcf751d`).

4. **Sticky Fallback Ordering & Multi-Turn Telemetry Loss (`failover_history_json`):**
   - On `exec-9e4f5bcf751d`, an intermediate turn succeeded on `ollama`, setting `_run_sticky[exec_id] = ProviderName.OLLAMA`. On Iteration 16 (`request.provider="groq"`), `_get_ordered_providers` reordered `[groq, gemini, ollama]` -> `[groq, ollama, gemini]`, causing **Ollama (59% CPU)** to run **before** Gemini, and silently skipping circuit-broken Groq without recording a `"skipped"` telemetry entry.
   - `BaseAgent.execute()` (`src/torq_studio/runtime/base_agent.py:602`) and `AgentExecutor.run()` (`src/torq_studio/runtime/executor.py:577`) overwrote `telemetry_sink["failover_history"]` with only the last `complete()` call's attempts, erasing all earlier Groq attempts from `exec-9e4f5bcf751d`'s `failover_history_json`.

5. **Developer Agent Multi-Turn Context & History Bloat (`20k–65k` Prompt Tokens):**
   - Upstream artifact compaction works (`art-913402ff5a` SRS `13,203 -> 2,627` chars, `art-90e4642a7f` Arch `19,619 -> 2,313` chars, `art-0383a7e302` Plan `28,805 -> 2,562` chars), and initial `DeveloperAgent` prompt + schema + tools is ~`14.5k` chars.
   - However, `TASK-002` had `target_files_json: []` in its work item, so `_build_bounded_context_items()` did not preload existing `app/database/*` and `app/schemas/*` files created by `TASK-001` & `TASK-003`. Consequently, the agent burned **16 iterations and 19 tool calls** accumulating uncompacted conversation history (reaching `61,553`–`65,210` prompt tokens on prior tasks).

---

## 2. Observed Provider & Workflow Evidence (`wf-sdlc-c30fb46663`)

| Execution ID | Work Item | Status | Route Observed | Tokens (Prompt / Comp) | Duration (ms) | Key Failure / Rate-Limit Evidence |
|---|---|---|---|---|---|---|
| `exec-fb24b2659cd8` | `TASK-001` | `succeeded` | `groq/qwen/qwen3.8-27b` → `gemini/gemini-3.8-flash` | `61,553 / 4,536` | `497,628.4` | Groq `400` tool/JSON schema mismatch; failed over to Gemini `200` |
| `exec-cf8af7f904f0` | `TASK-003` | `succeeded` | `groq/qwen/qwen3.8-27b` → `groq/openai/gpt-oss-20b` | `29,599 / 10,536` | `678,826.0` | Groq `413` (`remaining-tokens=0/8000`, `retry-after=13`), `429` (`retry-after=6`), succeeded on `gpt-oss-20b` |
| `exec-c2a3ca7a61b5` | `TASK-006` (#1) | `authorization_failed` | `groq/qwen/qwen3.8-27b` → `groq/openai/gpt-oss-20b` | `65,210 / 5,087` | `418,440.3` | Blocked by pre-fix `CommandPolicy` Python `-c` semicolon rule (now fixed) |
| `exec-5d351144270f` | `TASK-006` (#2 retry) | `succeeded` | `groq/qwen/qwen3.8-27b` → `gemini/gemini-3.8-flash` | `20,557 / 9,437` | `175,045.3` | Groq `429` (`retry-after=47`), `400`, succeeded on Gemini `200` |
| `exec-9e4f5bcf751d` | `TASK-002` | `model_failed` | `ollama/qwen2.5-coder:7b` → `gemini/gemini-3.8-flash` | `None / None` | `512,238.9` | **16 iterations, 19 tool calls** (`211.6s` earlier turns lost); last turn: `ollama` `408` (`300,006.6ms`) → `gemini` `429` (`385.6ms`); `rate_limit_json` captured Groq `429` (`retry-after: 1309`, `remaining-requests: 979/1000`, `limit-tokens: 8000`) |

### Live Redacted Provider Diagnostics (Secrets Protected)
- **Groq (`GROQ_API_KEY` & `GROQ_QWEN_API_KEY`):** Distinct keys configured; both return `HTTP 200` on lightweight probe (`limit-tokens: 8000`, `limit-requests: 1000`).
- **Gemini (`GEMINI_API_KEY`):**
  - `models.get(gemini-3.8-flash)` → Valid (`in_tok=1,048,576`, `out_tok=65,536`); `generate_content` → `429 RESOURCE_EXHAUSTED` (`generativelanguage.googleapis.com/generate_content_free_tier_requests`, `limit: 20`, retry ~`23h17m`).
  - `models.get(gemini-3.1-flash-lite)` → Valid (`in_tok=1,048,576`, `out_tok=65,536`); `generate_content` → **`200 OK` (`OK`)**.
- **Ollama (`http://localhost:11434`, `Qwen2.5-Coder:7B`):** Healthy; `num_ctx=16384`; `59% CPU / 41% GPU`; synthetic JSON smoke test = `12.5s` (`56` in / `9` out); ~1k-token benchmark = `3.67s` (`620.6 tok/s` prompt eval, **`10.5 tok/s` output eval**).
- **`CommandPolicy` Regression Check:** Confirmed already remediated in codebase and verified on `TASK-006` retry (`exec-5d351144270f` succeeded creating `static/index.html` and `static/css/style.css` at `08:26:33Z`). Note the running server PID 7316 started at `13:00:36` local before later code edits and should be restarted before executing any new run.

---

## 3. Changes Implemented

1. **[gemini_provider.py](file:///E:/Aivar/TORQ%20STUDIO/src/torq_code/providers/gemini_provider.py)**
   - Added per-model `_model_runtime_status` tracking and `get_cached_status(model_id)` so exhaustion on `gemini-3.8-flash` does not falsely poison `gemini-3.1-flash-lite`.
   - Upgraded `_classify_and_raise` to handle explicit `asyncio.TimeoutError` (`http_status=408`), extract structured HTTP status & Google quota telemetry (`quota_scope`, `quota_metric`, `quota_limit`, `model`, `retry_after_seconds`), distinguish `401`/`403` auth & billing restrictions, `404` unsupported models, `400` non-retryable invalid requests vs malformed JSON, and `5xx` transient errors.
   - Switched `health_check()` to zero-token metadata probe (`probe_status(..., force=True)`) so health checks never burn daily free-tier RPD quota.

2. **[ollama_provider.py](file:///E:/Aivar/TORQ%20STUDIO/src/torq_code/providers/ollama_provider.py)**
   - Exported `load_duration_ms`, `prompt_eval_duration_ms`, `eval_duration_ms`, and `total_duration_ms` into `safe_diagnostics`.
   - Added zero-token `probe_status()` alignment cleanly alongside `health_check()`.

3. **[model_gateway.py](file:///E:/Aivar/TORQ%20STUDIO/src/torq_code/gateway/model_gateway.py)**
   - Added monotonic per-`(provider, model)` quota cooldown tracking (`_model_cooldowns`) for long `Retry-After` lockouts (`> 65s`) and clear cooldown skip telemetry (`QuotaCooldownActive`).
   - Added `CircuitBreakerOpen` `"skipped"` attempt records when an active breaker bypasses a configured provider.
   - Enabled intra-provider Gemini fallback (`gemini-3.8-flash` → `gemini-3.1-flash-lite`) on `ProviderQuotaError` (unless `quota_scope == "project_quota"` or `strict_provider=True`).
   - Enabled intra-provider Groq model-compatibility fallback to `groq_fallback_model` on `HTTP 400` tool/JSON schema mismatch (without rotating keys/models to evade `429` quotas).
   - Fixed `max_model_retry_attempts=0` falsy `0 or 3` bug, and prevented sticky `OLLAMA` from jumping ahead of healthy configured cloud fallbacks when an explicit primary provider is requested.

4. **[executor.py](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/runtime/executor.py) & [base_agent.py](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/runtime/base_agent.py)**
   - Extracted shared `merge_attempt_history()` helper used across streaming hooks, normal completion, schema repair, and `BaseAgent` exception handling so earlier tool-loop provider attempts are never clobbered.
   - Added `compact_tool_history()` in `AgentExecutor.run()` to bound stale oversized `TOOL` outputs in multi-turn conversations while preserving system/user prompts, recent turns, and `sha256` digests.

5. **[execution_manager.py](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/development/execution_manager.py)**
   - Enhanced `_build_bounded_context_items()` to compactly preload up to 6 existing core workspace `.py`/`.sql`/`.ts`/`.js` files (capped at `<= 2,500` chars/file, `<= 8,000` chars total) whenever `target_files` is sparse, eliminating unnecessary discovery tool loops.

6. **[service_adapter.py](file:///E:/Aivar/TORQ%20STUDIO/src/torq_studio/ui/service_adapter.py)**
   - Updated `_build_provider_matrix()` and `get_stage_retry_preflight()` to cleanly separate `credentials_configured`, `reachable` (kept `True` on `quota_exhausted`), `model_available`, `inference_permitted`, `quota_state`, `fallback_model_state`, and `last_outcome`, accurately reflecting fallback model availability without burning quota.

---

## 4. Verification Results (Post-Final Edit)

| Check / Suite | Command Scope | Result | Notes |
|---|---|---|---|
| **Phase 4.1 Regression Suite (Mocked)** | `tests/unit/test_phase4_1_provider_reliability.py` | **22 passed** | Covers all 22 scenarios from Section 12 deterministically with mocked providers & real `CommandPolicy` checks |
| **Full Unit Suite** | `python -m pytest tests/unit -q` | **602 passed** (116.80s) | All mocked & unit tests pass without skipped/relaxed assertions |
| **Targeted Remediation & Docker Integration** | `test_phase4_1_provider_reliability.py` + `test_phase2_self_healing_integration.py` + `test_sdlc_retry_and_groq_pipeline.py` + `test_stage4_developer_remediation_suite.py` + `test_command_policy_docker_execution.py` | **64 passed** (19.54s) | Includes live Docker `torq-sandbox:latest` container execution (`CommandPolicy` Python argv regression) |
| **Full Integration Suite** | `python -m pytest tests/integration -q` | **59 passed, 5 failed** (50.26s) | All 5 failures are pre-existing `RequirementsAnalystAgent` NFR-001 `"0"` domain-validation mismatches in scripted `test_full_sdlc_e2e_lifecycle.py` (2) and `test_parallel_sdlc_e2e_docker.py` (3); unrelated to Phase 4.1 |
| **Python Compile Check** | `python -m compileall -q src tests` | **Passed** (`exit=0`) | Zero syntax/bytecode errors |
| **Scoped Type Check (`mypy`)** | `gemini_provider.py`, `ollama_provider.py`, `executor.py`, `base_agent.py` | **Passed** (`0 errors`) | Repo-wide `mypy src` has 145 pre-existing errors in 16 legacy files (`app.py`, `cli/__init__.py`, etc.) |
| **Lint Check (`ruff`)** | `--select F,E9` on changed files + full `ruff check` | **0 new F/E9 issues** | Repo-wide `ruff` reports pre-existing style items (`UP045`, `E501`, `TC001`, 1 pre-existing `F841` in `service_adapter.py:257`) |
| **Cross-Repo Boundary** | `git -C "E:\Aivar\TORQ CODE" status -s` | **Clean** (empty) | Zero modifications to `TORQ CODE` |

---

## 5. Current Workflow Preservation & Safe Stage 4 Retry Procedure

- **Workflow Preserved:** `wf-sdlc-c30fb46663` remains untouched in `C:\Users\admin\.torq\studio.db` (`status='failed'`, `current_stage_id='implementation'`).
- **Approved Upstream Artifacts Intact:** `art-913402ff5a` (Requirements v1), `art-90e4642a7f` (Architecture v1), `art-0383a7e302` (EngineeringPlan v1) remain approved.
- **Retry Budgets Preserved:** `implementation` remains `retry_count = 1` (`1/3` auto), `manual_retry_count = 0` (`0/5` manual).
- **Workspace Inspection (`E:\Aiver\TORQ-E2E-STUDY-PLANNER`):**
  - Clean files present from completed tasks: `app/database/*` & `tests/unit/test_database_init.py` (`TASK-001`), `app/schemas/*`, `tests/unit/test_schemas.py`, `pydantic/__init__.py` (`TASK-003`), `static/index.html`, `static/css/style.css` (`TASK-006`).
  - **Zero partial files exist from failed `TASK-002`** (`app/repositories` does not exist on disk).

### Safe Stage 4 Retry Instructions (Do Not Execute Until User Explicitly Requests)
1. **Restart the running `torq-studio` server process** (PID `7316` started `13:00:36` local, before Phase 4.1 & CommandPolicy edits) so it loads the updated Python modules cleanly.
2. Run **non-destructive retry preflight** in Workbench or `GET /api/studio/workflows/wf-sdlc-c30fb46663/stages/implementation/retry-preflight` to confirm:
   - Groq cooldown has elapsed (`8000` TPM available) or Gemini `gemini-3.1-flash-lite` / local Ollama (`qwen2.5-coder:7b`) + `torq-sandbox:latest` Docker image are ready.
3. Wait until Groq quota/rate-limit window is clear (or set `role_model_overrides={"developer_agent": "openai/gpt-oss-120b"}` if preferred to avoid `qwen/qwen3.8-27b` 400 tool/schema incompatibilities), then trigger **Stage 4 Retry** explicitly from the Workflows view.
   - Completed work items `TASK-001`, `TASK-003`, and `TASK-006` remain preserved; Stage 4 will resume directly on `TASK-002` using the preloaded `app/database/*` + `app/schemas/*` context and full multi-turn failover telemetry.
