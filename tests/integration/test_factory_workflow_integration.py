"""End-to-end integration test for Phase 3 Factory Orchestrator, SQLite, and Recovery."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest

from torq_code.agent.events import RunEventBroadcaster
from torq_code.gateway import ConversationMessage, InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools import PermissionCategory
from torq_code.tools.registry import create_default_registry
from torq_studio.config import StudioSettings
from torq_studio.orchestration import (
    FactoryOrchestrator,
    StageDefinition,
    StageStatus,
    WorkflowDefinition,
    WorkflowStatus,
    WorkItem,
    WorkItemStatus,
)
from torq_studio.runtime import (
    AgentContext,
    AgentDefinition,
    AgentExecutor,
    AgentRegistry,
    BaseAgent,
    ModelPreference,
    ToolPermissionProfile,
)

if TYPE_CHECKING:
    from pathlib import Path


class _FactoryTestAgent(BaseAgent):
    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        return super().build_messages(context)


@pytest.mark.asyncio
async def test_full_factory_workflow_with_approval_and_restart_inspection(
    tmp_path: Path,
) -> None:
    """Create project & workflow, run DAG items, gate on approval, resume, and reopen DB."""
    db_path = tmp_path / "studio.db"
    ws = tmp_path / "target_repo"
    ws.mkdir()
    (ws / "README.md").write_text("# Target Repo\n", encoding="utf-8")

    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path, studio_db_path=db_path)
    gateway = ModelGateway(settings)
    tool_registry = create_default_registry()
    executor = AgentExecutor(settings, gateway, tool_registry)

    def _register_agents(reg: AgentRegistry) -> None:
        for aid, role in (("analyst_stub", "analyst"), ("builder_stub", "builder")):
            defn = AgentDefinition(
                agent_id=aid,
                name=f"Test {aid}",
                description=f"Deterministic integration test agent ({role}).",
                role=role,
                system_instructions="Return JSON.",
                input_schema={"type": "object"},
                output_schema={
                    "type": "object",
                    "properties": {"summary": {"type": "string"}},
                    "required": ["summary"],
                },
                permission_profile=ToolPermissionProfile(
                    profile_name="ro",
                    read_only=True,
                    allowed_categories=(PermissionCategory.READ_ONLY,),
                ),
                model_preferences=ModelPreference(require_local_only=True),
            )
            reg.register_agent(_FactoryTestAgent(defn, executor, settings))

    registry = AgentRegistry(tool_registry=tool_registry)
    _register_agents(registry)
    orch1 = FactoryOrchestrator(settings=settings, registry=registry)

    project = orch1.create_project(name="Integration App", workspace_root=str(ws))
    wf_def = WorkflowDefinition(
        name="Two-Stage Factory Test",
        stages=[
            StageDefinition(
                stage_id="design",
                name="Design",
                sequence=1,
                requires_approval=True,
            ),
            StageDefinition(
                stage_id="deliver",
                name="Deliver",
                sequence=2,
                depends_on=["design"],
                assigned_agent_id="builder_stub",
                requires_approval=False,
            ),
        ],
    )
    items = [
        WorkItem(
            work_item_id="wi-design-1",
            workflow_id="placeholder",
            stage_id="design",
            title="Analyze requirements",
            assigned_agent_id="analyst_stub",
            artifact_type="requirements_brief",
        ),
        WorkItem(
            work_item_id="wi-design-2",
            workflow_id="placeholder",
            stage_id="design",
            title="Outline structure",
            assigned_agent_id="analyst_stub",
            dependencies=["wi-design-1"],
            artifact_type="structure_notes",
        ),
    ]
    run = orch1.create_workflow(
        project_id=project.project_id,
        definition=wf_def,
        work_items=items,
    )

    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text='{"summary": "requirements ok"}',
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text='{"summary": "structure ok"}',
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text='{"summary": "delivered ok"}',
            ),
        ]
    )

    # 1. Start workflow -> runs both DAG items in 'design' sequentially, then stops at gate
    gated_run = await orch1.start_workflow(run.workflow_id, actor_id="kalai")
    assert gated_run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    pending = orch1.get_pending_approvals(run.workflow_id)
    assert len(pending) == 1

    # 2. Simulate server restart BEFORE approval resolution
    reg_restarted = AgentRegistry(tool_registry=tool_registry)
    _register_agents(reg_restarted)
    orch2 = FactoryOrchestrator(settings=settings, registry=reg_restarted)
    reports = orch2.recover_on_startup()
    assert any(
        r.workflow_id == run.workflow_id
        and r.recovered_status == WorkflowStatus.WAITING_FOR_APPROVAL
        for r in reports
    )

    # 3. User approves pending gate and resumes workflow on restarted orchestrator
    orch2.approve_stage(pending[0].approval_id, actor_id="kalai", feedback="Approved!")
    completed_run = await orch2.resume_workflow(run.workflow_id, actor_id="kalai")
    assert completed_run.status == WorkflowStatus.COMPLETED

    # 4. Restart again and verify full persisted state, artifacts, export, and events
    orch3 = FactoryOrchestrator(settings=settings)
    persisted_run = orch3.get_workflow(run.workflow_id)
    assert persisted_run is not None
    assert persisted_run.status == WorkflowStatus.COMPLETED
    assert all(s.status == StageStatus.SUCCEEDED for s in orch3.get_stages(run.workflow_id))
    assert all(
        wi.status == WorkItemStatus.SUCCEEDED for wi in orch3.get_work_items(run.workflow_id)
    )

    artifacts = orch3.get_artifacts(workflow_id=run.workflow_id)
    assert len(artifacts) == 3
    exported = orch3.artifact_store.export_to_workspace(artifacts[0].artifact_id, ws)
    assert exported.is_file()

    events = orch3.get_workflow_events(run.workflow_id)
    evt_types = {e.event_type for e in events}
    assert {
        "workflow.created",
        "workflow.started",
        "stage.started",
        "stage.completed",
        "approval.created",
        "approval.approved",
        "artifact.created",
        "workflow.resumed",
        "workflow.completed",
    }.issubset(evt_types)
    assert any(
        ev.event_type == "workflow.completed"
        for ev in RunEventBroadcaster.get_instance().get_history(run.workflow_id)
    )
