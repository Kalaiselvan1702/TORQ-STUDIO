"""End-to-end Phase 7 SDLC integration tests on canonical `full_sdlc_v1` with real Docker."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.agents.contracts import RequirementsAnalysisInput
from torq_studio.config import StudioSettings
from torq_studio.development.contracts import StructuredCommandRequest, compute_sha256_text
from torq_studio.orchestration.models import StageStatus, WorkflowStatus
from torq_studio.quality.artifact_checks import to_artifact_reference
from torq_studio.quality.contracts import QUALITY_CONTRACT_VERSION
from torq_studio.quality.quality_workflow import (
    STAGE_CODE_REVIEW,
    STAGE_CONDITIONAL_DEBUGGING,
    STAGE_DOCUMENTATION,
    STAGE_DOCUMENTATION_APPROVAL,
    STAGE_FINAL_DELIVERY,
    STAGE_QA_TESTING,
    STAGE_RE_REVIEW_RETEST,
    STAGE_REMEDIATION,
    compose_full_sdlc_factory,
)
from torq_studio.workflows.contracts import (
    FULL_SDLC_WORKFLOW_ID,
    STAGE_ENGINEERING_PLANNING,
    STAGE_IMPLEMENTATION,
    STAGE_REQUIREMENTS_ANALYSIS,
    STAGE_SOLUTION_ARCHITECTURE,
    FullDeliveryStatus,
    FullSDLCProjectInput,
)
from torq_studio.workflows.service import FullSDLCFactoryService

if TYPE_CHECKING:
    from pathlib import Path


def _build_srs(tag: str) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "project_name": "CalcStudio",
        "executive_summary": {
            "project_overview": f"Pure Python tested calculator ({tag}).",
            "problem_addressed": "Needs reliable arithmetic with zero-division guard.",
            "intended_outcome": "Clean tested calc module verified in Docker.",
        },
        "problem_definition": {
            "current_problem": "Manual calculations error out.",
            "existing_limitations": ["Missing zero check"],
            "intended_improvement": "Tested add and safe divide functions.",
        },
        "objectives": [
            {
                "objective_id": "OBJ-001",
                "title": "Reliable Arithmetic",
                "description": "Implement add and safe divide operations.",
                "success_indicator": "All pytest checks pass inside Docker.",
                "confirmation_status": "confirmed",
            }
        ],
        "stakeholders": [
            {
                "stakeholder_id": "STK-001",
                "role": "Library Consumer",
                "needs": ["Accurate arithmetic with ValueError on divide-by-zero"],
                "responsibilities": ["Import and call calc helpers"],
                "source_reference": "User brief",
            }
        ],
        "functional_requirements": [
            {
                "requirement_id": "FR-001",
                "title": "Addition and Safe Division",
                "description": (
                    "add(a, b) sums numbers; divide(a, b) raises ValueError when b == 0."
                ),
                "rationale": "Prevent uncaught ZeroDivisionError.",
                "priority": "CRITICAL",
                "acceptance_criteria": ["add(2, 3) == 5", "divide(1, 0) raises ValueError"],
                "source_reference": "User brief",
                "confirmation_status": "confirmed",
            }
        ],
        "non_functional_requirements": [
            {
                "requirement_id": "NFR-001",
                "category": "reliability",
                "title": "Automated Testability",
                "description": "Deterministic unit tests executable in container.",
                "target_metric": None,
                "target_status": "unspecified",
                "priority": "HIGH",
                "acceptance_criteria": ["pytest passes with exit code 0"],
                "source_reference": "Derived",
                "confirmation_status": "derived",
            }
        ],
        "constraints": {
            "confirmed_technical": ["Python 3.11+"],
            "budget": [],
            "time": [],
            "platform": ["Docker sandbox"],
            "regulatory_or_institutional": [],
            "other": [],
            "contradictions_or_ambiguities": [],
        },
        "assumptions": [],
        "out_of_scope": ["Web UI"],
        "risks": [],
        "dependencies": [],
        "open_questions": [],
        "traceability_summary": {
            "objective_to_requirements": {"OBJ-001": ["FR-001", "NFR-001"]},
            "requirement_to_acceptance_criteria": {
                "FR-001": ["add(2, 3) == 5", "divide(1, 0) raises ValueError"]
            },
            "requirement_to_assumptions": {},
            "requirement_to_open_questions": {},
        },
    }


def _build_arch(req_id: str, req_ver: int) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": req_id,
        "source_requirements_version": req_ver,
        "diagnostic_only": False,
        "architecture_overview": {
            "summary": "Single pure module calc.py paired with pytest tests.",
            "architectural_style": "Modular Functional Core",
            "design_objectives": ["Pure deterministic helpers"],
            "key_trade_offs": ["Simplicity over unnecessary class hierarchy"],
        },
        "architecture_principles": [
            {
                "name": "Fail Explicitly",
                "rationale": "Raise ValueError cleanly on invalid divisor 0.",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "system_components": [
            {
                "component_id": "COMP-001",
                "name": "CalculatorCore",
                "responsibility": "Implements add and divide arithmetic.",
                "inputs": ["numeric scalars"],
                "outputs": ["numeric scalar"],
                "dependencies": [],
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "architecture_diagram_mermaid": "flowchart TD\n  Caller --> COMP-001[CalculatorCore]",
        "data_architecture": {"sensitive_data_handling": ["None"]},
        "api_and_integration_design": {"applicable": True, "error_handling_approach": "ValueError"},
        "technology_decisions": [
            {
                "technology": "Python + pytest",
                "purpose": "Implementation and verification",
                "rationale": "Confirmed target stack",
                "alternatives_considered": ["unittest"],
                "advantages": ["Concise assertions"],
                "trade_offs": ["Requires pytest"],
                "related_requirement_ids": ["FR-001"],
                "confirmation_status": "confirmed",
            }
        ],
        "security_architecture": {
            "authentication": "None",
            "authorization": "Workspace boundary",
            "secrets_handling": "Redacted",
            "data_protection": "Pure computation",
            "input_validation": "Zero divisor guard",
            "auditability": "Orchestrator event stream",
            "trust_boundaries": ["Workspace"],
        },
        "deployment_architecture": {
            "runtime_environment": "Docker sandbox",
            "application_components": ["CalculatorCore"],
            "database": "None",
            "configuration_approach": "None",
            "environment_separation": "Ephemeral",
        },
        "failure_handling_and_observability": {
            "failure_boundaries": ["Input domain"],
            "logging": "None",
            "monitoring": "QA suite",
            "recovery_considerations": ["Stateless"],
        },
        "architecture_decision_records": [
            {
                "adr_id": "ADR-001",
                "title": "Single calc module",
                "decision": "Place arithmetic helpers in calc.py",
                "context": "Small library scope",
                "rationale": "Direct imports",
                "alternatives": ["Package directory"],
                "consequences": ["Fast startup"],
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "requirement_traceability": {"FR-001": ["COMP-001"], "NFR-001": ["COMP-001"]},
    }


def _build_plan(req_id: str, req_ver: int, arch_id: str, arch_ver: int) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": req_id,
        "source_requirements_version": req_ver,
        "source_architecture_artifact_id": arch_id,
        "source_architecture_version": arch_ver,
        "executive_summary": {
            "implementation_strategy": "Implement calc module then tests in sequence.",
            "delivery_stages": ["Core", "Tests"],
            "key_dependencies": [],
            "important_risks": [],
        },
        "epics": [
            {
                "epic_id": "EPIC-001",
                "title": "Calc Core",
                "objective": "Ship add and divide",
                "scope": "calc.py, tests/test_calc.py",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "tasks": [
            {
                "task_id": "TASK-001",
                "epic_id": "EPIC-001",
                "title": "Implement Calculator Core",
                "description": "Write calc.py with add and divide",
                "technical_instructions": "Implement calc.py cleanly.",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": [],
                "expected_inputs": ["spec"],
                "expected_outputs": ["calc.py", "tests/test_calc.py"],
                "acceptance_criteria": ["add(2,3)==5", "divide(1,0) raises ValueError"],
                "suggested_tests": ["tests/test_calc.py"],
                "priority": "HIGH",
                "complexity": "SMALL",
                "risk_notes": "Low",
                "verification_requirements": ["pytest passes"],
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
                "goal": "Verified calc library",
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
                "acceptance_criteria": ["add(2,3)==5", "divide(1,0) raises ValueError"],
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


def _refs_for_wf(orch: Any, wf_id: str) -> tuple[Any, Any, Any]:
    req_e = orch.artifact_store.list_artifacts(
        workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
    )[-1]
    arch_e = orch.artifact_store.list_artifacts(
        workflow_id=wf_id, artifact_type="architecture_specification", latest_only=True
    )[-1]
    plan_e = orch.artifact_store.list_artifacts(
        workflow_id=wf_id, artifact_type="engineering_plan", latest_only=True
    )[-1]
    return req_e, arch_e, plan_e


@pytest.mark.asyncio
async def test_canonical_full_sdlc_happy_path_live_docker(tmp_path: Path) -> None:
    """Brief -> Reqs -> Arch -> Plan -> Dev -> CR -> QA (Docker) -> Docs -> FinalDelivery."""
    if not await DockerSandboxManager().is_docker_available():
        pytest.fail("Docker sandbox is required for Phase 7 live E2E verification.")

    ws = tmp_path / "happy_calc"
    (ws / "tests").mkdir(parents=True)

    calc_code = (
        "def add(a: int, b: int) -> int:\n"
        "    return a + b\n\n"
        "def divide(a: float, b: float) -> float:\n"
        "    if b == 0:\n"
        "        raise ValueError('Cannot divide by zero')\n"
        "    return a / b\n"
    )
    calc_tests = (
        "import pytest\n"
        "from calc import add, divide\n\n"
        "def test_add():\n"
        "    assert add(2, 3) == 5\n\n"
        "def test_divide():\n"
        "    assert divide(8, 2) == 4\n\n"
        "def test_divide_zero():\n"
        "    with pytest.raises(ValueError):\n"
        "        divide(1, 0)\n"
    )

    settings = StudioSettings(studio_db_path=tmp_path / "studio.db")
    gateway = ModelGateway(settings)
    orch = compose_full_sdlc_factory(settings=settings, gateway=gateway)
    svc = FullSDLCFactoryService(orch)

    wf_ref_holder: dict[str, str] = {}
    call_idx = 0

    async def scripted_infer(*args: Any, **kwargs: Any) -> InferenceResponse:
        nonlocal call_idx
        call_idx += 1
        wf_id = wf_ref_holder["wf_id"]
        proj_id = wf_ref_holder["proj_id"]

        if call_idx == 1:
            payload = _build_srs("v1")
        elif call_idx == 2:
            req_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
            )[-1]
            payload = _build_arch(req_e.artifact_id, req_e.version)
        elif call_idx == 3:
            req_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
            )[-1]
            arch_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="architecture_specification", latest_only=True
            )[-1]
            payload = _build_plan(
                req_e.artifact_id, req_e.version, arch_e.artifact_id, arch_e.version
            )
        elif call_idx == 4:
            payload = {
                "task_id": "TASK-001",
                "implementation_summary": "Implement calc.py and unit tests",
                "proposed_changes": [
                    {
                        "relative_path": "calc.py",
                        "operation": "CREATE",
                        "new_content": calc_code,
                        "content_sha256": compute_sha256_text(calc_code),
                        "reason": "Implement add and divide",
                        "related_task_id": "TASK-001",
                        "related_requirement_ids": ["FR-001"],
                    },
                    {
                        "relative_path": "tests/test_calc.py",
                        "operation": "CREATE",
                        "new_content": calc_tests,
                        "content_sha256": compute_sha256_text(calc_tests),
                        "reason": "Unit tests for calc",
                        "related_task_id": "TASK-001",
                        "related_requirement_ids": ["FR-001"],
                    },
                ],
                "requested_validation_commands": [
                    {
                        "executable": "python",
                        "arguments": ["-m", "pytest", "-q"],
                        "working_directory": ".",
                        "purpose": "Developer pytest run",
                        "related_task_id": "TASK-001",
                    }
                ],
            }
        elif call_idx == 5:
            req_e, arch_e, plan_e = _refs_for_wf(orch, wf_id)
            payload = {
                "contract_version": QUALITY_CONTRACT_VERSION,
                "project_id": proj_id,
                "workflow_id": wf_id,
                "execution_id": "rev-happy",
                "review_scope": "Full TASK-001 implementation",
                "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(
                    mode="json"
                ),
                "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                "verdict": "APPROVED",
                "findings": [],
                "checks_performed": ["Correctness", "Error handling", "Workspace boundaries"],
                "files_reviewed": ["calc.py", "tests/test_calc.py"],
                "security_assessment": "No unsafe constructs detected.",
                "architecture_compliance": "Matches CalculatorCore",
            }
        elif call_idx == 6:
            req_e, arch_e, plan_e = _refs_for_wf(orch, wf_id)
            payload = {
                "test_plan": {
                    "project_id": proj_id,
                    "workflow_id": wf_id,
                    "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(
                    mode="json"
                ),
                    "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                    "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                    "test_suites": ["tests/test_calc.py"],
                    "test_cases": [
                        {
                            "test_case_id": "TC-001",
                            "title": "Calc unit & error checks",
                            "description": "Execute pytest inside Docker",
                            "test_type": "unit",
                            "related_requirement_ids": ["FR-001"],
                            "related_task_ids": ["TASK-001"],
                            "execution_method": "python -m pytest -q",
                            "expected_result": "3 passed",
                            "priority": "HIGH",
                        }
                    ],
                },
                "proposed_commands": [
                    {
                        "executable": "python",
                        "arguments": ["-m", "pytest", "-q"],
                        "working_directory": ".",
                        "purpose": "QA Docker pytest run",
                        "related_task_id": "TASK-001",
                    }
                ],
            }
        else:
            req_e, arch_e, plan_e = _refs_for_wf(orch, wf_id)
            payload = {
                "project_id": proj_id,
                "workflow_id": wf_id,
                "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(
                    mode="json"
                ),
                "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                "documents": [
                    {
                        "document_type": "README",
                        "title": "CalcStudio README",
                        "content": (
                            "# CalcStudio\nImplements `calc.py` verified by `tests/test_calc.py` "
                            "with `python -m pytest -q`."
                        ),
                        "source_references": ["COMP-001"],
                        "intended_audience": "Developers",
                    }
                ],
            }
        return InferenceResponse(
            provider="groq",
            model="fake-model",
            kind=ResponseKind.FINAL,
            text=json.dumps(payload),
        )

    gateway.complete = AsyncMock(side_effect=scripted_infer)  # type: ignore[method-assign]

    run = svc.submit_project_brief(
        FullSDLCProjectInput(
            project_name="CalcStudio",
            workspace_root=str(ws),
            brief=RequirementsAnalysisInput(
                project_name="CalcStudio",
                project_description="Build add + divide calculator verified by Docker pytest.",
            ),
            target_files_by_task={"TASK-001": ["calc.py", "tests/test_calc.py"]},
            validation_commands_by_task={
                "TASK-001": [
                    StructuredCommandRequest(
                        executable="python",
                        arguments=["-m", "pytest", "-q"],
                        working_directory=".",
                        purpose="Verify calc tests",
                        related_task_id="TASK-001",
                    )
                ]
            },
            idempotency_key="happy-e2e-1",
        )
    )
    wf_ref_holder["wf_id"] = run.workflow_id
    wf_ref_holder["proj_id"] = run.project_id
    assert run.workflow_definition_id == FULL_SDLC_WORKFLOW_ID

    # Gate 1: Requirements Analysis -> Approve
    run = await svc.start_workflow(run.workflow_id)
    assert run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    assert run.current_stage_id == STAGE_REQUIREMENTS_ANALYSIS
    svc.approve_stage(run.workflow_id, stage_id=STAGE_REQUIREMENTS_ANALYSIS)

    # Gate 2: Solution Architecture -> Approve
    run = await svc.resume_workflow(run.workflow_id)
    assert run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    assert run.current_stage_id == STAGE_SOLUTION_ARCHITECTURE
    svc.approve_stage(run.workflow_id, stage_id=STAGE_SOLUTION_ARCHITECTURE)

    # Gate 3: Engineering Plan -> Approve
    run = await svc.resume_workflow(run.workflow_id)
    assert run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    assert run.current_stage_id == STAGE_ENGINEERING_PLANNING
    svc.approve_stage(run.workflow_id, stage_id=STAGE_ENGINEERING_PLANNING)

    # Implementation -> Code Review -> QA (Docker) -> Skip Debug/Rem/Retest -> Docs -> Gate 4
    run = await svc.resume_workflow(run.workflow_id)
    assert run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    assert run.current_stage_id == STAGE_DOCUMENTATION_APPROVAL
    svc.approve_stage(run.workflow_id, stage_id=STAGE_DOCUMENTATION_APPROVAL)

    # Final Delivery completion
    run = await svc.resume_workflow(run.workflow_id)
    assert run.status == WorkflowStatus.COMPLETED
    assert call_idx == 7  # Conditional debugging/remediation/retest LLM agents never called!

    status = svc.get_workflow_status(run.workflow_id)
    assert status["delivery_ready"] is True
    assert status["stage_statuses"][STAGE_IMPLEMENTATION] == StageStatus.SUCCEEDED.value
    assert status["stage_statuses"][STAGE_CODE_REVIEW] == StageStatus.SUCCEEDED.value
    assert status["stage_statuses"][STAGE_QA_TESTING] == StageStatus.SUCCEEDED.value
    assert status["stage_statuses"][STAGE_DOCUMENTATION] == StageStatus.SUCCEEDED.value
    assert status["stage_statuses"][STAGE_FINAL_DELIVERY] == StageStatus.SUCCEEDED.value

    report = svc.get_final_delivery_report(run.workflow_id)
    assert report is not None
    assert report.final_status == FullDeliveryStatus.COMPLETED
    assert report.completed_task_ids == ["TASK-001"]
    assert report.quality_delivery_report.delivery_ready is True
    assert len(report.human_approval_history) == 4
    assert report.execution_metrics["skipped_stages"] == 3
    assert (ws / "calc.py").exists()
    assert (ws / "tests" / "test_calc.py").exists()

    lineage = svc.get_lineage(run.workflow_id)
    assert lineage.lineage_valid is True
    assert lineage.child_workflow_ids == []


@pytest.mark.asyncio
async def test_full_sdlc_revision_cr_fix_qa_fail_debug_retest_and_recovery_live_docker(
    tmp_path: Path,
) -> None:
    """Exercise revision, CR fix, QA Docker failure -> Debugger -> Retest + Restart Recovery."""
    if not await DockerSandboxManager().is_docker_available():
        pytest.fail("Docker sandbox is required for Phase 7 loop + recovery E2E verification.")

    ws = tmp_path / "loop_calc"
    (ws / "tests").mkdir(parents=True)
    # Hidden acceptance test triggers real QA failure until divide() handles b == 0
    (ws / "tests" / "test_acceptance.py").write_text(
        "import pytest\nfrom calc import add, divide\n\n"
        "def test_acc_add():\n    assert add(2, 3) == 5\n\n"
        "def test_acc_div_zero():\n    with pytest.raises(ValueError):\n        divide(1, 0)\n",
        encoding="utf-8",
        newline="\n",
    )

    v1_calc = "def add(a: int, b: int) -> int:\n    return a + b\n"
    v1_test = "from calc import add\n\ndef test_add_only():\n    assert add(1, 2) == 3\n"
    v2_calc = (
        "def add(a: int, b: int) -> int:\n    return a + b\n\n"
        "def divide(a: float, b: float) -> float:\n    return a / b\n"
    )
    v3_calc = (
        "def add(a: int, b: int) -> int:\n    return a + b\n\n"
        "def divide(a: float, b: float) -> float:\n"
        "    if b == 0:\n        raise ValueError('Cannot divide by zero')\n"
        "    return a / b\n"
    )

    db_path = tmp_path / "studio.db"
    settings = StudioSettings(studio_db_path=db_path)
    gw = ModelGateway(settings)
    orch = compose_full_sdlc_factory(settings=settings, gateway=gw)
    svc = FullSDLCFactoryService(orch)

    wf_ref_holder: dict[str, str] = {}
    call_idx = 0

    def _current_orch() -> Any:
        return gw._test_active_orch  # type: ignore[attr-defined]

    async def scripted_infer(*args: Any, **kwargs: Any) -> InferenceResponse:
        nonlocal call_idx
        call_idx += 1
        active_orch = _current_orch()
        wf_id = wf_ref_holder["wf_id"]
        proj_id = wf_ref_holder["proj_id"]

        if call_idx == 1:
            payload = _build_srs("v1-draft")
        elif call_idx == 2:
            payload = _build_srs("v2-revised")
        elif call_idx == 3:
            req_e = active_orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
            )[-1]
            payload = _build_arch(req_e.artifact_id, req_e.version)
        elif call_idx == 4:
            req_e = active_orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
            )[-1]
            arch_e = active_orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="architecture_specification", latest_only=True
            )[-1]
            payload = _build_plan(
                req_e.artifact_id, req_e.version, arch_e.artifact_id, arch_e.version
            )
        elif call_idx == 5:
            # Initial Dev omits divide()
            payload = {
                "task_id": "TASK-001",
                "implementation_summary": "Initial add only",
                "proposed_changes": [
                    {
                        "relative_path": "calc.py",
                        "operation": "CREATE",
                        "new_content": v1_calc,
                        "content_sha256": compute_sha256_text(v1_calc),
                        "reason": "Create add",
                        "related_task_id": "TASK-001",
                        "related_requirement_ids": ["FR-001"],
                    },
                    {
                        "relative_path": "tests/test_calc.py",
                        "operation": "CREATE",
                        "new_content": v1_test,
                        "content_sha256": compute_sha256_text(v1_test),
                        "reason": "Unit test",
                        "related_task_id": "TASK-001",
                        "related_requirement_ids": ["FR-001"],
                    },
                ],
                "requested_validation_commands": [
                    {
                        "executable": "python",
                        "arguments": ["-m", "pytest", "tests/test_calc.py", "-q"],
                        "working_directory": ".",
                        "purpose": "Narrow dev test",
                        "related_task_id": "TASK-001",
                    }
                ],
            }
        elif call_idx == 6:
            # CR 1 rejects missing divide()
            req_e, arch_e, plan_e = _refs_for_wf(active_orch, wf_id)
            payload = {
                "contract_version": QUALITY_CONTRACT_VERSION,
                "project_id": proj_id,
                "workflow_id": wf_id,
                "execution_id": "cr-1",
                "review_scope": "Initial code review",
                "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(
                    mode="json"
                ),
                "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                "verdict": "CHANGES_REQUIRED",
                "findings": [
                    {
                        "finding_id": "rf-missing-divide",
                        "severity": "HIGH",
                        "category": "Requirement compliance",
                        "title": "Missing divide()",
                        "description": "calc.py omits divide().",
                        "affected_file": "calc.py",
                        "affected_line_start": 1,
                        "affected_line_end": 2,
                        "evidence": "def add(a: int, b: int) -> int:",
                        "impact": "Incomplete arithmetic API",
                        "recommendation": "Add divide(a, b) to calc.py",
                        "related_requirement_ids": ["FR-001"],
                        "related_task_ids": ["TASK-001"],
                        "status": "OPEN",
                    }
                ],
                "checks_performed": ["Spec compliance"],
                "files_reviewed": ["calc.py", "tests/test_calc.py"],
                "security_assessment": "Safe",
                "architecture_compliance": "Missing function",
            }
        elif call_idx == 7:
            # CR remediation adds divide() without zero guard
            payload = {
                "task_id": "TASK-001",
                "implementation_summary": "Add divide() function",
                "proposed_changes": [
                    {
                        "relative_path": "calc.py",
                        "operation": "UPDATE",
                        "expected_original_sha256": compute_sha256_text(v1_calc),
                        "new_content": v2_calc,
                        "content_sha256": compute_sha256_text(v2_calc),
                        "reason": "Implement divide",
                        "related_task_id": "TASK-001",
                        "related_requirement_ids": ["FR-001"],
                    }
                ],
                "requested_validation_commands": [
                    {
                        "executable": "python",
                        "arguments": ["-m", "pytest", "tests/test_calc.py", "-q"],
                        "working_directory": ".",
                        "purpose": "Unit check",
                        "related_task_id": "TASK-001",
                    }
                ],
            }
        elif call_idx == 8:
            # Re-review approves structure before full QA suite runs
            req_e, arch_e, plan_e = _refs_for_wf(active_orch, wf_id)
            payload = {
                "contract_version": QUALITY_CONTRACT_VERSION,
                "project_id": proj_id,
                "workflow_id": wf_id,
                "execution_id": "cr-2",
                "review_scope": "CR remediation re-review",
                "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(
                    mode="json"
                ),
                "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                "verdict": "APPROVED",
                "findings": [],
                "checks_performed": ["Diff verification"],
                "files_reviewed": ["calc.py"],
                "security_assessment": "Clean",
                "architecture_compliance": "Aligned",
            }
        elif call_idx == 9:
            # QA Run 1 runs full pytest inside Docker -> test_acc_div_zero FAILS!
            req_e, arch_e, plan_e = _refs_for_wf(active_orch, wf_id)
            payload = {
                "test_plan": {
                    "project_id": proj_id,
                    "workflow_id": wf_id,
                    "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(
                    mode="json"
                ),
                    "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                    "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                    "test_suites": ["tests/test_calc.py", "tests/test_acceptance.py"],
                    "test_cases": [
                        {
                            "test_case_id": "TC-001",
                            "title": "Full suite",
                            "description": "Runs unit + acceptance tests in Docker",
                            "test_type": "integration",
                            "related_requirement_ids": ["FR-001"],
                            "related_task_ids": ["TASK-001"],
                            "execution_method": "python -m pytest -q",
                            "expected_result": "3 passed",
                            "priority": "HIGH",
                        }
                    ],
                },
                "proposed_commands": [
                    {
                        "executable": "python",
                        "arguments": ["-m", "pytest", "-q"],
                        "working_directory": ".",
                        "purpose": "Full pytest QA suite",
                        "related_task_id": "TASK-001",
                    }
                ],
            }
        elif call_idx == 10:
            # DebuggerAgent pinpoints ZeroDivisionError -> ValueError guard
            payload = {
                "workflow_id": wf_id,
                "project_id": proj_id,
                "related_task_ids": ["TASK-001"],
                "symptoms": ["ZeroDivisionError on divide(1, 0)"],
                "observed_evidence": ["calc.py lacks b == 0 ValueError check"],
                "reproduction_steps": ["python -m pytest -q"],
                "root_cause_hypotheses": [
                    {
                        "category": "Input validation failures",
                        "description": "divide() missing b == 0 guard",
                        "supporting_evidence": ["calc.py"],
                        "verification_status": "VERIFIED",
                        "confidence": "HIGH",
                    }
                ],
                "verified_root_causes": [
                    {
                        "category": "Input validation failures",
                        "summary": "Missing ValueError on zero divisor",
                        "evidence_references": ["calc.py:5"],
                        "affected_files": ["calc.py"],
                    }
                ],
                "affected_components": ["COMP-001"],
                "proposed_remediation": {
                    "related_failed_task_ids": ["TASK-001"],
                    "affected_files": ["calc.py"],
                    "conceptual_changes": "Check b == 0 in divide() and raise ValueError",
                    "expected_result": "All 3 pytest tests pass",
                    "related_requirement_ids": ["FR-001"],
                    "engineering_plan_sufficient": True,
                    "requires_planning_revision": False,
                },
            }
        elif call_idx == 11:
            # Remediation fix adds ValueError guard
            payload = {
                "task_id": "TASK-001",
                "implementation_summary": "Add zero-divisor ValueError guard",
                "proposed_changes": [
                    {
                        "relative_path": "calc.py",
                        "operation": "UPDATE",
                        "expected_original_sha256": compute_sha256_text(v2_calc),
                        "new_content": v3_calc,
                        "content_sha256": compute_sha256_text(v3_calc),
                        "reason": "Guard divide by zero",
                        "related_task_id": "TASK-001",
                        "related_requirement_ids": ["FR-001"],
                    }
                ],
                "requested_validation_commands": [
                    {
                        "executable": "python",
                        "arguments": ["-m", "pytest", "-q"],
                        "working_directory": ".",
                        "purpose": "Verify fix",
                        "related_task_id": "TASK-001",
                    }
                ],
            }
        elif call_idx == 12:
            # Re-review confirms remediation fix
            req_e, arch_e, plan_e = _refs_for_wf(active_orch, wf_id)
            payload = {
                "contract_version": QUALITY_CONTRACT_VERSION,
                "project_id": proj_id,
                "workflow_id": wf_id,
                "execution_id": "cr-3",
                "review_scope": "Post-QA fix re-review",
                "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(
                    mode="json"
                ),
                "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                "verdict": "APPROVED",
                "findings": [],
                "checks_performed": ["Guard verification"],
                "files_reviewed": ["calc.py"],
                "security_assessment": "Clean",
                "architecture_compliance": "Aligned",
            }
        elif call_idx == 13:
            # QA Retest runs full pytest in Docker -> PASSES!
            req_e, arch_e, plan_e = _refs_for_wf(active_orch, wf_id)
            payload = {
                "test_plan": {
                    "project_id": proj_id,
                    "workflow_id": wf_id,
                    "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(
                    mode="json"
                ),
                    "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                    "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                    "test_suites": ["tests/test_calc.py", "tests/test_acceptance.py"],
                    "test_cases": [
                        {
                            "test_case_id": "TC-001",
                            "title": "Retest full suite",
                            "description": "Verify fix passes in Docker",
                            "test_type": "integration",
                            "related_requirement_ids": ["FR-001"],
                            "related_task_ids": ["TASK-001"],
                            "execution_method": "python -m pytest -q",
                            "expected_result": "3 passed",
                            "priority": "HIGH",
                        }
                    ],
                },
                "proposed_commands": [
                    {
                        "executable": "python",
                        "arguments": ["-m", "pytest", "-q"],
                        "working_directory": ".",
                        "purpose": "QA Docker retest",
                        "related_task_id": "TASK-001",
                    }
                ],
            }
        else:
            req_e, arch_e, plan_e = _refs_for_wf(active_orch, wf_id)
            payload = {
                "project_id": proj_id,
                "workflow_id": wf_id,
                "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(
                    mode="json"
                ),
                "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                "documents": [
                    {
                        "document_type": "README",
                        "title": "CalcStudio Docs",
                        "content": (
                            "# CalcStudio\nVerified `calc.py`, `tests/test_calc.py`, and "
                            "`tests/test_acceptance.py` via `python -m pytest -q`."
                        ),
                        "source_references": ["COMP-001"],
                        "intended_audience": "Developers",
                    }
                ],
            }
        return InferenceResponse(
            provider="groq",
            model="fake-model",
            kind=ResponseKind.FINAL,
            text=json.dumps(payload),
        )

    gw.complete = AsyncMock(side_effect=scripted_infer)  # type: ignore[method-assign]
    gw._test_active_orch = orch  # type: ignore[attr-defined]

    run = svc.submit_project_brief(
        FullSDLCProjectInput(
            project_name="CalcLoopStudio",
            workspace_root=str(ws),
            brief=RequirementsAnalysisInput(
                project_name="CalcLoopStudio",
                project_description="Build calc module with add and zero-safe divide.",
            ),
            target_files_by_task={"TASK-001": ["calc.py", "tests/test_calc.py"]},
        )
    )
    wf_ref_holder["wf_id"] = run.workflow_id
    wf_ref_holder["proj_id"] = run.project_id

    # Gate 1: Request changes -> generates v2 Requirements -> Approve v2
    run = await svc.start_workflow(run.workflow_id)
    svc.request_stage_changes(
        run.workflow_id,
        stage_id=STAGE_REQUIREMENTS_ANALYSIS,
        feedback="Clarify ValueError requirement explicitly",
    )
    run = await svc.resume_workflow(run.workflow_id)
    assert run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    svc.approve_stage(run.workflow_id, stage_id=STAGE_REQUIREMENTS_ANALYSIS)

    # Gate 2: Arch -> Approve
    run = await svc.resume_workflow(run.workflow_id)
    svc.approve_stage(run.workflow_id, stage_id=STAGE_SOLUTION_ARCHITECTURE)

    # Gate 3: Plan -> Approve
    run = await svc.resume_workflow(run.workflow_id)
    svc.approve_stage(run.workflow_id, stage_id=STAGE_ENGINEERING_PLANNING)

    # Dev -> CR 1 fails -> CR fix -> CR 2 passes -> QA 1 Docker fails -> Debugger -> Gate
    run = await svc.resume_workflow(run.workflow_id)
    assert run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    assert run.current_stage_id == STAGE_REMEDIATION

    # Simulate factory restart / fresh orchestrator & service across remediation boundary!
    orch2 = compose_full_sdlc_factory(settings=settings, gateway=gw)
    gw._test_active_orch = orch2  # type: ignore[attr-defined]
    svc2 = FullSDLCFactoryService(orch2)
    svc2.recover_interrupted_workflows()

    # Approve remediation on fresh instance -> Dev fix -> Re-review -> QA Retest -> Docs gate
    svc2.approve_stage(run.workflow_id, stage_id=STAGE_REMEDIATION)
    run = await svc2.resume_workflow(run.workflow_id)
    assert run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    assert run.current_stage_id == STAGE_DOCUMENTATION_APPROVAL

    svc2.approve_stage(run.workflow_id, stage_id=STAGE_DOCUMENTATION_APPROVAL)
    run = await svc2.resume_workflow(run.workflow_id)
    assert run.status == WorkflowStatus.COMPLETED

    final_report = svc2.get_final_delivery_report(run.workflow_id)
    assert final_report is not None
    assert final_report.requirements_version == 2
    assert final_report.final_status == FullDeliveryStatus.COMPLETED
    assert len(final_report.quality_delivery_report.debugging_history) == 1
    assert len(final_report.quality_delivery_report.remediation_history) >= 2
    assert final_report.execution_metrics["skipped_stages"] == 0
    assert final_report.quality_delivery_report.delivery_ready is True

    status = svc2.get_workflow_status(run.workflow_id)
    assert status["stage_statuses"][STAGE_CONDITIONAL_DEBUGGING] == StageStatus.SUCCEEDED.value
    assert status["stage_statuses"][STAGE_REMEDIATION] == StageStatus.SUCCEEDED.value
    assert status["stage_statuses"][STAGE_RE_REVIEW_RETEST] == StageStatus.SUCCEEDED.value
    assert svc2.get_lineage(run.workflow_id).lineage_valid is True
