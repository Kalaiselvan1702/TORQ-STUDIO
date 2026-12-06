"""Comprehensive Unit & Integration Tests for:
1. WorkspaceSnapshotManager (isolated sandbox directory, pending changes, apply, discard)
2. RunEventBroadcaster (publish, subscribe, replay buffer, sequence numbers)
3. ExecutionPlanTracker (markdown title cleaning, tool matching, status transitions)
4. RunCheckpointManager (atomic persistence, latest checkpoint lookup, natural-language resume intent)
5. UI Endpoints (SSE event stream, pending diffs, snapshot approval, discard)
"""

import asyncio
import json
import os
import shutil
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from starlette.testclient import TestClient

from torq_code.agent.checkpoint import (
    RunCheckpoint,
    RunCheckpointManager,
    is_resume_intent,
)
from torq_code.agent.checklist import (
    ChecklistTask,
    ExecutionPlanTracker,
    TaskStatus,
    clean_markdown_text,
)
from torq_code.agent.controller import AgentController
from torq_code.agent.events import RunEvent, RunEventBroadcaster
from torq_code.agent.state import ExecutionMode, FileChangeRecord, RunPhase, RunState
from torq_code.config import Settings
from torq_code.tools.registry import create_default_registry
from torq_code.ui.app import create_ui_app
from torq_code.workspace.snapshot import WorkspaceSnapshotManager


# ---------------------------------------------------------------------------
# 1. WorkspaceSnapshotManager Tests
# ---------------------------------------------------------------------------

def test_workspace_snapshot_lifecycle(tmp_path: Path):
    ws_root = tmp_path / "my_project"
    ws_root.mkdir()
    (ws_root / "existing.py").write_text("print('original')", encoding="utf-8")
    (ws_root / "README.md").write_text("# Project", encoding="utf-8")

    run_id = "run-test-snap-01"

    # Create isolated snapshot
    snap_dir = WorkspaceSnapshotManager.create_snapshot(run_id, str(ws_root))
    assert snap_dir.exists()
    assert (snap_dir / "existing.py").exists()
    assert (snap_dir / "README.md").exists()

    # Verify no pending changes initially
    pending_initial = WorkspaceSnapshotManager.get_pending_changes(run_id, str(ws_root))
    assert pending_initial == []

    # Modify existing file and create new file inside snapshot
    (snap_dir / "existing.py").write_text("print('updated')", encoding="utf-8")
    sub_dir = snap_dir / "sub"
    sub_dir.mkdir()
    (sub_dir / "new_module.py").write_text("x = 42", encoding="utf-8")

    # Pending changes check
    pending = WorkspaceSnapshotManager.get_pending_changes(run_id, str(ws_root))
    pending_paths = {p["path"]: p["change_type"] for p in pending}
    assert pending_paths.get("existing.py") == "modified"
    assert pending_paths.get("sub/new_module.py") == "new"

    # Snapshot file content check
    content_new = WorkspaceSnapshotManager.get_snapshot_file_content(run_id, str(ws_root), "sub/new_module.py")
    assert content_new == "x = 42"
    content_mod = WorkspaceSnapshotManager.get_snapshot_file_content(run_id, str(ws_root), "existing.py")
    assert content_mod == "print('updated')"

    # Verify real workspace was NOT modified yet (isolation guarantee)
    assert (ws_root / "existing.py").read_text(encoding="utf-8") == "print('original')"
    assert not (ws_root / "sub" / "new_module.py").exists()

    # Apply snapshot
    applied_files = WorkspaceSnapshotManager.apply_snapshot(run_id, str(ws_root))
    assert len(applied_files) == 2
    assert (ws_root / "existing.py").read_text(encoding="utf-8") == "print('updated')"
    assert (ws_root / "sub" / "new_module.py").read_text(encoding="utf-8") == "x = 42"

    # Snapshot directory should be cleaned up after apply
    assert not snap_dir.exists()


def test_workspace_snapshot_discard(tmp_path: Path):
    ws_root = tmp_path / "discard_project"
    ws_root.mkdir()
    (ws_root / "keep.txt").write_text("important", encoding="utf-8")

    run_id = "run-discard-01"
    snap_dir = WorkspaceSnapshotManager.create_snapshot(run_id, str(ws_root))
    (snap_dir / "unwanted.py").write_text("discard me", encoding="utf-8")

    assert snap_dir.exists()
    WorkspaceSnapshotManager.discard_snapshot(run_id, str(ws_root))
    assert not snap_dir.exists()
    assert not (ws_root / "unwanted.py").exists()
    assert (ws_root / "keep.txt").read_text(encoding="utf-8") == "important"


# ---------------------------------------------------------------------------
# 2. RunEventBroadcaster Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_event_broadcaster_subscribe_publish_replay():
    broadcaster = RunEventBroadcaster()
    run_id = "run-stream-test"

    # Publish an event before subscription to test replay buffer
    broadcaster.publish_sync(
        run_id=run_id,
        event_type="agent.started",
        payload={"mode": "agent", "task": "Initial task"},
    )

    # Subscribe and verify generator receives replay
    stream = broadcaster.subscribe(run_id)
    first_ev = await anext(stream)
    assert first_ev.event_type == "agent.started"
    assert first_ev.sequence == 1
    assert first_ev.run_id == run_id

    # Publish live event
    broadcaster.publish_sync(
        run_id=run_id,
        event_type="file.created",
        payload={"path": "calc/core.py"},
    )
    second_ev = await anext(stream)
    assert second_ev.event_type == "file.created"
    assert second_ev.sequence == 2
    assert second_ev.payload["path"] == "calc/core.py"


# ---------------------------------------------------------------------------
# 3. ExecutionPlanTracker & Markdown Title Cleaning Tests
# ---------------------------------------------------------------------------

def test_clean_markdown_text():
    assert clean_markdown_text("**Create package skeleton**") == "Create package skeleton"
    assert clean_markdown_text("Implement `calculator.py` with `add`") == "Implement calculator.py with add"
    assert clean_markdown_text("1.  **Add tests** in `tests/`  ") == "Add tests in tests/"
    assert clean_markdown_text("- [ ] *Refactor engine*") == "Refactor engine"


def test_checklist_tracker_lifecycle():
    raw_plan = """
    1. **Create package skeleton** - add calculator/__init__.py
    2. **Implement operations** - write calculator/operations.py
    3. **Write tests** - add tests/test_operations.py
    4. **Execute pytest** in Docker sandbox
    """
    tracker = ExecutionPlanTracker.from_plan_text(raw_plan)
    assert len(tracker.tasks) == 4
    assert tracker.tasks[0].title == "Create package skeleton"
    assert tracker.tasks[1].title == "Implement operations"
    assert tracker.tasks[2].title == "Write tests"
    assert tracker.tasks[3].title == "Execute pytest"
    assert all(t.status == TaskStatus.PENDING for t in tracker.tasks)

    # Simulate start of file creation for task 0
    tracker.on_tool_started("create_file", {"path": "calculator/__init__.py"})
    assert tracker.tasks[0].status == TaskStatus.IN_PROGRESS

    # Complete tool
    tracker.on_tool_completed("create_file", {"path": "calculator/__init__.py"}, True, "File created")
    assert tracker.tasks[0].status == TaskStatus.COMPLETED

    # Task 1
    tracker.on_tool_started("write_file", {"path": "calculator/operations.py"})
    assert tracker.tasks[1].status == TaskStatus.IN_PROGRESS
    tracker.on_tool_completed("write_file", {"path": "calculator/operations.py"}, True, "Content written")
    assert tracker.tasks[1].status == TaskStatus.COMPLETED

    # Task 2
    tracker.on_tool_started("create_file", {"path": "tests/test_operations.py"})
    assert tracker.tasks[2].status == TaskStatus.IN_PROGRESS
    tracker.on_tool_completed("create_file", {"path": "tests/test_operations.py"}, True, "Tests written")
    assert tracker.tasks[2].status == TaskStatus.COMPLETED

    # Task 3 (Pytest execution)
    tracker.on_tool_started("run_pytest", {"args": "-q"})
    assert tracker.tasks[3].status == TaskStatus.IN_PROGRESS
    tracker.on_tool_completed("run_pytest", {"args": "-q"}, True, "3 passed in 0.05s")
    assert tracker.tasks[3].status == TaskStatus.COMPLETED


# ---------------------------------------------------------------------------
# 4. RunCheckpointManager & Resume Intent Recognition Tests
# ---------------------------------------------------------------------------

def test_resume_intent_detection():
    # True positives
    assert is_resume_intent("continue") is True
    assert is_resume_intent("resume") is True
    assert is_resume_intent("proceed") is True
    assert is_resume_intent("carry on") is True
    assert is_resume_intent("continue task") is True
    assert is_resume_intent("resume the execution") is True
    assert is_resume_intent("go on") is True

    # False positives (actual tasks)
    assert is_resume_intent("write unit tests for calculator") is False
    assert is_resume_intent("create a python script to parse logs") is False
    assert is_resume_intent("explain how the algorithm works") is False


def test_checkpoint_atomic_save_load_and_delete(tmp_path: Path):
    ws_root = str(tmp_path)
    session_id = "test-session-42"

    state = RunState(
        run_id="run-chk-001",
        task="Build calculator CLI",
        workspace_root=ws_root,
        mode=ExecutionMode.AGENT,
        iteration=3,
        phase=RunPhase.PAUSED,
    )
    state.changed_files = [FileChangeRecord(path="calc/cli.py", change_type="new")]

    tracker = ExecutionPlanTracker(tasks=[
        ChecklistTask(task_id="t1", title="Setup package", status=TaskStatus.COMPLETED),
        ChecklistTask(task_id="t2", title="Add CLI", status=TaskStatus.IN_PROGRESS),
    ])

    # Save Checkpoint
    checkpoint = RunCheckpointManager.save_checkpoint(
        workspace_root=ws_root,
        state=state,
        session_id=session_id,
        checklist_tracker=tracker,
        snapshot_id="run-chk-001",
    )
    assert checkpoint.run_id == "run-chk-001"
    assert checkpoint.iteration == 3
    assert len(checkpoint.checklist) == 2

    # Load latest checkpoint for session
    loaded = RunCheckpointManager.get_latest_paused_checkpoint(ws_root, session_id)
    assert loaded is not None
    assert loaded.run_id == "run-chk-001"
    assert loaded.original_task == "Build calculator CLI"
    assert len(loaded.checklist) == 2
    assert loaded.checklist[0]["status"] == "completed"

    # Delete checkpoint
    RunCheckpointManager.delete_checkpoint(ws_root, "run-chk-001", session_id)
    assert RunCheckpointManager.get_checkpoint(ws_root, "run-chk-001") is None
    assert RunCheckpointManager.get_latest_paused_checkpoint(ws_root, session_id) is None


# ---------------------------------------------------------------------------
# 5. UI API Endpoints: Pending Diffs, Approval & Discard
# ---------------------------------------------------------------------------

def test_ui_snapshot_approval_and_discard_endpoints(tmp_path: Path):
    app = create_ui_app(workspace_root=str(tmp_path), settings=Settings())
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    run_id = "run-api-test-99"
    snap_dir = WorkspaceSnapshotManager.create_snapshot(run_id, str(tmp_path))
    (snap_dir / "generated.py").write_text("# Autogenerated file", encoding="utf-8")

    # 1. Query pending diff
    res_pending = client.get(f"/api/runs/{run_id}/pending")
    assert res_pending.status_code == 200
    data_p = res_pending.json()
    assert data_p["run_id"] == run_id
    assert len(data_p["pending_changes"]) == 1
    assert data_p["pending_changes"][0]["path"] == "generated.py"

    # 2. Approve & Apply
    res_approve = client.post(f"/api/runs/{run_id}/approve")
    assert res_approve.status_code == 200
    assert res_approve.json()["status"] == "approved"
    assert (tmp_path / "generated.py").exists()

    # 3. Create another snapshot and discard it
    run_id_2 = "run-api-test-100"
    snap_dir_2 = WorkspaceSnapshotManager.create_snapshot(run_id_2, str(tmp_path))
    (snap_dir_2 / "discard_me.py").write_text("# To be discarded", encoding="utf-8")

    res_discard = client.post(f"/api/runs/{run_id_2}/discard")
    assert res_discard.status_code == 200
    assert res_discard.json()["status"] == "discarded"
    assert not (tmp_path / "discard_me.py").exists()
