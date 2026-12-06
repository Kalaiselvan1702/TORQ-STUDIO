"""Unit tests for FactoryStore migrations, WAL, FK constraints, transactions, and recovery."""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import pytest

from torq_studio.config import StudioSettings
from torq_studio.orchestration.models import (
    Project,
    StageDefinition,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
    WorkflowStatus,
)
from torq_studio.persistence.factory_store import (
    SCHEMA_VERSION,
    ConcurrencyConflictError,
    FactoryStore,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_factory_store_migrations_wal_fk_and_rollback(tmp_path: Path) -> None:
    """Verify schema tables, WAL journal mode, FK enforcement, and rollback."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    store = FactoryStore(settings=settings)
    assert store.db_path == (tmp_path / "studio.db").resolve()
    assert store.get_schema_version() == SCHEMA_VERSION

    with store.read_connection() as conn:
        journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(journal).lower() == "wal"
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }

    expected_tables = {
        "schema_migrations",
        "projects",
        "workflow_definitions",
        "workflow_runs",
        "workflow_stages",
        "work_items",
        "approvals",
        "artifacts",
        "artifact_versions",
        "agent_executions",
        "workflow_events",
    }
    assert expected_tables.issubset(tables)

    # Foreign keys block orphaned workflow run
    with pytest.raises(sqlite3.IntegrityError):
        store.create_workflow_bundle(
            WorkflowRun(
                workflow_id="wf-orphan",
                project_id="missing-proj",
                workflow_definition_id="missing-def",
            ),
            [],
            [],
        )

    # Explicit transaction rolls back cleanly on error
    ws = tmp_path / "repo"
    ws.mkdir()
    with pytest.raises(RuntimeError), store.transaction() as conn:
        conn.execute(
            """
            INSERT INTO projects (
                project_id, name, description, workspace_root, repository_path,
                status, metadata_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("p-rb", "Rollback", "", str(ws), str(ws), "active", "{}", "2026-01-01", "2026-01-01"),
        )
        raise RuntimeError("abort")
    assert store.get_project("p-rb") is None


def test_factory_store_optimistic_concurrency_corrupt_recovery_and_restart(
    tmp_path: Path,
) -> None:
    """Verify stale version rejection, corrupt DB recovery, and concurrent thread access."""
    db_file = tmp_path / "studio.db"
    store1 = FactoryStore(db_path=db_file)
    ws = tmp_path / "repo"
    ws.mkdir()

    proj = store1.save_project(Project(project_id="p1", name="P1", workspace_root=str(ws)))
    wf_def = store1.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="d1",
            name="D1",
            stages=[StageDefinition(stage_id="s1", name="S1", sequence=1)],
        )
    )
    run = WorkflowRun(
        workflow_id="wf-cc",
        project_id=proj.project_id,
        workflow_definition_id=wf_def.workflow_definition_id,
    )
    store1.create_workflow_bundle(
        run,
        [WorkflowStage(stage_id="s1", workflow_id="wf-cc", name="S1", sequence=1)],
        [],
    )

    stale_copy = run.model_copy(deep=True)
    run.status = WorkflowStatus.READY
    store1.update_workflow_run(run)
    assert run.version == 2

    stale_copy.status = WorkflowStatus.CANCELLED
    with pytest.raises(ConcurrencyConflictError):
        store1.update_workflow_run(stale_copy)

    # Concurrent project writes under thread pool
    def _save_worker(idx: int) -> None:
        store1.save_project(
            Project(project_id=f"p-t{idx}", name=f"Proj {idx}", workspace_root=str(ws))
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_save_worker, range(8)))

    # Reopen DB after restart
    store2 = FactoryStore(db_path=db_file)
    reopened = store2.get_workflow_run("wf-cc")
    assert reopened is not None
    assert reopened.version == 2
    assert store2.get_project("p-t7") is not None

    # Corrupt DB file recovery
    corrupt_db = tmp_path / "corrupt_studio.db"
    corrupt_db.write_bytes(b"not a valid sqlite database file at all")
    recovered = FactoryStore(db_path=corrupt_db)
    assert recovered.get_schema_version() == SCHEMA_VERSION
    assert list(tmp_path.glob("corrupt_studio.db.corrupt.*"))
