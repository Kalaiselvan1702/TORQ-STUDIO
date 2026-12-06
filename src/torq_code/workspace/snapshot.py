"""Workspace Snapshot Manager for isolated run environments.

Manages ephemeral run snapshots so the agent can execute code mutations,
run tests, and verify results without altering the real workspace
until the user explicitly approves the changes.

Supports:
- Creating isolated snapshot copies of workspaces
- Diff calculation against the original workspace
- Live overlay queries for pending changes
- Safe application of approved changes
- Complete discard of unapproved snapshots
"""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any, Optional

from torq_code.workspace import (
    BINARY_EXTENSIONS,
    EXCLUDED_DIRS,
    is_binary_file,
    is_excluded_dir,
    is_secret_path,
    is_symlink_or_junction,
    resolve_safe_path,
    validate_safe_identifier,
    validate_workspace_write_access,
)

logger = logging.getLogger(__name__)


def _file_hash(path: Path) -> str:
    """Calculate SHA-256 hash of a file for content comparison."""
    try:
        content = path.read_bytes()
        return hashlib.sha256(content).hexdigest()
    except Exception:
        return ""


class SnapshotChange(dict):
    """Structured representation of a pending change in a snapshot."""
    path: str
    change_type: str  # "new", "modified", "deleted"
    diff: str
    content: Optional[str]


class WorkspaceSnapshotManager:
    """Manager for isolated execution snapshots under .torq/snapshots/."""

    @staticmethod
    def get_snapshot_dir(run_id: str, workspace_root: str) -> Path:
        """Get canonical path to snapshot directory for a run, strictly confined."""
        safe_run_id = validate_safe_identifier(run_id, "run_id")
        ws = Path(workspace_root).resolve()
        snapshots_base = (ws / ".torq" / "snapshots").resolve()
        sdir = (snapshots_base / safe_run_id).resolve()
        sdir.relative_to(snapshots_base)
        return sdir

    @classmethod
    def snapshot_exists(cls, run_id: str, workspace_root: str) -> bool:
        """Check if a snapshot exists on disk for the given run_id."""
        sdir = cls.get_snapshot_dir(run_id, workspace_root)
        return sdir.exists() and sdir.is_dir()

    @classmethod
    def create_snapshot(cls, run_id: str, workspace_root: str) -> Path:
        """Create an isolated snapshot directory initialized from the workspace.
        
        Excludes secret files, .torq metadata, git directories, and caches.
        """
        ws_root = Path(workspace_root).resolve()
        snapshot_dir = cls.get_snapshot_dir(run_id, workspace_root)

        # If already exists (e.g. resuming), return existing
        if snapshot_dir.exists():
            logger.info("Reusing existing snapshot for run %s: %s", run_id, snapshot_dir)
            return snapshot_dir

        snapshot_dir.mkdir(parents=True, exist_ok=True)

        for root, dirs, files in os.walk(ws_root, followlinks=False):
            # Exclude .torq directory, excluded dirs, and symlinks/junctions from copying
            dirs[:] = [
                d for d in dirs
                if not is_excluded_dir(d) and d != ".torq" and not is_symlink_or_junction(Path(root) / d)
            ]

            rel_root = Path(root).relative_to(ws_root)
            dest_dir = snapshot_dir / rel_root
            dest_dir.mkdir(parents=True, exist_ok=True)

            for f in files:
                src_file = Path(root) / f
                if is_symlink_or_junction(src_file) or is_secret_path(src_file):
                    continue
                try:
                    if is_binary_file(src_file) and src_file.stat().st_size > 10 * 1024 * 1024:
                        continue
                    shutil.copy2(src_file, dest_dir / f)
                except Exception as e:
                    logger.debug("Could not copy %s to snapshot: %s", src_file, e)

        # Save initial manifest
        cls._save_manifest(run_id, workspace_root)
        logger.info("Created isolated workspace snapshot for run %s at %s", run_id, snapshot_dir)
        return snapshot_dir

    @classmethod
    def _save_manifest(cls, run_id: str, workspace_root: str) -> None:
        """Store baseline file hashes and directory list for safe diff/apply tracking."""
        sdir = cls.get_snapshot_dir(run_id, workspace_root)
        meta_dir = sdir / ".torq_meta"
        meta_dir.mkdir(parents=True, exist_ok=True)

        files_map: dict[str, str] = {}
        dirs_list: list[str] = []
        for root, dirs, files in os.walk(sdir, followlinks=False):
            dirs[:] = [
                d for d in dirs
                if d != ".torq_meta" and not is_excluded_dir(d) and not is_symlink_or_junction(Path(root) / d)
            ]
            for d in dirs:
                rel_d = str((Path(root) / d).relative_to(sdir)).replace("\\", "/")
                if rel_d and rel_d != ".":
                    dirs_list.append(rel_d)
            for f in files:
                p = Path(root) / f
                if is_symlink_or_junction(p):
                    continue
                rel = str(p.relative_to(sdir)).replace("\\", "/")
                files_map[rel] = _file_hash(p)

        payload = {"version": 2, "files": files_map, "dirs": dirs_list}
        tmp_manifest = meta_dir / "manifest.tmp"
        tmp_manifest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp_manifest.replace(meta_dir / "manifest.json")

    @classmethod
    def _load_manifest(cls, sdir: Path) -> tuple[set[str], set[str], bool]:
        """Load baseline snapshot files and dirs from manifest.json."""
        manifest_file = sdir / ".torq_meta" / "manifest.json"
        if not manifest_file.is_file():
            return set(), set(), False
        try:
            raw = json.loads(manifest_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and "files" in raw and isinstance(raw.get("files"), dict):
                files_set = set(str(k) for k in raw["files"].keys())
                dirs_set = set(str(d) for d in raw.get("dirs", []) if isinstance(d, str))
                return files_set, dirs_set, True
            if isinstance(raw, dict):
                files_set = set(str(k) for k in raw.keys())
                dirs_set = {str(Path(k).parent).replace("\\", "/") for k in files_set if "/" in k}
                return files_set, dirs_set, True
        except Exception as e:
            logger.warning("Failed to parse snapshot manifest %s: %s", manifest_file, e)
        return set(), set(), False

    @classmethod
    def get_pending_changes(cls, run_id: str, workspace_root: str) -> list[dict[str, Any]]:
        """Calculate list of pending additions, modifications, and deletions in the snapshot."""
        ws_root = Path(workspace_root).resolve()
        sdir = cls.get_snapshot_dir(run_id, workspace_root)

        if not sdir.exists() or not sdir.is_dir():
            return []

        changes: list[dict[str, Any]] = []

        # 1. Scan snapshot for new and modified files
        for root, dirs, files in os.walk(sdir, followlinks=False):
            dirs[:] = [
                d for d in dirs
                if d != ".torq_meta" and not is_excluded_dir(d) and not is_symlink_or_junction(Path(root) / d)
            ]
            rel_dir = Path(root).relative_to(sdir)

            for f in files:
                snap_file = Path(root) / f
                if is_symlink_or_junction(snap_file) or is_secret_path(snap_file):
                    continue
                orig_file = ws_root / rel_dir / f
                rel_path = str(rel_dir / f).replace("\\", "/")
                if rel_path.startswith("./"):
                    rel_path = rel_path[2:]

                if is_binary_file(snap_file):
                    if not orig_file.exists():
                        changes.append({
                            "path": rel_path,
                            "change_type": "new",
                            "diff": f"Binary file b/{rel_path} created\n",
                            "content": None,
                        })
                    elif _file_hash(snap_file) != _file_hash(orig_file):
                        changes.append({
                            "path": rel_path,
                            "change_type": "modified",
                            "diff": f"Binary file a/{rel_path} modified\n",
                            "content": None,
                        })
                    continue

                if not orig_file.exists():
                    content = snap_file.read_text(encoding="utf-8", errors="replace")
                    diff = f"--- /dev/null\n+++ b/{rel_path}\n@@ -0,0 +1,{len(content.splitlines())} @@\n" + "\n".join(f"+{line}" for line in content.splitlines())
                    changes.append({
                        "path": rel_path,
                        "change_type": "new",
                        "diff": diff,
                        "content": content,
                    })
                else:
                    snap_content = snap_file.read_text(encoding="utf-8", errors="replace")
                    orig_content = orig_file.read_text(encoding="utf-8", errors="replace")
                    if snap_content != orig_content:
                        diff_lines = list(difflib.unified_diff(
                            orig_content.splitlines(keepends=True),
                            snap_content.splitlines(keepends=True),
                            fromfile=f"a/{rel_path}",
                            tofile=f"b/{rel_path}",
                        ))
                        changes.append({
                            "path": rel_path,
                            "change_type": "modified",
                            "diff": "".join(diff_lines),
                            "content": snap_content,
                        })

        # 2. Detect deleted files strictly against baseline manifest (never delete >10MB skipped or concurrent user files)
        tracked_files, _, has_manifest = cls._load_manifest(sdir)
        if has_manifest:
            for rel_path in sorted(tracked_files):
                orig_file = ws_root / rel_path
                snap_file = sdir / rel_path
                if (
                    orig_file.exists()
                    and not snap_file.exists()
                    and not is_secret_path(orig_file)
                    and not is_symlink_or_junction(orig_file)
                ):
                    if is_binary_file(orig_file):
                        diff = f"Binary file a/{rel_path} deleted\n"
                    else:
                        orig_content = orig_file.read_text(encoding="utf-8", errors="replace")
                        diff_lines = [f"-{line}" for line in orig_content.splitlines()]
                        diff = f"--- a/{rel_path}\n+++ /dev/null\n@@ -1,{len(diff_lines)} +0,0 @@\n" + "\n".join(diff_lines)
                    changes.append({
                        "path": rel_path,
                        "change_type": "deleted",
                        "diff": diff,
                        "content": None,
                    })
        else:
            # Fallback if manifest unavailable (legacy hand-constructed snapshots)
            for root, dirs, files in os.walk(ws_root, followlinks=False):
                dirs[:] = [
                    d for d in dirs
                    if d != ".torq" and not is_excluded_dir(d) and not is_symlink_or_junction(Path(root) / d)
                ]
                rel_dir = Path(root).relative_to(ws_root)
                for f in files:
                    orig_file = Path(root) / f
                    if is_secret_path(orig_file) or is_symlink_or_junction(orig_file):
                        continue
                    try:
                        if is_binary_file(orig_file) and orig_file.stat().st_size > 10 * 1024 * 1024:
                            continue
                    except OSError:
                        continue
                    snap_file = sdir / rel_dir / f
                    rel_path = str(rel_dir / f).replace("\\", "/")
                    if rel_path.startswith("./"):
                        rel_path = rel_path[2:]
                    if not snap_file.exists():
                        if is_binary_file(orig_file):
                            diff = f"Binary file a/{rel_path} deleted\n"
                        else:
                            orig_content = orig_file.read_text(encoding="utf-8", errors="replace")
                            diff_lines = [f"-{line}" for line in orig_content.splitlines()]
                            diff = f"--- a/{rel_path}\n+++ /dev/null\n@@ -1,{len(diff_lines)} +0,0 @@\n" + "\n".join(diff_lines)
                        changes.append({
                            "path": rel_path,
                            "change_type": "deleted",
                            "diff": diff,
                            "content": None,
                        })

        return changes

    @classmethod
    def get_snapshot_file_content(cls, run_id: str, workspace_root: str, relative_path: str) -> Optional[str]:
        """Read a file directly from the active snapshot overlay if it exists."""
        sdir = cls.get_snapshot_dir(run_id, workspace_root)
        if not sdir.exists():
            return None
        target = resolve_safe_path(str(sdir), relative_path)
        if target.exists() and target.is_file():
            return target.read_text(encoding="utf-8", errors="replace")
        return None

    @classmethod
    def apply_snapshot(cls, run_id: str, workspace_root: str) -> list[str]:
        """Apply approved snapshot changes to the real workspace and clean up snapshot."""
        import stat

        ws_root = Path(workspace_root).resolve()
        sdir = cls.get_snapshot_dir(run_id, workspace_root)

        if not sdir.exists() or not sdir.is_dir():
            return []

        changes = cls.get_pending_changes(run_id, workspace_root)
        applied_files: list[str] = []

        # 1. First: Apply deletions to real workspace (child files first) with strict write boundary validation
        deleted_changes = [ch for ch in changes if ch["change_type"] == "deleted"]
        for ch in deleted_changes:
            rel_path = ch["path"]
            try:
                dst_file = validate_workspace_write_access(workspace_root, rel_path)
            except Exception as e:
                logger.warning("Blocked unsafe snapshot delete for '%s': %s", rel_path, e)
                continue
            if dst_file.exists() and dst_file.is_file():
                try:
                    dst_file.unlink()
                except PermissionError:
                    os.chmod(dst_file, stat.S_IWRITE)
                    dst_file.unlink()
                applied_files.append(rel_path)

        # 2. Second: Remove deleted directories that were captured in the baseline manifest (deepest first, rmdir only)
        _, tracked_dirs, has_manifest = cls._load_manifest(sdir)
        dirs_to_clean: list[Path] = []
        if has_manifest:
            for rel_d_str in tracked_dirs:
                try:
                    orig_dir = validate_workspace_write_access(workspace_root, rel_d_str)
                except Exception:
                    continue
                snap_d = sdir / rel_d_str
                if orig_dir.is_dir() and not is_symlink_or_junction(orig_dir) and not snap_d.exists():
                    dirs_to_clean.append(orig_dir)
        else:
            for root, dirs, _ in os.walk(ws_root, followlinks=False):
                dirs[:] = [
                    d for d in dirs
                    if d != ".torq" and not is_excluded_dir(d) and not is_symlink_or_junction(Path(root) / d)
                ]
                for d in dirs:
                    orig_dir = Path(root) / d
                    rel_d = orig_dir.relative_to(ws_root)
                    snap_d = sdir / rel_d
                    if not snap_d.exists():
                        dirs_to_clean.append(orig_dir)

        # Sort deepest directories first (leaf to root); only remove if truly empty
        dirs_to_clean.sort(key=lambda p: len(p.parts), reverse=True)
        for orig_dir in dirs_to_clean:
            if orig_dir.exists() and orig_dir.is_dir() and not is_symlink_or_junction(orig_dir):
                try:
                    if not any(orig_dir.iterdir()):
                        orig_dir.rmdir()
                        rel_str = str(orig_dir.relative_to(ws_root)).replace("\\", "/") + "/"
                        if rel_str not in applied_files:
                            applied_files.append(rel_str)
                except Exception as e:
                    logger.warning("Could not remove deleted directory %s: %s", orig_dir, e)

        # 3. Third: Apply new and modified files from snapshot with strict write boundary validation
        add_mod_changes = [ch for ch in changes if ch["change_type"] in ("new", "modified")]
        for ch in add_mod_changes:
            rel_path = ch["path"]
            src_file = sdir / rel_path
            if is_symlink_or_junction(src_file):
                logger.warning("Skipping symlink in snapshot during apply: %s", rel_path)
                continue
            try:
                dst_file = validate_workspace_write_access(workspace_root, rel_path)
            except Exception as e:
                logger.warning("Blocked unsafe snapshot apply for '%s': %s", rel_path, e)
                continue

            if src_file.exists() and src_file.is_file():
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dst_file)
                applied_files.append(rel_path)

        # 4. Fourth: Ensure any newly created empty directories in snapshot are created in workspace safely
        for root, dirs, _ in os.walk(sdir, followlinks=False):
            dirs[:] = [
                d for d in dirs
                if d != ".torq_meta" and not is_excluded_dir(d) and not is_symlink_or_junction(Path(root) / d)
            ]
            for d in dirs:
                snap_dir = Path(root) / d
                rel_dir = str(snap_dir.relative_to(sdir)).replace("\\", "/")
                try:
                    dst_dir = validate_workspace_write_access(workspace_root, rel_dir)
                except Exception:
                    continue
                dst_dir.mkdir(parents=True, exist_ok=True)

        # 5. Archive/remove snapshot directory after successful application
        def _handle_remove_readonly(func, path, exc_info):
            try:
                os.chmod(path, stat.S_IWRITE)
                func(path)
            except Exception:
                pass

        try:
            shutil.rmtree(sdir, onerror=_handle_remove_readonly)
        except Exception as e:
            logger.warning("Failed to clean up snapshot %s after applying: %s", sdir, e)

        logger.info("Successfully applied %d changes from snapshot %s to %s", len(applied_files), run_id, ws_root)
        return applied_files

    @classmethod
    def discard_snapshot(cls, run_id: str, workspace_root: str) -> None:
        """Discard all unapproved changes in the snapshot without touching the real workspace."""
        import stat

        sdir = cls.get_snapshot_dir(run_id, workspace_root)
        if sdir.exists() and sdir.is_dir():
            def _handle_remove_readonly(func, path, exc_info):
                try:
                    os.chmod(path, stat.S_IWRITE)
                    func(path)
                except Exception:
                    pass

            try:
                shutil.rmtree(sdir, onerror=_handle_remove_readonly)
                logger.info("Discarded unapproved snapshot %s for run %s", sdir, run_id)
            except Exception as e:
                logger.warning("Error discarding snapshot %s: %s", sdir, e)
