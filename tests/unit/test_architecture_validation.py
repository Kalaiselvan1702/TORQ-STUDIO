"""Unit tests for ArchitectureSpecification schema, Mermaid, and traceability rules."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest
from pydantic import ValidationError

from torq_studio.agents.contracts import (
    ArchitectureSpecification,
    ArtifactReference,
    RequirementsSpecification,
    validate_architecture_against_requirements,
)


def _srs_for_arch() -> RequirementsSpecification:
    return RequirementsSpecification.model_validate(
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


def _valid_arch_dict() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "art-req-1",
        "source_requirements_version": 1,
        "diagnostic_only": False,
        "architecture_overview": {
            "summary": "Modular local CLI and domain service architecture.",
            "architectural_style": "Modular Layered Architecture",
            "design_objectives": ["Keep invoice calculations isolated and testable."],
            "key_trade_offs": ["Simplicity of single-process storage vs concurrent scaling."],
        },
        "architecture_principles": [
            {
                "name": "Separation of Concerns",
                "rationale": "Separate invoice domain arithmetic from persistence.",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "system_components": [
            {
                "component_id": "COMP-001",
                "name": "InvoiceDomainService",
                "responsibility": "Validates line items and computes deterministic totals.",
                "inputs": ["LineItemInput"],
                "outputs": ["InvoiceRecord"],
                "dependencies": ["COMP-002"],
                "related_requirement_ids": ["FR-001"],
            },
            {
                "component_id": "COMP-002",
                "name": "InvoiceStorageAdapter",
                "responsibility": "Persists validated invoices atomically on disk.",
                "inputs": ["InvoiceRecord"],
                "outputs": ["PersistedInvoiceRef"],
                "dependencies": [],
                "related_requirement_ids": ["FR-001", "NFR-001"],
            },
        ],
        "architecture_diagram_mermaid": (
            "flowchart LR\n"
            '    COMP-001["InvoiceDomainService"] --> COMP-002["InvoiceStorageAdapter"]'
        ),
        "data_architecture": {
            "entities": [
                {
                    "name": "Invoice",
                    "responsibility": "Represents a billed invoice.",
                    "key_attributes": ["invoice_id", "line_items", "total"],
                    "lifecycle_notes": "Created and stored locally.",
                }
            ],
            "relationships": ["Invoice contains 1..N LineItem entries"],
            "storage_responsibilities": ["Atomic JSON or SQLite persistence"],
            "data_ownership": ["User owns all local workspace invoice files"],
            "data_lifecycle": ["Created on validation, retained on local disk"],
            "sensitive_data_handling": ["No payment credentials stored or logged"],
        },
        "api_and_integration_design": {
            "applicable": True,
            "api_boundaries": ["Python service boundary"],
            "endpoints_or_contracts": [
                {
                    "name": "create_invoice",
                    "responsibility": "Validate and persist a new invoice.",
                    "request_contract": "InvoiceCreateRequest",
                    "response_contract": "InvoiceRecord",
                    "error_handling": "Raise domain ValidationError on invalid amounts.",
                }
            ],
            "integration_dependencies": ["DEP-001"],
            "error_handling_approach": "Typed domain exceptions mapped cleanly to CLI exit codes.",
        },
        "technology_decisions": [
            {
                "technology": "Python 3.11+",
                "purpose": "Primary application runtime",
                "rationale": "Specified as confirmed technical constraint.",
                "alternatives_considered": ["Go", "Node.js"],
                "advantages": ["Decimal stdlib precision", "Matches user constraint"],
                "trade_offs": ["Requires local Python runtime"],
                "related_requirement_ids": ["FR-001"],
                "confirmation_status": "confirmed",
            }
        ],
        "security_architecture": {
            "authentication": "Local OS user execution context (no remote auth needed).",
            "authorization": "Workspace directory boundary checks on export.",
            "secrets_handling": "No secrets stored; secret scrubbing applied to logs.",
            "data_protection": "Strict atomic writes and path traversal guards.",
            "input_validation": "Pydantic schema + non-negative decimal validation.",
            "auditability": "Sequential invoice IDs and creation timestamps.",
            "dependency_risks": ["Minimal external dependency surface"],
            "trust_boundaries": ["User CLI input -> Domain validator -> Local storage"],
        },
        "deployment_architecture": {
            "runtime_environment": "Local Python 3.11+ environment",
            "application_components": ["InvoiceFlow CLI + Domain Engine"],
            "database": "Local SQLite or structured JSON storage (TBD in open question)",
            "external_services": [],
            "configuration_approach": "Explicit environment variables and project config",
            "environment_separation": "Isolated test workspace vs user project directory",
        },
        "failure_handling_and_observability": {
            "failure_boundaries": ["Input validation rejects invalid items before storage"],
            "retry_considerations": ["Safe atomic overwrite prevention"],
            "logging": "Structured stdout/file logs without PII or financial secrets.",
            "metrics": ["Execution duration logged per operation"],
            "monitoring": "CLI exit status and error report output.",
            "recovery_considerations": ["Write-to-temp then atomic rename prevents partial files"],
        },
        "architecture_decision_records": [
            {
                "adr_id": "ADR-001",
                "title": "Use Decimal Arithmetic for Totals",
                "decision": "Represent monetary line items with Python Decimal.",
                "context": "Binary float rounding causes invoice discrepancies.",
                "rationale": "Deterministic exact financial rounding.",
                "alternatives": ["IEEE 754 float"],
                "consequences": ["Strings/Decimals must serialize deterministically to JSON."],
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "requirement_traceability": {
            "FR-001": ["COMP-001", "COMP-002", "ADR-001"],
            "NFR-001": ["COMP-002"],
        },
        "risks_and_limitations": {
            "design_risks": ["Tax rounding jurisdiction rules still pending confirmation."],
            "unresolved_technical_choices": ["Pending confirmation on SQLite vs JSON files"],
            "known_limitations": ["Single-user local execution scope"],
        },
    }


def test_valid_architecture_spec_and_cross_validation_pass() -> None:
    """Architecture validates against matching approved RequirementsSpecification."""
    srs = _srs_for_arch()
    arch = ArchitectureSpecification.model_validate(_valid_arch_dict())
    req_ref = ArtifactReference(
        artifact_id="art-req-1",
        version=1,
        artifact_type="requirements_specification",
        approval_status="approved",
    )
    errors = validate_architecture_against_requirements(arch, srs, req_ref=req_ref)
    assert errors == []


def test_architecture_rejects_decorative_diagram_and_component_cycles() -> None:
    """Diagram missing declared components and cyclic component graphs are rejected."""
    bad_diag = deepcopy(_valid_arch_dict())
    bad_diag["architecture_diagram_mermaid"] = "flowchart TD\n    A --> B"
    with pytest.raises(ValidationError, match="missing component IDs"):
        ArchitectureSpecification.model_validate(bad_diag)

    cyclic = deepcopy(_valid_arch_dict())
    cyclic["system_components"][1]["dependencies"] = ["COMP-001"]
    with pytest.raises(ValidationError, match="Circular dependency"):
        ArchitectureSpecification.model_validate(cyclic)


def test_cross_validation_catches_unknown_requirement_and_version_mismatch() -> None:
    """Unknown FR IDs and stale requirement versions are rejected."""
    srs = _srs_for_arch()
    bad = deepcopy(_valid_arch_dict())
    bad["system_components"][0]["related_requirement_ids"] = ["FR-999"]
    arch = ArchitectureSpecification.model_validate(bad)

    req_ref = ArtifactReference(
        artifact_id="art-req-1",
        version=2,
        artifact_type="requirements_specification",
        approval_status="approved",
    )
    errors = validate_architecture_against_requirements(arch, srs, req_ref=req_ref)
    assert any("v1" in e and "v2" in e for e in errors)
    assert any("FR-999" in e for e in errors)
