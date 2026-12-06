# TORQ STUDIO — Phase 7 Implementation Report
## Complete Sequential SDLC Workflow Integration (`full_sdlc_v1`)

**Programme:** AIVER Mentorship Programme — Project 2  
**Project:** TORQ STUDIO — Agentic Software Factory  
**Repository:** `E:\Aiver\TORQ STUDIO`  
**Branch:** `studio/development`  
**Phase 6 Baseline Commit:** `5a56549`  
**Docker Engine Verified:** `29.8.2` (`torq-sandbox:latest`)

---

## 1. Executive Summary

Phase 7 integrates the Phase 4 planning specialists (`requirements_analyst`, `solution_architect`, `engineering_planner`), Phase 5 isolated implementation engine (`developer_agent`), and Phase 6 quality/delivery pipeline (`code_reviewer`, `qa_engineer`, `debugger_agent`, `documentation_agent`, `QualityWorkflowCoordinator`) into a single, canonical, persistent, strictly sequential Software Development Lifecycle (`full_sdlc_v1`, `max_concurrency = 1`).

Instead of forcing operators or downstream services to stitch together three disconnected workflow templates (`initial_software_planning_v1`, `software_implementation_v1`, `software_quality_delivery_v1`), `full_sdlc_v1` executes the complete project journey inside one audited `WorkflowRun` backed by `~/.torq/studio.db` while keeping all earlier Phase 0–6 workflow APIs fully functional for backward compatibility.

### Key Outcomes
- **Canonical SDLC Definition (`full_sdlc_v1`):** Deterministic 12-stage persisted DAG with human approval gates on `requirements_analysis`, `solution_architecture`, `engineering_planning`, and `documentation_approval`, plus conditional quality remediation branching on `conditional_debugging`, `remediation`, and `re_review_retest`.
- **Safe Intake & Dynamic Task Scheduling (`WorkflowCompositionService`):** Validates target workspaces fail-closed via `WorkspacePolicy` + `PathGuard` before mutating zero workspace files, supports idempotent brief submission via `idempotency_key`, persists `user_project_brief` provenance, and dynamically materializes ordered `implementation` `WorkItem`s ONLY after approved `RequirementsSpecification`, `ArchitectureSpecification`, and `EngineeringPlan` (`ready_for_developer_execution == True`).
- **Unified Provenance & Delivery (`ArtifactLineageService`, `FullSDLCFinalReport`):** Reconstructs complete parent/child artifact trees with SHA-256 content hashes, revision lineage, and approval audit logs, failing closed when references are missing or approved artifacts are superseded by unapproved versions.
- **Deterministic Failure Classification (`FailureClassifier`):** Separates `ENVIRONMENT_FAILURE`, `AGENT_FAILURE`, `WORKFLOW_FAILURE`, `DEVELOPMENT_FAILURE`, and `QUALITY_FAILURE`, ensuring `should_invoke_llm_debugger = False` on infrastructure outages and governance errors.
- **Programmatic Control Plane & Minimal CLI (`FullSDLCFactoryService`, `torq-studio workflow`):** Provides idempotent brief submission, lifecycle control, approval actions, status aggregation, lineage inspection, recovery diagnostics, and delivery retrieval without embedding orchestration logic in CLI or UI code.
- **Verification:** `493 passed, 0 failed, 0 skipped` across Phases 0–7 including live Docker container execution (`ruff check`, `mypy`, `compileall`, `pip check`, and JS `node --check` all clean).

---

## 2. Canonical Full SDLC Workflow Architecture (`full_sdlc_v1`)

```mermaid
flowchart TD
    Brief[User Brief & Workspace Validation] --> S1[1. requirements_analysis]
    S1 --> G1{Human Approval?}
    G1 -- changes_requested --> S1
    G1 -- rejected --> BlockAll[FAILED & Downstream BLOCKED]
    G1 -- approved --> S2[2. solution_architecture]
    S2 --> G2{Human Approval?}
    G2 -- changes_requested --> S2
    G2 -- rejected --> BlockAll
    G2 -- approved --> S3[3. engineering_planning]
    S3 --> G3{Human Approval?}
    G3 -- changes_requested --> S3
    G3 -- rejected --> BlockAll
    G3 -- approved --> S4[4. implementation: Dynamic Plan Tasks -> DeveloperAgent]
    S4 --> S5[5. code_review: CodeReviewerAgent]
    S5 -- changes_required --> CRRem[Scoped CR Remediation -> DeveloperAgent -> Re-Review]
    CRRem --> S5
    S5 -- approved --> S6[6. qa_testing: QATestEngineer + Live Docker Sandbox]
    S6 -- PASSED --> Skip[Skip 7-9: debugging_skipped / remediation_skipped / retest_skipped]
    S6 -- actionable_failure --> S7[7. conditional_debugging: DebuggerAgent]
    S7 --> GRem{Remediation Approval}
    GRem -- approved --> S8[8. remediation: DeveloperAgent Fix]
    S8 --> S9[9. re_review_retest: CodeReviewer + QA Docker Retest]
    S9 -- PASSED --> S10[10. documentation: DocumentationAgent]
    S9 -- retry_bounded --> S7
    Skip --> S10
    S10 --> G4[11. documentation_approval]
    G4 -- approved --> S12[12. final_delivery: FinalDeliveryReport + FullSDLCFinalReport]
```

### Canonical Stage Table

| Seq | Stage ID | Assigned Agent | Approval Gate | Conditional | Input Contract | Output Contract |
|---:|---|---|---:|---:|---|---|
| 1 | `requirements_analysis` | `requirements_analyst` | Yes (`STAGE_GATE`) | No | `RequirementsAnalysisInput` | `RequirementsSpecification` |
| 2 | `solution_architecture` | `solution_architect` | Yes (`STAGE_GATE`) | No | `ArchitectureDesignInput` | `ArchitectureSpecification` |
| 3 | `engineering_planning` | `engineering_planner` | Yes (`STAGE_GATE`) | No | `EngineeringPlanningInput` | `EngineeringPlan` |
| 4 | `implementation` | `developer_agent` | No (scheduled dynamically) | No | `DeveloperTaskInput` | `DeveloperExecutionReport` + `DevelopmentExecutionSummary` |
| 5 | `code_review` | `code_reviewer` | Conditional (on cycle exhaustion) | No | `CodeReviewInput` | `CodeReviewReport` |
| 6 | `qa_testing` | `qa_engineer` | Conditional (env block) | No | `QATestingInput` | `QATestExecutionReport` |
| 7 | `conditional_debugging` | `debugger_agent` | Conditional (remediation gate) | Yes | `DebuggingInput` | `DebuggingReport` |
| 8 | `remediation` | `developer_agent` | Governed by remediation gate | Yes | `DeveloperTaskInput` | `DeveloperExecutionReport` |
| 9 | `re_review_retest` | `qa_engineer` | No | Yes | `QATestingInput` | `QATestExecutionReport` |
| 10 | `documentation` | `documentation_agent` | No | No | `DocumentationInput` | `DocumentationPackage` |
| 11 | `documentation_approval` | `None` (human gate) | Yes (`DELIVERY`) | No | `DocumentationPackage` | `ApprovalRequest` |
| 12 | `final_delivery` | `None` (coordinator) | No | No | `WorkflowLineageReport` | `FinalDeliveryReport` + `FullSDLCFinalReport` |

Stage 0 (`STAGE_PROJECT_INIT = "project_initialization"`) runs during `WorkflowCompositionService.initialize_project_workflow(...)` prior to agent execution, recording the read-only validated workspace, `user_project_brief` provenance artifact, and workflow run bundle atomically in SQLite.

---

## 3. Lifecycle Sequence & Human Governance Gates

```mermaid
sequenceDiagram
    actor User
    participant CLI as torq-studio workflow CLI
    participant Svc as FullSDLCFactoryService
    participant Comp as WorkflowCompositionService
    participant Engine as WorkflowEngine
    participant QC as QualityWorkflowCoordinator
    participant DB as FactoryStore & ArtifactStore

    User->>CLI: submit_project_brief(FullSDLCProjectInput)
    CLI->>Svc: submit_project_brief(...)
    Svc->>Comp: initialize_project_workflow(...)
    Comp->>DB: Persist Project + WorkflowRun + user_project_brief (0 workspace writes)
    Svc->>Engine: start_workflow(workflow_id)
    Engine->>DB: Run requirements_analysis -> v1 artifact + ApprovalRequest
    Engine-->>User: WAITING_FOR_APPROVAL
    User->>Svc: request_stage_changes / approve_stage
    Svc->>Engine: handle_approval_decision(...)
    User->>Svc: resume_workflow(...)
    Engine->>Comp: On implementation entry: schedule_approved_implementation_tasks()
    Comp->>DB: Require approved Reqs+Arch+Plan -> build ordered Developer WorkItems
    Engine->>Engine: Execute Developer tasks sequentially + persist DevelopmentExecutionSummary
    Engine->>QC: code_review -> qa_testing (Docker) -> conditional loops -> documentation
    Engine-->>User: WAITING_FOR_APPROVAL (documentation_approval)
    User->>Svc: approve_stage(documentation_approval) & resume_workflow()
    Engine->>QC: execute_final_delivery_stage()
    QC->>Comp: build_full_delivery_report() -> FullSDLCFinalReport
    Engine-->>User: COMPLETED
```

---

## 4. Workflow & Stage State Transitions + Recovery Model

```mermaid
stateDiagram-v2
    [*] --> created
    created --> running : start_workflow
    created --> cancelled : cancel_workflow
    running --> waiting_for_approval : gate_created
    running --> paused : pause_workflow
    running --> recovery_required : startup_crash_detected
    running --> completed : all_stages_succeeded
    running --> failed : unrecoverable_error
    running --> cancelled : cancel_workflow
    waiting_for_approval --> running : approved_or_changes_requested_then_resume
    waiting_for_approval --> failed : rejected
    waiting_for_approval --> cancelled : cancel_workflow
    paused --> running : resume_workflow
    paused --> cancelled : cancel_workflow
    recovery_required --> running : resume_workflow_after_inspection
    recovery_required --> cancelled : cancel_workflow
```

When `FullSDLCFactoryService.recover_interrupted_workflows()` runs at startup:
1. `FactoryOrchestrator.recover_on_startup()` delegates to `RecoveryManager.recover_all()`, transitioning any workflow left in `RUNNING` with active `RUNNING` stages/items/executions into `WorkflowStatus.RECOVERY_REQUIRED` without automatically re-running potentially non-idempotent steps.
2. `WorkflowCompositionService.inspect_uncertain_side_effects(workflow_id)` inspects running work items and interrupted stages so callers can safely inspect and resume via `resume_workflow()`.
3. Workflows halted at `WAITING_FOR_APPROVAL` reload cleanly with pending approvals intact, or advance cleanly if approval was already recorded before restart.

---

## 5. Module Organization & Class Contracts

```mermaid
classDiagram
    class FullSDLCFactoryService {
        +submit_project_brief(input) WorkflowRun
        +start_workflow(workflow_id) WorkflowRun
        +resume_workflow(workflow_id) WorkflowRun
        +pause_workflow(workflow_id) WorkflowRun
        +cancel_workflow(workflow_id) WorkflowRun
        +approve_stage(workflow_id) ApprovalAndRun
        +reject_stage(workflow_id) ApprovalAndRun
        +request_stage_changes(workflow_id, feedback) ApprovalAndRun
        +get_workflow_status(workflow_id) dict
        +get_lineage(workflow_id) WorkflowLineageReport
        +get_final_delivery_report(workflow_id) FullSDLCFinalReport
        +recover_interrupted_workflows() list
        +classify_failure(error) ClassifiedFailure
    }
    class WorkflowCompositionService {
        +initialize_project_workflow(input) WorkflowRun
        +schedule_approved_implementation_tasks(workflow_id) list~WorkItem~
        +aggregate_parent_status(workflow_id) dict
        +build_full_delivery_report(run, quality_report) FullSDLCFinalReport
        +inspect_uncertain_side_effects(workflow_id) dict
    }
    class ArtifactLineageService {
        +build_workflow_lineage(workflow_id) WorkflowLineageReport
        +summarize_approval_history(workflow_id) list~dict~
    }
    class FailureClassifier {
        +classify(error, stage_id, docker_available) ClassifiedFailure
    }
    FullSDLCFactoryService --> WorkflowCompositionService
    FullSDLCFactoryService --> ArtifactLineageService
    FullSDLCFactoryService --> FailureClassifier
    WorkflowCompositionService --> ArtifactLineageService
    WorkflowCompositionService --> FailureClassifier
```

### Files Created & Modified in Phase 7

| Path | Kind | Purpose |
|---|---|---|
| `src/torq_studio/workflows/contracts.py` | Created | `full_sdlc_v1` stage specs, `FullSDLCWorkflowDefinition`, `FullSDLCProjectInput`, `ArtifactLineageEntry`, `WorkflowLineageReport`, `FailureCategory`, `ClassifiedFailure`, `FullDeliveryStatus`, `FullSDLCFinalReport`. |
| `src/torq_studio/workflows/failure_classifier.py` | Created | Deterministic 5-category failure classifier preventing LLM bypass on env/agent/workflow/security outages. |
| `src/torq_studio/workflows/lineage.py` | Created | Cross-stage/cross-version artifact provenance reconstruction, missing-ref checks, and approval history serialization. |
| `src/torq_studio/workflows/composition.py` | Created | Safe workspace intake, `idempotency_key` deduplication, fail-closed dynamic `EngineeringPlan` -> `WorkItem` scheduling, status aggregation, and `FullSDLCFinalReport` builder. |
| `src/torq_studio/workflows/service.py` | Created | High-level `FullSDLCFactoryService` orchestrating the complete SDLC lifecycle cleanly. |
| `src/torq_studio/workflows/__init__.py` | Created | Canonical public exports for Phase 7 contracts and services. |
| `src/torq_studio/orchestration/workflow_engine.py` | Updated | Added `full_sdlc` dynamic `implementation` task scheduling, `engineering_plan` dispatch hydration, implementation-scoped Stage 10 summary persistence, and unified quality/delivery routing while preserving Phases 0–6 templates. |
| `src/torq_studio/quality/quality_workflow.py` | Updated | Persists `full_sdlc_delivery_report` alongside `final_delivery_report` for `full_sdlc` runs and wires `WorkflowCompositionService` in `compose_full_sdlc_factory`. |
| `src/torq_studio/cli.py` | Updated | Added `torq-studio workflow` subcommand group (`status`, `events`, `artifacts`, `lineage`, `approvals`, `approve`, `reject`, `request-changes`, `pause`, `cancel`, `delivery`) delegating strictly to `FullSDLCFactoryService`. |

---

## 6. Artifact Lineage & Provenance Model

```mermaid
erDiagram
    WORKFLOW_RUN ||--o{ WORKFLOW_STAGE : contains
    WORKFLOW_RUN ||--o{ APPROVAL_REQUEST : enforces
    WORKFLOW_STAGE ||--o{ ARTIFACT : emits
    ARTIFACT ||--o{ ARTIFACT_VERSION : versions
    ARTIFACT_VERSION }o--o{ ARTIFACT_VERSION : references_input

    ARTIFACT_VERSION {
        string artifact_id
        int version
        string artifact_type
        string stage_id
        string approval_status
        string validation_status
        string content_hash
        string supersedes_artifact_id
    }
```

Key lineage guarantees verified by unit & integration tests:
1. Immutable versions (`v1`, `v2`, ...) remain readable; `request_stage_changes` produces a new version linked via `supersedes_artifact_id` while earlier approvals and versions remain intact.
2. `ArtifactLineageService.build_workflow_lineage(workflow_id)` verifies all referenced `input_artifact_refs` exist in `ArtifactStore` and flags any approved gate pointing to a version superseded by an unapproved revision (`lineage_valid = False`).
3. Every deliverable from `user_project_brief` through `full_sdlc_delivery_report` carries its SHA-256 `content_hash`, producer agent ID, originating stage ID, and persisted `ApprovalStatus`.

---

## 7. Failure Classification & Quality Routing

```mermaid
flowchart LR
    Err[Raised Exception or Failure String] --> Env{Docker / Disk / SQLite / Tool Env?}
    Env -- Yes --> FEnv[ENVIRONMENT_FAILURE - debugger=False]
    Env -- No --> Agent{Provider / Timeout / Budget / Auth?}
    Agent -- Yes --> FAgent[AGENT_FAILURE - debugger=False]
    Agent -- No --> WF{Workflow / Approval / ArtifactHash?}
    WF -- Yes --> FWF[WORKFLOW_FAILURE - debugger=False]
    WF -- No --> Dev{WorkspaceGuard / CommandPolicy / Patch?}
    Dev -- Yes --> FDev[DEVELOPMENT_FAILURE - debugger=False]
    Dev -- No --> FQA[QUALITY_FAILURE - debugger=True]
```

---

## 8. Verification & Test Evidence

### Static Analysis & Syntax Checks
All executed cleanly after the final code & test edit:
- `.\.venv\Scripts\python.exe -m ruff check src/torq_studio tests/unit/test_full_sdlc_*.py tests/unit/test_workflow_composition.py tests/unit/test_artifact_lineage.py tests/integration/test_full_sdlc_e2e_lifecycle.py` -> **All checks passed!**
- `.\.venv\Scripts\python.exe -m mypy src/torq_studio --follow-imports=silent` -> **Success: no issues found in 93 source files**
- `.\.venv\Scripts\python.exe -m compileall -q src` -> **Exit 0**
- `.\.venv\Scripts\python.exe -m pip check` -> **No broken requirements found.**
- JavaScript syntax validation (`node --check` on all `.js` assets under `src/`) -> **JS syntax OK**

### Phase 7 Dedicated Automated Tests
- `tests/unit/test_full_sdlc_definition.py` (2 tests): Canonical 12-stage ordering, `max_concurrency == 1`, human approval gates, conditional flags, and Stage DAG validation.
- `tests/unit/test_workflow_composition.py` (2 tests): Workspace fail-closed policy enforcement (`WorkflowError`, `WorkspaceSecurityError`), zero workspace writes during initialization, `idempotency_key` deduplication, project conflict rejection, approved-plan gate enforcement, and dynamic task dependency scheduling.
- `tests/unit/test_artifact_lineage.py` (2 tests): Multi-version revision traceability (`v1` -> `v2`), embedded reference validation, approval history serialization, and broken-reference / unapproved-supersession detection.
- `tests/unit/test_full_sdlc_failure_classification.py` (2 tests): All 5 `FailureCategory` mappings and strict `should_invoke_llm_debugger` gating.
- `tests/unit/test_full_sdlc_recovery_and_idempotency.py` (2 tests): Startup `RECOVERY_REQUIRED` reconciliation across simulated crash, `pause_workflow` / `cancel_workflow`, and planning gate rejection downstream blocking.
- `tests/unit/test_full_sdlc_service_and_cli.py` (1 test): End-to-end `FullSDLCFactoryService` control plane + `torq-studio workflow` Typer CLI commands (`status`, `approvals`, `lineage`, `approve`, `events`, `artifacts`, `cancel`).
- `tests/integration/test_full_sdlc_e2e_lifecycle.py` (2 live Docker E2E tests):
  1. **Happy Path E2E:** Brief -> Requirements + Approval -> Architecture + Approval -> Plan + Approval -> Dynamic Implementation (real files + Docker execution) + `DevelopmentExecutionSummary` -> Code Review -> QA (live Docker `torq-sandbox:latest`) -> Cleanly skipped conditional stages -> Documentation + Approval -> `FinalDeliveryReport` & `FullSDLCFinalReport` (`COMPLETED`, `lineage_valid == True`).
  2. **Revision + CR Remediation + QA Docker Failure + Debugger + Restart Recovery + Retest E2E:** Requirements `request_stage_changes` (`v1` -> `v2`) -> CR `CHANGES_REQUIRED` remediation -> QA real Docker test failure (`ZeroDivisionError` in acceptance test) -> `DebuggerAgent` diagnosis -> simulated factory restart & `recover_interrupted_workflows()` -> Remediation approval on fresh `FullSDLCFactoryService` instance -> Developer fix -> Re-review -> QA Docker retest (`PASSED`) -> Documentation approval -> `FullSDLCFinalReport`.

### Full Regression Suite (Phases 0–7 Combined)
- Command: `.\.venv\Scripts\python.exe -m pytest tests/unit tests/integration -q`
- Result: **493 passed, 0 failed, 0 skipped** (`1 warning` from inherited `starlette.testclient` `httpx` deprecation in `tests/unit/test_backend_stabilization.py`), duration `99.41s`, live Docker Engine `29.8.2` active.
- Inherited repository boundary: `E:\Aiver\TORQ CODE` confirmed unmodified (`HEAD = 8886e2e`).

---

## 9. Readiness for Phase 8

Phase 7 establishes the complete sequential end-to-end Factory baseline (`full_sdlc_v1`) with strict `max_concurrency = 1`. Phase 8 can now safely introduce controlled concurrency, isolated worktrees / `FileOwnershipManager`, and expanded frontend dashboard workflows on top of a verified, persistent, single-threaded SDLC engine.
