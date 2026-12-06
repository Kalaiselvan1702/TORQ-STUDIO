"""Unit tests for SandboxRunner isolation config, env scrubbing, and fail-closed Docker."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest

from torq_code.errors import SandboxNotAvailableError
from torq_code.execution.contracts import SandboxResult, SandboxStatus
from torq_code.execution.sandbox import DockerSandboxManager
from torq_studio.development.command_policy import CommandPolicy
from torq_studio.development.contracts import StructuredCommandRequest
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.sandbox_runner import SandboxRunner
from torq_studio.development.workspace_policy import WorkspacePolicy

if TYPE_CHECKING:
    from pathlib import Path


def test_sandbox_runner_builds_hardened_flags_without_host_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SandboxRunner strips host env, disables network, and configures hardened docker run."""
    monkeypatch.setenv("GROQ_API_KEY", "gsk_hostsecret1234567890abcdef")
    ws = tmp_path / "ws"
    ws.mkdir()

    policy = WorkspacePolicy(authorized_project_root=ws)
    runner = SandboxRunner(CommandPolicy(), PathGuard(policy))
    job = runner.build_sandbox_job("pytest", ["-v"], timeout_seconds=45)
    assert job.network_disabled is True
    assert "GROQ_API_KEY" not in job.environment_variables

    cmd_args = DockerSandboxManager().build_docker_run_command(
        docker_bin="docker",
        container_name="torq-sbx-unit",
        image="torq-sandbox:latest",
        snapshot_dir=ws,
        request=job,
    )
    joined = " ".join(cmd_args)
    assert "--read-only" in cmd_args
    assert "--cap-drop ALL" in joined
    assert "--security-opt no-new-privileges" in joined
    assert "--network none" in joined
    assert "--user 1000:1000" in joined
    assert "docker.sock" not in joined
    assert "gsk_hostsecret" not in joined

    caps = runner.probe_isolation_capabilities()
    assert caps["network_disabled"] is True
    assert caps["docker_socket_mounted"] is False
    assert caps["host_env_forwarded"] is False


@pytest.mark.asyncio
async def test_sandbox_runner_fails_closed_when_docker_missing_and_scrubs_output(
    tmp_path: Path,
) -> None:
    """Missing Docker never falls back to host execution; outputs scrub secret tokens."""
    ws = tmp_path / "ws"
    ws.mkdir()
    mgr = DockerSandboxManager()
    mgr.execute_job = AsyncMock(  # type: ignore[method-assign]
        side_effect=SandboxNotAvailableError("Docker daemon offline.")
    )
    runner = SandboxRunner(
        CommandPolicy(), PathGuard(WorkspacePolicy(authorized_project_root=ws)), sandbox_manager=mgr
    )
    req = StructuredCommandRequest(
        executable="pytest",
        arguments=["-v"],
        purpose="Run tests",
        related_task_id="TASK-001",
    )
    with pytest.raises(SandboxNotAvailableError):
        await runner.execute_command(req)

    mgr.execute_job = AsyncMock(  # type: ignore[method-assign]
        return_value=SandboxResult(
            status=SandboxStatus.FAILED,
            exit_code=1,
            stdout="token=gsk_1234567890abcdefghijklmnop",
            stderr="failed test",
            duration_ms=12.0,
        )
    )
    res = await runner.execute_command(req)
    assert res.validation_passed is False
    assert "gsk_1234567890" not in res.stdout
