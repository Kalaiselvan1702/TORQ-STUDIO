"""Task-scoped snapshot and user-conflict-safe rollback wrapping WorkspaceSnapshotManager."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from torq_code.workspace import (
    is_binary_file,
    is_excluded_dir,
    is_secret_path,
    is_symlink_or_junction,
    validate_safe_identifier,
)
from torq_code.workspace.snapshot import WorkspaceSnapshotManager
from torq_studio.development.contracts import RollbackAuditRecord, TaskSnapshotRecord
from torq_studio.errors import WorkspaceSecurityError

if TYPE_CHECKING:
    from torq_studio.development.path_guard import PathGuard


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TaskSnapshotManager:
    """Manages isolated task-level snapshots and conflict-safe rollback."""

    def __init__(self, guard: PathGuard) -> None:
        self.guard = guard
        self.root = guard.root

    def create_task_snapshot(
        self,
        *,
        project_id: str,
        workflow_id: str,
        task_id: str,
        execution_id: str,
    ) -> TaskSnapshotRecord:
        """Capture an isolated baseline snapshot of the workspace before task mutations."""
        raw_id = f"snap_{task_id}_{uuid.uuid4().hex[:8]}"
        snapshot_id = validate_safe_identifier(raw_id, "snapshot_id")
        snap_dir = WorkspaceSnapshotManager.create_snapshot(snapshot_id, str(self.root))
        hashes: dict[str, str] = {}
        for root_dir, dirs, files in os.walk(snap_dir, followlinks=False):
            dirs[:] = [
                d
                for d in dirs
                if d != ".torq_meta"
                and not is_excluded_dir(d)
                and not is_symlink_or_junction(Path(root_dir) / d)
            ]
            for fname in files:
                fpath = Path(root_dir) / fname
                if is_symlink_or_junction(fpath) or is_secret_path(fpath):
                    continue
                rel = str(fpath.relative_to(snap_dir)).replace("\\", "/")
                hashes[rel] = _sha256_bytes(fpath.read_bytes())

        return TaskSnapshotRecord(
            snapshot_id=snapshot_id,
            project_id=project_id,
            workflow_id=workflow_id,
            task_id=task_id,
            execution_id=execution_id,
            workspace_root=str(self.root),
            baseline_file_hashes=hashes,
            status="active",
        )

    def list_snapshots(self) -> list[str]:
        """List available snapshot IDs under ``<workspace>/.torq/snapshots``."""
        base = (self.root / ".torq" / "snapshots").resolve()
        if not base.is_dir():
            return []
        return sorted(
            p.name for p in base.iterdir() if p.is_dir() and not is_symlink_or_junction(p)
        )

    def verify_snapshot_integrity(self, snapshot: TaskSnapshotRecord) -> None:
        """Verify workspace identity, snapshot existence, and baseline file digests."""
        if Path(snapshot.workspace_root).resolve() != self.root:
            raise WorkspaceSecurityError(
                "Snapshot workspace_root mismatch; refusing rollback across workspaces.",
                safe_detail="snapshot workspace mismatch",
            )
        snap_dir = WorkspaceSnapshotManager.get_snapshot_dir(snapshot.snapshot_id, str(self.root))
        if not snap_dir.is_dir() or is_symlink_or_junction(snap_dir):
            raise WorkspaceSecurityError(
                f"Snapshot '{snapshot.snapshot_id}' is missing or invalid.",
                safe_detail="snapshot missing",
            )
        for rel, expected_hash in snapshot.baseline_file_hashes.items():
            snap_file = snap_dir / rel
            if not snap_file.is_file() or is_symlink_or_junction(snap_file):
                raise WorkspaceSecurityError(
                    f"Snapshot integrity error: missing baseline file '{rel}'.",
                    path=rel,
                    safe_detail="snapshot file missing",
                )
            actual = _sha256_bytes(snap_file.read_bytes())
            if actual != expected_hash:
                raise WorkspaceSecurityError(
                    f"Snapshot integrity error: baseline hash mismatch for '{rel}'.",
                    path=rel,
                    safe_detail="snapshot hash tampered",
                )

    def identify_changed_files(self, snapshot: TaskSnapshotRecord) -> dict[str, str]:
        """Identify created, modified, and deleted workspace files relative to snapshot."""
        current_hashes: dict[str, str] = {}
        for root_dir, dirs, files in os.walk(self.root, followlinks=False):
            dirs[:] = [
                d
                for d in dirs
                if d != ".torq"
                and not is_excluded_dir(d)
                and not is_symlink_or_junction(Path(root_dir) / d)
            ]
            for fname in files:
                fpath = Path(root_dir) / fname
                if (
                    is_symlink_or_junction(fpath)
                    or is_secret_path(fpath)
                    or is_binary_file(fpath)
                ):
                    continue
                rel = str(fpath.relative_to(self.root)).replace("\\", "/")
                current_hashes[rel] = _sha256_bytes(fpath.read_bytes())

        changes: dict[str, str] = {}
        for rel, h in current_hashes.items():
            if rel not in snapshot.baseline_file_hashes:
                changes[rel] = "created"
            elif snapshot.baseline_file_hashes[rel] != h:
                changes[rel] = "modified"
        for rel in snapshot.baseline_file_hashes:
            if rel not in current_hashes:
                changes[rel] = "deleted"
        return changes

    def rollback_task_snapshot(
        self,
        snapshot: TaskSnapshotRecord,
        *,
        expected_post_hashes: dict[str, str | None],
        actor_type: str,
        actor_id: str,
        reason: str,
    ) -> RollbackAuditRecord:
        """Restore ONLY files altered by the current task, refusing if user modified them."""
        self.verify_snapshot_integrity(snapshot)
        snap_dir = WorkspaceSnapshotManager.get_snapshot_dir(snapshot.snapshot_id, str(self.root))

        conflicts: list[str] = []
        for rel, expected_post in expected_post_hashes.items():
            _, target = self.guard.validate_write(rel, allow_case_collision_check=False)
            disk_hash = _sha256_bytes(target.read_bytes()) if target.is_file() else None
            if disk_hash != expected_post:
                conflicts.append(rel)

        if conflicts:
            return RollbackAuditRecord(
                snapshot_id=snapshot.snapshot_id,
                workflow_id=snapshot.workflow_id,
                task_id=snapshot.task_id,
                execution_id=snapshot.execution_id,
                actor_type=actor_type,
                actor_id=actor_id,
                reason=f"Rollback aborted due to external modifications: {reason}",
                conflict_files=conflicts,
                succeeded=False,
            )

        restored: list[str] = []
        removed: list[str] = []
        for rel in expected_post_hashes:
            _, target = self.guard.validate_write(rel, allow_case_collision_check=False)
            if rel in snapshot.baseline_file_hashes:
                src = snap_dir / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.parent / f".torq_rbk_{uuid.uuid4().hex[:8]}"
                tmp.write_bytes(src.read_bytes())
                os.replace(tmp, target)
                restored.append(rel)
            elif target.is_file():
                try:
                    target.unlink()
                except PermissionError:
                    os.chmod(target, stat.S_IWRITE)
                    target.unlink()
                removed.append(rel)

        snapshot.status = "rolled_back"
        return RollbackAuditRecord(
            snapshot_id=snapshot.snapshot_id,
            workflow_id=snapshot.workflow_id,
            task_id=snapshot.task_id,
            execution_id=snapshot.execution_id,
            actor_type=actor_type,
            actor_id=actor_id,
            reason=reason,
            restored_files=restored,
            removed_created_files=removed,
            conflict_files=[],
            succeeded=True,
        )

    def mark_committed(self, snapshot: TaskSnapshotRecord) -> None:
        """Clean up snapshot storage cleanly after task changes are accepted."""
        snapshot.status = "committed"
        snap_dir = WorkspaceSnapshotManager.get_snapshot_dir(snapshot.snapshot_id, str(self.root))
        if snap_dir.exists():
            shutil.rmtree(snap_dir, ignore_errors=True)


__all__ = ["TaskSnapshotManager"]
