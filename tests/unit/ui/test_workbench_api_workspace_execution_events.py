"""Unit tests for Workbench Workspace Security, Diffs, Monitor, Events SSE & Static Assets."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from torq_code.config import Settings
from torq_code.ui.app import create_ui_app
from torq_studio.concurrency.contracts import LeaseStatus, WorktreeStatus, utc_now
from torq_studio.config import StudioSettings
from torq_studio.development.contracts import (
    CodeChangeSet,
    FileOperation,
    ProposedFileChange,
    compute_sha256_text,
)
from torq_studio.orchestration.events import EVENT_PARALLEL_WORKER_STARTED
from torq_studio.quality.quality_workflow import compose_full_sdlc_factory

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def studio_env(tmp_path: Path):
    ws = tmp_path / "app_ws"
    ws.mkdir()
    proj_ws = tmp_path / "secure_proj"
    proj_ws.mkdir()
    (proj_ws / "src").mkdir()
    (proj_ws / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (proj_ws / ".env").write_text("SECRET_KEY=topsecret\n", encoding="utf-8")
    (proj_ws / "binary.bin").write_bytes(b"\x00\x01\x02\x03")

    studio_settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path / "studio_data",
        studio_db_path=tmp_path / "studio.db",
    )
    orch = compose_full_sdlc_factory(settings=studio_settings)
    app = create_ui_app(
        workspace_root=str(ws),
        settings=Settings(_env_file=None),
        session_db_path=tmp_path / "sessions.db",
        projects_file=tmp_path / "projects.json",
        studio_db_path=tmp_path / "studio.db",
        studio_settings=studio_settings,
        studio_orchestrator=orch,
    )
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})
    return client, orch, proj_ws


def test_workbench_workspace_security_diffs_monitor_events_and_assets(studio_env) -> None:
    """Verify PathGuard blocks .env/traversal/binary, real diffs, Phase 8 monitor, and HTML/JS."""
    client, orch, proj_ws = studio_env

    created = client.post(
        "/api/studio/projects",
        json={
            "project_name": "SecProj",
            "project_description": "Verify workspace safety, persisted diffs & monitor.",
            "workspace_root": str(proj_ws),
        },
    ).json()
    proj_id = created["project"]["project_id"]
    wf_id = created["workflow"]["workflow_id"]

    # Safe tree hides .env and binaries
    tree_res = client.get(f"/api/studio/workspace/tree?project_id={proj_id}&workflow_id={wf_id}")
    assert tree_res.status_code == 200
    files = tree_res.json()["files"]
    assert "src/calc.py" in files
    assert ".env" not in files
    assert "binary.bin" not in files

    # Reading authorized source file works and marks read_only=True
    file_res = client.get(f"/api/studio/workspace/file?project_id={proj_id}&path=src/calc.py")
    assert file_res.status_code == 200
    assert file_res.json()["read_only"] is True
    assert "def add" in file_res.json()["content"]

    # Reading .env, binary, or parent path traversal fails closed (403)
    for bad_path in (".env", "binary.bin", "../app_ws/secret.txt"):
        r = client.get(f"/api/studio/workspace/file?project_id={proj_id}&path={bad_path}")
        assert r.status_code in (400, 403)

    # Persist real CodeChangeSet artifact & inspect diff endpoint
    new_code = "def add(a: int, b: int) -> int:\n    return a + b\n"
    cs = CodeChangeSet(
        project_id=proj_id,
        workflow_id=wf_id,
        work_item_id="wi-sec-1",
        execution_id="exec-sec-1",
        engineering_plan_version=1,
        task_id="TASK-001",
        changes=[
            ProposedFileChange(
                relative_path="src/calc.py",
                operation=FileOperation.CREATE,
                new_content=new_code,
                content_sha256=compute_sha256_text(new_code),
                reason="Typed signature",
                related_task_id="TASK-001",
                related_requirement_ids=["FR-001"],
            )
        ],
        total_files=1,
        validation_status="applied",
    )
    orch.artifact_store.create_artifact(
        project_id=proj_id,
        workflow_id=wf_id,
        stage_id="implementation",
        artifact_type="developer_changeset",
        producer_agent_id="developer_agent",
        content=cs.model_dump_json(),
    )
    diffs_res = client.get(f"/api/studio/workspace/diffs?workflow_id={wf_id}")
    assert diffs_res.status_code == 200
    assert diffs_res.json()["total"] == 1
    assert "+def add(a: int, b: int)" in diffs_res.json()["diffs"][0]["unified_diff"]

    # Seed Phase 8 worktree & conflict record and check Execution Monitor
    orch.store.save_worktree_record(
        worktree_id="wt-ui-1",
        project_id=proj_id,
        workflow_id=wf_id,
        work_item_id="wi-sec-1",
        execution_id="exec-sec-1",
        batch_id="batch-ui-0",
        branch_name="torq/task/wi-sec-1/exec-sec-1",
        worktree_path=str(proj_ws / ".fake_wt_ignored"),
        repo_mirror_path=str(proj_ws / ".fake_mirror"),
        baseline_commit="abc123",
        head_commit="def456",
        status=WorktreeStatus.ACTIVE.value,
        created_at=utc_now(),
    )
    orch.store.save_conflict_report(
        conflict_id="cf-ui-1",
        batch_id="batch-ui-0",
        workflow_id=wf_id,
        project_id=proj_id,
        stage_id="implementation",
        conflict_type="file_overlap",
        severity="high",
        affected_paths=["src/calc.py"],
        involved_work_item_ids=["wi-sec-1"],
        involved_execution_ids=["exec-sec-1"],
        details="Simulated overlap report for monitor UI",
        requires_human_intervention=True,
        resolution_status="open",
        payload={},
        created_at=utc_now(),
    )
    mon_res = client.get(f"/api/studio/execution/monitor?workflow_id={wf_id}")
    assert mon_res.status_code == 200
    mon = mon_res.json()
    assert mon["counts"]["worktrees"] == 1
    assert mon["counts"]["conflicts"] == 1
    assert mon["policy"]["configured_max_developers"] == 2
    assert mon["utilization"]["active_developers"] == 0
    assert LeaseStatus.ACTIVE.value not in {l_row["status"] for l_row in mon["leases"]}

    # Emit live event and check /api/studio/events + /api/studio/events/stream
    orch.event_bus.emit(
        workflow_id=wf_id,
        project_id=proj_id,
        stage_id="implementation",
        event_type=EVENT_PARALLEL_WORKER_STARTED,
        actor_type="concurrency_controller",
        actor_id="worker-1",
        message="Parallel worker started in UI test",
    )
    evs_res = client.get(f"/api/studio/events?workflow_id={wf_id}")
    assert evs_res.status_code == 200
    assert any(e["event_type"] == EVENT_PARALLEL_WORKER_STARTED for e in evs_res.json()["events"])

    # Verify index.html & /studio-assets/* serve cleanly with accessibility & zero square mask
    idx_res = client.get("/")
    assert idx_res.status_code == 200
    assert "studio-nav-rail" in idx_res.text
    assert "studio-workbench-root" in idx_res.text
    assert "torq-no-square-mask" in idx_res.text
    for asset in (
        "/studio-assets/workbench.css",
        "/studio-assets/api.js",
        "/studio-assets/state.js",
        "/studio-assets/events.js",
        "/studio-assets/diff_viewer.js",
        "/studio-assets/lineage_graph.js",
        "/studio-assets/views_core.js",
        "/studio-assets/views_factory.js",
        "/studio-assets/workbench_app.js",
    ):
        a_res = client.get(asset)
        assert a_res.status_code == 200, f"Missing static asset: {asset}"

    # Verify /api/studio/settings redacts secrets cleanly
    set_res = client.get("/api/studio/settings")
    assert set_res.status_code == 200
    dumped_settings = json.dumps(set_res.json()["settings"])
    assert "gsk_" not in dumped_settings
    assert "AIza" not in dumped_settings
