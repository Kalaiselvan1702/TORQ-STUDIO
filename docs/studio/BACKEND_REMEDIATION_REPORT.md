# TORQ STUDIO — Backend Remediation Report

## Summary of Implemented Fixes

### 1. Schema Compaction, Contract Alignment & Validator Hardening
- **`src/torq_studio/runtime/schema_utils.py` (new):**
  Added `resolve_schema_node`, `compact_json_schema`, `extract_required_field_paths`, `summarize_output_contract`, and `build_agent_contract_matrix()` to strip noisy JSON schema metadata (`description`/`title`), resolve `$defs`/`$ref` paths, and generate concise mandatory nested-field checklists from the Pydantic models of all 8 specialists.
- **`src/torq_studio/runtime/validator.py`:**
  Added string-aware balanced JSON extractor (`extract_json_payload`), wrapper unwrapper (`action=final_response`, `output`, `data`, `result`), recursive `$ref`/`$defs`/`anyOf` validation in `_validate_against_json_schema()`, `dict | str | None` support in `StructuredOutputValidator.validate()`, and targeted repair feedback (`25` error cap + previous excerpt + mandatory field checklist + compact JSON schema).
- **`src/torq_studio/runtime/context_builder.py` & All 8 Specialist Prompts:**
  Updated prompt instructions across `src/torq_studio/agents/prompts.py`, `developer/prompts.py`, `code_reviewer/prompts.py`, `qa_engineer/prompts.py`, `debugger/prompts.py`, and `documentation/prompts.py` to align exact Pydantic field paths, canonical ID formats, and anti-fabrication rules while preserving `SPECIALIST_CONTRACT_VERSION = "1.0.0"`.

### 2. Bounded Multi-Repair Loop, Deadline Propagation & Telemetry Accumulation
- **`src/torq_studio/runtime/base_agent.py` & `src/torq_studio/runtime/executor.py`:**
  - Replaced single `if` repair with a `while` loop bounded by `effective_budget.max_schema_repair_attempts` (`2`).
  - Kept gateway run-level stickiness active across tool iterations and schema repairs (`release_sticky=False` on `executor.run()`, released in outer `execute()` `finally`).
  - Accumulated `prompt_tokens`, `completion_tokens`, and `total_tokens` across initial execution + all repair passes.
  - Clamped per-attempt request timeout to `budget_tracker.remaining_wall_clock_seconds()`, suppressed tool schemas on empty non-code workspaces for planning/documentation stages (`expose_tools=False`), and translated gateway `408` / timeout exhaustion into `ExecutionTimeoutError` (`AgentStatus.TIMED_OUT`) with accurate `timeout_stage`.
- **`src/torq_studio/orchestration/workflow_engine.py`:**
  Cleaned unused exception binding `except TimeoutError:` (Ruff `F841`).

### 3. Provider & Gateway Hardening
- **`src/torq_code/config/__init__.py`:**
  Added `gemini_fallback_model` (`"gemini-3.1-flash-lite"`), `groq_fallback_model` (`"openai/gpt-oss-20b"`), and `ollama_num_ctx` (`16384`, bounded `4096..65536`).
- **`src/torq_code/gateway/model_registry.py`:**
  Preserved the mandatory 4-entry `CANONICAL_MODELS` list returned by `get_all_models()`, added `FALLBACK_MODELS` (`groq_gpt_oss_20b`, `gemini_3_1_flash_lite`) to `resolve_model()`/`get_model_by_key()`/`get_model_by_id()`, and raised `ollama_qwen2_5_coder_7b.max_output_tokens` to `8192`.
- **`src/torq_code/providers/ollama_provider.py`:**
  Sent `options.num_ctx` (`16384`) and `options.num_predict`, removed `final_response` wrapper injection when `response_format_json=True`, stopped extracting `parsed.get("summary")` out of structured domain payloads, matched installed tags strictly without silent cross-size downgrade (raising `ProviderUnavailableError` when requested tag is missing), and reported resolved model name (`data.get("model") or model_name`).
- **`src/torq_code/providers/groq_provider.py` & `gemini_provider.py`:**
  Classified HTTP `413` as non-retryable `ProviderQuotaError(http_status=413, is_retryable=False)` to enable immediate fallback; set `reasoning_effort="low"` on small-token (`<=256`) non-tool GPT-OSS probes and `thinking_budget=0` on small-token (`<=256`) Gemini probes so tiny health/smoke calls return JSON cleanly.
- **`src/torq_code/gateway/model_gateway.py` & `__init__.py`:**
  Preserved non-hardcoded Groq models (including `openai/gpt-oss-20b`), resolved default model IDs consistently for Gemini/Ollama failover, added intra-provider alternate model fallback (Groq `120b -> 20b` on `413`; Gemini `3.8-flash -> 3.1-flash-lite` on transient/unavailable), avoided repeating full hangs after HTTP `408`, and exposed real observed `rate_limit` telemetry via `get_provider_quota_snapshot()`.

### 4. Truthful Workbench UI Diagnostics
- **`src/torq_studio/ui/service_adapter.py`, `views_core.js`, `views_factory.js`:**
  Shared `_build_provider_matrix_async()` across `/api/studio/overview` and `/api/studio/settings`, reporting `credentials_configured`, `inference_permitted`, `reachable`, `installed_models`, `status_label` (e.g., `"Disabled (Consent Off)"`, `"Offline"`, `"Model Missing"`), and real observed `last_quota`; exposed full execution error messages in Agents view and failure banners in Workflows stage inspector.

---

## Verification Evidence Summary (After Final Edits)
- `ruff check --select E9,F,B src\torq_studio tests\unit\test_backend_remediation_contracts.py`: passed (`All checks passed!`).
- `mypy --no-incremental src\torq_studio`: passed (`Success: no issues found in 112 source files`).
- `node --check` on `views_core.js`, `views_factory.js`, `workbench_app.js` and `python -m compileall -q src tests`: passed (exit code `0`).
- Live provider probes (`task-3883`): `groq/openai/gpt-oss-120b` (`1041.8ms`, 127 tokens), `groq/openai/gpt-oss-20b` (`531.8ms`, 125 tokens) succeeded; `gemini-3.8-flash` & `gemini-3.1-flash-lite` hit `408` at 35s; `ollama/qwen2.5-coder:7b` reported `ProviderUnavailableError` cleanly because the local Ollama daemon was offline.
- Isolated temp DB live SDLC smoke check (`task-3896`, `"Campus Event & Club Manager"` brief): `requirements_analyst` succeeded via `groq/openai/gpt-oss-120b` (`9466.8ms`, 7042 tokens, `waiting_for_approval`), and after isolated gate approval `solution_architect` succeeded via `groq/openai/gpt-oss-20b` (`39429.7ms`, 14431 tokens, `waiting_for_approval`), leaving `C:\Users\admin\.torq\studio.db` untouched.
- Full pytest run (`tests/unit` + `tests/integration`) will be re-executed after finishing docs to report exact final post-edit counts.
