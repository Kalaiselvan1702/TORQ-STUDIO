"""Atomic staging and PathGuard-revalidated patch applier."""

from __future__ import annotations

import hashlib
import logging
import os
import stat
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from torq_studio.development.contracts import FileChangeRecord, FileOperation
from torq_studio.errors import WorkspaceSecurityError

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from torq_studio.development.patch_validator import ResolvedFileChange
    from torq_studio.development.path_guard import PathGuard


@dataclass
class AppliedBatchResult:
    """Result of atomically applying a validated list of file changes."""

    records: list[FileChangeRecord]
    post_hashes: dict[str, str | None]


class AtomicPatchApplier:
    """Applies validated file changes atomically with TOCTOU hash & path revalidation."""

    def __init__(self, guard: PathGuard) -> None:
        self.guard = guard

    def apply(
        self,
        resolved_changes: list[ResolvedFileChange],
        *,
        snapshot_id: str | None = None,
    ) -> AppliedBatchResult:
        """Apply every change atomically; revert all applied edits on any failure."""
        undo_stack: list[tuple[str, bytes | None]] = []
        records: list[FileChangeRecord] = []
        post_hashes: dict[str, str | None] = {}

        try:
            for ch in resolved_changes:
                # Revalidate target path immediately prior to writing (TOCTOU guard)
                _, target = self.guard.validate_write(ch.canonical_rel_path)

                if ch.operation == FileOperation.CREATE:
                    if target.exists():
                        raise WorkspaceSecurityError(
                            f"TOCTOU conflict: '{ch.canonical_rel_path}' appeared before write.",
                            path=ch.canonical_rel_path,
                            safe_detail="create race conflict",
                        )
                    target.parent.mkdir(parents=True, exist_ok=True)
                    raw_bytes = (ch.new_text or "").encode("utf-8")
                    self._atomic_write(target, raw_bytes)
                    undo_stack.append((ch.canonical_rel_path, None))
                    verified_hash = hashlib.sha256(target.read_bytes()).hexdigest()
                    if verified_hash != ch.new_sha256:
                        raise WorkspaceSecurityError(
                            f"Post-write hash verification failed for '{ch.canonical_rel_path}'.",
                            path=ch.canonical_rel_path,
                            safe_detail="post-write hash mismatch",
                        )
                    post_hashes[ch.canonical_rel_path] = verified_hash

                elif ch.operation == FileOperation.UPDATE:
                    if not target.is_file():
                        raise WorkspaceSecurityError(
                            f"TOCTOU conflict: '{ch.canonical_rel_path}' vanished before update.",
                            path=ch.canonical_rel_path,
                            safe_detail="update target missing",
                        )
                    prev_bytes = target.read_bytes()
                    prev_hash = hashlib.sha256(prev_bytes).hexdigest()
                    if prev_hash != ch.previous_sha256:
                        raise WorkspaceSecurityError(
                            f"TOCTOU conflict: '{ch.canonical_rel_path}' modified externally.",
                            path=ch.canonical_rel_path,
                            safe_detail="update race conflict",
                        )
                    raw_bytes = (ch.new_text or "").encode("utf-8")
                    self._atomic_write(target, raw_bytes)
                    undo_stack.append((ch.canonical_rel_path, prev_bytes))
                    verified_hash = hashlib.sha256(target.read_bytes()).hexdigest()
                    if verified_hash != ch.new_sha256:
                        raise WorkspaceSecurityError(
                            f"Post-write hash verification failed for '{ch.canonical_rel_path}'.",
                            path=ch.canonical_rel_path,
                            safe_detail="post-write hash mismatch",
                        )
                    post_hashes[ch.canonical_rel_path] = verified_hash

                elif ch.operation == FileOperation.DELETE:
                    if not target.is_file():
                        raise WorkspaceSecurityError(
                            f"TOCTOU conflict: '{ch.canonical_rel_path}' missing before delete.",
                            path=ch.canonical_rel_path,
                            safe_detail="delete target missing",
                        )
                    prev_bytes = target.read_bytes()
                    if hashlib.sha256(prev_bytes).hexdigest() != ch.previous_sha256:
                        raise WorkspaceSecurityError(
                            f"TOCTOU conflict: '{ch.canonical_rel_path}' modified before delete.",
                            path=ch.canonical_rel_path,
                            safe_detail="delete race conflict",
                        )
                    target.unlink()
                    undo_stack.append((ch.canonical_rel_path, prev_bytes))
                    post_hashes[ch.canonical_rel_path] = None

                records.append(
                    FileChangeRecord(
                        relative_path=ch.canonical_rel_path,
                        operation=ch.operation,
                        previous_sha256=ch.previous_sha256,
                        new_sha256=post_hashes[ch.canonical_rel_path],
                        snapshot_id=snapshot_id,
                        application_status="applied",
                        validation_status="valid",
                        related_task_id=ch.related_task_id,
                        related_requirement_ids=list(ch.related_requirement_ids),
                    )
                )

            return AppliedBatchResult(records=records, post_hashes=post_hashes)

        except Exception:
            for rel, prev_data in reversed(undo_stack):
                try:
                    _, undo_target = self.guard.validate_write(
                        rel, allow_case_collision_check=False
                    )
                    if prev_data is None:
                        if undo_target.is_file():
                            undo_target.unlink()
                    else:
                        undo_target.parent.mkdir(parents=True, exist_ok=True)
                        self._atomic_write(undo_target, prev_data)
                except Exception as revert_exc:
                    logger.warning(
                        "Failed to revert partial change for '%s': %s", rel, revert_exc
                    )
            raise

    @staticmethod
    def _atomic_write(target: os.PathLike[str], data: bytes) -> None:
        from pathlib import Path

        dest = Path(target)
        tmp = dest.parent / f".torq_stage_{uuid.uuid4().hex[:8]}"
        tmp.write_bytes(data)
        try:
            os.replace(tmp, dest)
        except PermissionError:
            if dest.exists():
                os.chmod(dest, stat.S_IWRITE)
            os.replace(tmp, dest)


__all__ = ["AppliedBatchResult", "AtomicPatchApplier"]
