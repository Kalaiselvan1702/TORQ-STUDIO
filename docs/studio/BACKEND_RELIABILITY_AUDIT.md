# TORQ STUDIO — Backend Reliability Audit

**Repository:** `E:\Aiver\TORQ STUDIO` (branch `studio/development`, base HEAD `68a7dac`)  
**Protected Reference Repository:** `E:\Aiver\TORQ CODE` (HEAD `3829678`, completely untouched)  
**Persisted Production Store Inspected (Read-Only):** `C:\Users\admin\.torq\studio.db` (Schema v3)

---

## 1. Live Incident Forensics (`studio.db`, Read-Only)

Two real workflow failures persisted in `C:\Users\admin\.torq\studio.db` were inspected read-only without modifying or deleting any historical records:

### Failure A — `wf-sdlc-0b323004ef` ("Campus Event & Club Manager Retest", `requirements_analysis`)
- **Execution:** `exec-b5e72b6b260e` (`requirements_analyst`, status `validation_failed`).
- **Provider Cascade Observed:**
  1. `groq/openai/gpt-oss-120b` failed in `211.38ms` with HTTP `413` (`x-ratelimit-limit-tokens: 8000`, `x-ratelimit-remaining-tokens: 42`, `retry-after: 92`).
  2. Failover to `gemini/gemini-3.8-flash` hit `1.8s` `ServerError`, `180004.82ms` HTTP `408` timeout, and `4.26s` `ServerError`.
  3. Final fallback to `ollama/qwen2.5-coder:7b` completed in `94351.52ms` with **`prompt_tokens: 4095`** and `completion_tokens: 1288`.
- **Payload Failure:** Output contained `"project_name": "Sample Project"`, `"executive_summary": {"current_problem": ...}` (missing `project_overview`, `problem_addressed`, `intended_outcome`), non-canonical IDs (`OBJ-1`, `DEP-1`, `QST-1`), and invalid sub-objects (`constraints.out_of_scope`, `assumptions` missing `assumption_id`/`reason`/`confidence`).
- **Validation Error:** `executive_summary.project_overview: Field required.`

### Failure B — `wf-sdlc-81607c8404` (`solution_architecture`)
- **Upstream State:** `requirements_analysis` had already succeeded and been approved (`apr-3c5e128af2`).
- **Execution:** `exec-40c693054c8c` (`solution_architect`, status `validation_failed`, `retries: 4`, `dur: 123.5s`, `total_tokens: 4671`).
- **Provider Cascade Observed:**
  1. `groq/openai/gpt-oss-120b` failed in `206.34ms` with HTTP `413` (`x-ratelimit-remaining-tokens: 28`, `retry-after: 105`).
  2. Failover to `gemini/gemini-3.8-flash` failed 3x `ServerError`.
  3. Final fallback to `ollama/qwen2.5-coder:7b` completed in `95610.92ms` with **`prompt_tokens: 4095`** and `completion_tokens: 576`.
- **Payload Failure:** Output invented `"source_requirements_artifact_id": "req-artifact-12345"`, `"architecture_overview": {"description": "Overview of the system architecture"}` (missing `summary`, `architectural_style`, `design_objectives`), `"component_id": "comp-12345"`, and extra `"description"` keys across sub-objects.
- **Validation Error:** `architecture_overview.summary: Field required.`

---

## 2. Root Causes Identified

1. **Ollama 4096-Token Context Truncation (`prompt_tokens == 4095` in both failures):**
   `OllamaProvider.complete()` omitted `options.num_ctx`, causing Ollama to default to a 4096-token context window. Both prompts exceeded 4096 tokens, silently truncating the system prompt, project brief, and upstream artifacts, which forced `qwen2.5-coder:7b` to fabricate `"Sample Project"` and `"req-artifact-12345"`.
2. **Broken Gemini Default Model (`gemini-3.8-flash`) & Repeated 180s Hang Retries:**
   Live probing showed `gemini-3.8-flash` returning `ProviderTransientError` (`ServerError`) / `408` timeouts while `gemini-3.1-flash-lite` responded cleanly (`3732ms` in pre-edit probe; note intermittent `408` observed on both Gemini models during the second probe window). Retrying `408` timeouts 3x against the same failing model burned up to 540s per execution.
3. **Groq HTTP `413` TPM Exhaustion & Hardcoded Model Overwrite:**
   Groq free-tier `8000 TPM` limits returned HTTP `413` when remaining tokens were low and full uncompacted Pydantic JSON schemas consumed `~2537–2878` tokens per request. Additionally, `ModelGateway` hardcoded `("openai/gpt-oss-120b", "qwen/qwen3.8-27b")` in two places, overwriting alternative models like `openai/gpt-oss-20b`, while `GroqProvider` only handled small `max_tokens` probes poorly on reasoning models (`reasoning_effort` unset -> empty content at tiny `max_tokens`).
4. **Ollama Envelope Injection & `summary` Key Corruption:**
   `OllamaProvider._inject_schema_instruction()` injected `{"action": "final_response", "text": "..."}` even when `response_format_json=True`, and `_normalize_response()` extracted `parsed.get("summary")` out of structured domain JSON objects that contained a `"summary"` field and reported `self._model_id` instead of the resolved model name. Also `_resolve_actual_model_name()` could match a different quantized tag prefix (`startswith`) instead of failing closed if the requested tag was missing.
5. **Validator `$ref` Blindness & Single-Iteration Repair Loop:**
   - `_validate_against_json_schema()` did not resolve `$ref`/`$defs` or `anyOf` branches, missing nested required fields before Pydantic ran.
   - `_build_repair_feedback()` truncated errors after 10 items, omitted the previous invalid JSON excerpt, and re-injected ~16–18 KB uncompacted `indent=2` JSON schemas.
   - `BaseAgent.execute()` used `if` instead of `while` for schema repair, capping repairs at `1` even when `max_schema_repair_attempts == 2`, and `AgentExecutor.run()` released gateway run-stickiness prematurely before repair iterations and dropped intermediate token totals on repairs.
6. **UI/Backend Provider Readiness Gaps:**
   Overview lacked the shared backend provider readiness matrix (such as explicit `inference_permitted` vs `credentials_configured` / `"Disabled (Consent Off)"`, `installed_models`, and real observed `last_quota` headers), and the Agents view diagnostics column did not surface `ex.error_message` or Stage Failure details in Workflows.
