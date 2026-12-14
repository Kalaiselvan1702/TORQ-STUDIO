"""Unit tests for EngineeringPlannerAgent upstream gates, DAG checks, and readiness."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.agents import (
    ENGINEERING_PLANNER_ID,
    EngineeringPlannerAgent,
    register_phase4_specialists,
)
from torq_studio.config import StudioSettings
from torq_studio.runtime.contracts import AgentInvocation, AgentStatus

if TYPE_CHECKING:
    from pathlib import Path


def _srs_payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "project_name": "InvoiceFlow",
        "executive_summary": {
            "project_overview": "Local invoice utility.",
            "problem_addressed": "Manual mistakes.",
            "intended_outcome": "Validated invoices.",
        },
        "problem_definition": {
            "current_problem": "No automation.",
            "existing_limitations": ["Manual steps"],
            "intended_improvement": "Exact totals.",
        },
        "objectives": [
            {
                "objective_id": "OBJ-001",
                "title": "Exact totals",
                "description": "Compute totals",
                "success_indicator": "Tests pass",
                "confirmation_status": "confirmed",
            }
        ],
        "stakeholders": [
            {
                "stakeholder_id": "STK-001",
                "role": "User",
                "needs": ["Create invoices"],
                "responsibilities": ["Provide items"],
                "source_reference": "Brief",
            }
        ],
        "functional_requirements": [
            {
                "requirement_id": "FR-001",
                "title": "Calculate totals",
                "description": "Compute exact sum.",
                "rationale": "Core need.",
                "priority": "HIGH",
                "acceptance_criteria": ["Decimal sum matches items"],
                "source_reference": "Brief",
                "confirmation_status": "confirmed",
            }
        ],
        "non_functional_requirements": [],
        "constraints": {
            "confirmed_technical": ["Python 3.11+"],
            "budget": [],
            "time": [],
            "platform": [],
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
            "requirement_to_acceptance_criteria": {"FR-001": ["Decimal sum matches items"]},
            "requirement_to_assumptions": {},
            "requirement_to_open_questions": {},
        },
    }


def _arch_payload(*, req_ver: int = 1, diagnostic_only: bool = False) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "art-req-1",
        "source_requirements_version": req_ver,
        "diagnostic_only": diagnostic_only,
        "architecture_overview": {
            "summary": "Layered design",
            "architectural_style": "Modular",
            "design_objectives": ["Testable domain logic"],
            "key_trade_offs": [],
        },
        "architecture_principles": [
            {
                "name": "Modularity",
                "rationale": "Clean boundaries",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "system_components": [
            {
                "component_id": "COMP-001",
                "name": "InvoiceCalculator",
                "responsibility": "Calculates invoice sums.",
                "inputs": ["Items"],
                "outputs": ["Total"],
                "dependencies": [],
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "architecture_diagram_mermaid": "flowchart TD\n    COMP-001[InvoiceCalculator]",
        "data_architecture": {
            "entities": [],
            "relationships": [],
            "storage_responsibilities": [],
            "data_ownership": [],
            "data_lifecycle": [],
            "sensitive_data_handling": ["No secrets stored"],
        },
        "api_and_integration_design": {
            "applicable": False,
            "api_boundaries": [],
            "endpoints_or_contracts": [],
            "integration_dependencies": [],
            "error_handling_approach": "Typed exceptions",
        },
        "technology_decisions": [
            {
                "technology": "Python 3.11+",
                "purpose": "Runtime",
                "rationale": "Confirmed user constraint.",
                "alternatives_considered": ["Go"],
                "advantages": ["Decimal stdlib"],
                "trade_offs": ["Local runtime required"],
                "related_requirement_ids": ["FR-001"],
                "confirmation_status": "confirmed",
            }
        ],
        "security_architecture": {
            "authentication": "Local user",
            "authorization": "Workspace bounds",
            "secrets_handling": "Scrubbed logs",
            "data_protection": "Validated input",
            "input_validation": "Pydantic models",
            "auditability": "Logs",
            "dependency_risks": [],
            "trust_boundaries": ["CLI -> Domain"],
        },
        "deployment_architecture": {
            "runtime_environment": "Local Python",
            "application_components": ["InvoiceCalculator"],
            "database": "None yet",
            "external_services": [],
            "configuration_approach": "Settings",
            "environment_separation": "Dev vs user workspace",
        },
        "failure_handling_and_observability": {
            "failure_boundaries": ["Domain validation"],
            "retry_considerations": [],
            "logging": "Structured stdout",
            "metrics": [],
            "monitoring": "Exit codes",
            "recovery_considerations": ["Stateless computation retry"],
        },
        "architecture_decision_records": [
            {
                "adr_id": "ADR-001",
                "title": "Decimal Sums",
                "decision": "Use Decimal.",
                "context": "Precision.",
                "rationale": "Exact cents.",
                "alternatives": ["float"],
                "consequences": ["Serialize cleanly"],
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "requirement_traceability": {"FR-001": ["COMP-001", "ADR-001"]},
        "risks_and_limitations": {
            "design_risks": [],
            "unresolved_technical_choices": [],
            "known_limitations": [],
        },
    }


def _plan_payload(*, ready: bool = True, unresolved: list[str] | None = None) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "art-req-1",
        "source_requirements_version": 1,
        "source_architecture_artifact_id": "art-arch-1",
        "source_architecture_version": 1,
        "executive_summary": {
            "implementation_strategy": "Build calculator core and unit verification.",
            "delivery_stages": ["Domain module", "Tests"],
            "key_dependencies": [],
            "important_risks": [],
        },
        "epics": [
            {
                "epic_id": "EPIC-001",
                "title": "Core Calculation",
                "objective": "Implement FR-001.",
                "scope": "Calculator component COMP-001.",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "tasks": [
            {
                "task_id": "TASK-001",
                "epic_id": "EPIC-001",
                "title": "Build InvoiceCalculator model",
                "description": "Implement decimal calculation.",
                "technical_instructions": "Use Decimal types.",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": [],
                "expected_inputs": ["Items"],
                "expected_outputs": ["Calculator module"],
                "acceptance_criteria": ["Decimal sum matches items"],
                "suggested_tests": ["Unit test positive/negative decimals"],
                "priority": "HIGH",
                "complexity": "SMALL",
                "risk_notes": "Validate inputs.",
                "verification_requirements": ["pytest passes"],
            }
        ],
        "dependency_graph": {"TASK-001": []},
        "implementation_sequence": ["TASK-001"],
        "execution_levels": [["TASK-001"]],
        "testing_strategy": {
            "unit_tests": ["InvoiceCalculator tests"],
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
                "goal": "Core calculator verified",
                "included_epic_ids": ["EPIC-001"],
                "completion_criteria": ["Unit suite green"],
                "dependencies": [],
            }
        ],
        "risk_mitigation_plan": [],
        "requirement_coverage": [
            {
                "requirement_id": "FR-001",
                "planned": True,
                "task_ids": ["TASK-001"],
                "acceptance_criteria": ["Decimal sum matches items"],
                "verification_activities": ["pytest unit test"],
            }
        ],
        "unplanned_requirements": [],
        "readiness_report": {
            "planning_completeness": "complete" if ready else "partial",
            "unresolved_decisions": unresolved or [],
            "unplanned_requirements": [],
            "external_dependencies": [],
            "risks_requiring_human_intervention": [],
            "ready_for_developer_execution": ready,
        },
    }


@pytest.mark.asyncio
async def test_engineering_planner_rejects_unapproved_diagnostic_and_version_mismatch(
    tmp_path: Path,
) -> None:
    """Planner rejects unapproved artifacts, diagnostic architectures, and version drift."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gateway = ModelGateway(settings)
    gateway.complete = AsyncMock()  # type: ignore[method-assign]
    registry = register_phase4_specialists(settings=settings, gateway=gateway)
    planner = registry.get_agent(ENGINEERING_PLANNER_ID)
    assert isinstance(planner, EngineeringPlannerAgent)

    req_ref_ok = {
        "artifact_id": "art-req-1",
        "version": 1,
        "artifact_type": "requirements_specification",
        "approval_status": "approved",
    }
    arch_ref_unapproved = {
        "artifact_id": "art-arch-1",
        "version": 1,
        "artifact_type": "architecture_specification",
        "approval_status": "pending",
    }
    res1 = await planner.execute(
        AgentInvocation(
            agent_id=ENGINEERING_PLANNER_ID,
            input_payload={
                "requirements_spec": _srs_payload(),
                "requirements_artifact_ref": req_ref_ok,
                "architecture_spec": _arch_payload(),
                "architecture_artifact_ref": arch_ref_unapproved,
            },
        )
    )
    assert res1.status == AgentStatus.VALIDATION_FAILED
    gateway.complete.assert_not_called()

    # Mismatched requirements version referenced by architecture (v1 vs v2)
    req_ref_v2 = dict(req_ref_ok, version=2)
    arch_ref_ok = dict(arch_ref_unapproved, approval_status="approved")
    res2 = await planner.execute(
        AgentInvocation(
            agent_id=ENGINEERING_PLANNER_ID,
            input_payload={
                "requirements_spec": _srs_payload(),
                "requirements_artifact_ref": req_ref_v2,
                "architecture_spec": _arch_payload(req_ver=1),
                "architecture_artifact_ref": arch_ref_ok,
            },
        )
    )
    assert res2.status == AgentStatus.VALIDATION_FAILED
    gateway.complete.assert_not_called()

    # Diagnostic architecture rejection
    res3 = await planner.execute(
        AgentInvocation(
            agent_id=ENGINEERING_PLANNER_ID,
            input_payload={
                "requirements_spec": _srs_payload(),
                "requirements_artifact_ref": req_ref_ok,
                "architecture_spec": _arch_payload(diagnostic_only=True),
                "architecture_artifact_ref": arch_ref_ok,
            },
        )
    )
    assert res3.status == AgentStatus.VALIDATION_FAILED


@pytest.mark.asyncio
async def test_engineering_planner_valid_plan_honest_not_ready_and_invalid_component_rejection(
    tmp_path: Path,
) -> None:
    """Planner validates upstream coverage cleanly and blocks invalid COMP references."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gateway = ModelGateway(settings)
    registry = register_phase4_specialists(settings=settings, gateway=gateway)
    planner = registry.get_agent(ENGINEERING_PLANNER_ID)

    req_ref = {
        "artifact_id": "art-req-1",
        "version": 1,
        "artifact_type": "requirements_specification",
        "approval_status": "approved",
    }
    arch_ref = {
        "artifact_id": "art-arch-1",
        "version": 1,
        "artifact_type": "architecture_specification",
        "approval_status": "approved",
    }

    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text=json.dumps(_plan_payload(ready=True)),
        )
    )
    ok = await planner.execute(
        AgentInvocation(
            agent_id=ENGINEERING_PLANNER_ID,
            input_payload={
                "requirements_spec": _srs_payload(),
                "requirements_artifact_ref": req_ref,
                "architecture_spec": _arch_payload(),
                "architecture_artifact_ref": arch_ref,
            },
        )
    )
    assert ok.status == AgentStatus.SUCCEEDED
    assert ok.validated_output is not None
    assert ok.validated_output["readiness_report"]["ready_for_developer_execution"] is True

    # Unresolved decision yields honest ready_for_developer_execution=False
    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text=json.dumps(
                _plan_payload(ready=False, unresolved=["Awaiting database backend choice"])
            ),
        )
    )
    partial = await planner.execute(
        AgentInvocation(
            agent_id=ENGINEERING_PLANNER_ID,
            input_payload={
                "requirements_spec": _srs_payload(),
                "requirements_artifact_ref": req_ref,
                "architecture_spec": _arch_payload(),
                "architecture_artifact_ref": arch_ref,
            },
        )
    )
    assert partial.status == AgentStatus.SUCCEEDED
    assert partial.validated_output is not None
    assert partial.validated_output["readiness_report"]["ready_for_developer_execution"] is False

    # Unknown component ID rejected via cross-validation + bounded repair
    bad_plan = deepcopy(_plan_payload())
    bad_plan["tasks"][0]["related_component_ids"] = ["COMP-404"]
    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(bad_plan),
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(bad_plan),
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(bad_plan),
            ),
        ]
    )
    bad = await planner.execute(
        AgentInvocation(
            agent_id=ENGINEERING_PLANNER_ID,
            input_payload={
                "requirements_spec": _srs_payload(),
                "requirements_artifact_ref": req_ref,
                "architecture_spec": _arch_payload(),
                "architecture_artifact_ref": arch_ref,
            },
        )
    )
    assert bad.status == AgentStatus.VALIDATION_FAILED
