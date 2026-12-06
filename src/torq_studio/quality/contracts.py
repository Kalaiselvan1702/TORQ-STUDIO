"""Versioned Pydantic v2 contracts for Phase 6 Quality, Review, QA, Debugging & Docs."""

from __future__ import annotations

import enum
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from torq_code.ui.session_store import scrub_secrets
from torq_studio.agents.contracts import ArtifactReference, ConfidenceLevel, PriorityLevel
from torq_studio.development.contracts import (  # noqa: TC001
    CommandExecutionResult,
    StructuredCommandRequest,
)

QUALITY_CONTRACT_VERSION = "1.0.0"

CODE_REVIEWER_ID = "code_reviewer"
QA_ENGINEER_ID = "qa_test_engineer"
DEBUGGER_AGENT_ID = "debugger_agent"
DOCUMENTATION_AGENT_ID = "documentation_agent"


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def _non_blank(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"Field '{field_name}' cannot be blank.")
    return cleaned


def _scrub_str(value: str) -> str:
    return str(scrub_secrets(value))


# ── Code Reviewer Contracts ──────────────────────────────────────────


class FindingSeverity(enum.StrEnum):
    """Severity levels for Code Review findings."""

    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INFO = "INFO"


class FindingCategory(enum.StrEnum):
    """Structured review finding classification categories."""

    CORRECTNESS = "Correctness"
    SECURITY = "Security"
    RELIABILITY = "Reliability"
    MAINTAINABILITY = "Maintainability"
    PERFORMANCE = "Performance"
    ERROR_HANDLING = "Error handling"
    REQUIREMENT_COMPLIANCE = "Requirement compliance"
    ARCHITECTURE_COMPLIANCE = "Architecture compliance"
    TESTING_GAPS = "Testing gaps"
    CODE_QUALITY = "Code quality"


class FindingStatus(enum.StrEnum):
    """Lifecycle status of an individual review finding."""

    OPEN = "OPEN"
    RESOLVED = "RESOLVED"
    ACCEPTED_RISK = "ACCEPTED_RISK"
    WONT_FIX = "WONT_FIX"


class ReviewVerdict(enum.StrEnum):
    """Code Review outcome verdicts (distinct from human ApprovalStatus)."""

    APPROVED = "APPROVED"
    CHANGES_REQUIRED = "CHANGES_REQUIRED"
    REJECTED = "REJECTED"
    INCONCLUSIVE = "INCONCLUSIVE"


class ReviewFinding(BaseModel):
    """Evidence-backed issue identified during independent Code Review."""

    model_config = ConfigDict(extra="forbid")

    finding_id: str = Field(default_factory=lambda: f"rf-{uuid.uuid4().hex[:8]}")
    severity: FindingSeverity
    category: FindingCategory
    title: str
    description: str
    affected_file: str | None = None
    affected_line_start: int | None = Field(default=None, ge=1)
    affected_line_end: int | None = Field(default=None, ge=1)
    related_task_ids: list[str] = Field(default_factory=list)
    related_requirement_ids: list[str] = Field(default_factory=list)
    related_component_ids: list[str] = Field(default_factory=list)
    evidence: str
    impact: str
    recommendation: str
    confidence: ConfidenceLevel = ConfidenceLevel.HIGH
    status: FindingStatus = FindingStatus.OPEN

    @field_validator("finding_id", "title", "description", "evidence", "impact", "recommendation")
    @classmethod
    def validate_required_strings(cls, value: str, info: Any) -> str:
        return _scrub_str(_non_blank(value, info.field_name))

    @model_validator(mode="after")
    def validate_line_bounds(self) -> ReviewFinding:
        if self.affected_line_end is not None and self.affected_line_start is None:
            raise ValueError("affected_line_start must be provided if affected_line_end is set.")
        if (
            self.affected_line_start is not None
            and self.affected_line_end is not None
            and self.affected_line_end < self.affected_line_start
        ):
            raise ValueError("affected_line_end cannot be less than affected_line_start.")
        if self.affected_line_start is not None and not self.affected_file:
            raise ValueError("affected_file must be provided when line numbers are cited.")
        return self


class WorkspaceFileEvidence(BaseModel):
    """Bounded verified file snapshot supplied to quality specialists."""

    model_config = ConfigDict(extra="forbid")

    relative_path: str
    sha256: str
    total_lines: int = Field(ge=0)
    excerpt: str

    @field_validator("relative_path", "sha256")
    @classmethod
    def validate_refs(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class CodeReviewInput(BaseModel):
    """Validated input payload passed to ``CodeReviewerAgent``."""

    model_config = ConfigDict(extra="ignore")

    contract_version: str = Field(default=QUALITY_CONTRACT_VERSION)
    project_id: str
    workflow_id: str
    stage_id: str = "code_review"
    work_item_id: str
    execution_id: str = Field(default_factory=lambda: f"rev-{uuid.uuid4().hex[:10]}")
    review_scope: str = "Implementation changeset verification"
    developer_execution_report_refs: list[ArtifactReference] = Field(min_length=1)
    changeset_refs: list[ArtifactReference] = Field(default_factory=list)
    engineering_plan_ref: ArtifactReference
    requirements_ref: ArtifactReference
    architecture_ref: ArtifactReference
    workspace_inspection_refs: list[WorkspaceFileEvidence] = Field(default_factory=list)
    prior_review_refs: list[ArtifactReference] = Field(default_factory=list)
    diff_summary: str = ""
    validation_summary: list[str] = Field(default_factory=list)

    @field_validator("project_id", "workflow_id", "work_item_id", "review_scope")
    @classmethod
    def validate_ids(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class CodeReviewReport(BaseModel):
    """Versioned, auditable output contract emitted by ``CodeReviewerAgent``."""

    model_config = ConfigDict(extra="forbid")

    contract_version: str = Field(default=QUALITY_CONTRACT_VERSION)
    report_id: str = Field(default_factory=lambda: f"crr-{uuid.uuid4().hex[:10]}")
    project_id: str
    workflow_id: str
    stage_id: str = "code_review"
    execution_id: str
    review_scope: str
    reviewed_changeset_ids: list[str] = Field(default_factory=list)
    engineering_plan_reference: ArtifactReference
    requirements_reference: ArtifactReference
    architecture_reference: ArtifactReference
    verdict: ReviewVerdict
    findings: list[ReviewFinding] = Field(default_factory=list)
    checks_performed: list[str] = Field(default_factory=list)
    files_reviewed: list[str] = Field(default_factory=list)
    uncovered_files: list[str] = Field(default_factory=list)
    security_assessment: str
    requirement_coverage: dict[str, str] = Field(default_factory=dict)
    architecture_compliance: str
    recommendations: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    reviewer_agent_version: str = QUALITY_CONTRACT_VERSION

    @field_validator(
        "report_id",
        "project_id",
        "workflow_id",
        "execution_id",
        "review_scope",
        "security_assessment",
        "architecture_compliance",
    )
    @classmethod
    def validate_required_fields(cls, value: str, info: Any) -> str:
        return _scrub_str(_non_blank(value, info.field_name))

    @model_validator(mode="after")
    def validate_verdict_against_blockers(self) -> CodeReviewReport:
        open_blockers = [
            f
            for f in self.findings
            if f.status == FindingStatus.OPEN
            and f.severity in {FindingSeverity.CRITICAL, FindingSeverity.HIGH}
        ]
        if self.verdict == ReviewVerdict.APPROVED and open_blockers:
            raise ValueError(
                "CodeReviewReport cannot have verdict APPROVED with unresolved "
                "CRITICAL or HIGH findings."
            )
        return self


# ── QA / Test Engineer Contracts ─────────────────────────────────────


class QATestType(enum.StrEnum):
    """Supported software QA verification test categories."""

    UNIT = "unit"
    INTEGRATION = "integration"
    E2E = "e2e"
    SECURITY = "security"
    PERFORMANCE = "performance"
    RELIABILITY = "reliability"


class QAVerificationStatus(enum.StrEnum):
    """Execution status of an individual QA test case."""

    PENDING = "PENDING"
    PASSED = "PASSED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    SKIPPED = "SKIPPED"


class QAVerdict(enum.StrEnum):
    """Evidence-backed QA execution verdict."""

    PASSED = "PASSED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    PARTIALLY_PASSED = "PARTIALLY_PASSED"
    INCONCLUSIVE = "INCONCLUSIVE"


class QATestCase(BaseModel):
    """Traceable structured test case within a ``QATestPlan``."""

    model_config = ConfigDict(extra="forbid")

    test_case_id: str
    title: str
    description: str
    test_type: QATestType
    related_requirement_ids: list[str] = Field(min_length=1)
    related_task_ids: list[str] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)
    execution_method: str
    expected_result: str
    priority: PriorityLevel = PriorityLevel.HIGH
    mandatory: bool = True
    verification_status: QAVerificationStatus = QAVerificationStatus.PENDING

    @field_validator("test_case_id", "title", "description", "execution_method", "expected_result")
    @classmethod
    def validate_text(cls, value: str, info: Any) -> str:
        return _scrub_str(_non_blank(value, info.field_name))


class TestImplementationRequest(BaseModel):
    """Auditable request to have Developer Agent implement missing tests."""

    __test__ = False
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(default_factory=lambda: f"tir-{uuid.uuid4().hex[:8]}")
    title: str
    description: str
    missing_coverage: list[str] = Field(min_length=1)
    related_requirement_ids: list[str] = Field(min_length=1)
    related_task_ids: list[str] = Field(default_factory=list)
    target_test_files: list[str] = Field(default_factory=list)
    rationale: str

    @field_validator("request_id", "title", "description", "rationale")
    @classmethod
    def validate_non_blank_fields(cls, value: str, info: Any) -> str:
        return _scrub_str(_non_blank(value, info.field_name))


class QATestPlan(BaseModel):
    """Structured QA verification strategy tied to upstream specifications."""

    model_config = ConfigDict(extra="forbid")

    contract_version: str = Field(default=QUALITY_CONTRACT_VERSION)
    test_plan_id: str = Field(default_factory=lambda: f"qap-{uuid.uuid4().hex[:10]}")
    project_id: str
    workflow_id: str
    engineering_plan_reference: ArtifactReference
    requirements_reference: ArtifactReference
    architecture_reference: ArtifactReference
    test_suites: list[str] = Field(default_factory=list)
    test_cases: list[QATestCase] = Field(min_length=1)
    command_allowlist_references: list[str] = Field(default_factory=list)
    requirement_coverage: dict[str, list[str]] = Field(default_factory=dict)
    risk_areas: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)

    @field_validator("test_plan_id", "project_id", "workflow_id")
    @classmethod
    def validate_plan_ids(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class QATestProposal(BaseModel):
    """Structured output returned by ``QAEngineerAgent`` prior to sandbox execution."""

    model_config = ConfigDict(extra="forbid")

    contract_version: str = Field(default=QUALITY_CONTRACT_VERSION)
    test_plan: QATestPlan
    proposed_commands: list[StructuredCommandRequest] = Field(default_factory=list)
    test_implementation_requests: list[TestImplementationRequest] = Field(default_factory=list)
    coverage_observations: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class QATestInput(BaseModel):
    """Validated input contract passed to ``QAEngineerAgent``."""

    model_config = ConfigDict(extra="ignore")

    contract_version: str = Field(default=QUALITY_CONTRACT_VERSION)
    project_id: str
    workflow_id: str
    stage_id: str = "qa_testing"
    work_item_id: str
    requirements_ref: ArtifactReference
    architecture_ref: ArtifactReference
    engineering_plan_ref: ArtifactReference
    developer_report_refs: list[ArtifactReference] = Field(min_length=1)
    changeset_refs: list[ArtifactReference] = Field(default_factory=list)
    code_review_report_ref: ArtifactReference
    previous_qa_report_refs: list[ArtifactReference] = Field(default_factory=list)
    workspace_root: str
    discovered_test_files: list[str] = Field(default_factory=list)
    discovered_frameworks: list[str] = Field(default_factory=list)
    command_policy_summary: list[str] = Field(default_factory=list)

    @field_validator("project_id", "workflow_id", "work_item_id", "workspace_root")
    @classmethod
    def validate_qa_input_ids(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class QATestExecutionReport(BaseModel):
    """Evidence-backed QA report generated deterministically after real execution."""

    model_config = ConfigDict(extra="forbid")

    contract_version: str = Field(default=QUALITY_CONTRACT_VERSION)
    report_id: str = Field(default_factory=lambda: f"qar-{uuid.uuid4().hex[:10]}")
    project_id: str
    workflow_id: str
    execution_id: str
    test_plan_id: str
    test_cases: list[QATestCase] = Field(default_factory=list)
    commands_executed: list[StructuredCommandRequest] = Field(default_factory=list)
    command_results: list[CommandExecutionResult] = Field(default_factory=list)
    passed_count: int = Field(default=0, ge=0)
    failed_count: int = Field(default=0, ge=0)
    skipped_count: int = Field(default=0, ge=0)
    blocked_count: int = Field(default=0, ge=0)
    coverage_observations: list[str] = Field(default_factory=list)
    environment_summary: dict[str, Any] = Field(default_factory=dict)
    failures: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    test_implementation_requests: list[TestImplementationRequest] = Field(default_factory=list)
    verdict: QAVerdict
    created_at: datetime = Field(default_factory=utc_now)

    @field_validator("report_id", "project_id", "workflow_id", "execution_id", "test_plan_id")
    @classmethod
    def validate_qa_report_ids(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)

    @model_validator(mode="after")
    def validate_honest_verdict(self) -> QATestExecutionReport:
        if self.verdict == QAVerdict.PASSED:
            if self.failed_count > 0 or self.blocked_count > 0 or self.failures:
                raise ValueError(
                    "QATestExecutionReport verdict cannot be PASSED when failures or "
                    "blocked tests exist."
                )
            if not self.command_results or any(
                not c.validation_passed for c in self.command_results
            ):
                raise ValueError(
                    "QATestExecutionReport verdict cannot be PASSED without all "
                    "executed commands passing."
                )
        return self


# ── Debugger Agent Contracts ─────────────────────────────────────────


class RootCauseCategory(enum.StrEnum):
    """Categorized engineering root causes for failures."""

    LOGIC_DEFECT = "Logic defects"
    INPUT_VALIDATION_FAILURE = "Input validation failures"
    STATE_MANAGEMENT_DEFECT = "State management defects"
    DEPENDENCY_PROBLEM = "Dependency problems"
    API_INTEGRATION_FAILURE = "API integration failures"
    DATABASE_PERSISTENCE_FAILURE = "Database or persistence failures"
    RESOURCE_EXHAUSTION = "Resource exhaustion"
    CONCURRENCY_DEFECT = "Concurrency defects"
    CONFIGURATION_ERROR = "Configuration errors"
    SECURITY_DEFECT = "Security defects"
    ENVIRONMENT_SPECIFIC_DEFECT = "Environment-specific defects"
    TEST_DEFECT = "Test defects"


class HypothesisVerificationStatus(enum.StrEnum):
    """Evidentiary classification distinguishing confirmed causes from guesses."""

    VERIFIED = "VERIFIED"
    CONFIRMED = "CONFIRMED"
    LIKELY = "LIKELY"
    POSSIBLE = "POSSIBLE"
    UNRESOLVED = "UNRESOLVED"


class RootCauseHypothesis(BaseModel):
    """Structured diagnostic hypothesis separating supporting and contradictory facts."""

    model_config = ConfigDict(extra="forbid")

    hypothesis_id: str = Field(default_factory=lambda: f"hyp-{uuid.uuid4().hex[:8]}")
    category: RootCauseCategory
    description: str
    supporting_evidence: list[str] = Field(default_factory=list)
    contradictory_evidence: list[str] = Field(default_factory=list)
    confidence: ConfidenceLevel = ConfidenceLevel.MEDIUM
    verification_status: HypothesisVerificationStatus = HypothesisVerificationStatus.POSSIBLE

    @field_validator("hypothesis_id", "description")
    @classmethod
    def validate_hyp_strings(cls, value: str, info: Any) -> str:
        return _scrub_str(_non_blank(value, info.field_name))

    @model_validator(mode="after")
    def validate_verified_evidence(self) -> RootCauseHypothesis:
        if (
            self.verification_status
            in {HypothesisVerificationStatus.VERIFIED, HypothesisVerificationStatus.CONFIRMED}
            and not self.supporting_evidence
        ):
            raise ValueError(
                f"Hypothesis '{self.hypothesis_id}' marked {self.verification_status.value} "
                "must include supporting_evidence."
            )
        return self


class VerifiedRootCause(BaseModel):
    """Root cause supported by concrete observed/reproduced evidence."""

    model_config = ConfigDict(extra="forbid")

    root_cause_id: str = Field(default_factory=lambda: f"rc-{uuid.uuid4().hex[:8]}")
    category: RootCauseCategory
    summary: str
    evidence_references: list[str] = Field(min_length=1)
    affected_files: list[str] = Field(default_factory=list)
    confidence: ConfidenceLevel = ConfidenceLevel.HIGH

    @field_validator("root_cause_id", "summary")
    @classmethod
    def validate_rc_strings(cls, value: str, info: Any) -> str:
        return _scrub_str(_non_blank(value, info.field_name))


class ProposedRemediation(BaseModel):
    """Conceptual bounded fix proposal routed through governance -> DeveloperAgent."""

    model_config = ConfigDict(extra="forbid")

    remediation_id: str = Field(default_factory=lambda: f"rem-{uuid.uuid4().hex[:8]}")
    related_failed_task_ids: list[str] = Field(min_length=1)
    affected_files: list[str] = Field(min_length=1)
    conceptual_changes: str
    expected_result: str
    regression_risks: list[str] = Field(default_factory=list)
    related_requirement_ids: list[str] = Field(default_factory=list)
    related_component_ids: list[str] = Field(default_factory=list)
    engineering_plan_sufficient: bool = True
    requires_planning_revision: bool = False

    @field_validator("remediation_id", "conceptual_changes", "expected_result")
    @classmethod
    def validate_rem_strings(cls, value: str, info: Any) -> str:
        return _scrub_str(_non_blank(value, info.field_name))


class DebuggingInput(BaseModel):
    """Validated diagnostic input payload passed to ``DebuggerAgent``."""

    model_config = ConfigDict(extra="ignore")

    contract_version: str = Field(default=QUALITY_CONTRACT_VERSION)
    project_id: str
    workflow_id: str
    related_work_item_ids: list[str] = Field(min_length=1)
    developer_report_refs: list[ArtifactReference] = Field(default_factory=list)
    code_review_finding_refs: list[ArtifactReference] = Field(default_factory=list)
    qa_report_refs: list[ArtifactReference] = Field(default_factory=list)
    command_results: list[CommandExecutionResult] = Field(default_factory=list)
    source_references: list[WorkspaceFileEvidence] = Field(default_factory=list)
    remediation_history: list[str] = Field(default_factory=list)
    requirements_ref: ArtifactReference
    architecture_ref: ArtifactReference
    engineering_plan_ref: ArtifactReference
    workspace_root: str

    @field_validator("project_id", "workflow_id", "workspace_root")
    @classmethod
    def validate_dbg_ids(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class DebuggingReport(BaseModel):
    """Evidence-backed diagnostic report emitted by ``DebuggerAgent``."""

    model_config = ConfigDict(extra="forbid")

    contract_version: str = Field(default=QUALITY_CONTRACT_VERSION)
    report_id: str = Field(default_factory=lambda: f"dbg-{uuid.uuid4().hex[:10]}")
    workflow_id: str
    project_id: str
    related_task_ids: list[str] = Field(min_length=1)
    related_test_report_ids: list[str] = Field(default_factory=list)
    symptoms: list[str] = Field(min_length=1)
    observed_evidence: list[str] = Field(min_length=1)
    reproduction_steps: list[str] = Field(default_factory=list)
    diagnostic_commands: list[StructuredCommandRequest] = Field(default_factory=list)
    root_cause_hypotheses: list[RootCauseHypothesis] = Field(min_length=1)
    verified_root_causes: list[VerifiedRootCause] = Field(default_factory=list)
    affected_components: list[str] = Field(default_factory=list)
    proposed_remediation: ProposedRemediation
    regression_risks: list[str] = Field(default_factory=list)
    confidence: ConfidenceLevel = ConfidenceLevel.MEDIUM
    needs_planning_revision: bool = False
    requires_human_attention: bool = False
    created_at: datetime = Field(default_factory=utc_now)

    @field_validator("report_id", "workflow_id", "project_id")
    @classmethod
    def validate_dbg_report_ids(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class RemediationRecord(BaseModel):
    """Auditable remediation routing decision managed by ``RemediationManager``."""

    model_config = ConfigDict(extra="forbid")

    remediation_id: str
    source_type: Literal["code_review", "debugging", "qa_missing_tests"]
    source_report_id: str
    target_task_ids: list[str] = Field(default_factory=list)
    target_files: list[str] = Field(default_factory=list)
    within_approved_plan: bool
    requires_planning_revision: bool
    requires_human_approval: bool
    approved_by_actor_id: str | None = None
    attempt_number: int = Field(ge=1)
    status: Literal[
        "PENDING_APPROVAL", "APPROVED", "REJECTED", "DISPATCHED", "COMPLETED", "BLOCKED"
    ]
    rationale: str
    created_at: datetime = Field(default_factory=utc_now)


# ── Documentation Agent Contracts ────────────────────────────────────


class DocumentationCategory(enum.StrEnum):
    """Supported Markdown deliverable categories."""

    README = "README"
    ARCHITECTURE = "ARCHITECTURE"
    DEVELOPER = "DEVELOPER"
    API = "API"
    DATABASE = "DATABASE"
    USER = "USER"
    TESTING = "TESTING"
    DEPLOYMENT = "DEPLOYMENT"


class DocumentationDocument(BaseModel):
    """Individual Markdown deliverable inside ``DocumentationPackage``."""

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(default_factory=lambda: f"doc-{uuid.uuid4().hex[:8]}")
    document_type: DocumentationCategory
    title: str
    format: Literal["markdown"] = "markdown"
    content: str
    source_references: list[str] = Field(min_length=1)
    intended_audience: str
    completeness_status: Literal["COMPLETE", "PARTIAL", "UNVERIFIED"] = "COMPLETE"
    validation_status: Literal["VALID", "UNVERIFIED", "FAILED"] = "VALID"
    unverified_notes: list[str] = Field(default_factory=list)
    version: int = Field(default=1, ge=1)
    created_at: datetime = Field(default_factory=utc_now)

    @field_validator("document_id", "title", "content", "intended_audience")
    @classmethod
    def validate_doc_fields(cls, value: str, info: Any) -> str:
        return _scrub_str(_non_blank(value, info.field_name))


class DocumentationInput(BaseModel):
    """Validated evidence-grounded input contract passed to ``DocumentationAgent``."""

    model_config = ConfigDict(extra="ignore")

    contract_version: str = Field(default=QUALITY_CONTRACT_VERSION)
    project_id: str
    workflow_id: str
    requirements_ref: ArtifactReference
    architecture_ref: ArtifactReference
    engineering_plan_ref: ArtifactReference
    developer_report_refs: list[ArtifactReference] = Field(min_length=1)
    code_review_report_refs: list[ArtifactReference] = Field(min_length=1)
    qa_report_refs: list[ArtifactReference] = Field(min_length=1)
    debugging_report_refs: list[ArtifactReference] = Field(default_factory=list)
    verified_workspace_files: list[str] = Field(default_factory=list)
    existing_documentation_refs: list[WorkspaceFileEvidence] = Field(default_factory=list)
    verified_api_surfaces: list[str] = Field(default_factory=list)
    verified_database_schemas: list[str] = Field(default_factory=list)
    verified_test_commands: list[str] = Field(default_factory=list)
    verified_test_summary: str = ""
    project_metadata: dict[str, Any] = Field(default_factory=dict)
    revision_feedback: str | None = None

    @field_validator("project_id", "workflow_id")
    @classmethod
    def validate_doc_in_ids(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class DocumentationPackage(BaseModel):
    """Complete verified documentation bundle produced by ``DocumentationAgent``."""

    model_config = ConfigDict(extra="forbid")

    contract_version: str = Field(default=QUALITY_CONTRACT_VERSION)
    documentation_id: str = Field(default_factory=lambda: f"dpkg-{uuid.uuid4().hex[:10]}")
    project_id: str
    workflow_id: str
    engineering_plan_reference: ArtifactReference
    requirements_reference: ArtifactReference
    architecture_reference: ArtifactReference
    implementation_report_references: list[ArtifactReference] = Field(default_factory=list)
    qa_report_references: list[ArtifactReference] = Field(default_factory=list)
    documentation_version: int = Field(default=1, ge=1)
    documents: list[DocumentationDocument] = Field(min_length=1)
    unresolved_documentation_items: list[str] = Field(default_factory=list)
    verification_status: Literal["VERIFIED", "PARTIALLY_VERIFIED", "UNVERIFIED", "FAILED"] = (
        "VERIFIED"
    )
    created_at: datetime = Field(default_factory=utc_now)

    @field_validator("documentation_id", "project_id", "workflow_id")
    @classmethod
    def validate_pkg_ids(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


# ── Final SDLC Delivery Report ───────────────────────────────────────


class FinalDeliveryReport(BaseModel):
    """Auditable Phase 6 delivery summary artifact concluding quality gates."""

    model_config = ConfigDict(extra="forbid")

    contract_version: str = Field(default=QUALITY_CONTRACT_VERSION)
    delivery_id: str = Field(default_factory=lambda: f"deliv-{uuid.uuid4().hex[:10]}")
    project_id: str
    workflow_id: str
    code_review_outcome: ReviewVerdict
    code_review_report_ids: list[str] = Field(default_factory=list)
    qa_outcome: QAVerdict
    qa_report_ids: list[str] = Field(default_factory=list)
    debugging_history: list[str] = Field(default_factory=list)
    remediation_history: list[str] = Field(default_factory=list)
    documentation_status: str
    documentation_package_id: str | None = None
    unresolved_findings: list[str] = Field(default_factory=list)
    known_limitations: list[str] = Field(default_factory=list)
    outstanding_risks: list[str] = Field(default_factory=list)
    files_changed: list[str] = Field(default_factory=list)
    files_created: list[str] = Field(default_factory=list)
    verification_evidence: list[str] = Field(default_factory=list)
    delivery_ready: bool
    created_at: datetime = Field(default_factory=utc_now)


__all__ = [
    "CODE_REVIEWER_ID",
    "DEBUGGER_AGENT_ID",
    "DOCUMENTATION_AGENT_ID",
    "QA_ENGINEER_ID",
    "QUALITY_CONTRACT_VERSION",
    "CodeReviewInput",
    "CodeReviewReport",
    "DebuggingInput",
    "DebuggingReport",
    "DocumentationCategory",
    "DocumentationDocument",
    "DocumentationInput",
    "DocumentationPackage",
    "FinalDeliveryReport",
    "FindingCategory",
    "FindingSeverity",
    "FindingStatus",
    "HypothesisVerificationStatus",
    "ProposedRemediation",
    "QATestCase",
    "QATestExecutionReport",
    "QATestInput",
    "QATestPlan",
    "QATestProposal",
    "QATestType",
    "QAVerdict",
    "QAVerificationStatus",
    "RemediationRecord",
    "ReviewFinding",
    "ReviewVerdict",
    "RootCauseCategory",
    "RootCauseHypothesis",
    "TestImplementationRequest",
    "VerifiedRootCause",
    "WorkspaceFileEvidence",
]
