"""Sandboxed testing and validation tools for TORQ CODE.

Includes:
- RunPytestTool: runs pytest inside disposable Docker sandbox
- RunPythonCompileTool: compiles Python code to verify syntax inside sandbox

Host execution of user/generated code is strictly prohibited; all runs route
through DockerSandboxManager.
"""

from __future__ import annotations

from typing import Any, Optional

from torq_code.errors import SandboxNotAvailableError
from torq_code.execution.contracts import SandboxJobRequest, SandboxStatus
from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.tools import PermissionCategory, ToolHandler, ToolMetadata, ToolResult


class RunPytestTool(ToolHandler):
    """Tool to execute pytest inside the disposable Docker sandbox."""

    def __init__(self, sandbox_manager: Optional[DockerSandboxManager] = None) -> None:
        self.sandbox = sandbox_manager or DockerSandboxManager()

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="run_pytest",
            description="Run pytest suite inside the isolated Docker sandbox. Captures test pass/fail output.",
            parameters={
                "type": "object",
                "properties": {
                    "test_path": {
                        "type": "string",
                        "description": "Specific test file or directory (e.g. 'tests/' or 'tests/test_app.py'). Defaults to running all tests.",
                        "default": "tests",
                    },
                    "verbose": {
                        "type": "boolean",
                        "description": "Whether to run with verbose output (-v).",
                        "default": True,
                    },
                },
            },
            permission=PermissionCategory.VALIDATION,
            requires_approval=False,
            is_safe_to_retry=True,
            timeout_seconds=90,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        test_path = str(arguments.get("test_path", "tests") or "tests").strip()
        verbose = bool(arguments.get("verbose", True))

        if (
            not test_path
            or test_path.startswith("-")
            or any(c in test_path for c in ("\x00", "\n", "\r"))
            or ".." in test_path.replace("\\", "/").split("/")
        ):
            return ToolResult(
                success=False,
                output="",
                error=f"Invalid test_path '{test_path}': pytest flags and traversal are not permitted.",
            )

        cmd = ["pytest"]
        if verbose:
            cmd.append("-v")
        cmd.append(test_path)

        request = SandboxJobRequest(
            command=cmd,
            workspace_root=workspace_root,
            timeout_seconds=90,
            network_disabled=True,
        )

        try:
            res = await self.sandbox.execute_job(request)
            combined_output = (res.stdout + "\n" + res.stderr).strip()
            success = res.status == SandboxStatus.SUCCESS

            return ToolResult(
                success=success,
                output=combined_output if combined_output else f"Tests finished with status: {res.status.value}",
                error=None if success else f"Pytest failed with exit code {res.exit_code}",
            )
        except SandboxNotAvailableError as e:
            return ToolResult(
                success=False,
                output="",
                error=f"Sandbox Not Available: {e}. Host execution is strictly blocked.",
            )
        except Exception as e:
            return ToolResult(success=False, output="", error=f"Execution error: {e}")


class RunPythonCompileTool(ToolHandler):
    """Tool to compile Python files and check syntax inside the sandbox."""

    def __init__(self, sandbox_manager: Optional[DockerSandboxManager] = None) -> None:
        self.sandbox = sandbox_manager or DockerSandboxManager()

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="run_python_compile",
            description="Compile a Python source file to verify syntax without executing it.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path to the Python file to check syntax for.",
                    },
                },
                "required": ["path"],
            },
            permission=PermissionCategory.VALIDATION,
            requires_approval=False,
            is_safe_to_retry=True,
            timeout_seconds=30,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        rel_path = str(arguments.get("path", "") or "").strip()
        if (
            not rel_path
            or rel_path.startswith("-")
            or any(c in rel_path for c in ("\x00", "\n", "\r"))
            or ".." in rel_path.replace("\\", "/").split("/")
        ):
            return ToolResult(
                success=False,
                output="",
                error=f"Invalid path '{rel_path}': traversal and CLI flags are not permitted.",
            )

        cmd = ["python", "-m", "py_compile", rel_path]
        request = SandboxJobRequest(
            command=cmd,
            workspace_root=workspace_root,
            timeout_seconds=30,
            network_disabled=True,
        )

        try:
            res = await self.sandbox.execute_job(request)
            if res.status == SandboxStatus.SUCCESS:
                return ToolResult(
                    success=True,
                    output=f"Syntax check passed for '{rel_path}'. No syntax errors found.",
                )
            else:
                err_msg = res.stderr or res.stdout or f"Compilation failed with code {res.exit_code}"
                return ToolResult(
                    success=False,
                    output=err_msg,
                    error=f"Syntax error in '{rel_path}'",
                )
        except SandboxNotAvailableError as e:
            return ToolResult(
                success=False,
                output="",
                error=f"Sandbox Not Available: {e}. Host execution is strictly blocked.",
            )
        except Exception as e:
            return ToolResult(success=False, output="", error=f"Execution error: {e}")
