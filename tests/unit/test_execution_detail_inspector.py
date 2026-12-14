"""Tests for Workflow Details Execution Detail Inspector backend, authorization & UI hooks."""

from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from torq_studio.config import StudioSettings
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import (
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
from torq_studio.orchestration.orchestrator import FactoryOrchestrator
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.ui.router import create_studio_router
from torq_studio.ui.service_adapter import StudioWorkbenchService
from torq_studio.workflows.contracts import STAGE_IMPLEMENTATION, STAGE_REQUIREMENTS_ANALYSIS


def _seed_inspector_fixture(tmp_path: Path) -> dict[str, object]:
    ws1 = tmp_path / "ws_authorized"
    ws2 = tmp_path / "ws_other"
    ws1.mkdir()
    ws2.mkdir()
    settings = StudioSettings(_env_file=None, studio_db_path=tmp_path / "studio.db")
    orch = FactoryOrchestrator(settings=settings)
    store = orch.store
    bus = WorkflowEventBus(store)
    art = ArtifactStore(store, settings=settings)

    p1 = store.save_project(Project(project_id="proj-1", name="P1", workspace_root=str(ws1)))
    p2 = store.save_project(Project(project_id="proj-2", name="P2", workspace_root=str(ws2)))

    wf_def = WorkflowDefinition(
        workflow_definition_id="full_sdlc_v1",
        name="Full SDLC",
        description="Test SDLC",
        stages=[
            StageDefinition(stage_id=STAGE_REQUIREMENTS_ANALYSIS, name="Requirements", sequence=1),
            StageDefinition(stage_id=STAGE_IMPLEMENTATION, name="Scheduled Sequential Development", sequence=2, dependencies=[STAGE_REQUIREMENTS_ANALYSIS]),
        ],
    )
    store.save_workflow_definition(wf_def)

    t0 = utc_now()
    run1 = WorkflowRun(
        workflow_id="wf-1",
        project_id=p1.project_id,
        workflow_definition_id="full_sdlc_v1",
        status=WorkflowStatus.FAILED,
        current_stage_id=STAGE_IMPLEMENTATION,
    )
    stages1 = [
        WorkflowStage(workflow_id="wf-1", stage_id=STAGE_REQUIREMENTS_ANALYSIS, name="Requirements", description="Req", sequence=1, status=StageStatus.SUCCEEDED),
        WorkflowStage(workflow_id="wf-1", stage_id=STAGE_IMPLEMENTATION, name="Scheduled Sequential Development", description="Dev", sequence=2, status=StageStatus.FAILED),
    ]
    wi1 = WorkItem(
        work_item_id="wi-1",
        workflow_id="wf-1",
        stage_id=STAGE_IMPLEMENTATION,
        title="TASK-001: Implement Module",
        description="desc",
        assigned_agent_id="developer_agent",
        status=WorkItemStatus.FAILED,
        input_payload={"engineering_plan_artifact_id": "art-plan-1"},
    )
    store.create_workflow_bundle(run1, stages1, [wi1])

    run2 = WorkflowRun(
        workflow_id="wf-2",
        project_id=p2.project_id,
        workflow_definition_id="full_sdlc_v1",
        status=WorkflowStatus.RUNNING,
        current_stage_id=STAGE_IMPLEMENTATION,
    )
    store.create_workflow_bundle(
        run2,
        [WorkflowStage(workflow_id="wf-2", stage_id=STAGE_IMPLEMENTATION, name="Dev", description="Dev", sequence=1)],
        [],
    )

    in_art = art.create_artifact(
        project_id=p1.project_id,
        workflow_id="wf-1",
        stage_id=STAGE_REQUIREMENTS_ANALYSIS,
        artifact_type="engineering_plan",
        producer_agent_id="engineering_planner",
        content=json.dumps({"tasks": ["TASK-001"]}),
        content_format="json",
        validation_status="valid",
    )
    # Link plan ID explicitly into work_item input_payload
    wi1.input_payload = {"engineering_plan_artifact_id": in_art.artifact_id}
    store.save_work_item(wi1)

    store.record_agent_execution(
        execution_id="exec-complete-1",
        workflow_id="wf-1",
        stage_id=STAGE_IMPLEMENTATION,
        work_item_id="wi-1",
        agent_id="developer_agent",
        status="failed",
        started_at=t0,
        completed_at=t0 + timedelta(seconds=12),
        duration_ms=12000.0,
        requested_provider="groq",
        requested_model="qwen/qwen3.8-27b",
        actual_provider="gemini",
        actual_model="gemini-3.1-flash-lite",
        fallback_used=True,
        fallback_reason="Rate limit on groq",
        iterations_used=4,
        tool_calls_used=3,
        validation_status="repaired",
        errors=[{"code": "FAILED", "message": "Command failed cleanly."}],
        prompt_tokens=1200,
        completion_tokens=340,
        total_tokens=1540,
        error_category="command_failure",
        http_status=200,
        failover_history=[
            {"attempt_id": "a1", "provider": "groq", "model": "qwen/qwen3.8-27b", "status": "failed", "error_category": "failover", "http_status": 429, "duration_ms": 210.0},
            {"attempt_id": "a2", "provider": "gemini", "model": "gemini-3.1-flash-lite", "status": "succeeded", "http_status": 200, "duration_ms": 950.0},
        ],
        timing_breakdown={"total_ms": 12000.0, "budgets": {"iterations_used": 4, "tool_calls_used": 3, "duplicate_tool_calls": 0, "repairs_used": 1}},
    )
    store.save_command_execution(
        {
            "command_exec_id": "cmdex-insp-1",
            "workflow_id": "wf-1",
            "project_id": p1.project_id,
            "stage_id": STAGE_IMPLEMENTATION,
            "work_item_id": "wi-1",
            "execution_id": "exec-complete-1",
            "command_id": "cmd-pytest",
            "executable": "pytest",
            "arguments": ["-q"],
            "sandbox_id": "sbx-1",
            "status": "failed",
            "exit_code": 1,
            "duration_ms": 420.0,
            "validation_passed": False,
            "started_at": (t0 + timedelta(seconds=5)).isoformat(),
            "completed_at": (t0 + timedelta(seconds=6)).isoformat(),
        }
    )
    art.create_artifact(
        project_id=p1.project_id,
        workflow_id="wf-1",
        stage_id=STAGE_IMPLEMENTATION,
        artifact_type="developer_execution_report",
        producer_agent_id="developer_agent",
        content=json.dumps({"execution_id": "exec-complete-1"}),
        content_format="json",
        validation_status="valid",
        metadata={"execution_id": "exec-complete-1", "work_item_id": "wi-1"},
    )
    art.create_artifact(
        project_id=p1.project_id,
        workflow_id="wf-1",
        stage_id=STAGE_IMPLEMENTATION,
        artifact_type="developer_changeset",
        producer_agent_id="developer_agent",
        content=json.dumps(
            {
                "summary": "Implement persistence module",
                "proposed_changes": [{"action": "create", "relative_path": "src/app.py"}],
            }
        ),
        content_format="json",
        validation_status="valid",
        metadata={"execution_id": "exec-complete-1", "work_item_id": "wi-1"},
    )
    store.record_failure_tx(
        {
            "failure_id": "fail-insp-1",
            "workflow_id": "wf-1",
            "project_id": p1.project_id,
            "stage_id": STAGE_IMPLEMENTATION,
            "execution_id": "exec-complete-1",
            "work_item_id": "wi-1",
            "error_code": "SANDBOX_COMMAND_FAILED",
            "category": "execution",
            "severity": "error",
            "summary": "pytest failed with exit code 1",
            "recommended_action": "repair_tests",
            "timestamp": (t0 + timedelta(seconds=11)).isoformat(),
        }
    )

    bus.emit(workflow_id="wf-1", project_id=p1.project_id, stage_id=STAGE_IMPLEMENTATION, work_item_id="wi-1", event_type="developer.task_started", actor_type="dev", actor_id="dev_mgr", safe_metadata={"execution_id": "exec-complete-1", "correlation_id": "corr-1"}, message="Task started")
    bus.emit(workflow_id="wf-1", project_id=p1.project_id, stage_id=STAGE_IMPLEMENTATION, work_item_id="wi-1", event_type="agent.tool_call_requested", actor_type="agent", actor_id="developer_agent", safe_metadata={"execution_id": "exec-complete-1", "correlation_id": "corr-1", "tool_name": "read_file"}, message="Tool requested")
    bus.emit(workflow_id="wf-1", project_id=p1.project_id, stage_id=STAGE_IMPLEMENTATION, work_item_id="wi-1", event_type="developer.command_completed", actor_type="dev", actor_id="sandbox_runner", safe_metadata={"execution_id": "exec-complete-1", "correlation_id": "corr-1", "command_exec_id": "cmdex-insp-1", "executable": "pytest", "exit_code": 1}, message="Command finished")
    bus.emit(workflow_id="wf-1", project_id=p1.project_id, stage_id=STAGE_IMPLEMENTATION, work_item_id="wi-1", event_type="developer.task_failed", actor_type="dev", actor_id="dev_mgr", safe_metadata={"execution_id": "exec-complete-1", "correlation_id": "corr-1"}, message="Task failed")

    # Legacy/historical execution without tokens or budgets telemetry
    store.record_agent_execution(
        execution_id="exec-hist-minimal",
        workflow_id="wf-1",
        stage_id=STAGE_IMPLEMENTATION,
        work_item_id="wi-1",
        agent_id="developer_agent",
        status="cancelled",
        started_at=t0 + timedelta(minutes=1),
        completed_at=t0 + timedelta(minutes=1, seconds=3),
        duration_ms=3000.0,
        requested_provider="groq",
        requested_model="qwen",
        iterations_used=2,
        tool_calls_used=5,
        validation_status="not_run",
        errors=[{"code": "CANCELLED", "message": "Cancelled by operator."}],
        timing_breakdown={"total_ms": 3000.0},
    )

    wb_svc = StudioWorkbenchService(workspace_root=ws1, orchestrator=orch)
    app = FastAPI()
    app.include_router(create_studio_router(wb_svc))
    return {"ws1": ws1, "ws2": ws2, "client": TestClient(app), "in_art": in_art}


def test_execution_detail_valid_id_and_traceability(tmp_path: Path) -> None:
    """Valid execution ID returns complete persisted telemetry, timeline, commands, tokens, budgets, and traceability."""
    env = _seed_inspector_fixture(tmp_path)
    client: TestClient = env["client"]  # type: ignore[assignment]

    resp = client.get(
        "/api/studio/workflows/wf-1/executions/exec-complete-1",
        params={"workspace_root": str(env["ws1"])},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["execution_id"] == "exec-complete-1"
    assert body["requested_identifier"] == "exec-complete-1"
    assert body["resolved_from"] == "agent_execution"
    assert body["workflow_id"] == "wf-1"
    assert body["workflow_status"] == "failed"
    assert body["project_name"] == "P1"
    assert body["work_item_id"] == "wi-1"
    assert body["agent_id"] == "developer_agent"
    assert body["status"] == "failed"
    assert body["provider_requests"] == 2
    assert body["provider_fallbacks"] == 1
    assert len(body["failover_history"]) == 2
    assert body["tokens"]["available"] is True
    assert body["tokens"]["total_tokens"] == 1540
    assert body["budget_consumption"]["available"] is True
    assert body["schema_repairs_count"] == 1
    assert len(body["command_history"]) == 1
    assert body["command_history"][0]["exit_code"] == 1
    assert len(body["changesets"]) == 1
    assert body["changesets"][0]["changed_files"] == ["src/app.py"]
    assert [t["event_type"] for t in body["timeline"]] == [
        "developer.task_started",
        "agent.tool_call_requested",
        "developer.command_completed",
        "developer.task_failed",
    ]
    assert all(t["event_id"] and t["correlation_id"] == "corr-1" for t in body["timeline"])
    timestamps = [t["timestamp"] for t in body["timeline"]]
    assert timestamps == sorted(timestamps)
    assert body["traceability"]["work_item"]["attempt_count"] == 2
    assert len(body["traceability"]["input_artifacts"]) >= 1
    assert len(body["traceability"]["output_artifacts"]) == 2
    assert len(body["traceability"]["failure_records"]) == 1


def test_execution_detail_provider_attempt_id_resolves_parent(tmp_path: Path) -> None:
    """Querying by provider attempt_id resolves the parent execution and exposes matched_attempt provenance."""
    env = _seed_inspector_fixture(tmp_path)
    client: TestClient = env["client"]  # type: ignore[assignment]

    scoped = client.get(
        "/api/studio/workflows/wf-1/executions/a1",
        params={"workspace_root": str(env["ws1"])},
    )
    assert scoped.status_code == 200
    body = scoped.json()
    assert body["execution_id"] == "exec-complete-1"
    assert body["requested_identifier"] == "a1"
    assert body["resolved_from"] == "provider_attempt"
    assert body["matched_attempt"]["attempt_id"] == "a1"
    assert body["matched_attempt"]["provider"] == "groq"

    unscoped = client.get("/api/studio/executions/a2")
    assert unscoped.status_code == 200
    assert unscoped.json()["execution_id"] == "exec-complete-1"
    assert unscoped.json()["resolved_from"] == "provider_attempt"


def test_execution_detail_missing_conflict_and_unauthorized_access(tmp_path: Path) -> None:
    """Missing IDs return 404; mismatched workflow returns 409; unauthorized workspace returns 403 unless scope=historical."""
    env = _seed_inspector_fixture(tmp_path)
    client: TestClient = env["client"]  # type: ignore[assignment]

    missing = client.get("/api/studio/workflows/wf-1/executions/exec-does-not-exist")
    assert missing.status_code == 404

    wrong_wf = client.get("/api/studio/workflows/wf-2/executions/exec-complete-1")
    assert wrong_wf.status_code == 409

    wrong_ws = client.get(
        "/api/studio/workflows/wf-1/executions/exec-complete-1",
        params={"workspace_root": str(env["ws2"])},
    )
    assert wrong_ws.status_code == 403

    hist_ok = client.get(
        "/api/studio/workflows/wf-1/executions/exec-complete-1",
        params={"workspace_root": str(env["ws2"]), "scope": "historical"},
    )
    assert hist_ok.status_code == 200
    assert hist_ok.json()["execution_id"] == "exec-complete-1"


def test_execution_detail_unavailable_historical_telemetry(tmp_path: Path) -> None:
    """Historical records lacking tokens/budgets/tool events mark telemetry unavailable without fabrication."""
    env = _seed_inspector_fixture(tmp_path)
    client: TestClient = env["client"]  # type: ignore[assignment]

    resp = client.get("/api/studio/executions/exec-hist-minimal")
    assert resp.status_code == 200
    body = resp.json()
    assert body["tokens"]["available"] is False
    assert body["budget_consumption"]["available"] is False
    assert body["tool_call_history"]["available"] is False
    assert body["tool_call_history"]["total_count"] == 5
    assert body["schema_repairs_count"] is None
    assert body["cancellation_reason"] == "Cancelled by operator."
    assert body["timeline"] == []


def test_execution_detail_real_exec_25dffefe738a_persisted_data(tmp_path: Path) -> None:
    """Verify real persisted execution exec-25dffefe738a loads cleanly against a read-only copy of ~/.torq/studio.db."""
    real_db = Path.home() / ".torq" / "studio.db"
    if not real_db.exists():
        pytest.skip("Real ~/.torq/studio.db not present in environment")
    conn = sqlite3.connect(f"file:///{real_db.as_posix()}?mode=ro", uri=True)
    row = conn.execute("SELECT execution_id FROM agent_executions WHERE execution_id = 'exec-25dffefe738a'").fetchone()
    conn.close()
    if row is None:
        pytest.skip("Execution exec-25dffefe738a not present in studio.db")

    db_copy = tmp_path / "studio_copy.db"
    shutil.copy2(real_db, db_copy)
    settings = StudioSettings(_env_file=None, studio_db_path=db_copy)
    orch = FactoryOrchestrator(settings=settings)
    wb_svc = StudioWorkbenchService(workspace_root=r"E:\Aiver\TORQ-E2E-STUDY-PLANNER", orchestrator=orch)
    app = FastAPI()
    app.include_router(create_studio_router(wb_svc))
    client = TestClient(app)

    resp = client.get(
        "/api/studio/workflows/wf-sdlc-c30fb46663/executions/exec-25dffefe738a",
        params={"workspace_root": r"E:\Aiver\TORQ-E2E-STUDY-PLANNER"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["execution_id"] == "exec-25dffefe738a"
    assert body["workflow_id"] == "wf-sdlc-c30fb46663"
    assert body["work_item_id"] == "wi-task-007-6a7d8d"
    assert body["agent_id"] == "developer_agent"
    assert body["status"] == "budget_exhausted"
    assert body["requested_provider"] == "groq"
    assert body["actual_provider"] == "gemini"
    assert body["iterations_used"] == 30
    assert body["tool_calls_used"] == 30
    assert len(body["failover_history"]) == 95
    assert body["tokens"]["available"] is False
    assert body["budget_consumption"]["available"] is False
    assert body["tool_call_history"]["available"] is False
    assert len(body["traceability"]["output_artifacts"]) == 2
    assert len(body["timeline"]) > 0
    assert body["timeline"][-1]["event_type"] == "concurrency.slot_released"

    # Also verify provider attempt resolution against persisted failover_history on real DB copy
    attempt_resp = client.get(
        "/api/studio/workflows/wf-sdlc-c30fb46663/executions/att-ba80607e66",
        params={"workspace_root": r"E:\Aiver\TORQ-E2E-STUDY-PLANNER"},
    )
    assert attempt_resp.status_code == 200
    attempt_body = attempt_resp.json()
    assert attempt_body["execution_id"] == "exec-25dffefe738a"
    assert attempt_body["requested_identifier"] == "att-ba80607e66"
    assert attempt_body["resolved_from"] == "provider_attempt"
    assert attempt_body["matched_attempt"]["attempt_id"] == "att-ba80607e66"


def test_execution_inspector_ui_static_hooks_present() -> None:
    """Verify UI renders keyboard-accessible execution buttons, error banners, provenance, GET-only retry & close cleanup."""
    vf_text = (Path(__file__).resolve().parents[2] / "src" / "torq_studio" / "ui" / "static" / "views_factory.js").read_text(encoding="utf-8")
    app_text = (Path(__file__).resolve().parents[2] / "src" / "torq_studio" / "ui" / "static" / "workbench_app.js").read_text(encoding="utf-8")
    assert 'data-open-execution="' in vf_text
    assert "renderExecutionDetailDrawer" in vf_text
    assert 'id="wb-exec-drawer-copy"' in vf_text
    assert 'id="wb-exec-drawer-close"' in vf_text
    assert "'wb-exec-drawer-retry'" in vf_text
    assert "errSt === 404" in vf_text
    assert "errSt === 403" in vf_text
    assert "errSt === 409" in vf_text
    assert "resolved_from === 'provider_attempt'" in vf_text
    assert "Changesets" in vf_text
    assert "Unavailable" in vf_text
    assert "correlation_id" in vf_text
    assert "openExecutionDetail" in app_text
    assert "closeExecutionDetail" in app_text
    assert "force: true" in app_text
    assert "nextRequestToken('executionInspector')" in app_text
