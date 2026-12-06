# TORQ CODE v0.2.0 — Project 1 Explainer Video Script

**Target Duration:** ~6–8 Minutes  
**Audience:** Engineering Evaluators, Faculty / Viva Panel, Developers  
**Scope:** TORQ CODE (`v0.2.0` hardened implementation on `feature/v0.2.0-remediation`)  

---

## Scene 1 — Introduction & Engineering Thesis (0:00 – 0:50)

- **Visual:** Clean dark terminal + split screen showing `README.md` architecture Mermaid diagram and running `torq doctor`.
- **Narration:**
  > "Welcome to TORQ CODE — a local-first, autonomous AI coding agent built for AIVAR Project 1. Rather than wrapping an LLM chat API around raw shell commands, TORQ CODE separates **reasoning**, **tool authorization**, **staging snapshots**, and **ephemeral Docker execution** into strict architectural layers. Every task follows an explicit control loop: Understand, Reason, Plan, Select Tools, Execute, Observe, Correct, Validate, and Deliver — while keeping human approval between proposed edits and the real workspace."

---

## Scene 2 — Architecture & Multi-Provider Gateway (0:50 – 2:00)

- **Visual:** Code walkthrough highlighting `src/torq_code/agent/controller.py`, `src/torq_code/gateway/model_gateway.py`, `model_registry.py`, and `circuit_breaker.py`.
- **Narration:**
  > "At the core is `AgentController.execute_task`, which manages deterministic state transitions (`INITIALIZING → INSPECTING → ACTING → OBSERVING → AWAITING_APPROVAL → COMPLETED`) backed by `RunCheckpointManager` and `WorkingMemory`. Instead of coupling prompts to a single vendor SDK, requests flow through `ModelGateway` using normalized `InferenceRequest` and `InferenceResponse` contracts."
  > "Four canonical models are registered: Groq GPT-OSS 120B, Groq Qwen 3.8 27B with isolated credentials, Gemini 3.8 Flash, and local Ollama Qwen2.5-Coder 7B. When Gemini hits a daily quota `429 RESOURCE_EXHAUSTED` lock — as we observed live during testing — our `HttpRetryOptions(attempts=1)` and `retryDelay`/`XhYmZs` parser bypasses silent SDK stalls and fails over in roughly 3.4 seconds to Groq or local Ollama while preserving conversation context and immutable telemetry (`requested_provider`, `active_provider`, `fallback_used`, and `fallback_reason`). Safety refusals (`ErrorAction.SURFACE`) never fail over across models."

---

## Scene 3 — Security Boundaries, Snapshots & Hardened Docker Sandbox (2:00 – 3:30)

- **Visual:** Show `src/torq_code/workspace/__init__.py`, `snapshot.py`, and `src/torq_code/execution/sandbox.py`, followed by running `pytest tests/integration/test_sandbox_e2e.py -v`.
- **Narration:**
  > "Giving an autonomous model write and test permissions requires defense in depth across three layers:
  > 1. **Path & Secret Confinement:** Every file tool routes through `resolve_safe_path` and `validate_workspace_access`, blocking `..` traversal, Windows drive/UNC/ADS prefixes, NTFS junctions via `FILE_ATTRIBUTE_REPARSE_POINT`, `followlinks=False` directory walks, and credential files including `.env` variants with Windows trailing-space normalization.
  > 2. **Snapshot Staging with Manifest v2:** During Agent runs, mutations apply inside `.torq/snapshots/<run_id>/`, never directly to the host project. Our v2 `.torq_meta/manifest.json` ensures large skipped binaries and concurrent host files are never misclassified as deleted on apply.
  > 3. **Ephemeral Docker Isolation:** `run_pytest` and `run_python_compile` run inside disposable `torq-sandbox:latest` containers with `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--user 1000:1000`, `--network none`, memory/swap/CPU/PID caps, `stdin=DEVNULL`, and `asyncio.shield` cleanup — zero Docker socket exposure."

---

## Scene 4 — Live Demo A: Plan Mode, Constraints & Automated Bug Repair (3:30 – 5:15)

- **Visual:** Terminal/API trace showing:
  - Demo 4 (`invoice.py`): initial Docker `pytest` failure → `read_file` → `edit_file` → second Docker `pytest` passing in 4 iterations (`21.7s`).
  - Demo 3 (`constraints.py`): `TaskConstraints` blocking disallowed file creation while keeping `notes.md` and `legacy.py` SHA-256 identical.
  - Demo 5 (`PLAN` → explicit `POST /api/sessions/session-1/plan/approve`): verifying zero workspace mutations until approval.
- **Narration:**
  > "Notice how TORQ CODE behaves differently across modes. In **Ask** mode, only read-only tools execute and partial findings synthesize cleanly if iterations cap. In **Plan** mode, `proposed_plan` stays unapproved (`plan_approved=False`) with zero mutations until the user calls `/api/sessions/{id}/plan/approve` or checks `approve_plan=True`. In **Agent** mode, `TaskConstraints` actively enforces negative user constraints like `'do not modify notes.md'` and `'do not create any additional files'`. When `invoice.py` fails `pytest` inside Docker, the controller reads the traceback, patches the discount calculation, re-runs `run_pytest` inside a fresh container, and confirms all tests pass."

---

## Scene 5 — Live Demo B: Offline Web Dashboard & Clean Packaging (5:15 – 6:30)

- **Visual:** Open `docs/reports/evidence/demo10_live_dashboard.png` (captured from live `http://127.0.0.1:8765`), highlight sidebar workspace tree, Settings/Docker Health modal, live response card, and `Approve & Apply`. Switch briefly to `torq init` / `torq doctor` inside a clean `venv`.
- **Narration:**
  > "In the FastAPI dashboard, all Tailwind CSS, Marked, Highlight.js, DOMPurify, and FontAwesome assets are vendored locally for 100% offline execution. Sensitive endpoints require a per-boot `X-TORQ-Token` or `HttpOnly; SameSite=Strict` cookie and enforce localhost origin validation across IPv4 and IPv6 `[::1]`. Sessions persist in SQLite WAL storage with deterministic handle closure and secret scrubbing. When the agent updated `sample.py` live on `127.0.0.1:8765`, clicking `Approve & Apply` landed the verified snapshot cleanly to disk."

---

## Scene 6 — Engineering Results & Wrap-Up (6:30 – 7:00)

- **Visual:** Summary slide showing verified figures (`280/280 pytest`, `7/7 live Docker E2E`, `17/17 tools`, `10/10 live demos`, `AUD-01..AUD-21` remediation ledger).
- **Narration:**
  > "After resolving 21 audit findings (`AUD-01` through `AUD-21`), TORQ CODE v0.2.0 passes all 280 unit and integration tests, packages cleanly with its Dockerfile and offline frontend assets in isolated virtual environments, and runs reliably across both cloud APIs and local Ollama. Thank you."
