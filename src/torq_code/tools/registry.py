"""Tool registry — registration, lookup, schema validation, and dispatch.

The registry is the single entry point for the Agent Controller to
discover and execute tools. All tools are registered at startup.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from pydantic import ValidationError

from torq_code.errors import (
    ToolNotFoundError,
    ToolPermissionError,
    ToolTimeoutError,
    ToolValidationError,
)
from torq_code.gateway import ToolDefinition
from torq_code.tools import PermissionCategory, ToolHandler, ToolMetadata, ToolResult

logger = logging.getLogger(__name__)


class ToolRegistry:
    """Central registry for all TORQ CODE tools.

    Tools are registered at startup. The Agent Controller uses
    this registry to discover available tools, validate arguments,
    check permissions, and dispatch execution.
    """

    def __init__(self) -> None:
        self._tools: dict[str, ToolHandler] = {}
        self._metadata: dict[str, ToolMetadata] = {}

    def register(self, handler: ToolHandler) -> None:
        """Register a tool handler."""
        meta = handler.get_metadata()
        if meta.name in self._tools:
            logger.warning("Tool '%s' already registered — overwriting", meta.name)
        self._tools[meta.name] = handler
        self._metadata[meta.name] = meta
        logger.debug("Registered tool: %s (%s)", meta.name, meta.permission.value)

    def get_tool(self, name: str) -> ToolHandler:
        """Look up a tool by name."""
        if name not in self._tools:
            raise ToolNotFoundError(
                f"Tool '{name}' not found. Available tools: {', '.join(sorted(self._tools))}"
            )
        return self._tools[name]

    def get_metadata(self, name: str) -> ToolMetadata:
        """Get metadata for a tool."""
        if name not in self._metadata:
            raise ToolNotFoundError(f"Tool '{name}' not found")
        return self._metadata[name]

    def list_tools(self) -> list[ToolMetadata]:
        """List all registered tools and their metadata."""
        return list(self._metadata.values())

    def get_tool_definitions(self) -> list[ToolDefinition]:
        """Get tool definitions for model function-calling."""
        return [
            ToolDefinition(
                name=meta.name,
                description=meta.description,
                parameters=meta.parameters,
            )
            for meta in self._metadata.values()
        ]

    def requires_approval(self, name: str) -> bool:
        """Check if a tool requires human approval."""
        meta = self._metadata.get(name)
        return meta.requires_approval if meta else True

    @staticmethod
    def _matches_json_type(value: Any, expected_type: str) -> bool:
        """Check Python value against JSON Schema primitive types."""
        if expected_type == "string":
            return isinstance(value, str)
        if expected_type == "integer":
            return isinstance(value, int) and not isinstance(value, bool)
        if expected_type == "number":
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        if expected_type == "boolean":
            return isinstance(value, bool)
        if expected_type == "array":
            return isinstance(value, list)
        if expected_type == "object":
            return isinstance(value, dict)
        return True

    def validate_arguments(self, meta: ToolMetadata, arguments: Any) -> dict[str, Any]:
        """Validate tool call arguments against the tool's JSON Schema before execution."""
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise ToolValidationError(
                f"Tool '{meta.name}' expected object arguments, got {type(arguments).__name__}."
            )

        schema = meta.parameters or {}
        properties: dict[str, Any] = schema.get("properties") or {}
        required: list[str] = list(schema.get("required") or [])

        # Check unknown keys
        unknown = [k for k in arguments if k not in properties]
        if unknown:
            raise ToolValidationError(
                f"Tool '{meta.name}' received unknown argument(s): {', '.join(sorted(unknown))}. "
                f"Allowed: {', '.join(sorted(properties)) or '(none)'}"
            )

        # Populate schema defaults without mutating caller dict
        validated = dict(arguments)
        for prop_name, prop_schema in properties.items():
            if prop_name not in validated and isinstance(prop_schema, dict) and "default" in prop_schema:
                validated[prop_name] = prop_schema["default"]

        # Check required fields
        missing = [req for req in required if req not in validated or validated[req] is None]
        if missing:
            raise ToolValidationError(
                f"Tool '{meta.name}' missing required argument(s): {', '.join(missing)}"
            )

        # Validate types
        for key, val in validated.items():
            if val is None and key not in required:
                continue
            prop_schema = properties.get(key) or {}
            expected_type = prop_schema.get("type")
            if expected_type and not self._matches_json_type(val, expected_type):
                raise ToolValidationError(
                    f"Tool '{meta.name}' argument '{key}' must be {expected_type}, got {type(val).__name__}."
                )
            if expected_type == "array" and isinstance(val, list):
                item_schema = prop_schema.get("items") or {}
                item_type = item_schema.get("type") if isinstance(item_schema, dict) else None
                if item_type:
                    for idx, elem in enumerate(val):
                        if not self._matches_json_type(elem, item_type):
                            raise ToolValidationError(
                                f"Tool '{meta.name}' argument '{key}[{idx}]' must be {item_type}, got {type(elem).__name__}."
                            )

        return validated

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        workspace_root: str,
        *,
        approved: bool = False,
        timeout_override: Optional[float] = None,
        max_result_bytes_override: Optional[int] = None,
    ) -> ToolResult:
        """Validate and execute a tool with real asyncio timeout enforcement."""
        # 1. Look up tool
        handler = self.get_tool(name)
        meta = self.get_metadata(name)

        # 2. Check approval
        if meta.requires_approval and not approved:
            raise ToolPermissionError(
                f"Tool '{name}' requires human approval before execution"
            )

        # 3. Validate arguments against JSON schema
        validated_args = self.validate_arguments(meta, arguments)

        # 4. Execute with real asyncio timeout enforcement
        effective_timeout = float(timeout_override) if timeout_override and timeout_override > 0 else float(meta.timeout_seconds)
        effective_max_bytes = (
            int(max_result_bytes_override)
            if max_result_bytes_override and max_result_bytes_override >= 1024
            else meta.max_result_bytes
        )
        start = time.monotonic()
        try:
            result = await asyncio.wait_for(
                handler.execute(validated_args, workspace_root),
                timeout=effective_timeout,
            )
        except asyncio.TimeoutError as exc:
            raise ToolTimeoutError(
                f"Tool '{name}' exceeded timeout of {effective_timeout:g}s"
            ) from exc

        elapsed_ms = (time.monotonic() - start) * 1000
        logger.info(
            "Tool %s completed in %.0fms: success=%s",
            name,
            elapsed_ms,
            result.success,
        )

        # 4. Truncate oversized output
        if len(result.output.encode("utf-8", errors="replace")) > effective_max_bytes:
            truncated_output = result.output[: effective_max_bytes // 2]
            result = ToolResult(
                success=result.success,
                output=truncated_output + "\n... [output truncated]",
                error=result.error,
                artifacts=result.artifacts,
                truncated=True,
            )

        return result


def create_default_registry() -> ToolRegistry:
    """Create and populate a ToolRegistry with default inspection and mutation tools."""
    from torq_code.tools.filesystem import (
        GetProjectStructureTool,
        ListFilesTool,
        ReadFileTool,
        SearchCodeTool,
        SearchFilesTool,
        SearchInFilesTool,
    )
    from torq_code.tools.mutations import (
        ApplyPatchTool,
        CreateDirectoryTool,
        CreateFileTool,
        DeleteDirectoryRecursiveTool,
        DeleteDirectoryTool,
        DeleteFileTool,
        EditFileTool,
        RenameFileTool,
        WriteFileTool,
    )
    from torq_code.tools.testing import (
        RunPytestTool,
        RunPythonCompileTool,
    )

    registry = ToolRegistry()
    registry.register(ListFilesTool())
    registry.register(GetProjectStructureTool())
    registry.register(ReadFileTool())
    registry.register(SearchInFilesTool())
    registry.register(SearchFilesTool())
    registry.register(SearchCodeTool())
    registry.register(CreateFileTool())
    registry.register(WriteFileTool())
    registry.register(EditFileTool())
    registry.register(ApplyPatchTool())
    registry.register(RenameFileTool())
    registry.register(CreateDirectoryTool())
    registry.register(DeleteFileTool())
    registry.register(DeleteDirectoryTool())
    registry.register(DeleteDirectoryRecursiveTool())
    registry.register(RunPytestTool())
    registry.register(RunPythonCompileTool())
    return registry
