"""Unit tests for RequirementsSpecification schema and traceability invariants."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest
from pydantic import ValidationError

from torq_studio.agents.contracts import RequirementsSpecification


def _valid_srs_dict() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "project_name": "InvoiceFlow",
        "executive_summary": {
            "project_overview": "Lightweight CLI/API tool to manage local invoices.",
            "problem_addressed": "Manual invoice spreadsheets lead to formatting errors.",
            "intended_outcome": "Generate consistent, auditable invoice records.",
        },
        "problem_definition": {
            "current_problem": "Invoices are tracked manually without validation.",
            "existing_limitations": ["No sequential numbering", "Manual totals"],
            "intended_improvement": "Automated validation and sequential export.",
        },
        "objectives": [
            {
                "objective_id": "OBJ-001",
                "title": "Reliable invoice creation",
                "description": "Ensure every generated invoice has verified totals.",
                "success_indicator": "Zero arithmetic mismatches during test verification.",
                "confirmation_status": "confirmed",
            }
        ],
        "stakeholders": [
            {
                "stakeholder_id": "STK-001",
                "role": "Small Business Operator",
                "needs": ["Create and export itemized invoices quickly"],
                "responsibilities": ["Provide client billing inputs"],
                "source_reference": "User brief: target_users",
            }
        ],
        "functional_requirements": [
            {
                "requirement_id": "FR-001",
                "title": "Create itemized invoice",
                "description": "Compute line-item subtotals and total invoice amount.",
                "rationale": "Eliminates manual calculation errors.",
                "priority": "HIGH",
                "acceptance_criteria": [
                    "Given line items, system computes exact decimal sum.",
                ],
                "source_reference": "User brief: preferred_features",
                "confirmation_status": "confirmed",
            }
        ],
        "non_functional_requirements": [
            {
                "requirement_id": "NFR-001",
                "category": "performance",
                "title": "Interactive response time",
                "description": "Invoice generation latency target is currently unspecified.",
                "target_metric": None,
                "target_status": "unspecified",
                "priority": "MEDIUM",
                "acceptance_criteria": ["Confirm acceptable latency bound with stakeholder."],
                "source_reference": "Inferred standard quality dimension",
                "confirmation_status": "unspecified",
            }
        ],
        "constraints": {
            "confirmed_technical": ["Python 3.11+"],
            "budget": [],
            "time": [],
            "platform": ["Local execution"],
            "regulatory_or_institutional": [],
            "other": [],
            "contradictions_or_ambiguities": [],
        },
        "assumptions": [
            {
                "assumption_id": "ASM-001",
                "description": "Single currency per invoice.",
                "reason": "Brief did not specify multi-currency FX conversion.",
                "impact": "Simplifies arithmetic validation.",
                "confidence": "MEDIUM",
                "requires_user_confirmation": True,
            }
        ],
        "out_of_scope": ["Automated bank payment settlement"],
        "risks": [
            {
                "risk_id": "RISK-001",
                "description": "Tax calculation jurisdiction rules are unconfirmed.",
                "impact": "MEDIUM",
                "mitigation_note": "Ask stakeholder whether flat tax rate suffices.",
            }
        ],
        "dependencies": [
            {
                "dependency_id": "DEP-001",
                "name": "Local filesystem storage",
                "dependency_type": "system",
                "description": "Required for saving exported invoice files.",
                "confirmed": True,
            }
        ],
        "open_questions": [
            {
                "question_id": "OQ-001",
                "question": "Which tax rate and rounding convention are required?",
                "related_requirement_ids": ["FR-001"],
                "blocking": False,
            }
        ],
        "traceability_summary": {
            "objective_to_requirements": {"OBJ-001": ["FR-001", "NFR-001"]},
            "requirement_to_acceptance_criteria": {
                "FR-001": ["Given line items, system computes exact decimal sum."],
            },
            "requirement_to_assumptions": {"FR-001": ["ASM-001"]},
            "requirement_to_open_questions": {"FR-001": ["OQ-001"]},
        },
    }


def test_valid_srs_passes_validation() -> None:
    """Complete, traceable SRS with honest NFR status validates cleanly."""
    srs = RequirementsSpecification.model_validate(_valid_srs_dict())
    assert srs.functional_requirements[0].requirement_id == "FR-001"
    assert srs.non_functional_requirements[0].target_metric is None


def test_srs_rejects_fabricated_metric_on_unspecified_nfr() -> None:
    """Unspecified NFR cannot sneak in an unconfirmed fabricated numeric target."""
    bad = deepcopy(_valid_srs_dict())
    bad["non_functional_requirements"][0]["target_metric"] = "< 50ms p99"
    with pytest.raises(ValidationError, match="target_metric"):
        RequirementsSpecification.model_validate(bad)


def test_srs_rejects_recommended_nfr_marked_confirmed() -> None:
    """Recommended target requiring confirmation cannot pretend confirmation_status='confirmed'."""
    bad = deepcopy(_valid_srs_dict())
    bad["non_functional_requirements"][0]["target_status"] = "recommended_requiring_confirmation"
    bad["non_functional_requirements"][0]["target_metric"] = "< 500ms"
    bad["non_functional_requirements"][0]["confirmation_status"] = "confirmed"
    with pytest.raises(ValidationError):
        RequirementsSpecification.model_validate(bad)


def test_srs_rejects_unmapped_requirement_and_unknown_traceability_ids() -> None:
    """Traceability summary rejects unknown IDs and missing FR acceptance criteria mappings."""
    bad_trace = deepcopy(_valid_srs_dict())
    bad_trace["traceability_summary"]["objective_to_requirements"]["OBJ-001"] = ["FR-999"]
    with pytest.raises(ValidationError, match="FR-999"):
        RequirementsSpecification.model_validate(bad_trace)

    bad_unmapped = deepcopy(_valid_srs_dict())
    bad_unmapped["traceability_summary"]["requirement_to_acceptance_criteria"] = {}
    with pytest.raises(ValidationError, match="FR-001"):
        RequirementsSpecification.model_validate(bad_unmapped)
