# TORQ CODE v0.2.0 — Implementation & Remediation Log

**Branch:** `feature/v0.2.0-remediation`  
**Base Checkpoint Commit:** `2acc2a63ebbe87d3fefdcadb23de63204c460879`  
**Protected Backup Branch:** `backup/pre-v0.2.0` (verified present local & remote; untouched)  
**Target Standard:** AIVAR Innovations Project 1 (`TORQ CODE v0.2.0`)

---

## MILESTONE 0 — Repository & Baseline Inspection (Completed)

- **Git Preflight:** Active branch `feature/v0.2.0-remediation`, clean working tree at `2acc2a63ebbe87d3fefdcadb23de63204c460879`, `backup/pre-v0.2.0` intact.
- **Toolchain & Environment Check:**
  - Python `3.13.12` (`pytest 9.1.1`)
  - Node.js & npm present (`C:\Program Files\nodejs\node.exe`, `npm.ps1`)
  - Docker Engine `29.8.2` running (`torq-sandbox:latest`, `torq-code:latest` available)
  - Ollama executable present at `C:\Users\admin\AppData\Local\Programs\Ollama\ollama.EXE` (stopped until started)
  - `ruff`, `mypy`, `pip-audit`: not installed globally (`NOT_FOUND`)
- **Baseline Suite (`pytest tests/unit tests/integration -v --tb=short`):** **`254 passed` in `46.32s`** (0 skipped; live Docker sandbox tests ran cleanly with Docker Desktop active).
- **Documents Reviewed:**
  - `docs/reports/TORQ_CODE_DEPLOYMENT_READINESS_AUDIT.md` (P0: `AUD-01`..`AUD-09`, P1: `AUD-10`..`AUD-18`, P2/P3: `AUD-19`..`AUD-21`)
  - `docs/reports/PROJECT_WORKSPACE_SETTINGS_REPAIR.md`

---

## MILESTONE 1 & MILESTONE 2 — P0 Security Remediation & Verification (Completed)

| Finding | Root Cause | Implementation Fix | Files Modified | Regression Evidence |
|---|---|---|---|---|
| **AUD-01** | Unsanitized `marked.parse()`, unescaped template fields (`f.path`, `m.path`, `response.mode`), and `onclick` string interpolation | Vendored local `src/torq_code/ui/static/vendor/purify.min.js` served at `/static`; wrapped `marked.parse()` in strict `DOMPurify.sanitize()`; escaped all card/drawer fields; converted dynamic action buttons to DOM `addEventListener`; added security headers (`nosniff`, `DENY`, `no-referrer`) | `src/torq_code/ui/static/vendor/purify.min.js`, `src/torq_code/ui/app.py`, `src/torq_code/ui/index.html` | `test_aud01_frontend_xss_hardening_dompurify_and_security_headers` PASSED; `node --check` `JS_RC=0` |
| **AUD-02** | `POST /api/ide/open` passed `ws_root` to `cmd.exe /c code` | Direct IDE binary lookup (`Code.exe` / `shutil.which`) invoked via `popen_safe([exe, str(ws_path)])` without `cmd.exe /c` shell | `src/torq_code/ui/app.py` | `test_aud02_ide_open_blocks_shell_command_injection` PASSED |
| **AUD-03** | `POST /api/branch/switch` ran raw `git checkout <branch>` | Validated branch names (disallowing leading `-`, whitespace, control chars, `..`, `@{`), ran `git check-ref-format --branch`, and disabled `.git/hooks` via `-c core.hooksPath=<devnull>` | `src/torq_code/ui/app.py` | `test_aud03_branch_switch_blocks_flag_injection_and_hooks` PASSED |
| **AUD-04** | `DockerHealthManager._find_sandbox_dockerfile()` fell back to `Path.cwd()/docker/sandbox.Dockerfile` | Packaged `src/torq_code/execution/sandbox.Dockerfile` via `importlib.resources` / package sibling and removed CWD fallback | `src/torq_code/execution/sandbox.Dockerfile`, `src/torq_code/execution/docker_manager.py` | `test_aud04_docker_manager_ignores_untrusted_cwd_dockerfile` PASSED |
| **AUD-05** | Unvalidated `run_id` / `session_id` escaped `.torq/snapshots/`, `.torq/checkpoints/`, `.torq/runs/` | Added `validate_safe_identifier()` across snapshots, checkpoints, `RunState.save_to_disk()`, Pydantic request validators, and API routes | `src/torq_code/workspace/__init__.py`, `workspace/snapshot.py`, `agent/checkpoint.py`, `agent/state.py`, `ui/app.py` | `test_aud05_run_and_session_id_traversal_blocked` PASSED |
| **AUD-06** | `os.walk` followed Windows NTFS junctions/symlinks; container `calculate_snapshot_diff` read symlinks; Windows trailing space `.env ` bypass | Enforced `followlinks=False`, `is_symlink_or_junction()`, resolved containment, and size caps in `SearchInFilesTool`, `SearchFilesTool`, `/api/search`, `create_workspace_snapshot`, `calculate_snapshot_diff`; normalized trailing `. ` in `is_secret_path()` | `src/torq_code/tools/filesystem.py`, `ui/app.py`, `execution/sandbox.py`, `workspace/__init__.py` | `test_aud06_symlink_and_junction_escapes_blocked_in_search_and_sandbox`, `test_aud06_trailing_space_dot_env_blocked` PASSED |
| **AUD-07** | `WorkspaceSnapshotManager` marked `>10MB` skipped binaries & concurrent host files as deleted and ran `shutil.rmtree` on missing dirs | Recorded baseline `files` + `dirs` in v2 `.torq_meta/manifest.json`; restricted pending deletes and directory cleanup (`rmdir` empty dirs only) to baseline manifest entries | `src/torq_code/workspace/snapshot.py` | `test_aud07_snapshot_apply_preserves_large_binary_and_concurrent_files`, `tests/unit/test_deletion_engine.py` (12/12) PASSED |
| **AUD-08** | `ModelGateway.complete` only surfaced `ErrorAction.SURFACE` when `request.provider` was explicit | Removed `request.provider` guard so `ErrorAction.SURFACE` / `ProviderSafetyRefusalError` raises unconditionally | `src/torq_code/gateway/model_gateway.py` | `test_aud08_safety_refusal_never_fails_over_in_cascade_mode` PASSED |
| **AUD-09** | `execute_task` `finally:` suffered `UnboundLocalError: state`; `CancelledError` ignored `cancel_discard` | Initialized `state = None`, caught non-cancelled exceptions into `RunPhase.FAILED` + `agent.failed` SSE, branched `CancelledError` cleanly on `action_type == "cancel_discard"` | `src/torq_code/ui/app.py` | `test_aud09_task_exception_and_cancel_discard_state_integrity` PASSED |

- **Milestone 2 Gate Verification:** **`74 passed` in `27.06s`** across `test_p0_aud01_to_aud09_regressions.py`, `test_p0_security_remediation.py`, `test_deletion_engine.py`, `test_ui.py`, `test_project_workspace_settings_repair.py`, `test_signature_processing_animation.py`. Local milestone Git commit created.

---

## MILESTONE 3 & MILESTONE 4 — P1 Reliability, Functionality Remediation & Verification (Completed)

| Finding | Root Cause | Implementation Fix | Files Modified | Regression Evidence |
|---|---|---|---|---|
| **AUD-10** | CLI `torq run` & `torq chat` never applied snapshots and left `gateway` open | Added `--apply/--no-apply` & interactive approval confirmation in `torq run` & `torq chat` (`/apply`, `/discard`, Plan handoff), `gateway.aclose()`, and TCP-ready delayed `--open` | `src/torq_code/cli/__init__.py` | `test_aud10_cli_run_apply_and_init_env_example` PASSED |
| **AUD-11** | Web UI depended on 5 external internet CDNs | Compiled `tailwind.min.css` locally and vendored `marked.min.js`, `highlight.min.js`, `github-dark.min.css`, and FontAwesome CSS/webfonts under `src/torq_code/ui/static/vendor/` | `src/torq_code/ui/index.html`, `src/torq_code/ui/static/vendor/*` | `test_aud11_offline_static_assets_no_cdn_urls` PASSED |
| **AUD-12** | Sensitive GET APIs unauthenticated; IPv6 `[::1]:8000` rejected `403` | Protected sensitive `/api/*` GETs via `X-TORQ-Token`/`Bearer`/`?token=`/`HttpOnly SameSite=Strict` cookie; added bracket-aware `_extract_host_only` | `src/torq_code/ui/app.py` | `test_aud12_sensitive_get_auth_and_ipv6_localhost`, updated `test_sqlite_session_persistence_across_restart_and_workspace_switch` PASSED |
| **AUD-13** | `SQLiteSessionStore` leaked open connections (`PermissionError` on unlink), lacked WAL/corrupt recovery, and missed secret patterns | Closed all connections via `closing()`, added WAL + `busy_timeout=5000` + corrupt DB backup/recreation; expanded `scrub_secrets()` (`ghp_`, `github_pat_`, `sk-ant-`, `AKIA`, `Bearer`, PEM); scrubbed checkpoints, `RunState`, `knowledge_base.json`, plans atomically | `src/torq_code/ui/session_store.py`, `agent/checkpoint.py`, `agent/state.py`, `agent/controller.py`, `ui/app.py` | `test_aud13_sqlite_connection_closes_corrupt_recovery_and_secret_scrubbing` PASSED |
| **AUD-14** | `"qwen2.5-coder:7b"` aborted cascade on empty `GROQ_QWEN_API_KEY`; `OllamaProvider` ignored `request.model`; `ModelRegistry` mutated globals; `GeminiProvider.health_check()` had no timeout; `GroqProvider` lacked `Optional` import | Scoped Qwen key gate strictly to Groq Qwen IDs; honored `request.model` in `OllamaProvider`; cloned specs in `ModelRegistry.get_all_models()`; bounded `GeminiProvider.health_check()` (`10s`); added `Optional`, `max_retries=0`, and config timeouts in `GroqProvider`; honored `classified.max_retries` | `gateway/model_gateway.py`, `gateway/model_registry.py`, `providers/gemini_provider.py`, `providers/groq_provider.py`, `providers/ollama_provider.py` | `test_aud14_gateway_qwen_routing_ollama_model_registry_immutability_and_gemini_timeout` PASSED |
| **AUD-15** | Concurrent `/api/task` runs collided on `state_store["active_run_id"]`; `CircuitBreaker` lacked thread lock & `HALF_OPEN` single-probe guard | Returned `409 Conflict` for concurrent active `/api/task` execution; added `threading.RLock()` and `try_acquire()` single-probe lock on `CircuitBreaker` | `src/torq_code/ui/app.py`, `src/torq_code/gateway/circuit_breaker.py` | `test_aud15_concurrent_task_rejection_and_circuit_breaker_half_open_guard` PASSED |
| **AUD-16** | `controller.py` repeated mutation `break` skipped history append, missed alternating `A->B->A->B` cycles & halt SSE, auto-approved Plans, mis-tracked `TOOL_RESULT.success`, and skipped approval ack | Switched mode gate to `ToolMetadata.permission`; appended history before `break`; added `A->B->A->B` detector & halt SSE; introduced `proposed_plan` + explicit `/api/sessions/{sid}/plan/approve` (`approve_plan` flag); fixed `TOOL_RESULT.success` & `ApprovalRequestAction` | `agent/controller.py`, `agent/memory.py`, `ui/app.py`, `ui/index.html` | `test_aud16_agent_cycle_guard_and_explicit_plan_approval_handoff` PASSED |
| **AUD-17** | Windows case sensitivity bypass, `3.11`/`e.g` parsed as filenames, nested `.env`/`.git` in `DeleteDirectoryRecursiveTool`, `RunPytestTool` CLI flag injection | Normalized case-insensitive relative paths via `_paths_match()`; filtered version tokens & abbreviations; scanned recursive deletes for nested secrets/junctions; rejected leading `-`/traversal in testing tools | `agent/constraints.py`, `tools/mutations.py`, `tools/testing.py` | `test_aud17_windows_case_constraints_numeric_filter_nested_delete_and_pytest_flags` PASSED |
| **AUD-18** | Deleted `.env.example`, unused `allow_cloud_code_context`/`tool_timeout_seconds`/`max_tool_result_bytes`, stale `shared_gateway` settings | Restored root & packaged `config/.env.example`; added `contains_code_context` & `allow_cloud_code_context` enforcement; wired `tool_timeout_seconds` & `max_tool_result_bytes` in `ToolRegistry.execute`; synced `shared_gateway._settings` | `.env.example`, `config/.env.example`, `gateway/__init__.py`, `gateway/model_gateway.py`, `tools/registry.py`, `agent/controller.py`, `ui/app.py` | `test_aud18_cloud_code_context_consent_enforced`, `test_aud10_cli_run_apply_and_init_env_example` PASSED |

- **Milestone 4 Full Suite Gate:** **`273 passed` in `47.70s`** (0 skipped; 0 failed; JS syntax `JS_RC=0`), including all 7 live Docker sandbox E2E tests. Local milestone Git commit created.

---

## MILESTONES 5–8 — Agent Loop, Providers/Tools/Sandbox, Memory & Frontend P2 Polish (Completed)

| Scope | Key Changes Implemented | Files Modified | Regression & Tool Verification |
|---|---|---|---|
| **M5: Deep Agent Loop & Checkpoint Determinism** | Added `repair_attempts` and serialized `events` to `RunCheckpoint`, restoring them on resume; removed hardcoded `"calculator.py"` keyword in `determine_adaptive_budget()`; ensured `AGENT` iteration exhaustion with zero changes and `require_target_modification=True` transitions cleanly to `RunPhase.FAILED` and emits `agent.failed` SSE | `src/torq_code/agent/checkpoint.py`, `src/torq_code/agent/controller.py` | `test_milestones_5_to_8_hardening.py` (checkpoint restore + zero-change iteration failure) PASSED |
| **M6: Broadcaster Bounds & Docker Hardening** | Bounded `RunEventBroadcaster._history` and `_sequences` to `<=200` runs FIFO and made `subscribe()` exit cleanly on terminal history replay; hardened `DockerSandboxManager` (removed `-i`, added `stdin=DEVNULL`, `--memory-swap`, `--label torq.sandbox=true`, `asyncio.shield` cleanup, accurate `oom_killed = (not timed_out) and exit_code == 137`); added `DockerHealthManager.cleanup_orphan_containers()` | `src/torq_code/agent/events.py`, `src/torq_code/execution/sandbox.py`, `src/torq_code/execution/docker_manager.py` | `test_milestones_5_to_8_hardening.py` + `tests/integration/test_sandbox_e2e.py` (7/7 live Docker E2E) PASSED |
| **M7: Snapshot Save Routing & UI Lifecycle (`AUD-19`)** | Routed `FileSaveRequest(run_id=...)` edits into paused snapshots rather than clobbering baseline files; restored `last_paused_run_id` across server restarts from checkpoint store + snapshot existence check; offloaded `/api/search` and snapshot approve/discard to `asyncio.to_thread`; unregistered watcher callback cleanly on shutdown; pruned `active_runs`; blocked excluded directories (`.torq`, `.git`, `.venv`) in `/api/workspace/children` | `src/torq_code/ui/app.py` | `test_aud19_frontend_dom_controls_snapshot_save_and_restored_pause` PASSED; `test_workspace_children_lazy_loading_and_traversal_security` PASSED |
| **M8: Frontend Interactive Surface Alignment** | Added `#sessions-list` and `#sessions-counter` DOM containers; wired `openInIDE()` to `POST /api/ide/open`; implemented `SpeechRecognition` voice toggle with graceful `showToast` fallback; displayed `data.warning \|\| data.error` in `confirmOfflineToggle`; removed duplicate `es.addEventListener('message', ...)` listener; cleared Working Memory drawer on `startNewSession()` / `confirmClearChat()` | `src/torq_code/ui/index.html` | `node --check` `JS_RC=0`; `tests/unit/test_ui.py` & `test_milestones_5_to_8_hardening.py` PASSED |

- **Milestone 5–8 Verification Gate:**
  - **Full Pytest Suite (`pytest tests/unit tests/integration -v --tb=short`):** **`278 passed` in `46.70s`** (0 failures, 0 skipped, 0 warnings).
  - **17-Tool Live Inventory Verification:** Executed all 17 registered tools in `create_default_registry()` (`list_files`, `get_project_structure`, `read_file`, `search_in_files`, `search_files`, `search_code`, `create_file`, `write_file`, `edit_file`, `apply_patch`, `rename_file`, `create_directory`, `delete_file`, `delete_directory`, `delete_directory_recursive`, `run_pytest`, `run_python_compile`) plus negative approval-gate (`ToolPermissionError`) and `.env` secret-read blocks — **`17/17 tools succeeded`**.
  - **UI JavaScript Syntax (`node --check`):** `JS_RC=0`.

---

## MILESTONE 9 — Live Provider Verification & End-to-End Demonstrations (Completed)

### Live Multi-Provider Single-Turn Verification

| Canonical Model Spec | Provider | Requested ID | Observed Live Outcome | Latency | Notes / Failover Behavior |
|---|---|---|---|---:|---|
| `groq_gpt_oss_120b` | `groq` | `openai/gpt-oss-120b` | **VERIFIED LIVE** (`'TORQ ONLINE'`, `stop`, 149 tokens) | `1304ms` | Reasoning tokens require `max_tokens > 48`; free-tier rate limits (`8000 TPM` / `200000 TPD`) observed under sustained multi-turn runs |
| `groq_qwen_3_8_27b` | `groq` | `qwen/qwen3.8-27b` | **VERIFIED LIVE** (`'TORQ ONLINE'`) | `651ms` | Free-tier limits (`7000 ITPM` / `1000 OTPM`) and occasional strict XML tool-call `400` triggered cross-model/provider fallback under heavy schemas |
| `ollama_qwen2_5_coder_7b` | `ollama` | `qwen2.5-coder:7b` | **VERIFIED LIVE (Local)** (`'TORQ ONLINE'`) | `14579ms` (cold) | Subsequent warm turns completed in `2–8s`; executed multi-turn coding & tool-calling cleanly with zero egress |
| `gemini_3_8_flash` | `gemini` | `gemini-3.8-flash` | **QUOTA EXHAUSTED ON HOST KEY (`429 RESOURCE_EXHAUSTED`)** | `2618ms` fail-fast | Host free-tier quota (`20 req/day`) exhausted; fixed `GeminiProvider` (`HttpRetryOptions(attempts=1)` + `retryDelay`/`XhYmZs` parser) cutting failover detection from `40+s` timeout to **`3425ms` live failover to Groq** and **`8555ms` failover to Ollama** |

### Live Engineering Bugs Discovered & Remediated in Milestone 9

1. **Gemini Daily Quota Regex & SDK Retry Hang (`src/torq_code/providers/gemini_provider.py`):**
   - `re.search(r"retry.*?(\d+(?:\.\d+)?)", error_str)` misparsed `"13h5m15s"` as `13.0s` (`<= 15s`), causing `ModelGateway` to sleep/retry repeatedly while `google-genai` also performed silent SDK retries.
   - **Fix:** Configured `types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1))` and parsed explicit `retryDelay` seconds and `XhYmZs` durations cleanly so daily quota exhaustion fails over immediately (`2.6s` probe, `3.4s` cascade).
2. **Negative-Clause & Exact-Target Guard in Task Constraints (`src/torq_code/agent/constraints.py`):**
   - Demo 3 revealed two real edge cases: `"do not modify notes.md or legacy.py"` added `notes.md`/`legacy.py` into `target_files`, and bare basename matching let `create_file("tests/test_core.py")` bypass `allow_file_creation=False` when `test_core.py` existed at root.
   - **Fix:** Excluded files named in negative modification clauses (`do not modify/edit/touch ...`) from `target_files` and required exact canonical relative path matching for `create_file` under `allow_file_creation=False`. Verified in `tests/unit/test_m9_live_discoveries.py`.

### Live End-to-End Demonstrations (Demos 1–10)

| Demo | Scenario | Provider / Runtime | Observed Result & Evidence | Elapsed |
|---|---|---|---|---:|
| **Demo 1** | Multi-file Python package (`math_utils/stats.py` + `tests/test_stats.py`) + Docker `pytest` | `ollama/qwen2.5-coder:7b` + Docker | **PASS** — 9 iterations, `RunPhase.COMPLETED`, Docker `run_pytest` passed (`3` files verified) | `155.1s` |
| **Demo 2** | Web App creation (`index.html`, `styles.css`, `app.js`) | `ollama/qwen2.5-coder:7b` | **PASS** — 6 iterations, `RunPhase.COMPLETED`, all 3 frontend files generated & applied | `160.9s` |
| **Demo 3** | Modify existing `core.py`/`test_core.py` preserving `notes.md`/`legacy.py` | `ollama/qwen2.5-coder:7b` + Docker | **PASS** — 6 iterations, `unrelated_unchanged=True` (SHA-256 identical), 0 extra files, Docker `pytest` passed | `57.6s` |
| **Demo 4** | Bug diagnosis & automated Docker test->fix->retest loop (`invoice.py`) | `groq` -> `ollama/qwen2.5-coder:7b` | **PASS** — initial Docker `pytest` failed -> agent patched `invoice.py` -> final `pytest` passed in 4 iterations | `21.7s` |
| **Demo 5** | Plan mode (`0` mutations) -> Explicit `POST /api/sessions/session-1/plan/approve` | `ollama/qwen2.5-coder:7b` + FastAPI | **PASS** — `plan_approved=False` pre-approval, HTTP `200`, `plan_approved=True` post-approval, `greeter.py` untouched | `61.0s` |
| **Demo 6** | Tool error recovery (`missing_helper.py` -> `src/real_helper.py`) | `ollama/qwen2.5-coder:7b` | **PASS** — `1` failed tool call recorded, agent searched workspace and recovered exact value (`'FOUND_IT'`) | `37.4s` |
| **Demo 7** | Multi-provider failure & context preservation across failover | `gemini` -> `groq` & `ollama` | **PASS** — `gemini` 429 cascaded to `groq/openai/gpt-oss-120b` (`3.4s`) and `ollama/qwen2.5-coder:7b` (`8.6s`), retaining `ALPHA-99` across switch | `8.6s` |
| **Demo 8** | SQLite session & paused snapshot restoration across simulated restart | FastAPI + SQLite + Snapshots | **PASS** — custom session persisted in SQLite and `last_paused_run_id='run_demo8_pause'` restored cleanly on `/api/workspace` | `0.2s` |
| **Demo 9** | Hardened Docker sandbox (`--network none`, host immutability, orphan cleanup) | Docker Engine `29.8.2` | **PASS** — outbound HTTP blocked (`exit_code=1`), host SHA-256 unchanged, unified diff captured, orphan cleanup returned integer | `1.9s` |
| **Demo 10** | Full live Uvicorn dashboard workflow driven by headless browser | `http://127.0.0.1:8765` + Browser | **PASS** — 0 console errors, 0 HTTP 4xx/5xx asset failures, file modal & Settings/Health verified, Agent task edited `sample.py`, `Approve & Apply` persisted `cube(n)` (`docs/reports/evidence/demo10_live_dashboard.png`) | Live UI |

---

## MILESTONE 10 — Clean Packaging, Dependency Governance, Static Checks & CI Gate (Completed)

- **Dependency & Packaging Alignment (`AUD-20`):**
  - Tightened `pyproject.toml` dependency upper bounds (`structlog<27.0`, `fastapi<1.0`, `uvicorn<1.0`, `pytest>=8.0,<10.0`, `pytest-asyncio<2.0`, `ruff<1.0`, `mypy<2.0`, `respx<1.0`) matching tested Python 3.13 environment versions.
  - Updated `compose.yaml` to parameterize workspace volume via `${TORQ_WORKSPACE:-.}:/workspace:rw` cleanly.
  - Updated `.github/workflows/ci.yml` to build sandbox image from `src/torq_code/execution/sandbox.Dockerfile`, run `python -m compileall -q src tests`, run `node --check` on extracted frontend JavaScript, verify `pip check`, build the wheel, and run `pytest tests/unit tests/integration -v --tb=short`.
- **Clean Wheel & Disposable Venv Verification:**
  - `python -m compileall -q src tests` -> Exit `0`.
  - `python -m pip check` -> Exit `0` (`No broken requirements found.`).
  - `pip wheel . --no-deps` -> `torq_code-0.1.0-py3-none-any.whl` verified via `zipfile` + `importlib.resources` in a brand-new disposable `python -m venv` to include `torq_code/execution/sandbox.Dockerfile`, `torq_code/config/.env.example`, and all `torq_code/ui/static/vendor/*` assets (`purify.min.js`, `tailwind.min.css`, `marked.min.js`, `highlight.min.js`, `all.min.css`).
  - Clean venv CLI verification: `torq --help` (Exit `0`), `torq init <dir>` created `<dir>/.env` cleanly from packaged template (Exit `0`), `torq doctor` (Exit `0`).
  - Static linters (`ruff`, `mypy`, `pip-audit`): not installed in host Python environment (documented transparently in final evaluation & CI).

---

## MILESTONE 11 & MILESTONE 12 — Academic Documentation, Final Audit & Verification Gate (Completed)

- **Academic & Project 1 Deliverables Authored:**
  - `README.md` (architecture diagram, package map, 4-model registry, clean venv install, CLI/UI quickstart, security model, verification metrics)
  - `docs/PROJECT_1_TECHNICAL_REPORT.md` (15 engineering sections, Mermaid architecture/sequence/state diagrams, live provider telemetry & 10-demo evaluation)
  - `docs/PROJECT_1_EXPLAINER_VIDEO_SCRIPT.md` (6-scene timed script matching verified workflows & screenshot evidence)
  - `docs/PROJECT_1_VIVA_PREPARATION.md` (38 source-grounded viva Q&As across Sections A–E)
  - `docs/reports/TORQ_CODE_V0.2.0_FINAL_AUDIT.md` (`AUD-01`–`AUD-21` ledger: `19 FIXED`, `2 PARTIALLY FIXED` with honest scope notes)
  - `docs/reports/TORQ_CODE_V0.2.0_PROJECT_1_FINAL_EVALUATION.md` (evidence-based Project 1 rubric & 6-pillar ratings)
- **Final Verification Gate:** Recorded below after completion of all repository edits.

---

## PHASE 0 (Cloud Restoration, Ollama Process Control & UI Cleanup) — Root-Cause Log

1. **Cloud Providers Failing / Routing to Ollama:**
   - **Gemini 3.8 Flash:** Live API key hits `429 RESOURCE_EXHAUSTED` (FreeTier 20 RPD limit), verified in `644–2599ms`; `/api/status?probe=true` hardcoded `cloud_probes["gemini"] = "configured"` and `ModelSpec.get_availability_status()` returned `"Ready"` purely from env var presence, causing default `GEMINI → GROQ → OLLAMA` requests to strike quota-exhausted Gemini first.
   - **Groq GPT-OSS 120B & Groq Qwen3.8-Coder 27B:** Both keys (`GROQ_API_KEY` & `GROQ_QWEN_API_KEY`) operate on the same Groq organization (`org_<redacted>`) under tight free-tier token buckets (`8000 TPM / 200000 TPD` on `openai/gpt-oss-120b`; `7000 ITPM / 1000 OTPM / 200000 TPD` on `qwen/qwen3.8-27b`). On multi-turn Agent loops:
     - `GroqProvider` requested `max_tokens=2048` (Qwen) / `4096` (GPT-OSS) by default, immediately triggering `429 OTPM/TPM` limits with ~3.5–5K prompt+tool tokens per turn.
     - On `429`, `GroqProvider.complete()` silently cross-switched models internally (`gpt-oss-120b` → `qwen/qwen3.8-27b`), which emitted HTTP `400 tool_use_failed`; `GroqProvider._classify_and_raise()` misclassified HTTP `400` as `"Unclassified Groq error -> ProviderTransientError"`, tripping retries and `CircuitBreaker` (`60s` OPEN lockout to Ollama).
     - `AgentController` then locked remaining iterations to the fallback provider/model, while `ModelGateway.complete()` overwrote the primary failure reason with the last attempted provider's error (`"Failover from groq (qwen/qwen3.8-27b): Gemini quota/rate limit"`).
     - `ui/app.py` updated `app.state.gateway._settings` without syncing provider adapter instances (`_providers[...]._settings`).
2. **Repeated Windows Command Prompt Pop-Ups:**
   - `execution/process.py:44` returned `subprocess.DETACHED_PROCESS` when `detached=True` (`OllamaRuntimeManager.start_background_process` -> `[ollama.exe, "serve"]`), leaving `ollama.exe` without a console so child `ollama runner`/GPU processes spawned across inference & 5-minute `keep_alive` cycles allocated visible `conhost.exe` CMD windows.
   - `ui/app.py:358` (`_pick_directory_native`) used bare `subprocess.run()` without Windows `STARTUPINFO`/`CREATE_NO_WINDOW`.
   - `OllamaRuntimeManager` used aggressive `0.4s`/`0.6s` reachability timeouts, risking false negatives and duplicate `ollama serve` spawns during model loading.
   - `execution/sandbox.py` asyncio subprocess calls omitted Windows `STARTUPINFO` (`SW_HIDE`) and `DEVNULL` stdin on cleanup `rm -f`.
3. **UI Model Selector Exposing Internal Details:**
   - `model_registry.py` (`CANONICAL_MODELS[*].description`, `get_availability_status` `"Requires GROQ_QWEN_API_KEY"`, `credential_reference`) and `ui/index.html` (`DEFAULT_CACHED_MODELS` & `renderModelOptionsList`) rendered `(GROQ_API_KEY)`, `(GROQ_QWEN_API_KEY)`, `(GEMINI_API_KEY)`, `(http://localhost:11434)`, and technical captions visibly inside model cards.

---

## PHASES 1–5 (Cloud Inference, Process Control, Clean UI & Verification — Completed)

- **Phase 1 (Cloud Inference Restoration & Truthful Readiness):**
  - Added `sync_settings()` across `ModelGateway`, `GroqProvider`, `GeminiProvider`, and `OllamaProvider` so task-scoped settings and credentials propagate cleanly into all cached SDK clients and state maps.
  - Added zero-token metadata `probe_status()` + TTL runtime readiness caches in `GeminiProvider` and `GroqProvider`, wired into `/api/status`, `/api/models`, and `ModelRegistry.to_safe_dict(..., provider_status=...)` (`Configured`, `Reachable`, `Rate Limited`, `Quota Exhausted`, `Invalid Credentials`, `Model Unavailable`).
  - Removed silent internal cross-model substitution inside `GroqProvider.complete()`, capped free-tier tool-turn `max_tokens` defaults (`900` Qwen, `1800` GPT-OSS), distinguished short per-minute TPM resets (`<= 45s`) from daily TPD exhaustion (`> 90s` / `"tpd"`), prevented `400 tool_use_failed` / short TPM waits from tripping `CircuitBreaker` outages, and preserved primary failure attribution in `ModelGateway` failover messages (scrubbing env-var strings in `/api/task` outputs).
- **Phase 2 (Windows Console-Window Suppression & Ollama Lifecycle):**
  - Updated `execution/process.py` so `get_windows_creationflags(detached=True, gui=False)` returns `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP` (never `DETACHED_PROCESS`), added optional `gui=True` for desktop GUI launches (`Code.exe`, `Docker Desktop.exe`), added `STARTUPINFO(STARTF_USESHOWWINDOW / SW_HIDE)` to `get_async_subprocess_kwargs()`, and added `stdin=DEVNULL` to `run_command_safe` & `run_async_command_safe`.
  - Updated `_pick_directory_native()` in `ui/app.py` to pass `get_subprocess_kwargs(detached=False)`, `sandbox.py` cleanup `rm -f` to pass `stdin=asyncio.subprocess.DEVNULL`, and `OllamaRuntimeManager` (`ollama_runtime.py`) with `1.5s` reachability timeouts, exited handle cleanup, loop-safe async/sync locking, and `15s` failure cooldowns.
- **Phase 3 (Clean Model Selector & Settings UI):**
  - Updated `ui/index.html` (`DEFAULT_CACHED_MODELS`, `renderModelOptionsList`, `#active-model-name`, `#model-popover`, and `openConfigModal`) to show only clean model names and sanitized status badges (`Active`, `Configured`, `Reachable`, `Quota Exhausted`, `Operational`, `Offline`), removing all `GROQ_API_KEY`, `GROQ_QWEN_API_KEY`, `GEMINI_API_KEY`, `http://localhost:11434`, and technical caption strings.
- **Phase 4–5 (Tests & Live Verification):**
  - Added `tests/unit/test_phase1_to_3_cloud_ollama_ui.py` covering routing, error classification, readiness mapping, concurrent Ollama single-spawn, Win32 flags, and clean UI output; verified `289 passed` across `tests/unit` + `tests/integration` and live browser/runtime behavior against Uvicorn `127.0.0.1:8765` (including zero new `ollama.exe` spawns and `MainWindowHandle == 0`).






