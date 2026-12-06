# TORQ STUDIO — Phase 4 Implementation Report

**Phase:** Phase 4 — First Three Specialist Agents (Requirements Analyst, Solution Architect, Engineering Planner)  
**Date:** 2026-12-06  
**Branch:** `studio/development`  
**Base Commit:** `5577b26` (Phase 3 Factory Orchestration & Persistence)  
**Original Project 1 (`E:\Aiver\TORQ CODE`):** Verified untouched (`feature/v0.2.0-remediation` at `8886e2e`)

---

## 1. Overall Specialist-Agent Architecture

Phase 4 establishes the reusable multi-agent planning pipeline under `src/torq_studio/agents/`, executed entirely through Phase 2 `BaseAgent` / `AgentExecutor` / `ModelGateway` and Phase 3 `FactoryOrchestrator` / `WorkflowEngine` / `AgentScheduler` / `ApprovalManager` / `ArtifactStore` / `FactoryStore`.

```mermaid
flowchart TB
    USER["User Project Brief"] --> ORCH["FactoryOrchestrator (orchestration/orchestrator.py)"]
    ORCH --> ENG["WorkflowEngine (orchestration/workflow_engine.py)"]
    ENG --> SCHED["AgentScheduler [max_concurrent=1] (orchestration/scheduler.py)"]
    SCHED --> REG["AgentRegistry (runtime/registry.py)"]
    REG --> RA["RequirementsAnalystAgent (requirements_analyst)"]
    REG --> SA["SolutionArchitectAgent (solution_architect)"]
    REG --> EP["EngineeringPlannerAgent (engineering_planner)"]
    RA --> EXEC["AgentExecutor + ModelGateway + ReadOnly Tools"]
    SA --> EXEC
    EP --> EXEC
    ENG --> ARTS["ArtifactStore SHA-256 (persistence/artifact_store.py)"]
    ENG --> APR["ApprovalManager (orchestration/approval_manager.py)"]
    APR --> USER
```

---

## 2. Requirements Analyst Role & Contract

- **Module:** `src/torq_studio/agents/requirements_analyst/agent.py` (`RequirementsAnalystAgent`)
- **Agent ID:** `requirements_analyst` (v`1.0.0`)
- **Input Contract:** `RequirementsAnalysisInput` (accepts minimal/incomplete briefs with `project_name` and `project_description`, optional problem statement, stakeholders, constraints, preferred features, workspace context, `revision_feedback`, and `previous_artifact_ref`; scrubs secrets in `project_metadata`).
- **Output Contract:** `RequirementsSpecification` (`extra="forbid"`) covering Executive Summary, Problem Definition, `OBJ-*` Objectives, `STK-*` Stakeholders, `FR-*` Functional Requirements, `NFR-*` Non-Functional Requirements (`target_status`: `confirmed_target`, `unspecified`, or `recommended_requiring_confirmation`), categorized `ConstraintsBreakdown` (with `contradictions_or_ambiguities`), `ASM-*` Assumptions, Out-of-Scope items, `RISK-*` Risks, `DEP-*` Dependencies, `OQ-*` Open Questions, and `RequirementsTraceabilitySummary`.

---

## 3. Solution Architect Role & Contract

- **Module:** `src/torq_studio/agents/solution_architect/agent.py` (`SolutionArchitectAgent`)
- **Agent ID:** `solution_architect` (v`1.0.0`)
- **Input Contract:** `ArchitectureDesignInput` requiring validated `RequirementsSpecification` and `ArtifactReference`; rejects unapproved or stale requirements unless `diagnostic_mode=True` (which enforces `diagnostic_only=True` on output so diagnostic outputs cannot advance downstream). Also cross-checks upstream context items against payload references.
- **Output Contract:** `ArchitectureSpecification` covering Overview, Principles, `COMP-*` System Components (acyclic dependency graph), raw `architecture_diagram_mermaid` (validated to reference every declared `COMP-*` ID), Data Architecture, API/Integration Design, Technology Decisions (`confirmed` vs `recommended` with alternatives and trade-offs), Security Architecture, Deployment Architecture, Failure Handling & Observability, `ADR-*` Decisions, `requirement_traceability`, and `ArchitectureRisksAndLimitations`.
- **Cross-Validation:** `validate_architecture_against_requirements()` runs via `BaseAgent.validate_domain_output()` to reject mismatched requirement artifact versions or unknown `FR-*`/`NFR-*` links before persistence.

---

## 4. Engineering Planner Role & Contract

- **Module:** `src/torq_studio/agents/engineering_planner/agent.py` (`EngineeringPlannerAgent`)
- **Agent ID:** `engineering_planner` (v`1.0.0`)
- **Input Contract:** `EngineeringPlanningInput` requiring BOTH approved `RequirementsSpecification` AND approved, non-`diagnostic_only` `ArchitectureSpecification`, verifying exact version consistency (`architecture.source_requirements_version == requirements_artifact_ref.version`) and rejecting stale versions.
- **Output Contract:** `EngineeringPlan` covering Executive Implementation Summary, `EPIC-*` Epics, `TASK-*` Work Items (with `ComplexityEstimate`: `SMALL`, `MEDIUM`, `LARGE`, `VERY_LARGE`, acceptance criteria, tests, verification, without fabricated hour counts or nonexistent runtime agent assignments), `dependency_graph`, `implementation_sequence`, `TestingStrategy`, acyclic `MS-*` Delivery Milestones, `ERISK-*` Risk Mitigation Plan, `requirement_coverage`, `unplanned_requirements`, and `EngineeringReadinessReport`.
- **DAG & Upstream Verification:** Reuses Phase 3 `TaskDependencyResolver.validate_and_order()` to reject cycles, self-dependencies, unknown tasks, and invalid `implementation_sequence` ordering; `EngineeringReadinessReport` forbids `ready_for_developer_execution=True` when unresolved decisions, unplanned requirements, or human-intervention blockers exist; `validate_plan_against_upstream()` checks all `COMP-*` and `FR-*` references via `BaseAgent.validate_domain_output()`.

---

## 5. Requirements-to-Architecture-to-Plan Flow

```mermaid
flowchart LR
    BRIEF["User Project Brief"] --> RA["requirements_analyst"]
    RA --> SRS["RequirementsSpecification vN"]
    SRS --> G1{"Human Gate 1"}
    G1 -->|changes_requested| RA
    G1 -->|approved| SA["solution_architect"]
    SA --> ARCH["ArchitectureSpecification vM"]
    ARCH --> G2{"Human Gate 2"}
    G2 -->|changes_requested| SA
    G2 -->|approved| EP["engineering_planner"]
    SRS --> EP
    EP --> PLAN["EngineeringPlan vK"]
    PLAN --> G3{"Human Gate 3"}
    G3 -->|changes_requested| EP
    G3 -->|approved| READY["Phase 5 Readiness Evaluated"]
```

---

## 6. Agent Registration & Prompt Versioning

- `src/torq_studio/agents/prompts.py` maintains separately versioned prompt specs (`REQUIREMENTS_ANALYST_PROMPT_VERSION`, `SOLUTION_ARCHITECT_PROMPT_VERSION`, `ENGINEERING_PLANNER_PROMPT_VERSION` = `"1.0.0"`) enforcing schema-only JSON output, fact/recommendation/assumption distinction, honest uncertainty, stable IDs, and zero chain-of-thought exposure.
- `src/torq_studio/agents/definitions.py` constructs immutable `AgentDefinition` specs normalizing Pydantic schemas and preserving inherited `StudioSettings` cloud/local consent defaults (`allow_cloud_inference=None`).
- `src/torq_studio/agents/registration.py` provides `register_phase4_specialists()` and `compose_planning_factory()` via explicit dependency injection without paid API calls, credential requirements, or dynamic module loading.

---

## 7. Permission Profiles

All three Phase 4 specialists use `build_readonly_permission_profile()` (`read_only=True`, `allow_validation_tools=False`, `allowed_categories=(PermissionCategory.READ_ONLY,)`):
- Exposed only verified workspace-safe read-only inspection tools (`READ_ONLY_ANALYSIS_TOOLS` / `READ_ONLY_ARCHITECTURE_TOOLS`: `list_files`, `get_project_structure`, `read_file`, `search_files`, plus `search_in_files` and `search_code` for Architect & Planner).
- Explicitly denies all 11 mutation and validation tools (`create_file`, `write_file`, `edit_file`, `apply_patch`, `rename_file`, `create_directory`, `delete_file`, `delete_directory`, `delete_directory_recursive`, `run_pytest`, `run_python_compile`).
- Enforced at both Level 1 (`ToolAuthorizer.filter_tool_definitions()`) and Level 2 (`ToolAuthorizer.authorize_tool_call()`).

---

## 8. Workflow Integration, Approval Gates & Artefact Dependency

- `src/torq_studio/agents/workflow.py` defines `Initial Software Planning Workflow` (`initial_software_planning_v1`) using real `WorkflowDefinition`, `StageDefinition`, `WorkItem`, and `FactoryOrchestrator`.
- `WorkflowEngine._hydrate_dispatch_work_item()` supplies persisted latest approved upstream artifacts (`requirements_spec` + `requirements_artifact_ref`, `architecture_spec` + `architecture_artifact_ref`), prior stage revision refs (`previous_artifact_ref`), and cleared/scoped human review feedback (`revision_feedback`) into work-item execution without bypassing `FactoryStore`, `ArtifactStore`, or `ApprovalManager`.

```mermaid
flowchart TB
    REQ_ART["requirements_specification (art-req, vN)"] -->|source_requirements_artifact_id + version| ARCH_ART["architecture_specification (art-arch, vM)"]
    REQ_ART -->|source_requirements_artifact_id + version| PLAN_ART["engineering_plan (art-plan, vK)"]
    ARCH_ART -->|source_architecture_artifact_id + version| PLAN_ART
```

### Approval-Gated Workflow State Diagram

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> READY
    READY --> RUNNING: Stage 1 (Requirements Analyst)
    RUNNING --> WAITING_FOR_APPROVAL: Stage 1 Gate Pending
    WAITING_FOR_APPROVAL --> READY: changes_requested (Revision vN+1)
    WAITING_FOR_APPROVAL --> FAILED: rejected (Blocks Downstream)
    WAITING_FOR_APPROVAL --> RUNNING: approved -> Stage 2 / Stage 3
    RUNNING --> COMPLETED: Stage 3 Approved & Readiness Evaluated
```

- Request-changes creates immutable `vN+1` revisions in `artifact_versions`, prevents stale `vN` approvals in `ApprovalManager`, and preserves earlier approved upstream artifacts when revising downstream stages.
- On completion, `WorkflowEngine._update_completion_readiness_metadata()` and `assess_phase5_readiness()` set `phase_5_ready=True` strictly when all 3 gates are `approved` and `EngineeringPlan.readiness_report.ready_for_developer_execution` is `True`.

---

## 9. Event & Telemetry Integration

- `BaseAgent.execute()` and `AgentScheduler.execute_work_item()` emit real runtime metadata (`agent_id`, `agent_version`, `execution_id`, `workflow_id`, `stage_id`, `work_item_id`, `input_artifacts`, `validation_status`, `requested_provider`, `requested_model`, `actual_provider`, `actual_model`, `fallback_used`, `duration_ms`) without secrets or raw prompt dumps.
- `WorkflowEngine._persist_work_item_artifact()` records `artifact_id`, `version`, `artifact_type`, `producer_agent_id`, `validation_status`, and `content_hash` in `workflow_events` and `RunEventBroadcaster`.

---

## 10. Files Created & Modified

### Created (`src/torq_studio/agents/`)
- `src/torq_studio/agents/__init__.py`
- `src/torq_studio/agents/contracts.py`
- `src/torq_studio/agents/prompts.py`
- `src/torq_studio/agents/definitions.py`
- `src/torq_studio/agents/registration.py`
- `src/torq_studio/agents/workflow.py`
- `src/torq_studio/agents/requirements_analyst/__init__.py`
- `src/torq_studio/agents/requirements_analyst/agent.py`
- `src/torq_studio/agents/solution_architect/__init__.py`
- `src/torq_studio/agents/solution_architect/agent.py`
- `src/torq_studio/agents/engineering_planner/__init__.py`
- `src/torq_studio/agents/engineering_planner/agent.py`

### Modified (`src/torq_studio/` runtime & orchestration hooks)
- `src/torq_studio/runtime/base_agent.py` (`validate_domain_output` hook + enriched execution telemetry)
- `src/torq_studio/orchestration/scheduler.py` (`agent_version`, `input_artifacts`, duration/validation telemetry)
- `src/torq_studio/orchestration/workflow_engine.py` (upstream artifact context metadata, `_hydrate_dispatch_work_item`, `_update_completion_readiness_metadata`)

### Created (`tests/` & `docs/`)
- `tests/unit/test_specialist_agent_contracts.py`
- `tests/unit/test_specialist_agent_registration.py`
- `tests/unit/test_specialist_agent_permissions.py`
- `tests/unit/test_srs_validation.py`
- `tests/unit/test_architecture_validation.py`
- `tests/unit/test_engineering_plan_validation.py`
- `tests/unit/test_requirements_analyst.py`
- `tests/unit/test_solution_architect.py`
- `tests/unit/test_engineering_planner.py`
- `tests/unit/test_initial_planning_workflow.py`
- `tests/integration/test_initial_planning_pipeline.py`
- `docs/studio/PHASE_4_IMPLEMENTATION_REPORT.md`

---

## 11. Testing Results, Known Limitations & Phase 5 Preparation

- **Phase 4 Test Suite (`11` test files):** `31 passed in 4.05s` (`0` failed, `0` skipped; deterministic mocked `ModelGateway` exercising genuine `BaseAgent` lifecycle, read-only `ToolRegistry`, and SQLite WAL persistence). Live external LLM provider calls were not claimed or executed in automated tests.
- **Full Automated Suite (with Docker Desktop running):** `docker desktop start; .\.venv\Scripts\pytest.exe tests/unit tests/integration -rs -q --tb=short -p no:cacheprovider` → **`369 passed, 1 warning in 67.71s`** (`0` failed, `0` skipped; includes all Phase 0–4 unit tests, integration pipelines, and Docker sandbox E2E tests).
- **Ruff Lint (`src/torq_studio` + Phase 4 tests):** `All checks passed!` (`exit 0`).
- **Mypy Strict (`src/torq_studio --follow-imports=silent`):** `Success: no issues found in 40 source files` (`exit 0`).
- **Compileall / Pip Check / Node UI JS Check:** All exited `0` (`No broken requirements found.`).
- **Two-Process SQLite Restart Verification:** Process 1 ran Stage 1 and paused (`P1_OK ... waiting_for_approval`); Process 2 reopened `studio.db` cleanly, ran `recover_on_startup()`, and confirmed `waiting_for_approval` with `1` pending approval and `1` persisted artifact (`P2_OK 1 waiting_for_approval 1 1 waiting_for_approval`).

### Known Limitations & Phase 5 Readiness
- Execution specialists (`DeveloperAgent`, `CodeReviewerAgent`, `QAEngineerAgent`, `DebuggerAgent`, `DocumentationAgent`), parallel work-item scheduling, Git worktree isolation, and Workbench UI views belong to Phases 5–9 and remain intentionally out of scope.
- Upstream planning deliverables (`RequirementsSpecification`, `ArchitectureSpecification`, `EngineeringPlan`) now provide validated, approval-gated, task-dependency-ordered contracts ready for `DeveloperAgent` consumption in Phase 5.
