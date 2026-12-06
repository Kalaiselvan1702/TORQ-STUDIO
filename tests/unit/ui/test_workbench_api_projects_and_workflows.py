"""Unit tests for TORQ STUDIO Workbench Overview, Projects, Workflows & Search APIs."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from torq_code.config import Settings
from torq_code.ui.app import create_ui_app
from torq_studio.config import StudioSettings
from torq_studio.quality.quality_workflow import compose_full_sdlc_factory
from torq_studio.workflows.contracts import FULL_SDLC_WORKFLOW_ID


@pytest.fixture
def studio_client(tmp_path: Path) -> TestClient:
    """Create isolated TORQ STUDIO FastAPI TestClient backed by temp studio.db."""
    app_ws = tmp_path / "active_ws"
    app_ws.mkdir()
    (app_ws / "main.py").write_text("print('workbench')\n", encoding="utf-8")

    proj_ws = tmp_path / "project_alpha"
    proj_ws.mkdir()
    (proj_ws / "app.py").write_text("VALUE = 1\n", encoding="utf-8")

    studio_settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path / "studio_data",
        studio_db_path=tmp_path / "studio.db",
    )
    orch = compose_full_sdlc_factory(settings=studio_settings)
    app = create_ui_app(
        workspace_root=str(app_ws),
        settings=Settings(_env_file=None),
        session_db_path=tmp_path / "sessions.db",
        projects_file=tmp_path / "projects.json",
        studio_db_path=tmp_path / "studio.db",
        studio_settings=studio_settings,
        studio_orchestrator=orch,
    )
    return TestClient(app, headers={"X-TORQ-Token": app.state.api_token})


def test_workbench_overview_projects_workflows_and_security(
    studio_client: TestClient, tmp_path: Path
) -> None:
    """Verify Overview KPIs, Project/Workflow creation, PathGuard blocking, and Search."""
    # Unauthenticated /api/studio read is blocked fail-closed
    unauth = TestClient(studio_client.app).get("/api/studio/overview")
    assert unauth.status_code == 401

    ov0 = studio_client.get("/api/studio/overview")
    assert ov0.status_code == 200
    ov0_data = ov0.json()
    assert ov0_data["metrics"]["registered_agents"] == 8
    assert ov0_data["metrics"]["active_agents"] == 0
    assert ov0_data["resources"]["configured_max_developers"] == 2
    assert ov0_data["resources"]["observed_active_developers"] == 0

    # Workspace roots endpoint enumerates safe workspace without opening host traversal
    roots_res = studio_client.get("/api/studio/workspaces/roots")
    assert roots_res.status_code == 200
    assert "candidates" in roots_res.json()

    # Creating project pointing at TORQ STUDIO self-repo root must fail closed
    repo_root = Path(__file__).resolve().parents[3]
    bad_self = studio_client.post(
        "/api/studio/projects",
        json={
            "project_name": "BadSelf",
            "project_description": "Should fail closed on self repo.",
            "workspace_root": str(repo_root),
        },
    )
    assert bad_self.status_code in (400, 403, 422)

    # Create valid isolated project + canonical full_sdlc_v1 workflow
    proj_ws = tmp_path / "project_alpha"
    create_res = studio_client.post(
        "/api/studio/projects",
        json={
            "project_name": "Alpha Service",
            "project_description": "Build Alpha CLI and tests with pytest verification.",
            "workspace_root": str(proj_ws),
            "technical_constraints": ["Python 3.12", "pytest"],
            "idempotency_key": "alpha-init-1",
            "auto_start": False,
        },
    )
    assert create_res.status_code == 201
    created = create_res.json()
    proj_id = created["project"]["project_id"]
    wf_id = created["workflow"]["workflow_id"]
    assert created["workflow"]["workflow_definition_id"] == FULL_SDLC_WORKFLOW_ID
    assert created["detail"]["permitted_actions"]["start"] is True
    assert created["detail"]["permitted_actions"]["pause"] is False

    # Project listing, detail, stage inspection, and search
    list_res = studio_client.get("/api/studio/projects?q=Alpha")
    assert list_res.status_code == 200
    assert any(p["project_id"] == proj_id for p in list_res.json()["projects"])

    proj_detail = studio_client.get(f"/api/studio/projects/{proj_id}")
    assert proj_detail.status_code == 200
    assert proj_detail.json()["workflow_count"] == 1

    stage_res = studio_client.get(
        f"/api/studio/workflows/{wf_id}/stages/requirements_analysis"
    )
    assert stage_res.status_code == 200
    assert stage_res.json()["assigned_agent_id"] == "requirements_analyst"

    search_res = studio_client.get("/api/studio/search?q=Alpha")
    assert search_res.status_code == 200
    assert any(p["project_id"] == proj_id for p in search_res.json()["projects"])

    # Invalid pause transition returns 409 conflict cleanly
    bad_pause = studio_client.post(f"/api/studio/workflows/{wf_id}/pause", json={})
    assert bad_pause.status_code == 409

    # Cancel cleans up cleanly
    cancel_res = studio_client.post(
        f"/api/studio/workflows/{wf_id}/cancel",
        json={"reason": "cancelled in test"},
    )
    assert cancel_res.status_code == 200
    assert cancel_res.json()["workflow"]["status"] == "cancelled"
