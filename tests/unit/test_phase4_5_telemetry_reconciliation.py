"""Phase 4.5 Execution Telemetry Reconciliation, Metric Integrity & Scheduler Tests."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.unit.test_phase4_4_execution_accounting import (
    _init_store_bundle,
    _mon_service,
)
from torq_studio.config import StudioSettings
from torq_studio.observability import (
    METRIC_CONTRACT_VERSION,
    METRIC_DEFINITIONS,
    ExecutionMonitorService,
)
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
from torq_studio.persistence.factory_store import FactoryStore
from torq_studio.runtime.registry import AgentRegistry
from torq_studio.ui.router import create_studio_router
from torq_studio.ui.service_adapter import StudioWorkbenchService
from torq_studio.workflows.contracts import STAGE_IMPLEMENTATION, STAGE_REQUIREMENTS_ANALYSIS


def _seed_multi_scope_env(tmp_path: Path) -> dict[str, object]:
    ws1 = tmp_path / "ws1"
    ws2 = tmp_path / "ws2"
    ws1.mkdir()
    ws2.mkdir()
    settings = StudioSettings(_env_file=None, studio_db_path=tmp_path / "studio.db")
    store = FactoryStore(settings=settings)
    bus = WorkflowEventBus(store)
    art_store = ArtifactStore(store, settings=settings)
    registry = AgentRegistry()

    p1 = store.save_project(Project(project_id="proj-1", name="P1", workspace_root=str(ws1)))
    p2 = store.save_project(Project(project_id="proj-2", name="P2", workspace_root=str(ws1)))
    p3 = store.save_project(Project(project_id="proj-3", name="P3", workspace_root=str(ws2)))

    wf_def = WorkflowDefinition(
        workflow_definition_id="full_sdlc_v1",
        name="Full SDLC",
        description="Test SDLC",
        stages=[
            StageDefinition(stage_id=STAGE_REQUIREMENTS_ANALYSIS, name="Req", sequence=1),
            StageDefinition(stage_id=STAGE_IMPLEMENTATION, name="Scheduled Sequential Development", sequence=2),
            StageDefinition(stage_id="code_review", name="Code Review", sequence=3, dependencies=[STAGE_IMPLEMENTATION]),
        ],
    )
    store.save_workflow_definition(wf_def)

    now = utc_now()

    def _mk_wf(wf_id: str, proj_id: str, started_at: datetime, wi_prefix: str) -> None:
        run = WorkflowRun(
            workflow_id=wf_id,
            project_id=proj_id,
            workflow_definition_id="full_sdlc_v1",
            status=WorkflowStatus.FAILED,
            current_stage_id=STAGE_IMPLEMENTATION,
        )
        stages = [
            WorkflowStage(workflow_id=wf_id, stage_id=STAGE_REQUIREMENTS_ANALYSIS, name="Req", description="Req", sequence=1, status=StageStatus.SUCCEEDED),
            WorkflowStage(workflow_id=wf_id, stage_id=STAGE_IMPLEMENTATION, name="Scheduled Sequential Development", description="Dev", sequence=2, status=StageStatus.FAILED, retry_count=2, manual_retry_count=1),
            WorkflowStage(workflow_id=wf_id, stage_id="code_review", name="Code Review", description="CR", sequence=3, status=StageStatus.BLOCKED),
        ]
        wis = [
            WorkItem(work_item_id=f"{wi_prefix}-1", workflow_id=wf_id, stage_id=STAGE_IMPLEMENTATION, title="T1", description="d1", assigned_agent_id="developer_agent", status=WorkItemStatus.SUCCEEDED),
            WorkItem(work_item_id=f"{wi_prefix}-2", workflow_id=wf_id, stage_id=STAGE_IMPLEMENTATION, title="T2", description="d2", assigned_agent_id="developer_agent", status=WorkItemStatus.FAILED),
            WorkItem(work_item_id=f"{wi_prefix}-cr", workflow_id=wf_id, stage_id="code_review", title="CR", description="cr", assigned_agent_id="code_reviewer", status=WorkItemStatus.PENDING),
        ]
        store.create_workflow_bundle(run, stages, wis)
        store.record_agent_execution(
            execution_id=f"ex-{wi_prefix}-1",
            workflow_id=wf_id,
            stage_id=STAGE_IMPLEMENTATION,
            work_item_id=f"{wi_prefix}-1",
            agent_id="developer_agent",
            status="succeeded",
            started_at=started_at,
            completed_at=started_at + timedelta(seconds=5),
            requested_provider="groq",
            actual_provider="gemini",
            iterations_used=4,
            tool_calls_used=7,
            validation_status="repaired",
            timing_breakdown={"total_ms": 5000.0, "budgets": {"duplicate_tool_calls": 1, "tool_calls_failed": 0, "repairs_used": 1}},
            failover_history=[
                {"attempt_id": f"a-{wi_prefix}-1", "provider": "groq", "model": "qwen", "status": "failed", "error_category": "failover"},
                {"attempt_id": f"a-{wi_prefix}-2", "provider": "gemini", "model": "flash", "status": "succeeded"},
            ],
        )
        store.record_agent_execution(
            execution_id=f"ex-{wi_prefix}-2",
            workflow_id=wf_id,
            stage_id=STAGE_IMPLEMENTATION,
            work_item_id=f"{wi_prefix}-2",
            agent_id="developer_agent",
            status="budget_exhausted",
            started_at=started_at + timedelta(seconds=10),
            completed_at=started_at + timedelta(seconds=20),
            requested_provider="groq",
            actual_provider="groq",
            iterations_used=30,
            tool_calls_used=20,
            validation_status="not_run",
            timing_breakdown={"total_ms": 10000.0, "budgets": {"duplicate_tool_calls": 0, "tool_calls_failed": 1, "repairs_used": 0}},
            failover_history=[
                {"attempt_id": f"b-{wi_prefix}-1", "provider": "groq", "model": "qwen", "status": "failed", "error_category": "retry"},
                {"attempt_id": f"b-{wi_prefix}-2", "provider": "groq", "model": "qwen", "status": "succeeded"},
            ],
        )
        # Same work item re-executed once
        store.record_agent_execution(
            execution_id=f"ex-{wi_prefix}-2b",
            workflow_id=wf_id,
            stage_id=STAGE_IMPLEMENTATION,
            work_item_id=f"{wi_prefix}-2",
            agent_id="developer_agent",
            status="failed",
            started_at=started_at + timedelta(seconds=25),
            completed_at=started_at + timedelta(seconds=30),
            requested_provider="groq",
            actual_provider="ollama",
            iterations_used=3,
            tool_calls_used=2,
            validation_status="invalid",
            timing_breakdown={"total_ms": 5000.0, "budgets": {"duplicate_tool_calls": 0, "tool_calls_failed": 0, "repairs_used": 0}},
            failover_history=[
                {"attempt_id": f"c-{wi_prefix}-1", "provider": "groq", "model": "qwen", "status": "failed", "error_category": "failover"},
            ],
        )
        store.save_command_execution(
            {
                "command_exec_id": f"cmdex-{wi_prefix}-1",
                "workflow_id": wf_id,
                "project_id": proj_id,
                "stage_id": STAGE_IMPLEMENTATION,
                "work_item_id": f"{wi_prefix}-1",
                "execution_id": f"ex-{wi_prefix}-1",
                "command_id": "cmd-001",
                "executable": "pytest",
                "arguments": ["-q"],
                "sandbox_id": "sbx-1",
                "attempt": 1,
                "is_retry": False,
                "status": "failed",
                "exit_code": 1,
                "duration_ms": 120.0,
                "validation_passed": False,
                "started_at": (started_at + timedelta(seconds=2)).isoformat(),
                "completed_at": (started_at + timedelta(seconds=3)).isoformat(),
            }
        )
        store.save_command_execution(
            {
                "command_exec_id": f"cmdex-{wi_prefix}-2",
                "workflow_id": wf_id,
                "project_id": proj_id,
                "stage_id": STAGE_IMPLEMENTATION,
                "work_item_id": f"{wi_prefix}-1",
                "execution_id": f"ex-{wi_prefix}-1",
                "command_id": "cmd-001",
                "executable": "pytest",
                "arguments": ["-q"],
                "sandbox_id": "sbx-2",
                "attempt": 2,
                "is_retry": True,
                "status": "passed",
                "exit_code": 0,
                "duration_ms": 100.0,
                "validation_passed": True,
                "started_at": (started_at + timedelta(seconds=4)).isoformat(),
                "completed_at": (started_at + timedelta(seconds=4, milliseconds=500)).isoformat(),
            }
        )
        bus.emit(
            workflow_id=wf_id,
            project_id=proj_id,
            stage_id=STAGE_IMPLEMENTATION,
            event_type="stage.manual_recovery_requested",
            actor_type="user",
            actor_id="user",
            safe_metadata={"recovery_attempt_id": f"mrec-{wi_prefix}"},
        )
        # Patch timestamp for window testing on older runs
        if started_at < now - timedelta(days=1):
            with store.transaction() as conn:
                conn.execute("UPDATE workflow_events SET timestamp = ? WHERE workflow_id = ?", (started_at.isoformat(), wf_id))

        env = art_store.create_artifact(
            project_id=proj_id,
            workflow_id=wf_id,
            stage_id=STAGE_REQUIREMENTS_ANALYSIS,
            artifact_type="requirements_specification",
            producer_agent_id="requirements_analyst",
            content=json.dumps({"ok": wf_id}),
            content_format="json",
            validation_status="valid",
        )
        art_store.create_revision(
            env.artifact_id,
            producer_agent_id="requirements_analyst",
            content=json.dumps({"ok": wf_id, "rev": 2}),
            content_format="json",
            validation_status="applied",
        )
        if started_at < now - timedelta(days=1):
            with store.transaction() as conn:
                conn.execute("UPDATE artifact_versions SET created_at = ? WHERE workflow_id = ?", (started_at.isoformat(), wf_id))

    _mk_wf("wf-a", p1.project_id, now - timedelta(minutes=20), "wa")
    _mk_wf("wf-b", p2.project_id, now - timedelta(days=10), "wb")
    _mk_wf("wf-c", p3.project_id, now - timedelta(minutes=10), "wc")

    def _scope_sets(*, scope: str = "all", workspace_root: str | None = None):
        target = str((Path(workspace_root) if workspace_root else ws1).resolve())
        all_p, _ = store.list_projects(limit=200, offset=0)
        if scope == "active" or workspace_root:
            matched = [p for p in all_p if str(Path(p.workspace_root).resolve()) == target]
        else:
            matched = all_p
        return scope, target, matched, {p.project_id for p in matched}, 2, 1

    svc = ExecutionMonitorService(
        store=store,
        artifact_store=art_store,
        registry=registry,
        settings=settings,
        get_scope_sets_fn=_scope_sets,
        get_concurrency_snapshot_fn=lambda workflow_id=None: {},
    )
    return {"ws1": ws1, "ws2": ws2, "p1": p1, "p2": p2, "p3": p3, "store": store, "bus": bus, "svc": svc}


@pytest.mark.asyncio
async def test_01_to_03_workspace_project_and_workflow_scopes(tmp_path: Path) -> None:
    """1-3. Workspace, project, and workflow scopes isolate records accurately and never mix totals."""
    env = _seed_multi_scope_env(tmp_path)
    svc: ExecutionMonitorService = env["svc"]  # type: ignore[assignment]

    mon_wf = await svc.get_execution_monitor(workflow_id="wf-a")
    mon_proj = await svc.get_execution_monitor(project_id="proj-2")
    mon_ws1 = await svc.get_execution_monitor(scope="active", workspace_root=str(env["ws1"]))
    mon_all = await svc.get_execution_monitor(scope="all")

    assert mon_wf["scope_summary"]["scope_type"] == "workflow"
    assert mon_wf["lifecycle_metrics"]["agent_executions"] == 3
    assert mon_proj["scope_summary"]["scope_type"] == "project"
    assert mon_proj["lifecycle_metrics"]["agent_executions"] == 3
    assert mon_ws1["scope_summary"]["scope_type"] == "workspace"
    assert mon_ws1["lifecycle_metrics"]["agent_executions"] == 6
    assert mon_all["scope_summary"]["scope_type"] == "all"
    assert mon_all["lifecycle_metrics"]["agent_executions"] == 9
    assert mon_wf["contract_version"] == METRIC_CONTRACT_VERSION


@pytest.mark.asyncio
async def test_04_to_11_provider_tool_command_stage_and_recovery_accounting(tmp_path: Path) -> None:
    """4-11. Provider reqs/fallbacks/retries, tools, commands, command retries, stage retries, and manual recoveries reconcile."""
    env = _seed_multi_scope_env(tmp_path)
    svc: ExecutionMonitorService = env["svc"]  # type: ignore[assignment]
    mon = await svc.get_execution_monitor(workflow_id="wf-a")
    lm = mon["lifecycle_metrics"]

    assert lm["agent_executions"] == 3
    assert lm["agent_reasoning_iterations"] == 37
    assert lm["provider_requests"] == 5
    assert lm["provider_requests_succeeded"] == 2
    assert lm["provider_requests_failed"] == 3
    assert lm["provider_retry_attempts"] == 1
    assert lm["provider_fallbacks"] == 2
    assert lm["tool_invocations"] == 29
    assert lm["tool_retries"] == 1
    assert lm["command_executions"] == 2
    assert lm["commands_passed"] == 1
    assert lm["commands_failed"] == 1
    assert lm["command_retries"] == 1
    assert lm["structured_output_corrections"] == 1
    assert lm["work_item_reexecutions"] == 1
    assert lm["workflow_stage_retries"] == 2
    assert lm["manual_recovery_requests"] == 1
    assert lm["manual_recovery_attempts"] == 1


@pytest.mark.asyncio
async def test_08_legacy_command_events_preserve_shared_command_ids(tmp_path: Path) -> None:
    """8b. Legacy command events with identical command_id across attempts are not dropped, and aborted starts are counted."""
    b = _init_store_bundle(tmp_path)
    bus: WorkflowEventBus = b["bus"]
    wf_id = b["run"].workflow_id
    pid = b["project"].project_id
    # Emit two completed runs sharing command_id='cmd-001' plus one uncompleted started run
    for _idx, (passed, exec_name) in enumerate([(False, "mypy"), (True, "pytest")], start=1):
        bus.emit(workflow_id=wf_id, project_id=pid, stage_id=STAGE_IMPLEMENTATION, work_item_id="wi-1", event_type="developer.command_started", actor_type="dev", actor_id="runner", safe_metadata={"execution_id": "ex-1", "command_id": "cmd-001", "executable": exec_name})
        bus.emit(workflow_id=wf_id, project_id=pid, stage_id=STAGE_IMPLEMENTATION, work_item_id="wi-1", event_type="developer.command_completed", actor_type="dev", actor_id="runner", safe_metadata={"execution_id": "ex-1", "command_id": "cmd-001", "executable": exec_name, "validation_passed": passed, "exit_code": 0 if passed else 1})
    bus.emit(workflow_id=wf_id, project_id=pid, stage_id=STAGE_IMPLEMENTATION, work_item_id="wi-1", event_type="developer.command_started", actor_type="dev", actor_id="runner", safe_metadata={"execution_id": "ex-1", "command_id": "policy-rej", "executable": "python"})

    mon = await _mon_service(b).get_execution_monitor(workflow_id=wf_id)
    lm = mon["lifecycle_metrics"]
    assert lm["command_executions"] == 3
    assert lm["commands_passed"] == 1
    assert lm["commands_failed"] == 1
    assert lm["commands_aborted_or_rejected"] == 1


@pytest.mark.asyncio
async def test_11b_preflight_rejection_not_counted_as_manual_recovery(tmp_path: Path) -> None:
    """11b. Failed preflight manual recovery request does not increment manual_recovery_attempts."""
    settings = StudioSettings(_env_file=None, studio_db_path=tmp_path / "s.db")
    orch = FactoryOrchestrator(settings=settings)
    store = orch.store
    eng = orch.workflow_engine
    proj = store.save_project(Project(project_id="p-pre", name="Pre", workspace_root=str(tmp_path)))
    store.save_workflow_definition(WorkflowDefinition(workflow_definition_id="d", name="D", description="D", stages=[StageDefinition(stage_id="s1", name="S1", sequence=1)]))
    store.create_workflow_bundle(
        WorkflowRun(workflow_id="wf-pre", project_id=proj.project_id, workflow_definition_id="d", status=WorkflowStatus.FAILED),
        [WorkflowStage(workflow_id="wf-pre", stage_id="s1", name="S1", description="S1", sequence=1, status=StageStatus.FAILED, retry_count=3, manual_retry_count=0)],
        [],
    )
    from torq_studio.errors import ApprovalRequiredError

    with pytest.raises(ApprovalRequiredError):
        # Missing confirmed=True fails preflight
        eng.retry_failed_stage("wf-pre", "s1", manual_recovery=True, confirmed=False)
    stage_after = store.get_stages("wf-pre")[0]
    assert stage_after.manual_retry_count == 0
    assert [e for e in store.get_workflow_events("wf-pre") if e.event_type == "stage.manual_recovery_requested"] == []


@pytest.mark.asyncio
async def test_12_and_13_failure_dedup_and_cancellation_metrics(tmp_path: Path) -> None:
    """12-13. Multi-layer failure events do not inflate failures, and cross-layer cancellations deduplicate."""
    b = _init_store_bundle(tmp_path)
    wf_id = b["run"].workflow_id
    pid = b["project"].project_id
    bus: WorkflowEventBus = b["bus"]
    st_impl = b["stages"][1].stage_id
    wi = WorkItem(work_item_id="wi-f", workflow_id=wf_id, stage_id=st_impl, title="Fail", description="f", assigned_agent_id="developer_agent", status=WorkItemStatus.FAILED, execution_id="ex-f")
    b["store"].save_work_item(wi)
    b["store"].record_agent_execution(execution_id="ex-f", workflow_id=wf_id, stage_id=st_impl, work_item_id="wi-f", agent_id="developer_agent", status="failed", started_at=utc_now())
    bus.emit(workflow_id=wf_id, project_id=pid, stage_id=st_impl, work_item_id="wi-f", event_type="stage.failed", actor_type="orch", actor_id="eng", safe_metadata={"execution_id": "ex-f"})
    bus.emit(workflow_id=wf_id, project_id=pid, stage_id=st_impl, work_item_id="wi-f", event_type="workflow.failed", actor_type="orch", actor_id="eng")
    b["store"].record_agent_execution(execution_id="ex-c", workflow_id=wf_id, stage_id=st_impl, work_item_id="wi-c", agent_id="developer_agent", status="cancelled", started_at=utc_now())
    bus.emit(workflow_id=wf_id, project_id=pid, stage_id=st_impl, work_item_id="wi-c", event_type="sequential.worker_cancelled", actor_type="ctrl", actor_id="ctrl", safe_metadata={"execution_id": "ex-c"})

    mon = await _mon_service(b).get_execution_monitor(workflow_id=wf_id)
    lm = mon["lifecycle_metrics"]
    assert lm["failures"] == 1
    assert lm["cancellations"] == 1


@pytest.mark.asyncio
async def test_14_to_16_scheduler_mode_sequential_and_parallel_guarantees(tmp_path: Path) -> None:
    """14-16. Scheduler reports SEQUENTIAL on non-git/sequential runs and PARALLEL when parallel waves run."""
    env = _seed_multi_scope_env(tmp_path)
    svc: ExecutionMonitorService = env["svc"]  # type: ignore[assignment]
    mon_seq = await svc.get_execution_monitor(workflow_id="wf-a")
    assert mon_seq["scheduler_summary"]["scheduler_mode"] == "sequential"
    assert mon_seq["scheduler_summary"]["effective_max_developers"] == 1

    enriched_par, summary_par = ExecutionMonitorService.enrich_batches(
        [
            {"batch_id": "bp1", "stage_id": "implementation", "wave_index": 0, "work_item_ids": ["w1", "w2"], "peak_concurrency": 2, "status": "completed", "started_at": utc_now().isoformat(), "metadata": {"parallel_mode": True}}
        ],
        [],
    )
    assert summary_par["scheduler_mode"] == "parallel"
    assert enriched_par[0]["parallel_mode"] is True


@pytest.mark.asyncio
async def test_17_to_20_queue_filtering_historical_visibility_artifacts_and_unavailable(tmp_path: Path) -> None:
    """17-20. Blocked future stages excluded from queued_tasks, artifacts reconciled (unique vs versions), missing telemetry returns None."""
    env = _seed_multi_scope_env(tmp_path)
    svc: ExecutionMonitorService = env["svc"]  # type: ignore[assignment]
    mon = await svc.get_execution_monitor(workflow_id="wf-a")

    assert mon["counts"]["queued_tasks"] == 0
    assert mon["counts"]["blocked_by_stage_tasks"] == 1
    assert len(mon["work_item_inventory"]) == 3
    art_sum = mon["lifecycle_metrics"]["artifact_summary"]
    assert art_sum["unique_artifacts"] == 1
    assert art_sum["total_versions"] == 2

    # Pre-instrumentation run without budgets telemetry must mark tool_retries as None ('unavailable')
    b = _init_store_bundle(tmp_path / "hist")
    b["store"].record_agent_execution(
        execution_id="ex-legacy",
        workflow_id=b["run"].workflow_id,
        stage_id=b["stages"][1].stage_id,
        work_item_id="wi-leg",
        agent_id="developer_agent",
        status="succeeded",
        started_at=utc_now(),
        tool_calls_used=12,
        timing_breakdown={"total_ms": 100.0},
    )
    mon_leg = await _mon_service(b).get_execution_monitor(workflow_id=b["run"].workflow_id)
    assert mon_leg["lifecycle_metrics"]["tool_invocations"] == 12
    assert mon_leg["lifecycle_metrics"]["tool_retries"] is None
    assert mon_leg["lifecycle_metrics"]["field_availability"]["tool_retries"] == "unavailable"


@pytest.mark.asyncio
async def test_21_and_22_metric_drilldown_time_window_and_api_contract(tmp_path: Path) -> None:
    """21-22. Time-window filtering, drill-downs, and FastAPI router contract match backend totals exactly."""
    env = _seed_multi_scope_env(tmp_path)
    svc: ExecutionMonitorService = env["svc"]  # type: ignore[assignment]

    mon_24h = await svc.get_execution_monitor(scope="all", time_window="24h")
    mon_all = await svc.get_execution_monitor(scope="all", time_window="all")
    assert mon_24h["lifecycle_metrics"]["agent_executions"] == 6
    assert mon_all["lifecycle_metrics"]["agent_executions"] == 9
    assert mon_24h["lifecycle_metrics"]["workflow_stage_retries"] == 0  # No in-window retry_requested events
    assert mon_24h["lifecycle_metrics"]["manual_recovery_attempts"] == 2  # wf-a + wf-c in 24h window
    assert mon_all["lifecycle_metrics"]["manual_recovery_attempts"] == 3  # wf-a + wf-b + wf-c

    dd_cmd = svc.get_metric_drilldown("command_executions", workflow_id="wf-a")
    assert dd_cmd["total"] == 2
    dd_art = svc.get_metric_drilldown("artifacts", workflow_id="wf-a")
    assert dd_art["total"] == 2
    dd_re = svc.get_metric_drilldown("work_item_reexecutions", workflow_id="wf-a")
    assert dd_re["total"] == 1

    # Verify HTTP API endpoint equivalence and static JS absence of duplicated fallback zeros
    settings = StudioSettings(_env_file=None, studio_db_path=tmp_path / "studio.db")
    orch = FactoryOrchestrator(settings=settings)
    wb_svc = StudioWorkbenchService(workspace_root=env["ws1"], orchestrator=orch)
    app = FastAPI()
    app.include_router(create_studio_router(wb_svc))
    client = TestClient(app)

    resp = client.get("/api/studio/execution/monitor", params={"workflow_id": "wf-a", "time_window": "all"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["contract_version"] == METRIC_CONTRACT_VERSION
    assert body["lifecycle_metrics"]["command_executions"] == 2
    assert body["scheduler_summary"]["scheduler_mode"] == "sequential"
    assert set(METRIC_DEFINITIONS.keys()).issuperset({"agent_executions", "command_executions", "manual_recovery_requests", "artifacts"})

    bad = client.get("/api/studio/execution/monitor", params={"time_window": "99y"})
    assert bad.status_code == 422

    # Ensure UI JS no longer synthesizes client-side fallback counts or defaults to 'PARALLEL'
    js_text = (Path(__file__).resolve().parents[2] / "src" / "torq_studio" / "ui" / "static" / "views_factory.js").read_text(encoding="utf-8")
    assert "util.sequential_fallback_active ? 'sequential' : 'parallel'" not in js_text
    assert "wfExecs.filter" not in js_text
    assert "'Unavailable'" in js_text
