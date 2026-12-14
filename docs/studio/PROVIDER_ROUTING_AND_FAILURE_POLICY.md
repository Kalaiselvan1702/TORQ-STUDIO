# TORQ STUDIO — Provider Routing and Failure Policy

## 1. Provider Cascade & Fallback Hierarchy

Configured in `src/torq_code/config/__init__.py` (`Settings`) and enforced by `src/torq_code/gateway/model_gateway.py` (`ModelGateway`):

1. **Primary Cloud Provider (`groq`):**
   - Default model: `openai/gpt-oss-120b` (`GROQ_API_KEY`).
   - Alternate role model: `qwen/qwen3.8-27b` (`GROQ_QWEN_API_KEY`).
   - Intra-provider fallback on HTTP `413` (TPM/payload limit): `groq_fallback_model` = `openai/gpt-oss-20b` (unless `strict_provider=True`).
2. **Secondary Cloud Provider (`gemini`):**
   - Default model: `gemini-3.8-flash` (`GEMINI_API_KEY`).
   - Intra-provider fallback on `ProviderTransientError` or `ProviderUnavailableError`: `gemini_fallback_model` = `gemini-3.1-flash-lite` (unless `strict_provider=True`).
3. **Local Fallback Provider (`ollama`):**
   - Default model: `qwen2.5-coder:7b` (`OLLAMA_BASE_URL`, `http://localhost:11434`), `ollama_num_ctx = 16384`.
   - Exact tag resolution against `/api/tags`; fails closed with `ProviderUnavailableError` when daemon is unreachable or requested tag is missing locally.

## 2. Consent, Security & Privacy Policy
- Cloud providers (`groq`, `gemini`) are skipped with `CloudConsentError` whenever `allow_cloud_inference=False`.
- Code-bearing requests (`contains_code_context=True`) are blocked from cloud providers whenever `allow_cloud_code_context=False`.
- `allow_paid_providers` defaults to `False` and never silently upgrades billing tiers.
- Secrets (`GROQ_API_KEY`, `GROQ_QWEN_API_KEY`, `GEMINI_API_KEY`) are marked `repr=False`, stripped by `scrub_secrets()`, and never emitted in UI payloads or repair feedback.

## 3. Error Classification & Failure Semantics

| Error Condition | Classification | Gateway Action | Agent Runtime Status |
|---|---|---|---|
| `401` / `403` / Missing API key | `ProviderAuthError` | `SKIP` (or surface if explicit strict request) | `MODEL_FAILED` |
| `413` Request / TPM Limit on Groq | `ProviderQuotaError(http_status=413, is_retryable=False)` | Immediate `groq_fallback_model` (`openai/gpt-oss-20b`), else failover next provider | `MODEL_FAILED` if all fail |
| `429` Short TPM rate limit (`retry_after <= 65s`) | `ProviderQuotaError(is_retryable=True)` | Bounded retry (up to 2) | `MODEL_FAILED` if exhausted |
| `429` Daily quota (TPD/RPD or `retry_after > 90s`) | `ProviderQuotaError(is_retryable=False)` | Immediate failover without long sleep | `MODEL_FAILED` if all fail |
| `408` Request Timeout / Wall-Clock Exhausted | `ProviderTransientError(http_status=408)` / `ExecutionTimeoutError` | `allowed_retries=0` on same model; try fallback/next provider; if all exhaust on 408 -> `ExecutionTimeoutError` | `TIMED_OUT` with `timeout_stage` (`gateway_request` or `wall_clock`) |
| `5xx` Server Error | `ProviderTransientError` | Bounded retry (max 2) + Gemini alternate fallback (`gemini-3.1-flash-lite`), then next provider | `MODEL_FAILED` if all fail |
| `SafetyRefusal` / `ToolError` / `PolicyError` | `ErrorAction.SURFACE` | Never fail over | Surface directly / `AUTHORIZATION_FAILED` / `MODEL_FAILED` |
| JSON Parse / Schema / Domain Validation Error | `ValidationStatus.INVALID` | No provider switch; bounded `while` repair loop (`max_schema_repair_attempts = 2`) with targeted errors & excerpt | `VALIDATION_FAILED` when repairs exhausted |

## 4. Timeout Precedence Hierarchy
1. Stage timeout (`StageDefinition` / `StudioSettings`).
2. `ExecutionBudget.clamp_to_global(StudioSettings)` (`max_wall_clock_seconds`, `request_timeout_seconds`).
3. Provider HTTP request timeout (`get_provider_timeout(provider)`), clamped per call to `min(request_timeout, budget_tracker.remaining_wall_clock_seconds())` inside `AgentExecutor._invoke_gateway()`.
