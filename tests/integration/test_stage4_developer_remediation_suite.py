"""Comprehensive 37-test Stage 4 Developer Execution, Provider, Lifecycle, Artefact & Recovery Suite."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from torq_code.config import ProviderName, Settings
from torq_code.errors import (
    ProviderQuotaError,
    ProviderTransientError,
    ProviderUnavailableError,
)
from torq_code.execution.contracts import SandboxResult, SandboxStatus
from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.gateway import (
    InferenceRequest,
    InferenceResponse,
    ResponseKind,
    TokenUsage,
)
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.concurrency.contracts import ConcurrencyPolicy, LeaseStatus
from torq_studio.concurrency.controller import ConcurrencyController
from torq_studio.concurrency.execution_pool import BoundedExecutionPool
from torq_studio.concurrency.recovery import ConcurrencyRecoveryService
from torq_studio.config import StudioSettings
from torq_studio.development.command_policy import CommandPolicy
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    DeveloperTaskInput,
    ExecutionOutcomeStatus,
    StructuredCommandRequest,
)
from torq_studio.development.execution_manager import (
    DeveloperExecutionManager,
    _extract_task_relevant_artifact_context,
)
from torq_studio.development.patch_validator import validate_file_content_integrity
from torq_studio.development.sandbox_runner import SandboxRunner
from torq_studio.development.workflow import (
    STAGE_SOFTWARE_IMPLEMENTATION,
    register_developer_agent,
)
from torq_studio.errors import ArtifactValidationError, RetryBudgetExhaustedError
from torq_studio.orchestration.approval_manager import ApprovalManager
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import (
    Project,
    StageDefinition,
    StageStatus,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
    WorkflowStatus,
    WorkItem,
    WorkItemStatus,
)
from torq_studio.orchestration.scheduler import AgentScheduler
from torq_studio.orchestration.workflow_engine import WorkflowEngine
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore
from torq_studio.runtime.contracts import AgentInvocation, AgentStatus
from torq_studio.runtime.registry import AgentRegistry
from torq_studio.ui.service_adapter import StudioWorkbenchService


def _plan_payload(*, include_task2: bool = True) -> dict[str, Any]:
    tasks: list[dict[str, Any]] = [
        {
            "task_id": "TASK-001",
            "epic_id": "EPIC-001",
            "title": "Initialize Project Workspace and Configuration",
            "description": "Create pyproject.toml and app/config.py",
            "technical_instructions": "Write valid pyproject.toml and app/config.py.",
            "related_component_ids": ["COMP-001"],
            "related_requirement_ids": ["NFR-001"],
            "dependencies": [],
            "expected_inputs": [],
            "expected_outputs": ["pyproject.toml", "app/config.py"],
            "acceptance_criteria": ["Config exposes DATABASE_PATH"],
            "suggested_tests": ["pytest"],
            "priority": "HIGH",
            "complexity": "SMALL",
            "risk_notes": "None",
            "verification_requirements": ["Valid TOML and Python syntax"],
        }
    ]
    dep_graph: dict[str, list[str]] = {"TASK-001": []}
    seq = ["TASK-001"]
    levels = [["TASK-001"]]
    if include_task2:
        tasks.append(
            {
                "task_id": "TASK-002",
                "epic_id": "EPIC-001",
                "title": "Implement SQLite Database Engine and Migration DDL",
                "description": "Create SQLite connection manager and schema DDL.",
                "technical_instructions": "Enforce PRAGMA foreign_keys = ON.",
                "related_component_ids": ["COMP-004"],
                "related_requirement_ids": ["FR-002", "NFR-001"],
                "dependencies": ["TASK-001"],
                "expected_inputs": ["app/config.py"],
                "expected_outputs": [
                    "app/repositories/__init__.py",
                    "app/repositories/database.py",
                    "app/repositories/schema.sql",
                ],
                "acceptance_criteria": [
                    "SQLite connection explicitly enforces PRAGMA foreign_keys = ON",
                    "Table creation executes cleanly on clean database",
                ],
                "suggested_tests": ["pytest tests/test_database.py"],
                "priority": "HIGH",
                "complexity": "MEDIUM",
                "risk_notes": "Foreign keys must be enabled per connection.",
                "verification_requirements": ["pytest passes"],
            }
        )
        dep_graph["TASK-002"] = ["TASK-001"]
        seq.append("TASK-002")
        levels.append(["TASK-002"])

    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "art-req-1",
        "source_requirements_version": 1,
        "source_architecture_artifact_id": "art-arch-1",
        "source_architecture_version": 1,
        "executive_summary": {
            "implementation_strategy": "Layered local Python app.",
            "delivery_stages": ["Core"],
            "key_dependencies": [],
            "important_risks": [],
        },
        "epics": [
            {
                "epic_id": "EPIC-001",
                "title": "Core",
                "objective": "Bootstrap app & persistence",
                "scope": "app/",
                "related_requirement_ids": ["FR-002", "NFR-001"],
            }
        ],
        "tasks": tasks,
        "dependency_graph": dep_graph,
        "implementation_sequence": seq,
        "execution_levels": levels,
        "testing_strategy": {
            "unit_tests": ["tests/test_database.py"],
            "integration_tests": [],
            "api_tests": [],
            "security_tests": [],
            "performance_checks": [],
            "end_to_end_tests": [],
            "acceptance_verification": ["Verify FK pragma"],
        },
        "milestones": [
            {
                "milestone_id": "MS-001",
                "goal": "DB Ready",
                "included_epic_ids": ["EPIC-001"],
                "completion_criteria": ["Schema tests pass"],
                "dependencies": [],
            }
        ],
        "risk_mitigation_plan": [],
        "requirement_coverage": [
            {
                "requirement_id": "FR-002",
                "planned": True,
                "task_ids": ["TASK-002"] if include_task2 else ["TASK-001"],
                "acceptance_criteria": ["FK enabled"],
                "verification_activities": ["pytest"],
            },
            {
                "requirement_id": "NFR-001",
                "planned": True,
                "task_ids": ["TASK-001"],
                "acceptance_criteria": ["Config ready"],
                "verification_activities": ["python"],
            },
        ],
        "unplanned_requirements": [],
        "readiness_report": {
            "planning_completeness": "complete",
            "unresolved_decisions": [],
            "unplanned_requirements": [],
            "external_dependencies": [],
            "risks_requiring_human_intervention": [],
            "ready_for_developer_execution": True,
        },
    }


def _make_harness(
    tmp_path: Path,
    *,
    sandbox_mock: DockerSandboxManager | None = None,
    max_correction_cycles: int = 3,
    allow_cloud: bool = True,
    gemini_key: str | None = None,
    groq_key: str | None = "gsk-test-123456789012345",
) -> dict[str, Any]:
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path / "data",
        allow_cloud_inference=allow_cloud,
        allow_cloud_code_context=allow_cloud,
        groq_api_key=groq_key,
        gemini_api_key=gemini_key,
        max_developer_correction_cycles=max_correction_cycles,
    )
    store = FactoryStore(settings=settings)
    art_store = ArtifactStore(store, settings=settings)
    bus = WorkflowEventBus(store)
    approvals = ApprovalManager(store, art_store, bus)
    gw = ModelGateway(settings)
    reg = AgentRegistry()
    register_developer_agent(settings=settings, registry=reg, gateway=gw, enabled=True)

    project = store.save_project(Project(name="StudyPlanner", workspace_root=str(ws)))
    wf_def = store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="wfdef-s4",
            name="Stage4Test",
            stages=[
                StageDefinition(
                    stage_id="requirements_analysis",
                    name="Requirements",
                    sequence=1,
                    requires_approval=True,
                ),
                StageDefinition(
                    stage_id="solution_architecture",
                    name="Architecture",
                    sequence=2,
                    requires_approval=True,
                ),
                StageDefinition(
                    stage_id="engineering_planning",
                    name="Planning",
                    sequence=3,
                    requires_approval=True,
                ),
                StageDefinition(
                    stage_id="implementation",
                    name="Scheduled Sequential Development",
                    sequence=4,
                    assigned_agent_id=DEVELOPER_AGENT_ID,
                ),
                StageDefinition(
                    stage_id="code_review",
                    name="Code Review",
                    sequence=5,
                ),
            ],
        )
    )
    run = WorkflowRun(
        workflow_id="wf-s4-1",
        project_id=project.project_id,
        workflow_definition_id=wf_def.workflow_definition_id,
        current_stage_id="implementation",
        status=WorkflowStatus.RUNNING,
    )
    stages = [
        WorkflowStage(
            stage_id="requirements_analysis",
            workflow_id=run.workflow_id,
            name="Requirements",
            sequence=1,
            status=StageStatus.SUCCEEDED,
        ),
        WorkflowStage(
            stage_id="solution_architecture",
            workflow_id=run.workflow_id,
            name="Architecture",
            sequence=2,
            status=StageStatus.SUCCEEDED,
        ),
        WorkflowStage(
            stage_id="engineering_planning",
            workflow_id=run.workflow_id,
            name="Planning",
            sequence=3,
            status=StageStatus.SUCCEEDED,
        ),
        WorkflowStage(
            stage_id="implementation",
            workflow_id=run.workflow_id,
            name="Scheduled Sequential Development",
            sequence=4,
            status=StageStatus.READY,
            assigned_agent_id=DEVELOPER_AGENT_ID,
        ),
        WorkflowStage(
            stage_id="code_review",
            workflow_id=run.workflow_id,
            name="Code Review",
            sequence=5,
            status=StageStatus.PENDING,
        ),
    ]
    store.create_workflow_bundle(run, stages, [])
    req_env = art_store.create_artifact(
        project_id=project.project_id,
        workflow_id=run.workflow_id,
        stage_id="requirements_analysis",
        artifact_type="requirements_specification",
        producer_agent_id="requirements_analyst",
        content=json.dumps({"project_name": "Campus Study Planner", "functional_requirements": []}),
        artifact_id="art-req-1",
    )
    arch_env = art_store.create_artifact(
        project_id=project.project_id,
        workflow_id=run.workflow_id,
        stage_id="solution_architecture",
        artifact_type="architecture_specification",
        producer_agent_id="solution_architect",
        content=json.dumps({"architecture_overview": {"summary": "Local FastAPI + SQLite"}}),
        artifact_id="art-arch-1",
    )
    plan_env = art_store.create_artifact(
        project_id=project.project_id,
        workflow_id=run.workflow_id,
        stage_id="engineering_planning",
        artifact_type="engineering_plan",
        producer_agent_id="engineering_planner",
        content=json.dumps(_plan_payload()),
        artifact_id="art-plan-1",
    )
    t1_payload = DeveloperTaskInput(
        project_id=project.project_id,
        workflow_id=run.workflow_id,
        stage_id="implementation",
        work_item_id="wi-task-001",
        execution_id="pending",
        engineering_plan_artifact_id=plan_env.artifact_id,
        engineering_plan_version=1,
        task_id="TASK-001",
        task_description="Initialize workspace",
        technical_instructions="Create pyproject.toml and app/config.py",
        acceptance_criteria=["Config exposes DATABASE_PATH"],
        related_requirement_ids=["NFR-001"],
        related_component_ids=["COMP-001"],
        expected_outputs=["pyproject.toml", "app/config.py"],
        target_files=[],
        allowed_workspace_roots=[str(ws)],
        context_artifact_ids=[req_env.artifact_id, arch_env.artifact_id, plan_env.artifact_id],
    ).model_dump(mode="json")
    t2_payload = DeveloperTaskInput(
        project_id=project.project_id,
        workflow_id=run.workflow_id,
        stage_id="implementation",
        work_item_id="wi-task-002",
        execution_id="pending",
        engineering_plan_artifact_id=plan_env.artifact_id,
        engineering_plan_version=1,
        task_id="TASK-002",
        task_description="Implement SQLite engine and DDL",
        technical_instructions="Enforce PRAGMA foreign_keys = ON",
        acceptance_criteria=["SQLite connection explicitly enforces PRAGMA foreign_keys = ON"],
        dependencies=["TASK-001"],
        related_requirement_ids=["FR-002", "NFR-001"],
        related_component_ids=["COMP-004"],
        expected_inputs=["app/config.py"],
        expected_outputs=[
            "app/repositories/__init__.py",
            "app/repositories/database.py",
            "app/repositories/schema.sql",
        ],
        target_files=[],
        allowed_workspace_roots=[str(ws)],
        context_artifact_ids=[req_env.artifact_id, arch_env.artifact_id, plan_env.artifact_id],
    ).model_dump(mode="json")

    wi1 = WorkItem(
        work_item_id="wi-task-001",
        workflow_id=run.workflow_id,
        stage_id="implementation",
        title="TASK-001: Initialize Project Workspace",
        assigned_agent_id=DEVELOPER_AGENT_ID,
        status=WorkItemStatus.READY,
        input_payload=t1_payload,
    )
    wi2 = WorkItem(
        work_item_id="wi-task-002",
        workflow_id=run.workflow_id,
        stage_id="implementation",
        title="TASK-002: Implement SQLite Database Engine and Migration DDL",
        assigned_agent_id=DEVELOPER_AGENT_ID,
        dependencies=["wi-task-001"],
        status=WorkItemStatus.PENDING,
        input_payload=t2_payload,
    )
    store.save_work_item(wi1)
    store.save_work_item(wi2)
    for st_id, env in [
        ("requirements_analysis", req_env),
        ("solution_architecture", arch_env),
        ("engineering_planning", plan_env),
    ]:
        apr = approvals.create_approval_request(
            workflow_id=run.workflow_id,
            stage_id=st_id,
            artifact_id=env.artifact_id,
            artifact_version=1,
        )
        approvals.approve(apr.approval_id, actor_type="user", actor_id="kalai")

    def _sbx_factory(policy: CommandPolicy, guard: Any) -> SandboxRunner:
        sbx = sandbox_mock or DockerSandboxManager()
        return SandboxRunner(policy, guard, sandbox_manager=sbx)

    mgr = DeveloperExecutionManager(
        settings=settings,
        registry=reg,
        store=store,
        artifact_store=art_store,
        event_bus=bus,
        command_policy=CommandPolicy(),
        sandbox_runner_factory=_sbx_factory,
        max_correction_cycles=max_correction_cycles,
    )
    return {
        "ws": ws,
        "settings": settings,
        "store": store,
        "art_store": art_store,
        "bus": bus,
        "approvals": approvals,
        "gw": gw,
        "reg": reg,
        "project": project,
        "run": run,
        "stages": stages,
        "wi1": wi1,
        "wi2": wi2,
        "mgr": mgr,
        "plan_env": plan_env,
        "req_env": req_env,
        "arch_env": arch_env,
    }


def _mock_sbx(exit_code: int = 0, stdout: str = "1 passed", stderr: str = "") -> DockerSandboxManager:
    sbx = DockerSandboxManager()
    sbx.execute_job = AsyncMock(  # type: ignore[method-assign]
        return_value=SandboxResult(
            sandbox_id="sbx-test",
            status=SandboxStatus.SUCCESS if exit_code == 0 else SandboxStatus.FAILED,
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            duration_ms=12.0,
        )
    )
    return sbx


def _proposal_resp(
    *,
    task_id: str,
    changes: list[dict[str, Any]],
    commands: list[dict[str, Any]] | None = None,
    no_changes: bool = False,
    provider: str = "groq",
    model: str = "openai/gpt-oss-120b",
) -> InferenceResponse:
    body = {
        "schema_version": "1.0.0",
        "task_id": task_id,
        "implementation_summary": f"Completed {task_id}",
        "no_changes_needed": no_changes,
        "no_changes_reason": "Already valid" if no_changes else None,
        "proposed_changes": changes,
        "requested_validation_commands": commands or [],
        "acceptance_criteria_notes": {},
        "known_limitations": [],
        "requires_human_attention": False,
        "attention_reason": None,
    }
    return InferenceResponse(
        kind=ResponseKind.FINAL,
        text=json.dumps(body),
        provider=provider,
        model=model,
        requested_provider=provider,
        requested_model=model,
        usage=TokenUsage(prompt_tokens=120, completion_tokens=60, total_tokens=180),
        provider_attempts=[{"attempt_id": "att-1", "attempt_order": 1, "provider": provider, "model": model, "status": "succeeded"}],
    )


# ── Developer execution (1–10) ───────────────────────────────────────


@pytest.mark.asyncio
async def test_01_task_001_succeeds_cleanly(tmp_path: Path) -> None:
    h = _make_harness(tmp_path, sandbox_mock=_mock_sbx(0))
    h["gw"].complete = AsyncMock(
        return_value=_proposal_resp(
            task_id="TASK-001",
            changes=[
                {
                    "relative_path": "pyproject.toml",
                    "operation": "CREATE",
                    "new_content": "[project]\nname = \"planner\"\nversion = \"0.1.0\"\n",
                    "reason": "Define pyproject",
                    "related_task_id": "TASK-001",
                    "related_requirement_ids": ["NFR-001"],
                },
                {
                    "relative_path": "app/config.py",
                    "operation": "CREATE",
                    "new_content": "class Settings:\n    DATABASE_PATH = 'planner.db'\nsettings = Settings()\n",
                    "reason": "Config module",
                    "related_task_id": "TASK-001",
                    "related_requirement_ids": ["NFR-001"],
                },
            ],
        )
    )
    out = await h["mgr"].execute_task(
        project=h["project"],
        run=h["run"],
        stage=h["stages"][3],
        item=h["wi1"],
        stage_items=[h["wi1"], h["wi2"]],
    )
    assert out.report.status == ExecutionOutcomeStatus.SUCCEEDED
    assert (h["ws"] / "pyproject.toml").is_file()
    assert (h["ws"] / "app/config.py").is_file()


@pytest.mark.asyncio
async def test_02_task_002_sqlite_ddl_succeeds(tmp_path: Path) -> None:
    h = _make_harness(tmp_path, sandbox_mock=_mock_sbx(0))
    (h["ws"] / "app").mkdir()
    (h["ws"] / "app/__init__.py").write_text("", encoding="utf-8")
    (h["ws"] / "app/config.py").write_text("class S:\n    DATABASE_PATH=':memory:'\nsettings=S()\n", encoding="utf-8")
    h["wi1"].status = WorkItemStatus.SUCCEEDED
    h["store"].save_work_item(h["wi1"])

    schema_sql = (
        "CREATE TABLE IF NOT EXISTS Subject (\n"
        "    id INTEGER PRIMARY KEY AUTOINCREMENT,\n"
        "    name TEXT UNIQUE NOT NULL,\n"
        "    created_at TEXT NOT NULL,\n"
        "    updated_at TEXT NOT NULL\n"
        ");\n"
        "CREATE TABLE IF NOT EXISTS Task (\n"
        "    id INTEGER PRIMARY KEY AUTOINCREMENT,\n"
        "    subject_id INTEGER NOT NULL REFERENCES Subject(id),\n"
        "    title TEXT NOT NULL,\n"
        "    due_date TEXT NOT NULL,\n"
        "    priority TEXT NOT NULL,\n"
        "    status TEXT NOT NULL,\n"
        "    created_at TEXT NOT NULL,\n"
        "    updated_at TEXT NOT NULL\n"
        ");\n"
    )
    db_py = (
        "import sqlite3\nfrom pathlib import Path\n"
        "def get_connection(db=':memory:'):\n"
        "    c = sqlite3.connect(db)\n"
        "    c.execute('PRAGMA foreign_keys = ON;')\n"
        "    return c\n"
        "def init_schema(db=':memory:'):\n"
        "    sql = (Path(__file__).with_name('schema.sql')).read_text(encoding='utf-8')\n"
        "    c = get_connection(db)\n"
        "    c.executescript(sql)\n"
        "    return c\n"
    )
    h["gw"].complete = AsyncMock(
        return_value=_proposal_resp(
            task_id="TASK-002",
            changes=[
                {
                    "relative_path": "app/repositories/schema.sql",
                    "operation": "CREATE",
                    "new_content": schema_sql,
                    "reason": "SQLite DDL",
                    "related_task_id": "TASK-002",
                    "related_requirement_ids": ["FR-002"],
                },
                {
                    "relative_path": "app/repositories/database.py",
                    "operation": "CREATE",
                    "new_content": db_py,
                    "reason": "SQLite connection manager",
                    "related_task_id": "TASK-002",
                    "related_requirement_ids": ["FR-002", "NFR-001"],
                },
            ],
            commands=[
                {
                    "command_id": "val-db",
                    "executable": "pytest",
                    "arguments": ["-v"],
                    "working_directory": ".",
                    "timeout_seconds": 60,
                    "purpose": "Verify DB schema",
                    "related_task_id": "TASK-002",
                }
            ],
        )
    )
    out = await h["mgr"].execute_task(
        project=h["project"],
        run=h["run"],
        stage=h["stages"][3],
        item=h["wi2"],
        stage_items=[h["wi1"], h["wi2"]],
    )
    assert out.report.status == ExecutionOutcomeStatus.SUCCEEDED
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript((h["ws"] / "app/repositories/schema.sql").read_text(encoding="utf-8"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO Task (subject_id,title,due_date,priority,status,created_at,updated_at) "
            "VALUES (999,'x','2026-01-01','HIGH','PENDING','t','t')"
        )
    conn.close()


@pytest.mark.asyncio
async def test_03_task_002_fk_failure_and_correction(tmp_path: Path) -> None:
    sbx = DockerSandboxManager()
    sbx.execute_job = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            SandboxResult(sandbox_id="sbx-1", status=SandboxStatus.FAILED, exit_code=1, stdout="", stderr="AssertionError: PRAGMA foreign_keys == 0", duration_ms=10.0),
            SandboxResult(sandbox_id="sbx-2", status=SandboxStatus.SUCCESS, exit_code=0, stdout="1 passed", stderr="", duration_ms=10.0),
        ]
    )
    h = _make_harness(tmp_path, sandbox_mock=sbx)
    h["wi1"].status = WorkItemStatus.SUCCEEDED
    h["store"].save_work_item(h["wi1"])
    h["gw"].complete = AsyncMock(
        side_effect=[
            _proposal_resp(
                task_id="TASK-002",
                changes=[
                    {
                        "relative_path": "app/repositories/database.py",
                        "operation": "CREATE",
                        "new_content": "def get_connection(): return None\n",
                        "reason": "Initial",
                        "related_task_id": "TASK-002",
                        "related_requirement_ids": ["FR-002"],
                    }
                ],
                commands=[{"command_id": "c1", "executable": "pytest", "arguments": [], "working_directory": ".", "timeout_seconds": 60, "purpose": "test", "related_task_id": "TASK-002"}],
            ),
            _proposal_resp(
                task_id="TASK-002",
                changes=[
                    {
                        "relative_path": "app/repositories/database.py",
                        "operation": "UPDATE",
                        "expected_original_sha256": hashlib.sha256(b"def get_connection(): return None\n").hexdigest(),
                        "new_content": "import sqlite3\ndef get_connection():\n    c=sqlite3.connect(':memory:')\n    c.execute('PRAGMA foreign_keys = ON;')\n    return c\n",
                        "reason": "Fix FK pragma",
                        "related_task_id": "TASK-002",
                        "related_requirement_ids": ["FR-002"],
                    }
                ],
                commands=[{"command_id": "c2", "executable": "pytest", "arguments": [], "working_directory": ".", "timeout_seconds": 60, "purpose": "test", "related_task_id": "TASK-002"}],
            ),
        ]
    )
    out = await h["mgr"].execute_task(
        project=h["project"],
        run=h["run"],
        stage=h["stages"][3],
        item=h["wi2"],
        stage_items=[h["wi1"], h["wi2"]],
    )
    assert out.report.status == ExecutionOutcomeStatus.SUCCEEDED
    assert out.report.retry_count == 1
    assert "PRAGMA foreign_keys = ON" in (h["ws"] / "app/repositories/database.py").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_04_missing_or_corrupt_workspace_precheck_blocks_no_changes_needed(tmp_path: Path) -> None:
    h = _make_harness(tmp_path, sandbox_mock=_mock_sbx(0), max_correction_cycles=1)
    # Seed broken pyproject.toml (literal \\n bug!)
    broken_bytes = b'[project]\\nname = "planner"\\n'
    (h["ws"] / "pyproject.toml").write_bytes(broken_bytes)
    (h["ws"] / "app").mkdir(exist_ok=True)
    (h["ws"] / "app/config.py").write_text("x = 1\n", encoding="utf-8")

    fixed_toml = '[project]\nname = "planner"\nversion = "0.1.0"\n'
    h["gw"].complete = AsyncMock(
        side_effect=[
            # Attempt 0 wrongly claims no_changes_needed over corrupted pyproject.toml
            _proposal_resp(task_id="TASK-001", changes=[], no_changes=True),
            # Attempt 1 receives exact workspace_health_alert & SHA-256 and fixes pyproject.toml!
            _proposal_resp(
                task_id="TASK-001",
                changes=[
                    {
                        "relative_path": "pyproject.toml",
                        "operation": "UPDATE",
                        "expected_original_sha256": hashlib.sha256(broken_bytes).hexdigest(),
                        "new_content": fixed_toml,
                        "reason": "Repair escaped newlines in pyproject.toml",
                        "related_task_id": "TASK-001",
                        "related_requirement_ids": ["NFR-001"],
                    }
                ],
            ),
        ]
    )
    out = await h["mgr"].execute_task(
        project=h["project"],
        run=h["run"],
        stage=h["stages"][3],
        item=h["wi1"],
        stage_items=[h["wi1"], h["wi2"]],
    )
    assert out.report.status == ExecutionOutcomeStatus.SUCCEEDED
    assert out.report.retry_count == 1
    assert (h["ws"] / "pyproject.toml").read_text(encoding="utf-8") == fixed_toml


@pytest.mark.asyncio
async def test_05_escaped_newline_corruption_rejected_before_disk_write(tmp_path: Path) -> None:
    err = validate_file_content_integrity("pyproject.toml", '[project]\\nname = "planner"\\n')
    assert err is not None
    assert "literal" in err.lower()

    h = _make_harness(tmp_path, sandbox_mock=_mock_sbx(0), max_correction_cycles=1)
    h["gw"].complete = AsyncMock(
        side_effect=[
            _proposal_resp(
                task_id="TASK-001",
                changes=[
                    {
                        "relative_path": "pyproject.toml",
                        "operation": "CREATE",
                        "new_content": '[project]\\nname = "planner"\\n',
                        "reason": "Broken dump",
                        "related_task_id": "TASK-001",
                        "related_requirement_ids": ["NFR-001"],
                    }
                ],
            ),
            _proposal_resp(
                task_id="TASK-001",
                changes=[
                    {
                        "relative_path": "pyproject.toml",
                        "operation": "CREATE",
                        "new_content": '[project]\nname = "planner"\nversion = "0.1.0"\n',
                        "reason": "Fixed newlines",
                        "related_task_id": "TASK-001",
                        "related_requirement_ids": ["NFR-001"],
                    }
                ],
            ),
        ]
    )
    out = await h["mgr"].execute_task(
        project=h["project"],
        run=h["run"],
        stage=h["stages"][3],
        item=h["wi1"],
        stage_items=[h["wi1"], h["wi2"]],
    )
    assert out.report.status == ExecutionOutcomeStatus.SUCCEEDED
    assert "\n" in (h["ws"] / "pyproject.toml").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_06_changeset_validation_failure_sha_mismatch(tmp_path: Path) -> None:
    h = _make_harness(tmp_path, sandbox_mock=_mock_sbx(0), max_correction_cycles=0)
    (h["ws"] / "app").mkdir(exist_ok=True)
    (h["ws"] / "app/config.py").write_text("X = 1\n", encoding="utf-8")
    h["gw"].complete = AsyncMock(
        return_value=_proposal_resp(
            task_id="TASK-001",
            changes=[
                {
                    "relative_path": "app/config.py",
                    "operation": "UPDATE",
                    "expected_original_sha256": "0" * 64,
                    "new_content": "X = 2\n",
                    "reason": "Wrong hash",
                    "related_task_id": "TASK-001",
                    "related_requirement_ids": ["NFR-001"],
                }
            ],
        )
    )
    out = await h["mgr"].execute_task(
        project=h["project"],
        run=h["run"],
        stage=h["stages"][3],
        item=h["wi1"],
        stage_items=[h["wi1"], h["wi2"]],
    )
    assert out.report.status == ExecutionOutcomeStatus.FAILED
    assert (h["ws"] / "app/config.py").read_text(encoding="utf-8") == "X = 1\n"


@pytest.mark.asyncio
async def test_07_patch_rollback_on_command_failure(tmp_path: Path) -> None:
    h = _make_harness(tmp_path, sandbox_mock=_mock_sbx(1, stderr="ImportError"), max_correction_cycles=0)
    h["wi1"].status = WorkItemStatus.SUCCEEDED
    h["store"].save_work_item(h["wi1"])
    h["gw"].complete = AsyncMock(
        return_value=_proposal_resp(
            task_id="TASK-002",
            changes=[
                {
                    "relative_path": "app/repositories/database.py",
                    "operation": "CREATE",
                    "new_content": "def broken():\n    pass\n",
                    "reason": "Create",
                    "related_task_id": "TASK-002",
                    "related_requirement_ids": ["FR-002"],
                }
            ],
            commands=[{"command_id": "c1", "executable": "pytest", "arguments": [], "working_directory": ".", "timeout_seconds": 60, "purpose": "test", "related_task_id": "TASK-002"}],
        )
    )
    out = await h["mgr"].execute_task(
        project=h["project"],
        run=h["run"],
        stage=h["stages"][3],
        item=h["wi2"],
        stage_items=[h["wi1"], h["wi2"]],
    )
    assert out.report.status == ExecutionOutcomeStatus.FAILED
    assert not (h["ws"] / "app/repositories/database.py").exists()


@pytest.mark.asyncio
async def test_08_command_policy_120s_timeout_limit_enforcement(tmp_path: Path) -> None:
    h = _make_harness(tmp_path, sandbox_mock=_mock_sbx(0), max_correction_cycles=1)
    h["mgr"].command_policy = CommandPolicy(max_timeout_seconds=60)
    h["gw"].complete = AsyncMock(
        side_effect=[
            _proposal_resp(
                task_id="TASK-001",
                changes=[],
                no_changes=True,
                commands=[{"command_id": "c1", "executable": "ruff", "arguments": ["check", "."], "working_directory": ".", "timeout_seconds": 90, "purpose": "exceeds 60s policy", "related_task_id": "TASK-001"}],
            ),
            _proposal_resp(
                task_id="TASK-001",
                changes=[],
                no_changes=True,
                commands=[{"command_id": "c2", "executable": "ruff", "arguments": ["check", "."], "working_directory": ".", "timeout_seconds": 45, "purpose": "bounded", "related_task_id": "TASK-001"}],
            ),
        ]
    )
    out = await h["mgr"].execute_task(
        project=h["project"],
        run=h["run"],
        stage=h["stages"][3],
        item=h["wi1"],
        stage_items=[h["wi1"], h["wi2"]],
    )
    assert out.report.status == ExecutionOutcomeStatus.SUCCEEDED
    assert h["gw"].complete.call_count == 2
    assert out.report.commands_executed[0].command_id == "c2"
    assert CommandPolicy().max_timeout_seconds == 120


@pytest.mark.asyncio
async def test_09_sandbox_failure_triggers_bounded_correction_with_reports(tmp_path: Path) -> None:
    sbx = DockerSandboxManager()
    sbx.execute_job = AsyncMock(  # type: ignore[method-assign]
        return_value=SandboxResult(sandbox_id="sbx-err", status=SandboxStatus.FAILED, exit_code=4, stdout="", stderr="ERROR: pytest failed", duration_ms=15.0)
    )
    h = _make_harness(tmp_path, sandbox_mock=sbx, max_correction_cycles=1)
    h["gw"].complete = AsyncMock(
        side_effect=[
            _proposal_resp(
                task_id="TASK-001",
                changes=[{"relative_path": "app/config.py", "operation": "CREATE", "new_content": "X=1\n", "reason": "cfg", "related_task_id": "TASK-001", "related_requirement_ids": ["NFR-001"]}],
                commands=[{"command_id": "c1", "executable": "pytest", "arguments": [], "working_directory": ".", "timeout_seconds": 60, "purpose": "pytest", "related_task_id": "TASK-001"}],
            ),
            _proposal_resp(
                task_id="TASK-001",
                changes=[],
                no_changes=True,
                commands=[{"command_id": "c1", "executable": "pytest", "arguments": [], "working_directory": ".", "timeout_seconds": 60, "purpose": "pytest", "related_task_id": "TASK-001"}],
            ),
        ]
    )
    out = await h["mgr"].execute_task(
        project=h["project"],
        run=h["run"],
        stage=h["stages"][3],
        item=h["wi1"],
        stage_items=[h["wi1"], h["wi2"]],
    )
    assert out.report.status == ExecutionOutcomeStatus.FAILED
    assert out.validation_artifact is not None
    val_data = json.loads(out.validation_artifact.content)
    assert val_data["all_passed"] is False
    assert val_data["commands"][0]["exit_code"] == 4
    assert any("failed" in f.lower() or "exit_code" in f.lower() for f in val_data["failures"])


@pytest.mark.asyncio
async def test_10_partial_code_generation_rolled_back_on_cancellation(tmp_path: Path) -> None:
    sbx = DockerSandboxManager()

    async def _slow_cmd(*_args: Any, **_kwargs: Any) -> SandboxResult:
        await asyncio.sleep(5)
        return SandboxResult(sandbox_id="x", status=SandboxStatus.SUCCEEDED, exit_code=0, stdout="", stderr="", duration_ms=1.0)

    sbx.execute_job = _slow_cmd  # type: ignore[method-assign]
    h = _make_harness(tmp_path, sandbox_mock=sbx, max_correction_cycles=0)
    h["gw"].complete = AsyncMock(
        return_value=_proposal_resp(
            task_id="TASK-001",
            changes=[{"relative_path": "app/config.py", "operation": "CREATE", "new_content": "PARTIAL=1\n", "reason": "partial", "related_task_id": "TASK-001", "related_requirement_ids": ["NFR-001"]}],
            commands=[{"command_id": "c1", "executable": "pytest", "arguments": [], "working_directory": ".", "timeout_seconds": 60, "purpose": "test", "related_task_id": "TASK-001"}],
        )
    )
    task = asyncio.create_task(
        h["mgr"].execute_task(
            project=h["project"],
            run=h["run"],
            stage=h["stages"][3],
            item=h["wi1"],
            stage_items=[h["wi1"], h["wi2"]],
        )
    )
    for _ in range(50):
        await asyncio.sleep(0.02)
        if (h["ws"] / "app/config.py").exists():
            break
    assert (h["ws"] / "app/config.py").exists()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    # Snapshot MUST have rolled back partial file and DB row MUST be 'cancelled'
    assert not (h["ws"] / "app/config.py").exists()
    exec_rows = h["store"].get_agent_executions(h["run"].workflow_id)
    assert exec_rows[0]["status"] == "cancelled"
    assert exec_rows[0]["requested_provider"] == "groq"


# ── Provider routing (11–18) ─────────────────────────────────────────


def _mock_provider(resp_or_exc: Any) -> Any:
    from unittest.mock import MagicMock

    p = MagicMock()
    p.is_configured.return_value = True
    p.is_configured_for_model.return_value = True
    if isinstance(resp_or_exc, BaseException):
        p.complete = AsyncMock(side_effect=resp_or_exc)
    else:
        p.complete = AsyncMock(return_value=resp_or_exc)
    return p


@pytest.mark.asyncio
async def test_11_groq_primary_attempt_succeeds(tmp_path: Path) -> None:
    cfg = Settings(_env_file=None, groq_api_key="gsk-test-123456789012345", allow_cloud_inference=True, allow_cloud_code_context=True)
    gw = ModelGateway(cfg)
    gw._providers[ProviderName.GROQ] = _mock_provider(
        InferenceResponse(kind=ResponseKind.FINAL, text="ok", provider="groq", model="openai/gpt-oss-120b")
    )
    resp = await gw.complete(InferenceRequest(messages=[], allow_cloud_inference=True, allow_cloud_code_context=True, contains_code_context=False))
    assert resp.provider == "groq"
    assert resp.requested_provider == "groq"


@pytest.mark.asyncio
async def test_12_groq_429_respects_retry_after_and_falls_back_to_gemini() -> None:
    cfg = Settings(_env_file=None, groq_api_key="gsk-test-123456789012345", gemini_api_key="AIzaTestKey1234567890123", allow_cloud_inference=True, allow_cloud_code_context=True)
    gw = ModelGateway(cfg)
    gw._providers[ProviderName.GROQ] = _mock_provider(
        ProviderQuotaError("429 TPM", provider="groq", http_status=429, rate_limit={"retry-after": "0.01"})
    )
    gw._providers[ProviderName.GEMINI] = _mock_provider(
        InferenceResponse(kind=ResponseKind.FINAL, text="from-gemini", provider="gemini", model="gemini-3.8-flash")
    )
    resp = await gw.complete(InferenceRequest(messages=[], provider_order=["groq", "gemini"], allow_cloud_inference=True, allow_cloud_code_context=True))
    assert resp.provider == "gemini"
    assert resp.fallback_used is True


@pytest.mark.asyncio
async def test_13_gemini_429_falls_back_to_ollama() -> None:
    cfg = Settings(_env_file=None, gemini_api_key="AIzaTestKey1234567890123", allow_cloud_inference=True, allow_cloud_code_context=True)
    gw = ModelGateway(cfg)
    gw._providers[ProviderName.GEMINI] = _mock_provider(
        ProviderQuotaError("429 Quota", provider="gemini", http_status=429)
    )
    gw._providers[ProviderName.OLLAMA] = _mock_provider(
        InferenceResponse(kind=ResponseKind.FINAL, text="from-ollama", provider="ollama", model="qwen2.5-coder:7b")
    )
    resp = await gw.complete(InferenceRequest(messages=[], provider_order=["gemini", "ollama"], allow_cloud_inference=True, allow_cloud_code_context=True))
    assert resp.provider == "ollama"
    assert resp.fallback_used is True


def test_14_ollama_300s_timeout_respected() -> None:
    cfg = Settings(_env_file=None)
    assert cfg.get_provider_timeout("groq") == 180
    assert cfg.get_provider_timeout("gemini") == 180
    assert cfg.get_provider_timeout("ollama") == 300


@pytest.mark.asyncio
async def test_15_all_providers_exhausted_returns_structured_error() -> None:
    cfg = Settings(_env_file=None, groq_api_key="gsk-test-123456789012345", allow_cloud_inference=True, allow_cloud_code_context=True)
    gw = ModelGateway(cfg)
    for p_name in (ProviderName.GROQ, ProviderName.OLLAMA):
        gw._providers[p_name] = _mock_provider(
            ProviderTransientError(f"{p_name.value} timed out", provider=p_name.value, http_status=408)
        )
    with pytest.raises(ProviderUnavailableError, match="All providers exhausted"):
        await gw.complete(InferenceRequest(messages=[], provider_order=["groq", "ollama"], allow_cloud_inference=True))


@pytest.mark.asyncio
async def test_16_cancelled_request_populates_requested_provider_and_model(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)

    async def _hang(*_a: Any, **_k: Any) -> InferenceResponse:
        await asyncio.sleep(10)
        return _proposal_resp(task_id="TASK-001", changes=[])

    h["gw"].complete = _hang  # type: ignore[method-assign]
    t = asyncio.create_task(
        h["mgr"].execute_task(project=h["project"], run=h["run"], stage=h["stages"][3], item=h["wi1"], stage_items=[h["wi1"]])
    )
    await asyncio.sleep(0.05)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    rows = h["store"].get_agent_executions(h["run"].workflow_id)
    assert len(rows) == 1
    assert rows[0]["status"] == "cancelled"
    assert rows[0]["requested_provider"] == "groq"
    assert rows[0]["requested_model"]
    assert rows[0]["completed_at"] is not None


@pytest.mark.asyncio
async def test_17_sequential_worker_timeout_populates_explicit_reason_and_telemetry(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)

    async def _slow_exec(*_a: Any, **_k: Any) -> InferenceResponse:
        await asyncio.sleep(5)
        return _proposal_resp(task_id="TASK-001", changes=[])

    h["gw"].complete = _slow_exec  # type: ignore[method-assign]
    ctrl = ConcurrencyController(
        settings=h["settings"],
        store=h["store"],
        event_bus=h["bus"],
        developer_manager=h["mgr"],
        policy=ConcurrencyPolicy(task_completion_timeout_seconds=1.0),
    )
    outcome = await ctrl.execute_implementation_stage(
        project=h["project"],
        run=h["run"],
        stage=h["stages"][3],
        pause_requested=lambda _wf: False,
    )
    assert outcome.succeeded is False
    assert outcome.execution_mode == "sequential"
    assert outcome.failure_reason is not None and "timed out" in outcome.failure_reason.lower()
    rows = h["store"].get_agent_executions(h["run"].workflow_id)
    assert rows[0]["status"] == "cancelled"
    assert rows[0]["requested_provider"] == "groq"


def test_18_large_developer_context_remains_bounded(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)
    huge_arch = {
        "architecture_overview": {"summary": "Local FastAPI + SQLite layered study planner."},
        "system_components": [
            {"component_id": f"COMP-{i:03d}", "name": f"C{i}", "responsibility": "X" * 800}
            for i in range(1, 26)
        ],
    }
    ti = DeveloperTaskInput.model_validate(h["wi2"].input_payload)
    compact = _extract_task_relevant_artifact_context(
        artifact_type="architecture_specification",
        content=json.dumps(huge_arch),
        task_input=ti,
        max_chars=2400,
    )
    assert len(compact) <= 2400
    assert "COMP-004" in compact


# ── Execution lifecycle (19–25) ──────────────────────────────────────


@pytest.mark.asyncio
async def test_19_execution_starts_running_with_prepopulated_provider(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)
    seen_running: list[dict[str, Any]] = []

    async def _inspect_mid_flight(*_a: Any, **_k: Any) -> InferenceResponse:
        seen_running.extend(h["store"].get_agent_executions(h["run"].workflow_id))
        return _proposal_resp(task_id="TASK-001", changes=[], no_changes=True)

    h["gw"].complete = _inspect_mid_flight  # type: ignore[method-assign]
    await h["mgr"].execute_task(project=h["project"], run=h["run"], stage=h["stages"][3], item=h["wi1"], stage_items=[h["wi1"]])
    assert seen_running[0]["status"] == "running"
    assert seen_running[0]["requested_provider"] == "groq"
    assert seen_running[0]["requested_model"] is not None


@pytest.mark.asyncio
async def test_20_successful_completion_sets_terminal_status_and_timing(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)
    h["gw"].complete = AsyncMock(return_value=_proposal_resp(task_id="TASK-001", changes=[], no_changes=True))
    await h["mgr"].execute_task(project=h["project"], run=h["run"], stage=h["stages"][3], item=h["wi1"], stage_items=[h["wi1"]])
    rows = h["store"].get_agent_executions(h["run"].workflow_id)
    assert rows[0]["status"] == "succeeded"
    assert rows[0]["completed_at"] is not None
    assert rows[0]["duration_ms"] >= 0.0


@pytest.mark.asyncio
async def test_21_worker_timeout_does_not_leave_orphaned_running_execution(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)

    async def _sleep(*_a: Any, **_k: Any) -> InferenceResponse:
        await asyncio.sleep(5)
        return _proposal_resp(task_id="TASK-001", changes=[])

    h["gw"].complete = _sleep  # type: ignore[method-assign]
    ctrl = ConcurrencyController(
        settings=h["settings"],
        store=h["store"],
        event_bus=h["bus"],
        developer_manager=h["mgr"],
        policy=ConcurrencyPolicy(task_completion_timeout_seconds=1.0),
    )
    await ctrl.execute_implementation_stage(project=h["project"], run=h["run"], stage=h["stages"][3], pause_requested=lambda _w: False)
    rows = h["store"].get_agent_executions(h["run"].workflow_id)
    assert all(r["status"] != "running" for r in rows)


@pytest.mark.asyncio
async def test_22_worker_cancellation_sets_cancelled_and_emits_sequential_event(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)
    cancel_evt = asyncio.Event()

    async def _sleep_cancel(*_a: Any, **_k: Any) -> InferenceResponse:
        await asyncio.sleep(5)
        return _proposal_resp(task_id="TASK-001", changes=[])

    h["gw"].complete = _sleep_cancel  # type: ignore[method-assign]
    ctrl = ConcurrencyController(
        settings=h["settings"],
        store=h["store"],
        event_bus=h["bus"],
        developer_manager=h["mgr"],
        policy=ConcurrencyPolicy(task_completion_timeout_seconds=1.0),
    )
    await ctrl.execute_implementation_stage(
        project=h["project"], run=h["run"], stage=h["stages"][3], pause_requested=lambda _w: False, cancellation_event=cancel_evt
    )
    events = [e.event_type for e in h["store"].get_workflow_events(h["run"].workflow_id)]
    assert "sequential.worker_cancelled" in events


@pytest.mark.asyncio
async def test_23_sequential_mode_never_labels_failure_as_parallel(tmp_path: Path) -> None:
    h = _make_harness(tmp_path, sandbox_mock=_mock_sbx(1), max_correction_cycles=0)
    h["gw"].complete = AsyncMock(
        return_value=_proposal_resp(
            task_id="TASK-001",
            changes=[],
            no_changes=True,
            commands=[{"command_id": "c1", "executable": "pytest", "arguments": [], "working_directory": ".", "timeout_seconds": 60, "purpose": "test", "related_task_id": "TASK-001"}],
        )
    )
    ctrl = ConcurrencyController(
        settings=h["settings"],
        store=h["store"],
        event_bus=h["bus"],
        developer_manager=h["mgr"],
    )
    outcome = await ctrl.execute_implementation_stage(project=h["project"], run=h["run"], stage=h["stages"][3], pause_requested=lambda _w: False)
    assert outcome.succeeded is False
    assert outcome.execution_mode == "sequential"
    assert "parallel implementation failed" not in (outcome.failure_reason or "").lower()


def test_24_orphaned_running_execution_reconciled_deterministically(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)
    # Simulate crash-era orphaned running execution on failed stage
    h["stages"][3].status = StageStatus.FAILED
    h["stages"][3].completed_at = datetime.now(UTC)
    h["store"].update_stage(h["stages"][3])
    h["run"].status = WorkflowStatus.FAILED
    h["store"].update_workflow_run(h["run"])
    h["store"].record_agent_execution(
        execution_id="exec-orphan-1",
        workflow_id=h["run"].workflow_id,
        stage_id="implementation",
        work_item_id="wi-task-002",
        agent_id=DEVELOPER_AGENT_ID,
        status="running",
        started_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    svc = ConcurrencyRecoveryService(store=h["store"], artifact_store=h["art_store"], event_bus=h["bus"])
    reconciled = svc.reconcile_orphaned_executions(h["run"].workflow_id, default_provider="groq", default_model="openai/gpt-oss-120b")
    assert reconciled == ["exec-orphan-1"]
    rows = h["store"].get_agent_executions(h["run"].workflow_id)
    assert rows[0]["status"] in {"failed", "cancelled"}
    assert rows[0]["completed_at"] is not None
    assert rows[0]["requested_provider"] == "groq"


@pytest.mark.asyncio
async def test_25_stale_worker_blocked_by_lease_fencing(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)
    h["store"].acquire_execution_lease_tx(
        lease_id="lease-fence",
        workflow_id=h["run"].workflow_id,
        project_id=h["project"].project_id,
        work_item_id="wi-task-001",
        execution_id="exec-1",
        worker_id="w1",
        agent_id=DEVELOPER_AGENT_ID,
        acquired_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(minutes=2),
        max_global=4,
        max_per_workflow=2,
        max_per_project=2,
    )
    h["store"].release_execution_lease_tx(
        lease_id="lease-fence",
        expected_generation=1,
        final_status=LeaseStatus.REVOKED.value,
    )
    h["gw"].complete = AsyncMock(
        return_value=_proposal_resp(
            task_id="TASK-001",
            changes=[{"relative_path": "app/config.py", "operation": "CREATE", "new_content": "X=1\n", "reason": "stale", "related_task_id": "TASK-001", "related_requirement_ids": ["NFR-001"]}],
        )
    )
    out = await h["mgr"].execute_task(
        project=h["project"],
        run=h["run"],
        stage=h["stages"][3],
        item=h["wi1"],
        stage_items=[h["wi1"]],
        lease_id="lease-fence",
        lease_generation=1,
    )
    assert out.report.status == ExecutionOutcomeStatus.FAILED
    assert out.requires_human_attention is True
    assert not (h["ws"] / "app/config.py").exists()


# ── Artefacts (26–31) ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_26_valid_changeset_persisted_with_execution_metadata(tmp_path: Path) -> None:
    h = _make_harness(tmp_path, sandbox_mock=_mock_sbx(0))
    h["gw"].complete = AsyncMock(
        return_value=_proposal_resp(
            task_id="TASK-001",
            changes=[{"relative_path": "app/config.py", "operation": "CREATE", "new_content": "X=1\n", "reason": "cfg", "related_task_id": "TASK-001", "related_requirement_ids": ["NFR-001"]}],
        )
    )
    out = await h["mgr"].execute_task(project=h["project"], run=h["run"], stage=h["stages"][3], item=h["wi1"], stage_items=[h["wi1"]])
    assert out.changeset_artifact is not None
    assert out.changeset_artifact.validation_status == "valid"
    assert out.changeset_artifact.metadata["execution_id"] == out.report.execution_id


@pytest.mark.asyncio
async def test_27_invalid_changeset_preserves_prior_valid_version(tmp_path: Path) -> None:
    h = _make_harness(tmp_path, sandbox_mock=_mock_sbx(1), max_correction_cycles=1)
    h["gw"].complete = AsyncMock(
        side_effect=[
            _proposal_resp(
                task_id="TASK-001",
                changes=[{"relative_path": "app/config.py", "operation": "CREATE", "new_content": "X=1\n", "reason": "v1", "related_task_id": "TASK-001", "related_requirement_ids": ["NFR-001"]}],
                commands=[{"command_id": "c1", "executable": "pytest", "arguments": [], "working_directory": ".", "timeout_seconds": 60, "purpose": "test", "related_task_id": "TASK-001"}],
            ),
            _proposal_resp(
                task_id="TASK-001",
                changes=[{"relative_path": "app/config.py", "operation": "UPDATE", "expected_original_sha256": "0" * 64, "new_content": "X=2\n", "reason": "bad v2", "related_task_id": "TASK-001", "related_requirement_ids": ["NFR-001"]}],
            ),
        ]
    )
    out = await h["mgr"].execute_task(project=h["project"], run=h["run"], stage=h["stages"][3], item=h["wi1"], stage_items=[h["wi1"]])
    assert out.report.status == ExecutionOutcomeStatus.FAILED
    v1 = h["art_store"].get_artifact(out.changeset_artifact.artifact_id, version=1)
    v2 = h["art_store"].get_artifact(out.changeset_artifact.artifact_id, version=2)
    assert v1 is not None and v1.validation_status == "valid"
    assert v2 is not None and v2.validation_status == "rejected"


@pytest.mark.asyncio
async def test_28_failed_execution_produces_diagnostic_report(tmp_path: Path) -> None:
    h = _make_harness(tmp_path, sandbox_mock=_mock_sbx(1), max_correction_cycles=0)
    h["gw"].complete = AsyncMock(
        return_value=_proposal_resp(
            task_id="TASK-001",
            changes=[],
            no_changes=True,
            commands=[{"command_id": "c1", "executable": "pytest", "arguments": [], "working_directory": ".", "timeout_seconds": 60, "purpose": "test", "related_task_id": "TASK-001"}],
        )
    )
    out = await h["mgr"].execute_task(project=h["project"], run=h["run"], stage=h["stages"][3], item=h["wi1"], stage_items=[h["wi1"]])
    assert out.report.status == ExecutionOutcomeStatus.FAILED
    assert out.report_artifact is not None
    assert json.loads(out.report_artifact.content)["status"] == "FAILED"


@pytest.mark.asyncio
async def test_29_superseded_retry_artefacts_flagged_in_ui_adapter(tmp_path: Path) -> None:
    h = _make_harness(tmp_path, sandbox_mock=_mock_sbx(1), max_correction_cycles=0)
    h["gw"].complete = AsyncMock(
        return_value=_proposal_resp(
            task_id="TASK-001",
            changes=[{"relative_path": "app/config.py", "operation": "CREATE", "new_content": "X=1\n", "reason": "attempt1", "related_task_id": "TASK-001", "related_requirement_ids": ["NFR-001"]}],
            commands=[{"command_id": "c1", "executable": "pytest", "arguments": [], "working_directory": ".", "timeout_seconds": 60, "purpose": "test", "related_task_id": "TASK-001"}],
        )
    )
    out1 = await h["mgr"].execute_task(project=h["project"], run=h["run"], stage=h["stages"][3], item=h["wi1"], stage_items=[h["wi1"]])
    h["mgr"]._sandbox_runner_factory = lambda p, g: SandboxRunner(p, g, sandbox_manager=_mock_sbx(0))
    h["gw"].complete = AsyncMock(
        return_value=_proposal_resp(
            task_id="TASK-001",
            changes=[{"relative_path": "app/config.py", "operation": "CREATE", "new_content": "X=1\n", "reason": "attempt2", "related_task_id": "TASK-001", "related_requirement_ids": ["NFR-001"]}],
        )
    )
    out2 = await h["mgr"].execute_task(project=h["project"], run=h["run"], stage=h["stages"][3], item=h["wi1"], stage_items=[h["wi1"]])
    assert out1.changeset_artifact is not None and out2.changeset_artifact is not None
    svc = StudioWorkbenchService(workspace_root=h["ws"], settings=h["settings"])
    detail = svc.get_workflow_detail(h["run"].workflow_id)
    by_id = {a["artifact_id"]: a for a in detail["artifacts"]}
    assert by_id[out1.changeset_artifact.artifact_id]["is_superseded"] is True
    assert by_id[out2.changeset_artifact.artifact_id]["is_superseded"] is False


def test_30_stage_4_retry_preserves_approved_stages_1_to_3(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)
    h["stages"][3].status = StageStatus.FAILED
    h["store"].update_stage(h["stages"][3])
    h["run"].status = WorkflowStatus.FAILED
    h["store"].update_workflow_run(h["run"])
    h["wi1"].status = WorkItemStatus.SUCCEEDED
    h["store"].save_work_item(h["wi1"])
    h["wi2"].status = WorkItemStatus.FAILED
    h["store"].save_work_item(h["wi2"])

    scheduler = AgentScheduler(h["reg"], h["store"], h["bus"], h["settings"])
    engine = WorkflowEngine(settings=h["settings"], store=h["store"], artifact_store=h["art_store"], event_bus=h["bus"], approval_manager=h["approvals"], scheduler=scheduler)
    engine.retry_failed_stage(h["run"].workflow_id, "implementation")
    for aid in ("art-req-1", "art-arch-1", "art-plan-1"):
        env = h["art_store"].get_artifact(aid)
        assert env is not None and env.approval_status == "approved"


def test_31_artefact_integrity_checksum_verified_and_tamper_detected(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)
    verified = h["art_store"].get_artifact("art-plan-1", verify_integrity=True)
    assert verified is not None
    with h["store"].transaction() as conn:
        conn.execute("UPDATE artifact_versions SET content='{}' WHERE artifact_id='art-plan-1'")
    with pytest.raises(ArtifactValidationError):
        h["art_store"].get_artifact("art-plan-1", verify_integrity=True)


# ── Workflow recovery (32–37) ────────────────────────────────────────


def test_32_retry_eligibility_distinguishes_auto_exhausted_vs_manual_available(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)
    h["stages"][3].status = StageStatus.FAILED
    h["stages"][3].retry_count = 3
    h["stages"][3].manual_retry_count = 1
    h["store"].update_stage(h["stages"][3])
    h["run"].status = WorkflowStatus.FAILED
    h["store"].update_workflow_run(h["run"])

    scheduler = AgentScheduler(h["reg"], h["store"], h["bus"], h["settings"])
    engine = WorkflowEngine(settings=h["settings"], store=h["store"], artifact_store=h["art_store"], event_bus=h["bus"], approval_manager=h["approvals"], scheduler=scheduler)
    info = engine.inspect_retry_eligibility(h["run"].workflow_id, "implementation")
    assert info["automatic_retry_available"] is False
    assert info["manual_recovery_available"] is True
    assert info["manual_retries_used"] == 1


def test_33_manual_recovery_increments_manual_counter_preserving_history(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)
    h["stages"][3].status = StageStatus.FAILED
    h["stages"][3].retry_count = 3
    h["stages"][3].manual_retry_count = 1
    h["store"].update_stage(h["stages"][3])
    h["run"].status = WorkflowStatus.FAILED
    h["store"].update_workflow_run(h["run"])
    h["wi2"].status = WorkItemStatus.FAILED
    h["store"].save_work_item(h["wi2"])

    scheduler = AgentScheduler(h["reg"], h["store"], h["bus"], h["settings"])
    engine = WorkflowEngine(settings=h["settings"], store=h["store"], artifact_store=h["art_store"], event_bus=h["bus"], approval_manager=h["approvals"], scheduler=scheduler)
    updated_run, updated_stage = engine.retry_failed_stage(h["run"].workflow_id, "implementation", manual_recovery=True, confirmed=True)
    assert updated_stage.retry_count == 3
    assert updated_stage.manual_retry_count == 2
    assert updated_run.metadata["last_recovery_mode"] == "manual_recovery"
    assert updated_run.metadata["last_recovery_attempt_id"].startswith("mrec-")


def test_34_task_001_succeeded_preserved_while_task_002_becomes_ready(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)
    h["stages"][3].status = StageStatus.FAILED
    h["store"].update_stage(h["stages"][3])
    h["run"].status = WorkflowStatus.FAILED
    h["store"].update_workflow_run(h["run"])
    h["wi1"].status = WorkItemStatus.SUCCEEDED
    h["store"].save_work_item(h["wi1"])
    h["wi2"].status = WorkItemStatus.CANCELLED
    h["store"].save_work_item(h["wi2"])

    scheduler = AgentScheduler(h["reg"], h["store"], h["bus"], h["settings"])
    engine = WorkflowEngine(settings=h["settings"], store=h["store"], artifact_store=h["art_store"], event_bus=h["bus"], approval_manager=h["approvals"], scheduler=scheduler)
    engine.retry_failed_stage(h["run"].workflow_id, "implementation", manual_recovery=True, confirmed=True)
    items = {wi.work_item_id: wi for wi in h["store"].get_work_items(h["run"].workflow_id, "implementation")}
    assert items["wi-task-001"].status == WorkItemStatus.SUCCEEDED
    assert items["wi-task-002"].status == WorkItemStatus.READY


def test_35_downstream_blocked_stages_unblock_on_recovery(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)
    h["stages"][3].status = StageStatus.FAILED
    h["store"].update_stage(h["stages"][3])
    h["stages"][4].status = StageStatus.BLOCKED
    h["store"].update_stage(h["stages"][4])
    h["run"].status = WorkflowStatus.FAILED
    h["store"].update_workflow_run(h["run"])

    scheduler = AgentScheduler(h["reg"], h["store"], h["bus"], h["settings"])
    engine = WorkflowEngine(settings=h["settings"], store=h["store"], artifact_store=h["art_store"], event_bus=h["bus"], approval_manager=h["approvals"], scheduler=scheduler)
    engine.retry_failed_stage(h["run"].workflow_id, "implementation")
    cr = next(s for s in h["store"].get_stages(h["run"].workflow_id) if s.stage_id == "code_review")
    assert cr.status == StageStatus.PENDING


def test_36_exhausted_auto_and_manual_budgets_raise_error(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)
    h["stages"][3].status = StageStatus.FAILED
    h["stages"][3].retry_count = 3
    h["stages"][3].manual_retry_count = 5
    h["store"].update_stage(h["stages"][3])
    h["run"].status = WorkflowStatus.FAILED
    h["store"].update_workflow_run(h["run"])

    scheduler = AgentScheduler(h["reg"], h["store"], h["bus"], h["settings"])
    engine = WorkflowEngine(settings=h["settings"], store=h["store"], artifact_store=h["art_store"], event_bus=h["bus"], approval_manager=h["approvals"], scheduler=scheduler)
    with pytest.raises(RetryBudgetExhaustedError):
        engine.retry_failed_stage(h["run"].workflow_id, "implementation", manual_recovery=True, confirmed=True)


def test_37_recovery_preserves_all_historical_executions_and_counters(tmp_path: Path) -> None:
    h = _make_harness(tmp_path)
    h["store"].record_agent_execution(
        execution_id="exec-hist-fail",
        workflow_id=h["run"].workflow_id,
        stage_id="implementation",
        work_item_id="wi-task-002",
        agent_id=DEVELOPER_AGENT_ID,
        status="failed",
        started_at=datetime.now(UTC) - timedelta(minutes=5),
        completed_at=datetime.now(UTC) - timedelta(minutes=2),
        requested_provider="groq",
        requested_model="qwen/qwen3.8-27b",
    )
    h["stages"][3].status = StageStatus.FAILED
    h["stages"][3].retry_count = 3
    h["stages"][3].manual_retry_count = 1
    h["store"].update_stage(h["stages"][3])
    h["run"].status = WorkflowStatus.FAILED
    h["store"].update_workflow_run(h["run"])
    h["wi2"].status = WorkItemStatus.FAILED
    h["store"].save_work_item(h["wi2"])

    scheduler = AgentScheduler(h["reg"], h["store"], h["bus"], h["settings"])
    engine = WorkflowEngine(settings=h["settings"], store=h["store"], artifact_store=h["art_store"], event_bus=h["bus"], approval_manager=h["approvals"], scheduler=scheduler)
    engine.retry_failed_stage(h["run"].workflow_id, "implementation", manual_recovery=True, confirmed=True)
    hist = h["store"].get_agent_executions(h["run"].workflow_id)
    assert any(r["execution_id"] == "exec-hist-fail" for r in hist)
    st = next(s for s in h["store"].get_stages(h["run"].workflow_id) if s.stage_id == "implementation")
    assert st.retry_count == 3
    assert st.manual_retry_count == 2
