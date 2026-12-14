"""20-test regression suite for CommandPolicy structured argv, inline Python, and security."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from torq_code.execution.contracts import SandboxResult, SandboxStatus
from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.gateway import InferenceResponse, ResponseKind, TokenUsage
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.agents.developer.prompts import DEVELOPER_SYSTEM_INSTRUCTIONS
from torq_studio.config import StudioSettings
from torq_studio.development.command_policy import (
    CommandPolicy,
    parse_shell_aware_args,
)
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    DeveloperTaskInput,
    ExecutionOutcomeStatus,
    StructuredCommandRequest,
)
from torq_studio.development.execution_manager import DeveloperExecutionManager
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.sandbox_runner import SandboxRunner
from torq_studio.development.workflow import register_developer_agent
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
    WorkItemStatus,
)
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore
from torq_studio.runtime.registry import AgentRegistry

EXACT_WF_C30_PYTHON_CMD = (
    "import pathlib, sys; "
    "idx=pathlib.Path('static/index.html'); "
    "css=pathlib.Path('static/css/style.css'); "
    "print('index exists', idx.exists()); "
    "print('css exists', css.exists()); "
    "print('overdue in css', 'overdue' in css.read_text());"
)


def _guard(tmp_path: Path) -> tuple[Path, PathGuard]:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    return ws, PathGuard(WorkspacePolicy(authorized_project_root=ws))


def _req(executable: str, arguments: list[str], cwd: str = ".", timeout: int = 30) -> StructuredCommandRequest:
    return StructuredCommandRequest(
        executable=executable,
        arguments=arguments,
        working_directory=cwd,
        timeout_seconds=timeout,
        purpose="Validation check",
        related_task_id="TASK-006",
    )


# ── Legitimate Python commands (1–6) ─────────────────────────────────


def test_01_python_c_simple_import(tmp_path: Path) -> None:
    _ws, guard = _guard(tmp_path)
    policy = CommandPolicy()
    exe, args, cwd = policy.validate_request(_req("python", ["-c", "import pathlib; print('ok')"]), guard)
    assert exe == "python"
    assert args == ["-c", "import pathlib; print('ok')"]
    assert cwd == "."


def test_02_python_c_semicolon_separated_exact_wf_c30fb46663_command(tmp_path: Path) -> None:
    _ws, guard = _guard(tmp_path)
    policy = CommandPolicy()
    exe, args, _ = policy.validate_request(_req("python", ["-c", EXACT_WF_C30_PYTHON_CMD]), guard)
    assert exe == "python"
    assert args[0] == "-c"
    assert "css.read_text()" in args[1]


def test_03_python_c_quoted_string_literals_and_operators(tmp_path: Path) -> None:
    _ws, guard = _guard(tmp_path)
    policy = CommandPolicy()
    code = "s = 'a; b | c > d && e'; print(\"quoted:\", '>' in s and ';' in s)"
    exe, args, _ = policy.validate_request(_req("python", ["-c", code]), guard)
    assert exe == "python"
    assert args == ["-c", code]


def test_04_python_file_existence_inspection(tmp_path: Path) -> None:
    _ws, guard = _guard(tmp_path)
    policy = CommandPolicy()
    code = "from pathlib import Path; assert Path('app/main.py').exists()"
    exe, args, _ = policy.validate_request(_req("python", ["-c", code]), guard)
    assert exe == "python"
    assert args == ["-c", code]


def test_05_python_source_reading_allowed_while_writes_blocked(tmp_path: Path) -> None:
    _ws, guard = _guard(tmp_path)
    policy = CommandPolicy()
    read_code = "data = open('static/index.html', 'r', encoding='utf-8').read(); print(len(data))"
    exe, args, _ = policy.validate_request(_req("python", ["-c", read_code]), guard)
    assert exe == "python"
    assert args == ["-c", read_code]

    with pytest.raises(CommandPolicyError):
        policy.validate_request(
            _req("python", ["-c", "open('static/index.html', 'w').write('x')"]), guard
        )
    with pytest.raises(CommandPolicyError):
        policy.validate_request(
            _req("python", ["-c", "import pathlib; pathlib.Path('x.txt').write_text('x')"]), guard
        )


def test_06_script_file_execution_permitted(tmp_path: Path) -> None:
    ws, guard = _guard(tmp_path)
    (ws / "scripts").mkdir()
    (ws / "scripts/check_ui.py").write_text("print('ok')\n", encoding="utf-8")
    policy = CommandPolicy()
    exe, args, _ = policy.validate_request(_req("python", ["scripts/check_ui.py"]), guard)
    assert exe == "python"
    assert args == ["scripts/check_ui.py"]


# ── Actual shell security (7–15) ─────────────────────────────────────


def test_07_unquoted_semicolon_command_chaining_blocked(tmp_path: Path) -> None:
    _ws, guard = _guard(tmp_path)
    policy = CommandPolicy()
    with pytest.raises(CommandPolicyError, match="Shell operator"):
        policy.validate_request(_req("pytest", ["tests/test_app.py; rm -rf /"]), guard)
    with pytest.raises(CommandPolicyError, match="Shell operator"):
        policy.validate_request(_req("python", ["-m", "pytest; whoami"]), guard)


def test_08_and_chaining_blocked(tmp_path: Path) -> None:
    _ws, guard = _guard(tmp_path)
    policy = CommandPolicy()
    with pytest.raises(CommandPolicyError):
        policy.validate_request(_req("pytest", ["tests/test_a.py && echo hi"]), guard)
    with pytest.raises(CommandPolicyError):
        policy.validate_request(_req("python", ["-c", "print(1) && rm -rf /"]), guard)


def test_09_or_chaining_blocked(tmp_path: Path) -> None:
    _ws, guard = _guard(tmp_path)
    policy = CommandPolicy()
    with pytest.raises(CommandPolicyError):
        policy.validate_request(_req("pytest", ["tests/test_a.py || id"]), guard)


def test_10_pipe_operator_blocked(tmp_path: Path) -> None:
    _ws, guard = _guard(tmp_path)
    policy = CommandPolicy()
    with pytest.raises(CommandPolicyError):
        policy.validate_request(_req("pytest", ["tests/test_a.py | cat"]), guard)


def test_11_command_substitution_blocked(tmp_path: Path) -> None:
    _ws, guard = _guard(tmp_path)
    policy = CommandPolicy()
    with pytest.raises(CommandPolicyError):
        policy.validate_request(_req("pytest", ["$(whoami)"]), guard)
    with pytest.raises(CommandPolicyError):
        policy.validate_request(_req("pytest", ["`whoami`"]), guard)


def test_12_dangerous_redirection_blocked(tmp_path: Path) -> None:
    _ws, guard = _guard(tmp_path)
    policy = CommandPolicy()
    with pytest.raises(CommandPolicyError):
        policy.validate_request(_req("pytest", ["tests/test_a.py > pwned.txt"]), guard)
    with pytest.raises(CommandPolicyError):
        policy.validate_request(_req("pytest", ["tests/test_a.py < /etc/passwd"]), guard)


def test_13_quoting_escaping_and_python_c_injection_edge_cases(tmp_path: Path) -> None:
    _ws, guard = _guard(tmp_path)
    policy = CommandPolicy()
    tokens = parse_shell_aware_args("""python -c "import pathlib; print('hello;world')" """)
    assert tokens == ["python", "-c", "import pathlib; print('hello;world')"]

    with pytest.raises(CommandPolicyError):
        parse_shell_aware_args('python -c "unterminated')

    # Missing '-c' flag when passing python statements yields recoverable format guidance
    with pytest.raises(CommandPolicyError) as exc_fmt:
        policy.validate_request(_req("python", [EXACT_WF_C30_PYTHON_CMD]), guard)
    assert exc_fmt.value.safe_detail == "recoverable_command_format"

    # Malicious python -c vectors stay blocked
    for bad_py in (
        "import os; os.system('id')",
        "import subprocess; subprocess.run(['sh'])",
        "__import__('os').system('id')",
        "eval('1+1')",
        "import pathlib; print(pathlib.Path('.env').read_text())",
        "import pathlib; print(pathlib.Path('../../etc/passwd').read_text())",
        "print(open('/etc/passwd').read())",
    ):
        with pytest.raises(CommandPolicyError):
            policy.validate_request(_req("python", ["-c", bad_py]), guard)


def test_14_unsupported_executable_blocked(tmp_path: Path) -> None:
    _ws, guard = _guard(tmp_path)
    policy = CommandPolicy()
    for exe in ("bash", "sh", "powershell", "pwsh", "cmd", "curl", "wget", "pip"):
        with pytest.raises(CommandPolicyError):
            policy.validate_request(_req(exe, ["-h"]), guard)


def test_15_unauthorized_working_directory_blocked(tmp_path: Path) -> None:
    _ws, guard = _guard(tmp_path)
    policy = CommandPolicy()
    for bad_cwd in ("../outside", "/etc", "missing_subdir"):
        with pytest.raises(CommandPolicyError):
            policy.validate_request(_req("pytest", ["-v"], cwd=bad_cwd), guard)


# ── Full execution path (16–20) ──────────────────────────────────────


def test_16_developer_agent_contract_documents_structured_argv_and_python_c() -> None:
    assert "argv" in DEVELOPER_SYSTEM_INSTRUCTIONS.lower()
    assert "python -c" in DEVELOPER_SYSTEM_INSTRUCTIONS
    assert "timeout_seconds <=" in DEVELOPER_SYSTEM_INSTRUCTIONS


def _dev_harness(tmp_path: Path, *, sbx: DockerSandboxManager, max_corrections: int = 1) -> dict[str, Any]:
    ws = tmp_path / "app"
    ws.mkdir(parents=True, exist_ok=True)
    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path / "data",
        allow_cloud_inference=True,
        allow_cloud_code_context=True,
        groq_api_key="gsk-test-123456789012345",
        max_developer_correction_cycles=max_corrections,
    )
    store = FactoryStore(settings=settings)
    art_store = ArtifactStore(store, settings=settings)
    bus = WorkflowEventBus(store)
    approvals = ApprovalManager(store, art_store, bus)
    gw = ModelGateway(settings)
    reg = AgentRegistry()
    register_developer_agent(settings=settings, registry=reg, gateway=gw, enabled=True)
    proj = store.save_project(Project(name="Study", workspace_root=str(ws)))
    wf_def = store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="wfdef-c",
            name="Test",
            stages=[
                StageDefinition(stage_id="engineering_planning", name="Plan", sequence=1),
                StageDefinition(stage_id="implementation", name="Impl", sequence=2, assigned_agent_id=DEVELOPER_AGENT_ID),
            ],
        )
    )
    run = WorkflowRun(workflow_id="wf-c-1", project_id=proj.project_id, workflow_definition_id=wf_def.workflow_definition_id)
    stages = [
        WorkflowStage(stage_id="engineering_planning", workflow_id=run.workflow_id, name="Plan", sequence=1),
        WorkflowStage(stage_id="implementation", workflow_id=run.workflow_id, name="Impl", sequence=2, assigned_agent_id=DEVELOPER_AGENT_ID),
    ]
    plan_payload = {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "r1",
        "source_requirements_version": 1,
        "source_architecture_artifact_id": "a1",
        "source_architecture_version": 1,
        "executive_summary": {"implementation_strategy": "UI", "delivery_stages": ["UI"], "key_dependencies": [], "important_risks": []},
        "epics": [{"epic_id": "EPIC-001", "title": "UI", "objective": "HTML/CSS", "scope": "static/", "related_requirement_ids": ["FR-001"]}],
        "tasks": [{
            "task_id": "TASK-006", "epic_id": "EPIC-001", "title": "HTML/CSS", "description": "Build static layout",
            "technical_instructions": "Create static/index.html and static/css/style.css",
            "related_component_ids": ["COMP-001"], "related_requirement_ids": ["FR-001"],
            "dependencies": [], "expected_inputs": [], "expected_outputs": ["static/index.html", "static/css/style.css"],
            "acceptance_criteria": ["Overdue styled"], "suggested_tests": ["pytest"], "priority": "HIGH",
            "complexity": "SMALL", "risk_notes": "None", "verification_requirements": ["Static files exist"],
        }],
        "dependency_graph": {"TASK-006": []},
        "implementation_sequence": ["TASK-006"],
        "execution_levels": [["TASK-006"]],
        "testing_strategy": {"unit_tests": [], "integration_tests": [], "api_tests": [], "security_tests": [], "performance_checks": [], "end_to_end_tests": [], "acceptance_verification": ["Static check passes"]},
        "milestones": [{"milestone_id": "MS-001", "goal": "Done", "included_epic_ids": ["EPIC-001"], "completion_criteria": ["OK"], "dependencies": []}],
        "risk_mitigation_plan": [],
        "requirement_coverage": [{"requirement_id": "FR-001", "planned": True, "task_ids": ["TASK-006"], "acceptance_criteria": ["OK"], "verification_activities": ["check"]}],
        "unplanned_requirements": [],
        "readiness_report": {"planning_completeness": "complete", "unresolved_decisions": [], "unplanned_requirements": [], "external_dependencies": [], "risks_requiring_human_intervention": [], "ready_for_developer_execution": True},
    }
    store.create_workflow_bundle(run, stages, [])
    plan_env = art_store.create_artifact(
        project_id=proj.project_id, workflow_id=run.workflow_id, stage_id="engineering_planning",
        artifact_type="engineering_plan", producer_agent_id="engineering_planner",
        content=json.dumps(plan_payload), artifact_id="art-p-1",
    )
    apr = approvals.create_approval_request(workflow_id=run.workflow_id, stage_id="engineering_planning", artifact_id=plan_env.artifact_id, artifact_version=1)
    approvals.approve(apr.approval_id, actor_type="user", actor_id="kalai")
    wi = WorkItem(
        work_item_id="wi-6", workflow_id=run.workflow_id, stage_id="implementation",
        title="TASK-006", assigned_agent_id=DEVELOPER_AGENT_ID, status=WorkItemStatus.READY,
        input_payload=DeveloperTaskInput(
            project_id=proj.project_id, workflow_id=run.workflow_id, stage_id="implementation",
            work_item_id="wi-6", execution_id="pending", engineering_plan_artifact_id=plan_env.artifact_id,
            engineering_plan_version=1, task_id="TASK-006", task_description="Static layout",
            technical_instructions="HTML/CSS", acceptance_criteria=["Overdue styled"],
            related_requirement_ids=["FR-001"], related_component_ids=["COMP-001"],
            expected_outputs=["static/index.html", "static/css/style.css"], target_files=[],
            allowed_workspace_roots=[str(ws)],
        ).model_dump(mode="json"),
    )
    store.save_work_item(wi)
    mgr = DeveloperExecutionManager(
        settings=settings, registry=reg, store=store, artifact_store=art_store, event_bus=bus,
        command_policy=CommandPolicy(),
        sandbox_runner_factory=lambda p, g: SandboxRunner(p, g, sandbox_manager=sbx),
        max_correction_cycles=max_corrections,
    )
    return {"ws": ws, "store": store, "gw": gw, "project": proj, "run": run, "stages": stages, "wi": wi, "mgr": mgr}


@pytest.mark.asyncio
async def test_17_recoverable_policy_format_error_retries_instead_of_killing_stage(tmp_path: Path) -> None:
    sbx = DockerSandboxManager()
    sbx.execute_job = AsyncMock(  # type: ignore[method-assign]
        return_value=SandboxResult(sandbox_id="sbx-1", status=SandboxStatus.SUCCESS, exit_code=0, stdout="index exists True\n", stderr="", duration_ms=10.0)
    )
    h = _dev_harness(tmp_path, sbx=sbx, max_corrections=1)
    html_change = {
        "relative_path": "static/index.html",
        "operation": "CREATE",
        "new_content": "<html><body><h1>Study Planner</h1></body></html>\n",
        "reason": "HTML",
        "related_task_id": "TASK-006",
        "related_requirement_ids": ["FR-001"],
    }
    css_change = {
        "relative_path": "static/css/style.css",
        "operation": "CREATE",
        "new_content": ".overdue { color: red; }\n",
        "reason": "CSS",
        "related_task_id": "TASK-006",
        "related_requirement_ids": ["FR-001"],
    }
    h["gw"].complete = AsyncMock(
        side_effect=[
            # Attempt 0: omitted '-c' flag -> recoverable format policy error, NOT fatal abort!
            InferenceResponse(
                kind=ResponseKind.FINAL,
                text=json.dumps({
                    "schema_version": "1.0.0", "task_id": "TASK-006", "implementation_summary": "Static UI",
                    "no_changes_needed": False, "no_changes_reason": None,
                    "proposed_changes": [html_change, css_change],
                    "requested_validation_commands": [{
                        "command_id": "val-static", "executable": "python",
                        "arguments": [EXACT_WF_C30_PYTHON_CMD],
                        "working_directory": ".", "timeout_seconds": 30, "purpose": "check", "related_task_id": "TASK-006",
                    }],
                    "acceptance_criteria_notes": {}, "known_limitations": [],
                    "requires_human_attention": False, "attention_reason": None,
                }),
                provider="groq", model="openai/gpt-oss-20b",
                usage=TokenUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20),
            ),
            # Attempt 1: cleanly passes ['-c', EXACT_WF_C30_PYTHON_CMD] and succeeds!
            InferenceResponse(
                kind=ResponseKind.FINAL,
                text=json.dumps({
                    "schema_version": "1.0.0", "task_id": "TASK-006", "implementation_summary": "Static UI verified",
                    "no_changes_needed": True, "no_changes_reason": "Reformatting validation command",
                    "proposed_changes": [],
                    "requested_validation_commands": [{
                        "command_id": "val-static", "executable": "python",
                        "arguments": ["-c", EXACT_WF_C30_PYTHON_CMD],
                        "working_directory": ".", "timeout_seconds": 30, "purpose": "check", "related_task_id": "TASK-006",
                    }],
                    "acceptance_criteria_notes": {}, "known_limitations": [],
                    "requires_human_attention": False, "attention_reason": None,
                }),
                provider="groq", model="openai/gpt-oss-20b",
                usage=TokenUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20),
            ),
        ]
    )
    out = await h["mgr"].execute_task(project=h["project"], run=h["run"], stage=h["stages"][1], item=h["wi"], stage_items=[h["wi"]])
    assert out.report.status == ExecutionOutcomeStatus.SUCCEEDED
    assert out.report.retry_count == 1
    assert (h["ws"] / "static/index.html").is_file()
    assert (h["ws"] / "static/css/style.css").is_file()


def test_18_docker_argv_preserves_exact_python_c_payload_without_shell(tmp_path: Path) -> None:
    ws, guard = _guard(tmp_path)
    runner = SandboxRunner(CommandPolicy(), guard)
    exe, args, _ = CommandPolicy().validate_request(_req("python", ["-c", EXACT_WF_C30_PYTHON_CMD]), guard)
    job = runner.build_sandbox_job(exe, args, timeout_seconds=30)
    cmd = DockerSandboxManager().build_docker_run_command(
        docker_bin="docker", container_name="torq-test", image="torq-sandbox:latest", snapshot_dir=ws, request=job
    )
    assert cmd[-3:] == ["python", "-c", EXACT_WF_C30_PYTHON_CMD]
    assert "sh" not in cmd[-5:]
    assert "bash" not in cmd[-5:]


def test_19_command_policy_timeout_limit_still_enforced(tmp_path: Path) -> None:
    _ws, guard = _guard(tmp_path)
    policy = CommandPolicy(max_timeout_seconds=60)
    with pytest.raises(CommandPolicyError, match="exceeds policy limit"):
        policy.validate_request(_req("python", ["-c", "print(1)"], timeout=90), guard)


@pytest.mark.asyncio
async def test_20_cancellation_and_cleanup_on_python_c_validation(tmp_path: Path) -> None:
    sbx = DockerSandboxManager()

    async def _slow_job(*_a: Any, **_k: Any) -> SandboxResult:
        await asyncio.sleep(5)
        return SandboxResult(sandbox_id="sbx", status=SandboxStatus.SUCCESS, exit_code=0, stdout="", stderr="", duration_ms=1.0)

    sbx.execute_job = _slow_job  # type: ignore[method-assign]
    h = _dev_harness(tmp_path, sbx=sbx, max_corrections=0)
    h["gw"].complete = AsyncMock(
        return_value=InferenceResponse(
            kind=ResponseKind.FINAL,
            text=json.dumps({
                "schema_version": "1.0.0", "task_id": "TASK-006", "implementation_summary": "Static UI",
                "no_changes_needed": False, "no_changes_reason": None,
                "proposed_changes": [{
                    "relative_path": "static/index.html", "operation": "CREATE",
                    "new_content": "<html></html>\n", "reason": "HTML",
                    "related_task_id": "TASK-006", "related_requirement_ids": ["FR-001"],
                }],
                "requested_validation_commands": [{
                    "command_id": "val-static", "executable": "python",
                    "arguments": ["-c", "import pathlib; print(pathlib.Path('static/index.html').exists())"],
                    "working_directory": ".", "timeout_seconds": 30, "purpose": "check", "related_task_id": "TASK-006",
                }],
                "acceptance_criteria_notes": {}, "known_limitations": [],
                "requires_human_attention": False, "attention_reason": None,
            }),
            provider="groq", model="openai/gpt-oss-20b",
            usage=TokenUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20),
        )
    )
    t = asyncio.create_task(
        h["mgr"].execute_task(project=h["project"], run=h["run"], stage=h["stages"][1], item=h["wi"], stage_items=[h["wi"]])
    )
    for _ in range(50):
        await asyncio.sleep(0.02)
        if (h["ws"] / "static/index.html").exists():
            break
    assert (h["ws"] / "static/index.html").exists()
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    assert not (h["ws"] / "static/index.html").exists()
    execs = h["store"].get_agent_executions(h["run"].workflow_id)
    assert execs[0]["status"] == "cancelled"
