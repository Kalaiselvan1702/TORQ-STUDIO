"""Unit tests for TORQ STUDIO Agents Registry, Approvals & Artifacts Workbench APIs."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from torq_code.config import Settings
from torq_code.ui.app import create_ui_app
from torq_studio.config import StudioSettings
from torq_studio.quality.quality_workflow import compose_full_sdlc_factory

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def studio_env(tmp_path: Path):
    ws = tmp_path / "app_ws"
    ws.mkdir()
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
    return client, orch, tmp_path


def test_workbench_agents_approvals_stale_guard_and_artifacts(studio_env) -> None:
    """Verify all 8 specialists, safe metadata, stale-version guard & artifact versions."""
    client, orch, tmp_path = studio_env

    # 1. All 8 production specialists must appear with zero secret/prompt leaks
    agents_res = client.get("/api/studio/agents")
    assert agents_res.status_code == 200
    agents = agents_res.json()["agents"]
    assert len(agents) == 8
    ids = {a["agent_id"] for a in agents}
    assert ids == {
        "requirements_analyst",
        "solution_architect",
        "engineering_planner",
        "developer_agent",
        "code_reviewer",
        "qa_test_engineer",
        "debugger_agent",
        "documentation_agent",
    }
    raw_dump = json.dumps(agents)
    assert "system_instructions" not in raw_dump
    assert "api_key" not in raw_dump.lower()

    # Toggle enable/disable through registry API
    dis_res = client.post("/api/studio/agents/debugger_agent/toggle", json={"enabled": False})
    assert dis_res.status_code == 200
    assert dis_res.json()["enabled"] is False
    en_res = client.post("/api/studio/agents/debugger_agent/toggle", json={"enabled": True})
    assert en_res.status_code == 200
    assert en_res.json()["enabled"] is True

    # 2. Seed a project/workflow + versioned artifact + pending approval gate
    proj_ws = tmp_path / "target_proj"
    proj_ws.mkdir()
    created = client.post(
        "/api/studio/projects",
        json={
            "project_name": "GateProj",
            "project_description": "Verify approval version checks and artifact revisions.",
            "workspace_root": str(proj_ws),
        },
    ).json()
    wf_id = created["workflow"]["workflow_id"]
    proj_id = created["project"]["project_id"]

    env_v1 = orch.artifact_store.create_artifact(
        project_id=proj_id,
        workflow_id=wf_id,
        stage_id="requirements_analysis",
        artifact_type="requirements_specification",
        producer_agent_id="requirements_analyst",
        content=json.dumps({"project_name": "GateProj", "v": 1}),
    )
    env_v2 = orch.artifact_store.create_revision(
        env_v1.artifact_id,
        producer_agent_id="requirements_analyst",
        content=json.dumps({"project_name": "GateProj", "v": 2}),
    )
    apr = orch.approval_manager.create_approval_request(
        workflow_id=wf_id,
        stage_id="requirements_analysis",
        artifact_id=env_v2.artifact_id,
        artifact_version=2,
    )

    # Artifact catalog & version history retrieval
    art_list = client.get(f"/api/studio/artifacts?workflow_id={wf_id}")
    assert art_list.status_code == 200
    assert art_list.json()["total"] >= 2

    art_det = client.get(f"/api/studio/artifacts/{env_v2.artifact_id}?version=1")
    assert art_det.status_code == 200
    assert art_det.json()["is_latest"] is False
    assert len(art_det.json()["version_history"]) == 2

    # Stale artifact version must be rejected (409)
    stale_try = client.post(
        f"/api/studio/approvals/{apr.approval_id}/approve",
        json={
            "expected_artifact_id": env_v2.artifact_id,
            "expected_artifact_version": 1,
        },
    )
    assert stale_try.status_code == 409

    # Request changes without written feedback must fail (409)
    no_fb = client.post(
        f"/api/studio/approvals/{apr.approval_id}/request-changes",
        json={"feedback": "   "},
    )
    assert no_fb.status_code == 409

    # Valid approval succeeds
    ok_res = client.post(
        f"/api/studio/approvals/{apr.approval_id}/approve",
        json={
            "feedback": "Looks solid",
            "expected_artifact_id": env_v2.artifact_id,
            "expected_artifact_version": 2,
        },
    )
    assert ok_res.status_code == 200
    assert ok_res.json()["approval"]["status"] == "approved"

    # Re-deciding same gate fails closed (409)
    dup_res = client.post(f"/api/studio/approvals/{apr.approval_id}/reject", json={})
    assert dup_res.status_code == 409
