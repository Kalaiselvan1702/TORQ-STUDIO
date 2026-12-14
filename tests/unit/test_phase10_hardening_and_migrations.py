"""Phase 10 hardening tests: migrations, backup/restore, security boundaries, and doctor."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from torq_code.ui.app import create_ui_app
from torq_studio.cli import app as studio_cli_app
from torq_studio.config import StudioSettings
from torq_studio.development.command_policy import CommandPolicy
from torq_studio.development.contracts import StructuredCommandRequest
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.errors import CommandPolicyError, StudioError, WorkspaceSecurityError
from torq_studio.orchestration.models import (
    Project,
    StageDefinition,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
    WorkflowStatus,
)
from torq_studio.persistence.factory_store import (
    _MIGRATION_V1_STATEMENTS,
    SCHEMA_VERSION,
    FactoryStore,
)
from torq_studio.quality.quality_workflow import compose_full_sdlc_factory

if TYPE_CHECKING:
    from pathlib import Path


def _seed_v1_database(db_path: Path, workspace_dir: Path) -> None:
    """Create an isolated Schema v1 database containing legacy project and workflow rows."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                description TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )
        for stmt in _MIGRATION_V1_STATEMENTS:
            conn.execute(stmt)
        conn.execute(
            "INSERT INTO schema_migrations (version, description, applied_at) "
            "VALUES (1, 'v1', '2026-01-01T00:00:00+00:00')"
        )
        conn.execute(
            """
            INSERT INTO projects (
                project_id, name, description, workspace_root, repository_path,
                status, metadata_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "proj-legacy-v1",
                "Legacy v1 Project",
                "Pre-Phase-8 v1 project",
                str(workspace_dir),
                str(workspace_dir),
                "active",
                "{}",
                "2026-01-01T00:00:00+00:00",
                "2026-01-01T00:00:00+00:00",
            ),
        )
        conn.execute(
            """
            INSERT INTO workflow_definitions (
                workflow_definition_id, name, description, version, stages_json, enabled, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("def-v1", "Legacy Def", "desc", "1.0.0", "[]", 1, "2026-01-01T00:00:00+00:00"),
        )
        conn.execute(
            """
            INSERT INTO workflow_runs (
                workflow_id, project_id, workflow_definition_id, status,
                current_stage_id, created_at, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "wf-legacy-v1",
                "proj-legacy-v1",
                "def-v1",
                "waiting_for_approval",
                "requirements_analysis",
                "2026-01-01T00:00:00+00:00",
                "{}",
            ),
        )
        conn.commit()


def test_schema_v1_to_v2_upgrade_rollback_and_backup_restore(tmp_path: Path) -> None:
    """Verify v1->v2 upgrade, failed-migration rollback preservation, and online backup."""
    ws = tmp_path / "legacy_ws"
    ws.mkdir()
    db_file = tmp_path / "studio_v1.db"
    _seed_v1_database(db_file, ws)

    # Simulate an interrupted/failing v2 migration statement and confirm rollback preserves v1
    with (
        patch(
            "torq_studio.persistence.factory_store.MIGRATIONS",
            (
                (1, "v1", _MIGRATION_V1_STATEMENTS),
                (
                    2,
                    "broken v2",
                    ("CREATE TABLE _broken_tmp (id TEXT PRIMARY KEY)", "INVALID SQL SYNTAX"),
                ),
            ),
        ),
        pytest.raises(StudioError, match="migration failed"),
    ):
        FactoryStore(db_path=db_file)

    with closing(sqlite3.connect(str(db_file))) as conn:
        ver_after_fail = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
        assert ver_after_fail == 1
        leftover = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='_broken_tmp'"
        ).fetchone()
        assert leftover is None

    # Open normally -> upgrades cleanly from v1 to current SCHEMA_VERSION (v2)
    store = FactoryStore(db_path=db_file)
    assert store.get_schema_version() == SCHEMA_VERSION
    ok, ic_msg = store.check_integrity()
    assert ok is True
    assert ic_msg.lower() == "ok"

    # Legacy data preserved across v1->v2 upgrade
    proj = store.get_project("proj-legacy-v1")
    wf = store.get_workflow_run("wf-legacy-v1")
    assert proj is not None and proj.name == "Legacy v1 Project"
    assert wf is not None and wf.status == WorkflowStatus.WAITING_FOR_APPROVAL

    # Create WAL-safe consistent backup and verify restore preserves state & integrity
    backup_file = tmp_path / "backups" / "studio_backup.db"
    created = store.create_consistent_backup(backup_file)
    assert created == backup_file.resolve()
    assert backup_file.is_file()

    with pytest.raises(StudioError):
        store.create_consistent_backup(db_file)

    restored_store = FactoryStore(db_path=backup_file)
    ok_restored, _ = restored_store.check_integrity()
    assert ok_restored is True
    assert restored_store.get_project("proj-legacy-v1") is not None
    assert restored_store.get_workflow_run("wf-legacy-v1") is not None


def test_security_boundaries_across_agents_paths_commands_and_ui(tmp_path: Path) -> None:
    """Verify agent permission isolation, PathGuard, CommandPolicy, and HTTP security."""
    ws = tmp_path / "authorized_repo"
    ws.mkdir()
    outside = tmp_path / "outside_secret"
    outside.mkdir()
    (outside / "secret.txt").write_text("TOP_SECRET", encoding="utf-8")
    (ws / ".env").write_text("GROQ_API_KEY=gsk_do_not_expose_value_123456", encoding="utf-8")
    (ws / "app.py").write_text("def ok() -> int:\n    return 1\n", encoding="utf-8")

    # 1. All 8 specialist agents start cleanly without API keys and enforce read-only profiles
    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path / ".torq",
        studio_db_path=tmp_path / ".torq" / "studio.db",
    )
    orch = compose_full_sdlc_factory(settings=settings)
    defs = orch.scheduler._registry.list_definitions(enabled_only=False)
    assert len(defs) == 8
    for defn in defs:
        assert defn.permission_profile.read_only is True
        assert defn.permission_profile.allow_validation_tools is False

    # 2. PathGuard blocks traversal, outside paths, and .env secrets
    policy = WorkspacePolicy(authorized_project_root=ws)
    guard = PathGuard(policy)
    for bad in ("../outside_secret/secret.txt", str(outside / "secret.txt"), ".env", ".git/config"):
        with pytest.raises(WorkspaceSecurityError):
            guard.validate_write(bad)
    rel, safe_resolved = guard.validate_read("app.py")
    assert rel == "app.py"
    assert safe_resolved == (ws / "app.py").resolve()

    # 3. CommandPolicy blocks shells, package installs, git push/commit, and metacharacters
    cmd_policy = CommandPolicy()
    for bad_exe, bad_args in (
        ("powershell", ["-Command", "whoami"]),
        ("pip", ["install", "requests"]),
        ("git", ["push", "origin", "main"]),
        ("git", ["commit", "-m", "oops"]),
        ("pytest", ["-q;whoami"]),
    ):
        with pytest.raises(CommandPolicyError):
            cmd_policy.validate_request(
                StructuredCommandRequest(
                    executable=bad_exe,
                    arguments=bad_args,
                    purpose="security validation",
                    related_task_id="task-sec-1",
                ),
                guard,
            )

    # 4. API & UI middleware rejects unauthenticated POSTs, bad origins, and path traversal
    app = create_ui_app(
        workspace_root=str(ws),
        settings=settings,
        studio_settings=settings,
        studio_orchestrator=orch,
        projects_file=tmp_path / "projects.json",
    )
    client = TestClient(app)
    token = app.state.api_token

    unauth_post = client.post("/api/studio/workflows/recover")
    assert unauth_post.status_code == 401

    bad_origin = client.get(
        "/api/studio/overview",
        headers={"X-TORQ-Token": token, "Origin": "https://attacker.example"},
    )
    assert bad_origin.status_code == 403

    traversal = client.get(
        "/api/studio/workspace/file",
        params={"path": "../outside_secret/secret.txt"},
        headers={"X-TORQ-Token": token},
    )
    assert traversal.status_code in (400, 403)

    env_read = client.get(
        "/api/studio/workspace/file",
        params={"path": ".env"},
        headers={"X-TORQ-Token": token},
    )
    assert env_read.status_code in (400, 403)


def test_doctor_cli_reports_healthy_and_corrupt_db_states(tmp_path: Path) -> None:
    """Verify torq-studio doctor diagnostics distinguish HEALTHY vs FAILED accurately."""
    db_file = tmp_path / "doctor_studio.db"
    store = FactoryStore(db_path=db_file)
    ws = tmp_path / "doc_ws"
    ws.mkdir()
    proj = store.save_project(Project(project_id="p-doc", name="Doc", workspace_root=str(ws)))
    wf_def = store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="d-doc",
            name="D",
            stages=[StageDefinition(stage_id="s1", name="S1", sequence=1)],
        )
    )
    store.create_workflow_bundle(
        WorkflowRun(
            workflow_id="wf-doc",
            project_id=proj.project_id,
            workflow_definition_id=wf_def.workflow_definition_id,
        ),
        [WorkflowStage(stage_id="s1", workflow_id="wf-doc", name="S1", sequence=1)],
        [],
    )

    runner = CliRunner()
    with patch(
        "torq_code.execution.docker_manager.DockerHealthManager.check_health",
        new_callable=AsyncMock,
        return_value={"available": False, "status": "daemon_stopped", "message": "Docker stopped"},
    ):
        res_ok = runner.invoke(studio_cli_app, ["doctor", "--db", str(db_file)])
    assert res_ok.exit_code == 0
    assert "[HEALTHY]" in res_ok.output
    assert f"schema v{SCHEMA_VERSION}/{SCHEMA_VERSION}" in res_ok.output
    assert "UI static assets verified" in res_ok.output

    # Corrupt DB file causes [FAILED] with exit code 1
    corrupt_db = tmp_path / "corrupt.db"
    corrupt_db.write_bytes(b"NOT_A_VALID_SQLITE_DATABASE")
    with patch(
        "torq_code.execution.docker_manager.DockerHealthManager.check_health",
        new_callable=AsyncMock,
        return_value={"available": False, "status": "daemon_stopped", "message": "Docker stopped"},
    ):
        res_fail = runner.invoke(studio_cli_app, ["doctor", "--db", str(corrupt_db)])
    assert res_fail.exit_code == 1
    assert "[FAILED]" in res_fail.output
