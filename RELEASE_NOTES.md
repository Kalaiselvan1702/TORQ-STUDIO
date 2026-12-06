# TORQ STUDIO — Release Notes

**Version:** `0.1.0` (Phase 0–10 Submission Release)  
**Branch:** `studio/development`  
**Programme:** AIVER Mentorship Programme — Project 2  

---

## Milestones Delivered (Phases 0–10)

- **Phase 0 & 1 — Foundation & Packaging:** Separated `src/torq_studio/` from inherited `src/torq_code/`, added typed `StudioSettings`, `StudioError` hierarchy, secret-redacting logging, `torq-studio` CLI, and preserved `torq` legacy CLI compatibility.
- **Phase 2 — Agent Runtime:** Implemented `BaseAgent`, `AgentRegistry`, `AgentExecutor`, `ToolPermissionProfile` / `ToolAuthorizer`, clamped `ExecutionBudget`, `AgentContextBuilder`, and JSON-schema `OutputValidator`.
- **Phase 3 — Orchestration Engine & Persistence:** Added deterministic `FactoryOrchestrator`, `WorkflowEngine`, `WorkflowStateMachine`, `ApprovalManager`, `TaskDependencyResolver`, `RecoveryManager`, WAL SQLite `FactoryStore` (`~/.torq/studio.db`), and SHA-256 immutable `ArtifactStore`.
- **Phase 4 — Planning Specialists:** Delivered `RequirementsAnalystAgent`, `SolutionArchitectAgent`, and `EngineeringPlannerAgent` with human approval gates and DAG validation.
- **Phase 5 — Safe Autonomous Developer Engine:** Implemented `DeveloperAgent`, `WorkspacePolicy`, `PathGuard`, `PatchValidator`, `PatchApplier`, `SnapshotManager`, `ChangeManager`, `CommandPolicy`, `SandboxRunner`, and `DeveloperExecutionManager`.
- **Phase 6 — Quality & Delivery Specialists:** Implemented `CodeReviewerAgent`, `QAEngineerAgent`, `DebuggerAgent`, `DocumentationAgent`, `ReviewManager`, `QAManager`, `DebuggingManager`, `RemediationManager`, `DocumentationManager`, and `FinalDeliveryReport`.
- **Phase 7 — Complete Sequential SDLC (`full_sdlc_v1`):** Integrated all 8 agents into the 12-stage canonical lifecycle (`FullSDLCFactoryService`), failure classification, `ArtifactLineageService`, startup recovery, and `torq-studio workflow` CLI commands.
- **Phase 8 — Controlled Multi-Agent Parallelism:** Added `ConcurrencyController`, `ConcurrencyPolicy`, `ExecutionLeaseManager`, `WorkerHeartbeatRunner`, `ResourceManager`, `FileOwnershipManager`, isolated `WorktreeManager`, `ConflictDetector`, `MergeCoordinator`, and `ConcurrencyRecoveryService`.
- **Phase 9 — Factory Workbench UI:** Transformed the single-pane dashboard into the full Factory Workbench (`/api/studio/*`, SSE `/api/studio/events/stream`, 11 navigation views, 3-pane workspace IDE, unified/split diff viewer, responsive SVG DAG/lineage graphs, offline vendored assets) while preserving Ask/Plan/Agent Chat.
- **Phase 10 — Hardening, Verification & Submission:** Fixed failed-migration DB preservation inside `FactoryStore._init_with_recovery`, eliminated a latent persistence/orchestration circular import caught under standalone wheel execution, hardened `torq-studio doctor` diagnostics (`HEALTHY` / `WARNING` / `UNAVAILABLE` / `FAILED` + `--db` + SQLite integrity + UI assets + workspace/concurrency checks), added online WAL backup (`create_consistent_backup`), refreshed `.env.example` / `README.md`, verified clean wheel install & Docker builds, ran live browser/SDLC/parallel benchmarks, and assembled `docs/submission/`.

---

## Compatibility & Known Scope

- Requires Python `>= 3.11`, Git, and Docker Desktop / Engine for sandboxed test/validation execution.
- Cloud inference (`gemini`, `groq`) remains opt-in (`ALLOW_CLOUD_INFERENCE=false`, `ALLOW_CLOUD_CODE_CONTEXT=false` by default). Offline local inference uses Ollama (`http://localhost:11434`).
- Multi-task parallel execution requires a clean Git repository with an existing `HEAD` commit; non-Git or dirty working trees fail closed to sequential execution automatically. See `docs/submission/KNOWN_LIMITATIONS.md` for full details.
