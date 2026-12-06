"""Unit tests for FactoryOrchestrator facade APIs and rejection behavior."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import ConversationMessage, InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.config import StudioSettings
from torq_studio.orchestration.models import (
    StageDefinition,
    StageStatus,
    WorkflowDefinition,
    WorkflowStatus,
)
from torq_studio.orchestration.orchestrator import FactoryOrchestrator
from torq_studio.runtime.base_agent import BaseAgent
from torq_studio.runtime.contracts import AgentContext, AgentDefinition
from torq_studio.runtime.executor import AgentExecutor
from torq_studio.runtime.registry import AgentRegistry

if TYPE_CHECKING:
    from pathlib import Path


class _OrchAgent(BaseAgent):
    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        return super().build_messages(context)


@pytest.mark.asyncio
async def test_orchestrator_create_start_reject_and_pause_resume(tmp_path: Path) -> None:
    """FactoryOrchestrator coordinates projects, workflows, rejection, and pause/resume."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gateway = ModelGateway(settings)
    executor = AgentExecutor(settings, gateway)
    registry = AgentRegistry()
    defn = AgentDefinition(
        agent_id="orch_agent",
        name="Orch Agent",
        description="Test agent",
        role="analyst",
        system_instructions="Return JSON.",
        input_schema={"type": "object"},
        output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
    )
    registry.register_agent(_OrchAgent(defn, executor, settings))
    orch = FactoryOrchestrator(settings=settings, registry=registry)

    ws = tmp_path / "app_repo"
    ws.mkdir()
    project = orch.create_project(name="MyApp", workspace_root=str(ws))
    assert orch.get_project(project.project_id) is not None

    wf_def = WorkflowDefinition(
        name="Gated",
        stages=[
            StageDefinition(
                stage_id="s1",
                name="Spec",
                sequence=1,
                assigned_agent_id="orch_agent",
                requires_approval=True,
            ),
            StageDefinition(
                stage_id="s2",
                name="Build",
                sequence=2,
                assigned_agent_id="orch_agent",
                depends_on=["s1"],
            ),
        ],
    )
    run = orch.create_workflow(project_id=project.project_id, definition=wf_def)

    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text='{"ok": true}',
        )
    )
    gated = await orch.start_workflow(run.workflow_id)
    assert gated.status == WorkflowStatus.WAITING_FOR_APPROVAL

    pending = orch.get_pending_approvals(run.workflow_id)
    assert len(pending) == 1
    _, rejected_run = orch.reject_stage(
        pending[0].approval_id,
        actor_id="kalai",
        feedback="Rejected spec",
    )
    assert rejected_run.status == WorkflowStatus.FAILED
    stages = {s.stage_id: s.status for s in orch.get_stages(run.workflow_id)}
    assert stages["s1"] == StageStatus.FAILED
    assert stages["s2"] == StageStatus.BLOCKED
    assert len(orch.get_artifacts(workflow_id=run.workflow_id)) == 1
    assert len(orch.get_workflow_events(run.workflow_id)) >= 4

    # Pause / resume flow
    run2 = orch.create_workflow(project_id=project.project_id, definition=wf_def)
    orch.workflow_engine._transition_run(
        run2,
        WorkflowStatus.READY,
        actor_type="user",
        actor_id="kalai",
        reason="ready",
    )
    paused = orch.pause_workflow(run2.workflow_id, actor_id="kalai")
    assert paused.status == WorkflowStatus.PAUSED
    resumed_gate = await orch.resume_workflow(run2.workflow_id, actor_id="kalai")
    assert resumed_gate.status == WorkflowStatus.WAITING_FOR_APPROVAL
