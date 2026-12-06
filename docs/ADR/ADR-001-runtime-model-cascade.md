# ADR-001: Runtime Model Cascade (Gemini → Groq → Ollama)

- **Status:** Accepted
- **Date:** 2026-11-18
- **Context:**
  The original engineering blueprint specified an Ollama-first, local-only inference strategy. However, v4 establishes a multi-tiered runtime cascade:
  1. Primary: Google Gemini API (`gemini-3.8-flash`) via `google-genai` SDK
  2. Secondary: Groq API (`openai/gpt-oss-120b`) via `groq` SDK
  3. Tertiary: Local Ollama (`qwen2.5-coder:7b`) via HTTP API
- **Decision:**
  Implement a provider-neutral `ModelGateway` with ordered fallback routing:
  - Gemini provides fast, high-quality primary inference with native function-calling and configurable thinking level (`MEDIUM`).
  - Groq provides ultra-fast secondary cloud fallback within Free-Tier limits.
  - Ollama provides 100% offline fallback without internet or credentials.
  - Circuit breakers and run-level stickiness prevent flapping and repeated hammering of failing providers.
  - Zero additional cost constraint is strictly maintained: no paid upgrades or billable features.
  - Cloud inference and code context sharing require explicit user consent.
- **Consequences:**
  - Decouples TORQ from any single inference provider.
  - Allows TORQ CODE to function both connected (high quality) and fully disconnected (offline).
  - Normalizes provider responses to shared Pydantic contracts (`InferenceRequest`, `InferenceResponse`).
