# TORQ CODE — Handoff Record

**Purpose:** Seamless continuation across assistant models (Claude Opus Thinking ↔ Gemini 3.8 Flash Medium) and sessions without loss of context.

---

## Quick Orientation
- **Operating Instructions:** `TORQ_CODE_ANTIGRAVITY_INITIALIZATION_MASTER_PROMPT_v4.md`
- **Execution Gates:** `TORQ_CODE_ANTIGRAVITY_EXECUTION_SEQUENCE.md`
- **Mode Specifications:** `docs/modes/ASK_MODE.md`, `docs/modes/PLAN_MODE.md`, `docs/modes/AGENT_MODE.md`
- **Response Format Standards:** `docs/standards/RESPONSE_FORMAT_STANDARDS.md`
- **Verification Command:** `python -m pytest tests/ -v` (132 tests passing)
- **Git Remote:** `https://github.com/Kalaiselvan1702/TORQ-Code.git` (`main`)

---

## Key Architectural Principles & Non-Negotiables
1. **Model Cascade:** Gemini API (`gemini-3.8-flash`) → Groq Free-Tier (`openai/gpt-oss-120b`) → Local Ollama (`qwen2.5-coder:7b`).
2. **Zero Additional Cost:** Strictly Free-Tier only. Never enable paid billing, paid APIs, or paid overages.
3. **Execution Modes (Ask / Plan / Agent):**
   - **Ask:** Conversational, read-only inspection. Zero mutations permitted.
   - **Plan:** Architectural research & phased checklist formulation. No code edits.
   - **Agent:** Autonomous loop with diff preview, approvals, and Docker sandbox testing.
4. **Persistent Working Memory:** Canonical, token-budgeted `<WORKING_MEMORY>` block injected into model context, preserving facts, steps, mutations, and verifications across model failovers.
5. **Host Protection (ADR-002):** Code execution and tests strictly confined to Docker sandbox (`torq-sandbox:latest` with `--network none`).

---

## Commands & Usage
- **Launch Web Dashboard:**
  ```powershell
  torq ui --workspace E:\Aiver\TORQ\test_workspace
  ```
- **CLI Ask Mode:**
  ```powershell
  torq ask "Explain the architecture of settings.py"
  ```
- **CLI Plan Mode:**
  ```powershell
  torq plan "Plan adding a new caching layer"
  ```
- **CLI Agent Mode:**
  ```powershell
  torq run "Add divide function to calculator.py and verify with pytest"
  ```
- **Interactive Chat:**
  ```powershell
  torq chat
  # Type /ask, /plan, /agent to switch modes on the fly
  # Type /memory to inspect current working memory
  ```
