# TORQ STUDIO — Provider & Execution Reliability Remediation Report

**Branch:** `studio/development`  
**Baseline Commit:** `d4fe899` (Phase 10 Final Hardening)  
**Target Incident:** `Campus Event & Club Manager` (`wf-sdlc-81607c8404`, `exec-36ed546a0523`, `timed_out` at `90011.998 ms`, `—/—` provider/model display, `Permission Category: [object Object]`)

---

## 1. Diagnosed Root Causes

1. **Gemini-First Default Routing (`torq_code` & Agent Runtime):**
   `Settings.model_provider_order` defaulted to `[GEMINI, GROQ, OLLAMA]` (and `.env` carried the older `gemini,groq,ollama` order) while `AgentExecutor.resolve_routing()` passed `provider=None, model=None` for default specialist configs—causing `requirements_analyst` to hit Gemini first instead of Groq.
2. **Premature 90s Timeout Aborting Failover:**
   `ExecutionBudget.request_timeout_seconds` (`90s`) equaled `Settings.model_request_timeout_seconds` (`90s`). `AgentExecutor._invoke_gateway()` wrapped the entire `ModelGateway.complete()` cascade inside a single `asyncio.wait_for(..., timeout=90s)`, aborting the run before failover to Groq could start when Gemini stalled. Additionally, `GroqProvider` fell back to `45s` internally and capped non-Qwen `max_tokens` at `4096`.
3. **Groq SDK / Free-Tier Edge Cases Discovered Live:**
   - `AsyncGroq.chat.completions.with_raw_response.create(...)` returns an `AsyncAPIResponse` whose `.parse()` method is a coroutine (`await raw_resp.parse()`).
   - `ProviderAuthError`, `ProviderQuotaError`, `ProviderTransientError`, `ProviderUnavailableError`, and `ProviderResponseError` lacked `rate_limit` / `is_retryable` constructor propagation for HTTP metadata preservation.
   - `GroqProvider._classify_and_raise()` checked `"invalid" in error_str and "key" in error_str` before HTTP `400`/`tool_use_failed` and checked `"day" in error_str`, which matched `"today"` in Groq's HTTP `429` billing notice (`Upgrade to Dev Tier today`) when `retry_after` used `ms`, falsely triggering daily-quota failovers into Gemini.
   - On greenfield workspaces (only `README.md`/`.git`/`.torq`), `requirements_analyst` spent extra tool turns exceeding Groq's `8,000 TPM` free-tier cap or emitted pseudo-tool `'json'` calls (`400 tool_use_failed`).
4. **Missing Failed/Timed-Out Telemetry & UI Bugs:**
   - `AgentScheduler` and `BaseAgent` did not persist `requested_provider`/`requested_model` prior to failure/timeout, resulting in `null/null` (`—/—`) in `agent_executions`.
   - `views_factory.js` interpolated the `permission_profile` dictionary directly into HTML (`Permission Category: [object Object]`).
   - `WorkflowStateMachine` disallowed recovery transitions from `WorkflowStatus.FAILED`, preventing bounded retries without wiping audit history.

---

## 2. Implemented Architecture & Fixes

### 2.1 Groq Primary Routing & Provider Hardening
- **Core Settings (`src/torq_code/config/__init__.py`, `src/torq_studio/config.py`, `.env.example`):**
  - Changed default `model_provider_order` to `[ProviderName.GROQ, ProviderName.GEMINI, ProviderName.OLLAMA]`.
  - Added per-provider timeouts: `groq_request_timeout_seconds=180`, `gemini_request_timeout_seconds=180`, `ollama_request_timeout_seconds=300`, `model_request_timeout_seconds=180`, plus `get_provider_timeout()` and `resolve_role_model()`.
  - Expanded Studio execution budgets: `max_workflow_steps=150`, `workflow_stage_timeout_seconds=1800`, `agent_execution_timeout_seconds=900`, `studio_max_agent_iterations=25`, `max_tool_calls_per_execution=60`, `max_model_retry_attempts=3`, `studio_schema_repair_attempts=1`, `max_developer_correction_cycles=2`, `max_applied_changesets_per_task=3`.
- **Groq Provider (`src/torq_code/providers/groq_provider.py`, `src/torq_code/gateway/model_registry.py`):**
  - Enforced `180s` timeout default, raised `gpt-oss-120b` max completion capacity (`8192` default / `32768` cap, `ModelRegistry` `16384`), added live `discover_groq_models()` & `list_available_models()`, `response_format={"type": "json_object"}` JSON mode + safe fallbacks (including automatic `tool_use_failed` pseudo-`'json'` retry without `tools`), raw HTTP `x-ratelimit-*` / `retry-after` header extraction supporting async `.parse()`, millisecond `try again in Xms` parsing, `403` / non-retryable `400` classification, and removal of the `"today"` substring trap.
- **ModelGateway & Agent Executor (`src/torq_code/gateway/model_gateway.py`, `src/torq_studio/runtime/executor.py`, `context_builder.py`, `validator.py`):**
  - Enforced per-attempt `asyncio.wait_for(..., timeout=per_attempt_timeout)` inside `ModelGateway._attempt_with_retry()` while bounding `AgentExecutor._invoke_gateway()` by outer wall clock so a single-provider timeout fails over rather than killing the cascade.
  - Updated `AgentExecutor.resolve_routing()` to route all 8 specialists to Groq primary by default (`openai/gpt-oss-120b`; `qwen/qwen3.8-27b` only if explicitly overridden and `GROQ_QWEN_API_KEY` is configured).
  - Compacted output JSON schemas in `AgentContextBuilder.render_user_prompt()` and synthesized greenfield `requirements_analyst` briefs in a single JSON-mode turn.

### 2.2 Durable Telemetry & Schema v3 (`src/torq_studio/persistence/factory_store.py`)
- Added **Schema v3** migration (`_MIGRATION_V3_STATEMENTS`) extending `agent_executions` with `attempt_id`, `attempt_order`, `prompt_tokens`, `completion_tokens`, `total_tokens`, `timeout_stage`, `error_category`, `http_status`, `retry_count`, `rate_limit_json`, `failover_history_json`, and `timing_breakdown_json`.
- Preserved historical rows across v2 -> v3 upgrade and recorded `requested_provider`/`requested_model` prior to dispatch plus live `telemetry_hook` events on timeouts and failures.

### 2.3 Safe Failed-Stage Retry, Workbench UI & CLI
- **Workflow Engine (`src/torq_studio/orchestration/state_machine.py`, `workflow_engine.py`, `orchestrator.py`, `workflows/service.py`):**
  - Added bounded `retry_failed_stage(workflow_id, stage_id)` (`WorkflowStatus.FAILED -> READY`, `StageStatus.FAILED -> READY` with `retry_count` increment, `BLOCKED -> PENDING` unblocking downstream stages, human-rejection protection, and full preservation of prior `agent_executions`, artifacts, and events) plus `workflow_stage_timeout_seconds` stage bounding.
- **Workbench API & UI (`src/torq_studio/ui/router.py`, `service_adapter.py`, `schemas.py`, `views_factory.js`, `workbench_app.js`):**
  - Fixed `Permission Category: [object Object]` via `permission_summary` + capability badges in `renderAgentsView`, along with `Requested -> Actual` provider/model, token, and diagnostic columns.
  - Added `Retry Failed Stage` button (`POST /api/studio/workflows/{workflow_id}/stages/{stage_id}/retry`), provider priority matrix & live `Test Provider` UI (`POST /api/studio/providers/{provider}/test`, `POST /api/studio/settings/provider`).
- **CLI (`src/torq_studio/cli.py`):**
  - Upgraded `torq-studio doctor` to display priority-ordered providers, `[PRIMARY]` tag, per-provider timeouts, and expanded budgets; added `torq-studio provider-test` and `torq-studio workflow retry`.

---

## 3. Verification Results

- **Full Automated Test Suite:** `.\.venv\Scripts\pytest.exe tests/unit tests/integration -q` -> **524 passed** in `178.19s (0:02:58)` (`0` failed, `0` skipped). Includes new unit tests in [test_provider_and_execution_reliability.py](tests/unit/test_provider_and_execution_reliability.py) and integration tests in [test_sdlc_retry_and_groq_pipeline.py](tests/integration/test_sdlc_retry_and_groq_pipeline.py).
- **Type Check & Syntax:**
  - `.\.venv\Scripts\python.exe -m mypy src/torq_studio` -> `Success: no issues found in 111 source files`.
  - `node --check src/torq_studio/ui/static/views_factory.js`, `node --check src/torq_studio/ui/static/workbench_app.js`, and `python -m compileall -q src tests` -> exited `0`.
- **Live CLI Diagnostics & Minimal Groq Smoke Test:**
  - `torq-studio doctor` -> `#1 groq [PRIMARY] (openai/gpt-oss-120b, 180.0s)`, DB `schema v3/3`, `integrity=ok`, Docker ready.
  - `torq-studio provider-test --provider groq` -> HTTP `200`, `actual_provider: "groq"`, `actual_model: "openai/gpt-oss-120b"`, `latency_ms: 1207.82`, `total_tokens: 113`, `11` models discovered, live Groq rate-limit headers captured.
- **Real Project Remediation (`Campus Event & Club Manager`, `wf-sdlc-81607c8404`):**
  - Executed `torq-studio workflow retry wf-sdlc-81607c8404 requirements_analysis --wait`.
  - Preserved original failed execution `exec-36ed546a0523` (`timed_out`, `90011.998 ms`).
  - Persisted retry execution `exec-6bee5d7302dc` (`status: succeeded`, `requested_provider: groq`, `requested_model: openai/gpt-oss-120b`, `actual_provider: groq`, `actual_model: openai/gpt-oss-120b`, `duration_ms: 7891.795`, `prompt_tokens: 3224`, `completion_tokens: 3013`, `total_tokens: 6237`, `validation_status: valid`, `attempt_id: att-ba02d50a27`).
  - Produced schema-validated `RequirementsSpecification` artifact `art-607798d2c9` (v1) and opened pending human approval gate `apr-3c5e128af2` (`status: waiting_for_approval`).
