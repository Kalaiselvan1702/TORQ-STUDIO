# TORQ STUDIO — Phase 0 Inherited Baseline & Test Report

**Phase:** Phase 0 — Foundation Audit and Safe Cleanup  
**Date:** 2026-12-06  
**Repository:** `E:\Aiver\TORQ STUDIO`  
**Development Branch:** `studio/development` (branched from `main` at `84fb7a4`)  
**Remote (`origin`):** `https://github.com/Kalaiselvan1702/TORQ-STUDIO.git` (unchanged)  
**Original Project 1 (`E:\Aiver\TORQ CODE`):** Verified untouched (`feature/v0.2.0-remediation` at `8886e2e`)

---

## 1. Environment & Packaging Verification

- **Virtual Environment:** Created isolated `.venv/` on Python `3.13.12` (`E:\Aiver\TORQ STUDIO\.venv\Scripts\python.exe`).
- **Editable Installation:** `pip install -e ".[dev]"` succeeded (`torq-code==0.1.0` editable, `pip check` passed with zero broken requirements).
- **Installed Tooling:** `pytest 9.2.0`, `pytest-asyncio 1.5.0`, `respx 0.23.1`, `ruff 0.17.6`, `mypy 1.20.2`.
- **Docker Sandbox Readiness:** Verified via `docker desktop start` + `torq doctor`:
  - Docker Engine: `29.8.2`
  - Sandbox Image: `torq-sandbox:latest` ready (`Docker Sandbox ready`)
  - Note: When Docker Desktop is stopped on the host (or torn down between non-daemon shell sessions), the 8 Docker-dependent tests (`7` in `tests/integration/test_sandbox_e2e.py` + `1` in `tests/unit/test_docker_manager.py`) are explicitly skipped rather than falling back to host execution.

---

## 2. Baseline Test Diagnosis & Decision 6 Remediation

### 2.1 Initial Read-Only Baseline (Pre-Remediation, System Python, Docker Stopped)
- `pytest tests/unit -q -p no:cacheprovider`: **278 passed, 3 failed, 1 skipped** (`52.75s`).
- `pytest tests/integration -q -p no:cacheprovider`: **7 skipped** (`1.09s`, Docker daemon unreachable).

### 2.2 Root Cause Analysis of the 3 Initial Failures
1. **`tests/unit/test_project_workspace_settings_repair.py::test_status_configuration_probe_and_no_secret_exposure`**  
   - *Cause:* `create_ui_app(..., settings=settings)` received injected test `Settings`, but `GET /api/status` in `src/torq_code/ui/app.py` (alongside `/api/settings/offline` and `/api/task`) instantiated a fresh `Settings()` from `.env`/env, discarding injected credentials when `.env` was absent.  
   - *Fix (Decision 6):* Added `_resolve_live_settings()` inside `create_ui_app()` so explicitly injected `Settings` are preserved (`settings.model_copy()`), while non-injected runtime calls continue loading dynamic `Settings()`.
2. **`tests/unit/test_backend_stabilization.py::test_f_gateway_fallback_tracking`**  
   - *Cause:* Instantiated `Settings()` with default `allow_cloud_inference=False` while testing Groq timeout → Ollama failover, triggering `CloudConsentError` before reaching the mocked Groq failure.  
   - *Fix (Decision 6):* Supplied explicit `Settings(allow_cloud_inference=True, allow_cloud_code_context=True)` inside that test without weakening global defaults.
3. **`tests/unit/test_four_model_integration.py::test_agent_tool_execution_with_qwen` (and 2 sibling Qwen tests)**  
   - *Cause:* Supplied `allow_cloud_inference=True` without `allow_cloud_code_context=True`, causing `ModelGateway` to block cloud code context when `.env` was absent.  
   - *Fix (Decision 6):* Added explicit `allow_cloud_code_context=True` to the 3 intentional Qwen cloud tests.

---

## 3. Updated Verification Results (`.venv`, Post-Remediation)

| Check / Suite | Scope | Command | Outcome | Notes |
|---|---|---|---|---|
| **Full Automated Suite (Docker Running)** | `tests/unit` + `tests/integration` | `docker desktop start; .\.venv\Scripts\pytest.exe tests/unit tests/integration -rs -q --tb=short -p no:cacheprovider` | **289 passed, 0 failed, 0 skipped** (`56.77s`) | `282/282` unit + `7/7` Docker E2E sandbox tests passed. |
| **Unit Suite (Docker Stopped)** | `tests/unit` | `.\.venv\Scripts\pytest.exe tests/unit -q --tb=short -p no:cacheprovider` | **281 passed, 1 skipped** (`51.73s`) | `test_docker_manager.py` skipped `1` test when Docker Desktop was stopped. |
| **Sample Fixture `SampleTest1`** | `SampleTest1/tests/` | `Push-Location SampleTest1; ..\.venv\Scripts\python.exe -m pytest -p no:cacheprovider` | **5 passed** (`0.05s`) | Verified clean standalone fixture. |
| **Sample Fixture `SampleTest2`** | `SampleTest2/tests/` | `Push-Location SampleTest2; ..\.venv\Scripts\python.exe -m pytest -p no:cacheprovider` | **28 passed** (`1.54s`) | Verified clean standalone fixture. |
| **Bytecode Compile** | `src/` and `tests/` | `.\.venv\Scripts\python.exe -m compileall -q src tests` | **Exit 0** | Clean syntax across all Python modules. |
| **Frontend JS Syntax** | `src/torq_code/ui/index.html` | `node --check` on extracted `<script>` | **Exit 0** | Matches CI gate. |
| **Dependency Integrity** | `.venv` packages | `.\.venv\Scripts\pip.exe check` | **Exit 0** | Zero broken requirements. |

---

## 4. Compatibility Risks & Observations Recorded for Later Phases

1. **Pre-existing Lint/Typing Backlog in `src/torq_code/`:** `ruff check` on `src/torq_code/ui/app.py` and inherited tests reports pre-existing import-order and line-length warnings (not enforced in inherited CI). New `src/torq_studio/` modules introduced from Phase 1 onward should maintain clean `ruff` and `mypy --strict` compliance without forcing risky churn in inherited files.
2. **Docker Desktop Lifecycle on Windows:** Automated E2E validation requires Docker Desktop running (`torq-sandbox:latest`). Studio QA/orchestration must always surface `SandboxNotAvailableError` truthfully when Docker is stopped.
3. **Standalone Fixture Imports:** `SampleTest1` and `SampleTest2` resolve `from calculator ...` relative to their own workspace roots, matching how Developer/QA agents will mount/run target workspaces in Docker.

---

## 5. Phase 0 Acceptance Checklist

- [x] Independent repository & Git remote verified (`origin -> Kalaiselvan1702/TORQ-STUDIO.git`)
- [x] `main` kept untouched at `84fb7a4`; isolated `studio/development` branch active
- [x] Isolated `.venv` created and `pip install -e ".[dev]"` verified
- [x] Project 1 documents safely archived via `git mv` into `docs/archive/project1/`
- [x] `SampleTest1/` and `SampleTest2/` retained and tracked as fixtures; `Web_Example/` preserved in `tests/fixtures/web_example/`; `test_workspace/` scratch stubs removed
- [x] Decision 6 applied: `create_ui_app()` respects injected `Settings`, cloud tests supply explicit consent, global privacy defaults remain `false`
- [x] Docker Desktop started and all 7 E2E sandbox tests + all 282 unit tests verified (`289 passed, 0 skipped`)
- [x] `E:\Aiver\TORQ CODE` verified completely untouched
- [x] Phase 0 deliverables written (`CLEANUP_REGISTER.md`, `ARCHITECTURE_INVENTORY.md`, `PROPOSED_PACKAGE_STRUCTURE.md`, `PHASE_0_BASELINE_REPORT.md`)
