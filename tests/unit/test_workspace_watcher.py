"""Unit tests for WorkspaceWatcher real-time filesystem synchronization."""
import time
from pathlib import Path
from torq_code.workspace.watcher import WorkspaceWatcher, WorkspaceChangeEventHandler


def test_watcher_singleton():
    w1 = WorkspaceWatcher.get_instance()
    w2 = WorkspaceWatcher.get_instance()
    assert w1 is w2


def test_watcher_excluded_paths(tmp_path: Path):
    events = []
    handler = WorkspaceChangeEventHandler(workspace_root=str(tmp_path), on_change=lambda e: events.append(e))
    
    # Excluded directories
    assert handler._should_ignore(str(tmp_path / ".torq" / "snapshots" / "snap1.json")) is True
    assert handler._should_ignore(str(tmp_path / ".git" / "HEAD")) is True
    assert handler._should_ignore(str(tmp_path / ".venv" / "lib" / "site-packages")) is True
    assert handler._should_ignore(str(tmp_path / "__pycache__" / "file.pyc")) is True

    # Legitimate project files
    assert handler._should_ignore(str(tmp_path / "main.py")) is False
    assert handler._should_ignore(str(tmp_path / "src" / "module.py")) is False
    assert handler._should_ignore(str(tmp_path / "README.md")) is False


def test_watcher_event_dispatch(tmp_path: Path):
    received_events = []

    watcher = WorkspaceWatcher()
    watcher._debounce_window_sec = 0.05
    watcher.add_listener(lambda e: received_events.append(e))
    watcher.start(str(tmp_path))

    try:
        # Create a file
        test_file = tmp_path / "sample.py"
        test_file.write_text("print('hello')", encoding="utf-8")
        
        # Give watchdog and debouncer time to fire
        time.sleep(0.4)
        assert len(received_events) >= 1
        
        all_changed_paths = []
        for batch in received_events:
            for ch in batch.get("changes", []):
                all_changed_paths.append(ch.get("path"))

        assert any("sample.py" in str(p) for p in all_changed_paths)

        # Create an excluded file (.torq/hidden.txt)
        torq_dir = tmp_path / ".torq"
        torq_dir.mkdir(exist_ok=True)
        (torq_dir / "hidden.txt").write_text("hidden", encoding="utf-8")
        
        time.sleep(0.2)
        # Should not have any event for .torq/hidden.txt
        all_changed_paths_after = []
        for batch in received_events:
            for ch in batch.get("changes", []):
                all_changed_paths_after.append(ch.get("path"))
        assert not any(".torq" in str(p) for p in all_changed_paths_after)

    finally:
        watcher.stop()


def test_watcher_switch_workspace(tmp_path: Path):
    dir_a = tmp_path / "dir_a"
    dir_b = tmp_path / "dir_b"
    dir_a.mkdir()
    dir_b.mkdir()

    received = []
    watcher = WorkspaceWatcher()
    watcher._debounce_window_sec = 0.05
    watcher.add_listener(lambda ev: received.append(ev))
    watcher.start(str(dir_a))

    try:
        watcher.switch_workspace(str(dir_b))
        assert Path(watcher.workspace_root).resolve() == dir_b.resolve()

        b_file = dir_b / "file_b.txt"
        b_file.write_text("b content", encoding="utf-8")
        time.sleep(0.4)

        all_paths = [
            ch.get("path")
            for batch in received
            for ch in batch.get("changes", [])
        ]
        assert any("file_b.txt" in str(p) for p in all_paths)
    finally:
        watcher.stop()
