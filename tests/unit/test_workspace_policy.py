"""Unit tests for WorkspacePolicy boundary enforcement."""

from __future__ import annotations

from pathlib import Path

import pytest

from torq_studio.development.workspace_policy import WorkspacePolicy


def test_workspace_policy_accepts_temp_and_sample_workspaces(tmp_path: Path) -> None:
    """Clean temporary workspaces and SampleTest1 are authorized cleanly."""
    ws = tmp_path / "project_ws"
    ws.mkdir()
    policy = WorkspacePolicy(authorized_project_root=ws)
    assert policy.authorized_project_root == ws.resolve()
    assert policy.allow_file_deletion is False
    assert policy.allow_file_rename is False
    assert policy.require_snapshot_before_write is True

    repo_root = Path(__file__).resolve().parents[2]
    sample1 = repo_root / "SampleTest1"
    if sample1.is_dir():
        s_policy = WorkspacePolicy(authorized_project_root=sample1)
        assert s_policy.authorized_project_root == sample1.resolve()


def test_workspace_policy_blocks_torq_code_and_studio_self_repo() -> None:
    """TORQ CODE and TORQ STUDIO's own root are rejected by default."""
    repo_root = Path(__file__).resolve().parents[2]
    torq_code = repo_root.parent / "TORQ CODE"
    if torq_code.is_dir():
        with pytest.raises(ValueError, match="TORQ CODE"):
            WorkspacePolicy(authorized_project_root=torq_code)

    with pytest.raises(ValueError, match="TORQ STUDIO"):
        WorkspacePolicy(authorized_project_root=repo_root)


def test_workspace_policy_rejects_missing_or_null_root(tmp_path: Path) -> None:
    """Nonexistent directories and null-byte paths fail closed."""
    with pytest.raises(ValueError):
        WorkspacePolicy(authorized_project_root=tmp_path / "does_not_exist")
    with pytest.raises(ValueError):
        WorkspacePolicy(authorized_project_root="bad\x00root")
