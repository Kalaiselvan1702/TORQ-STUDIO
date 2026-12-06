"""Unit tests for AtomicPatchApplier atomic batch writes and failure reversion."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from torq_studio.development.contracts import FileOperation, compute_sha256_text
from torq_studio.development.patch_applier import AtomicPatchApplier
from torq_studio.development.patch_validator import ResolvedFileChange
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.errors import WorkspaceSecurityError

if TYPE_CHECKING:
    from pathlib import Path


def test_atomic_patch_applier_reverts_entire_batch_if_second_file_conflicts(
    tmp_path: Path,
) -> None:
    """If second operation fails a TOCTOU hash check, first created file is removed."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "b.py").write_text("B = 1\n", encoding="utf-8")

    policy = WorkspacePolicy(authorized_project_root=ws)
    applier = AtomicPatchApplier(PathGuard(policy))

    batch = [
        ResolvedFileChange(
            canonical_rel_path="a.py",
            operation=FileOperation.CREATE,
            previous_sha256=None,
            new_text="A = 1\n",
            new_sha256=compute_sha256_text("A = 1\n"),
            reason="Create A",
            related_task_id="TASK-001",
            related_requirement_ids=("FR-001",),
        ),
        ResolvedFileChange(
            canonical_rel_path="b.py",
            operation=FileOperation.UPDATE,
            previous_sha256="0" * 64,  # Wrong hash simulates concurrent external change
            new_text="B = 2\n",
            new_sha256=compute_sha256_text("B = 2\n"),
            reason="Update B",
            related_task_id="TASK-001",
            related_requirement_ids=("FR-001",),
        ),
    ]
    with pytest.raises(WorkspaceSecurityError):
        applier.apply(batch)

    assert not (ws / "a.py").exists()
    assert (ws / "b.py").read_text(encoding="utf-8") == "B = 1\n"
