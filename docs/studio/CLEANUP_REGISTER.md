# TORQ STUDIO — Phase 0 Cleanup Register

**Phase:** Phase 0 — Foundation Audit and Safe Cleanup  
**Branch:** `studio/development` (branched from `main` at `84fb7a4`)  
**Policy:** Archive Project 1 historical deliverables rather than deleting; retain clean deterministic test fixtures; remove only scratch runtime files after inspection.

---

## 1. Classification Summary

| Classification | Count / Scope | Disposition |
|---|---|---|
| **RETAIN** | Core `src/torq_code/` infrastructure, `tests/unit/*`, `tests/integration/*`, `docs/ADR/*`, `docs/modes/*`, `docs/standards/*`, `docker/sandbox.Dockerfile`, `.github/workflows/ci.yml` | Kept in place with zero breaking changes (Decision 1). |
| **ADAPT (Phase 0)** | `src/torq_code/ui/app.py`, `tests/unit/test_backend_stabilization.py`, `tests/unit/test_four_model_integration.py`, `.gitignore` | Minimal Decision 2 & Decision 6 fixes only (injected settings & explicit cloud test consent; fixture tracking). |
| **ADAPT (Phase 1+)** | `pyproject.toml`, `README.md`, `Dockerfile`, `compose.yaml`, `src/torq_code/ui/index.html`, `src/torq_code/cli/__init__.py` | Deferred to Phase 1 (Identity) and Phase 9 (UI Transformation). |
| **ARCHIVE** | 7 root Project 1 planning/handoff markdowns + 4 `docs/*.md` + `docs/reports/` + `docs/submission/` | Moved via `git mv` into `docs/archive/project1/` (100% reviewable and reversible). |
| **PRESERVE AS FIXTURE** | `SampleTest1/`, `SampleTest2/`, `test_workspace/tests/Web_Example/` | `SampleTest1/` and `SampleTest2/` tracked in Git; `Web_Example/` preserved under `tests/fixtures/web_example/`. |
| **REMOVE (SCRATCH)** | `test_workspace/app.py`, `test_workspace/calculator.py`, `test_workspace/README.md` | 1–4 line local scratch stubs replaced by `tests/fixtures/web_example/` and `SampleTest1`/`SampleTest2`. |

---

## 2. Exact Archived Files (`git mv` → `docs/archive/project1/`)

### 2.1 Root Project 1 Planning & State Documents
| Original Path | Archived Path |
|---|---|
| `TORQ_Audit_Report_ChatGPT.md` | `docs/archive/project1/root_docs/TORQ_Audit_Report_ChatGPT.md` |
| `TORQ_CODE_ANTIGRAVITY_EXECUTION_SEQUENCE.md` | `docs/archive/project1/root_docs/TORQ_CODE_ANTIGRAVITY_EXECUTION_SEQUENCE.md` |
| `TORQ_CODE_ANTIGRAVITY_INITIALIZATION_MASTER_PROMPT_v4.md` | `docs/archive/project1/root_docs/TORQ_CODE_ANTIGRAVITY_INITIALIZATION_MASTER_PROMPT_v4.md` |
| `TORQ_CODE_Antigravity_Prompt_v3.md` | `docs/archive/project1/root_docs/TORQ_CODE_Antigravity_Prompt_v3.md` |
| `TORQ_Combined_Engineering_Blueprint.md` | `docs/archive/project1/root_docs/TORQ_Combined_Engineering_Blueprint.md` |
| `TORQ_EXECUTION_STATE.md` | `docs/archive/project1/root_docs/TORQ_EXECUTION_STATE.md` |
| `TORQ_HANDOFF.md` | `docs/archive/project1/root_docs/TORQ_HANDOFF.md` |

### 2.2 `docs/` Project 1 Reports & Academic Submission Assets
| Original Path | Archived Path |
|---|---|
| `docs/DEFECT_REGISTER.md` | `docs/archive/project1/DEFECT_REGISTER.md` |
| `docs/PROJECT_1_EXPLAINER_VIDEO_SCRIPT.md` | `docs/archive/project1/PROJECT_1_EXPLAINER_VIDEO_SCRIPT.md` |
| `docs/PROJECT_1_TECHNICAL_REPORT.md` | `docs/archive/project1/PROJECT_1_TECHNICAL_REPORT.md` |
| `docs/PROJECT_1_VIVA_PREPARATION.md` | `docs/archive/project1/PROJECT_1_VIVA_PREPARATION.md` |
| `docs/reports/` (6 files) | `docs/archive/project1/reports/` |
| `docs/submission/` (19 files) | `docs/archive/project1/submission/` |

---

## 3. Fixture & Workspace Cleanup Register (Decision 2)

| Item | Inspection Finding | Action Taken |
|---|---|---|
| `SampleTest1/` | Clean Python arithmetic package (`calculator/{__init__,cli,operations}.py`, `tests/test_operations.py`, `README.md`). Was excluded by `SampleTest*/` in `.gitignore` and untracked. | Removed `SampleTest*/` from `.gitignore`; retained and tracked as deterministic existing-repo test fixture. |
| `SampleTest2/` | Clean typed Python calculator package (`calculator/{__init__,__main__,cli,core}.py`, `tests/{test_cli,test_core}.py`, `README.md`). Was untracked. | Retained and tracked as deterministic existing-repo test fixture. |
| `test_workspace/` | Untracked local scratch directory containing 3 trivial stub files (`app.py`, `calculator.py`, `README.md`) and a clean static web app (`tests/Web_Example/{index.html,script.js,style.css}`). | Copied `Web_Example/` to tracked `tests/fixtures/web_example/`; removed scratch `test_workspace/` directory; kept `test_workspace/` in `.gitignore`. |

---

## 4. Retained & Phase-0-Adjusted Engineering Files

| Path | Status | Reason |
|---|---|---|
| `src/torq_code/ui/app.py` | Modified (Phase 0 / Decision 6) | Added `_resolve_live_settings()` so injected `Settings` in `create_ui_app()` are honored by `/api/status`, `/api/settings/offline`, and `/api/task` without altering production `.env` defaults. |
| `tests/unit/test_backend_stabilization.py` | Modified (Phase 0 / Decision 6) | Supplied explicit `allow_cloud_inference=True, allow_cloud_code_context=True` in `test_f_gateway_fallback_tracking`. |
| `tests/unit/test_four_model_integration.py` | Modified (Phase 0 / Decision 6) | Supplied explicit `allow_cloud_code_context=True` alongside `allow_cloud_inference=True` in the 3 Qwen cloud tests. |
| `docs/ADR/`, `docs/modes/`, `docs/standards/` | Retained | Active architectural decision records, mode boundaries, and response standards. |
| `docs/TORQ_STUDIO_BASELINE_COPY_REPORT.md`, `docs/TORQ_STUDIO_INITIAL_BASELINE.md` | Retained | Phase 0 provenance and initialization records for TORQ STUDIO. |
