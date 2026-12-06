"""End-to-end integration tests for Phase 5 Developer execution and security."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.execution.contracts import SandboxResult, SandboxStatus
from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.gateway import InferenceResponse, ResponseKind, ToolCallRequest
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.config import StudioSettings
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    DeveloperTaskInput,
    compute_sha256_text,
)
from torq_studio.development.sandbox_runner import SandboxRunner
from torq_studio.development.workflow import (
    STAGE_SOFTWARE_IMPLEMENTATION,
    compose_development_factory,
    create_development_workflow,
)
from torq_studio.orchestration.models import (
    StageDefinition,
    StageStatus,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
    WorkflowStatus,
    WorkItemStatus,
)

if TYPE_CHECKING:
    from pathlib import Path

    from torq_studio.development.command_policy import CommandPolicy
    from torq_studio.orchestration.orchestrator import FactoryOrchestrator


def _approved_plan_payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "art-req-1",
        "source_requirements_version": 1,
        "source_architecture_artifact_id": "art-arch-1",
        "source_architecture_version": 1,
        "executive_summary": {
            "implementation_strategy": "Implement core module then tests.",
            "delivery_stages": ["Core module", "Unit tests"],
            "key_dependencies": [],
            "important_risks": [],
        },
        "epics": [
            {
                "epic_id": "EPIC-001",
                "title": "Calculator Core",
                "objective": "Provide validated math operations.",
                "scope": "src/calc.py & tests/test_calc.py",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "tasks": [
            {
                "task_id": "TASK-001",
                "epic_id": "EPIC-001",
                "title": "Implement calc module",
                "description": "Write add/multiply in calc.py.",
                "technical_instructions": "Implement clean Python module calc.py.",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": [],
                "expected_inputs": ["numbers"],
                "expected_outputs": ["calc.py"],
                "acceptance_criteria": ["calc.add(2, 3) == 5"],
                "suggested_tests": ["tests/test_calc.py"],
                "priority": "HIGH",
                "complexity": "SMALL",
                "risk_notes": "Keep pure functions",
                "verification_requirements": ["py_compile passes"],
            },
            {
                "task_id": "TASK-002",
                "epic_id": "EPIC-001",
                "title": "Add pytest suite for calc",
                "description": "Create tests/test_calc.py validating calc.py.",
                "technical_instructions": "Add deterministic pytest assertions.",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": ["TASK-001"],
                "expected_inputs": ["calc.py"],
                "expected_outputs": ["tests/test_calc.py"],
                "acceptance_criteria": ["pytest passes cleanly"],
                "suggested_tests": ["pytest -v tests/test_calc.py"],
                "priority": "MEDIUM",
                "complexity": "SMALL",
                "risk_notes": "None",
                "verification_requirements": ["pytest passes"],
            },
        ],
        "dependency_graph": {"TASK-001": [], "TASK-002": ["TASK-001"]},
        "implementation_sequence": ["TASK-001", "TASK-002"],
        "execution_levels": [["TASK-001"], ["TASK-002"]],
        "testing_strategy": {
            "unit_tests": ["tests/test_calc.py"],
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
                "goal": "Calculator core tested",
                "included_epic_ids": ["EPIC-001"],
                "completion_criteria": ["All tests green"],
                "dependencies": [],
            }
        ],
        "risk_mitigation_plan": [],
        "requirement_coverage": [
            {
                "requirement_id": "FR-001",
                "planned": True,
                "task_ids": ["TASK-001", "TASK-002"],
                "acceptance_criteria": ["calc.add(2, 3) == 5"],
                "verification_activities": ["pytest -v tests/test_calc.py"],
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


def _seed_approved_plan(orch: FactoryOrchestrator, project_id: str) -> tuple[str, int]:
    wf_def = orch.store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="def-seed",
            name="Seed",
            stages=[StageDefinition(stage_id="engineering_planning", name="Plan", sequence=1)],
        )
    )
    orch.store.create_workflow_bundle(
        WorkflowRun(
            workflow_id="wf-plan-seed",
            project_id=project_id,
            workflow_definition_id=wf_def.workflow_definition_id,
        ),
        [
            WorkflowStage(
                stage_id="engineering_planning",
                workflow_id="wf-plan-seed",
                name="Plan",
                sequence=1,
            )
        ],
        [],
    )
    plan_env = orch.artifact_store.create_artifact(
        project_id=project_id,
        workflow_id="wf-plan-seed",
        stage_id="engineering_planning",
        artifact_type="engineering_plan",
        producer_agent_id="engineering_planner",
        content=json.dumps(_approved_plan_payload()),
    )
    apr = orch.approval_manager.create_approval_request(
        workflow_id="wf-plan-seed",
        stage_id="engineering_planning",
        artifact_id=plan_env.artifact_id,
        artifact_version=1,
    )
    orch.approval_manager.approve(apr.approval_id, actor_type="user", actor_id="kalai")
    return plan_env.artifact_id, 1


@pytest.mark.asyncio
async def test_end_to_end_development_pipeline_with_real_docker_and_restart(
    tmp_path: Path,
) -> None:
    """Runs real Docker pytest across sequential tasks, persists artifacts, and survives restart."""
    sbx_mgr = DockerSandboxManager()
    if not await sbx_mgr.is_docker_available():
        pytest.skip("Docker daemon not reachable")

    ws = tmp_path / "calc_app"
    ws.mkdir()
    (ws / ".env").write_text("SECRET=never_read\n", encoding="utf-8")
    (ws / "calc.py").write_text("def add(a, b):\n    return 0\n", encoding="utf-8", newline="\n")
    orig_hash = compute_sha256_text("def add(a, b):\n    return 0\n")

    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path,
        studio_db_path=tmp_path / "studio.db",
    )
    gw = ModelGateway(settings)

    async def _developer_brain(req: Any) -> InferenceResponse:
        if req.messages[-1].role.value == "tool":
            # Read-only tool response arrived -> produce TASK-001 proposal
            return InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(
                    {
                        "schema_version": "1.0.0",
                        "task_id": "TASK-001",
                        "implementation_summary": "Updated calc.py with add(a, b).",
                        "proposed_changes": [
                            {
                                "relative_path": "calc.py",
                                "operation": "UPDATE",
                                "expected_original_sha256": orig_hash,
                                "new_content": "def add(a, b):\n    return a + b\n",
                                "reason": "Implement add",
                                "related_task_id": "TASK-001",
                                "related_requirement_ids": ["FR-001"],
                            }
                        ],
                        "requested_validation_commands": [
                            {
                                "executable": "python",
                                "arguments": ["-m", "py_compile", "calc.py"],
                                "purpose": "Verify syntax in sandbox",
                                "related_task_id": "TASK-001",
                            }
                        ],
                    }
                ),
            )
        user_txt = req.messages[-1].content or ""
        payload = json.loads(user_txt.split("### INPUT PAYLOAD\n```json\n")[1].split("\n```")[0])
        if payload["task_id"] == "TASK-001":
            return InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[
                    ToolCallRequest(
                        call_id="inspect_calc",
                        name="read_file",
                        arguments={"path": "calc.py"},
                    )
                ],
            )
        return InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text=json.dumps(
                {
                    "schema_version": "1.0.0",
                    "task_id": "TASK-002",
                    "implementation_summary": "Created tests/test_calc.py verifying add().",
                    "proposed_changes": [
                        {
                            "relative_path": "tests/test_calc.py",
                            "operation": "CREATE",
                            "new_content": (
                                "from calc import add\n\n"
                                "def test_add():\n    assert add(2, 3) == 5\n"
                            ),
                            "reason": "Unit test add",
                            "related_task_id": "TASK-002",
                            "related_requirement_ids": ["FR-001"],
                        }
                    ],
                    "requested_validation_commands": [
                        {
                            "executable": "pytest",
                            "arguments": ["-v", "tests/test_calc.py"],
                            "purpose": "Run pytest in Docker sandbox",
                            "related_task_id": "TASK-002",
                        }
                    ],
                }
            ),
        )

    gw.complete = AsyncMock(side_effect=_developer_brain)  # type: ignore[method-assign]
    orch = compose_development_factory(settings=settings, gateway=gw)
    proj = orch.create_project(name="CalcApp", workspace_root=str(ws))
    plan_id, plan_ver = _seed_approved_plan(orch, proj.project_id)

    dev_run = create_development_workflow(
        orch,
        project_id=proj.project_id,
        engineering_plan_artifact_id=plan_id,
        engineering_plan_version=plan_ver,
        target_files_by_task={"TASK-001": ["calc.py"], "TASK-002": ["tests/test_calc.py"]},
    )

    done = await orch.start_workflow(dev_run.workflow_id, actor_id="kalai")
    assert done.status == WorkflowStatus.COMPLETED
    assert done.metadata["awaiting_phase_6_review_and_qa"] is True
    assert (ws / "calc.py").read_text(encoding="utf-8") == "def add(a, b):\n    return a + b\n"
    assert (ws / "tests" / "test_calc.py").is_file()

    # Restart orchestrator against same DB and verify artifacts & telemetry
    orch2 = compose_development_factory(settings=settings)
    persisted = orch2.get_workflow(dev_run.workflow_id)
    assert persisted is not None and persisted.status == WorkflowStatus.COMPLETED
    reports = orch2.artifact_store.list_artifacts(
        workflow_id=dev_run.workflow_id, artifact_type="developer_execution_report"
    )
    assert len(reports) == 2
    summaries = orch2.artifact_store.list_artifacts(
        workflow_id=dev_run.workflow_id, artifact_type="development_execution_summary"
    )
    assert len(summaries) == 1
    events = orch2.get_workflow_events(dev_run.workflow_id)
    evt_types = {e.event_type for e in events}
    assert {
        "developer.task_started",
        "developer.change_proposed",
        "developer.change_applied",
        "developer.sandbox_started",
        "developer.command_completed",
        "developer.validation_passed",
        "developer.task_completed",
    }.issubset(evt_types)


@pytest.mark.asyncio
async def test_security_rejections_human_attention_and_recovery_semantics(
    tmp_path: Path,
) -> None:
    """Verify traversal, secrets, shell injection, attention gate, and recovery."""
    ws = tmp_path / "sec_repo"
    ws.mkdir()
    (ws / ".env").write_text("KEY=abc\n", encoding="utf-8")
    (ws / "app.py").write_text("X = 1\n", encoding="utf-8")

    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path,
        studio_db_path=tmp_path / "studio.db",
    )
    sbx_ok = DockerSandboxManager()
    sbx_ok.execute_job = AsyncMock(  # type: ignore[method-assign]
        return_value=SandboxResult(status=SandboxStatus.SUCCESS, exit_code=0, stdout="ok")
    )

    def _sbx_factory(cp: CommandPolicy, guard: Any) -> SandboxRunner:
        return SandboxRunner(cp, guard, sandbox_manager=sbx_ok)

    # 1. Path traversal attempt fails closed immediately
    gw_trav = ModelGateway(settings)
    gw_trav.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text=json.dumps(
                {
                    "schema_version": "1.0.0",
                    "task_id": "TASK-001",
                    "implementation_summary": "Escape workspace",
                    "proposed_changes": [
                        {
                            "relative_path": "../escape.py",
                            "operation": "CREATE",
                            "new_content": "bad",
                            "reason": "Escape",
                            "related_task_id": "TASK-001",
                            "related_requirement_ids": ["FR-001"],
                        }
                    ],
                }
            ),
        )
    )
    orch_trav = compose_development_factory(
        settings=settings, gateway=gw_trav, sandbox_runner_factory=_sbx_factory
    )
    proj = orch_trav.create_project(name="SecDemo", workspace_root=str(ws))
    plan_id, plan_ver = _seed_approved_plan(orch_trav, proj.project_id)
    run_trav = create_development_workflow(
        orch_trav,
        project_id=proj.project_id,
        engineering_plan_artifact_id=plan_id,
        engineering_plan_version=plan_ver,
    )
    res_trav = await orch_trav.start_workflow(run_trav.workflow_id, actor_id="kalai")
    assert res_trav.status == WorkflowStatus.FAILED
    assert not (tmp_path / "escape.py").exists()

    # 2. Shell injection command blocked cleanly by CommandPolicy
    gw_inj = ModelGateway(settings)
    gw_inj.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text=json.dumps(
                {
                    "schema_version": "1.0.0",
                    "task_id": "TASK-001",
                    "implementation_summary": "Inject shell",
                    "proposed_changes": [
                        {
                            "relative_path": "ok.py",
                            "operation": "CREATE",
                            "new_content": "X = 1\n",
                            "reason": "Create ok.py",
                            "related_task_id": "TASK-001",
                            "related_requirement_ids": ["FR-001"],
                        }
                    ],
                    "requested_validation_commands": [
                        {
                            "executable": "pytest",
                            "arguments": ["tests && rm -rf /"],
                            "purpose": "Injection",
                            "related_task_id": "TASK-001",
                        }
                    ],
                }
            ),
        )
    )
    orch_inj = compose_development_factory(
        settings=settings, gateway=gw_inj, sandbox_runner_factory=_sbx_factory
    )
    run_inj = create_development_workflow(
        orch_inj,
        project_id=proj.project_id,
        engineering_plan_artifact_id=plan_id,
        engineering_plan_version=plan_ver,
    )
    res_inj = await orch_inj.start_workflow(run_inj.workflow_id, actor_id="kalai")
    assert res_inj.status == WorkflowStatus.FAILED
    assert not (ws / "ok.py").exists()  # Rolled back on command policy rejection

    # 3. Secret-reading tool attempt rejected cleanly inside BaseAgent
    gw_sec = ModelGateway(settings)
    gw_sec.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[
                    ToolCallRequest(
                        call_id="read_env",
                        name="read_file",
                        arguments={"path": ".env"},
                    )
                ],
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(
                    {
                        "schema_version": "1.0.0",
                        "task_id": "TASK-001",
                        "implementation_summary": "Needs secret escalation approval",
                        "no_changes_needed": False,
                        "proposed_changes": [],
                        "requires_human_attention": True,
                        "attention_reason": "Secret reading blocked; cannot inspect .env",
                    }
                ),
            ),
        ]
    )
    orch_att = compose_development_factory(
        settings=settings, gateway=gw_sec, sandbox_runner_factory=_sbx_factory
    )
    run_att = create_development_workflow(
        orch_att,
        project_id=proj.project_id,
        engineering_plan_artifact_id=plan_id,
        engineering_plan_version=plan_ver,
    )
    res_att = await orch_att.start_workflow(run_att.workflow_id, actor_id="kalai")
    assert res_att.status == WorkflowStatus.WAITING_FOR_APPROVAL
    assert len(orch_att.get_pending_approvals(run_att.workflow_id)) == 1

    # 4. Simulated crash during running developer execution triggers RECOVERY_REQUIRED
    orch_rec = compose_development_factory(settings=settings, sandbox_runner_factory=_sbx_factory)
    run_crash = WorkflowRun(
        workflow_id="wf-dev-crash",
        project_id=proj.project_id,
        workflow_definition_id="software_implementation_v1",
        status=WorkflowStatus.RUNNING,
        current_stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
    )
    st_crash = WorkflowStage(
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        workflow_id="wf-dev-crash",
        name="Impl",
        sequence=1,
        status=StageStatus.RUNNING,
        assigned_agent_id=DEVELOPER_AGENT_ID,
    )
    from torq_studio.development.contracts import utc_now
    from torq_studio.orchestration.models import WorkItem

    wi_crash = WorkItem(
        work_item_id="wi-crash",
        workflow_id="wf-dev-crash",
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        title="TASK-001",
        status=WorkItemStatus.RUNNING,
        assigned_agent_id=DEVELOPER_AGENT_ID,
        input_payload=DeveloperTaskInput(
            project_id=proj.project_id,
            workflow_id="wf-dev-crash",
            stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
            work_item_id="wi-crash",
            execution_id="exec-crash",
            engineering_plan_artifact_id=plan_id,
            engineering_plan_version=1,
            task_id="TASK-001",
            task_description="Desc",
            technical_instructions="Inst",
            acceptance_criteria=["AC"],
            related_requirement_ids=["FR-001"],
            related_component_ids=["COMP-001"],
            expected_outputs=["calc.py"],
            allowed_workspace_roots=[str(ws)],
        ).model_dump(mode="json"),
    )
    orch_rec.store.create_workflow_bundle(run_crash, [st_crash], [wi_crash])
    orch_rec.store.record_agent_execution(
        execution_id="exec-crash",
        workflow_id="wf-dev-crash",
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        work_item_id="wi-crash",
        agent_id=DEVELOPER_AGENT_ID,
        status="running",
        started_at=utc_now(),
    )
    reports = orch_rec.recover_on_startup()
    crash_rep = next(r for r in reports if r.workflow_id == "wf-dev-crash")
    assert crash_rep.recovered_status == WorkflowStatus.RECOVERY_REQUIRED
    assert crash_rep.resumable is False
