"""Versioned specialist input and output schemas with strict traceability invariants."""

from __future__ import annotations

import enum
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from torq_code.ui.session_store import scrub_secrets
from torq_studio.errors import DependencyResolutionError
from torq_studio.orchestration.dependency_resolver import TaskDependencyResolver
from torq_studio.orchestration.models import WorkItem

REQUIREMENTS_ANALYST_ID = "requirements_analyst"
SOLUTION_ARCHITECT_ID = "solution_architect"
ENGINEERING_PLANNER_ID = "engineering_planner"

SPECIALIST_CONTRACT_VERSION = "1.0.0"

_OBJ_ID_RE = re.compile(r"^OBJ-\d{3,}$")
_STK_ID_RE = re.compile(r"^(?:STK|ROLE)-\d{3,}$")
_FR_ID_RE = re.compile(r"^FR-\d{3,}$")
_NFR_ID_RE = re.compile(r"^NFR-\d{3,}$")
_REQ_ID_RE = re.compile(r"^(?:FR|NFR)-\d{3,}$")
_ASM_ID_RE = re.compile(r"^ASM-\d{3,}$")
_RISK_ID_RE = re.compile(r"^(?:E)?RISK-\d{3,}$")
_DEP_ID_RE = re.compile(r"^DEP-\d{3,}$")
_OQ_ID_RE = re.compile(r"^OQ-\d{3,}$")
_COMP_ID_RE = re.compile(r"^COMP-\d{3,}$")
_ADR_ID_RE = re.compile(r"^ADR-\d{3,}$")
_EPIC_ID_RE = re.compile(r"^EPIC-\d{3,}$")
_TASK_ID_RE = re.compile(r"^TASK-\d{3,}$")
_MS_ID_RE = re.compile(r"^MS-\d{3,}$")

_MERMAID_HEADERS = (
    "flowchart",
    "graph",
    "sequencediagram",
    "classdiagram",
    "erdiagram",
    "statediagram",
)


def _non_blank(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"Field '{field_name}' cannot be blank.")
    return cleaned


def _non_blank_list(values: list[str], field_name: str) -> list[str]:
    cleaned: list[str] = []
    for item in values:
        val = item.strip()
        if not val:
            raise ValueError(f"Entries in '{field_name}' cannot be blank.")
        cleaned.append(val)
    return cleaned


def _check_pattern(value: str, pattern: re.Pattern[str], field_name: str, expected: str) -> str:
    cleaned = value.strip()
    if not pattern.match(cleaned):
        raise ValueError(f"Field '{field_name}' must match '{expected}', got {value!r}.")
    return cleaned


class ConfirmationStatus(enum.StrEnum):
    """Distinguishes confirmed facts from inferred, recommended, or assumed statements."""

    CONFIRMED = "confirmed"
    DERIVED = "derived"
    RECOMMENDED = "recommended"
    ASSUMPTION = "assumption"
    UNSPECIFIED = "unspecified"


class PriorityLevel(enum.StrEnum):
    """Controlled priority scale."""

    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class ConfidenceLevel(enum.StrEnum):
    """Controlled confidence scale for assumptions."""

    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class ComplexityEstimate(enum.StrEnum):
    """Controlled complexity scale (avoids fabricated hour estimates)."""

    SMALL = "SMALL"
    MEDIUM = "MEDIUM"
    LARGE = "LARGE"
    VERY_LARGE = "VERY_LARGE"


class NFRCategory(enum.StrEnum):
    """Supported non-functional requirement categories."""

    PERFORMANCE = "performance"
    RELIABILITY = "reliability"
    SECURITY = "security"
    PRIVACY = "privacy"
    ACCESSIBILITY = "accessibility"
    SCALABILITY = "scalability"
    MAINTAINABILITY = "maintainability"
    USABILITY = "usability"
    AVAILABILITY = "availability"


class ArtifactReference(BaseModel):
    """Explicit reference to a persisted, versioned Factory artifact."""

    model_config = ConfigDict(extra="ignore")

    artifact_id: str = Field(min_length=1)
    version: int = Field(ge=1)
    artifact_type: str = Field(min_length=1)
    producer_agent_id: str | None = None
    content_hash: str | None = None
    approval_status: str = Field(min_length=1)

    @field_validator("artifact_id", "artifact_type", "approval_status")
    @classmethod
    def validate_required_strings(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


# ──────────────────────────────────────────────────────────────────────
# Specialist 1: Requirements Analyst Contracts
# ──────────────────────────────────────────────────────────────────────


class RequirementsAnalysisInput(BaseModel):
    """Validated input brief contract for ``requirements_analyst``."""

    model_config = ConfigDict(extra="ignore")

    schema_version: str = Field(default=SPECIALIST_CONTRACT_VERSION)
    project_name: str = Field(min_length=1, max_length=200)
    project_description: str = Field(min_length=1)
    problem_statement: str | None = None
    target_users: list[str] = Field(default_factory=list)
    objectives: list[str] = Field(default_factory=list)
    known_constraints: list[str] = Field(default_factory=list)
    preferred_features: list[str] = Field(default_factory=list)
    existing_project_context: str | None = None
    user_references: list[str] = Field(default_factory=list)
    project_metadata: dict[str, Any] = Field(default_factory=dict)
    revision_feedback: str | None = None
    previous_artifact_ref: ArtifactReference | None = None

    @field_validator("project_name", "project_description")
    @classmethod
    def validate_required_brief_fields(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)

    @field_validator("project_metadata")
    @classmethod
    def sanitize_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
        cleaned = scrub_secrets(value)
        return cleaned if isinstance(cleaned, dict) else {}


class ExecutiveSummary(BaseModel):
    """High-level project overview and intended outcome."""

    model_config = ConfigDict(extra="forbid")

    project_overview: str
    problem_addressed: str
    intended_outcome: str

    @field_validator("project_overview", "problem_addressed", "intended_outcome")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class ProblemDefinition(BaseModel):
    """Structured definition of the problem and intended improvement."""

    model_config = ConfigDict(extra="forbid")

    current_problem: str
    existing_limitations: list[str] = Field(default_factory=list)
    intended_improvement: str

    @field_validator("current_problem", "intended_improvement")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class ProjectObjective(BaseModel):
    """Measurable or qualitative project objective with stable ``OBJ-*`` ID."""

    model_config = ConfigDict(extra="forbid")

    objective_id: str
    title: str
    description: str
    success_indicator: str
    confirmation_status: ConfirmationStatus = ConfirmationStatus.CONFIRMED

    @field_validator("objective_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return _check_pattern(value, _OBJ_ID_RE, "objective_id", "OBJ-001")

    @field_validator("title", "description", "success_indicator")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class StakeholderPersona(BaseModel):
    """Evidence-grounded stakeholder or user role."""

    model_config = ConfigDict(extra="forbid")

    stakeholder_id: str
    role: str
    needs: list[str] = Field(min_length=1)
    responsibilities: list[str] = Field(default_factory=list)
    source_reference: str

    @field_validator("stakeholder_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return _check_pattern(value, _STK_ID_RE, "stakeholder_id", "STK-001")

    @field_validator("role", "source_reference")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)

    @field_validator("needs")
    @classmethod
    def validate_needs(cls, values: list[str]) -> list[str]:
        return _non_blank_list(values, "needs")


class FunctionalRequirement(BaseModel):
    """Structured functional requirement with stable ``FR-*`` ID and acceptance criteria."""

    model_config = ConfigDict(extra="forbid")

    requirement_id: str
    title: str
    description: str
    rationale: str
    priority: PriorityLevel
    acceptance_criteria: list[str] = Field(min_length=1)
    source_reference: str
    confirmation_status: ConfirmationStatus

    @field_validator("requirement_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return _check_pattern(value, _FR_ID_RE, "requirement_id", "FR-001")

    @field_validator("title", "description", "rationale", "source_reference")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)

    @field_validator("acceptance_criteria")
    @classmethod
    def validate_ac(cls, values: list[str]) -> list[str]:
        return _non_blank_list(values, "acceptance_criteria")


class NonFunctionalRequirement(BaseModel):
    """Structured non-functional requirement that avoids fabricated numeric targets."""

    model_config = ConfigDict(extra="forbid")

    requirement_id: str
    category: NFRCategory
    title: str
    description: str
    target_metric: str | None = None
    target_status: Literal[
        "confirmed_target",
        "unspecified",
        "recommended_requiring_confirmation",
    ]
    priority: PriorityLevel
    acceptance_criteria: list[str] = Field(min_length=1)
    source_reference: str
    confirmation_status: ConfirmationStatus

    @field_validator("requirement_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return _check_pattern(value, _NFR_ID_RE, "requirement_id", "NFR-001")

    @field_validator("title", "description", "source_reference")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)

    @field_validator("acceptance_criteria")
    @classmethod
    def validate_ac(cls, values: list[str]) -> list[str]:
        return _non_blank_list(values, "acceptance_criteria")

    @model_validator(mode="after")
    def validate_target_honesty(self) -> NonFunctionalRequirement:
        if self.target_status == "confirmed_target":
            if not self.target_metric or not self.target_metric.strip():
                raise ValueError(
                    f"NFR '{self.requirement_id}' marked confirmed_target requires target_metric."
                )
            if self.confirmation_status != ConfirmationStatus.CONFIRMED:
                raise ValueError(
                    f"NFR '{self.requirement_id}' marked confirmed_target must have "
                    "confirmation_status='confirmed'."
                )
        elif self.target_status == "unspecified":
            if (
                self.target_metric is not None
                and self.target_metric.strip()
                and self.target_metric.strip().lower() != "unspecified"
            ):
                raise ValueError(
                    f"NFR '{self.requirement_id}' with target_status='unspecified' cannot "
                    "carry a fabricated numeric/specific target_metric."
                )
        elif self.target_status == "recommended_requiring_confirmation" and (
            self.confirmation_status == ConfirmationStatus.CONFIRMED
        ):
            raise ValueError(
                f"NFR '{self.requirement_id}' marked recommended_requiring_confirmation "
                "cannot claim confirmation_status='confirmed'."
            )
        return self


class ConstraintsBreakdown(BaseModel):
    """Categorized project constraints and identified ambiguities/contradictions."""

    model_config = ConfigDict(extra="forbid")

    confirmed_technical: list[str] = Field(default_factory=list)
    budget: list[str] = Field(default_factory=list)
    time: list[str] = Field(default_factory=list)
    platform: list[str] = Field(default_factory=list)
    regulatory_or_institutional: list[str] = Field(default_factory=list)
    other: list[str] = Field(default_factory=list)
    contradictions_or_ambiguities: list[str] = Field(default_factory=list)


class AssumptionItem(BaseModel):
    """Explicitly tracked assumption requiring human validation where uncertain."""

    model_config = ConfigDict(extra="forbid")

    assumption_id: str
    description: str
    reason: str
    impact: str
    confidence: ConfidenceLevel
    requires_user_confirmation: bool = True

    @field_validator("assumption_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return _check_pattern(value, _ASM_ID_RE, "assumption_id", "ASM-001")

    @field_validator("description", "reason", "impact")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class RequirementRisk(BaseModel):
    """Requirement-level risk or ambiguity."""

    model_config = ConfigDict(extra="forbid")

    risk_id: str
    description: str
    impact: PriorityLevel
    mitigation_note: str

    @field_validator("risk_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return _check_pattern(value, _RISK_ID_RE, "risk_id", "RISK-001")

    @field_validator("description", "mitigation_note")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class ProjectDependency(BaseModel):
    """External service, system, stakeholder, or resource dependency."""

    model_config = ConfigDict(extra="forbid")

    dependency_id: str
    name: str
    dependency_type: str
    description: str
    confirmed: bool = False

    @field_validator("dependency_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return _check_pattern(value, _DEP_ID_RE, "dependency_id", "DEP-001")

    @field_validator("name", "dependency_type", "description")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class OpenQuestion(BaseModel):
    """Unresolved question requiring stakeholder clarification."""

    model_config = ConfigDict(extra="forbid")

    question_id: str
    question: str
    related_requirement_ids: list[str] = Field(default_factory=list)
    blocking: bool = False

    @field_validator("question_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return _check_pattern(value, _OQ_ID_RE, "question_id", "OQ-001")

    @field_validator("question")
    @classmethod
    def validate_non_blank(cls, value: str) -> str:
        return _non_blank(value, "question")


class RequirementsTraceabilitySummary(BaseModel):
    """Cross-reference traceability matrix inside ``RequirementsSpecification``."""

    model_config = ConfigDict(extra="forbid")

    objective_to_requirements: dict[str, list[str]] = Field(default_factory=dict)
    requirement_to_acceptance_criteria: dict[str, list[str]] = Field(default_factory=dict)
    requirement_to_assumptions: dict[str, list[str]] = Field(default_factory=dict)
    requirement_to_open_questions: dict[str, list[str]] = Field(default_factory=dict)


class RequirementsSpecification(BaseModel):
    """Versioned Software Requirements Specification produced by ``requirements_analyst``."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(default=SPECIALIST_CONTRACT_VERSION)
    project_name: str
    executive_summary: ExecutiveSummary
    problem_definition: ProblemDefinition
    objectives: list[ProjectObjective] = Field(min_length=1)
    stakeholders: list[StakeholderPersona] = Field(min_length=1)
    functional_requirements: list[FunctionalRequirement] = Field(min_length=1)
    non_functional_requirements: list[NonFunctionalRequirement] = Field(default_factory=list)
    constraints: ConstraintsBreakdown = Field(default_factory=ConstraintsBreakdown)
    assumptions: list[AssumptionItem] = Field(default_factory=list)
    out_of_scope: list[str] = Field(default_factory=list)
    risks: list[RequirementRisk] = Field(default_factory=list)
    dependencies: list[ProjectDependency] = Field(default_factory=list)
    open_questions: list[OpenQuestion] = Field(default_factory=list)
    traceability_summary: RequirementsTraceabilitySummary

    @field_validator("project_name", "schema_version")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)

    @model_validator(mode="after")
    def validate_internal_traceability(self) -> RequirementsSpecification:
        """Ensure unique stable IDs and consistent traceability cross-references."""
        obj_ids = _ensure_unique([o.objective_id for o in self.objectives], "objective_id")
        _ensure_unique([s.stakeholder_id for s in self.stakeholders], "stakeholder_id")
        fr_ids = _ensure_unique(
            [r.requirement_id for r in self.functional_requirements], "functional_requirements"
        )
        nfr_ids = _ensure_unique(
            [r.requirement_id for r in self.non_functional_requirements],
            "non_functional_requirements",
        )
        req_ids = fr_ids | nfr_ids
        asm_ids = _ensure_unique([a.assumption_id for a in self.assumptions], "assumption_id")
        _ensure_unique([r.risk_id for r in self.risks], "risk_id")
        _ensure_unique([d.dependency_id for d in self.dependencies], "dependency_id")
        oq_ids = _ensure_unique([q.question_id for q in self.open_questions], "question_id")

        for q in self.open_questions:
            for rid in q.related_requirement_ids:
                if rid not in req_ids:
                    raise ValueError(
                        f"OpenQuestion '{q.question_id}' references unknown requirement '{rid}'."
                    )

        ts = self.traceability_summary
        for oid, mapped_reqs in ts.objective_to_requirements.items():
            if oid not in obj_ids:
                raise ValueError(
                    f"traceability_summary.objective_to_requirements references unknown "
                    f"objective '{oid}'."
                )
            for rid in mapped_reqs:
                if rid not in req_ids:
                    raise ValueError(
                        f"traceability_summary.objective_to_requirements['{oid}'] references "
                        f"unknown requirement '{rid}'."
                    )
        for oid in obj_ids:
            if not ts.objective_to_requirements.get(oid):
                raise ValueError(
                    f"Objective '{oid}' must map to at least one requirement in "
                    "traceability_summary.objective_to_requirements."
                )

        for rid, ac_list in ts.requirement_to_acceptance_criteria.items():
            if rid not in req_ids:
                raise ValueError(
                    f"traceability_summary.requirement_to_acceptance_criteria references "
                    f"unknown requirement '{rid}'."
                )
            if not ac_list:
                raise ValueError(
                    f"traceability_summary.requirement_to_acceptance_criteria['{rid}'] "
                    "cannot be empty."
                )
        for fr_id in fr_ids:
            if not ts.requirement_to_acceptance_criteria.get(fr_id):
                raise ValueError(
                    f"Functional requirement '{fr_id}' missing from "
                    "traceability_summary.requirement_to_acceptance_criteria."
                )

        for rid, mapped_asms in ts.requirement_to_assumptions.items():
            if rid not in req_ids:
                raise ValueError(
                    f"traceability_summary.requirement_to_assumptions references unknown "
                    f"requirement '{rid}'."
                )
            for aid in mapped_asms:
                if aid not in asm_ids:
                    raise ValueError(
                        f"traceability_summary.requirement_to_assumptions['{rid}'] references "
                        f"unknown assumption '{aid}'."
                    )

        for rid, mapped_oqs in ts.requirement_to_open_questions.items():
            if rid not in req_ids:
                raise ValueError(
                    f"traceability_summary.requirement_to_open_questions references unknown "
                    f"requirement '{rid}'."
                )
            for qid in mapped_oqs:
                if qid not in oq_ids:
                    raise ValueError(
                        f"traceability_summary.requirement_to_open_questions['{rid}'] references "
                        f"unknown question '{qid}'."
                    )

        return self


# ──────────────────────────────────────────────────────────────────────
# Specialist 2: Solution Architect Contracts
# ──────────────────────────────────────────────────────────────────────


class ArchitectureDesignInput(BaseModel):
    """Validated input contract for ``solution_architect``."""

    model_config = ConfigDict(extra="ignore")

    schema_version: str = Field(default=SPECIALIST_CONTRACT_VERSION)
    requirements_spec: RequirementsSpecification
    requirements_artifact_ref: ArtifactReference
    project_metadata: dict[str, Any] = Field(default_factory=dict)
    existing_repository_context: str | None = None
    confirmed_technology_constraints: list[str] = Field(default_factory=list)
    architectural_preferences: list[str] = Field(default_factory=list)
    additional_approved_context: list[str] = Field(default_factory=list)
    expected_requirements_version: int | None = Field(default=None, ge=1)
    diagnostic_mode: bool = False
    revision_feedback: str | None = None
    previous_artifact_ref: ArtifactReference | None = None

    @field_validator("project_metadata")
    @classmethod
    def sanitize_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
        cleaned = scrub_secrets(value)
        return cleaned if isinstance(cleaned, dict) else {}

    @model_validator(mode="after")
    def validate_upstream_requirements(self) -> ArchitectureDesignInput:
        if not self.requirements_spec.functional_requirements:
            raise ValueError("Architecture design requires at least one functional requirement.")
        if (
            self.expected_requirements_version is not None
            and self.requirements_artifact_ref.version != self.expected_requirements_version
        ):
            raise ValueError(
                f"Stale requirements artifact version v{self.requirements_artifact_ref.version}; "
                f"expected latest approved v{self.expected_requirements_version}."
            )
        if (
            not self.diagnostic_mode
            and self.requirements_artifact_ref.approval_status != "approved"
        ):
            raise ValueError(
                "Solution Architect cannot produce a production architecture from unapproved "
                f"requirements artifact '{self.requirements_artifact_ref.artifact_id}' "
                f"(status='{self.requirements_artifact_ref.approval_status}')."
            )
        return self


class ArchitectureOverview(BaseModel):
    """Top-level architectural summary, style, drivers, and trade-offs."""

    model_config = ConfigDict(extra="forbid")

    summary: str
    architectural_style: str
    design_objectives: list[str] = Field(min_length=1)
    key_trade_offs: list[str] = Field(default_factory=list)

    @field_validator("summary", "architectural_style")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class ArchitecturePrinciple(BaseModel):
    """Project-relevant architectural principle traced to requirements."""

    model_config = ConfigDict(extra="forbid")

    name: str
    rationale: str
    related_requirement_ids: list[str] = Field(min_length=1)

    @field_validator("name", "rationale")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class SystemComponent(BaseModel):
    """Cohesive architectural component with explicit boundaries and requirement links."""

    model_config = ConfigDict(extra="forbid")

    component_id: str
    name: str
    responsibility: str
    inputs: list[str] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    related_requirement_ids: list[str] = Field(min_length=1)

    @field_validator("component_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return _check_pattern(value, _COMP_ID_RE, "component_id", "COMP-001")

    @field_validator("name", "responsibility")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class DataEntity(BaseModel):
    """Conceptual or storage entity without premature physical overdesign."""

    model_config = ConfigDict(extra="forbid")

    name: str
    responsibility: str
    key_attributes: list[str] = Field(default_factory=list)
    lifecycle_notes: str = ""

    @field_validator("name", "responsibility")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class DataArchitecture(BaseModel):
    """Data entities, ownership, lifecycle, and sensitive data protection."""

    model_config = ConfigDict(extra="forbid")

    entities: list[DataEntity] = Field(default_factory=list)
    relationships: list[str] = Field(default_factory=list)
    storage_responsibilities: list[str] = Field(default_factory=list)
    data_ownership: list[str] = Field(default_factory=list)
    data_lifecycle: list[str] = Field(default_factory=list)
    sensitive_data_handling: list[str] = Field(min_length=1)


class ApiBoundaryContract(BaseModel):
    """Explicit API or module interface contract."""

    model_config = ConfigDict(extra="forbid")

    name: str
    responsibility: str
    request_contract: str
    response_contract: str
    error_handling: str

    @field_validator(
        "name", "responsibility", "request_contract", "response_contract", "error_handling"
    )
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class ApiIntegrationDesign(BaseModel):
    """API boundaries, contracts, integrations, and error handling."""

    model_config = ConfigDict(extra="forbid")

    applicable: bool = True
    api_boundaries: list[str] = Field(default_factory=list)
    endpoints_or_contracts: list[ApiBoundaryContract] = Field(default_factory=list)
    integration_dependencies: list[str] = Field(default_factory=list)
    error_handling_approach: str

    @field_validator("error_handling_approach")
    @classmethod
    def validate_non_blank(cls, value: str) -> str:
        return _non_blank(value, "error_handling_approach")


class TechnologyDecision(BaseModel):
    """Evaluated technology choice distinguishing user constraints from recommendations."""

    model_config = ConfigDict(extra="forbid")

    technology: str
    purpose: str
    rationale: str
    alternatives_considered: list[str] = Field(min_length=1)
    advantages: list[str] = Field(min_length=1)
    trade_offs: list[str] = Field(min_length=1)
    related_requirement_ids: list[str] = Field(min_length=1)
    confirmation_status: ConfirmationStatus

    @field_validator("technology", "purpose", "rationale")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class SecurityArchitecture(BaseModel):
    """Security controls and trust boundaries."""

    model_config = ConfigDict(extra="forbid")

    authentication: str
    authorization: str
    secrets_handling: str
    data_protection: str
    input_validation: str
    auditability: str
    dependency_risks: list[str] = Field(default_factory=list)
    trust_boundaries: list[str] = Field(min_length=1)

    @field_validator(
        "authentication",
        "authorization",
        "secrets_handling",
        "data_protection",
        "input_validation",
        "auditability",
    )
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class DeploymentArchitecture(BaseModel):
    """Runtime topology and configuration separation."""

    model_config = ConfigDict(extra="forbid")

    runtime_environment: str
    application_components: list[str] = Field(min_length=1)
    database: str
    external_services: list[str] = Field(default_factory=list)
    configuration_approach: str
    environment_separation: str

    @field_validator(
        "runtime_environment", "database", "configuration_approach", "environment_separation"
    )
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class FailureAndObservability(BaseModel):
    """Failure boundaries, logging, monitoring, and recovery strategy."""

    model_config = ConfigDict(extra="forbid")

    failure_boundaries: list[str] = Field(min_length=1)
    retry_considerations: list[str] = Field(default_factory=list)
    logging: str
    metrics: list[str] = Field(default_factory=list)
    monitoring: str
    recovery_considerations: list[str] = Field(min_length=1)

    @field_validator("logging", "monitoring")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class ArchitectureDecisionRecord(BaseModel):
    """Immutable-style ADR record with stable ``ADR-*`` identifier."""

    model_config = ConfigDict(extra="forbid")

    adr_id: str
    title: str
    decision: str
    context: str
    rationale: str
    alternatives: list[str] = Field(min_length=1)
    consequences: list[str] = Field(min_length=1)
    related_requirement_ids: list[str] = Field(min_length=1)

    @field_validator("adr_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return _check_pattern(value, _ADR_ID_RE, "adr_id", "ADR-001")

    @field_validator("title", "decision", "context", "rationale")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class ArchitectureRisksAndLimitations(BaseModel):
    """Design risks, unresolved technical choices, and limitations."""

    model_config = ConfigDict(extra="forbid")

    design_risks: list[str] = Field(default_factory=list)
    unresolved_technical_choices: list[str] = Field(default_factory=list)
    known_limitations: list[str] = Field(default_factory=list)


class ArchitectureSpecification(BaseModel):
    """Versioned Solution Architecture Specification produced by ``solution_architect``."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(default=SPECIALIST_CONTRACT_VERSION)
    source_requirements_artifact_id: str
    source_requirements_version: int = Field(ge=1)
    diagnostic_only: bool = False
    architecture_overview: ArchitectureOverview
    architecture_principles: list[ArchitecturePrinciple] = Field(min_length=1)
    system_components: list[SystemComponent] = Field(min_length=1)
    architecture_diagram_mermaid: str
    data_architecture: DataArchitecture
    api_and_integration_design: ApiIntegrationDesign
    technology_decisions: list[TechnologyDecision] = Field(min_length=1)
    security_architecture: SecurityArchitecture
    deployment_architecture: DeploymentArchitecture
    failure_handling_and_observability: FailureAndObservability
    architecture_decision_records: list[ArchitectureDecisionRecord] = Field(min_length=1)
    requirement_traceability: dict[str, list[str]]
    risks_and_limitations: ArchitectureRisksAndLimitations = Field(
        default_factory=ArchitectureRisksAndLimitations
    )

    @field_validator("schema_version", "source_requirements_artifact_id")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)

    @field_validator("architecture_diagram_mermaid")
    @classmethod
    def validate_mermaid_syntax(cls, value: str) -> str:
        cleaned = _non_blank(value, "architecture_diagram_mermaid")
        first_line = cleaned.splitlines()[0].strip().lower()
        if first_line.startswith("```"):
            raise ValueError(
                "architecture_diagram_mermaid should contain raw Mermaid syntax without fences."
            )
        if not any(first_line.startswith(hdr) for hdr in _MERMAID_HEADERS):
            raise ValueError(
                "architecture_diagram_mermaid must start with a valid Mermaid diagram "
                "declaration (e.g. 'flowchart TD' or 'graph TD')."
            )
        return cleaned

    @model_validator(mode="after")
    def validate_internal_architecture_integrity(self) -> ArchitectureSpecification:
        comp_ids = _ensure_unique(
            [c.component_id for c in self.system_components], "component_id"
        )
        adr_ids = _ensure_unique(
            [a.adr_id for a in self.architecture_decision_records], "adr_id"
        )
        valid_arch_nodes = comp_ids | adr_ids

        # Component dependencies must exist, not self-reference, and remain acyclic
        deps_map: dict[str, list[str]] = {}
        for comp in self.system_components:
            for dep in comp.dependencies:
                if dep == comp.component_id:
                    raise ValueError(
                        f"Component '{comp.component_id}' cannot depend on itself."
                    )
                if dep not in comp_ids:
                    raise ValueError(
                        f"Component '{comp.component_id}' references unknown component '{dep}'."
                    )
            deps_map[comp.component_id] = list(comp.dependencies)
        _ensure_acyclic(deps_map, "system_components")

        # Diagram must reflect actual component definitions
        missing_in_diagram = [
            cid for cid in sorted(comp_ids) if cid not in self.architecture_diagram_mermaid
        ]
        if missing_in_diagram:
            raise ValueError(
                "architecture_diagram_mermaid must reflect actual component definitions; "
                f"missing component IDs: {', '.join(missing_in_diagram)}."
            )

        if not self.requirement_traceability:
            raise ValueError("requirement_traceability cannot be empty.")
        for req_id, refs in self.requirement_traceability.items():
            if not _REQ_ID_RE.match(req_id):
                raise ValueError(
                    f"Invalid requirement ID '{req_id}' in requirement_traceability."
                )
            if not refs:
                raise ValueError(
                    f"requirement_traceability['{req_id}'] must reference at least one "
                    "component or ADR."
                )
            for ref_id in refs:
                if ref_id not in valid_arch_nodes:
                    raise ValueError(
                        f"requirement_traceability['{req_id}'] references unknown component or "
                        f"ADR '{ref_id}'."
                    )

        return self


# ──────────────────────────────────────────────────────────────────────
# Specialist 3: Engineering Planner Contracts
# ──────────────────────────────────────────────────────────────────────


class EngineeringPlanningInput(BaseModel):
    """Validated input contract for ``engineering_planner``."""

    model_config = ConfigDict(extra="ignore")

    schema_version: str = Field(default=SPECIALIST_CONTRACT_VERSION)
    requirements_spec: RequirementsSpecification
    requirements_artifact_ref: ArtifactReference
    architecture_spec: ArchitectureSpecification
    architecture_artifact_ref: ArtifactReference
    project_metadata: dict[str, Any] = Field(default_factory=dict)
    confirmed_development_constraints: list[str] = Field(default_factory=list)
    existing_workspace_context: str | None = None
    planning_preferences: list[str] = Field(default_factory=list)
    expected_requirements_version: int | None = Field(default=None, ge=1)
    expected_architecture_version: int | None = Field(default=None, ge=1)
    revision_feedback: str | None = None
    previous_artifact_ref: ArtifactReference | None = None

    @field_validator("project_metadata")
    @classmethod
    def sanitize_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
        cleaned = scrub_secrets(value)
        return cleaned if isinstance(cleaned, dict) else {}

    @model_validator(mode="after")
    def validate_upstream_consistency(self) -> EngineeringPlanningInput:
        if self.requirements_artifact_ref.approval_status != "approved":
            raise ValueError(
                "Engineering Planner requires approved RequirementsSpecification; "
                f"got status='{self.requirements_artifact_ref.approval_status}'."
            )
        if self.architecture_artifact_ref.approval_status != "approved":
            raise ValueError(
                "Engineering Planner requires approved ArchitectureSpecification; "
                f"got status='{self.architecture_artifact_ref.approval_status}'."
            )
        if self.architecture_spec.diagnostic_only:
            raise ValueError(
                "Engineering Planner cannot plan from a diagnostic_only architecture."
            )
        if (
            self.expected_requirements_version is not None
            and self.requirements_artifact_ref.version != self.expected_requirements_version
        ):
            raise ValueError(
                f"Stale requirements artifact v{self.requirements_artifact_ref.version}; "
                f"expected v{self.expected_requirements_version}."
            )
        if (
            self.expected_architecture_version is not None
            and self.architecture_artifact_ref.version != self.expected_architecture_version
        ):
            raise ValueError(
                f"Stale architecture artifact v{self.architecture_artifact_ref.version}; "
                f"expected v{self.expected_architecture_version}."
            )
        if (
            self.architecture_spec.source_requirements_artifact_id
            != self.requirements_artifact_ref.artifact_id
            or self.architecture_spec.source_requirements_version
            != self.requirements_artifact_ref.version
        ):
            raise ValueError(
                "Version mismatch: ArchitectureSpecification targets "
                f"{self.architecture_spec.source_requirements_artifact_id}"
                f"@v{self.architecture_spec.source_requirements_version}, "
                f"not current requirements {self.requirements_artifact_ref.artifact_id}"
                f"@v{self.requirements_artifact_ref.version}."
            )
        return self


class EngineeringExecutiveSummary(BaseModel):
    """High-level implementation approach, delivery stages, dependencies, and risks."""

    model_config = ConfigDict(extra="forbid")

    implementation_strategy: str
    delivery_stages: list[str] = Field(min_length=1)
    key_dependencies: list[str] = Field(default_factory=list)
    important_risks: list[str] = Field(default_factory=list)

    @field_validator("implementation_strategy")
    @classmethod
    def validate_non_blank(cls, value: str) -> str:
        return _non_blank(value, "implementation_strategy")


class EngineeringEpic(BaseModel):
    """Delivery epic with stable ``EPIC-*`` identifier."""

    model_config = ConfigDict(extra="forbid")

    epic_id: str
    title: str
    objective: str
    scope: str
    related_requirement_ids: list[str] = Field(min_length=1)

    @field_validator("epic_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return _check_pattern(value, _EPIC_ID_RE, "epic_id", "EPIC-001")

    @field_validator("title", "objective", "scope")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class EngineeringTask(BaseModel):
    """Actionable engineering task ready for downstream Developer/QA planning."""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    epic_id: str
    title: str
    description: str
    technical_instructions: str
    related_component_ids: list[str] = Field(min_length=1)
    related_requirement_ids: list[str] = Field(min_length=1)
    dependencies: list[str] = Field(default_factory=list)
    expected_inputs: list[str] = Field(default_factory=list)
    expected_outputs: list[str] = Field(min_length=1)
    acceptance_criteria: list[str] = Field(min_length=1)
    suggested_tests: list[str] = Field(min_length=1)
    priority: PriorityLevel
    complexity: ComplexityEstimate
    risk_notes: str
    verification_requirements: list[str] = Field(min_length=1)

    @field_validator("task_id")
    @classmethod
    def validate_task_id(cls, value: str) -> str:
        return _check_pattern(value, _TASK_ID_RE, "task_id", "TASK-001")

    @field_validator("epic_id")
    @classmethod
    def validate_epic_id(cls, value: str) -> str:
        return _check_pattern(value, _EPIC_ID_RE, "epic_id", "EPIC-001")

    @field_validator("title", "description", "technical_instructions", "risk_notes")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)

    @field_validator(
        "expected_outputs", "acceptance_criteria", "suggested_tests", "verification_requirements"
    )
    @classmethod
    def validate_lists(cls, values: list[str], info: Any) -> list[str]:
        return _non_blank_list(values, info.field_name)


class TestingStrategy(BaseModel):
    """Applicable test levels across the planned software implementation."""

    model_config = ConfigDict(extra="forbid")

    unit_tests: list[str] = Field(default_factory=list)
    integration_tests: list[str] = Field(default_factory=list)
    api_tests: list[str] = Field(default_factory=list)
    security_tests: list[str] = Field(default_factory=list)
    performance_checks: list[str] = Field(default_factory=list)
    end_to_end_tests: list[str] = Field(default_factory=list)
    acceptance_verification: list[str] = Field(min_length=1)


class DeliveryMilestone(BaseModel):
    """Structured delivery milestone with stable ``MS-*`` ID."""

    model_config = ConfigDict(extra="forbid")

    milestone_id: str
    goal: str
    included_epic_ids: list[str] = Field(min_length=1)
    completion_criteria: list[str] = Field(min_length=1)
    dependencies: list[str] = Field(default_factory=list)

    @field_validator("milestone_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return _check_pattern(value, _MS_ID_RE, "milestone_id", "MS-001")

    @field_validator("goal")
    @classmethod
    def validate_non_blank(cls, value: str) -> str:
        return _non_blank(value, "goal")


class EngineeringRiskMitigation(BaseModel):
    """Implementation/delivery risk and concrete mitigation measure."""

    model_config = ConfigDict(extra="forbid")

    risk_id: str
    risk: str
    impact: PriorityLevel
    mitigation: str

    @field_validator("risk_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return _check_pattern(value, _RISK_ID_RE, "risk_id", "ERISK-001")

    @field_validator("risk", "mitigation")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class RequirementCoverageEntry(BaseModel):
    """Maps a requirement ID to planned engineering tasks and verification."""

    model_config = ConfigDict(extra="forbid")

    requirement_id: str
    planned: bool
    task_ids: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    verification_activities: list[str] = Field(default_factory=list)

    @field_validator("requirement_id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        return _check_pattern(value, _REQ_ID_RE, "requirement_id", "FR-001 / NFR-001")


class EngineeringReadinessReport(BaseModel):
    """Honest gatekeeper readiness assessment before Phase 5 development."""

    model_config = ConfigDict(extra="forbid")

    planning_completeness: Literal["complete", "partial", "incomplete"]
    unresolved_decisions: list[str] = Field(default_factory=list)
    unplanned_requirements: list[str] = Field(default_factory=list)
    external_dependencies: list[str] = Field(default_factory=list)
    risks_requiring_human_intervention: list[str] = Field(default_factory=list)
    ready_for_developer_execution: bool

    @model_validator(mode="after")
    def validate_honest_readiness(self) -> EngineeringReadinessReport:
        blockers = (
            bool(self.unresolved_decisions)
            or bool(self.unplanned_requirements)
            or bool(self.risks_requiring_human_intervention)
            or self.planning_completeness != "complete"
        )
        if blockers and self.ready_for_developer_execution:
            raise ValueError(
                "ready_for_developer_execution cannot be True while unresolved_decisions, "
                "unplanned_requirements, risks_requiring_human_intervention exist or "
                "planning_completeness != 'complete'."
            )
        return self


_PRIORITY_SCORE = {
    PriorityLevel.CRITICAL: 100,
    PriorityLevel.HIGH: 75,
    PriorityLevel.MEDIUM: 50,
    PriorityLevel.LOW: 25,
}


class EngineeringPlan(BaseModel):
    """Versioned dependency-aware Engineering Plan produced by ``engineering_planner``."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(default=SPECIALIST_CONTRACT_VERSION)
    source_requirements_artifact_id: str
    source_requirements_version: int = Field(ge=1)
    source_architecture_artifact_id: str
    source_architecture_version: int = Field(ge=1)
    executive_summary: EngineeringExecutiveSummary
    epics: list[EngineeringEpic] = Field(min_length=1)
    tasks: list[EngineeringTask] = Field(min_length=1)
    dependency_graph: dict[str, list[str]]
    implementation_sequence: list[str] = Field(min_length=1)
    execution_levels: list[list[str]] = Field(default_factory=list)
    testing_strategy: TestingStrategy
    milestones: list[DeliveryMilestone] = Field(min_length=1)
    risk_mitigation_plan: list[EngineeringRiskMitigation] = Field(default_factory=list)
    requirement_coverage: list[RequirementCoverageEntry] = Field(min_length=1)
    unplanned_requirements: list[str] = Field(default_factory=list)
    readiness_report: EngineeringReadinessReport

    @field_validator(
        "schema_version",
        "source_requirements_artifact_id",
        "source_architecture_artifact_id",
    )
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)

    @model_validator(mode="after")
    def validate_plan_invariants_and_dag(self) -> EngineeringPlan:
        epic_ids = _ensure_unique([e.epic_id for e in self.epics], "epic_id")
        task_ids = _ensure_unique([t.task_id for t in self.tasks], "task_id")
        ms_ids = _ensure_unique([m.milestone_id for m in self.milestones], "milestone_id")
        _ensure_unique([r.risk_id for r in self.risk_mitigation_plan], "risk_id")

        for task in self.tasks:
            if task.epic_id not in epic_ids:
                raise ValueError(
                    f"Task '{task.task_id}' references unknown epic '{task.epic_id}'."
                )

        # Reuse Phase 3 TaskDependencyResolver to enforce DAG acyclicity & reference integrity
        work_items = [
            WorkItem(
                work_item_id=t.task_id,
                workflow_id="wf-plan-validation",
                stage_id="engineering_planning",
                title=t.title,
                assigned_agent_id=ENGINEERING_PLANNER_ID,
                dependencies=list(t.dependencies),
                priority=_PRIORITY_SCORE[t.priority],
            )
            for t in self.tasks
        ]
        try:
            TaskDependencyResolver.validate_and_order(work_items)
        except DependencyResolutionError as exc:
            raise ValueError(f"Task dependency DAG validation failed: {exc}") from exc

        expected_graph = {t.task_id: list(t.dependencies) for t in self.tasks}
        if set(self.dependency_graph.keys()) != task_ids:
            raise ValueError(
                "dependency_graph keys must match declared tasks exactly."
            )
        for tid, deps in self.dependency_graph.items():
            if list(deps) != expected_graph[tid]:
                raise ValueError(
                    f"dependency_graph['{tid}']={deps} does not match task dependencies "
                    f"{expected_graph[tid]}."
                )

        if len(self.implementation_sequence) != len(task_ids) or set(
            self.implementation_sequence
        ) != task_ids:
            raise ValueError(
                "implementation_sequence must contain every task_id exactly once."
            )
        pos = {tid: idx for idx, tid in enumerate(self.implementation_sequence)}
        for task in self.tasks:
            for dep in task.dependencies:
                if pos[dep] >= pos[task.task_id]:
                    raise ValueError(
                        f"implementation_sequence places '{task.task_id}' before its "
                        f"prerequisite '{dep}'."
                    )

        # Milestone checks
        ms_graph: dict[str, list[str]] = {}
        for ms in self.milestones:
            for eid in ms.included_epic_ids:
                if eid not in epic_ids:
                    raise ValueError(
                        f"Milestone '{ms.milestone_id}' references unknown epic '{eid}'."
                    )
            for dep in ms.dependencies:
                if dep == ms.milestone_id:
                    raise ValueError(f"Milestone '{ms.milestone_id}' cannot depend on itself.")
                if dep not in ms_ids:
                    raise ValueError(
                        f"Milestone '{ms.milestone_id}' references unknown dependency '{dep}'."
                    )
            ms_graph[ms.milestone_id] = list(ms.dependencies)
        _ensure_acyclic(ms_graph, "milestones")

        # Coverage consistency
        covered_ids = _ensure_unique(
            [c.requirement_id for c in self.requirement_coverage], "requirement_coverage"
        )
        for cov in self.requirement_coverage:
            if cov.planned and not cov.task_ids:
                raise ValueError(
                    f"Planned requirement '{cov.requirement_id}' must reference >=1 task_id."
                )
            for tid in cov.task_ids:
                if tid not in task_ids:
                    raise ValueError(
                        f"requirement_coverage['{cov.requirement_id}'] references unknown "
                        f"task '{tid}'."
                    )
            if not cov.planned and cov.requirement_id not in self.unplanned_requirements:
                raise ValueError(
                    f"Unplanned requirement '{cov.requirement_id}' must appear in "
                    "unplanned_requirements."
                )
        for unp in self.unplanned_requirements:
            if unp not in self.readiness_report.unplanned_requirements:
                raise ValueError(
                    f"Unplanned requirement '{unp}' must also appear in "
                    "readiness_report.unplanned_requirements."
                )
        if not covered_ids:
            raise ValueError("requirement_coverage cannot be empty.")

        return self


# ──────────────────────────────────────────────────────────────────────
# Cross-Artefact Validation Helpers
# ──────────────────────────────────────────────────────────────────────


def validate_architecture_against_requirements(
    arch: ArchitectureSpecification,
    req_spec: RequirementsSpecification,
    *,
    req_ref: ArtifactReference | None = None,
    diagnostic_mode: bool = False,
) -> list[str]:
    """Verify ``ArchitectureSpecification`` aligns strictly with upstream requirements."""
    errors: list[str] = []
    valid_req_ids = {r.requirement_id for r in req_spec.functional_requirements} | {
        r.requirement_id for r in req_spec.non_functional_requirements
    }

    if req_ref is not None:
        if arch.source_requirements_artifact_id != req_ref.artifact_id:
            errors.append(
                f"source_requirements_artifact_id '{arch.source_requirements_artifact_id}' "
                f"does not match '{req_ref.artifact_id}'."
            )
        if arch.source_requirements_version != req_ref.version:
            errors.append(
                f"source_requirements_version v{arch.source_requirements_version} does not "
                f"match current requirements version v{req_ref.version}."
            )
    if diagnostic_mode and not arch.diagnostic_only:
        errors.append(
            "Architecture generated under diagnostic_mode=True must set diagnostic_only=True."
        )

    for principle in arch.architecture_principles:
        for rid in principle.related_requirement_ids:
            if rid not in valid_req_ids:
                errors.append(
                    f"ArchitecturePrinciple '{principle.name}' references unknown requirement "
                    f"'{rid}'."
                )
    for comp in arch.system_components:
        for rid in comp.related_requirement_ids:
            if rid not in valid_req_ids:
                errors.append(
                    f"Component '{comp.component_id}' references unknown requirement '{rid}'."
                )
    for tech in arch.technology_decisions:
        for rid in tech.related_requirement_ids:
            if rid not in valid_req_ids:
                errors.append(
                    f"TechnologyDecision '{tech.technology}' references unknown requirement "
                    f"'{rid}'."
                )
    for adr in arch.architecture_decision_records:
        for rid in adr.related_requirement_ids:
            if rid not in valid_req_ids:
                errors.append(
                    f"ADR '{adr.adr_id}' references unknown requirement '{rid}'."
                )
    for rid in arch.requirement_traceability:
        if rid not in valid_req_ids:
            errors.append(
                f"requirement_traceability references unknown requirement '{rid}'."
            )

    return errors


def validate_plan_against_upstream(
    plan: EngineeringPlan,
    req_spec: RequirementsSpecification,
    arch: ArchitectureSpecification,
    *,
    req_ref: ArtifactReference | None = None,
    arch_ref: ArtifactReference | None = None,
) -> list[str]:
    """Verify ``EngineeringPlan`` aligns with approved Requirements and Architecture."""
    errors: list[str] = []
    valid_req_ids = {r.requirement_id for r in req_spec.functional_requirements} | {
        r.requirement_id for r in req_spec.non_functional_requirements
    }
    fr_ids = {r.requirement_id for r in req_spec.functional_requirements}
    valid_comp_ids = {c.component_id for c in arch.system_components}

    if arch.diagnostic_only:
        errors.append("Cannot finalize EngineeringPlan from a diagnostic_only architecture.")

    if plan.source_requirements_artifact_id != arch.source_requirements_artifact_id or (
        plan.source_requirements_version != arch.source_requirements_version
    ):
        errors.append(
            "EngineeringPlan source_requirements reference does not match "
            "ArchitectureSpecification's source_requirements reference."
        )

    if req_ref is not None and (
        plan.source_requirements_artifact_id != req_ref.artifact_id
        or plan.source_requirements_version != req_ref.version
    ):
        errors.append(
            f"EngineeringPlan targets {plan.source_requirements_artifact_id}"
            f"@v{plan.source_requirements_version}, expected {req_ref.artifact_id}"
            f"@v{req_ref.version}."
        )

    if arch_ref is not None and (
        plan.source_architecture_artifact_id != arch_ref.artifact_id
        or plan.source_architecture_version != arch_ref.version
    ):
        errors.append(
            f"EngineeringPlan targets {plan.source_architecture_artifact_id}"
            f"@v{plan.source_architecture_version}, expected {arch_ref.artifact_id}"
            f"@v{arch_ref.version}."
        )

    for epic in plan.epics:
        for rid in epic.related_requirement_ids:
            if rid not in valid_req_ids:
                errors.append(
                    f"Epic '{epic.epic_id}' references unknown requirement '{rid}'."
                )

    for task in plan.tasks:
        for cid in task.related_component_ids:
            if cid not in valid_comp_ids:
                errors.append(
                    f"Task '{task.task_id}' references unknown architecture component '{cid}'."
                )
        for rid in task.related_requirement_ids:
            if rid not in valid_req_ids:
                errors.append(
                    f"Task '{task.task_id}' references unknown requirement '{rid}'."
                )

    covered_map = {cov.requirement_id: cov for cov in plan.requirement_coverage}
    for rid in covered_map:
        if rid not in valid_req_ids:
            errors.append(
                f"requirement_coverage references unknown requirement '{rid}'."
            )
    for fr_id in sorted(fr_ids):
        if fr_id not in covered_map and fr_id not in plan.unplanned_requirements:
            errors.append(
                f"Functional requirement '{fr_id}' is neither covered in requirement_coverage "
                "nor declared in unplanned_requirements."
            )

    return errors


def _ensure_unique(values: list[str], field_name: str) -> set[str]:
    seen: set[str] = set()
    for val in values:
        if val in seen:
            raise ValueError(f"Duplicate identifier '{val}' in '{field_name}'.")
        seen.add(val)
    return seen


def _ensure_acyclic(graph: dict[str, list[str]], label: str) -> None:
    in_deg = dict.fromkeys(graph, 0)
    dependents: dict[str, list[str]] = {k: [] for k in graph}
    for node, deps in graph.items():
        for dep in set(deps):
            dependents[dep].append(node)
            in_deg[node] += 1
    queue = [n for n, d in in_deg.items() if d == 0]
    visited = 0
    while queue:
        cur = queue.pop(0)
        visited += 1
        for nxt in dependents[cur]:
            in_deg[nxt] -= 1
            if in_deg[nxt] == 0:
                queue.append(nxt)
    if visited != len(graph):
        raise ValueError(f"Circular dependency detected in '{label}'.")


__all__ = [
    "ENGINEERING_PLANNER_ID",
    "REQUIREMENTS_ANALYST_ID",
    "SOLUTION_ARCHITECT_ID",
    "SPECIALIST_CONTRACT_VERSION",
    "ApiBoundaryContract",
    "ApiIntegrationDesign",
    "ArchitectureDecisionRecord",
    "ArchitectureDesignInput",
    "ArchitectureOverview",
    "ArchitecturePrinciple",
    "ArchitectureRisksAndLimitations",
    "ArchitectureSpecification",
    "ArtifactReference",
    "AssumptionItem",
    "ComplexityEstimate",
    "ConfidenceLevel",
    "ConfirmationStatus",
    "ConstraintsBreakdown",
    "DataArchitecture",
    "DataEntity",
    "DeliveryMilestone",
    "EngineeringEpic",
    "EngineeringExecutiveSummary",
    "EngineeringPlan",
    "EngineeringPlanningInput",
    "EngineeringReadinessReport",
    "EngineeringRiskMitigation",
    "EngineeringTask",
    "ExecutiveSummary",
    "FailureAndObservability",
    "FunctionalRequirement",
    "NFRCategory",
    "NonFunctionalRequirement",
    "OpenQuestion",
    "PriorityLevel",
    "ProblemDefinition",
    "ProjectDependency",
    "ProjectObjective",
    "RequirementCoverageEntry",
    "RequirementRisk",
    "RequirementsAnalysisInput",
    "RequirementsSpecification",
    "RequirementsTraceabilitySummary",
    "SecurityArchitecture",
    "StakeholderPersona",
    "SystemComponent",
    "TechnologyDecision",
    "TestingStrategy",
    "validate_architecture_against_requirements",
    "validate_plan_against_upstream",
]
