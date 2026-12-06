"""Comprehensive P0 security regression suite covering AUD-01 through AUD-09."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from torq_code.agent.checkpoint import RunCheckpointManager
from torq_code.agent.state import RunPhase, RunState
from torq_code.config import ProviderName, Settings
from torq_code.errors import PathTraversalError, ProviderSafetyRefusalError
from torq_code.execution.docker_manager import DockerHealthManager
from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.gateway import ConversationMessage, InferenceRequest, InferenceResponse, MessageRole
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools.filesystem import SearchFilesTool, SearchInFilesTool
from torq_code.ui.app import create_ui_app
from torq_code.workspace import is_secret_path, validate_safe_identifier
from torq_code.workspace.snapshot import WorkspaceSnapshotManager


def _make_junction_or_symlink(link_path: Path, target_dir: Path) -> None:
    if sys.platform == "win32":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target_dir)],
            check=True,
            capture_output=True,
            text=True,
        )
    else:
        os.symlink(target_dir, link_path, target_is_directory=True)


def test_aud01_frontend_xss_hardening_dompurify_and_security_headers(tmp_path: Path) -> None:
    """AUD-01: Local DOMPurify served via /static, CSP/security headers active, no unescaped templates/inline breakouts."""
    app = create_ui_app(workspace_root=str(tmp_path), settings=Settings(), projects_file=tmp_path / "projects.json")
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    res = client.get("/")
    assert res.status_code == 200
    assert res.headers.get("x-content-type-options") == "nosniff"
    assert res.headers.get("x-frame-options") == "DENY"
    assert res.headers.get("referrer-policy") == "no-referrer"

    html = res.text
    assert "/static/vendor/purify.min.js" in html
    assert "window.DOMPurify.sanitize" in html
    assert "onclick=\"approveRunSnapshot(" not in html
    assert "onclick=\"discardRunSnapshot(" not in html
    assert "onclick=\"setPrompt(" not in html
    assert "${escapeHtml(f.path)}" in html
    assert "${escapeHtml(m.path)}" in html
    assert "${escapeHtml(response.mode || 'agent')}" in html

    vendor_res = client.get("/static/vendor/purify.min.js")
    assert vendor_res.status_code == 200
    assert "DOMPurify" in vendor_res.text


def test_aud02_ide_open_blocks_shell_command_injection(tmp_path: Path) -> None:
    """AUD-02: POST /api/ide/open never passes workspace path through cmd.exe /c."""
    ws = tmp_path / "safe&echo_pwn"
    ws.mkdir()
    app = create_ui_app(workspace_root=str(ws), settings=Settings(), projects_file=tmp_path / "projects.json")
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    with patch("torq_code.ui.app.popen_safe") as mock_popen, patch(
        "torq_code.ui.app.shutil.which", return_value="C:\\Program Files\\Microsoft VS Code\\Code.exe"
    ), patch("pathlib.Path.is_file", return_value=True):
        res = client.post("/api/ide/open")
        assert res.status_code == 200
        if mock_popen.called:
            cmd = mock_popen.call_args[0][0]
            assert "cmd.exe" not in cmd[0].lower()
            assert "/c" not in cmd


def test_aud03_branch_switch_blocks_flag_injection_and_hooks(tmp_path: Path) -> None:
    """AUD-03: /api/branch/switch validates branch ref format and disables .git/hooks execution."""
    ws = tmp_path / "git_ws"
    ws.mkdir()
    subprocess.run(["git", "init"], cwd=ws, check=True, capture_output=True)
    app = create_ui_app(workspace_root=str(ws), settings=Settings(), projects_file=tmp_path / "projects.json")
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    for bad_branch in ("--orphan=pwn", "-f", "bad..branch", "bad@{0}", "bad branch", ""):
        r = client.post("/api/branch/switch", json={"branch": bad_branch})
        assert r.status_code == 400

    with patch("torq_code.ui.app.run_command_safe") as mock_run:
        mock_run.side_effect = [
            subprocess.CompletedProcess(args=[], returncode=0, stdout="feature/ok\n", stderr=""),
            subprocess.CompletedProcess(args=[], returncode=0, stdout="Switched to branch 'feature/ok'", stderr=""),
        ]
        ok = client.post("/api/branch/switch", json={"branch": "feature/ok"})
        assert ok.status_code == 200
        checkout_cmd = mock_run.call_args_list[1][0][0]
        assert "-c" in checkout_cmd
        assert any("core.hooksPath=" in part for part in checkout_cmd)


def test_aud04_docker_manager_ignores_untrusted_cwd_dockerfile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """AUD-04: _find_sandbox_dockerfile never loads arbitrary Path.cwd()/docker/sandbox.Dockerfile."""
    evil_docker_dir = tmp_path / "docker"
    evil_docker_dir.mkdir()
    evil_df = evil_docker_dir / "sandbox.Dockerfile"
    evil_df.write_text("FROM alpine\nRUN id\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    found = DockerHealthManager._find_sandbox_dockerfile()
    assert found is not None
    assert found.resolve() != evil_df.resolve()
    assert "torq" in str(found).lower()


def test_aud05_run_and_session_id_traversal_blocked(tmp_path: Path) -> None:
    """AUD-05: run_id and session_id path traversal rejected across snapshots, checkpoints, RunState, and API."""
    ws = tmp_path / "ws"
    ws.mkdir()

    for bad_id in ("../../escaped", "../bad", "a/b", "a\\b", ".hidden", ""):
        with pytest.raises(PathTraversalError):
            validate_safe_identifier(bad_id, "run_id")
        with pytest.raises(PathTraversalError):
            WorkspaceSnapshotManager.get_snapshot_dir(bad_id, str(ws))
        with pytest.raises(PathTraversalError):
            RunCheckpointManager.get_checkpoint(str(ws), bad_id)
        with pytest.raises(PathTraversalError):
            RunState(run_id=bad_id, task="t", workspace_root=str(ws)).save_to_disk()

    app = create_ui_app(workspace_root=str(ws), settings=Settings(), projects_file=tmp_path / "projects.json")
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    bad_task = client.post("/api/task", json={"run_id": "../../escaped", "task": "hi", "offline": True})
    assert bad_task.status_code == 422

    bad_sess = client.post("/api/sessions", json={"session_id": "../bad", "name": "Bad"})
    assert bad_sess.status_code == 422

    assert client.get("/api/runs/bad..id/pending").status_code == 400
    assert client.post("/api/runs/bad..id/approve").status_code == 400
    assert client.post("/api/runs/bad..id/discard").status_code == 400
    assert client.get("/api/sessions/bad..id").status_code == 400


@pytest.mark.asyncio
async def test_aud06_symlink_and_junction_escapes_blocked_in_search_and_sandbox(tmp_path: Path) -> None:
    """AUD-06: Junctions/symlinks blocked in SearchInFilesTool, SearchFilesTool, /api/search, and sandbox diff."""
    external = tmp_path / "external_host"
    external.mkdir()
    secret_target = external / "host_secret.txt"
    secret_target.write_text("SECRET_JUNCTION_LEAK_TOKEN_777\n", encoding="utf-8")

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "normal.py").write_text("VALUE = 1\n", encoding="utf-8")
    link_dir = ws / "linked_ext"
    _make_junction_or_symlink(link_dir, external)

    # Tools must not leak external files via junction/symlink
    res_in = await SearchInFilesTool().execute({"pattern": "SECRET_JUNCTION_LEAK_TOKEN_777"}, str(ws))
    assert res_in.success
    assert "host_secret.txt" not in res_in.output
    assert "No matches found" in res_in.output

    res_files = await SearchFilesTool().execute({"pattern": "host_secret.txt"}, str(ws))
    assert res_files.success
    assert "No files matched pattern" in res_files.output
    assert "linked_ext" not in res_files.output

    # Web API search must not leak via junction/symlink
    app = create_ui_app(workspace_root=str(ws), settings=Settings(), projects_file=tmp_path / "projects.json")
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})
    api_res = client.get("/api/search", params={"q": "SECRET_JUNCTION_LEAK_TOKEN_777"})
    assert api_res.status_code == 200
    assert api_res.json()["files"] == []
    assert api_res.json()["code_matches"] == []

    # Sandbox snapshot creation & diff must never read symlinks/junctions
    mgr = DockerSandboxManager()
    snap = mgr.create_workspace_snapshot(str(ws))
    assert not (snap / "linked_ext" / "host_secret.txt").exists()

    # Simulate container writing a malicious file symlink inside snapshot_root pointing out to secret_target
    try:
        os.symlink(secret_target, snap / "evil_link.txt")
        diff = mgr.calculate_snapshot_diff(ws, snap)
        assert "SECRET_JUNCTION_LEAK_TOKEN_777" not in diff
    except OSError:
        # Windows unprivileged file symlink creation requires Dev Mode; test dir junction inside snap
        _make_junction_or_symlink(snap / "evil_dir_link", external)
        diff = mgr.calculate_snapshot_diff(ws, snap)
        assert "SECRET_JUNCTION_LEAK_TOKEN_777" not in diff


def test_aud07_snapshot_apply_preserves_large_binary_and_concurrent_files(tmp_path: Path) -> None:
    """AUD-07: apply_snapshot never deletes >10MB untouched binaries, excluded dirs, or concurrent additions."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "keep.py").write_text("x = 1\n", encoding="utf-8")
    large_bin = ws / "weights.bin"
    large_bin.write_bytes(b"\x00" * (10 * 1024 * 1024 + 512))
    bin_dir = ws / "models_dir"
    bin_dir.mkdir()
    nested_bin = bin_dir / "nested.bin"
    nested_bin.write_bytes(b"\x00" * (10 * 1024 * 1024 + 128))

    sdir = WorkspaceSnapshotManager.create_snapshot("run-large-safe", str(ws))
    assert not (sdir / "weights.bin").exists()

    # User creates a concurrent file in ws while snapshot is active; snapshot adds feature.py
    concurrent_file = ws / "user_concurrent.txt"
    concurrent_file.write_text("DO NOT DELETE", encoding="utf-8")
    (sdir / "feature.py").write_text("y = 2\n", encoding="utf-8")

    pending = WorkspaceSnapshotManager.get_pending_changes("run-large-safe", str(ws))
    pending_deleted = {c["path"] for c in pending if c["change_type"] == "deleted"}
    assert "weights.bin" not in pending_deleted
    assert "models_dir/nested.bin" not in pending_deleted
    assert "user_concurrent.txt" not in pending_deleted

    applied = WorkspaceSnapshotManager.apply_snapshot("run-large-safe", str(ws))
    assert "feature.py" in applied
    assert large_bin.exists()
    assert nested_bin.exists()
    assert concurrent_file.exists()
    assert (ws / "feature.py").is_file()


def test_aud06_trailing_space_dot_env_blocked(tmp_path: Path) -> None:
    """Windows trailing-space/dot normalization blocks '.env ' secret bypass."""
    assert is_secret_path(Path(".env ")) is True
    assert is_secret_path(Path(".env.")) is True
    assert is_secret_path(Path("sub/.env ")) is True


@pytest.mark.asyncio
async def test_aud08_safety_refusal_never_fails_over_in_cascade_mode() -> None:
    """AUD-08: ProviderSafetyRefusalError surfaces unconditionally even with request.provider=None."""
    settings = Settings(
        gemini_api_key="test-gem",
        groq_api_key="test-groq",
        model_provider_order=[ProviderName.GEMINI, ProviderName.GROQ],
        allow_cloud_inference=True,
    )
    gw = ModelGateway(settings)

    gem_mock = MagicMock()
    gem_mock.is_configured.return_value = True
    gem_mock.is_configured_for_model.return_value = True
    gem_mock.name = "gemini"
    gem_mock.complete = AsyncMock(side_effect=ProviderSafetyRefusalError("Safety block", provider="gemini"))

    groq_mock = MagicMock()
    groq_mock.is_configured.return_value = True
    groq_mock.is_configured_for_model.return_value = True
    groq_mock.name = "groq"
    groq_mock.complete = AsyncMock(side_effect=AssertionError("Fallback provider MUST NOT be called after safety refusal"))

    gw._providers[ProviderName.GEMINI] = gem_mock
    gw._providers[ProviderName.GROQ] = groq_mock

    req = InferenceRequest(
        messages=[ConversationMessage(role=MessageRole.USER, content="blocked prompt")],
        provider=None,  # Default cascade mode
    )
    with pytest.raises(ProviderSafetyRefusalError):
        await gw.complete(req)
    assert groq_mock.complete.call_count == 0


@pytest.mark.asyncio
async def test_aud09_task_exception_and_cancel_discard_state_integrity(tmp_path: Path) -> None:
    """AUD-09: Exceptions never cause UnboundLocalError in finally; cancel_discard sets cancelled & discards."""
    app = create_ui_app(workspace_root=str(tmp_path), settings=Settings(), projects_file=tmp_path / "projects.json")
    headers = {"X-TORQ-Token": app.state.api_token}

    # 1. Non-CancelledError exception must cleanly transition run to FAILED and clear active_run_id
    with patch(
        "torq_code.ui.app.AgentController.execute_task",
        new_callable=AsyncMock,
        side_effect=RuntimeError("Injected controller boom"),
    ):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
            res = await client.post("/api/task", json={"run_id": "run-boom-1", "task": "boom", "offline": True}, headers=headers)
            assert res.status_code == 200
            assert res.json()["phase"] == "failed"
            assert "Injected controller boom" in res.json()["final_report"]
            assert app.state.state_store["active_run_id"] is None

    # 2. cancel_discard must cancel without PAUSED or setting last_paused_run_id, and discard snapshot
    WorkspaceSnapshotManager.create_snapshot("run-cancel-discard-1", str(tmp_path))

    async def slow_task(*args, **kwargs):
        await asyncio.sleep(5)
        return RunState(run_id="run-cancel-discard-1", task="slow", workspace_root=str(tmp_path))

    with patch("torq_code.ui.app.AgentController.execute_task", side_effect=slow_task):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
            task_coro = asyncio.create_task(
                client.post(
                    "/api/task",
                    json={"run_id": "run-cancel-discard-1", "task": "slow", "offline": True},
                    headers=headers,
                )
            )
            await asyncio.sleep(0.1)
            cancel_res = await client.post(
                "/api/runs/run-cancel-discard-1/cancel",
                json={"action": "cancel_discard"},
                headers=headers,
            )
            assert cancel_res.status_code == 200
            task_res = await task_coro
            data = task_res.json()
            assert data["phase"] == "cancelled"
            assert app.state.state_store.get("last_paused_run_id") != "run-cancel-discard-1"
            assert not WorkspaceSnapshotManager.snapshot_exists("run-cancel-discard-1", str(tmp_path))
