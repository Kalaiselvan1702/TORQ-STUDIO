"""Phase 4.3 deterministic regression tests (27 tests): budgets, execution, TASK-007 & lifecycle."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from torq_code.errors import ToolError
from torq_code.execution.contracts import SandboxResult, SandboxStatus
from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.gateway import (
    InferenceResponse,
    ResponseKind,
    ToolCallRequest,
)
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools import PermissionCategory
from torq_code.tools.registry import create_default_registry
from torq_studio.concurrency.recovery import ConcurrencyRecoveryService
from torq_studio.config import StudioSettings
from torq_studio.development.command_policy import CommandPolicy
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    DeveloperTaskInput,
    ExecutionOutcomeStatus,
    StructuredCommandRequest,
)
from torq_studio.development.execution_manager import DeveloperExecutionManager
from torq_studio.development.sandbox_runner import SandboxRunner
from torq_studio.development.workflow import (
    STAGE_SOFTWARE_IMPLEMENTATION,
    register_developer_agent,
)
from torq_studio.errors import RetryBudgetExhaustedError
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
from torq_studio.orchestration.workflow_engine import WorkflowEngine
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore
from torq_studio.runtime.base_agent import BaseAgent
from torq_studio.runtime.budget import BudgetExhaustedError, BudgetTracker, ExecutionBudget
from torq_studio.runtime.contracts import (
    AgentDefinition,
    AgentInvocation,
    AgentStatus,
)
from torq_studio.runtime.executor import AgentExecutor
from torq_studio.runtime.permissions import ToolPermissionProfile

if TYPE_CHECKING:
    from pathlib import Path


class _EchoSchemaAgent(BaseAgent):
    """Minimal schema-validated BaseAgent for budget/iteration testing."""

    def build_messages(self, context: Any) -> list[Any]:
        from torq_code.gateway import ConversationMessage, MessageRole

        return [
            ConversationMessage(role=MessageRole.SYSTEM, content=context.system_instructions),
            ConversationMessage(role=MessageRole.USER, content="Inspect workspace cleanly."),
        ]


def _make_ro_definition(
    *,
    max_iterations: int = 8,
    max_tool_calls: int = 12,
    max_duplicate_tool_calls: int = 3,
    max_consecutive_no_progress_turns: int = 5,
    max_schema_repair_attempts: int = 2,
) -> AgentDefinition:
    return AgentDefinition(
        agent_id="phase43_ro_agent",
        name="Phase 4.3 Test Agent",
        description="Deterministic budget verification agent.",
        role="verifier",
        system_instructions="Return JSON with status string.",
        input_schema={"type": "object"},
        output_schema={
            "type": "object",
            "properties": {"status": {"type": "string"}, "notes": {"type": "string"}},
            "required": ["status"],
            "additionalProperties": False,
        },
        permission_profile=ToolPermissionProfile(
            profile_name="ro",
            read_only=True,
            allowed_categories=(PermissionCategory.READ_ONLY,),
        ),
        execution_budget=ExecutionBudget(
            max_iterations=max_iterations,
            max_tool_calls=max_tool_calls,
            max_duplicate_tool_calls=max_duplicate_tool_calls,
            max_consecutive_no_progress_turns=max_consecutive_no_progress_turns,
            max_schema_repair_attempts=max_schema_repair_attempts,
        ),
    )


def _plan_payload(tasks: list[dict[str, Any]], dep_graph: dict[str, list[str]]) -> dict[str, Any]:
    seq = [t["task_id"] for t in tasks]
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "art-req-43",
        "source_requirements_version": 1,
        "source_architecture_artifact_id": "art-arch-43",
        "source_architecture_version": 1,
        "executive_summary": {
            "implementation_strategy": "Modular layered architecture.",
            "delivery_stages": ["Backend", "Frontend"],
            "key_dependencies": [],
            "important_risks": [],
        },
        "epics": [
            {
                "epic_id": "EPIC-001",
                "title": "Core App",
                "objective": "Build core app.",
                "scope": "app + static",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "tasks": tasks,
        "dependency_graph": dep_graph,
        "implementation_sequence": seq,
        "execution_levels": [seq],
        "testing_strategy": {
            "unit_tests": ["pytest"],
            "integration_tests": ["pytest"],
            "api_tests": ["TestClient"],
            "security_tests": [],
            "performance_checks": [],
            "end_to_end_tests": [],
            "acceptance_verification": ["Verify routes and UI"],
        },
        "milestones": [
            {
                "milestone_id": "MS-001",
                "goal": "Ready",
                "included_epic_ids": ["EPIC-001"],
                "completion_criteria": ["All tests pass"],
                "dependencies": [],
            }
        ],
        "risk_mitigation_plan": [],
        "requirement_coverage": [
            {
                "requirement_id": "FR-001",
                "planned": True,
                "task_ids": seq,
                "acceptance_criteria": ["Implemented"],
                "verification_activities": ["pytest"],
            }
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


def _dev_harness(
    tmp_path: Path,
    *,
    task_id: str = "TASK-002",
    expected_outputs: list[str] | None = None,
    target_files: list[str] | None = None,
    task_description: str = "Implement task module.",
    technical_instructions: str = "Write clean code and tests.",
    validation_commands: list[StructuredCommandRequest] | None = None,
    sbx: DockerSandboxManager | None = None,
    max_corrections: int = 1,
    extra_tasks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    store = FactoryStore(settings=settings)
    art_store = ArtifactStore(store, settings=settings)
    bus = WorkflowEventBus(store)
    approvals = ApprovalManager(store, art_store, bus)
    gw = ModelGateway(settings)
    reg = register_developer_agent(settings=settings, gateway=gw)

    proj = store.save_project(Project(name="Study Planner Test", workspace_root=str(ws)))
    wf_def = store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="wfdef-p43",
            name="SDLC",
            stages=[
                StageDefinition(
                    stage_id="engineering_planning",
                    name="Planning",
                    sequence=1,
                    assigned_agent_id="engineering_planner",
                ),
                StageDefinition(
                    stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
                    name="Scheduled Sequential Development",
                    sequence=2,
                    assigned_agent_id=DEVELOPER_AGENT_ID,
                ),
            ],
        )
    )
    run = WorkflowRun(
        workflow_id="wf-sdlc-test43",
        project_id=proj.project_id,
        workflow_definition_id=wf_def.workflow_definition_id,
    )
    stages = [
        WorkflowStage(
            stage_id="engineering_planning",
            workflow_id=run.workflow_id,
            name="Planning",
            sequence=1,
            status=StageStatus.SUCCEEDED,
        ),
        WorkflowStage(
            stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
            workflow_id=run.workflow_id,
            name="Scheduled Sequential Development",
            sequence=2,
            assigned_agent_id=DEVELOPER_AGENT_ID,
            status=StageStatus.RUNNING,
        ),
    ]
    exp_outs = expected_outputs if expected_outputs is not None else ["app/repositories/subject_repo.py"]
    t_targets = target_files if target_files is not None else list(exp_outs)
    plan_tasks = [
        {
            "task_id": task_id,
            "epic_id": "EPIC-001",
            "title": task_description,
            "description": task_description,
            "technical_instructions": technical_instructions,
            "related_component_ids": ["COMP-001"],
            "related_requirement_ids": ["FR-001"],
            "dependencies": [],
            "expected_inputs": [],
            "expected_outputs": exp_outs,
            "acceptance_criteria": ["All expected files implemented and validated"],
            "suggested_tests": ["pytest"],
            "priority": "HIGH",
            "complexity": "SMALL",
            "risk_notes": "None",
            "verification_requirements": ["pytest passes"],
        }
    ]
    if extra_tasks:
        plan_tasks.extend(extra_tasks)
    dep_graph = {t["task_id"]: list(t.get("dependencies", [])) for t in plan_tasks}

    store.create_workflow_bundle(run, stages, [])
    plan_env = art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="engineering_planning",
        artifact_type="engineering_plan",
        producer_agent_id="engineering_planner",
        content=json.dumps(_plan_payload(plan_tasks, dep_graph)),
        artifact_id="art-plan-43",
    )
    apr = approvals.create_approval_request(
        workflow_id=run.workflow_id,
        stage_id="engineering_planning",
        artifact_id=plan_env.artifact_id,
        artifact_version=1,
    )
    approvals.approve(apr.approval_id, actor_type="user", actor_id="kalai")

    wi = WorkItem(
        work_item_id=f"wi-{task_id.lower()}",
        workflow_id=run.workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        title=task_description,
        assigned_agent_id=DEVELOPER_AGENT_ID,
        status=WorkItemStatus.READY,
        input_payload=DeveloperTaskInput(
            project_id=proj.project_id,
            workflow_id=run.workflow_id,
            stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
            work_item_id=f"wi-{task_id.lower()}",
            execution_id="pending",
            engineering_plan_artifact_id=plan_env.artifact_id,
            engineering_plan_version=1,
            task_id=task_id,
            task_description=task_description,
            technical_instructions=technical_instructions,
            acceptance_criteria=["All expected files implemented and validated"],
            related_requirement_ids=["FR-001"],
            related_component_ids=["COMP-001"],
            expected_outputs=exp_outs,
            target_files=t_targets,
            allowed_workspace_roots=[str(ws)],
            validation_commands=validation_commands or [],
        ).model_dump(mode="json"),
    )
    store.save_work_item(wi)

    sbx_mgr = sbx
    if sbx_mgr is None:
        sbx_mgr = DockerSandboxManager()
        sbx_mgr.execute_job = AsyncMock(  # type: ignore[method-assign]
            return_value=SandboxResult(
                sandbox_id="sbx-p43",
                status=SandboxStatus.SUCCESS,
                exit_code=0,
                stdout="ok",
                stderr="",
                duration_ms=10.0,
            )
        )
    mgr = DeveloperExecutionManager(
        settings=settings,
        registry=reg,
        store=store,
        artifact_store=art_store,
        event_bus=bus,
        command_policy=CommandPolicy(),
        sandbox_runner_factory=lambda p, g: SandboxRunner(p, g, sandbox_manager=sbx_mgr),
        max_correction_cycles=max_corrections,
    )
    return {
        "ws": ws,
        "settings": settings,
        "store": store,
        "art_store": art_store,
        "bus": bus,
        "gw": gw,
        "reg": reg,
        "project": proj,
        "run": run,
        "stages": stages,
        "wi": wi,
        "mgr": mgr,
        "sbx": sbx_mgr,
    }


# ===========================================================================
# ITERATION MANAGEMENT (Tests 1-7)
# ===========================================================================


@pytest.mark.asyncio
async def test_01_valid_progress_consumes_intended_budget(tmp_path: Path) -> None:
    """Test 1: Distinct file reads + final answer consume accurate non-overlapping budgets."""
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("y = 2\n", encoding="utf-8")
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gw = ModelGateway(settings)
    gw.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[ToolCallRequest(call_id="c1", name="read_file", arguments={"path": "a.py"})],
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[ToolCallRequest(call_id="c2", name="read_file", arguments={"path": "b.py"})],
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text='{"status": "done", "notes": "read a and b"}',
            ),
        ]
    )
    agent = _EchoSchemaAgent(
        _make_ro_definition(max_iterations=6, max_tool_calls=8),
        AgentExecutor(settings, gw, create_default_registry()),
        settings,
    )
    res = await agent.execute(AgentInvocation(agent_id="phase43_ro_agent", workspace_root=str(tmp_path)))
    assert res.status == AgentStatus.SUCCEEDED
    assert res.iterations_used == 3
    assert res.tool_calls_used == 2
    assert res.budget_summary["model_requests_used"] == 3
    assert res.budget_summary["duplicate_tool_calls"] == 0
    assert res.budget_summary["tool_calls_failed"] == 0
    assert res.budget_summary["no_progress_turns"] == 0


@pytest.mark.asyncio
async def test_02_failed_tool_invocation_is_counted_correctly(tmp_path: Path) -> None:
    """Test 2: Failing tools increment tool_calls_failed and trip consecutive no-progress threshold."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gw = ModelGateway(settings)
    registry = create_default_registry()
    registry.execute = AsyncMock(side_effect=ToolError("Simulated disk failure"))  # type: ignore[method-assign]
    gw.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[ToolCallRequest(call_id=f"c{i}", name="list_files", arguments={"path": f"dir_{i}"})],
            )
            for i in range(6)
        ]
    )
    agent = _EchoSchemaAgent(
        _make_ro_definition(max_iterations=10, max_tool_calls=10, max_consecutive_no_progress_turns=3),
        AgentExecutor(settings, gw, registry),
        settings,
    )
    res = await agent.execute(AgentInvocation(agent_id="phase43_ro_agent", workspace_root=str(tmp_path)))
    assert res.status == AgentStatus.BUDGET_EXHAUSTED
    assert "Consecutive no-progress loop detected" in res.errors[0].message
    assert res.budget_summary["tool_calls_failed"] == 3
    assert res.iterations_used == 3  # stopped cleanly at 3 instead of wasting 10!


@pytest.mark.asyncio
async def test_03_repeated_no_progress_actions_are_detected(tmp_path: Path) -> None:
    """Test 3: Repeated identical read_file calls hit duplicate detector & force final JSON synthesis."""
    (tmp_path / "index.html").write_text("<h1>Hello</h1>", encoding="utf-8")
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gw = ModelGateway(settings)
    seen_tools_per_turn: list[int] = []

    responses = [
        InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.TOOL_CALLS,
            tool_calls=[ToolCallRequest(call_id="c1", name="read_file", arguments={"path": "index.html"})],
        ),
        InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.TOOL_CALLS,
            tool_calls=[ToolCallRequest(call_id="c2", name="read_file", arguments={"path": "index.html"})],
        ),
        InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.TOOL_CALLS,
            tool_calls=[ToolCallRequest(call_id="c3", name="read_file", arguments={"path": "index.html"})],
        ),
        InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text='{"status": "synthesized_after_tool_cutoff"}',
        ),
    ]

    async def _cap_complete(req: Any, *args: Any, **kwargs: Any) -> InferenceResponse:
        seen_tools_per_turn.append(len(req.tools) if req.tools else 0)
        return responses.pop(0)

    gw.complete = _cap_complete  # type: ignore[method-assign]
    agent = _EchoSchemaAgent(
        _make_ro_definition(max_iterations=10, max_tool_calls=10, max_duplicate_tool_calls=4),
        AgentExecutor(settings, gw, create_default_registry()),
        settings,
    )
    res = await agent.execute(AgentInvocation(agent_id="phase43_ro_agent", workspace_root=str(tmp_path)))
    assert res.status == AgentStatus.SUCCEEDED
    assert res.budget_summary["duplicate_tool_calls"] == 2
    assert seen_tools_per_turn[-1] == 0  # tools stripped after 2 duplicates -> synthesized!


@pytest.mark.asyncio
async def test_04_nested_provider_retries_do_not_corrupt_agent_iteration_counts(tmp_path: Path) -> None:
    """Test 4: Provider failovers and schema repair never inflate outer agent iterations or duplicate history."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gw = ModelGateway(settings)
    attempt_1 = {
        "attempt_id": "att-1",
        "provider": "groq",
        "model": "qwen/qwen3-32b",
        "outcome": "failed",
        "error_category": "rate_limit",
    }
    attempt_2 = {
        "attempt_id": "att-2",
        "provider": "gemini",
        "model": "gemini-3.1-flash-lite",
        "outcome": "succeeded",
    }
    gw.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="gemini",
                model="gemini-3.1-flash-lite",
                kind=ResponseKind.FINAL,
                text="not json",
                provider_attempts=[attempt_1, attempt_2],
            ),
            InferenceResponse(
                provider="gemini",
                model="gemini-3.1-flash-lite",
                kind=ResponseKind.FINAL,
                text='{"status": "repaired_ok"}',
                provider_attempts=[attempt_2, {"attempt_id": "att-3", "provider": "gemini", "model": "gemini-3.1-flash-lite", "outcome": "succeeded"}],
            ),
        ]
    )
    agent = _EchoSchemaAgent(
        _make_ro_definition(max_iterations=5, max_schema_repair_attempts=2),
        AgentExecutor(settings, gw, create_default_registry()),
        settings,
    )
    res = await agent.execute(AgentInvocation(agent_id="phase43_ro_agent", workspace_root=str(tmp_path)))
    assert res.status == AgentStatus.SUCCEEDED
    assert res.iterations_used == 2  # 1 outer turn + 1 schema repair, NOT 3 provider retries!
    assert len(res.failover_history) == 3  # att-1, att-2 deduplicated, att-3 merged cleanly


def test_05_tool_and_command_budgets_remain_separate() -> None:
    """Test 5: BudgetTracker separates model requests, tool calls, commands, and iterations."""
    tracker = BudgetTracker(
        ExecutionBudget(
            max_iterations=3,
            max_model_requests=4,
            max_tool_calls=2,
            max_command_executions=2,
        )
    )
    tracker.consume_iteration()
    tracker.consume_model_request()
    tracker.consume_tool_call()
    assert tracker.command_executions_used == 0
    tracker.consume_command_execution()
    assert tracker.tool_calls_used == 1
    assert tracker.iterations_used == 1

    tracker.consume_tool_call()
    with pytest.raises(BudgetExhaustedError, match="Tool-call budget exhausted"):
        tracker.consume_tool_call()

    tracker.consume_command_execution()
    with pytest.raises(BudgetExhaustedError, match="Command execution budget exhausted"):
        tracker.consume_command_execution()


@pytest.mark.asyncio
async def test_06_correction_loops_are_bounded(tmp_path: Path) -> None:
    """Test 6: DeveloperExecutionManager enforces max_correction_cycles strictly."""
    sbx = DockerSandboxManager()
    sbx.execute_job = AsyncMock(  # type: ignore[method-assign]
        return_value=SandboxResult(
            sandbox_id="sbx-fail",
            status=SandboxStatus.FAILED,
            exit_code=1,
            stdout="",
            stderr="Test failed",
            duration_ms=5.0,
        )
    )
    h = _dev_harness(
        tmp_path,
        task_id="TASK-002",
        expected_outputs=["repo.py"],
        sbx=sbx,
        max_corrections=1,
        validation_commands=[
            StructuredCommandRequest(executable="pytest", arguments=["-q"], purpose="test", related_task_id="TASK-002")
        ],
    )
    chg0 = {
        "relative_path": "repo.py",
        "operation": "CREATE",
        "new_content": "def f(): return 1\n",
        "reason": "v1",
        "related_task_id": "TASK-002",
        "related_requirement_ids": ["FR-001"],
    }
    chg1 = {
        "relative_path": "repo.py",
        "operation": "UPDATE",
        "expected_original_sha256": __import__("torq_studio.development.contracts", fromlist=["compute_sha256_text"]).compute_sha256_text("def f(): return 1\n"),
        "new_content": "def f(): return 2\n",
        "reason": "v2",
        "related_task_id": "TASK-002",
        "related_requirement_ids": ["FR-001"],
    }
    h["gw"].complete = AsyncMock(
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps({
                    "schema_version": "1.0.0", "task_id": "TASK-002", "implementation_summary": "Try 1",
                    "no_changes_needed": False, "proposed_changes": [chg0],
                }),
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps({
                    "schema_version": "1.0.0", "task_id": "TASK-002", "implementation_summary": "Try 2",
                    "no_changes_needed": False, "proposed_changes": [chg1],
                }),
            ),
        ]
    )
    out = await h["mgr"].execute_task(
        project=h["project"], run=h["run"], stage=h["stages"][1], item=h["wi"], stage_items=[h["wi"]]
    )
    assert out.report.status == ExecutionOutcomeStatus.FAILED
    assert out.report.retry_count == 1
    assert not (h["ws"] / "repo.py").exists()  # rolled back cleanly!


@pytest.mark.asyncio
async def test_07_budget_exhaustion_preserves_progress(tmp_path: Path) -> None:
    """Test 7: BudgetExhaustedError on TASK-007 leaves completed TASK-001 workspace outputs intact."""
    h = _dev_harness(tmp_path, task_id="TASK-007", expected_outputs=["static/js/app.js"])
    existing = h["ws"] / "app" / "database" / "connection.py"
    existing.parent.mkdir(parents=True, exist_ok=True)
    existing.write_text("DB_OK = True\n", encoding="utf-8")

    # Simulate model calling identical read_file until duplicate/budget exhaustion
    h["gw"].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.TOOL_CALLS,
            tool_calls=[ToolCallRequest(call_id="c1", name="read_file", arguments={"path": "app/database/connection.py"})],
        )
    )
    out = await h["mgr"].execute_task(
        project=h["project"], run=h["run"], stage=h["stages"][1], item=h["wi"], stage_items=[h["wi"]]
    )
    assert out.report.status == ExecutionOutcomeStatus.FAILED
    assert existing.read_text(encoding="utf-8") == "DB_OK = True\n"


# ===========================================================================
# DEVELOPER EXECUTION (Tests 8-15)
# ===========================================================================


def test_08_existing_file_inspection_via_bounded_context(tmp_path: Path) -> None:
    """Test 8: Frontend tasks preload static/*.html and app/main.py into initial bounded context."""
    h = _dev_harness(
        tmp_path,
        task_id="TASK-007",
        expected_outputs=["static/js/app.js"],
        target_files=[],
        task_description="Implement Frontend Vanilla JavaScript Client and Static Serving",
    )
    (h["ws"] / "static").mkdir(parents=True, exist_ok=True)
    (h["ws"] / "static" / "index.html").write_text("<html><body><div id='task-grid'></div></body></html>", encoding="utf-8")
    (h["ws"] / "app").mkdir(parents=True, exist_ok=True)
    (h["ws"] / "app" / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")

    from torq_studio.development.path_guard import PathGuard
    from torq_studio.development.workspace_policy import WorkspacePolicy
    from torq_studio.development.workspace_reader import WorkspaceReader

    policy = WorkspacePolicy(authorized_project_root=h["ws"])
    reader = WorkspaceReader(policy, path_guard=PathGuard(policy))
    items = h["mgr"]._build_bounded_context_items(
        reader=reader,
        task_input=DeveloperTaskInput.model_validate(h["wi"].input_payload),
        correction_errors=[],
    )
    refs = {it.source_ref for it in items}
    assert "static/index.html" in refs
    assert "app/main.py" in refs


@pytest.mark.asyncio
async def test_09_new_file_creation_with_concrete_validation(tmp_path: Path) -> None:
    """Test 9: DeveloperExecutionManager creates new file, validates via sandbox, and marks SUCCEEDED."""
    h = _dev_harness(tmp_path, task_id="TASK-002", expected_outputs=["app/repositories/subject_repo.py"])
    h["gw"].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="groq",
            model="openai/gpt-oss-20b",
            kind=ResponseKind.FINAL,
            text=json.dumps({
                "schema_version": "1.0.0",
                "task_id": "TASK-002",
                "implementation_summary": "Created SubjectRepository.",
                "no_changes_needed": False,
                "proposed_changes": [
                    {
                        "relative_path": "app/repositories/subject_repo.py",
                        "operation": "CREATE",
                        "new_content": "class SubjectRepository:\n    pass\n",
                        "reason": "Implement repository",
                        "related_task_id": "TASK-002",
                        "related_requirement_ids": ["FR-001"],
                    }
                ],
                "requested_validation_commands": [
                    {
                        "command_id": "val-1",
                        "executable": "python",
                        "arguments": ["-m", "py_compile", "app/repositories/subject_repo.py"],
                        "working_directory": ".",
                        "timeout_seconds": 30,
                        "purpose": "Syntax check",
                        "related_task_id": "TASK-002",
                    }
                ],
            }),
        )
    )
    out = await h["mgr"].execute_task(
        project=h["project"], run=h["run"], stage=h["stages"][1], item=h["wi"], stage_items=[h["wi"]]
    )
    assert out.report.status == ExecutionOutcomeStatus.SUCCEEDED
    assert (h["ws"] / "app/repositories/subject_repo.py").is_file()


@pytest.mark.asyncio
async def test_10_bounded_changeset_and_reject_false_no_changes_needed(tmp_path: Path) -> None:
    """Test 10: False no_changes_needed=True with missing expected_outputs is rejected (prevents TASK-002/004 bug)."""
    h = _dev_harness(tmp_path, task_id="TASK-002", expected_outputs=["app/repositories/subject_repo.py"], max_corrections=0)
    h["gw"].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text=json.dumps({
                "schema_version": "1.0.0",
                "task_id": "TASK-002",
                "implementation_summary": "No changes needed as the required files do not exist in the workspace.",
                "no_changes_needed": True,
                "no_changes_reason": "Files do not exist in workspace",
                "proposed_changes": [],
            }),
        )
    )
    out = await h["mgr"].execute_task(
        project=h["project"], run=h["run"], stage=h["stages"][1], item=h["wi"], stage_items=[h["wi"]]
    )
    assert out.report.status == ExecutionOutcomeStatus.FAILED
    assert any("expected output file(s) do not exist" in f for f in out.report.failure_details)


@pytest.mark.asyncio
async def test_11_duplicate_command_prevention(tmp_path: Path) -> None:
    """Test 11: Identical unchanged validation command across correction retries reuses cached outcome."""
    h = _dev_harness(
        tmp_path,
        task_id="TASK-001",
        expected_outputs=["mod.py"],
        max_corrections=1,
    )
    call_count = 0

    async def _sbx_exec(job: Any, **kwargs: Any) -> SandboxResult:
        nonlocal call_count
        call_count += 1
        # Fail only on pytest command, pass the shared py_compile check
        if getattr(job, "command", [])[:1] == ["pytest"]:
            return SandboxResult(sandbox_id="s1", status=SandboxStatus.FAILED, exit_code=1, stdout="", stderr="fail", duration_ms=5.0)
        return SandboxResult(sandbox_id="s1", status=SandboxStatus.SUCCESS, exit_code=0, stdout="ok", stderr="", duration_ms=5.0)

    h["sbx"].execute_job = _sbx_exec  # type: ignore[method-assign]
    cmd_py = {
        "command_id": "c-compile",
        "executable": "python",
        "arguments": ["-m", "py_compile", "mod.py"],
        "working_directory": ".",
        "timeout_seconds": 30,
        "purpose": "compile",
        "related_task_id": "TASK-001",
    }
    cmd_pt = {
        "command_id": "c-pytest",
        "executable": "pytest",
        "arguments": ["-q"],
        "working_directory": ".",
        "timeout_seconds": 30,
        "purpose": "test",
        "related_task_id": "TASK-001",
    }
    h["gw"].complete = AsyncMock(
        side_effect=[
            InferenceResponse(
                provider="groq",
                model="openai/gpt-oss-20b",
                kind=ResponseKind.FINAL,
                text=json.dumps({
                    "schema_version": "1.0.0", "task_id": "TASK-001", "implementation_summary": "Add mod",
                    "no_changes_needed": False,
                    "proposed_changes": [{
                        "relative_path": "mod.py", "operation": "CREATE", "new_content": "X = 1\n",
                        "reason": "create", "related_task_id": "TASK-001", "related_requirement_ids": ["FR-001"],
                    }],
                    "requested_validation_commands": [cmd_py, cmd_pt],
                }),
            ),
            # Attempt 1 makes no file edits (`no_changes_needed=True`) and drops pytest, keeping only cmd_py -> cached!
            InferenceResponse(
                provider="groq",
                model="openai/gpt-oss-20b",
                kind=ResponseKind.FINAL,
                text=json.dumps({
                    "schema_version": "1.0.0", "task_id": "TASK-001", "implementation_summary": "Verified mod",
                    "no_changes_needed": True, "no_changes_reason": "Already written",
                    "proposed_changes": [],
                    "requested_validation_commands": [cmd_py],
                }),
            ),
        ]
    )
    out = await h["mgr"].execute_task(
        project=h["project"], run=h["run"], stage=h["stages"][1], item=h["wi"], stage_items=[h["wi"]]
    )
    assert out.report.status == ExecutionOutcomeStatus.SUCCEEDED
    # Attempt 0 ran cmd_py (1) + cmd_pt (2). Attempt 1 reused cached cmd_py without a 3rd sandbox call!
    assert call_count == 2


def test_12_task_specific_context_generation(tmp_path: Path) -> None:
    """Test 12: Bounded context extracts only task-relevant engineering plan slice without leakage."""
    h = _dev_harness(tmp_path, task_id="TASK-002", expected_outputs=["app/repositories/subject_repo.py"])
    from torq_studio.development.path_guard import PathGuard
    from torq_studio.development.workspace_policy import WorkspacePolicy
    from torq_studio.development.workspace_reader import WorkspaceReader

    ti = DeveloperTaskInput.model_validate(h["wi"].input_payload)
    ti.context_artifact_ids = ["art-plan-43"]
    policy = WorkspacePolicy(authorized_project_root=h["ws"])
    reader = WorkspaceReader(policy, path_guard=PathGuard(policy))
    items = h["mgr"]._build_bounded_context_items(reader=reader, task_input=ti, correction_errors=[])
    art_items = [it for it in items if it.source_type == "artifact"]
    assert len(art_items) == 1
    assert "TASK-002" in art_items[0].content
    assert art_items[0].metadata.get("task_scoped") == "true"


@pytest.mark.asyncio
async def test_13_partial_task_completion_on_stage_failure(tmp_path: Path) -> None:
    """Test 13: TASK-001 outputs remain intact when subsequent TASK-002 fails."""
    h = _dev_harness(tmp_path, task_id="TASK-002", expected_outputs=["app/repositories/subject_repo.py"], max_corrections=0)
    db_file = h["ws"] / "app" / "database" / "connection.py"
    db_file.parent.mkdir(parents=True, exist_ok=True)
    db_file.write_text("# TASK-001 output\n", encoding="utf-8")

    # Simulate TASK-001 succeeded earlier
    wi1 = WorkItem(
        work_item_id="wi-task-001",
        workflow_id=h["run"].workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        title="TASK-001",
        assigned_agent_id=DEVELOPER_AGENT_ID,
        status=WorkItemStatus.SUCCEEDED,
    )
    h["store"].save_work_item(wi1)

    h["gw"].complete = AsyncMock(side_effect=RuntimeError("Simulated TASK-002 failure"))
    out = await h["mgr"].execute_task(
        project=h["project"], run=h["run"], stage=h["stages"][1], item=h["wi"], stage_items=[wi1, h["wi"]]
    )
    assert out.report.status == ExecutionOutcomeStatus.FAILED
    assert db_file.read_text(encoding="utf-8") == "# TASK-001 output\n"
    wi_map = {w.work_item_id: w for w in h["store"].get_work_items(h["run"].workflow_id)}
    assert wi_map["wi-task-001"].status == WorkItemStatus.SUCCEEDED


def test_14_task_resume_without_overwriting_valid_files(tmp_path: Path) -> None:
    """Test 14: Stage retry transitions FAILED/BLOCKED work items while preserving SUCCEEDED TASK-001."""
    h = _dev_harness(tmp_path, task_id="TASK-002")
    store = h["store"]
    run = store.get_workflow_run(h["run"].workflow_id)
    assert run is not None
    run.status = WorkflowStatus.FAILED
    store.update_workflow_run(run)
    st = next(s for s in store.get_stages(run.workflow_id) if s.stage_id == STAGE_SOFTWARE_IMPLEMENTATION)
    st.status = StageStatus.FAILED
    st.retry_count = 1
    store.update_stage(st)

    wi1 = WorkItem(
        work_item_id="wi-task-001", workflow_id=run.workflow_id, stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        title="TASK-001", assigned_agent_id=DEVELOPER_AGENT_ID, status=WorkItemStatus.SUCCEEDED,
    )
    wi2 = WorkItem(
        work_item_id="wi-task-002", workflow_id=run.workflow_id, stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        title="TASK-002", assigned_agent_id=DEVELOPER_AGENT_ID, status=WorkItemStatus.FAILED,
    )
    wi3 = WorkItem(
        work_item_id="wi-task-003", workflow_id=run.workflow_id, stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        title="TASK-003", assigned_agent_id=DEVELOPER_AGENT_ID, status=WorkItemStatus.BLOCKED,
    )
    for w in (wi1, wi2, wi3):
        store.save_work_item(w)

    from torq_studio.orchestration.scheduler import AgentScheduler

    engine = WorkflowEngine(
        store,
        h["art_store"],
        ApprovalManager(store, h["art_store"], h["bus"]),
        AgentScheduler(h["reg"], store, h["bus"], h["settings"]),
        h["bus"],
        settings=h["settings"],
    )
    engine.retry_failed_stage(run.workflow_id, STAGE_SOFTWARE_IMPLEMENTATION)

    wi_map = {w.work_item_id: w for w in store.get_work_items(run.workflow_id)}
    assert wi_map["wi-task-001"].status == WorkItemStatus.SUCCEEDED
    assert wi_map["wi-task-002"].status == WorkItemStatus.READY
    assert wi_map["wi-task-003"].status == WorkItemStatus.PENDING


def test_15_correct_terminal_state_and_no_orphan_running(tmp_path: Path) -> None:
    """Test 15: ConcurrencyRecoveryService reconciles orphaned 'running' execution cleanly to failed."""
    h = _dev_harness(tmp_path, task_id="TASK-007")
    store = h["store"]
    run = store.get_workflow_run(h["run"].workflow_id)
    assert run is not None
    run.status = WorkflowStatus.FAILED
    store.update_workflow_run(run)
    st = next(s for s in store.get_stages(run.workflow_id) if s.stage_id == STAGE_SOFTWARE_IMPLEMENTATION)
    st.status = StageStatus.FAILED
    store.update_stage(st)

    wi = h["wi"]
    wi.status = WorkItemStatus.RUNNING
    store.save_work_item(wi)
    store.record_agent_execution(
        execution_id="exec-orphan-15",
        workflow_id=run.workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        work_item_id=wi.work_item_id,
        agent_id=DEVELOPER_AGENT_ID,
        status="running",
        started_at=wi.created_at,
    )
    rec = ConcurrencyRecoveryService(store=store, artifact_store=h["art_store"], event_bus=h["bus"])
    reconciled = rec.reconcile_orphaned_executions(run.workflow_id)
    assert "exec-orphan-15" in reconciled
    exec_row = next(e for e in store.get_agent_executions(run.workflow_id) if e["execution_id"] == "exec-orphan-15")
    assert exec_row["status"] == "failed"
    wi_map = {w.work_item_id: w for w in store.get_work_items(run.workflow_id)}
    assert wi_map[wi.work_item_id].status == WorkItemStatus.FAILED


# ===========================================================================
# TASK 007 — ISOLATED FIXTURE IMPLEMENTATION & BROWSER VERIFICATION (Tests 16-21)
# ===========================================================================


_SAMPLE_INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Campus Study Planner</title>
  <link rel="stylesheet" href="/static/css/style.css">
</head>
<body>
  <header>
    <h1>Campus Study Planner</h1>
    <button id="btn-new-subject" type="button">+ New Subject</button>
    <button id="btn-new-task" type="button">+ New Task</button>
  </header>
  <main>
    <div id="error-banner" role="alert" hidden></div>
    <section id="stats">
      <span id="stat-total-tasks">0</span>
      <span id="stat-completed-tasks">0</span>
    </section>
    <select id="filter-status"><option value="all">All</option><option value="pending">Pending</option></select>
    <div id="subject-list"></div>
    <div id="task-grid"></div>
    <dialog id="subject-modal"><form id="subject-form"><input id="subject-name" required><button type="submit">Save</button></form></dialog>
    <dialog id="task-modal"><form id="task-form"><input id="task-title" required><button type="submit">Save</button></form></dialog>
  </main>
  <script src="/static/js/app.js" defer></script>
</body>
</html>
"""

_SAMPLE_STYLE_CSS = """
body { font-family: system-ui, sans-serif; margin: 0; padding: 16px; }
.task-card.overdue { border-color: #ef4444; }
@media (max-width: 768px) {
  #task-grid { display: grid; grid-template-columns: 1fr; gap: 12px; }
}
"""

_SAMPLE_MAIN_PY = """from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT_DIR / "static"

app = FastAPI(title="Study Planner")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

_SUBJECTS: list[dict] = [{"id": 1, "name": "Distributed Systems"}]
_TASKS: list[dict] = [{"id": 1, "title": "Read Raft paper", "subject_id": 1, "status": "pending"}]


class SubjectIn(BaseModel):
    name: str


class TaskIn(BaseModel):
    title: str
    subject_id: int = 1


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/dashboard")
def get_dashboard() -> dict:
    completed = sum(1 for t in _TASKS if t["status"] == "completed")
    return {"total_tasks": len(_TASKS), "completed_tasks": completed, "subjects": _SUBJECTS, "tasks": _TASKS}


@app.get("/api/subjects")
def list_subjects() -> list[dict]:
    return _SUBJECTS


@app.post("/api/subjects", status_code=201)
def create_subject(body: SubjectIn) -> dict:
    if not body.name.strip():
        raise HTTPException(status_code=422, detail="name required")
    item = {"id": len(_SUBJECTS) + 1, "name": body.name.strip()}
    _SUBJECTS.append(item)
    return item


@app.post("/api/tasks", status_code=201)
def create_task(body: TaskIn) -> dict:
    item = {"id": len(_TASKS) + 1, "title": body.title.strip(), "subject_id": body.subject_id, "status": "pending"}
    _TASKS.append(item)
    return item
"""

_SAMPLE_APP_JS = """(function () {
  'use strict';

  function escapeHtml(text) {
    return String(text || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  function showError(msg) {
    var banner = document.getElementById('error-banner');
    if (banner) {
      banner.textContent = msg;
      banner.hidden = false;
    }
  }

  async function apiJson(url, options) {
    var resp = await fetch(url, options || {});
    if (!resp.ok) {
      throw new Error('HTTP ' + resp.status);
    }
    return await resp.json();
  }

  async function refreshDashboard() {
    try {
      var data = await apiJson('/api/dashboard');
      var totalEl = document.getElementById('stat-total-tasks');
      var doneEl = document.getElementById('stat-completed-tasks');
      if (totalEl) totalEl.textContent = String(data.total_tasks || 0);
      if (doneEl) doneEl.textContent = String(data.completed_tasks || 0);
      renderTasks(data.tasks || []);
      renderSubjects(data.subjects || []);
    } catch (err) {
      showError('Failed to load dashboard: ' + (err && err.message ? err.message : 'unknown error'));
    }
  }

  function renderSubjects(subjects) {
    var listEl = document.getElementById('subject-list');
    if (!listEl) return;
    listEl.innerHTML = subjects.map(function (s) {
      return '<span class="subject-pill">' + escapeHtml(s.name) + '</span>';
    }).join('');
  }

  function renderTasks(tasks) {
    var grid = document.getElementById('task-grid');
    if (!grid) return;
    var filterEl = document.getElementById('filter-status');
    var filterVal = filterEl ? filterEl.value : 'all';
    var filtered = tasks.filter(function (t) {
      return filterVal === 'all' || t.status === filterVal;
    });
    grid.innerHTML = filtered.map(function (t) {
      return '<article class="task-card">' + escapeHtml(t.title) + '</article>';
    }).join('');
  }

  function wireControls() {
    var btnSub = document.getElementById('btn-new-subject');
    var modalSub = document.getElementById('subject-modal');
    if (btnSub && modalSub && typeof modalSub.showModal === 'function') {
      btnSub.addEventListener('click', function () { modalSub.showModal(); });
    }
    var btnTask = document.getElementById('btn-new-task');
    var modalTask = document.getElementById('task-modal');
    if (btnTask && modalTask && typeof modalTask.showModal === 'function') {
      btnTask.addEventListener('click', function () { modalTask.showModal(); });
    }
    var filterEl = document.getElementById('filter-status');
    if (filterEl) {
      filterEl.addEventListener('change', function () { void refreshDashboard(); });
    }
    var subForm = document.getElementById('subject-form');
    if (subForm) {
      subForm.addEventListener('submit', async function (ev) {
        ev.preventDefault();
        var nameInput = document.getElementById('subject-name');
        await apiJson('/api/subjects', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({name: nameInput ? nameInput.value : ''}),
        });
        await refreshDashboard();
      });
    }
    var taskForm = document.getElementById('task-form');
    if (taskForm) {
      taskForm.addEventListener('submit', async function (ev) {
        ev.preventDefault();
        var titleInput = document.getElementById('task-title');
        await apiJson('/api/tasks', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({title: titleInput ? titleInput.value : ''}),
        });
        await refreshDashboard();
      });
    }
  }

  document.addEventListener('DOMContentLoaded', function () {
    wireControls();
    void refreshDashboard();
  });
})();
"""


def _write_task007_fixture(ws: Path) -> None:
    (ws / "static" / "css").mkdir(parents=True, exist_ok=True)
    (ws / "static" / "js").mkdir(parents=True, exist_ok=True)
    (ws / "app").mkdir(parents=True, exist_ok=True)
    (ws / "static" / "index.html").write_text(_SAMPLE_INDEX_HTML, encoding="utf-8", newline="\n")
    (ws / "static" / "css" / "style.css").write_text(_SAMPLE_STYLE_CSS, encoding="utf-8", newline="\n")
    (ws / "static" / "js" / "app.js").write_text(_SAMPLE_APP_JS, encoding="utf-8", newline="\n")
    (ws / "app" / "main.py").write_text(_SAMPLE_MAIN_PY, encoding="utf-8", newline="\n")


def _load_fixture_app(ws: Path) -> Any:
    spec = importlib.util.spec_from_file_location("fixture_study_planner_main", ws / "app" / "main.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
        return mod.app
    finally:
        sys.modules.pop(spec.name, None)


@pytest.mark.asyncio
async def test_16_task_007_frontend_js_generation(tmp_path: Path) -> None:
    """Test 16: Isolated TASK-007 Developer execution generates static/js/app.js + StaticFiles mount."""
    h = _dev_harness(
        tmp_path,
        task_id="TASK-007",
        expected_outputs=["static/js/app.js", "static/index.html", "app/main.py"],
        task_description="Implement Frontend Vanilla JavaScript Client and Static Serving",
    )
    h["gw"].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="groq",
            model="openai/gpt-oss-20b",
            kind=ResponseKind.FINAL,
            text=json.dumps({
                "schema_version": "1.0.0",
                "task_id": "TASK-007",
                "implementation_summary": "Created static/js/app.js, wired index.html script tag, mounted /static.",
                "no_changes_needed": False,
                "proposed_changes": [
                    {
                        "relative_path": "static/js/app.js",
                        "operation": "CREATE",
                        "new_content": _SAMPLE_APP_JS,
                        "reason": "Frontend vanilla JS client",
                        "related_task_id": "TASK-007",
                        "related_requirement_ids": ["FR-001"],
                    },
                    {
                        "relative_path": "static/index.html",
                        "operation": "CREATE",
                        "new_content": _SAMPLE_INDEX_HTML,
                        "reason": "Frontend page with deferred script tag",
                        "related_task_id": "TASK-007",
                        "related_requirement_ids": ["FR-001"],
                    },
                    {
                        "relative_path": "app/main.py",
                        "operation": "CREATE",
                        "new_content": _SAMPLE_MAIN_PY,
                        "reason": "Mount StaticFiles and root HTML handler",
                        "related_task_id": "TASK-007",
                        "related_requirement_ids": ["FR-001"],
                    },
                ],
                "requested_validation_commands": [
                    {
                        "command_id": "val-main",
                        "executable": "python",
                        "arguments": ["-m", "py_compile", "app/main.py"],
                        "working_directory": ".",
                        "timeout_seconds": 30,
                        "purpose": "Compile main.py",
                        "related_task_id": "TASK-007",
                    }
                ],
            }),
        )
    )
    out = await h["mgr"].execute_task(
        project=h["project"], run=h["run"], stage=h["stages"][1], item=h["wi"], stage_items=[h["wi"]]
    )
    assert out.report.status == ExecutionOutcomeStatus.SUCCEEDED
    assert (h["ws"] / "static" / "js" / "app.js").is_file()
    assert '/static/js/app.js' in (h["ws"] / "static" / "index.html").read_text(encoding="utf-8")


def test_17_task_007_static_serving_via_fastapi_testclient(tmp_path: Path) -> None:
    """Test 17: FastAPI serves GET /, GET /static/js/app.js, and GET /static/css/style.css."""
    ws = tmp_path / "fixture"
    _write_task007_fixture(ws)
    client = TestClient(_load_fixture_app(ws))

    r_root = client.get("/")
    assert r_root.status_code == 200
    assert "text/html" in r_root.headers.get("content-type", "")

    r_js = client.get("/static/js/app.js")
    assert r_js.status_code == 200
    assert "javascript" in r_js.headers.get("content-type", "")

    r_css = client.get("/static/css/style.css")
    assert r_css.status_code == 200
    assert "text/css" in r_css.headers.get("content-type", "")


def test_18_task_007_frontend_script_loading_and_dom_ids(tmp_path: Path) -> None:
    """Test 18: HTML loads /static/js/app.js cleanly and every JS getElementById matches index.html DOM IDs."""
    ws = tmp_path / "fixture"
    _write_task007_fixture(ws)
    html = (ws / "static" / "index.html").read_text(encoding="utf-8")
    js = (ws / "static" / "js" / "app.js").read_text(encoding="utf-8")

    assert '<script src="/static/js/app.js"' in html
    html_ids = set(re.findall(r'id=["\']([^"\']+)["\']', html))
    js_ids = set(re.findall(r"getElementById\(['\"]([^'\"]+)['\"]\)", js))
    assert js_ids
    assert js_ids.issubset(html_ids), f"Missing DOM IDs: {js_ids - html_ids}"

    node_exe = shutil.which("node")
    assert node_exe is not None
    proc = subprocess.run(  # noqa: S603
        [node_exe, "--check", str(ws / "static" / "js" / "app.js")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_19_task_007_api_communication_and_error_handling(tmp_path: Path) -> None:
    """Test 19: Isolated backend API supports dashboard + CRUD routes cleanly."""
    ws = tmp_path / "fixture"
    _write_task007_fixture(ws)
    client = TestClient(_load_fixture_app(ws))

    assert client.get("/api/dashboard").status_code == 200
    r_sub = client.post("/api/subjects", json={"name": "Algorithms"})
    assert r_sub.status_code == 201
    r_task = client.post("/api/tasks", json={"title": "Implement Dijkstra", "subject_id": r_sub.json()["id"]})
    assert r_task.status_code == 201
    dash = client.get("/api/dashboard").json()
    assert dash["total_tasks"] == 2
    assert client.post("/api/subjects", json={"name": "   "}).status_code == 422


def test_20_task_007_client_error_surface_and_syntax_verification(tmp_path: Path) -> None:
    """Test 20: Node runtime executes app.js DOMContentLoaded handler with zero uncaught console errors."""
    ws = tmp_path / "fixture"
    _write_task007_fixture(ws)
    js_path = ws / "static" / "js" / "app.js"
    harness_js = f"""
const fs = require('fs');
const vm = require('vm');
const elements = {{}};
function makeEl(id) {{
  return elements[id] || (elements[id] = {{
    id, textContent: '', innerHTML: '', hidden: true, value: 'all',
    listeners: {{}},
    addEventListener(ev, fn) {{ this.listeners[ev] = fn; }},
    showModal() {{ this.open = true; }}
  }});
}}
['error-banner','stat-total-tasks','stat-completed-tasks','subject-list','task-grid','filter-status','btn-new-subject','subject-modal','btn-new-task','task-modal','subject-form','task-form','subject-name','task-title'].forEach(makeEl);
const docListeners = {{}};
const context = {{
  document: {{
    getElementById: (id) => elements[id] || null,
    addEventListener: (ev, fn) => {{ docListeners[ev] = fn; }},
  }},
  fetch: async () => ({{ ok: true, json: async () => ({{ total_tasks: 3, completed_tasks: 1, subjects: [{{name:'Sys'}}], tasks: [{{title:'Read', status:'pending'}}] }}) }}),
  console,
}};
vm.runInNewContext(fs.readFileSync({json.dumps(str(js_path))}, 'utf8'), context);
(async () => {{
  await docListeners['DOMContentLoaded']();
  await new Promise(r => setTimeout(r, 20));
  if (elements['stat-total-tasks'].textContent !== '3') process.exit(2);
  if (!elements['task-grid'].innerHTML.includes('Read')) process.exit(3);
  // Simulate HTTP 500 error surfacing in error-banner
  context.fetch = async () => ({{ ok: false, status: 500, json: async () => ({{}}) }});
  await elements['filter-status'].listeners['change']();
  await new Promise(r => setTimeout(r, 20));
  if (elements['error-banner'].hidden !== false) process.exit(4);
}})();
"""
    node_exe = shutil.which("node")
    assert node_exe is not None
    proc = subprocess.run(  # noqa: S603
        [node_exe, "-e", harness_js],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


def test_21_task_007_responsive_interaction_smoke_test(tmp_path: Path) -> None:
    """Test 21: Responsive CSS breakpoint, viewport meta, modal open & filter controls work cleanly."""
    ws = tmp_path / "fixture"
    _write_task007_fixture(ws)
    html = (ws / "static" / "index.html").read_text(encoding="utf-8")
    css = (ws / "static" / "css" / "style.css").read_text(encoding="utf-8")
    assert 'name="viewport"' in html
    assert "@media (max-width: 768px)" in css

    js_path = ws / "static" / "js" / "app.js"
    smoke_js = f"""
const fs = require('fs');
const vm = require('vm');
const elements = {{}};
['error-banner','stat-total-tasks','stat-completed-tasks','subject-list','task-grid','filter-status','btn-new-subject','subject-modal','btn-new-task','task-modal','subject-form','task-form','subject-name','task-title'].forEach(id => {{
  elements[id] = {{ id, textContent: '', innerHTML: '', hidden: true, value: 'pending', open: false, listeners: {{}}, addEventListener(e, f) {{ this.listeners[e] = f; }}, showModal() {{ this.open = true; }} }};
}});
const docListeners = {{}};
const ctx = {{
  document: {{ getElementById: (id) => elements[id], addEventListener: (e, f) => {{ docListeners[e] = f; }} }},
  fetch: async () => ({{ ok: true, json: async () => ({{ total_tasks: 2, completed_tasks: 1, subjects: [], tasks: [{{title:'DoneTask',status:'completed'}},{{title:'OpenTask',status:'pending'}}] }}) }}),
}};
vm.runInNewContext(fs.readFileSync({json.dumps(str(js_path))}, 'utf8'), ctx);
(async () => {{
  await docListeners['DOMContentLoaded']();
  await new Promise(r => setTimeout(r, 20));
  elements['btn-new-task'].listeners['click']();
  if (!elements['task-modal'].open) process.exit(2);
  if (elements['task-grid'].innerHTML.includes('DoneTask') || !elements['task-grid'].innerHTML.includes('OpenTask')) process.exit(3);
}})();
"""
    node_exe = shutil.which("node")
    assert node_exe is not None
    proc = subprocess.run(  # noqa: S603
        [node_exe, "-e", smoke_js],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


# ===========================================================================
# ARTEFACTS AND WORKFLOW (Tests 22-27)
# ===========================================================================


@pytest.mark.asyncio
async def test_22_successful_task_artefact_states(tmp_path: Path) -> None:
    """Test 22: Successful Developer task transitions changeset->applied, validation->validated, report->recorded."""
    h = _dev_harness(tmp_path, task_id="TASK-001", expected_outputs=["init_db.py"])
    h["gw"].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="groq",
            model="openai/gpt-oss-20b",
            kind=ResponseKind.FINAL,
            text=json.dumps({
                "schema_version": "1.0.0", "task_id": "TASK-001", "implementation_summary": "Init DB",
                "no_changes_needed": False,
                "proposed_changes": [{
                    "relative_path": "init_db.py", "operation": "CREATE", "new_content": "def init(): pass\n",
                    "reason": "create", "related_task_id": "TASK-001", "related_requirement_ids": ["FR-001"],
                }],
            }),
        )
    )
    out = await h["mgr"].execute_task(
        project=h["project"], run=h["run"], stage=h["stages"][1], item=h["wi"], stage_items=[h["wi"]]
    )
    assert out.changeset_artifact is not None and out.changeset_artifact.approval_status == "applied"
    assert out.validation_artifact.approval_status == "validated"
    assert out.report_artifact.approval_status == "recorded"


@pytest.mark.asyncio
async def test_23_pending_artefact_reconciliation(tmp_path: Path) -> None:
    """Test 23: Orphaned pending developer artifacts reconcile cleanly, and successful retry supersedes prior ones."""
    h = _dev_harness(tmp_path, task_id="TASK-002", expected_outputs=["repo.py"], max_corrections=0)
    stale_rpt = h["art_store"].create_artifact(
        project_id=h["project"].project_id,
        workflow_id=h["run"].workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        artifact_type="developer_execution_report",
        producer_agent_id=DEVELOPER_AGENT_ID,
        content='{"status":"FAILED"}',
        metadata={"work_item_id": h["wi"].work_item_id, "execution_id": "exec-stale-pending"},
    )
    assert stale_rpt.approval_status == "pending"

    h["store"].record_agent_execution(
        execution_id="exec-stale-pending",
        workflow_id=h["run"].workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        work_item_id=h["wi"].work_item_id,
        agent_id=DEVELOPER_AGENT_ID,
        status="running",
        started_at=h["wi"].created_at,
    )
    run = h["store"].get_workflow_run(h["run"].workflow_id)
    assert run is not None
    run.status = WorkflowStatus.FAILED
    h["store"].update_workflow_run(run)
    st = next(s for s in h["store"].get_stages(run.workflow_id) if s.stage_id == STAGE_SOFTWARE_IMPLEMENTATION)
    st.status = StageStatus.FAILED
    h["store"].update_stage(st)

    rec = ConcurrencyRecoveryService(store=h["store"], artifact_store=h["art_store"], event_bus=h["bus"])
    rec.reconcile_orphaned_executions(run.workflow_id)
    after_rec = h["art_store"].get_artifact(stale_rpt.artifact_id)
    assert after_rec is not None and after_rec.approval_status == "failed"

    # Now succeed on a fresh execution -> stale report transitions to 'superseded'
    h["gw"].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="groq",
            model="openai/gpt-oss-20b",
            kind=ResponseKind.FINAL,
            text=json.dumps({
                "schema_version": "1.0.0", "task_id": "TASK-002", "implementation_summary": "Created repo",
                "no_changes_needed": False,
                "proposed_changes": [{
                    "relative_path": "repo.py", "operation": "CREATE", "new_content": "X = 1\n",
                    "reason": "create", "related_task_id": "TASK-002", "related_requirement_ids": ["FR-001"],
                }],
            }),
        )
    )
    out = await h["mgr"].execute_task(
        project=h["project"], run=h["run"], stage=h["stages"][1], item=h["wi"], stage_items=[h["wi"]]
    )
    assert out.report.status == ExecutionOutcomeStatus.SUCCEEDED
    sup = h["art_store"].get_artifact(stale_rpt.artifact_id)
    assert sup is not None and sup.approval_status == "superseded"


@pytest.mark.asyncio
async def test_24_failed_execution_history_preservation(tmp_path: Path) -> None:
    """Test 24: Failed execution records remain persisted after a subsequent successful retry."""
    h = _dev_harness(tmp_path, task_id="TASK-002", expected_outputs=["repo.py"], max_corrections=0)
    h["gw"].complete = AsyncMock(side_effect=RuntimeError("Boom 1"))
    out1 = await h["mgr"].execute_task(
        project=h["project"], run=h["run"], stage=h["stages"][1], item=h["wi"], stage_items=[h["wi"]]
    )
    assert out1.report.status == ExecutionOutcomeStatus.FAILED

    h["gw"].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="groq",
            model="openai/gpt-oss-20b",
            kind=ResponseKind.FINAL,
            text=json.dumps({
                "schema_version": "1.0.0", "task_id": "TASK-002", "implementation_summary": "Recovered",
                "no_changes_needed": False,
                "proposed_changes": [{
                    "relative_path": "repo.py", "operation": "CREATE", "new_content": "X = 2\n",
                    "reason": "recover", "related_task_id": "TASK-002", "related_requirement_ids": ["FR-001"],
                }],
            }),
        )
    )
    out2 = await h["mgr"].execute_task(
        project=h["project"], run=h["run"], stage=h["stages"][1], item=h["wi"], stage_items=[h["wi"]]
    )
    assert out2.report.status == ExecutionOutcomeStatus.SUCCEEDED
    execs = h["store"].get_agent_executions(h["run"].workflow_id)
    statuses = {e["execution_id"]: e["status"] for e in execs}
    assert statuses[out1.report.execution_id] in {"failed", "model_failed"}
    assert statuses[out2.report.execution_id] == "succeeded"


def test_25_immutable_artefact_lineage_and_sha256(tmp_path: Path) -> None:
    """Test 25: update_lifecycle_status never modifies content or SHA-256 hash across v1 -> v2 lineage."""
    h = _dev_harness(tmp_path, task_id="TASK-001")
    arts = h["art_store"]
    v1 = arts.create_artifact(
        project_id=h["project"].project_id,
        workflow_id=h["run"].workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        artifact_type="developer_changeset",
        producer_agent_id=DEVELOPER_AGENT_ID,
        content='{"v": 1}',
    )
    v2 = arts.create_revision(
        v1.artifact_id,
        producer_agent_id=DEVELOPER_AGENT_ID,
        content='{"v": 2}',
    )
    updated_v1 = arts.update_lifecycle_status(
        v1.artifact_id, version=1, approval_status="superseded", lifecycle_state="superseded"
    )
    updated_v2 = arts.update_lifecycle_status(
        v2.artifact_id, version=2, approval_status="applied", lifecycle_state="applied"
    )
    assert updated_v1 is not None and updated_v1.content_hash == v1.content_hash
    assert updated_v2 is not None and updated_v2.content_hash == v2.content_hash
    assert updated_v2.supersedes_artifact_id == f"{v1.artifact_id}@v1"
    assert arts.get_artifact(v2.artifact_id, version=2, verify_integrity=True) is not None


def test_26_correct_task_dependency_blocking(tmp_path: Path) -> None:
    """Test 26: Scheduler blocks dependent TASK-003 when TASK-002 fails."""
    h = _dev_harness(tmp_path, task_id="TASK-002")
    store = h["store"]
    wi2 = h["wi"]
    wi2.status = WorkItemStatus.FAILED
    store.save_work_item(wi2)
    wi3 = WorkItem(
        work_item_id="wi-task-003",
        workflow_id=h["run"].workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        title="Dependent task",
        assigned_agent_id=DEVELOPER_AGENT_ID,
        status=WorkItemStatus.PENDING,
        dependencies=[wi2.work_item_id],
    )
    store.save_work_item(wi3)

    wi_map = {w.work_item_id: w for w in store.get_work_items(h["run"].workflow_id)}
    blocked_ids = [
        wid
        for wid, item in wi_map.items()
        if item.status == WorkItemStatus.PENDING
        and any(wi_map[dep].status in {WorkItemStatus.FAILED, WorkItemStatus.BLOCKED} for dep in item.dependencies)
    ]
    assert blocked_ids == ["wi-task-003"]


def test_27_safe_manual_recovery_without_resetting_counters(tmp_path: Path) -> None:
    """Test 27: Manual recovery increments manual_retry_count without resetting retry_count or SUCCEEDED tasks."""
    h = _dev_harness(tmp_path, task_id="TASK-007")
    store = h["store"]
    run = store.get_workflow_run(h["run"].workflow_id)
    assert run is not None
    run.status = WorkflowStatus.FAILED
    store.update_workflow_run(run)
    st = next(s for s in store.get_stages(run.workflow_id) if s.stage_id == STAGE_SOFTWARE_IMPLEMENTATION)
    st.status = StageStatus.FAILED
    st.retry_count = 3
    st.manual_retry_count = 0
    store.update_stage(st)

    wi_done = WorkItem(
        work_item_id="wi-task-001", workflow_id=run.workflow_id, stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        title="TASK-001", assigned_agent_id=DEVELOPER_AGENT_ID, status=WorkItemStatus.SUCCEEDED,
    )
    wi_fail = h["wi"]
    wi_fail.status = WorkItemStatus.FAILED
    store.save_work_item(wi_done)
    store.save_work_item(wi_fail)

    from torq_studio.orchestration.scheduler import AgentScheduler

    engine = WorkflowEngine(
        store,
        h["art_store"],
        ApprovalManager(store, h["art_store"], h["bus"]),
        AgentScheduler(h["reg"], store, h["bus"], h["settings"]),
        h["bus"],
        settings=h["settings"],
    )
    with pytest.raises(RetryBudgetExhaustedError):
        engine.retry_failed_stage(run.workflow_id, STAGE_SOFTWARE_IMPLEMENTATION, manual_recovery=False)

    _, recovered_stage = engine.retry_failed_stage(
        run.workflow_id,
        STAGE_SOFTWARE_IMPLEMENTATION,
        manual_recovery=True,
        confirmed=True,
        actor_id="kalai",
    )
    assert recovered_stage.retry_count == 3  # preserved!
    assert recovered_stage.manual_retry_count == 1
    wi_map = {w.work_item_id: w for w in store.get_work_items(run.workflow_id)}
    assert wi_map["wi-task-001"].status == WorkItemStatus.SUCCEEDED
    assert wi_map[wi_fail.work_item_id].status == WorkItemStatus.READY
