"""Phase 2 Integration Tests: Startup Recovery, Lifecycle Isolation, and Workbench Failure APIs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from torq_studio.config import StudioSettings
from torq_studio.errors import WorkflowError
from torq_studio.orchestration.models import (
    ApprovalRequest,
    ApprovalStatus,
    ApprovalType,
    ProjectStatus,
    StageDefinition,
    StageStatus,
    WorkflowDefinition,
    WorkflowStatus,
    WorkItem,
    WorkItemStatus,
)
from torq_studio.orchestration.orchestrator import FactoryOrchestrator
from torq_studio.recovery.taxonomy import FailureErrorCode
from torq_studio.ui.router import create_studio_router
from torq_studio.ui.service_adapter import StudioWorkbenchService


@pytest.mark.asyncio
async def test_archived_project_cannot_run_create_or_recover_workflows(tmp_path: Path) -> None:
    ws = tmp_path / "ws_arch"
    ws.mkdir(parents=True, exist_ok=True)
    settings = StudioSettings(
        data_dir=tmp_path / "studio_data",
        studio_db_path=tmp_path / "studio.db",
        authorized_workspaces=[str(ws)],
    )
    orch = FactoryOrchestrator(settings=settings)
    proj = orch.create_project(name="Arch Proj", workspace_root=str(ws))
    defn = WorkflowDefinition(
        workflow_definition_id="def-arch",
        name="Arch Def",
        stages=[StageDefinition(stage_id="req", name="Req", sequence=1, agent_id="requirements_analyst")],
    )
    orch.store.save_workflow_definition(defn)
    wf = orch.create_workflow(
        project_id=proj.project_id,
        definition=defn,
        work_items=[WorkItem(work_item_id="wi-1", workflow_id="wf-unused", stage_id="req", title="Req", assigned_agent_id="requirements_analyst")],
    )

    # Archive project
    proj.status = ProjectStatus.ARCHIVED
    orch.store.save_project(proj)

    # Cannot create or start or recover workflows on archived project
    with pytest.raises(WorkflowError, match="archived"):
        orch.create_workflow(project_id=proj.project_id, definition=defn)

    with pytest.raises(WorkflowError, match="archived"):
        await orch.start_workflow(wf.workflow_id)

    rep = orch.recovery_manager.inspect_and_recover(wf.workflow_id)
    assert rep.resumable is False


def test_startup_recovery_preserves_approval_and_paused_without_auto_resume(tmp_path: Path) -> None:
    ws = tmp_path / "ws_rec"
    ws.mkdir(parents=True, exist_ok=True)
    settings = StudioSettings(data_dir=tmp_path / "data", studio_db_path=tmp_path / "studio.db")
    orch = FactoryOrchestrator(settings=settings)
    proj = orch.create_project(name="Rec Proj", workspace_root=str(ws))
    defn = WorkflowDefinition(
        workflow_definition_id="def-rec",
        name="Rec Def",
        stages=[StageDefinition(stage_id="req", name="Req", sequence=1, agent_id="requirements_analyst", requires_approval=True)],
    )
    orch.store.save_workflow_definition(defn)

    # 1. Interrupted RUNNING workflow -> classified as WORKFLOW_INTERRUPTED_STAGE & RECOVERY_REQUIRED
    wf_int = orch.create_workflow(
        project_id=proj.project_id,
        definition=defn,
        work_items=[WorkItem(work_item_id="wi-i", workflow_id="x", stage_id="req", title="T", assigned_agent_id="requirements_analyst", status=WorkItemStatus.RUNNING)],
    )
    wf_int.status = WorkflowStatus.RUNNING
    wf_int.current_stage_id = "req"
    orch.store.update_workflow_run(wf_int)

    # 2. Paused workflow stays PAUSED
    wf_paused = orch.create_workflow(project_id=proj.project_id, definition=defn)
    wf_paused.status = WorkflowStatus.PAUSED
    orch.store.update_workflow_run(wf_paused)

    # 3. Approval-waiting workflow preserves pending approval
    wf_wait = orch.create_workflow(project_id=proj.project_id, definition=defn)
    wf_wait.status = WorkflowStatus.WAITING_FOR_APPROVAL
    orch.store.update_workflow_run(wf_wait)
    orch.store.create_approval(
        ApprovalRequest(
            approval_id="apr-pending",
            workflow_id=wf_wait.workflow_id,
            project_id=proj.project_id,
            stage_id="req",
            approval_type=ApprovalType.STAGE_GATE,
            status=ApprovalStatus.PENDING,
        )
    )

    reports = {r.workflow_id: r for r in orch.recovery_manager.recover_all()}
    assert reports[wf_int.workflow_id].recovered_status == WorkflowStatus.RECOVERY_REQUIRED
    assert reports[wf_paused.workflow_id].recovered_status == WorkflowStatus.PAUSED
    assert reports[wf_wait.workflow_id].recovered_status == WorkflowStatus.WAITING_FOR_APPROVAL
    assert reports[wf_wait.workflow_id].pending_approval_ids == ["apr-pending"]

    failures = orch.store.list_failure_records(workflow_id=wf_int.workflow_id)
    assert any(f["error_code"] == FailureErrorCode.WORKFLOW_INTERRUPTED_STAGE.value for f in failures)


def test_workbench_failure_and_recovery_endpoints_and_delete_guard(tmp_path: Path) -> None:
    ws = tmp_path / "ws_ui"
    ws.mkdir(parents=True, exist_ok=True)
    settings = StudioSettings(
        data_dir=tmp_path / "ui_data",
        studio_db_path=tmp_path / "studio.db",
        authorized_workspaces=[str(ws)],
    )
    service = StudioWorkbenchService(settings=settings, workspace_root=str(ws))
    app = FastAPI()
    app.include_router(create_studio_router(service))
    client = TestClient(app)

    proj_resp = client.post(
        "/api/studio/projects",
        json={
            "project_name": "UI P2",
            "project_description": "Verify Phase 2 self-healing APIs.",
            "workspace_root": str(ws),
            "auto_start": False,
        },
    )
    assert proj_resp.status_code == 201
    created = proj_resp.json()
    project_id = created["project"]["project_id"]
    workflow_id = created["workflow"]["workflow_id"]

    # Record classified failure + recovery attempt with scrubbed secret
    from torq_studio.recovery import SelfHealingRecoveryEngine

    sh_engine = SelfHealingRecoveryEngine(service.store)
    rec = sh_engine.detect_and_classify(
        error_code=FailureErrorCode.PROVIDER_TIMEOUT,
        message="timeout with Bearer topsecret_token_value",
        project_id=project_id,
        workflow_id=workflow_id,
        provider="groq",
        model="openai/gpt-oss-120b",
    )
    service.store.record_recovery_attempt_tx({
        "recovery_id": "rec-ui-1",
        "failure_id": rec.failure_id,
        "workflow_id": workflow_id,
        "project_id": project_id,
        "action": "provider_failover",
        "status": "succeeded",
        "attempt_order": 1,
        "requested_provider": "groq",
        "actual_provider": "gemini",
        "verification_result": "verified",
        "correlation_id": rec.correlation_id,
        "started_at": "2026-12-09T10:00:00+00:00",
    })

    fail_api = client.get(f"/api/studio/failures?workflow_id={workflow_id}")
    assert fail_api.status_code == 200
    rows = fail_api.json()["failure_records"]
    assert len(rows) == 1
    assert rows[0]["error_code"] == "PROVIDER_TIMEOUT"
    assert "topsecret_token_value" not in rows[0]["summary"]

    rec_api = client.get(f"/api/studio/recoveries?workflow_id={workflow_id}")
    assert rec_api.status_code == 200
    assert rec_api.json()["recovery_attempts"][0]["actual_provider"] == "gemini"

    mon_api = client.get(f"/api/studio/execution/monitor?workflow_id={workflow_id}")
    assert mon_api.status_code == 200
    mon_data = mon_api.json()
    assert len(mon_data["failure_records"]) == 1
    assert len(mon_data["recovery_attempts"]) == 1

    # Active running workflow blocks project deletion
    run = service.store.get_workflow_run(workflow_id)
    assert run is not None
    run.status = WorkflowStatus.RUNNING
    service.store.update_workflow_run(run)
    del_resp = client.delete(f"/api/studio/projects/{project_id}?mode=archive")
    assert del_resp.status_code == 409
