"""Unit tests for DeveloperExecutionManager plan gates, correction, rollback, and artifacts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.errors import SandboxNotAvailableError
from torq_code.execution.contracts import SandboxResult, SandboxStatus
from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.config import StudioSettings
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
from torq_studio.orchestration.approval_manager import ApprovalManager
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import (
    Project,
    StageDefinition,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
    WorkItem,
)
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore

if TYPE_CHECKING:
    from torq_studio.development.command_policy import CommandPolicy


def _approved_plan_dict(*, ready: bool = True) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "art-req-1",
        "source_requirements_version": 1,
        "source_architecture_artifact_id": "art-arch-1",
        "source_architecture_version": 1,
        "executive_summary": {
            "implementation_strategy": "Implement core module and pytest check.",
            "delivery_stages": ["Core"],
            "key_dependencies": [],
            "important_risks": [],
        },
        "epics": [
            {
                "epic_id": "EPIC-001",
                "title": "Math Core",
                "objective": "Provide arithmetic helpers.",
                "scope": "src/calc.py",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "tasks": [
            {
                "task_id": "TASK-001",
                "epic_id": "EPIC-001",
                "title": "Implement add function",
                "description": "Write add(a, b) in calc.py.",
                "technical_instructions": "Create calc.py with add(a, b).",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": [],
                "expected_inputs": ["a, b"],
                "expected_outputs": ["calc.py"],
                "acceptance_criteria": ["add(2, 3) == 5"],
                "suggested_tests": ["pytest tests/test_calc.py"],
                "priority": "HIGH",
                "complexity": "SMALL",
                "risk_notes": "Handle integer addition.",
                "verification_requirements": ["pytest passes"],
            }
        ],
        "dependency_graph": {"TASK-001": []},
        "implementation_sequence": ["TASK-001"],
        "execution_levels": [["TASK-001"]],
        "testing_strategy": {
            "unit_tests": ["test_calc.py"],
            "integration_tests": [],
            "api_tests": [],
            "security_tests": [],
            "performance_checks": [],
            "end_to_end_tests": [],
            "acceptance_verification": ["Verify FR-001"],
        },
        "milestones": [
            {
                "milestone_id": "MS-001",
                "goal": "Core math ready",
                "included_epic_ids": ["EPIC-001"],
                "completion_criteria": ["Unit tests green"],
                "dependencies": [],
            }
        ],
        "risk_mitigation_plan": [],
        "requirement_coverage": [
            {
                "requirement_id": "FR-001",
                "planned": True,
                "task_ids": ["TASK-001"],
                "acceptance_criteria": ["add(2, 3) == 5"],
                "verification_activities": ["pytest"],
            }
        ],
        "unplanned_requirements": [],
        "readiness_report": {
            "planning_completeness": "complete" if ready else "partial",
            "unresolved_decisions": [] if ready else ["Unconfirmed requirement"],
            "unplanned_requirements": [],
            "external_dependencies": [],
            "risks_requiring_human_intervention": [],
            "ready_for_developer_execution": ready,
        },
    }


def _setup_manager(
    tmp_path: Path,
    *,
    approve_plan: bool = True,
    plan_ready: bool = True,
    enabled: bool = True,
    sandbox_mock: DockerSandboxManager | None = None,
    max_correction_cycles: int | None = None,
) -> tuple[
    FactoryStore,
    ArtifactStore,
    ModelGateway,
    DeveloperExecutionManager,
    Project,
    WorkflowRun,
    WorkflowStage,
    WorkItem,
    str,
]:
    ws = tmp_path / "app_repo"
    ws.mkdir(parents=True, exist_ok=True)
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    store = FactoryStore(settings=settings)
    art_store = ArtifactStore(store, settings=settings)
    bus = WorkflowEventBus(store)
    approvals = ApprovalManager(store, art_store, bus)

    gw = ModelGateway(settings)
    reg = register_developer_agent(settings=settings, gateway=gw, enabled=enabled)

    project = store.save_project(Project(name="App", workspace_root=str(ws)))
    wf_def = store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="wfdef-dev",
            name="Dev",
            stages=[
                StageDefinition(
                    stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
                    name="Implementation",
                    sequence=1,
                    assigned_agent_id=DEVELOPER_AGENT_ID,
                )
            ],
        )
    )
    run = WorkflowRun(
        workflow_id="wf-dev-1",
        project_id=project.project_id,
        workflow_definition_id=wf_def.workflow_definition_id,
    )
    stage = WorkflowStage(
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        workflow_id=run.workflow_id,
        name="Implementation",
        sequence=1,
        assigned_agent_id=DEVELOPER_AGENT_ID,
    )
    upstream_run = WorkflowRun(
        workflow_id="wf-plan-upstream",
        project_id=project.project_id,
        workflow_definition_id=wf_def.workflow_definition_id,
    )
    upstream_stage = WorkflowStage(
        stage_id="engineering_planning",
        workflow_id=upstream_run.workflow_id,
        name="Planning",
        sequence=1,
    )
    store.create_workflow_bundle(upstream_run, [upstream_stage], [])
    plan_env = art_store.create_artifact(
        project_id=project.project_id,
        workflow_id="wf-plan-upstream",
        stage_id="engineering_planning",
        artifact_type="engineering_plan",
        producer_agent_id="engineering_planner",
        content=json.dumps(_approved_plan_dict(ready=plan_ready)),
        artifact_id="art-plan-1",
    )
    if approve_plan:
        apr = approvals.create_approval_request(
            workflow_id=upstream_run.workflow_id,
            stage_id="engineering_planning",
            artifact_id=plan_env.artifact_id,
            artifact_version=1,
        )
        approvals.approve(apr.approval_id, actor_type="user", actor_id="kalai")

    t_input = DeveloperTaskInput(
        project_id=project.project_id,
        workflow_id=run.workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        work_item_id="wi-task-1",
        execution_id="pending",
        engineering_plan_artifact_id=plan_env.artifact_id,
        engineering_plan_version=1,
        task_id="TASK-001",
        task_description="Write add(a, b)",
        technical_instructions="Create calc.py",
        acceptance_criteria=["add(2, 3) == 5"],
        related_requirement_ids=["FR-001"],
        related_component_ids=["COMP-001"],
        expected_outputs=["calc.py"],
        target_files=["calc.py"],
        allowed_workspace_roots=[str(ws)],
        validation_commands=[
            StructuredCommandRequest(
                executable="pytest",
                arguments=["-v"],
                purpose="Run test suite",
                related_task_id="TASK-001",
            )
        ],
    )
    wi = WorkItem(
        work_item_id="wi-task-1",
        workflow_id=run.workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        title="TASK-001",
        assigned_agent_id=DEVELOPER_AGENT_ID,
        input_payload=t_input.model_dump(mode="json"),
    )
    store.create_workflow_bundle(run, [stage], [wi])

    sbx = sandbox_mock or DockerSandboxManager()

    def _sbx_factory(cp: CommandPolicy, guard: Any) -> SandboxRunner:
        return SandboxRunner(cp, guard, sandbox_manager=sbx)

    mgr = DeveloperExecutionManager(
        settings=settings,
        registry=reg,
        store=store,
        artifact_store=art_store,
        event_bus=bus,
        sandbox_runner_factory=_sbx_factory,
        max_correction_cycles=max_correction_cycles,
    )
    return store, art_store, gw, mgr, project, run, stage, wi, plan_env.artifact_id


def test_execution_budgets_are_clamped_to_global_settings(tmp_path: Path) -> None:
    """Developer-requested command, correction, and patch budgets cannot exceed global limits."""
    _, _, _, manager, *_ = _setup_manager(tmp_path, max_correction_cycles=99)
    capped = DeveloperExecutionManager(
        settings=manager.settings,
        registry=manager.registry,
        store=manager.store,
        artifact_store=manager.artifact_store,
        event_bus=manager.events,
        max_correction_cycles=99,
        max_applied_changesets=99,
        max_command_executions=99,
    )

    assert capped.max_correction_cycles == manager.settings.max_developer_correction_cycles
    assert capped.max_applied_changesets == manager.settings.max_applied_changesets_per_task
    assert capped.max_command_executions == manager.settings.max_command_executions_per_task


@pytest.mark.asyncio
async def test_execution_manager_blocks_unapproved_unready_unknown_and_disabled(
    tmp_path: Path,
) -> None:
    """All plan/agent/task authorization gates fail closed without invoking model."""
    for kwargs in (
        {"approve_plan": False},
        {"approve_plan": True, "plan_ready": False},
        {"approve_plan": True, "enabled": False},
    ):
        sub_dir = tmp_path / ("_".join(f"{k}{v}" for k, v in kwargs.items()))
        _, _, gw, mgr, proj, run, stage, wi, _ = _setup_manager(sub_dir, **kwargs)
        gw.complete = AsyncMock()  # type: ignore[method-assign]
        out = await mgr.execute_task(
            project=proj, run=run, stage=stage, item=wi, stage_items=[wi]
        )
        assert out.report.status == ExecutionOutcomeStatus.FAILED
        gw.complete.assert_not_called()

    # Unknown task ID
    _, _, gw2, mgr2, proj2, run2, stage2, wi2, _ = _setup_manager(tmp_path / "unk_task")
    gw2.complete = AsyncMock()  # type: ignore[method-assign]
    wi2.input_payload["task_id"] = "TASK-999"
    out2 = await mgr2.execute_task(
        project=proj2, run=run2, stage=stage2, item=wi2, stage_items=[wi2]
    )
    assert out2.report.status == ExecutionOutcomeStatus.FAILED
    assert any("does not exist" in d for d in out2.report.failure_details)
    gw2.complete.assert_not_called()


@pytest.mark.asyncio
async def test_bounded_self_correction_revises_changeset_and_succeeds(tmp_path: Path) -> None:
    """Failing sandbox test triggers 1 bounded correction, creates v2 changeset, and passes."""
    sbx = DockerSandboxManager()
    sbx.execute_job = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            SandboxResult(
                status=SandboxStatus.FAILED,
                exit_code=1,
                stdout="",
                stderr="AssertionError: expected 5 got 4",
                duration_ms=20.0,
            ),
            SandboxResult(
                status=SandboxStatus.SUCCESS,
                exit_code=0,
                stdout="1 passed",
                stderr="",
                duration_ms=15.0,
            ),
        ]
    )
    store, art_store, gw, mgr, proj, run, stage, wi, _ = _setup_manager(
        tmp_path, sandbox_mock=sbx, max_correction_cycles=2
    )
    ws = Path(proj.workspace_root)
    (ws / "calc.py").write_text("def add(a, b):\n    return 0\n", encoding="utf-8", newline="\n")
    from torq_studio.development.contracts import compute_sha256_text

    v0_hash = compute_sha256_text("def add(a, b):\n    return 0\n")
    buggy_code = "def add(a, b):\n    return a - b\n"
    buggy_hash = compute_sha256_text(buggy_code)
    fixed_code = "def add(a, b):\n    return a + b\n"

    gw.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(
                    {
                        "schema_version": "1.0.0",
                        "task_id": "TASK-001",
                        "implementation_summary": "Initial attempt.",
                        "proposed_changes": [
                            {
                                "relative_path": "calc.py",
                                "operation": "UPDATE",
                                "expected_original_sha256": v0_hash,
                                "new_content": buggy_code,
                                "reason": "Add add()",
                                "related_task_id": "TASK-001",
                                "related_requirement_ids": ["FR-001"],
                            }
                        ],
                    }
                ),
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(
                    {
                        "schema_version": "1.0.0",
                        "task_id": "TASK-001",
                        "implementation_summary": "Fixed subtraction bug to addition.",
                        "proposed_changes": [
                            {
                                "relative_path": "calc.py",
                                "operation": "UPDATE",
                                "expected_original_sha256": buggy_hash,
                                "new_content": fixed_code,
                                "reason": "Fix addition operator",
                                "related_task_id": "TASK-001",
                                "related_requirement_ids": ["FR-001"],
                            }
                        ],
                    }
                ),
            ),
        ]
    )

    out = await mgr.execute_task(
        project=proj, run=run, stage=stage, item=wi, stage_items=[wi]
    )
    assert out.report.status == ExecutionOutcomeStatus.SUCCEEDED
    assert out.report.retry_count == 1
    assert (ws / "calc.py").read_text(encoding="utf-8") == fixed_code
    assert out.changeset_artifact is not None
    versions = art_store.list_artifacts(
        workflow_id=run.workflow_id, artifact_type="developer_changeset", latest_only=False
    )
    assert [v.version for v in versions] == [1, 2]
    assert out.report_artifact is not None
    assert out.validation_artifact is not None


@pytest.mark.asyncio
async def test_correction_exhaustion_rolls_back_and_docker_missing_fails_closed(
    tmp_path: Path,
) -> None:
    """Exhausting correction rolls back workspace; missing Docker sets REQUIRES_ATTENTION."""
    # 1. Exhaustion -> rollback to original baseline
    sbx_fail = DockerSandboxManager()
    sbx_fail.execute_job = AsyncMock(  # type: ignore[method-assign]
        return_value=SandboxResult(
            status=SandboxStatus.FAILED, exit_code=1, stdout="", stderr="still failing"
        )
    )
    _, _, gw1, mgr1, proj1, run1, st1, wi1, _ = _setup_manager(
        tmp_path / "exhaust", sandbox_mock=sbx_fail, max_correction_cycles=1
    )
    ws1 = Path(proj1.workspace_root)
    (ws1 / "calc.py").write_text("def add(a, b):\n    return 0\n", encoding="utf-8", newline="\n")
    from torq_studio.development.contracts import compute_sha256_text

    h0 = compute_sha256_text("def add(a, b):\n    return 0\n")
    b1 = "def add(a, b):\n    return 1\n"
    h1 = compute_sha256_text(b1)
    b2 = "def add(a, b):\n    return 2\n"

    gw1.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(
                    {
                        "schema_version": "1.0.0",
                        "task_id": "TASK-001",
                        "implementation_summary": "Attempt 1",
                        "proposed_changes": [
                            {
                                "relative_path": "calc.py",
                                "operation": "UPDATE",
                                "expected_original_sha256": h0,
                                "new_content": b1,
                                "reason": "Try 1",
                                "related_task_id": "TASK-001",
                                "related_requirement_ids": ["FR-001"],
                            }
                        ],
                    }
                ),
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(
                    {
                        "schema_version": "1.0.0",
                        "task_id": "TASK-001",
                        "implementation_summary": "Attempt 2",
                        "proposed_changes": [
                            {
                                "relative_path": "calc.py",
                                "operation": "UPDATE",
                                "expected_original_sha256": h1,
                                "new_content": b2,
                                "reason": "Try 2",
                                "related_task_id": "TASK-001",
                                "related_requirement_ids": ["FR-001"],
                            }
                        ],
                    }
                ),
            ),
        ]
    )
    out1 = await mgr1.execute_task(
        project=proj1, run=run1, stage=st1, item=wi1, stage_items=[wi1]
    )
    assert out1.report.status == ExecutionOutcomeStatus.FAILED
    assert (ws1 / "calc.py").read_text(encoding="utf-8") == "def add(a, b):\n    return 0\n"

    # 2. Missing Docker fails closed + rolls back unverified writes
    sbx_missing = DockerSandboxManager()
    sbx_missing.execute_job = AsyncMock(  # type: ignore[method-assign]
        side_effect=SandboxNotAvailableError("Docker not running")
    )
    _, _, gw2, mgr2, proj2, run2, st2, wi2, _ = _setup_manager(
        tmp_path / "nodocker", sandbox_mock=sbx_missing
    )
    ws2 = Path(proj2.workspace_root)
    (ws2 / "calc.py").write_text("def add(a, b):\n    return 0\n", encoding="utf-8", newline="\n")
    gw2.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text=json.dumps(
                {
                    "schema_version": "1.0.0",
                    "task_id": "TASK-001",
                    "implementation_summary": "Try without docker",
                    "proposed_changes": [
                        {
                            "relative_path": "calc.py",
                            "operation": "UPDATE",
                            "expected_original_sha256": h0,
                            "new_content": b1,
                            "reason": "Update",
                            "related_task_id": "TASK-001",
                            "related_requirement_ids": ["FR-001"],
                        }
                    ],
                }
            ),
        )
    )
    out2 = await mgr2.execute_task(
        project=proj2, run=run2, stage=st2, item=wi2, stage_items=[wi2]
    )
    assert out2.report.status == ExecutionOutcomeStatus.REQUIRES_ATTENTION
    assert out2.requires_human_attention is True
    assert (ws2 / "calc.py").read_text(encoding="utf-8") == "def add(a, b):\n    return 0\n"
