"""Security regression tests for dual-level ToolPermissionProfile enforcement."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from torq_code.agent.constraints import TaskConstraints
from torq_code.tools import PermissionCategory
from torq_code.tools.registry import create_default_registry
from torq_studio.runtime.permissions import (
    ToolAuthorizationError,
    ToolAuthorizer,
    ToolPermissionProfile,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_read_only_profile_rejects_write_or_validation_in_definition() -> None:
    """Read-only profiles reject write, dangerous, or validation categories at creation."""
    with pytest.raises(ValueError):
        ToolPermissionProfile(
            profile_name="bad_ro",
            read_only=True,
            allowed_categories=(PermissionCategory.READ_ONLY, PermissionCategory.CONTROLLED_WRITE),
        )

    with pytest.raises(ValueError):
        ToolPermissionProfile(
            profile_name="bad_ro_val",
            read_only=True,
            allowed_categories=(PermissionCategory.READ_ONLY,),
            allow_validation_tools=True,
        )


def test_level1_schema_filtering_and_level2_runtime_dispatch_enforcement(tmp_path: Path) -> None:
    """Reviewer read-only profile hides mutations and blocks forged write/delete calls."""
    registry = create_default_registry()
    reviewer_profile = ToolPermissionProfile(
        profile_name="code_reviewer_ro",
        read_only=True,
        allowed_categories=(PermissionCategory.READ_ONLY,),
    )
    authorizer = ToolAuthorizer(reviewer_profile, registry)

    # Level 1: Schema filtering exposes only read-only tools
    exposed_names = {td.name for td in authorizer.filter_tool_definitions()}
    assert "read_file" in exposed_names
    assert "list_files" in exposed_names
    assert "write_file" not in exposed_names
    assert "delete_file" not in exposed_names
    assert "run_pytest" not in exposed_names

    # Level 2: Runtime dispatch rejects unauthorized forged calls even if approved=True
    assert authorizer.authorize_tool_call("read_file", {"path": "a.py"}, str(tmp_path)) is False

    for forbidden in ("write_file", "edit_file", "create_file", "delete_file", "run_pytest"):
        with pytest.raises(ToolAuthorizationError):
            authorizer.authorize_tool_call(
                forbidden,
                {"path": "a.py"},
                str(tmp_path),
                approved=True,
            )

    with pytest.raises(ToolAuthorizationError):
        authorizer.authorize_tool_call("invented_shell_tool", {}, str(tmp_path))


def test_controlled_write_profile_with_denied_tools_and_constraints(tmp_path: Path) -> None:
    """Developer-like profile permits controlled writes within constraints, blocks deletes."""
    registry = create_default_registry()
    dev_profile = ToolPermissionProfile(
        profile_name="dev_bounded",
        read_only=False,
        allowed_categories=(
            PermissionCategory.READ_ONLY,
            PermissionCategory.CONTROLLED_WRITE,
            PermissionCategory.VALIDATION,
        ),
        denied_tools=("rename_file",),
        allow_validation_tools=True,
        require_approval_for_writes=False,
    )
    authorizer = ToolAuthorizer(dev_profile, registry)
    exposed = {td.name for td in authorizer.filter_tool_definitions()}
    assert "edit_file" in exposed
    assert "run_pytest" in exposed
    assert "rename_file" not in exposed
    assert "delete_file" not in exposed

    constraints = TaskConstraints(
        objective="Modify only app.py",
        target_workspace=str(tmp_path),
        target_files=["app.py"],
        allow_file_creation=False,
        allow_file_deletion=False,
    )

    # Allowed on target file
    assert (
        authorizer.authorize_tool_call(
            "edit_file",
            {"path": "app.py", "target": "x", "replacement": "y"},
            str(tmp_path),
            task_constraints=constraints,
        )
        is True
    )

    # Blocked on non-target file by TaskConstraints
    with pytest.raises(ToolAuthorizationError):
        authorizer.authorize_tool_call(
            "edit_file",
            {"path": "other.py", "target": "x", "replacement": "y"},
            str(tmp_path),
            task_constraints=constraints,
        )

    # Explicitly denied tool blocked at runtime
    with pytest.raises(ToolAuthorizationError):
        authorizer.authorize_tool_call(
            "rename_file",
            {"source_path": "app.py", "target_path": "b.py"},
            str(tmp_path),
        )
