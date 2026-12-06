"""Unit tests for sequential AgentScheduler eligibility, invocation, and persistence."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import ConversationMessage, InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.config import StudioSettings
from torq_studio.errors import DependencyResolutionError, WorkflowError
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import (
    Project,
    StageDefinition,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
    WorkItem,
    WorkItemStatus,
)
from torq_studio.orchestration.scheduler import AgentScheduler
from torq_studio.persistence.factory_store import FactoryStore
from torq_studio.runtime.base_agent import BaseAgent
from torq_studio.runtime.contracts import AgentContext, AgentDefinition, AgentStatus
from torq_studio.runtime.executor import AgentExecutor
from torq_studio.runtime.registry import AgentRegistry

if TYPE_CHECKING:
    from pathlib import Path


class _DummyAgent(BaseAgent):
    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        return super().build_messages(context)


def _setup_scheduler(
    tmp_path: Path,
    *,
    enabled: bool = True,
) -> tuple[FactoryStore, AgentScheduler, ModelGateway, str]:
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    store = FactoryStore(settings=settings)
    bus = WorkflowEventBus(store)
    gateway = ModelGateway(settings)
    executor = AgentExecutor(settings, gateway)
    registry = AgentRegistry()

    defn = AgentDefinition(
        agent_id="test_worker",
        name="Test Worker",
        description="Deterministic scheduler test agent.",
        role="worker",
        system_instructions="Return JSON.",
        input_schema={"type": "object"},
        output_schema={
            "type": "object",
            "properties": {"result": {"type": "string"}},
            "required": ["result"],
        },
        enabled=enabled,
    )
    registry.register_agent(_DummyAgent(defn, executor, settings))

    ws = tmp_path / "repo"
    ws.mkdir()
    proj = store.save_project(Project(project_id="proj-1", name="P1", workspace_root=str(ws)))
    wf_def = store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="def-1",
            name="Def",
            stages=[StageDefinition(stage_id="s1", name="S1", sequence=1)],
        )
    )
    run = WorkflowRun(
        workflow_id="wf-1",
        project_id=proj.project_id,
        workflow_definition_id=wf_def.workflow_definition_id,
    )
    stage = WorkflowStage(stage_id="s1", workflow_id="wf-1", name="S1", sequence=1)
    store.create_workflow_bundle(run, [stage], [])

    scheduler = AgentScheduler(registry, store, bus, settings)
    return store, scheduler, gateway, str(ws)


@pytest.mark.asyncio
async def test_scheduler_executes_sequentially_and_persists_record(tmp_path: Path) -> None:
    """Scheduler enforces max_concurrency == 1, invokes agent, and persists telemetry."""
    store, scheduler, gateway, ws = _setup_scheduler(tmp_path)
    assert scheduler.max_concurrency == 1

    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text='{"result": "done"}',
        )
    )

    wi = WorkItem(
        work_item_id="wi-1",
        workflow_id="wf-1",
        stage_id="s1",
        title="Run worker",
        assigned_agent_id="test_worker",
    )
    store.save_work_item(wi)

    res = await scheduler.execute_work_item(
        wi,
        project_id="proj-1",
        workspace_root=ws,
        stage_items=[wi],
    )
    assert res.status == AgentStatus.SUCCEEDED
    execs = store.get_agent_executions("wf-1")
    assert len(execs) == 1
    assert execs[0]["status"] == "succeeded"
    assert execs[0]["actual_model"] == "qwen2.5-coder:7b"


@pytest.mark.asyncio
async def test_scheduler_rejects_unknown_disabled_and_ineligible_tasks(tmp_path: Path) -> None:
    """Unknown agent, disabled agent, and unsatisfied dependencies raise errors cleanly."""
    store, scheduler, _, ws = _setup_scheduler(tmp_path, enabled=False)

    wi_disabled = WorkItem(
        work_item_id="wi-dis",
        workflow_id="wf-1",
        stage_id="s1",
        title="Disabled",
        assigned_agent_id="test_worker",
    )
    with pytest.raises(WorkflowError):
        await scheduler.execute_work_item(
            wi_disabled, project_id="proj-1", workspace_root=ws, stage_items=[wi_disabled]
        )

    wi_unknown = WorkItem(
        work_item_id="wi-unk",
        workflow_id="wf-1",
        stage_id="s1",
        title="Unknown",
        assigned_agent_id="no_such_agent",
    )
    with pytest.raises(WorkflowError):
        await scheduler.execute_work_item(
            wi_unknown, project_id="proj-1", workspace_root=ws, stage_items=[wi_unknown]
        )

    dep_pending = WorkItem(
        work_item_id="wi-dep",
        workflow_id="wf-1",
        stage_id="s1",
        title="Dep",
        assigned_agent_id="test_worker",
        status=WorkItemStatus.PENDING,
    )
    wi_blocked = WorkItem(
        work_item_id="wi-child",
        workflow_id="wf-1",
        stage_id="s1",
        title="Child",
        assigned_agent_id="test_worker",
        dependencies=["wi-dep"],
    )
    with pytest.raises(DependencyResolutionError):
        await scheduler.execute_work_item(
            wi_blocked,
            project_id="proj-1",
            workspace_root=ws,
            stage_items=[dep_pending, wi_blocked],
        )
