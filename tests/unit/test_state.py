"""Unit tests for agent state and event ledger."""

import json
from pathlib import Path

from torq_code.agent.state import EventType, FileChangeRecord, LedgerEvent, RunPhase, RunState
from torq_code.gateway import ConversationMessage, MessageRole


def test_run_state_initialization():
    state = RunState(task="Build feature X", workspace_root=".")
    assert state.task == "Build feature X"
    assert state.phase == RunPhase.INITIALIZING
    assert state.iteration == 0
    assert len(state.events) == 0
    assert len(state.messages) == 0


def test_record_event():
    state = RunState(task="Test task", workspace_root=".")
    event = state.record_event(EventType.RUN_STARTED, {"detail": "started"})
    assert isinstance(event, LedgerEvent)
    assert len(state.events) == 1
    assert state.events[0].event_type == EventType.RUN_STARTED
    assert state.events[0].data["detail"] == "started"


def test_phase_transition():
    state = RunState(task="Test task", workspace_root=".")
    state.set_phase(RunPhase.INSPECTING)
    assert state.phase == RunPhase.INSPECTING
    assert len(state.events) == 1
    assert state.events[0].event_type == EventType.PHASE_CHANGED
    assert state.events[0].data["from"] == "initializing"
    assert state.events[0].data["to"] == "inspecting"


def test_file_change_tracking():
    state = RunState(task="Test task", workspace_root=".")
    state.record_file_change("src/new.py", "create", diff="+line")
    assert len(state.changed_files) == 1
    assert state.changed_files[0].path == "src/new.py"
    assert state.changed_files[0].change_type == "create"
    assert state.changed_files[0].diff == "+line"


def test_state_save_and_load(tmp_path):
    state = RunState(run_id="test1234", task="Save task", workspace_root=str(tmp_path))
    state.add_message(ConversationMessage(role=MessageRole.USER, content="Hello"))
    state.record_event(EventType.RUN_STARTED)
    state.set_phase(RunPhase.COMPLETED)
    state.final_report = "All good"

    file_path = state.save_to_disk(storage_dir=str(tmp_path / "runs"))
    assert file_path.exists()

    loaded = RunState.load_from_disk(file_path)
    assert loaded.run_id == "test1234"
    assert loaded.task == "Save task"
    assert loaded.phase == RunPhase.COMPLETED
    assert loaded.final_report == "All good"
    assert len(loaded.messages) == 1
    assert loaded.messages[0].content == "Hello"
