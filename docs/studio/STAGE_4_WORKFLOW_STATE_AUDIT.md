# TORQ STUDIO — Stage 4 Workflow State & Telemetry Audit (`wf-sdlc-4d9af29135`)

## 1. Preserved Invariants Verified After Reconciliation

| Entity | Identifier | Verified State | Notes |
| --- | --- | --- | --- |
| Project | `proj-d250662b2a` | `Campus Study Planner` | Workspace `E:\Aiver\TORQ-E2E-STUDY-PLANNER` intact |
| Stage 1 (`requirements_analysis`) | `art-c502ba91e6` v1 | `succeeded` / `approved` | Untouched |
| Stage 2 (`solution_architecture`) | `art-0852458b7d` v1 | `succeeded` / `approved` | Untouched |
| Stage 3 (`engineering_planning`) | `art-3c2352fd49` v1 | `succeeded` / `approved` | Untouched |
| Stage 4 (`implementation`) | `implementation` | `failed` | `retry_count=3`, `manual_retry_count=1` preserved; NOT auto-retried |
| Stages 5–12 | `code_review` .. `final_delivery` | `blocked` | Ready to unblock on explicit user manual recovery |
| Work Item 1 | `wi-task-001-a5e2b2` | `succeeded` (`exec-70ebfb52c603`) | Output skeleton files preserved on disk |
| Work Item 2 | `wi-task-002-97381a` | `failed` | Unvalidated partial files cleanly rolled back via `snap_TASK-002_1c559782` (`rbk-66d758169b`) |
| Work Items 3–10 | `wi-task-003-9dedf2` .. `wi-task-010-d7a9f7` | `blocked` | Preserved |

## 2. Reconciled Execution History (`agent_executions` — Stage 4)

All Stage 4 executions now carry terminal states (zero orphaned `running` rows):

| Execution ID | Work Item | Final Status | Requested Route | Actual Route | Duration (ms) | Root Outcome |
| --- | --- | --- | --- | --- | --- | --- |
| `exec-d4af9414f78d` | `wi-task-001-a5e2b2` | `cancelled` (reconciled) | `groq` / `qwen/qwen3.8-27b` | `None` (pre-completion cancel) | `600,023.88` | Pytest errored on `pyproject.toml` (`\\n`), ruff missing in sandbox; 600s timeout cancelled correction loop |
| `exec-f441784c4fc7` | `wi-task-001-a5e2b2` | `authorization_failed` | `groq` / `qwen/qwen3.8-27b` | `groq` / `openai/gpt-oss-20b` | `217,027.88` | Legacy `Command timeout 300s exceeds policy limit 120s` |
| `exec-54d2e8d27016` | `wi-task-001-a5e2b2` | `timed_out` | `groq` / `qwen/qwen3.8-27b` | `ollama` / `qwen2.5-coder:7b` | `190,049.31` | Provider exhaustion (Ollama 180s request timeout before Stage 3/4 timeout alignment) |
| `exec-86de31804dd1` | `wi-task-001-a5e2b2` | `timed_out` | `groq` / `qwen/qwen3.8-27b` | `ollama` / `qwen2.5-coder:7b` | `190,128.80` | Provider exhaustion |
| `exec-70ebfb52c603` | `wi-task-001-a5e2b2` | `succeeded` | `groq` / `qwen/qwen3.8-27b` | `ollama` / `Qwen2.5-Coder:7B` | `304,592.28` | Gemini 429 -> Ollama 200; passed after `no_changes_needed=true` (prior to precheck hardening) |
| `exec-d052875053b4` | `wi-task-002-97381a` | `cancelled` (reconciled) | `groq` / `qwen/qwen3.8-27b` | `None` (pre-completion cancel) | `600,022.38` | `pytest -v tests/test_database.py` exited `4` due to `pyproject.toml` syntax; worker hit 600s cutoff during correction |

## 3. Reconciled Workspace State (`E:\Aiver\TORQ-E2E-STUDY-PLANNER`)

- Snapshot `snap_TASK-002_1c559782` rolled back cleanly (`rbk-66d758169b`, `succeeded=True`, `conflict_files=[]`):
  - **Restored:** `app/repositories/__init__.py` (to baseline empty SHA-256).
  - **Removed:** unvalidated partial `app/repositories/schema.sql`, `app/repositories/database.py`, and `tests/test_database.py`.
- Workflow `failure_reason` updated from misleading `"parallel implementation failed"` to:
  `"Sequential implementation cancelled/timed out on TASK-002 after pyproject.toml TOML syntax error blocked pytest validation."`
