"""Controlled ChangeManager coordinating validation, snapshot, atomic apply, and audit."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from torq_studio.development.contracts import (
    CodeChangeSet,
    FileChangeRecord,
    FileOperation,
    ProposedFileChange,
    RollbackAuditRecord,
    TaskSnapshotRecord,
)
from torq_studio.development.patch_applier import AtomicPatchApplier
from torq_studio.development.patch_validator import PatchValidator
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.snapshot_manager import TaskSnapshotManager

if TYPE_CHECKING:
    from torq_studio.development.workspace_policy import WorkspacePolicy


@dataclass
class ChangeApplicationOutcome:
    """Result of validating and applying a ``CodeChangeSet`` via ``ChangeManager``."""

    applied: bool
    security_violation: bool
    changeset: CodeChangeSet
    records: list[FileChangeRecord] = field(default_factory=list)
    snapshot: TaskSnapshotRecord | None = None
    post_hashes: dict[str, str | None] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    total_patch_bytes: int = 0


class ChangeManager:
    """Coordinates full validate -> snapshot -> atomic write -> audit history pipeline."""

    def __init__(self, policy: WorkspacePolicy) -> None:
        self.policy = policy
        self.guard = PathGuard(policy)
        self.validator = PatchValidator(policy, self.guard)
        self.snapshots = TaskSnapshotManager(self.guard)
        self.applier = AtomicPatchApplier(self.guard)
        self._history: list[FileChangeRecord] = []

    @property
    def history(self) -> list[FileChangeRecord]:
        """Return immutable copy of persisted change records for this manager."""
        return list(self._history)

    def apply_changes(
        self,
        *,
        project_id: str,
        workflow_id: str,
        work_item_id: str,
        execution_id: str,
        engineering_plan_version: int,
        task_id: str,
        proposed_changes: list[ProposedFileChange],
        allowed_requirement_ids: set[str] | None = None,
        existing_snapshot: TaskSnapshotRecord | None = None,
    ) -> ChangeApplicationOutcome:
        """Validate all proposed changes, create task snapshot, and apply atomically."""
        changeset = CodeChangeSet(
            project_id=project_id,
            workflow_id=workflow_id,
            work_item_id=work_item_id,
            execution_id=execution_id,
            engineering_plan_version=engineering_plan_version,
            task_id=task_id,
            changes=proposed_changes,
            total_files=len(proposed_changes),
            validation_status="pending",
        )

        val = self.validator.validate(
            proposed_changes,
            expected_task_id=task_id,
            allowed_requirement_ids=allowed_requirement_ids,
        )
        if not val.valid:
            rejected_records = [
                FileChangeRecord(
                    relative_path=ch.relative_path,
                    operation=ch.operation,
                    previous_sha256=ch.expected_original_sha256,
                    new_sha256=None,
                    snapshot_id=existing_snapshot.snapshot_id if existing_snapshot else None,
                    application_status="rejected",
                    validation_status="invalid",
                    related_task_id=task_id,
                    related_requirement_ids=list(ch.related_requirement_ids),
                )
                for ch in proposed_changes
            ]
            self._history.extend(rejected_records)
            return ChangeApplicationOutcome(
                applied=False,
                security_violation=val.security_violation,
                changeset=changeset.model_copy(update={"validation_status": "rejected"}),
                records=rejected_records,
                snapshot=existing_snapshot,
                errors=val.errors,
                total_patch_bytes=val.total_patch_bytes,
            )

        snapshot = existing_snapshot
        if snapshot is None and self.policy.require_snapshot_before_write:
            snapshot = self.snapshots.create_task_snapshot(
                project_id=project_id,
                workflow_id=workflow_id,
                task_id=task_id,
                execution_id=execution_id,
            )

        try:
            batch = self.applier.apply(
                val.resolved_changes,
                snapshot_id=snapshot.snapshot_id if snapshot else None,
            )
        except Exception as exc:
            failed_records = [
                FileChangeRecord(
                    relative_path=rc.canonical_rel_path,
                    operation=rc.operation,
                    previous_sha256=rc.previous_sha256,
                    new_sha256=None,
                    snapshot_id=snapshot.snapshot_id if snapshot else None,
                    application_status="failed",
                    validation_status="valid",
                    related_task_id=task_id,
                    related_requirement_ids=list(rc.related_requirement_ids),
                )
                for rc in val.resolved_changes
            ]
            self._history.extend(failed_records)
            return ChangeApplicationOutcome(
                applied=False,
                security_violation=True,
                changeset=changeset.model_copy(update={"validation_status": "rejected"}),
                records=failed_records,
                snapshot=snapshot,
                errors=[str(exc)],
                total_patch_bytes=val.total_patch_bytes,
            )

        self._history.extend(batch.records)
        return ChangeApplicationOutcome(
            applied=True,
            security_violation=False,
            changeset=changeset.model_copy(update={"validation_status": "applied"}),
            records=batch.records,
            snapshot=snapshot,
            post_hashes=batch.post_hashes,
            total_patch_bytes=val.total_patch_bytes,
        )

    def rollback(
        self,
        snapshot: TaskSnapshotRecord,
        *,
        expected_post_hashes: dict[str, str | None],
        actor_type: str,
        actor_id: str,
        reason: str,
    ) -> RollbackAuditRecord:
        """Roll back task changes safely and append rolled-back audit records."""
        audit = self.snapshots.rollback_task_snapshot(
            snapshot,
            expected_post_hashes=expected_post_hashes,
            actor_type=actor_type,
            actor_id=actor_id,
            reason=reason,
        )
        if audit.succeeded:
            for rel in [*audit.restored_files, *audit.removed_created_files]:
                orig_op = next(
                    (r.operation for r in reversed(self._history) if r.relative_path == rel),
                    FileOperation.UPDATE,
                )
                self._history.append(
                    FileChangeRecord(
                        relative_path=rel,
                        operation=orig_op,
                        previous_sha256=expected_post_hashes.get(rel),
                        new_sha256=snapshot.baseline_file_hashes.get(rel),
                        snapshot_id=snapshot.snapshot_id,
                        application_status="rolled_back",
                        validation_status="rolled_back",
                        related_task_id=snapshot.task_id,
                        related_requirement_ids=[],
                    )
                )
        return audit


__all__ = ["ChangeApplicationOutcome", "ChangeManager"]
