"""Real Docker isolation integration tests for Phase 5 SandboxRunner."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from torq_code.execution.sandbox import DockerSandboxManager
from torq_studio.development.command_policy import CommandPolicy
from torq_studio.development.contracts import StructuredCommandRequest
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.sandbox_runner import SandboxRunner
from torq_studio.development.workspace_policy import WorkspacePolicy

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.asyncio
async def test_real_docker_sandbox_enforces_network_env_secret_and_nonroot_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Runs real pytest inside torq-sandbox:latest verifying actual isolation properties."""
    sbx_mgr = DockerSandboxManager()
    if not await sbx_mgr.is_docker_available():
        pytest.skip("Docker daemon not reachable")

    monkeypatch.setenv("TORQ_HOST_SECRET", "top_secret_host_value_987654")
    ws = tmp_path / "isolated_proj"
    (ws / "tests").mkdir(parents=True)
    (ws / ".env").write_text("DOTENV_SECRET=do_not_mount\n", encoding="utf-8")
    (ws / "tests" / "test_isolation.py").write_text(
        """import os
import socket
from pathlib import Path

def test_sandbox_isolation_properties():
    # 1. Host secret env vars must NOT enter container
    assert "TORQ_HOST_SECRET" not in os.environ

    # 2. Host .env secret files must NOT enter snapshot
    assert not Path("/workspace/.env").exists()

    # 3. Non-root UID 1000
    assert os.geteuid() == 1000

    # 4. Read-only root filesystem blocks writing outside writable workspace/tmp
    blocked_root_write = False
    try:
        Path("/etc/torq_probe").write_text("x")
    except OSError:
        blocked_root_write = True
    assert blocked_root_write

    # 5. Network disabled (--network none)
    net_blocked = False
    try:
        socket.getaddrinfo("example.com", 80)
    except OSError:
        net_blocked = True
    assert net_blocked

    # 6. Writes inside container /workspace only mutate ephemeral snapshot
    Path("/workspace/ephemeral.txt").write_text("inside_only")
""",
        encoding="utf-8",
    )

    runner = SandboxRunner(
        CommandPolicy(),
        PathGuard(WorkspacePolicy(authorized_project_root=ws)),
        sandbox_manager=sbx_mgr,
    )
    res = await runner.execute_command(
        StructuredCommandRequest(
            executable="pytest",
            arguments=["-v", "tests/test_isolation.py"],
            timeout_seconds=45,
            purpose="Verify real container isolation",
            related_task_id="TASK-ISO",
        )
    )
    assert res.validation_passed is True
    assert res.exit_code == 0
    assert "1 passed" in res.stdout
    assert not (ws / "ephemeral.txt").exists()


@pytest.mark.asyncio
async def test_real_docker_sandbox_enforces_timeout_and_cleans_up(tmp_path: Path) -> None:
    """Timed-out pytest in real Docker container terminates cleanly with timed_out=True."""
    sbx_mgr = DockerSandboxManager()
    if not await sbx_mgr.is_docker_available():
        pytest.skip("Docker daemon not reachable")

    ws = tmp_path / "timeout_proj"
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_slow.py").write_text(
        "import time\n\ndef test_sleep():\n    time.sleep(15)\n",
        encoding="utf-8",
    )

    runner = SandboxRunner(
        CommandPolicy(),
        PathGuard(WorkspacePolicy(authorized_project_root=ws)),
        sandbox_manager=sbx_mgr,
    )
    res = await runner.execute_command(
        StructuredCommandRequest(
            executable="pytest",
            arguments=["-v", "tests/test_slow.py"],
            timeout_seconds=2,
            purpose="Verify sandbox timeout",
            related_task_id="TASK-TMO",
        )
    )
    assert res.timed_out is True
    assert res.validation_passed is False
