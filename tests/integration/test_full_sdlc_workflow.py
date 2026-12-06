"""Full end-to-end Phase 4 -> 5 -> 6 SDLC integration tests with real Docker execution."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.config import StudioSettings
from torq_studio.development.contracts import compute_sha256_text
from torq_studio.orchestration.models import WorkflowStatus
from torq_studio.quality.artifact_checks import to_artifact_reference
from torq_studio.quality.contracts import QUALITY_CONTRACT_VERSION
from torq_studio.quality.quality_workflow import (
    STAGE_DOCUMENTATION_APPROVAL,
    STAGE_REMEDIATION,
    compose_full_sdlc_factory,
    create_quality_delivery_workflow,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.asyncio
async def test_full_sdlc_review_fix_qa_fail_debug_remediation_retest_docs_live_docker(
    tmp_path: Path,
) -> None:
    """Exercise full SDLC across real SQLite, filesystem, and Docker container sandbox."""
    if not await DockerSandboxManager().is_docker_available():
        pytest.fail("Docker sandbox is required for Phase 6 live container E2E verification.")

    ws = tmp_path / "calc_project"
    (ws / "tests").mkdir(parents=True)
    # Customer acceptance test in workspace omitted from Developer's initial narrow run
    (ws / "tests" / "test_acceptance.py").write_text(
        "import pytest\nfrom calc import add, divide\n\n"
        "def test_acceptance_add():\n    assert add(2, 3) == 5\n\n"
        "def test_acceptance_divide_zero():\n"
        "    with pytest.raises(ValueError):\n        divide(1, 0)\n",
        encoding="utf-8",
        newline="\n",
    )
    settings = StudioSettings(studio_db_path=tmp_path / "studio.db")
    gateway = ModelGateway(settings)

    orch = compose_full_sdlc_factory(settings=settings, gateway=gateway)
    proj = orch.create_project(name="CalcFactory", workspace_root=str(ws))

    # Create seed planning workflow & approved upstream artifacts
    from torq_studio.agents.contracts import EngineeringPlan
    from torq_studio.orchestration.models import StageDefinition, WorkflowDefinition

    plan_dict = {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "req-1",
        "source_requirements_version": 1,
        "source_architecture_artifact_id": "arch-1",
        "source_architecture_version": 1,
        "executive_summary": {
            "implementation_strategy": "Build calc module + pytest suite",
            "delivery_stages": ["Core", "Verify"],
            "key_dependencies": [],
            "important_risks": [],
        },
        "epics": [
            {
                "epic_id": "EPIC-001",
                "title": "Calc",
                "objective": "Arithmetic",
                "scope": "calc.py",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "tasks": [
            {
                "task_id": "TASK-001",
                "epic_id": "EPIC-001",
                "title": "Calculator module and unit tests",
                "description": "Implement add/multiply and pytest tests",
                "technical_instructions": "Write calc.py and tests/test_calc.py",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": [],
                "expected_inputs": ["spec"],
                "expected_outputs": ["calc.py", "tests/test_calc.py"],
                "acceptance_criteria": ["add(2,3)==5", "mul(2,3)==6"],
                "suggested_tests": ["tests/test_calc.py"],
                "priority": "HIGH",
                "complexity": "SMALL",
                "risk_notes": "Keep deterministic",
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
                "acceptance_criteria": ["add(2,3)==5", "mul(2,3)==6"],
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
            "summary": "Calculator",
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
    seed_wf = orch.create_workflow(
        project_id=proj.project_id,
        definition=WorkflowDefinition(
            workflow_definition_id="seed-e2e",
            name="Seed",
            description="Seed",
            stages=[StageDefinition(stage_id="seed", name="Seed", sequence=1)],
        ),
    )
    req_e = orch.artifact_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=seed_wf.workflow_id,
        stage_id="seed",
        artifact_type="requirements_specification",
        producer_agent_id="requirements_analyst",
        content='{"requirements": ["FR-001"]}',
    )
    arch_e = orch.artifact_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=seed_wf.workflow_id,
        stage_id="seed",
        artifact_type="architecture_specification",
        producer_agent_id="solution_architect",
        content=json.dumps(arch_dict),
    )
    plan_e = orch.artifact_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=seed_wf.workflow_id,
        stage_id="seed",
        artifact_type="engineering_plan",
        producer_agent_id="engineering_planner",
        content=json.dumps(plan_dict),
    )
    for e in (req_e, arch_e, plan_e):
        apr = orch.approval_manager.create_approval_request(
            workflow_id=seed_wf.workflow_id,
            stage_id="seed",
            artifact_id=e.artifact_id,
            artifact_version=e.version,
        )
        orch.approval_manager.approve(apr.approval_id, actor_type="user", actor_id="user")
    req_e = orch.artifact_store.get_artifact(req_e.artifact_id) or req_e
    arch_e = orch.artifact_store.get_artifact(arch_e.artifact_id) or arch_e
    plan_e = orch.artifact_store.get_artifact(plan_e.artifact_id) or plan_e

    run = create_quality_delivery_workflow(
        orch,
        project_id=proj.project_id,
        engineering_plan=EngineeringPlan.model_validate(plan_dict),
        engineering_plan_artifact=plan_e,
        requirements_artifact=req_e,
        architecture_artifact=arch_e,
    )

    # Code evolution: CR adds divide() cleanly -> QA acceptance catches divide(1,0) bug
    # -> Debugger diagnoses -> Approval -> Developer fixes -> QA retest passes in Docker.
    v1_calc = "def add(a: int, b: int) -> int:\n    return a + b\n"
    v1_test = "from calc import add\n\ndef test_add_basic():\n    assert add(2, 3) == 5\n"
    v2_calc = (
        "def add(a: int, b: int) -> int:\n    return a + b\n\n"
        "def divide(a: float, b: float) -> float:\n    return a / b\n"
    )
    v2_test = (
        "from calc import add, divide\n\n"
        "def test_add_basic():\n    assert add(2, 3) == 5\n\n"
        "def test_divide_basic():\n    assert divide(6, 2) == 3\n"
    )
    v3_calc = (
        "def add(a: int, b: int) -> int:\n    return a + b\n\n"
        "def divide(a: float, b: float) -> float:\n"
        "    if b == 0:\n        raise ValueError('Cannot divide by zero')\n"
        "    return a / b\n"
    )

    req_ref = to_artifact_reference(req_e).model_dump(mode="json")
    arch_ref = to_artifact_reference(arch_e).model_dump(mode="json")
    plan_ref = to_artifact_reference(plan_e).model_dump(mode="json")

    scripted_outputs: list[dict[str, Any]] = [
        # 1. Initial DeveloperAgent implementation (runs targeted tests/test_calc.py only)
        {
            "task_id": "TASK-001",
            "implementation_summary": "Initial add module and unit test",
            "proposed_changes": [
                {
                    "relative_path": "calc.py",
                    "operation": "CREATE",
                    "new_content": v1_calc,
                    "content_sha256": compute_sha256_text(v1_calc),
                    "reason": "Create calc",
                    "related_task_id": "TASK-001",
                    "related_requirement_ids": ["FR-001"],
                },
                {
                    "relative_path": "tests/test_calc.py",
                    "operation": "CREATE",
                    "new_content": v1_test,
                    "content_sha256": compute_sha256_text(v1_test),
                    "reason": "Create unit test",
                    "related_task_id": "TASK-001",
                    "related_requirement_ids": ["FR-001"],
                },
            ],
            "requested_validation_commands": [
                {
                    "executable": "python",
                    "arguments": ["-m", "pytest", "tests/test_calc.py", "-q"],
                    "working_directory": ".",
                    "purpose": "Initial unit test",
                    "related_task_id": "TASK-001",
                }
            ],
        },
        # 2. Code Reviewer 1 -> CHANGES_REQUIRED (missing divide() required for acceptance)
        {
            "contract_version": QUALITY_CONTRACT_VERSION,
            "project_id": proj.project_id,
            "workflow_id": run.workflow_id,
            "execution_id": "rev-1",
            "review_scope": "Initial review",
            "engineering_plan_reference": plan_ref,
            "requirements_reference": req_ref,
            "architecture_reference": arch_ref,
            "verdict": "CHANGES_REQUIRED",
            "findings": [
                {
                    "finding_id": "rf-div",
                    "severity": "HIGH",
                    "category": "Requirement compliance",
                    "title": "Missing divide() function",
                    "description": "calc.py lacks divide() required by acceptance contract.",
                    "affected_file": "calc.py",
                    "affected_line_start": 1,
                    "affected_line_end": 2,
                    "related_task_ids": ["TASK-001"],
                    "related_requirement_ids": ["FR-001"],
                    "evidence": "def add(a: int, b: int) -> int:",
                    "impact": "Incomplete feature",
                    "recommendation": "Implement divide(a, b) in calc.py",
                    "status": "OPEN",
                }
            ],
            "checks_performed": ["Requirement compliance"],
            "files_reviewed": ["calc.py", "tests/test_calc.py"],
            "security_assessment": "Pure python module",
            "architecture_compliance": "Missing divide interface",
        },
        # 3. DeveloperAgent review-remediation (adds divide without zero check)
        {
            "task_id": "TASK-001",
            "implementation_summary": "Add divide and basic divide unit test",
            "proposed_changes": [
                {
                    "relative_path": "calc.py",
                    "operation": "UPDATE",
                    "expected_original_sha256": compute_sha256_text(v1_calc),
                    "new_content": v2_calc,
                    "content_sha256": compute_sha256_text(v2_calc),
                    "reason": "Add divide",
                    "related_task_id": "TASK-001",
                    "related_requirement_ids": ["FR-001"],
                },
                {
                    "relative_path": "tests/test_calc.py",
                    "operation": "UPDATE",
                    "expected_original_sha256": compute_sha256_text(v1_test),
                    "new_content": v2_test,
                    "content_sha256": compute_sha256_text(v2_test),
                    "reason": "Add basic divide test",
                    "related_task_id": "TASK-001",
                    "related_requirement_ids": ["FR-001"],
                },
            ],
            "requested_validation_commands": [
                {
                    "executable": "python",
                    "arguments": ["-m", "pytest", "tests/test_calc.py", "-q"],
                    "working_directory": ".",
                    "purpose": "Unit tests",
                    "related_task_id": "TASK-001",
                }
            ],
        },
        # 4. Code Reviewer 2 (Re-review) -> APPROVED
        {
            "contract_version": QUALITY_CONTRACT_VERSION,
            "project_id": proj.project_id,
            "workflow_id": run.workflow_id,
            "execution_id": "rev-2",
            "review_scope": "Re-review",
            "engineering_plan_reference": plan_ref,
            "requirements_reference": req_ref,
            "architecture_reference": arch_ref,
            "verdict": "APPROVED",
            "findings": [],
            "checks_performed": ["Correctness", "Requirement compliance"],
            "files_reviewed": ["calc.py", "tests/test_calc.py"],
            "security_assessment": "Safe",
            "architecture_compliance": "Compliant with CalculatorCore",
        },
        # 5. QA Engineer 1 -> runs full pytest in Docker -> acceptance zero test FAILS
        {
            "test_plan": {
                "project_id": proj.project_id,
                "workflow_id": run.workflow_id,
                "engineering_plan_reference": plan_ref,
                "requirements_reference": req_ref,
                "architecture_reference": arch_ref,
                "test_suites": ["tests/test_calc.py", "tests/test_acceptance.py"],
                "test_cases": [
                    {
                        "test_case_id": "TC-001",
                        "title": "Verify add and divide acceptance",
                        "description": "Runs real full pytest suite",
                        "test_type": "integration",
                        "related_requirement_ids": ["FR-001"],
                        "related_task_ids": ["TASK-001"],
                        "execution_method": "python -m pytest -q",
                        "expected_result": "4 passed",
                        "priority": "HIGH",
                    }
                ],
            },
            "proposed_commands": [
                {
                    "executable": "python",
                    "arguments": ["-m", "pytest", "-q"],
                    "working_directory": ".",
                    "purpose": "Run full pytest suite in Docker",
                    "related_task_id": "TASK-001",
                }
            ],
        },
        # 6. DebuggerAgent -> diagnoses missing ValueError guard in divide() & proposes remediation
        {
            "workflow_id": run.workflow_id,
            "project_id": proj.project_id,
            "related_task_ids": ["TASK-001"],
            "symptoms": [
                "test_acceptance_divide_zero raised ZeroDivisionError instead of ValueError"
            ],
            "observed_evidence": ["calc.py line 5 executes a / b without checking b == 0"],
            "reproduction_steps": ["python -m pytest -q"],
            "root_cause_hypotheses": [
                {
                    "category": "Input validation failures",
                    "description": "divide() does not validate zero divisor",
                    "supporting_evidence": ["calc.py:5 return a / b"],
                    "verification_status": "VERIFIED",
                    "confidence": "HIGH",
                }
            ],
            "verified_root_causes": [
                {
                    "category": "Input validation failures",
                    "summary": "Missing b == 0 ValueError check in divide()",
                    "evidence_references": ["calc.py:5"],
                    "affected_files": ["calc.py"],
                }
            ],
            "affected_components": ["COMP-001"],
            "proposed_remediation": {
                "related_failed_task_ids": ["TASK-001"],
                "affected_files": ["calc.py"],
                "conceptual_changes": "Guard b == 0 in divide() and raise ValueError",
                "expected_result": "All 4 pytest cases pass",
                "related_requirement_ids": ["FR-001"],
                "engineering_plan_sufficient": True,
                "requires_planning_revision": False,
            },
        },
        # 7. DeveloperAgent approved remediation fix (v2_calc -> v3_calc)
        {
            "task_id": "TASK-001",
            "implementation_summary": "Add ValueError guard in divide() per approved remediation",
            "proposed_changes": [
                {
                    "relative_path": "calc.py",
                    "operation": "UPDATE",
                    "expected_original_sha256": compute_sha256_text(v2_calc),
                    "new_content": v3_calc,
                    "content_sha256": compute_sha256_text(v3_calc),
                    "reason": "Raise ValueError when b == 0",
                    "related_task_id": "TASK-001",
                    "related_requirement_ids": ["FR-001"],
                }
            ],
            "requested_validation_commands": [
                {
                    "executable": "python",
                    "arguments": ["-m", "pytest", "-q"],
                    "working_directory": ".",
                    "purpose": "Verify full suite",
                    "related_task_id": "TASK-001",
                }
            ],
        },
        # 8. Re-review (Code Reviewer v3) -> APPROVED
        {
            "contract_version": QUALITY_CONTRACT_VERSION,
            "project_id": proj.project_id,
            "workflow_id": run.workflow_id,
            "execution_id": "rev-3",
            "review_scope": "Post-remediation re-review",
            "engineering_plan_reference": plan_ref,
            "requirements_reference": req_ref,
            "architecture_reference": arch_ref,
            "verdict": "APPROVED",
            "findings": [],
            "checks_performed": ["Correctness", "Input validation"],
            "files_reviewed": ["calc.py", "tests/test_calc.py"],
            "security_assessment": "Verified safe",
            "architecture_compliance": "Matches CalculatorCore",
        },
        # 9. QA Retest -> runs REAL full pytest inside Docker -> 4 passed!
        {
            "test_plan": {
                "project_id": proj.project_id,
                "workflow_id": run.workflow_id,
                "engineering_plan_reference": plan_ref,
                "requirements_reference": req_ref,
                "architecture_reference": arch_ref,
                "test_suites": ["tests/test_calc.py", "tests/test_acceptance.py"],
                "test_cases": [
                    {
                        "test_case_id": "TC-001",
                        "title": "Retest add and divide",
                        "description": "Verify fix passes full pytest suite",
                        "test_type": "integration",
                        "related_requirement_ids": ["FR-001"],
                        "related_task_ids": ["TASK-001"],
                        "execution_method": "python -m pytest -q",
                        "expected_result": "4 passed",
                        "priority": "HIGH",
                    }
                ],
            },
            "proposed_commands": [
                {
                    "executable": "python",
                    "arguments": ["-m", "pytest", "-q"],
                    "working_directory": ".",
                    "purpose": "QA Retest in Docker",
                    "related_task_id": "TASK-001",
                }
            ],
        },
        # 10. DocumentationAgent -> verified Markdown README referencing real files & commands
        {
            "project_id": proj.project_id,
            "workflow_id": run.workflow_id,
            "engineering_plan_reference": plan_ref,
            "requirements_reference": req_ref,
            "architecture_reference": arch_ref,
            "documents": [
                {
                    "document_type": "README",
                    "title": "CalcFactory README",
                    "content": (
                        "# CalcFactory\nImplements `calc.py` verified by `tests/test_calc.py` "
                        "using `python -m pytest -q`."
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
        p = scripted_outputs[idx]
        idx += 1
        return InferenceResponse(
            kind=ResponseKind.FINAL,
            text=json.dumps(p, default=str),
            model="mock-model",
            provider="mock",
        )

    gateway.complete = AsyncMock(side_effect=_script)  # type: ignore[method-assign]

    # Phase A: Impl -> CR1 -> Rem -> CR2 -> QA1 (Docker FAIL) -> Debug -> PAUSE
    run1 = await orch.start_workflow(run.workflow_id)
    assert run1.status == WorkflowStatus.WAITING_FOR_APPROVAL, (
        f"failure_reason={run1.failure_reason!r}, stage={run1.current_stage_id!r}"
    )
    rem_aprs = orch.get_pending_approvals(run.workflow_id)
    assert len(rem_aprs) == 1
    assert rem_aprs[0].stage_id == STAGE_REMEDIATION

    # Verify QA v1 legitimately recorded real Docker failure!
    qa_reports_v1 = orch.artifact_store.list_artifacts(
        workflow_id=run.workflow_id, artifact_type="qa_test_execution_report", latest_only=False
    )
    assert len(qa_reports_v1) == 1
    assert json.loads(qa_reports_v1[0].content)["verdict"] == "FAILED"
    assert json.loads(qa_reports_v1[0].content)["failed_count"] >= 1

    # Approve remediation -> Dev fix -> Re-review -> QA Retest (Docker PASS) -> Docs gate
    orch.approve_stage(rem_aprs[0].approval_id, actor_id="lead_eng", feedback="Fix add operator")
    run2 = await orch.resume_workflow(run.workflow_id)
    assert run2.status == WorkflowStatus.WAITING_FOR_APPROVAL
    doc_aprs = orch.get_pending_approvals(run.workflow_id)
    assert len(doc_aprs) == 1
    assert doc_aprs[0].stage_id == STAGE_DOCUMENTATION_APPROVAL

    # Human approves Documentation -> Final Delivery completes!
    orch.approve_stage(doc_aprs[0].approval_id, actor_id="lead_eng", feedback="Approve delivery")
    run3 = await orch.resume_workflow(run.workflow_id)
    assert run3.status == WorkflowStatus.COMPLETED
    assert run3.metadata["delivery_ready"] is True

    # Verify full versioned artifact chain survived in SQLite
    all_rev = orch.artifact_store.list_artifacts(
        workflow_id=run.workflow_id, artifact_type="code_review_report", latest_only=False
    )
    assert len(all_rev) == 3  # v1 CHANGES_REQUIRED, v2 APPROVED, v3 re-review APPROVED
    all_qa = orch.artifact_store.list_artifacts(
        workflow_id=run.workflow_id, artifact_type="qa_test_execution_report", latest_only=False
    )
    assert len(all_qa) == 2  # v1 FAILED (real Docker), v2 PASSED (real Docker)
    assert json.loads(all_qa[-1].content)["verdict"] == "PASSED"
    assert json.loads(all_qa[-1].content)["passed_count"] == 4

    deliv = orch.artifact_store.list_artifacts(
        workflow_id=run.workflow_id, artifact_type="final_delivery_report"
    )
    assert len(deliv) == 1
    deliv_json = json.loads(deliv[0].content)
    assert deliv_json["delivery_ready"] is True
    assert deliv_json["code_review_outcome"] == "APPROVED"
    assert deliv_json["qa_outcome"] == "PASSED"
    assert len(deliv_json["debugging_history"]) == 1
    assert (ws / "calc.py").read_text(encoding="utf-8") == v3_calc
