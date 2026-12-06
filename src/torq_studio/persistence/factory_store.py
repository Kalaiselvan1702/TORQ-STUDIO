"""Durable SQLite persistence and centralized migrations for TORQ STUDIO.

Stores projects, workflow definitions, workflow runs, stages, work items,
approvals, artifacts, immutable artifact versions, agent executions, and audit
events inside ``~/.torq/studio.db`` (strictly separate from ``sessions.db``).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from torq_code.ui.session_store import scrub_secrets
from torq_studio.config import StudioSettings
from torq_studio.errors import StudioError, WorkflowError
from torq_studio.logging import get_studio_logger
from torq_studio.orchestration.models import (
    ApprovalRequest,
    ApprovalStatus,
    ApprovalType,
    Project,
    ProjectStatus,
    StageStatus,
    WorkflowDefinition,
    WorkflowEvent,
    WorkflowRun,
    WorkflowStage,
    WorkflowStatus,
    WorkItem,
    WorkItemStatus,
    utc_now,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

logger = get_studio_logger("persistence.factory_store")

SCHEMA_VERSION = 1

_MIGRATION_V1_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS projects (
        project_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT NOT NULL,
        workspace_root TEXT NOT NULL,
        repository_path TEXT NOT NULL,
        status TEXT NOT NULL,
        metadata_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS workflow_definitions (
        workflow_definition_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT NOT NULL,
        version TEXT NOT NULL,
        stages_json TEXT NOT NULL,
        enabled INTEGER NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS workflow_runs (
        workflow_id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL,
        workflow_definition_id TEXT NOT NULL,
        status TEXT NOT NULL,
        current_stage_id TEXT,
        created_at TEXT NOT NULL,
        started_at TEXT,
        completed_at TEXT,
        paused_at TEXT,
        cancelled_at TEXT,
        failure_reason TEXT,
        version INTEGER NOT NULL DEFAULT 1,
        metadata_json TEXT NOT NULL,
        FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE RESTRICT,
        FOREIGN KEY (workflow_definition_id)
            REFERENCES workflow_definitions(workflow_definition_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS workflow_stages (
        workflow_id TEXT NOT NULL,
        stage_id TEXT NOT NULL,
        name TEXT NOT NULL,
        description TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        status TEXT NOT NULL,
        assigned_agent_id TEXT,
        depends_on_json TEXT NOT NULL,
        input_artifact_ids_json TEXT NOT NULL,
        output_artifact_ids_json TEXT NOT NULL,
        requires_approval INTEGER NOT NULL,
        retry_count INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        started_at TEXT,
        completed_at TEXT,
        PRIMARY KEY (workflow_id, stage_id),
        FOREIGN KEY (workflow_id) REFERENCES workflow_runs(workflow_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS work_items (
        work_item_id TEXT PRIMARY KEY,
        workflow_id TEXT NOT NULL,
        stage_id TEXT NOT NULL,
        title TEXT NOT NULL,
        description TEXT NOT NULL,
        status TEXT NOT NULL,
        assigned_agent_id TEXT NOT NULL,
        dependencies_json TEXT NOT NULL,
        target_files_json TEXT NOT NULL,
        acceptance_criteria_json TEXT NOT NULL,
        priority INTEGER NOT NULL DEFAULT 0,
        retry_count INTEGER NOT NULL DEFAULT 0,
        execution_id TEXT,
        input_payload_json TEXT NOT NULL,
        artifact_type TEXT NOT NULL,
        created_at TEXT NOT NULL,
        completed_at TEXT,
        FOREIGN KEY (workflow_id, stage_id)
            REFERENCES workflow_stages(workflow_id, stage_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS approvals (
        approval_id TEXT PRIMARY KEY,
        workflow_id TEXT NOT NULL,
        stage_id TEXT NOT NULL,
        artifact_id TEXT,
        artifact_version INTEGER,
        approval_type TEXT NOT NULL,
        status TEXT NOT NULL,
        requested_at TEXT NOT NULL,
        resolved_at TEXT,
        resolved_by TEXT,
        feedback TEXT,
        version INTEGER NOT NULL DEFAULT 1,
        FOREIGN KEY (workflow_id, stage_id)
            REFERENCES workflow_stages(workflow_id, stage_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS artifacts (
        artifact_id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL,
        workflow_id TEXT NOT NULL,
        stage_id TEXT NOT NULL,
        artifact_type TEXT NOT NULL,
        latest_version INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE RESTRICT,
        FOREIGN KEY (workflow_id, stage_id)
            REFERENCES workflow_stages(workflow_id, stage_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS artifact_versions (
        artifact_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        project_id TEXT NOT NULL,
        workflow_id TEXT NOT NULL,
        stage_id TEXT NOT NULL,
        artifact_type TEXT NOT NULL,
        producer_agent_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        content_format TEXT NOT NULL,
        content TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        validation_status TEXT NOT NULL,
        approval_status TEXT NOT NULL,
        supersedes_artifact_id TEXT,
        metadata_json TEXT NOT NULL,
        PRIMARY KEY (artifact_id, version),
        FOREIGN KEY (artifact_id) REFERENCES artifacts(artifact_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_executions (
        execution_id TEXT PRIMARY KEY,
        workflow_id TEXT,
        stage_id TEXT,
        work_item_id TEXT,
        agent_id TEXT NOT NULL,
        status TEXT NOT NULL,
        started_at TEXT NOT NULL,
        completed_at TEXT,
        duration_ms REAL,
        requested_provider TEXT,
        requested_model TEXT,
        actual_provider TEXT,
        actual_model TEXT,
        fallback_used INTEGER NOT NULL DEFAULT 0,
        fallback_reason TEXT,
        iterations_used INTEGER NOT NULL DEFAULT 0,
        tool_calls_used INTEGER NOT NULL DEFAULT 0,
        validation_status TEXT NOT NULL,
        errors_json TEXT NOT NULL,
        output_preview TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS workflow_events (
        event_id TEXT PRIMARY KEY,
        workflow_id TEXT NOT NULL,
        project_id TEXT,
        stage_id TEXT,
        work_item_id TEXT,
        event_type TEXT NOT NULL,
        actor_type TEXT NOT NULL,
        actor_id TEXT NOT NULL,
        timestamp TEXT NOT NULL,
        safe_metadata_json TEXT NOT NULL,
        FOREIGN KEY (workflow_id) REFERENCES workflow_runs(workflow_id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_runs_project ON workflow_runs(project_id)",
    "CREATE INDEX IF NOT EXISTS idx_runs_status ON workflow_runs(status)",
    "CREATE INDEX IF NOT EXISTS idx_stages_workflow ON workflow_stages(workflow_id, sequence)",
    "CREATE INDEX IF NOT EXISTS idx_work_items_stage ON work_items(workflow_id, stage_id)",
    "CREATE INDEX IF NOT EXISTS idx_approvals_workflow ON approvals(workflow_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_artifacts_workflow ON artifacts(workflow_id, stage_id)",
    "CREATE INDEX IF NOT EXISTS idx_executions_workflow ON agent_executions(workflow_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_events_workflow ON workflow_events(workflow_id, timestamp)",
)

MIGRATIONS: tuple[tuple[int, str, tuple[str, ...]], ...] = (
    (1, "Initial TORQ STUDIO factory workflow & artifact schema", _MIGRATION_V1_STATEMENTS),
)


class ConcurrencyConflictError(WorkflowError):
    """Raised when an optimistic-concurrency update detects a stale version."""


def _json_dumps_safe(data: Any) -> str:
    scrubbed = scrub_secrets(data)
    return json.dumps(scrubbed, default=str)


def _json_loads_safe(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _parse_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    return datetime.fromisoformat(raw)


class FactoryStore:
    """Thread-safe SQLite WAL repository for TORQ STUDIO factory state."""

    def __init__(
        self,
        db_path: Path | None = None,
        *,
        settings: StudioSettings | None = None,
    ) -> None:
        resolved_settings = settings or StudioSettings()
        self.db_path = (
            Path(db_path).expanduser().resolve()
            if db_path is not None
            else resolved_settings.resolve_studio_db_path(create_parent=True)
        )
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_with_recovery()

    def _init_with_recovery(self) -> None:
        try:
            self._run_migrations()
        except sqlite3.DatabaseError as exc:
            logger.warning(
                "Corrupt Studio SQLite DB %s (%s) — backing up and recreating.",
                self.db_path,
                exc,
            )
            backup = self.db_path.with_name(f"{self.db_path.name}.corrupt.{int(time.time())}")
            try:
                if self.db_path.exists():
                    self.db_path.replace(backup)
                for suffix in ("-wal", "-shm"):
                    sidecar = self.db_path.with_name(f"{self.db_path.name}{suffix}")
                    if sidecar.exists():
                        sidecar.unlink()
            except OSError as os_exc:
                raise StudioError(f"Failed to recover corrupt Studio DB: {os_exc}") from os_exc
            self._run_migrations()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA foreign_keys=ON")
            return conn
        except Exception:
            conn.close()
            raise

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Acquire lock and yield an explicit ``BEGIN IMMEDIATE`` SQLite transaction."""
        with self._lock, closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    @contextmanager
    def read_connection(self) -> Iterator[sqlite3.Connection]:
        """Yield a read connection with WAL/foreign-keys pragmas enabled."""
        with self._lock, closing(self._connect()) as conn:
            yield conn

    def _run_migrations(self) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    description TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                )
                """
            )
            row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            current_version = int(row["v"]) if row and row["v"] is not None else 0

            for version, description, statements in MIGRATIONS:
                if version <= current_version:
                    continue
                for stmt in statements:
                    conn.execute(stmt)
                conn.execute(
                    """
                    INSERT INTO schema_migrations (version, description, applied_at)
                    VALUES (?, ?, ?)
                    """,
                    (version, description, utc_now().isoformat()),
                )

    def get_schema_version(self) -> int:
        """Return highest applied schema migration version."""
        with self.read_connection() as conn:
            row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            return int(row["v"]) if row and row["v"] is not None else 0

    # ── Projects ──────────────────────────────────────────────────────

    def save_project(self, project: Project) -> Project:
        """Insert or update a Project record."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO projects (
                    project_id, name, description, workspace_root, repository_path,
                    status, metadata_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    workspace_root = excluded.workspace_root,
                    repository_path = excluded.repository_path,
                    status = excluded.status,
                    metadata_json = excluded.metadata_json,
                    updated_at = excluded.updated_at
                """,
                (
                    project.project_id,
                    project.name,
                    project.description,
                    project.workspace_root,
                    project.repository_path or project.workspace_root,
                    project.status.value,
                    _json_dumps_safe(project.metadata),
                    project.created_at.isoformat(),
                    project.updated_at.isoformat(),
                ),
            )
        return project

    def get_project(self, project_id: str) -> Project | None:
        """Fetch a project by ID, returning None if absent."""
        with self.read_connection() as conn:
            row = conn.execute(
                "SELECT * FROM projects WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        if row is None:
            return None
        return Project.model_construct(
            project_id=row["project_id"],
            name=row["name"],
            description=row["description"],
            workspace_root=row["workspace_root"],
            repository_path=row["repository_path"],
            status=ProjectStatus(row["status"]),
            metadata=_json_loads_safe(row["metadata_json"], {}),
            created_at=_parse_dt(row["created_at"]) or utc_now(),
            updated_at=_parse_dt(row["updated_at"]) or utc_now(),
        )

    # ── Workflow Definitions ──────────────────────────────────────────

    def save_workflow_definition(self, definition: WorkflowDefinition) -> WorkflowDefinition:
        """Persist or update a reusable ``WorkflowDefinition``."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO workflow_definitions (
                    workflow_definition_id, name, description, version,
                    stages_json, enabled, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(workflow_definition_id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    version = excluded.version,
                    stages_json = excluded.stages_json,
                    enabled = excluded.enabled
                """,
                (
                    definition.workflow_definition_id,
                    definition.name,
                    definition.description,
                    definition.version,
                    _json_dumps_safe([s.model_dump(mode="json") for s in definition.stages]),
                    1 if definition.enabled else 0,
                    definition.created_at.isoformat(),
                ),
            )
        return definition

    def get_workflow_definition(self, workflow_definition_id: str) -> WorkflowDefinition | None:
        """Fetch a ``WorkflowDefinition`` by ID."""
        with self.read_connection() as conn:
            row = conn.execute(
                "SELECT * FROM workflow_definitions WHERE workflow_definition_id = ?",
                (workflow_definition_id,),
            ).fetchone()
        if row is None:
            return None
        return WorkflowDefinition.model_validate(
            {
                "workflow_definition_id": row["workflow_definition_id"],
                "name": row["name"],
                "description": row["description"],
                "version": row["version"],
                "stages": _json_loads_safe(row["stages_json"], []),
                "enabled": bool(row["enabled"]),
                "created_at": row["created_at"],
            }
        )

    # ── Workflow Runs, Stages & Work Items ────────────────────────────

    def create_workflow_bundle(
        self,
        run: WorkflowRun,
        stages: Sequence[WorkflowStage],
        work_items: Sequence[WorkItem],
        initial_events: Sequence[WorkflowEvent] = (),
    ) -> WorkflowRun:
        """Atomically create a workflow run, its stages, work items, and initial events."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO workflow_runs (
                    workflow_id, project_id, workflow_definition_id, status,
                    current_stage_id, created_at, started_at, completed_at,
                    paused_at, cancelled_at, failure_reason, version, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run.workflow_id,
                    run.project_id,
                    run.workflow_definition_id,
                    run.status.value,
                    run.current_stage_id,
                    run.created_at.isoformat(),
                    run.started_at.isoformat() if run.started_at else None,
                    run.completed_at.isoformat() if run.completed_at else None,
                    run.paused_at.isoformat() if run.paused_at else None,
                    run.cancelled_at.isoformat() if run.cancelled_at else None,
                    str(scrub_secrets(run.failure_reason)) if run.failure_reason else None,
                    run.version,
                    _json_dumps_safe(run.metadata),
                ),
            )
            for stage in stages:
                self._insert_stage(conn, stage)
            for item in work_items:
                self._insert_work_item(conn, item)
            for evt in initial_events:
                self._insert_event(conn, evt)
        return run

    @staticmethod
    def _insert_stage(conn: sqlite3.Connection, stage: WorkflowStage) -> None:
        conn.execute(
            """
            INSERT INTO workflow_stages (
                workflow_id, stage_id, name, description, sequence, status,
                assigned_agent_id, depends_on_json, input_artifact_ids_json,
                output_artifact_ids_json, requires_approval, retry_count,
                created_at, started_at, completed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                stage.workflow_id,
                stage.stage_id,
                stage.name,
                stage.description,
                stage.sequence,
                stage.status.value,
                stage.assigned_agent_id,
                _json_dumps_safe(stage.depends_on),
                _json_dumps_safe(stage.input_artifact_ids),
                _json_dumps_safe(stage.output_artifact_ids),
                1 if stage.requires_approval else 0,
                stage.retry_count,
                stage.created_at.isoformat(),
                stage.started_at.isoformat() if stage.started_at else None,
                stage.completed_at.isoformat() if stage.completed_at else None,
            ),
        )

    @staticmethod
    def _insert_work_item(conn: sqlite3.Connection, item: WorkItem) -> None:
        conn.execute(
            """
            INSERT INTO work_items (
                work_item_id, workflow_id, stage_id, title, description, status,
                assigned_agent_id, dependencies_json, target_files_json,
                acceptance_criteria_json, priority, retry_count, execution_id,
                input_payload_json, artifact_type, created_at, completed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.work_item_id,
                item.workflow_id,
                item.stage_id,
                item.title,
                item.description,
                item.status.value,
                item.assigned_agent_id,
                _json_dumps_safe(item.dependencies),
                _json_dumps_safe(item.target_files),
                _json_dumps_safe(item.acceptance_criteria),
                item.priority,
                item.retry_count,
                item.execution_id,
                _json_dumps_safe(item.input_payload),
                item.artifact_type,
                item.created_at.isoformat(),
                item.completed_at.isoformat() if item.completed_at else None,
            ),
        )

    @staticmethod
    def _insert_event(conn: sqlite3.Connection, event: WorkflowEvent) -> None:
        conn.execute(
            """
            INSERT INTO workflow_events (
                event_id, workflow_id, project_id, stage_id, work_item_id,
                event_type, actor_type, actor_id, timestamp, safe_metadata_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.event_id,
                event.workflow_id,
                event.project_id,
                event.stage_id,
                event.work_item_id,
                event.event_type,
                event.actor_type,
                event.actor_id,
                event.timestamp.isoformat(),
                _json_dumps_safe(event.safe_metadata),
            ),
        )

    def get_workflow_run(self, workflow_id: str) -> WorkflowRun | None:
        """Load a ``WorkflowRun`` by ID."""
        with self.read_connection() as conn:
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE workflow_id = ?",
                (workflow_id,),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_run(row)

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> WorkflowRun:
        return WorkflowRun(
            workflow_id=row["workflow_id"],
            project_id=row["project_id"],
            workflow_definition_id=row["workflow_definition_id"],
            status=WorkflowStatus(row["status"]),
            current_stage_id=row["current_stage_id"],
            created_at=_parse_dt(row["created_at"]) or utc_now(),
            started_at=_parse_dt(row["started_at"]),
            completed_at=_parse_dt(row["completed_at"]),
            paused_at=_parse_dt(row["paused_at"]),
            cancelled_at=_parse_dt(row["cancelled_at"]),
            failure_reason=row["failure_reason"],
            version=int(row["version"]),
            metadata=_json_loads_safe(row["metadata_json"], {}),
        )

    def list_non_terminal_runs(self) -> list[WorkflowRun]:
        """List all workflow runs that have not reached a terminal state."""
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM workflow_runs
                WHERE status NOT IN (?, ?, ?)
                ORDER BY created_at ASC
                """,
                (
                    WorkflowStatus.COMPLETED.value,
                    WorkflowStatus.FAILED.value,
                    WorkflowStatus.CANCELLED.value,
                ),
            ).fetchall()
        return [self._row_to_run(row) for row in rows]

    def update_workflow_run(
        self,
        run: WorkflowRun,
        *,
        event: WorkflowEvent | None = None,
    ) -> WorkflowRun:
        """Persist workflow run changes using optimistic concurrency (version check)."""
        expected_version = run.version
        new_version = expected_version + 1
        with self.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE workflow_runs SET
                    status = ?,
                    current_stage_id = ?,
                    started_at = ?,
                    completed_at = ?,
                    paused_at = ?,
                    cancelled_at = ?,
                    failure_reason = ?,
                    version = ?,
                    metadata_json = ?
                WHERE workflow_id = ? AND version = ?
                """,
                (
                    run.status.value,
                    run.current_stage_id,
                    run.started_at.isoformat() if run.started_at else None,
                    run.completed_at.isoformat() if run.completed_at else None,
                    run.paused_at.isoformat() if run.paused_at else None,
                    run.cancelled_at.isoformat() if run.cancelled_at else None,
                    str(scrub_secrets(run.failure_reason)) if run.failure_reason else None,
                    new_version,
                    _json_dumps_safe(run.metadata),
                    run.workflow_id,
                    expected_version,
                ),
            )
            if cur.rowcount == 0:
                raise ConcurrencyConflictError(
                    f"Optimistic concurrency conflict updating workflow '{run.workflow_id}' "
                    f"(expected version={expected_version}).",
                    workflow_id=run.workflow_id,
                    safe_detail="stale workflow version",
                )
            if event is not None:
                self._insert_event(conn, event)
        run.version = new_version
        return run

    def get_stages(self, workflow_id: str) -> list[WorkflowStage]:
        """Return ordered ``WorkflowStage`` objects for a workflow run."""
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM workflow_stages
                WHERE workflow_id = ?
                ORDER BY sequence ASC, stage_id ASC
                """,
                (workflow_id,),
            ).fetchall()
        return [
            WorkflowStage(
                stage_id=row["stage_id"],
                workflow_id=row["workflow_id"],
                name=row["name"],
                description=row["description"],
                sequence=int(row["sequence"]),
                status=StageStatus(row["status"]),
                assigned_agent_id=row["assigned_agent_id"],
                depends_on=_json_loads_safe(row["depends_on_json"], []),
                input_artifact_ids=_json_loads_safe(row["input_artifact_ids_json"], []),
                output_artifact_ids=_json_loads_safe(row["output_artifact_ids_json"], []),
                requires_approval=bool(row["requires_approval"]),
                retry_count=int(row["retry_count"]),
                created_at=_parse_dt(row["created_at"]) or utc_now(),
                started_at=_parse_dt(row["started_at"]),
                completed_at=_parse_dt(row["completed_at"]),
            )
            for row in rows
        ]

    def update_stage(
        self,
        stage: WorkflowStage,
        *,
        event: WorkflowEvent | None = None,
    ) -> WorkflowStage:
        """Persist updated stage status, timestamps, retry_count, and artifact IDs."""
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE workflow_stages SET
                    status = ?,
                    input_artifact_ids_json = ?,
                    output_artifact_ids_json = ?,
                    retry_count = ?,
                    started_at = ?,
                    completed_at = ?
                WHERE workflow_id = ? AND stage_id = ?
                """,
                (
                    stage.status.value,
                    _json_dumps_safe(stage.input_artifact_ids),
                    _json_dumps_safe(stage.output_artifact_ids),
                    stage.retry_count,
                    stage.started_at.isoformat() if stage.started_at else None,
                    stage.completed_at.isoformat() if stage.completed_at else None,
                    stage.workflow_id,
                    stage.stage_id,
                ),
            )
            if event is not None:
                self._insert_event(conn, event)
        return stage

    def get_work_items(
        self,
        workflow_id: str,
        stage_id: str | None = None,
    ) -> list[WorkItem]:
        """List work items for a workflow, optionally scoped to a stage."""
        with self.read_connection() as conn:
            if stage_id is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM work_items
                    WHERE workflow_id = ? AND stage_id = ?
                    ORDER BY priority DESC, created_at ASC, work_item_id ASC
                    """,
                    (workflow_id, stage_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM work_items
                    WHERE workflow_id = ?
                    ORDER BY stage_id ASC, priority DESC, created_at ASC, work_item_id ASC
                    """,
                    (workflow_id,),
                ).fetchall()
        return [
            WorkItem(
                work_item_id=row["work_item_id"],
                workflow_id=row["workflow_id"],
                stage_id=row["stage_id"],
                title=row["title"],
                description=row["description"],
                status=WorkItemStatus(row["status"]),
                assigned_agent_id=row["assigned_agent_id"],
                dependencies=_json_loads_safe(row["dependencies_json"], []),
                target_files=_json_loads_safe(row["target_files_json"], []),
                acceptance_criteria=_json_loads_safe(row["acceptance_criteria_json"], []),
                priority=int(row["priority"]),
                retry_count=int(row["retry_count"]),
                execution_id=row["execution_id"],
                input_payload=_json_loads_safe(row["input_payload_json"], {}),
                artifact_type=row["artifact_type"],
                created_at=_parse_dt(row["created_at"]) or utc_now(),
                completed_at=_parse_dt(row["completed_at"]),
            )
            for row in rows
        ]

    def save_work_item(self, item: WorkItem) -> WorkItem:
        """Insert or update a single work item."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO work_items (
                    work_item_id, workflow_id, stage_id, title, description, status,
                    assigned_agent_id, dependencies_json, target_files_json,
                    acceptance_criteria_json, priority, retry_count, execution_id,
                    input_payload_json, artifact_type, created_at, completed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(work_item_id) DO UPDATE SET
                    status = excluded.status,
                    retry_count = excluded.retry_count,
                    execution_id = excluded.execution_id,
                    completed_at = excluded.completed_at
                """,
                (
                    item.work_item_id,
                    item.workflow_id,
                    item.stage_id,
                    item.title,
                    item.description,
                    item.status.value,
                    item.assigned_agent_id,
                    _json_dumps_safe(item.dependencies),
                    _json_dumps_safe(item.target_files),
                    _json_dumps_safe(item.acceptance_criteria),
                    item.priority,
                    item.retry_count,
                    item.execution_id,
                    _json_dumps_safe(item.input_payload),
                    item.artifact_type,
                    item.created_at.isoformat(),
                    item.completed_at.isoformat() if item.completed_at else None,
                ),
            )
        return item

    # ── Approvals ─────────────────────────────────────────────────────

    def create_approval(
        self,
        approval: ApprovalRequest,
        *,
        event: WorkflowEvent | None = None,
    ) -> ApprovalRequest:
        """Persist a new pending ``ApprovalRequest``."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO approvals (
                    approval_id, workflow_id, stage_id, artifact_id, artifact_version,
                    approval_type, status, requested_at, resolved_at, resolved_by,
                    feedback, version
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    approval.approval_id,
                    approval.workflow_id,
                    approval.stage_id,
                    approval.artifact_id,
                    approval.artifact_version,
                    approval.approval_type.value,
                    approval.status.value,
                    approval.requested_at.isoformat(),
                    approval.resolved_at.isoformat() if approval.resolved_at else None,
                    approval.resolved_by,
                    str(scrub_secrets(approval.feedback)) if approval.feedback else None,
                    approval.version,
                ),
            )
            if event is not None:
                self._insert_event(conn, event)
        return approval

    def resolve_approval_tx(
        self,
        approval: ApprovalRequest,
        *,
        event: WorkflowEvent | None = None,
    ) -> ApprovalRequest:
        """Transactionally update approval decision, artifact status, and audit event."""
        expected_version = approval.version
        new_version = expected_version + 1
        with self.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE approvals SET
                    status = ?,
                    resolved_at = ?,
                    resolved_by = ?,
                    feedback = ?,
                    version = ?
                WHERE approval_id = ? AND version = ?
                """,
                (
                    approval.status.value,
                    approval.resolved_at.isoformat() if approval.resolved_at else None,
                    approval.resolved_by,
                    str(scrub_secrets(approval.feedback)) if approval.feedback else None,
                    new_version,
                    approval.approval_id,
                    expected_version,
                ),
            )
            if cur.rowcount == 0:
                raise ConcurrencyConflictError(
                    f"Optimistic concurrency conflict resolving approval '{approval.approval_id}'.",
                    workflow_id=approval.workflow_id,
                    stage=approval.stage_id,
                    safe_detail="stale approval version",
                )
            if approval.artifact_id is not None and approval.artifact_version is not None:
                conn.execute(
                    """
                    UPDATE artifact_versions
                    SET approval_status = ?
                    WHERE artifact_id = ? AND version = ?
                    """,
                    (
                        approval.status.value,
                        approval.artifact_id,
                        approval.artifact_version,
                    ),
                )
            if event is not None:
                self._insert_event(conn, event)
        approval.version = new_version
        return approval

    def get_approval(self, approval_id: str) -> ApprovalRequest | None:
        """Load an approval request by ID."""
        with self.read_connection() as conn:
            row = conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ?",
                (approval_id,),
            ).fetchone()
        return self._row_to_approval(row) if row is not None else None

    def list_approvals(
        self,
        workflow_id: str | None = None,
        *,
        status: ApprovalStatus | None = None,
    ) -> list[ApprovalRequest]:
        """List approvals filtered optionally by workflow_id and status."""
        clauses: list[str] = []
        params: list[Any] = []
        if workflow_id is not None:
            clauses.append("workflow_id = ?")
            params.append(workflow_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM approvals {where} ORDER BY requested_at ASC"  # noqa: S608
        with self.read_connection() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [self._row_to_approval(r) for r in rows]

    @staticmethod
    def _row_to_approval(row: sqlite3.Row) -> ApprovalRequest:
        return ApprovalRequest(
            approval_id=row["approval_id"],
            workflow_id=row["workflow_id"],
            stage_id=row["stage_id"],
            artifact_id=row["artifact_id"],
            artifact_version=row["artifact_version"],
            approval_type=ApprovalType(row["approval_type"]),
            status=ApprovalStatus(row["status"]),
            requested_at=_parse_dt(row["requested_at"]) or utc_now(),
            resolved_at=_parse_dt(row["resolved_at"]),
            resolved_by=row["resolved_by"],
            feedback=row["feedback"],
            version=int(row["version"]),
        )

    # ── Agent Executions & Events ─────────────────────────────────────

    def record_agent_execution(
        self,
        *,
        execution_id: str,
        workflow_id: str | None,
        stage_id: str | None,
        work_item_id: str | None,
        agent_id: str,
        status: str,
        started_at: datetime,
        completed_at: datetime | None = None,
        duration_ms: float | None = None,
        requested_provider: str | None = None,
        requested_model: str | None = None,
        actual_provider: str | None = None,
        actual_model: str | None = None,
        fallback_used: bool = False,
        fallback_reason: str | None = None,
        iterations_used: int = 0,
        tool_calls_used: int = 0,
        validation_status: str = "not_run",
        errors: list[dict[str, Any]] | None = None,
        output_preview: str | None = None,
    ) -> None:
        """Persist or update a durable agent execution record."""
        preview = str(scrub_secrets(output_preview))[:500] if output_preview else None
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO agent_executions (
                    execution_id, workflow_id, stage_id, work_item_id, agent_id,
                    status, started_at, completed_at, duration_ms,
                    requested_provider, requested_model, actual_provider, actual_model,
                    fallback_used, fallback_reason, iterations_used, tool_calls_used,
                    validation_status, errors_json, output_preview
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(execution_id) DO UPDATE SET
                    status = excluded.status,
                    completed_at = excluded.completed_at,
                    duration_ms = excluded.duration_ms,
                    requested_provider = excluded.requested_provider,
                    requested_model = excluded.requested_model,
                    actual_provider = excluded.actual_provider,
                    actual_model = excluded.actual_model,
                    fallback_used = excluded.fallback_used,
                    fallback_reason = excluded.fallback_reason,
                    iterations_used = excluded.iterations_used,
                    tool_calls_used = excluded.tool_calls_used,
                    validation_status = excluded.validation_status,
                    errors_json = excluded.errors_json,
                    output_preview = excluded.output_preview
                """,
                (
                    execution_id,
                    workflow_id,
                    stage_id,
                    work_item_id,
                    agent_id,
                    status,
                    started_at.isoformat(),
                    completed_at.isoformat() if completed_at else None,
                    duration_ms,
                    requested_provider,
                    requested_model,
                    actual_provider,
                    actual_model,
                    1 if fallback_used else 0,
                    str(scrub_secrets(fallback_reason)) if fallback_reason else None,
                    iterations_used,
                    tool_calls_used,
                    validation_status,
                    _json_dumps_safe(errors or []),
                    preview,
                ),
            )

    def get_agent_executions(self, workflow_id: str) -> list[dict[str, Any]]:
        """List persisted agent execution records for a workflow."""
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM agent_executions
                WHERE workflow_id = ?
                ORDER BY started_at ASC
                """,
                (workflow_id,),
            ).fetchall()
        return [
            {
                "execution_id": row["execution_id"],
                "workflow_id": row["workflow_id"],
                "stage_id": row["stage_id"],
                "work_item_id": row["work_item_id"],
                "agent_id": row["agent_id"],
                "status": row["status"],
                "started_at": row["started_at"],
                "completed_at": row["completed_at"],
                "duration_ms": row["duration_ms"],
                "actual_provider": row["actual_provider"],
                "actual_model": row["actual_model"],
                "fallback_used": bool(row["fallback_used"]),
                "iterations_used": int(row["iterations_used"]),
                "tool_calls_used": int(row["tool_calls_used"]),
                "validation_status": row["validation_status"],
                "errors": _json_loads_safe(row["errors_json"], []),
            }
            for row in rows
        ]

    def record_event(self, event: WorkflowEvent) -> WorkflowEvent:
        """Persist a single ``WorkflowEvent``."""
        with self.transaction() as conn:
            self._insert_event(conn, event)
        return event

    def get_workflow_events(self, workflow_id: str) -> list[WorkflowEvent]:
        """Retrieve chronological workflow audit events, tolerating malformed row metadata."""
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM workflow_events
                WHERE workflow_id = ?
                ORDER BY timestamp ASC, rowid ASC
                """,
                (workflow_id,),
            ).fetchall()
        events: list[WorkflowEvent] = []
        for row in rows:
            events.append(
                WorkflowEvent(
                    event_id=row["event_id"],
                    workflow_id=row["workflow_id"],
                    project_id=row["project_id"],
                    stage_id=row["stage_id"],
                    work_item_id=row["work_item_id"],
                    event_type=row["event_type"],
                    actor_type=row["actor_type"],
                    actor_id=row["actor_id"],
                    timestamp=_parse_dt(row["timestamp"]) or utc_now(),
                    safe_metadata=_json_loads_safe(row["safe_metadata_json"], {}),
                )
            )
        return events


__all__ = [
    "MIGRATIONS",
    "SCHEMA_VERSION",
    "ConcurrencyConflictError",
    "FactoryStore",
]
