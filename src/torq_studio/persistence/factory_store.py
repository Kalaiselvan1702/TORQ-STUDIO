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
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from torq_code.ui.session_store import scrub_secrets
from torq_studio.config import StudioSettings
from torq_studio.errors import ConcurrencyError, StudioError, WorkflowError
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
    from collections.abc import Callable, Iterator, Sequence

logger = get_studio_logger("persistence.factory_store")

SCHEMA_VERSION = 5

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
        manual_retry_count INTEGER NOT NULL DEFAULT 0,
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

_MIGRATION_V2_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS worker_instances (
        worker_id TEXT PRIMARY KEY,
        process_pid INTEGER NOT NULL,
        host TEXT NOT NULL,
        status TEXT NOT NULL,
        started_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        stopped_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS execution_leases (
        lease_id TEXT PRIMARY KEY,
        workflow_id TEXT NOT NULL,
        project_id TEXT NOT NULL,
        work_item_id TEXT NOT NULL,
        execution_id TEXT NOT NULL,
        worker_id TEXT NOT NULL,
        lease_generation INTEGER NOT NULL DEFAULT 1,
        acquired_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        last_heartbeat_at TEXT NOT NULL,
        status TEXT NOT NULL,
        idempotency_key TEXT,
        FOREIGN KEY (workflow_id) REFERENCES workflow_runs(workflow_id) ON DELETE CASCADE,
        FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE RESTRICT,
        FOREIGN KEY (work_item_id) REFERENCES work_items(work_item_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_active_lease_work_item
        ON execution_leases(work_item_id)
        WHERE status = 'active'
    """,
    "CREATE INDEX IF NOT EXISTS idx_leases_workflow ON execution_leases(workflow_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_leases_project ON execution_leases(project_id, status)",
    """
    CREATE TABLE IF NOT EXISTS worker_heartbeats (
        heartbeat_id TEXT PRIMARY KEY,
        lease_id TEXT NOT NULL,
        worker_id TEXT NOT NULL,
        execution_id TEXT NOT NULL,
        lease_generation INTEGER NOT NULL,
        recorded_at TEXT NOT NULL,
        metadata_json TEXT NOT NULL,
        FOREIGN KEY (lease_id) REFERENCES execution_leases(lease_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS workspace_claims (
        claim_id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL,
        workflow_id TEXT NOT NULL,
        work_item_id TEXT NOT NULL,
        execution_id TEXT NOT NULL,
        worker_id TEXT NOT NULL,
        relative_paths_json TEXT NOT NULL,
        claim_mode TEXT NOT NULL,
        acquired_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        fencing_token INTEGER NOT NULL,
        status TEXT NOT NULL,
        FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE RESTRICT,
        FOREIGN KEY (workflow_id) REFERENCES workflow_runs(workflow_id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_claims_project ON workspace_claims(project_id, status)",
    """
    CREATE TABLE IF NOT EXISTS parallel_batches (
        batch_id TEXT PRIMARY KEY,
        workflow_id TEXT NOT NULL,
        project_id TEXT NOT NULL,
        stage_id TEXT NOT NULL,
        wave_index INTEGER NOT NULL,
        work_item_ids_json TEXT NOT NULL,
        dispatch_order_json TEXT NOT NULL,
        status TEXT NOT NULL,
        peak_concurrency INTEGER NOT NULL DEFAULT 0,
        fallback_reason TEXT,
        started_at TEXT NOT NULL,
        completed_at TEXT,
        metadata_json TEXT NOT NULL,
        FOREIGN KEY (workflow_id) REFERENCES workflow_runs(workflow_id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_batches_workflow ON parallel_batches(workflow_id, wave_index)",
    """
    CREATE TABLE IF NOT EXISTS worktree_records (
        worktree_id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL,
        workflow_id TEXT NOT NULL,
        work_item_id TEXT,
        execution_id TEXT,
        batch_id TEXT,
        branch_name TEXT NOT NULL,
        worktree_path TEXT NOT NULL,
        repo_mirror_path TEXT NOT NULL,
        baseline_commit TEXT NOT NULL,
        head_commit TEXT,
        status TEXT NOT NULL,
        created_at TEXT NOT NULL,
        cleaned_at TEXT,
        FOREIGN KEY (workflow_id) REFERENCES workflow_runs(workflow_id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_worktrees_workflow ON worktree_records(workflow_id, status)",
    """
    CREATE TABLE IF NOT EXISTS integration_records (
        integration_id TEXT PRIMARY KEY,
        batch_id TEXT NOT NULL,
        workflow_id TEXT NOT NULL,
        project_id TEXT NOT NULL,
        stage_id TEXT NOT NULL,
        work_item_id TEXT NOT NULL,
        execution_id TEXT NOT NULL,
        branch_name TEXT NOT NULL,
        base_commit TEXT NOT NULL,
        merged_commit TEXT,
        merge_order INTEGER NOT NULL,
        status TEXT NOT NULL,
        changed_files_json TEXT NOT NULL,
        validation_passed INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        completed_at TEXT,
        FOREIGN KEY (workflow_id) REFERENCES workflow_runs(workflow_id) ON DELETE CASCADE
    )
    """,
    (
        "CREATE INDEX IF NOT EXISTS idx_integrations_batch "
        "ON integration_records(batch_id, merge_order)"
    ),
    """
    CREATE TABLE IF NOT EXISTS conflict_reports (
        conflict_id TEXT PRIMARY KEY,
        batch_id TEXT,
        workflow_id TEXT NOT NULL,
        project_id TEXT NOT NULL,
        stage_id TEXT NOT NULL,
        conflict_type TEXT NOT NULL,
        severity TEXT NOT NULL,
        affected_paths_json TEXT NOT NULL,
        involved_work_item_ids_json TEXT NOT NULL,
        involved_execution_ids_json TEXT NOT NULL,
        details TEXT NOT NULL,
        requires_human_intervention INTEGER NOT NULL DEFAULT 1,
        resolution_status TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY (workflow_id) REFERENCES workflow_runs(workflow_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS resource_reservations (
        reservation_id TEXT PRIMARY KEY,
        workflow_id TEXT NOT NULL,
        project_id TEXT NOT NULL,
        work_item_id TEXT,
        execution_id TEXT NOT NULL,
        resource_type TEXT NOT NULL,
        resource_key TEXT NOT NULL,
        units INTEGER NOT NULL DEFAULT 1,
        status TEXT NOT NULL,
        acquired_at TEXT NOT NULL,
        released_at TEXT,
        FOREIGN KEY (workflow_id) REFERENCES workflow_runs(workflow_id) ON DELETE CASCADE
    )
    """,
    (
        "CREATE INDEX IF NOT EXISTS idx_reservations_status "
        "ON resource_reservations(status, resource_type)"
    ),
)

_MIGRATION_V3_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE agent_executions ADD COLUMN attempt_id TEXT",
    "ALTER TABLE agent_executions ADD COLUMN attempt_order INTEGER NOT NULL DEFAULT 1",
    "ALTER TABLE agent_executions ADD COLUMN prompt_tokens INTEGER",
    "ALTER TABLE agent_executions ADD COLUMN completion_tokens INTEGER",
    "ALTER TABLE agent_executions ADD COLUMN total_tokens INTEGER",
    "ALTER TABLE agent_executions ADD COLUMN timeout_stage TEXT",
    "ALTER TABLE agent_executions ADD COLUMN error_category TEXT",
    "ALTER TABLE agent_executions ADD COLUMN http_status INTEGER",
    "ALTER TABLE agent_executions ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE agent_executions ADD COLUMN rate_limit_json TEXT",
    "ALTER TABLE agent_executions ADD COLUMN failover_history_json TEXT",
    "ALTER TABLE agent_executions ADD COLUMN timing_breakdown_json TEXT",
)

_AUXILIARY_AUDIT_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS project_lifecycle_audit (
        audit_id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL,
        project_name TEXT NOT NULL,
        workspace_root TEXT NOT NULL,
        action TEXT NOT NULL,
        actor_id TEXT NOT NULL,
        reason TEXT,
        occurred_at TEXT NOT NULL,
        details_json TEXT NOT NULL
    )
    """,
    (
        "CREATE INDEX IF NOT EXISTS idx_project_audit_proj "
        "ON project_lifecycle_audit(project_id, occurred_at)"
    ),
    """
    CREATE TABLE IF NOT EXISTS failure_records (
        failure_id TEXT PRIMARY KEY,
        error_code TEXT NOT NULL,
        category TEXT NOT NULL,
        severity TEXT NOT NULL,
        project_id TEXT,
        workflow_id TEXT,
        execution_id TEXT,
        stage_id TEXT,
        work_item_id TEXT,
        agent_id TEXT,
        occurred_at TEXT NOT NULL,
        summary TEXT NOT NULL,
        safe_diagnostics_json TEXT NOT NULL,
        retryable INTEGER NOT NULL DEFAULT 0,
        recovery_eligible INTEGER NOT NULL DEFAULT 0,
        recommended_action TEXT NOT NULL,
        requires_human_intervention INTEGER NOT NULL DEFAULT 1,
        attempt_count INTEGER NOT NULL DEFAULT 1,
        correlation_id TEXT NOT NULL,
        provider TEXT,
        model TEXT,
        http_status INTEGER
    )
    """,
    (
        "CREATE INDEX IF NOT EXISTS idx_failure_records_workflow "
        "ON failure_records(workflow_id, occurred_at)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_failure_records_code "
        "ON failure_records(error_code, occurred_at)"
    ),
    """
    CREATE TABLE IF NOT EXISTS recovery_attempts (
        recovery_id TEXT PRIMARY KEY,
        failure_id TEXT NOT NULL,
        workflow_id TEXT,
        project_id TEXT,
        stage_id TEXT,
        execution_id TEXT,
        action TEXT NOT NULL,
        status TEXT NOT NULL,
        attempt_order INTEGER NOT NULL DEFAULT 1,
        eligibility_reason TEXT,
        verification_result TEXT,
        requested_provider TEXT,
        actual_provider TEXT,
        requested_model TEXT,
        actual_model TEXT,
        requires_human_intervention INTEGER NOT NULL DEFAULT 0,
        correlation_id TEXT NOT NULL,
        started_at TEXT NOT NULL,
        completed_at TEXT,
        details_json TEXT NOT NULL
    )
    """,
    (
        "CREATE INDEX IF NOT EXISTS idx_recovery_attempts_workflow "
        "ON recovery_attempts(workflow_id, started_at)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_recovery_attempts_failure "
        "ON recovery_attempts(failure_id, attempt_order)"
    ),
)

_MIGRATION_V5_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS command_executions (
        command_exec_id TEXT PRIMARY KEY,
        workflow_id TEXT,
        project_id TEXT,
        stage_id TEXT,
        work_item_id TEXT,
        execution_id TEXT,
        parent_tool_id TEXT,
        command_id TEXT,
        executable TEXT NOT NULL,
        arguments_json TEXT NOT NULL,
        sandbox_id TEXT,
        attempt INTEGER NOT NULL DEFAULT 1,
        is_retry INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL,
        exit_code INTEGER,
        duration_ms REAL,
        validation_passed INTEGER,
        safe_output TEXT,
        started_at TEXT NOT NULL,
        completed_at TEXT
    )
    """,
    (
        "CREATE INDEX IF NOT EXISTS idx_command_execs_workflow "
        "ON command_executions(workflow_id, started_at)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_command_execs_execution "
        "ON command_executions(execution_id, started_at)"
    ),
)

MIGRATIONS: tuple[tuple[int, str, tuple[str, ...]], ...] = (
    (1, "Initial TORQ STUDIO factory workflow & artifact schema", _MIGRATION_V1_STATEMENTS),
    (2, "Phase 8 concurrency leases, ownership, worktrees & merge", _MIGRATION_V2_STATEMENTS),
    (3, "Post-Phase-10 execution attempt, token & failure telemetry columns", _MIGRATION_V3_STATEMENTS),
    (4, "Phase 1.5 immutable project lifecycle audit trail", ()),
    (5, "Phase 4.5 structured command execution telemetry table", _MIGRATION_V5_STATEMENTS),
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
            msg = str(exc).lower()
            is_corrupt = any(
                hint in msg
                for hint in (
                    "not a database",
                    "malformed",
                    "corrupt",
                    "file is encrypted",
                    "disk image",
                )
            )
            if not is_corrupt:
                raise StudioError(
                    f"Studio SQLite migration failed (transaction rolled back cleanly): {exc}",
                    safe_detail="database migration failed",
                ) from exc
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
            for stmt in _AUXILIARY_AUDIT_STATEMENTS:
                conn.execute(stmt)
            stage_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(workflow_stages)").fetchall()
            }
            if "manual_retry_count" not in stage_cols:
                conn.execute(
                    "ALTER TABLE workflow_stages ADD COLUMN manual_retry_count INTEGER NOT NULL DEFAULT 0"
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

    def list_projects(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        query: str | None = None,
    ) -> tuple[list[Project], int]:
        """List persisted projects with bounded pagination and safe case-insensitive search."""
        safe_limit = max(1, min(int(limit), 200))
        safe_offset = max(0, int(offset))
        pattern = f"%{query.strip().lower()}%" if query and query.strip() else None
        with self.read_connection() as conn:
            total_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM projects
                WHERE (? IS NULL OR LOWER(name) LIKE ? OR LOWER(project_id) LIKE ?
                       OR LOWER(workspace_root) LIKE ?)
                """,
                (pattern, pattern, pattern, pattern),
            ).fetchone()
            rows = conn.execute(
                """
                SELECT * FROM projects
                WHERE (? IS NULL OR LOWER(name) LIKE ? OR LOWER(project_id) LIKE ?
                       OR LOWER(workspace_root) LIKE ?)
                ORDER BY updated_at DESC, created_at DESC
                LIMIT ? OFFSET ?
                """,
                (pattern, pattern, pattern, pattern, safe_limit, safe_offset),
            ).fetchall()
        total = int(total_row["cnt"]) if total_row is not None else 0
        items = [self._row_to_project(row) for row in rows]
        return items, total

    @staticmethod
    def _row_to_project(row: sqlite3.Row) -> Project:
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

    @staticmethod
    def _insert_project_audit(
        conn: sqlite3.Connection,
        *,
        project_id: str,
        project_name: str,
        workspace_root: str,
        action: str,
        actor_id: str,
        reason: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        audit_id = f"aud-{uuid.uuid4().hex[:12]}"
        ts = utc_now().isoformat()
        safe_details = scrub_secrets(details or {})
        conn.execute(
            """
            INSERT INTO project_lifecycle_audit (
                audit_id, project_id, project_name, workspace_root,
                action, actor_id, reason, occurred_at, details_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                audit_id,
                project_id,
                project_name,
                workspace_root,
                action,
                actor_id,
                str(scrub_secrets(reason)) if reason else None,
                ts,
                _json_dumps_safe(safe_details if isinstance(safe_details, dict) else {}),
            ),
        )
        return {
            "audit_id": audit_id,
            "project_id": project_id,
            "project_name": project_name,
            "workspace_root": workspace_root,
            "action": action,
            "actor_id": actor_id,
            "reason": str(scrub_secrets(reason)) if reason else None,
            "occurred_at": ts,
            "details": safe_details if isinstance(safe_details, dict) else {},
        }

    def list_project_lifecycle_audit(
        self, *, project_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        """List immutable project lifecycle audit events (survives project deletion)."""
        safe_limit = max(1, min(int(limit), 200))
        with self.read_connection() as conn:
            if project_id is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM project_lifecycle_audit
                    WHERE project_id = ?
                    ORDER BY occurred_at DESC
                    LIMIT ?
                    """,
                    (project_id, safe_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM project_lifecycle_audit
                    ORDER BY occurred_at DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        return [
            {
                "audit_id": r["audit_id"],
                "project_id": r["project_id"],
                "project_name": r["project_name"],
                "workspace_root": r["workspace_root"],
                "action": r["action"],
                "actor_id": r["actor_id"],
                "reason": r["reason"],
                "occurred_at": r["occurred_at"],
                "details": _json_loads_safe(r["details_json"], {}),
            }
            for r in rows
        ]

    @staticmethod
    def _inspect_project_blockers_conn(
        conn: sqlite3.Connection, project_id: str
    ) -> dict[str, Any]:
        wf_rows = conn.execute(
            "SELECT workflow_id, status FROM workflow_runs WHERE project_id = ?",
            (project_id,),
        ).fetchall()
        all_wf_ids = [str(r["workflow_id"]) for r in wf_rows]
        active_wfs = [
            {"workflow_id": str(r["workflow_id"]), "status": str(r["status"])}
            for r in wf_rows
            if str(r["status"])
            in {
                WorkflowStatus.RUNNING.value,
                WorkflowStatus.WAITING_FOR_APPROVAL.value,
                WorkflowStatus.PAUSED.value,
                WorkflowStatus.RECOVERY_REQUIRED.value,
            }
        ]

        active_execs: list[dict[str, Any]] = []
        total_exec_count = 0
        if all_wf_ids:
            placeholders = ",".join("?" for _ in all_wf_ids)
            total_exec_count = int(
                conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM agent_executions WHERE workflow_id IN ({placeholders})",
                    tuple(all_wf_ids),
                ).fetchone()["cnt"]
            )
            exec_rows = conn.execute(
                f"SELECT execution_id, agent_id, workflow_id, status FROM agent_executions WHERE workflow_id IN ({placeholders}) AND status = 'running'",
                tuple(all_wf_ids),
            ).fetchall()
            active_execs = [dict(r) for r in exec_rows]

        active_leases = [
            dict(r)
            for r in conn.execute(
                "SELECT lease_id, workflow_id, work_item_id, worker_id FROM execution_leases WHERE project_id = ? AND status = 'active'",
                (project_id,),
            ).fetchall()
        ]
        active_worktrees = [
            dict(r)
            for r in conn.execute(
                "SELECT worktree_id, workflow_id, branch_name, worktree_path, repo_mirror_path FROM worktree_records WHERE project_id = ? AND status = 'active'",
                (project_id,),
            ).fetchall()
        ]
        active_claims = [
            dict(r)
            for r in conn.execute(
                "SELECT claim_id, workflow_id, work_item_id, relative_paths_json FROM workspace_claims WHERE project_id = ? AND status = 'active'",
                (project_id,),
            ).fetchall()
        ]

        art_cnt = int(
            conn.execute(
                "SELECT COUNT(*) AS cnt FROM artifacts WHERE project_id = ?",
                (project_id,),
            ).fetchone()["cnt"]
        )
        evt_cnt = 0
        if all_wf_ids:
            placeholders = ",".join("?" for _ in all_wf_ids)
            evt_cnt = int(
                conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM workflow_events WHERE workflow_id IN ({placeholders})",
                    tuple(all_wf_ids),
                ).fetchone()["cnt"]
            )
        wt_total = int(
            conn.execute(
                "SELECT COUNT(*) AS cnt FROM worktree_records WHERE project_id = ?",
                (project_id,),
            ).fetchone()["cnt"]
        )
        lease_total = int(
            conn.execute(
                "SELECT COUNT(*) AS cnt FROM execution_leases WHERE project_id = ?",
                (project_id,),
            ).fetchone()["cnt"]
        )

        reasons: list[str] = []
        if active_wfs:
            reasons.append(
                f"{len(active_wfs)} active/in-progress workflow(s) ({', '.join(w['workflow_id'] for w in active_wfs[:3])})"
            )
        if active_execs:
            reasons.append(f"{len(active_execs)} running specialist agent execution(s)")
        if active_leases:
            reasons.append(f"{len(active_leases)} active execution lease(s)")
        if active_worktrees:
            reasons.append(f"{len(active_worktrees)} active Git worktree(s)")
        if active_claims:
            reasons.append(f"{len(active_claims)} active file-write ownership claim(s)")

        return {
            "blocked": bool(reasons),
            "reasons": reasons,
            "active_workflows": active_wfs,
            "active_executions": active_execs,
            "active_leases": active_leases,
            "active_worktrees": active_worktrees,
            "active_claims": active_claims,
            "counts": {
                "workflow_count": len(all_wf_ids),
                "artifact_count": art_cnt,
                "execution_count": total_exec_count,
                "lease_count": lease_total,
                "worktree_count": wt_total,
                "event_count": evt_cnt,
            },
        }

    def inspect_project_active_blockers(self, project_id: str) -> dict[str, Any]:
        """Return project active-execution blockers and owned record counts."""
        with self.read_connection() as conn:
            return self._inspect_project_blockers_conn(conn, project_id)

    def rename_project_tx(
        self,
        project_id: str,
        *,
        new_name: str,
        new_description: str | None = None,
        actor_id: str = "user",
    ) -> Project:
        """Atomically rename or update description of a persisted Studio project."""
        cleaned_name = new_name.strip()
        if not cleaned_name:
            raise ValueError("Project name cannot be blank.")
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM projects WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            if row is None:
                raise WorkflowError(
                    f"Project '{project_id}' was not found.",
                    safe_detail="project not found",
                )
            proj = self._row_to_project(row)
            old_name = proj.name
            ts = utc_now()
            desc = proj.description if new_description is None else new_description.strip()
            conn.execute(
                """
                UPDATE projects
                SET name = ?, description = ?, updated_at = ?
                WHERE project_id = ?
                """,
                (cleaned_name, desc, ts.isoformat(), project_id),
            )
            self._insert_project_audit(
                conn,
                project_id=project_id,
                project_name=cleaned_name,
                workspace_root=proj.workspace_root,
                action="rename",
                actor_id=actor_id,
                details={"old_name": old_name, "new_name": cleaned_name},
            )
            updated = proj.model_copy(update={"name": cleaned_name, "description": desc, "updated_at": ts})
        return updated

    def set_project_status_tx(
        self,
        project_id: str,
        *,
        status: ProjectStatus,
        actor_id: str = "user",
        reason: str | None = None,
        require_no_active_blockers: bool = False,
    ) -> tuple[Project, bool]:
        """Idempotently archive or restore a Studio project inside a single transaction."""
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM projects WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            if row is None:
                raise WorkflowError(
                    f"Project '{project_id}' was not found.",
                    safe_detail="project not found",
                )
            proj = self._row_to_project(row)
            if proj.status == status:
                return proj, True

            if require_no_active_blockers:
                guard = self._inspect_project_blockers_conn(conn, project_id)
                if guard["blocked"]:
                    raise ConcurrencyError(
                        f"Cannot archive project '{proj.name}' while active execution exists: "
                        + "; ".join(guard["reasons"]),
                        safe_detail="active execution conflict",
                    )

            ts = utc_now()
            meta = dict(proj.metadata or {})
            if status == ProjectStatus.ARCHIVED:
                meta["archived_at"] = ts.isoformat()
                meta["archived_by"] = actor_id
                if reason:
                    meta["archive_reason"] = str(scrub_secrets(reason))
            else:
                meta.pop("archived_at", None)
                meta.pop("archived_by", None)
                meta.pop("archive_reason", None)
                meta["restored_at"] = ts.isoformat()
                meta["restored_by"] = actor_id

            conn.execute(
                """
                UPDATE projects
                SET status = ?, metadata_json = ?, updated_at = ?
                WHERE project_id = ?
                """,
                (status.value, _json_dumps_safe(meta), ts.isoformat(), project_id),
            )
            action = "archive" if status == ProjectStatus.ARCHIVED else "restore"
            self._insert_project_audit(
                conn,
                project_id=project_id,
                project_name=proj.name,
                workspace_root=proj.workspace_root,
                action=action,
                actor_id=actor_id,
                reason=reason,
                details={"previous_status": proj.status.value, "new_status": status.value},
            )
            updated = proj.model_copy(
                update={"status": status, "metadata": meta, "updated_at": ts}
            )
        return updated, False

    def delete_project_permanently_tx(
        self,
        project_id: str,
        *,
        actor_id: str = "user",
        reason: str | None = None,
        pre_delete_hook: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """Atomically delete a project and strictly project-owned DB records, preserving audit trail."""
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM projects WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            if row is None:
                prev_audit = conn.execute(
                    """
                    SELECT * FROM project_lifecycle_audit
                    WHERE project_id = ? AND action = 'permanent_delete'
                    ORDER BY occurred_at DESC
                    LIMIT 1
                    """,
                    (project_id,),
                ).fetchone()
                if prev_audit is not None:
                    return {
                        "status": "deleted",
                        "idempotent": True,
                        "already_deleted": True,
                        "project_id": project_id,
                        "project_name": prev_audit["project_name"],
                        "workspace_root": prev_audit["workspace_root"],
                        "audit_id": prev_audit["audit_id"],
                        "counts_removed": _json_loads_safe(prev_audit["details_json"], {}),
                    }
                raise WorkflowError(
                    f"Project '{project_id}' was not found.",
                    safe_detail="project not found",
                )

            proj = self._row_to_project(row)
            guard = self._inspect_project_blockers_conn(conn, project_id)
            if guard["blocked"]:
                raise ConcurrencyError(
                    f"Cannot permanently delete project '{proj.name}' while active execution exists: "
                    + "; ".join(guard["reasons"]),
                    safe_detail="active execution conflict",
                )

            wf_rows = conn.execute(
                "SELECT workflow_id FROM workflow_runs WHERE project_id = ?",
                (project_id,),
            ).fetchall()
            wf_ids = [str(r["workflow_id"]) for r in wf_rows]

            wt_rows = conn.execute(
                "SELECT worktree_id, worktree_path, repo_mirror_path FROM worktree_records WHERE project_id = ?",
                (project_id,),
            ).fetchall()
            wt_paths = [
                {
                    "worktree_id": str(r["worktree_id"]),
                    "worktree_path": str(r["worktree_path"]),
                    "repo_mirror_path": str(r["repo_mirror_path"]),
                }
                for r in wt_rows
            ]

            if pre_delete_hook is not None:
                pre_delete_hook()

            counts = guard["counts"]
            conn.execute("DELETE FROM workspace_claims WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM execution_leases WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM artifact_versions WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM artifacts WHERE project_id = ?", (project_id,))
            if wf_ids:
                placeholders = ",".join("?" for _ in wf_ids)
                conn.execute(
                    f"DELETE FROM agent_executions WHERE workflow_id IN ({placeholders})",
                    tuple(wf_ids),
                )
            conn.execute("DELETE FROM workflow_runs WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM projects WHERE project_id = ?", (project_id,))

            audit = self._insert_project_audit(
                conn,
                project_id=project_id,
                project_name=proj.name,
                workspace_root=proj.workspace_root,
                action="permanent_delete",
                actor_id=actor_id,
                reason=reason,
                details={
                    **counts,
                    "workspace_files_preserved": True,
                },
            )
            return {
                "status": "deleted",
                "idempotent": False,
                "already_deleted": False,
                "project_id": project_id,
                "project_name": proj.name,
                "workspace_root": proj.workspace_root,
                "audit_id": audit["audit_id"],
                "counts_removed": counts,
                "owned_worktrees": wt_paths,
                "workspace_files_preserved": True,
            }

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
                manual_retry_count, created_at, started_at, completed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                stage.manual_retry_count,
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

    def list_workflow_runs(
        self,
        *,
        project_id: str | None = None,
        status: str | None = None,
        query: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[WorkflowRun], int]:
        """List workflow runs with optional filtering and pagination."""
        safe_limit = max(1, min(int(limit), 200))
        safe_offset = max(0, int(offset))
        pattern = f"%{query.strip().lower()}%" if query and query.strip() else None
        with self.read_connection() as conn:
            total_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM workflow_runs
                WHERE (? IS NULL OR project_id = ?)
                  AND (? IS NULL OR status = ?)
                  AND (? IS NULL OR LOWER(workflow_id) LIKE ?
                       OR LOWER(workflow_definition_id) LIKE ?)
                """,
                (project_id, project_id, status, status, pattern, pattern, pattern),
            ).fetchone()
            rows = conn.execute(
                """
                SELECT * FROM workflow_runs
                WHERE (? IS NULL OR project_id = ?)
                  AND (? IS NULL OR status = ?)
                  AND (? IS NULL OR LOWER(workflow_id) LIKE ?
                       OR LOWER(workflow_definition_id) LIKE ?)
                ORDER BY created_at DESC, rowid DESC
                LIMIT ? OFFSET ?
                """,
                (
                    project_id,
                    project_id,
                    status,
                    status,
                    pattern,
                    pattern,
                    pattern,
                    safe_limit,
                    safe_offset,
                ),
            ).fetchall()
        total = int(total_row["cnt"]) if total_row is not None else 0
        return [self._row_to_run(row) for row in rows], total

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
                manual_retry_count=(
                    int(row["manual_retry_count"])
                    if "manual_retry_count" in row.keys() and row["manual_retry_count"] is not None
                    else 0
                ),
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
                    manual_retry_count = ?,
                    started_at = ?,
                    completed_at = ?
                WHERE workflow_id = ? AND stage_id = ?
                """,
                (
                    stage.status.value,
                    _json_dumps_safe(stage.input_artifact_ids),
                    _json_dumps_safe(stage.output_artifact_ids),
                    stage.retry_count,
                    stage.manual_retry_count,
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
        attempt_id: str | None = None,
        attempt_order: int = 1,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        total_tokens: int | None = None,
        timeout_stage: str | None = None,
        error_category: str | None = None,
        http_status: int | None = None,
        retry_count: int = 0,
        rate_limit: dict[str, Any] | None = None,
        failover_history: list[dict[str, Any]] | None = None,
        timing_breakdown: dict[str, Any] | None = None,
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
                    validation_status, errors_json, output_preview,
                    attempt_id, attempt_order, prompt_tokens, completion_tokens, total_tokens,
                    timeout_stage, error_category, http_status, retry_count,
                    rate_limit_json, failover_history_json, timing_breakdown_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(execution_id) DO UPDATE SET
                    status = excluded.status,
                    completed_at = excluded.completed_at,
                    duration_ms = excluded.duration_ms,
                    requested_provider = COALESCE(excluded.requested_provider, agent_executions.requested_provider),
                    requested_model = COALESCE(excluded.requested_model, agent_executions.requested_model),
                    actual_provider = COALESCE(excluded.actual_provider, agent_executions.actual_provider),
                    actual_model = COALESCE(excluded.actual_model, agent_executions.actual_model),
                    fallback_used = excluded.fallback_used,
                    fallback_reason = excluded.fallback_reason,
                    iterations_used = excluded.iterations_used,
                    tool_calls_used = excluded.tool_calls_used,
                    validation_status = excluded.validation_status,
                    errors_json = excluded.errors_json,
                    output_preview = excluded.output_preview,
                    attempt_id = COALESCE(excluded.attempt_id, agent_executions.attempt_id),
                    attempt_order = excluded.attempt_order,
                    prompt_tokens = COALESCE(excluded.prompt_tokens, agent_executions.prompt_tokens),
                    completion_tokens = COALESCE(excluded.completion_tokens, agent_executions.completion_tokens),
                    total_tokens = COALESCE(excluded.total_tokens, agent_executions.total_tokens),
                    timeout_stage = COALESCE(excluded.timeout_stage, agent_executions.timeout_stage),
                    error_category = COALESCE(excluded.error_category, agent_executions.error_category),
                    http_status = COALESCE(excluded.http_status, agent_executions.http_status),
                    retry_count = excluded.retry_count,
                    rate_limit_json = COALESCE(excluded.rate_limit_json, agent_executions.rate_limit_json),
                    failover_history_json = COALESCE(excluded.failover_history_json, agent_executions.failover_history_json),
                    timing_breakdown_json = COALESCE(excluded.timing_breakdown_json, agent_executions.timing_breakdown_json)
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
                    attempt_id,
                    attempt_order,
                    prompt_tokens,
                    completion_tokens,
                    total_tokens,
                    timeout_stage,
                    error_category,
                    http_status,
                    retry_count,
                    _json_dumps_safe(rate_limit) if rate_limit is not None else None,
                    _json_dumps_safe(failover_history or []),
                    _json_dumps_safe(timing_breakdown or {}),
                ),
            )

    @staticmethod
    def _row_to_agent_execution(row: sqlite3.Row) -> dict[str, Any]:
        keys = row.keys()
        return {
            "execution_id": row["execution_id"],
            "workflow_id": row["workflow_id"],
            "stage_id": row["stage_id"],
            "work_item_id": row["work_item_id"],
            "agent_id": row["agent_id"],
            "status": row["status"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "duration_ms": row["duration_ms"],
            "requested_provider": row["requested_provider"],
            "requested_model": row["requested_model"],
            "actual_provider": row["actual_provider"],
            "actual_model": row["actual_model"],
            "fallback_used": bool(row["fallback_used"]),
            "fallback_reason": row["fallback_reason"],
            "iterations_used": int(row["iterations_used"]),
            "tool_calls_used": int(row["tool_calls_used"]),
            "validation_status": row["validation_status"],
            "errors": _json_loads_safe(row["errors_json"], []),
            "output_preview": row["output_preview"],
            "attempt_id": row["attempt_id"] if "attempt_id" in keys else None,
            "attempt_order": int(row["attempt_order"]) if "attempt_order" in keys and row["attempt_order"] is not None else 1,
            "prompt_tokens": row["prompt_tokens"] if "prompt_tokens" in keys else None,
            "completion_tokens": row["completion_tokens"] if "completion_tokens" in keys else None,
            "total_tokens": row["total_tokens"] if "total_tokens" in keys else None,
            "timeout_stage": row["timeout_stage"] if "timeout_stage" in keys else None,
            "error_category": row["error_category"] if "error_category" in keys else None,
            "http_status": row["http_status"] if "http_status" in keys else None,
            "retry_count": int(row["retry_count"]) if "retry_count" in keys and row["retry_count"] is not None else 0,
            "rate_limit": _json_loads_safe(row["rate_limit_json"], None) if "rate_limit_json" in keys else None,
            "failover_history": _json_loads_safe(row["failover_history_json"], []) if "failover_history_json" in keys else [],
            "timing_breakdown": _json_loads_safe(row["timing_breakdown_json"], {}) if "timing_breakdown_json" in keys else {},
        }

    def get_agent_execution(self, execution_id: str) -> dict[str, Any] | None:
        """Return a single persisted agent execution record by ``execution_id``."""
        with self.read_connection() as conn:
            row = conn.execute(
                "SELECT * FROM agent_executions WHERE execution_id = ?",
                (execution_id,),
            ).fetchone()
        return self._row_to_agent_execution(row) if row is not None else None

    def resolve_agent_execution_by_identifier(
        self,
        identifier: str,
        *,
        workflow_id: str | None = None,
    ) -> tuple[str, dict[str, Any], dict[str, Any] | None] | None:
        """Resolve either an ``execution_id`` or a provider ``attempt_id`` to its execution record."""
        direct = self.get_agent_execution(identifier)
        if direct is not None:
            return "agent_execution", direct, None

        like_pattern = f"%{identifier}%"
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM agent_executions
                WHERE attempt_id = ? OR failover_history_json LIKE ?
                ORDER BY CASE WHEN workflow_id = ? THEN 0 ELSE 1 END, started_at DESC
                """,
                (identifier, like_pattern, workflow_id or ""),
            ).fetchall()
        for row in rows:
            ex = self._row_to_agent_execution(row)
            if str(ex.get("attempt_id") or "") == identifier:
                matched = next(
                    (
                        dict(a)
                        for a in (ex.get("failover_history") or [])
                        if isinstance(a, dict) and str(a.get("attempt_id") or "") == identifier
                    ),
                    {"attempt_id": identifier, "provider": ex.get("actual_provider"), "model": ex.get("actual_model")},
                )
                return "provider_attempt", ex, matched
            for a in ex.get("failover_history") or []:
                if isinstance(a, dict) and str(a.get("attempt_id") or "") == identifier:
                    return "provider_attempt", ex, dict(a)
        return None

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
        return [self._row_to_agent_execution(row) for row in rows]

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

    def list_agent_executions(
        self,
        *,
        workflow_id: str | None = None,
        agent_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List persisted agent execution records filtered optionally by workflow/agent."""
        safe_limit = max(1, min(int(limit), 300))
        safe_offset = max(0, int(offset))
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM agent_executions
                WHERE (? IS NULL OR workflow_id = ?)
                  AND (? IS NULL OR agent_id = ?)
                ORDER BY started_at DESC, rowid DESC
                LIMIT ? OFFSET ?
                """,
                (workflow_id, workflow_id, agent_id, agent_id, safe_limit, safe_offset),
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
                "requested_provider": row["requested_provider"],
                "requested_model": row["requested_model"],
                "actual_provider": row["actual_provider"],
                "actual_model": row["actual_model"],
                "fallback_used": bool(row["fallback_used"]),
                "fallback_reason": row["fallback_reason"],
                "iterations_used": int(row["iterations_used"]),
                "tool_calls_used": int(row["tool_calls_used"]),
                "validation_status": row["validation_status"],
                "errors": _json_loads_safe(row["errors_json"], []),
                "output_preview": row["output_preview"],
                "attempt_id": row["attempt_id"] if "attempt_id" in row.keys() else None,
                "attempt_order": int(row["attempt_order"]) if "attempt_order" in row.keys() and row["attempt_order"] is not None else 1,
                "prompt_tokens": row["prompt_tokens"] if "prompt_tokens" in row.keys() else None,
                "completion_tokens": row["completion_tokens"] if "completion_tokens" in row.keys() else None,
                "total_tokens": row["total_tokens"] if "total_tokens" in row.keys() else None,
                "timeout_stage": row["timeout_stage"] if "timeout_stage" in row.keys() else None,
                "error_category": row["error_category"] if "error_category" in row.keys() else None,
                "http_status": row["http_status"] if "http_status" in row.keys() else None,
                "retry_count": int(row["retry_count"]) if "retry_count" in row.keys() and row["retry_count"] is not None else 0,
                "rate_limit": _json_loads_safe(row["rate_limit_json"], None) if "rate_limit_json" in row.keys() else None,
                "failover_history": _json_loads_safe(row["failover_history_json"], []) if "failover_history_json" in row.keys() else [],
                "timing_breakdown": _json_loads_safe(row["timing_breakdown_json"], {}) if "timing_breakdown_json" in row.keys() else {},
            }
            for row in rows
        ]

    def list_recent_events(
        self,
        *,
        workflow_id: str | None = None,
        project_id: str | None = None,
        event_type: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[WorkflowEvent]:
        """List bounded recent workflow events sorted newest-first."""
        safe_limit = max(1, min(int(limit), 500))
        safe_offset = max(0, int(offset))
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM workflow_events
                WHERE (? IS NULL OR workflow_id = ?)
                  AND (? IS NULL OR project_id = ?)
                  AND (? IS NULL OR event_type = ?)
                ORDER BY timestamp DESC, rowid DESC
                LIMIT ? OFFSET ?
                """,
                (
                    workflow_id,
                    workflow_id,
                    project_id,
                    project_id,
                    event_type,
                    event_type,
                    safe_limit,
                    safe_offset,
                ),
            ).fetchall()
        return [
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
            for row in rows
        ]

    def list_artifacts_catalog(
        self,
        *,
        project_id: str | None = None,
        workflow_id: str | None = None,
        stage_id: str | None = None,
        agent_id: str | None = None,
        artifact_type: str | None = None,
        approval_status: str | None = None,
        validation_status: str | None = None,
        query: str | None = None,
        latest_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """List bounded immutable artifact metadata rows without loading full blobs."""
        safe_limit = max(1, min(int(limit), 300))
        safe_offset = max(0, int(offset))
        pattern = f"%{query.strip().lower()}%" if query and query.strip() else None
        latest_clause = "AND av.version = a.latest_version" if latest_only else ""
        where_sql = f"""
            WHERE (? IS NULL OR av.project_id = ?)
              AND (? IS NULL OR av.workflow_id = ?)
              AND (? IS NULL OR av.stage_id = ?)
              AND (? IS NULL OR av.producer_agent_id = ?)
              AND (? IS NULL OR av.artifact_type = ?)
              AND (? IS NULL OR av.approval_status = ?)
              AND (? IS NULL OR av.validation_status = ?)
              AND (? IS NULL OR LOWER(av.artifact_id) LIKE ? OR LOWER(av.artifact_type) LIKE ?
                   OR LOWER(av.stage_id) LIKE ? OR LOWER(av.producer_agent_id) LIKE ?)
              {latest_clause}
        """
        params: tuple[Any, ...] = (
            project_id,
            project_id,
            workflow_id,
            workflow_id,
            stage_id,
            stage_id,
            agent_id,
            agent_id,
            artifact_type,
            artifact_type,
            approval_status,
            approval_status,
            validation_status,
            validation_status,
            pattern,
            pattern,
            pattern,
            pattern,
            pattern,
        )
        with self.read_connection() as conn:
            cnt_row = conn.execute(
                f"""
                SELECT COUNT(*) AS cnt
                FROM artifact_versions av
                JOIN artifacts a ON a.artifact_id = av.artifact_id
                {where_sql}
                """,  # noqa: S608
                params,
            ).fetchone()
            rows = conn.execute(
                f"""
                SELECT av.artifact_id, av.version, av.project_id, av.workflow_id,
                       av.stage_id, av.artifact_type, av.producer_agent_id,
                       av.created_at, av.content_format, av.content_hash,
                       av.validation_status, av.approval_status,
                       av.supersedes_artifact_id, av.metadata_json,
                       a.latest_version, LENGTH(av.content) AS content_bytes
                FROM artifact_versions av
                JOIN artifacts a ON a.artifact_id = av.artifact_id
                {where_sql}
                ORDER BY av.created_at DESC, av.version DESC
                LIMIT ? OFFSET ?
                """,  # noqa: S608
                (*params, safe_limit, safe_offset),
            ).fetchall()
        total = int(cnt_row["cnt"]) if cnt_row is not None else 0
        items = [
            {
                "artifact_id": row["artifact_id"],
                "version": int(row["version"]),
                "latest_version": int(row["latest_version"]),
                "is_latest": int(row["version"]) == int(row["latest_version"]),
                "project_id": row["project_id"],
                "workflow_id": row["workflow_id"],
                "stage_id": row["stage_id"],
                "artifact_type": row["artifact_type"],
                "producer_agent_id": row["producer_agent_id"],
                "created_at": row["created_at"],
                "content_format": row["content_format"],
                "content_hash": row["content_hash"],
                "content_bytes": int(row["content_bytes"] or 0),
                "validation_status": row["validation_status"],
                "approval_status": row["approval_status"],
                "supersedes_artifact_id": row["supersedes_artifact_id"],
                "metadata": _json_loads_safe(row["metadata_json"], {}),
            }
            for row in rows
        ]
        return items, total

    def list_worker_heartbeats(
        self,
        *,
        lease_id: str | None = None,
        workflow_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Query persisted worker heartbeats filtered optionally by lease or workflow."""
        safe_limit = max(1, min(int(limit), 300))
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT wh.*
                FROM worker_heartbeats wh
                JOIN execution_leases el ON el.lease_id = wh.lease_id
                WHERE (? IS NULL OR wh.lease_id = ?)
                  AND (? IS NULL OR el.workflow_id = ?)
                ORDER BY wh.recorded_at DESC
                LIMIT ?
                """,
                (lease_id, lease_id, workflow_id, workflow_id, safe_limit),
            ).fetchall()
        return [
            {
                **dict(r),
                "metadata": _json_loads_safe(r["metadata_json"], {}),
            }
            for r in rows
        ]

    # ── Phase 8 Concurrency, Leases, Ownership, Worktrees & Merge ─────

    def append_stage_output_artifact(
        self, workflow_id: str, stage_id: str, artifact_id: str
    ) -> list[str]:
        """Atomically append an output artifact ID to a stage without lost updates."""
        with self.transaction() as conn:
            row = conn.execute(
                """
                SELECT output_artifact_ids_json FROM workflow_stages
                WHERE workflow_id = ? AND stage_id = ?
                """,
                (workflow_id, stage_id),
            ).fetchone()
            if row is None:
                raise WorkflowError(
                    f"WorkflowStage '{stage_id}' for '{workflow_id}' not found.",
                    workflow_id=workflow_id,
                    stage=stage_id,
                )
            current = _json_loads_safe(row["output_artifact_ids_json"], [])
            if not isinstance(current, list):
                current = []
            if artifact_id not in current:
                current.append(artifact_id)
                conn.execute(
                    """
                    UPDATE workflow_stages SET output_artifact_ids_json = ?
                    WHERE workflow_id = ? AND stage_id = ?
                    """,
                    (_json_dumps_safe(current), workflow_id, stage_id),
                )
            return [str(x) for x in current]

    def register_worker_instance(
        self,
        *,
        worker_id: str,
        process_pid: int,
        host: str = "localhost",
        now: datetime | None = None,
    ) -> None:
        """Persist or refresh an active worker pool identity."""
        ts = (now or utc_now()).isoformat()
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO worker_instances (
                    worker_id, process_pid, host, status, started_at, last_seen_at, stopped_at
                )
                VALUES (?, ?, ?, 'active', ?, ?, NULL)
                ON CONFLICT(worker_id) DO UPDATE SET
                    status = 'active',
                    last_seen_at = excluded.last_seen_at,
                    stopped_at = NULL
                """,
                (worker_id, process_pid, host, ts, ts),
            )

    def mark_worker_stopped(self, worker_id: str, *, now: datetime | None = None) -> None:
        """Mark a worker instance cleanly stopped."""
        ts = (now or utc_now()).isoformat()
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE worker_instances
                SET status = 'stopped', stopped_at = ?, last_seen_at = ?
                WHERE worker_id = ?
                """,
                (ts, ts, worker_id),
            )

    def list_worker_instances(self, *, status: str | None = None) -> list[dict[str, Any]]:
        """List persisted worker instances."""
        with self.read_connection() as conn:
            if status is not None:
                rows = conn.execute(
                    "SELECT * FROM worker_instances WHERE status = ? ORDER BY started_at ASC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM worker_instances ORDER BY started_at ASC"
                ).fetchall()
        return [dict(r) for r in rows]

    def acquire_execution_lease_tx(
        self,
        *,
        lease_id: str,
        workflow_id: str,
        project_id: str,
        work_item_id: str,
        execution_id: str,
        worker_id: str,
        agent_id: str,
        acquired_at: datetime,
        expires_at: datetime,
        max_global: int,
        max_per_workflow: int,
        max_per_project: int,
        idempotency_key: str | None = None,
    ) -> int:
        """Atomically verify capacity + uniqueness, claim work item, and persist active lease.

        Returns the assigned monotonic ``lease_generation`` (>= 1).
        """
        with self.transaction() as conn:
            wi_row = conn.execute(
                (
                    "SELECT status, stage_id, dependencies_json FROM work_items "
                    "WHERE work_item_id = ?"
                ),
                (work_item_id,),
            ).fetchone()
            if wi_row is None:
                raise WorkflowError(
                    f"WorkItem '{work_item_id}' not found.", workflow_id=workflow_id
                )
            if wi_row["status"] not in {WorkItemStatus.PENDING.value, WorkItemStatus.READY.value}:
                raise ConcurrencyConflictError(
                    f"WorkItem '{work_item_id}' status '{wi_row['status']}' is not claimable.",
                    workflow_id=workflow_id,
                    safe_detail="work_item_not_claimable",
                )

            deps = _json_loads_safe(wi_row["dependencies_json"], [])
            if isinstance(deps, list) and deps:
                for dep_id in deps:
                    dep_row = conn.execute(
                        "SELECT status FROM work_items WHERE work_item_id = ?",
                        (str(dep_id),),
                    ).fetchone()
                    if dep_row is None or str(dep_row["status"]) != WorkItemStatus.SUCCEEDED.value:
                        raise ConcurrencyConflictError(
                            f"WorkItem '{work_item_id}' dependency '{dep_id}' not succeeded.",
                            workflow_id=workflow_id,
                            safe_detail="dependency_unsatisfied",
                        )

            existing_active = conn.execute(
                (
                    "SELECT lease_id FROM execution_leases "
                    "WHERE work_item_id = ? AND status = 'active'"
                ),
                (work_item_id,),
            ).fetchone()
            if existing_active is not None:
                raise ConcurrencyConflictError(
                    f"WorkItem '{work_item_id}' already holds active lease "
                    f"'{existing_active['lease_id']}'.",
                    workflow_id=workflow_id,
                    safe_detail="duplicate_active_lease",
                )

            global_active = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM execution_leases WHERE status = 'active'"
                ).fetchone()["c"]
            )
            if global_active >= max_global:
                raise ConcurrencyConflictError(
                    f"Global active lease cap ({max_global}) reached.",
                    workflow_id=workflow_id,
                    safe_detail="global_lease_cap_reached",
                )

            wf_active = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM execution_leases "
                    "WHERE workflow_id = ? AND status = 'active'",
                    (workflow_id,),
                ).fetchone()["c"]
            )
            if wf_active >= max_per_workflow:
                raise ConcurrencyConflictError(
                    f"Workflow active lease cap ({max_per_workflow}) reached.",
                    workflow_id=workflow_id,
                    safe_detail="workflow_lease_cap_reached",
                )

            proj_active = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM execution_leases "
                    "WHERE project_id = ? AND status = 'active'",
                    (project_id,),
                ).fetchone()["c"]
            )
            if proj_active >= max_per_project:
                raise ConcurrencyConflictError(
                    f"Project active lease cap ({max_per_project}) reached.",
                    workflow_id=workflow_id,
                    safe_detail="project_lease_cap_reached",
                )

            max_gen_row = conn.execute(
                (
                    "SELECT COALESCE(MAX(lease_generation), 0) AS g "
                    "FROM execution_leases WHERE work_item_id = ?"
                ),
                (work_item_id,),
            ).fetchone()
            next_gen = int(max_gen_row["g"]) + 1

            conn.execute(
                """
                UPDATE work_items
                SET status = ?, execution_id = ?
                WHERE work_item_id = ?
                """,
                (WorkItemStatus.RUNNING.value, execution_id, work_item_id),
            )
            conn.execute(
                """
                INSERT INTO execution_leases (
                    lease_id, workflow_id, project_id, work_item_id, execution_id,
                    worker_id, lease_generation, acquired_at, expires_at,
                    last_heartbeat_at, status, idempotency_key
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
                """,
                (
                    lease_id,
                    workflow_id,
                    project_id,
                    work_item_id,
                    execution_id,
                    worker_id,
                    next_gen,
                    acquired_at.isoformat(),
                    expires_at.isoformat(),
                    acquired_at.isoformat(),
                    idempotency_key,
                ),
            )
            conn.execute(
                """
                INSERT INTO agent_executions (
                    execution_id, workflow_id, stage_id, work_item_id, agent_id,
                    status, started_at, validation_status, errors_json
                )
                VALUES (?, ?, ?, ?, ?, 'running', ?, 'not_run', '[]')
                """,
                (
                    execution_id,
                    workflow_id,
                    wi_row["stage_id"],
                    work_item_id,
                    agent_id,
                    acquired_at.isoformat(),
                ),
            )
            return next_gen

    def renew_execution_lease_tx(
        self,
        *,
        lease_id: str,
        expected_generation: int,
        worker_id: str,
        execution_id: str,
        heartbeat_id: str,
        now: datetime,
        new_expires_at: datetime,
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        """Atomically renew an active lease only if generation and worker still match."""
        with self.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE execution_leases
                SET last_heartbeat_at = ?, expires_at = ?
                WHERE lease_id = ? AND lease_generation = ? AND worker_id = ? AND status = 'active'
                """,
                (
                    now.isoformat(),
                    new_expires_at.isoformat(),
                    lease_id,
                    expected_generation,
                    worker_id,
                ),
            )
            if cur.rowcount == 0:
                return False
            conn.execute(
                """
                INSERT INTO worker_heartbeats (
                    heartbeat_id, lease_id, worker_id, execution_id,
                    lease_generation, recorded_at, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    heartbeat_id,
                    lease_id,
                    worker_id,
                    execution_id,
                    expected_generation,
                    now.isoformat(),
                    _json_dumps_safe(metadata or {}),
                ),
            )
            return True

    def release_execution_lease_tx(
        self,
        *,
        lease_id: str,
        expected_generation: int,
        final_status: str = "released",
    ) -> bool:
        """Atomically transition an active lease to a terminal/released status."""
        with self.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE execution_leases
                SET status = ?
                WHERE lease_id = ? AND lease_generation = ? AND status = 'active'
                """,
                (final_status, lease_id, expected_generation),
            )
            return cur.rowcount > 0

    def verify_lease_fencing(
        self,
        *,
        lease_id: str,
        expected_generation: int,
        now: datetime | None = None,
    ) -> bool:
        """Return True iff the lease is still active, matches generation, and not expired."""
        check_ts = (now or utc_now()).isoformat()
        with self.read_connection() as conn:
            row = conn.execute(
                """
                SELECT status, lease_generation, expires_at FROM execution_leases
                WHERE lease_id = ?
                """,
                (lease_id,),
            ).fetchone()
        if row is None:
            return False
        if row["status"] != "active":
            return False
        if int(row["lease_generation"]) != expected_generation:
            return False
        return str(row["expires_at"]) > check_ts

    def expire_stale_leases(
        self,
        *,
        now: datetime | None = None,
        grace_seconds: float = 0.0,
        exclude_lease_ids: Sequence[str] = (),
    ) -> list[dict[str, Any]]:
        """Mark active leases past ``expires_at + grace_seconds`` as expired and return them."""
        ref_now = now or utc_now()
        cutoff_dt = ref_now - timedelta(seconds=max(0.0, float(grace_seconds)))
        cutoff = cutoff_dt.isoformat()
        excluded = {str(x) for x in exclude_lease_ids if x}
        with self.transaction() as conn:
            candidates = conn.execute(
                """
                SELECT * FROM execution_leases
                WHERE status = 'active' AND expires_at <= ?
                """,
                (cutoff,),
            ).fetchall()
            stale = [r for r in candidates if str(r["lease_id"]) not in excluded]
            for row in stale:
                conn.execute(
                    """
                    UPDATE execution_leases
                    SET status = 'expired'
                    WHERE lease_id = ? AND status = 'active'
                    """,
                    (row["lease_id"],),
                )
        return [dict(r) for r in stale]

    def list_execution_leases(
        self,
        *,
        workflow_id: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        """Query persisted execution leases optionally filtered by workflow and status."""
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM execution_leases
                WHERE (? IS NULL OR workflow_id = ?)
                  AND (? IS NULL OR status = ?)
                ORDER BY acquired_at ASC
                """,
                (workflow_id, workflow_id, status, status),
            ).fetchall()
        return [dict(r) for r in rows]

    def save_workspace_claim(
        self,
        *,
        claim_id: str,
        project_id: str,
        workflow_id: str,
        work_item_id: str,
        execution_id: str,
        worker_id: str,
        relative_paths: Sequence[str],
        claim_mode: str,
        acquired_at: datetime,
        expires_at: datetime,
        fencing_token: int,
        status: str = "active",
    ) -> None:
        """Persist a normalized workspace file ownership claim row."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO workspace_claims (
                    claim_id, project_id, workflow_id, work_item_id, execution_id,
                    worker_id, relative_paths_json, claim_mode, acquired_at,
                    expires_at, fencing_token, status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(claim_id) DO UPDATE SET
                    relative_paths_json = excluded.relative_paths_json,
                    expires_at = excluded.expires_at,
                    status = excluded.status
                """,
                (
                    claim_id,
                    project_id,
                    workflow_id,
                    work_item_id,
                    execution_id,
                    worker_id,
                    _json_dumps_safe(list(relative_paths)),
                    claim_mode,
                    acquired_at.isoformat(),
                    expires_at.isoformat(),
                    fencing_token,
                    status,
                ),
            )

    def update_workspace_claim_status(
        self,
        claim_id: str,
        status: str,
        *,
        expires_at: datetime | None = None,
    ) -> bool:
        """Update claim status and optional expiry."""
        with self.transaction() as conn:
            if expires_at is not None:
                cur = conn.execute(
                    "UPDATE workspace_claims SET status = ?, expires_at = ? WHERE claim_id = ?",
                    (status, expires_at.isoformat(), claim_id),
                )
            else:
                cur = conn.execute(
                    "UPDATE workspace_claims SET status = ? WHERE claim_id = ?",
                    (status, claim_id),
                )
            return cur.rowcount > 0

    def list_workspace_claims(
        self,
        *,
        project_id: str | None = None,
        workflow_id: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        """Query persisted file ownership claims."""
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM workspace_claims
                WHERE (? IS NULL OR project_id = ?)
                  AND (? IS NULL OR workflow_id = ?)
                  AND (? IS NULL OR status = ?)
                ORDER BY acquired_at ASC
                """,
                (project_id, project_id, workflow_id, workflow_id, status, status),
            ).fetchall()
        return [
            {
                **dict(r),
                "relative_paths": _json_loads_safe(r["relative_paths_json"], []),
            }
            for r in rows
        ]

    def save_parallel_batch(
        self,
        *,
        batch_id: str,
        workflow_id: str,
        project_id: str,
        stage_id: str,
        wave_index: int,
        work_item_ids: Sequence[str],
        dispatch_order: Sequence[str],
        status: str,
        peak_concurrency: int,
        fallback_reason: str | None,
        started_at: datetime,
        completed_at: datetime | None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Insert or update a ``parallel_batches`` record."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO parallel_batches (
                    batch_id, workflow_id, project_id, stage_id, wave_index,
                    work_item_ids_json, dispatch_order_json, status, peak_concurrency,
                    fallback_reason, started_at, completed_at, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(batch_id) DO UPDATE SET
                    status = excluded.status,
                    peak_concurrency = excluded.peak_concurrency,
                    fallback_reason = excluded.fallback_reason,
                    completed_at = excluded.completed_at,
                    metadata_json = CASE
                        WHEN ? IS NULL THEN parallel_batches.metadata_json
                        ELSE excluded.metadata_json
                    END
                """,
                (
                    batch_id,
                    workflow_id,
                    project_id,
                    stage_id,
                    wave_index,
                    _json_dumps_safe(list(work_item_ids)),
                    _json_dumps_safe(list(dispatch_order)),
                    status,
                    peak_concurrency,
                    fallback_reason,
                    started_at.isoformat(),
                    completed_at.isoformat() if completed_at else None,
                    _json_dumps_safe(metadata or {}),
                    None if metadata is None else "set",
                ),
            )

    def list_parallel_batches(self, workflow_id: str | None = None) -> list[dict[str, Any]]:
        """List wave batches optionally filtered by ``workflow_id`` in wave order."""
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM parallel_batches
                WHERE (? IS NULL OR workflow_id = ?)
                ORDER BY wave_index ASC, started_at DESC
                """,
                (workflow_id, workflow_id),
            ).fetchall()
        return [
            {
                **dict(r),
                "work_item_ids": _json_loads_safe(r["work_item_ids_json"], []),
                "dispatch_order": _json_loads_safe(r["dispatch_order_json"], []),
                "metadata": _json_loads_safe(r["metadata_json"], {}),
            }
            for r in rows
        ]

    def save_worktree_record(
        self,
        *,
        worktree_id: str,
        project_id: str,
        workflow_id: str,
        work_item_id: str | None,
        execution_id: str | None,
        batch_id: str | None,
        branch_name: str,
        worktree_path: str,
        repo_mirror_path: str,
        baseline_commit: str,
        head_commit: str | None,
        status: str,
        created_at: datetime,
        cleaned_at: datetime | None = None,
    ) -> None:
        """Persist or update a managed task/integration worktree record."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO worktree_records (
                    worktree_id, project_id, workflow_id, work_item_id, execution_id,
                    batch_id, branch_name, worktree_path, repo_mirror_path,
                    baseline_commit, head_commit, status, created_at, cleaned_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(worktree_id) DO UPDATE SET
                    head_commit = excluded.head_commit,
                    status = excluded.status,
                    cleaned_at = excluded.cleaned_at
                """,
                (
                    worktree_id,
                    project_id,
                    workflow_id,
                    work_item_id,
                    execution_id,
                    batch_id,
                    branch_name,
                    worktree_path,
                    repo_mirror_path,
                    baseline_commit,
                    head_commit,
                    status,
                    created_at.isoformat(),
                    cleaned_at.isoformat() if cleaned_at else None,
                ),
            )

    def list_worktree_records(
        self,
        *,
        workflow_id: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        """Query persisted worktree records."""
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM worktree_records
                WHERE (? IS NULL OR workflow_id = ?)
                  AND (? IS NULL OR status = ?)
                ORDER BY created_at ASC
                """,
                (workflow_id, workflow_id, status, status),
            ).fetchall()
        return [dict(r) for r in rows]

    def save_integration_record(
        self,
        *,
        integration_id: str,
        batch_id: str,
        workflow_id: str,
        project_id: str,
        stage_id: str,
        work_item_id: str,
        execution_id: str,
        branch_name: str,
        base_commit: str,
        merged_commit: str | None,
        merge_order: int,
        status: str,
        changed_files: Sequence[str],
        validation_passed: bool,
        created_at: datetime,
        completed_at: datetime | None = None,
    ) -> None:
        """Persist or update a task integration / merge record."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO integration_records (
                    integration_id, batch_id, workflow_id, project_id, stage_id,
                    work_item_id, execution_id, branch_name, base_commit,
                    merged_commit, merge_order, status, changed_files_json,
                    validation_passed, created_at, completed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(integration_id) DO UPDATE SET
                    merged_commit = excluded.merged_commit,
                    status = excluded.status,
                    validation_passed = excluded.validation_passed,
                    completed_at = excluded.completed_at
                """,
                (
                    integration_id,
                    batch_id,
                    workflow_id,
                    project_id,
                    stage_id,
                    work_item_id,
                    execution_id,
                    branch_name,
                    base_commit,
                    merged_commit,
                    merge_order,
                    status,
                    _json_dumps_safe(list(changed_files)),
                    1 if validation_passed else 0,
                    created_at.isoformat(),
                    completed_at.isoformat() if completed_at else None,
                ),
            )

    def list_integration_records(self, workflow_id: str | None = None) -> list[dict[str, Any]]:
        """List ordered integration records optionally filtered by ``workflow_id``."""
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM integration_records
                WHERE (? IS NULL OR workflow_id = ?)
                ORDER BY merge_order ASC, created_at DESC
                """,
                (workflow_id, workflow_id),
            ).fetchall()
        return [
            {
                **dict(r),
                "changed_files": _json_loads_safe(r["changed_files_json"], []),
                "validation_passed": bool(r["validation_passed"]),
            }
            for r in rows
        ]

    def save_conflict_report(
        self,
        *,
        conflict_id: str,
        batch_id: str | None,
        workflow_id: str,
        project_id: str,
        stage_id: str,
        conflict_type: str,
        severity: str,
        affected_paths: Sequence[str],
        involved_work_item_ids: Sequence[str],
        involved_execution_ids: Sequence[str],
        details: str,
        requires_human_intervention: bool,
        resolution_status: str,
        payload: dict[str, Any],
        created_at: datetime,
    ) -> None:
        """Persist a structured ConflictReport row."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO conflict_reports (
                    conflict_id, batch_id, workflow_id, project_id, stage_id,
                    conflict_type, severity, affected_paths_json,
                    involved_work_item_ids_json, involved_execution_ids_json,
                    details, requires_human_intervention, resolution_status,
                    payload_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conflict_id,
                    batch_id,
                    workflow_id,
                    project_id,
                    stage_id,
                    conflict_type,
                    severity,
                    _json_dumps_safe(list(affected_paths)),
                    _json_dumps_safe(list(involved_work_item_ids)),
                    _json_dumps_safe(list(involved_execution_ids)),
                    str(scrub_secrets(details)),
                    1 if requires_human_intervention else 0,
                    resolution_status,
                    _json_dumps_safe(payload),
                    created_at.isoformat(),
                ),
            )

    def list_conflict_reports(self, workflow_id: str | None = None) -> list[dict[str, Any]]:
        """List conflict reports optionally filtered by ``workflow_id``."""
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM conflict_reports
                WHERE (? IS NULL OR workflow_id = ?)
                ORDER BY created_at ASC
                """,
                (workflow_id, workflow_id),
            ).fetchall()
        return [
            {
                **dict(r),
                "affected_paths": _json_loads_safe(r["affected_paths_json"], []),
                "involved_work_item_ids": _json_loads_safe(
                    r["involved_work_item_ids_json"], []
                ),
                "involved_execution_ids": _json_loads_safe(
                    r["involved_execution_ids_json"], []
                ),
                "requires_human_intervention": bool(r["requires_human_intervention"]),
                "payload": _json_loads_safe(r["payload_json"], {}),
            }
            for r in rows
        ]

    def save_resource_reservation(
        self,
        *,
        reservation_id: str,
        workflow_id: str,
        project_id: str,
        work_item_id: str | None,
        execution_id: str,
        resource_type: str,
        resource_key: str,
        units: int,
        acquired_at: datetime,
    ) -> None:
        """Persist an active resource capacity reservation."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO resource_reservations (
                    reservation_id, workflow_id, project_id, work_item_id,
                    execution_id, resource_type, resource_key, units,
                    status, acquired_at, released_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, NULL)
                """,
                (
                    reservation_id,
                    workflow_id,
                    project_id,
                    work_item_id,
                    execution_id,
                    resource_type,
                    resource_key,
                    units,
                    acquired_at.isoformat(),
                ),
            )

    def release_resource_reservation(
        self, reservation_id: str, *, released_at: datetime | None = None
    ) -> None:
        """Mark an active resource reservation released."""
        ts = (released_at or utc_now()).isoformat()
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE resource_reservations
                SET status = 'released', released_at = ?
                WHERE reservation_id = ?
                """,
                (ts, reservation_id),
            )

    def list_resource_reservations(self, *, status: str | None = "active") -> list[dict[str, Any]]:
        """List resource reservation records."""
        with self.read_connection() as conn:
            if status is not None:
                rows = conn.execute(
                    "SELECT * FROM resource_reservations WHERE status = ? ORDER BY acquired_at ASC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM resource_reservations ORDER BY acquired_at ASC"
                ).fetchall()
        return [dict(r) for r in rows]

    def check_integrity(self) -> tuple[bool, str]:
        """Run SQLite ``PRAGMA integrity_check`` safely inside a read transaction."""
        with self.read_connection() as conn:
            row = conn.execute("PRAGMA integrity_check").fetchone()
            result = str(row[0]) if row is not None else "unknown"
            return (result.lower() == "ok", result)

    def create_consistent_backup(self, destination: Path) -> Path:
        """Create a consistent WAL-safe SQLite backup copy and verify its integrity."""
        dest = Path(destination).expanduser().resolve()
        if dest == self.db_path:
            raise StudioError(
                "Backup destination must differ from the active database path.",
                safe_detail="invalid backup destination",
            )
        if dest.is_symlink():
            raise StudioError(
                "Backup destination cannot be a symlink.",
                safe_detail="symlink backup destination rejected",
            )
        if dest.exists() and dest.is_dir():
            raise StudioError(
                "Backup destination must be a file path, not a directory.",
                safe_detail="directory backup destination rejected",
            )
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp_dest = dest.with_name(f".{dest.name}.tmp")
        if tmp_dest.exists():
            tmp_dest.unlink()

        with (
            self._lock,
            closing(self._connect()) as src_conn,
            closing(sqlite3.connect(str(tmp_dest), timeout=10.0)) as dst_conn,
        ):
            src_conn.backup(dst_conn)
            row = dst_conn.execute("PRAGMA integrity_check").fetchone()
            integrity = str(row[0]) if row is not None else "unknown"
            if integrity.lower() != "ok":
                raise StudioError(
                    f"Backup integrity verification failed: {integrity}",
                    safe_detail="backup integrity failed",
                )
        tmp_dest.replace(dest)
        return dest

    def record_failure_tx(self, record: dict[str, Any]) -> None:
        """Atomically persist a scrubbed structured failure record."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO failure_records (
                    failure_id, error_code, category, severity,
                    project_id, workflow_id, execution_id, stage_id,
                    work_item_id, agent_id, occurred_at, summary,
                    safe_diagnostics_json, retryable, recovery_eligible,
                    recommended_action, requires_human_intervention,
                    attempt_count, correlation_id, provider, model, http_status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(record["failure_id"]),
                    str(record["error_code"]),
                    str(record["category"]),
                    str(record["severity"]),
                    record.get("project_id"),
                    record.get("workflow_id"),
                    record.get("execution_id"),
                    record.get("stage_id"),
                    record.get("work_item_id"),
                    record.get("agent_id"),
                    str(record.get("timestamp") or utc_now().isoformat()),
                    scrub_secrets(str(record.get("summary") or ""))[:400],
                    _json_dumps_safe(record.get("safe_diagnostics") or {}),
                    1 if record.get("retryable") else 0,
                    1 if record.get("recovery_eligible") else 0,
                    str(record.get("recommended_action") or "none"),
                    1 if record.get("requires_human_intervention", True) else 0,
                    int(record.get("attempt_count") or 1),
                    str(record.get("correlation_id") or f"corr-{uuid.uuid4().hex[:12]}"),
                    record.get("provider"),
                    record.get("model"),
                    record.get("http_status"),
                ),
            )

    def get_failure_record(self, failure_id: str) -> dict[str, Any] | None:
        """Fetch a single structured failure record by ID."""
        with self.read_connection() as conn:
            row = conn.execute(
                "SELECT * FROM failure_records WHERE failure_id = ?",
                (failure_id,),
            ).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["safe_diagnostics"] = _json_loads_safe(d.pop("safe_diagnostics_json", "{}"), {})
        d["retryable"] = bool(d["retryable"])
        d["recovery_eligible"] = bool(d["recovery_eligible"])
        d["requires_human_intervention"] = bool(d["requires_human_intervention"])
        return d

    def list_failure_records(
        self,
        *,
        workflow_id: str | None = None,
        project_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """List recent scrubbed failure records optionally filtered by workflow or project."""
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM failure_records
                WHERE (? IS NULL OR workflow_id = ?)
                  AND (? IS NULL OR project_id = ?)
                ORDER BY occurred_at DESC
                LIMIT ?
                """,
                (workflow_id, workflow_id, project_id, project_id, max(1, min(limit, 500))),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["safe_diagnostics"] = _json_loads_safe(d.pop("safe_diagnostics_json", "{}"), {})
            d["retryable"] = bool(d["retryable"])
            d["recovery_eligible"] = bool(d["recovery_eligible"])
            d["requires_human_intervention"] = bool(d["requires_human_intervention"])
            out.append(d)
        return out

    def record_recovery_attempt_tx(self, attempt: dict[str, Any]) -> None:
        """Atomically persist a recovery attempt lifecycle record."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO recovery_attempts (
                    recovery_id, failure_id, workflow_id, project_id, stage_id,
                    execution_id, action, status, attempt_order, eligibility_reason,
                    verification_result, requested_provider, actual_provider,
                    requested_model, actual_model, requires_human_intervention,
                    correlation_id, started_at, completed_at, details_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(attempt["recovery_id"]),
                    str(attempt["failure_id"]),
                    attempt.get("workflow_id"),
                    attempt.get("project_id"),
                    attempt.get("stage_id"),
                    attempt.get("execution_id"),
                    str(attempt["action"]),
                    str(attempt["status"]),
                    int(attempt.get("attempt_order") or 1),
                    attempt.get("eligibility_reason"),
                    attempt.get("verification_result"),
                    attempt.get("requested_provider"),
                    attempt.get("actual_provider"),
                    attempt.get("requested_model"),
                    attempt.get("actual_model"),
                    1 if attempt.get("requires_human_intervention") else 0,
                    str(attempt.get("correlation_id") or f"corr-{uuid.uuid4().hex[:12]}"),
                    str(attempt.get("started_at") or utc_now().isoformat()),
                    attempt.get("completed_at"),
                    _json_dumps_safe(attempt.get("details") or {}),
                ),
            )

    def list_recovery_attempts(
        self,
        *,
        workflow_id: str | None = None,
        failure_id: str | None = None,
        project_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """List persisted recovery attempts optionally filtered by workflow, failure, or project."""
        with self.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM recovery_attempts
                WHERE (? IS NULL OR workflow_id = ?)
                  AND (? IS NULL OR failure_id = ?)
                  AND (? IS NULL OR project_id = ?)
                ORDER BY started_at DESC, attempt_order DESC
                LIMIT ?
                """,
                (
                    workflow_id,
                    workflow_id,
                    failure_id,
                    failure_id,
                    project_id,
                    project_id,
                    max(1, min(limit, 500)),
                ),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["details"] = _json_loads_safe(d.pop("details_json", "{}"), {})
            d["requires_human_intervention"] = bool(d["requires_human_intervention"])
            out.append(d)
        return out

    def save_command_execution(self, record: dict[str, Any]) -> None:
        """Persist or update a structured sandbox/validation command execution record."""
        cmd_exec_id = str(record.get("command_exec_id") or f"cmdex-{uuid.uuid4().hex[:12]}")
        safe_out = scrub_secrets(str(record.get("safe_output") or ""))[:4000] if record.get("safe_output") else None
        val_passed_raw = record.get("validation_passed")
        val_passed_int = None if val_passed_raw is None else (1 if bool(val_passed_raw) else 0)
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO command_executions (
                    command_exec_id, workflow_id, project_id, stage_id, work_item_id,
                    execution_id, parent_tool_id, command_id, executable, arguments_json,
                    sandbox_id, attempt, is_retry, status, exit_code, duration_ms,
                    validation_passed, safe_output, started_at, completed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cmd_exec_id,
                    record.get("workflow_id"),
                    record.get("project_id"),
                    record.get("stage_id"),
                    record.get("work_item_id"),
                    record.get("execution_id"),
                    record.get("parent_tool_id"),
                    record.get("command_id"),
                    str(record.get("executable") or ""),
                    _json_dumps_safe(list(record.get("arguments") or [])),
                    record.get("sandbox_id"),
                    int(record.get("attempt") or 1),
                    1 if record.get("is_retry") else 0,
                    str(record.get("status") or "completed"),
                    record.get("exit_code"),
                    record.get("duration_ms"),
                    val_passed_int,
                    safe_out,
                    str(record.get("started_at") or utc_now().isoformat()),
                    record.get("completed_at"),
                ),
            )

    def list_command_executions(
        self,
        *,
        workflow_id: str | None = None,
        execution_id: str | None = None,
        work_item_id: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """List persisted command execution records optionally filtered by workflow/execution/work_item."""
        try:
            with self.read_connection() as conn:
                rows = conn.execute(
                    """
                    SELECT * FROM command_executions
                    WHERE (? IS NULL OR workflow_id = ?)
                      AND (? IS NULL OR execution_id = ?)
                      AND (? IS NULL OR work_item_id = ?)
                    ORDER BY started_at ASC
                    LIMIT ?
                    """,
                    (
                        workflow_id,
                        workflow_id,
                        execution_id,
                        execution_id,
                        work_item_id,
                        work_item_id,
                        max(1, min(limit, 1000)),
                    ),
                ).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return []
            raise
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["arguments"] = _json_loads_safe(d.pop("arguments_json", "[]"), [])
            d["is_retry"] = bool(d.get("is_retry"))
            if d.get("validation_passed") is not None:
                d["validation_passed"] = bool(d["validation_passed"])
            out.append(d)
        return out


__all__ = [
    "MIGRATIONS",
    "SCHEMA_VERSION",
    "ConcurrencyConflictError",
    "FactoryStore",
]
