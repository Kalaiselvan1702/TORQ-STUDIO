"""Regression tests for Milestones 5-8 hardening (AUD-19, Docker flags, Events, Checkpoints, UI telemetry)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from torq_code.agent.checkpoint import RunCheckpointManager
from torq_code.agent.controller import AgentController, determine_adaptive_budget
from torq_code.agent.constraints import TaskConstraints
from torq_code.agent.events import RunEventBroadcaster
from torq_code.agent.memory import ExecutionMode
from torq_code.agent.state import RunPhase, RunState
from torq_code.config import Settings
from torq_code.execution.contracts import SandboxJobRequest
from torq_code.execution.docker_manager import DockerHealthManager
from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.tools.registry import create_default_registry
from torq_code.ui.app import create_ui_app
from torq_code.workspace.snapshot import WorkspaceSnapshotManager
from torq_code.workspace.watcher import WorkspaceWatcher


@pytest.mark.asyncio
async def test_checkpoint_preserves_repair_attempts_and_events(tmp_path: Path) -> None:
    """Checkpoint save/resume restores repair_attempts and ledger events accurately."""
    st = RunState(run_id="run-cp-full", task="Fix module", workspace_root=str(tmp_path), repair_attempts=2)
    st.set_phase(RunPhase.ACTING)
    RunCheckpointManager.save_checkpoint(str(tmp_path), st, "sess-1")
    loaded = RunCheckpointManager.get_checkpoint(str(tmp_path), "run-cp-full")
    assert loaded is not None
    assert loaded.repair_attempts == 2
    assert len(loaded.events) >= 1

    gw = AsyncMock()
    gw.complete = AsyncMock(return_value=InferenceResponse(provider="groq", model="m", kind=ResponseKind.FINAL, text="Done."))
    ctrl = AgentController(settings=Settings(), gateway=gw, registry=create_default_registry())
    resumed = await ctrl.execute_task("continue", str(tmp_path), resumed_checkpoint=loaded, session_id="sess-1")
    assert resumed.repair_attempts == 2
    assert len(resumed.events) >= 2


@pytest.mark.asyncio
async def test_event_broadcaster_closes_completed_streams_and_caps_history() -> None:
    """AUD-19: Subscribing after terminal event terminates cleanly instead of hanging."""
    b = RunEventBroadcaster()
    for i in range(205):
        rid = f"run-cap-{i}"
        b.publish_sync(rid, "agent.completed", {"run_id": rid})
    assert len(b._history) <= 200

    b.publish_sync("run-done-1", "agent.started", {})
    b.publish_sync("run-done-1", "agent.completed", {"final_report": "ok"})
    received = []
    async for ev in b.subscribe("run-done-1", from_sequence=0):
        received.append(ev.event_type)
    assert received == ["agent.started", "agent.completed"]


def test_sandbox_hardening_swap_label_and_no_stdin(tmp_path: Path) -> None:
    """Requirement 9 / AUD-17: Docker command drops -i, adds --memory-swap and --label torq.sandbox=true."""
    mgr = DockerSandboxManager()
    cmd = mgr.build_docker_run_command(
        docker_bin="docker",
        container_name="torq-sbx-hardened",
        image="torq-sandbox:latest",
        snapshot_dir=tmp_path,
        request=SandboxJobRequest(command=["pytest", "-v"], workspace_root=str(tmp_path), memory_limit="512m"),
    )
    assert "-i" not in cmd
    assert "--memory-swap" in cmd
    assert cmd[cmd.index("--memory-swap") + 1] == "512m"
    assert "--label" in cmd
    assert cmd[cmd.index("--label") + 1] == "torq.sandbox=true"


def test_snapshot_pending_save_and_restart_paused_visibility(tmp_path: Path) -> None:
    """AUD-19 & Scenario 8: Editing pending file writes to snapshot only; restart restores last_paused_run_id."""
    ws = tmp_path / "ws"
    ws.mkdir()
    orig = ws / "app.py"
    orig.write_text("v = 1\n", encoding="utf-8")

    sdir = WorkspaceSnapshotManager.create_snapshot("run-paused-1", str(ws))
    (sdir / "app.py").write_text("v = 2\n", encoding="utf-8")
    st = RunState(run_id="run-paused-1", task="edit", workspace_root=str(ws), mode=ExecutionMode.AGENT)
    RunCheckpointManager.save_checkpoint(str(ws), st, "session-1")

    db_path = tmp_path / "sessions.db"
    app = create_ui_app(workspace_root=str(ws), settings=Settings(), session_db_path=db_path, projects_file=tmp_path / "p.json")
    assert app.state.state_store["last_paused_run_id"] == "run-paused-1"

    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})
    save_res = client.post("/api/file/save", json={"path": "app.py", "content": "v = 3\n", "run_id": "run-paused-1"})
    assert save_res.status_code == 200
    assert save_res.json()["is_pending"] is True
    assert orig.read_text(encoding="utf-8") == "v = 1\n"
    assert (sdir / "app.py").read_text(encoding="utf-8") == "v = 3\n"


def test_frontend_and_watcher_cleanup_and_adaptive_budget(tmp_path: Path) -> None:
    """AUD-19/21: Single SSE handler, fixed openInIDE/warning UI controls, clean watcher removal, no calculator.py hardcode."""
    watcher = WorkspaceWatcher.get_instance()
    before_listeners = len(watcher._listeners)
    app = create_ui_app(workspace_root=str(tmp_path), settings=Settings(), projects_file=tmp_path / "p.json")
    with TestClient(app, headers={"X-TORQ-Token": app.state.api_token}) as client:
        html = client.get("/").text
        assert "addEventListener('message', processMessage)" not in html
        assert "/api/open-ide" not in html
        assert "/api/ide/open" in html
        assert "data.warning || data.error" in html
        assert 'id="sessions-list"' in html
        assert "startVoiceInput()" in html
    assert len(watcher._listeners) == before_listeners

    c = TaskConstraints(objective="Create calculator.py helper", target_workspace=str(tmp_path))
    assert determine_adaptive_budget("Create modular package with calculator.py", ExecutionMode.AGENT, c, 10) == 16
