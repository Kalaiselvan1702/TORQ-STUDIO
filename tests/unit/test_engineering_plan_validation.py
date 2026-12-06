"""Unit tests for EngineeringPlan schema, TaskDependencyResolver DAG, and readiness."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest
from pydantic import ValidationError

from torq_studio.agents.contracts import (
    ArchitectureSpecification,
    ArtifactReference,
    EngineeringPlan,
    RequirementsSpecification,
    validate_plan_against_upstream,
)


def _srs_and_arch() -> tuple[RequirementsSpecification, ArchitectureSpecification]:
    srs = RequirementsSpecification.model_validate(
        {
            "schema_version": "1.0.0",
            "project_name": "InvoiceFlow",
            "executive_summary": {
                "project_overview": "Local invoice manager.",
                "problem_addressed": "Manual spreadsheets.",
                "intended_outcome": "Validated invoices.",
            },
            "problem_definition": {
                "current_problem": "Manual errors.",
                "existing_limitations": ["No validation"],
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
                    "responsibilities": ["Input data"],
                    "source_reference": "Brief",
                }
            ],
            "functional_requirements": [
                {
                    "requirement_id": "FR-001",
                    "title": "Invoice Total",
                    "description": "Compute exact decimal sum.",
                    "rationale": "Avoid math errors.",
                    "priority": "HIGH",
                    "acceptance_criteria": ["Decimal sum matches items"],
                    "source_reference": "Brief",
                    "confirmation_status": "confirmed",
                }
            ],
            "non_functional_requirements": [
                {
                    "requirement_id": "NFR-001",
                    "category": "performance",
                    "title": "Response Time",
                    "description": "Unspecified target.",
                    "target_metric": None,
                    "target_status": "unspecified",
                    "priority": "MEDIUM",
                    "acceptance_criteria": ["Confirm latency target."],
                    "source_reference": "Derived",
                    "confirmation_status": "unspecified",
                }
            ],
            "constraints": {},
            "assumptions": [],
            "out_of_scope": [],
            "risks": [],
            "dependencies": [],
            "open_questions": [],
            "traceability_summary": {
                "objective_to_requirements": {"OBJ-001": ["FR-001", "NFR-001"]},
                "requirement_to_acceptance_criteria": {
                    "FR-001": ["Decimal sum matches items"]
                },
                "requirement_to_assumptions": {},
                "requirement_to_open_questions": {},
            },
        }
    )
    arch = ArchitectureSpecification.model_validate(
        {
            "schema_version": "1.0.0",
            "source_requirements_artifact_id": "art-req-1",
            "source_requirements_version": 1,
            "diagnostic_only": False,
            "architecture_overview": {
                "summary": "Modular domain and storage layers.",
                "architectural_style": "Modular Layered",
                "design_objectives": ["Testable domain logic"],
                "key_trade_offs": [],
            },
            "architecture_principles": [
                {
                    "name": "Modularity",
                    "rationale": "Separates validation from I/O.",
                    "related_requirement_ids": ["FR-001"],
                }
            ],
            "system_components": [
                {
                    "component_id": "COMP-001",
                    "name": "InvoiceDomainService",
                    "responsibility": "Validates and totals items.",
                    "inputs": ["Items"],
                    "outputs": ["Record"],
                    "dependencies": ["COMP-002"],
                    "related_requirement_ids": ["FR-001"],
                },
                {
                    "component_id": "COMP-002",
                    "name": "InvoiceStorageAdapter",
                    "responsibility": "Atomic write/read storage.",
                    "inputs": ["Record"],
                    "outputs": ["File"],
                    "dependencies": [],
                    "related_requirement_ids": ["NFR-001"],
                },
            ],
            "architecture_diagram_mermaid": (
                "flowchart LR\n    COMP-001[Domain] --> COMP-002[Storage]"
            ),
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
                    "rationale": "Confirmed user constraint",
                    "alternatives_considered": ["Go"],
                    "advantages": ["Decimal stdlib"],
                    "trade_offs": ["Local runtime"],
                    "related_requirement_ids": ["FR-001"],
                    "confirmation_status": "confirmed",
                }
            ],
            "security_architecture": {
                "authentication": "OS user",
                "authorization": "Workspace bounds",
                "secrets_handling": "Scrub logs",
                "data_protection": "Atomic write",
                "input_validation": "Pydantic models",
                "auditability": "Logs",
                "dependency_risks": [],
                "trust_boundaries": ["CLI -> Storage"],
            },
            "deployment_architecture": {
                "runtime_environment": "Local Python",
                "application_components": ["InvoiceFlow"],
                "database": "Local JSON/SQLite",
                "external_services": [],
                "configuration_approach": "Typed settings",
                "environment_separation": "Test vs user",
            },
            "failure_handling_and_observability": {
                "failure_boundaries": ["Input validation"],
                "retry_considerations": [],
                "logging": "Structured logs",
                "metrics": [],
                "monitoring": "Exit code",
                "recovery_considerations": ["Atomic rename"],
            },
            "architecture_decision_records": [
                {
                    "adr_id": "ADR-001",
                    "title": "Decimal Totals",
                    "decision": "Use Decimal.",
                    "context": "Rounding",
                    "rationale": "Exact math",
                    "alternatives": ["float"],
                    "consequences": ["JSON serialization"],
                    "related_requirement_ids": ["FR-001"],
                }
            ],
            "requirement_traceability": {
                "FR-001": ["COMP-001", "ADR-001"],
                "NFR-001": ["COMP-002"],
            },
            "risks_and_limitations": {},
        }
    )
    return srs, arch


def _valid_plan_dict() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "art-req-1",
        "source_requirements_version": 1,
        "source_architecture_artifact_id": "art-arch-1",
        "source_architecture_version": 1,
        "executive_summary": {
            "implementation_strategy": "Build storage adapter first, then decimal invoice domain.",
            "delivery_stages": ["Core storage", "Domain calculation", "Verification"],
            "key_dependencies": ["DEP-001"],
            "important_risks": ["Tax rule clarification"],
        },
        "epics": [
            {
                "epic_id": "EPIC-001",
                "title": "Invoice Core & Storage",
                "objective": "Deliver reliable local invoice calculation and persistence.",
                "scope": "Storage adapter and invoice calculation module.",
                "related_requirement_ids": ["FR-001", "NFR-001"],
            }
        ],
        "tasks": [
            {
                "task_id": "TASK-001",
                "epic_id": "EPIC-001",
                "title": "Implement atomic InvoiceStorageAdapter",
                "description": "Write storage adapter using safe temp-file rename.",
                "technical_instructions": (
                    "Create storage module under src/ respecting workspace bounds."
                ),
                "related_component_ids": ["COMP-002"],
                "related_requirement_ids": ["FR-001", "NFR-001"],
                "dependencies": [],
                "expected_inputs": ["Validated InvoiceRecord dictionary"],
                "expected_outputs": ["Persisted invoice file path"],
                "acceptance_criteria": ["Atomic write leaves no partial files on failure."],
                "suggested_tests": ["Unit test write/load round-trip in tmp_path."],
                "priority": "HIGH",
                "complexity": "SMALL",
                "risk_notes": "Verify disk permission errors raise clean typed exceptions.",
                "verification_requirements": ["pytest unit tests pass"],
            },
            {
                "task_id": "TASK-002",
                "epic_id": "EPIC-001",
                "title": "Implement Decimal InvoiceDomainService",
                "description": "Compute line-item subtotals and exact invoice totals.",
                "technical_instructions": "Use Decimal precision and connect to COMP-002.",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": ["TASK-001"],
                "expected_inputs": ["LineItem list"],
                "expected_outputs": ["Saved InvoiceRecord"],
                "acceptance_criteria": ["Exact decimal totals persist cleanly via COMP-002."],
                "suggested_tests": ["Unit test multi-item decimal rounding and integration save."],
                "priority": "HIGH",
                "complexity": "MEDIUM",
                "risk_notes": "Reject negative prices or zero quantities.",
                "verification_requirements": ["pytest unit & integration tests pass"],
            },
        ],
        "dependency_graph": {
            "TASK-001": [],
            "TASK-002": ["TASK-001"],
        },
        "implementation_sequence": ["TASK-001", "TASK-002"],
        "execution_levels": [["TASK-001"], ["TASK-002"]],
        "testing_strategy": {
            "unit_tests": ["Arithmetic and validation unit tests"],
            "integration_tests": ["Domain service + storage round-trip"],
            "api_tests": [],
            "security_tests": ["Path traversal rejection on storage export"],
            "performance_checks": [],
            "end_to_end_tests": ["CLI invoice creation smoke test"],
            "acceptance_verification": ["Verify FR-001 acceptance criteria in pytest."],
        },
        "milestones": [
            {
                "milestone_id": "MS-001",
                "goal": "Complete core invoice creation and persistence",
                "included_epic_ids": ["EPIC-001"],
                "completion_criteria": ["All EPIC-001 tests passing."],
                "dependencies": [],
            }
        ],
        "risk_mitigation_plan": [
            {
                "risk_id": "ERISK-001",
                "risk": "Floating-point rounding drift",
                "impact": "HIGH",
                "mitigation": "Mandate Decimal everywhere in TASK-002.",
            }
        ],
        "requirement_coverage": [
            {
                "requirement_id": "FR-001",
                "planned": True,
                "task_ids": ["TASK-001", "TASK-002"],
                "acceptance_criteria": ["Exact decimal totals persist cleanly via COMP-002."],
                "verification_activities": ["pytest unit & integration suite"],
            },
            {
                "requirement_id": "NFR-001",
                "planned": True,
                "task_ids": ["TASK-001"],
                "acceptance_criteria": ["Confirm latency expectations prior to optimization."],
                "verification_activities": ["Baseline timing measurement"],
            },
        ],
        "unplanned_requirements": [],
        "readiness_report": {
            "planning_completeness": "complete",
            "unresolved_decisions": [],
            "unplanned_requirements": [],
            "external_dependencies": ["DEP-001"],
            "risks_requiring_human_intervention": [],
            "ready_for_developer_execution": True,
        },
    }


def test_valid_engineering_plan_and_cross_checks_pass() -> None:
    """Valid dependency-ordered plan validates cleanly against upstream specs."""
    srs, arch = _srs_and_arch()
    plan = EngineeringPlan.model_validate(_valid_plan_dict())
    req_ref = ArtifactReference(
        artifact_id="art-req-1",
        version=1,
        artifact_type="requirements_specification",
        approval_status="approved",
    )
    arch_ref = ArtifactReference(
        artifact_id="art-arch-1",
        version=1,
        artifact_type="architecture_specification",
        approval_status="approved",
    )
    assert (
        validate_plan_against_upstream(plan, srs, arch, req_ref=req_ref, arch_ref=arch_ref) == []
    )


def test_plan_rejects_cycles_and_invalid_sequence() -> None:
    """Task cycles and out-of-order sequences fail via TaskDependencyResolver."""
    cyclic = deepcopy(_valid_plan_dict())
    cyclic["tasks"][0]["dependencies"] = ["TASK-002"]
    cyclic["dependency_graph"]["TASK-001"] = ["TASK-002"]
    with pytest.raises(ValidationError, match="Circular dependency"):
        EngineeringPlan.model_validate(cyclic)

    wrong_seq = deepcopy(_valid_plan_dict())
    wrong_seq["implementation_sequence"] = ["TASK-002", "TASK-001"]
    with pytest.raises(ValidationError, match="before its prerequisite"):
        EngineeringPlan.model_validate(wrong_seq)


def test_plan_rejects_false_readiness_when_blockers_exist() -> None:
    """Readiness report cannot claim ready=True if unresolved_decisions exist."""
    bad_ready = deepcopy(_valid_plan_dict())
    bad_ready["readiness_report"]["unresolved_decisions"] = ["Need confirmed tax rule"]
    with pytest.raises(ValidationError, match="ready_for_developer_execution"):
        EngineeringPlan.model_validate(bad_ready)


def test_cross_check_catches_invalid_component_and_uncovered_requirement() -> None:
    """Invalid component references and missing FR coverage are flagged cleanly."""
    srs, arch = _srs_and_arch()
    bad = deepcopy(_valid_plan_dict())
    bad["tasks"][0]["related_component_ids"] = ["COMP-999"]
    bad["requirement_coverage"] = [bad["requirement_coverage"][1]]  # omit FR-001
    plan = EngineeringPlan.model_validate(bad)
    errors = validate_plan_against_upstream(plan, srs, arch)
    assert any("COMP-999" in e for e in errors)
    assert any("FR-001" in e for e in errors)
