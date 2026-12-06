"""Unit tests for Software Implementation Workflow creation, DAG execution, and handoff."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.execution.contracts import SandboxResult, SandboxStatus
from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.config import StudioSettings
from torq_studio.development.sandbox_runner import SandboxRunner
from torq_studio.development.workflow import (
    STAGE_SOFTWARE_IMPLEMENTATION,
    build_development_execution_summary,
    compose_development_factory,
    create_development_workflow,
)
from torq_studio.errors import WorkflowError
from torq_studio.orchestration.models import (
    StageDefinition,
    StageStatus,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
    WorkflowStatus,
    WorkItemStatus,
)

if TYPE_CHECKING:
    from pathlib import Path

    from torq_studio.development.command_policy import CommandPolicy


def _two_task_plan(*, ready: bool = True) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "art-req-1",
        "source_requirements_version": 1,
        "source_architecture_artifact_id": "art-arch-1",
        "source_architecture_version": 1,
        "executive_summary": {
            "implementation_strategy": "Sequential module + test build.",
            "delivery_stages": ["Module", "Tests"],
            "key_dependencies": [],
            "important_risks": [],
        },
        "epics": [
            {
                "epic_id": "EPIC-001",
                "title": "Core",
                "objective": "Deliver math helper.",
                "scope": "ops.py & test_ops.py",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "tasks": [
            {
                "task_id": "TASK-001",
                "epic_id": "EPIC-001",
                "title": "Create ops module",
                "description": "Write add(a, b) in ops.py.",
                "technical_instructions": "Create ops.py cleanly.",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": [],
                "expected_inputs": ["a, b"],
                "expected_outputs": ["ops.py"],
                "acceptance_criteria": ["ops.add works"],
                "suggested_tests": ["test_ops.py"],
                "priority": "HIGH",
                "complexity": "SMALL",
                "risk_notes": "None",
                "verification_requirements": ["py_compile"],
            },
            {
                "task_id": "TASK-002",
                "epic_id": "EPIC-001",
                "title": "Add ops unit tests",
                "description": "Write pytest coverage for ops.add.",
                "technical_instructions": "Create test_ops.py.",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": ["TASK-001"],
                "expected_inputs": ["ops.py"],
                "expected_outputs": ["test_ops.py"],
                "acceptance_criteria": ["pytest passes"],
                "suggested_tests": ["pytest"],
                "priority": "MEDIUM",
                "complexity": "SMALL",
                "risk_notes": "None",
                "verification_requirements": ["pytest passes"],
            },
        ],
        "dependency_graph": {"TASK-001": [], "TASK-002": ["TASK-001"]},
        "implementation_sequence": ["TASK-001", "TASK-002"],
        "execution_levels": [["TASK-001"], ["TASK-002"]],
        "testing_strategy": {
            "unit_tests": ["test_ops.py"],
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
                "goal": "Module verified",
                "included_epic_ids": ["EPIC-001"],
                "completion_criteria": ["All tests pass"],
                "dependencies": [],
            }
        ],
        "risk_mitigation_plan": [],
        "requirement_coverage": [
            {
                "requirement_id": "FR-001",
                "planned": True,
                "task_ids": ["TASK-001", "TASK-002"],
                "acceptance_criteria": ["ops.add works"],
                "verification_activities": ["pytest"],
            }
        ],
        "unplanned_requirements": [],
        "readiness_report": {
            "planning_completeness": "complete" if ready else "partial",
            "unresolved_decisions": [] if ready else ["Pending"],
            "unplanned_requirements": [],
            "external_dependencies": [],
            "risks_requiring_human_intervention": [],
            "ready_for_developer_execution": ready,
        },
    }


@pytest.mark.asyncio
async def test_development_workflow_executes_tasks_sequentially_and_builds_summary(
    tmp_path: Path,
) -> None:
    """Approved plan drives TASK-001 -> TASK-002 sequentially and persists Phase 6 summary."""
    ws = tmp_path / "repo"
    ws.mkdir()
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gw = ModelGateway(settings)

    sbx = DockerSandboxManager()
    sbx.execute_job = AsyncMock(  # type: ignore[method-assign]
        return_value=SandboxResult(status=SandboxStatus.SUCCESS, exit_code=0, stdout="ok")
    )

    def _sbx_factory(cp: CommandPolicy, guard: Any) -> SandboxRunner:
        return SandboxRunner(cp, guard, sandbox_manager=sbx)

    orch = compose_development_factory(
        settings=settings, gateway=gw, sandbox_runner_factory=_sbx_factory
    )
    proj = orch.create_project(name="DevFlow", workspace_root=str(ws))

    up_def = orch.store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="def-up",
            name="Up",
            stages=[StageDefinition(stage_id="engineering_planning", name="Plan", sequence=1)],
        )
    )
    orch.store.create_workflow_bundle(
        WorkflowRun(
            workflow_id="wf-plan-up",
            project_id=proj.project_id,
            workflow_definition_id=up_def.workflow_definition_id,
        ),
        [
            WorkflowStage(
                stage_id="engineering_planning",
                workflow_id="wf-plan-up",
                name="P",
                sequence=1,
            )
        ],
        [],
    )
    plan_env = orch.artifact_store.create_artifact(
        project_id=proj.project_id,
        workflow_id="wf-plan-up",
        stage_id="engineering_planning",
        artifact_type="engineering_plan",
        producer_agent_id="engineering_planner",
        content=json.dumps(_two_task_plan()),
        artifact_id="art-plan-up",
    )
    apr = orch.approval_manager.create_approval_request(
        workflow_id="wf-plan-up",
        stage_id="engineering_planning",
        artifact_id=plan_env.artifact_id,
        artifact_version=1,
    )
    # Must fail before approval
    with pytest.raises(WorkflowError, match="must be approved"):
        create_development_workflow(
            orch,
            project_id=proj.project_id,
            engineering_plan_artifact_id=plan_env.artifact_id,
            engineering_plan_version=1,
        )

    orch.approval_manager.approve(apr.approval_id, actor_type="user", actor_id="kalai")
    dev_run = create_development_workflow(
        orch,
        project_id=proj.project_id,
        engineering_plan_artifact_id=plan_env.artifact_id,
        engineering_plan_version=1,
    )

    execution_order: list[str] = []

    async def _model_seq(req: Any) -> InferenceResponse:
        user_text = req.messages[-1].content or ""
        payload = json.loads(user_text.split("### INPUT PAYLOAD\n```json\n")[1].split("\n```")[0])
        tid = payload["task_id"]
        execution_order.append(tid)
        if tid == "TASK-001":
            prop = {
                "schema_version": "1.0.0",
                "task_id": "TASK-001",
                "implementation_summary": "Created ops.py.",
                "proposed_changes": [
                    {
                        "relative_path": "ops.py",
                        "operation": "CREATE",
                        "new_content": "def add(a, b):\n    return a + b\n",
                        "reason": "Implement add",
                        "related_task_id": "TASK-001",
                        "related_requirement_ids": ["FR-001"],
                    }
                ],
            }
        else:
            prop = {
                "schema_version": "1.0.0",
                "task_id": "TASK-002",
                "implementation_summary": "Created test_ops.py.",
                "proposed_changes": [
                    {
                        "relative_path": "test_ops.py",
                        "operation": "CREATE",
                        "new_content": (
                            "from ops import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"
                        ),
                        "reason": "Test add",
                        "related_task_id": "TASK-002",
                        "related_requirement_ids": ["FR-001"],
                    }
                ],
            }
        return InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text=json.dumps(prop),
        )

    gw.complete = AsyncMock(side_effect=_model_seq)  # type: ignore[method-assign]
    completed = await orch.start_workflow(dev_run.workflow_id, actor_id="kalai")
    assert completed.status == WorkflowStatus.COMPLETED
    assert execution_order == ["TASK-001", "TASK-002"]
    assert completed.metadata["awaiting_phase_6_review_and_qa"] is True
    assert completed.metadata["handoff_status"] == "awaiting_phase_6_review_and_qa"

    summary = build_development_execution_summary(orch, dev_run.workflow_id)
    assert summary.completed_tasks == ["TASK-001", "TASK-002"]
    assert summary.ready_for_phase_6_review is True
    assert summary.created_files == ["ops.py", "test_ops.py"]
    assert all(
        wi.status == WorkItemStatus.SUCCEEDED for wi in orch.get_work_items(dev_run.workflow_id)
    )
    stages = {s.stage_id: s.status for s in orch.get_stages(dev_run.workflow_id)}
    assert stages[STAGE_SOFTWARE_IMPLEMENTATION] == StageStatus.SUCCEEDED
