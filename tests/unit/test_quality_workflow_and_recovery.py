"""Unit tests for QualityWorkflowCoordinator, loops, gates, and restart recovery."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.config import StudioSettings
from torq_studio.development.contracts import CommandExecutionResult, compute_sha256_text
from torq_studio.orchestration.models import (
    StageStatus,
    WorkflowStatus,
)
from torq_studio.quality.artifact_checks import to_artifact_reference
from torq_studio.quality.contracts import (
    CODE_REVIEWER_ID,
    QUALITY_CONTRACT_VERSION,
)
from torq_studio.quality.quality_workflow import (
    STAGE_DOCUMENTATION_APPROVAL,
    compose_full_sdlc_factory,
    create_quality_delivery_workflow,
)

if TYPE_CHECKING:
    from pathlib import Path


def _approved_upstream_artifacts(orch: Any, proj_id: str) -> tuple[Any, Any, Any, Any]:
    """Create a dummy planning workflow so ArtifactStore FK constraints hold cleanly."""
    from torq_studio.agents.contracts import EngineeringPlan
    from torq_studio.orchestration.models import StageDefinition, WorkflowDefinition

    plan_dict = {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "req-1",
        "source_requirements_version": 1,
        "source_architecture_artifact_id": "arch-1",
        "source_architecture_version": 1,
        "executive_summary": {
            "implementation_strategy": "Core math + tests",
            "delivery_stages": ["S1"],
            "key_dependencies": [],
            "important_risks": [],
        },
        "epics": [
            {
                "epic_id": "EPIC-001",
                "title": "Calc",
                "objective": "Calc",
                "scope": "calc.py",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "tasks": [
            {
                "task_id": "TASK-001",
                "epic_id": "EPIC-001",
                "title": "Write calc and tests",
                "description": "Implement calc.py and tests/test_calc.py",
                "technical_instructions": "Pure functions",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": [],
                "expected_inputs": ["spec"],
                "expected_outputs": ["calc.py", "tests/test_calc.py"],
                "acceptance_criteria": ["add(2,3)==5"],
                "suggested_tests": ["tests/test_calc.py"],
                "priority": "HIGH",
                "complexity": "SMALL",
                "risk_notes": "None",
                "verification_requirements": ["pytest"],
            }
        ],
        "implementation_sequence": ["TASK-001"],
        "dependency_graph": {"TASK-001": []},
        "execution_levels": [["TASK-001"]],
        "testing_strategy": {
            "unit_tests": ["pytest"],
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
                "goal": "Core calc passes",
                "included_epic_ids": ["EPIC-001"],
                "completion_criteria": ["pytest passes"],
                "dependencies": [],
            }
        ],
        "risk_mitigation_plan": [],
        "requirement_coverage": [
            {
                "requirement_id": "FR-001",
                "planned": True,
                "task_ids": ["TASK-001"],
                "acceptance_criteria": ["add(2,3)==5"],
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
    arch_dict = {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "req-1",
        "source_requirements_version": 1,
        "architecture_overview": {
            "summary": "Calc",
            "architectural_style": "Modular",
            "design_objectives": ["Clean"],
        },
        "architecture_principles": [
            {"name": "Pure", "rationale": "Simple", "related_requirement_ids": ["FR-001"]}
        ],
        "system_components": [
            {
                "component_id": "COMP-001",
                "name": "CalculatorCore",
                "responsibility": "Math",
                "inputs": ["numbers"],
                "outputs": ["number"],
                "dependencies": [],
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "architecture_diagram_mermaid": "flowchart TD\n  CLI --> COMP-001[CalculatorCore]",
        "data_architecture": {"sensitive_data_handling": ["None"]},
        "api_and_integration_design": {"applicable": True, "error_handling_approach": "Exceptions"},
        "technology_decisions": [
            {
                "technology": "Python",
                "purpose": "Lang",
                "rationale": "Std",
                "alternatives_considered": ["Node"],
                "advantages": ["Typing"],
                "trade_offs": ["None"],
                "related_requirement_ids": ["FR-001"],
                "confirmation_status": "confirmed",
            }
        ],
        "security_architecture": {
            "authentication": "None",
            "authorization": "Workspace",
            "secrets_handling": "Scrubbed",
            "data_protection": "None",
            "input_validation": "Pydantic",
            "auditability": "Events",
            "trust_boundaries": ["Workspace"],
        },
        "deployment_architecture": {
            "runtime_environment": "Local",
            "application_components": ["CalculatorCore"],
            "database": "None",
            "configuration_approach": "Explicit",
            "environment_separation": "Isolated",
        },
        "failure_handling_and_observability": {
            "failure_boundaries": ["Workspace"],
            "logging": "Logs",
            "monitoring": "Events",
            "recovery_considerations": ["Stateless"],
        },
        "architecture_decision_records": [
            {
                "adr_id": "ADR-001",
                "title": "Pure",
                "decision": "calc.py",
                "context": "Math",
                "rationale": "Simple",
                "alternatives": ["Class"],
                "consequences": ["Fast"],
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "requirement_traceability": {"FR-001": ["COMP-001"]},
    }

    plan_wf = orch.create_workflow(
        project_id=proj_id,
        definition=WorkflowDefinition(
            workflow_definition_id="seed-plan-wf",
            name="Seed",
            description="Seed",
            stages=[StageDefinition(stage_id="seed", name="Seed", sequence=1)],
        ),
    )
    req_e = orch.artifact_store.create_artifact(
        project_id=proj_id,
        workflow_id=plan_wf.workflow_id,
        stage_id="seed",
        artifact_type="requirements_specification",
        producer_agent_id="requirements_analyst",
        content='{"requirements": ["FR-001"]}',
    )
    arch_e = orch.artifact_store.create_artifact(
        project_id=proj_id,
        workflow_id=plan_wf.workflow_id,
        stage_id="seed",
        artifact_type="architecture_specification",
        producer_agent_id="solution_architect",
        content=json.dumps(arch_dict),
    )
    plan_e = orch.artifact_store.create_artifact(
        project_id=proj_id,
        workflow_id=plan_wf.workflow_id,
        stage_id="seed",
        artifact_type="engineering_plan",
        producer_agent_id="engineering_planner",
        content=json.dumps(plan_dict),
    )
    for e in (req_e, arch_e, plan_e):
        apr = orch.approval_manager.create_approval_request(
            workflow_id=plan_wf.workflow_id,
            stage_id="seed",
            artifact_id=e.artifact_id,
            artifact_version=e.version,
        )
        orch.approval_manager.approve(apr.approval_id, actor_type="user", actor_id="user")
    req_e = orch.artifact_store.get_artifact(req_e.artifact_id) or req_e
    arch_e = orch.artifact_store.get_artifact(arch_e.artifact_id) or arch_e
    plan_e = orch.artifact_store.get_artifact(plan_e.artifact_id) or plan_e
    return EngineeringPlan.model_validate(plan_dict), plan_e, req_e, arch_e


@pytest.mark.asyncio
async def test_quality_workflow_happy_path_pause_approval_and_restart_recovery(
    tmp_path: Path,
) -> None:
    """Happy path skips debugging/remediation/retest, pauses on docs approval, recovers restart."""
    ws = tmp_path / "app"
    ws.mkdir()

    settings = StudioSettings(studio_db_path=tmp_path / "studio.db")
    gateway = ModelGateway(settings)
    now = datetime.now(UTC)

    class _MockSandbox:
        def __init__(self, policy: Any, guard: Any, *args: Any) -> None:
            self.execute_command = AsyncMock(
                return_value=CommandExecutionResult(
                    command_id="cmd-ok",
                    executable="python",
                    sanitized_arguments=["-m", "pytest", "-q"],
                    exit_code=0,
                    started_at=now,
                    completed_at=now,
                    duration_ms=20.0,
                    stdout="1 passed in 0.02s",
                    related_task_id="TASK-001",
                    validation_passed=True,
                )
            )

        async def is_available(self) -> bool:
            return True

        def probe_isolation_capabilities(self) -> dict[str, Any]:
            return {"network_disabled": True}

    orch = compose_full_sdlc_factory(
        settings=settings,
        gateway=gateway,
        sandbox_runner_factory=_MockSandbox,
    )
    proj = orch.create_project(name="HappySDLC", workspace_root=str(ws))
    plan_obj, plan_e, req_e, arch_e = _approved_upstream_artifacts(orch, proj.project_id)

    run = create_quality_delivery_workflow(
        orch,
        project_id=proj.project_id,
        engineering_plan=plan_obj,
        engineering_plan_artifact=plan_e,
        requirements_artifact=req_e,
        architecture_artifact=arch_e,
    )

    calc_code = "def add(a: int, b: int) -> int:\n    return a + b\n"
    test_code = "from calc import add\ndef test_add():\n    assert add(2, 3) == 5\n"

    responses: list[dict[str, Any]] = [
        # 1. DeveloperAgent
        {
            "task_id": "TASK-001",
            "implementation_summary": "Implement add + test",
            "proposed_changes": [
                {
                    "relative_path": "calc.py",
                    "operation": "CREATE",
                    "new_content": calc_code,
                    "content_sha256": compute_sha256_text(calc_code),
                    "reason": "Implement add",
                    "related_task_id": "TASK-001",
                    "related_requirement_ids": ["FR-001"],
                },
                {
                    "relative_path": "tests/test_calc.py",
                    "operation": "CREATE",
                    "new_content": test_code,
                    "content_sha256": compute_sha256_text(test_code),
                    "reason": "Add pytest test",
                    "related_task_id": "TASK-001",
                    "related_requirement_ids": ["FR-001"],
                },
            ],
            "requested_validation_commands": [
                {
                    "executable": "python",
                    "arguments": ["-m", "pytest", "-q"],
                    "working_directory": ".",
                    "purpose": "Verify add",
                    "related_task_id": "TASK-001",
                }
            ],
        },
        # 2. CodeReviewer
        {
            "contract_version": QUALITY_CONTRACT_VERSION,
            "project_id": proj.project_id,
            "workflow_id": run.workflow_id,
            "execution_id": "rev-1",
            "review_scope": "calc.py",
            "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(mode="json"),
            "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
            "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
            "verdict": "APPROVED",
            "findings": [],
            "checks_performed": ["Correctness", "Security"],
            "files_reviewed": ["calc.py", "tests/test_calc.py"],
            "security_assessment": "Pure functions, safe.",
            "architecture_compliance": "Matches CalculatorCore",
        },
        # 3. QAEngineer
        {
            "test_plan": {
                "project_id": proj.project_id,
                "workflow_id": run.workflow_id,
                "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(mode="json"),
                "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                "test_suites": ["tests/test_calc.py"],
                "test_cases": [
                    {
                        "test_case_id": "TC-001",
                        "title": "Test add",
                        "description": "Checks add(2,3)==5",
                        "test_type": "unit",
                        "related_requirement_ids": ["FR-001"],
                        "related_task_ids": ["TASK-001"],
                        "execution_method": "python -m pytest -q",
                        "expected_result": "1 passed",
                        "priority": "HIGH",
                    }
                ],
            },
            "proposed_commands": [
                {
                    "executable": "python",
                    "arguments": ["-m", "pytest", "-q"],
                    "working_directory": ".",
                    "purpose": "Execute pytest",
                    "related_task_id": "TASK-001",
                }
            ],
        },
        # 4. DocumentationAgent (Conditional Debugging, Remediation, Retest skipped cleanly)
        {
            "project_id": proj.project_id,
            "workflow_id": run.workflow_id,
            "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(mode="json"),
            "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
            "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
            "documents": [
                {
                    "document_type": "README",
                    "title": "Calculator README",
                    "content": (
                        "# Calculator\nImplements `calc.py` tested with `python -m pytest -q`."
                    ),
                    "source_references": ["COMP-001"],
                    "intended_audience": "Developers",
                }
            ],
        },
    ]

    idx = 0

    async def _scripted(*args: Any, **kwargs: Any) -> InferenceResponse:
        nonlocal idx
        payload = responses[idx]
        idx += 1
        return InferenceResponse(
            kind=ResponseKind.FINAL,
            text=json.dumps(payload, default=str),
            model="mock",
            provider="mock",
        )

    gateway.complete = AsyncMock(side_effect=_scripted)  # type: ignore[method-assign]

    paused_run = await orch.start_workflow(run.workflow_id)
    assert paused_run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    assert paused_run.metadata["debugging_skipped"] is True
    assert paused_run.metadata["remediation_skipped"] is True
    assert paused_run.metadata["retest_skipped"] is True
    assert idx == 4  # Debugger was never called!

    # Simulate app restart -> new factory reading same studio.db cleanly preserves approval gate
    orch_restarted = compose_full_sdlc_factory(
        settings=settings,
        gateway=gateway,
        sandbox_runner_factory=_MockSandbox,
    )
    recovery_rpts = [
        r for r in orch_restarted.recover_on_startup() if r.workflow_id == run.workflow_id
    ]
    assert len(recovery_rpts) == 1
    assert recovery_rpts[0].recovered_status == WorkflowStatus.WAITING_FOR_APPROVAL
    pending_aprs = orch_restarted.get_pending_approvals(run.workflow_id)
    assert len(pending_aprs) == 1
    assert pending_aprs[0].stage_id == STAGE_DOCUMENTATION_APPROVAL

    orch_restarted.approve_stage(
        pending_aprs[0].approval_id, actor_id="lead_reviewer", feedback="Approved docs"
    )
    completed_run = await orch_restarted.resume_workflow(run.workflow_id)
    assert completed_run.status == WorkflowStatus.COMPLETED
    assert completed_run.metadata["delivery_ready"] is True

    deliv_envs = orch_restarted.artifact_store.list_artifacts(
        workflow_id=run.workflow_id, artifact_type="final_delivery_report"
    )
    assert len(deliv_envs) == 1
    deliv_data = json.loads(deliv_envs[0].content)
    assert deliv_data["code_review_outcome"] == "APPROVED"
    assert deliv_data["qa_outcome"] == "PASSED"
    assert deliv_data["delivery_ready"] is True


@pytest.mark.asyncio
async def test_disabled_specialist_agent_fails_closed(tmp_path: Path) -> None:
    """Disabling any Phase 6 specialist fails workflow closed without silent bypass."""
    ws = tmp_path / "app"
    ws.mkdir()
    settings = StudioSettings(studio_db_path=tmp_path / "studio.db")
    gateway = ModelGateway(settings)

    orch = compose_full_sdlc_factory(
        settings=settings,
        gateway=gateway,
        enabled_states={CODE_REVIEWER_ID: False},
    )
    proj = orch.create_project(name="DisabledProj", workspace_root=str(ws))
    plan_obj, plan_e, req_e, arch_e = _approved_upstream_artifacts(orch, proj.project_id)
    run = create_quality_delivery_workflow(
        orch,
        project_id=proj.project_id,
        engineering_plan=plan_obj,
        engineering_plan_artifact=plan_e,
        requirements_artifact=req_e,
        architecture_artifact=arch_e,
    )
    code = "def add(a: int, b: int) -> int:\n    return a + b\n"
    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            kind=ResponseKind.FINAL,
            text=json.dumps(
                {
                    "task_id": "TASK-001",
                    "implementation_summary": "Add calc.py",
                    "proposed_changes": [
                        {
                            "relative_path": "calc.py",
                            "operation": "CREATE",
                            "new_content": code,
                            "content_sha256": compute_sha256_text(code),
                            "reason": "Implement calc",
                            "related_task_id": "TASK-001",
                            "related_requirement_ids": ["FR-001"],
                        }
                    ],
                }
            ),
            model="mock",
            provider="mock",
        )
    )

    with pytest.raises(Exception, match="disabled"):
        await orch.start_workflow(run.workflow_id)
    stages = {s.stage_id: s for s in orch.store.get_stages(run.workflow_id)}
    assert stages["qa_testing"].status != StageStatus.SUCCEEDED


@pytest.mark.asyncio
async def test_missing_docker_blocks_qa_and_prevents_documentation_or_delivery(
    tmp_path: Path,
) -> None:
    """When Docker is unavailable during QA, workflow records BLOCKED QA and refuses delivery."""
    ws = tmp_path / "app"
    ws.mkdir()
    settings = StudioSettings(studio_db_path=tmp_path / "studio.db")
    gateway = ModelGateway(settings)
    now = datetime.now(UTC)
    docker_state = {"available": True}

    class _ToggleDockerSandbox:
        def __init__(self, policy: Any, guard: Any, *args: Any) -> None:
            pass

        async def is_available(self) -> bool:
            return docker_state["available"]

        async def execute_command(self, req: Any) -> CommandExecutionResult:
            return CommandExecutionResult(
                command_id="cmd-dev",
                executable=req.executable,
                sanitized_arguments=list(req.arguments),
                exit_code=0,
                started_at=now,
                completed_at=now,
                duration_ms=10.0,
                stdout="ok",
                related_task_id=req.related_task_id,
                validation_passed=True,
            )

        def probe_isolation_capabilities(self) -> dict[str, Any]:
            return {"network_disabled": True}

    orch = compose_full_sdlc_factory(
        settings=settings,
        gateway=gateway,
        sandbox_runner_factory=_ToggleDockerSandbox,
    )
    proj = orch.create_project(name="NoDockerProj", workspace_root=str(ws))
    plan_obj, plan_e, req_e, arch_e = _approved_upstream_artifacts(orch, proj.project_id)
    run = create_quality_delivery_workflow(
        orch,
        project_id=proj.project_id,
        engineering_plan=plan_obj,
        engineering_plan_artifact=plan_e,
        requirements_artifact=req_e,
        architecture_artifact=arch_e,
    )
    calc_code = "def add(a: int, b: int) -> int:\n    return a + b\n"
    responses = [
        # Dev succeeds (no validation command so file creation completes cleanly)
        {
            "task_id": "TASK-001",
            "implementation_summary": "Write calc.py",
            "proposed_changes": [
                {
                    "relative_path": "calc.py",
                    "operation": "CREATE",
                    "new_content": calc_code,
                    "content_sha256": compute_sha256_text(calc_code),
                    "reason": "Implement add",
                    "related_task_id": "TASK-001",
                    "related_requirement_ids": ["FR-001"],
                }
            ],
        },
        # Code Reviewer approves
        {
            "contract_version": QUALITY_CONTRACT_VERSION,
            "project_id": proj.project_id,
            "workflow_id": run.workflow_id,
            "execution_id": "rev-1",
            "review_scope": "calc.py",
            "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(mode="json"),
            "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
            "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
            "verdict": "APPROVED",
            "findings": [],
            "checks_performed": ["Correctness"],
            "files_reviewed": ["calc.py"],
            "security_assessment": "Pure module",
            "architecture_compliance": "Aligned",
        },
        # QA Engineer plan
        {
            "test_plan": {
                "project_id": proj.project_id,
                "workflow_id": run.workflow_id,
                "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(mode="json"),
                "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                "test_suites": ["pytest"],
                "test_cases": [
                    {
                        "test_case_id": "TC-001",
                        "title": "Run pytest",
                        "description": "Checks calc",
                        "test_type": "unit",
                        "related_requirement_ids": ["FR-001"],
                        "related_task_ids": ["TASK-001"],
                        "execution_method": "python -m pytest -q",
                        "expected_result": "1 passed",
                    }
                ],
            },
            "proposed_commands": [
                {
                    "executable": "python",
                    "arguments": ["-m", "pytest", "-q"],
                    "working_directory": ".",
                    "purpose": "Run pytest",
                    "related_task_id": "TASK-001",
                }
            ],
        },
    ]
    idx = 0

    async def _script(*args: Any, **kwargs: Any) -> InferenceResponse:
        nonlocal idx
        p = responses[idx]
        idx += 1
        # Simulate Docker daemon stopping right before QA stage executes
        if idx == len(responses):
            docker_state["available"] = False
        return InferenceResponse(
            kind=ResponseKind.FINAL,
            text=json.dumps(p, default=str),
            model="mock",
            provider="mock",
        )

    gateway.complete = AsyncMock(side_effect=_script)  # type: ignore[method-assign]
    failed_run = await orch.start_workflow(run.workflow_id)
    assert failed_run.status == WorkflowStatus.FAILED
    assert failed_run.metadata["qa_verdict"] == "BLOCKED"
    assert "Docker" in (failed_run.failure_reason or "")
    stages = {s.stage_id: s for s in orch.store.get_stages(run.workflow_id)}
    assert stages["documentation"].status == StageStatus.BLOCKED


@pytest.mark.asyncio
async def test_docs_changes_requested_creates_v2_and_ambiguous_crash_recovery(
    tmp_path: Path,
) -> None:
    """CHANGES_REQUESTED loops cleanly to v2; crash recovery flags RECOVERY_REQUIRED."""
    ws = tmp_path / "app"
    ws.mkdir()
    settings = StudioSettings(studio_db_path=tmp_path / "studio.db")
    gateway = ModelGateway(settings)
    now = datetime.now(UTC)

    class _MockSandbox:
        def __init__(self, policy: Any, guard: Any, *args: Any) -> None:
            self.execute_command = AsyncMock(
                return_value=CommandExecutionResult(
                    command_id="cmd-ok",
                    executable="python",
                    sanitized_arguments=["-m", "pytest", "-q"],
                    exit_code=0,
                    started_at=now,
                    completed_at=now,
                    duration_ms=10.0,
                    stdout="1 passed",
                    related_task_id="TASK-001",
                    validation_passed=True,
                )
            )

        async def is_available(self) -> bool:
            return True

        def probe_isolation_capabilities(self) -> dict[str, Any]:
            return {"network_disabled": True}

    orch = compose_full_sdlc_factory(
        settings=settings,
        gateway=gateway,
        sandbox_runner_factory=_MockSandbox,
    )
    proj = orch.create_project(name="DocRevProj", workspace_root=str(ws))
    plan_obj, plan_e, req_e, arch_e = _approved_upstream_artifacts(orch, proj.project_id)
    run = create_quality_delivery_workflow(
        orch,
        project_id=proj.project_id,
        engineering_plan=plan_obj,
        engineering_plan_artifact=plan_e,
        requirements_artifact=req_e,
        architecture_artifact=arch_e,
    )
    calc_code = "def add(a: int, b: int) -> int:\n    return a + b\n"
    responses = [
        {
            "task_id": "TASK-001",
            "implementation_summary": "Write calc.py",
            "proposed_changes": [
                {
                    "relative_path": "calc.py",
                    "operation": "CREATE",
                    "new_content": calc_code,
                    "content_sha256": compute_sha256_text(calc_code),
                    "reason": "Implement add",
                    "related_task_id": "TASK-001",
                    "related_requirement_ids": ["FR-001"],
                }
            ],
        },
        {
            "contract_version": QUALITY_CONTRACT_VERSION,
            "project_id": proj.project_id,
            "workflow_id": run.workflow_id,
            "execution_id": "rev-1",
            "review_scope": "calc.py",
            "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(mode="json"),
            "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
            "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
            "verdict": "APPROVED",
            "findings": [],
            "checks_performed": ["Correctness"],
            "files_reviewed": ["calc.py"],
            "security_assessment": "Safe",
            "architecture_compliance": "Aligned",
        },
        {
            "test_plan": {
                "project_id": proj.project_id,
                "workflow_id": run.workflow_id,
                "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(mode="json"),
                "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                "test_suites": ["pytest"],
                "test_cases": [
                    {
                        "test_case_id": "TC-001",
                        "title": "Check calc",
                        "description": "Runs pytest",
                        "test_type": "unit",
                        "related_requirement_ids": ["FR-001"],
                        "related_task_ids": ["TASK-001"],
                        "execution_method": "python -m pytest -q",
                        "expected_result": "1 passed",
                    }
                ],
            },
            "proposed_commands": [
                {
                    "executable": "python",
                    "arguments": ["-m", "pytest", "-q"],
                    "working_directory": ".",
                    "purpose": "Run pytest",
                    "related_task_id": "TASK-001",
                }
            ],
        },
        {
            "project_id": proj.project_id,
            "workflow_id": run.workflow_id,
            "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(mode="json"),
            "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
            "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
            "documents": [
                {
                    "document_type": "README",
                    "title": "README v1",
                    "content": "# Calc\nUses `calc.py` cleanly.",
                    "source_references": ["COMP-001"],
                    "intended_audience": "Developers",
                }
            ],
        },
        {
            "project_id": proj.project_id,
            "workflow_id": run.workflow_id,
            "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(mode="json"),
            "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
            "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
            "documents": [
                {
                    "document_type": "README",
                    "title": "README v2",
                    "content": (
                        "# Calc v2\nExpanded usage for `calc.py` with `python -m pytest -q`."
                    ),
                    "source_references": ["COMP-001"],
                    "intended_audience": "Developers",
                }
            ],
        },
    ]
    idx = 0

    async def _script(*args: Any, **kwargs: Any) -> InferenceResponse:
        nonlocal idx
        p = responses[idx]
        idx += 1
        return InferenceResponse(
            kind=ResponseKind.FINAL,
            text=json.dumps(p, default=str),
            model="mock",
            provider="mock",
        )

    gateway.complete = AsyncMock(side_effect=_script)  # type: ignore[method-assign]
    r1 = await orch.start_workflow(run.workflow_id)
    assert r1.status == WorkflowStatus.WAITING_FOR_APPROVAL
    aprs1 = orch.get_pending_approvals(run.workflow_id)
    assert len(aprs1) == 1

    # Request changes on documentation -> loops back to Stage 7 and creates v2
    orch.request_stage_changes(
        aprs1[0].approval_id, actor_id="lead", feedback="Include test command examples"
    )
    r2 = await orch.resume_workflow(run.workflow_id)
    assert r2.status == WorkflowStatus.WAITING_FOR_APPROVAL
    docs_all = orch.artifact_store.list_artifacts(
        workflow_id=run.workflow_id, artifact_type="documentation_package", latest_only=False
    )
    assert len(docs_all) == 2
    assert docs_all[-1].version == 2

    # Simulate an interrupted execution while RUNNING -> RecoveryManager requires acknowledgement
    orch.store.record_agent_execution(
        execution_id="exec-crash-1",
        workflow_id=run.workflow_id,
        stage_id="documentation_approval",
        work_item_id="wi-crash",
        agent_id="documentation_agent",
        status="running",
        started_at=now,
    )
    current_run = orch.store.get_workflow_run(run.workflow_id)
    assert current_run is not None
    current_run.status = WorkflowStatus.RUNNING
    orch.store.update_workflow_run(current_run)

    rec = orch.recovery_manager.inspect_and_recover(run.workflow_id)
    assert rec.recovered_status == WorkflowStatus.RECOVERY_REQUIRED
    assert rec.resumable is False
    assert "exec-crash-1" in rec.interrupted_execution_ids

    orch.recovery_manager.acknowledge_recovery(run.workflow_id, actor_id="operator")
    resumed_after_ack = orch.store.get_workflow_run(run.workflow_id)
    assert resumed_after_ack is not None
    assert resumed_after_ack.status == WorkflowStatus.PAUSED
