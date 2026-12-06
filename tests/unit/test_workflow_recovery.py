"""Unit tests for RecoveryManager across simulated crash and restart scenarios."""

from __future__ import annotations

from typing import TYPE_CHECKING

from torq_studio.config import StudioSettings
from torq_studio.orchestration.approval_manager import ApprovalManager
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import (
    ApprovalStatus,
    Project,
    StageDefinition,
    StageStatus,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
    WorkflowStatus,
    WorkItem,
    WorkItemStatus,
    utc_now,
)
from torq_studio.orchestration.recovery import RecoveryManager
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore

if TYPE_CHECKING:
    from pathlib import Path


def _create_base_workflow(
    store: FactoryStore,
    wf_id: str,
    ws: Path,
    *,
    run_status: WorkflowStatus,
    stage_status: StageStatus,
    wi_status: WorkItemStatus,
) -> None:
    if store.get_project("proj-rec") is None:
        store.save_project(Project(project_id="proj-rec", name="Rec", workspace_root=str(ws)))
    if store.get_workflow_definition("def-rec") is None:
        store.save_workflow_definition(
            WorkflowDefinition(
                workflow_definition_id="def-rec",
                name="RecDef",
                stages=[StageDefinition(stage_id="s1", name="S1", sequence=1)],
            )
        )
    run = WorkflowRun(
        workflow_id=wf_id,
        project_id="proj-rec",
        workflow_definition_id="def-rec",
        status=run_status,
        current_stage_id="s1",
    )
    stage = WorkflowStage(
        stage_id="s1",
        workflow_id=wf_id,
        name="S1",
        sequence=1,
        status=stage_status,
    )
    wi = WorkItem(
        work_item_id=f"wi-{wf_id}",
        workflow_id=wf_id,
        stage_id="s1",
        title="Work",
        assigned_agent_id="agent_a",
        status=wi_status,
    )
    store.create_workflow_bundle(run, [stage], [wi])


def test_recovery_detects_interrupted_execution_and_preserves_paused_and_pending(
    tmp_path: Path,
) -> None:
    """Crash mid-execution marks RECOVERY_REQUIRED; paused & pending approvals stay intact."""
    db_path = tmp_path / "studio.db"
    ws = tmp_path / "repo"
    ws.mkdir()

    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path, studio_db_path=db_path)
    store1 = FactoryStore(settings=settings)
    art1 = ArtifactStore(store1, settings=settings)
    bus1 = WorkflowEventBus(store1)
    apr1 = ApprovalManager(store1, art1, bus1)

    # 1. Crash between agent dispatch and result persistence (in-flight execution row)
    _create_base_workflow(
        store1,
        "wf-crash-mid",
        ws,
        run_status=WorkflowStatus.RUNNING,
        stage_status=StageStatus.RUNNING,
        wi_status=WorkItemStatus.RUNNING,
    )
    store1.record_agent_execution(
        execution_id="exec-inflight",
        workflow_id="wf-crash-mid",
        stage_id="s1",
        work_item_id="wi-wf-crash-mid",
        agent_id="agent_a",
        status="running",
        started_at=utc_now(),
    )

    # 2. Crash after result persistence and before stage completion
    _create_base_workflow(
        store1,
        "wf-crash-boundary",
        ws,
        run_status=WorkflowStatus.RUNNING,
        stage_status=StageStatus.READY,
        wi_status=WorkItemStatus.SUCCEEDED,
    )
    store1.record_agent_execution(
        execution_id="exec-done",
        workflow_id="wf-crash-boundary",
        stage_id="s1",
        work_item_id="wi-wf-crash-boundary",
        agent_id="agent_a",
        status="succeeded",
        started_at=utc_now(),
        completed_at=utc_now(),
    )

    # 3. Pending approval across restart
    _create_base_workflow(
        store1,
        "wf-pending-apr",
        ws,
        run_status=WorkflowStatus.WAITING_FOR_APPROVAL,
        stage_status=StageStatus.WAITING_FOR_APPROVAL,
        wi_status=WorkItemStatus.SUCCEEDED,
    )
    apr1.create_approval_request(workflow_id="wf-pending-apr", stage_id="s1")

    # 4. Paused workflow across restart
    _create_base_workflow(
        store1,
        "wf-paused",
        ws,
        run_status=WorkflowStatus.PAUSED,
        stage_status=StageStatus.PAUSED,
        wi_status=WorkItemStatus.PENDING,
    )

    # Simulate fresh process startup with new store/recovery manager instances
    store2 = FactoryStore(settings=settings)
    art2 = ArtifactStore(store2, settings=settings)
    bus2 = WorkflowEventBus(store2)
    apr2 = ApprovalManager(store2, art2, bus2)
    recovery = RecoveryManager(store2, apr2, bus2)

    reports = {r.workflow_id: r for r in recovery.recover_all()}

    assert reports["wf-crash-mid"].recovered_status == WorkflowStatus.RECOVERY_REQUIRED
    assert reports["wf-crash-mid"].resumable is False
    assert "exec-inflight" in reports["wf-crash-mid"].interrupted_execution_ids

    assert reports["wf-crash-boundary"].resumable is True
    assert reports["wf-pending-apr"].recovered_status == WorkflowStatus.WAITING_FOR_APPROVAL
    assert len(reports["wf-pending-apr"].pending_approval_ids) == 1
    assert reports["wf-paused"].recovered_status == WorkflowStatus.PAUSED
    assert reports["wf-paused"].resumable is True

    # Operator acknowledges recovery -> transitions safely to PAUSED
    ack = recovery.acknowledge_recovery("wf-crash-mid", actor_id="kalai")
    assert ack.status == WorkflowStatus.PAUSED

    # Simulate approval resolved right before crash -> recovery reconciles stage
    _create_base_workflow(
        store2,
        "wf-apr-resolved",
        ws,
        run_status=WorkflowStatus.WAITING_FOR_APPROVAL,
        stage_status=StageStatus.WAITING_FOR_APPROVAL,
        wi_status=WorkItemStatus.SUCCEEDED,
    )
    req = apr2.create_approval_request(workflow_id="wf-apr-resolved", stage_id="s1")
    apr2.approve(req.approval_id, actor_type="user", actor_id="kalai")
    rec_apr = recovery.inspect_and_recover("wf-apr-resolved")
    assert rec_apr.resumable is True
    assert store2.get_stages("wf-apr-resolved")[0].status == StageStatus.SUCCEEDED
    assert apr2.get_approval(req.approval_id).status == ApprovalStatus.APPROVED  # type: ignore[union-attr]
