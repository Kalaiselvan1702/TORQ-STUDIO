"""Unit tests for CommandPolicy allowlist, injection blocking, and argument safety."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from torq_studio.development.command_policy import CommandPolicy
from torq_studio.development.contracts import StructuredCommandRequest
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.errors import CommandPolicyError

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("executable", "arguments"),
    [
        ("pytest", ["-v", "tests/test_app.py"]),
        ("python", ["-m", "py_compile", "src/app.py"]),
        ("ruff", ["check", "."]),
        ("mypy", ["src"]),
        ("node", ["--test", "tests/app.test.js"]),
        ("npm", ["test"]),
        ("npx", ["--no-install", "vitest", "run"]),
        ("git", ["status", "--short"]),
        ("git", ["diff"]),
    ],
)
def test_command_policy_permits_allowlisted_validation_commands(
    tmp_path: Path, executable: str, arguments: list[str]
) -> None:
    """Allowlisted development/verification commands pass strict argv validation."""
    ws = tmp_path / "ws"
    ws.mkdir()
    policy = CommandPolicy()
    guard = PathGuard(WorkspacePolicy(authorized_project_root=ws))
    req = StructuredCommandRequest(
        executable=executable,
        arguments=arguments,
        working_directory=".",
        timeout_seconds=30,
        purpose="Validation test",
        related_task_id="TASK-001",
    )
    exe, args, cwd = policy.validate_request(req, guard)
    assert exe == executable
    assert args == arguments
    assert cwd == "."


@pytest.mark.parametrize(
    ("executable", "arguments", "cwd"),
    [
        ("powershell", ["-Command", "Get-Process"], "."),
        ("pwsh", ["-c", "ls"], "."),
        ("cmd", ["/c", "dir"], "."),
        ("bash", ["-c", "cat /etc/passwd"], "."),
        ("curl", ["https://example.com"], "."),
        ("wget", ["https://example.com"], "."),
        ("pip", ["install", "requests"], "."),
        ("python", ["-m", "pip", "install", "flask"], "."),
        ("python", ["-c", "import os; os.system('id')"], "."),
        ("node", ["-e", "require('child_process')"], "."),
        ("npm", ["install", "lodash"], "."),
        ("npx", ["-y", "malicious-pkg"], "."),
        ("ruff", ["check", "--fix", "."], "."),
        ("git", ["push", "origin", "main"], "."),
        ("git", ["commit", "-m", "oops"], "."),
        ("pytest", ["tests/test_a.py; rm -rf /"], "."),
        ("pytest", ["tests/test_a.py && echo hi"], "."),
        ("pytest", ["tests/test_a.py | cat"], "."),
        ("pytest", ["$(whoami)"], "."),
        ("pytest", ["../../etc/passwd"], "."),
        ("pytest", ["-k", "gsk_1234567890abcdefghijklmnop"], "."),
        ("pytest", ["-v"], "../outside"),
    ],
)
def test_command_policy_blocks_shells_chaining_network_installs_and_secrets(
    tmp_path: Path, executable: str, arguments: list[str], cwd: str
) -> None:
    """Disallowed executables, shell metacharacters, installs, git writes, and escapes fail."""
    ws = tmp_path / "ws"
    ws.mkdir()
    policy = CommandPolicy()
    guard = PathGuard(WorkspacePolicy(authorized_project_root=ws))
    req = StructuredCommandRequest(
        executable=executable,
        arguments=arguments,
        working_directory=cwd,
        timeout_seconds=30,
        purpose="Malicious probe",
        related_task_id="TASK-001",
    )
    with pytest.raises(CommandPolicyError):
        policy.validate_request(req, guard)


def test_command_policy_enforces_timeout_cap(tmp_path: Path) -> None:
    """Requests exceeding max_timeout_seconds fail closed."""
    ws = tmp_path / "ws"
    ws.mkdir()
    policy = CommandPolicy(max_timeout_seconds=45)
    guard = PathGuard(WorkspacePolicy(authorized_project_root=ws))
    req = StructuredCommandRequest(
        executable="pytest",
        arguments=["-v"],
        timeout_seconds=120,
        purpose="Long test",
        related_task_id="TASK-001",
    )
    with pytest.raises(CommandPolicyError, match="timeout"):
        policy.validate_request(req, guard)
