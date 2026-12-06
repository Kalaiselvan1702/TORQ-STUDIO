"""Unit tests for WorkflowCompositionService intake, security, and dynamic scheduling."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from torq_studio.agents.contracts import RequirementsAnalysisInput
from torq_studio.config import StudioSettings
from torq_studio.errors import WorkflowError, WorkspaceSecurityError
from torq_studio.orchestration.approval_manager import ApprovalManager
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore
from torq_studio.workflows.composition import WorkflowCompositionService
from torq_studio.workflows.contracts import (
    STAGE_IMPLEMENTATION,
    STAGE_REQUIREMENTS_ANALYSIS,
    FullSDLCProjectInput,
)


def _make_service(tmp_path: Path, *, allow_studio_repo_root: bool = False) -> tuple[
    WorkflowCompositionService,
    FactoryStore,
    ArtifactStore,
    ApprovalManager,
]:
    settings = StudioSettings(studio_db_path=tmp_path / "studio.db")
    store = FactoryStore(settings=settings)
    artifact_store = ArtifactStore(store, settings=settings)
    event_bus = WorkflowEventBus(store)
    approvals = ApprovalManager(store, artifact_store, event_bus)
    svc = WorkflowCompositionService(
        store=store,
        artifact_store=artifact_store,
        approval_manager=approvals,
        event_bus=event_bus,
        allow_studio_repo_root=allow_studio_repo_root,
    )
    return svc, store, artifact_store, approvals


def _brief_input(
    ws: Path, *, project_id: str | None = None, key: str | None = None
) -> FullSDLCProjectInput:
    return FullSDLCProjectInput(
        project_id=project_id,
        project_name="SampleApp",
        workspace_root=str(ws),
        brief=RequirementsAnalysisInput(
            project_name="SampleApp",
            project_description="Need a tiny tested calculator module.",
            target_users=["Developers"],
        ),
        idempotency_key=key,
    )


def _valid_plan_dict() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "req-1",
        "source_requirements_version": 1,
        "source_architecture_artifact_id": "arch-1",
        "source_architecture_version": 1,
        "executive_summary": {
            "implementation_strategy": "Sequential tasks",
            "delivery_stages": ["Core"],
            "key_dependencies": [],
            "important_risks": [],
        },
        "epics": [
            {
                "epic_id": "EPIC-001",
                "title": "Core",
                "objective": "Core logic",
                "scope": "app.py",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "tasks": [
            {
                "task_id": "TASK-001",
                "epic_id": "EPIC-001",
                "title": "Core module",
                "description": "Write app.py",
                "technical_instructions": "Implement core helper",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": [],
                "expected_inputs": ["spec"],
                "expected_outputs": ["app.py"],
                "acceptance_criteria": ["app works"],
                "suggested_tests": ["tests/test_app.py"],
                "priority": "HIGH",
                "complexity": "SMALL",
                "risk_notes": "Low",
                "verification_requirements": ["pytest"],
            },
            {
                "task_id": "TASK-002",
                "epic_id": "EPIC-001",
                "title": "Unit tests",
                "description": "Write pytest suite",
                "technical_instructions": "Add test_app.py",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": ["TASK-001"],
                "expected_inputs": ["app.py"],
                "expected_outputs": ["tests/test_app.py"],
                "acceptance_criteria": ["tests pass"],
                "suggested_tests": ["tests/test_app.py"],
                "priority": "MEDIUM",
                "complexity": "SMALL",
                "risk_notes": "Low",
                "verification_requirements": ["pytest"],
            },
        ],
        "implementation_sequence": ["TASK-001", "TASK-002"],
        "dependency_graph": {"TASK-001": [], "TASK-002": ["TASK-001"]},
        "execution_levels": [["TASK-001"], ["TASK-002"]],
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
                "goal": "Ready",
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
                "task_ids": ["TASK-001", "TASK-002"],
                "acceptance_criteria": ["app works"],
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


def test_initialize_validates_workspace_without_writing_and_preserves_idempotency(
    tmp_path: Path,
) -> None:
    svc, store, artifact_store, _ = _make_service(tmp_path)

    with pytest.raises(WorkflowError, match="does not exist"):
        svc.initialize_project_workflow(_brief_input(tmp_path / "missing_ws"))

    studio_root = Path(__file__).resolve().parents[2]
    with pytest.raises(WorkspaceSecurityError):
        svc.initialize_project_workflow(_brief_input(studio_root))

    ws = tmp_path / "target_ws"
    ws.mkdir()
    run1 = svc.initialize_project_workflow(_brief_input(ws, project_id="proj-a", key="idem-1"))
    assert list(ws.iterdir()) == []
    assert run1.metadata["workflow_template"] == "full_sdlc"
    briefs = artifact_store.list_artifacts(
        workflow_id=run1.workflow_id, artifact_type="user_project_brief"
    )
    assert len(briefs) == 1
    assert store.get_work_items(run1.workflow_id, STAGE_IMPLEMENTATION) == []

    # Idempotent retry returns the same run without duplicating projects or runs
    run2 = svc.initialize_project_workflow(_brief_input(ws, project_id="proj-a", key="idem-1"))
    assert run2.workflow_id == run1.workflow_id

    # Conflicting workspace root for the same project_id must fail closed
    other_ws = tmp_path / "other_ws"
    other_ws.mkdir()
    with pytest.raises(WorkflowError, match="conflicting root"):
        svc.initialize_project_workflow(_brief_input(other_ws, project_id="proj-a", key="idem-2"))


def test_dynamic_implementation_scheduling_requires_all_approved_planning_artifacts(
    tmp_path: Path,
) -> None:
    svc, store, artifact_store, approvals = _make_service(tmp_path)
    ws = tmp_path / "ws"
    ws.mkdir()
    run = svc.initialize_project_workflow(_brief_input(ws, project_id="proj-sched"))

    with pytest.raises(WorkflowError, match="missing required upstream artifact"):
        svc.schedule_approved_implementation_tasks(run.workflow_id)

    req = artifact_store.create_artifact(
        project_id=run.project_id,
        workflow_id=run.workflow_id,
        stage_id=STAGE_REQUIREMENTS_ANALYSIS,
        artifact_type="requirements_specification",
        producer_agent_id="requirements_analyst",
        content=json.dumps({"ok": True}),
    )
    arch = artifact_store.create_artifact(
        project_id=run.project_id,
        workflow_id=run.workflow_id,
        stage_id="solution_architecture",
        artifact_type="architecture_specification",
        producer_agent_id="solution_architect",
        content=json.dumps({"ok": True}),
    )
    plan_dict = _valid_plan_dict()
    plan_dict["source_requirements_artifact_id"] = req.artifact_id
    plan_dict["source_architecture_artifact_id"] = arch.artifact_id
    plan = artifact_store.create_artifact(
        project_id=run.project_id,
        workflow_id=run.workflow_id,
        stage_id="engineering_planning",
        artifact_type="engineering_plan",
        producer_agent_id="engineering_planner",
        content=json.dumps(plan_dict),
    )

    # Unapproved upstream planning artifact must block scheduling
    with pytest.raises(WorkflowError, match="expected 'approved'"):
        svc.schedule_approved_implementation_tasks(run.workflow_id)

    for sid, env in (
        (STAGE_REQUIREMENTS_ANALYSIS, req),
        ("solution_architecture", arch),
        ("engineering_planning", plan),
    ):
        apr = approvals.create_approval_request(
            workflow_id=run.workflow_id,
            stage_id=sid,
            artifact_id=env.artifact_id,
            artifact_version=env.version,
        )
        approvals.approve(apr.approval_id, actor_type="user", actor_id="user")

    items = svc.schedule_approved_implementation_tasks(run.workflow_id)
    assert len(items) == 2
    assert items[0].input_payload["task_id"] == "TASK-001"
    assert items[1].input_payload["task_id"] == "TASK-002"
    assert items[1].dependencies == [items[0].work_item_id]

    # Idempotent second call returns existing persisted implementation tasks
    again = svc.schedule_approved_implementation_tasks(run.workflow_id)
    assert [i.work_item_id for i in again] == [i.work_item_id for i in items]
    refreshed = store.get_workflow_run(run.workflow_id)
    assert refreshed is not None
    assert refreshed.metadata["phase_5_ready"] is True
    assert refreshed.metadata["engineering_plan_artifact_id"] == plan.artifact_id
