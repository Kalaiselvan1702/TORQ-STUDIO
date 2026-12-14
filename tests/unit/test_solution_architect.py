"""Unit tests for SolutionArchitectAgent approval gates, traceability, and repair."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.agents import (
    SOLUTION_ARCHITECT_ID,
    SolutionArchitectAgent,
    register_phase4_specialists,
)
from torq_studio.config import StudioSettings
from torq_studio.runtime.contracts import AgentContextItem, AgentInvocation, AgentStatus

if TYPE_CHECKING:
    from pathlib import Path


def _srs_input_payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "project_name": "InvoiceFlow",
        "executive_summary": {
            "project_overview": "Local invoice drafting and export utility.",
            "problem_addressed": "Manual spreadsheets cause errors.",
            "intended_outcome": "Auditable invoice creation.",
        },
        "problem_definition": {
            "current_problem": "Manual errors.",
            "existing_limitations": ["No validation"],
            "intended_improvement": "Automated totals.",
        },
        "objectives": [
            {
                "objective_id": "OBJ-001",
                "title": "Accurate totals",
                "description": "Exact totals",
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
                "source_reference": "User brief",
            }
        ],
        "functional_requirements": [
            {
                "requirement_id": "FR-001",
                "title": "Calculate totals",
                "description": "Sum line items exactly.",
                "rationale": "Avoid math errors.",
                "priority": "HIGH",
                "acceptance_criteria": ["Exact decimal sum verified"],
                "source_reference": "User brief",
                "confirmation_status": "confirmed",
            }
        ],
        "non_functional_requirements": [
            {
                "requirement_id": "NFR-001",
                "category": "reliability",
                "title": "Atomic writes",
                "description": "Prevent partial invoice files.",
                "target_metric": None,
                "target_status": "unspecified",
                "priority": "HIGH",
                "acceptance_criteria": ["Temp rename atomic write"],
                "source_reference": "Derived",
                "confirmation_status": "derived",
            }
        ],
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
            "objective_to_requirements": {"OBJ-001": ["FR-001", "NFR-001"]},
            "requirement_to_acceptance_criteria": {"FR-001": ["Exact decimal sum verified"]},
            "requirement_to_assumptions": {},
            "requirement_to_open_questions": {},
        },
    }


def _valid_arch_output(*, req_ver: int = 1, diagnostic_only: bool = False) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "art-req-1",
        "source_requirements_version": req_ver,
        "diagnostic_only": diagnostic_only,
        "architecture_overview": {
            "summary": "Modular domain core and atomic storage adapter.",
            "architectural_style": "Modular Layered Architecture",
            "design_objectives": ["Separate decimal calculations from file persistence."],
            "key_trade_offs": ["Local simplicity over distributed concurrency."],
        },
        "architecture_principles": [
            {
                "name": "Modularity",
                "rationale": "Isolates validation rules.",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "system_components": [
            {
                "component_id": "COMP-001",
                "name": "InvoiceCalculator",
                "responsibility": "Validates and computes exact invoice totals.",
                "inputs": ["LineItems"],
                "outputs": ["InvoiceRecord"],
                "dependencies": ["COMP-002"],
                "related_requirement_ids": ["FR-001"],
            },
            {
                "component_id": "COMP-002",
                "name": "StorageAdapter",
                "responsibility": "Writes validated records atomically.",
                "inputs": ["InvoiceRecord"],
                "outputs": ["FileRef"],
                "dependencies": [],
                "related_requirement_ids": ["NFR-001"],
            },
        ],
        "architecture_diagram_mermaid": (
            "flowchart TD\n    COMP-001[InvoiceCalculator] --> COMP-002[StorageAdapter]"
        ),
        "data_architecture": {
            "entities": [
                {
                    "name": "InvoiceRecord",
                    "responsibility": "Stores calculated total and items.",
                    "key_attributes": ["id", "total"],
                    "lifecycle_notes": "Append-only export.",
                }
            ],
            "relationships": ["Invoice contains line items"],
            "storage_responsibilities": ["Workspace artifact persistence"],
            "data_ownership": ["Local operator"],
            "data_lifecycle": ["Created on validation"],
            "sensitive_data_handling": ["No credentials stored"],
        },
        "api_and_integration_design": {
            "applicable": False,
            "api_boundaries": ["Python service API"],
            "endpoints_or_contracts": [],
            "integration_dependencies": [],
            "error_handling_approach": "Raise typed validation errors.",
        },
        "technology_decisions": [
            {
                "technology": "Python 3.11+",
                "purpose": "Runtime",
                "rationale": "User-confirmed technical constraint.",
                "alternatives_considered": ["Node.js"],
                "advantages": ["Decimal precision"],
                "trade_offs": ["Requires local Python"],
                "related_requirement_ids": ["FR-001"],
                "confirmation_status": "confirmed",
            }
        ],
        "security_architecture": {
            "authentication": "OS user session",
            "authorization": "Workspace directory boundary checks",
            "secrets_handling": "Scrub logs of secret patterns",
            "data_protection": "Atomic write guards",
            "input_validation": "Pydantic schema enforcement",
            "auditability": "Timestamped records",
            "dependency_risks": ["Minimal runtime deps"],
            "trust_boundaries": ["Input parser -> StorageAdapter"],
        },
        "deployment_architecture": {
            "runtime_environment": "Local Python 3.11+",
            "application_components": ["InvoiceFlow CLI"],
            "database": "Pending decision (JSON vs SQLite)",
            "external_services": [],
            "configuration_approach": "Typed config settings",
            "environment_separation": "Separate test tmp workspaces",
        },
        "failure_handling_and_observability": {
            "failure_boundaries": ["Validation before disk write"],
            "retry_considerations": ["Safe temp file cleanup"],
            "logging": "Structured logs",
            "metrics": ["Execution duration"],
            "monitoring": "CLI status codes",
            "recovery_considerations": ["Atomic rename"],
        },
        "architecture_decision_records": [
            {
                "adr_id": "ADR-001",
                "title": "Decimal Invoice Calculations",
                "decision": "Use Decimal instead of float.",
                "context": "Avoids rounding drift.",
                "rationale": "Financial accuracy.",
                "alternatives": ["float64"],
                "consequences": ["Explicit JSON string/decimal serialization."],
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "requirement_traceability": {
            "FR-001": ["COMP-001", "ADR-001"],
            "NFR-001": ["COMP-002"],
        },
        "risks_and_limitations": {
            "design_risks": ["Storage format remains unconfirmed."],
            "unresolved_technical_choices": ["JSON files vs SQLite database"],
            "known_limitations": ["Local single-user execution"],
        },
    }


@pytest.mark.asyncio
async def test_solution_architect_rejects_unapproved_and_stale_inputs(tmp_path: Path) -> None:
    """Unapproved or stale requirements are rejected before calling the model gateway."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gateway = ModelGateway(settings)
    gateway.complete = AsyncMock()  # type: ignore[method-assign]
    registry = register_phase4_specialists(settings=settings, gateway=gateway)
    architect = registry.get_agent(SOLUTION_ARCHITECT_ID)
    assert isinstance(architect, SolutionArchitectAgent)

    unapproved = await architect.execute(
        AgentInvocation(
            agent_id=SOLUTION_ARCHITECT_ID,
            input_payload={
                "requirements_spec": _srs_input_payload(),
                "requirements_artifact_ref": {
                    "artifact_id": "art-req-1",
                    "version": 1,
                    "artifact_type": "requirements_specification",
                    "approval_status": "pending",
                },
            },
        )
    )
    assert unapproved.status == AgentStatus.VALIDATION_FAILED
    gateway.complete.assert_not_called()

    stale = await architect.execute(
        AgentInvocation(
            agent_id=SOLUTION_ARCHITECT_ID,
            input_payload={
                "requirements_spec": _srs_input_payload(),
                "requirements_artifact_ref": {
                    "artifact_id": "art-req-1",
                    "version": 1,
                    "artifact_type": "requirements_specification",
                    "approval_status": "approved",
                },
                "expected_requirements_version": 2,
            },
        )
    )
    assert stale.status == AgentStatus.VALIDATION_FAILED
    gateway.complete.assert_not_called()

    context_mismatch = await architect.execute(
        AgentInvocation(
            agent_id=SOLUTION_ARCHITECT_ID,
            input_payload={
                "requirements_spec": _srs_input_payload(),
                "requirements_artifact_ref": {
                    "artifact_id": "art-req-1",
                    "version": 1,
                    "artifact_type": "requirements_specification",
                    "approval_status": "approved",
                },
            },
            context_items=[
                AgentContextItem(
                    source_type="artifact",
                    source_ref="art-req-1@v2",
                    title="requirements_specification (v2)",
                    content="{}",
                    metadata={
                        "artifact_id": "art-req-1",
                        "version": "2",
                        "artifact_type": "requirements_specification",
                        "approval_status": "approved",
                    },
                )
            ],
        )
    )
    assert context_mismatch.status == AgentStatus.VALIDATION_FAILED


@pytest.mark.asyncio
async def test_solution_architect_succeeds_supports_diagnostic_and_rejects_bad_refs(
    tmp_path: Path,
) -> None:
    """Valid approved SRS produces ArchitectureSpecification; invalid req refs fail."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gateway = ModelGateway(settings)
    registry = register_phase4_specialists(settings=settings, gateway=gateway)
    architect = registry.get_agent(SOLUTION_ARCHITECT_ID)

    # 1. Valid production execution
    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text=json.dumps(_valid_arch_output()),
        )
    )
    ok = await architect.execute(
        AgentInvocation(
            agent_id=SOLUTION_ARCHITECT_ID,
            input_payload={
                "requirements_spec": _srs_input_payload(),
                "requirements_artifact_ref": {
                    "artifact_id": "art-req-1",
                    "version": 1,
                    "artifact_type": "requirements_specification",
                    "approval_status": "approved",
                },
            },
        )
    )
    assert ok.status == AgentStatus.SUCCEEDED
    assert ok.validated_output is not None
    assert "COMP-001" in ok.validated_output["architecture_diagram_mermaid"]
    assert ok.validated_output["risks_and_limitations"]["unresolved_technical_choices"]

    # 2. Explicit diagnostic mode works ONLY when diagnostic_only=True
    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text=json.dumps(_valid_arch_output(diagnostic_only=True)),
        )
    )
    diag = await architect.execute(
        AgentInvocation(
            agent_id=SOLUTION_ARCHITECT_ID,
            input_payload={
                "requirements_spec": _srs_input_payload(),
                "requirements_artifact_ref": {
                    "artifact_id": "art-req-1",
                    "version": 1,
                    "artifact_type": "requirements_specification",
                    "approval_status": "pending",
                },
                "diagnostic_mode": True,
            },
        )
    )
    assert diag.status == AgentStatus.SUCCEEDED
    assert diag.validated_output is not None
    assert diag.validated_output["diagnostic_only"] is True

    # 3. Unknown requirement reference rejected cleanly even after repair attempts
    bad_ref = deepcopy(_valid_arch_output())
    bad_ref["system_components"][0]["related_requirement_ids"] = ["FR-999"]
    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(bad_ref),
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(bad_ref),
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(bad_ref),
            ),
        ]
    )
    bad = await architect.execute(
        AgentInvocation(
            agent_id=SOLUTION_ARCHITECT_ID,
            input_payload={
                "requirements_spec": _srs_input_payload(),
                "requirements_artifact_ref": {
                    "artifact_id": "art-req-1",
                    "version": 1,
                    "artifact_type": "requirements_specification",
                    "approval_status": "approved",
                },
            },
        )
    )
    assert bad.status == AgentStatus.VALIDATION_FAILED
