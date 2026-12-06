"""Safe, bounded, PathGuard-enforced read-only workspace inspection utilities."""

from __future__ import annotations

import hashlib
import os
import subprocess
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict

from torq_code.execution.process import get_subprocess_kwargs
from torq_code.ui.session_store import scrub_secrets
from torq_code.workspace import (
    is_binary_file,
    is_excluded_dir,
    is_secret_path,
    is_symlink_or_junction,
)
from torq_studio.development.path_guard import PathGuard
from torq_studio.errors import WorkspaceSecurityError

if TYPE_CHECKING:
    from pathlib import Path

    from torq_studio.development.workspace_policy import WorkspacePolicy

_MANIFEST_CANDIDATES: tuple[str, ...] = (
    "pyproject.toml",
    "package.json",
    "requirements.txt",
    "setup.cfg",
    "README.md",
)


class SafeReadResult(BaseModel):
    """Structured result from reading a workspace text file or range."""

    model_config = ConfigDict(frozen=True)

    relative_path: str
    content: str
    sha256: str
    total_lines: int
    start_line: int
    end_line: int
    truncated: bool = False


class WorkspaceReader:
    """Read-only workspace inspector routed strictly through ``PathGuard``."""

    def __init__(
        self,
        policy: WorkspacePolicy,
        *,
        path_guard: PathGuard | None = None,
    ) -> None:
        self.policy = policy
        self.guard = path_guard or PathGuard(policy)
        self.root = self.guard.root

    def list_directories(self, relative_path: str = ".", *, max_depth: int = 3) -> list[str]:
        """List authorized non-hidden/non-excluded subdirectories."""
        rel_base, resolved_base = self.guard.validate_read(relative_path, allow_root=True)
        if not resolved_base.is_dir():
            raise WorkspaceSecurityError(
                f"Target '{rel_base}' is not a directory.",
                path=rel_base,
                safe_detail="not a directory",
            )
        dirs_out: list[str] = []

        def _walk(cur: Path, depth: int) -> None:
            if depth > max_depth:
                return
            for entry in sorted(cur.iterdir(), key=lambda p: p.name.lower()):
                if not entry.is_dir() or is_symlink_or_junction(entry):
                    continue
                if is_excluded_dir(entry.name) or entry.name.startswith("."):
                    continue
                rel = str(entry.relative_to(self.root)).replace("\\", "/")
                dirs_out.append(rel)
                _walk(entry, depth + 1)

        _walk(resolved_base, 1)
        return dirs_out

    def list_files(
        self,
        relative_path: str = ".",
        *,
        max_depth: int = 3,
        max_entries: int = 200,
    ) -> list[str]:
        """List permitted files under ``relative_path`` without exposing secrets or binaries."""
        rel_base, resolved_base = self.guard.validate_read(relative_path, allow_root=True)
        if not resolved_base.is_dir():
            raise WorkspaceSecurityError(
                f"Target '{rel_base}' is not a directory.",
                path=rel_base,
                safe_detail="not a directory",
            )
        files_out: list[str] = []

        def _walk(cur: Path, depth: int) -> None:
            if depth > max_depth or len(files_out) >= max_entries:
                return
            for entry in sorted(cur.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
                if len(files_out) >= max_entries:
                    return
                if is_symlink_or_junction(entry):
                    continue
                if entry.is_dir():
                    if is_excluded_dir(entry.name) or entry.name.startswith("."):
                        continue
                    _walk(entry, depth + 1)
                elif entry.is_file():
                    if is_secret_path(entry) or is_binary_file(entry):
                        continue
                    rel = str(entry.relative_to(self.root)).replace("\\", "/")
                    try:
                        self.guard.validate_read(rel)
                    except WorkspaceSecurityError:
                        continue
                    files_out.append(rel)

        _walk(resolved_base, 1)
        return files_out

    def compute_file_hash(self, relative_path: str) -> str:
        """Compute canonical SHA-256 hex digest of an authorized file."""
        rel, resolved = self.guard.validate_read(relative_path)
        if not resolved.is_file():
            raise WorkspaceSecurityError(
                f"File '{rel}' does not exist.", path=rel, safe_detail="file missing"
            )
        return hashlib.sha256(resolved.read_bytes()).hexdigest()

    def read_file(
        self,
        relative_path: str,
        *,
        start_line: int | None = None,
        end_line: int | None = None,
        max_chars: int = 32_000,
    ) -> SafeReadResult:
        """Safely read bounded UTF-8 text lines from an authorized workspace file."""
        rel, resolved = self.guard.validate_read(relative_path)
        if not resolved.is_file():
            raise WorkspaceSecurityError(
                f"File '{rel}' does not exist.", path=rel, safe_detail="file missing"
            )
        if is_binary_file(resolved):
            raise WorkspaceSecurityError(
                f"Binary file '{rel}' cannot be read as text.",
                path=rel,
                safe_detail="binary file blocked",
            )
        size = resolved.stat().st_size
        if size > self.policy.max_file_size_bytes:
            raise WorkspaceSecurityError(
                f"File '{rel}' exceeds size limit ({size} > {self.policy.max_file_size_bytes}).",
                path=rel,
                safe_detail="file too large",
            )

        raw_bytes = resolved.read_bytes()
        if b"\x00" in raw_bytes[:4096]:
            raise WorkspaceSecurityError(
                f"File '{rel}' contains binary null bytes and was rejected.",
                path=rel,
                safe_detail="binary bytes detected",
            )
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WorkspaceSecurityError(
                f"File '{rel}' is not valid UTF-8 text: {exc}",
                path=rel,
                safe_detail="invalid utf8",
            ) from exc

        sha256 = hashlib.sha256(raw_bytes).hexdigest()
        lines = text.splitlines()
        total = len(lines)
        s_idx = max(1, start_line or 1)
        e_idx = min(total, end_line or total) if total > 0 else 0
        if start_line and end_line and end_line < start_line:
            raise ValueError("end_line must be >= start_line.")

        selected = lines[s_idx - 1 : e_idx] if total > 0 else []
        joined = "\n".join(selected)
        truncated = False
        if len(joined) > max_chars:
            joined = joined[:max_chars] + "\n... [content truncated]"
            truncated = True
        scrubbed = str(scrub_secrets(joined))
        return SafeReadResult(
            relative_path=rel,
            content=scrubbed,
            sha256=sha256,
            total_lines=total,
            start_line=s_idx if total > 0 else 0,
            end_line=e_idx,
            truncated=truncated,
        )

    def read_project_manifests(
        self, *, max_chars_per_file: int = 8000
    ) -> dict[str, SafeReadResult]:
        """Safely inspect standard project manifest files present at workspace root."""
        results: dict[str, SafeReadResult] = {}
        for name in _MANIFEST_CANDIDATES:
            candidate = self.root / name
            if not candidate.is_file():
                continue
            try:
                results[name] = self.read_file(name, max_chars=max_chars_per_file)
            except WorkspaceSecurityError:
                continue
        return results

    def inspect_git_status_and_diff(self, *, max_chars: int = 12_000) -> dict[str, str]:
        """Inspect read-only git status and diff when the authorized project is a git repo."""
        git_dir = self.root / ".git"
        if not git_dir.exists():
            return {"status": "", "diff": ""}

        safe_env = {
            "PATH": os.environ.get("PATH", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "GIT_TERMINAL_PROMPT": "0",
        }
        kwargs = get_subprocess_kwargs()
        out: dict[str, str] = {"status": "", "diff": ""}
        for key, args in (("status", ["git", "status", "--short"]), ("diff", ["git", "diff"])):
            try:
                proc = subprocess.run(  # noqa: S603
                    args,
                    cwd=str(self.root),
                    env=safe_env,
                    capture_output=True,
                    text=True,
                    timeout=5.0,
                    check=False,
                    **kwargs,
                )
                text = proc.stdout[:max_chars]
                if len(proc.stdout) > max_chars:
                    text += "\n... [diff truncated]"
                out[key] = str(scrub_secrets(text))
            except Exception:
                out[key] = ""
        return out


__all__ = ["SafeReadResult", "WorkspaceReader"]
