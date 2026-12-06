# TORQ CODE v0.2.0 — Project 1 Technical Architecture & Engineering Report

**Project:** Build Your Own AI Coding Agent (AIVAR Innovations — Project 1)  
**System:** TORQ CODE (`v0.1.0` package / `v0.2.0` hardened remediation milestone)  
**Branch:** `feature/v0.2.0-remediation` | **Protected Backup:** `backup/pre-v0.2.0`  
**Platform Verified:** Windows 11 (`Python 3.13.12`, `Docker Engine 29.8.2`, `Node.js`, `Ollama`)  

---

## 1. Executive Summary & Engineering Objectives

TORQ CODE is a local-first autonomous AI coding agent that bridges natural-language engineering requests with bounded filesystem inspection, constraint-validated code modification, isolated Docker sandbox verification, and resilient multi-provider LLM orchestration. Unlike stateless prompt wrappers, TORQ CODE treats LLM inference as an untrusted planner driving explicit capability-checked tools inside disposable snapshots and ephemeral containers.

During the `v0.2.0` remediation campaign, 21 audit findings (`AUD-01` through `AUD-21`) plus two live-execution defects uncovered in Milestone 9 were diagnosed and resolved across the agent loop, gateway/providers, workspace security, Docker sandbox, persistence layer, CLI, packaging, CI pipeline, and offline FastAPI/SSE web dashboard.

---

## 2. Problem Statement & System Requirements

An autonomous local coding agent must solve five competing engineering tensions:
1. **Autonomy vs. Workspace Safety:** The model must iterate across multi-file edits and tests without corrupting host source files or unrelated user additions.
2. **Model Diversity vs. Vendor Lock-In:** Local zero-egress models (`ollama/qwen2.5-coder:7b`) and cloud APIs (`groq/openai/gpt-oss-120b`, `groq/qwen/qwen3.8-27b`, `gemini-3.8-flash`) expose divergent wire formats, reasoning fields, rate limits, and quota failure modes.
3. **Host OS Portability (Windows + POSIX):** Path canonicalization, NTFS junctions (`FILE_ATTRIBUTE_REPARSE_POINT`), case-insensitive file matching, and SQLite file locking behave differently on Windows than Linux.
4. **Prompt Injection & Web Security:** Tool results and markdown outputs from untrusted codebases can contain XSS payloads, shell metacharacters, symlink escapes, or `.env` secrets.
5. **Reproducibility & Verifiability:** Every agent claim must be backed by container execution, persisted checkpoints, immutable model provenance, and clean packaging.

---

## 3. High-Level Architectural Blueprint

```mermaid
flowchart LR
    User["Developer (Browser / CLI)"] -->|"X-TORQ-Token + Cookie / Typer"| API["FastAPI App & CLI"]
    API -->|"Single Active Run / Session"| AC["AgentController"]
    AC -->|"Phase + Events"| EB["RunEventBroadcaster (Bounded FIFO SSE)"]
    AC -->|"Constraints & Plan Gate"| TC["TaskConstraints & WorkingMemory"]
    AC -->|"InferenceRequest"| MG["ModelGateway"]
    MG -->|"CircuitBreaker + ErrorClassifier"| PR["Providers: Groq | Gemini | Ollama"]
    AC -->|"ToolCallRequest"| TR["ToolRegistry (17 Tools)"]
    TR -->|"Path & Secret Checks"| WS["Workspace Boundary & Manifest v2 Snapshots"]
    TR -->|"pytest / py_compile"| DK["DockerSandboxManager (torq-sandbox:latest)"]
    API -->|"WAL + Secret Scrub"| SQL["SQLiteSessionStore (.torq/sessions.db)"]
```

---

## 4. Directory & Module Organization

Every runtime subsystem lives cleanly inside `src/torq_code/`:
- **`agent/`**: `controller.py` (`AgentController`), `action_protocol.py` (`parse_action_from_response`), `constraints.py` (`TaskConstraints`, `extract_task_constraints`), `memory.py` (`WorkingMemory`, `CommonKnowledgeBase`), `checkpoint.py` (`RunCheckpointManager`), `state.py` (`RunState`, `RunPhase`), `events.py` (`RunEventBroadcaster`), `checklist.py` (`ExecutionPlanTracker`).
- **`gateway/`**: `__init__.py` (contracts), `model_gateway.py` (`ModelGateway`), `model_registry.py` (`ModelRegistry`, `CANONICAL_MODELS`), `circuit_breaker.py` (`CircuitBreaker`, `CircuitState`), `error_classifier.py` (`classify_error`, `ErrorAction`).
- **`providers/`**: `base.py` (`BaseModelProvider`), `groq_provider.py`, `gemini_provider.py`, `ollama_provider.py`, `ollama_runtime.py` (`OllamaRuntimeManager`).
- **`tools/`**: `__init__.py` (`PermissionCategory`, `ToolMetadata`, `ToolHandler`), `registry.py` (`ToolRegistry`, `create_default_registry`), `filesystem.py`, `mutations.py`, `testing.py`.
- **`execution/`**: `sandbox.py` (`DockerSandboxManager`), `docker_manager.py` (`DockerHealthManager`), `process.py`, `contracts.py`, `sandbox.Dockerfile`.
- **`workspace/`**: `__init__.py` (`resolve_safe_path`, `validate_workspace_access`, `is_symlink_or_junction`, `is_secret_path`), `snapshot.py` (`WorkspaceSnapshotManager`), `watcher.py` (`WorkspaceWatcher`).
- **`ui/`**: `app.py` (`create_ui_app`), `session_store.py` (`SQLiteSessionStore`, `scrub_secrets`), `index.html`, `static/vendor/*`.
- **`config/` & `cli/`**: `config/__init__.py` (`Settings`), `config/.env.example`, `cli/__init__.py` (`doctor`, `run`, `ask`, `plan`, `chat`, `init`, `ui`).

---

## 5. Core Agent Control Loop (`AgentController`)

`AgentController.execute_task()` implements the full autonomous loop:
1. **Initialize / Resume:** Creates or loads `RunState`, initializes `ExecutionPlanTracker`, seeds `WorkingMemory`, and in `ExecutionMode.AGENT` creates an isolated snapshot at `.torq/snapshots/<run_id>/` (operating subsequent tools against `exec_workspace_root`).
2. **Adaptive Budgeting & Context Assembly:** `determine_adaptive_budget()` tunes `max_iterations` based on prompt complexity without brittle filenames; builds `[system_prompt, history]` keeping task constraints (`constraints.to_prompt_block()`), working memory context, and recent conversation turns bounded.
3. **Permission Filtering & Privacy Tagging:** Filters tool schemas via `ToolMetadata.permission` (`ExecutionMode.ASK` & `PLAN` permit `READ_ONLY` only; `AGENT` permits all 17). Sets `contains_code_context=True` when workspace source snippets/files or attachments are present.
4. **Action Parsing (`parse_action_from_response`):** Accepts native provider function calls (`ResponseKind.TOOL_CALLS`) or structured JSON actions (`tool_call`, `final_response`, `clarification`, `approval_request`). Malformed output injects corrective `ActionValidationError` feedback and retries.
5. **Loop & Constraint Guards:**
   - **Constraint Enforcement:** Calls `active_constraints.validate_tool_call(...)` before tool dispatch (`allow_file_creation`, negative modification exclusions, `explicit_deletions`, `protected_deletions`, `reference_attachments`).
   - **Duplicate & Cycle Detection:** Appends each signature (`tool_name`, serialized args) to `tool_call_history` before `break`, flags repeated identical calls (`Consecutive identical mutation tool call`), and detects `A -> B -> A -> B` oscillating cycles, transitioning cleanly to `RunPhase.FAILED` and emitting `agent.failed` SSE.
   - **Approval Checkpointing:** Dangerous or write-requiring tools check `approval_callback` / `requires_approval`, persisting `ApprovalRequestAction` responses into conversation state.
   - **Zero-Change Exit Guard:** When `ExecutionMode.AGENT` exhausts `max_iterations` with `require_target_modification=True` and zero observed mutations, `AgentController` marks the run `RunPhase.FAILED` and emits `agent.failed`.

---

## 6. Execution Modes & Explicit Plan-to-Agent Handoff

```mermaid
stateDiagram-v2
    [*] --> ASK: "READ_ONLY tools only"
    [*] --> PLAN: "READ_ONLY + proposed_plan"
    PLAN --> PLAN_APPROVED: "POST /api/sessions/{sid}/plan/approve OR approve_plan=True"
    PLAN_APPROVED --> AGENT: "Explicit User Trigger"
    [*] --> AGENT: "Snapshot Created + All 17 Tools"
    ASK --> COMPLETED: "Final synthesis even on iteration cap"
    AGENT --> AWAITING_APPROVAL: "Pause / Snapshot Staged"
    AWAITING_APPROVAL --> COMPLETED: "Apply or Discard Snapshot"
```

- **ASK Mode (`ExecutionMode.ASK`):** Strictly read-only (`read_only` metadata permission). If `max_iterations` expires after tool inspection, `_synthesize_observations()` generates a tool-disabled synthesis answer strictly from collected file observations instead of returning generic status boilerplate.
- **PLAN Mode (`ExecutionMode.PLAN`):** Read-only analysis generating `WorkingMemory.proposed_plan` with `plan_approved=False`. During remediation (`AUD-16`), auto-approval was removed: transitioning from Plan to Agent requires explicit user action via `POST /api/sessions/{session_id}/plan/approve` or `TaskRequest.approve_plan=True`.
- **AGENT Mode (`ExecutionMode.AGENT`):** Executes controlled writes against the staging snapshot, validates via Docker `run_pytest` / `run_python_compile`, and retains changes in staging until `Approve & Apply` (Dashboard) or `/apply` / `--apply` (CLI).

---

## 7. Multi-Provider Gateway, Failover & Circuit Breaking

`ModelGateway` (`src/torq_code/gateway/model_gateway.py`) guarantees vendor-agnostic execution:
- **Canonical Models (`ModelRegistry`):** Clones `ModelSpec` instances on read (`get_all_models()`) preventing global registry mutation.
- **Dual Groq Credential Isolation (`resolve_groq_credential`):** `GROQ_API_KEY` serves `openai/gpt-oss-120b`; `GROQ_QWEN_API_KEY` is scoped exclusively to Groq Qwen IDs (`qwen/qwen3.8-27b`) and never blocks local Ollama `qwen2.5-coder:7b`.
- **Privacy & Egress Enforcement:** Blocks cloud calls if `allow_cloud_inference=False` and blocks cloud calls containing workspace snippets when `allow_cloud_code_context=False`.
- **Error Taxonomy (`ErrorClassifier`) & Safety Refusal Integrity:**
  - `ProviderSafetyRefusalError` -> `ErrorAction.SURFACE` (raises unconditionally even in cascade mode — `AUD-08`).
  - `ProviderAuthError` / `ProviderUnavailableError` -> `ErrorAction.SKIP`.
  - `ProviderQuotaError` -> `ErrorAction.FAILOVER` (or bounded short `RETRY` up to `<=15s`; daily lockouts raise immediately).
  - `ProviderTransientError` / `ProviderResponseError` -> bounded `RETRY` honoring `classified.max_retries` (`<=3`), then failover.
- **Thread-Safe `CircuitBreaker`:** Protected by `threading.RLock()` across `CLOSED -> OPEN -> HALF_OPEN`, using `try_acquire()` so at most one concurrent probe executes in `HALF_OPEN` state (`AUD-15`).
- **Gemini Fast Quota Detection (M9 Discovery):** Configured `google.genai.types.HttpOptions(retry_options=HttpRetryOptions(attempts=1))` and parsed explicit `retryDelay` / `XhYmZs` strings in `_classify_and_raise()`, cutting `429` failover latency from `>40s` timeouts down to **`2.6s–3.4s`**.
- **Bounded Telemetry State:** Per-run sticky routing `_run_sticky` (`<=200` runs FIFO) and `_switch_events` (`<=100` entries FIFO) avoid unbounded heap growth.

---

## 8. Tool Ecosystem & Schema Validation

`create_default_registry()` registers **17 tools** across 3 modules, all validated by `ToolRegistry.validate_arguments()` against JSON Schema types, unknown keys, required fields, `asyncio.wait_for()` timeout overrides (`settings.tool_timeout_seconds`), and bounded byte truncation (`settings.max_tool_result_bytes`):

- **Read-Only (`6`):** `list_files`, `get_project_structure`, `read_file`, `search_in_files`, `search_files`, `search_code`.
- **Controlled Write (`6`):** `create_file`, `write_file` (approval required), `edit_file` (approval required), `apply_patch` (approval required), `rename_file` (approval required), `create_directory`.
- **Dangerous (`3`, all `requires_approval=True`):** `delete_file`, `delete_directory`, `delete_directory_recursive` (scans nested trees for protected secrets/junctions before deletion).
- **Docker Validation (`2`):** `run_pytest` (blocks `-`/flag injection and path traversal), `run_python_compile` (blocks `-`/flag injection).

---

## 9. Filesystem Security, Symlink/Junction Confinement & Snapshot Engine

```mermaid
sequenceDiagram
    participant Tool as "Mutation Tool"
    participant Guard as "resolve_safe_path / validate_workspace_access"
    participant Snap as "WorkspaceSnapshotManager (.torq/snapshots)"
    participant Host as "Real User Workspace"
    Tool->>Guard: "Check path (.. / drive / ADS / junction / secret)"
    Guard-->>Tool: "Allowed canonical relative path"
    Tool->>Snap: "Mutate staged file inside snapshot_dir"
    Note over Snap: "Manifest v2 (.torq_meta/manifest.json) tracks baseline files & dirs"
    User->>Snap: "Approve & Apply"
    Snap->>Host: "Write modified files + delete only manifest-tracked removals"
```

- **Windows Reparse & Link Controls (`workspace/__init__.py`):** `is_symlink_or_junction()` checks both `Path.is_symlink()` and `os.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT`. `SearchInFilesTool`, `SearchFilesTool`, `/api/search`, `create_workspace_snapshot()`, and sandbox `calculate_snapshot_diff()` enforce `followlinks=False`, containment checks, and 256 KB–512 KB file size caps.
- **Secret Filtering:** Blocks `.env`, `.env.*` (normalizing Windows trailing spaces/dots), `.pem`, `.key`, `.ssh/`, `.aws/`, `.kube/`, etc.
- **TaskConstraints Guardrail (`constraints.py`):** Excludes negatively-protected files (`"do not modify notes.md or legacy.py"`), preserves Windows case-insensitive matching via forward-slash `"/" not in ref` ordering before `os.path.normcase()`, and enforces exact relative-path equality on `create_file` when `allow_file_creation=False`.
- **Manifest v2 Snapshots (`snapshot.py`):** Records copied baseline `files` and `dirs` so files larger than 10 MB, excluded trees, and concurrent user files created during an Agent run are **never** treated as deleted on `get_pending_changes()` or removed during `apply_snapshot()`.

---

## 10. Hardened Ephemeral Docker Sandbox

`DockerSandboxManager` (`src/torq_code/execution/sandbox.py`) executes untrusted validation commands inside ephemeral `torq-sandbox:latest` containers (built from packaged `src/torq_code/execution/sandbox.Dockerfile`):
- Container security flags: `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--user 1000:1000`, `--network none`, `--tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777`, `--memory`, `--memory-swap`, `--cpus`, `--pids-limit`, `--label torq.sandbox=true`, `stdin=asyncio.subprocess.DEVNULL` (no `-i` hang).
- Sets `-e PYTHONPATH=/workspace`, bounded stream reads (`256 KB`), distinguishes `oom_killed = (not timed_out) and exit_code == 137`, removes containers under `asyncio.shield`, and exposes `DockerHealthManager.cleanup_orphan_containers()`.

---

## 11. State, Checkpointing & SQLite Persistence

- **SQLite Session Store (`ui/session_store.py`):** Context-managed `closing()` connections (preventing Windows `PermissionError` handle leaks), SQLite `WAL` journal + `busy_timeout=5000`, `BEGIN IMMEDIATE` schema migrations, automatic corrupt database `.bak` quarantine and rebuild, and regex-based `scrub_secrets()` (`ghp_`, `github_pat_`, `gho_`, `ghu_`, `ghs_`, `sk-ant-`, `AKIA`, `Bearer`, OpenAI/Groq/Google tokens, PEM keys) applied before persisting sessions, checkpoints, `RunState`, plans, `knowledge_base.json`, and `projects.json` (written via atomic `.tmp` + `.replace()`).
- **Resumable Checkpoints (`agent/checkpoint.py`):** Persists `iteration`, `messages`, `working_memory`, `checklist_tracker`, `repair_attempts`, and `events` atomically under safe identifier validation (`validate_safe_identifier()`).
- **Dashboard Restart Recovery (`ui/app.py`):** Restores `last_paused_run_id` across server restarts when matching checkpoint and snapshot exist on disk.

---

## 12. Web Dashboard Architecture, Offline Assets & UI Hardening

- **100% Offline Frontend (`ui/static/vendor/`):** All 5 external CDN links (`AUD-11`) were replaced with local compiled `tailwind.min.css`, `purify.min.js`, `marked.min.js`, `highlight.min.js`, `github-dark.min.css`, and FontAwesome CSS/webfonts. Zero HTTP errors or external CDN requests occur.
- **XSS & HTTP Security (`AUD-01`, `AUD-02`, `AUD-03`, `AUD-12`):** `DOMPurify.sanitize()` wraps `marked.parse()`, all card fields (`changed_files`, `run_id`, `mode`, `working_memory`) are HTML-escaped, dynamic buttons use DOM `addEventListener`, and responses include `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: no-referrer`. `/api/ide/open` launches IDE executables directly without `cmd.exe /c`; `/api/branch/switch` validates branch syntax via `git check-ref-format --branch` and passes `-c core.hooksPath=<devnull>`.
- **Auth & Concurrency:** Host header middleware permits IPv4/hostname/bracketed `[::1]` localhost origins; sensitive GET & mutation APIs require `X-TORQ-Token`, `Bearer` header, `?token=`, or `HttpOnly; SameSite=Strict` cookie; concurrent `/api/task` execution returns `409 Conflict`; `/api/workspace/children` blocks excluded metadata directories (`.torq`, `.git`, `.venv`).
- **Automated Readiness, Cloud Restoration & UI Verification (`test_phase1_to_3_cloud_ollama_ui.py`):** Per-provider `sync_settings()`, truthful cached readiness (`Configured`, `Reachable`, `Rate Limited`, `Quota Exhausted`, `Invalid Credentials`, `Model Unavailable`), Win32 `CREATE_NO_WINDOW` + `STARTUPINFO(SW_HIDE)` process flags across `process.py`, `_pick_directory_native`, `sandbox.py`, and `OllamaRuntimeManager`, and zero env-var/URL leakage in the Model Selector UI.

---

## 13. Security Audit Remediation Summary (`AUD-01` – `AUD-21`)

All P0 (`AUD-01`–`AUD-09`), P1 (`AUD-10`–`AUD-18`), and P2/P3 (`AUD-19`–`AUD-21`) audit items were systematically addressed with individual regression tests in `test_p0_aud01_to_aud09_regressions.py`, `test_p1_aud10_to_aud18_regressions.py`, `test_milestones_5_to_8_hardening.py`, and `test_m9_live_discoveries.py`. Full item-by-item verification statuses (`FIXED` / `PARTIALLY FIXED`) are recorded in [TORQ_CODE_V0.2.0_FINAL_AUDIT.md](reports/TORQ_CODE_V0.2.0_FINAL_AUDIT.md).

---

## 14. Experimental Verification & Live Performance Results

### 14.1 Automated Test Suite & Tool Inventory
- **`pytest tests/unit tests/integration -v --tb=short`:** **`289 passed`** (`0` failed, `0` skipped), including `7/7` live Docker sandbox E2E integration tests and Phase 1–3 cloud/Ollama/UI regression tests.
- **Tool Registry Live Sweep:** All **`17/17`** registered tools succeeded in isolated temp workspace tests; `ToolPermissionError` unapproved delete and `.env` read blocks verified negatively.

### 14.2 Live Multi-Provider Probes (Redacted Secrets)
- **`groq / openai/gpt-oss-120b`:** Responded live (`1304ms`, `text='TORQ ONLINE'`, `149` tokens); hit free-tier `8000 TPM` / `200000 TPD` limits during sustained multi-turn runs, cleanly failing over.
- **`groq / qwen/qwen3.8-27b`:** Responded live (`651ms`, `text='TORQ ONLINE'`); triggered occasional strict XML tool-call `400` or `7000 ITPM`/`1000 OTPM` limits under full 17-tool schemas.
- **`ollama / qwen2.5-coder:7b`:** Responded live locally (`14579ms` cold model load, `2–8s` warm turns) and drove full multi-turn coding & tool loops with zero network egress.
- **`gemini / gemini-3.8-flash`:** Host free-tier quota (`20 req/day`) exhausted (`429 RESOURCE_EXHAUSTED`); verified live fail-fast classification in `2618ms` and automatic cascade in **`3425ms`** to Groq and **`8555ms`** to Ollama.

### 14.3 Live End-to-End Demonstrations (`10/10` Passed)
1. **Demo 1 (`1_basic_coding_agent`, `155.1s`):** `ollama/qwen2.5-coder:7b` generated `math_utils/__init__.py`, `math_utils/stats.py`, and `tests/test_stats.py` and passed Docker `run_pytest`.
2. **Demo 2 (`2_web_app_creation`, `160.9s`):** Generated standalone `index.html`, `styles.css`, and `app.js` Countdown Timer app (`6` iterations, completion guardrail exercised).
3. **Demo 3 (`3_modify_without_breaking`, `57.6s`):** Updated `core.py` and `test_core.py` via Docker `pytest` while keeping `notes.md` and `legacy.py` SHA-256 identical with 0 extra files.
4. **Demo 4 (`4_bug_diagnosis_repair_loop`, `21.7s`):** Initial Docker `pytest` failed on `invoice.py`; failover completed fix + passing Docker re-test in `4` iterations.
5. **Demo 5 (`5_plan_explicit_approval_handoff`, `61.0s`):** `PLAN` generated `proposed_plan` (`plan_approved=False`, 0 mutations on `greeter.py`); `POST /api/sessions/session-1/plan/approve` transitioned `plan_approved=True` (HTTP `200`).
6. **Demo 6 (`6_tool_error_recovery`, `37.4s`):** Encountered intentional `missing_helper.py` read failure (`1` failure recorded), located `src/real_helper.py`, recovered `'FOUND_IT'`.
7. **Demo 7 (`7_provider_failover_and_local_ollama_context`, `8.6s`):** Preserved context token `'ALPHA-99'` across live failover switch.
8. **Demo 8 (`8_sqlite_and_snapshot_restart_persistence`, `0.2s`):** Recreated FastAPI app verified persisted custom session and restored `last_paused_run_id='run_demo8_pause'`.
9. **Demo 9 (`9_docker_sandbox_isolation_and_cleanup`, `1.9s`):** Verified `--network none` failure (`exit_code=1`), host file SHA-256 immutability, container diff capture, and orphan cleanup.
10. **Demo 10 (Live Web Dashboard UI + Headless Browser):** Verified `http://127.0.0.1:8765` live (`0` console errors, `0` 4xx/5xx asset failures), workspace file modal, Settings/Docker readiness, Agent edit of `sample.py`, `Approve & Apply` persistence, and captured [demo10_live_dashboard.png](reports/evidence/demo10_live_dashboard.png).

### 14.4 Clean Packaging & Tooling Verification
- `python -m compileall -q src tests`: Exit `0`; `python -m pip check`: `No broken requirements found.`
- Built `torq_code-0.1.0-py3-none-any.whl` and verified inside an isolated `python -m venv` that `sandbox.Dockerfile`, `.env.example`, vendored UI assets, `torq init` (creating `.env`), and `torq doctor` (Exit `0`) all operate cleanly.
- **Environment Limitation:** `ruff`, `mypy`, and `pip-audit` were not pre-installed in the host Python environment (`pip check` and `compileall` ran locally; CI workflow updated to verify build/compile/JS/tests).

---

## 15. Known Limitations & Scope Boundary

- **Cloud Free-Tier Rate Limits:** Groq free tier (`7000 ITPM` / `8000 TPM` / `200000 TPD`) and Gemini free tier (`20 RPD`) constrain multi-turn cloud loops using full 17-tool schemas (~3–5K tokens/turn), making local `ollama` essential for sustained autonomous runs without paid tiers.
- **Static Analyzer Availability:** `ruff`, `mypy`, and `pip-audit` were not installed locally on the Windows host (`AUD-20` documented honestly rather than simulated).
- **Project 1 Boundary:** Multi-agent orchestration and IDE workspace features (`TORQ STUDIO` / Project 2) are intentionally out of scope.
