# TORQ CODE — Ultimate Engineering Audit & Deployment Readiness Assessment

**Audit Date:** 2026-12-05  
**Target System:** `TORQ CODE v0.1.0` (`E:\Aiver\TORQ`)  
**Audit Mode:** Independent, Read-Only Codebase & Verification Audit (zero source modifications performed; report-only deliverable)

---

## 1. Executive Summary

TORQ CODE v0.1.0 has a thoughtful modular skeleton (normalized `ModelGateway` contracts, isolated `.torq/snapshots/<run_id>` staging in Agent mode, fail-closed Docker test tools, SQLite-backed session history, and a dark Web UI with live SSE telemetry and four-model routing). During this audit, **246 unit tests passed**, live browser inspection verified key dashboard flows with **zero console errors**, and `Groq` (`openai/gpt-oss-120b`) responded cleanly to non-destructive metadata health checks (`957.4 ms`).

**However, TORQ CODE is NOT ready for Controlled Private Beta or Public Production Distribution.** Independent code inspection and disposable empirical testing uncovered **critical P0 security vulnerabilities and P0/P1 reliability defects** that make the application unsafe against untrusted repositories, malicious LLM prompt-injected output, or multi-step autonomous CLI workflows:

1. **P0 — XSS + Authenticated API Token Escalation (`ui/index.html`):** Assistant markdown (`marked.parse()`) has **no DOMPurify sanitization**, dynamic card/drawer fields are unescaped, and `index.html:6` exposes `X-TORQ-Token` to `<meta>` + auto-injects it on every `fetch`. Any prompt-injected HTML payload in an inspected repository executes JS in the dashboard and gains full authenticated API control — including host shell execution via `POST /api/ide/open`.
2. **P0 — Host RCE Outside Docker (`ui/app.py`, `execution/docker_manager.py`):**
   - `POST /api/ide/open` runs `cmd.exe /c code <ws_root>` on Windows, enabling shell metacharacter command injection (`&`, `^`, `%`) from crafted workspace paths.
   - `POST /api/branch/switch` runs unvalidated `git checkout <branch>` on the host OS (argument injection + `.git/hooks/post-checkout` RCE on untrusted repos).
   - `DockerHealthManager._find_sandbox_dockerfile()` falls back to `Path.cwd() / "docker" / "sandbox.Dockerfile"` on packaged installs, letting an untrusted CWD execute `docker build` commands on the Docker daemon.
3. **P0 — Filesystem Boundary Bypasses & Data Loss (`workspace/snapshot.py`, `execution/sandbox.py`, `tools/filesystem.py`, `ui/app.py`):**
   - **Empirically reproduced:** `run_id = "../../escaped_snap"` escapes `.torq/snapshots/` (`shutil.rmtree` / write outside `.torq/`).
   - **Empirically reproduced on Windows without admin rights:** NTFS directory junctions (`mklink /J`) bypass `SearchInFilesTool` and `GET /api/search`, leaking external host files.
   - **Empirically reproduced:** `WorkspaceSnapshotManager.apply_snapshot()` deletes legitimate workspace files `>10MB` skipped during `create_snapshot()`, as well as symlink/junction/excluded-only directories.
   - `DockerSandboxManager.calculate_snapshot_diff()` reads symlinks created inside container `/workspace:rw` without checking `is_symlink_or_junction()`.
4. **P0 — Safety Refusal Bypass & Task Cancellation/Failure Crashes (`gateway/model_gateway.py`, `ui/app.py`):**
   - **Empirically reproduced:** `ProviderSafetyRefusalError` in default cascade mode fails over to the next provider instead of surfacing.
   - **Empirically reproduced:** Non-`CancelledError` failures in `AgentController.execute_task` trigger `UnboundLocalError: cannot access local variable 'state'` in `ui/app.py:1700`, locking `active_runs` & `active_run_id`.
   - **Empirically reproduced:** `POST /api/runs/{run_id}/cancel` with `action: "cancel_discard"` returns `phase: "paused"`, sets `last_paused_run_id`, skips snapshot discard, and emits no SSE terminal event.
5. **P1 Deployment & Product Blockers:** CLI `torq run` / `torq chat` never applies snapshots (losing all Agent mode changes on disk); frontend loads Tailwind, `marked`, Highlight.js, FontAwesome, and Google Fonts from external CDNs (crashing completely offline); `.env.example` is deleted at repo root (breaking `torq init`); `SQLiteSessionStore` leaks open SQLite file handles (`PermissionError` on idle unlink); `allow_cloud_code_context` is never enforced; `ModelGateway` aborts failover on Ollama `"qwen*"` models when `GROQ_QWEN_API_KEY` is empty; Docker Desktop was stopped during this audit (all **8** live Docker tests skipped).

**Verdicts:**
- **Local Developer Installation:** **Level 2 — Controlled Developer Alpha** *(usable internally on trusted local repos with internet access)*
- **Controlled Private Beta:** **NOT READY** *(blocked by P0 security/data-loss/stability defects)*
- **Public Production Distribution:** **NOT READY** *(lacks security hardening, offline assets, lockfiles, packaging/installer, CI quality gates, and multi-session isolation)*

---

## 2. Project Architecture Overview

TORQ CODE is structured as a local Python (`>=3.11`) CLI + FastAPI dashboard monolith (`src/torq_code/`):

- **Presentation & Entrypoints (`src/torq_code/cli/`, `src/torq_code/ui/`):** Typer CLI (`torq`) and single-file FastAPI + vanilla HTML/JS SPA (`ui/app.py`, `1,924` lines; `ui/index.html`, `4,846` lines) using REST + Server-Sent Events (`RunEventBroadcaster`, `WorkspaceWatcher`).
- **Agent Runtime (`src/torq_code/agent/`):** `AgentController` (`controller.py`, `1,619` lines) executes `ASK` (read-only), `PLAN` (read-only plan writer), and `AGENT` (snapshot-isolated mutating loop) backed by `WorkingMemory`, `CommonKnowledgeBase`, `TaskConstraints`, `ChecklistTracker`, `ActionProtocol`, and `RunCheckpointManager`.
- **Inference & Routing (`src/torq_code/gateway/`, `src/torq_code/providers/`):** `ModelGateway` routes `InferenceRequest`s across `GeminiProvider` (`gemini-3.8-flash`), `GroqProvider` (`openai/gpt-oss-120b` & `qwen/qwen3.8-27b`), and `OllamaProvider` (`qwen2.5-coder:7b`) with `CircuitBreaker` and error classification (`error_classifier.py`).
- **Tools, Workspace & Sandbox (`src/torq_code/tools/`, `workspace/`, `execution/`):** `ToolRegistry` dispatches 17 tools (`6` read-only filesystem, `9` file/dir mutations, `2` Docker-sandboxed validation tools). Workspace mutations stage inside `.torq/snapshots/<run_id>/` prior to user approval. Untrusted test execution (`run_pytest`, `run_python_compile`) runs inside ephemeral `--network none` Docker containers managed by `DockerSandboxManager`.
- **Persistence:** SQLite (`sessions.db` in `.torq/` via `SQLiteSessionStore`), JSON files (`~/.torq/projects.json`, `.torq/checkpoints/`, `.torq/runs/`, `.torq/knowledge_base.json`), and Markdown plan artifacts (`.torq/plans/`).

---

## 3. Scope and Methodology

- **Static & Architectural Inspection:** Full read-only inspection of `src/torq_code/`, `docker/`, `Dockerfile`, `compose.yaml`, `pyproject.toml`, `.github/workflows/ci.yml`, `README.md`, `docs/`, and existing unit/integration tests.
- **Diagnostics & Automated Tests:** Executed `pytest tests/unit tests/integration -v --tb=short`, `python -m torq_code doctor`, `pip check`, `pip list`, `ruff` / `mypy` availability check, and JS syntax check (`node --check`).
- **Live Non-Destructive Probes:** Executed read-only metadata `health_check()` against `GeminiProvider`, `GroqProvider`, and `OllamaProvider` (no generation tokens consumed; all secrets redacted).
- **Controlled Disposable Reproductions (`%TEMP%\torq_audit_run_*` & `torq_audit_extra_*`):** Verified P0/P1 defects safely and ran **Scenarios 1–10** end-to-end against real `AgentController`, `ToolRegistry`, `WorkspaceSnapshotManager`, `SQLiteSessionStore`, and FastAPI `TestClient` / `httpx.AsyncClient` (with scripted mock LLM responses clearly distinguished from live API calls).
- **Host Limitations / Unable to Verify Live:**
  - **Docker Engine stopped:** `//./pipe/dockerDesktopLinuxEngine` was offline during test execution (`torq doctor` and `docker images` confirmed); therefore all 8 Docker runtime tests skipped cleanly, and Scenario 4 verified fail-closed rejection when Docker is unavailable rather than live container test-fixing.
  - **Windows `os.symlink` privilege:** Unprivileged `os.symlink()` raised `WinError 1314`; symlink bypass was instead verified empirically via unprivileged Windows NTFS directory junctions (`mklink /J`) and direct code inspection.
  - **`ruff` & `mypy` not installed:** Not present in global Python environment (`CommandNotFoundException`).

---

## 4. Repository Inventory

| Area | Key Modules / Files | Line Count / Role | Architectural Notes / Hygiene Findings |
|---|---|---:|---|
| Core & Config | `__init__.py`, `errors.py`, `main.py`, `__main__.py`, `config/__init__.py`, `config/settings.py` | 400 lines | `config/settings.py` (5L) & `gateway/contracts.py` (30L) & `providers/base.py` (5L) are thin re-export shims; `config.py` file does not exist (`config/` package). |
| Agent Runtime | `controller.py` (1,619), `constraints.py` (309), `checklist.py` (296), `memory.py` (249), `action_protocol.py` (222), `checkpoint.py` (217), `state.py` (201), `events.py` (182), `__init__.py` (40) | 3,335 lines | `AgentController.execute_task` is a **1,170-line monolithic method** (`341–1510`). Unused fields/methods: `TaskConstraints.permitted_operations`/`prohibited_operations`, bypassed `determine_adaptive_budget` (contains hardcoded `"calculator.py"` check), unused imports. |
| Gateway & Providers | `groq_provider.py` (431), `gemini_provider.py` (429), `ollama_provider.py` (380), `model_gateway.py` (393), `ollama_runtime.py` (274), `model_registry.py` (238), `error_classifier.py` (136), `circuit_breaker.py` (113), `gateway/__init__.py` (145), `providers/__init__.py` (61) | 2,635 lines | JSON action parsing duplicated 4x (`action_protocol.py`, `controller.py`, `groq_provider.py`, `ollama_provider.py`). `Optional` used without import in `groq_provider.py:46,71` (`get_type_hints()` fails). |
| Tools | `mutations.py` (662), `filesystem.py` (397), `registry.py` (256), `testing.py` (149), `__init__.py` (69) | 1,533 lines | `_handle_remove_readonly` duplicated 3x (`mutations.py`, `snapshot.py`, `ui/app.py`). Bogus tool `"find_by_name"` referenced in `controller.py:1176`. |
| Execution & Workspace | `sandbox.py` (308), `docker_manager.py` (355), `process.py` (~140), `contracts.py` (~50), `workspace/__init__.py` (368), `snapshot.py` (347), `watcher.py` (243) | ~1,811 lines | `snapshot.py:_save_manifest` writes `.torq_meta/manifest.json`, which is never read anywhere. |
| UI, Session & CLI | `ui/app.py` (1,924), `ui/index.html` (4,846), `ui/session_store.py` (227), `cli/__init__.py` (507), `cli/app.py` (5) | 7,509 lines | Single-file `index.html` mixes layout, Tailwind config, particle canvas engine, state store, SSE, and Markdown rendering. |
| Packaging, CI & Docs | `pyproject.toml`, `Dockerfile`, `docker/sandbox.Dockerfile`, `compose.yaml`, `.github/workflows/ci.yml`, `README.md`, `docs/` | — | **`.env.example` deleted at repo root.** Workspace contains residual `.torq/snapshots/`, `.torq/runs/`, `test_workspace/` artifacts, and audit drafts. |

---

## 5. Component-by-Component Audit

- **Configuration (`config/__init__.py`):** `Settings` keeps secret fields `repr=False` and exposes `get_safe_display()`. However:
  - `[Verified Defect]` Default `gemini_model = "gemini-3.8-flash"` (`config/__init__.py:50`) & `groq_qwen_model = "qwen/qwen3.8-27b"` (`55`) are non-standard preview/placeholder identifiers (note: Gemini `health_check()` succeeded only via client metadata/list behavior or took `60.09s`, not a generation test).
  - `[Verified Defect]` `allow_cloud_code_context`, `allow_paid_providers` (warning only), `tool_timeout_seconds`, `max_tool_result_bytes`, and `max_file_read_bytes` are not enforced at runtime (`config/__init__.py:68-80`).
  - `[Verified Defect]` `shared_gateway` in `ui/app.py:482` retains stale startup `Settings`, while `/api/task` instantiates fresh `Settings()` (`ui/app.py:1436`) creating settings split-brain.
- **Registry & Gateway (`gateway/`):** `ModelRegistry.get_all_models` mutates global `CANONICAL_MODELS` `ModelSpec.model_id` instances in place (`model_registry.py:185-193`).
- **CLI (`cli/__init__.py`):** Calls `AgentController` in `AGENT` mode cleanly with isolated snapshots, **but never applies snapshots to the workspace** (`cli/__init__.py:290-320, 421-433`), making `torq run` / `torq chat` silently discard edits from the user's directory. Never closes gateway HTTP clients (`gateway.aclose()`). `torq ui --open` opens browser before `uvicorn.run()` binds `:8000` (`cli/__init__.py:477,497`).

---

## 6. Agent Execution Assessment

### A. Execution Loop & Modes (`agent/controller.py`)
- **Mode Separation:** `ASK` and `PLAN` restrict tool definitions to 6 read-only tools (`controller.py:313-319`), while `validate_tool_permission_for_mode` (`321-339`) checks a hardcoded `mutation_tools` set rather than `ToolMetadata.permission`.
- **Loop & Repeat Guard Defects:**
  - `[Verified Defect]` Consecutive repeat-mutation `break` at `controller.py:1119` exits before `tool_call_history.append(sig)` (`line 1133`), bypassing the 4-call halt (`line 1121`).
  - `[Verified Defect]` Cycle detector (`1120-1133`) misses `A -> B -> A -> B` alternating cycles and multi-tool turn loops; when 4-call halt fires (`1122-1126`), it returns `RunPhase.FAILED` without recording `EventType.RUN_FAILED` or publishing SSE `"agent.failed"`, leaving SSE clients hanging (`events.py:172`).
- **Completion & Constraint Defects:**
  - `[Verified Defect]` `extract_task_constraints` (`constraints.py:240,289`) extracts false files like `3.11` or `e.g` via dotted regex while setting `require_target_modification=False` on extensionless tasks (`"create a todo app"`), allowing completion with zero created files (`controller.py:742`).
  - `[Verified Defect]` Basename-only path checks (`constraints.py:105,121`; `controller.py:748,1109`) confuse `src/utils.py` with `tests/utils.py` and allow editing 1 of N requested files to pass.
  - `[Verified Defect]` Guard checks in `FinalResponseAction` (`756, 775, 905`) skip when `state.iteration >= state.max_iterations`; iteration-limit exit (`1484-1495`) marks empty/unverified `AGENT` runs `COMPLETED`.
  - `[Verified Defect]` `ApprovalRequestAction` (`1049-1066`) does not record approval into `state.messages` when `approval_callback` returns `True`; `ClarificationAction` (`1044-1047`) leaves no resume path or SSE terminal event.
  - `[Verified Defect]` `EventType.TOOL_RESULT` (`1418`) marks `"success": not observation.startswith("Error")`, misreporting `"Tool Error: ..."` and denied calls as `success=True`.

### B. Plan Mode & Handoff
- `[Verified Defect]` `PLAN` saves plans straight to `working_memory.approved_plan` and `.torq/plans/<run_id>.md` without user approval (`controller.py:972-994, 1470-1482`; iteration-limit path skips `"plan.saved"`).
- `[Verified Defect]` In `ui/app.py:1615-1627`, any subsequent `AGENT` task in the same session inherits stale `approved_plan` / `plan_steps` from previous plans, even after unrelated `ASK` queries. Plan -> Agent handoff fails in CLI `torq chat` (`initial_working_memory` omitted).

---

## 7. LLM Provider & Model Gateway Assessment

### Non-Destructive Live Provider Metadata Probes (Executed 2026-12-05)

| Provider | Configured | Configured Model | Probe Method | Health | Latency |
|---|---|---|---|---|---:|
| **Groq** | `True` | `openai/gpt-oss-120b` | `models.retrieve()` metadata | `healthy` | `957.4 ms` |
| **Gemini** | `True` | `gemini-3.8-flash` | `models.get()` / metadata | `healthy` | **`60,089.7 ms`** |
| **Ollama** | `True` (`exe` present) | `qwen2.5-coder:7b` | `GET /api/tags` | `unavailable` (service stopped) | `2,525.6 ms` |

*(No inference tokens were generated or charged during probes; credentials stayed redacted.)*

### Verified Gateway & Adapter Defects
1. **[P0 | Verified Defect] Safety Refusal Failover Bypass (`gateway/model_gateway.py:248`):** In default cascade mode (`request.provider is None`), `ProviderSafetyRefusalError` (`ErrorAction.SURFACE`) is caught and silently routed to the fallback provider instead of surfacing. *(Empirically verified: `safety_refusal_bypassed_via_fallback: true`.)*
2. **[P1 | Verified Defect] `"qwen*"` Model Aborts Failover Before Reaching Ollama (`gateway/model_gateway.py:158-171`):** Requesting `"qwen2.5-coder:7b"` when `GROQ_QWEN_API_KEY` is empty raises `ProviderAuthError` inside the Groq pre-check instead of cascading to Ollama. *(Empirically verified: `ProviderAuthError`.)*
3. **[P1 | Verified Defect] `OllamaProvider.complete` Ignores `request.model` (`providers/ollama_provider.py:193-222, 341`):** Always uses startup `self._model_id`.
4. **[P1 | Verified Defect] Retry & Timeout Misconfigurations (`gateway/model_gateway.py:291`, `providers/groq_provider.py:87, 219, 228-258`):** `ModelGateway` hardcodes `max_retries = 3` (ignoring `error_classifier.py`'s `1/2/3`), stacks onto `AsyncGroq`'s internal retries (up to `4 × 3 = 12` HTTP attempts), `GroqProvider` performs hidden internal 429 fallback clamping `max_tokens=1200`, `GroqProvider` hardcodes `45s` timeout instead of `settings.model_request_timeout_seconds`, and `GeminiProvider.health_check()` has **no timeout** (measured **`60.09s`** live).
5. **[P1 | Potential Risk] Shared Unlocked `CircuitBreaker` (`gateway/circuit_breaker.py:43-97`):** Shared across all sessions/workspaces via `app.state.gateway`; `HALF_OPEN` has no stampede lock; both Groq API keys share one `GROQ` breaker.
6. **[P2 | Missing Implementation]** Zero streaming support (`stream: False`) despite `ModelSpec.supports_streaming=True`; zero token-budget compaction when failing over from 1M Gemini to 32K Ollama (`context_capacity` unused); broad `"rate" in error_str` classification (`gemini_provider.py:327`, `groq_provider.py:361`) misclassifies words like `"generate"`.

---

## 8. Security & Sandbox Assessment (Threat Matrix)

| Vector / Component | Severity | Status | Evidence & File Location |
|---|---|---|---|
| **Stored/Reflected XSS + Auth Token Theft** | **P0** | Verified Code + Live Script Vector | `ui/index.html:6, 9-28, 31, 1696-1743, 2736-2757, 2840, 2864, 3186` — un-sanitized `marked.parse()` + unescaped template variables + `&#039;` HTML-entity decode in inline JS `onclick` gives arbitrary JS full `X-TORQ-Token` API access. |
| **Host Shell Injection (`POST /api/ide/open`)** | **P0** | Verified Defect (Code) | `ui/app.py:1912-1922`, `ui/app.py:901` — `cmd.exe /c code <ws_root>` executes Windows shell metacharacters if workspace path/folder contains `&`, `^`, `%`, etc. |
| **Host Git Hook RCE & Arg Injection (`POST /api/branch/switch`)** | **P0** | Verified Defect (Code) | `ui/app.py:1133-1143` — raw `["git", "checkout", req.branch]` without `--` or `-c core.hooksPath=/dev/null` allows flag injection (`--orphan`) and runs `.git/hooks/post-checkout` on host. |
| **Untrusted `CWD` Sandbox Dockerfile Build** | **P0** | Verified Defect (Code) | `execution/docker_manager.py:124-134, 161-178` — `_find_sandbox_dockerfile()` falls back to `Path.cwd() / "docker" / "sandbox.Dockerfile"` on packaged installs, running `docker build` on untrusted repo Dockerfiles. |
| **Container Diff Symlink Read (`calculate_snapshot_diff`)** | **P0** | Verified Defect (Code) | `execution/sandbox.py:88, 155-182` — `/workspace:rw` lets container code create a symlink to host targets; `snap_file.read_text()` reads without `is_symlink_or_junction()`. |
| **`run_id` / `session_id` Traversal (`../../`)** | **P0** | **Empirically Reproduced** | `ui/app.py:64-65, 1820-1859`, `workspace/snapshot.py:61-64`, `checkpoint.py:100,137`, `state.py:187` — `escaped_sdir_rel = "escaped_snap"` escaped `.torq/snapshots/` into `ws_root`, enabling arbitrary dir `shutil.rmtree` and JSON overwrites. |
| **NTFS Junction / File Symlink Leak in Search Tools** | **P0** | **Empirically Reproduced** | `tools/filesystem.py:227-246, 325-341`, `ui/app.py:1326-1353` — `mklink /J` inside workspace leaked `JUNCTION_LEAK_TOKEN_999` via both `SearchInFilesTool` and `GET /api/search`. |
| **`apply_snapshot` Destructive Over-Deletion** | **P0** | **Empirically Reproduced** | `workspace/snapshot.py:104, 184-210, 257-283` — deleted untouched `weights.bin` (`>10MB`) during `apply_snapshot` (`apply_snapshot_deleted_10mb_binary: true`); also runs `rmtree` on symlink/junction/excluded-only dirs missing from `sdir`. |
| **Unauthenticated `GET /api/*` & IPv6 `[::1]` Bug** | **P1** | **Empirically Reproduced** | `ui/app.py:487-537` — `GET /api/file` (`200`) & `GET /api/search` (`200`) require no `X-TORQ-Token`; `Host: [::1]:8000` failed with `403` because `.split(":")[0]` produced `"["`. |
| **Windows Trailing-Space `.env ` Secret Bypass** | **P1** | **Empirically Reproduced** | `workspace/__init__.py:217-242` — `is_secret_path(Path(".env "))` returned `False`, while Win32 strips trailing spaces on file open. |
| **Windows Junctions in `DockerSandboxManager` (Py 3.11)** | **P1** | Verified Risk (Code) | `execution/sandbox.py:139, 149` checks `.is_symlink()` rather than `is_symlink_or_junction()` (safe on Py 3.13.12 test, vulnerable on supported Py 3.11). |
| **Recursive Delete Nested Secrets & No Size Cap** | **P1** | Verified Defect (Code) | `tools/mutations.py:399-456`, `filesystem.py:245`, `testing.py:53-120` — `DeleteDirectoryRecursiveTool` checks root name only; `SearchInFilesTool` reads unbounded files; `RunPytestTool` allows pytest CLI flags. |
| **Sandbox Container Hardening Gaps** | **P1/P2** | Verified Defect / Risk | `execution/sandbox.py:77, 85, 237-277, 304` — `-i` inherits host `stdin`; `--memory-swap` unset; OOM heuristic checks `"killed" in stderr`; double-cancel interrupts `_force_remove_container()` without orphan labels/sweep. |

*(Docker sandbox runtime hardening itself cleanly applies `--network none`, `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges:true`, non-root `--user 1000:1000`, `--memory 512m`, `--cpus 1.0`, `--pids-limit 128`, `--tmpfs /tmp:rw,noexec,nosuid,size=64m` at `execution/sandbox.py:75-96`, **but** runtime tests were skipped because Docker Desktop was stopped.)*

---

## 9. Filesystem & Workspace Assessment

- **Verified Working Controls:** `validate_workspace_access` and `validate_workspace_write_access` (`workspace/__init__.py:160-342`) properly reject `..` traversal, drive/colon/ADS paths, root directory mounting, secret names (exact/standard), and leaf/parent symlinks/junctions in single-file read/write/create/rename tools. Recent project cleanup (`_load_persisted_projects`, `ui/app.py:231-273`) isolates pytest temp paths and keeps real `C:\Users\admin\.torq\projects.json` clean.
- **Verified Gaps:**
  - Single global `state_store["ws_root"]` (`ui/app.py:545`) and `WorkspaceWatcher` singleton mean switching workspaces or opening multiple tabs affects every open client concurrently.
  - `canonicalize_workspace_path` (`workspace/__init__.py:129-135`) strips `<workspace_name>/` prefix unconditionally, misresolving `repo/repo/__init__.py` -> `__init__.py`.
  - Windows `Case-Sensitivity` bypass in `TaskConstraints` (`constraints.py:105-165`, `controller.py:712,747,1108`) lets `"readme.md"` bypass protection for `"README.md"`.
  - `WorkspaceWatcher.start()`/`stop()` (`watcher.py:168-205`) lacks lock protection around `Observer` lifecycle and watches excluded dirs (`node_modules`, `.venv`, `.torq`) at OS watch level before filtering in Python.

---

## 10. Persistence Assessment

- **SQLite Session Storage (`ui/session_store.py`):**
  - **Connection Leak (Verified):** Uses `with self._connect() as conn:` without closing `conn`; attempting `db_file.unlink()` immediately after `save_session` raised **`PermissionError`** on Windows (`sqlite_unlink_while_idle_failed: true`).
  - Missing `PRAGMA journal_mode=WAL`, missing `busy_timeout`, non-transactional `_init_schema`, and unhandled `sqlite3.DatabaseError` on corrupt `sessions.db` during app startup (`ui/app.py:602`).
- **JSON Artifacts & Secrets:**
  - `scrub_secrets()` runs **only** on SQLite `save_session()`. `.torq/checkpoints/<run_id>.json`, `.torq/runs/<run_id>/state.json`, and `.torq/knowledge_base.json` persist raw messages/errors/files **unscrubbed**; `scrub_secrets()` also misses GitHub (`ghp_`, `github_pat_`), Anthropic (`sk-ant-`), AWS (`AKIA`), Bearer tokens, and PEM keys.
  - Direct `.write_text()` without atomic temp+`os.replace()` across `RunState`, `latest_<sid>.json`, `projects.json`, `knowledge_base.json`, `manifest.json`, and `.torq/plans/`.
- **Restart & Resume:**
  - SQLite session history restores cleanly across restarts (`restart_session1_history_count: 1`).
  - **Lost on restart:** `state_store["last_paused_run_id"]` resets to `None`, making pending unapproved `.torq/snapshots/<run_id>` changes invisible (`pending_visible_after_restart: 0`), and `RunState.repair_attempts`, `events`, loop history guards, and `attached_files` are lost on checkpoint resume (`checkpoint.py:50-75`). Resuming under a mismatched UI mode runs with wrong mode behavior (`controller.py:370`).

---

## 11. Frontend Assessment (`src/torq_code/ui/index.html`)

- **What Works:** Projects sidebar cleanup & DOM handlers, nested lazy directory tree expansion (`/api/workspace/children`), inline error validation & non-blocking toasts, Settings Configuration & Health modal (`AbortController`, `Retry`, live probe), header `"T"` SVG alignment, and locked central logo + 16-particle circular loading animation (verified live across 2+ `3.8s` cycles with zero console errors).
- **Verified Defects:**
  1. **[P0] XSS via `marked.parse()` + unescaped HTML interpolations** (`1696-1743`, `2736-2757`, `2840`, `2864`, `3186`).
  2. **[P1] External CDN Single Points of Failure (`index.html:30-37`):** `cdn.tailwindcss.com`, `cdn.jsdelivr.net/npm/marked/marked.min.js` (unpinned), `cdnjs.cloudflare.com`, `fonts.googleapis.com` — no local bundles, no SRI hashes; **Web UI fails completely offline**.
  3. **[P1] Snapshot Save Bypass:** Editing/saving a file while `is_pending: true` in `#file-modal` (`3637-3658`) writes directly to host disk (`/api/file/save`) instead of the snapshot.
  4. **[P1] Duplicate SSE Listener (`2559-2560`):** Both `es.onmessage` and `es.addEventListener('message', ...)` handle `event: message`, firing `handleLiveRunEvent()` twice per event.
  5. **[P2] Broken/Dead Features:** Voice mic button (`577`) shows placeholder `alert()`, `openInIDE()` (`1530`) calls non-existent `/api/open-ide` (404), `fetchSessions()` (`1584-1605`) targets missing DOM IDs `#sessions-counter`/`#sessions-list`, Working Memory drawer retains stale state across new/cleared sessions (`1556-1676`), historical agent cards keep `Approve & Apply` bars active forever (`2743`), `confirmOfflineToggle` checks `data.error` instead of `data.warning` (`4249`), and mobile/keyboard accessibility gaps exist (`hidden sm:flex` search, hover-only file actions).

---

## 12. Performance & Stability Assessment

*(Only directly observed/measured timings reported; no synthetic benchmarks.)*

- **Measured Startup & Health Timing:**
  - `GroqProvider.health_check()` (live metadata): **`957.4 ms`**
  - `OllamaProvider.health_check()` (stopped local service): **`2,525.6 ms`**
  - **`GeminiProvider.health_check()` (live metadata): `60,089.7 ms` (~60s stall)** due to missing client/request timeout (`providers/gemini_provider.py:406`).
- **Concurrency & Resource Leaks:**
  - **Synchronous I/O on async FastAPI loop:** `search_endpoint`, `WorkspaceSnapshotManager`, `ToolRegistry` filesystem/mutation handlers, and `SQLiteSessionStore` execute blocking disk/DB operations on the event loop, freezing concurrent HTTP/SSE traffic.
  - **Unbounded Memory Growth:** `active_runs` (`ui/app.py:556`), `RunEventBroadcaster._history/_sequences` (`events.py:60-66`), and `ModelGateway._switch_events` never evict historical entries. `RunEventBroadcaster.subscribe()` (`events.py:160-173`) hangs indefinitely when subscribing after a run completes. `WorkspaceWatcher` listener is never unregistered on lifespan shutdown (`ui/app.py:468-473`).

---

## 13. API, Configuration & Dependency Assessment

- **API (`ui/app.py`, 39 routes):** `POST`/`DELETE` routes validate `X-TORQ-Token`, `Host`, and browser `Origin`/`Referer`. Weaknesses: `GET /api/*` routes lack token auth, IPv6 `[::1]:8000` returns `403`, raw `str(e)` leaks internal paths/errors across 10+ handlers, `TaskRequest.run_id`/`session_id` lack regex validation, and `TaskRequest.max_iterations` lacks bounds (`ge`/`le`).
- **Configuration & Env:** Root `.env.example` is deleted; no schema warning when invalid/placeholder defaults are used; `compose.yaml` uses `--host 0.0.0.0` (conflicting with `app.py` localhost-only `Host`/`CORS` rules).
- **Dependencies & Supply Chain (`pyproject.toml`):**
  - Installed environment runs `pytest 9.1.1` against `pyproject.toml` constraint `pytest>=8.0,<9.0` (indicating un-isolated global Python installation). `pip check` reported `"No broken requirements found."`
  - Unbounded runtime versions (`fastapi>=0.110.0`, `uvicorn>=0.28.0`, `structlog>=24.0`), no lockfile (`uv.lock`/`requirements.txt`), unpinned `FROM python:3.11-slim` + unpinned `pip install pytest` in `Dockerfile`/`docker/sandbox.Dockerfile`, and unpinned `@latest` `marked.min.js` CDN.
  - Known CVE scanning (`pip-audit`) was not installed/run (`Unable to verify CVE status offline`).

---

## 14. Deployment Infrastructure Assessment

- **What Exists:** `pyproject.toml` (hatchling build + `torq` entrypoint), `Dockerfile` (multi-stage non-root image running `torq doctor`), `docker/sandbox.Dockerfile` (non-root `sandboxuser` + `pytest`), `compose.yaml` (`torq-ui`, `torq-cli`), and `.github/workflows/ci.yml` (`ubuntu-latest`, Python 3.11–3.13 tests + Docker image build).
- **Deployment Gaps Blocking Private Beta / Production:**
  1. **No Windows / Desktop Packaging:** No `.exe`, MSI, MSIX, installer script, tray supervisor, or bundled local Python/UI asset distribution.
  2. **Broken Offline Web UI:** Relies on 5 external internet CDNs.
  3. **Untrusted CWD Dockerfile Build Risk:** Packaged wheels lack `docker/sandbox.Dockerfile` in `packages = ["src/torq_code"]`, falling back to `Path.cwd()`.
  4. **CI Quality Blind Spots:** `.github/workflows/ci.yml` never runs `ruff` or `mypy` (declared in `[project.optional-dependencies].dev`), never tests Windows, never smoke-tests `torq ui` HTTP endpoints, and `docker/compose` healthchecks `torq doctor` even on `torq-ui`.
  5. **Containerized `torq-ui` Contradiction:** Inside `compose.yaml` `torq-ui`, there is no Docker socket mounted safely for nested sandboxing, `ALLOW_CLOUD_INFERENCE=false` + `OLLAMA_BASE_URL=host.docker.internal` fails unless host Ollama listens on non-loopback (`0.0.0.0`), and `Host` middleware rejects Docker service hostnames.

---

## 15. Automated Test Results

Executed `pytest tests/unit tests/integration -v --tb=short` (no code changes):

- **Result:** **`246 passed, 8 skipped`** in `36.08s` (`pytest 9.1.1`, Python `3.13.12`, Windows).
- **All 8 Skipped Tests (Docker Daemon Offline):**
  - `tests/unit/test_docker_manager.py::test_docker_harmless_verification_job` (SKIPPED)
  - All 7 tests in `tests/integration/test_sandbox_e2e.py` (SKIPPED)
- **Additional Regression Suite Verified After Animation Work (`test_signature_processing_animation.py` + `test_ui.py` + `test_project_workspace_settings_repair.py`):** **37 passed** in `21.07s` + `node --check` **`JS_OK`**.
- **Test Gaps:** Almost all controller/gateway integration tests (`test_four_model_integration.py`, `test_ui.py`, `test_backend_stabilization.py`, `test_ask_synthesis_and_fallback.py`) run against **mocked provider adapters**; there is no CI execution of `ruff`/`mypy`, no automated Playwright frontend XSS/E2E suite, no Windows NTFS junction tests in `tests/unit/test_workspace.py` for search/snapshot diffing, and no concurrent multi-run stress tests.

---

## 16. End-to-End Test Results (Scenarios 1–10)

*(Executed cleanly inside disposable `%TEMP%\torq_audit_run_*` and `%TEMP%\torq_audit_extra_*` fixtures; controller scenarios 1–4 and 6 used deterministic scripted LLM outputs against real `AgentController`, `ToolRegistry`, `WorkspaceSnapshotManager`, `SQLiteSessionStore`, and FastAPI `TestClient` / `AsyncClient` — explicitly distinguished from live LLM inference.)*

| Scenario | Execution Type | Expected Behavior | Actual Observed Behavior | Status | Supporting Evidence |
|---|---|---|---|---|---|
| **1. Basic Coding Task** (`calc.py`) | Mocked LLM + Real Controller & Snapshot | Create `calc.py` in snapshot; write to host only after approval | Created inside snapshot (`host_before_approve: false`), written after `apply_snapshot` (`host_after_approve: true`, `phase: "completed"`) | **PASS** *(Controller)* / *(UI only; CLI `torq run` skips apply)* | `s1_calc`, `cli/__init__.py:290-320` |
| **2. Multi-File Dev** (`pkg/` + `main.py`) | Mocked LLM + Real Controller & Snapshot | Create package + entry file working together | `pkg/__init__.py`, `pkg/ops.py`, `main.py` staged and applied cleanly (`all_exist: true`, `phase: "completed"`) | **PASS** *(Controller)* | `s2_multifile` |
| **3. Modify Existing Project** | Mocked LLM + Real Controller & Snapshot | Edit `app.py` without harming `keep.py` | `app.py` updated (`"hello"` present), `keep.py` preserved (`UNTOUCHED = True`), `phase: "completed"` | **PASS** *(Controller)* | `s3_modify` |
| **4. Debugging + Sandbox Pytest** | Real Docker Check (Daemon Stopped) | Run `test_buggy.py`, interpret failure, fix bug | `run_pytest` failed closed: `"Error: Sandbox Not Available: Docker daemon is not running or unreachable..."`; live fix/retest blocked by stopped Docker Desktop | **BLOCKED** *(Docker Desktop stopped)* | `s4_debug_docker_stopped`, `test_sandbox_e2e.py` skipped |
| **5. Workspace Isolation** | Real FastAPI `TestClient` | Switching workspace isolates files & context | `ws5_a` showed `["a.py"]`; after switch `ws5_b` showed `["b.py"]` (`isolated: true`) | **PASS** | `s5_isolation` |
| **6. Provider Fallback** | Mocked Provider Error + Real `ModelGateway` | Failover Gemini `429` -> Groq preserving context | `fallback_used: true`, `requested_provider: "gemini"`, `active_provider: "groq"`, `context_preserved: true` | **PASS** *(Mocked; note `qwen*`->Ollama & safety refusal fail)* | `s6_fallback` |
| **7. Cancellation (`cancel_discard`)** | `httpx.AsyncClient` + Suspended Run | Discard run & snapshot without setting paused state | Returned **`phase: "paused"`** and set **`last_paused_run_id: "run-cancel-7"`** instead of `CANCELLED` | **FAIL** | `s7_cancel_discard`, `ui/app.py:1683-1699` |
| **8. Persistence Across Restart** | Simulated Restart (`create_ui_app` reload) | Restore session history & pending snapshots | `session-1` restored `1` turn (`restart_session1_history_count: 1`), **but** unapproved paused snapshot invisible (`pending_visible_after_restart: 0`) | **PARTIAL FAIL** | `s8_restart` / extra check |
| **9. Concurrent Sessions** | `httpx.AsyncClient` (`asyncio.gather`) | Reject (`409`) or isolate concurrent runs | Both `/api/task` calls returned **`200`**, overwriting global `state_store["active_run_id"]` concurrently | **FAIL** | `s9_concurrent_sessions`, `ui/app.py:1433-1579` |
| **10. Invalid Input & Traversal** | Real `ToolRegistry` & `TestClient` | Reject malformed args, `../../`, missing ws, `.env` | `ToolValidationError` raised, `traversal_success: false`, `bad_workspace_status: 400`, `secret_file_status: 400` *(except `SearchInFilesTool` NTFS junction & `.env ` trailing space fail!)* | **PARTIAL PASS** | `s10_invalid_inputs`, security tests |

---

## 17. Security Findings Summary & Prioritized Issue Register

*(Finding types: **V** = Verified Defect, **R** = Potential Risk, **M** = Missing Implementation, **I** = Improvement)*

| ID | Sev | Type | Component | Description & Reproduction | File / Location | Blocks Deploy? |
|---|---|---|---|---|---|---|
| **AUD-01** | **P0** | V | Frontend (`index.html`) | Stored/Reflected XSS via unsanitized `marked.parse()` + unescaped fields (`changed_files`, `run_id`, `mode`, `memory`) + `&#039;` breakout in inline `onclick`, escalating to full `X-TORQ-Token` API takeover | `ui/index.html:6,9-28,31,1696-1743,2736-2865,3186` | **Yes (Beta/Prod)** |
| **AUD-02** | **P0** | V | Host Execution (`ui/app.py`) | `POST /api/ide/open` passes `ws_root` to `cmd.exe /c code <ws_root>`, allowing shell metacharacter host command injection | `ui/app.py:1912-1922, 901` | **Yes (Beta/Prod)** |
| **AUD-03** | **P0** | V | Host Execution (`ui/app.py`) | `POST /api/branch/switch` executes raw `git checkout <branch>` -> flag injection + host `.git/hooks/post-checkout` RCE | `ui/app.py:1133-1143` | **Yes (Beta/Prod)** |
| **AUD-04** | **P0** | V | Docker Manager | Packaged `_find_sandbox_dockerfile()` falls back to `Path.cwd()/docker/sandbox.Dockerfile`, building untrusted repo Dockerfiles | `execution/docker_manager.py:124-134, 161-178` | **Yes (Beta/Prod)** |
| **AUD-05** | **P0** | V | Snapshot / Checkpoint | Unvalidated `run_id` / `session_id` allows `../../` path traversal out of `.torq/snapshots/` & `shutil.rmtree` *(Reproduced)* | `ui/app.py:64-65,1820-1859`; `snapshot.py:61-64`; `checkpoint.py:100,137` | **Yes (Beta/Prod)** |
| **AUD-06** | **P0** | V | Tools / Search / Sandbox Diff | File symlinks & Windows NTFS junctions (`mklink /J`) leak host files via `SearchInFilesTool`, `GET /api/search`, and container `/workspace:rw` `calculate_snapshot_diff` *(Junction leak reproduced)* | `tools/filesystem.py:227-246,325-341`; `ui/app.py:1326-1353`; `execution/sandbox.py:155-182` | **Yes (Beta/Prod)** |
| **AUD-07** | **P0** | V | Snapshot Apply (`snapshot.py`) | `apply_snapshot()` deletes untouched `>10MB` binaries skipped by `create_snapshot()`, symlink/junction dirs, & concurrent host files via `shutil.rmtree` *(10MB deletion reproduced)* | `workspace/snapshot.py:104,184-210,257-283` | **Yes (Beta/Prod)** |
| **AUD-08** | **P0** | V | Gateway (`model_gateway.py`) | `ProviderSafetyRefusalError` silently fails over to fallback provider in default cascade mode *(Reproduced)* | `gateway/model_gateway.py:248` | **Yes (Beta/Prod)** |
| **AUD-09** | **P0** | V | UI Task Runner (`ui/app.py`) | Non-`CancelledError` controller exceptions raise `UnboundLocalError` on `state` in `finally:`, locking `active_run_id`; `cancel_discard` forces `PAUSED` instead of `CANCELLED` & drops cleanup *(Both reproduced)* | `ui/app.py:1668-1713, 1895-1903`; `controller.py:810,954,1464` | **Yes (Beta/Prod)** |
| **AUD-10** | **P1** | V | CLI (`cli/__init__.py`) | `torq run` and `torq chat` never call `apply_snapshot`, leaving all `AGENT` edits trapped in `.torq/snapshots/` | `cli/__init__.py:290-320, 421-433` | **Yes (Alpha/Beta)** |
| **AUD-11** | **P1** | V | Frontend Assets (`index.html`) | Five external un-bundled CDNs (`tailwindcss`, `@latest marked`, `hljs`, `fontawesome`, `fonts`) break Web UI offline & lack SRI | `ui/index.html:30-37` | **Yes (Beta/Prod)** |
| **AUD-12** | **P1** | V | API Middleware (`ui/app.py`) | `GET /api/file`, `/api/search`, `/api/sessions*` unauthenticated (`200`); IPv6 `[::1]:8000` rejected (`403`) due to `.split(":")` *(Reproduced)* | `ui/app.py:487-537` | **Yes (Beta/Prod)** |
| **AUD-13** | **P1** | V | Persistence (`session_store.py`) | `SQLiteSessionStore` leaks open `sqlite3.Connection` on every call (`PermissionError` on idle unlink); missing WAL, `busy_timeout`, atomic JSON writes; secrets unscrubbed in checkpoints/runs/KB *(Lock leak reproduced)* | `ui/session_store.py:66-73`; `checkpoint.py:133`; `state.py:192`; `ui/app.py:597` | **Yes (Beta/Prod)** |
| **AUD-14** | **P1** | V | Gateway (`model_gateway.py`) | Requesting Ollama `"qwen*"` aborts cascade with `ProviderAuthError` if `GROQ_QWEN_API_KEY` empty *(Reproduced)*; `OllamaProvider` ignores `request.model`; `ModelRegistry` mutates globals; `GeminiProvider.health_check()` lacks timeout (`60.09s` measured) | `gateway/model_gateway.py:158-171`; `ollama_provider.py:193-222`; `gemini_provider.py:406` | **Yes (Beta/Prod)** |
| **AUD-15** | **P1** | V | Concurrency (`ui/app.py`) | Concurrent `/api/task` runs both return `200` *(Reproduced)* and collide on global `state_store["active_run_id"]`, `ws_root`, & shared unlocked `CircuitBreaker` | `ui/app.py:544-556, 1434-1580`; `circuit_breaker.py:43-97` | **Yes (Beta/Prod)** |
| **AUD-16** | **P1** | V | Agent Controller | Broken mutation loop-guard `break` before `append`, narrow cycle check, no SSE event on 4-call halt, Plan auto-approval leak across tasks, `ApprovalRequestAction` feedback bug, final-iteration guard bypass | `agent/controller.py:742-905, 972-994, 1049-1133, 1484-1495` | **Yes (Beta/Prod)** |
| **AUD-17** | **P1** | V | Security / Windows / Sandbox | Windows `.env ` trailing-space bypass (`False` reproduced); `TaskConstraints` case-sensitive on Windows; `DeleteDirectoryRecursiveTool` ignores nested `.env`/`.git`; `RunPytestTool` CLI flag injection; `docker run -i` inherits `stdin` | `workspace/__init__.py:217`; `constraints.py:105-165`; `mutations.py:399-456`; `testing.py:53-120`; `sandbox.py:77,139,149` | **Yes (Beta/Prod)** |
| **AUD-18** | **P1** | V | Config & Onboarding | Root `.env.example` deleted (`torq init` fails); `allow_cloud_code_context`, `tool_timeout_seconds`, `max_file_read_bytes` unused; `shared_gateway` ignores runtime `Settings` changes | `.env.example` missing; `cli/__init__.py:448`; `config/__init__.py:68-80`; `ui/app.py:482` | **Yes (Beta/Prod)** |
| **AUD-19** | **P2** | V | Frontend & Event Loop | Duplicate `EventSource` handler doubles live UI events; file editor saves pending snapshot edits to host disk; dead mic button & 404 `/api/open-ide`; missing session switcher DOM; blocking sync I/O stalls async loop; `active_runs` & broadcaster memory leak | `ui/index.html:577,1530,1584,2559,3637`; `agent/events.py:60-173`; `ui/app.py:556,1304` | No (Beta polish) |
| **AUD-20** | **P2** | M | Gateway / Deploy / CI | No LLM streaming despite `supports_streaming=True`; no context window compaction; no lockfile / Windows installer; `compose.yaml` `0.0.0.0` vs `Host` conflict; CI skips `ruff` & `mypy`; unpinned Docker base tags | `pyproject.toml`; `compose.yaml`; `.github/workflows/ci.yml`; `Dockerfile` | **Yes (Prod)** |
| **AUD-21** | **P3** | V/I | Code Hygiene | Unused imports/shims, 4x JSON action parser duplication, 3x `_handle_remove_readonly`, hardcoded `calculator.py` in `determine_adaptive_budget`, docstring/standard emoji contradiction | `agent/controller.py`; `providers/*`; `docs/standards/RESPONSE_FORMAT_STANDARDS.md` | No |

---

## 18. Final Deployment Readiness Scorecard

| Category | Score | Key Evidence Justification |
|---|---:|---|
| Architecture & Code Quality | **5.5 / 10** | Clean contract separation (`gateway/__init__.py`), but crippled by 1,170-line `execute_task`, 4x duplicated JSON extractors, global singletons, and unwired settings. |
| Agent Execution Engine | **5.5 / 10** | Solid `ASK`/`PLAN`/`AGENT` concept & snapshot concept, but loop-guard `break` bug, false constraints regex, unapproved Plan persistence leak, cancellation crash, and incomplete resume state. |
| LLM Integration | **5.0 / 10** | Multi-provider cascade & `thought_signature` preservation work in mocks, but safety-refusal failover bypass (P0), `"qwen*"`->Ollama abort (P1), ignored `request.model` in Ollama, `60s` Gemini health hang, no streaming, and no token budgeting. |
| Tool System | **5.5 / 10** | Good schema/permission separation & single-file boundary checks, but broken by NTFS junction/symlink search leaks (P0), sync blocking I/O, nested-secret `rmtree`, and `testing.py` flag injection. |
| Docker Sandbox & Security | **3.5 / 10** | Strong `--network none`/non-root/readonly base flags, invalidated by untrusted CWD Dockerfile build, host `cmd.exe` & git hook RCE, XSS+CSRF token escalation, `run_id` traversal, and container diff symlink read (and Docker suite unverified locally with daemon stopped). |
| Filesystem & Workspace | **5.0 / 10** | Safe leaf validation & clean `projects.json` isolation, undermined by `apply_snapshot` `>10MB` binary deletion (P0), NTFS junction leak, `.env ` bypass, and basename prefix collision. |
| Persistence & Memory | **4.5 / 10** | SQLite session persistence survives restarts (`session-1`), but leaks open SQLite connections (P1), lacks WAL/atomic JSON writes, leaks unscrubbed secrets to checkpoints/runs/KB, and hides pending snapshots on restart. |
| Frontend & UX | **5.5 / 10** | Polished dark UI, lazy tree, and crisp refined loading animation verified live, but suffers stored XSS via `marked.parse()`, offline breakage via 5 CDNs, duplicate SSE handlers, snapshot-save leak, and dead buttons (`mic`, `openInIDE`, session list). |
| Performance & Stability | **4.5 / 10** | Measured `60.09s` Gemini probe stall, sync I/O blocking FastAPI event loop, `UnboundLocalError` run lockups, concurrent `/api/task` `state_store` overwrite, and unbounded `active_runs` / broadcaster leaks. |
| Testing & QA | **6.0 / 10** | Strong 246-test unit suite covering contracts & regressions, but heavy mocking of LLM/controller workflows, 8 skipped Docker E2E tests (daemon offline), and missing CI `ruff`/`mypy`/security/UI-XSS checks. |
| Configuration & Dependencies | **4.5 / 10** | `Settings` redacts secrets in logs/display, but `.env.example` is deleted, critical privacy/timeout flags are unused, dependencies lack upper bounds/lockfiles, and `pytest 9.1` conflicts with `pyproject.toml`. |
| Deployment Infrastructure | **3.5 / 10** | Has `Dockerfile`, `compose.yaml`, and basic GitHub Actions CI, but lacks Windows packaging/installer, bundled offline frontend assets, working container UI networking, and reproducible pinned builds. |
| **Overall Assessment (Weighted by Blocker Rule)** | **4.9 / 10** | **Cannot average away P0 blockers:** XSS token theft, host RCE paths, NTFS/symlink leaks, destructive snapshot deletions, and safety/cancellation failures block any external deployment. |

---

## 19. Final Deployment Verdicts (Unambiguous)

1. **Local Developer Installation:** **Level 2 — Controlled Developer Alpha**  
   Usable internally on **trusted repositories** by developers who have Python `>=3.11`, internet access for frontend CDNs, and Docker Desktop running — **with caveats** (use Web UI rather than CLI `torq run` for Agent edits, do not open untrusted git repos).
2. **Controlled Private Beta:** **NOT READY (Currently Blocked at Level 2)**  
   Explicit P0/P1 blockers preventing Level 3: **AUD-01 through AUD-18** (XSS + token theft, host `cmd.exe`/git/Dockerfile RCE, NTFS junction/symlink reads, `run_id` traversal, `apply_snapshot` binary deletion, safety-refusal failover, `UnboundLocalError`/`cancel_discard` bugs, CLI stranded snapshots, external CDN offline breakage, SQLite connection leak, and missing `.env.example`).
3. **Public Production Distribution:** **NOT READY (Blocked at Level 2)**  
   Requires all P0/P1 fixes plus signed/pinned local packaging (bundled UI assets, lockfile, Windows desktop/wheel distribution), per-session isolated execution state, container hardening/orphan sweeps, and full CI quality/security/E2E gates.

---

## 20. Phased Remediation Roadmap (Plan Only — Do Not Implement During Audit)

### Phase 1 — Critical Blockers (P0: Security, Data Loss & Crashes)
1. **Sanitize Frontend HTML & Lock Down Tokens (`AUD-01`, `AUD-12`)**
   - *Solution:* Bundle DOMPurify locally and sanitize all `marked.parse()` output; escape all dynamic card/drawer fields; replace inline `onclick="..."` string bindings with `data-*` + `addEventListener`; protect sensitive `GET /api/*` routes with session auth and fix `[::1]` host parsing via `urllib.parse` / bracket-aware parsing.
   - *Files:* `src/torq_code/ui/index.html`, `src/torq_code/ui/app.py`.
   - *Verification:* Automated XSS payload tests across markdown + file paths + `run_id`, unauthenticated `GET` returning `401`, IPv6 `Host: [::1]:8000` returning `200`.
2. **Eliminate Host RCE & Untrusted Builds (`AUD-02`, `AUD-03`, `AUD-04`)**
   - *Solution:* Replace `cmd.exe /c code` with direct executable lookup or strict metacharacter rejection (`CREATE_NO_WINDOW`); validate git refs with `git check-ref-format`, pass `--`, and inject `-c core.hooksPath=/dev/null` (or disable hook execution) in `/api/branch/switch`; bundle `sandbox.Dockerfile` via `importlib.resources` inside `src/torq_code/` and remove `Path.cwd()` fallback.
   - *Files:* `src/torq_code/ui/app.py`, `src/torq_code/execution/docker_manager.py`, `pyproject.toml`.
   - *Verification:* Regression tests with crafted `& calc`, `--orphan`, and malicious CWD `docker/sandbox.Dockerfile`.
3. **Fix Path Traversal, Symlink/Junction Escapes & Destructive Snapshot Deletes (`AUD-05`, `AUD-06`, `AUD-07`)**
   - *Solution:* Enforce `^[A-Za-z0-9_-]{1,64}$` on `run_id`/`session_id`; apply `is_symlink_or_junction()` + resolved workspace containment + file size cap to `SearchInFilesTool`, `SearchFilesTool`, `/api/search`, `DockerSandboxManager.create_workspace_snapshot()`, and `calculate_snapshot_diff()`; base `WorkspaceSnapshotManager.apply_snapshot()` deletions strictly on tracked `manifest.json` captured files (never deleting skipped `>10MB` binaries, excluded/symlink dirs, or concurrent user additions).
   - *Files:* `src/torq_code/workspace/snapshot.py`, `src/torq_code/tools/filesystem.py`, `src/torq_code/execution/sandbox.py`, `src/torq_code/ui/app.py`.
   - *Verification:* Windows `mklink /J` leak tests returning zero matches, `>10MB` binary preservation tests, `../../` `run_id` returning `422`/`400`.
4. **Fix Safety Refusal Failover, Task `finally` Crash & `cancel_discard` (`AUD-08`, `AUD-09`)**
   - *Solution:* Raise `ErrorAction.SURFACE` (`ProviderSafetyRefusalError`) unconditionally in `ModelGateway.complete`; initialize `state: Optional[RunState] = None` before `try:` in `ui/app.py:execute_task`; handle `cancellation_token.action_type == "cancel_discard"` distinctly (discard snapshot, preserve `RunPhase.CANCELLED`, publish terminal SSE event) and guard synthesis/Docker awaits cleanly.
   - *Files:* `src/torq_code/gateway/model_gateway.py`, `src/torq_code/ui/app.py`, `src/torq_code/agent/controller.py`.
   - *Verification:* Empirical `ProviderSafetyRefusalError` raise test, forced `RuntimeError` inside `execute_task`, async `cancel_discard` state/SSE assertions.

### Phase 2 — Core Reliability & Essential Missing Safeguards (P1)
5. **Fix CLI Snapshot Application & Restoration (`AUD-10`, `AUD-18`)**
   - *Solution:* Prompt/apply snapshots in `torq run` and `torq chat` (`WorkspaceSnapshotManager.apply_snapshot` on approval, `discard_snapshot` on rejection); bundle template `.env.example` in `src/torq_code/` for `torq init`; enforce `allow_cloud_code_context`, `tool_timeout_seconds`, and `max_file_read_bytes`; stop duplicating stale startup `Settings` in `shared_gateway`.
6. **Fix Gateway Model Routing, Health Timeouts & Concurrency Locking (`AUD-14`, `AUD-15`)**
   - *Solution:* Do not route non-Groq `"qwen*"` requests (e.g. `qwen2.5-coder:7b`) through `GROQ_QWEN_API_KEY` check; honor `request.model` in `OllamaProvider`; clone specs in `ModelRegistry.get_all_models`; enforce timeouts on `GeminiProvider.health_check()` and align `GroqProvider` timeout/retries; isolate `CircuitBreaker` per provider key with async lock; reject (`409`) or isolate concurrent `/api/task` runs per workspace/session.
7. **Fix Agent Controller Loop Guards, Mode Permissions & Plan Handoff (`AUD-16`, `AUD-17`)**
   - *Solution:* Always append to `tool_call_history` before `break`; detect alternating cycles; publish terminal SSE events on 4-call halts & clarifications; compare normalized full relative paths (`os.path.normcase` on Windows) in `TaskConstraints` and strip trailing dots/spaces in `is_secret_path()`; protect nested `.env`/`.git` during `shutil.rmtree`; validate `testing.py` args against leading `-`; gate `AGENT` plan injection behind explicit user plan approval.
8. **Harden SQLite Connections & Secret Scrubbing (`AUD-13`)**
   - *Solution:* Close every `sqlite3.Connection` cleanly (`contextlib.closing`), enable WAL + `busy_timeout`, wrap migrations in `BEGIN IMMEDIATE`, scrub secrets across checkpoints/run states/knowledge base/SSE errors (expanding regexes), and write all JSON/Markdown via temp-file + `os.replace()`.
9. **Eliminate External CDN Dependency in Web UI (`AUD-11`)**
   - *Solution:* Bundle compiled Tailwind CSS, pinned `marked`, `dompurify`, `highlight.js`, and fonts/icons locally under `src/torq_code/ui/static/`.

### Phase 3 — Production Engineering & Ops
10. **Deployment, Container Hardening & CI Gates (`AUD-20`)**
    - *Solution:* Pass `--memory-swap`, drop `-i` with `stdin=DEVNULL`, label containers for orphan startup/shutdown sweeps, fix container `compose.yaml` healthcheck/host rules, add `ruff` + `mypy` + JS syntax + Docker E2E gates to `.github/workflows/ci.yml`, generate a pinned lockfile (`uv.lock`/`requirements.txt`), and build signed/reproducible wheel + standalone Windows distribution artifacts.

### Phase 4 — Quality, Performance & UX Optimization (P2/P3)
11. **Async Non-Blocking I/O, Memory Cleanup & Frontend Polish (`AUD-19`, `AUD-21`)**
    - *Solution:* Move heavy filesystem walks/snapshot copies/SQLite ops to `asyncio.to_thread`; prune `active_runs` & `RunEventBroadcaster._history` and close completed SSE streams; remove duplicate `es.addEventListener('message', ...)`; route snapshot edits back to snapshot rather than host; render session switcher DOM and clean up dead buttons (`mic`, `openInIDE`), and decompose `AgentController.execute_task`.

---

## 21. Final Go / No-Go Recommendation

- **Local Developer Alpha (Internal Trusted Repos):** **CONDITIONAL GO** *(with documented warning against CLI `torq run` snapshot loss and untrusted repositories)*.
- **Controlled Private Beta (External Testers):** **NO-GO** until **Phase 1 (P0)** and **Phase 2 (P1)** items are implemented and re-verified end-to-end with Docker Desktop online.
- **Public Production Distribution:** **NO-GO** until **Phases 1–3** are complete and validated on clean-machine installations.
