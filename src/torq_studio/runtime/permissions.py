"""Role-scoped tool permission profiles with dual-level enforcement.

Level 1: Filters ``ToolDefinition`` schemas exposed to the model.
Level 2: Validates every model-proposed tool call at runtime dispatch before
invoking ``ToolRegistry.execute``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from torq_code.errors import ToolNotFoundError, ToolPermissionError
from torq_code.tools import PermissionCategory
from torq_studio.errors import AgentExecutionError

if TYPE_CHECKING:
    from torq_code.agent.constraints import TaskConstraints
    from torq_code.gateway import ToolDefinition
    from torq_code.tools import ToolMetadata
    from torq_code.tools.registry import ToolRegistry


class ToolAuthorizationError(AgentExecutionError):
    """Raised when an agent attempts to call a tool outside its permission profile."""


class ToolPermissionProfile(BaseModel):
    """Immutable authorization policy governing tool access for an agent role."""

    model_config = ConfigDict(frozen=True)

    profile_name: str = Field(default="read_only_default", min_length=1)
    read_only: bool = True
    allowed_categories: tuple[PermissionCategory, ...] = (PermissionCategory.READ_ONLY,)
    allowed_tools: tuple[str, ...] = ()
    denied_tools: tuple[str, ...] = ()
    allow_validation_tools: bool = False
    require_approval_for_writes: bool = True
    require_approval_for_dangerous: bool = True

    @model_validator(mode="after")
    def validate_profile_invariants(self) -> ToolPermissionProfile:
        """Ensure read-only profiles never grant write, dangerous, or validation categories."""
        if self.read_only:
            forbidden = {
                PermissionCategory.CONTROLLED_WRITE,
                PermissionCategory.DANGEROUS,
                PermissionCategory.VALIDATION,
            }
            overlap = [cat.value for cat in self.allowed_categories if cat in forbidden]
            if overlap:
                raise ValueError(
                    f"Read-only permission profile '{self.profile_name}' cannot allow "
                    f"non-read-only categories: {overlap}"
                )
            if self.allow_validation_tools:
                raise ValueError(
                    f"Read-only permission profile '{self.profile_name}' cannot set "
                    "allow_validation_tools=True."
                )
        return self

    def validate_against_registry(self, registry: ToolRegistry) -> None:
        """Verify declared tool names refer to known registered tools and match profile rules."""
        known_names = {meta.name for meta in registry.list_tools()}
        for name in (*self.allowed_tools, *self.denied_tools):
            if name not in known_names:
                raise ValueError(
                    f"Permission profile '{self.profile_name}' references unknown tool '{name}'."
                )
        if self.read_only:
            for name in self.allowed_tools:
                meta = registry.get_metadata(name)
                if meta.permission != PermissionCategory.READ_ONLY:
                    raise ValueError(
                        f"Read-only profile '{self.profile_name}' cannot allow tool "
                        f"'{name}' with category '{meta.permission.value}'."
                    )

    def permits_metadata(self, meta: ToolMetadata) -> tuple[bool, str]:
        """Determine whether a registered tool satisfies this profile."""
        if meta.name in self.denied_tools:
            return (
                False,
                f"Tool '{meta.name}' is explicitly denied by profile '{self.profile_name}'.",
            )

        if self.read_only and meta.permission != PermissionCategory.READ_ONLY:
            return (
                False,
                f"Tool '{meta.name}' ({meta.permission.value}) is forbidden in read-only "
                f"profile '{self.profile_name}'.",
            )

        if meta.permission == PermissionCategory.VALIDATION and not self.allow_validation_tools:
            return (
                False,
                f"Validation tool '{meta.name}' is disabled by profile '{self.profile_name}'.",
            )

        if meta.permission not in self.allowed_categories:
            return (
                False,
                f"Tool '{meta.name}' category '{meta.permission.value}' is not in "
                f"allowed categories for profile '{self.profile_name}'.",
            )

        if self.allowed_tools and meta.name not in self.allowed_tools:
            return (
                False,
                f"Tool '{meta.name}' is not in the explicit allowlist for "
                f"profile '{self.profile_name}'.",
            )

        return True, ""


class ToolAuthorizer:
    """Enforces ``ToolPermissionProfile`` at both schema exposure and runtime dispatch."""

    def __init__(self, profile: ToolPermissionProfile, registry: ToolRegistry) -> None:
        self.profile = profile
        self.registry = registry

    def filter_tool_definitions(self) -> list[ToolDefinition]:
        """Level 1: Return only ``ToolDefinition`` schemas permitted for model exposure."""
        from torq_code.gateway import ToolDefinition

        permitted: list[ToolDefinition] = []
        for meta in self.registry.list_tools():
            allowed, _ = self.profile.permits_metadata(meta)
            if allowed:
                permitted.append(
                    ToolDefinition(
                        name=meta.name,
                        description=meta.description,
                        parameters=meta.parameters,
                    )
                )
        return permitted

    def authorize_tool_call(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        workspace_root: str | None = None,
        *,
        task_constraints: TaskConstraints | None = None,
        approved: bool = False,
    ) -> bool:
        """Level 2: Independently verify runtime authorization before tool dispatch.

        Returns the effective ``approved`` flag to pass to ``ToolRegistry.execute``.
        Raises ``ToolAuthorizationError`` if the tool call violates profile,
        constraints, or approval rules.
        """
        try:
            meta = self.registry.get_metadata(tool_name)
        except ToolNotFoundError as exc:
            raise ToolAuthorizationError(
                f"Unauthorized or unknown tool call '{tool_name}'.",
                safe_detail="unknown tool blocked",
            ) from exc

        allowed, reason = self.profile.permits_metadata(meta)
        if not allowed:
            raise ToolAuthorizationError(reason, safe_detail="tool permission denied")

        if task_constraints is not None and workspace_root:
            ok, constraint_reason = task_constraints.validate_tool_call(
                tool_name, arguments, workspace_root
            )
            if not ok:
                raise ToolAuthorizationError(
                    constraint_reason,
                    safe_detail="task constraint violation",
                )

        if meta.permission == PermissionCategory.DANGEROUS:
            if self.profile.require_approval_for_dangerous and not approved:
                raise ToolAuthorizationError(
                    f"Dangerous tool '{tool_name}' requires explicit approval.",
                    safe_detail="approval required for dangerous tool",
                )
        elif (
            meta.permission == PermissionCategory.CONTROLLED_WRITE
            and self.profile.require_approval_for_writes
            and meta.requires_approval
            and not approved
        ):
            raise ToolAuthorizationError(
                f"Write tool '{tool_name}' requires explicit approval.",
                safe_detail="approval required for write tool",
            )

        # Grant registry-level approval only when profile itself allows auto-approval
        # for this category or caller explicitly supplied approved=True.
        effective_approved = approved or (
            meta.permission == PermissionCategory.CONTROLLED_WRITE
            and not self.profile.require_approval_for_writes
        )
        return effective_approved


def map_tool_permission_error(exc: ToolPermissionError) -> ToolAuthorizationError:
    """Wrap inherited ``ToolPermissionError`` into Studio ``ToolAuthorizationError``."""
    return ToolAuthorizationError(str(exc), safe_detail="tool permission denied")


__all__ = [
    "ToolAuthorizationError",
    "ToolAuthorizer",
    "ToolPermissionProfile",
    "map_tool_permission_error",
]
