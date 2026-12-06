"""Controlled file mutation tools for TORQ CODE.

Includes:
- create_file: create a new file (rejects if file already exists)
- write_file: write/overwrite file with diff preview and approval requirement
- apply_patch: apply targeted string replacement with diff preview and approval requirement

All file operations are confined to the workspace boundary and reject sensitive paths.
"""

from __future__ import annotations

import difflib
import fnmatch
import os
from pathlib import Path
import shutil
import stat
from typing import Any

from torq_code.errors import ToolExecutionError, ToolPermissionError, WorkspaceError
from torq_code.tools import PermissionCategory, ToolHandler, ToolMetadata, ToolResult
from torq_code.workspace import (
    is_secret_path,
    is_symlink_or_junction,
    validate_workspace_write_access,
)


def generate_unified_diff(original: str, modified: str, file_name: str) -> str:
    """Generate a readable unified diff between original and modified text."""
    orig_lines = original.splitlines(keepends=True)
    mod_lines = modified.splitlines(keepends=True)
    diff = difflib.unified_diff(
        orig_lines,
        mod_lines,
        fromfile=f"a/{file_name}",
        tofile=f"b/{file_name}",
        lineterm="\n",
    )
    return "".join(diff)


class CreateFileTool(ToolHandler):
    """Tool to create a brand new file in the workspace."""

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="create_file",
            description="Create a new file in the workspace. Will fail if the file already exists.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path for the new file.",
                    },
                    "content": {
                        "type": "string",
                        "description": "Text content to write into the file.",
                    },
                },
                "required": ["path", "content"],
            },
            permission=PermissionCategory.CONTROLLED_WRITE,
            requires_approval=False,  # New files in workspace are previewed/allowed
            is_safe_to_retry=False,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        rel_path = arguments.get("path", "")
        content = arguments.get("content", "")

        if not rel_path:
            return ToolResult(success=False, output="", error="path is required")

        try:
            target_path = validate_workspace_write_access(workspace_root, rel_path)

            if target_path.exists():
                return ToolResult(
                    success=False,
                    output="",
                    error=f"File '{rel_path}' already exists. Use 'write_file' or 'apply_patch' instead.",
                )

            # Ensure parent directories exist and re-verify before final write (TOCTOU guard)
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path = validate_workspace_write_access(workspace_root, rel_path)
            target_path.write_text(content, encoding="utf-8")

            return ToolResult(
                success=True,
                output=f"Successfully created file '{rel_path}' ({len(content)} characters).",
                artifacts=[rel_path],
            )
        except Exception as e:
            return ToolResult(success=False, output="", error=str(e))


class WriteFileTool(ToolHandler):
    """Tool to overwrite or write a file with diff preview and approval."""

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="write_file",
            description="Write or overwrite a file in the workspace. Requires human approval for existing files.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path of the file to write.",
                    },
                    "content": {
                        "type": "string",
                        "description": "Complete new text content for the file.",
                    },
                },
                "required": ["path", "content"],
            },
            permission=PermissionCategory.CONTROLLED_WRITE,
            requires_approval=True,  # Overwrites require explicit approval
            is_safe_to_retry=False,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        rel_path = arguments.get("path", "")
        content = arguments.get("content", "")

        if not rel_path:
            return ToolResult(success=False, output="", error="path is required")

        try:
            target_path = validate_workspace_write_access(workspace_root, rel_path)

            original_content = ""
            if target_path.exists():
                original_content = target_path.read_text(encoding="utf-8", errors="replace")

            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path = validate_workspace_write_access(workspace_root, rel_path)
            target_path.write_text(content, encoding="utf-8")

            diff = generate_unified_diff(original_content, content, rel_path)

            return ToolResult(
                success=True,
                output=f"Successfully updated '{rel_path}'.\nDiff:\n{diff if diff else '(no change)'}",
                artifacts=[rel_path],
            )
        except Exception as e:
            return ToolResult(success=False, output="", error=str(e))


class ApplyPatchTool(ToolHandler):
    """Tool to perform targeted find-and-replace patches on existing files."""

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="apply_patch",
            description="Apply a targeted string replacement patch to an existing file. Requires human approval.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path of the file to patch.",
                    },
                    "target_content": {
                        "type": "string",
                        "description": "Exact existing text snippet to replace.",
                    },
                    "replacement_content": {
                        "type": "string",
                        "description": "Replacement text to substitute in place of target_content.",
                    },
                },
                "required": ["path", "target_content", "replacement_content"],
            },
            permission=PermissionCategory.CONTROLLED_WRITE,
            requires_approval=True,
            is_safe_to_retry=False,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        rel_path = arguments.get("path", "")
        target_content = arguments.get("target_content", "")
        replacement_content = arguments.get("replacement_content", "")

        if not rel_path or not target_content:
            return ToolResult(
                success=False,
                output="",
                error="path and target_content are required.",
            )

        try:
            target_path = validate_workspace_write_access(workspace_root, rel_path)
            if not target_path.exists():
                return ToolResult(
                    success=False,
                    output="",
                    error=f"File '{rel_path}' does not exist to patch. Use 'create_file' to create it first.",
                )

            original = target_path.read_text(encoding="utf-8", errors="replace")

            # Try exact match first
            actual_target = target_content
            if actual_target not in original:
                # Try CRLF/LF normalization
                original_norm = original.replace("\r\n", "\n")
                target_norm = target_content.replace("\r\n", "\n")
                if target_norm in original_norm:
                    original = original_norm
                    actual_target = target_norm
                elif target_norm.rstrip("\n") in original_norm:
                    # Tolerance for trailing newline difference
                    actual_target = target_norm.rstrip("\n")
                    original = original_norm

            count = original.count(actual_target)
            if count == 0:
                return ToolResult(
                    success=False,
                    output="",
                    error=f"target_content not found in '{rel_path}'. Verify exact characters and whitespace.",
                )
            if count > 1:
                return ToolResult(
                    success=False,
                    output="",
                    error=f"target_content matched {count} times in '{rel_path}'. Provide a more specific snippet.",
                )

            modified = original.replace(actual_target, replacement_content, 1)
            target_path.write_text(modified, encoding="utf-8")

            diff = generate_unified_diff(original, modified, rel_path)

            return ToolResult(
                success=True,
                output=f"Successfully patched '{rel_path}'.\nDiff:\n{diff}",
                artifacts=[rel_path],
            )
        except Exception as e:
            return ToolResult(success=False, output="", error=str(e))


class EditFileTool(ToolHandler):
    """Tool to edit an existing file by replacing a unique target text block with replacement text."""

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="edit_file",
            description="Replace exact target text with replacement text in an existing file. Preserves all surrounding code.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path of the file to edit.",
                    },
                    "target": {
                        "type": "string",
                        "description": "The exact character sequence to replace, including whitespace.",
                    },
                    "replacement": {
                        "type": "string",
                        "description": "The content to replace the target with.",
                    },
                },
                "required": ["path", "target", "replacement"],
            },
            permission=PermissionCategory.CONTROLLED_WRITE,
            requires_approval=True,
            is_safe_to_retry=True,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        rel_path = arguments.get("path", "")
        target = arguments.get("target") or arguments.get("target_content", "")
        replacement = arguments.get("replacement") or arguments.get("replacement_content", "")

        patch_tool = ApplyPatchTool()
        return await patch_tool.execute(
            {
                "path": rel_path,
                "target_content": target,
                "replacement_content": replacement,
            },
            workspace_root=workspace_root,
        )


class RenameFileTool(ToolHandler):
    """Tool to safely rename or move a file/directory within workspace."""

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="rename_file",
            description="Rename or move a file or directory within the workspace boundaries.",
            parameters={
                "type": "object",
                "properties": {
                    "source_path": {
                        "type": "string",
                        "description": "Current relative path of the file or directory.",
                    },
                    "target_path": {
                        "type": "string",
                        "description": "New relative path of the file or directory.",
                    },
                },
                "required": ["source_path", "target_path"],
            },
            permission=PermissionCategory.CONTROLLED_WRITE,
            requires_approval=True,
            is_safe_to_retry=False,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        src_rel = arguments.get("source_path", "")
        dst_rel = arguments.get("target_path", "")

        if not src_rel or not dst_rel:
            return ToolResult(success=False, output="", error="source_path and target_path are required.")

        try:
            src = validate_workspace_write_access(workspace_root, src_rel)
            dst = validate_workspace_write_access(workspace_root, dst_rel)

            if not src.exists():
                return ToolResult(success=False, output="", error=f"Source path '{src_rel}' does not exist.")
            if dst.exists():
                return ToolResult(success=False, output="", error=f"Target path '{dst_rel}' already exists.")

            dst.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dst)

            return ToolResult(
                success=True,
                output=f"Successfully renamed '{src_rel}' to '{dst_rel}'.",
                artifacts=[dst_rel],
            )
        except Exception as e:
            return ToolResult(success=False, output="", error=str(e))


class CreateDirectoryTool(ToolHandler):
    """Tool to create a directory in the workspace."""

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="create_directory",
            description="Create a directory and any necessary parent directories inside the workspace.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative directory path to create.",
                    },
                },
                "required": ["path"],
            },
            permission=PermissionCategory.CONTROLLED_WRITE,
            requires_approval=False,
            is_safe_to_retry=True,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        rel_path = arguments.get("path", "")
        if not rel_path:
            return ToolResult(success=False, output="", error="path is required.")

        try:
            target = validate_workspace_write_access(workspace_root, rel_path)
            target.mkdir(parents=True, exist_ok=True)
            target = validate_workspace_write_access(workspace_root, rel_path)
            return ToolResult(
                success=True,
                output=f"Successfully created directory '{rel_path}'.",
                artifacts=[rel_path],
            )
        except Exception as e:
            return ToolResult(success=False, output="", error=str(e))


def _handle_remove_readonly(func, path, exc_info):
    """Clear readonly bit and retry file deletion on Windows."""
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except Exception:
        pass


def _is_protected_path(rel_path: str) -> bool:
    """Check if the path targets protected metadata or environment directories."""
    norm = rel_path.strip().replace("\\", "/").strip("/")
    parts = [p.lower() for p in norm.split("/") if p]
    protected = {".torq", ".git", ".venv", ".env", ".torq_meta"}
    return any(p in protected for p in parts)


class DeleteFileTool(ToolHandler):
    """Tool to safely delete a single file within the workspace."""

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="delete_file",
            description="Delete a single file in the workspace. Cannot delete directories.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path of the single file to delete.",
                    },
                    "recursive": {
                        "type": "boolean",
                        "description": "If true and path is a directory, recursively deletes it (legacy compatibility).",
                        "default": False,
                    },
                },
                "required": ["path"],
            },
            permission=PermissionCategory.DANGEROUS,
            requires_approval=True,
            is_safe_to_retry=False,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        rel_path = arguments.get("path", "")
        recursive = arguments.get("recursive", False)

        if not rel_path or rel_path.strip() in (".", "/", "\\", ""):
            return ToolResult(success=False, output="", error="Cannot delete the workspace root.")

        if _is_protected_path(rel_path):
            return ToolResult(success=False, output="", error=f"Cannot delete protected path '{rel_path}'.")

        try:
            target = validate_workspace_write_access(workspace_root, rel_path)
            if not target.exists():
                return ToolResult(success=False, output="", error=f"Path '{rel_path}' does not exist.")

            if target.is_dir():
                if recursive:
                    shutil.rmtree(target, onerror=_handle_remove_readonly)
                    return ToolResult(
                        success=True,
                        output=f"Successfully deleted directory '{rel_path}' recursively.",
                        artifacts=[rel_path],
                    )
                else:
                    return ToolResult(
                        success=False,
                        output="",
                        error=(
                            f"Cannot delete '{rel_path}' with delete_file because it is a directory. "
                            "Use delete_directory for empty directories or delete_directory_recursive for directories with contents."
                        ),
                    )

            try:
                target.unlink()
            except PermissionError:
                os.chmod(target, stat.S_IWRITE)
                target.unlink()

            return ToolResult(
                success=True,
                output=f"Successfully deleted file '{rel_path}'.",
                artifacts=[rel_path],
            )
        except Exception as e:
            return ToolResult(success=False, output="", error=str(e))


class DeleteDirectoryTool(ToolHandler):
    """Tool to safely delete an empty directory within the workspace."""

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="delete_directory",
            description="Delete an empty directory within the workspace. For non-empty directories, use delete_directory_recursive.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path of the empty directory to delete.",
                    },
                },
                "required": ["path"],
            },
            permission=PermissionCategory.DANGEROUS,
            requires_approval=True,
            is_safe_to_retry=False,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        rel_path = arguments.get("path", "")

        if not rel_path or rel_path.strip() in (".", "/", "\\", ""):
            return ToolResult(success=False, output="", error="Cannot delete the workspace root.")

        if _is_protected_path(rel_path):
            return ToolResult(success=False, output="", error=f"Cannot delete protected path '{rel_path}'.")

        try:
            target = validate_workspace_write_access(workspace_root, rel_path)
            if not target.exists():
                return ToolResult(success=False, output="", error=f"Directory '{rel_path}' does not exist.")

            if not target.is_dir():
                return ToolResult(
                    success=False,
                    output="",
                    error=f"Cannot delete '{rel_path}' with delete_directory because it is a file. Use delete_file instead.",
                )

            contents = list(target.iterdir())
            if contents:
                return ToolResult(
                    success=False,
                    output="",
                    error=(
                        f"Directory '{rel_path}' is not empty ({len(contents)} item(s) found). "
                        "Use delete_directory_recursive to delete non-empty directories."
                    ),
                )

            target.rmdir()
            return ToolResult(
                success=True,
                output=f"Successfully deleted empty directory '{rel_path}'.",
                artifacts=[rel_path],
            )
        except Exception as e:
            return ToolResult(success=False, output="", error=str(e))


class DeleteDirectoryRecursiveTool(ToolHandler):
    """Tool to safely delete a directory and all its contents with optional preservation patterns."""

    def get_metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name="delete_directory_recursive",
            description="Recursively delete a directory and all its contents in the workspace. Supports optional preserve_patterns to keep specific files.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path of the directory to recursively delete.",
                    },
                    "preserve_patterns": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional list of glob patterns or file names to preserve from deletion (e.g. ['calculator.py', '*.md']).",
                    },
                },
                "required": ["path"],
            },
            permission=PermissionCategory.DANGEROUS,
            requires_approval=True,
            is_safe_to_retry=False,
        )

    async def execute(self, arguments: dict[str, Any], workspace_root: str) -> ToolResult:
        rel_path = arguments.get("path", "")
        preserve_patterns = arguments.get("preserve_patterns") or []

        if not rel_path or rel_path.strip() in (".", "/", "\\", ""):
            return ToolResult(success=False, output="", error="Cannot delete the workspace root.")

        if _is_protected_path(rel_path):
            return ToolResult(success=False, output="", error=f"Cannot delete protected path '{rel_path}'.")

        try:
            target = validate_workspace_write_access(workspace_root, rel_path)
            if not target.exists():
                return ToolResult(success=False, output="", error=f"Path '{rel_path}' does not exist.")

            if not target.is_dir():
                # Target is a single file
                try:
                    target.unlink()
                except PermissionError:
                    os.chmod(target, stat.S_IWRITE)
                    target.unlink()
                return ToolResult(
                    success=True,
                    output=f"Successfully deleted '{rel_path}'.",
                    artifacts=[rel_path],
                )

            # Reject if directory tree contains nested protected metadata (.torq, .git, .env, .venv) or junctions
            ws_res = Path(workspace_root).resolve()
            for root_walk, dirs_walk, files_walk in os.walk(target, followlinks=False):
                for d_name in dirs_walk:
                    d_path = Path(root_walk) / d_name
                    rel_d = str(d_path.relative_to(ws_res)).replace("\\", "/")
                    if is_symlink_or_junction(d_path) or _is_protected_path(rel_d):
                        return ToolResult(
                            success=False,
                            output="",
                            error=f"Cannot recursively delete '{rel_path}': contains protected or symlinked subtree '{rel_d}'.",
                        )
                for f_name in files_walk:
                    f_path = Path(root_walk) / f_name
                    rel_f = str(f_path.relative_to(ws_res)).replace("\\", "/")
                    if is_symlink_or_junction(f_path) or _is_protected_path(rel_f) or is_secret_path(f_path):
                        return ToolResult(
                            success=False,
                            output="",
                            error=f"Cannot recursively delete '{rel_path}': contains protected secret file '{rel_f}'.",
                        )

            if preserve_patterns:
                # Walk all files inside target and delete only non-preserved ones
                preserved_count = 0
                deleted_count = 0

                for root, dirs, files in os.walk(target, topdown=False, followlinks=False):
                    dirs[:] = [d for d in dirs if not is_symlink_or_junction(Path(root) / d)]
                    for f in files:
                        file_path = Path(root) / f
                        rel_file = str(file_path.relative_to(target)).replace("\\", "/")
                        file_name = file_path.name

                        should_preserve = any(
                            fnmatch.fnmatch(file_name, pat) or fnmatch.fnmatch(rel_file, pat)
                            for pat in preserve_patterns
                        )

                        if should_preserve:
                            preserved_count += 1
                        else:
                            try:
                                file_path.unlink()
                            except PermissionError:
                                os.chmod(file_path, stat.S_IWRITE)
                                file_path.unlink()
                            deleted_count += 1

                    # Remove empty subdirectories
                    for d in dirs:
                        dir_path = Path(root) / d
                        try:
                            if not any(dir_path.iterdir()):
                                dir_path.rmdir()
                        except Exception:
                            pass

                # If the root target directory is now empty, remove it as well
                if not any(target.iterdir()):
                    target.rmdir()
                    return ToolResult(
                        success=True,
                        output=f"Successfully deleted directory '{rel_path}' recursively ({deleted_count} files deleted).",
                        artifacts=[rel_path],
                    )
                else:
                    return ToolResult(
                        success=True,
                        output=(
                            f"Cleaned directory '{rel_path}': deleted {deleted_count} file(s), "
                            f"preserved {preserved_count} file(s) matching {preserve_patterns}."
                        ),
                        artifacts=[rel_path],
                    )
            else:
                shutil.rmtree(target, onerror=_handle_remove_readonly)
                return ToolResult(
                    success=True,
                    output=f"Successfully deleted directory '{rel_path}' and all contents.",
                    artifacts=[rel_path],
                )
        except Exception as e:
            return ToolResult(success=False, output="", error=str(e))
