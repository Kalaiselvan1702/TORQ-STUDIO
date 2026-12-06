"""Unit tests for WorkflowEngine execution, approval gates, changes, pause, and failure."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import ConversationMessage, InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.config import StudioSettings
from torq_studio.orchestration.approval_manager import ApprovalManager
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import (
    ApprovalStatus,
    Project,
    StageDefinition,
    StageStatus,
    WorkflowDefinition,
    WorkflowStatus,
    WorkItem,
    WorkItemStatus,
)
from torq_studio.orchestration.scheduler import AgentScheduler
from torq_studio.orchestration.workflow_engine import WorkflowEngine
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore
from torq_studio.runtime.base_agent import BaseAgent
from torq_studio.runtime.contracts import AgentContext, AgentDefinition
from torq_studio.runtime.executor import AgentExecutor
from torq_studio.runtime.registry import AgentRegistry

if TYPE_CHECKING:
    from pathlib import Path


class _EngineTestAgent(BaseAgent):
    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        return super().build_messages(context)


def _build_engine(
    tmp_path: Path,
) -> tuple[FactoryStore, ArtifactStore, ApprovalManager, WorkflowEngine, ModelGateway, str]:
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    store = FactoryStore(settings=settings)
    art_store = ArtifactStore(store, settings=settings)
    bus = WorkflowEventBus(store)
    approvals = ApprovalManager(store, art_store, bus)
    gateway = ModelGateway(settings)
    executor = AgentExecutor(settings, gateway)
    registry = AgentRegistry()

    for aid in ("agent_stage_1", "agent_stage_2"):
        defn = AgentDefinition(
            agent_id=aid,
            name=f"Agent {aid}",
            description="Test specialist",
            role=aid,
            system_instructions="Return JSON.",
            input_schema={"type": "object"},
            output_schema={
                "type": "object",
                "properties": {"summary": {"type": "string"}},
                "required": ["summary"],
            },
        )
        registry.register_agent(_EngineTestAgent(defn, executor, settings))

    scheduler = AgentScheduler(registry, store, bus, settings)
    engine = WorkflowEngine(store, art_store, approvals, scheduler, bus)
    ws = tmp_path / "repo"
    ws.mkdir()
    store.save_project(Project(project_id="proj-1", name="P1", workspace_root=str(ws)))
    return store, art_store, approvals, engine, gateway, "proj-1"


@pytest.mark.asyncio
async def test_engine_runs_multi_stage_gate_changes_and_completion(tmp_path: Path) -> None:
    """Engine pauses at approval gate, revises artifact on change request, then completes."""
    store, art_store, approvals, engine, gateway, proj_id = _build_engine(tmp_path)
    wf_def = store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="def-2stage",
            name="2-Stage Gated",
            stages=[
                StageDefinition(
                    stage_id="s1",
                    name="Stage 1",
                    sequence=1,
                    assigned_agent_id="agent_stage_1",
                    requires_approval=True,
                ),
                StageDefinition(
                    stage_id="s2",
                    name="Stage 2",
                    sequence=2,
                    assigned_agent_id="agent_stage_2",
                    depends_on=["s1"],
                    requires_approval=False,
                ),
            ],
        )
    )

    from torq_studio.orchestration.models import WorkflowRun, WorkflowStage

    run = WorkflowRun(
        workflow_id="wf-eng-1",
        project_id=proj_id,
        workflow_definition_id=wf_def.workflow_definition_id,
    )
    stages = [
        WorkflowStage(
            stage_id="s1",
            workflow_id="wf-eng-1",
            name="Stage 1",
            sequence=1,
            assigned_agent_id="agent_stage_1",
            requires_approval=True,
        ),
        WorkflowStage(
            stage_id="s2",
            workflow_id="wf-eng-1",
            name="Stage 2",
            sequence=2,
            assigned_agent_id="agent_stage_2",
            depends_on=["s1"],
        ),
    ]
    store.create_workflow_bundle(run, stages, [])

    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text='{"summary": "draft v1"}',
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text='{"summary": "revised v2"}',
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text='{"summary": "stage 2 complete"}',
            ),
        ]
    )

    # 1. Start -> stops at s1 approval gate
    paused_run = await engine.start_or_resume("wf-eng-1")
    assert paused_run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    pending = approvals.get_pending_approvals("wf-eng-1")
    assert len(pending) == 1
    assert pending[0].artifact_version == 1

    # 2. Request changes -> re-run produces v2 artifact and new approval gate
    engine.handle_approval_decision(
        approval_id=pending[0].approval_id,
        decision=ApprovalStatus.CHANGES_REQUESTED,
        actor_type="user",
        actor_id="kalai",
        feedback="Expand summary",
    )
    gate2_run = await engine.start_or_resume("wf-eng-1", is_resume=True)
    assert gate2_run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    pending2 = approvals.get_pending_approvals("wf-eng-1")
    assert len(pending2) == 1
    assert pending2[0].artifact_version == 2

    # 3. Approve v2 and resume -> stage 2 runs and workflow completes
    engine.handle_approval_decision(
        approval_id=pending2[0].approval_id,
        decision=ApprovalStatus.APPROVED,
        actor_type="user",
        actor_id="kalai",
    )
    done_run = await engine.start_or_resume("wf-eng-1", is_resume=True)
    assert done_run.status == WorkflowStatus.COMPLETED
    assert all(st.status == StageStatus.SUCCEEDED for st in store.get_stages("wf-eng-1"))
    assert len(art_store.list_artifacts(workflow_id="wf-eng-1", latest_only=False)) == 3


@pytest.mark.asyncio
async def test_engine_blocks_dependents_on_work_item_failure_and_supports_cancel(
    tmp_path: Path,
) -> None:
    """Failing work item blocks downstream item & stage; cancel terminates cleanly."""
    store, _, _, engine, gateway, proj_id = _build_engine(tmp_path)
    wf_def = store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="def-fail",
            name="Fail DAG",
            stages=[
                StageDefinition(stage_id="s1", name="S1", sequence=1),
                StageDefinition(stage_id="s2", name="S2", sequence=2, depends_on=["s1"]),
            ],
        )
    )
    from torq_studio.orchestration.models import WorkflowRun, WorkflowStage

    run = WorkflowRun(
        workflow_id="wf-fail",
        project_id=proj_id,
        workflow_definition_id=wf_def.workflow_definition_id,
    )
    stages = [
        WorkflowStage(stage_id="s1", workflow_id="wf-fail", name="S1", sequence=1),
        WorkflowStage(
            stage_id="s2",
            workflow_id="wf-fail",
            name="S2",
            sequence=2,
            depends_on=["s1"],
        ),
    ]
    items = [
        WorkItem(
            work_item_id="wi-1",
            workflow_id="wf-fail",
            stage_id="s1",
            title="Bad JSON",
            assigned_agent_id="agent_stage_1",
        ),
        WorkItem(
            work_item_id="wi-2",
            workflow_id="wf-fail",
            stage_id="s1",
            title="Dependent",
            assigned_agent_id="agent_stage_2",
            dependencies=["wi-1"],
        ),
    ]
    store.create_workflow_bundle(run, stages, items)

    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text="not valid json",
        )
    )
    failed = await engine.start_or_resume("wf-fail")
    assert failed.status == WorkflowStatus.FAILED
    final_items = {wi.work_item_id: wi.status for wi in store.get_work_items("wf-fail")}
    assert final_items["wi-1"] == WorkItemStatus.FAILED
    assert final_items["wi-2"] == WorkItemStatus.BLOCKED
    final_stages = {st.stage_id: st.status for st in store.get_stages("wf-fail")}
    assert final_stages["s1"] == StageStatus.FAILED
    assert final_stages["s2"] == StageStatus.BLOCKED

    # Separate workflow cancel test
    run2 = WorkflowRun(
        workflow_id="wf-cancel",
        project_id=proj_id,
        workflow_definition_id=wf_def.workflow_definition_id,
    )
    store.create_workflow_bundle(
        run2,
        [WorkflowStage(stage_id="s1", workflow_id="wf-cancel", name="S1", sequence=1)],
        [],
    )
    cancelled = engine.cancel_workflow("wf-cancel", actor_id="kalai")
    assert cancelled.status == WorkflowStatus.CANCELLED
