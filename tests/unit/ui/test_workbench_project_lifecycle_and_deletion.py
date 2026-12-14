"""Regression tests for TORQ STUDIO safe project rename, archive, restore & permanent deletion."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from torq_code.config import Settings
from torq_code.ui.app import create_ui_app
from torq_studio.config import StudioSettings
from torq_studio.orchestration.models import ProjectStatus, WorkflowStatus
from torq_studio.quality.quality_workflow import compose_full_sdlc_factory


@pytest.fixture
def lifecycle_app(tmp_path: Path):
    """Build isolated TORQ STUDIO instance with two authorized workspaces and sample projects."""
    ws_a = tmp_path / "WORKSPACE_ALPHA"
    ws_a.mkdir()
    (ws_a / "main.py").write_text("print('alpha')\n", encoding="utf-8")

    ws_b = tmp_path / "WORKSPACE_BETA"
    ws_b.mkdir()
    (ws_b / "beta.py").write_text("print('beta')\n", encoding="utf-8")

    studio_settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path / "studio_data",
        studio_db_path=tmp_path / "studio.db",
    )
    orch = compose_full_sdlc_factory(settings=studio_settings)
    app = create_ui_app(
        workspace_root=str(ws_a),
        settings=Settings(_env_file=None),
        session_db_path=tmp_path / "sessions.db",
        projects_file=tmp_path / "projects.json",
        studio_db_path=tmp_path / "studio.db",
        studio_settings=studio_settings,
        studio_orchestrator=orch,
    )
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})
    return client, orch, ws_a, ws_b


def _create_project(client: TestClient, name: str, ws: Path) -> tuple[str, str]:
    resp = client.post(
        "/api/studio/projects",
        json={
            "project_name": name,
            "project_description": f"Automated SDLC project specification for {name}.",
            "workspace_root": str(ws),
        },
    )
    assert resp.status_code == 201, resp.text
    payload = resp.json()
    return payload["project"]["project_id"], payload["workflow"]["workflow_id"]


def test_rename_archive_and_restore_project_preserves_records_and_files(lifecycle_app) -> None:
    """Archiving (soft delete) hides from active filter cleanly, preserves artifacts/files, and restores."""
    client, orch, ws_a, _ = lifecycle_app
    pid, wid = _create_project(client, "Inventory Tracker", ws_a)

    # Rename safely
    ren = client.patch(
        f"/api/studio/projects/{pid}",
        json={"name": "Inventory Tracker v2", "expected_workspace_root": str(ws_a)},
    )
    assert ren.status_code == 200
    assert ren.json()["project"]["name"] == "Inventory Tracker v2"

    # Deletion preview confirms no blockers
    prev = client.get(
        f"/api/studio/projects/{pid}/deletion-preview",
        params={"expected_workspace_root": str(ws_a)},
    )
    assert prev.status_code == 200
    assert prev.json()["can_archive"] is True
    assert prev.json()["can_permanently_delete"] is True
    assert prev.json()["counts"]["workflow_count"] == 1

    # Soft delete (default mode='archive' on DELETE)
    arch = client.delete(
        f"/api/studio/projects/{pid}",
        params={"expected_workspace_root": str(ws_a)},
    )
    assert arch.status_code == 200
    assert arch.json()["status"] == "archived"
    assert arch.json()["workspace_files_preserved"] is True
    assert (ws_a / "main.py").exists()

    # Active filter excludes archived, Archived filter includes it
    active_list = client.get("/api/studio/projects", params={"scope": "active", "status": "active"}).json()
    assert all(p["project_id"] != pid for p in active_list["projects"])
    assert active_list["archived_project_count"] == 1

    archived_list = client.get("/api/studio/projects", params={"scope": "active", "status": "archived"}).json()
    assert [p["project_id"] for p in archived_list["projects"]] == [pid]

    # Workflow still intact in DB
    assert orch.store.get_workflow_run(wid) is not None

    # Restore back to ACTIVE
    rest = client.post(
        f"/api/studio/projects/{pid}/restore",
        json={"expected_workspace_root": str(ws_a)},
    )
    assert rest.status_code == 200
    assert rest.json()["project"]["status"] == ProjectStatus.ACTIVE.value


def test_block_deletion_when_project_has_active_workflow_or_lease(lifecycle_app) -> None:
    """Deletion/archival must reject cleanly with HTTP 409 when active execution, lease, or worktree exists."""
    client, orch, ws_a, _ = lifecycle_app
    pid, wid = _create_project(client, "Active Pipeline Project", ws_a)

    # Mark workflow RUNNING
    run = orch.store.get_workflow_run(wid)
    assert run is not None
    run.status = WorkflowStatus.RUNNING
    orch.store.update_workflow_run(run)

    prev = client.get(f"/api/studio/projects/{pid}/deletion-preview").json()
    assert prev["blocked"] is True
    assert prev["can_archive"] is False
    assert prev["can_permanently_delete"] is False
    assert any("active/in-progress workflow" in r for r in prev["blocker_reasons"])

    # Archive attempt blocked with 409
    r_arch = client.post(
        f"/api/studio/projects/{pid}/archive",
        json={"expected_workspace_root": str(ws_a)},
    )
    assert r_arch.status_code == 409

    # Permanent DELETE blocked with 409
    r_del = client.request(
        "DELETE",
        f"/api/studio/projects/{pid}",
        json={
            "mode": "permanent",
            "expected_workspace_root": str(ws_a),
            "confirm_project_name": "Active Pipeline Project",
        },
    )
    assert r_del.status_code == 409
    assert orch.store.get_project(pid) is not None


def test_permanent_delete_with_artifacts_and_historical_workflows_isolates_sibling_projects(lifecycle_app) -> None:
    """Permanent delete removes strictly project-owned DB records while keeping siblings, audit log, and disk files."""
    client, orch, ws_a, ws_b = lifecycle_app
    pid_del, wid_del = _create_project(client, "Disposable App", ws_a)
    pid_keep, wid_keep = _create_project(client, "Sibling Project", ws_a)
    pid_beta, wid_beta = _create_project(client, "Beta Project", ws_b)

    # Mark Disposable workflow COMPLETED and attach an immutable artifact
    r_del_obj = orch.store.get_workflow_run(wid_del)
    assert r_del_obj is not None
    r_del_obj.status = WorkflowStatus.COMPLETED
    orch.store.update_workflow_run(r_del_obj)
    art = orch.artifact_store.create_artifact(
        project_id=pid_del,
        workflow_id=wid_del,
        stage_id="requirements_analysis",
        artifact_type="requirements_spec",
        producer_agent_id="requirements_analyst",
        content='{"title":"Disposable"}',
    )

    # Also attach artifact to Sibling Project to verify isolation
    art_keep = orch.artifact_store.create_artifact(
        project_id=pid_keep,
        workflow_id=wid_keep,
        stage_id="requirements_analysis",
        artifact_type="requirements_spec",
        producer_agent_id="requirements_analyst",
        content='{"title":"Keep Me"}',
    )

    # Missing/wrong confirmation name rejected cleanly (422)
    bad_confirm = client.request(
        "DELETE",
        f"/api/studio/projects/{pid_del}",
        json={"mode": "permanent", "expected_workspace_root": str(ws_a), "confirm_project_name": "Wrong"},
    )
    assert bad_confirm.status_code == 422

    # Wrong workspace ownership rejected cleanly (403)
    wrong_ws = client.request(
        "DELETE",
        f"/api/studio/projects/{pid_del}",
        json={"mode": "permanent", "expected_workspace_root": str(ws_b), "confirm_project_name": "Disposable App"},
    )
    assert wrong_ws.status_code == 403
    assert orch.store.get_project(pid_del) is not None

    # Valid permanent deletion
    res = client.request(
        "DELETE",
        f"/api/studio/projects/{pid_del}",
        json={"mode": "permanent", "expected_workspace_root": str(ws_a), "confirm_project_name": "Disposable App"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "deleted"
    assert body["idempotent"] is False
    assert body["workspace_files_preserved"] is True

    # Project, workflow & artifact of deleted project are removed
    assert orch.store.get_project(pid_del) is None
    assert orch.store.get_workflow_run(wid_del) is None
    assert orch.artifact_store.get_artifact(art.artifact_id) is None

    # Immutable audit log preserves deletion event
    audits = orch.store.list_project_lifecycle_audit(project_id=pid_del)
    assert any(a["action"] == "permanent_delete" and a["project_name"] == "Disposable App" for a in audits)

    # Duplicate permanent deletion request returns idempotent success
    dup = client.request(
        "DELETE",
        f"/api/studio/projects/{pid_del}",
        json={"mode": "permanent", "expected_workspace_root": str(ws_a), "confirm_project_name": "Disposable App"},
    )
    assert dup.status_code == 200
    assert dup.json()["idempotent"] is True

    # Sibling, cross-workspace project, and disk files completely untouched!
    assert orch.store.get_project(pid_keep) is not None
    assert orch.artifact_store.get_artifact(art_keep.artifact_id) is not None
    assert orch.store.get_project(pid_beta) is not None
    assert (ws_a / "main.py").exists()


def test_permanent_delete_transactional_rollback_and_path_traversal_guard(lifecycle_app) -> None:
    """Interrupted permanent deletion rolls back DB atomically; unsafe project_id rejected."""
    client, orch, ws_a, _ = lifecycle_app
    pid, wid = _create_project(client, "Rollback Guard Project", ws_a)
    art = orch.artifact_store.create_artifact(
        project_id=pid,
        workflow_id=wid,
        stage_id="requirements_analysis",
        artifact_type="requirements_spec",
        producer_agent_id="requirements_analyst",
        content='{"title":"Safe"}',
    )

    def _boom() -> None:
        raise RuntimeError("Simulated mid-transaction I/O interruption")

    with pytest.raises(RuntimeError, match="interruption"):
        orch.store.delete_project_permanently_tx(pid, actor_id="user", pre_delete_hook=_boom)

    # Every record must still exist identically after rollback
    assert orch.store.get_project(pid) is not None
    assert orch.store.get_workflow_run(wid) is not None
    assert orch.artifact_store.get_artifact(art.artifact_id) is not None

    # Path traversal identifier blocked
    bad_id = client.delete("/api/studio/projects/..%2F..%2Fetc")
    assert bad_id.status_code in (400, 404)
