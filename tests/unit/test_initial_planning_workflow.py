"""Unit tests for Initial Software Planning Workflow definition and readiness."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.agents import (
    ENGINEERING_PLANNER_ID,
    INITIAL_PLANNING_WORKFLOW_ID,
    INITIAL_PLANNING_WORKFLOW_NAME,
    REQUIREMENTS_ANALYST_ID,
    SOLUTION_ARCHITECT_ID,
    STAGE_ENGINEERING_PLANNING,
    STAGE_REQUIREMENTS_ANALYSIS,
    STAGE_SOLUTION_ARCHITECTURE,
    RequirementsAnalysisInput,
    assess_phase5_readiness,
    build_initial_planning_workflow_definition,
    compose_planning_factory,
    create_initial_planning_workflow,
    register_phase4_specialists,
)
from torq_studio.config import StudioSettings
from torq_studio.orchestration import (
    FactoryOrchestrator,
    StageStatus,
    WorkflowStatus,
)
from torq_studio.runtime.registry import AgentRegistry

if TYPE_CHECKING:
    from pathlib import Path


def test_initial_planning_workflow_definition_structure() -> None:
    """WorkflowDefinition defines 3 sequential approval-gated specialist stages."""
    defn = build_initial_planning_workflow_definition()
    assert defn.workflow_definition_id == INITIAL_PLANNING_WORKFLOW_ID
    assert defn.name == INITIAL_PLANNING_WORKFLOW_NAME
    assert [s.stage_id for s in defn.stages] == [
        STAGE_REQUIREMENTS_ANALYSIS,
        STAGE_SOLUTION_ARCHITECTURE,
        STAGE_ENGINEERING_PLANNING,
    ]
    assert [s.assigned_agent_id for s in defn.stages] == [
        REQUIREMENTS_ANALYST_ID,
        SOLUTION_ARCHITECT_ID,
        ENGINEERING_PLANNER_ID,
    ]
    assert all(s.requires_approval for s in defn.stages)
    assert defn.stages[1].depends_on == [STAGE_REQUIREMENTS_ANALYSIS]
    assert defn.stages[2].depends_on == [
        STAGE_REQUIREMENTS_ANALYSIS,
        STAGE_SOLUTION_ARCHITECTURE,
    ]


@pytest.mark.asyncio
async def test_missing_or_disabled_specialist_fails_workflow_safely(tmp_path: Path) -> None:
    """Orchestrator never substitutes missing or disabled specialist agents."""
    ws = tmp_path / "repo"
    ws.mkdir()
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)

    # Empty registry -> Requirements Analyst missing
    orch_missing = FactoryOrchestrator(settings=settings, registry=AgentRegistry())
    proj = orch_missing.create_project(name="Missing Specialist", workspace_root=str(ws))
    run1 = create_initial_planning_workflow(
        orch_missing,
        project_id=proj.project_id,
        brief=RequirementsAnalysisInput(
            project_name="Demo", project_description="Test missing specialist"
        ),
    )
    failed1 = await orch_missing.start_workflow(run1.workflow_id, actor_id="kalai")
    assert failed1.status == WorkflowStatus.FAILED
    stages1 = {s.stage_id: s.status for s in orch_missing.get_stages(run1.workflow_id)}
    assert stages1[STAGE_REQUIREMENTS_ANALYSIS] == StageStatus.FAILED
    assert stages1[STAGE_SOLUTION_ARCHITECTURE] == StageStatus.BLOCKED
    assert stages1[STAGE_ENGINEERING_PLANNING] == StageStatus.BLOCKED

    # Disabled Requirements Analyst
    gateway = ModelGateway(settings)
    gateway.complete = AsyncMock()  # type: ignore[method-assign]
    reg_disabled = register_phase4_specialists(
        settings=settings,
        gateway=gateway,
        enabled_states={REQUIREMENTS_ANALYST_ID: False},
    )
    orch_disabled = FactoryOrchestrator(settings=settings, registry=reg_disabled)
    run2 = create_initial_planning_workflow(
        orch_disabled,
        project_id=proj.project_id,
        brief=RequirementsAnalysisInput(
            project_name="Demo", project_description="Test disabled specialist"
        ),
    )
    failed2 = await orch_disabled.start_workflow(run2.workflow_id, actor_id="kalai")
    assert failed2.status == WorkflowStatus.FAILED
    gateway.complete.assert_not_called()

    readiness = assess_phase5_readiness(orch_disabled, run2.workflow_id)
    assert readiness["phase_5_ready"] is False
    assert readiness["blocking_reasons"]


def test_create_initial_planning_workflow_persists_initial_state(tmp_path: Path) -> None:
    """Creating workflow persists 3 stages, 3 work items, and phase_5_ready=False."""
    ws = tmp_path / "repo"
    ws.mkdir()
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    orch = compose_planning_factory(settings=settings)
    proj = orch.create_project(name="InitialPlan", workspace_root=str(ws))
    run = create_initial_planning_workflow(
        orch,
        project_id=proj.project_id,
        brief=RequirementsAnalysisInput(
            project_name="InitialPlan",
            project_description="Structured planning brief.",
        ),
    )
    assert run.status == WorkflowStatus.CREATED
    assert run.metadata["phase_5_ready"] is False
    assert len(orch.get_stages(run.workflow_id)) == 3
    assert len(orch.get_work_items(run.workflow_id)) == 3
