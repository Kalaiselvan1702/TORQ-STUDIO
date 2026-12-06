# TORQ STUDIO — Phase 1 Implementation Report

**Phase:** Phase 1 — Application Identity, Package Foundation & Project Configuration  
**Date:** 2026-12-06  
**Branch:** `studio/development`  
**Base Commit:** `a2a3cc0` (Phase 0 baseline)  
**Original Project 1 (`E:\Aiver\TORQ CODE`):** Verified untouched (`feature/v0.2.0-remediation` at `8886e2e`)

---

## 1. Package Design & Compatibility Boundary

Following **Decision 1**, TORQ STUDIO preserves `src/torq_code/` as the inherited infrastructure layer and establishes `src/torq_studio/` as the new Project 2 domain package:

- `src/torq_studio/__init__.py` — Exports `__app_name__ = "TORQ STUDIO"`, `__version__ = "0.1.0"`, and `__app_tagline__ = "Local-first Agentic Software Factory"` without heavy runtime imports.
- `src/torq_studio/errors.py` — Defines `StudioError(TorqError)` and typed domain exceptions: `WorkflowError`, `WorkflowTransitionError`, `DependencyResolutionError`, `AgentExecutionError`, `ArtifactValidationError`, and `ApprovalRequiredError`.
- `src/torq_studio/config.py` — Defines `StudioSettings(Settings)` inheriting all provider credentials, model order, and secure cloud-consent defaults (`allow_cloud_inference=False`, `allow_cloud_code_context=False`, `allow_paid_providers=False`). Adds Studio workflow bounds (`max_workflow_steps=50`, `max_workflow_retries=3`, `agent_execution_timeout_seconds=300`, `studio_max_agent_iterations=15`, `max_concurrent_developers=1` strictly enforced until Phase 8, `enable_workflow_recovery=True`) and validated storage path resolvers.
- `src/torq_studio/logging.py` — Implements `configure_studio_logging()`, `get_studio_logger()`, and `SecretRedactionFilter` (reusing `scrub_secrets()`) with idempotent handler registration.
- `src/torq_studio/cli.py` — Provides the `torq-studio` Typer CLI (`--version`, `--help`, `doctor`, `config`, `ui`, `init`).

No bulk package rename of `src/torq_code/` was performed; all existing `torq_code.*` imports remain intact.

---

## 2. Configuration & Storage Path Foundation

- **Global Studio Database Path:** `StudioSettings.resolve_studio_db_path()` resolves to `~/.torq/studio.db`, cleanly separated from inherited `~/.torq/sessions.db`. Per Phase 1 scope, the database schema is **not** created yet (deferred to Phase 3).
- **Workspace Exported Artifacts Path:** `StudioSettings.resolve_workspace_artifacts_dir()` resolves `<workspace>/.torq/artifacts[/<workflow_id>]`, rejecting absolute paths, `..` traversal, Windows drive/UNC prefixes, null bytes, symlinks, and NTFS junctions.
- **Injected Settings & API Health:** Verified `_resolve_live_settings()` in `src/torq_code/ui/app.py` preserves explicitly injected `Settings`/`StudioSettings` in `/api/status`, `/api/settings/offline`, and `/api/task` while keeping credentials masked and cloud consent flags disabled by default.

---

## 3. CLI, Packaging & Branding Changes

- **`pyproject.toml`:** Updated distribution name to `torq-studio`, description to `"TORQ STUDIO — Local-first Agentic Software Factory"`, wheel package discovery to `["src/torq_studio", "src/torq_code"]`, and CLI scripts to expose both `torq-studio = "torq_studio.cli:app"` and compatibility `torq = "torq_code.cli.app:app"`.
- **Docker & CI:** Updated `Dockerfile`, `compose.yaml`, `.github/workflows/ci.yml`, `.env.example`, and `src/torq_code/config/.env.example` for `torq-studio` naming and Studio configuration defaults.
- **UI & Surface Branding:** Updated `<title>`, header brand (`TORQ STUDIO`), welcome banner, status/config modal titles, paused/cancelled card headers, FastAPI title, and compatibility CLI banners while preserving the existing dark theme, layout, typography, and all working components.
- **`README.md`:** Rewritten for TORQ STUDIO Project 2 with accurate disclosure that multi-agent runtime, orchestrator, specialist agents, and Workbench UI views are planned for Phases 2–9.

---

## 4. Files Created & Modified

### Created
- `src/torq_studio/__init__.py`
- `src/torq_studio/config.py`
- `src/torq_studio/errors.py`
- `src/torq_studio/logging.py`
- `src/torq_studio/cli.py`
- `tests/unit/test_phase1_studio_foundation.py`
- `docs/studio/PHASE_1_IMPLEMENTATION_REPORT.md`

### Modified
- `pyproject.toml`
- `README.md`
- `.env.example`
- `src/torq_code/config/.env.example`
- `Dockerfile`
- `compose.yaml`
- `.github/workflows/ci.yml`
- `src/torq_code/__init__.py`
- `src/torq_code/cli/__init__.py`
- `src/torq_code/agent/controller.py`
- `src/torq_code/ui/app.py`
- `src/torq_code/ui/index.html`
- `tests/unit/test_ui.py`
- `tests/unit/test_signature_processing_animation.py`

---

## 5. Verification Results

- **Editable Install & Wheel Build:** `pip install -e ".[dev]" --no-deps` and `pip wheel . --no-deps` succeeded (`torq_studio-0.1.0-py3-none-any.whl`, `900,309` bytes, including `torq_studio/`, `torq_code/`, `sandbox.Dockerfile`, and `ui/static/vendor/*`). `pip check` exited `0`.
- **Static & Type Checks:**
  - `ruff check src/torq_studio tests/unit/test_phase1_studio_foundation.py` → **All checks passed (exit 0)**
  - `mypy src/torq_studio --follow-imports=silent` → **Success: no issues found in 5 source files (exit 0)**
  - `python -m compileall -q src tests` → **Exit 0**
  - `node --check` on `src/torq_code/ui/index.html` `<script>` → **Exit 0**
- **CLI Verification:** `torq-studio --version`, `torq-studio --help`, `torq-studio doctor`, `torq-studio config`, `torq --version`, `torq --help` all verified (`exit 0`).
- **Full Automated Test Suite (with Docker Desktop running):** `docker desktop start; .\.venv\Scripts\pytest.exe tests/unit tests/integration -rs -q --tb=short -p no:cacheprovider` → **297 passed, 0 failed, 0 skipped** in `60.45s` (`290` unit tests including `8/8` new tests in `tests/unit/test_phase1_studio_foundation.py` + `7/7` Docker E2E integration tests in `tests/integration/test_sandbox_e2e.py`).

---

## 6. Compatibility Decisions & Remaining Limitations

- Kept `src/torq_code/` intact per Decision 1 so all inherited tests, Docker sandbox, gateway, and UI APIs remain stable.
- `ruff` still reports pre-existing lint warnings inside legacy `src/torq_code/` files (not enforced in inherited CI); all new `src/torq_studio/` modules and Phase 1 tests pass `ruff` and `mypy --strict` cleanly.
- Specialist agents, `BaseAgent`, `FactoryOrchestrator`, `~/.torq/studio.db` schema, and Factory Workbench UI views remain unimplemented until Phases 2–9.
