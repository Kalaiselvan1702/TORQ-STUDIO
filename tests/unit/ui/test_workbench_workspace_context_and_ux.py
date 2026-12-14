"""Regression tests for TORQ STUDIO Workspace/Project Context Scoping, SSE Binding & UI Shell."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from torq_code.config import Settings
from torq_code.ui.app import create_ui_app
from torq_studio.config import StudioSettings
from torq_studio.orchestration.models import WorkflowStatus
from torq_studio.quality.quality_workflow import compose_full_sdlc_factory


@pytest.fixture
def multi_ws_client(tmp_path: Path):
    """Create TORQ STUDIO app with 3 distinct workspaces and historical failed/active projects."""
    ws_campus = tmp_path / "CAMPUS_WORKSPACE"
    ws_campus.mkdir()
    (ws_campus / "app.py").write_text("print('campus')\n", encoding="utf-8")

    ws_sample = tmp_path / "STUDIO_SAMPLE_TEST"
    ws_sample.mkdir()
    (ws_sample / "calc.py").write_text("def add(a, b): return a + b\n", encoding="utf-8")

    ws_third = tmp_path / "THIRD_WORKSPACE"
    ws_third.mkdir()
    (ws_third / "main.py").write_text("x = 1\n", encoding="utf-8")

    studio_settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path / "studio_data",
        studio_db_path=tmp_path / "studio.db",
    )
    orch = compose_full_sdlc_factory(settings=studio_settings)
    app = create_ui_app(
        workspace_root=str(ws_campus),
        settings=Settings(_env_file=None),
        session_db_path=tmp_path / "sessions.db",
        projects_file=tmp_path / "projects.json",
        studio_db_path=tmp_path / "studio.db",
        studio_settings=studio_settings,
        studio_orchestrator=orch,
    )
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})
    return client, orch, ws_campus, ws_sample, ws_third


def test_workspace_switch_scoping_and_historical_isolation(multi_ws_client) -> None:
    """Verify workspace switch prevents unrelated/historical projects from leaking into active views."""
    client, orch, ws_campus, ws_sample, ws_third = multi_ws_client

    # 1. Seed two projects in CAMPUS_WORKSPACE (including one historical failed workflow)
    p1 = client.post(
        "/api/studio/projects",
        json={
            "project_name": "Campus Event & Club Manager",
            "project_description": "Manage campus events and student clubs.",
            "workspace_root": str(ws_campus),
        },
    )
    assert p1.status_code == 201
    p1_id = p1.json()["project"]["project_id"]
    wf1_id = p1.json()["workflow"]["workflow_id"]

    # Mark wf1 failed to verify historical failures do not taint a different workspace
    run1 = orch.store.get_workflow_run(wf1_id)
    assert run1 is not None
    run1.status = WorkflowStatus.FAILED
    run1.failure_reason = "Simulated historical failure"
    orch.store.update_workflow_run(run1)

    p2 = client.post(
        "/api/studio/projects",
        json={
            "project_name": "Campus Event & Club Manager Retest",
            "project_description": "Retest campus event scheduling flow.",
            "workspace_root": str(ws_campus),
        },
    )
    assert p2.status_code == 201

    # Seed an artifact & event in Campus workspace
    orch.artifact_store.create_artifact(
        project_id=p1_id,
        workflow_id=wf1_id,
        stage_id="requirements_analysis",
        artifact_type="requirements_specification",
        producer_agent_id="requirements_analyst",
        content='{"ok": true}',
    )
    orch.event_bus.emit(
        workflow_id=wf1_id,
        project_id=p1_id,
        stage_id="requirements_analysis",
        event_type="workflow.failed",
        actor_type="system",
        actor_id="engine",
        message="Campus historical failure event",
    )

    # Active workspace CAMPUS_WORKSPACE sees both campus projects and the failed run
    proj_campus = client.get("/api/studio/projects?scope=active").json()
    assert proj_campus["active_workspace_project_count"] == 2
    assert proj_campus["historical_project_count"] == 0
    assert len(proj_campus["projects"]) == 2
    assert all(p["belongs_to_active_workspace"] is True for p in proj_campus["projects"])

    # 2. Switch workspace via /api/workspace/switch to STUDIO_SAMPLE_TEST (empty of Studio projects)
    sw_res = client.post("/api/workspace/switch", json={"path": str(ws_sample)})
    assert sw_res.status_code == 200
    assert Path(sw_res.json()["workspace_root"]).resolve() == ws_sample.resolve()

    # Studio active workspace must now be STUDIO_SAMPLE_TEST
    active_res = client.get("/api/studio/workspaces/active")
    assert active_res.status_code == 200
    assert Path(active_res.json()["workspace_root"]).resolve() == ws_sample.resolve()
    assert active_res.json()["workspace_name"] == "STUDIO_SAMPLE_TEST"

    # Active-scoped projects must be EMPTY; Campus projects must only appear in historical scope!
    proj_active = client.get("/api/studio/projects?scope=active").json()
    assert proj_active["projects"] == []
    assert proj_active["active_workspace_project_count"] == 0
    assert proj_active["historical_project_count"] == 2

    proj_hist = client.get("/api/studio/projects?scope=historical").json()
    assert len(proj_hist["projects"]) == 2
    assert all(p["belongs_to_active_workspace"] is False for p in proj_hist["projects"])

    # Overview, Workflows, Approvals, Artifacts, Monitor, Events, Search must be cleanly isolated
    ov_sample = client.get("/api/studio/overview?scope=active").json()
    assert ov_sample["metrics"]["total_projects"] == 0
    assert ov_sample["metrics"]["total_workflows"] == 0
    assert ov_sample["metrics"]["failed_or_blocked_workflows"] == 0
    assert ov_sample["historical_metrics"]["other_workspace_projects"] == 2
    assert ov_sample["recent_projects"] == []
    assert ov_sample["recent_workflows"] == []

    assert client.get("/api/studio/workflows?scope=active").json()["workflows"] == []
    assert client.get("/api/studio/approvals?scope=active").json()["approvals"] == []
    assert client.get("/api/studio/artifacts?scope=active").json()["artifacts"] == []
    assert client.get("/api/studio/events?scope=active").json()["events"] == []
    assert client.get("/api/studio/search?scope=active&q=Campus").json()["projects"] == []
    assert client.get("/api/studio/execution/monitor?scope=active").json()["counts"]["completed_tasks"] == 0

    # Detail endpoints explicitly flag cross-workspace membership
    det_p1 = client.get(f"/api/studio/projects/{p1_id}").json()
    assert det_p1["belongs_to_active_workspace"] is False
    det_wf1 = client.get(f"/api/studio/workflows/{wf1_id}").json()
    assert det_wf1["belongs_to_active_workspace"] is False

    # 3. Create a project inside STUDIO_SAMPLE_TEST -> only it appears in active scope
    p_sample = client.post(
        "/api/studio/projects",
        json={
            "project_name": "Sample Calc Feature",
            "project_description": "Add power function and tests to Sample Calc.",
            "workspace_root": str(ws_sample),
        },
    )
    assert p_sample.status_code == 201
    sample_pid = p_sample.json()["project"]["project_id"]
    sample_wfid = p_sample.json()["workflow"]["workflow_id"]

    proj_sample_active = client.get("/api/studio/projects?scope=active").json()
    assert [p["project_id"] for p in proj_sample_active["projects"]] == [sample_pid]

    # 4. Switch via /api/studio/workspaces/switch to THIRD_WORKSPACE -> empty again, records preserved
    sw3 = client.post("/api/studio/workspaces/switch", json={"path": str(ws_third)})
    assert sw3.status_code == 200
    assert Path(sw3.json()["workspace_root"]).resolve() == ws_third.resolve()

    proj_third = client.get("/api/studio/projects?scope=active").json()
    assert proj_third["projects"] == []
    assert proj_third["historical_project_count"] == 3

    # Switch back to STUDIO_SAMPLE_TEST -> Sample Calc Feature is restored cleanly
    sw_back = client.post("/api/studio/workspaces/switch", json={"path": str(ws_sample)})
    assert sw_back.status_code == 200
    assert [p["project_id"] for p in client.get("/api/studio/projects?scope=active").json()["projects"]] == [
        sample_pid
    ]
    assert client.get(f"/api/studio/workflows/{sample_wfid}").json()["belongs_to_active_workspace"] is True


def test_sse_stream_workspace_scoping_and_intro_branding_markup(multi_ws_client) -> None:
    """Verify SSE stream filters by workspace_root and index.html includes TORQ intro & shell."""
    client, orch, ws_campus, ws_sample, _ws_third = multi_ws_client

    p1 = client.post(
        "/api/studio/projects",
        json={
            "project_name": "Campus SSE",
            "project_description": "Verify SSE workspace isolation.",
            "workspace_root": str(ws_campus),
        },
    ).json()
    wf_campus = p1["workflow"]["workflow_id"]
    orch.event_bus.emit(
        workflow_id=wf_campus,
        project_id=p1["project"]["project_id"],
        stage_id="requirements_analysis",
        event_type="workflow.created",
        actor_type="user",
        actor_id="user",
        message="Campus only SSE event",
    )

    p2 = client.post(
        "/api/studio/projects",
        json={
            "project_name": "Sample SSE",
            "project_description": "Verify Sample SSE stream.",
            "workspace_root": str(ws_sample),
        },
    ).json()
    wf_sample = p2["workflow"]["workflow_id"]
    orch.event_bus.emit(
        workflow_id=wf_sample,
        project_id=p2["project"]["project_id"],
        stage_id="requirements_analysis",
        event_type="workflow.created",
        actor_type="user",
        actor_id="user",
        message="Sample only SSE event",
    )

    # Test service stream catch-up yields only sample events when workspace_root=ws_sample
    import asyncio

    async def _collect_sample_catchup() -> list[str]:
        gen = client.app.state.studio_service.stream_events(workspace_root=str(ws_sample))
        frames: list[str] = []
        for _ in range(5):
            try:
                chunk = await asyncio.wait_for(gen.__anext__(), timeout=0.2)
                frames.append(chunk)
            except (TimeoutError, StopAsyncIteration):
                break
        await gen.aclose()
        return frames

    frames = asyncio.run(_collect_sample_catchup())
    joined = "\n".join(frames)
    assert wf_sample in joined
    assert wf_campus not in joined

    # Verify index.html contains branded intro overlay + established TORQ logo colors + header pills
    html = client.get("/").text
    assert "torq-intro-overlay" in html
    assert "torq-intro-skip-btn" in html
    assert "Agentic Software Factory" in html
    assert "#A855F7" in html
    assert "#38BDF8" in html
    assert "wb-header-proj-pill" in html
    assert "torq-no-square-mask" in html
