"""Safe read-only test discovery inside authorized project workspaces."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from torq_studio.development.command_policy import CommandPolicy
from torq_studio.development.contracts import StructuredCommandRequest
from torq_studio.errors import CommandPolicyError, WorkspaceSecurityError
from torq_studio.quality.artifact_checks import build_workspace_reader

if TYPE_CHECKING:
    from pathlib import Path

    from torq_studio.development.path_guard import PathGuard


@dataclass
class TestDiscoveryResult:
    """Bounded discovery metadata for an authorized project workspace."""

    __test__ = False

    discovered_frameworks: list[str] = field(default_factory=list)
    test_files: list[str] = field(default_factory=list)
    config_files: list[str] = field(default_factory=list)
    candidate_commands: list[StructuredCommandRequest] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class TestDiscoveryService:
    """Inspects tests and configurations via ``PathGuard`` without running repo scripts."""

    __test__ = False

    def __init__(
        self,
        command_policy: CommandPolicy | None = None,
        *,
        allow_studio_repo_root: bool = False,
    ) -> None:
        self.command_policy = command_policy or CommandPolicy()
        self.allow_studio_repo_root = allow_studio_repo_root

    def _add_if_permitted(
        self,
        out: list[StructuredCommandRequest],
        req: StructuredCommandRequest,
        *,
        path_guard: PathGuard,
        warnings: list[str],
    ) -> None:
        try:
            self.command_policy.validate_request(req, path_guard)
            out.append(req)
        except (CommandPolicyError, WorkspaceSecurityError) as exc:
            warnings.append(f"Skipped disallowed discovered command '{req.executable}': {exc}")

    def discover(
        self,
        workspace_root: str | Path,
        *,
        task_id: str = "qa-discovery",
    ) -> TestDiscoveryResult:
        """Scan authorized workspace files cleanly for frameworks, configs, and test suites."""
        _, guard, reader = build_workspace_reader(
            workspace_root,
            allow_studio_repo_root=self.allow_studio_repo_root,
        )
        all_files = reader.list_files(".", max_depth=4, max_entries=300)

        test_files: list[str] = []
        config_files: list[str] = []
        frameworks: list[str] = []
        commands: list[StructuredCommandRequest] = []
        warnings: list[str] = []

        for rel in all_files:
            lower = rel.lower()
            name = lower.rsplit("/", 1)[-1]
            if (
                name.startswith("test_")
                and name.endswith(".py")
                or name.endswith("_test.py")
                or ".test." in name
                or ".spec." in name
            ):
                test_files.append(rel)
            if name in {
                "pyproject.toml",
                "pytest.ini",
                "setup.cfg",
                "package.json",
                "ruff.toml",
                "mypy.ini",
                "requirements.txt",
            }:
                config_files.append(rel)

        # Inspect pytest/ruff/mypy in pyproject.toml or pytest.ini
        has_python_tests = any(f.endswith(".py") for f in test_files)
        if "pyproject.toml" in config_files:
            try:
                py_text = reader.read_file("pyproject.toml", start_line=1, end_line=250).content
                parsed = tomllib.loads(py_text)
                tool_tbl = parsed.get("tool", {})
                if isinstance(tool_tbl, dict):
                    if "pytest" in tool_tbl and "pytest" not in frameworks:
                        frameworks.append("pytest")
                    if "ruff" in tool_tbl and "ruff" not in frameworks:
                        frameworks.append("ruff")
                    if "mypy" in tool_tbl and "mypy" not in frameworks:
                        frameworks.append("mypy")
            except (WorkspaceSecurityError, tomllib.TOMLDecodeError, ValueError) as exc:
                warnings.append(f"Could not parse pyproject.toml: {exc}")

        if "pytest.ini" in config_files and "pytest" not in frameworks:
            frameworks.append("pytest")

        if has_python_tests and "pytest" not in frameworks:
            frameworks.append("pytest")

        if "pytest" in frameworks or has_python_tests:
            self._add_if_permitted(
                commands,
                StructuredCommandRequest(
                    executable="python",
                    arguments=["-m", "pytest", "-q"],
                    working_directory=".",
                    purpose="Run discovered Python test suite",
                    related_task_id=task_id,
                ),
                path_guard=guard,
                warnings=warnings,
            )

        if "ruff" in frameworks:
            self._add_if_permitted(
                commands,
                StructuredCommandRequest(
                    executable="python",
                    arguments=["-m", "ruff", "check", "."],
                    working_directory=".",
                    purpose="Run configured ruff static checks",
                    related_task_id=task_id,
                ),
                path_guard=guard,
                warnings=warnings,
            )

        if "mypy" in frameworks:
            self._add_if_permitted(
                commands,
                StructuredCommandRequest(
                    executable="python",
                    arguments=["-m", "mypy", "."],
                    working_directory=".",
                    purpose="Run configured mypy type checks",
                    related_task_id=task_id,
                ),
                path_guard=guard,
                warnings=warnings,
            )

        if "package.json" in config_files:
            try:
                pkg_text = reader.read_file("package.json", start_line=1, end_line=200).content
                pkg_data = json.loads(pkg_text)
                scripts = pkg_data.get("scripts", {})
                if isinstance(scripts, dict):
                    if "test" in scripts:
                        frameworks.append("npm:test")
                        self._add_if_permitted(
                            commands,
                            StructuredCommandRequest(
                                executable="npm",
                                arguments=["test"],
                                working_directory=".",
                                purpose="Run package.json test script",
                                related_task_id=task_id,
                            ),
                            path_guard=guard,
                            warnings=warnings,
                        )
                    if "lint" in scripts:
                        self._add_if_permitted(
                            commands,
                            StructuredCommandRequest(
                                executable="npm",
                                arguments=["run", "lint"],
                                working_directory=".",
                                purpose="Run package.json lint script",
                                related_task_id=task_id,
                            ),
                            path_guard=guard,
                            warnings=warnings,
                        )
            except (WorkspaceSecurityError, json.JSONDecodeError, ValueError) as exc:
                warnings.append(f"Could not parse package.json: {exc}")

        return TestDiscoveryResult(
            discovered_frameworks=sorted(set(frameworks)),
            test_files=sorted(test_files),
            config_files=sorted(config_files),
            candidate_commands=commands,
            warnings=warnings,
        )


__all__ = ["TestDiscoveryResult", "TestDiscoveryService"]
