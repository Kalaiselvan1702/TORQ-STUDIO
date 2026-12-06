"""Unit tests for TaskSnapshotManager scoped rollback, integrity, and conflict refusal."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from torq_code.workspace.snapshot import WorkspaceSnapshotManager
from torq_studio.development.contracts import compute_sha256_text
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.snapshot_manager import TaskSnapshotManager
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.errors import WorkspaceSecurityError

if TYPE_CHECKING:
    from pathlib import Path


def test_snapshot_manager_preserves_prior_work_and_refuses_user_edit_conflicts(
    tmp_path: Path,
) -> None:
    """Scoped rollback preserves unrelated files and aborts on external user modifications."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "task1_done.py").write_text("DONE = True\n", encoding="utf-8", newline="\n")
    (ws / "task2_target.py").write_text("X = 'baseline'\n", encoding="utf-8", newline="\n")

    policy = WorkspacePolicy(authorized_project_root=ws)
    mgr = TaskSnapshotManager(PathGuard(policy))
    snap = mgr.create_task_snapshot(
        project_id="proj-1",
        workflow_id="wf-1",
        task_id="TASK-002",
        execution_id="exec-2",
    )
    assert snap.snapshot_id in mgr.list_snapshots()
    mgr.verify_snapshot_integrity(snap)

    # Task 2 modifies task2_target.py and creates task2_new.py
    (ws / "task2_target.py").write_text("X = 'task2'\n", encoding="utf-8", newline="\n")
    (ws / "task2_new.py").write_text("NEW = 1\n", encoding="utf-8", newline="\n")
    post_hashes = {
        "task2_target.py": compute_sha256_text("X = 'task2'\n"),
        "task2_new.py": compute_sha256_text("NEW = 1\n"),
    }
    diff = mgr.identify_changed_files(snap)
    assert diff == {"task2_target.py": "modified", "task2_new.py": "created"}

    # Simulate external user modification after Task 2 applied changes
    (ws / "task2_target.py").write_text("X = 'user manual edit'\n", encoding="utf-8", newline="\n")
    conflict_audit = mgr.rollback_task_snapshot(
        snap,
        expected_post_hashes=post_hashes,
        actor_type="development_engine",
        actor_id="mgr",
        reason="Test failure rollback",
    )
    assert conflict_audit.succeeded is False
    assert conflict_audit.conflict_files == ["task2_target.py"]
    assert (ws / "task2_target.py").read_text(encoding="utf-8") == "X = 'user manual edit'\n"
    assert (ws / "task1_done.py").read_text(encoding="utf-8") == "DONE = True\n"

    # Tampered snapshot baseline is caught by integrity verification
    snap_dir = WorkspaceSnapshotManager.get_snapshot_dir(snap.snapshot_id, str(ws))
    (snap_dir / "task2_target.py").write_text("TAMPERED\n", encoding="utf-8")
    with pytest.raises(WorkspaceSecurityError, match="baseline hash mismatch"):
        mgr.verify_snapshot_integrity(snap)
