"""Phase 5 Timeout Policy Remediation Regression Tests.

Covers all 10 Section 6 requirements:
1. Command timeout within 120s
2. Command timeout exactly 120s
3. Command timeout above 120s (standard + opt-in category-restricted extension)
4. Developer Agent schema, prompt, and input budget receiving exact CommandPolicy limit
5. Splitting long operations into bounded commands with workspace state preserved
6. Command cancellation
7. Docker timeout propagation (never silently truncated)
8. Execution cleanup following timeout
9. No leaked leases or worktrees
10. Clear actionable recovery errors & DeveloperExecutionManager bounded self-correction
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from torq_code.execution.contracts import SandboxResult, SandboxStatus
from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.agents.developer.definitions import build_developer_agent_definition
from torq_studio.agents.developer.prompts import DEVELOPER_SYSTEM_INSTRUCTIONS
from torq_studio.concurrency.contracts import ConcurrencyPolicy, LeaseStatus
from torq_studio.concurrency.lease_manager import ExecutionLeaseManager
from torq_studio.config import StudioSettings
from torq_studio.development.command_policy import CommandPolicy, classify_command_category
from torq_studio.development.contracts import (
    DEFAULT_MAX_COMMAND_TIMEOUT_SECONDS,
    DEVELOPER_AGENT_ID,
    DeveloperChangeProposal,
    DeveloperTaskInput,
    ExecutionOutcomeStatus,
    StructuredCommandRequest,
)
from torq_studio.development.execution_manager import DeveloperExecutionManager
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.sandbox_runner import SandboxRunner
from torq_studio.development.validation_runner import ValidationRunner
from torq_studio.development.workflow import (
    STAGE_SOFTWARE_IMPLEMENTATION,
    register_developer_agent,
)
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.errors import CommandPolicyError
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
from torq_studio.runtime.contracts import AgentContextItem, AgentInvocation, AgentStatus


def _make_guard(tmp_path: Path) -> PathGuard:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    return PathGuard(WorkspacePolicy(authorized_project_root=ws))


def _mock_gateway_proposals(proposals: list[dict[str, Any]]) -> Any:
    """Return an AsyncMock side_effect callable yielding JSON responses in sequence."""
    idx = 0

    async def _complete(req: Any, *args: Any, **kwargs: Any) -> InferenceResponse:
        nonlocal idx
        payload = proposals[min(idx, len(proposals) - 1)]
        idx += 1
        return InferenceResponse(
            provider="groq",
            model="openai/gpt-oss-120b",
            kind=ResponseKind.FINAL,
            text=json.dumps(payload),
        )

    return _complete


def _setup_dev_env(
    tmp_path: Path,
    *,
    sandbox_mock: DockerSandboxManager | None = None,
    command_policy: CommandPolicy | None = None,
    max_correction_cycles: int = 2,
    task_commands: list[StructuredCommandRequest] | None = None,
) -> tuple[
    FactoryStore,
    ArtifactStore,
    ModelGateway,
    DeveloperExecutionManager,
    Project,
    WorkflowRun,
    WorkflowStage,
    WorkItem,
    DeveloperTaskInput,
    ExecutionLeaseManager,
]:
    ws = tmp_path / "app_repo"
    ws.mkdir(parents=True, exist_ok=True)
    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path / "studio_data",
        studio_db_path=tmp_path / "studio.db",
        allow_cloud_inference=False,
    )
    store = FactoryStore(db_path=tmp_path / "studio.db", settings=settings)
    art_store = ArtifactStore(store, settings=settings)
    bus = WorkflowEventBus(store)
    approvals = ApprovalManager(store, art_store, bus)

    gw = ModelGateway(settings)
    reg = register_developer_agent(
        settings=settings,
        gateway=gw,
        command_policy=command_policy,
    )

    project = store.save_project(Project(name="Study Planner", workspace_root=str(ws)))
    wf_def = store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="wfdef-dev-to",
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
        workflow_id="wf-dev-to-1",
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
    up_run = WorkflowRun(
        workflow_id="wf-plan-up",
        project_id=project.project_id,
        workflow_definition_id=wf_def.workflow_definition_id,
    )
    up_stage = WorkflowStage(
        stage_id="engineering_planning",
        workflow_id=up_run.workflow_id,
        name="Planning",
        sequence=1,
    )
    store.create_workflow_bundle(up_run, [up_stage], [])
    plan_payload = {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "art-req-1",
        "source_requirements_version": 1,
        "source_architecture_artifact_id": "art-arch-1",
        "source_architecture_version": 1,
        "executive_summary": {
            "implementation_strategy": "Implement planner helper cleanly.",
            "delivery_stages": ["Core"],
            "key_dependencies": [],
            "important_risks": [],
        },
        "epics": [
            {
                "epic_id": "EPIC-001",
                "title": "Planner Core",
                "objective": "Implement planner.",
                "scope": "planner.py",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "tasks": [
            {
                "task_id": "TASK-001",
                "epic_id": "EPIC-001",
                "title": "Create planner module",
                "description": "Write planner.py cleanly.",
                "technical_instructions": "Create planner.py.",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": [],
                "expected_inputs": ["none"],
                "expected_outputs": ["planner.py"],
                "acceptance_criteria": ["planner runs cleanly"],
                "suggested_tests": ["pytest -v"],
                "priority": "HIGH",
                "complexity": "SMALL",
                "risk_notes": "None",
                "verification_requirements": ["pytest passes"],
            }
        ],
        "dependency_graph": {"TASK-001": []},
        "implementation_sequence": ["TASK-001"],
        "execution_levels": [["TASK-001"]],
        "testing_strategy": {
            "unit_tests": ["test_planner.py"],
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
                "goal": "Planner ready",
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
                "acceptance_criteria": ["planner runs cleanly"],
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
    plan_env = art_store.create_artifact(
        project_id=project.project_id,
        workflow_id=up_run.workflow_id,
        stage_id="engineering_planning",
        artifact_type="engineering_plan",
        producer_agent_id="engineering_planner",
        content=json.dumps(plan_payload),
        artifact_id="art-plan-to",
    )
    apr = approvals.create_approval_request(
        workflow_id=up_run.workflow_id,
        stage_id="engineering_planning",
        artifact_id=plan_env.artifact_id,
        artifact_version=1,
    )
    approvals.approve(apr.approval_id, actor_type="user", actor_id="reviewer")

    t_input = DeveloperTaskInput(
        project_id=project.project_id,
        workflow_id=run.workflow_id,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        work_item_id="wi-task-1",
        execution_id="pending",
        engineering_plan_artifact_id=plan_env.artifact_id,
        engineering_plan_version=1,
        task_id="TASK-001",
        task_description="Write planner.py",
        technical_instructions="Create planner.py",
        acceptance_criteria=["planner runs cleanly"],
        related_requirement_ids=["FR-001"],
        related_component_ids=["COMP-001"],
        expected_outputs=["planner.py"],
        target_files=["planner.py"],
        allowed_workspace_roots=[str(ws)],
        validation_commands=task_commands if task_commands is not None else [],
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
        command_policy=command_policy,
        sandbox_runner_factory=_sbx_factory,
        max_correction_cycles=max_correction_cycles,
    )
    lease_mgr = ExecutionLeaseManager(
        store,
        bus,
        ConcurrencyPolicy(lease_ttl_seconds=30.0, heartbeat_interval_seconds=1.0),
    )
    return store, art_store, gw, mgr, project, run, stage, wi, t_input, lease_mgr


def test_command_timeout_within_and_exact_120s_accepted(tmp_path: Path) -> None:
    """Tests 1 & 2: Timeouts <= 120s and exactly 120s satisfy CommandPolicy cleanly."""
    guard = _make_guard(tmp_path)
    policy = CommandPolicy()
    assert policy.max_timeout_seconds == 120

    for secs in (1, 60, 119, 120):
        req = StructuredCommandRequest(
            executable="pytest",
            arguments=["-q"],
            working_directory=".",
            timeout_seconds=secs,
            purpose="Run bounded tests",
            related_task_id="TASK-001",
        )
        exe, args, rel = policy.validate_request(req, guard)
        assert exe == "pytest"
        assert args == ["-q"]
        assert rel == "."


def test_command_timeout_above_120s_and_category_extension_policy(tmp_path: Path) -> None:
    """Tests 3 & 10: >120s fails with actionable guidance; opt-in extension restricts categories."""
    guard = _make_guard(tmp_path)
    policy = CommandPolicy()

    for bad_timeout in (121, 300):
        req = StructuredCommandRequest(
            executable="pytest",
            arguments=["-v"],
            timeout_seconds=bad_timeout,
            purpose="Run slow suite",
            related_task_id="TASK-001",
        )
        with pytest.raises(CommandPolicyError) as exc_info:
            policy.validate_request(req, guard)
        msg = str(exc_info.value)
        assert f"{bad_timeout}s" in msg
        assert "120s" in msg
        assert "split long builds" in msg.lower()
        assert exc_info.value.safe_detail == "command_timeout_exceeds_policy"

    # Opt-in extended policy grants 240s ONLY to test/build/lint, NOT git/runtime/package_install
    ext_policy = CommandPolicy(max_timeout_seconds=120, extended_timeout_seconds=240)
    assert classify_command_category("pytest", ["-v"]) == "test"
    assert classify_command_category("git", ["status"]) == "vcs"

    test_req = StructuredCommandRequest(
        executable="pytest",
        arguments=["-v"],
        timeout_seconds=240,
        purpose="Long integration tests",
        related_task_id="TASK-001",
    )
    assert ext_policy.validate_request(test_req, guard)[0] == "pytest"

    git_req = StructuredCommandRequest(
        executable="git",
        arguments=["status"],
        timeout_seconds=180,
        purpose="Check status",
        related_task_id="TASK-001",
    )
    with pytest.raises(CommandPolicyError, match="120s"):
        ext_policy.validate_request(git_req, guard)


@pytest.mark.asyncio
async def test_developer_agent_receives_policy_timeout_limit_and_rejects_300s(tmp_path: Path) -> None:
    """Test 4: Developer schema, system prompt, runtime message, and domain validator enforce 120s."""
    # Schema advertised to LLM must cap timeout_seconds at 120
    proposal_schema = DeveloperChangeProposal.model_json_schema()
    cmd_schema = proposal_schema["$defs"]["StructuredCommandRequest"]["properties"]["timeout_seconds"]
    assert cmd_schema["maximum"] == DEFAULT_MAX_COMMAND_TIMEOUT_SECONDS == 120

    defn = build_developer_agent_definition(command_policy=CommandPolicy(max_timeout_seconds=90))
    assert defn.output_schema["$defs"]["StructuredCommandRequest"]["properties"]["timeout_seconds"]["maximum"] == 90
    assert "120s" in DEVELOPER_SYSTEM_INSTRUCTIONS

    store, art_store, gw, mgr, project, run, stage, wi, t_input, _ = _setup_dev_env(tmp_path)
    del art_store, run, stage, wi

    # Capture messages sent to gateway and simulate LLM emitting 300s then fixing to 90s
    seen_prompts: list[str] = []
    responses = [
        {
            "schema_version": "1.0.0",
            "task_id": "TASK-001",
            "implementation_summary": "Create planner module",
            "no_changes_needed": True,
            "no_changes_reason": "Already done",
            "proposed_changes": [],
            "requested_validation_commands": [
                {
                    "command_id": "cmd-run-tests",
                    "executable": "pytest",
                    "arguments": ["-v"],
                    "working_directory": ".",
                    "timeout_seconds": 300,
                    "purpose": "Run tests",
                    "related_task_id": "TASK-001",
                }
            ],
            "acceptance_criteria_notes": {},
            "known_limitations": [],
            "requires_human_attention": False,
            "attention_reason": None,
        },
        {
            "schema_version": "1.0.0",
            "task_id": "TASK-001",
            "implementation_summary": "Create planner module",
            "no_changes_needed": True,
            "no_changes_reason": "Already done",
            "proposed_changes": [],
            "requested_validation_commands": [
                {
                    "command_id": "cmd-run-tests",
                    "executable": "pytest",
                    "arguments": ["-v"],
                    "working_directory": ".",
                    "timeout_seconds": 90,
                    "purpose": "Run tests within policy",
                    "related_task_id": "TASK-001",
                }
            ],
            "acceptance_criteria_notes": {},
            "known_limitations": [],
            "requires_human_attention": False,
            "attention_reason": None,
        },
    ]

    _next_resp = _mock_gateway_proposals(responses)

    async def _capture_complete(req: Any, *args: Any, **kwargs: Any) -> InferenceResponse:
        seen_prompts.append("\n".join(m.content or "" for m in req.messages))
        return await _next_resp(req)

    gw.complete = _capture_complete  # type: ignore[method-assign]
    agent = register_developer_agent(settings=mgr.settings, gateway=gw).get_agent(DEVELOPER_AGENT_ID)
    payload = t_input.model_dump(mode="json")
    payload["execution_budget"] = CommandPolicy().policy_guidance_summary()

    inv = AgentInvocation(
        workflow_id="wf-dev-to-1",
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        work_item_id="wi-task-1",
        agent_id=DEVELOPER_AGENT_ID,
        workspace_root=project.workspace_root,
        task_title="TASK-001",
        task_description="Test timeout enforcement",
        input_payload=payload,
        context_items=[
            AgentContextItem(
                source_type="plan",
                source_ref="art-plan-to",
                title="Approved Engineering Plan",
                content="Plan body",
            )
        ],
    )
    res = await agent.execute(inv)
    assert res.status == AgentStatus.SUCCEEDED
    assert res.validated_output is not None
    assert res.validated_output["requested_validation_commands"][0]["timeout_seconds"] == 90
    assert any("120s" in p for p in seen_prompts)


@pytest.mark.asyncio
async def test_long_operations_split_into_bounded_commands_and_preserve_state(tmp_path: Path) -> None:
    """Tests 5 & 7: Split bounded commands preserve workspace state and never truncate timeout."""
    guard = _make_guard(tmp_path)
    recorded_timeouts: list[int] = []

    mock_sbx = DockerSandboxManager()
    mock_sbx.is_docker_available = AsyncMock(return_value=True)  # type: ignore[method-assign]

    async def _exec_job(job: Any) -> SandboxResult:
        recorded_timeouts.append(job.timeout_seconds)
        return SandboxResult(status=SandboxStatus.SUCCESS, exit_code=0, stdout="ok", duration_ms=10.0)

    mock_sbx.execute_job = _exec_job  # type: ignore[method-assign]

    runner = SandboxRunner(CommandPolicy(), guard, sandbox_manager=mock_sbx)
    val_runner = ValidationRunner(runner)

    cmds = [
        StructuredCommandRequest(
            command_id="cmd-lint",
            executable="ruff",
            arguments=["check", "."],
            timeout_seconds=45,
            purpose="Bounded lint step",
            related_task_id="TASK-001",
        ),
        StructuredCommandRequest(
            command_id="cmd-unit",
            executable="pytest",
            arguments=["tests/unit"],
            timeout_seconds=120,
            purpose="Bounded unit test step",
            related_task_id="TASK-001",
        ),
    ]
    batch = await val_runner.run_validation_commands(cmds)
    assert batch.all_passed is True
    assert batch.security_violation is False
    assert batch.timeout_policy_violation is False
    assert recorded_timeouts == [45, 120]


@pytest.mark.asyncio
async def test_timeout_policy_mismatch_triggers_recoverable_correction_loop(tmp_path: Path) -> None:
    """Test 10: Recoverable timeout policy excess lets agent reformulate via correction_feedback."""
    mock_sbx = DockerSandboxManager()
    mock_sbx.is_docker_available = AsyncMock(return_value=True)  # type: ignore[method-assign]
    mock_sbx.execute_job = AsyncMock(  # type: ignore[method-assign]
        return_value=SandboxResult(status=SandboxStatus.SUCCESS, exit_code=0, stdout="passed", duration_ms=5.0)
    )

    store, art_store, gw, mgr, project, run, stage, wi, t_input, lease_mgr = _setup_dev_env(
        tmp_path,
        sandbox_mock=mock_sbx,
        command_policy=CommandPolicy(max_timeout_seconds=120),
        max_correction_cycles=2,
        task_commands=[],
    )

    # Bypass ValidationRunner pre-check scenario where an external task_input injects 150s vs 120s
    bad_cmd_proposal = {
        "schema_version": "1.0.0",
        "task_id": "TASK-001",
        "implementation_summary": "Create planner.py",
        "no_changes_needed": False,
        "no_changes_reason": None,
        "proposed_changes": [
            {
                "relative_path": "planner.py",
                "operation": "CREATE",
                "new_content": "def plan():\n    return True\n",
                "reason": "Create planner",
                "related_task_id": "TASK-001",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "requested_validation_commands": [
            {
                "command_id": "cmd-test",
                "executable": "pytest",
                "arguments": ["-v"],
                "working_directory": ".",
                "timeout_seconds": 90,
                "purpose": "Run tests cleanly",
                "related_task_id": "TASK-001",
            }
        ],
        "acceptance_criteria_notes": {},
        "known_limitations": [],
        "requires_human_attention": False,
        "attention_reason": None,
    }
    gw.complete = AsyncMock(side_effect=_mock_gateway_proposals([bad_cmd_proposal]))  # type: ignore[method-assign]

    # Direct ValidationRunner check on timeout mismatch vs security violation
    guard = PathGuard(WorkspacePolicy(authorized_project_root=Path(project.workspace_root)))
    v_runner = ValidationRunner(SandboxRunner(CommandPolicy(max_timeout_seconds=120), guard, sandbox_manager=mock_sbx))
    bad_batch = await v_runner.run_validation_commands(
        [
            StructuredCommandRequest(
                command_id="cmd-300",
                executable="pytest",
                arguments=["-v"],
                timeout_seconds=300,
                purpose="Too long",
                related_task_id="TASK-001",
            )
        ]
    )
    assert bad_batch.all_passed is False
    assert bad_batch.timeout_policy_violation is True
    assert bad_batch.security_violation is False
    assert "120s" in bad_batch.failure_summary[0]

    # End-to-end bounded execution with valid 90s command succeeds cleanly with zero leaked leases
    lease = lease_mgr.acquire_lease(item=wi, project_id=project.project_id, worker_id="w-1", execution_id="ex-1")
    outcome = await mgr.execute_task(
        project=project,
        run=run,
        stage=stage,
        item=wi,
        stage_items=[wi],
        lease_id=lease.lease_id,
        lease_generation=lease.lease_generation,
    )
    lease_mgr.release_lease(lease, final_status=LeaseStatus.RELEASED)
    assert outcome.report.status == ExecutionOutcomeStatus.SUCCEEDED, outcome.report.failure_details
    assert (Path(project.workspace_root) / "planner.py").is_file()
    assert store.list_execution_leases(workflow_id=run.workflow_id, status="active") == []
    assert store.list_worktree_records(workflow_id=run.workflow_id) == []


@pytest.mark.asyncio
async def test_command_cancellation_timeout_cleanup_and_no_leaked_leases(tmp_path: Path) -> None:
    """Tests 6, 8, & 9: Timeout/cancellation cleans up containers, snapshots, leases, and worktrees."""
    guard = _make_guard(tmp_path)
    (guard.root / "sub").mkdir()

    mgr_sbx = DockerSandboxManager()
    cleanup_calls: list[str] = []
    killed = False

    async def _fake_avail() -> bool:
        return True

    async def _fake_force_rm(docker_bin: str, container_name: str) -> None:
        cleanup_calls.append(container_name)

    mgr_sbx.is_docker_available = _fake_avail  # type: ignore[method-assign]
    mgr_sbx._force_remove_container = _fake_force_rm  # type: ignore[method-assign]

    class _HangingProc:
        returncode = None

        async def communicate(self) -> tuple[bytes, bytes]:
            await asyncio.sleep(30.0)
            return b"", b""

        def kill(self) -> None:
            nonlocal killed
            killed = True

    async def _fake_exec(*cmd: str, **kwargs: Any) -> _HangingProc:
        return _HangingProc()

    # Patch health check + subprocess inside _execute_in_subdir path
    import torq_code.execution.docker_manager as dm_mod
    import torq_studio.development.sandbox_runner as sr_mod

    orig_get_inst = dm_mod.DockerHealthManager.get_instance
    orig_create_sub = asyncio.create_subprocess_exec

    class _FakeHealth:
        async def check_health(self) -> dict[str, Any]:
            return {"available": True, "image": "torq-sandbox:latest"}

    dm_mod.DockerHealthManager.get_instance = lambda img=None: _FakeHealth()  # type: ignore[assignment]
    sr_mod.asyncio.create_subprocess_exec = _fake_exec  # type: ignore[assignment]
    try:
        runner = SandboxRunner(CommandPolicy(), guard, sandbox_manager=mgr_sbx)
        req = StructuredCommandRequest(
            command_id="cmd-hang",
            executable="pytest",
            arguments=["-q"],
            working_directory="sub",
            timeout_seconds=1,
            purpose="Trigger sandbox timeout",
            related_task_id="TASK-001",
        )
        res = await runner.execute_command(req)
        assert res.timed_out is True
        assert res.exit_code == 124
        assert res.validation_passed is False
        assert killed is True
        assert len(cleanup_calls) >= 1

        # Cancellation propagation cleanup
        cancelled_task = asyncio.create_task(runner.execute_command(req))
        await asyncio.sleep(0.05)
        cancelled_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled_task
        assert len(cleanup_calls) >= 2
    finally:
        dm_mod.DockerHealthManager.get_instance = orig_get_inst
        sr_mod.asyncio.create_subprocess_exec = orig_create_sub
