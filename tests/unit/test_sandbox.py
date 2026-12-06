"""Unit and security tests for Docker Sandbox and testing tools."""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from torq_code.errors import SandboxNotAvailableError
from torq_code.execution.contracts import SandboxJobRequest, SandboxStatus
from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.tools.testing import RunPytestTool, RunPythonCompileTool


def test_sandbox_job_request_defaults():
    req = SandboxJobRequest(command=["pytest"], workspace_root=".")
    assert req.command == ["pytest"]
    assert req.timeout_seconds == 60
    assert req.memory_limit == "512m"
    assert req.cpus_limit == 1.5
    assert req.pids_limit == 100
    assert req.network_disabled is True


def test_workspace_snapshot_excludes_secrets_and_git(tmp_path):
    """Verify that .env, secrets, and .git are never copied into the sandbox snapshot."""
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("git config", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET_KEY=12345", encoding="utf-8")
    (tmp_path / "app.py").write_text("print('safe')", encoding="utf-8")

    manager = DockerSandboxManager()
    snapshot = manager.create_workspace_snapshot(str(tmp_path))

    try:
        assert snapshot.exists()
        # Safe file must exist
        assert (snapshot / "app.py").exists()
        assert (snapshot / "app.py").read_text(encoding="utf-8") == "print('safe')"
        # Secrets and .git must NOT exist in sandbox snapshot
        assert not (snapshot / ".env").exists()
        assert not (snapshot / ".git").exists()
    finally:
        import shutil
        shutil.rmtree(snapshot, ignore_errors=True)


def test_snapshot_diff_calculation(tmp_path):
    orig = tmp_path / "orig"
    orig.mkdir()
    (orig / "test.txt").write_text("line 1\n", encoding="utf-8")

    snap = tmp_path / "snap"
    snap.mkdir()
    (snap / "test.txt").write_text("line 1\nline 2\n", encoding="utf-8")
    (snap / "new.txt").write_text("brand new\n", encoding="utf-8")

    manager = DockerSandboxManager()
    diff = manager.calculate_snapshot_diff(orig, snap)

    assert "line 2" in diff
    assert "new.txt" in diff


@pytest.mark.asyncio
async def test_sandbox_raises_when_docker_unavailable(tmp_path):
    manager = DockerSandboxManager()
    with patch.object(manager, "is_docker_available", new_callable=AsyncMock) as mock_avail:
        mock_avail.return_value = False

        req = SandboxJobRequest(command=["pytest"], workspace_root=str(tmp_path))
        with pytest.raises(SandboxNotAvailableError) as exc_info:
            await manager.execute_job(req)
        assert "Docker daemon is not running" in str(exc_info.value)


@pytest.mark.asyncio
async def test_run_pytest_tool_blocks_host_when_sandbox_down(tmp_path):
    """Verify that Pytest tool never runs on host if Docker is unavailable."""
    manager = DockerSandboxManager()
    with patch.object(manager, "is_docker_available", new_callable=AsyncMock) as mock_avail:
        mock_avail.return_value = False

        tool = RunPytestTool(sandbox_manager=manager)
        result = await tool.execute({}, workspace_root=str(tmp_path))

        assert not result.success
        assert "Sandbox Not Available" in result.error
        assert "Host execution is strictly blocked" in result.error


@pytest.mark.asyncio
async def test_run_python_compile_tool_blocks_host_when_sandbox_down(tmp_path):
    """Verify that compile tool never runs on host if Docker is unavailable."""
    manager = DockerSandboxManager()
    with patch.object(manager, "is_docker_available", new_callable=AsyncMock) as mock_avail:
        mock_avail.return_value = False

        tool = RunPythonCompileTool(sandbox_manager=manager)
        result = await tool.execute({"path": "app.py"}, workspace_root=str(tmp_path))

        assert not result.success
        assert "Sandbox Not Available" in result.error
