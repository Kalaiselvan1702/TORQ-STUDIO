"""Durable local SQLite session persistence for TORQ CODE Dashboard.

Stores chat conversations, working memory snapshots, task summaries, and run/checkpoint
references isolated per workspace root. Uses Python stdlib sqlite3 with schema migrations
and secret redaction so credentials are never persisted.
"""

from __future__ import annotations

from contextlib import closing
import copy
import json
import logging
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

_SECRET_VALUE_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"gsk_[0-9A-Za-z]{20,}"),
    re.compile(r"sk-ant-[0-9A-Za-z\-_]{16,}"),
    re.compile(r"sk-[0-9A-Za-z]{20,}"),
    re.compile(r"(?:ghp|gho|ghu|ghs)_[0-9A-Za-z]{20,}"),
    re.compile(r"github_pat_[0-9A-Za-z_]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"(Bearer\s+)([A-Za-z0-9\-._~+/]+=*)", re.IGNORECASE),
    re.compile(
        r"((?:GEMINI_API_KEY|GROQ_API_KEY|GROQ_QWEN_API_KEY|API_KEY|SECRET_KEY|PASSWORD|TOKEN)\s*[=:]\s*)([^\s\"']+)",
        re.IGNORECASE,
    ),
]


def scrub_secrets(value: Any) -> Any:
    """Recursively redact API tokens/secrets before persisting session or run payloads."""
    if isinstance(value, str):
        cleaned = value
        for idx, pat in enumerate(_SECRET_VALUE_PATTERNS):
            if idx < 8:
                cleaned = pat.sub("[REDACTED_SECRET]", cleaned)
            else:
                cleaned = pat.sub(r"\1[REDACTED_SECRET]", cleaned)
        return cleaned
    if isinstance(value, list):
        return [scrub_secrets(v) for v in value]
    if isinstance(value, dict):
        return {k: scrub_secrets(v) for k, v in value.items()}
    return value


def default_session_db_path() -> Path:
    """Return canonical local SQLite path under ~/.torq/sessions.db."""
    cfg_dir = Path.home() / ".torq"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    return cfg_dir / "sessions.db"


class SQLiteSessionStore:
    """Workspace-scoped durable SQLite storage for Web UI conversations."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path else default_session_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._init_schema()
        except sqlite3.DatabaseError as exc:
            logger.warning("Corrupt SQLite session DB %s (%s) — backing up and recreating.", self.db_path, exc)
            backup = self.db_path.with_name(f"{self.db_path.name}.corrupt.{int(time.time())}")
            try:
                if self.db_path.exists():
                    self.db_path.replace(backup)
                for suffix in ("-wal", "-shm"):
                    sidecar = self.db_path.with_name(f"{self.db_path.name}{suffix}")
                    if sidecar.exists():
                        sidecar.unlink()
            except OSError:
                pass
            self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            return conn
        except Exception:
            conn.close()
            raise

    def _init_schema(self) -> None:
        """Create tables and run forward schema migrations safely."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS schema_migrations (
                        version INTEGER PRIMARY KEY,
                        applied_at TEXT NOT NULL
                    )
                    """
                )
                cur = conn.execute("SELECT MAX(version) AS v FROM schema_migrations")
                row = cur.fetchone()
                current_version = int(row["v"]) if row and row["v"] is not None else 0

                if current_version < 1:
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS sessions (
                            workspace_root TEXT NOT NULL,
                            session_id TEXT NOT NULL,
                            name TEXT NOT NULL,
                            mode TEXT NOT NULL,
                            working_memory_json TEXT,
                            history_json TEXT NOT NULL,
                            task_history_json TEXT NOT NULL,
                            last_run_id TEXT,
                            checkpoint_id TEXT,
                            updated_at TEXT NOT NULL,
                            PRIMARY KEY (workspace_root, session_id)
                        )
                        """
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                        (SCHEMA_VERSION, datetime.now(timezone.utc).isoformat()),
                    )
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    @staticmethod
    def _norm_ws(workspace_root: str) -> str:
        return str(Path(workspace_root).resolve())

    def load_workspace_sessions(self, workspace_root: str) -> dict[str, dict[str, Any]]:
        """Load all persisted sessions for a specific workspace root."""
        ws = self._norm_ws(workspace_root)
        loaded: dict[str, dict[str, Any]] = {}
        try:
            with closing(self._connect()) as conn:
                rows = conn.execute(
                    """
                    SELECT session_id, name, mode, working_memory_json, history_json,
                           task_history_json, last_run_id, checkpoint_id
                    FROM sessions
                    WHERE workspace_root = ?
                    ORDER BY updated_at ASC
                    """,
                    (ws,),
                ).fetchall()
        except sqlite3.DatabaseError as exc:
            logger.warning("Failed to query session store %s: %s", self.db_path, exc)
            return loaded

        for row in rows:
            try:
                wm = json.loads(row["working_memory_json"]) if row["working_memory_json"] else None
            except Exception:
                wm = None
            try:
                hist = json.loads(row["history_json"]) if row["history_json"] else []
            except Exception:
                hist = []
            try:
                thist = json.loads(row["task_history_json"]) if row["task_history_json"] else []
            except Exception:
                thist = []

            loaded[row["session_id"]] = {
                "id": row["session_id"],
                "name": row["name"],
                "mode": row["mode"],
                "working_memory": wm,
                "history": hist,
                "task_history": thist,
                "last_run_id": row["last_run_id"],
                "checkpoint_id": row["checkpoint_id"],
            }
        return loaded

    @staticmethod
    def _json_default(obj: Any) -> Any:
        if hasattr(obj, "isoformat"):
            return obj.isoformat()
        if hasattr(obj, "value"):
            return obj.value
        return str(obj)

    def save_session(self, workspace_root: str, session_data: dict[str, Any]) -> None:
        """Persist or update a single session cleanly with secret redaction."""
        ws = self._norm_ws(workspace_root)
        safe = scrub_secrets(copy.deepcopy(session_data))
        sid = str(safe["id"])
        wm_json = (
            json.dumps(safe.get("working_memory"), default=self._json_default)
            if safe.get("working_memory") is not None
            else None
        )
        hist_json = json.dumps(safe.get("history") or [], default=self._json_default)
        thist_json = json.dumps(safe.get("task_history") or [], default=self._json_default)
        now_iso = datetime.now(timezone.utc).isoformat()

        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO sessions (
                    workspace_root, session_id, name, mode,
                    working_memory_json, history_json, task_history_json,
                    last_run_id, checkpoint_id, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(workspace_root, session_id) DO UPDATE SET
                    name = excluded.name,
                    mode = excluded.mode,
                    working_memory_json = excluded.working_memory_json,
                    history_json = excluded.history_json,
                    task_history_json = excluded.task_history_json,
                    last_run_id = excluded.last_run_id,
                    checkpoint_id = excluded.checkpoint_id,
                    updated_at = excluded.updated_at
                """,
                (
                    ws,
                    sid,
                    str(safe.get("name") or sid),
                    str(safe.get("mode") or "agent"),
                    wm_json,
                    hist_json,
                    thist_json,
                    safe.get("last_run_id"),
                    safe.get("checkpoint_id"),
                    now_iso,
                ),
            )

    def delete_session(self, workspace_root: str, session_id: str) -> None:
        """Delete a single session row scoped to workspace_root."""
        ws = self._norm_ws(workspace_root)
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "DELETE FROM sessions WHERE workspace_root = ? AND session_id = ?",
                (ws, session_id),
            )
