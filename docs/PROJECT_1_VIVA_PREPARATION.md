# TORQ CODE v0.2.0 — Project 1 Viva & Technical Defense Preparation

This guide contains **38 engineering viva questions and grounded answers** strictly referencing verified source files, classes, methods, test evidence, and trade-offs observed in `E:\Aiver\TORQ`.

---

### Section A — Agent Architecture & Execution Loop

**Q1. What makes TORQ CODE an autonomous coding agent rather than a single-turn LLM wrapper?**  
`AgentController.execute_task()` (`src/torq_code/agent/controller.py`) drives an explicit iterative loop (`INITIALIZING → INSPECTING → ACTING → OBSERVING → AWAITING_APPROVAL → COMPLETED/FAILED`) with structured tool invocation (`ToolRegistry`), workspace snapshots, Docker execution observations, cycle/constraint guards, and working memory across iterations.

**Q2. Walk through every phase of the control loop implemented in `AgentController`.**  
In `src/torq_code/agent/state.py`, `RunPhase` defines `INITIALIZING`, `INSPECTING`, `ACTING`, `OBSERVING`, `AWAITING_APPROVAL`, `PAUSED`, `CANCELLED`, `COMPLETED`, and `FAILED`. Each transition emits typed `EventType` records to `RunEventBroadcaster` (`src/torq_code/agent/events.py`) and checkpoints state via `RunCheckpointManager`.

**Q3. How does TORQ CODE prevent infinite reasoning or oscillating tool-call loops?**  
`AgentController` appends every dispatched `(tool_name, serialized_args)` signature to `tool_call_history` before breaking or looping, detects repeated identical tool calls, and checks for alternating `A → B → A → B` 4-step cycles (implemented for `AUD-16`). When a cycle trips, it terminates cleanly with `RunPhase.FAILED` and emits `agent.failed` SSE (verified live in Demo 1 early loop trace and unit tests).

**Q4. What happens if `ExecutionMode.AGENT` reaches `max_iterations` without editing required files?**  
Instead of misleadingly marking the run `COMPLETED` (pre-remediation defect), Milestone 5 updated `controller.py` so iteration exhaustion with `0` mutations when `constraints.require_target_modification=True` transitions to `RunPhase.FAILED` and emits `agent.failed` SSE.

**Q5. How does `ExecutionMode.ASK` behave if the iteration budget runs out during exploration?**  
`controller.py` calls `_synthesize_observations()` using `_build_synthesis_messages()` with `tools=None` to summarize only collected workspace observations (`read_file`, `list_files`, `search_in_files`), preventing hallucinated claims or generic boilerplate.

**Q6. How is `Plan Mode → Agent Mode` handoff protected against silent auto-approval (`AUD-16`)?**  
Previously `WorkingMemory.approved_plan` auto-approved plans. Now `WorkingMemory` (`src/torq_code/agent/memory.py`) stores `proposed_plan` with `plan_approved=False`. Approval requires explicit human action via `POST /api/sessions/{session_id}/plan/approve` (`ui/app.py`), `TaskRequest.approve_plan=True`, or interactive `/approve` in CLI `torq chat` (`cli/__init__.py`).

**Q7. How do task constraints protect existing files during modifications?**  
`extract_task_constraints()` (`src/torq_code/agent/constraints.py`) extracts `target_files`, `allow_file_creation`, `allow_file_deletion`, `explicit_deletions`, `protected_deletions`, and `protected_modifications` (negative clauses like `"do not modify notes.md or legacy.py"`). `validate_tool_call()` enforces exact canonical relative matching for `create_file` when `allow_file_creation=False`, and `_paths_match()` handles Windows case insensitivity without mis-matching bare filenames against subdirectories before `/` inspection.

**Q8. How did Demo 3 uncover a real flaw in `constraints.py` during Milestone 9?**  
When prompted `"Modify existing file core.py only... Do not create any additional files and do not modify notes.md or legacy.py"`, `extract_task_constraints()` originally captured `notes.md` and `legacy.py` into `target_files` and `_paths_match()` let `create_file('tests/test_core.py')` match root `test_core.py`. Fixing negative modification clause filtering and exact `create_file` target matching blocked both violations in `tests/unit/test_m9_live_discoveries.py` and re-verified Demo 3 (`unrelated_unchanged=True`).

**Q9. How does TORQ CODE prevent reference file attachments from being confused with files to create?**  
`extract_task_constraints()` records uploaded attachments in `reference_attachments`, and Rule 4 of `TaskConstraints.validate_tool_call()` rejects `create_file` on any path matching `reference_attachments`.

**Q10. How are adaptive iteration budgets chosen without hardcoding filenames?**  
Milestone 5 removed the hardcoded `"calculator.py"` check in `determine_adaptive_budget()` (`agent/controller.py`), relying on mode, attached files, target count, and prompt structure instead.

---

### Section B — ModelGateway, Providers & Failover

**Q11. Why use a provider-neutral `ModelGateway` instead of calling SDKs directly in `AgentController`?**  
`src/torq_code/gateway/__init__.py` defines normalized `InferenceRequest`, `InferenceResponse`, `ConversationMessage`, `ToolDefinition`, and `ToolCallRequest` contracts so multi-turn agent loops, tool call IDs, and even mid-run provider switches preserve full conversation state without controller coupling.

**Q12. What 4 canonical models are in `ModelRegistry`, and how is global state protected?**  
`ModelRegistry` (`src/torq_code/gateway/model_registry.py`) registers: `groq/openai/gpt-oss-120b`, `groq/qwen/qwen3.8-27b`, `gemini/gemini-3.8-flash`, and `ollama/qwen2.5-coder:7b`. For `AUD-14`, `ModelRegistry.get_all_models()` clones `ModelSpec` entries via `.model_copy()` so caller settings checks never mutate the shared catalog.

**Q13. Why are `GROQ_API_KEY` and `GROQ_QWEN_API_KEY` separated (`AUD-14`)?**  
`resolve_groq_credential()` in `src/torq_code/config/__init__.py` pairs `GROQ_QWEN_API_KEY` exclusively with `qwen/qwen3.8-27b` while `GROQ_API_KEY` powers `openai/gpt-oss-120b`. Prior to `AUD-14`, `ModelGateway` matched `"qwen"` substring broadly and wrongly aborted failover to local Ollama `qwen2.5-coder:7b` when `GROQ_QWEN_API_KEY` was unset; scoping that gate to Groq Qwen IDs resolved the failover block.

**Q14. Why must `ErrorAction.SURFACE` never fail over even in cascade mode (`AUD-08`)?**  
`ProviderSafetyRefusalError` maps to `ErrorAction.SURFACE`. Silently failing over to another provider on a safety refusal could bypass provider safety guardrails. Removing the `if request.provider:` guard at `model_gateway.py` guarantees safety refusals raise directly even in automatic cascade mode.

**Q15. Explain the thread-safe `CircuitBreaker` state machine and single-probe guard (`AUD-15`).**  
`CircuitBreaker` (`src/torq_code/gateway/circuit_breaker.py`) guards transitions (`CLOSED → OPEN → HALF_OPEN → CLOSED`) with a `threading.RLock()` and implements `try_acquire()` so when recovery timeout expires, only one concurrent request probes in `HALF_OPEN` while others stay gated until probe success/failure settles.

**Q16. What real Gemini quota failure happened in Milestone 9, and how did you fix it?**  
On the host key, `gemini-3.8-flash` hit `429 RESOURCE_EXHAUSTED` with `"retry in 13h5m15s ... 'retryDelay': '47115s'"`. Two bugs amplified it into a `>40s` timeout: `google-genai` performed silent SDK retries, and `gemini_provider.py`'s regex parsed `"13"` as `13.0s` (`<=15s`), making `ModelGateway` sleep/retry. Configuring `HttpRetryOptions(attempts=1)` and parsing `retryDelay`/`XhYmZs` cut failover to **`3.4s`** live!

**Q17. How does `OllamaProvider` respect user-selected models and handle local daemon startup?**  
`OllamaProvider.complete()` honors `request.model` (`AUD-14`) rather than overwriting with settings defaults, while `OllamaRuntimeManager` (`src/torq_code/providers/ollama_runtime.py`) uses thread-safe singleton reachability checks and hidden Windows process flags (`process.py`) to launch local `ollama serve` cleanly.

**Q18. How does TORQ CODE enforce cloud inference and source-context consent (`AUD-18`)?**  
`Settings.allow_cloud_inference` gates any cloud provider route, and `InferenceRequest.contains_code_context` paired with `allow_cloud_code_context` (`agent/controller.py` + `model_gateway.py`) blocks transmitting workspace files/snippets to cloud APIs unless explicitly consented.

**Q19. How does TORQ CODE guarantee honest model attribution during failover?**  
`InferenceResponse` and `RunState` preserve `requested_provider` and `requested_model` separately from active `provider`/`model`, setting `fallback_used=True` and recording `fallback_reason`. Bounded `_run_sticky` (`<=200`) prevents stickiness bleed across concurrent runs.

---

### Section C — Tool System, Workspace Security & Snapshots

**Q20. How are tool permissions enforced across modes?**  
Every tool declares `ToolMetadata.permission` (`PermissionCategory`: `READ_ONLY`, `CONTROLLED_WRITE`, `DANGEROUS`, `VALIDATION`) and `requires_approval`. `AgentController` filters `registry` permissions directly from metadata (`AUD-16`), eliminating brittle hardcoded tool-name lists.

**Q21. What protections apply inside `resolve_safe_path()` and `validate_workspace_access()`?**  
`src/torq_code/workspace/__init__.py` blocks null bytes, Windows drive prefixes, UNC paths (`\\`), NTFS alternate data streams (`:`), `..` parent escapes, symlinks, Windows NTFS junctions (`FILE_ATTRIBUTE_REPARSE_POINT`), binary extensions, size caps, and secret filenames (including Windows trailing space/dot stripping in `is_secret_path()`).

**Q22. Why was `os.walk` dangerous on Windows even inside resolved directories (`AUD-06`)?**  
Without `followlinks=False` and per-entry `is_symlink_or_junction()` filtering, `os.walk` can traverse directory junctions pointing outside the workspace (`C:\Users\...\.ssh`). Both `filesystem.py`, `ui/app.py` (`/api/search`), `snapshot.py`, and `sandbox.py`'s `calculate_snapshot_diff()` now block symlinks/junctions and enforce `.resolve().relative_to()` containment.

**Q23. How does `DeleteDirectoryRecursiveTool` prevent deleting nested secrets or outside links (`AUD-17`)?**  
Before calling recursive removal in `src/torq_code/tools/mutations.py`, it walks top-down with `followlinks=False` and rejects any tree containing nested junctions/symlinks, `.git`, `.env`, or secret files.

**Q24. How did Manifest v2 fix destructive snapshot deletion bugs (`AUD-07`)?**  
Before `AUD-07`, `WorkspaceSnapshotManager` skipped files `>10MB` and excluded directories when copying baseline to `.torq/snapshots/<run_id>/`, then treated any workspace file missing from the snapshot as deleted on `apply_snapshot()` — risking real data loss! Manifest v2 stores baseline `files` and `dirs` in `.torq_meta/manifest.json` so pending deletes and directory cleanups (`rmdir` on empty manifest dirs only) apply solely to files originally snapshotted.

**Q25. Why did `FileSaveRequest` need `run_id` routing in Milestone 7 (`AUD-19`)?**  
When the UI displays a pending file modified in an active/paused snapshot, saving edits from the modal directly to the host disk without checking `run_id` desynchronized or overwrote baseline files before approval. Passing optional `run_id` routes edits cleanly into the active/paused snapshot when present.

---

### Section D — Docker Sandbox Isolation

**Q26. List all container hardening flags used by `DockerSandboxManager`?**  
`src/torq_code/execution/sandbox.py` enforces `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--user 1000:1000`, `--network none`, `--tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777`, `--memory`, `--memory-swap`, `--cpus`, `--pids-limit`, `--label torq.sandbox=true`, `stdin=DEVNULL`, `PYTHONPATH=/workspace`, and `256 KB` stdout/stderr bounds.

**Q27. Why must `DockerHealthManager` locate `sandbox.Dockerfile` from package resources instead of `Path.cwd()` (`AUD-04`)?**  
Falling back to `Path.cwd()/docker/sandbox.Dockerfile` meant launching `torq` inside an untrusted repository could build a malicious Dockerfile with host privileges. Packaging `src/torq_code/execution/sandbox.Dockerfile` and removing CWD fallback prevents arbitrary Dockerfile execution.

**Q28. How does `DockerSandboxManager` avoid container leaks and Windows OOM misattribution?**  
In Milestone 6, container teardown (`_force_remove_container`) was wrapped in `asyncio.shield()` inside `finally:` so `asyncio.CancelledError` cannot skip cleanup; `DockerHealthManager.cleanup_orphan_containers()` reaps labeled containers (`torq.sandbox=true`); `stdin=DEVNULL` without `-i` avoids interactive hangs; and `oom_killed` checks `(not timed_out) and exit_code == 137`.

**Q29. How is pytest flag injection blocked in `RunPytestTool` and `RunPythonCompileTool` (`AUD-17`)?**  
Both tools in `src/torq_code/tools/testing.py` reject leading `-` options (preventing `--override-ini` or `-o` command/flag injection) alongside workspace path confinement.

---

### Section E — Persistence, FastAPI/SSE Dashboard & Packaging

**Q30. Why did SQLite fail with Windows `PermissionError` on corrupt DB recovery (`AUD-13`)?**  
`SQLiteSessionStore._connect()` originally kept `sqlite3.Connection` objects open across helper calls and leaked handles if `PRAGMA` threw `DatabaseError` on corrupt DB bytes. Using `contextlib.closing()`, explicit `conn.close()` on error, `WAL` + `busy_timeout=5000`, `BEGIN IMMEDIATE` migrations, and removing `-wal`/`-shm` sidecars before `.replace(backup)` cleanly recovers corrupt DBs on Windows.

**Q31. What secret scrubbing protects persistence files (`AUD-13`)?**  
`scrub_secrets()` (`ui/session_store.py`) redacts `sk-`, `sk-ant-`, `AIza`, `gsk_`, `ghp_`, `github_pat_`, `gho_`, `ghu_`, `ghs_`, `AKIA`, `Bearer` tokens, and PEM keys before saving SQLite session messages, `RunCheckpoint`, `RunState`, plans, `knowledge_base.json`, and `projects.json`.

**Q32. How is the FastAPI dashboard secured against XSS, CSRF, and cross-origin access?**  
- **Origin Guard (`AUD-12`):** Allows only localhost hosts including IPv6 `[::1]`.
- **Auth (`AUD-12`):** Protects sensitive GET/POST/DELETE routes with cryptographic per-boot `X-TORQ-Token`, `Bearer`, `?token=`, or `HttpOnly; SameSite=Strict` cookie.
- **Frontend XSS (`AUD-01`):** Vendored `purify.min.js` sanitizes `marked.parse()`, card/drawer strings are escaped, inline `onclick` string breakouts replaced by `addEventListener`, and security headers (`nosniff`, `DENY`, `no-referrer`) attached.
- **No Shell Execution (`AUD-02`/`AUD-03`):** `/api/ide/open` avoids `cmd.exe /c`; `/api/branch/switch` uses `git check-ref-format --branch` + `-c core.hooksPath=<devnull>`.

**Q33. Why were all CDN assets vendored into `src/torq_code/ui/static/vendor/` (`AUD-11`)?**  
As a local-first tool usable offline (with local Ollama), depending on 5 external CDNs broke rendering in air-gapped networks and introduced supply-chain risk. All Tailwind CSS, Marked, Highlight.js, DOMPurify, and FontAwesome files now load cleanly from `/static/vendor/` (`200 OK`, verified in Demo 10).

**Q34. How do `RunEventBroadcaster` and SSE handle already-finished runs and server memory?**  
In Milestone 6 (`src/torq_code/agent/events.py`), `_history` and `_sequences` are bounded FIFO (`<=200` runs), and `subscribe()` replays historical events and exits immediately for terminal runs (`run_completed`, `agent.failed`, `agent.cancelled`) instead of blocking forever.

**Q35. How does `/api/workspace/children` stay lazy and safe from exposing `.torq` internals?**  
`ui/app.py` restricts expansion to requested subdirectories (`max_depth=2`), checks `validate_workspace_access()`, and explicitly rejects excluded directories (`is_excluded_dir()`: `.torq`, `.git`, `.venv`, etc.) with HTTP `403`.

**Q36. Why did `test_workspace_children_lazy_loading_and_traversal_security` fail mid-remediation and how was it resolved?**  
Adding startup `RunCheckpointManager.get_latest_paused_checkpoint()` initialization caused `.torq/` to exist on disk in workspaces before task submission; excluding `.torq` via `is_excluded_dir()` inside `/api/workspace/children` properly blocked `.torq` enumeration cleanly (`278 passed` immediately afterward).

**Q37. How was packaging verified for clean installation outside the source tree?**  
Building `torq_code-0.1.0-py3-none-any.whl` (`pip wheel . --no-deps`) and installing into a fresh disposable `python -m venv` verified via `importlib.resources` that `sandbox.Dockerfile`, `.env.example`, and all `/static/vendor/*` assets ship inside `site-packages`, and verified `torq init` + `torq doctor` exit `0`.

**Q38. What honest limitations remain after `v0.2.0` hardening?**  
1) Free-tier cloud rate/quota limits (`Gemini` 20 RPD, `Groq` 7k ITPM / 200k TPD) constrain sustained multi-turn tool loops unless failing over to local Ollama (`qwen2.5-coder:7b`). 2) `ruff`, `mypy`, and `pip-audit` were not installed in the host Windows environment (documented transparently rather than claimed). 3) Multi-agent SDLC features (`TORQ STUDIO`) remain outside Project 1 scope.
