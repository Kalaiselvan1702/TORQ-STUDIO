# TORQ CODE v0.2.0 — Independent Final Audit Report (`AUD-01` – `AUD-21`)

**Audit Date:** 2026-12-06  
**Repository:** `E:\Aiver\TORQ` (`feature/v0.2.0-remediation`)  
**Protected Baseline:** `backup/pre-v0.2.0` (verified intact and unmodified)  
**Baseline Audited:** Original `TORQ_CODE_DEPLOYMENT_READINESS_AUDIT.md` (`AUD-01` through `AUD-21`)  

---

## 1. Executive Audit Verdict

- **Security & P0 Blockers (`AUD-01` – `AUD-09`):** **`9 / 9 FIXED`**
- **P1 Functionality, Concurrency & Reliability (`AUD-10` – `AUD-18`):** **`9 / 9 FIXED`**
- **P2 UI & Runtime Lifecycle (`AUD-19`):** **`1 / 1 FIXED`**
- **P2/P3 Streaming, Packaging, CI & Code Hygiene (`AUD-20`, `AUD-21`):** **`2 / 2 PARTIALLY FIXED`** (explicitly scoped and documented below)
- **Additional Live Discoveries in Milestone 9:** **`2 / 2 FIXED`** (`GeminiProvider` daily-quota `429` retry hang + `TaskConstraints` negative modification / nested `create_file` check)
- **Deployment Readiness Classification:** **Ready for Controlled Local & Technical Evaluation Deployment** (Level 2+ local developer workstation with Docker & Ollama/Groq); **Pending** full token streaming, `ruff`/`mypy` enforcement in an offline lockfile CI environment, and image digest pinning before multi-user hosted production distribution.

---

## 2. Finding-by-Finding Final Ledger (`AUD-01` – `AUD-21`)

| ID | Severity | Classification | Original Defect Summary | Verification Evidence (`v0.2.0`) |
|---|---|---|---|---|
| **AUD-01** | P0 | **FIXED** | Frontend XSS (`marked.parse`, unescaped card fields, inline `onclick` `&#039;` breakout) + missing security headers | `ui/static/vendor/purify.min.js` sanitizes rendered markdown; dynamic actions use DOM `addEventListener`; `nosniff`, `DENY`, `no-referrer` verified in `test_aud01_frontend_xss_hardening_dompurify_and_security_headers` |
| **AUD-02** | P0 | **FIXED** | `POST /api/ide/open` invoked `cmd.exe /c code` enabling shell metacharacter injection | Direct binary lookup (`Code.exe`/`shutil.which`) via `popen_safe` verified in `test_aud02_ide_open_blocks_shell_command_injection` |
| **AUD-03** | P0 | **FIXED** | `POST /api/branch/switch` raw `git checkout` risked flag injection & hook execution | Validated via `git check-ref-format --branch` + blocked leading `-` + `-c core.hooksPath=<devnull>` verified in `test_aud03_branch_switch_blocks_flag_injection_and_hooks` |
| **AUD-04** | P0 | **FIXED** | `DockerHealthManager._find_sandbox_dockerfile()` fell back to untrusted `Path.cwd()` | Packaged `src/torq_code/execution/sandbox.Dockerfile` via `importlib.resources` / package root; verified in `test_aud04_docker_manager_ignores_untrusted_cwd_dockerfile` & clean venv wheel check |
| **AUD-05** | P0 | **FIXED** | Unvalidated `run_id` / `session_id` allowed directory traversal in snapshots/checkpoints/runs | Added `validate_safe_identifier()` across `workspace/`, `snapshot.py`, `checkpoint.py`, `state.py`, Pydantic validators, and UI routes (`test_aud05_run_and_session_id_traversal_blocked`) |
| **AUD-06** | P0 | **FIXED** | Symlinks & Windows NTFS junctions bypassed `SearchInFilesTool`, `/api/search`, and container diff | `followlinks=False`, `is_symlink_or_junction()` (`FILE_ATTRIBUTE_REPARSE_POINT`), `.resolve().relative_to()`, size caps verified (`test_aud06_symlink_and_junction_escapes_blocked_in_search_and_sandbox`) |
| **AUD-07** | P0 | **FIXED** | `apply_snapshot()` deleted untouched `>10MB` skipped binaries & concurrent host files | v2 `.torq_meta/manifest.json` restricts deletes and empty-dir `rmdir` strictly to snapshotted entries (`test_aud07_snapshot_apply_preserves_large_binary_and_concurrent_files`, `test_deletion_engine.py` 12/12) |
| **AUD-08** | P0 | **FIXED** | `ProviderSafetyRefusalError` failed over in default cascade mode | `ModelGateway.complete()` raises unconditionally on `ErrorAction.SURFACE` (`test_aud08_safety_refusal_never_fails_over_in_cascade_mode`) |
| **AUD-09** | P0 | **FIXED** | `execute_task` `finally:` raised `UnboundLocalError: state`; `cancel_discard` forced `PAUSED` | Initialized `state = None`, emitted `RunPhase.FAILED` / `agent.failed` on errors, branched `cancel_discard` -> `RunPhase.CANCELLED` (`test_aud09_task_exception_and_cancel_discard_state_integrity`) |
| **AUD-10** | P1 | **FIXED** | CLI `torq run` & `torq chat` never applied snapshots | Added `--apply/--no-apply`, interactive approval, `/apply`, `/discard`, `/approve`, `gateway.aclose()`, TCP probe before `--open` (`test_aud10_cli_run_apply_and_init_env_example`) |
| **AUD-11** | P1 | **FIXED** | Five external CDN URLs broke offline Web UI | Bundled `tailwind.min.css`, `purify.min.js`, `marked.min.js`, `highlight.min.js`, `github-dark.min.css`, FontAwesome under `/static/vendor/` (`test_aud11_offline_static_assets_no_cdn_urls`, Demo 10 browser check `0` HTTP errors) |
| **AUD-12** | P1 | **FIXED** | Sensitive GET APIs unauthenticated; IPv6 `[::1]:8000` rejected `403` | Protected sensitive `/api/*` GETs via `X-TORQ-Token`/`Bearer`/`?token=`/`HttpOnly; SameSite=Strict` cookie; bracketed `_extract_host_only` (`test_aud12_sensitive_get_auth_and_ipv6_localhost`) |
| **AUD-13** | P1 | **FIXED** | `SQLiteSessionStore` leaked connections (`PermissionError`), lacked WAL/recovery, missed secret scrubbing | `closing()`, WAL + `busy_timeout=5000`, `BEGIN IMMEDIATE`, corrupt DB `.bak` recovery, expanded `scrub_secrets()`, atomic writes (`test_aud13_sqlite_connection_closes_corrupt_recovery_and_secret_scrubbing`, Demo 8) |
| **AUD-14** | P1 | **FIXED** | Ollama Qwen aborted on empty `GROQ_QWEN_API_KEY`; `OllamaProvider` ignored `request.model`; `ModelRegistry` mutated globals; `GeminiProvider` timeout | Scoped Groq Qwen gate; honored `request.model`; cloned specs in `ModelRegistry.get_all_models()`; bounded `GeminiProvider.health_check()` (`10s`) + fail-fast `429` (`test_aud14_*`, Demo 7) |
| **AUD-15** | P1 | **FIXED** | Concurrent `/api/task` collision; unlocked `CircuitBreaker` | `409 Conflict` on active concurrent `/api/task`; `threading.RLock()` + single-probe `try_acquire()` (`test_aud15_concurrent_task_rejection_and_circuit_breaker_half_open_guard`) |
| **AUD-16** | P1 | **FIXED** | Broken cycle guard, auto-approved Plans, mis-tracked `TOOL_RESULT.success`, missing approval feedback | Metadata permissions, history appended before `break`, `A->B->A->B` detector & halt SSE, `proposed_plan` + explicit `/plan/approve`, accurate `TOOL_RESULT.success` (`test_aud16_*`, Demo 5) |
| **AUD-17** | P1 | **FIXED** | Windows `.env ` bypass, case-sensitive `TaskConstraints`, recursive delete gaps, pytest flag injection, `docker run -i` | Trailing `. ` normalization, forward-slash `_paths_match()`, recursive secret/junction scan, pytest/compile flag blocking, dropped `-i` + `DEVNULL` (`test_aud17_*`, `test_m9_live_discoveries.py`) |
| **AUD-18** | P1 | **FIXED** | Missing `.env.example`, unwired settings, stale `shared_gateway` | Root + packaged `config/.env.example`, `contains_code_context` + `allow_cloud_code_context` enforcement, `tool_timeout_seconds`/`max_tool_result_bytes` wired, synced `shared_gateway._settings` (`test_aud18_*`, clean venv `torq init`) |
| **AUD-19** | P2 | **FIXED** | Duplicate SSE listener, unsafe snapshot editor save, dead IDE/voice buttons, blocking sync I/O, leaks | Fixed SSE listener, `FileSaveRequest(run_id=...)`, `#sessions-list`/`#sessions-counter`, `/api/ide/open`, voice fallback, `asyncio.to_thread()`, watcher unregistration, bounded `_history`/`active_runs`, `.torq` child exclusion (`test_aud19_*`, `test_milestones_5_to_8_hardening.py`) |
| **AUD-20** | P2 | **PARTIALLY FIXED** | Streaming unimplemented, no context compaction, unpinned deps/images, `compose.yaml` & CI gaps | **Fixed:** Bounded `pyproject.toml` upper versions, parameterized `compose.yaml` workspace volume, updated CI workflow (`sandbox.Dockerfile`, `compileall`, `node --check`, `pip check`, `pip wheel`, `pytest`), verified wheel & clean venv install. **Remaining:** Token streaming, automatic context compaction, pinned lockfile/Dockerfile SHA, local `ruff`/`mypy`/`pip-audit` installation |
| **AUD-21** | P3 | **PARTIALLY FIXED** | Hardcoded `"calculator.py"` heuristic, minor code duplication (`_handle_remove_readonly`, JSON parser branches) | **Fixed:** Removed hardcoded `"calculator.py"` keyword in `determine_adaptive_budget()`. **Remaining:** Minor non-functional helper consolidation intentionally deferred per scope boundary to avoid risky refactoring across working modules |

---

## 3. Additional Real Defects Uncovered & Fixed During Live Testing (Milestone 9)

1. **`GeminiProvider` Daily Quota Loop Stall (`src/torq_code/providers/gemini_provider.py`):** Real Google API `429 RESOURCE_EXHAUSTED` with `"retry in 13h5m15s ... 'retryDelay': '47115s'"` caused `>40s` stalls due to silent `google-genai` SDK retries and substring `re.search` parsing `"13"` as `13.0s`. Fixed via `HttpRetryOptions(attempts=1)` and explicit `retryDelay` / `XhYmZs` duration parsing (`3425ms` live failover measured).
2. **`TaskConstraints` Negative Clause & Subdirectory Matching (`src/torq_code/agent/constraints.py`):** Demo 3 surfaced negative phrases (`"do not modify notes.md or legacy.py"`) entering `target_files` and `create_file("tests/test_core.py")` matching root `test_core.py`. Fixed negative clause exclusion and exact canonical target matching (`tests/unit/test_m9_live_discoveries.py`).
