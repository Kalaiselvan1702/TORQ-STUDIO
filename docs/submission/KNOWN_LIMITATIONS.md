# TORQ STUDIO — Known Limitations & Scope Classification

This document classifies implemented capabilities honestly without hiding platform or architectural restrictions.

---

## 1. Implemented (Verified End-to-End)

- **8 Specialist Agents (`AgentRegistry` + `BaseAgent` + `AgentExecutor`):** All eight roles enforce validated Pydantic I/O schemas, clamped execution budgets, and read-only tool profiles (`read_only=True`).
- **Deterministic Orchestration (`FactoryOrchestrator` + `WorkflowStateMachine` + `FullSDLCFactoryService`):** 12-stage `full_sdlc_v1` workflow with persistent stages, dependencies, 4 human approval gates (with stale artifact version rejection), pause/resume/cancel, and crash recovery.
- **WAL SQLite Persistence (`FactoryStore` v2) & Immutable Versioning (`ArtifactStore` + `ArtifactLineageService`):** SHA-256 content-hashed versioned artifacts, WAL online backup (`create_consistent_backup`), `PRAGMA integrity_check`, `foreign_keys=ON`, and preserved transaction rollback on failed migrations.
- **Filesystem & Command Security (`PathGuard`, `WorkspacePolicy`, `ChangeManager`, `CommandPolicy`):** Canonical root confinement, traversal/UNC/symlink/NTFS-junction rejection, secret-path exclusion, TOCTOU hash checks, snapshot rollback, and argv-only command validation.
- **Hardened Disposable Docker Sandbox (`SandboxRunner` + `DockerSandboxManager`):** `--network none`, `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--user 1000:1000`, memory/CPU/PID/timeout bounds, zero host Docker socket mount, zero `.env`/`.git` snapshot copies.
- **Controlled Multi-Agent Parallelism (`ConcurrencyController`):** Bounded wave scheduling, isolated Git worktrees (`~/.torq/worktrees/`), leases/fencing tokens, worker heartbeats, conservative file-overlap & user-edit conflict blocking, and `MergeCoordinator`.
- **Factory Workbench UI & API (`/api/studio/*` + SSE `/api/studio/events/stream`):** Offline bundled UI assets (0 external CDNs), 11 navigation views, desktop (`1440x900`, `1280x800`), tablet (`768x1024`), and mobile (`390x844`) layouts, preserved Ask/Plan/Agent Chat.
- **CLI & Packaging (`torq-studio` + `torq`):** Hardened `doctor`, `config`, `ui`, `workflow` commands, clean `torq_studio-0.1.0-py3-none-any.whl` and `.tar.gz` archives verified inside fresh isolated virtual environments.

---

## 2. Implemented with Restrictions / Honest Boundaries

- **Mocked LLM Deterministic Testing vs Live Cloud Models:** Automated end-to-end test suites (`test_full_sdlc_e2e_lifecycle.py`, `test_parallel_sdlc_e2e_docker.py`, `test_workbench_full_sdlc_interactions.py`) mock `ModelGateway.complete` for zero-cost reproducibility while running real orchestrator, persistence, Git worktree, filesystem, and Docker layers. Live cloud model latency, schema adherence, and rate limits depend on external provider availability and API quotas.
- **Git Prerequisite for Parallel Execution:** Multi-developer parallel worktree execution strictly requires a clean Git repository with an existing `HEAD` commit (`evaluate_parallel_eligibility`). Non-Git directories, dirty user working trees, `allow_studio_repo_root=True` runs, or overlapping target file scopes automatically downgrade to sequential execution.
- **Parallel Speedup Workload Threshold:** Benchmarking demonstrates that on short (`< 2s` per-task) workloads, fixed Git mirror/worktree setup (`~0.38s`) and batch merge/sandbox verification (`~3.2s`) make sequential execution faster (`5.77s` vs `10.37s`). Parallel execution outperforms sequential (`13.62s` vs `14.70s`) once concurrent task/model latency exceeds fixed isolation overhead.
- **Windows Docker Desktop Bind Mount Semantics:** On Windows hosts, `DockerSandboxManager` mounts an ephemeral host snapshot folder into `/workspace` over Docker Desktop's virtualization layer (`virtiofs`/`9p`), where container POSIX file mode bits are emulated by the mount bridge rather than native Linux ext4 permissions.
- **Interactive Browser Responsive Notes:** At intermediate/narrow desktop container widths (`~860px` body width), wide data tables inside `.overflow-x-auto` cards scroll horizontally within their own container wrappers cleanly without overflowing the page layout.
- **No Unbounded Background Retention Purge:** SQLite `workflow_events`, `artifact_versions`, and historical records are retained indefinitely unless purged manually; automated retention cron/TTL archiving is not implemented in `v0.1.0`.

---

## 3. Not Implemented / Intentionally Out of Scope (v0.1.0)

- Multi-user authentication / RBAC / remote deployment (TORQ STUDIO is strictly local-first `127.0.0.1` + `X-TORQ-Token`).
- Remote Git operations (`git push` / PR creation / automatic branch merging) by autonomous agents.
- Arbitrary host-machine shell terminal embedded in the web UI.
- Distributed multi-host worker orchestration or Kubernetes scheduling.
- Real-time bidirectional multi-cursor code editing in the UI (the Project Workbench file viewer is read-only by design; file edits occur solely through audited Developer tasks).
