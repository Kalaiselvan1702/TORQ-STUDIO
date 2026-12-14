"""Unit tests for RequirementsAnalystAgent runtime execution and bounded repair."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.agents import (
    REQUIREMENTS_ANALYST_ID,
    RequirementsAnalystAgent,
    register_phase4_specialists,
)
from torq_studio.config import StudioSettings
from torq_studio.runtime.contracts import AgentInvocation, AgentStatus, ValidationStatus
from torq_studio.runtime.events import StudioEventEmitter

if TYPE_CHECKING:
    from pathlib import Path


def _srs_payload(
    *,
    contradictions: list[str] | None = None,
    open_questions: list[dict[str, Any]] | None = None,
    nfr_target_status: str = "unspecified",
    nfr_target_metric: str | None = None,
) -> dict[str, Any]:
    oqs = open_questions if open_questions is not None else [
        {
            "question_id": "OQ-001",
            "question": "Should invoice numbers reset annually?",
            "related_requirement_ids": ["FR-001"],
            "blocking": False,
        }
    ]
    oq_ids = [q["question_id"] for q in oqs]
    return {
        "schema_version": "1.0.0",
        "project_name": "InvoiceFlow",
        "executive_summary": {
            "project_overview": "Local invoice drafting and export utility.",
            "problem_addressed": "Manual spreadsheets cause calculation mistakes.",
            "intended_outcome": "Consistent validated invoices with audit trail.",
        },
        "problem_definition": {
            "current_problem": "Lack of structured validation in manual invoices.",
            "existing_limitations": ["No sequential ID tracking"],
            "intended_improvement": "Deterministic arithmetic and schema validation.",
        },
        "objectives": [
            {
                "objective_id": "OBJ-001",
                "title": "Accurate Invoice Totals",
                "description": "Compute line-item subtotals and invoice grand totals accurately.",
                "success_indicator": "All arithmetic acceptance tests pass.",
                "confirmation_status": "confirmed",
            }
        ],
        "stakeholders": [
            {
                "stakeholder_id": "STK-001",
                "role": "Freelance Consultant",
                "needs": ["Draft itemized invoices reliably"],
                "responsibilities": ["Provide client and line-item details"],
                "source_reference": "User brief: target_users",
            }
        ],
        "functional_requirements": [
            {
                "requirement_id": "FR-001",
                "title": "Invoice Total Calculation",
                "description": "Calculate line-item totals and grand total accurately.",
                "rationale": "Core requirement stated in brief.",
                "priority": "HIGH",
                "acceptance_criteria": [
                    "Given valid line items, total matches exact decimal sum."
                ],
                "source_reference": "User brief: project_description",
                "confirmation_status": "confirmed",
            }
        ],
        "non_functional_requirements": [
            {
                "requirement_id": "NFR-001",
                "category": "performance",
                "title": "Generation Responsiveness",
                "description": "Latency budget unspecified in brief.",
                "target_metric": nfr_target_metric,
                "target_status": nfr_target_status,
                "priority": "MEDIUM",
                "acceptance_criteria": ["Confirm latency expectation with user."],
                "source_reference": "Derived quality attribute",
                "confirmation_status": "unspecified",
            }
        ],
        "constraints": {
            "confirmed_technical": ["Python 3.11+"],
            "budget": [],
            "time": [],
            "platform": ["Windows/Linux local execution"],
            "regulatory_or_institutional": [],
            "other": [],
            "contradictions_or_ambiguities": contradictions or [],
        },
        "assumptions": [
            {
                "assumption_id": "ASM-001",
                "description": "Single currency per invoice.",
                "reason": "Brief omitted multi-currency conversion details.",
                "impact": "Avoids FX table management in MVP.",
                "confidence": "MEDIUM",
                "requires_user_confirmation": True,
            }
        ],
        "out_of_scope": ["Online payment gateway checkout"],
        "risks": [
            {
                "risk_id": "RISK-001",
                "description": "Tax formatting preferences remain unconfirmed.",
                "impact": "MEDIUM",
                "mitigation_note": "Resolve OQ-001 before implementation.",
            }
        ],
        "dependencies": [
            {
                "dependency_id": "DEP-001",
                "name": "Local Workspace Directory",
                "dependency_type": "system",
                "description": "Stores exported invoice records.",
                "confirmed": True,
            }
        ],
        "open_questions": oqs,
        "traceability_summary": {
            "objective_to_requirements": {"OBJ-001": ["FR-001", "NFR-001"]},
            "requirement_to_acceptance_criteria": {
                "FR-001": ["Given valid line items, total matches exact decimal sum."],
            },
            "requirement_to_assumptions": {"FR-001": ["ASM-001"]},
            "requirement_to_open_questions": {"FR-001": oq_ids} if oq_ids else {},
        },
    }


@pytest.mark.asyncio
async def test_requirements_analyst_handles_minimal_ambiguous_and_contradictory_brief(
    tmp_path: Path,
) -> None:
    """Minimal/contradictory briefs produce traceable SRS capturing contradictions & questions."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gateway = ModelGateway(settings)
    emitter = StudioEventEmitter()
    registry = register_phase4_specialists(settings=settings, gateway=gateway, emitter=emitter)
    agent = registry.get_agent(REQUIREMENTS_ANALYST_ID)
    assert isinstance(agent, RequirementsAnalystAgent)

    srs = _srs_payload(
        contradictions=["Brief requests strictly offline local storage and real-time cloud sync."]
    )
    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text=json.dumps(srs),
        )
    )

    result = await agent.execute(
        AgentInvocation(
            agent_id=REQUIREMENTS_ANALYST_ID,
            input_payload={
                "project_name": "InvoiceFlow",
                "project_description": (
                    "Manage invoices offline while syncing to cloud in real time."
                ),
                "known_constraints": ["Must run offline", "Must sync in real time"],
            },
        )
    )
    assert result.status == AgentStatus.SUCCEEDED
    assert result.validation_status == ValidationStatus.VALID
    assert result.validated_output is not None
    assert (
        result.validated_output["constraints"]["contradictions_or_ambiguities"]
        == ["Brief requests strictly offline local storage and real-time cloud sync."]
    )
    assert result.validated_output["non_functional_requirements"][0]["target_metric"] is None


@pytest.mark.asyncio
async def test_requirements_analyst_repairs_fabricated_nfr_metric_and_fails_on_bad_json(
    tmp_path: Path,
) -> None:
    """Invalid SRS triggers up to 1 bounded repair; repeated bad JSON fails."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gateway = ModelGateway(settings)
    registry = register_phase4_specialists(settings=settings, gateway=gateway)
    agent = registry.get_agent(REQUIREMENTS_ANALYST_ID)

    bad_srs = _srs_payload(nfr_target_status="unspecified", nfr_target_metric="10ms p99")
    good_srs = _srs_payload(nfr_target_status="unspecified", nfr_target_metric=None)

    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(bad_srs),
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(good_srs),
            ),
        ]
    )

    repaired = await agent.execute(
        AgentInvocation(
            agent_id=REQUIREMENTS_ANALYST_ID,
            input_payload={"project_name": "InvoiceFlow", "project_description": "Local invoicing"},
        )
    )
    assert repaired.status == AgentStatus.SUCCEEDED
    assert repaired.validation_status == ValidationStatus.REPAIRED
    assert repaired.iterations_used == 2

    # Persistent failure exhausts bounded repair budget (2 repairs) and fails cleanly
    broken = deepcopy(bad_srs)
    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(broken),
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(broken),
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(broken),
            ),
        ]
    )
    failed = await agent.execute(
        AgentInvocation(
            agent_id=REQUIREMENTS_ANALYST_ID,
            input_payload={"project_name": "InvoiceFlow", "project_description": "Local invoicing"},
        )
    )
    assert failed.status == AgentStatus.VALIDATION_FAILED
    assert failed.validation_status == ValidationStatus.INVALID


def test_requirements_analyst_rejects_unsupported_quantitative_success_targets(
    tmp_path: Path,
) -> None:
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gateway = ModelGateway(settings)
    registry = register_phase4_specialists(settings=settings, gateway=gateway)
    agent = registry.get_agent(REQUIREMENTS_ANALYST_ID)
    assert isinstance(agent, RequirementsAnalystAgent)

    srs = _srs_payload()
    srs["objectives"][0]["success_indicator"] = (
        "At least 70% adoption and user satisfaction of at least 4/5."
    )
    srs["non_functional_requirements"][0]["acceptance_criteria"] = [
        "Respond within 250ms."
    ]
    invocation = AgentInvocation(
        agent_id=REQUIREMENTS_ANALYST_ID,
        input_payload={
            "project_name": "InvoiceFlow",
            "project_description": "Build an invoice drafting and export utility.",
        },
    )

    errors = agent.validate_domain_output(invocation, srs)
    assert errors == [
        "Quantitative targets must be present in the user brief: objective 'OBJ-001' "
        "success_indicator: 70%, objective 'OBJ-001' success_indicator: 4, "
        "objective 'OBJ-001' success_indicator: 5, NFR 'NFR-001' target: 250"
    ]

    invocation.input_payload["project_description"] += (
        " Target 70% adoption, 4/5 satisfaction, and 250ms response time."
    )
    assert agent.validate_domain_output(invocation, srs) == []
