"""Workspace security — path confinement, secret filtering, and access control.

All file access goes through these checks before reaching the filesystem.
"""

from __future__ import annotations

import os
import re
import logging
import stat
from pathlib import Path, PurePosixPath, PureWindowsPath

from torq_code.errors import (
    PathTraversalError,
    SecretAccessError,
    FileTooLargeError,
    WorkspaceError,
)

logger = logging.getLogger(__name__)

# Files and patterns that must NEVER be read or sent to models
SECRET_PATTERNS: set[str] = {
    ".env",
    ".env.local",
    ".env.development",
    ".env.production",
    ".env.staging",
    ".env.test",
    ".npmrc",
    ".pypirc",
    ".netrc",
    ".htpasswd",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
}

SECRET_EXTENSIONS: set[str] = {
    ".pem", ".key", ".p12", ".pfx", ".jks",
    ".keystore", ".crt", ".cer",
}

SECRET_DIRECTORIES: set[str] = {
    ".ssh", ".gnupg", ".aws", ".azure", ".gcloud",
    ".config", ".kube",
}

# Directories excluded from default exploration
EXCLUDED_DIRS: set[str] = {
    ".git", ".venv", "venv", "ENV", "env",
    "node_modules", "__pycache__", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".tox",
    ".eggs", "htmlcov",
    ".next", ".nuxt", ".output", ".torq",
}

# Binary/unsupported file extensions
BINARY_EXTENSIONS: set[str] = {
    ".exe", ".dll", ".so", ".dylib", ".bin",
    ".obj", ".o", ".a", ".lib",
    ".pyc", ".pyo", ".class",
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".svg",
    ".mp3", ".mp4", ".avi", ".mov", ".mkv",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx",
    ".db", ".sqlite", ".sqlite3",
    ".whl", ".egg",
}


def canonicalize_workspace_path(workspace_root: str, path_input: str) -> str:
    """Return a normalized, forward-slash workspace-relative path string.

    Authoritative resolver for:
    - Relative paths: 'calculator/cli.py', './calculator/cli.py'
    - Windows backslashes: 'calculator\\cli.py'
    - Windows absolute paths: 'E:\\Aiver\\TORQ\\SampleTest1\\calculator\\cli.py'
    - Snapshot paths: 'E:\\Aiver\\TORQ\\SampleTest1\\.torq\\snapshots\\run-001\\calculator\\cli.py'
    - Redundant slashes and dot prefixes: './/calculator/cli.py'
    
    Returns clean canonical relative path like 'calculator/cli.py'.
    Never confuses 'calculator.py', 'calculator/cli.py', and 'calculator/core.py'.
    """
    if not path_input:
        return ""

    clean = str(path_input).strip().strip("'\"")
    clean_norm = clean.replace("\\", "/")

    if clean_norm in ("", ".", "/"):
        return "."

    ws_path = Path(workspace_root).resolve()
    ws_str = str(ws_path).replace("\\", "/").rstrip("/")

    # Check if workspace_root is inside an isolated snapshot (.torq/snapshots/<run_id>)
    project_root_str: str | None = None
    if ".torq/snapshots" in ws_str:
        idx = ws_str.find("/.torq/snapshots")
        if idx != -1:
            project_root_str = ws_str[:idx]

    # 1. Path starts with workspace root (e.g. inside snapshot or real root)
    if clean_norm.lower().startswith(ws_str.lower() + "/"):
        rel = clean_norm[len(ws_str) + 1:]
        if rel.startswith(".torq/snapshots/"):
            parts = rel.split("/", 3)
            if len(parts) >= 4:
                rel = parts[3]
        return rel.lstrip("/").rstrip("/")

    # 2. Path starts with parent project root (when executing in a snapshot)
    if project_root_str and clean_norm.lower().startswith(project_root_str.lower() + "/"):
        rel = clean_norm[len(project_root_str) + 1:]
        if rel.startswith(".torq/snapshots/"):
            parts = rel.split("/", 3)
            if len(parts) >= 4:
                rel = parts[3]
        return rel.lstrip("/").rstrip("/")

    # 3. Path starts with .torq/snapshots/
    if clean_norm.startswith(".torq/snapshots/"):
        parts = clean_norm.split("/", 3)
        if len(parts) >= 4:
            clean_norm = parts[3]

    # 3. Path starts with project directory name (e.g. 'SampleTest1/calculator/cli.py')
    ws_name = ws_path.name
    if project_root_str:
        ws_name = Path(project_root_str).name
    if clean_norm.lower().startswith(ws_name.lower() + "/"):
        rel = clean_norm[len(ws_name) + 1:]
        return rel.lstrip("/").rstrip("/")

    # 4. Handle leading ./ or /
    while clean_norm.startswith("./"):
        clean_norm = clean_norm[2:]
    clean_norm = clean_norm.lstrip("/").rstrip("/")

    return clean_norm


def is_symlink_or_junction(path: Path) -> bool:
    """Detect POSIX symlinks as well as Windows NTFS junctions and reparse points."""
    try:
        if path.is_symlink():
            return True
        st = os.lstat(path)
        file_attrs = getattr(st, "st_file_attributes", 0)
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        if file_attrs & reparse_flag:
            return True
    except OSError:
        return False
    return False


def resolve_safe_path(workspace_root: str, relative_path: str) -> Path:
    """Resolve a relative or absolute path safely within the workspace.

    Blocks directory traversal, Windows drive/UNC/ADS escapes, and symlinks or
    Windows junctions inside workspace path segments.

    Raises:
        PathTraversalError: If the path would escape the workspace or traverses links.
    """
    if "\x00" in (relative_path or ""):
        raise PathTraversalError("Path contains null byte. Traversal blocked.")

    root = Path(workspace_root).resolve()
    canonical_rel = canonicalize_workspace_path(workspace_root, relative_path)

    if canonical_rel == ".":
        return root

    # Block unresolved Windows drive specs, UNC prefixes, or NTFS alternate data streams
    if canonical_rel.startswith("/") or PureWindowsPath(canonical_rel).drive or ":" in canonical_rel:
        raise PathTraversalError(
            f"Path '{relative_path}' resolves outside workspace boundary. Traversal blocked."
        )

    # Strict traversal and symlink/junction check on canonical segments
    parts = [p for p in canonical_rel.split("/") if p]
    depth = 0
    current = root
    for part in parts:
        if part == "..":
            depth -= 1
            if depth < 0:
                raise PathTraversalError(
                    f"Path '{relative_path}' resolves outside workspace boundary. Traversal blocked."
                )
            current = current.parent
        elif part != ".":
            depth += 1
            current = current / part
            if os.path.lexists(current) and is_symlink_or_junction(current):
                raise PathTraversalError(
                    f"Path '{relative_path}' traverses symlink or junction '{part}'. Access blocked."
                )

    target = (root / canonical_rel).resolve()

    # Check the resolved path is under the workspace root
    try:
        target.relative_to(root)
    except ValueError:
        raise PathTraversalError(
            f"Path '{relative_path}' resolves outside workspace boundary. Traversal blocked."
        )

    return target


def validate_safe_identifier(value: str, label: str = "identifier") -> str:
    """Validate run_id / session_id strictly against traversal and path separators."""
    if not isinstance(value, str):
        raise PathTraversalError(f"Invalid {label}: expected string.")
    cleaned = value.strip()
    if (
        not cleaned
        or len(cleaned) > 64
        or ".." in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or "\x00" in cleaned
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", cleaned)
    ):
        raise PathTraversalError(
            f"Invalid {label} '{value}': must match [A-Za-z0-9][A-Za-z0-9_.-]{{0,63}} without traversal."
        )
    return cleaned


def is_secret_path(path: Path) -> bool:
    """Check if a path refers to a secret/sensitive file or directory.

    Normalizes trailing spaces and dots because Win32 file APIs strip them
    during open, preventing '.env ' or '.env.' bypasses.
    """
    name_norm = path.name.strip().rstrip(". ").lower()

    # Check exact filename matches and .env.* variants
    if name_norm in SECRET_PATTERNS or name_norm.startswith(".env."):
        return True

    # Check extensions
    for ext in SECRET_EXTENSIONS:
        if name_norm.endswith(ext):
            return True

    # Check if any parent or path segment is a secret directory or exact secret filename
    for part in path.parts:
        part_norm = part.strip().rstrip(". ").lower()
        if part_norm in SECRET_DIRECTORIES or part_norm in SECRET_PATTERNS or part_norm.startswith(".env."):
            return True

    # Check for common credential file patterns
    credential_keywords = {"credentials", "secret", "token", "password", "auth"}
    for keyword in credential_keywords:
        if keyword in name_norm and not name_norm.endswith((".py", ".ts", ".js", ".md")):
            return True

    return False


def is_excluded_dir(dir_name: str) -> bool:
    """Check if a directory should be excluded from exploration."""
    return dir_name.lower() in {d.lower() for d in EXCLUDED_DIRS}


def is_binary_file(path: Path) -> bool:
    """Check if a file appears to be binary based on extension."""
    return path.suffix.lower() in BINARY_EXTENSIONS


def check_file_size(path: Path, max_bytes: int) -> None:
    """Check if a file exceeds the size limit.

    Raises:
        FileTooLargeError: If the file is too large.
    """
    try:
        size = path.stat().st_size
        if size > max_bytes:
            raise FileTooLargeError(
                f"File '{path.name}' is {size:,} bytes, exceeding the "
                f"{max_bytes:,} byte limit."
            )
    except OSError as e:
        raise WorkspaceError(f"Cannot stat file '{path.name}': {e}")


def validate_workspace_access(
    workspace_root: str,
    relative_path: str,
    *,
    max_file_bytes: int = 102400,
    allow_secrets: bool = False,
    allow_binary: bool = False,
) -> Path:
    """Full validation chain for workspace file access.

    Returns the resolved safe path if all checks pass.

    Raises:
        PathTraversalError: Path escapes workspace.
        SecretAccessError: Path is a secret file.
        FileTooLargeError: File exceeds size limit.
        WorkspaceError: Other workspace issues.
    """
    resolved = resolve_safe_path(workspace_root, relative_path)

    if not allow_secrets and is_secret_path(resolved):
        raise SecretAccessError(
            f"Access to '{resolved.name}' blocked: "
            f"file appears to contain secrets or credentials."
        )

    if resolved.is_file():
        if not allow_binary and is_binary_file(resolved):
            raise WorkspaceError(
                f"File '{resolved.name}' appears to be a binary file. "
                f"Binary files are not supported for reading."
            )
        check_file_size(resolved, max_file_bytes)

    return resolved


def validate_workspace_write_access(
    workspace_root: str,
    relative_path: str,
    *,
    allow_protected_metadata: bool = False,
) -> Path:
    """Authoritative write-boundary validation for all mutation tools.

    Enforces workspace containment, symlink/junction denial, secret write
    prohibition, and protection of internal `.torq`/`.git`/`.venv` metadata.
    """
    canonical_rel = canonicalize_workspace_path(workspace_root, relative_path)
    resolved = resolve_safe_path(workspace_root, relative_path)

    # Check both resolved path and relative segments for secrets
    if is_secret_path(resolved) or is_secret_path(Path(canonical_rel)):
        raise SecretAccessError(
            f"Write to '{relative_path}' blocked: target matches protected secret or credential policy."
        )

    if not allow_protected_metadata:
        protected = {".torq", ".git", ".venv", ".torq_meta"}
        rel_parts = [p.lower() for p in Path(canonical_rel).parts]
        if any(p in protected for p in rel_parts):
            raise WorkspaceError(
                f"Write to protected metadata path '{relative_path}' is blocked."
            )

    if os.path.lexists(resolved) and is_symlink_or_junction(resolved):
        raise PathTraversalError(
            f"Target '{relative_path}' is a symlink or junction. Modification blocked."
        )

    return resolved


def get_workspace_tree(
    workspace_root: str,
    *,
    max_depth: int = 3,
    max_entries: int = 200,
) -> list[str]:
    """Get a filtered directory tree of the workspace.

    Excludes secret directories, binary caches, symlinks/junctions, and other
    uninteresting directories. Returns relative paths.
    """
    root = Path(workspace_root).resolve()
    entries: list[str] = []

    def _walk(current: Path, depth: int) -> None:
        if depth > max_depth or len(entries) >= max_entries:
            return

        try:
            items = sorted(current.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except PermissionError:
            return

        for item in items:
            if len(entries) >= max_entries:
                entries.append("... [truncated]")
                return

            if is_symlink_or_junction(item):
                continue

            name = item.name

            if item.is_dir():
                if is_excluded_dir(name):
                    continue
                rel = str(item.relative_to(root)).replace("\\", "/")
                entries.append(f"{rel}/")
                _walk(item, depth + 1)
            else:
                if is_secret_path(item):
                    continue
                rel = str(item.relative_to(root)).replace("\\", "/")
                entries.append(rel)

    _walk(root, 0)
    return entries
