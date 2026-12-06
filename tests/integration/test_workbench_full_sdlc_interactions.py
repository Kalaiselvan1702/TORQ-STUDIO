"""End-to-end Workbench HTTP API Integration Test with Live Docker & Rejected Gate Flow."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from torq_code.config import Settings
from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.ui.app import create_ui_app
from torq_studio.config import StudioSettings
from torq_studio.development.contracts import compute_sha256_text
from torq_studio.quality.artifact_checks import to_artifact_reference
from torq_studio.quality.contracts import QUALITY_CONTRACT_VERSION
from torq_studio.quality.quality_workflow import compose_full_sdlc_factory
from torq_studio.workflows.contracts import (
    STAGE_DOCUMENTATION_APPROVAL,
    STAGE_ENGINEERING_PLANNING,
    STAGE_REQUIREMENTS_ANALYSIS,
    STAGE_SOLUTION_ARCHITECTURE,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.asyncio
async def test_workbench_full_sdlc_end_to_end_and_rejected_gate(tmp_path: Path) -> None:
    """Drive full SDLC lifecycle via /api/studio/* routes with live Docker QA & rejected path."""
    if not await DockerSandboxManager().is_docker_available():
        pytest.fail("Docker sandbox is required for Phase 9 Workbench full SDLC E2E check.")

    app_ws = tmp_path / "app_ws"
    app_ws.mkdir()
    proj_ws = tmp_path / "wb_calc_proj"
    proj_ws.mkdir()

    code_py = "def add(a: int, b: int) -> int:\n    return a + b\n"
    test_py = "from calc import add\n\ndef test_add():\n    assert add(2, 5) == 7\n"

    studio_settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path / "studio_data",
        studio_db_path=tmp_path / "studio.db",
        max_concurrent_developers=2,
        max_concurrent_agents=2,
        max_concurrent_per_workflow=2,
        max_concurrent_per_project=2,
    )
    gateway = ModelGateway(studio_settings)
    orch = compose_full_sdlc_factory(settings=studio_settings, gateway=gateway)
    wf_holder: dict[str, str] = {}

    async def scripted_wb(request: Any, *_args: Any, **_kwargs: Any) -> InferenceResponse:
        sys_text = request.messages[0].content or ""
        wf_id = wf_holder["wf_id"]
        proj_id = wf_holder["proj_id"]

        if "You are the Requirements Analyst" in sys_text:
            payload: dict[str, Any] = {
                "schema_version": "1.0.0",
                "project_name": "WB Calc",
                "executive_summary": {
                    "project_overview": "Simple adder verified by Docker pytest.",
                    "problem_addressed": "Demonstrate Workbench end-to-end flow.",
                    "intended_outcome": "Clean verified calc.py module.",
                },
                "problem_definition": {
                    "current_problem": "Missing adder helper.",
                    "existing_limitations": ["None"],
                    "intended_improvement": "Add calc.add()",
                },
                "objectives": [
                    {
                        "objective_id": "OBJ-001",
                        "title": "Adder",
                        "description": "Implement calc.add()",
                        "success_indicator": "pytest passes",
                        "confirmation_status": "confirmed",
                    }
                ],
                "stakeholders": [
                    {
                        "stakeholder_id": "STK-001",
                        "role": "Engineer",
                        "needs": ["Accurate arithmetic"],
                        "responsibilities": ["Maintain"],
                        "source_reference": "brief",
                    }
                ],
                "functional_requirements": [
                    {
                        "requirement_id": "FR-001",
                        "title": "Add function",
                        "description": "calc.add(a, b) returns sum.",
                        "rationale": "Core requirement",
                        "priority": "HIGH",
                        "acceptance_criteria": ["add(2, 5) == 7"],
                        "source_reference": "brief",
                        "confirmation_status": "confirmed",
                    }
                ],
                "non_functional_requirements": [],
                "constraints": {
                    "confirmed_technical": ["Python 3.12"],
                    "budget": [],
                    "time": [],
                    "platform": ["Docker sandbox"],
                    "regulatory_or_institutional": [],
                    "other": [],
                    "contradictions_or_ambiguities": [],
                },
                "assumptions": [],
                "out_of_scope": [],
                "risks": [],
                "dependencies": [],
                "open_questions": [],
                "traceability_summary": {
                    "objective_to_requirements": {"OBJ-001": ["FR-001"]},
                    "requirement_to_acceptance_criteria": {"FR-001": ["add(2, 5) == 7"]},
                    "requirement_to_assumptions": {},
                    "requirement_to_open_questions": {},
                },
            }
        elif "You are the Solution Architect" in sys_text:
            req_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
            )[-1]
            payload = {
                "schema_version": "1.0.0",
                "source_requirements_artifact_id": req_e.artifact_id,
                "source_requirements_version": req_e.version,
                "diagnostic_only": False,
                "architecture_overview": {
                    "summary": "Single calc.py module + tests/test_calc.py.",
                    "architectural_style": "Module",
                    "design_objectives": ["Simplicity"],
                    "key_trade_offs": ["None"],
                },
                "architecture_principles": [
                    {
                        "name": "Pure Function",
                        "rationale": "Stateless addition",
                        "related_requirement_ids": ["FR-001"],
                    }
                ],
                "system_components": [
                    {
                        "component_id": "COMP-001",
                        "name": "CalcCore",
                        "responsibility": "Implements add()",
                        "inputs": ["int", "int"],
                        "outputs": ["int"],
                        "dependencies": [],
                        "related_requirement_ids": ["FR-001"],
                    }
                ],
                "architecture_diagram_mermaid": "flowchart TD\n  COMP-001[CalcCore]",
                "data_architecture": {"sensitive_data_handling": ["None"]},
                "api_and_integration_design": {
                    "applicable": True,
                    "error_handling_approach": "Strict types",
                },
                "technology_decisions": [
                    {
                        "technology": "Python + pytest",
                        "purpose": "Execution",
                        "rationale": "Standard",
                        "alternatives_considered": ["unittest"],
                        "advantages": ["Simple"],
                        "trade_offs": ["None"],
                        "related_requirement_ids": ["FR-001"],
                        "confirmation_status": "confirmed",
                    }
                ],
                "security_architecture": {
                    "authentication": "None",
                    "authorization": "Workspace boundary",
                    "secrets_handling": "None",
                    "data_protection": "Stateless",
                    "input_validation": "Type annotations",
                    "auditability": "Orchestrator",
                    "trust_boundaries": ["Workspace"],
                },
                "deployment_architecture": {
                    "runtime_environment": "Docker",
                    "application_components": ["CalcCore"],
                    "database": "None",
                    "configuration_approach": "None",
                    "environment_separation": "Ephemeral",
                },
                "failure_handling_and_observability": {
                    "failure_boundaries": ["None"],
                    "logging": "None",
                    "monitoring": "QA",
                    "recovery_considerations": ["None"],
                },
                "architecture_decision_records": [
                    {
                        "adr_id": "ADR-001",
                        "title": "Calc Module",
                        "decision": "Create calc.py",
                        "context": "Demo",
                        "rationale": "Direct",
                        "alternatives": ["Package"],
                        "consequences": ["Fast"],
                        "related_requirement_ids": ["FR-001"],
                    }
                ],
                "requirement_traceability": {"FR-001": ["COMP-001"]},
            }
        elif "You are the Engineering Planner" in sys_text:
            req_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
            )[-1]
            arch_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="architecture_specification", latest_only=True
            )[-1]
            payload = {
                "schema_version": "1.0.0",
                "source_requirements_artifact_id": req_e.artifact_id,
                "source_requirements_version": req_e.version,
                "source_architecture_artifact_id": arch_e.artifact_id,
                "source_architecture_version": arch_e.version,
                "executive_summary": {
                    "implementation_strategy": "Single implementation task + test",
                    "delivery_stages": ["Impl"],
                    "key_dependencies": [],
                    "important_risks": [],
                },
                "epics": [
                    {
                        "epic_id": "EPIC-001",
                        "title": "Calc",
                        "objective": "Implement calc.py",
                        "scope": "calc.py",
                        "related_requirement_ids": ["FR-001"],
                    }
                ],
                "tasks": [
                    {
                        "task_id": "TASK-001",
                        "epic_id": "EPIC-001",
                        "title": "Create calc & tests",
                        "description": "Write calc.py and tests/test_calc.py",
                        "technical_instructions": "Write add() and pytest",
                        "related_component_ids": ["COMP-001"],
                        "related_requirement_ids": ["FR-001"],
                        "dependencies": [],
                        "expected_inputs": ["arch"],
                        "expected_outputs": ["calc.py", "tests/test_calc.py"],
                        "acceptance_criteria": ["add(2, 5) == 7"],
                        "suggested_tests": ["tests/test_calc.py"],
                        "priority": "HIGH",
                        "complexity": "SMALL",
                        "risk_notes": "Low",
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
                    "acceptance_verification": ["FR-001"],
                },
                "milestones": [
                    {
                        "milestone_id": "MS-001",
                        "goal": "Verified calc",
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
                        "acceptance_criteria": ["add(2, 5) == 7"],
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
        elif "You are the Developer Agent" in sys_text:
            payload = {
                "task_id": "TASK-001",
                "implementation_summary": "Created calc.py and tests/test_calc.py",
                "proposed_changes": [
                    {
                        "relative_path": "calc.py",
                        "operation": "CREATE",
                        "new_content": code_py,
                        "content_sha256": compute_sha256_text(code_py),
                        "reason": "Adder implementation",
                        "related_task_id": "TASK-001",
                        "related_requirement_ids": ["FR-001"],
                    },
                    {
                        "relative_path": "tests/test_calc.py",
                        "operation": "CREATE",
                        "new_content": test_py,
                        "content_sha256": compute_sha256_text(test_py),
                        "reason": "Adder test",
                        "related_task_id": "TASK-001",
                        "related_requirement_ids": ["FR-001"],
                    },
                ],
                "requested_validation_commands": [
                    {
                        "executable": "python",
                        "arguments": ["-m", "pytest", "-q"],
                        "working_directory": ".",
                        "purpose": "Docker test",
                        "related_task_id": "TASK-001",
                    }
                ],
            }
        elif "You are the Code Reviewer" in sys_text:
            req_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
            )[-1]
            arch_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="architecture_specification", latest_only=True
            )[-1]
            plan_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="engineering_plan", latest_only=True
            )[-1]
            payload = {
                "contract_version": QUALITY_CONTRACT_VERSION,
                "project_id": proj_id,
                "workflow_id": wf_id,
                "execution_id": "cr-wb",
                "review_scope": "Full calc review",
                "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(mode="json"),
                "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                "verdict": "APPROVED",
                "findings": [],
                "checks_performed": ["Syntax", "Tests"],
                "files_reviewed": ["calc.py", "tests/test_calc.py"],
                "security_assessment": "Clean",
                "architecture_compliance": "Clean",
            }
        elif "You are the QA / Test Engineer" in sys_text:
            req_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
            )[-1]
            arch_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="architecture_specification", latest_only=True
            )[-1]
            plan_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="engineering_plan", latest_only=True
            )[-1]
            payload = {
                "test_plan": {
                    "project_id": proj_id,
                    "workflow_id": wf_id,
                    "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(
                        mode="json"
                    ),
                    "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                    "architecture_reference": to_artifact_reference(arch_e).model_dump(
                        mode="json"
                    ),
                    "test_suites": ["tests/test_calc.py"],
                    "test_cases": [
                        {
                            "test_case_id": "TC-001",
                            "title": "Add Suite",
                            "description": "Docker pytest run",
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
                        "purpose": "QA Docker check",
                        "related_task_id": "TASK-001",
                    }
                ],
            }
        else:
            req_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
            )[-1]
            arch_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="architecture_specification", latest_only=True
            )[-1]
            plan_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="engineering_plan", latest_only=True
            )[-1]
            payload = {
                "project_id": proj_id,
                "workflow_id": wf_id,
                "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(mode="json"),
                "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                "documents": [
                    {
                        "document_type": "README",
                        "title": "WB Calc Docs",
                        "content": "# WB Calc\n`calc.py` verified via `python -m pytest -q`.",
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

    gateway.complete = AsyncMock(side_effect=scripted_wb)  # type: ignore[method-assign]

    app = create_ui_app(
        workspace_root=str(app_ws),
        settings=Settings(_env_file=None),
        session_db_path=tmp_path / "sessions.db",
        projects_file=tmp_path / "projects.json",
        studio_db_path=tmp_path / "studio.db",
        studio_settings=studio_settings,
        studio_orchestrator=orch,
    )
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    # 1. Create project & workflow via HTTP
    res_create = client.post(
        "/api/studio/projects",
        json={
            "project_name": "WB Calc",
            "project_description": "Adder module with Docker pytest QA via Workbench API.",
            "workspace_root": str(proj_ws),
        },
    )
    assert res_create.status_code == 201
    wf_id = res_create.json()["workflow"]["workflow_id"]
    proj_id = res_create.json()["project"]["project_id"]
    wf_holder["wf_id"] = wf_id
    wf_holder["proj_id"] = proj_id

    # 2. Start & approve through Requirements -> Architecture -> Plan -> Dev -> QA -> Docs
    res_start = client.post(f"/api/studio/workflows/{wf_id}/start", json={"wait": True})
    assert res_start.status_code == 200
    assert res_start.json()["workflow"]["status"] == "waiting_for_approval"

    for stage_id in (
        STAGE_REQUIREMENTS_ANALYSIS,
        STAGE_SOLUTION_ARCHITECTURE,
        STAGE_ENGINEERING_PLANNING,
        STAGE_DOCUMENTATION_APPROVAL,
    ):
        aprs = client.get(f"/api/studio/approvals?workflow_id={wf_id}&status=pending").json()
        target = next(a for a in aprs["approvals"] if a["stage_id"] == stage_id)
        dec = client.post(
            f"/api/studio/approvals/{target['approval_id']}/approve",
            json={
                "expected_artifact_id": target["artifact"]["artifact_id"],
                "expected_artifact_version": target["artifact"]["version"],
            },
        )
        assert dec.status_code == 200
        res_resume = client.post(f"/api/studio/workflows/{wf_id}/resume", json={"wait": True})
        assert res_resume.status_code == 200

    # Verify workflow completed + delivery report + outputs + diffs + lineage via Workbench HTTP API
    wf_final = client.get(f"/api/studio/workflows/{wf_id}").json()
    assert wf_final["status"] == "completed"
    deliv = client.get(f"/api/studio/workflows/{wf_id}/delivery").json()
    assert deliv["available"] is True
    assert deliv["report"]["quality_delivery_report"]["qa_outcome"] == "PASSED"
    assert deliv["report"]["quality_delivery_report"]["code_review_outcome"] == "APPROVED"

    diffs = client.get(f"/api/studio/workspace/diffs?workflow_id={wf_id}").json()
    assert diffs["total"] == 2

    outputs = client.get(f"/api/studio/workspace/execution-outputs?workflow_id={wf_id}").json()
    assert len(outputs["commands"]) >= 1
    assert len(outputs["qa_reports"]) >= 1

    lineage = client.get(f"/api/studio/workflows/{wf_id}/lineage").json()
    assert lineage["lineage_valid"] is True
    assert len(lineage["artifacts"]) >= 5

    # 3. Verify rejected gate blocks downstream cleanly on a second workflow
    rej_ws = tmp_path / "rej_proj"
    rej_ws.mkdir()
    res_rej_create = client.post(
        "/api/studio/projects",
        json={
            "project_name": "RejProj",
            "project_description": "Verify rejected gate blocks downstream execution.",
            "workspace_root": str(rej_ws),
        },
    ).json()
    rej_wf = res_rej_create["workflow"]["workflow_id"]
    wf_holder["wf_id"] = rej_wf
    wf_holder["proj_id"] = res_rej_create["project"]["project_id"]

    client.post(f"/api/studio/workflows/{rej_wf}/start", json={"wait": True})
    rej_aprs = client.get(f"/api/studio/approvals?workflow_id={rej_wf}&status=pending").json()
    rej_gate = rej_aprs["approvals"][0]
    rej_resp = client.post(
        f"/api/studio/approvals/{rej_gate['approval_id']}/reject",
        json={"feedback": "Scope rejected"},
    )
    assert rej_resp.status_code == 200
    assert rej_resp.json()["workflow"]["status"] == "failed"
