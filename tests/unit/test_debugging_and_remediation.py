"""Unit tests for DebuggingManager and RemediationManager."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools.registry import create_default_registry
from torq_studio.agents.registration import register_phase6_specialists
from torq_studio.config import StudioSettings
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    CommandExecutionResult,
    DeveloperExecutionReport,
    ExecutionOutcomeStatus,
)
from torq_studio.orchestration.approval_manager import ApprovalManager
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import (
    StageDefinition,
    WorkflowDefinition,
    WorkItem,
)
from torq_studio.orchestration.orchestrator import FactoryOrchestrator
from torq_studio.orchestration.scheduler import AgentScheduler
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore
from torq_studio.quality.artifact_checks import to_artifact_reference
from torq_studio.quality.contracts import (
    DEBUGGER_AGENT_ID,
    ConfidenceLevel,
    DebuggingReport,
    HypothesisVerificationStatus,
    ProposedRemediation,
    RootCauseCategory,
    RootCauseHypothesis,
    VerifiedRootCause,
)
from torq_studio.quality.debugging_manager import (
    DebuggingManager,
    classify_failure_actionability,
)
from torq_studio.quality.remediation_manager import RemediationManager

if TYPE_CHECKING:
    from pathlib import Path


def _plan_payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "req-1",
        "source_requirements_version": 1,
        "source_architecture_artifact_id": "arch-1",
        "source_architecture_version": 1,
        "executive_summary": {
            "implementation_strategy": "Calc",
            "delivery_stages": ["S1"],
            "key_dependencies": [],
            "important_risks": [],
        },
        "epics": [
            {
                "epic_id": "EPIC-001",
                "title": "Calc",
                "objective": "Calc",
                "scope": "calc.py",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "tasks": [
            {
                "task_id": "TASK-001",
                "epic_id": "EPIC-001",
                "title": "Implement calc",
                "description": "Implement add",
                "technical_instructions": "Write add",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": [],
                "expected_inputs": ["calc.py"],
                "expected_outputs": ["calc.py"],
                "acceptance_criteria": ["add(2,3)==5"],
                "suggested_tests": ["pytest"],
                "priority": "HIGH",
                "complexity": "SMALL",
                "risk_notes": "None",
                "verification_requirements": ["pytest"],
            }
        ],
        "implementation_sequence": ["TASK-001"],
        "dependency_graph": {"TASK-001": []},
        "execution_levels": [["TASK-001"]],
        "testing_strategy": {
            "unit_tests": ["pytest"],
            "integration_tests": [],
            "api_tests": [],
            "security_tests": [],
            "performance_checks": [],
            "end_to_end_tests": [],
            "acceptance_verification": ["Verify FR-001"],
        },
        "milestones": [
            {
                "milestone_id": "MS-001",
                "goal": "Core calc passes",
                "included_epic_ids": ["EPIC-001"],
                "completion_criteria": ["pytest passes"],
                "dependencies": [],
            }
        ],
        "risk_mitigation_plan": [],
        "requirement_coverage": [
            {
                "requirement_id": "FR-001",
                "planned": True,
                "task_ids": ["TASK-001"],
                "acceptance_criteria": ["add(2,3)==5"],
                "verification_activities": ["pytest"],
            }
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


def test_failure_actionability_classifier() -> None:
    """Separates infrastructure outages and cancellations from actionable code defects."""
    ok_infra, reason_infra = classify_failure_actionability(
        failure_details=["Sandbox unavailable: Docker daemon stopped"],
        docker_available=False,
    )
    assert ok_infra is False
    assert "Docker" in reason_infra

    ok_cancel, _ = classify_failure_actionability(failure_details=["Cancelled"], cancelled=True)
    assert ok_cancel is False

    ok_code, _ = classify_failure_actionability(
        failure_details=["AssertionError: expected 5, got 6"], docker_available=True
    )
    assert ok_code is True


@pytest.mark.asyncio
async def test_debugging_and_remediation_scope_routing(tmp_path: Path) -> None:
    """Debugger diagnoses cleanly without editing files; Remediation checks plan scope & limits."""
    ws = tmp_path / "app"
    ws.mkdir()
    (ws / "calc.py").write_text("def add(a, b):\n    return a * b\n", encoding="utf-8")

    settings = StudioSettings(studio_db_path=tmp_path / "studio.db")
    tools = create_default_registry()
    gateway = ModelGateway(settings)
    reg = register_phase6_specialists(settings=settings, gateway=gateway, tool_registry=tools)
    store = FactoryStore(settings=settings)
    art_store = ArtifactStore(store, settings=settings)
    bus = WorkflowEventBus(store)
    approvals = ApprovalManager(store, art_store, bus)
    scheduler = AgentScheduler(reg, store, bus, settings)
    orch = FactoryOrchestrator(
        settings=settings,
        store=store,
        artifact_store=art_store,
        registry=reg,
        event_bus=bus,
        approval_manager=approvals,
        scheduler=scheduler,
    )
    proj = orch.create_project(name="DbgProj", workspace_root=str(ws))
    defn = WorkflowDefinition(
        workflow_definition_id="dbg-wf",
        name="Dbg",
        description="Dbg",
        stages=[
            StageDefinition(
                stage_id="conditional_debugging",
                name="Debug",
                sequence=1,
                assigned_agent_id=DEBUGGER_AGENT_ID,
            ),
            StageDefinition(
                stage_id="remediation",
                name="Rem",
                sequence=2,
                assigned_agent_id=DEVELOPER_AGENT_ID,
                depends_on=["conditional_debugging"],
            ),
        ],
    )
    wi = WorkItem(
        work_item_id="wi-dbg-1",
        workflow_id="placeholder",
        stage_id="conditional_debugging",
        title="Debug",
        description="Diagnose add bug",
        assigned_agent_id=DEBUGGER_AGENT_ID,
    )
    run = orch.create_workflow(project_id=proj.project_id, definition=defn, work_items=[wi])

    req_e = art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="conditional_debugging",
        artifact_type="requirements_specification",
        producer_agent_id="ra",
        content="{}",
    )
    arch_e = art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="conditional_debugging",
        artifact_type="architecture_specification",
        producer_agent_id="sa",
        content="{}",
    )
    plan_e = art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="conditional_debugging",
        artifact_type="engineering_plan",
        producer_agent_id="ep",
        content=json.dumps(_plan_payload()),
    )
    for e in (req_e, arch_e, plan_e):
        apr = approvals.create_approval_request(
            workflow_id=run.workflow_id,
            stage_id="conditional_debugging",
            artifact_id=e.artifact_id,
            artifact_version=e.version,
        )
        approvals.approve(apr.approval_id, actor_type="user", actor_id="user")
    plan_e = art_store.get_artifact(plan_e.artifact_id) or plan_e

    art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="conditional_debugging",
        artifact_type="developer_execution_report",
        producer_agent_id="developer_agent",
        content=json.dumps(
            DeveloperExecutionReport(
                project_id=proj.project_id,
                workflow_id=run.workflow_id,
                task_id="TASK-001",
                execution_id="d1",
                status=ExecutionOutcomeStatus.SUCCEEDED,
                implementation_summary="wrote calc.py",
                created_files=["calc.py"],
                execution_duration=0.1,
            ).model_dump(mode="json")
        ),
    )

    dbg_payload = DebuggingReport(
        workflow_id=run.workflow_id,
        project_id=proj.project_id,
        related_task_ids=["TASK-001"],
        symptoms=["test_add failed: 2+3 returned 6"],
        observed_evidence=["calc.py line 2 uses a * b"],
        reproduction_steps=["python -m pytest -q"],
        diagnostic_commands=[
            {
                "executable": "python",
                "arguments": ["-m", "pytest", "-q"],
                "working_directory": ".",
                "purpose": "Reproduce failure",
                "related_task_id": "TASK-001",
            }
        ],
        root_cause_hypotheses=[
            RootCauseHypothesis(
                category=RootCauseCategory.LOGIC_DEFECT,
                description="Wrong arithmetic operator in calc.add",
                supporting_evidence=["calc.py:2 return a * b"],
                contradictory_evidence=[],
                confidence=ConfidenceLevel.HIGH,
                verification_status=HypothesisVerificationStatus.VERIFIED,
            )
        ],
        verified_root_causes=[
            VerifiedRootCause(
                category=RootCauseCategory.LOGIC_DEFECT,
                summary="Multiplication operator used in add()",
                evidence_references=["calc.py:2"],
                affected_files=["calc.py"],
            )
        ],
        affected_components=["COMP-001"],
        proposed_remediation=ProposedRemediation(
            related_failed_task_ids=["TASK-001"],
            affected_files=["calc.py"],
            conceptual_changes="Change a * b to a + b in add()",
            expected_result="pytest passes",
            related_requirement_ids=["FR-001"],
            engineering_plan_sufficient=True,
            requires_planning_revision=False,
        ),
    )
    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            kind=ResponseKind.FINAL,
            text=json.dumps(dbg_payload.model_dump(mode="json"), default=str),
            model="mock",
            provider="mock",
        )
    )

    now = datetime.now(UTC)

    class _ReproSandbox:
        def __init__(self, policy: Any, guard: Any, ws_pol: Any) -> None:
            self.execute_command = AsyncMock(
                return_value=CommandExecutionResult(
                    command_id="cmd-repro",
                    executable="python",
                    sanitized_arguments=["-m", "pytest", "-q"],
                    exit_code=1,
                    started_at=now,
                    completed_at=now,
                    duration_ms=15.0,
                    stderr="AssertionError: assert 6 == 5",
                    related_task_id="TASK-001",
                    validation_passed=False,
                )
            )

        async def is_available(self) -> bool:
            return True

        def probe_isolation_capabilities(self) -> dict[str, Any]:
            return {"network_disabled": True}

    dbg_mgr = DebuggingManager(
        settings=settings,
        scheduler=scheduler,
        store=store,
        artifact_store=art_store,
        event_bus=bus,
        sandbox_runner_factory=_ReproSandbox,
    )
    stages = store.get_stages(run.workflow_id)
    items = store.get_work_items(run.workflow_id, "conditional_debugging")

    out = await dbg_mgr.diagnose_failure(
        project=proj,
        run=run,
        stage=stages[0],
        item=items[0],
        stage_items=items,
        failure_details=["AssertionError: assert 6 == 5"],
        docker_available=True,
    )
    assert out.invoked is True
    assert out.report is not None
    assert len(out.report.verified_root_causes) == 1
    assert out.diagnostic_results and len(out.diagnostic_results) == 1
    # Debugger must NOT alter calc.py directly
    assert "a * b" in (ws / "calc.py").read_text(encoding="utf-8")

    # RemediationManager within scope generates Developer work item + approval gate
    rem_mgr = RemediationManager(
        artifact_store=art_store,
        approval_manager=approvals,
        event_bus=bus,
        max_remediation_cycles=2,
    )
    route_in = rem_mgr.create_from_debugging(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="remediation",
        remediation_stage_id="remediation",
        debugging_report=out.report,
        plan_ref=to_artifact_reference(plan_e),
        attempt_number=1,
        require_human_approval=True,
    )
    assert route_in.blocked_for_planning_revision is False
    assert len(route_in.developer_work_items) == 1
    assert route_in.developer_work_items[0].assigned_agent_id == DEVELOPER_AGENT_ID
    assert route_in.approval_request is not None

    # Out-of-plan file change triggers planning revision block cleanly
    out_of_scope_dbg = out.report.model_copy(
        update={
            "proposed_remediation": out.report.proposed_remediation.model_copy(
                update={"affected_files": ["billing/stripe_client.py"]}
            )
        }
    )
    route_oob = rem_mgr.create_from_debugging(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="remediation",
        remediation_stage_id="remediation",
        debugging_report=out_of_scope_dbg,
        plan_ref=to_artifact_reference(plan_e),
        attempt_number=1,
        require_human_approval=True,
    )
    assert route_oob.blocked_for_planning_revision is True
    assert route_oob.developer_work_items == []
    assert route_oob.record.status == "BLOCKED"
