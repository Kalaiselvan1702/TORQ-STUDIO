# TORQ STUDIO — Phase 8 Implementation Report
## Controlled Multi-Agent Parallelism (`concurrency` + Isolated Worktree Integration)

**Programme:** AIVER Mentorship Programme — Project 2  
**Project:** TORQ STUDIO — Agentic Software Factory  
**Repository:** `E:\Aiver\TORQ STUDIO`  
**Branch:** `studio/development`  
**Phase 7 Baseline Commit:** `0088779`  
**Original TORQ CODE Commit (Unmodified):** `8886e2e`  
**Docker Engine Verified:** `29.8.2` (`torq-sandbox:latest`)

---

## 1. Executive Summary

Phase 8 evolves TORQ STUDIO from a strictly sequential orchestrator into a controlled, deterministic, concurrency-aware Agentic Software Factory while preserving sequential safety and full backward compatibility across all Phase 0–7 templates.

Multiple independent Developer Agent tasks now run concurrently across dependency-safe execution waves without ever mutating the same writable directory: each task executes inside a dedicated Git worktree stored under `~/.torq/worktrees/<project_id>/<workflow_id>/`, guarded by SQLite-backed execution leases with monotonic `lease_generation` fencing tokens, background worker heartbeats, file ownership claims, multi-layer resource quotas, conservative conflict detection, and deterministic batch integration into the authorized project workspace.

### Core Guarantees Enforced
1. **Never share writable directories:** Parallel Developer Agents write only inside isolated per-task worktrees rooted strictly under `StudioSettings.resolve_studio_worktrees_dir()`.
2. **Bounded parallelism with hard caps:** `ConcurrencyPolicy` defaults `max_concurrent_developers = 2` (hard ceiling `4`) and `max_concurrent_agents = 2` (hard ceiling `8`), plus global, per-workflow, per-project, per-provider model request, and live Docker sandbox semaphore limits.
3. **Fail-closed fallback to sequential:** Non-Git directories, dirty user Git trees, missing `HEAD` commits, disabled concurrency policies, `allow_studio_repo_root` runs, or overlapping target file scopes automatically downgrade to sequential execution with recorded fallback reasons rather than risking corruption.
4. **Conservative conflict blocking & human-edit protection:** Same-file or directory-overlapping changes between concurrent tasks abort integration cleanly (`MergeConflictError`), and applying integrated changes to the user workspace aborts before overwriting any file whose SHA-256 changed concurrently in the user's working directory.
5. **Verified Full Regression + Live Docker:** `508 passed, 0 failed, 0 skipped` across Phases 0–8 (including live Docker container sandboxes and real Git multi-worktree 2-wave execution).

---

## 2. Phase 8 Architecture Overview

```mermaid
flowchart TB
    Service["FullSDLCFactoryService / WorkflowCompositionService"] --> Engine["WorkflowEngine"]
    Engine -->|"implementation stage (full_sdlc / implementation)"| Controller["ConcurrencyController"]
    Engine -->|"read-only parallelizable work"| AgentSched["AgentScheduler"]
    Engine -->|"startup recovery"| RecMgr["RecoveryManager"] --> ConRec["ConcurrencyRecoveryService"]

    subgraph Concurrency["src/torq_studio/concurrency/"]
        Policy["ConcurrencyPolicy + evaluate_parallel_eligibility"]
        WaveSched["DependencyAwareParallelScheduler"]
        Pool["BoundedExecutionPool"]
        Leases["ExecutionLeaseManager (fencing generation)"]
        HB["WorkerHeartbeatRunner"]
        Resources["ResourceManager (global/wf/proj/provider/sandbox)"]
    end

    subgraph Isolation["src/torq_studio/development/"]
        Ownership["FileOwnershipManager (READ/WRITE claims)"]
        Worktrees["WorktreeManager (mirror.git + per-task/integration)"]
        DevMgr["DeveloperExecutionManager (sandbox + changesets)"]
        Conflicts["ConflictDetector"]
        Merger["MergeCoordinator (cherry-pick + ChangeManager apply)"]
    end

    DB[("FactoryStore SQLite v2 (~/.torq/studio.db)")]
    Docker["DockerSandboxManager (--network none)"]
    UserWS["Authorized Project Workspace (untouched until verified batch apply)"]

    Controller --> Policy
    Controller --> WaveSched
    Controller --> Pool
    Controller --> Leases
    Controller --> HB
    Controller --> Resources
    Controller --> Ownership
    Controller --> Worktrees
    Controller --> DevMgr
    Controller --> Conflicts
    Controller --> Merger

    Leases --> DB
    Ownership --> DB
    Worktrees --> DB
    Resources --> DB
    Conflicts --> DB
    Merger --> DB

    DevMgr --> Docker
    Merger --> UserWS
```

---

## 3. Concurrency Policy, Caps & Sequential Fallback Rules

| Setting / Field (`StudioSettings` & `ConcurrencyPolicy`) | Default | Bounds / Hard Ceiling | Purpose |
|---|---:|---:|---|
| `concurrency_enabled` / `enabled` | `True` | bool | Global kill-switch forcing pure sequential execution when `False` |
| `max_concurrent_developers` | `2` | `1 .. 4` (`HARD_MAX_CONCURRENT_DEVELOPERS`) | Maximum simultaneous isolated Developer tasks |
| `max_concurrent_agents` | `2` | `1 .. 8` | Global active agent slot ceiling |
| `max_concurrent_per_workflow` | `2` | `1 .. max_concurrent_agents` | Single-workflow fairness limit |
| `max_concurrent_per_project` | `2` | `1 .. max_concurrent_agents` | Shared-repository fairness limit |
| `max_concurrent_model_requests` | `2` | `1 .. 16` | Concurrent LLM gateway calls bounded in `AgentExecutor` |
| `max_concurrent_sandboxes` | `2` | `1 .. 8` | Concurrent Docker containers bounded in `DeveloperExecutionManager` and `MergeCoordinator` |
| `provider_concurrency_limits` | `{}` | per-provider ints `>= 1` | Optional per-provider request semaphore caps (`groq`, `gemini`, `ollama`) |
| `lease_ttl_seconds` | `60.0` | `>= 1.0` | Execution lease & ownership claim expiry TTL |
| `heartbeat_interval_seconds` | `10.0` | `< lease_ttl_seconds` | Background worker renewal interval |
| `require_isolated_worktree` | `True` | bool | Requires clean Git worktree isolation for `> 1` concurrent developer writes |

Cross-field invariants validated automatically in both `StudioSettings` and `ConcurrencyPolicy`:
- `max_concurrent_developers <= max_concurrent_agents`
- `max_concurrent_per_workflow <= max_concurrent_agents`
- `max_concurrent_per_project <= max_concurrent_agents`
- `heartbeat_interval_seconds < lease_ttl_seconds`
- `ConcurrencyPolicy.clamp_to_settings(settings)` ensures caller-supplied policies cannot override host ceilings upward.

`evaluate_parallel_eligibility(...)` downgrades cleanly to sequential (`parallel_eligible = False`) whenever:
1. `policy.enabled` is `False` or `max_concurrent_developers <= 1`
2. Only `<= 1` ready independent task exists
3. `allow_studio_repo_root` is `True`
4. `require_isolated_worktree` is `True` and any of: `not git_baseline.is_git_repo`, `not git_baseline.is_clean` (`dirty_user_working_tree`), or `git_baseline.baseline_commit is None`

---

## 4. Parallel Batch Wave Scheduling & Resource Control Flow

```mermaid
sequenceDiagram
    autonumber
    participant WE as WorkflowEngine
    participant CC as ConcurrencyController
    participant Sched as DependencyAwareParallelScheduler
    participant RM as ResourceManager
    participant LM as ExecutionLeaseManager
    participant FO as FileOwnershipManager
    participant WT as WorktreeManager
    participant Pool as BoundedExecutionPool
    participant Dev as DeveloperExecutionManager

    WE->>CC: execute_implementation_stage(project, run, stage)
    CC->>WT: inspect_project_baseline(project.workspace_root) [read-only]
    loop Until all stage WorkItems SUCCEEDED or max_parallel_batches reached
        CC->>Sched: select_next_wave(stage_items, policy, baseline)
        Note right of Sched: Filters satisfied dependencies,<br/>checks extract_task_target_paths overlap,<br/>caps batch at max_concurrent_developers
        Sched-->>CC: ScheduledWave(items, parallel_mode, fallback_reasons)
        opt First parallel wave & clean Git repo
            CC->>WT: ensure_managed_mirror() + create_or_get_integration_worktree()
        end
        CC->>Pool: run_batch(worker_fns) [BoundedExecutionPool(max_developers)]
        par For each task in wave concurrently
            Pool->>WT: create_task_worktree(branch=torq/task/<id>/<exec>)
            Pool->>RM: reserve_execution_slot(workflow_id, project_id, developer)
            Pool->>LM: acquire_lease(work_item_id, execution_id, worker_id)
            Pool->>FO: acquire_claim(target_paths, ClaimMode.WRITE, fencing_token)
            Note over Pool,Dev: WorkerHeartbeatRunner renews lease & ownership TTLs
            Pool->>Dev: execute_task(..., execution_workspace_root=task_wt, lease_id, lease_generation, claim)
            Dev->>RM: reserve_model_slot(provider) / reserve_sandbox_slot()
            Dev->>LM: verify_fencing + FileOwnershipManager.verify_claim_and_proposed_paths()
            Dev-->>Pool: DeveloperTaskOutcome(changeset, report_artifact)
            Pool->>FO: release_claim(claim)
            Pool->>LM: release_lease(lease, LeaseStatus.RELEASED)
        end
    end
```

### Scheduler Overlap Prevention
`DependencyAwareParallelScheduler.select_next_wave(...)`:
1. Computes ready `WorkItem`s whose `depends_on` IDs are all `SUCCEEDED` in `stage_items` and whose status is `PENDING` / `READY`.
2. Evaluates `evaluate_parallel_eligibility(...)` against `ConcurrencyPolicy` and `GitBaselineStatus`.
3. In parallel mode, greedily admits non-overlapping ready tasks up to `policy.max_concurrent_developers`: any task lacking declared `target_files` (conservative unknown scope) or sharing any normalized path or parent/child directory prefix with an already-selected task in the wave is deferred to a later wave.
4. Persists `parallel_batches` rows in SQLite and emits `EVENT_CONCURRENCY_BATCH_CREATED`.

---

## 5. Execution Leases, Heartbeats & Fencing State Machine

```mermaid
stateDiagram-v2
    [*] --> ACTIVE: acquire_lease() [UNIQUE partial index on work_item_id WHERE status='active']
    ACTIVE --> ACTIVE: renew_lease() via WorkerHeartbeatRunner [inserts worker_heartbeats]
    ACTIVE --> RELEASED: release_lease() on clean task completion
    ACTIVE --> EXPIRED: TTL exceeded without heartbeat [expire_stale_leases()]
    ACTIVE --> RECOVERY_REQUIRED: process crash / server restart [ConcurrencyRecoveryService]
    EXPIRED --> [*]
    RELEASED --> [*]
    RECOVERY_REQUIRED --> [*]
```

Key protections in `ExecutionLeaseManager` (`src/torq_studio/concurrency/lease_manager.py`):
- **Single active owner per `work_item_id`:** Enforced at the SQLite layer via `CREATE UNIQUE INDEX IF NOT EXISTS idx_active_lease_work_item ON execution_leases(work_item_id) WHERE status = 'active'`.
- **Stale lease expiry before takeover:** Expired active leases transition atomically to `LeaseStatus.EXPIRED` and bump `lease_generation = max(existing_generations) + 1`.
- **Fencing token verification:** `DeveloperExecutionManager.execute_task(...)` verifies `store.verify_lease_fencing(lease_id=..., expected_generation=...)` and `FileOwnershipManager.verify_claim_and_proposed_paths(...)` immediately **before** invoking `ChangeManager.apply_approved_changeset(...)`. Any superseded worker raises `LeaseConflictError` / `OwnershipConflictError` before writing to disk.
- **Background renewal:** `WorkerHeartbeatRunner` updates `execution_leases.last_heartbeat_at` / `expires_at`, appends `worker_heartbeats`, updates `workspace_claims` TTL via `FileOwnershipManager.renew_claim(...)`, and emits `EVENT_WORKER_HEARTBEAT_MISSED` if a renewal fails due to fencing loss.

---

## 6. Isolated Git Worktree Lifecycle & Integration Pipeline

```mermaid
flowchart LR
    Repo["User Project Repo (read-only inspected, HEAD never committed by Studio)"]
    Mirror["~/.torq/worktrees/<proj>/<wf>/mirror.git (--bare --no-hardlinks)"]
    IntWT["~/.torq/worktrees/<proj>/<wf>/integration (branch: torq/integration/<wf>)"]
    TaskWT1["~/.torq/worktrees/<proj>/<wf>/tasks/<wi-1>_<exec>/ (branch: torq/task/<wi-1>/<exec>)"]
    TaskWT2["~/.torq/worktrees/<proj>/<wf>/tasks/<wi-2>_<exec>/ (branch: torq/task/<wi-2>/<exec>)"]
    Detect["ConflictDetector.inspect_batch()"]
    Verify["MergeCoordinator._verify_integrated_tree() [DockerSandboxManager]"]
    Apply["MergeCoordinator.apply_integrated_to_project_workspace()"]

    Repo -->|"clone --bare (read-only source)"| Mirror
    Mirror -->|"git worktree add"| IntWT
    Mirror -->|"git worktree add at current_integration_commit"| TaskWT1
    Mirror -->|"git worktree add at current_integration_commit"| TaskWT2
    TaskWT1 -->|"commit_task_worktree()"| Detect
    TaskWT2 -->|"commit_task_worktree()"| Detect
    Detect -->|"clean: deterministic cherry-pick by work_item_id order"| IntWT
    IntWT --> Verify
    Verify -->|"all batches done + initial_workspace_hashes match"| Apply
    Apply -->|"ChangeManager atomic workspace update (working tree only)"| Repo
```

### Safe Git Execution & Cross-Platform Isolation
`WorktreeManager` (`src/torq_studio/development/worktree_manager.py`):
- Validates every identifier via `validate_safe_identifier`, resolves paths strictly inside `~/.torq/worktrees/<project_id>/<workflow_id>/`, and rejects symlinks/junctions via `is_symlink_or_junction`.
- Runs all Git commands with `shell=False`, fixed argument arrays, isolated `GIT_CONFIG_GLOBAL` pointed at an empty file, `GIT_TERMINAL_PROMPT=0`, `GIT_ASKPASS=""`, and forced flags `-c core.hooksPath=<empty_hooks> -c core.symlinks=false -c submodule.recurse=false -c commit.gpgsign=false -c core.fsmonitor=false`.
- Preserves platform `etc/gitconfig` defaults (such as Windows `core.autocrlf=true`) instead of setting `GIT_CONFIG_NOSYSTEM=1` so unmodified CRLF user checkouts are never misclassified as dirty working trees.
- Never runs `git commit`, `git checkout`, or `git stash` inside the user's repository: task branches and integration commits live solely in `~/.torq/worktrees/`. When applying final integrated changes via `MergeCoordinator.apply_integrated_to_project_workspace(...)`, user working-tree files receive deterministic file-level edits through `ChangeManager` while the user's `HEAD` commit hash stays unchanged.

---

## 7. Conservative Conflict Detection & User-Edit Protection

```mermaid
flowchart TD
    B["Batch TaskChangesetBundles"] --> CD["ConflictDetector.inspect_batch()"]
    CD --> C1{"Duplicate / Overlapping normalized file paths across tasks?"}
    C1 -- Yes --> Block1["ConflictReport (file_overlap / overlapping_parent_directory)"]
    C1 -- No --> C2{"Modified existing paths already changed since plan baseline?"}
    C2 -- Yes --> Block2["ConflictReport (stale_plan_baseline)"]
    C2 -- No --> CP["Sequential cherry-pick into integration worktree (sorted by work_item_id)"]
    CP --> C3{"Git merge / cherry-pick exit != 0?"}
    C3 -- Yes --> Reset["git cherry-pick --abort + git reset --hard base_commit"] --> Block3["ConflictReport (git_merge_conflict)"]
    C3 -- No --> Val["Optional Docker validation on integrated tree"]
    Val --> CheckHash{"Before final user apply: any user file SHA-256 != initial_workspace_hashes?"}
    CheckHash -- Yes --> Block4["Refuse overwrite (MergeConflictError: concurrent user workspace edit detected)"]
    CheckHash -- No --> ApplyClean["Apply integrated changes cleanly via ChangeManager"]
    Block1 --> Human["Persist conflict_reports + STAGE_IMPLEMENTATION -> FAILED / Attention"]
    Block2 --> Human
    Block3 --> Human
    Block4 --> Human
```

Notable safety rules verified by tests:
- **Disjoint hunks on the same file do NOT auto-merge:** If two concurrent tasks modify different lines of `shared.py`, `ConflictDetector.inspect_batch(...)` rejects the batch before cherry-picking (`affected_paths = ["shared.py"]`, `requires_human_intervention = True`).
- **Case-insensitive Windows normalization:** `FileOwnershipManager` (`src/torq_studio/development/file_ownership.py`) normalizes claim paths case-insensitively on Windows (`nt`) while preserving exact relative paths in manifests, catching collisions like `Src/App.py` vs `src/app.py` and directory prefix overlaps (`src/` vs `src/mod.py`).
- **Concurrent user edits respected:** Before `apply_integrated_to_project_workspace(...)` writes to the user's repository, `snapshot_workspace_text_hashes(...)` re-hashes every touched target path against the initial snapshot captured at stage start; any external user modification aborts atomically before writing a single file.

---

## 8. Crash Recovery & Resume Sequence

```mermaid
sequenceDiagram
    autonumber
    participant Boot as RecoveryManager / Studio Startup
    participant CR as ConcurrencyRecoveryService
    participant DB as FactoryStore (SQLite v2)
    participant WT as WorktreeManager

    Boot->>CR: recover_all_interrupted() / recover_workflow_concurrency(wf_id)
    CR->>DB: list_execution_leases(workflow_id) [filter status == ACTIVE]
    Note right of CR: Marks active leases RECOVERY_REQUIRED,<br/>marks worker_instances stopped
    CR->>DB: list_workspace_claims(status == ACTIVE) [marked released]
    CR->>DB: list_worktree_records(workflow_id) [preserve ACTIVE worktrees -> RECOVERY_REQUIRED]
    CR->>DB: list_parallel_batches(workflow_id) [unfinished batches -> FAILED]
    loop Each active lease work_item
        CR->>DB: inspect artifacts for work_item_id / execution_id
        alt developer_execution_report exists and not integrated cleanly
            Note over CR: Classify completed_but_unmerged_items -> needs manual merge review
        else No verified completion report
            CR->>DB: update_work_item status -> BLOCKED
            Note over CR: Classify uncertain_work_item_ids (ambiguous mid-flight side effects)
        end
    end
    CR->>DB: update WorkflowRun.status -> RECOVERY_REQUIRED + emit EVENT_EXECUTION_RECOVERY_REQUIRED
    CR-->>Boot: ConcurrencyRecoveryReport(recovered_leases, completed_but_unmerged_items, uncertain_work_item_ids, preserved_worktrees, incomplete_batches)
```

---

## 9. Persistence Migration (`FactoryStore` Schema v2)

`src/torq_studio/persistence/factory_store.py` increments `SCHEMA_VERSION` from `1` to `2` via idempotent `_MIGRATION_V2_STATEMENTS` executed automatically in `_init_schema()` inside SQLite WAL transactions:

| New Table | Key Columns & Constraints | Purpose |
|---|---|---|
| `worker_instances` | `worker_id` PK, `process_pid`, `host`, `status`, `started_at`, `last_seen_at`, `stopped_at` | Tracks worker pools across restarts |
| `execution_leases` | `lease_id` PK, `workflow_id` FK, `project_id` FK, `work_item_id` FK, `lease_generation`, `status` + **unique partial index** `idx_active_lease_work_item(work_item_id) WHERE status = 'active'` | Atomic exclusive work-item lease + fencing generation |
| `worker_heartbeats` | `heartbeat_id` PK, `lease_id` FK, `worker_id`, `execution_id`, `lease_generation`, `recorded_at`, `metadata_json` | Audit trail of liveness renewals |
| `workspace_claims` | `claim_id` PK, `project_id`, `workflow_id`, `work_item_id`, `relative_paths_json`, `claim_mode`, `fencing_token`, `status` | Active READ/WRITE path reservations |
| `parallel_batches` | `batch_id` PK, `workflow_id`, `stage_id`, `wave_index`, `work_item_ids_json`, `dispatch_order_json`, `status`, `peak_concurrency`, `fallback_reason` | Wave scheduling history and telemetry |
| `worktree_records` | `worktree_id` PK, `project_id`, `workflow_id`, `work_item_id`, `branch_name`, `worktree_path`, `repo_mirror_path`, `baseline_commit`, `head_commit`, `status` | Inventory of created/verified/preserved/removed worktrees |
| `integration_records` | `integration_id` PK, `batch_id`, `work_item_id`, `branch_name`, `base_commit`, `merged_commit`, `merge_order`, `status`, `validation_passed` | Audit log of wave integration steps |
| `conflict_reports` | `conflict_id` PK, `batch_id`, `workflow_id`, `conflict_type`, `severity`, `affected_paths_json`, `details`, `requires_human_intervention`, `resolution_status` | Persisted conflict blocks and escalations |
| `resource_reservations` | `reservation_id` PK, `workflow_id`, `work_item_id`, `resource_type`, `resource_key`, `units`, `status` | Global/workflow/project resource slot audit records |

Also added atomic SQLite transactional helper `append_stage_output_artifact(...)` so concurrent task completion handlers never lose `WorkflowStage.output_artifact_ids` entries under a read-modify-write race, plus `threading.Lock()` around `StudioEventEmitter._history` (`src/torq_studio/runtime/events.py`).

---

## 10. Runtime Integration Across Orchestrator & Agents

- **`src/torq_studio/runtime/executor.py` (`AgentExecutor`):** Added `set_resource_manager(...)` gating `_invoke_gateway(...)` through `ResourceManager.reserve_model_slot(request.provider)` so simultaneous LLM requests obey configured global and provider-specific semaphores.
- **`src/torq_studio/development/execution_manager.py` (`DeveloperExecutionManager`):** Added optional Phase 8 execution arguments (`execution_workspace_root`, `lease_id`, `lease_generation`, `ownership_claim`, `ownership_manager`, `resource_manager`, `execution_id_override`), returned `changeset: CodeChangeSet | None` inside `DeveloperTaskOutcome`, enforced pre-write lease fencing + path ownership validation before `ChangeManager` mutation, reserved sandbox slots cleanly, and appended stage artifact IDs atomically.
- **`src/torq_studio/orchestration/scheduler.py` (`AgentScheduler`):** Accepts optional `concurrency_policy` and `resource_manager`; retains sequential default (`1`) when omitted and provides bounded `execute_read_only_batch(...)` for safe read-only parallel batches.
- **`src/torq_studio/orchestration/workflow_engine.py` (`WorkflowEngine`):** Delegates `implementation` / `software_implementation` stage execution to `ConcurrencyController` when wired, stores parallel telemetry under `run.metadata["parallel_execution"]`, and translates pause, cancel, human-attention, and failure outcomes consistently into stage and workflow transitions.
- **`src/torq_studio/quality/quality_workflow.py` (`compose_full_sdlc_factory`):** Wires `ConcurrencyController`, `ConcurrencyRecoveryService`, `AgentExecutor.set_resource_manager(...)`, `AgentScheduler(concurrency_policy=...)`, `RecoveryManager(concurrency_recovery=...)`, and `WorkflowEngine(concurrency_controller=...)` into one coherent factory instance.
- **`src/torq_studio/workflows/service.py` & `src/torq_studio/workflows/composition.py`:** Exposes `FullSDLCFactoryService.get_concurrency_snapshot(workflow_id)` and `parallel_execution` status inside `get_workflow_status(workflow_id)` alongside downstream Code Review, QA Docker testing, Documentation, and Final Delivery.

---

## 11. Verification Summary & Live Docker Results

All checks below were executed after all Phase 8 code and test edits completed with live Docker Engine `29.8.2` running:

| Verification Check | Command | Outcome |
|---|---|---|
| Ruff linter (Phase 8 code + tests) | `.\.venv\Scripts\python.exe -m ruff check src/torq_studio tests/unit/test_concurrency_policy_and_resources.py tests/unit/test_lease_heartbeat_and_pool.py tests/unit/test_file_ownership_and_worktrees.py tests/unit/test_conflict_detector_and_merge.py tests/unit/test_concurrency_scheduler_recovery_and_metrics.py tests/unit/test_phase1_studio_foundation.py tests/integration/test_parallel_sdlc_e2e_docker.py` | **0 errors** (`All checks passed!`) |
| Type checker | `.\.venv\Scripts\python.exe -m mypy src/torq_studio --follow-imports=silent` | **0 errors** (`107 source files`) |
| Bytecode compile | `.\.venv\Scripts\python.exe -m compileall -q src` | **Exit code 0** |
| Dependency integrity | `.\.venv\Scripts\python.exe -m pip check` | **No broken requirements** |
| Frontend JS syntax | `node --check` on all `.js` files under `src/` | **Exit code 0** |
| Phase 8 unit + Docker E2E suite | `pytest tests/unit/test_concurrency*.py ... tests/integration/test_parallel_sdlc_e2e_docker.py` | **12 unit + 3 live Docker E2E passed** |
| Full Phase 0–8 regression suite | `.\.venv\Scripts\python.exe -m pytest tests/unit tests/integration -q` | **508 passed, 0 failed, 0 skipped** (`153.71s`) |

---

## 12. Sequential vs Parallel Observed Measurements

Measured inside `test_sequential_vs_parallel_execution_comparison_on_same_workload` (`tests/integration/test_parallel_sdlc_e2e_docker.py`) running the identical 4-task, 2-wave real Git + live Docker workload (`TASK-001` `math_ops.py`, `TASK-002` `text_ops.py` in Wave 1; `TASK-003` `tests/test_math_ops.py`, `TASK-004` `tests/test_text_ops.py` in Wave 2):

| Metric | Sequential Mode (`concurrency_enabled=False`) | Parallel Mode (`max_concurrent_developers=2`) |
|---|---:|---:|
| Implementation -> Documentation Approval Elapsed | **5.738 s** | **9.656 s** |
| Peak Concurrent Developers Observed | **1** (direct sequential path, `metrics: null`) | **2** (`peak_concurrent_developers=2`, `sandbox_peak_utilization=2`) |
| Parallel Batches Executed | 0 | **2** (`[TASK-001, TASK-002]`, `[TASK-003, TASK-004]`) |
| Per-Task Execution Durations (`task_execution_durations_ms`) | Direct inline sequence | `1391.90 ms`, `1097.46 ms`, `1252.73 ms`, `1300.47 ms` (sum `5042.56 ms`; 2-wave critical path ~`2.69 s`) |
| Task Queue Wait (`total_task_queue_time_ms`) | — | **0.055 ms** |
| Worktree Setup Overhead (`worktree_setup_duration_ms`) | 0 ms (direct sandboxed change apply) | **378.60 ms** |
| Git Mirror / Merge / Cleanup Overhead (`integration_duration_ms`) | 0 ms | **3021.71 ms** |
| Conflicts / Fallbacks / Stale Leases | 0 / 0 / 0 | 0 / 0 / 0 |

### Honest Analysis of Parallel Overhead vs Gain
- Because test inference calls used instant mocked responses (`0 ms` model latency) on 2-line Python modules, creating a bare mirror, spinning up 4 isolated Git worktrees (`378.6 ms`), and running two-wave Git commit/cherry-pick integration plus worktree cleanup (`3021.7 ms`) added **~3.40 s** of fixed isolation overhead, making sequential execution faster (`5.738 s` vs `9.656 s`) for ultra-tiny zero-latency tasks.
- At the same time, true simultaneous execution was proven both by explicit `asyncio.Barrier(2)` overlap in Wave 1 and Wave 2 (`test_real_git_two_wave_parallel_full_sdlc_and_live_docker`) and by two concurrent live Docker containers (`sandbox_peak_utilization = 2`) reducing critical-path task execution from ~5.04 s total task work to ~2.69 s across the 2 waves. On realistic LLM workloads where each task spans multiple seconds of model inference and test runs, cutting critical path across $k$ concurrent workers outweighs the fixed ~3.4 s Git isolation overhead.

---

## 13. Complete Phase 8 File Inventory

### New Modules Created
- `src/torq_studio/concurrency/__init__.py`
- `src/torq_studio/concurrency/contracts.py`
- `src/torq_studio/concurrency/policy.py`
- `src/torq_studio/concurrency/resource_manager.py`
- `src/torq_studio/concurrency/lease_manager.py`
- `src/torq_studio/concurrency/heartbeat.py`
- `src/torq_studio/concurrency/execution_pool.py`
- `src/torq_studio/concurrency/scheduler.py`
- `src/torq_studio/concurrency/controller.py`
- `src/torq_studio/concurrency/recovery.py`
- `src/torq_studio/development/file_ownership.py`
- `src/torq_studio/development/worktree_manager.py`
- `src/torq_studio/development/conflict_detector.py`
- `src/torq_studio/development/merge_coordinator.py`

### Updated Production Modules
- `src/torq_studio/errors.py`
- `src/torq_studio/config.py`
- `src/torq_studio/orchestration/events.py`
- `src/torq_studio/runtime/events.py`
- `src/torq_studio/runtime/executor.py`
- `src/torq_studio/persistence/factory_store.py`
- `src/torq_studio/development/execution_manager.py`
- `src/torq_studio/orchestration/scheduler.py`
- `src/torq_studio/orchestration/workflow_engine.py`
- `src/torq_studio/orchestration/recovery.py`
- `src/torq_studio/quality/quality_workflow.py`
- `src/torq_studio/workflows/composition.py`
- `src/torq_studio/workflows/service.py`

### Added & Updated Tests + Documentation
- `tests/unit/test_phase1_studio_foundation.py`
- `tests/unit/test_concurrency_policy_and_resources.py`
- `tests/unit/test_lease_heartbeat_and_pool.py`
- `tests/unit/test_file_ownership_and_worktrees.py`
- `tests/unit/test_conflict_detector_and_merge.py`
- `tests/unit/test_concurrency_scheduler_recovery_and_metrics.py`
- `tests/integration/test_parallel_sdlc_e2e_docker.py`
- `docs/studio/PHASE_8_IMPLEMENTATION_REPORT.md`

---

## 14. Readiness for Phase 9

- `FullSDLCFactoryService.get_workflow_status(...)` and `FullSDLCFactoryService.get_concurrency_snapshot(...)` expose live structured worker pool state (`active_task_count`, `executing_work_item_ids`, `queued_work_item_ids`, `active_leases`, `active_claims`, `latest_batch_status`, `conflict_alerts`, `fallback_reasons`, and `ConcurrencyMetrics`), giving the upcoming Phase 9 Studio Control Plane UI clean read/subscribe contracts without duplicating orchestration logic in frontend code.
- `E:\Aiver\TORQ CODE` remains untouched at commit `8886e2e`.
