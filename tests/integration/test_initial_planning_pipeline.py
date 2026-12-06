"""End-to-end integration tests for the Phase 4 Initial Software Planning Pipeline."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.agent.events import RunEventBroadcaster
from torq_code.gateway import InferenceResponse, ResponseKind, ToolCallRequest
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.agents import (
    ARTIFACT_TYPE_ARCHITECTURE,
    ARTIFACT_TYPE_ENGINEERING_PLAN,
    ARTIFACT_TYPE_REQUIREMENTS,
    STAGE_ENGINEERING_PLANNING,
    STAGE_REQUIREMENTS_ANALYSIS,
    STAGE_SOLUTION_ARCHITECTURE,
    RequirementsAnalysisInput,
    assess_phase5_readiness,
    compose_planning_factory,
    create_initial_planning_workflow,
    register_phase4_specialists,
)
from torq_studio.config import StudioSettings
from torq_studio.errors import ArtifactValidationError
from torq_studio.orchestration import (
    FactoryOrchestrator,
    StageStatus,
    WorkflowStatus,
)

if TYPE_CHECKING:
    from pathlib import Path


def _srs(*, summary_tag: str = "v1") -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "project_name": "LedgerLite",
        "executive_summary": {
            "project_overview": f"Local accounting ledger ({summary_tag}).",
            "problem_addressed": "Spreadsheets lack schema validation.",
            "intended_outcome": "Validated double-entry ledger CLI.",
        },
        "problem_definition": {
            "current_problem": "Manual bookkeeping errors.",
            "existing_limitations": ["No balanced-entry checks"],
            "intended_improvement": "Automated balanced-transaction validation.",
        },
        "objectives": [
            {
                "objective_id": "OBJ-001",
                "title": "Balanced Ledger Entries",
                "description": "Reject unbalanced debits and credits.",
                "success_indicator": "All ledger invariant tests pass.",
                "confirmation_status": "confirmed",
            }
        ],
        "stakeholders": [
            {
                "stakeholder_id": "STK-001",
                "role": "Bookkeeper",
                "needs": ["Record verified transactions"],
                "responsibilities": ["Enter journal entries"],
                "source_reference": "User brief: target_users",
            }
        ],
        "functional_requirements": [
            {
                "requirement_id": "FR-001",
                "title": "Journal Entry Balancing",
                "description": "Verify sum of debits equals sum of credits.",
                "rationale": "Fundamental accounting invariant.",
                "priority": "CRITICAL",
                "acceptance_criteria": ["Unbalanced entries fail with validation error."],
                "source_reference": "User brief: project_description",
                "confirmation_status": "confirmed",
            }
        ],
        "non_functional_requirements": [
            {
                "requirement_id": "NFR-001",
                "category": "reliability",
                "title": "Durable Storage",
                "description": "Transactions persist cleanly to local storage.",
                "target_metric": None,
                "target_status": "unspecified",
                "priority": "HIGH",
                "acceptance_criteria": ["Persisted entries reload after restart."],
                "source_reference": "Derived reliability attribute",
                "confirmation_status": "derived",
            }
        ],
        "constraints": {
            "confirmed_technical": ["Python 3.11+"],
            "budget": [],
            "time": [],
            "platform": ["Local workstation"],
            "regulatory_or_institutional": [],
            "other": [],
            "contradictions_or_ambiguities": [],
        },
        "assumptions": [],
        "out_of_scope": ["Multi-user web portal"],
        "risks": [],
        "dependencies": [],
        "open_questions": [],
        "traceability_summary": {
            "objective_to_requirements": {"OBJ-001": ["FR-001", "NFR-001"]},
            "requirement_to_acceptance_criteria": {
                "FR-001": ["Unbalanced entries fail with validation error."]
            },
            "requirement_to_assumptions": {},
            "requirement_to_open_questions": {},
        },
    }


def _arch(
    *,
    req_art_id: str,
    req_ver: int,
    style: str = "Modular Layered Architecture",
) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": req_art_id,
        "source_requirements_version": req_ver,
        "diagnostic_only": False,
        "architecture_overview": {
            "summary": f"{style} separating ledger domain from SQLite store.",
            "architectural_style": style,
            "design_objectives": ["Keep accounting invariants isolated from I/O."],
            "key_trade_offs": ["SQLite embedded simplicity vs multi-host writes."],
        },
        "architecture_principles": [
            {
                "name": "Domain Isolation",
                "rationale": "Enforces accounting balance before I/O.",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "system_components": [
            {
                "component_id": "COMP-001",
                "name": "LedgerValidator",
                "responsibility": "Checks double-entry balance before recording.",
                "inputs": ["JournalEntry"],
                "outputs": ["ValidatedEntry"],
                "dependencies": ["COMP-002"],
                "related_requirement_ids": ["FR-001"],
            },
            {
                "component_id": "COMP-002",
                "name": "LedgerRepository",
                "responsibility": "Persists validated entries durably.",
                "inputs": ["ValidatedEntry"],
                "outputs": ["EntryReceipt"],
                "dependencies": [],
                "related_requirement_ids": ["NFR-001"],
            },
        ],
        "architecture_diagram_mermaid": (
            "flowchart TD\n    COMP-001[LedgerValidator] --> COMP-002[LedgerRepository]"
        ),
        "data_architecture": {
            "entities": [
                {
                    "name": "JournalEntry",
                    "responsibility": "Records balanced postings.",
                    "key_attributes": ["entry_id", "postings"],
                    "lifecycle_notes": "Immutable append-only.",
                }
            ],
            "relationships": ["JournalEntry contains 2..N Postings"],
            "storage_responsibilities": ["SQLite WAL database"],
            "data_ownership": ["Local user"],
            "data_lifecycle": ["Appended after balance validation"],
            "sensitive_data_handling": ["Secret patterns scrubbed in logs"],
        },
        "api_and_integration_design": {
            "applicable": True,
            "api_boundaries": ["Python domain API"],
            "endpoints_or_contracts": [],
            "integration_dependencies": [],
            "error_handling_approach": "Raise ValidationError on unbalanced journal entries.",
        },
        "technology_decisions": [
            {
                "technology": "Python 3.11+",
                "purpose": "Application runtime",
                "rationale": "Confirmed user constraint.",
                "alternatives_considered": ["Rust"],
                "advantages": ["Decimal precision"],
                "trade_offs": ["Local Python runtime required"],
                "related_requirement_ids": ["FR-001"],
                "confirmation_status": "confirmed",
            }
        ],
        "security_architecture": {
            "authentication": "OS user context",
            "authorization": "Workspace directory boundary checks",
            "secrets_handling": "Scrub logs",
            "data_protection": "SQLite atomic WAL transactions",
            "input_validation": "Pydantic decimal checks",
            "auditability": "Append-only ledger entries",
            "dependency_risks": ["Minimal stdlib/pydantic surface"],
            "trust_boundaries": ["CLI input -> LedgerValidator -> LedgerRepository"],
        },
        "deployment_architecture": {
            "runtime_environment": "Local Python 3.11+",
            "application_components": ["LedgerLite CLI"],
            "database": "SQLite WAL",
            "external_services": [],
            "configuration_approach": "Typed config",
            "environment_separation": "Test tmp DB vs user DB",
        },
        "failure_handling_and_observability": {
            "failure_boundaries": ["Validator rejects unbalanced input pre-commit"],
            "retry_considerations": ["SQLite busy timeout retries"],
            "logging": "Structured logs",
            "metrics": ["Transaction count"],
            "monitoring": "CLI exit status",
            "recovery_considerations": ["SQLite WAL rollback on crash"],
        },
        "architecture_decision_records": [
            {
                "adr_id": "ADR-001",
                "title": "Append-Only SQLite Ledger",
                "decision": "Store immutable journal entries in SQLite WAL.",
                "context": "Local durability needed without external DB server.",
                "rationale": "ACID transactions out of the box.",
                "alternatives": ["CSV files"],
                "consequences": ["Requires schema migration tracking."],
                "related_requirement_ids": ["NFR-001"],
            }
        ],
        "requirement_traceability": {
            "FR-001": ["COMP-001"],
            "NFR-001": ["COMP-002", "ADR-001"],
        },
        "risks_and_limitations": {
            "design_risks": [],
            "unresolved_technical_choices": [],
            "known_limitations": ["Single-writer local execution"],
        },
    }


def _plan(
    *,
    req_art_id: str,
    req_ver: int,
    arch_art_id: str,
    arch_ver: int,
    note: str = "initial",
) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": req_art_id,
        "source_requirements_version": req_ver,
        "source_architecture_artifact_id": arch_art_id,
        "source_architecture_version": arch_ver,
        "executive_summary": {
            "implementation_strategy": f"Sequential repository-first delivery ({note}).",
            "delivery_stages": ["Repository storage", "Balance validator", "E2E tests"],
            "key_dependencies": [],
            "important_risks": [],
        },
        "epics": [
            {
                "epic_id": "EPIC-001",
                "title": "Double-Entry Core",
                "objective": "Implement COMP-001 and COMP-002 cleanly.",
                "scope": "Storage & validation modules.",
                "related_requirement_ids": ["FR-001", "NFR-001"],
            }
        ],
        "tasks": [
            {
                "task_id": "TASK-001",
                "epic_id": "EPIC-001",
                "title": "Implement LedgerRepository (COMP-002)",
                "description": "SQLite WAL repository for immutable journal entries.",
                "technical_instructions": "Use transactional SQLite storage.",
                "related_component_ids": ["COMP-002"],
                "related_requirement_ids": ["NFR-001"],
                "dependencies": [],
                "expected_inputs": ["ValidatedEntry"],
                "expected_outputs": ["EntryReceipt"],
                "acceptance_criteria": ["Persisted entries reload after restart."],
                "suggested_tests": ["SQLite restart reload unit test"],
                "priority": "HIGH",
                "complexity": "SMALL",
                "risk_notes": "Verify rollback on constraint failure.",
                "verification_requirements": ["pytest persistence tests pass"],
            },
            {
                "task_id": "TASK-002",
                "epic_id": "EPIC-001",
                "title": "Implement LedgerValidator (COMP-001)",
                "description": "Validate double-entry debit/credit sum.",
                "technical_instructions": "Use Decimal balance checks before COMP-002 call.",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": ["TASK-001"],
                "expected_inputs": ["JournalEntry"],
                "expected_outputs": ["Saved EntryReceipt"],
                "acceptance_criteria": ["Unbalanced entries fail with validation error."],
                "suggested_tests": ["Balanced and unbalanced entry unit tests"],
                "priority": "CRITICAL",
                "complexity": "MEDIUM",
                "risk_notes": "Disallow NaN/Infinity values.",
                "verification_requirements": ["pytest unit and integration tests pass"],
            },
        ],
        "dependency_graph": {
            "TASK-001": [],
            "TASK-002": ["TASK-001"],
        },
        "implementation_sequence": ["TASK-001", "TASK-002"],
        "execution_levels": [["TASK-001"], ["TASK-002"]],
        "testing_strategy": {
            "unit_tests": ["Balance validator tests"],
            "integration_tests": ["Validator + SQLite repository integration tests"],
            "api_tests": [],
            "security_tests": ["Input schema injection checks"],
            "performance_checks": [],
            "end_to_end_tests": ["CLI transaction persistence E2E"],
            "acceptance_verification": ["Verify FR-001 and NFR-001 acceptance criteria."],
        },
        "milestones": [
            {
                "milestone_id": "MS-001",
                "goal": "Core double-entry ledger complete",
                "included_epic_ids": ["EPIC-001"],
                "completion_criteria": ["All EPIC-001 tests green"],
                "dependencies": [],
            }
        ],
        "risk_mitigation_plan": [],
        "requirement_coverage": [
            {
                "requirement_id": "FR-001",
                "planned": True,
                "task_ids": ["TASK-002"],
                "acceptance_criteria": ["Unbalanced entries fail with validation error."],
                "verification_activities": ["pytest unit/integration tests"],
            },
            {
                "requirement_id": "NFR-001",
                "planned": True,
                "task_ids": ["TASK-001"],
                "acceptance_criteria": ["Persisted entries reload after restart."],
                "verification_activities": ["pytest persistence test"],
            },
        ],
        "unplanned_requirements": [],
        "readiness_report": {
            "planning_completeness": "complete",
            "unresolved_decisions": [],
            "unplanned_requirements": [],
            "external_dependencies": [],
            "risks_requiring_human_intervention": [],
            "ready_for_developer_execution": True,
        },
    }


@pytest.mark.asyncio
async def test_full_initial_planning_pipeline_with_changes_restart_and_phase5_readiness(
    tmp_path: Path,
) -> None:
    """Exercises all 3 real specialists, request-changes revisions, restarts, and readiness."""
    db_path = tmp_path / "studio.db"
    ws = tmp_path / "ledger_repo"
    ws.mkdir()

    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path, studio_db_path=db_path)
    gateway = ModelGateway(settings)

    async def _dynamic_model(request: Any) -> InferenceResponse:
        sys_text = request.messages[0].content or ""
        user_text = request.messages[-1].content or ""

        if "Requirements Analyst Specialist" in sys_text:
            tag = "v2-revised" if "human review feedback" in user_text.lower() else "v1"
            return InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(_srs(summary_tag=tag)),
            )

        if "Solution Architect Specialist" in sys_text:
            parsed_user = json.loads(
            user_text.split("### INPUT PAYLOAD\n```json\n")[1].split("\n```")[0]
        )
            req_ref = parsed_user["requirements_artifact_ref"]
            assert req_ref["approval_status"] == "approved"
            assert req_ref["version"] == 2  # Must receive v2, never stale v1
            style = (
                "Event-Sourced Modular Architecture"
                if "revision_feedback" in parsed_user and parsed_user.get("revision_feedback")
                else "Modular Layered Architecture"
            )
            return InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(
                    _arch(
                        req_art_id=req_ref["artifact_id"],
                        req_ver=int(req_ref["version"]),
                        style=style,
                    )
                ),
            )

        parsed_user = json.loads(
            user_text.split("### INPUT PAYLOAD\n```json\n")[1].split("\n```")[0]
        )
        req_ref = parsed_user["requirements_artifact_ref"]
        arch_ref = parsed_user["architecture_artifact_ref"]
        assert req_ref["approval_status"] == "approved"
        assert arch_ref["approval_status"] == "approved"
        assert req_ref["version"] == 2
        assert arch_ref["version"] == 2
        note = (
            "revised-plan"
            if parsed_user.get("revision_feedback")
            else "initial-plan"
        )
        return InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text=json.dumps(
                _plan(
                    req_art_id=req_ref["artifact_id"],
                    req_ver=int(req_ref["version"]),
                    arch_art_id=arch_ref["artifact_id"],
                    arch_ver=int(arch_ref["version"]),
                    note=note,
                )
            ),
        )

    gateway.complete = AsyncMock(side_effect=_dynamic_model)  # type: ignore[method-assign]
    orch1 = compose_planning_factory(settings=settings, gateway=gateway)

    proj = orch1.create_project(name="LedgerLite", workspace_root=str(ws))
    run = create_initial_planning_workflow(
        orch1,
        project_id=proj.project_id,
        brief=RequirementsAnalysisInput(
            project_name="LedgerLite",
            project_description="Local double-entry ledger validating debits and credits.",
            target_users=["Bookkeeper"],
            known_constraints=["Python 3.11+"],
        ),
        workflow_id="wf-plan-e2e",
    )

    # 1. Start workflow -> runs Stage 1 -> pauses for Requirements approval
    run = await orch1.start_workflow(run.workflow_id, actor_id="kalai")
    assert run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    stages = {s.stage_id: s for s in orch1.get_stages(run.workflow_id)}
    assert stages[STAGE_REQUIREMENTS_ANALYSIS].status == StageStatus.WAITING_FOR_APPROVAL
    assert stages[STAGE_SOLUTION_ARCHITECTURE].status == StageStatus.PENDING
    assert stages[STAGE_ENGINEERING_PLANNING].status == StageStatus.PENDING

    pending1 = orch1.get_pending_approvals(run.workflow_id)
    assert len(pending1) == 1
    assert pending1[0].artifact_version == 1
    req_art_id = pending1[0].artifact_id
    assert req_art_id is not None

    # 2. Request changes on Stage 1 -> creates Requirements v2 -> stale v1 approval blocked
    orch1.request_stage_changes(
        pending1[0].approval_id,
        actor_id="kalai",
        feedback="Clarify ledger overview tag.",
    )
    run = await orch1.resume_workflow(run.workflow_id, actor_id="kalai")
    assert run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    pending_req_v2 = orch1.get_pending_approvals(run.workflow_id)
    assert len(pending_req_v2) == 1
    assert pending_req_v2[0].artifact_version == 2
    req_versions = orch1.artifact_store.list_artifacts(
        workflow_id=run.workflow_id,
        artifact_type=ARTIFACT_TYPE_REQUIREMENTS,
        latest_only=False,
    )
    assert [v.version for v in req_versions] == [1, 2]

    # Simulate restart while pending approval
    gw2 = ModelGateway(settings)
    gw2.complete = AsyncMock(side_effect=_dynamic_model)  # type: ignore[method-assign]
    reg2 = register_phase4_specialists(settings=settings, gateway=gw2)
    orch2 = FactoryOrchestrator(settings=settings, registry=reg2)
    reports = orch2.recover_on_startup()
    assert any(
        r.workflow_id == run.workflow_id
        and r.recovered_status == WorkflowStatus.WAITING_FOR_APPROVAL
        and r.pending_approval_ids == [pending_req_v2[0].approval_id]
        for r in reports
    )

    # Approve Requirements v2 -> resume -> Stage 2 runs with v2 (never v1) -> awaits approval
    orch2.approve_stage(pending_req_v2[0].approval_id, actor_id="kalai")
    run = await orch2.resume_workflow(run.workflow_id, actor_id="kalai")
    assert run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    pending_arch_v1 = orch2.get_pending_approvals(run.workflow_id)
    assert len(pending_arch_v1) == 1
    assert pending_arch_v1[0].stage_id == STAGE_SOLUTION_ARCHITECTURE
    assert pending_arch_v1[0].artifact_version == 1

    # 3. Request changes on Architecture -> creates Architecture v2 without losing Req v2
    orch2.request_stage_changes(
        pending_arch_v1[0].approval_id,
        actor_id="kalai",
        feedback="Highlight event-sourced naming in summary.",
    )
    run = await orch2.resume_workflow(run.workflow_id, actor_id="kalai")
    pending_arch_v2 = orch2.get_pending_approvals(run.workflow_id)
    assert len(pending_arch_v2) == 1
    assert pending_arch_v2[0].artifact_version == 2

    # Simulate restart AFTER approval of Architecture v2
    orch2.approve_stage(pending_arch_v2[0].approval_id, actor_id="kalai")
    gw3 = ModelGateway(settings)
    gw3.complete = AsyncMock(side_effect=_dynamic_model)  # type: ignore[method-assign]
    reg3 = register_phase4_specialists(settings=settings, gateway=gw3)
    orch3 = FactoryOrchestrator(settings=settings, registry=reg3)
    reports3 = orch3.recover_on_startup()
    assert any(r.workflow_id == run.workflow_id and r.resumable is True for r in reports3)

    # 4. Resume -> Stage 3 Engineering Planner runs -> awaits approval -> request changes -> v2
    run = await orch3.resume_workflow(run.workflow_id, actor_id="kalai")
    assert run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    pending_plan_v1 = orch3.get_pending_approvals(run.workflow_id)
    assert len(pending_plan_v1) == 1
    assert pending_plan_v1[0].stage_id == STAGE_ENGINEERING_PLANNING
    assert pending_plan_v1[0].artifact_version == 1

    orch3.request_stage_changes(
        pending_plan_v1[0].approval_id,
        actor_id="kalai",
        feedback="Add explicit note for revised plan.",
    )
    run = await orch3.resume_workflow(run.workflow_id, actor_id="kalai")
    pending_plan_v2 = orch3.get_pending_approvals(run.workflow_id)
    assert len(pending_plan_v2) == 1
    assert pending_plan_v2[0].artifact_version == 2

    # Stale v1 approval attempt fails cleanly
    with pytest.raises(ArtifactValidationError):
        orch3.approval_manager._verify_current_artifact_version(pending_plan_v1[0])

    # 5. Final approval -> workflow completes and marks ready for Phase 5
    orch3.approve_stage(pending_plan_v2[0].approval_id, actor_id="kalai")
    final_run = await orch3.resume_workflow(run.workflow_id, actor_id="kalai")
    assert final_run.status == WorkflowStatus.COMPLETED
    assert final_run.metadata["phase_5_ready"] is True
    assert final_run.metadata["readiness_status"] == "ready_for_phase_5_development"

    readiness = assess_phase5_readiness(orch3, run.workflow_id)
    assert readiness["phase_5_ready"] is True
    assert readiness["artifacts"][ARTIFACT_TYPE_REQUIREMENTS]["version"] == 2
    assert readiness["artifacts"][ARTIFACT_TYPE_ARCHITECTURE]["version"] == 2
    assert readiness["artifacts"][ARTIFACT_TYPE_ENGINEERING_PLAN]["version"] == 2

    # Verify persisted events & SSE telemetry
    events = orch3.get_workflow_events(run.workflow_id)
    assert any(
        e.event_type == "agent.completed"
        and e.safe_metadata.get("agent_version") == "1.0.0"
        for e in events
    )
    assert any(
        ev.event_type == "workflow.completed"
        for ev in RunEventBroadcaster.get_instance().get_history(run.workflow_id)
    )


@pytest.mark.asyncio
async def test_pipeline_rejection_failure_and_unauthorized_tool_blocking(tmp_path: Path) -> None:
    """Rejecting Requirements blocks downstream; unauthorized tool call halts pipeline."""
    db_path = tmp_path / "studio.db"
    ws = tmp_path / "repo"
    ws.mkdir()
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path, studio_db_path=db_path)

    # 1. Rejection at Stage 1 fails workflow and blocks Stage 2 & Stage 3
    gw1 = ModelGateway(settings)
    gw1.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text=json.dumps(_srs()),
        )
    )
    orch1 = compose_planning_factory(settings=settings, gateway=gw1)
    proj = orch1.create_project(name="RejectDemo", workspace_root=str(ws))
    run1 = create_initial_planning_workflow(
        orch1,
        project_id=proj.project_id,
        brief=RequirementsAnalysisInput(
            project_name="LedgerLite",
            project_description="Accounting CLI",
        ),
    )
    await orch1.start_workflow(run1.workflow_id, actor_id="kalai")
    pending = orch1.get_pending_approvals(run1.workflow_id)
    _, rejected_run = orch1.reject_stage(
        pending[0].approval_id, actor_id="kalai", feedback="Insufficient scope."
    )
    assert rejected_run.status == WorkflowStatus.FAILED
    stages1 = {s.stage_id: s.status for s in orch1.get_stages(run1.workflow_id)}
    assert stages1[STAGE_REQUIREMENTS_ANALYSIS] == StageStatus.FAILED
    assert stages1[STAGE_SOLUTION_ARCHITECTURE] == StageStatus.BLOCKED
    assert stages1[STAGE_ENGINEERING_PLANNING] == StageStatus.BLOCKED

    # 2. Unauthorized write_file tool attempt halts pipeline with zero workspace writes
    gw2 = ModelGateway(settings)
    gw2.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.TOOL_CALLS,
            tool_calls=[
                ToolCallRequest(
                    call_id="evil_write",
                    name="write_file",
                    arguments={"path": "main.py", "content": "print('pwn')"},
                )
            ],
        )
    )
    orch2 = compose_planning_factory(settings=settings, gateway=gw2)
    run2 = create_initial_planning_workflow(
        orch2,
        project_id=proj.project_id,
        brief=RequirementsAnalysisInput(
            project_name="LedgerLite",
            project_description="Accounting CLI",
        ),
    )
    failed_tool = await orch2.start_workflow(run2.workflow_id, actor_id="kalai")
    assert failed_tool.status == WorkflowStatus.FAILED
    assert not (ws / "main.py").exists()

    # 3. Persistent invalid JSON output fails gracefully after bounded repair
    gw3 = ModelGateway(settings)
    bad_srs = deepcopy(_srs())
    bad_srs["traceability_summary"]["objective_to_requirements"] = {}
    gw3.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(bad_srs),
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(bad_srs),
            ),
        ]
    )
    orch3 = compose_planning_factory(settings=settings, gateway=gw3)
    run3 = create_initial_planning_workflow(
        orch3,
        project_id=proj.project_id,
        brief=RequirementsAnalysisInput(
            project_name="LedgerLite",
            project_description="Accounting CLI",
        ),
    )
    failed_val = await orch3.start_workflow(run3.workflow_id, actor_id="kalai")
    assert failed_val.status == WorkflowStatus.FAILED
    assert assess_phase5_readiness(orch3, run3.workflow_id)["phase_5_ready"] is False
