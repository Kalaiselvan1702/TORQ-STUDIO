"""Filesystem tools — read-only inspection and search.

These tools allow the agent to inspect the workspace without
making any modifications. All paths are validated through
workspace security before access.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from torq_code.errors import WorkspaceError
from torq_code.tools import PermissionCategory, ToolHandler, ToolMetadata, ToolResult
from torq_code.workspace import (
    get_workspace_tree,
    is_binary_file,
    is_symlink_or_junction,
    validate_workspace_access,
)


class ListFilesTool(ToolHandler):
    """List files and directories in the workspace."""

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="list_files",
            description="List files and directories in the workspace, filtered to exclude secrets, binaries, and hidden directories.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path within workspace to list. Use '.' for root.",
                        "default": ".",
                    },
                    "max_depth": {
                        "type": "integer",
                        "description": "Maximum directory depth to traverse.",
                        "default": 3,
                    },
                },
            },
            permission=PermissionCategory.READ_ONLY,
            requires_approval=False,
            is_safe_to_retry=True,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        rel_path = arguments.get("path", ".")
        max_depth = arguments.get("max_depth", 3)

        try:
            if rel_path != ".":
                target = validate_workspace_access(workspace_root, rel_path)
                tree = get_workspace_tree(str(target), max_depth=max_depth)
            else:
                tree = get_workspace_tree(workspace_root, max_depth=max_depth)

            output = "\n".join(tree) if tree else "(empty directory)"
            return ToolResult(success=True, output=output)

        except Exception as e:
            return ToolResult(success=False, output="", error=str(e))


class GetProjectStructureTool(ToolHandler):
    """Get a high-level view of the project structure."""

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="get_project_structure",
            description="Get a filtered overview of the project structure showing directories and key files.",
            parameters={"type": "object", "properties": {}},
            permission=PermissionCategory.READ_ONLY,
            requires_approval=False,
            is_safe_to_retry=True,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        try:
            tree = get_workspace_tree(workspace_root, max_depth=4, max_entries=300)
            output = "\n".join(tree) if tree else "(empty project)"
            return ToolResult(success=True, output=output)
        except Exception as e:
            return ToolResult(success=False, output="", error=str(e))


class ReadFileTool(ToolHandler):
    """Read the contents of a file in the workspace."""

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="read_file",
            description="Read the contents of a text file in the workspace. Binary files and secret files are blocked.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path to the file within the workspace.",
                    },
                    "start_line": {
                        "type": "integer",
                        "description": "Starting line number (1-indexed). Omit to read from beginning.",
                    },
                    "end_line": {
                        "type": "integer",
                        "description": "Ending line number (inclusive). Omit to read to end.",
                    },
                },
                "required": ["path"],
            },
            permission=PermissionCategory.READ_ONLY,
            requires_approval=False,
            is_safe_to_retry=True,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        rel_path = arguments.get("path", "")
        start_line = arguments.get("start_line")
        end_line = arguments.get("end_line")

        if not rel_path:
            return ToolResult(success=False, output="", error="path is required")

        try:
            resolved = validate_workspace_access(workspace_root, rel_path)

            if not resolved.exists():
                return ToolResult(
                    success=False, output="", error=f"File '{rel_path}' does not exist in workspace."
                )
            if resolved.is_dir():
                return ToolResult(
                    success=False, output="", error=f"'{rel_path}' is a directory, not a file."
                )
            if not resolved.is_file():
                return ToolResult(
                    success=False, output="", error=f"'{rel_path}' is not a file."
                )

            content = resolved.read_text(encoding="utf-8", errors="replace")
            lines = content.splitlines(keepends=True)

            # Apply line range if specified
            if start_line or end_line:
                start = (start_line or 1) - 1  # Convert to 0-indexed
                end = end_line or len(lines)
                lines = lines[start:end]
                header = f"[Lines {start + 1}-{min(end, len(lines) + start)} of {len(content.splitlines())}]\n"
                content = header + "".join(lines)
            else:
                content = "".join(lines)

            truncated = False
            max_bytes = 102400  # 100 KB
            if len(content.encode("utf-8", errors="replace")) > max_bytes:
                content = content[:max_bytes // 2] + "\n... [file truncated]"
                truncated = True

            return ToolResult(success=True, output=content, truncated=truncated)

        except Exception as e:
            return ToolResult(success=False, output="", error=str(e))


class SearchInFilesTool(ToolHandler):
    """Search for a pattern across files in the workspace."""

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="search_in_files",
            description="Search for a text pattern across source files in the workspace. Returns matching lines with file paths and line numbers.",
            parameters={
                "type": "object",
                "properties": {
                    "pattern": {
                        "type": "string",
                        "description": "Text pattern to search for (case-insensitive).",
                    },
                    "path": {
                        "type": "string",
                        "description": "Relative directory path to search within. Defaults to workspace root.",
                        "default": ".",
                    },
                    "file_pattern": {
                        "type": "string",
                        "description": "Glob pattern for file names to search (e.g. '*.py'). Defaults to all text files.",
                        "default": "*",
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "Maximum number of matching lines to return.",
                        "default": 50,
                    },
                },
                "required": ["pattern"],
            },
            permission=PermissionCategory.READ_ONLY,
            requires_approval=False,
            is_safe_to_retry=True,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        import fnmatch
        from torq_code.workspace import is_excluded_dir, is_secret_path

        pattern = arguments.get("pattern", "")
        rel_path = arguments.get("path", ".")
        file_glob = arguments.get("file_pattern", "*")
        max_results = arguments.get("max_results", 50)

        if not pattern:
            return ToolResult(success=False, output="", error="pattern is required")

        try:
            if rel_path != ".":
                search_root = validate_workspace_access(workspace_root, rel_path)
            else:
                search_root = Path(workspace_root)

            matches: list[str] = []
            pattern_lower = pattern.lower()
            ws_root_resolved = Path(workspace_root).resolve()
            max_search_file_bytes = 512 * 1024  # 512 KB cap per file

            for root_dir, dirs, files in os.walk(search_root, followlinks=False):
                # Filter excluded directories and symlinks/junctions safely
                dirs[:] = [
                    d for d in dirs
                    if d != ".torq" and not is_excluded_dir(d) and not is_symlink_or_junction(Path(root_dir) / d)
                ]

                for filename in files:
                    if len(matches) >= max_results:
                        break

                    if not fnmatch.fnmatch(filename, file_glob):
                        continue

                    filepath = Path(root_dir) / filename

                    if is_symlink_or_junction(filepath) or is_secret_path(filepath) or is_binary_file(filepath):
                        continue

                    try:
                        resolved_file = filepath.resolve()
                        resolved_file.relative_to(ws_root_resolved)
                        if filepath.stat().st_size > max_search_file_bytes:
                            continue
                        rel = filepath.relative_to(ws_root_resolved)
                        content = filepath.read_text(encoding="utf-8", errors="replace")
                        for line_num, line in enumerate(content.splitlines(), 1):
                            if pattern_lower in line.lower():
                                matches.append(
                                    f"{rel}:{line_num}: {line.strip()[:200]}"
                                )
                                if len(matches) >= max_results:
                                    break
                    except (OSError, UnicodeDecodeError, ValueError):
                        continue

                if len(matches) >= max_results:
                    break

            if not matches:
                output = f"No matches found for '{pattern}'"
            else:
                output = f"Found {len(matches)} match(es):\n" + "\n".join(matches)
                if len(matches) >= max_results:
                    output += "\n... [results truncated]"

            return ToolResult(success=True, output=output)

        except Exception as e:
            return ToolResult(success=False, output="", error=str(e))


class SearchFilesTool(ToolHandler):
    """Tool to search for files by name/glob pattern in the workspace."""

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="search_files",
            description="Find files in the workspace matching a name or glob pattern (e.g. '*.py', 'test_*', 'config').",
            parameters={
                "type": "object",
                "properties": {
                    "pattern": {
                        "type": "string",
                        "description": "Filename pattern or glob to search for.",
                    },
                    "path": {
                        "type": "string",
                        "description": "Relative directory path to search within. Defaults to root.",
                        "default": ".",
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "Maximum number of files to return.",
                        "default": 50,
                    },
                },
                "required": ["pattern"],
            },
            permission=PermissionCategory.READ_ONLY,
            requires_approval=False,
            is_safe_to_retry=True,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        import fnmatch
        from torq_code.workspace import is_excluded_dir, is_secret_path

        pattern = arguments.get("pattern", "")
        rel_path = arguments.get("path", ".")
        max_results = arguments.get("max_results", 50)

        if not pattern:
            return ToolResult(success=False, output="", error="pattern is required")

        try:
            if rel_path != ".":
                search_root = validate_workspace_access(workspace_root, rel_path)
            else:
                search_root = Path(workspace_root)

            matches: list[str] = []
            pattern_lower = pattern.lower()
            use_glob = "*" in pattern or "?" in pattern or "[" in pattern
            ws_root_resolved = Path(workspace_root).resolve()

            for root_dir, dirs, files in os.walk(search_root, followlinks=False):
                dirs[:] = [
                    d for d in dirs
                    if d != ".torq" and not is_excluded_dir(d) and not is_symlink_or_junction(Path(root_dir) / d)
                ]

                for filename in files:
                    filepath = Path(root_dir) / filename
                    if is_symlink_or_junction(filepath) or is_secret_path(filepath):
                        continue

                    try:
                        filepath.resolve().relative_to(ws_root_resolved)
                    except (OSError, ValueError):
                        continue

                    matched = False
                    if use_glob:
                        matched = fnmatch.fnmatch(filename.lower(), pattern_lower)
                    else:
                        matched = pattern_lower in filename.lower()

                    if matched:
                        try:
                            rel = filepath.relative_to(ws_root_resolved)
                        except ValueError:
                            continue
                        matches.append(str(rel).replace("\\", "/"))
                        if len(matches) >= max_results:
                            break

                if len(matches) >= max_results:
                    break

            if not matches:
                output = f"No files matched pattern '{pattern}'."
            else:
                output = f"Found {len(matches)} matching file(s):\n" + "\n".join(matches)

            return ToolResult(success=True, output=output)
        except Exception as e:
            return ToolResult(success=False, output="", error=str(e))


class SearchCodeTool(ToolHandler):
    """Alias for search_in_files for direct semantic and code pattern searching."""

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="search_code",
            description="Search for code snippets, function names, classes, or text across source files in the workspace.",
            parameters={
                "type": "object",
                "properties": {
                    "pattern": {
                        "type": "string",
                        "description": "The code text or keyword to search for.",
                    },
                    "path": {
                        "type": "string",
                        "description": "Relative directory path to search within.",
                        "default": ".",
                    },
                    "file_pattern": {
                        "type": "string",
                        "description": "File glob filter (e.g., '*.py', '*.js').",
                        "default": "*",
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "Maximum number of matching lines to return.",
                        "default": 50,
                    },
                },
                "required": ["pattern"],
            },
            permission=PermissionCategory.READ_ONLY,
            requires_approval=False,
            is_safe_to_retry=True,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        search_tool = SearchInFilesTool()
        return await search_tool.execute(arguments, workspace_root=workspace_root)
