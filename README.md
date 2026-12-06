# TORQ CODE — Local-First Autonomous AI Coding Agent

**TORQ CODE** is a local-first, model-directed autonomous coding agent engineered for controlled software inspection, multi-step planning, constrained file editing, isolated Docker sandbox verification, and resilient multi-provider LLM inference across both cloud and offline local runtimes.

It implements the complete autonomous engineering lifecycle:

> **Understand → Reason → Plan → Select Tools → Execute → Observe → Correct → Validate → Deliver**

---

## Core Architecture

```mermaid
flowchart TB
    UI["Web Dashboard (FastAPI + SSE + Offline Vendor Assets)"] --> CTRL["AgentController"]
    CLI["Typer CLI (torq run / ask / plan / chat / ui / doctor / init)"] --> CTRL
    CTRL --> CONST["TaskConstraints & Prompt Guardrails"]
    CTRL --> MEM["WorkingMemory, SQLiteSessionStore & RunCheckpoints"]
    CTRL --> GW["ModelGateway (CircuitBreaker + ErrorClassifier + Sticky Routing)"]
    CTRL --> REG["ToolRegistry (17 Schema-Validated Tools)"]
    GW --> GROQ["GroqProvider (gpt-oss-120b, qwen3.8-27b)"]
    GW --> GEMINI["GeminiProvider (gemini-3.8-flash)"]
    GW --> OLLAMA["OllamaProvider + OllamaRuntimeManager (qwen2.5-coder:7b)"]
    REG --> FS["Workspace Boundary & Secret Filtering"]
    REG --> SNAP["WorkspaceSnapshotManager (Staging & Diffs)"]
    REG --> SBX["DockerSandboxManager (--network none, Read-Only Root, PID/Mem/CPU Caps)"]
```

---

## Package Layout (`src/torq_code/`)

| Package | Responsibility | Key Modules |
|---|---|---|
| `agent/` | Execution state machine, JSON action protocol, working memory, task constraints, checkpoints, SSE broadcaster | `controller.py`, `action_protocol.py`, `constraints.py`, `memory.py`, `checkpoint.py`, `state.py`, `events.py`, `checklist.py` |
| `gateway/` | Provider-neutral contracts, 4-model registry, circuit breaker, error taxonomy, cascade/sticky routing | `model_gateway.py`, `model_registry.py`, `circuit_breaker.py`, `error_classifier.py`, `contracts.py` |
| `providers/` | Provider adapters and local Ollama daemon lifecycle management | `groq_provider.py`, `gemini_provider.py`, `ollama_provider.py`, `ollama_runtime.py`, `base.py` |
| `tools/` | Central `ToolRegistry` and 17 permission-classified tools (`read_only`, `controlled_write`, `dangerous`, `validation`) | `registry.py`, `filesystem.py`, `mutations.py`, `testing.py` |
| `execution/` | Hardened ephemeral Docker sandbox, health/orphan cleanup, safe process launching, packaged Dockerfile | `sandbox.py`, `docker_manager.py`, `process.py`, `contracts.py`, `sandbox.Dockerfile` |
| `workspace/` | Traversal/junction/symlink confinement, secret filtering, isolated staging snapshots, watchdog watcher | `__init__.py`, `snapshot.py`, `watcher.py` |
| `ui/` | Localhost-bound FastAPI + SSE server, SQLite session store with secret scrubbing, vendored offline dashboard | `app.py`, `session_store.py`, `index.html`, `static/vendor/*` |
| `config/` | Typed Pydantic settings & `.env.example` template | `settings.py`, `__init__.py`, `.env.example` |
| `cli/` | Typer command entrypoint (`torq`) | `__init__.py`, `app.py` |

---

## Integrated Four-Model Support

| Order | Provider | Display Name | Model ID | Credential Env | Notes |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **1** | Groq | Groq GPT-OSS 120B | `openai/gpt-oss-120b` | `GROQ_API_KEY` | Primary high-throughput cloud inference with native tool calling |
| **2** | Groq | Groq Qwen 3.8 27B | `qwen/qwen3.8-27b` | `GROQ_QWEN_API_KEY` | Dual-mode reasoning (`parsed` / stripped) with dedicated credential isolation |
| **3** | Google Gemini | Gemini 3.8 Flash | `gemini-3.8-flash` | `GEMINI_API_KEY` | Fail-fast quota detection (`HttpRetryOptions(attempts=1)` + `retryDelay` parsing) |
| **4** | Ollama (Local) | Ollama Qwen2.5-Coder 7B | `qwen2.5-coder:7b` | *None (Local)* | Zero-egress offline local inference via `OllamaRuntimeManager` |

**Failover & Privacy Controls:**
- Cloud providers are gated by `ALLOW_CLOUD_INFERENCE` and `ALLOW_CLOUD_CODE_CONTEXT` (`contains_code_context` enforcement in `ModelGateway`).
- `ErrorAction.SURFACE` (`ProviderSafetyRefusalError`) never fails over across providers.
- Quota/transient outages automatically trip per-provider thread-safe `CircuitBreaker` instances (with single-probe `HALF_OPEN` acquisition) and cascade while preserving conversation history and recording `requested_provider`, `requested_model`, `provider`, `model`, `fallback_used`, and `fallback_reason`.

---

## Quickstart & Installation

### Requirements
- Python `>=3.11` (verified on Python `3.13.12` on Windows)
- Docker Desktop / Engine (for isolated `run_pytest` and `run_python_compile` verification)
- Optional: Ollama (`qwen2.5-coder:7b`) for offline local execution, Node.js (for JS syntax checks)

### Clean Installation

```bash
# 1. Create and activate a virtual environment
python -m venv .venv
.venv\Scripts\activate      # Windows PowerShell/CMD
# source .venv/bin/activate # Linux/macOS

# 2. Install TORQ CODE (or .[dev] for test tooling)
pip install -e ".[dev]"

# 3. Initialize a target project directory (.env from packaged template)
torq init path/to/your_project

# 4. Build the hardened sandbox image (or let DockerHealthManager locate packaged sandbox.Dockerfile)
docker build -t torq-sandbox:latest -f src/torq_code/execution/sandbox.Dockerfile .

# 5. Check providers, Ollama, and Docker readiness
torq doctor
```

---

## Usage (CLI & Web Dashboard)

```bash
# Launch the local web dashboard (opens browser once TCP socket is ready)
torq ui --workspace path/to/your_project --port 8000 --open

# Execute an autonomous coding task with interactive/automatic snapshot approval
torq run "Fix bug in invoice.py and verify with pytest" --workspace path/to/your_project

# Read-only architecture Q&A
torq ask "Explain how ModelGateway routes failover requests" --workspace .

# Structured implementation planning (zero workspace mutations)
torq plan "Add caching to repository layer" --workspace .

# Interactive multi-turn terminal REPL (/help, /apply, /discard, /approve)
torq chat --workspace path/to/your_project
```

---

## Security & Sandbox Protections

- **Workspace Confinement (`workspace/__init__.py`):** Canonical relative path resolution, null-byte and Windows drive/UNC/ADS blocking, `followlinks=False` traversal, NTFS junction and symlink detection (`is_symlink_or_junction()`), and secret file filtering (`.env*` including trailing space/dot normalization, `.pem`, `.key`, `.ssh/`, etc.).
- **Snapshot Staging (`workspace/snapshot.py`):** Agent mutations run against `.torq/snapshots/<run_id>/` backed by a v2 `.torq_meta/manifest.json` baseline inventory until explicitly approved (`Approve & Apply`), protecting concurrent user files and uncopied binaries (`>10MB`).
- **Docker Sandbox (`execution/sandbox.py`):** Ephemeral containers run with `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--user 1000:1000`, `--network none`, `--tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m`, `--memory`, `--memory-swap`, `--cpus`, `--pids-limit`, `stdin=DEVNULL`, `torq.sandbox=true` labels, bounded 256 KB stream capture, and `asyncio.shield` cleanup + orphan reaping.
- **Dashboard Hardening (`ui/app.py`, `ui/index.html`, `ui/session_store.py`):** Localhost origin check (IPv4 + bracketed `[::1]`), per-session cryptographic `X-TORQ-Token` & `HttpOnly; SameSite=Strict` cookie auth, security response headers (`nosniff`, `DENY`, `no-referrer`), local vendored assets (DOMPurify, Marked, Highlight.js, Tailwind CSS, FontAwesome — zero external CDNs), and SQLite WAL mode with deterministic handle closing, corrupt DB recovery, and secret scrubbing.

---

## Verification Status (`v0.2.0` Remediation Baseline)

- **Automated Unit & Integration Suite:** `289 passed` (`0` failed, `0` skipped) via `pytest tests/unit tests/integration -v --tb=short` (including `7/7` live Docker sandbox E2E tests and `test_phase1_to_3_cloud_ollama_ui.py`).
- **Cloud Inference, Windows Process Control & UI Polish:** Verified per-provider `sync_settings()` propagation, zero-token metadata probing + truthful readiness states (`Configured`, `Reachable`, `Rate Limited`, `Quota Exhausted`), elimination of silent cross-model switching and `DETACHED_PROCESS` Win32 console allocation (`CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP` + `STARTUPINFO(SW_HIDE)`), single-instance `OllamaRuntimeManager` locking, and clean Model Selector cards with zero environment-variable or URL leaks.
- **17-Tool Registry Check:** `17/17` tools executed in an isolated temp workspace plus negative checks for approval gating and `.env` read blocking.
- **Packaging & Clean Venv:** Wheel (`torq_code-0.1.0-py3-none-any.whl`) verified in a fresh virtual environment (`pip check`, `compileall`, `torq init`, `torq doctor`, packaged `sandbox.Dockerfile`, `.env.example`, and `ui/static/vendor/*` verified via `importlib.resources`).
- **Live End-to-End Demonstrations (`10/10` Passed):** Multi-file Python generation, HTML/CSS/JS app generation, constrained modification preserving unrelated files, bug diagnosis + Docker repair loop, Plan-to-Approval API handoff, tool error recovery, live provider failover (`gemini -> groq` & `gemini -> ollama`) preserving conversation context, SQLite & paused snapshot persistence across simulated restart, hardened Docker network denial & diff capture, and headless browser-driven live Uvicorn dashboard workflow (`docs/reports/evidence/demo10_live_dashboard.png`).

See [docs/PROJECT_1_TECHNICAL_REPORT.md](docs/PROJECT_1_TECHNICAL_REPORT.md) for the complete architecture, implementation log, security audit outcomes (`AUD-01`–`AUD-21`), and experimental evaluation.
