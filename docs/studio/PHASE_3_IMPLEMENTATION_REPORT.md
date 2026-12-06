# TORQ STUDIO — Phase 3 Implementation Report

**Phase:** Phase 3 — Factory Orchestration Engine, Workflow State Machine & Persistence  
**Date:** 2026-12-06  
**Branch:** `studio/development`  
**Base Commit:** `29cb44b` (Phase 2 runtime)  
**Original Project 1 (`E:\Aiver\TORQ CODE`):** Verified untouched (`feature/v0.2.0-remediation` at `8886e2e`)

---

## 1. Overall Orchestration Architecture

Phase 3 implements the deterministic, sequential Factory Orchestration and Persistence layer under `src/torq_studio/orchestration/` and `src/torq_studio/persistence/`. `FactoryOrchestrator` acts as the sole workflow control authority, coordinating `WorkflowEngine`, `TaskDependencyResolver`, `ApprovalManager`, sequential `AgentScheduler`, `RecoveryManager`, `ArtifactStore`, `FactoryStore` (`~/.torq/studio.db`), and `WorkflowEventBus`.

```mermaid
flowchart TB
    CALLER["User / API / CLI Caller"] --> ORCH["FactoryOrchestrator (orchestrator.py)"]
    ORCH --> ENGINE["WorkflowEngine (workflow_engine.py)"]
    ORCH --> REC["RecoveryManager (recovery.py)"]
    ENGINE --> SM["WorkflowStateMachine (state_machine.py)"]
    ENGINE --> DAG["TaskDependencyResolver (dependency_resolver.py)"]
    ENGINE --> APR["ApprovalManager (approval_manager.py)"]
    ENGINE --> SCHED["AgentScheduler [max_concurrent=1] (scheduler.py)"]
    SCHED --> REG["AgentRegistry & BaseAgent (Phase 2 runtime)"]
    ENGINE --> ARTS["ArtifactStore (persistence/artifact_store.py)"]
    APR --> ARTS
    ENGINE --> STORE["FactoryStore ~/.torq/studio.db (persistence/factory_store.py)"]
    APR --> STORE
    ARTS --> STORE
    SCHED --> STORE
    REC --> STORE
    ENGINE --> BUS["WorkflowEventBus (orchestration/events.py)"]
    BUS --> STORE
    BUS --> SSE["RunEventBroadcaster SSE (torq_code)"]
```

---

## 2. Workflow State Machine (`orchestration/state_machine.py`)

`WorkflowStateMachine` defines explicit transition tables (`WORKFLOW_TRANSITIONS`, `STAGE_TRANSITIONS`, `WORK_ITEM_TRANSITIONS`, `APPROVAL_TRANSITIONS`) and rejects illegal state jumps with `WorkflowTransitionError`. Every accepted transition emits a `StateTransitionRecord` (previous state, new state, actor type/ID, reason, UTC timestamp, workflow/stage/work-item IDs). Idempotent handling is enforced for repeated identical cancellations, pauses, and approvals.

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> READY
    CREATED --> CANCELLED
    READY --> RUNNING
    READY --> PAUSED
    READY --> CANCELLED
    READY --> FAILED
    RUNNING --> WAITING_FOR_APPROVAL
    WAITING_FOR_APPROVAL --> RUNNING: approved / changes requested
    WAITING_FOR_APPROVAL --> FAILED: rejected
    WAITING_FOR_APPROVAL --> CANCELLED
    RUNNING --> PAUSED
    PAUSED --> RUNNING: resume
    PAUSED --> CANCELLED
    RUNNING --> RECOVERY_REQUIRED: interrupted execution
    RECOVERY_REQUIRED --> PAUSED: operator recovery ack
    RECOVERY_REQUIRED --> FAILED
    RECOVERY_REQUIRED --> CANCELLED
    RUNNING --> COMPLETED
    RUNNING --> FAILED
    RUNNING --> CANCELLED
```

---

## 3. DAG Dependency Resolution (`orchestration/dependency_resolver.py`)

`TaskDependencyResolver` validates both `WorkflowStage` and `WorkItem` graphs deterministically using Kahn's algorithm with a priority-keyed min-heap `(-priority, registration_index, work_item_id)`:

- Rejects duplicate IDs, self-dependencies, unknown dependency references, and cycles (`DependencyResolutionError`).
- Computes deterministic topological execution ordering and ready work items (`get_ready_items`).
- Propagates upstream failures deterministically (`propagate_failures` → `BLOCKED`).

```mermaid
flowchart LR
    W1["wi-design-1 (PENDING -> SUCCEEDED)"] --> W2["wi-design-2 (PENDING -> READY -> SUCCEEDED)"]
    W3["wi-fail (FAILED)"] --> W4["wi-child (BLOCKED)"]
    W4 --> W5["wi-grandchild (BLOCKED)"]
```

---

## 4. Approval Architecture (`orchestration/approval_manager.py`)

- Only human `"user"` actors with non-blank `actor_id` may resolve approval gates (`ApprovalRequiredError` raised for `"agent"` actors).
- Every `ApprovalRequest` records `artifact_id` and `artifact_version` and verifies at resolution time that the referenced version is still the latest version in `ArtifactStore` (preventing stale approvals after revisions).
- Supports `approve`, `reject` (blocks downstream stages and fails run), `request_changes` (routes stage back to `READY` for a new artifact version), and `cancel_pending_for_workflow`.

---

## 5. Sequential Scheduler Design (`orchestration/scheduler.py`)

- Enforces `max_concurrency = 1` (`max_concurrent_developers == 1`).
- Verifies assigned agent exists and is enabled in `AgentRegistry` (never silently substitutes another agent).
- Verifies work-item dependencies have all `SUCCEEDED`.
- Persists a `"running"` row in `agent_executions` **before** calling `BaseAgent.execute()`, then updates it upon return—ensuring crashes during external LLM calls are never mistaken for completed executions.

---

## 6. Immutable Artifact Versioning (`persistence/artifact_store.py`)

- `ArtifactEnvelope` stores `json` or `markdown` payloads scrubbed of secrets (`scrub_secrets()`) with SHA-256 `content_hash`.
- `create_revision()` writes a new row in `artifact_versions` (`version = vN + 1`, `supersedes_artifact_id = "<id>@vN"`) while leaving prior versions immutable.
- `get_artifact(..., verify_integrity=True)` recomputes SHA-256 and raises `ArtifactValidationError` on tampering.
- `export_to_workspace()` writes safely inside `<workspace>/.torq/artifacts/<workflow_id>/` via `StudioSettings.resolve_workspace_artifacts_dir()`.

---

## 7. Database Schema & Migration Strategy (`persistence/factory_store.py`)

- Dedicated global SQLite database at `~/.torq/studio.db` (`PRAGMA journal_mode=WAL`, `PRAGMA busy_timeout=5000`, `PRAGMA foreign_keys=ON`), completely separate from `~/.torq/sessions.db`.
- Centralized forward migrations (`MIGRATIONS`, `SCHEMA_VERSION = 1`) executed inside `BEGIN IMMEDIATE` transactions.
- Corrupt DB files are backed up (`*.corrupt.<timestamp>`) and cleanly recreated.
- Optimistic concurrency (`version` column check on `workflow_runs` and `approvals`) raises `ConcurrencyConflictError` on stale writes.

```mermaid
erDiagram
    projects ||--o{ workflow_runs : "owns"
    workflow_definitions ||--o{ workflow_runs : "instantiates"
    workflow_runs ||--|{ workflow_stages : "contains"
    workflow_runs ||--o{ workflow_events : "audits"
    workflow_stages ||--o{ work_items : "schedules"
    workflow_stages ||--o{ approvals : "gates"
    workflow_stages ||--o{ artifacts : "produces"
    artifacts ||--|{ artifact_versions : "versions"
    work_items ||--o| agent_executions : "tracks"
```

---

## 8. FactoryOrchestrator & Recovery Semantics (`orchestrator.py`, `recovery.py`)

- `FactoryOrchestrator` exposes `create_project`, `get_project`, `create_workflow`, `get_workflow`, `get_stages`, `get_work_items`, `start_workflow`, `pause_workflow`, `resume_workflow`, `cancel_workflow`, `approve_stage`, `reject_stage`, `request_stage_changes`, `get_workflow_events`, `get_pending_approvals`, `get_artifacts`, and `recover_on_startup`.
- `RecoveryManager` scans non-terminal runs on startup:
  - Interrupted `RUNNING` stages/items or `"running"` `agent_executions` → transitioned to `RECOVERY_REQUIRED` (`resumable=False`, emits `workflow.recovery_required`) until operator `acknowledge_recovery()`.
  - `PAUSED` → remains `PAUSED` (`resumable=True`).
  - `WAITING_FOR_APPROVAL` → awaits pending gate, or reconciles stage to `SUCCEEDED` if gate was already `APPROVED` prior to crash.

---

## 9. Event Architecture & Security Boundaries

- All 24 lifecycle events (`workflow.*`, `stage.*`, `approval.*`, `work_item.*`, `artifact.created`, `agent.dispatched/completed/failed`, `workflow.recovery_required`) are persisted to `workflow_events` and broadcast to `RunEventBroadcaster` with `scrub_secrets()` applied.
- Agents cannot call state-machine or approval transitions; `ApprovalManager` rejects non-`"user"` actors; `Project` validates repository containment inside `workspace_root`; `ArtifactStore.export_to_workspace()` enforces workspace artifact confinement.

---

## 10. Files Created & Modified

### Created (`src/torq_studio/`)
- `src/torq_studio/orchestration/__init__.py`
- `src/torq_studio/orchestration/models.py`
- `src/torq_studio/orchestration/state_machine.py`
- `src/torq_studio/orchestration/dependency_resolver.py`
- `src/torq_studio/orchestration/events.py`
- `src/torq_studio/orchestration/approval_manager.py`
- `src/torq_studio/orchestration/scheduler.py`
- `src/torq_studio/orchestration/workflow_engine.py`
- `src/torq_studio/orchestration/recovery.py`
- `src/torq_studio/orchestration/orchestrator.py`
- `src/torq_studio/persistence/__init__.py`
- `src/torq_studio/persistence/factory_store.py`
- `src/torq_studio/persistence/artifact_store.py`

### Created (`tests/` & `docs/`)
- `tests/unit/test_workflow_models.py`
- `tests/unit/test_workflow_state_machine.py`
- `tests/unit/test_dependency_resolver.py`
- `tests/unit/test_approval_manager.py`
- `tests/unit/test_agent_scheduler.py`
- `tests/unit/test_artifact_store.py`
- `tests/unit/test_factory_store.py`
- `tests/unit/test_workflow_engine.py`
- `tests/unit/test_factory_orchestrator.py`
- `tests/unit/test_workflow_recovery.py`
- `tests/integration/test_factory_workflow_integration.py`
- `docs/studio/PHASE_3_IMPLEMENTATION_REPORT.md`

---

## 11. Testing Results & Known Limitations

- **Phase 3 Suite (`11` test files):** `19 passed in 3.91s` (deterministic test agents with mocked `ModelGateway` + real SQLite WAL persistence and restart simulations).
- **Ruff Lint (all `src/torq_studio` + Phase 3 tests):** `All checks passed!` (`exit 0`).
- **Mypy Strict (`mypy src/torq_studio --follow-imports=silent`):** `Success: no issues found in 28 source files` (`exit 0`).
- **Compileall / Pip Check / JS Check:** All exited `0`.
- **Full Unit + Docker E2E Suite (with Docker Desktop running):** `docker desktop start; .\.venv\Scripts\pytest.exe tests/unit tests/integration -rs -q --tb=short -p no:cacheprovider` → **`338 passed, 0 failed, 0 skipped`** in `63.44s` (`329` unit tests + `9` integration tests including `7/7` Docker sandbox E2E tests, `test_agent_runtime_integration.py`, and `test_factory_workflow_integration.py`).
- **Two-Process SQLite Restart Verification:** Process 1 persisted project, workflow, artifact, and pending approval gate (`P1_OK`); Process 2 reopened `studio.db` cleanly, detected the pending gate via `recover_on_startup()`, and verified schema version `1` (`P2_OK 1 1 1 1`).

### Known Limitations (Intentional Phase 3 Boundaries)
- Specialist agents (`RequirementsAnalystAgent`, `SolutionArchitectAgent`, `EngineeringPlannerAgent`, `DeveloperAgent`, `CodeReviewerAgent`, `QAEngineerAgent`, `DebuggerAgent`, `DocumentationAgent`) and full SDLC schemas are deferred to Phases 4–7.
- Parallel work-item execution (`max_concurrent_developers > 1`), Git worktree isolation, and Workbench UI integration remain deferred to Phases 8–9.
