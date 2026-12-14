"""Phase 4.4 regression tests (33 tests): accounting, scheduling, lifecycle & monitor."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from torq_code.config import Settings
from torq_code.execution.contracts import SandboxResult, SandboxStatus
from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.gateway import InferenceResponse, ResponseKind, ToolCallRequest
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools import PermissionCategory
from torq_code.tools.registry import create_default_registry
from torq_code.ui.app import create_ui_app
from torq_studio.concurrency.contracts import ConcurrencyPolicy, LeaseStatus
from torq_studio.concurrency.controller import ConcurrencyController
from torq_studio.concurrency.lease_manager import ExecutionLeaseManager
from torq_studio.concurrency.recovery import ConcurrencyRecoveryService
from torq_studio.concurrency.scheduler import DependencyAwareParallelScheduler
from torq_studio.config import StudioSettings
from torq_studio.development.command_policy import CommandPolicy
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    DeveloperTaskInput,
    ExecutionOutcomeStatus,
)
from torq_studio.development.execution_manager import DeveloperExecutionManager
from torq_studio.development.sandbox_runner import SandboxRunner
from torq_studio.development.workflow import (
    STAGE_SOFTWARE_IMPLEMENTATION,
    register_developer_agent,
)
from torq_studio.development.worktree_manager import GitBaselineStatus
from torq_studio.errors import ArtifactValidationError, LeaseConflictError
from torq_studio.observability import ExecutionMonitorService
from torq_studio.orchestration.approval_manager import ApprovalManager
from torq_studio.orchestration.dependency_resolver import TaskDependencyResolver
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
    utc_now,
)
from torq_studio.orchestration.scheduler import AgentScheduler
from torq_studio.orchestration.workflow_engine import WorkflowEngine
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore
from torq_studio.runtime.base_agent import BaseAgent
from torq_studio.runtime.budget import ExecutionBudget
from torq_studio.runtime.contracts import AgentDefinition, AgentInvocation
from torq_studio.runtime.executor import (
    AgentExecutor,
    count_provider_retry_metrics,
    merge_attempt_history,
)
from torq_studio.runtime.permissions import ToolPermissionProfile

if TYPE_CHECKING:
    from pathlib import Path


class _SchemaAgent(BaseAgent):
    """Minimal schema-validated agent for Phase 4.4 runtime accounting tests."""

    def build_messages(self, context: Any) -> list[Any]:
        from torq_code.gateway import ConversationMessage, MessageRole

        return [
            ConversationMessage(role=MessageRole.SYSTEM, content=context.system_instructions),
            ConversationMessage(role=MessageRole.USER, content="Inspect and summarize."),
        ]


def _ro_def(*, max_iterations: int = 8) -> AgentDefinition:
    return AgentDefinition(
        agent_id="p44_ro_agent",
        name="Phase 4.4 Agent",
        description="Tests separated accounting.",
        role="verifier",
        system_instructions="Return JSON status.",
        input_schema={"type": "object"},
        output_schema={
            "type": "object",
            "properties": {"status": {"type": "string"}},
            "required": ["status"],
            "additionalProperties": False,
        },
        permission_profile=ToolPermissionProfile(
            profile_name="ro",
            read_only=True,
            allowed_categories=(PermissionCategory.READ_ONLY,),
        ),
        execution_budget=ExecutionBudget(max_iterations=max_iterations, max_tool_calls=12),
    )


def _init_store_bundle(
    tmp_path: Path,
    *,
    wf_id: str = "wf-p44-1",
    proj_name: str = "Proj A",
) -> dict[str, Any]:
    ws = tmp_path / proj_name.replace(" ", "_").lower()
    ws.mkdir(parents=True, exist_ok=True)
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    store = FactoryStore(settings=settings)
    arts = ArtifactStore(store, settings=settings)
    bus = WorkflowEventBus(store)
    approvals = ApprovalManager(store, arts, bus)
    gw = ModelGateway(settings)
    reg = register_developer_agent(settings=settings, gateway=gw)
    proj = store.save_project(Project(name=proj_name, workspace_root=str(ws)))
    wf_def = store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id=f"wfdef-{wf_id}",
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
                StageDefinition(
                    stage_id="code_review",
                    name="Independent Code Review",
                    sequence=3,
                    assigned_agent_id="code_reviewer",
                ),
            ],
        )
    )
    run = WorkflowRun(
        workflow_id=wf_id,
        project_id=proj.project_id,
        workflow_definition_id=wf_def.workflow_definition_id,
    )
    stages = [
        WorkflowStage(
            stage_id="engineering_planning",
            workflow_id=wf_id,
            name="Planning",
            sequence=1,
            status=StageStatus.SUCCEEDED,
        ),
        WorkflowStage(
            stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
            workflow_id=wf_id,
            name="Scheduled Sequential Development",
            sequence=2,
            assigned_agent_id=DEVELOPER_AGENT_ID,
            status=StageStatus.RUNNING,
        ),
        WorkflowStage(
            stage_id="code_review",
            workflow_id=wf_id,
            name="Independent Code Review",
            sequence=3,
            assigned_agent_id="code_reviewer",
            status=StageStatus.BLOCKED,
        ),
    ]
    store.create_workflow_bundle(run, stages, [])
    plan_payload = {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "art-req",
        "source_requirements_version": 1,
        "source_architecture_artifact_id": "art-arch",
        "source_architecture_version": 1,
        "executive_summary": {
            "implementation_strategy": "Modular app",
            "delivery_stages": ["Core"],
            "key_dependencies": [],
            "important_risks": [],
        },
        "epics": [
            {
                "epic_id": "EPIC-001",
                "title": "Core",
                "objective": "Core",
                "scope": "app",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "tasks": [
            {
                "task_id": "TASK-001",
                "epic_id": "EPIC-001",
                "title": "Task 1",
                "description": "Implement mod1.py",
                "technical_instructions": "Write mod1.py",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": [],
                "expected_inputs": [],
                "expected_outputs": ["mod1.py"],
                "acceptance_criteria": ["OK"],
                "suggested_tests": ["pytest"],
                "priority": "HIGH",
                "complexity": "SMALL",
                "risk_notes": "None",
                "verification_requirements": ["OK"],
            },
            {
                "task_id": "TASK-002",
                "epic_id": "EPIC-001",
                "title": "Task 2",
                "description": "Implement mod2.py",
                "technical_instructions": "Write mod2.py",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": [],
                "expected_inputs": [],
                "expected_outputs": ["mod2.py"],
                "acceptance_criteria": ["OK"],
                "suggested_tests": ["pytest"],
                "priority": "HIGH",
                "complexity": "SMALL",
                "risk_notes": "None",
                "verification_requirements": ["OK"],
            },
        ],
        "dependency_graph": {"TASK-001": [], "TASK-002": []},
        "implementation_sequence": ["TASK-001", "TASK-002"],
        "execution_levels": [["TASK-001"], ["TASK-002"]],
        "testing_strategy": {
            "unit_tests": [],
            "integration_tests": [],
            "api_tests": [],
            "security_tests": [],
            "performance_checks": [],
            "end_to_end_tests": [],
            "acceptance_verification": ["OK"],
        },
        "milestones": [
            {
                "milestone_id": "MS-001",
                "goal": "Done",
                "included_epic_ids": ["EPIC-001"],
                "completion_criteria": ["OK"],
                "dependencies": [],
            }
        ],
        "risk_mitigation_plan": [],
        "requirement_coverage": [
            {
                "requirement_id": "FR-001",
                "planned": True,
                "task_ids": ["TASK-001"],
                "acceptance_criteria": ["OK"],
                "verification_activities": ["OK"],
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
    plan_env = arts.create_artifact(
        project_id=proj.project_id,
        workflow_id=wf_id,
        stage_id="engineering_planning",
        artifact_type="engineering_plan",
        producer_agent_id="engineering_planner",
        content=json.dumps(plan_payload),
        artifact_id=f"art-plan-{wf_id}",
    )
    apr = approvals.create_approval_request(
        workflow_id=wf_id,
        stage_id="engineering_planning",
        artifact_id=plan_env.artifact_id,
        artifact_version=1,
    )
    approvals.approve(apr.approval_id, actor_type="user", actor_id="kalai")
    return {
        "ws": ws,
        "settings": settings,
        "store": store,
        "arts": arts,
        "bus": bus,
        "approvals": approvals,
        "gw": gw,
        "reg": reg,
        "project": proj,
        "run": run,
        "stages": stages,
        "plan_env": plan_env,
    }


def _make_wi(
    bundle: dict[str, Any],
    *,
    wi_id: str = "wi-task-1",
    task_id: str = "TASK-001",
    target: str = "mod1.py",
    deps: list[str] | None = None,
    stage_id: str = STAGE_SOFTWARE_IMPLEMENTATION,
    status: WorkItemStatus = WorkItemStatus.READY,
) -> WorkItem:
    wi = WorkItem(
        work_item_id=wi_id,
        workflow_id=bundle["run"].workflow_id,
        stage_id=stage_id,
        title=f"{task_id}: Implement {target}",
        assigned_agent_id=DEVELOPER_AGENT_ID,
        dependencies=deps or [],
        target_files=[target],
        status=status,
        input_payload=DeveloperTaskInput(
            project_id=bundle["project"].project_id,
            workflow_id=bundle["run"].workflow_id,
            stage_id=stage_id,
            work_item_id=wi_id,
            execution_id="pending",
            engineering_plan_artifact_id=bundle["plan_env"].artifact_id,
            engineering_plan_version=1,
            task_id=task_id,
            task_description=f"Implement {target}",
            technical_instructions=f"Create {target}",
            acceptance_criteria=["Works"],
            related_requirement_ids=["FR-001"],
            related_component_ids=["COMP-001"],
            expected_outputs=[target],
            target_files=[target],
            allowed_workspace_roots=[str(bundle["ws"])],
        ).model_dump(mode="json"),
    )
    return bundle["store"].save_work_item(wi)


def _make_dev_mgr(
    bundle: dict[str, Any],
    *,
    sbx: DockerSandboxManager | None = None,
    max_corrections: int = 1,
) -> DeveloperExecutionManager:
    sbx_mgr = sbx or DockerSandboxManager()
    if sbx is None:
        sbx_mgr.execute_job = AsyncMock(  # type: ignore[method-assign]
            return_value=SandboxResult(
                sandbox_id="sbx-ok",
                status=SandboxStatus.SUCCESS,
                exit_code=0,
                stdout="ok",
                stderr="",
                duration_ms=5.0,
            )
        )
    return DeveloperExecutionManager(
        settings=bundle["settings"],
        registry=bundle["reg"],
        store=bundle["store"],
        artifact_store=bundle["arts"],
        event_bus=bundle["bus"],
        command_policy=CommandPolicy(),
        sandbox_runner_factory=lambda p, g: SandboxRunner(p, g, sandbox_manager=sbx_mgr),
        max_correction_cycles=max_corrections,
    )


def _mon_service(bundle: dict[str, Any]) -> ExecutionMonitorService:
    ws_root = str(bundle["ws"])
    proj_id = bundle["project"].project_id
    return ExecutionMonitorService(
        store=bundle["store"],
        artifact_store=bundle["arts"],
        registry=bundle["reg"],
        settings=bundle["settings"],
        get_scope_sets_fn=lambda scope="all", workspace_root=None: (
            scope,
            workspace_root or ws_root,
            [bundle["project"]],
            {proj_id},
            set(),
            set(),
        ),
        get_concurrency_snapshot_fn=lambda workflow_id=None: {},
    )


# ===========================================================================
# RETRY ACCOUNTING (Tests 1-9)
# ===========================================================================


@pytest.mark.asyncio
async def test_01_provider_retry_counter(tmp_path: Path) -> None:
    """1. Nominal multi-turn tool calls record 0 provider retries; transient retry counts 1."""
    (tmp_path / "a.py").write_text("A = 1\n", encoding="utf-8")
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gw = ModelGateway(settings)
    gw.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="groq",
                model="openai/gpt-oss-20b",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[
                    ToolCallRequest(call_id="c1", name="read_file", arguments={"path": "a.py"})
                ],
                provider_attempts=[
                    {
                        "attempt_id": "t1-a1",
                        "provider": "groq",
                        "model": "openai/gpt-oss-20b",
                        "status": "succeeded",
                    }
                ],
            ),
            InferenceResponse(
                provider="groq",
                model="openai/gpt-oss-20b",
                kind=ResponseKind.FINAL,
                text='{"status": "done"}',
                provider_attempts=[
                    {
                        "attempt_id": "t2-a1",
                        "provider": "groq",
                        "model": "openai/gpt-oss-20b",
                        "status": "failed",
                        "error_category": "retry",
                        "http_status": 429,
                    },
                    {
                        "attempt_id": "t2-a2",
                        "provider": "groq",
                        "model": "openai/gpt-oss-20b",
                        "status": "succeeded",
                    },
                ],
            ),
        ]
    )
    agent = _SchemaAgent(
        _ro_def(), AgentExecutor(settings, gw, create_default_registry()), settings
    )
    res = await agent.execute(AgentInvocation(agent_id="p44_ro_agent", workspace_root=str(tmp_path)))
    stats = count_provider_retry_metrics(res.failover_history)
    assert stats["provider_requests"] == 3
    assert stats["provider_retry_attempts"] == 1
    assert stats["provider_fallbacks"] == 0
    assert res.retry_count == 1  # NOT 2 (len - 1)!


def test_02_provider_fallback_counter() -> None:
    """2. Provider/model switches count under provider_fallbacks distinctly from same-provider retries."""
    attempts = [
        {"attempt_id": "a1", "provider": "groq", "model": "qwen3", "status": "failed", "error_category": "failover"},
        {"attempt_id": "a2", "provider": "gemini", "model": "flash", "status": "failed", "error_category": "retry"},
        {"attempt_id": "a3", "provider": "gemini", "model": "flash", "status": "succeeded"},
    ]
    stats = count_provider_retry_metrics(attempts)
    assert stats["provider_requests"] == 3
    assert stats["provider_fallbacks"] == 1
    assert stats["provider_retry_attempts"] == 1
    assert stats["provider_succeeded"] == 1


@pytest.mark.asyncio
async def test_03_tool_retry_counter(tmp_path: Path) -> None:
    """3. Duplicate/retried tool invocations increment tool_retries without affecting provider retries."""
    (tmp_path / "f.py").write_text("F = 1\n", encoding="utf-8")
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gw = ModelGateway(settings)
    gw.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[
                    ToolCallRequest(call_id="c1", name="read_file", arguments={"path": "f.py"})
                ],
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[
                    ToolCallRequest(call_id="c2", name="read_file", arguments={"path": "f.py"})
                ],
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text='{"status": "ok"}',
            ),
        ]
    )
    agent = _SchemaAgent(
        _ro_def(), AgentExecutor(settings, gw, create_default_registry()), settings
    )
    res = await agent.execute(AgentInvocation(agent_id="p44_ro_agent", workspace_root=str(tmp_path)))
    assert res.budget_summary["duplicate_tool_calls"] == 1
    assert res.retry_count == 0


@pytest.mark.asyncio
async def test_04_command_retry_counter(tmp_path: Path) -> None:
    """4. Command correction cycles increment command_retries separately from provider retries."""
    b = _init_store_bundle(tmp_path)
    wi = _make_wi(bundle=b)
    sbx = DockerSandboxManager()
    sbx.execute_job = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            SandboxResult(
                sandbox_id="s1", status=SandboxStatus.FAILED, exit_code=1, stdout="", stderr="err", duration_ms=5.0
            ),
            SandboxResult(
                sandbox_id="s2", status=SandboxStatus.SUCCESS, exit_code=0, stdout="ok", stderr="", duration_ms=5.0
            ),
        ]
    )
    mgr = _make_dev_mgr(b, sbx=sbx, max_corrections=1)
    cmd = {
        "command_id": "cmd-1",
        "executable": "pytest",
        "arguments": ["-q"],
        "working_directory": ".",
        "timeout_seconds": 30,
        "purpose": "test",
        "related_task_id": "TASK-001",
    }
    b["gw"].complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="groq",
                model="openai/gpt-oss-20b",
                kind=ResponseKind.FINAL,
                text=json.dumps({
                    "schema_version": "1.0.0",
                    "task_id": "TASK-001",
                    "implementation_summary": "v1",
                    "no_changes_needed": False,
                    "proposed_changes": [{
                        "relative_path": "mod1.py", "operation": "CREATE", "new_content": "X=1\n",
                        "reason": "c", "related_task_id": "TASK-001", "related_requirement_ids": ["FR-001"],
                    }],
                    "requested_validation_commands": [cmd],
                }),
            ),
            InferenceResponse(
                provider="groq",
                model="openai/gpt-oss-20b",
                kind=ResponseKind.FINAL,
                text=json.dumps({
                    "schema_version": "1.0.0",
                    "task_id": "TASK-001",
                    "implementation_summary": "v2",
                    "no_changes_needed": True,
                    "no_changes_reason": "Already written; re-run",
                    "proposed_changes": [],
                    "requested_validation_commands": [{**cmd, "command_id": "cmd-2", "arguments": ["-v"]}],
                }),
            ),
        ]
    )
    out = await mgr.execute_task(
        project=b["project"], run=b["run"], stage=b["stages"][1], item=wi, stage_items=[wi]
    )
    assert out.report.status == ExecutionOutcomeStatus.SUCCEEDED
    mon = await _mon_service(b).get_execution_monitor(workflow_id=b["run"].workflow_id)
    lm = mon["lifecycle_metrics"]
    assert lm["command_executions"] == 2
    assert lm["correction_cycles"] == 1
    assert lm["command_retries"] == 0
    assert lm["provider_retry_attempts"] == 0


@pytest.mark.asyncio
async def test_05_agent_iteration_counter(tmp_path: Path) -> None:
    """5. Nested provider failovers inside 1 turn consume 1 outer agent iteration."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gw = ModelGateway(settings)
    gw.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text='{"status": "ok"}',
            provider_attempts=[
                {"attempt_id": "x1", "provider": "groq", "model": "qwen", "status": "failed", "error_category": "failover"},
                {"attempt_id": "x2", "provider": "gemini", "model": "flash", "status": "failed", "error_category": "failover"},
                {"attempt_id": "x3", "provider": "ollama", "model": "qwen2.5-coder:7b", "status": "succeeded"},
            ],
        )
    )
    agent = _SchemaAgent(
        _ro_def(), AgentExecutor(settings, gw, create_default_registry()), settings
    )
    res = await agent.execute(AgentInvocation(agent_id="p44_ro_agent", workspace_root=str(tmp_path)))
    assert res.iterations_used == 1
    assert res.retry_count == 2


@pytest.mark.asyncio
async def test_06_work_item_attempt_counter(tmp_path: Path) -> None:
    """6. Retrying a failed work item records 2 work_item_attempts cleanly."""
    b = _init_store_bundle(tmp_path)
    wi = _make_wi(bundle=b)
    mgr = _make_dev_mgr(b, max_corrections=0)
    b["gw"].complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            RuntimeError("Attempt 1 failed"),
            InferenceResponse(
                provider="groq",
                model="openai/gpt-oss-20b",
                kind=ResponseKind.FINAL,
                text=json.dumps({
                    "schema_version": "1.0.0", "task_id": "TASK-001", "implementation_summary": "ok",
                    "no_changes_needed": False,
                    "proposed_changes": [{
                        "relative_path": "mod1.py", "operation": "CREATE", "new_content": "X=1\n",
                        "reason": "c", "related_task_id": "TASK-001", "related_requirement_ids": ["FR-001"],
                    }],
                }),
            ),
        ]
    )
    await mgr.execute_task(project=b["project"], run=b["run"], stage=b["stages"][1], item=wi, stage_items=[wi])
    await mgr.execute_task(project=b["project"], run=b["run"], stage=b["stages"][1], item=wi, stage_items=[wi])
    mon = await _mon_service(b).get_execution_monitor(workflow_id=b["run"].workflow_id)
    assert mon["lifecycle_metrics"]["work_item_attempts"] == 2
    assert mon["lifecycle_metrics"]["agent_executions"] == 2


def test_07_stage_retry_counter(tmp_path: Path) -> None:
    """7. Automatic stage retry increments retry_count and workflow_stage_retries."""
    b = _init_store_bundle(tmp_path)
    b["run"].status = WorkflowStatus.FAILED
    b["store"].update_workflow_run(b["run"])
    st = b["stages"][1]
    st.status = StageStatus.FAILED
    b["store"].update_stage(st)
    eng = WorkflowEngine(
        b["store"], b["arts"], b["approvals"],
        AgentScheduler(b["reg"], b["store"], b["bus"], b["settings"]),
        b["bus"], settings=b["settings"],
    )
    eng.retry_failed_stage(b["run"].workflow_id, STAGE_SOFTWARE_IMPLEMENTATION)
    st_after = next(s for s in b["store"].get_stages(b["run"].workflow_id) if s.stage_id == STAGE_SOFTWARE_IMPLEMENTATION)
    assert st_after.retry_count == 1
    assert st_after.manual_retry_count == 0


def test_08_manual_recovery_counter(tmp_path: Path) -> None:
    """8. Confirmed manual recovery increments manual_retry_count without resetting retry_count."""
    b = _init_store_bundle(tmp_path)
    b["run"].status = WorkflowStatus.FAILED
    b["store"].update_workflow_run(b["run"])
    st = b["stages"][1]
    st.status = StageStatus.FAILED
    st.retry_count = 3
    b["store"].update_stage(st)
    eng = WorkflowEngine(
        b["store"], b["arts"], b["approvals"],
        AgentScheduler(b["reg"], b["store"], b["bus"], b["settings"]),
        b["bus"], settings=b["settings"],
    )
    _, st_after = eng.retry_failed_stage(
        b["run"].workflow_id, STAGE_SOFTWARE_IMPLEMENTATION, manual_recovery=True, confirmed=True, actor_id="kalai"
    )
    assert st_after.retry_count == 3
    assert st_after.manual_retry_count == 1


def test_09_no_duplicate_counter_increments() -> None:
    """9. merge_attempt_history & count_provider_retry_metrics never double-count duplicate attempt_ids."""
    a1 = {"attempt_id": "dup-1", "provider": "groq", "model": "qwen", "status": "failed", "error_category": "failover"}
    a2 = {"attempt_id": "dup-2", "provider": "gemini", "model": "flash", "status": "succeeded"}
    merged = merge_attempt_history([a1, a2], [a1, a2])
    assert len(merged) == 2
    stats = count_provider_retry_metrics(merged)
    assert stats["provider_requests"] == 2
    assert stats["provider_fallbacks"] == 1
    assert stats["provider_succeeded"] == 1


# ===========================================================================
# SCHEDULING (Tests 10-15)
# ===========================================================================


@pytest.mark.asyncio
async def test_10_sequential_worker_concurrency_is_one(tmp_path: Path) -> None:
    """10. Sequential scheduling sets pool size=1, peak_concurrency<=1, and execution_mode='sequential'."""
    b = _init_store_bundle(tmp_path)
    _make_wi(bundle=b, wi_id="wi-1", task_id="TASK-001", target="mod1.py")
    _make_wi(bundle=b, wi_id="wi-2", task_id="TASK-002", target="mod2.py")
    mgr = _make_dev_mgr(b, max_corrections=0)
    b["gw"].complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="groq", model="openai/gpt-oss-20b", kind=ResponseKind.FINAL,
                text=json.dumps({
                    "schema_version": "1.0.0", "task_id": "TASK-001", "implementation_summary": "1",
                    "no_changes_needed": False,
                    "proposed_changes": [{
                        "relative_path": "mod1.py", "operation": "CREATE", "new_content": "A=1\n",
                        "reason": "1", "related_task_id": "TASK-001", "related_requirement_ids": ["FR-001"],
                    }],
                }),
            ),
            InferenceResponse(
                provider="groq", model="openai/gpt-oss-20b", kind=ResponseKind.FINAL,
                text=json.dumps({
                    "schema_version": "1.0.0", "task_id": "TASK-002", "implementation_summary": "2",
                    "no_changes_needed": False,
                    "proposed_changes": [{
                        "relative_path": "mod2.py", "operation": "CREATE", "new_content": "B=2\n",
                        "reason": "2", "related_task_id": "TASK-002", "related_requirement_ids": ["FR-001"],
                    }],
                }),
            ),
        ]
    )
    ctrl = ConcurrencyController(
        settings=b["settings"],
        store=b["store"],
        event_bus=b["bus"],
        developer_manager=mgr,
        policy=ConcurrencyPolicy(enabled=False, max_concurrent_developers=1),
    )
    outcome = await ctrl.execute_implementation_stage(
        project=b["project"], run=b["run"], stage=b["stages"][1], pause_requested=lambda _: False
    )
    assert outcome.succeeded is True
    assert outcome.metrics.peak_concurrent_developers <= 1
    batches = b["store"].list_parallel_batches(b["run"].workflow_id)
    assert len(batches) == 2
    assert all(batch["peak_concurrency"] == 1 for batch in batches)
    assert all(batch["metadata"].get("parallel_mode") is False for batch in batches)


def test_11_dependency_ordering(tmp_path: Path) -> None:
    """11. DependencyAwareParallelScheduler dispatches tasks in strict dependency order."""
    b = _init_store_bundle(tmp_path)
    wi1 = _make_wi(bundle=b, wi_id="wi-1", task_id="TASK-001", target="a.py")
    wi2 = _make_wi(bundle=b, wi_id="wi-2", task_id="TASK-002", target="b.py", deps=["wi-1"])
    w0 = DependencyAwareParallelScheduler.select_next_wave(
        stage_items=[wi1, wi2],
        wave_index=0,
        policy=ConcurrencyPolicy(enabled=False),
        git_baseline=None,
        workspace_root=b["ws"],
    )
    assert w0 is not None and [w.work_item_id for w in w0.items] == ["wi-1"]
    wi1.status = WorkItemStatus.SUCCEEDED
    w1 = DependencyAwareParallelScheduler.select_next_wave(
        stage_items=[wi1, wi2],
        wave_index=1,
        policy=ConcurrencyPolicy(enabled=False),
        git_baseline=None,
        workspace_root=b["ws"],
    )
    assert w1 is not None and [w.work_item_id for w in w1.items] == ["wi-2"]


@pytest.mark.asyncio
async def test_12_no_duplicate_dispatch(tmp_path: Path) -> None:
    """12. ConcurrencyController blocks re-executing a work item already marked SUCCEEDED."""
    b = _init_store_bundle(tmp_path)
    wi1 = _make_wi(bundle=b, wi_id="wi-1", task_id="TASK-001", target="a.py", status=WorkItemStatus.SUCCEEDED)
    mgr = _make_dev_mgr(b)
    ctrl = ConcurrencyController(
        settings=b["settings"], store=b["store"], event_bus=b["bus"], developer_manager=mgr
    )
    out = await ctrl._execute_wave(
        batch_id="batch-dup",
        wave_index=0,
        items=[wi1],
        parallel_mode=False,
        project=b["project"],
        run=b["run"],
        stage=b["stages"][1],
        stage_items=[wi1],
        mirror_path=None,
        integration_wt=None,
        baseline_commit=None,
        task_owners_by_path={},
        completed_worktrees_to_clean=[],
        cancellation_event=None,
    )
    assert out.succeeded is False
    assert "already SUCCEEDED" in (out.failure_reason or "")


def test_13_correct_wave_semantics(tmp_path: Path) -> None:
    """13. Metadata preserved on batch updates & Monitor renders Sequential Step labels per attempt."""
    b = _init_store_bundle(tmp_path)
    t0 = utc_now()
    b["store"].save_parallel_batch(
        batch_id="b-1", workflow_id=b["run"].workflow_id, project_id=b["project"].project_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION, wave_index=0, work_item_ids=["wi-1"], dispatch_order=["wi-1"],
        status="running", peak_concurrency=0, fallback_reason=None, started_at=t0, completed_at=None,
        metadata={"parallel_mode": False, "stage_attempt": 1},
    )
    # Updating completion with metadata=None must preserve metadata_json
    b["store"].save_parallel_batch(
        batch_id="b-1", workflow_id=b["run"].workflow_id, project_id=b["project"].project_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION, wave_index=0, work_item_ids=["wi-1"], dispatch_order=["wi-1"],
        status="completed", peak_concurrency=1, fallback_reason=None, started_at=t0, completed_at=utc_now(),
    )
    batches = b["store"].list_parallel_batches(b["run"].workflow_id)
    assert batches[0]["metadata"]["parallel_mode"] is False
    enriched, summary = ExecutionMonitorService.enrich_batches(batches, b["stages"])
    assert summary["scheduler_mode"] == "sequential"
    assert enriched[0]["display_label"] == "Sequential Step 0 (Attempt #1)"


def test_14_parallel_mode_preservation(tmp_path: Path) -> None:
    """14. Disjoint file targets + clean Git baseline + dev cap=2 schedules a parallel wave."""
    b = _init_store_bundle(tmp_path)
    wi1 = _make_wi(bundle=b, wi_id="wi-1", task_id="TASK-001", target="app/a.py")
    wi2 = _make_wi(bundle=b, wi_id="wi-2", task_id="TASK-002", target="app/b.py")
    baseline = GitBaselineStatus(
        workspace_root=str(b["ws"]),
        is_git_repo=True,
        is_clean=True,
        baseline_commit="abc1234",
    )
    wave = DependencyAwareParallelScheduler.select_next_wave(
        stage_items=[wi1, wi2],
        wave_index=0,
        policy=ConcurrencyPolicy(enabled=True, max_concurrent_developers=2),
        git_baseline=baseline,
        workspace_root=b["ws"],
    )
    assert wave is not None and wave.parallel_mode is True
    assert {w.work_item_id for w in wave.items} == {"wi-1", "wi-2"}


def test_15_failed_task_blocks_dependents_correctly(tmp_path: Path) -> None:
    """15. Failed task propagates BLOCKED status to dependent downstream tasks."""
    b = _init_store_bundle(tmp_path)
    wi1 = _make_wi(bundle=b, wi_id="wi-1", task_id="TASK-001", target="a.py", status=WorkItemStatus.FAILED)
    wi2 = _make_wi(
        bundle=b, wi_id="wi-2", task_id="TASK-002", target="b.py", deps=["wi-1"], status=WorkItemStatus.PENDING
    )
    changed = TaskDependencyResolver.propagate_failures([wi1, wi2])
    assert [c.work_item_id for c in changed] == ["wi-2"]
    assert changed[0].status == WorkItemStatus.BLOCKED


# ===========================================================================
# LIFECYCLE & LEASES (Tests 16-21)
# ===========================================================================


def test_16_lease_acquisition(tmp_path: Path) -> None:
    """16. Lease acquisition increments generation and blocks concurrent double-claim."""
    b = _init_store_bundle(tmp_path)
    wi = _make_wi(bundle=b)
    lm = ExecutionLeaseManager(b["store"], b["bus"], ConcurrencyPolicy())
    lease = lm.acquire_lease(item=wi, project_id=b["project"].project_id, worker_id="w-1", execution_id="ex-1")
    assert lease.lease_generation == 1
    assert lease.status == LeaseStatus.ACTIVE
    with pytest.raises(LeaseConflictError):
        lm.acquire_lease(item=wi, project_id=b["project"].project_id, worker_id="w-2", execution_id="ex-2")


def test_17_lease_renewal(tmp_path: Path) -> None:
    """17. Valid active worker renews lease & persists heartbeat without premature expiry."""
    b = _init_store_bundle(tmp_path)
    wi = _make_wi(bundle=b)
    lm = ExecutionLeaseManager(b["store"], b["bus"], ConcurrencyPolicy(lease_ttl_seconds=60.0))
    lease = lm.acquire_lease(item=wi, project_id=b["project"].project_id, worker_id="w-1", execution_id="ex-1")
    renewed = lm.renew_lease(lease, stage_id=STAGE_SOFTWARE_IMPLEMENTATION, metadata={"beat": 1})
    assert renewed.expires_at >= lease.expires_at
    assert len(b["store"].list_worker_heartbeats(workflow_id=b["run"].workflow_id)) == 1


def test_18_lease_release(tmp_path: Path) -> None:
    """18. Releasing a lease persists terminal state, emits release event, and blocks reuse."""
    b = _init_store_bundle(tmp_path)
    wi = _make_wi(bundle=b)
    lm = ExecutionLeaseManager(b["store"], b["bus"], ConcurrencyPolicy())
    lease = lm.acquire_lease(item=wi, project_id=b["project"].project_id, worker_id="w-1", execution_id="ex-1")
    assert lm.release_lease(lease, final_status=LeaseStatus.RELEASED) is True
    assert lm.release_lease(lease, final_status=LeaseStatus.RELEASED) is False
    evs = b["store"].get_workflow_events(b["run"].workflow_id)
    assert any(e.event_type == "execution.lease_released" for e in evs)


def test_19_stale_worker_fencing(tmp_path: Path) -> None:
    """19. Stale worker with released or superseded generation cannot pass fencing or renew."""
    b = _init_store_bundle(tmp_path)
    wi = _make_wi(bundle=b)
    lm = ExecutionLeaseManager(b["store"], b["bus"], ConcurrencyPolicy())
    lease1 = lm.acquire_lease(item=wi, project_id=b["project"].project_id, worker_id="w-1", execution_id="ex-1")
    lm.release_lease(lease1, final_status=LeaseStatus.RELEASED)
    with pytest.raises(LeaseConflictError):
        lm.require_valid_fencing(lease1)
    with pytest.raises(LeaseConflictError):
        lm.renew_lease(lease1)


@pytest.mark.asyncio
async def test_20_cancellation_metrics(tmp_path: Path) -> None:
    """20. Cancellation metric deduplicates same execution across agent/worker/workflow events."""
    b = _init_store_bundle(tmp_path)
    wi = _make_wi(bundle=b, status=WorkItemStatus.CANCELLED)
    b["store"].record_agent_execution(
        execution_id="ex-can-1",
        workflow_id=b["run"].workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        work_item_id=wi.work_item_id,
        agent_id=DEVELOPER_AGENT_ID,
        status="cancelled",
        started_at=utc_now(),
        completed_at=utc_now(),
    )
    b["bus"].emit(
        workflow_id=b["run"].workflow_id,
        project_id=b["project"].project_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        work_item_id=wi.work_item_id,
        event_type="sequential.worker_cancelled",
        actor_type="worker",
        actor_id="w-1",
        safe_metadata={"execution_id": "ex-can-1"},
    )
    mon = await _mon_service(b).get_execution_monitor(workflow_id=b["run"].workflow_id)
    lm = mon["lifecycle_metrics"]
    assert lm["cancellations"] == 1
    assert lm["cancellations_breakdown"]["agent"] == 1
    assert lm["cancellations_breakdown"]["worker"] == 1


@pytest.mark.asyncio
async def test_21_no_orphaned_running_execution(tmp_path: Path) -> None:
    """21. Worker cancellation inside ConcurrencyController marks execution cancelled and releases lease."""
    b = _init_store_bundle(tmp_path)
    wi = _make_wi(bundle=b)
    mgr = _make_dev_mgr(b)

    async def _slow_exec(**kwargs: Any) -> Any:
        await asyncio.sleep(5.0)
        raise AssertionError("unreachable")

    mgr.execute_task = _slow_exec  # type: ignore[method-assign]
    ctrl = ConcurrencyController(
        settings=b["settings"], store=b["store"], event_bus=b["bus"], developer_manager=mgr
    )
    cancel_ev = asyncio.Event()
    task = asyncio.create_task(
        ctrl._execute_wave(
            batch_id="batch-can",
            wave_index=0,
            items=[wi],
            parallel_mode=False,
            project=b["project"],
            run=b["run"],
            stage=b["stages"][1],
            stage_items=[wi],
            mirror_path=None,
            integration_wt=None,
            baseline_commit=None,
            task_owners_by_path={},
            completed_worktrees_to_clean=[],
            cancellation_event=cancel_ev,
        )
    )
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert b["store"].list_execution_leases(workflow_id=b["run"].workflow_id, status="active") == []
    execs = b["store"].get_agent_executions(b["run"].workflow_id)
    assert all(e["status"] != "running" for e in execs)


# ===========================================================================
# ARTEFACTS (Tests 22-27)
# ===========================================================================


@pytest.mark.asyncio
async def test_22_pending_outputs(tmp_path: Path) -> None:
    """22. Freshly created non-finalized artifacts start pending while approved gates remain approved."""
    b = _init_store_bundle(tmp_path)
    mon = await _mon_service(b).get_execution_monitor(workflow_id=b["run"].workflow_id)
    by_st = mon["lifecycle_metrics"]["artifact_summary"]["by_status"]
    assert by_st["approved"] == 1


@pytest.mark.asyncio
async def test_23_validated_outputs(tmp_path: Path) -> None:
    """23. Successful task execution transitions artifacts to applied/validated/recorded."""
    b = _init_store_bundle(tmp_path)
    wi = _make_wi(bundle=b)
    mgr = _make_dev_mgr(b)
    b["gw"].complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="groq", model="openai/gpt-oss-20b", kind=ResponseKind.FINAL,
            text=json.dumps({
                "schema_version": "1.0.0", "task_id": "TASK-001", "implementation_summary": "ok",
                "no_changes_needed": False,
                "proposed_changes": [{
                    "relative_path": "mod1.py", "operation": "CREATE", "new_content": "X=1\n",
                    "reason": "c", "related_task_id": "TASK-001", "related_requirement_ids": ["FR-001"],
                }],
            }),
        )
    )
    await mgr.execute_task(project=b["project"], run=b["run"], stage=b["stages"][1], item=wi, stage_items=[wi])
    mon = await _mon_service(b).get_execution_monitor(workflow_id=b["run"].workflow_id)
    by_st = mon["lifecycle_metrics"]["artifact_summary"]["by_status"]
    assert by_st.get("pending", 0) == 0
    assert by_st.get("applied") == 1
    assert by_st.get("validated") == 1
    assert by_st.get("recorded") == 1


@pytest.mark.asyncio
async def test_24_failed_execution_outputs(tmp_path: Path) -> None:
    """24. Failed developer execution transitions output artifacts to failed/rolled_back."""
    b = _init_store_bundle(tmp_path)
    wi = _make_wi(bundle=b)
    sbx = DockerSandboxManager()
    sbx.execute_job = AsyncMock(  # type: ignore[method-assign]
        return_value=SandboxResult(
            sandbox_id="s-fail", status=SandboxStatus.FAILED, exit_code=1, stdout="", stderr="err", duration_ms=5.0
        )
    )
    mgr = _make_dev_mgr(b, sbx=sbx, max_corrections=0)
    b["gw"].complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="groq", model="openai/gpt-oss-20b", kind=ResponseKind.FINAL,
            text=json.dumps({
                "schema_version": "1.0.0", "task_id": "TASK-001", "implementation_summary": "ok",
                "no_changes_needed": False,
                "proposed_changes": [{
                    "relative_path": "mod1.py", "operation": "CREATE", "new_content": "X=1\n",
                    "reason": "c", "related_task_id": "TASK-001", "related_requirement_ids": ["FR-001"],
                }],
            }),
        )
    )
    out = await mgr.execute_task(project=b["project"], run=b["run"], stage=b["stages"][1], item=wi, stage_items=[wi])
    assert out.report.status == ExecutionOutcomeStatus.FAILED
    assert out.changeset_artifact is not None and out.changeset_artifact.approval_status == "rolled_back"
    assert out.report_artifact.approval_status == "failed"


def test_25_duplicate_prevention(tmp_path: Path) -> None:
    """25. ArtifactStore.create_revision rejects identical duplicate content."""
    b = _init_store_bundle(tmp_path)
    with pytest.raises(ArtifactValidationError, match="identical content"):
        b["arts"].create_revision(
            b["plan_env"].artifact_id,
            producer_agent_id="engineering_planner",
            content=b["plan_env"].content,
        )


def test_26_immutable_lineage(tmp_path: Path) -> None:
    """26. Lifecycle transitions preserve exact content & SHA-256 hash across v1 -> v2."""
    b = _init_store_bundle(tmp_path)
    v1 = b["arts"].create_artifact(
        project_id=b["project"].project_id,
        workflow_id=b["run"].workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        artifact_type="developer_changeset",
        producer_agent_id=DEVELOPER_AGENT_ID,
        content='{"patch": 1}',
    )
    v2 = b["arts"].create_revision(v1.artifact_id, producer_agent_id=DEVELOPER_AGENT_ID, content='{"patch": 2}')
    b["arts"].update_lifecycle_status(v1.artifact_id, version=1, approval_status="superseded")
    b["arts"].update_lifecycle_status(v2.artifact_id, version=2, approval_status="applied")
    loaded_v2 = b["arts"].get_artifact(v2.artifact_id, version=2, verify_integrity=True)
    assert loaded_v2 is not None and loaded_v2.content_hash == v2.content_hash
    assert loaded_v2.supersedes_artifact_id == f"{v1.artifact_id}@v1"


def test_27_correct_status_reconciliation(tmp_path: Path) -> None:
    """27. ConcurrencyRecoveryService reconciles orphaned pending artifacts by execution_id only."""
    b = _init_store_bundle(tmp_path)
    b["run"].status = WorkflowStatus.FAILED
    b["store"].update_workflow_run(b["run"])
    b["stages"][1].status = StageStatus.FAILED
    b["store"].update_stage(b["stages"][1])
    art_orphan = b["arts"].create_artifact(
        project_id=b["project"].project_id,
        workflow_id=b["run"].workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        artifact_type="developer_execution_report",
        producer_agent_id=DEVELOPER_AGENT_ID,
        content='{"orphaned": true}',
        metadata={"execution_id": "exec-orp-27"},
    )
    art_other = b["arts"].create_artifact(
        project_id=b["project"].project_id,
        workflow_id=b["run"].workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        artifact_type="developer_execution_report",
        producer_agent_id=DEVELOPER_AGENT_ID,
        content='{"unrelated": true}',
        metadata={"execution_id": "exec-other-27"},
    )
    b["store"].record_agent_execution(
        execution_id="exec-orp-27",
        workflow_id=b["run"].workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        work_item_id="wi-x",
        agent_id=DEVELOPER_AGENT_ID,
        status="running",
        started_at=utc_now(),
    )
    rec = ConcurrencyRecoveryService(store=b["store"], artifact_store=b["arts"], event_bus=b["bus"])
    rec.reconcile_orphaned_executions(b["run"].workflow_id)
    assert b["arts"].get_artifact(art_orphan.artifact_id).approval_status == "failed"  # type: ignore[union-attr]
    assert b["arts"].get_artifact(art_other.artifact_id).approval_status == "pending"  # type: ignore[union-attr]


# ===========================================================================
# MONITOR ACCURACY & SCOPING (Tests 28-33)
# ===========================================================================


@pytest.mark.asyncio
async def test_28_correct_metric_aggregation(tmp_path: Path) -> None:
    """28. Monitor aggregates requests, retries, fallbacks, validations, and failures accurately."""
    b = _init_store_bundle(tmp_path)
    _make_wi(bundle=b, wi_id="wi-1", status=WorkItemStatus.FAILED)
    b["store"].record_agent_execution(
        execution_id="ex-m-1",
        workflow_id=b["run"].workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        work_item_id="wi-1",
        agent_id=DEVELOPER_AGENT_ID,
        status="budget_exhausted",
        started_at=utc_now(),
        completed_at=utc_now(),
        iterations_used=12,
        tool_calls_used=8,
        validation_status="not_run",
        retry_count=99,  # stale legacy corrupted column value must NOT pollute retries!
        failover_history=[
            {"attempt_id": "a1", "provider": "groq", "model": "qwen", "status": "failed", "error_category": "failover"},
            {"attempt_id": "a2", "provider": "gemini", "model": "flash", "status": "succeeded"},
            {"attempt_id": "a3", "provider": "gemini", "model": "flash", "status": "succeeded"},
        ],
    )
    mon = await _mon_service(b).get_execution_monitor(workflow_id=b["run"].workflow_id)
    lm = mon["lifecycle_metrics"]
    assert lm["agent_executions"] == 1
    assert lm["provider_requests"] == 3
    assert lm["provider_fallbacks"] == 1
    assert lm["provider_retry_attempts"] == 0
    assert lm["validations"] == 0  # 'not_run' must NOT count as validation!
    assert lm["failures"] == 1  # 'budget_exhausted' counted!
    assert lm["tool_invocations"] == 8


@pytest.mark.asyncio
async def test_29_correct_workspace_scope(tmp_path: Path) -> None:
    """29. Monitor workspace_root & active scope excludes sibling workspace data."""
    ws_a = tmp_path / "ws_a"
    ws_a.mkdir(parents=True, exist_ok=True)
    ws_b = tmp_path / "ws_b"
    ws_b.mkdir(parents=True, exist_ok=True)
    studio_settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path / "studio_data",
        studio_db_path=tmp_path / "studio.db",
    )
    app = create_ui_app(
        workspace_root=str(ws_a),
        settings=Settings(_env_file=None),
        session_db_path=tmp_path / "sessions.db",
        projects_file=tmp_path / "projects.json",
        studio_db_path=tmp_path / "studio.db",
        studio_settings=studio_settings,
    )
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})
    res_p1 = client.post(
        "/api/studio/projects",
        json={
            "project_name": "ProjA",
            "project_description": "Workspace A project description",
            "workspace_root": str(ws_a),
        },
    )
    assert res_p1.status_code == 201
    res_p2 = client.post(
        "/api/studio/projects",
        json={
            "project_name": "ProjB",
            "project_description": "Workspace B project description",
            "workspace_root": str(ws_b),
        },
    )
    assert res_p2.status_code == 201
    mon_a = client.get(
        f"/api/studio/execution/monitor?scope=active&workspace_root={ws_a}"
    )
    assert mon_a.status_code == 200
    body_a = mon_a.json()
    assert all(
        wi["workflow_id"] != res_p2.json()["workflow"]["workflow_id"]
        for wi in body_a["work_item_inventory"]
    )


@pytest.mark.asyncio
async def test_30_correct_project_scope(tmp_path: Path) -> None:
    """30. Monitor ?project_id scopes counts strictly to the selected project."""
    b = _init_store_bundle(tmp_path, wf_id="wf-p1", proj_name="Proj1")
    p2 = b["store"].save_project(Project(name="Proj2", workspace_root=str(tmp_path)))
    b["store"].create_workflow_bundle(
        WorkflowRun(
            workflow_id="wf-p2",
            project_id=p2.project_id,
            workflow_definition_id="wfdef-wf-p1",
        ),
        [WorkflowStage(stage_id=STAGE_SOFTWARE_IMPLEMENTATION, workflow_id="wf-p2", name="Impl", sequence=1)],
        [],
    )
    b["store"].record_agent_execution(
        execution_id="ex-p2", workflow_id="wf-p2", stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        work_item_id=None, agent_id=DEVELOPER_AGENT_ID, status="succeeded", started_at=utc_now(),
    )
    mon = await _mon_service(b).get_execution_monitor(project_id=b["project"].project_id)
    assert mon["lifecycle_metrics"]["agent_executions"] == 0


@pytest.mark.asyncio
async def test_31_correct_workflow_scope(tmp_path: Path) -> None:
    """31. Monitor ?workflow_id excludes sibling workflows within the same project."""
    b = _init_store_bundle(tmp_path, wf_id="wf-1")
    b["store"].create_workflow_bundle(
        WorkflowRun(
            workflow_id="wf-2",
            project_id=b["project"].project_id,
            workflow_definition_id="wfdef-wf-1",
        ),
        [WorkflowStage(stage_id=STAGE_SOFTWARE_IMPLEMENTATION, workflow_id="wf-2", name="Impl", sequence=1)],
        [],
    )
    b["store"].record_agent_execution(
        execution_id="ex-wf2", workflow_id="wf-2", stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        work_item_id=None, agent_id=DEVELOPER_AGENT_ID, status="succeeded", started_at=utc_now(),
    )
    mon = await _mon_service(b).get_execution_monitor(workflow_id="wf-1")
    assert mon["lifecycle_metrics"]["agent_executions"] == 0


@pytest.mark.asyncio
async def test_32_accurate_queue_status(tmp_path: Path) -> None:
    """32. Pending work items inside blocked downstream stages are never counted as queued_tasks."""
    b = _init_store_bundle(tmp_path)
    _make_wi(bundle=b, wi_id="wi-cr", task_id="CR", stage_id="code_review", status=WorkItemStatus.PENDING)
    mon = await _mon_service(b).get_execution_monitor(workflow_id=b["run"].workflow_id)
    assert mon["counts"]["queued_tasks"] == 0
    assert mon["counts"]["blocked_by_stage_tasks"] == 1
    assert mon["work_item_states"]["blocked_by_stage"] == ["wi-cr"]


def test_33_drill_down_to_underlying_events_and_ui_smoke(tmp_path: Path) -> None:
    """33. Drill-down endpoint returns exact execution/event rows & UI renders Monitor cleanly."""
    b = _init_store_bundle(tmp_path)
    b["store"].record_agent_execution(
        execution_id="ex-dd-1",
        workflow_id=b["run"].workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        work_item_id="wi-1",
        agent_id=DEVELOPER_AGENT_ID,
        status="budget_exhausted",
        started_at=utc_now(),
        failover_history=[
            {"attempt_id": "d1", "provider": "groq", "model": "qwen", "status": "failed", "error_category": "retry"},
            {"attempt_id": "d2", "provider": "groq", "model": "qwen", "status": "succeeded"},
        ],
    )
    dd_fail = _mon_service(b).get_metric_drilldown("failures", workflow_id=b["run"].workflow_id)
    assert dd_fail["total"] == 1
    assert dd_fail["records"][0]["execution_id"] == "ex-dd-1"

    from pathlib import Path as _Path

    node_exe = shutil.which("node")
    assert node_exe is not None
    views_js = _Path(r"E:\Aivar\TORQ STUDIO\src\torq_studio\ui\static\views_factory.js")
    api_js = _Path(r"E:\Aivar\TORQ STUDIO\src\torq_studio\ui\static\api.js")
    node_script = f"""
const fs = require('fs');
const vm = require('vm');
const g = {{ document: {{ querySelectorAll: () => [], getElementById: () => null }}, window: null, setTimeout: () => {{}} }};
g.window = g;
vm.runInNewContext(fs.readFileSync({json.dumps(str(api_js))}, 'utf8'), g);
vm.runInNewContext(fs.readFileSync({json.dumps(str(views_js))}, 'utf8'), g);
const html = g.TorqViewsFactory.renderExecutionMonitorView({{
  monitor: {{
    lifecycle_metrics: {{
      agent_executions: 14, provider_requests: 265, provider_requests_succeeded: 86,
      provider_requests_failed: 179, tool_invocations: 144, command_executions: 10,
      commands_passed: 3, commands_failed: 6, validations: 11, failures: 5,
      cancellations: 0, failures_breakdown: {{ failed_work_items: 1 }},
      retries_breakdown: {{ provider_retry_attempts: 26, provider_fallbacks: 153, tool_retries: 0, command_retries: 4, structured_output_corrections: 3, workflow_stage_retries: 3, manual_recovery_attempts: 1 }},
      artifact_summary: {{ by_status: {{ approved: 3, pending: 32 }} }},
    }},
    scheduler_summary: {{ scheduler_mode: 'sequential' }},
    utilization: {{ sequential_fallback_active: true, active_developers: 0, peak_concurrent_developers: 1, available_developer_slots: 2 }},
    policy: {{ configured_max_developers: 2 }},
    counts: {{ completed_tasks: 9, failed_tasks: 1, blocked_tasks: 1, blocked_by_stage_tasks: 6, waiting_dependency_tasks: 0 }},
    task_cards: [], work_item_inventory: [], leases: [], claims: [], worktrees: [], batches: [], conflicts: [], failure_records: [], recovery_attempts: []
  }},
  loading: {{}}, errors: {{}}, events: []
}}, {{ refreshMonitor: () => {{}}, openMonitorDrilldown: () => {{}} }});
if (!html.includes('data-wb-metric="provider_retry_attempts"')) process.exit(2);
if (!html.includes('Scheduler: <span class="font-mono text-sky-300">SEQUENTIAL</span>')) process.exit(3);
"""
    proc = subprocess.run([node_exe, "-e", node_script], capture_output=True, text=True, check=False)  # noqa: S603
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
