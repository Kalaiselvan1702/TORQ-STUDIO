# TORQ STUDIO — Local-First Agentic Software Factory

**TORQ STUDIO** (AIVER Mentorship Programme — Project 2) extends the single-agent coding foundation inherited from TORQ CODE into a modular, human-governed **Agentic Software Factory**.

> **Current Implementation Status (Phase 1 — Foundation & Identity):**  
> Phase 0 (Foundation Audit & Safe Cleanup) and Phase 1 (Application Identity, `torq_studio` Package Foundation, Studio Configuration, CLI Entrypoints, and Storage Path Foundation) are implemented.  
> **Transparency Note:** The multi-agent runtime (`BaseAgent`, `AgentRegistry`), `FactoryOrchestrator`, SQLite workflow/artifact schema (`~/.torq/studio.db`), the 8 specialist SDLC agents, controlled parallelism, and the Factory Workbench UI views are **planned for Phases 2–9** and are **not yet implemented**. All inherited single-agent capabilities (`Ask` / `Plan` / `Agent` modes, multi-provider gateway, Docker sandbox, snapshot staging, and Web Dashboard) are live and operational.

---

## Project 2 Objective & Vision

TORQ STUDIO coordinates specialized AI agents through a deterministic orchestration framework to move software projects (both greenfield briefs and existing repositories) across the Software Development Lifecycle:

1. **Requirements Analysis** (`RequirementsAnalystAgent` — planned Phase 4)
2. **Solution Architecture** (`SolutionArchitectAgent` — planned Phase 4)
3. **Engineering Planning** (`EngineeringPlannerAgent` — planned Phase 4)
4. **Software Development** (`DeveloperAgent` — planned Phase 5)
5. **Code Review** (`CodeReviewerAgent` — planned Phase 6)
6. **Quality Assurance & Testing** (`QAEngineerAgent` — planned Phase 6)
7. **Debugging & Defect Resolution** (`DebuggerAgent` — planned Phase 6)
8. **Documentation & Final Delivery** (`DocumentationAgent` — planned Phases 6–7)

Agents will collaborate via structured, versioned artifacts and human-in-the-loop approval gates rather than unrestricted chat history sharing.

---

## Current Architecture & Package Layout

TORQ STUDIO uses a dual-package modular monolith layout inside `src/`:

| Package | Status | Responsibility |
|---|---|---|
| `src/torq_studio/` | **Active (Phase 1)** | Studio package identity (`__init__.py`), typed `StudioSettings` & validated storage paths (`config.py`), structured `StudioError` hierarchy (`errors.py`), secret-redacting logging (`logging.py`), and `torq-studio` CLI (`cli.py`). |
| `src/torq_code/` | **Active (Inherited Infrastructure)** | `ModelGateway` & `ModelRegistry` (`gateway/`), Gemini/Groq/Ollama providers (`providers/`), 17-tool `ToolRegistry` (`tools/`), ephemeral `DockerSandboxManager` (`execution/`), path confinement & Manifest v2 snapshots (`workspace/`), FastAPI + SSE dashboard (`ui/`), legacy `AgentController` (`agent/`), and `torq` compatibility CLI (`cli/`). |

### Planned Storage Separation
- **Inherited Session DB:** `~/.torq/sessions.db` (single-agent chat history)
- **Studio Factory DB (path configured; schema in Phase 3):** `~/.torq/studio.db`
- **Workspace Exported Artifacts (path validated; writers in Phases 3–7):** `<workspace>/.torq/artifacts/<workflow_id>/`

---

## Technology Stack

- **Runtime & Configuration:** Python `>=3.11` (verified on `3.13.12`), Pydantic v2, `pydantic-settings`, `python-dotenv`, `structlog` / stdlib logging, Hatchling.
- **API & UI:** FastAPI, Uvicorn, Server-Sent Events (SSE), Typer, Rich, and vendored offline UI assets (Tailwind CSS, DOMPurify, Marked, Highlight.js, FontAwesome).
- **Inference Gateways:** Google Gemini (`google-genai`), Groq (`groq`), and local zero-egress Ollama (`httpx` + `OllamaRuntimeManager`).
- **Isolation & Testing:** Docker (`torq-sandbox:latest`), SQLite WAL mode, `watchdog`, `pytest`, `pytest-asyncio`, `respx`, `ruff`, `mypy`.

---

## Setup & Local Development

### Prerequisites
- Python `>=3.11`
- Docker Desktop / Engine (required for isolated `run_pytest` and `run_python_compile` sandbox validation)
- Node.js (optional, for frontend JS syntax check `node --check`)
- Ollama (optional, for offline local inference)

### Installation

```powershell
# 1. Create and activate virtual environment
python -m venv .venv
.\.venv\Scripts\activate

# 2. Install TORQ STUDIO in editable mode with dev dependencies
pip install -e ".[dev]"

# 3. Verify Studio CLI and environment readiness
torq-studio --version
torq-studio doctor
```

Legacy single-agent CLI compatibility (`torq --help`, `torq run`, `torq ask`, `torq plan`, `torq chat`, `torq ui`) remains fully functional during the migration.

### Environment Configuration

Copy `.env.example` to `.env` in your project or workspace root (`torq-studio init <path>`). All cloud inference flags default to secure local-only values:

```env
ALLOW_CLOUD_INFERENCE=false
ALLOW_CLOUD_CODE_CONTEXT=false
ALLOW_PAID_PROVIDERS=false
MAX_CONCURRENT_DEVELOPERS=1
```

API keys (`GEMINI_API_KEY`, `GROQ_API_KEY`, `GROQ_QWEN_API_KEY`) stay strictly backend-side, are marked `repr=False`, are masked in `config` / `/api/status`, and are scrubbed before persistence or logging.

---

## Running Dashboard & Tests

```powershell
# Launch the TORQ STUDIO Web Dashboard
torq-studio ui --workspace path\to\project --port 8000 --open

# Run unit & integration tests (start Docker Desktop first for E2E sandbox tests)
pytest tests/unit tests/integration -v --tb=short

# Static & packaging verification
python -m compileall -q src tests
ruff check src/torq_studio tests/unit/test_phase1_studio_foundation.py
mypy src/torq_studio
pip check
```

---

## Security Model

- **Workspace Confinement:** Canonical path checks reject `..` traversal, Windows drive/UNC/ADS escapes, symlinks, NTFS junctions, and secret files (`.env*`, `.pem`, `.key`, `.ssh/`).
- **Snapshot Isolation:** Workspace mutations run under `.torq/snapshots/<run_id>/` until explicitly approved.
- **Hardened Docker Sandbox:** Ephemeral `torq-sandbox:latest` runs with `--network none`, `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges`, UID `1000:1000`, and memory/CPU/PID limits. Host fallback execution of untrusted code is strictly blocked.
- **Dashboard Security:** Localhost origin checks, per-session cryptographic `X-TORQ-Token` & `HttpOnly; SameSite=Strict` cookies, security headers, and zero external CDNs.

---

## 11-Phase Development Roadmap

| Phase | Scope | Status |
|---|---|---|
| **0** | Foundation Audit, Project 1 Archiving, Fixtures & Baseline Fix | **Complete** |
| **1** | TORQ STUDIO Identity, `src/torq_studio/` Foundation, Packaging & CLI | **Complete** |
| **2** | Agent Runtime (`BaseAgent`, `AgentRegistry`, Permission Profiles & Contracts) | Planned |
| **3** | Factory Orchestrator, Workflow State Machine & `~/.torq/studio.db` Persistence | Planned |
| **4** | Requirements, Architecture & Planning Specialist Agents | Planned |
| **5** | Developer Agent & Safe Task-Scoped Workspace Execution | Planned |
| **6** | Code Reviewer, QA Engineer, Debugger & Documentation Agents | Planned |
| **7** | End-to-End Sequential SDLC Integration | Planned |
| **8** | Controlled Multi-Agent Parallelism & File Ownership | Planned |
| **9** | Factory Workbench UI/UX Transformation | Planned |
| **10** | Hardening, E2E Verification & Project 2 Submission | Planned |

Historical Project 1 documentation is preserved under `docs/archive/project1/`.
