"""Unit tests for the TORQ CODE Filesystem Deletion Engine.

Covers tests A through L:
- Test A: Single file deletion
- Test B: Empty directory deletion
- Test C: Non-empty directory deletion
- Test D: Deeply nested directory deletion (4+ levels)
- Test E: Selective recursive deletion with preserve patterns
- Test F: Snapshot unapproved isolation
- Test G: Approved deletion commit to real workspace
- Test H: Path escape rejection and protected path boundaries
- Test I: Windows path normalization
- Test J: Read-only / locked file permission handling
- Test K: Event emission and change tracking
- Test L: Subsequent inspection after deletion
"""

import os
import stat
import pytest
from pathlib import Path

from torq_code.tools.mutations import (
    DeleteFileTool,
    DeleteDirectoryTool,
    DeleteDirectoryRecursiveTool,
)
from torq_code.workspace.snapshot import WorkspaceSnapshotManager
from torq_code.tools.filesystem import ListFilesTool, ReadFileTool
from torq_code.agent.state import RunState
from torq_code.agent.memory import WorkingMemory


@pytest.mark.asyncio
async def test_a_single_file_deletion(tmp_path: Path):
    """Test A: delete_file succeeds for a single file and fails on directories."""
    file_path = tmp_path / "hello.py"
    file_path.write_text("print('hello')", encoding="utf-8")

    tool = DeleteFileTool()
    res = await tool.execute({"path": "hello.py"}, workspace_root=str(tmp_path))
    assert res.success
    assert not file_path.exists()
    assert "hello.py" in res.artifacts

    # Cannot delete directory with delete_file
    sub_dir = tmp_path / "mydir"
    sub_dir.mkdir()
    res_dir = await tool.execute({"path": "mydir"}, workspace_root=str(tmp_path))
    assert not res_dir.success
    assert "is a directory" in res_dir.error
    assert sub_dir.exists()


@pytest.mark.asyncio
async def test_b_empty_directory_deletion(tmp_path: Path):
    """Test B: delete_directory succeeds for empty dirs, rejects files and non-empty dirs."""
    empty_dir = tmp_path / "empty_dir"
    empty_dir.mkdir()

    tool = DeleteDirectoryTool()
    res = await tool.execute({"path": "empty_dir"}, workspace_root=str(tmp_path))
    assert res.success
    assert not empty_dir.exists()

    # Rejects deleting a file
    file_path = tmp_path / "foo.txt"
    file_path.write_text("content", encoding="utf-8")
    res_file = await tool.execute({"path": "foo.txt"}, workspace_root=str(tmp_path))
    assert not res_file.success
    assert "is a file" in res_file.error

    # Rejects non-empty directory
    non_empty = tmp_path / "non_empty"
    non_empty.mkdir()
    (non_empty / "child.txt").write_text("child", encoding="utf-8")
    res_non_empty = await tool.execute({"path": "non_empty"}, workspace_root=str(tmp_path))
    assert not res_non_empty.success
    assert "not empty" in res_non_empty.error
    assert non_empty.exists()


@pytest.mark.asyncio
async def test_c_non_empty_directory_deletion(tmp_path: Path):
    """Test C: delete_directory_recursive removes directory with files and subdirectories."""
    pkg = tmp_path / "mypackage"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "core.py").write_text("x = 1", encoding="utf-8")

    tool = DeleteDirectoryRecursiveTool()
    res = await tool.execute({"path": "mypackage"}, workspace_root=str(tmp_path))
    assert res.success
    assert not pkg.exists()


@pytest.mark.asyncio
async def test_d_deeply_nested_directory_deletion(tmp_path: Path):
    """Test D: Deeply nested directory deletion (4+ levels)."""
    deep_path = tmp_path / "level1" / "level2" / "level3" / "level4"
    deep_path.mkdir(parents=True)
    leaf_file = deep_path / "deep_module.py"
    leaf_file.write_text("VAL = 42", encoding="utf-8")

    tool = DeleteDirectoryRecursiveTool()
    res = await tool.execute({"path": "level1"}, workspace_root=str(tmp_path))
    assert res.success
    assert not (tmp_path / "level1").exists()


@pytest.mark.asyncio
async def test_e_preserve_specific_file(tmp_path: Path):
    """Test E: delete_directory_recursive preserves specified files matching pattern."""
    target_dir = tmp_path / "calculator_clean"
    target_dir.mkdir()
    (target_dir / "calculator.py").write_text("def calc(): pass", encoding="utf-8")
    (target_dir / "temp_1.tmp").write_text("temp", encoding="utf-8")
    (target_dir / "temp_2.txt").write_text("temp", encoding="utf-8")
    (target_dir / "doc.md").write_text("# Doc", encoding="utf-8")

    tool = DeleteDirectoryRecursiveTool()
    res = await tool.execute(
        {
            "path": "calculator_clean",
            "preserve_patterns": ["calculator.py", "*.md"],
        },
        workspace_root=str(tmp_path),
    )
    assert res.success
    assert (target_dir / "calculator.py").exists()
    assert (target_dir / "doc.md").exists()
    assert not (target_dir / "temp_1.tmp").exists()
    assert not (target_dir / "temp_2.txt").exists()


@pytest.mark.asyncio
async def test_f_snapshot_unapproved_isolation(tmp_path: Path):
    """Test F: Snapshot unapproved changes do not affect original workspace; discard clears snapshot."""
    run_id = "test-run-unapproved-f"
    orig_file = tmp_path / "important.py"
    orig_file.write_text("ORIGINAL CONTENT", encoding="utf-8")

    # Create snapshot
    sdir = WorkspaceSnapshotManager.create_snapshot(run_id, str(tmp_path))
    assert sdir.exists()
    assert (sdir / "important.py").exists()

    # Agent deletes file in snapshot
    del_tool = DeleteFileTool()
    del_res = await del_tool.execute({"path": "important.py"}, workspace_root=str(sdir))
    assert del_res.success
    assert not (sdir / "important.py").exists()

    # Original workspace MUST be untouched
    assert orig_file.exists()
    assert orig_file.read_text(encoding="utf-8") == "ORIGINAL CONTENT"

    # Pending changes must detect deletion
    pending = WorkspaceSnapshotManager.get_pending_changes(run_id, str(tmp_path))
    assert len(pending) == 1
    assert pending[0]["path"] == "important.py"
    assert pending[0]["change_type"] == "deleted"

    # Discard snapshot
    WorkspaceSnapshotManager.discard_snapshot(run_id, str(tmp_path))
    assert not sdir.exists()
    assert orig_file.exists()


@pytest.mark.asyncio
async def test_g_approved_deletion_commit(tmp_path: Path):
    """Test G: Approved deletion in snapshot is committed to original workspace."""
    run_id = "test-run-approved-g"
    target_pkg = tmp_path / "old_calculator"
    target_pkg.mkdir()
    (target_pkg / "ops.py").write_text("x = 10", encoding="utf-8")
    (target_pkg / "test.py").write_text("def test(): pass", encoding="utf-8")
    surviving = tmp_path / "surviving.py"
    surviving.write_text("KEEP ME", encoding="utf-8")

    # Create snapshot
    sdir = WorkspaceSnapshotManager.create_snapshot(run_id, str(tmp_path))
    assert (sdir / "old_calculator" / "ops.py").exists()

    # Delete in snapshot
    rec_tool = DeleteDirectoryRecursiveTool()
    res = await rec_tool.execute({"path": "old_calculator"}, workspace_root=str(sdir))
    assert res.success
    assert not (sdir / "old_calculator").exists()

    # Pending changes check
    pending = WorkspaceSnapshotManager.get_pending_changes(run_id, str(tmp_path))
    deleted_paths = [p["path"] for p in pending if p["change_type"] == "deleted"]
    assert "old_calculator/ops.py" in deleted_paths
    assert "old_calculator/test.py" in deleted_paths

    # Apply approved snapshot
    applied = WorkspaceSnapshotManager.apply_snapshot(run_id, str(tmp_path))
    assert not (tmp_path / "old_calculator").exists()
    assert surviving.exists()
    assert surviving.read_text(encoding="utf-8") == "KEEP ME"


@pytest.mark.asyncio
async def test_h_path_escape_and_protection(tmp_path: Path):
    """Test H: Path traversal escapes and protected directories (.torq, root) are rejected."""
    del_file = DeleteFileTool()
    del_dir = DeleteDirectoryTool()
    del_rec = DeleteDirectoryRecursiveTool()

    # Reject root deletion
    res_root = await del_file.execute({"path": "."}, workspace_root=str(tmp_path))
    assert not res_root.success
    assert "workspace root" in res_root.error.lower()

    res_root2 = await del_rec.execute({"path": "/"}, workspace_root=str(tmp_path))
    assert not res_root2.success
    assert "workspace root" in res_root2.error.lower()

    # Reject path traversal outside workspace
    res_escape = await del_file.execute({"path": "../../outside.txt"}, workspace_root=str(tmp_path))
    assert not res_escape.success

    # Reject protected metadata
    torq_meta = tmp_path / ".torq"
    torq_meta.mkdir()
    (torq_meta / "secrets.json").write_text("{}", encoding="utf-8")

    res_torq = await del_rec.execute({"path": ".torq"}, workspace_root=str(tmp_path))
    assert not res_torq.success
    assert "protected" in res_torq.error.lower()
    assert torq_meta.exists()


@pytest.mark.asyncio
async def test_i_windows_path_normalization(tmp_path: Path):
    """Test I: Windows backslashes are normalized and handled safely."""
    pkg = tmp_path / "win_pkg"
    pkg.mkdir()
    child = pkg / "module.py"
    child.write_text("val = 1", encoding="utf-8")

    tool = DeleteFileTool()
    res = await tool.execute({"path": "win_pkg\\module.py"}, workspace_root=str(tmp_path))
    assert res.success
    assert not child.exists()


@pytest.mark.asyncio
async def test_j_readonly_permission_handling(tmp_path: Path):
    """Test J: Read-only files with S_IREAD on Windows are successfully deleted."""
    ro_file = tmp_path / "readonly.txt"
    ro_file.write_text("read only text", encoding="utf-8")

    # Set read-only
    os.chmod(ro_file, stat.S_IREAD)

    tool = DeleteFileTool()
    res = await tool.execute({"path": "readonly.txt"}, workspace_root=str(tmp_path))
    assert res.success
    assert not ro_file.exists()


def test_k_working_memory_deletion_labels():
    """Test K: Working memory records accurate human-readable labels for deletion tools."""
    state = RunState(task="Cleanup", mode="agent", workspace_root=".")
    state.working_memory = WorkingMemory(task_goal="Cleanup workspace")

    state.record_file_change("temp.py", "delete_file")
    state.record_file_change("empty_folder", "delete_directory")
    state.record_file_change("old_package", "delete_directory_recursive")

    mutations = state.working_memory.mutations
    summaries = [f"{m.path}: {m.summary}" for m in mutations]

    assert "temp.py: File deleted" in summaries
    assert "empty_folder: Directory deleted" in summaries
    assert "old_package: Directory deleted (recursive)" in summaries


@pytest.mark.asyncio
async def test_l_subsequent_agent_inspection(tmp_path: Path):
    """Test L: Subsequent list_files and read_file calls verify surviving state after deletion."""
    (tmp_path / "survivor.py").write_text("I survive", encoding="utf-8")
    dead_file = tmp_path / "dead.py"
    dead_file.write_text("I will be deleted", encoding="utf-8")

    # Delete dead_file
    del_tool = DeleteFileTool()
    await del_tool.execute({"path": "dead.py"}, workspace_root=str(tmp_path))

    # Inspection tools must reflect the deletion
    list_tool = ListFilesTool()
    list_res = await list_tool.execute({}, workspace_root=str(tmp_path))
    assert list_res.success
    assert "survivor.py" in list_res.output
    assert "dead.py" not in list_res.output

    read_tool = ReadFileTool()
    read_res = await read_tool.execute({"path": "dead.py"}, workspace_root=str(tmp_path))
    assert not read_res.success
    assert "not a file" in read_res.error or "does not exist" in read_res.error
