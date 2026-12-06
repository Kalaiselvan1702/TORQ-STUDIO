# TORQ STUDIO — Test & Verification Report

**Test Environment:** Windows 11, Python `3.13.12`, Docker Engine `29.8.2` (`torq-sandbox:latest`), Git for Windows  
**Branch / Scope:** `studio/development`, Phases 0–10 (`v0.1.0`)

---

## 1. Automated Regression Suite Summary

Executed after all final Phase 10 code edits with live Docker running:

| Metric | Observed Result |
|---|---|
| Command | `.\.venv\Scripts\python.exe -m pytest tests/unit tests/integration -q` |
| Unit Tests Collected (`tests/unit`) | **493** |
| Integration Tests Collected (`tests/integration`) | **22** |
| **Total Passed** | **515** |
| **Failed** | **0** |
| **Skipped** | **0** |
| Warnings | **1** (`PytestDeprecationWarning` / `StarletteDeprecationWarning` on `httpx` TestClient deprecation) |
| Duration | **156.73s** (`0:02:36`) |

---

## 2. Static & Dependency Verification

| Check | Command | Outcome |
|---|---|---|
| Ruff Linter | `.\.venv\Scripts\python.exe -m ruff check src/torq_studio tests/unit/ui tests/integration/test_workbench_full_sdlc_interactions.py tests/unit/test_phase1_studio_foundation.py tests/unit/test_phase10_hardening_and_migrations.py` | **Passed** (`All checks passed!`) |
| Mypy Strict Type Check | `.\.venv\Scripts\python.exe -m mypy src/torq_studio --follow-imports=silent` | **Passed** (`Success: no issues found in 111 source files`) |
| Python Bytecode Compile | `.\.venv\Scripts\python.exe -m compileall -q src tests` | **Passed** (`exit 0`) |
| Dependency Integrity | `.\.venv\Scripts\python.exe -m pip check` | **Passed** (`No broken requirements found.`) |
| JavaScript Syntax | `Get-ChildItem -Path src -Recurse -Filter *.js \| ForEach-Object { node --check $_.FullName }` | **Passed** (`JS SYNTAX OK`) |
| Module Import Graph | Walk all `torq_studio` + `torq_code` submodules (`155` modules) + 6 cold-start import orders | **Passed** (`Failed: []`) |

---

## 3. Core Subsystem Verification Breakdown

### 3.1 Live Docker Sandbox & Hardening (`tests/integration/test_sandbox_e2e.py`)
- `test_sandbox_run_pytest_e2e_pass`, `test_sandbox_run_pytest_e2e_fail`, `test_sandbox_python_compile_e2e`, `test_sandbox_network_denial_e2e`, `test_sandbox_timeout_enforcement_e2e`, `test_sandbox_host_immutability_and_diff`, `test_sandbox_hardening_properties_e2e` -> **7 passed**.
- Hardened container build (`docker build -f Dockerfile -t torq-studio:latest .` + `docker run --rm --read-only --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m --network none --cap-drop ALL --security-opt no-new-privileges torq-studio:latest doctor`) -> **Passed (`exit 0`)**.

### 3.2 Full SDLC, Debugging, Recovery & Workbench E2E
- `tests/integration/test_full_sdlc_e2e_lifecycle.py` (happy path + revision/CR-fix/QA-fail/debugger/retest/recovery on live Docker) -> **2 passed**.
- `tests/integration/test_workbench_full_sdlc_interactions.py` (Workbench REST + SSE approve/reject/recovery end-to-end on live Docker) -> **1 passed**.
- `tests/unit/test_debugging_and_remediation.py` & `tests/unit/test_full_sdlc_recovery_and_idempotency.py` -> **4 passed**.
- Note: Automated SDLC suites use deterministic mocked `ModelGateway.complete` responses while executing real orchestration, SQLite persistence, workspace `PathGuard`/`ChangeManager`, Git worktrees, and live Docker validation.

### 3.3 Security, Migrations & Doctor Hardening (`tests/unit/test_phase10_hardening_and_migrations.py`)
- `test_schema_v1_to_v2_upgrade_rollback_and_backup_restore`: Verified Schema `v1 -> v2` upgrade preserving legacy rows, rolled-back failed v2 migration preserving pre-existing `v1` DB without wiping it, WAL-safe `create_consistent_backup`, and restored DB `PRAGMA integrity_check == ok` -> **Passed**.
- `test_security_boundaries_across_agents_paths_commands_and_ui`: Verified all 8 specialists enforce `read_only=True`, `PathGuard` blocks traversal/absolute/`.env`/`.git`, `CommandPolicy` blocks `powershell`/`pip`/`git push`/`git commit`/shell metachars, and API middleware rejects unauthenticated `POST` (`401`), bad `Origin` (`403`), and traversal reads (`400`/`403`) -> **Passed**.
- `test_doctor_cli_reports_healthy_and_corrupt_db_states`: Verified `torq-studio doctor --db` reports `[HEALTHY]` on valid v2 schema + UI assets (`exit 0`) and `[FAILED]` on corrupted SQLite (`exit 1`) -> **Passed**.

### 3.4 Parallel Execution & Sequential vs Parallel Benchmarks
- `tests/integration/test_parallel_sdlc_e2e_docker.py` (`3 passed`) & `tests/unit/test_conflict_detector_and_merge.py` (`2 passed`): Verified real 2-wave parallel Git worktrees with live Docker, out-of-scope write blocking, unchanged user `HEAD`, conservative same-file conflict blocking, and post-edit conflict protection.
- **Measured Benchmarks (`Phase 10` on Live Docker `29.8.2`):**

| Workload Scenario | Mode | Tasks | Elapsed | Peak Devs | Worktree Setup | Integration | Fallback / Notes |
|---|---|---:|---:|---:|---:|---:|---|
| Small Lightweight 4-Task | Sequential | 4 | **5.768 s** | 1 | 0 ms | 0 ms | Baseline faster than parallel |
| Small Lightweight 4-Task | Parallel | 4 | **10.371 s** | 2 | 383.85 ms | 3383.74 ms | Isolation setup > task duration |
| Heavier 4-Task (`2.0 s` delay/task) | Sequential | 4 | **14.696 s** | 1 | 0 ms | 0 ms | Serial sum |
| Heavier 4-Task (`2.0 s` delay/task) | Parallel | 4 | **13.621 s** | 2 | 370.14 ms | 3214.96 ms | **Parallel faster** when task work > overhead |
| Dependency-Chained 4-Task | Parallel | 4 | **8.305 s** | 1 | 0.0 ms | 0.0 ms | Safe fallback (`fewer_than_two_ready_tasks` x4) |

---

## 4. Packaging & Clean Wheel Verification

- Built `torq_studio-0.1.0-py3-none-any.whl` (`187` files; includes UI HTML/CSS/JS, vendored frontend assets, and `sandbox.Dockerfile`) and `torq_studio-0.1.0.tar.gz` (`377` files; zero `.env`, `.db`, `.venv`, or secrets).
- Installed `.whl` into an isolated temporary virtual environment (`pip install torq_studio-0.1.0-py3-none-any.whl`) and verified `site-packages` imports, `torq-studio --version`, `torq --version`, `torq-studio doctor --db`, offline `/studio-assets/workbench.css` + `/static/vendor/tailwind.min.css` (`200`), and `/api/studio/overview` + `/api/studio/agents` (`registered_agents: 8`).

---

## 5. Browser Verification & Captures (`torq-studio ui`)

Tested live against `http://127.0.0.1:8766` across Desktop (`1440x900`, `1280x800`), Tablet (`768x1024`), and Mobile (`390x844`):
- **0** JS console errors, **0** unhandled page errors, **0** failed HTTP requests (`>= 400`) across **50** recorded requests.
- Verified real gate approval (`POST /api/studio/approvals/{id}/approve` HTTP `200`, immediate UI badge/stage refresh), SSE live connection, `Unified`/`Side-by-Side` diffs, 12-stage SVG DAG fit at `1280x800` & `1440x900`, `ArtifactLineageService` SVG, global search, mobile `390x844` drawer open/close with zero page overflow (`390.4px`), and Ask/Plan/Agent Chat workspace preservation.

| Desktop Overview (`1440x900`) | Workflows DAG (`1440x900`) |
|---|---|
| ![Desktop Overview](assets/workbench_overview_1440x900.png) | ![Workflows DAG](assets/workbench_workflows_dag.png) |

| Project Workbench Diffs (`1440x900`) | Mobile Overview (`390x844`) |
|---|---|
| ![Project Diffs](assets/workbench_project_diffs.png) | ![Mobile Overview](assets/workbench_overview_mobile_390x844.png) |
