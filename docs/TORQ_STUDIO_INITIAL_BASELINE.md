# TORQ STUDIO — Initial Project Baseline

**Document Status:** Phase 0 Baseline Initialization  
**Workspace Root:** `E:\Aiver\TORQ STUDIO`  
**Inherited Baseline Origin:** `E:\Aiver\TORQ CODE` (branch `feature/v0.2.0-remediation`, commit `8886e2e898f153412b554d7fad437101a070fccc`)

> **Baseline Provenance Notice:** Every capability, module, configuration, and verification property documented in Sections 1 through 8 represents **inherited baseline functionality duplicated verbatim from TORQ CODE (Project 1)**. No new TORQ STUDIO features have been implemented yet, and existing package/module names (`src/torq_code/`) remain unmodified at initialization. Section 9 outlines initial architectural tracks reserved for independent TORQ STUDIO development.

---

## 1. Inherited System Architecture

TORQ STUDIO starts from TORQ CODE's single-agent, seven-layer runtime architecture located under `src/torq_code/`:

| Subpackage | Inherited Responsibility | Key Modules |
| :--- | :--- | :--- |
| `src/torq_code/agent/` | Autonomous 9-stage loop orchestration, structured JSON action parsing, immutable `TaskConstraints`, `WorkingMemory`, atomic crash checkpoints, checklist state, SSE telemetry | `controller.py`, `action_protocol.py`, `constraints.py`, `memory.py`, `checkpoint.py`, `state.py`, `events.py`, `checklist.py` |
| `src/torq_code/gateway/` | Provider-neutral request/response contracts, canonical 4-model registry, `RLock`-guarded `CircuitBreaker`, `ErrorClassifier`, failover & sticky routing | `model_gateway.py`, `model_registry.py`, `circuit_breaker.py`, `error_classifier.py`, `contracts.py` |
| `src/torq_code/providers/` | Cloud & local inference adapters and background Ollama daemon manager | `base.py`, `groq_provider.py`, `gemini_provider.py`, `ollama_provider.py`, `ollama_runtime.py` |
| `src/torq_code/tools/` | Central `ToolRegistry`, JSON Schema parameter enforcement, per-tool timeouts, output capping, and 17 registered tools | `registry.py`, `filesystem.py`, `mutations.py`, `testing.py` |
| `src/torq_code/execution/` | Ephemeral Docker sandbox runner, engine health/orphan cleanup, Win32 hidden subprocess helpers, container image definition | `sandbox.py`, `docker_manager.py`, `process.py`, `contracts.py`, `sandbox.Dockerfile` |
| `src/torq_code/workspace/` | Canonical path confinement, symlink/NTFS junction & secret exclusion, Manifest v2 staging snapshots, Watchdog live tree watcher | `__init__.py`, `snapshot.py`, `watcher.py` |
| `src/torq_code/ui/` | Localhost-bound FastAPI + SSE server, SQLite WAL session persistence, vendored offline web dashboard | `app.py`, `session_store.py`, `index.html`, `static/vendor/*` |
| `src/torq_code/cli/` | Typer CLI command interface (`torq`) | `__init__.py`, `app.py` |
| `src/torq_code/config/` | Typed Pydantic v2 settings and packaged `.env.example` template | `__init__.py`, `settings.py`, `.env.example` |

---

## 2. Current Technology Stack

As defined in `pyproject.toml` (`name = "torq-code"`, `version = "0.1.0"`, `requires-python = ">=3.11"`):

- **Core Runtime & Configuration:** Python (`>=3.11`), `pydantic`, `pydantic-settings`, `python-dotenv`, `structlog`, `hatchling` build backend.
- **API & CLI Surfaces:** `fastapi`, `uvicorn`, `typer`, `rich`, Server-Sent Events (`StreamingResponse`), vendored offline frontend libraries under `src/torq_code/ui/static/vendor/` (Tailwind CSS, DOMPurify, Marked, Highlight.js, FontAwesome).
- **LLM Integrations:** `groq` Python SDK, `google-genai` SDK, `httpx` async client for local Ollama HTTP communication.
- **Sandboxing & Filesystem Observation:** `docker` Python SDK, `watchdog` filesystem observer, built-in `sqlite3` (Write-Ahead Logging mode).
- **Development & Verification Tooling:** `pytest`, `pytest-asyncio`, `respx`, `ruff`, `mypy` (configured in `pyproject.toml`), and GitHub Actions workflow `.github/workflows/ci.yml`.

---

## 3. Existing Agent Capabilities

The inherited `AgentController` implements a deterministic execution lifecycle (**Understand → Reason → Plan → Select Tools → Execute → Observe → Correct → Validate → Deliver**) across three operating modes:

- **ASK Mode:** Strictly read-only inspection (`6` read-only tools), preserving working memory goals without workspace mutations and synthesizing grounded final answers if iteration limits expire.
- **PLAN Mode:** Strictly read-only inspection (`6` read-only tools) producing a `proposed_plan` with `plan_approved=False` and an explicit `/plan/approve` transition before Agent execution.
- **AGENT Mode:** Full 17-tool access isolated inside per-run workspace staging snapshots with zero-change exit prevention, `TaskConstraints` enforcement (target files, negative exclusions, read-only attachments), oscillation/cycle detection (`A → B → A → B`), and repair loops driven by tool observations.
- **Recovery & Resumability:** `RunCheckpointManager` persists atomic JSON checkpoints and `WorkingMemory` across server restarts for `"continue"` / `"resume"` recovery.

---

## 4. Existing Tool System

`create_default_registry()` provides **17 typed tools** governed by permission tier, mode filter, constraint guard, JSON Schema parameter validation, `asyncio.wait_for()` timeout enforcement, and `51,200`-byte default output truncation:

- **Read-Only (`6`):** `list_files`, `get_project_structure`, `read_file`, `search_in_files`, `search_files`, `search_code` (`60s` timeout, no approval required).
- **Controlled Write (`6`):** `create_file`, `create_directory`, plus approval-gated `write_file`, `edit_file`, `apply_patch`, and `rename_file` (`60s` timeout).
- **Dangerous (`3`):** `delete_file`, `delete_directory`, and `delete_directory_recursive` (always approval-gated, `60s` timeout).
- **Validation (`2`):** `run_python_compile` (`30s` timeout) and `run_pytest` (`90s` timeout), executed exclusively inside Docker sandboxes.

---

## 5. Existing Model Integrations

The inherited `ModelGateway` manages four canonical entries ordered across cloud and zero-egress local inference:

1. **Groq GPT-OSS 120B** (`openai/gpt-oss-120b`, credential `GROQ_API_KEY`)
2. **Groq Qwen3.8-Coder 27B** (`qwen/qwen3.8-27b`, isolated credential `GROQ_QWEN_API_KEY`)
3. **Google Gemini 3.8 Flash** (`gemini-3.8-flash`, credential `GEMINI_API_KEY`, single-attempt `HttpRetryOptions(attempts=1)` for fast `429` detection)
4. **Ollama Qwen2.5-Coder 7B** (`qwen2.5-coder:7b`, local HTTP, no API key required, managed via `OllamaRuntimeManager`)

Core routing policies include privacy consent checks (`ALLOW_CLOUD_INFERENCE` and `ALLOW_CLOUD_CODE_CONTEXT`), zero-token metadata readiness probes separated from generation quota exhaustion, `ErrorClassifier` rules preserving safety refusals (`ErrorAction.SURFACE`), thread-safe `CircuitBreaker` state, and accurate fallback provenance tracking.

---

## 6. Existing Workspace Protection & Docker Execution

- **Workspace Boundaries:** Canonical path normalization rejects traversal, null bytes, Windows drive/UNC escapes, NTFS Alternate Data Streams (`:`), trailing-space/dot `.env` bypasses, symlinks (`followlinks=False`), Windows NTFS junctions (`FILE_ATTRIBUTE_REPARSE_POINT`), and sensitive files (`.env*`, `.pem`, `.key`, `.ssh/`).
- **Manifest v2 Snapshots:** Uncommitted Agent writes run under `.torq/snapshots/<run_id>` with atomic SHA-256 baseline manifests skipping binaries `>10 MB`, `.git/`, `.venv/`, and `.torq/` while preventing false deletion of uncopied binaries or concurrent user additions upon `Approve & Apply` or `Discard`.
- **Docker Sandbox Isolation:** Validation runs invoke ephemeral `torq-sandbox:latest` containers with `--read-only`, `--network none`, `--user 1000:1000`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--memory 512m`, `--cpus 1.5`, `--pids-limit 100`, `--tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m`, bounded output capture, `asyncio.shield` cleanup, and OOM (`exit_code == 137`) detection.

---

## 7. Existing Dashboard & CLI Capabilities

- **Web Dashboard:** Localhost FastAPI server (`src/torq_code/ui/app.py`) backed by SQLite WAL storage (`session_store.py`), multi-project switching, workspace file explorer with live Watchdog sync, Ask/Plan/Agent selector, clean model selector, Configuration & Health modal, SSE execution traces, and snapshot diff review (`Approve & Apply` / `Discard`).
- **Developer CLI:** `torq` entrypoint supporting `doctor`, `config`, `init`, `run`, `ask`, `plan`, `chat`, and `ui`.
- **Windows Console Suppression:** Shared subprocess helpers (`process.py`) enforce `CREATE_NO_WINDOW` and hidden `STARTUPINFO` for background CLI tools and local `ollama serve` daemons.

---

## 8. Existing Security Mechanisms

Inherited defenses verified across TORQ CODE's unit and integration suites include:

- Localhost origin enforcement paired with cryptographic session token and `HttpOnly; SameSite=Strict` cookie authentication, plus defensive response headers (`nosniff`, `DENY`, `no-referrer`).
- Offline vendored UI dependencies paired with `DOMPurify` sanitization and `addEventListener()` handlers to eliminate script-injection surfaces.
- Direct process invocation without shell expansion (`cmd.exe /c`), `git check-ref-format --branch` validation, hook isolation (`-c core.hooksPath=<devnull>`), and identifier sanitization (`validate_safe_identifier()`).
- Recursive regex secret scrubbing prior to SQLite, checkpoint, or ledger persistence.

---

## 9. Initial Scope for Independent TORQ STUDIO Architecture & Development

As TORQ STUDIO evolves into an independent Project 2 system beyond Project 1's single-agent coding runtime, architectural work will focus on the following clean separation tracks (not yet implemented at this baseline stage):

1. **Identity, Packaging & Namespace Evolution:** Decouple package metadata (`torq-studio` version lifecycle), CLI entrypoints, runtime state directories, and container image tags from `torq-code` only when Studio architecture refactoring begins.
2. **Multi-Agent / Studio Orchestration Architecture:** Design structured studio workflows, specialized agent roles, shared task/context coordination, and richer artifact previews beyond Project 1's single-controller loop.
3. **Incremental Token Streaming & Context Compaction:** Implement provider-neutral async delta streaming and AST-aware repository indexing / context compaction (noted as deferred limitations in TORQ CODE v0.2.0).
4. **Expanded Multi-Language Sandbox & Toolchain Profiles:** Extend `sandbox.Dockerfile` and validation tools beyond Python syntax checks and `pytest` to support broader full-stack project runtimes with pinned digests and lockfiles.
5. **Independent Studio QA & Evaluation Benchmarks:** Build dedicated regression, orchestration, and end-to-end verification harnesses inside `TORQ STUDIO` independent of the frozen `TORQ CODE` submission baseline.
