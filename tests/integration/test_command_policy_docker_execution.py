"""Live Docker integration verification for structured Python -c and script validation."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from torq_code.execution.sandbox import DockerSandboxManager
from torq_studio.development.command_policy import CommandPolicy
from torq_studio.development.contracts import StructuredCommandRequest
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.sandbox_runner import SandboxRunner
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.errors import CommandPolicyError

if TYPE_CHECKING:
    from pathlib import Path

EXACT_WF_C30_PYTHON_CMD = (
    "import pathlib, sys; "
    "idx=pathlib.Path('static/index.html'); "
    "css=pathlib.Path('static/css/style.css'); "
    "print('index exists', idx.exists()); "
    "print('css exists', css.exists()); "
    "print('overdue in css', 'overdue' in css.read_text());"
)


@pytest.mark.asyncio
async def test_live_docker_sandbox_executes_exact_python_inspection_and_blocks_shell(
    tmp_path: Path,
) -> None:
    """Verify exact wf-sdlc-c30fb46663 Python check runs inside real Docker while shell chaining fails."""
    if not await DockerSandboxManager().is_docker_available():
        pytest.skip("Docker sandbox runtime is unavailable in this environment.")

    ws = tmp_path / "study_ws"
    (ws / "static/css").mkdir(parents=True)
    (ws / "static/index.html").write_text("<html><body><div class='overdue'>Due</div></body></html>\n", encoding="utf-8")
    (ws / "static/css/style.css").write_text(".overdue { color: #ef4444; }\n", encoding="utf-8")

    policy = CommandPolicy()
    guard = PathGuard(WorkspacePolicy(authorized_project_root=ws))
    runner = SandboxRunner(policy, guard)

    # 1. Exact reproduced Python inspection command runs inside real Docker sandbox via argv
    req = StructuredCommandRequest(
        executable="python",
        arguments=["-c", EXACT_WF_C30_PYTHON_CMD],
        working_directory=".",
        timeout_seconds=30,
        purpose="Inspect static index.html and style.css",
        related_task_id="TASK-006",
    )
    res = await runner.execute_command(req)
    assert res.validation_passed is True
    assert res.exit_code == 0
    assert "index exists True" in res.stdout
    assert "css exists True" in res.stdout
    assert "overdue in css True" in res.stdout

    # 2. Script-file execution in Docker also passes cleanly
    (ws / "check_ui.py").write_text("from pathlib import Path\nprint('script_ok', Path('static/index.html').exists())\n", encoding="utf-8")
    script_req = StructuredCommandRequest(
        executable="python",
        arguments=["check_ui.py"],
        working_directory=".",
        timeout_seconds=30,
        purpose="Script inspection",
        related_task_id="TASK-006",
    )
    script_res = await runner.execute_command(script_req)
    assert script_res.validation_passed is True
    assert "script_ok True" in script_res.stdout

    # 3. Real shell injection attempts remain blocked before Docker starts
    for bad_args in (
        ["-c", "import os; os.system('id')"],
        ["static/index.html; rm -rf /"],
        ["-q && echo pwned"],
    ):
        with pytest.raises(CommandPolicyError):
            await runner.execute_command(
                StructuredCommandRequest(
                    executable="python",
                    arguments=bad_args,
                    working_directory=".",
                    timeout_seconds=30,
                    purpose="Inject probe",
                    related_task_id="TASK-006",
                )
            )
