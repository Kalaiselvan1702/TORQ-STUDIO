# TORQ STUDIO — Installation & Setup Guide (Windows)

This guide covers reproducible installation and verification of TORQ STUDIO (`v0.1.0`) on Windows 10/11.

---

## 1. Prerequisites

| Requirement | Supported Version / Role |
|---|---|
| **Python** | `3.11+` (`3.13.12` verified cleanly) |
| **Git** | Standard Git for Windows (`git --version`) — required for Phase 8 parallel worktree isolation |
| **Docker Desktop** | Required for isolated `torq-sandbox:latest` container tests (`--network none`, non-root) |
| **Node.js** *(optional)* | Used only if running frontend `node --check` development syntax validation |
| **Ollama** *(optional)* | Required only for offline local LLM inference (`OLLAMA_BASE_URL=http://localhost:11434`) |

---

## 2. Virtual Environment & Package Installation

### Option A — Developer / Repository Editable Install

```powershell
git clone https://github.com/Kalaiselvan1702/TORQ-STUDIO.git
cd TORQ-STUDIO

python -m venv .venv
.\.venv\Scripts\activate

pip install -e ".[dev]"
```

### Option B — Reproducible Wheel Build & Clean Virtual Environment Install

```powershell
pip install build
python -m build

# In a separate clean environment:
python -m venv clean_env
.\clean_env\Scripts\activate
pip install dist\torq_studio-0.1.0-py3-none-any.whl
```

---

## 3. Environment Configuration (`.env`)

Copy `.env.example` to `.env` in your repository or project folder and adjust settings as needed. Never commit `.env` (already excluded by `.gitignore`).

### Verified Environment Variables Reference

All variable names match `Settings` (`src/torq_code/config/__init__.py`) and `StudioSettings` (`src/torq_studio/config.py`):

| Variable | Type | Default | Range / Notes | Secret | Restart |
|---|---|---|---|---|---|
| `ALLOW_CLOUD_INFERENCE` | bool | `false` | Opt-in gate for Gemini/Groq API egress | No | Dynamic (`_resolve_live_settings` in UI) / App restart for CLI |
| `ALLOW_CLOUD_CODE_CONTEXT` | bool | `false` | Opt-in gate for sending workspace code context to cloud models | No | Same as above |
| `ALLOW_PAID_PROVIDERS` | bool | `false` | Free-tier safety warning guard | No | Yes |
| `MODEL_PROVIDER_ORDER` | list/csv | `groq,gemini,ollama` | Valid: `groq` (primary), `gemini` (secondary), `ollama` (local) | No | Yes |
| `GROQ_API_KEY` | str\|None | `None` | Primary Groq key (`openai/gpt-oss-120b`, masked) | **Yes** | Yes |
| `GROQ_MODEL` | str | `openai/gpt-oss-120b` | Primary Groq model ID | No | Yes |
| `GROQ_QWEN_API_KEY` | str\|None | `None` | Optional secondary Groq Qwen key (masked) | **Yes** | Yes |
| `GROQ_QWEN_MODEL` | str | `qwen/qwen3.8-27b` | Optional coding/review Groq model ID | No | Yes |
| `GEMINI_API_KEY` | str\|None | `None` | Optional Google Gemini secondary key (`repr=False`, masked) | **Yes** | Yes |
| `GEMINI_MODEL` | str | `gemini-3.8-flash` | Gemini model identifier | No | Yes |
| `GEMINI_THINKING_LEVEL` | enum | `MEDIUM` | `LOW`, `MEDIUM`, `HIGH` | No | Yes |
| `OLLAMA_BASE_URL` | str | `http://localhost:11434` | Local Ollama endpoint | No | Yes |
| `OLLAMA_MODEL` | str | `qwen2.5-coder:7b` | Local Ollama model tag | No | Yes |
| `MAX_AGENT_ITERATIONS` | int | `10` | `1 .. 100` (legacy `torq` loop) | No | Yes |
| `MAX_REPAIR_ATTEMPTS` | int | `3` | `0 .. 20` | No | Yes |
| `MODEL_REQUEST_TIMEOUT_SECONDS` | int | `180` | `5 .. 1800` seconds global per-request timeout | No | Yes |
| `GROQ_REQUEST_TIMEOUT_SECONDS` | int | `180` | `5 .. 1800` seconds Groq timeout | No | Yes |
| `GEMINI_REQUEST_TIMEOUT_SECONDS` | int | `180` | `5 .. 1800` seconds Gemini timeout | No | Yes |
| `OLLAMA_REQUEST_TIMEOUT_SECONDS` | int | `300` | `5 .. 1800` seconds Ollama local timeout | No | Yes |
| `TOOL_TIMEOUT_SECONDS` | int | `60` | `5 .. 300` seconds | No | Yes |
| `MAX_TOOL_RESULT_BYTES` | int | `51200` | `>= 1024` bytes | No | Yes |
| `MAX_FILE_READ_BYTES` | int | `102400` | `>= 1024` bytes | No | Yes |
| `STUDIO_DATA_DIR` | Path | `~/.torq` | Base Studio storage directory | No | Yes |
| `STUDIO_DB_PATH` | Path\|None | `~/.torq/studio.db` | Dedicated WAL SQLite database path | No | Yes |
| `STUDIO_LOG_DIR` | Path\|None | `~/.torq/logs` | Redacted structured JSON/text log dir | No | Yes |
| `WORKSPACE_PROJECTS_FILE` | Path\|None | `~/.torq/projects.json` | Persisted workspace UI quick-switch list | No | Yes |
| `ARTIFACT_STORAGE_RELPATH` | str | `.torq/artifacts` | Workspace-relative export path (no `..` or absolute paths) | No | Yes |
| `MAX_WORKFLOW_STEPS` | int | `150` | `1 .. 1000` | No | Yes |
| `MAX_WORKFLOW_RETRIES` | int | `3` | `0 .. 20` | No | Yes |
| `WORKFLOW_STAGE_TIMEOUT_SECONDS` | int | `1800` | `30 .. 7200` seconds stage execution cap | No | Yes |
| `AGENT_EXECUTION_TIMEOUT_SECONDS` | int | `900` | `10 .. 3600` seconds per agent invocation | No | Yes |
| `STUDIO_MAX_AGENT_ITERATIONS` | int | `25` | `1 .. 100` | No | Yes |
| `MAX_TOOL_CALLS_PER_EXECUTION` | int | `60` | `0 .. 200` | No | Yes |
| `MAX_MODEL_RETRY_ATTEMPTS` | int | `3` | `0 .. 10` per provider | No | Yes |
| `STUDIO_SCHEMA_REPAIR_ATTEMPTS` | int | `1` | `0 .. 3` structured JSON repair tries | No | Yes |
| `MAX_DEVELOPER_CORRECTION_CYCLES` | int | `2` | `0 .. 10` developer self-correction loops | No | Yes |
| `MAX_APPLIED_CHANGESETS_PER_TASK` | int | `3` | `1 .. 10` changesets per task | No | Yes |
| `ENABLE_WORKFLOW_RECOVERY` | bool | `true` | Enable interrupted workflow detection | No | Yes |
| `STUDIO_LOG_LEVEL` | str | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` | No | Yes |
| `CONCURRENCY_ENABLED` | bool | `true` | Global Phase 8 parallelism enable switch | No | Yes |
| `MAX_CONCURRENT_DEVELOPERS` | int | `2` | `1 .. 4` (`<= MAX_CONCURRENT_AGENTS`) | No | Yes |
| `MAX_CONCURRENT_AGENTS` | int | `2` | `1 .. 8` | No | Yes |
| `MAX_CONCURRENT_PER_WORKFLOW` | int | `2` | `1 .. 4` (`<= MAX_CONCURRENT_AGENTS`) | No | Yes |
| `MAX_CONCURRENT_PER_PROJECT` | int | `2` | `1 .. 4` (`<= MAX_CONCURRENT_AGENTS`) | No | Yes |
| `MAX_CONCURRENT_MODEL_REQUESTS` | int | `2` | `1 .. 8` | No | Yes |
| `MAX_CONCURRENT_SANDBOXES` | int | `2` | `1 .. 4` | No | Yes |

---

## 4. Docker Sandbox & Image Build

Start **Docker Desktop** on Windows and build the minimal hardened sandbox image:

```powershell
docker build -f docker/sandbox.Dockerfile -t torq-sandbox:latest .
```

Optional full application container image build & local check:

```powershell
docker build -f Dockerfile -t torq-studio:latest .
docker run --rm --read-only --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m --network none --cap-drop ALL --security-opt no-new-privileges torq-studio:latest doctor
```

---

## 5. Database Setup, Backup & Restore

`FactoryStore` automatically creates `~/.torq/studio.db` (or `--db <path>`) in WAL mode and upgrades any v1 schema cleanly to v2 on startup.

- **Consistent online backup (WAL-safe):** Call `FactoryStore(db_path=...).create_consistent_backup(Path("backup_studio.db"))`, which uses SQLite's online `backup()` API under lock and verifies `PRAGMA integrity_check == ok` before replacing the destination file.
- **Restore:** Stop TORQ STUDIO (`torq-studio ui`), copy the verified backup file over your target `studio.db` (removing stale `-wal`/`-shm` sidecars if present), and verify via `torq-studio doctor --db <path>`.

---

## 6. CLI Verification & Launching the Workbench

```powershell
torq-studio --version
torq-studio config
torq-studio doctor
torq-studio ui --workspace path\to\your\project --port 8000 --open
```

---

## 7. Windows Troubleshooting

- **Docker context errors (`desktop-linux` vs `default` pipe):** Ensure Docker Desktop is running; `DockerHealthManager` automatically probes contexts and falls back to `default` when active.
- **Permission denied on parallel worktree cleanup:** Close open editors/terminals holding handles under `~/.torq/worktrees/` and restart `torq-studio` (triggers `ConcurrencyRecoveryService`).
- **Missing API keys on startup:** Startup succeeds cleanly without cloud keys. Missing keys show `[UNAVAILABLE]` in `torq-studio doctor` and clear status banners in the Workbench until configured or Ollama is started.
