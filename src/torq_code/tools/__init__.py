"""Tool base interface and types.

Each tool registered with TORQ CODE must implement the ToolHandler
interface and provide metadata for schema validation, permissions,
and dispatch.
"""

from __future__ import annotations

import enum
from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, Field


class PermissionCategory(str, enum.Enum):
    """Tool permission categories."""

    READ_ONLY = "read_only"             # Inspection, no side effects
    CONTROLLED_WRITE = "controlled_write"  # File creation/modification
    VALIDATION = "validation"            # Test/compile execution
    DANGEROUS = "dangerous"              # Operations requiring approval


class ToolMetadata(BaseModel):
    """Metadata for a registered tool."""

    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema for arguments
    permission: PermissionCategory
    requires_approval: bool = False
    is_safe_to_retry: bool = True
    timeout_seconds: int = 60
    max_result_bytes: int = 51200  # 50 KB default


class ToolResult(BaseModel):
    """Structured result from a tool execution."""

    success: bool
    output: str
    error: str | None = None
    artifacts: list[str] = Field(default_factory=list)  # paths of created/modified files
    truncated: bool = False


class ToolHandler(ABC):
    """Abstract base class for tool implementations."""

    @abstractmethod
    def get_metadata(self) -> ToolMetadata:
        """Return the tool's metadata including schema."""

    @abstractmethod
    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        """Execute the tool with the given arguments.

        Args:
            arguments: Validated arguments matching the parameter schema.
            workspace_root: Canonical path to the workspace root.

        Returns:
            Structured tool result.

        Raises:
            ToolError subclasses for execution failures.
        """
