"""Unit tests for ChangeManager lifecycle, snapshot creation, and history tracking."""

from __future__ import annotations

from typing import TYPE_CHECKING

from torq_studio.development.change_manager import ChangeManager
from torq_studio.development.contracts import (
    FileOperation,
    ProposedFileChange,
    compute_sha256_text,
)
from torq_studio.development.workspace_policy import WorkspacePolicy

if TYPE_CHECKING:
    from pathlib import Path


def test_change_manager_applies_tracks_history_and_rolls_back(tmp_path: Path) -> None:
    """ChangeManager validates, snapshots, applies atomically, and preserves audit trail."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "app.py").write_text("V = 1\n", encoding="utf-8", newline="\n")
    v1_hash = compute_sha256_text("V = 1\n")

    mgr = ChangeManager(WorkspacePolicy(authorized_project_root=ws))
    out = mgr.apply_changes(
        project_id="proj-1",
        workflow_id="wf-1",
        work_item_id="wi-1",
        execution_id="exec-1",
        engineering_plan_version=1,
        task_id="TASK-001",
        proposed_changes=[
            ProposedFileChange(
                relative_path="app.py",
                operation=FileOperation.UPDATE,
                expected_original_sha256=v1_hash,
                new_content="V = 2\n",
                reason="Upgrade V",
                related_task_id="TASK-001",
                related_requirement_ids=["FR-001"],
            ),
            ProposedFileChange(
                relative_path="helper.py",
                operation=FileOperation.CREATE,
                new_content="H = 1\n",
                reason="Add helper",
                related_task_id="TASK-001",
                related_requirement_ids=["FR-001"],
            ),
        ],
    )
    assert out.applied is True
    assert out.snapshot is not None
    assert (ws / "app.py").read_text(encoding="utf-8") == "V = 2\n"
    assert (ws / "helper.py").read_text(encoding="utf-8") == "H = 1\n"

    audit = mgr.rollback(
        out.snapshot,
        expected_post_hashes=out.post_hashes,
        actor_type="development_engine",
        actor_id="test",
        reason="Verification failed",
    )
    assert audit.succeeded is True
    assert (ws / "app.py").read_bytes().decode("utf-8") == "V = 1\n"
    assert not (ws / "helper.py").exists()
    assert any(r.application_status == "rolled_back" for r in mgr.history)
