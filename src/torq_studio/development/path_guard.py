"""Central PathGuard security boundary for all Phase 5 workspace reads and writes."""

from __future__ import annotations

import fnmatch
import os
import re
import urllib.parse
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING

from torq_code.workspace import (
    canonicalize_workspace_path,
    is_secret_path,
    is_symlink_or_junction,
)
from torq_studio.errors import WorkspaceSecurityError

if TYPE_CHECKING:
    from torq_studio.development.workspace_policy import WorkspacePolicy

_WINDOWS_RESERVED_DEVICES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

_WINDOWS_DRIVE_RE = re.compile(r"^[a-zA-Z]:")
_PROTECTED_METADATA_DIRS = frozenset({".torq", ".git", ".venv", ".torq_meta", ".ssh", ".aws"})


class PathGuard:
    """Authoritative canonical path validator enforcing fail-closed workspace isolation."""

    def __init__(self, policy: WorkspacePolicy) -> None:
        self.policy = policy
        self.root: Path = policy.authorized_project_root.resolve()

    @staticmethod
    def _normalize_raw_input(raw_path: str) -> str:
        if not isinstance(raw_path, str):
            raise WorkspaceSecurityError("Path must be a string.", safe_detail="invalid path type")
        if "\x00" in raw_path or any(ord(ch) < 32 for ch in raw_path):
            raise WorkspaceSecurityError(
                "Path contains null byte or control character.",
                path=repr(raw_path),
                safe_detail="control character blocked",
            )
        if raw_path != raw_path.strip():
            raise WorkspaceSecurityError(
                f"Path '{raw_path}' cannot have leading or trailing whitespace.",
                path=raw_path,
                safe_detail="whitespace path blocked",
            )
        trimmed = raw_path
        if not trimmed:
            raise WorkspaceSecurityError("Path cannot be empty.", safe_detail="empty path")

        # Detect encoded traversal or encoded separators before normalization
        decoded_once = urllib.parse.unquote(trimmed)
        decoded_twice = urllib.parse.unquote(decoded_once)
        for candidate in (trimmed, decoded_once, decoded_twice):
            if "\x00" in candidate:
                raise WorkspaceSecurityError(
                    "Encoded null byte in path blocked.", safe_detail="encoded null byte"
                )
            lowered = trimmed.lower()
            if "%2e" in lowered or "%2f" in lowered or "%5c" in lowered or "%00" in lowered:
                raise WorkspaceSecurityError(
                    f"Percent-encoded traversal tokens are forbidden in path '{raw_path}'.",
                    path=raw_path,
                    safe_detail="encoded traversal blocked",
                )

        # Reject UNC / extended-length paths / home tilde expansion / drive prefixes
        slash_form = trimmed.replace("\\", "/")
        if slash_form.startswith("//") or slash_form.startswith("\\\\"):
            raise WorkspaceSecurityError(
                f"UNC or network share path '{raw_path}' is forbidden.",
                path=raw_path,
                safe_detail="unc path blocked",
            )
        if trimmed.startswith("~"):
            raise WorkspaceSecurityError(
                f"Home directory path '{raw_path}' is forbidden.",
                path=raw_path,
                safe_detail="home escape blocked",
            )
        return trimmed

    def _to_canonical_relative(self, raw_path: str, *, allow_root: bool) -> str:
        trimmed = self._normalize_raw_input(raw_path)
        slash_form = trimmed.replace("\\", "/")

        # Reject absolute Unix-like paths or drive-letter paths
        is_drive = bool(_WINDOWS_DRIVE_RE.match(trimmed))
        if (
            slash_form.startswith("/")
            or is_drive
            or PureWindowsPath(trimmed).drive
            or PureWindowsPath(trimmed).is_absolute()
        ):
            candidate = Path(trimmed).expanduser()
            for blocked in self.policy.effective_blocked_external_roots():
                try:
                    candidate.resolve().relative_to(blocked)
                    raise WorkspaceSecurityError(
                        f"Path '{raw_path}' targets protected external directory '{blocked}'.",
                        path=raw_path,
                        safe_detail="blocked external directory",
                    )
                except ValueError:
                    pass
            remainder = slash_form.split("/", 1)[-1] if is_drive else slash_form
            if ":" in remainder:
                raise WorkspaceSecurityError(
                    f"Alternate Data Stream or ':' syntax blocked in '{raw_path}'.",
                    path=raw_path,
                    safe_detail="ads blocked",
                )
            raise WorkspaceSecurityError(
                f"Absolute path '{raw_path}' is forbidden; use workspace-relative paths.",
                path=raw_path,
                safe_detail="absolute path blocked",
            )

        if ":" in slash_form:
            raise WorkspaceSecurityError(
                f"NTFS Alternate Data Stream or colon syntax blocked in '{raw_path}'.",
                path=raw_path,
                safe_detail="ads blocked",
            )

        raw_segments = [seg for seg in slash_form.split("/") if seg]
        depth = 0
        for seg in raw_segments:
            if seg == ".":
                continue
            if seg == "..":
                depth -= 1
                if depth < 0:
                    raise WorkspaceSecurityError(
                        f"Parent traversal '..' escapes workspace in '{raw_path}'.",
                        path=raw_path,
                        safe_detail="parent traversal blocked",
                    )
                continue
            self._validate_segment(seg, raw_path)
            depth += 1

        canonical = canonicalize_workspace_path(str(self.root), slash_form)
        if not canonical or canonical == ".":
            if allow_root:
                return "."
            raise WorkspaceSecurityError(
                f"Path '{raw_path}' resolves to workspace root directory rather than a file.",
                path=raw_path,
                safe_detail="root path not file",
            )

        # Normalize away '.' segments again cleanly
        clean_parts = [p for p in canonical.split("/") if p and p != "."]
        if any(p == ".." for p in clean_parts):
            raise WorkspaceSecurityError(
                f"Traversal segment detected in canonical path '{canonical}'.",
                path=raw_path,
                safe_detail="traversal blocked",
            )
        for seg in clean_parts:
            self._validate_segment(seg, raw_path)
        return "/".join(clean_parts)

    @staticmethod
    def _validate_segment(segment: str, raw_path: str) -> None:
        if segment != segment.rstrip(". "):
            raise WorkspaceSecurityError(
                f"Path segment '{segment}' in '{raw_path}' has trailing dots or spaces.",
                path=raw_path,
                safe_detail="trailing dot/space blocked",
            )
        stem = segment.split(".", 1)[0].strip().upper()
        if stem in _WINDOWS_RESERVED_DEVICES:
            raise WorkspaceSecurityError(
                f"Windows reserved device name '{segment}' blocked in path '{raw_path}'.",
                path=raw_path,
                safe_detail="reserved device blocked",
            )

    def _check_symlinks_and_hardlinks(self, rel_path: str, raw_path: str) -> Path:
        if is_symlink_or_junction(self.root):
            raise WorkspaceSecurityError(
                "Authorized workspace root became a symlink or junction.",
                path=str(self.root),
                safe_detail="root symlink blocked",
            )
        current = self.root
        if rel_path != ".":
            for part in rel_path.split("/"):
                current = current / part
                if os.path.lexists(current):
                    if not self.policy.allow_symlinks and is_symlink_or_junction(current):
                        raise WorkspaceSecurityError(
                            f"Path '{raw_path}' traverses a symlink or NTFS junction '{part}'.",
                            path=raw_path,
                            safe_detail="symlink or junction blocked",
                        )
                    try:
                        st = os.lstat(current)
                        if os.path.isfile(current) and getattr(st, "st_nlink", 1) > 1:
                            raise WorkspaceSecurityError(
                                f"Hard-linked file detected at '{rel_path}' (nlink={st.st_nlink}); "
                                "modification/read blocked fail-closed.",
                                path=raw_path,
                                safe_detail="hardlink blocked",
                            )
                    except OSError:
                        pass

        resolved = (self.root if rel_path == "." else (self.root / rel_path)).resolve()
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise WorkspaceSecurityError(
                f"Resolved path '{resolved}' escapes workspace root '{self.root}'.",
                path=raw_path,
                safe_detail="workspace escape blocked",
            ) from exc

        for blocked in self.policy.effective_blocked_external_roots():
            if resolved == blocked or _is_relative_to(resolved, blocked):
                raise WorkspaceSecurityError(
                    f"Resolved path intersects blocked external root '{blocked}'.",
                    path=raw_path,
                    safe_detail="blocked external root",
                )
        return resolved

    def _check_secret_and_forbidden(self, rel_path: str, resolved: Path, *, is_write: bool) -> None:
        if rel_path == ".":
            return
        rel_obj = Path(rel_path)
        parts_lower = [p.lower() for p in rel_obj.parts]
        name_lower = rel_obj.name.lower()

        # Always permit explicit safe hidden config like .gitignore / .gitkeep
        allowed_hidden = {h.lower() for h in self.policy.allowed_hidden_files}
        is_allowed_hidden_exact = rel_path.lower() in allowed_hidden or name_lower in allowed_hidden

        if (is_secret_path(resolved) or is_secret_path(rel_obj)) and not is_allowed_hidden_exact:
            raise WorkspaceSecurityError(
                f"Access to secret/credential path '{rel_path}' is blocked.",
                path=rel_path,
                safe_detail="secret path blocked",
            )

        if any(p in _PROTECTED_METADATA_DIRS for p in parts_lower) and not is_allowed_hidden_exact:
            raise WorkspaceSecurityError(
                f"Access to protected metadata directory in '{rel_path}' is blocked.",
                path=rel_path,
                safe_detail="protected metadata blocked",
            )

        for pat in self.policy.forbidden_path_patterns:
            pat_l = pat.lower()
            if is_allowed_hidden_exact and pat_l.startswith(".*"):
                continue
            if (
                fnmatch.fnmatch(rel_path.lower(), pat_l)
                or fnmatch.fnmatch(name_lower, pat_l)
                or any(fnmatch.fnmatch(seg, pat_l.rstrip("/*")) for seg in parts_lower)
            ):
                raise WorkspaceSecurityError(
                    f"Path '{rel_path}' matches forbidden policy pattern '{pat}'.",
                    path=rel_path,
                    safe_detail="forbidden pattern blocked",
                )

        if not self.policy.allow_hidden_files:
            for part in rel_obj.parts:
                if part.startswith(".") and part.lower() not in allowed_hidden:
                    raise WorkspaceSecurityError(
                        f"Hidden path segment '{part}' is disabled by workspace policy.",
                        path=rel_path,
                        safe_detail="hidden file blocked",
                    )

        if is_write and not is_allowed_hidden_exact:
            ext = rel_obj.suffix.lower()
            exact_names = {n.lower() for n in self.policy.permitted_exact_filenames}
            allowed_exts = {e.lower() for e in self.policy.permitted_extensions}
            if name_lower not in exact_names and ext not in allowed_exts:
                raise WorkspaceSecurityError(
                    f"File extension '{ext or '<none>'}' on '{rel_path}' is not permitted "
                    "by WorkspacePolicy.",
                    path=rel_path,
                    safe_detail="disallowed extension",
                )

    def _check_roots_policy(self, rel_path: str, *, is_write: bool) -> None:
        if rel_path == ".":
            return
        if is_write:
            writable_roots = [
                r.strip("/").replace("\\", "/") for r in self.policy.authorized_writable_roots
            ]
            if "." not in writable_roots and not any(
                rel_path.lower() == wr.lower() or rel_path.lower().startswith(f"{wr.lower()}/")
                for wr in writable_roots
            ):
                raise WorkspaceSecurityError(
                    f"Write to '{rel_path}' is outside authorized_writable_roots "
                    f"{self.policy.authorized_writable_roots}.",
                    path=rel_path,
                    safe_detail="outside writable roots",
                )
            for ro in self.policy.read_only_roots:
                ro_norm = ro.strip("/").replace("\\", "/").lower()
                if ro_norm and (
                    rel_path.lower() == ro_norm or rel_path.lower().startswith(f"{ro_norm}/")
                ):
                    raise WorkspaceSecurityError(
                        f"Write to read-only root '{ro}' blocked for '{rel_path}'.",
                        path=rel_path,
                        safe_detail="read-only root",
                    )

    def check_case_collision(self, rel_path: str) -> None:
        """Detect existing files differing only in casing (Windows NTFS collision guard)."""
        rel_obj = Path(rel_path)
        parent = self.root / rel_obj.parent
        if not parent.is_dir():
            return
        target_name = rel_obj.name
        try:
            for existing in parent.iterdir():
                if existing.name != target_name and existing.name.lower() == target_name.lower():
                    raise WorkspaceSecurityError(
                        f"Case collision on '{rel_path}': '{existing.name}' already exists "
                        "with different casing.",
                        path=rel_path,
                        safe_detail="case collision blocked",
                    )
        except OSError:
            pass

    def validate_read(self, raw_path: str, *, allow_root: bool = False) -> tuple[str, Path]:
        """Validate a read path and return ``(canonical_rel, resolved_path)``."""
        rel = self._to_canonical_relative(raw_path, allow_root=allow_root)
        resolved = self._check_symlinks_and_hardlinks(rel, raw_path)
        self._check_secret_and_forbidden(rel, resolved, is_write=False)
        self._check_roots_policy(rel, is_write=False)
        return rel, resolved

    def validate_write(
        self,
        raw_path: str,
        *,
        allow_case_collision_check: bool = True,
    ) -> tuple[str, Path]:
        """Validate a write target path and return ``(canonical_rel, resolved_path)``."""
        rel = self._to_canonical_relative(raw_path, allow_root=False)
        resolved = self._check_symlinks_and_hardlinks(rel, raw_path)
        self._check_secret_and_forbidden(rel, resolved, is_write=True)
        self._check_roots_policy(rel, is_write=True)
        if allow_case_collision_check:
            self.check_case_collision(rel)
        return rel, resolved


def _is_relative_to(path: Path, ancestor: Path) -> bool:
    try:
        path.resolve().relative_to(ancestor.resolve())
        return True
    except ValueError:
        return False


__all__ = ["PathGuard"]
