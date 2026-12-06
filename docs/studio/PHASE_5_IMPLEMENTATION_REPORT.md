# TORQ STUDIO — Phase 5 Implementation Report

**Phase:** Phase 5 — Developer Agent & Safe Workspace Execution Engine  
**Date:** 2026-12-06  
**Branch:** `studio/development`  
**Base Commit:** `40f7612` (Phase 4 First Three Specialist Agents)  
**Original Project 1 (`E:\Aiver\TORQ CODE`):** Verified untouched (`feature/v0.2.0-remediation` at `8886e2e`)  

---

## 1. Overall Developer Execution Architecture

Phase 5 introduces autonomous software implementation capabilities into TORQ STUDIO under `src/torq_studio/agents/developer/` and `src/torq_studio/development/`, while keeping all inherited Project 1 infrastructure under `src/torq_code/` untouched and reusing its proven `DockerSandboxManager`, `WorkspaceSnapshotManager`, `ModelGateway`, `ToolRegistry`, and secret scrubbing primitives.

Crucially, the LLM-backed `DeveloperAgent` (`developer_agent`) is strictly **read-only**. It inspects authorized workspace files using six read-only model tools and emits a schema-validated JSON `DeveloperChangeProposal`. All file mutations, snapshots, validation checks, retries, rollbacks, and test executions are performed outside model control by deterministic policy-enforced Python components coordinated by `DeveloperExecutionManager`.

```mermaid
flowchart TB
    PLAN["Approved EngineeringPlan Artifact (Phase 4)"] --> ORCH["FactoryOrchestrator"]
    ORCH --> ENG["WorkflowEngine (workflow_engine.py)"]
    ENG --> DEVMGR["DeveloperExecutionManager (development/execution_manager.py)"]
    DEVMGR --> READER["WorkspaceReader + PathGuard + WorkspacePolicy"]
    DEVMGR --> SCHED["AgentScheduler / AgentRegistry"]
    SCHED --> DEVAGENT["DeveloperAgent (agents/developer/agent.py)"]
    DEVAGENT --> EXECUTOR["AgentExecutor + ModelGateway (ReadOnly Tools Only)"]
    DEVAGENT --> PROPOSAL["Structured DeveloperChangeProposal (JSON)"]
    DEVMGR --> CHGMGR["ChangeManager (validate -> snapshot -> apply)"]
    CHGMGR --> PVAL["PatchValidator"]
    CHGMGR --> SNAP["TaskSnapshotManager (WorkspaceSnapshotManager)"]
    CHGMGR --> APPLIER["AtomicPatchApplier"]
    DEVMGR --> VALRUN["ValidationRunner"]
    VALRUN --> CMDPOL["CommandPolicy (argv-only allowlist)"]
    VALRUN --> SANDBOX["SandboxRunner (DockerSandboxManager)"]
    DEVMGR --> STORE["FactoryStore + ArtifactStore + WorkflowEventBus"]
    ENG --> APR["ApprovalManager (Human Attention Gate on Escalation)"]
```

---

## 2. Developer Agent Role, Least-Privilege Profile, and Runtime Integration

- **Agent Class:** `DeveloperAgent` inheriting Phase 2 `BaseAgent` (`src/torq_studio/agents/developer/agent.py`)
- **Agent Identifier & Contract Version:** `DEVELOPER_AGENT_ID = "developer_agent"`, `DEVELOPMENT_CONTRACT_VERSION = "1.0.0"`
- **Definition & Instructions:** `build_developer_agent_definition()` (`src/torq_studio/agents/developer/definitions.py`), `DEVELOPER_SYSTEM_INSTRUCTIONS` (`src/torq_studio/agents/developer/prompts.py`)
- **Input / Output Models:** `input_model = DeveloperTaskInput`, `output_model = DeveloperChangeProposal`
- **Least-Privilege Permission Profile:** Constructed via `build_readonly_permission_profile(allowed_tools=DEVELOPER_MODEL_READ_TOOLS)`. Only six read-only workspace/search tools are granted to the model:
  - `get_project_structure`
  - `list_files`
  - `read_file`
  - `search_files`
  - `search_in_files`
  - `search_code`
- **Denied Capabilities:** Direct file creation/editing/deletion (`write_file`, `edit_file`, `delete_file`), direct shell/command execution (`run_command`, `run_pytest`), external network tools, and cross-workspace access are denied in `PermissionProfile` (`default_decision = PermissionDecision.DENY`) and runtime-enforced by `AgentExecutor` + `AgentPermissionBridge`.
- **Execution Budget (`default_developer_budget()`):** `max_iterations=5`, `max_tool_calls=12`, `max_wall_clock_seconds=240.0`, `request_timeout_seconds=90.0`, `max_schema_repair_attempts=1`, `max_context_chars=48_000`.
- **Consent & Deterministic Generation:** `default_developer_model_preferences()` sets `temperature=0.1` while leaving cloud-consent fields conservative (`allow_cloud_inference=None`, `allow_cloud_code_context=None`) so Studio consent policy governs routing.

---

## 3. Structured Developer Execution Contracts

All Phase 5 data structures are defined in `src/torq_studio/development/contracts.py` using strict Pydantic v2 models (`extra="forbid"`, immutable/bounded constraints where applicable):

| Model | Role |
| :--- | :--- |
| `DeveloperTaskInput` | Scoped work-item contract passed to `DeveloperAgent`: `project_id`, `workflow_id`, `task_id`, `task_title`, `task_description`, `related_requirement_ids`, `target_files`, `expected_outputs`, `engineering_plan_ref`, bounded file excerpts, attempt number, and prior `validation_feedback` + `applied_files_summary`. |
| `ProposedFileChange` | Single file proposal: `file_path`, `operation` (`FileOperation`: `CREATE`, `UPDATE`, `DELETE`, `RENAME`), optional `unified_diff` / `new_content`, `expected_original_sha256`, `rename_from`, `rationale`, `related_requirement_ids`. |
| `DeveloperChangeProposal` | Top-level agent output schema: `task_id`, `plan_summary`, `changes`, `validation_commands`, `assumptions`, `risks`, `confidence_score`, and optional `requires_human_review_reason`. |
| `CodeChangeSet` | Persisted immutable changeset artifact payload recording `changeset_id`, `attempt_number`, `changes` (`list[ProposedFileChange]`), `records` (`list[FileChangeRecord]`), `snapshot_id`, and `created_at`. |
| `FileChangeRecord` | Audit record per modified file with `operation`, `before_sha256`, `after_sha256`, `bytes_before`, `bytes_after`, `applied`, and timestamp. |
| `TaskSnapshotRecord` | Task-scoped baseline snapshot metadata (`snapshot_id`, `snapshot_dir`, `baseline_file_hashes`, `captured_file_count`, `created_at`). |
| `RollbackAuditRecord` | Immutable rollback outcome (`rolled_back`, `restored_files`, `deleted_created_files`, `conflicted_files`, `skipped_files`, `error_message`). |
| `StructuredCommandRequest` | Explicit argv command validation request (`executable`, `args`, `working_subdir`, `purpose`, `timeout_seconds`), prohibiting shell strings. |
| `CommandExecutionResult` | Scrubbed execution result (`command_argv`, `exit_code`, `status`, `stdout`, `stderr`, `timed_out`, `duration_seconds`, `truncated_output`, `isolation_verified`, `isolation_details`). |
| `DeveloperExecutionReport` | Per-task outcome contract (`ExecutionOutcomeStatus`: `COMPLETED`, `FAILED`, `ROLLED_BACK`, `BLOCKED`, `REQUIRES_HUMAN_ATTENTION`, retry/correction counts, validation commands/results, snapshot/rollback IDs, token/cost telemetry, error summary). |
| `DevelopmentExecutionSummary` | Workflow-level Phase 6 handoff contract summarizing completed/failed/blocked tasks, changed/created files, validation outcomes, unresolved issues, known limitations, and `ready_for_phase_6_review`. |

SHA-256 helpers (`compute_sha256_text`) compute exact UTF-8 byte digests to support optimistic concurrency verification across inspect -> propose -> validate -> apply.

---

## 4. Safe Workspace Inspection & Context Construction

`WorkspaceReader` (`src/torq_studio/development/workspace_reader.py`) mediates all deterministic workspace inspection before agent invocation:
- Every directory or file access is first resolved and authorized through `PathGuard`.
- Binary files (`is_binary_file`), invalid UTF-8 files, secret paths (`.env`, keys, `.ssh/*`, etc.), symlinks/junctions, and oversized files exceeding `WorkspacePolicy.max_file_bytes` are deterministically blocked (`WorkspaceSecurityError` or skipped safely during listings).
- Bounded inspection helpers include `list_directories()`, `list_files()`, `compute_file_hash()`, `read_file()` returning `SafeReadResult` (normalized LF content, byte size, line count, SHA-256 hash, truncation indicator), `read_project_manifests()`, and read-only `inspect_git_status_and_diff()`.
- `DeveloperExecutionManager` builds a tightly bounded `AgentContext` containing only the approved `EngineeringPlan` summary/references, the target work item (`WorkItem`), safe project manifests, hashes and bounded excerpts of `target_files`, and (on retry attempts) scrubbed sandbox validation diagnostics from the failed run.

---

## 5. Change Proposal, Validation, and Atomic Application Lifecycle

```mermaid
flowchart LR
    PROP["DeveloperChangeProposal"] --> PVAL["PatchValidator"]
    PVAL --> |"PathGuard + Scope + SHA256 + Diff + Secret Literals Check"| OKVAL{Valid?}
    OKVAL -- No --> REJECT["Emit developer.change_rejected"]
    OKVAL -- Yes --> SNAP["TaskSnapshotManager.create_task_snapshot()"]
    SNAP --> APPLY["AtomicPatchApplier.apply_batch()"]
    APPLY --> |"Re-verify PathGuard + Live SHA256 -> Temp Write + os.replace"| APPOK{Applied Cleanly?}
    APPOK -- No --> REVERT["Intra-batch Rollback + Emit change_rejected"]
    APPOK -- Yes --> AUDIT["FileChangeRecord + CodeChangeSet Artifact (v1/vN)"]
```

- **`PatchValidator`** (`src/torq_studio/development/patch_validator.py`):
  - Enforces `WorkspacePolicy` batch limits (`max_changed_files`, `max_patch_bytes`, allowed operations like `delete`/`rename` flags).
  - Validates every `file_path` (and `rename_from` if renaming) through `PathGuard.authorize_write()`.
  - Rejects duplicate targets within the same proposal, empty `task_id` mismatches, or out-of-scope file paths when `target_files` / `expected_outputs` / allowed scope constrains the task.
  - Verifies optimistic concurrency hashes (`expected_original_sha256`) for `UPDATE`/`DELETE`/`RENAME` and checks that `CREATE` does not silently overwrite existing files.
  - Deterministically applies `unified_diff` (`apply_unified_diff_text`) or validates full `new_content`, and scans proposed file contents against secret literal regexes (`AIza...`, `gsk_...`, `sk-ant-...`, `sk-...`, `ghp_/gho_/ghu_/ghs_...`, `AKIA...`, private keys) so secrets cannot be written into source files.
- **`AtomicPatchApplier`** (`src/torq_studio/development/patch_applier.py`):
  - Re-checks `PathGuard` and live disk SHA-256 immediately before mutation to close TOCTOU gaps.
  - Writes new bytes into a hidden temporary file in the same directory using explicit binary UTF-8 LF encoding and atomically replaces the target via `os.replace()`.
  - If any operation in a multi-file batch fails mid-way, automatically restores all already-modified files in reverse order back to their pre-batch state.
- **`ChangeManager`** (`src/torq_studio/development/change_manager.py`):
  - Coordinates `PatchValidator` -> `TaskSnapshotManager.create_task_snapshot()` -> `AtomicPatchApplier.apply_batch()`, returning `ChangeApplicationOutcome` with immutable `FileChangeRecord` entries and `CodeChangeSet` data.

---

## 6. Workspace Security Boundary & PathGuard Guarantees

```mermaid
flowchart TB
    IN["Raw Relative Path Input"] --> NORM["Null/Control Bytes, Leading/Trailing Whitespace, URL Encoding (%2e/%2f/%5c)"]
    NORM --> ABS["Block Windows Drive Letters, UNC // \\\\, Tilde ~, Extended \\\\?\\"]
    ABS --> SEG["Segment Validation: Block ., .., Trailing Dots/Spaces, Win32 Reserved Names (CON/NUL/COM1..9/LPT1..9), ADS ':'"]
    SEG --> SYM["Walk Parents + Target: Block Symlinks, NTFS Junctions, Hardlinks (nlink > 1)"]
    SYM --> ROOT["Canonical Realpath Containment inside authorized_project_root"]
    ROOT --> PROT["Block Protected TORQ CODE & TORQ STUDIO Checkout + .git/.torq/.venv/.ssh/.aws + Secret Patterns"]
    PROT --> CASE["Check Windows Case-Insensitive Collision + Allowed Extensions / Filenames"]
    CASE --> PASS["Authorized Path"]
```

- **`WorkspacePolicy`** (`src/torq_studio/development/workspace_policy.py`):
  - Explicitly discovers `TORQ CODE` (via `TORQ_CODE_PROTECTED_ROOT` env var or sibling `TORQ CODE` directory) and always refuses authorization targeting it or TORQ STUDIO's own checkout root (unless explicitly opted in via test/config override for controlled studio self-testing).
  - Enforces defaults: `max_file_bytes`, `max_changed_files`, `max_patch_bytes`, `DEFAULT_PERMITTED_EXTENSIONS` (`.py`, `.pyi`, `.txt`, `.md`, `.rst`, `.json`, `.toml`, `.yaml`, `.yml`, `.ini`, `.cfg`, `.js`, `.ts`, `.jsx`, `.tsx`, `.html`, `.css`, `.sql`), `DEFAULT_PERMITTED_EXACT_FILENAMES`, and `DEFAULT_FORBIDDEN_PATTERNS` (`.env*`, `*.pem`, `*.key`, `.ssh/*`, `.git/*`, `.torq/*`, `.venv/*`, `docker.sock`, `*secret*`, `*credentials*`, `id_rsa*`, etc.).
- **`PathGuard`** (`src/torq_studio/development/path_guard.py`):
  - Enforces strict fail-closed validation across all raw input anomalies (null bytes, control characters, leading/trailing whitespace before stripping, single/double percent-encoded traversal `%2e`/`%2f`/`%5c`, UNC paths, home tildes, Windows drive prefixes, NTFS alternate data streams `:`).
  - Rejects Win32 reserved device names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`) and Windows trailing dots/spaces per path segment.
  - Traverses every component from `root` downward rejecting symlinks, NTFS junctions (`is_symlink_or_junction`), and multi-hardlink targets (`st_nlink > 1` on existing files).
  - Detects Windows case-insensitive filename collisions before `CREATE`/`RENAME` operations and enforces `is_secret_path()` plus forbidden directory protection (`.torq`, `.git`, `.venv`, `.torq_meta`, `.ssh`, `.aws`).

---

## 7. Windows / Path Edge Cases & Repository Self-Protection

Phase 5 was engineered and verified natively on Windows (`NTFS`) alongside POSIX/Docker semantics:
- **CRLF vs UTF-8 LF Normalization:** Python's default `Path.write_text(..., encoding="utf-8")` translates `\n` to `\r\n` on Windows. Both `WorkspaceReader` and `AtomicPatchApplier` operate explicitly with binary/LF UTF-8 semantics so SHA-256 digests remain deterministic across host reads and Linux container mounts.
- **NTFS Junctions & Hardlinks:** `PathGuard` leverages inherited `is_symlink_or_junction` (reparse point inspection on Windows) and checks `os.lstat().st_nlink > 1` so linked files outside the workspace cannot be silently overwritten.
- **Protected Parent & Sibling Repos:** `WorkspacePolicy` rejects `E:\Aiver\TORQ CODE` unconditionally (`model_validator`) and refuses to treat TORQ STUDIO itself (`E:\Aiver\TORQ STUDIO`) as a writable target workspace by default.

---

## 8. Task-Scoped Snapshot & Conflict-Safe Rollback Guarantees

`TaskSnapshotManager` (`src/torq_studio/development/snapshot_manager.py`) wraps Project 1's `WorkspaceSnapshotManager`:
- Before any patch batch is applied for a task, captures a baseline snapshot (`snap_<task_id>_<hex8>`) and hashes all non-excluded workspace files (`TaskSnapshotRecord`).
- Supports `verify_snapshot_integrity()` to detect corrupted or missing snapshot state prior to restore.
- Implements conflict-safe `rollback_task_snapshot()` comparing live workspace file SHA-256 digests against the expected post-patch digests recorded in `FileChangeRecord` (`after_sha256`):
  - Files whose live hash matches the agent-written `after_sha256` are cleanly restored to baseline bytes (or deleted if newly created during the task).
  - Files modified externally by a human or external tool (`live_sha256 != after_sha256`) are added to `conflicted_files` and **never overwritten** (`rolled_back=False`, escalation to human attention).

---

## 9. Command Policy & Shell-Injection Prevention

`CommandPolicy` (`src/torq_studio/development/command_policy.py`) rejects raw shell strings completely and accepts only `StructuredCommandRequest(executable, args, working_subdir, ...)`:
- **Permitted Commands (argv-only):**
  - `python` / `python3` strictly with `-m <module>` for `_ALLOWED_PYTHON_MODULES = {"pytest", "unittest", "py_compile", "ruff", "mypy"}` (never arbitrary `-c` inline execution)
  - `pytest`, `ruff`, `mypy` directly with safe arguments
  - `node` cleanly with workspace script targets (blocking `-e`/`--eval`/`-p`)
  - `npm` with `run <script>` or direct subcommand in `_ALLOWED_NPM_SCRIPTS = {"test", "lint", "typecheck", "check"}`
  - `npx` strictly with `--no-install` and `_ALLOWED_NPX_TOOLS = {"vitest", "jest", "eslint", "tsc"}`
  - `git` strictly read-only (`status`, `diff`)
- **Explicitly Blocked:** Shell interpreters (`powershell`, `pwsh`, `cmd`, `cmd.exe`, `bash`, `sh`, `zsh`, `fish`), download/network tools (`curl`, `wget`, `ssh`, `scp`, `rsync`, `nc`, `ncat`, `telnet`, `ftp`), package installers (`pip`, `pip3`, `pipx`, `conda`, `uv`, `poetry`), cloud/container CLIs (`docker`, `podman`, `kubectl`, `az`, `aws`, `gcloud`), destructive OS utilities (`rm`, `rmdir`, `del`, `erase`, `format`, `mkfs`, `dd`, `chmod`, `chown`), mutating git subcommands (`push`, `commit`, `pull`, `fetch`, `clone`, `reset`, `checkout`, `clean`, `remote`), shell metacharacters (`;`, `&&`, `||`, `|`, `>`, `<`, `` ` ``, `$(`, newlines, null bytes), path traversal arguments, and API key/secret patterns in argv.

---

## 10. Isolated Sandbox Execution (`SandboxRunner` & `DockerSandboxManager`)

```mermaid
sequenceDiagram
    participant VR as ValidationRunner
    participant CP as CommandPolicy
    participant SR as SandboxRunner
    participant DSM as DockerSandboxManager
    participant DC as Docker Container (torq-sandbox:latest)

    VR->>CP: validate_command(StructuredCommandRequest)
    CP-->>VR: argv + validated working_subdir
    VR->>SR: run_command(request)
    SR->>DSM: is_docker_available()
    alt Docker unavailable or image missing
        SR-->>VR: SandboxStatus / fail-closed error (NEVER run on host)
    else Docker ready
        SR->>DSM: create_workspace_snapshot() -> execute_job()
        Note over DSM,DC: --network none --read-only --cap-drop ALL<br/>--security-opt no-new-privileges --user 1000:1000<br/>--memory 512m --cpus 1.0 --pids-limit 100<br/>Allowlisted env only (no host os.environ)
        DC-->>DSM: stdout/stderr + exit_code + duration
        DSM-->>DSM: Cleanup ephemeral snapshot directory
        DSM-->>SR: SandboxResult
        SR-->>VR: CommandExecutionResult (scrub_secrets applied)
    end
```

`SandboxRunner` (`src/torq_studio/development/sandbox_runner.py`) delegates exclusively to Project 1's `DockerSandboxManager` and never falls back to host subprocess execution when Docker is unavailable:
- **Hardened Container Flags Enforced:** `--network none`, `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--user 1000:1000` (non-root `sandboxuser`), `--memory 512m`, `--cpus 1.0`, `--pids-limit 100`, ephemeral `/tmp` tmpfs, zero Docker socket mount, zero host home mount.
- **Allowlisted Environment Only (`_DEFAULT_SANDBOX_ENV`):** Only `PYTHONDONTWRITEBYTECODE=1`, `PYTHONUNBUFFERED=1`, `CI=true`, `PYTHONPATH=/workspace`, `TMPDIR=/tmp`, `HOME=/tmp`, plus explicitly allowlisted `PYTEST_ADDOPTS`/`MYPY_CACHE_DIR`/`RUFF_CACHE_DIR`. Zero host `os.environ` keys or API keys are forwarded.
- **Working Subdirectory Support:** When `working_subdir` is specified and authorized by `PathGuard`, `SandboxRunner` passes container `-w /workspace/<subdir>` to `DockerSandboxManager` safely without mutating argv paths.
- **`ValidationRunner`** (`src/torq_studio/development/validation_runner.py`) enforces `max_commands` budgets, merges task/plan defaults with approved proposal validation commands, deduplicates argv requests, halts on hard security/availability failures, and scrubs all stdout/stderr via `scrub_secrets()`.

---

## 11. Bounded Self-Correction Loop

```mermaid
flowchart TB
    START["Attempt N = 1 (max_correction_cycles = 2 => max 3 attempts)"] --> INVOKE["Invoke DeveloperAgent with Bounded Context + Prior Errors"]
    INVOKE --> CHANGE["ChangeManager.validate_and_apply()"]
    CHANGE --> VAL["ValidationRunner.run_commands() in Docker Sandbox"]
    VAL --> PASS{All Validation Commands Passed?}
    PASS -- Yes --> DONE["Mark COMPLETED + Emit execution_report"]
    PASS -- No --> BUDGET{Attempt <= max_correction_cycles?}
    BUDGET -- Yes --> FEED["Inject Bounded Error Summary + Applied File Hashes"]
    FEED --> NEXT["Increment N + Emit developer.correction_started"] --> INVOKE
    BUDGET -- No --> ROLL["TaskSnapshotManager Conflict-Safe Rollback"]
    ROLL --> ESC["Mark ROLLED_BACK / REQUIRES_HUMAN_ATTENTION + Approval Gate"]
```

- Enforced hard bounds in `DeveloperExecutionManager` (`src/torq_studio/development/execution_manager.py`):
  - `max_correction_cycles = 2` (up to 3 total attempts: initial + 2 corrections)
  - `max_applied_changesets = 3` per work item
  - `max_command_executions = 6` total sandbox commands per work item
- Each applied proposal persists a new immutable version (`v1`, `v2`, ...) of `developer_changeset` in `ArtifactStore` rather than overwriting previous versions.
- When all retries fail or a conflict/security violation/sandbox outage blocks progress, the task executes conflict-safe rollback and escalates cleanly (`ExecutionOutcomeStatus.ROLLED_BACK` or `ExecutionOutcomeStatus.REQUIRES_HUMAN_ATTENTION`).

---

## 12. Workflow & Orchestration Integration

```mermaid
flowchart LR
    PLAN["engineering_plan Artifact (Approved)"] --> CREATE["create_development_workflow()"]
    CREATE --> ENGINE["WorkflowEngine.run_workflow()"]
    ENGINE --> ROUTE{WorkItem assigned to developer_agent?}
    ROUTE -- Yes --> DEVMGR["DeveloperExecutionManager.execute_task()"]
    DEVMGR --> ATTN{requires_human_attention?}
    ATTN -- Yes --> APR["ApprovalManager.request_approval() -> AWAITING_APPROVAL"]
    APR --> |"Approved/Rejected"| RESUME["handle_approval_decision() -> Resume Remaining WorkItems"]
    ATTN -- No --> NEXTWI{More WorkItems?}
    NEXTWI -- Yes --> ENGINE
    NEXTWI -- No --> SUMMARY["Persist development_execution_summary Artifact + Ready for Phase 6"]
```

- **`src/torq_studio/development/workflow.py`** provides:
  - `build_software_implementation_workflow_definition()` (`SOFTWARE_IMPLEMENTATION_WORKFLOW_ID = "software_implementation_workflow"`, `STAGE_SOFTWARE_IMPLEMENTATION = "software_implementation"`)
  - `create_development_workflow()` turning an approved `EngineeringPlan` into persisted sequential `WorkItem` records scoped to the authorized project workspace
  - `build_development_execution_summary()` aggregating per-task `DeveloperExecutionReport` objects into `DevelopmentExecutionSummary`
  - `register_developer_agent()` and `compose_development_factory()` wiring all Phase 4 specialists + `DeveloperAgent` + `DeveloperExecutionManager` into a complete `FactoryOrchestrator`.
- **`WorkflowEngine`** (`src/torq_studio/orchestration/workflow_engine.py`) routes `developer_agent` work items fail-closed through `DeveloperExecutionManager` (refusing unconfigured fallback to generic execution), triggers `ApprovalManager` when `requires_human_attention=True`, preserves remaining pending tasks across multi-task human approval pauses inside `handle_approval_decision()`, and persists the final `development_execution_summary` artifact with `awaiting_phase_6_review_and_qa` workflow metadata.

---

## 13. Factory Persistence, Immutable Artifacts, and Telemetry

- **Database Rows (`FactoryStore`):**
  - `agent_executions`: Records `"running"` upon task start and terminal status (`completed` / `failed`), duration, token/cost usage, execution metadata, and snapshot/rollback correlation.
  - `workflow_runs`, `work_items`, `approvals`: Tracks task progression, pause/resume states on human attention gates, and stage metadata.
- **Immutable Versioned Artifacts (`ArtifactStore` with SHA-256 integrity):**
  - `developer_changeset` (`CodeChangeSet` JSON, versioned `v1`, `v2`, ...)
  - `developer_validation_report` (`CommandExecutionResult` list & pass/fail summary)
  - `developer_execution_report` (`DeveloperExecutionReport` JSON per task)
  - `development_execution_summary` (`DevelopmentExecutionSummary` JSON for the full workflow)
- **Telemetry Events (`WorkflowEventBus` — 18 `EVENT_DEV_*` constants):**
  `developer.task_started`, `developer.context_built`, `developer.change_proposed`, `developer.change_validated`, `developer.snapshot_created`, `developer.change_applied`, `developer.change_rejected`, `developer.sandbox_started`, `developer.command_started`, `developer.command_completed`, `developer.validation_passed`, `developer.validation_failed`, `developer.correction_started`, `developer.rollback_started`, `developer.rollback_completed`, `developer.task_completed`, `developer.task_failed`, `developer.requires_attention`.

---

## 14. Failure Modes & Escalation Handling

- **Unapproved Plan / Missing Engineering Plan Artifact / Security Rejection:** Blocked pre-execution inside `DeveloperExecutionManager` before any agent invocation or file write (`ExecutionOutcomeStatus.BLOCKED`, `WorkflowError` / `WorkspaceSecurityError`).
- **Docker Unavailable or Image Missing:** `SandboxRunner.is_available()` fails closed; host command execution is never attempted. Pending edits roll back cleanly (`ROLLED_BACK`) or escalate to `REQUIRES_HUMAN_ATTENTION`.
- **Concurrent File Modification During Execution:** Detected twice—at `AtomicPatchApplier` live-hash verification before patching, and inside `TaskSnapshotManager.rollback_task_snapshot()`—preserving external user changes in `conflicted_files` and escalating cleanly rather than overwriting user work.
- **Bounded Retries Exhausted:** Automatically rolls back task edits (unless user-modified conflict exists), attaches `DeveloperExecutionReport`, emits `developer.task_failed` / `developer.requires_attention`, and pauses the workflow at an `ApprovalManager` gate.

---

## 15. Known Windows / Docker Platform Limitations

`SandboxRunner.probe_isolation_capabilities()` explicitly reports honest platform boundaries:
1. **Docker Desktop Windows NTFS Bind-Mounts:** Container bind mounts of the ephemeral host workspace snapshot preserve Linux container-side flags (`--read-only`, `--cap-drop ALL`, `--user 1000:1000`, `--network none`), while the underlying `/workspace` mount traverses Windows Docker Desktop VM file-sharing (`gRPC-FUSE`/`VirtioFS`), where POSIX mode bits are emulated by Docker Desktop.
2. **Git Inside Container Snapshots:** Because `WorkspaceSnapshotManager` skips `.git` when creating isolated ephemeral sandbox snapshots, `git status` / `git diff` validation inside the container sees a snapshot without `.git` history unless inspected read-only at host level via `WorkspaceReader.inspect_git_status_and_diff()`.
3. **Live Cloud LLM API Calls:** All automated unit and integration tests validate deterministic execution using scripted `ModelGateway` doubles combined with live Docker container execution (`torq-sandbox:latest`), rather than requiring external cloud LLM API credentials during CI.

---

## 16. Test Strategy & Verified Test Matrix (Phase 5)

All 16 new Phase 5 test modules (86 test cases total) ran and passed with Docker Desktop active (`0` failed, `0` skipped):

| Test File | Scope Covered |
| :--- | :--- |
| `tests/unit/test_developer_contracts.py` | Strict schema validation, extra field forbid rules, enum contracts, SHA-256 digest helpers |
| `tests/unit/test_workspace_policy.py` | Forbidden `TORQ CODE` & `TORQ STUDIO` roots, extension/size/batch limits, secret patterns |
| `tests/unit/test_path_guard.py` | `../` traversal, `%2e/%2f/%5c` encoding, UNC, ADS `:`, Win32 reserved names, trailing dot/space, case collision, symlinks/junctions, hardlinks |
| `tests/unit/test_workspace_reader.py` | Bounded UTF-8 reads, manifest extraction, binary/oversized/secret rejections, read-only git inspection |
| `tests/unit/test_patch_validator.py` | Hash verification, unified diff patching, scope checking, embedded secret literal blocking, duplicate target detection |
| `tests/unit/test_patch_applier.py` | Atomic temp-file + `os.replace`, TOCTOU live-hash verification, intra-batch auto-revert on partial failure |
| `tests/unit/test_change_manager.py` | End-to-end validate -> snapshot -> apply pipeline and immutable `FileChangeRecord` generation |
| `tests/unit/test_snapshot_manager.py` | Task snapshot capture, integrity verification, clean rollback, user-conflict preservation (`conflicted_files`) |
| `tests/unit/test_command_policy.py` | Argv allowlist, metacharacter injection blocks, shell/curl/pip/docker/git-push rejections, secret arg blocking |
| `tests/unit/test_sandbox_runner.py` | Hardened Docker flag verification, container env isolation (`os.environ` exclusion), fail-closed Docker unavailability, `ValidationRunner` budgets |
| `tests/unit/test_developer_agent_permissions.py` | Read-only 6-tool profile, denial of write/edit/delete/shell/network tools, `AgentPermissionBridge` enforcement |
| `tests/unit/test_developer_agent.py` | `DeveloperAgent` end-to-end `BaseAgent` execution producing `DeveloperChangeProposal` without host writes |
| `tests/unit/test_developer_execution_manager.py` | Plan approval gate, bounded 2-cycle self-correction, conflict-safe rollback, immutable `v1`/`v2` artifacts, telemetry events |
| `tests/unit/test_development_workflow.py` | `Software Implementation Workflow` creation, `WorkflowEngine` fail-closed routing, multi-task human approval resume, summary handoff |
| `tests/integration/test_developer_workspace_isolation.py` | Real host filesystem isolation, symlink/hardlink/secret blocks, sibling `TORQ CODE` & parent checkout write refusal |
| `tests/integration/test_developer_execution_pipeline.py` | **Live Docker (`torq-sandbox:latest`)** container E2E test execution (`pytest`), failed->self-corrected->passed loop, and rollback verification |

---

## 17. Static Verification & Full Regression Baseline

Executed after the final code edit on branch `studio/development`:

| Check Command | Verified Result |
| :--- | :--- |
| `pytest <16 Phase 5 test modules> -rs -q --tb=short -p no:cacheprovider` (Docker active) | **86 passed in 13.98s** (`0` failed, `0` skipped) |
| `pytest tests/unit tests/integration -rs -q --tb=short -p no:cacheprovider` (Docker active) | **455 passed, 1 warning in 77.24s** (`0` failed, `0` skipped; Phases 0–5 + Docker E2E) |
| `ruff check src/torq_studio <16 Phase 5 test modules>` | **All checks passed!** (exit `0`) |
| `mypy src/torq_studio --follow-imports=silent` | **Success: no issues found in 58 source files** (exit `0`) |
| `python -m compileall -q src tests` | Passed cleanly (exit `0`) |
| `pip check` | **No broken requirements found.** (exit `0`) |
| `node --check` on extracted `src/torq_code/ui/index.html` `<script>` | Passed cleanly (exit `0`) |

---

## 18. Repository & Project 1 Isolation Verification

- **`E:\Aiver\TORQ CODE`:** Inspected via `git -C "E:\Aiver\TORQ CODE" status --short`, branch check (`feature/v0.2.0-remediation`), and HEAD commit (`8886e2e`). Zero files modified by Phase 5.
- **GitHub Remote (`E:\Aiver\TORQ STUDIO`):** `origin` remains unchanged at `https://github.com/Kalaiselvan1702/TORQ-STUDIO.git` on branch `studio/development`.
- **Inherited `src/torq_code/` Package:** Zero source modifications made in `src/torq_code/`.

---

## 19. Files Created and Modified in Phase 5

### Created Modules (`src/torq_studio/agents/developer/` & `src/torq_studio/development/`)
- `src/torq_studio/agents/developer/__init__.py`
- `src/torq_studio/agents/developer/agent.py`
- `src/torq_studio/agents/developer/definitions.py`
- `src/torq_studio/agents/developer/prompts.py`
- `src/torq_studio/development/__init__.py`
- `src/torq_studio/development/contracts.py`
- `src/torq_studio/development/workspace_policy.py`
- `src/torq_studio/development/path_guard.py`
- `src/torq_studio/development/workspace_reader.py`
- `src/torq_studio/development/snapshot_manager.py`
- `src/torq_studio/development/patch_validator.py`
- `src/torq_studio/development/patch_applier.py`
- `src/torq_studio/development/change_manager.py`
- `src/torq_studio/development/command_policy.py`
- `src/torq_studio/development/sandbox_runner.py`
- `src/torq_studio/development/validation_runner.py`
- `src/torq_studio/development/execution_manager.py`
- `src/torq_studio/development/workflow.py`

### Modified Existing Studio Modules
- `src/torq_studio/errors.py` (added `WorkspaceSecurityError` and `CommandPolicyError`)
- `src/torq_studio/agents/__init__.py` (exported `DeveloperAgent`, `DEVELOPER_MODEL_READ_TOOLS`, and related helpers)
- `src/torq_studio/orchestration/workflow_engine.py` (added `developer_manager` wiring, fail-closed task routing, human-attention approval gate resumption, and summary handoff generation)

### Created Documentation & Test Modules
- `docs/studio/PHASE_5_IMPLEMENTATION_REPORT.md`
- 14 unit test modules (`tests/unit/test_developer_*.py`, `tests/unit/test_workspace_*.py`, `tests/unit/test_path_guard.py`, `tests/unit/test_patch_*.py`, `tests/unit/test_change_manager.py`, `tests/unit/test_snapshot_manager.py`, `tests/unit/test_command_policy.py`, `tests/unit/test_sandbox_runner.py`, `tests/unit/test_development_workflow.py`)
- 2 integration test modules (`tests/integration/test_developer_workspace_isolation.py`, `tests/integration/test_developer_execution_pipeline.py`)

---

## 20. Phase 6 Handoff Readiness

On successful completion of all scheduled development `WorkItem` tasks under `software_implementation_workflow`, `WorkflowEngine` automatically builds and persists a `development_execution_summary` artifact (`DevelopmentExecutionSummary`) containing:
- Completed, failed, and blocked task lists referencing their `DeveloperExecutionReport` artifacts
- Deduplicated sorted lists of `changed_files` and `created_files`
- Per-command sandbox validation outcomes and known platform limitations
- Explicit handoff metadata (`handoff_status="awaiting_phase_6_review_and_qa"`, `ready_for_phase_6_review=True`) ready for Phase 6 Reviewer / QA Verification Agents.
