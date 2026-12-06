"""Filesystem watcher for TORQ CODE workspaces.

Uses watchdog to monitor the active workspace directory recursively,
debouncing events and broadcasting them over the event stream.
Ignores noisy, generated, and secret directories (.git, .venv, node_modules, .torq, etc.).
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from watchdog.events import (
    FileSystemEvent,
    FileSystemEventHandler,
    FileCreatedEvent,
    FileModifiedEvent,
    FileDeletedEvent,
    FileMovedEvent,
    DirCreatedEvent,
    DirDeletedEvent,
    DirMovedEvent,
)
from watchdog.observers import Observer

from torq_code.workspace import EXCLUDED_DIRS, is_excluded_dir, is_secret_path

logger = logging.getLogger(__name__)


class WorkspaceChangeEventHandler(FileSystemEventHandler):
    """Event handler that filters and queues workspace filesystem events."""

    def __init__(self, workspace_root: str, on_change: Callable[[dict[str, Any]], None]):
        super().__init__()
        self.workspace_root = Path(workspace_root).resolve()
        self.on_change = on_change

    def _should_ignore(self, path_str: str) -> bool:
        """Check if path should be ignored (excluded dirs, secrets, temporary files)."""
        try:
            path = Path(path_str).resolve()
            rel = path.relative_to(self.workspace_root)
        except (ValueError, RuntimeError):
            return True

        # Check all parts of relative path against exclusions
        for part in rel.parts:
            if is_excluded_dir(part) or part.lower() in EXCLUDED_DIRS or part == ".torq":
                return True
            if part.startswith(".") and part not in {".gitignore", ".dockerignore", ".env.example"}:
                return True

        # Check if secret path
        if is_secret_path(path):
            return True

        # Ignore temporary / editor swap files
        name = path.name
        if name.endswith((".tmp", ".swp", ".swo", "~", ".bak", ".pyc")):
            return True

        return False

    def on_created(self, event: FileSystemEvent) -> None:
        if self._should_ignore(event.src_path):
            return
        is_dir = isinstance(event, DirCreatedEvent)
        try:
            rel = str(Path(event.src_path).resolve().relative_to(self.workspace_root)).replace("\\", "/")
        except Exception:
            return
        self.on_change({
            "action": "created",
            "path": rel,
            "is_directory": is_dir,
            "timestamp": time.time(),
        })

    def on_modified(self, event: FileSystemEvent) -> None:
        if self._should_ignore(event.src_path):
            return
        is_dir = event.is_directory
        try:
            rel = str(Path(event.src_path).resolve().relative_to(self.workspace_root)).replace("\\", "/")
        except Exception:
            return
        self.on_change({
            "action": "modified",
            "path": rel,
            "is_directory": is_dir,
            "timestamp": time.time(),
        })

    def on_deleted(self, event: FileSystemEvent) -> None:
        if self._should_ignore(event.src_path):
            return
        is_dir = isinstance(event, DirDeletedEvent)
        try:
            rel = str(Path(event.src_path).resolve().relative_to(self.workspace_root)).replace("\\", "/")
        except Exception:
            return
        self.on_change({
            "action": "deleted",
            "path": rel,
            "is_directory": is_dir,
            "timestamp": time.time(),
        })

    def on_moved(self, event: FileSystemEvent) -> None:
        if self._should_ignore(event.src_path) and self._should_ignore(event.dest_path):
            return
        is_dir = isinstance(event, DirMovedEvent)
        try:
            src_rel = str(Path(event.src_path).resolve().relative_to(self.workspace_root)).replace("\\", "/")
            dest_rel = str(Path(event.dest_path).resolve().relative_to(self.workspace_root)).replace("\\", "/")
        except Exception:
            return
        self.on_change({
            "action": "moved",
            "src_path": src_rel,
            "dest_path": dest_rel,
            "path": dest_rel,
            "is_directory": is_dir,
            "timestamp": time.time(),
        })


class WorkspaceWatcher:
    """Manages active workspace directory observation with event debouncing."""

    _instance: Optional[WorkspaceWatcher] = None
    _lock = threading.Lock()

    def __init__(self) -> None:
        self.observer: Optional[Observer] = None
        self.workspace_root: Optional[str] = None
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self._debounce_window_sec = 0.2
        self._pending_events: dict[str, dict[str, Any]] = {}
        self._timer: Optional[threading.Timer] = None
        self._queue_lock = threading.Lock()

    @classmethod
    def get_instance(cls) -> WorkspaceWatcher:
        with cls._lock:
            if cls._instance is None:
                cls._instance = WorkspaceWatcher()
            return cls._instance

    def add_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """Register a callback for debounced workspace events."""
        with self._queue_lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """Unregister a workspace callback."""
        with self._queue_lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def start(self, workspace_root: str) -> None:
        """Start monitoring a workspace root directory."""
        resolved = str(Path(workspace_root).resolve())
        if self.workspace_root == resolved and self.observer and self.observer.is_alive():
            return

        self.stop()

        self.workspace_root = resolved
        event_handler = WorkspaceChangeEventHandler(resolved, self._enqueue_event)

        try:
            self.observer = Observer()
            self.observer.schedule(event_handler, path=resolved, recursive=True)
            self.observer.daemon = True
            self.observer.start()
            logger.info("Started filesystem watcher for workspace: %s", resolved)
        except Exception as e:
            logger.warning("Could not start filesystem watcher for %s: %s", resolved, e)
            self.observer = None

    def stop(self) -> None:
        """Stop active observer and cancel timers."""
        with self._queue_lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            self._pending_events.clear()

        if self.observer:
            try:
                self.observer.stop()
                self.observer.join(timeout=1.0)
            except Exception:
                pass
            self.observer = None
        self.workspace_root = None
        logger.info("Filesystem watcher stopped.")

    def switch_workspace(self, new_workspace_root: str) -> None:
        """Safely switch watcher to a new workspace."""
        self.start(new_workspace_root)

    def _enqueue_event(self, event: dict[str, Any]) -> None:
        """Debounce filesystem events to prevent notification floods."""
        key = f"{event.get('action')}:{event.get('path')}"
        with self._queue_lock:
            self._pending_events[key] = event
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(self._debounce_window_sec, self._flush_events)
            self._timer.daemon = True
            self._timer.start()

    def _flush_events(self) -> None:
        """Emit queued unique events to listeners."""
        with self._queue_lock:
            events = list(self._pending_events.values())
            self._pending_events.clear()
            self._timer = None

        if not events:
            return

        batch_payload = {
            "event": "fs_changed",
            "workspace_root": self.workspace_root,
            "changes": events,
            "count": len(events),
        }

        for listener in list(self._listeners):
            try:
                listener(batch_payload)
            except Exception as e:
                logger.debug("Error delivering workspace event to listener: %s", e)
