"""Versioned contracts for Phase 7 Full Sequential SDLC Workflow (full_sdlc_v1)."""

from __future__ import annotations

import enum
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from torq_code.ui.session_store import scrub_secrets
from torq_studio.agents.contracts import (  # noqa: TC001
    ArtifactReference,
    RequirementsAnalysisInput,
)
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    DevelopmentExecutionSummary,
    StructuredCommandRequest,
)
from torq_studio.orchestration.models import StageDefinition, WorkflowDefinition
from torq_studio.quality.contracts import (
    CODE_REVIEWER_ID,
    DEBUGGER_AGENT_ID,
    DOCUMENTATION_AGENT_ID,
    QA_ENGINEER_ID,
    FinalDeliveryReport,
)

FULL_SDLC_WORKFLOW_ID = "full_sdlc_v1"
FULL_SDLC_WORKFLOW_NAME = "TORQ STUDIO — Full Software Development Lifecycle"
FULL_SDLC_CONTRACT_VERSION = "1.0.0"

STAGE_PROJECT_INIT = "project_initialization"
STAGE_REQUIREMENTS_ANALYSIS = "requirements_analysis"
STAGE_SOLUTION_ARCHITECTURE = "solution_architecture"
STAGE_ENGINEERING_PLANNING = "engineering_planning"
STAGE_IMPLEMENTATION = "implementation"
STAGE_CODE_REVIEW = "code_review"
STAGE_QA_TESTING = "qa_testing"
STAGE_CONDITIONAL_DEBUGGING = "conditional_debugging"
STAGE_REMEDIATION = "remediation"
STAGE_RE_REVIEW_RETEST = "re_review_retest"
STAGE_DOCUMENTATION = "documentation"
STAGE_DOCUMENTATION_APPROVAL = "documentation_approval"
STAGE_FINAL_DELIVERY = "final_delivery"


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def _non_blank(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"Field '{field_name}' cannot be blank.")
    return cleaned


class SDLCStageSpec(BaseModel):
    """Canonical stage specification capturing contracts, policies, and conditions."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    stage_id: str
    name: str
    description: str
    stage_type: Literal[
        "initialization",
        "planning",
        "development",
        "review",
        "qa",
        "debugging",
        "remediation",
        "retest",
        "documentation",
        "approval",
        "delivery",
    ]
    sequence: int = Field(ge=1)
    assigned_agent_id: str | None = None
    input_contract: str
    output_contract: str
    required_artifacts: list[str] = Field(default_factory=list)
    required_approvals: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    completion_conditions: list[str] = Field(default_factory=list)
    failure_transition: str = "fail_and_block_downstream"
    retry_policy: dict[str, Any] = Field(default_factory=dict)
    conditional: bool = False
    requires_human_approval: bool = False

    def to_stage_definition(self) -> StageDefinition:
        """Convert cleanly into a Phase 3 ``StageDefinition``."""
        return StageDefinition(
            stage_id=self.stage_id,
            name=self.name,
            description=self.description,
            sequence=self.sequence,
            assigned_agent_id=self.assigned_agent_id,
            depends_on=list(self.dependencies),
            requires_approval=self.requires_human_approval,
        )


class FullSDLCWorkflowDefinition(BaseModel):
    """Deterministic versioned Full SDLC workflow definition (`full_sdlc_v1`)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    workflow_definition_id: str = FULL_SDLC_WORKFLOW_ID
    name: str = FULL_SDLC_WORKFLOW_NAME
    version: str = FULL_SDLC_CONTRACT_VERSION
    description: str = (
        "Single canonical sequential Software Development Lifecycle connecting "
        "Requirements, Architecture, Engineering Planning, Developer Implementation, "
        "Code Review, QA Sandbox Verification, Conditional Debugging & Remediation, "
        "QA Retesting, Verified Documentation, Human Approval, and Final Delivery."
    )
    stages: list[SDLCStageSpec] = Field(min_length=1)
    max_concurrency: int = Field(default=1, ge=1, le=1)
    failure_handling_policy: dict[str, str] = Field(
        default_factory=lambda: {
            "agent_failure": "retry_bounded_then_fail",
            "workflow_failure": "fail_closed",
            "development_failure": "rollback_or_human_attention",
            "quality_failure": "diagnose_remediate_or_block",
            "environment_failure": "block_without_llm_bypass",
        }
    )
    retry_policy: dict[str, int] = Field(
        default_factory=lambda: {
            "max_correction_cycles": 2,
            "max_review_cycles": 2,
            "max_qa_remediation_cycles": 2,
            "max_doc_validation_retries": 1,
        }
    )
    conditional_branches: dict[str, str] = Field(
        default_factory=lambda: {
            "code_review_changes_required": (
                "Create scoped remediation request -> DeveloperAgent -> Re-review"
            ),
            "qa_actionable_failure": (
                "DebuggerAgent -> Remediation Approval -> DeveloperAgent -> Re-Review -> QA Retest"
            ),
            "qa_environment_blocked": "Mark BLOCKED & halt without false documentation or delivery",
            "qa_passed": "Skip debugging, remediation, and retest -> Documentation",
        }
    )
    completion_criteria: list[str] = Field(
        default_factory=lambda: [
            "Approved RequirementsSpecification, ArchitectureSpecification, and EngineeringPlan",
            "All planned EngineeringTasks completed sequentially by DeveloperAgent",
            "CodeReviewReport verdict == APPROVED with zero unresolved CRITICAL/HIGH blockers",
            "QATestExecutionReport verdict == PASSED with real sandbox execution evidence",
            "DocumentationPackage validated and approved by human governance",
            "FinalDeliveryReport persisted with complete artifact lineage",
        ]
    )

    def to_workflow_definition(self) -> WorkflowDefinition:
        """Convert into a canonical Phase 3 ``WorkflowDefinition``."""
        return WorkflowDefinition(
            workflow_definition_id=self.workflow_definition_id,
            name=self.name,
            description=self.description,
            version=self.version,
            stages=[s.to_stage_definition() for s in self.stages],
            enabled=True,
        )


def build_full_sdlc_workflow_definition(
    *,
    max_correction_cycles: int = 2,
    max_review_cycles: int = 2,
    max_qa_remediation_cycles: int = 2,
) -> FullSDLCWorkflowDefinition:
    """Construct the canonical deterministic ``full_sdlc_v1`` stage graph."""
    stages = [
        SDLCStageSpec(
            stage_id=STAGE_REQUIREMENTS_ANALYSIS,
            name="Requirements Analysis & Approval",
            description=(
                "Analyze user brief via RequirementsAnalystAgent and await human approval."
            ),
            stage_type="planning",
            sequence=1,
            assigned_agent_id="requirements_analyst",
            input_contract="RequirementsAnalysisInput",
            output_contract="RequirementsSpecification",
            required_artifacts=["user_project_brief"],
            required_approvals=["requirements_specification"],
            dependencies=[],
            completion_conditions=["RequirementsSpecification persisted and APPROVED"],
            requires_human_approval=True,
        ),
        SDLCStageSpec(
            stage_id=STAGE_SOLUTION_ARCHITECTURE,
            name="Solution Architecture & Approval",
            description=(
                "Design ArchitectureSpecification from approved requirements and await approval."
            ),
            stage_type="planning",
            sequence=2,
            assigned_agent_id="solution_architect",
            input_contract="ArchitectureDesignInput",
            output_contract="ArchitectureSpecification",
            required_artifacts=["requirements_specification"],
            required_approvals=["architecture_specification"],
            dependencies=[STAGE_REQUIREMENTS_ANALYSIS],
            completion_conditions=["ArchitectureSpecification persisted and APPROVED"],
            requires_human_approval=True,
        ),
        SDLCStageSpec(
            stage_id=STAGE_ENGINEERING_PLANNING,
            name="Engineering Planning & Approval",
            description=(
                "Produce DAG-validated EngineeringPlan and obtain human authorization."
            ),
            stage_type="planning",
            sequence=3,
            assigned_agent_id="engineering_planner",
            input_contract="EngineeringPlanningInput",
            output_contract="EngineeringPlan",
            required_artifacts=["requirements_specification", "architecture_specification"],
            required_approvals=["engineering_plan"],
            dependencies=[STAGE_REQUIREMENTS_ANALYSIS, STAGE_SOLUTION_ARCHITECTURE],
            completion_conditions=[
                "EngineeringPlan APPROVED with ready_for_developer_execution=True"
            ],
            requires_human_approval=True,
        ),
        SDLCStageSpec(
            stage_id=STAGE_IMPLEMENTATION,
            name="Scheduled Sequential Development",
            description=(
                "Schedule EngineeringPlan DAG tasks and execute sequentially via "
                "DeveloperExecutionManager."
            ),
            stage_type="development",
            sequence=4,
            assigned_agent_id=DEVELOPER_AGENT_ID,
            input_contract="DeveloperTaskInput",
            output_contract="DevelopmentExecutionSummary",
            required_artifacts=["engineering_plan"],
            required_approvals=["engineering_plan"],
            dependencies=[STAGE_ENGINEERING_PLANNING],
            completion_conditions=[
                "All scheduled EngineeringTasks SUCCEEDED",
                "DevelopmentExecutionSummary persisted",
            ],
            retry_policy={"max_correction_cycles": max_correction_cycles},
            requires_human_approval=False,
        ),
        SDLCStageSpec(
            stage_id=STAGE_CODE_REVIEW,
            name="Code Review & Re-Review",
            description=(
                "Independent read-only CodeReviewer inspection and bounded remediation loop."
            ),
            stage_type="review",
            sequence=5,
            assigned_agent_id=CODE_REVIEWER_ID,
            input_contract="CodeReviewInput",
            output_contract="CodeReviewReport",
            required_artifacts=["developer_execution_report", "developer_changeset"],
            dependencies=[STAGE_IMPLEMENTATION],
            completion_conditions=["CodeReviewReport verdict == APPROVED"],
            retry_policy={"max_review_cycles": max_review_cycles},
            requires_human_approval=False,
        ),
        SDLCStageSpec(
            stage_id=STAGE_QA_TESTING,
            name="QA Planning & Sandbox Execution",
            description="Test discovery, QATestPlan generation, and Docker test execution.",
            stage_type="qa",
            sequence=6,
            assigned_agent_id=QA_ENGINEER_ID,
            input_contract="QATestInput",
            output_contract="QATestExecutionReport",
            required_artifacts=["code_review_report"],
            dependencies=[STAGE_CODE_REVIEW],
            completion_conditions=["QATestExecutionReport persisted"],
            requires_human_approval=False,
        ),
        SDLCStageSpec(
            stage_id=STAGE_CONDITIONAL_DEBUGGING,
            name="Conditional Debugging",
            description="Evidence-backed root-cause diagnosis for actionable QA/review failures.",
            stage_type="debugging",
            sequence=7,
            assigned_agent_id=DEBUGGER_AGENT_ID,
            input_contract="DebuggingInput",
            output_contract="DebuggingReport",
            required_artifacts=["qa_test_execution_report"],
            dependencies=[STAGE_QA_TESTING],
            completion_conditions=["Actionable failure diagnosed OR skipped when QA passed"],
            conditional=True,
            requires_human_approval=False,
        ),
        SDLCStageSpec(
            stage_id=STAGE_REMEDIATION,
            name="Approved Remediation",
            description="Scope-verified remediation decision, human gate, and DeveloperAgent fix.",
            stage_type="remediation",
            sequence=8,
            assigned_agent_id=DEVELOPER_AGENT_ID,
            input_contract="DeveloperTaskInput",
            output_contract="DeveloperExecutionReport",
            required_artifacts=["debugging_report"],
            dependencies=[STAGE_CONDITIONAL_DEBUGGING],
            completion_conditions=["Approved fix applied OR skipped cleanly"],
            retry_policy={"max_qa_remediation_cycles": max_qa_remediation_cycles},
            conditional=True,
            requires_human_approval=False,
        ),
        SDLCStageSpec(
            stage_id=STAGE_RE_REVIEW_RETEST,
            name="Re-Review & QA Retesting",
            description="Re-review remediated code and re-run QA suite inside Docker sandbox.",
            stage_type="retest",
            sequence=9,
            assigned_agent_id=QA_ENGINEER_ID,
            input_contract="QATestInput",
            output_contract="QATestExecutionReport",
            required_artifacts=["remediation_request"],
            dependencies=[STAGE_REMEDIATION],
            completion_conditions=["Re-review APPROVED & QA retest PASSED OR skipped cleanly"],
            retry_policy={"max_qa_remediation_cycles": max_qa_remediation_cycles},
            conditional=True,
            requires_human_approval=False,
        ),
        SDLCStageSpec(
            stage_id=STAGE_DOCUMENTATION,
            name="Documentation & Verification",
            description=(
                "Synthesize DocumentationPackage and verify paths, commands, API/DB & QA truth."
            ),
            stage_type="documentation",
            sequence=10,
            assigned_agent_id=DOCUMENTATION_AGENT_ID,
            input_contract="DocumentationInput",
            output_contract="DocumentationPackage",
            required_artifacts=["code_review_report", "qa_test_execution_report"],
            dependencies=[STAGE_RE_REVIEW_RETEST],
            completion_conditions=["DocumentationPackage verified"],
            requires_human_approval=False,
        ),
        SDLCStageSpec(
            stage_id=STAGE_DOCUMENTATION_APPROVAL,
            name="Documentation Approval",
            description="Human governance approval of verified DocumentationPackage.",
            stage_type="approval",
            sequence=11,
            assigned_agent_id=None,
            input_contract="DocumentationPackage",
            output_contract="ApprovalRequest",
            required_artifacts=["documentation_package"],
            required_approvals=["documentation_package"],
            dependencies=[STAGE_DOCUMENTATION],
            completion_conditions=["DocumentationPackage APPROVED by human user"],
            requires_human_approval=True,
        ),
        SDLCStageSpec(
            stage_id=STAGE_FINAL_DELIVERY,
            name="Final Delivery Report",
            description=(
                "Aggregate planning, implementation, quality, lineage & final delivery report."
            ),
            stage_type="delivery",
            sequence=12,
            assigned_agent_id=None,
            input_contract="WorkflowLineageReport",
            output_contract="FullSDLCFinalReport",
            required_artifacts=[
                "requirements_specification",
                "architecture_specification",
                "engineering_plan",
                "development_execution_summary",
                "code_review_report",
                "qa_test_execution_report",
                "documentation_package",
            ],
            dependencies=[STAGE_DOCUMENTATION_APPROVAL],
            completion_conditions=["FullSDLCFinalReport & FinalDeliveryReport persisted"],
            requires_human_approval=False,
        ),
    ]
    return FullSDLCWorkflowDefinition(
        stages=stages,
        retry_policy={
            "max_correction_cycles": max_correction_cycles,
            "max_review_cycles": max_review_cycles,
            "max_qa_remediation_cycles": max_qa_remediation_cycles,
            "max_doc_validation_retries": 1,
        },
    )


class FullSDLCProjectInput(BaseModel):
    """Unified brief and workspace specification initializing one canonical SDLC workflow."""

    model_config = ConfigDict(extra="forbid")

    project_id: str | None = None
    project_name: str = Field(min_length=1, max_length=120)
    workspace_root: str
    brief: RequirementsAnalysisInput
    confirmed_technology_constraints: list[str] = Field(default_factory=list)
    architectural_preferences: list[str] = Field(default_factory=list)
    confirmed_development_constraints: list[str] = Field(default_factory=list)
    planning_preferences: list[str] = Field(default_factory=list)
    target_files_by_task: dict[str, list[str]] = Field(default_factory=dict)
    validation_commands_by_task: dict[str, list[StructuredCommandRequest]] = Field(
        default_factory=dict
    )
    materialize_documentation: bool = False
    idempotency_key: str | None = None

    @field_validator("project_name", "workspace_root")
    @classmethod
    def validate_required_strings(cls, value: str, info: Any) -> str:
        return str(scrub_secrets(_non_blank(value, info.field_name)))


# ── Artifact Lineage & Failure Classification Contracts ──────────────


class ArtifactLineageEntry(BaseModel):
    """Immutable provenance node tracing an artifact back to stage and inputs."""

    model_config = ConfigDict(extra="forbid")

    artifact_id: str
    version: int = Field(ge=1)
    artifact_type: str
    producer_agent_id: str
    workflow_id: str
    stage_id: str
    work_item_id: str | None = None
    input_artifact_refs: list[ArtifactReference] = Field(default_factory=list)
    approval_status: str
    validation_status: str
    supersedes_artifact_id: str | None = None
    content_hash: str


class WorkflowLineageReport(BaseModel):
    """Complete lineage graph queryable through the canonical parent workflow ID."""

    model_config = ConfigDict(extra="forbid")

    workflow_id: str
    project_id: str
    workflow_definition_id: str
    child_workflow_ids: list[str] = Field(default_factory=list)
    artifacts: list[ArtifactLineageEntry] = Field(default_factory=list)
    lineage_valid: bool = True
    lineage_issues: list[str] = Field(default_factory=list)
    generated_at: datetime = Field(default_factory=utc_now)


class FailureCategory(enum.StrEnum):
    """Deterministic top-level Phase 7 SDLC failure classification categories."""

    AGENT_FAILURE = "agent_failure"
    WORKFLOW_FAILURE = "workflow_failure"
    DEVELOPMENT_FAILURE = "development_failure"
    QUALITY_FAILURE = "quality_failure"
    ENVIRONMENT_FAILURE = "environment_failure"


class ClassifiedFailure(BaseModel):
    """Structured diagnostic classification guiding automated vs human recovery."""

    model_config = ConfigDict(extra="forbid")

    category: FailureCategory
    subcategory: str
    summary: str
    recoverable: bool
    requires_human_attention: bool
    should_invoke_llm_debugger: bool
    recommended_action: str
    stage_id: str | None = None


class FullDeliveryStatus(enum.StrEnum):
    """Honest overall SDLC completion status emitted on FinalDeliveryReport."""

    COMPLETED = "COMPLETED"
    COMPLETED_WITH_LIMITATIONS = "COMPLETED_WITH_LIMITATIONS"
    BLOCKED = "BLOCKED"
    REQUIRES_HUMAN_ATTENTION = "REQUIRES_HUMAN_ATTENTION"
    FAILED = "FAILED"


class FullSDLCFinalReport(BaseModel):
    """Canonical end-to-end delivery record aggregating Phases 4, 5, 6 & lineage."""

    model_config = ConfigDict(extra="forbid")

    contract_version: str = FULL_SDLC_CONTRACT_VERSION
    final_report_id: str = Field(default_factory=lambda: f"sdlc-deliv-{uuid.uuid4().hex[:10]}")
    project_id: str
    workflow_id: str
    workflow_definition_id: str = FULL_SDLC_WORKFLOW_ID
    final_status: FullDeliveryStatus
    requirements_version: int = Field(ge=1)
    architecture_version: int = Field(ge=1)
    engineering_plan_version: int = Field(ge=1)
    development_summary: DevelopmentExecutionSummary | None = None
    completed_task_ids: list[str] = Field(default_factory=list)
    failed_or_deferred_task_ids: list[str] = Field(default_factory=list)
    quality_delivery_report: FinalDeliveryReport
    human_approval_history: list[dict[str, Any]] = Field(default_factory=list)
    artifact_lineage: list[ArtifactLineageEntry] = Field(default_factory=list)
    execution_metrics: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)


__all__ = [
    "FULL_SDLC_CONTRACT_VERSION",
    "FULL_SDLC_WORKFLOW_ID",
    "FULL_SDLC_WORKFLOW_NAME",
    "STAGE_CODE_REVIEW",
    "STAGE_CONDITIONAL_DEBUGGING",
    "STAGE_DOCUMENTATION",
    "STAGE_DOCUMENTATION_APPROVAL",
    "STAGE_ENGINEERING_PLANNING",
    "STAGE_FINAL_DELIVERY",
    "STAGE_IMPLEMENTATION",
    "STAGE_PROJECT_INIT",
    "STAGE_QA_TESTING",
    "STAGE_REMEDIATION",
    "STAGE_REQUIREMENTS_ANALYSIS",
    "STAGE_RE_REVIEW_RETEST",
    "STAGE_SOLUTION_ARCHITECTURE",
    "ArtifactLineageEntry",
    "ClassifiedFailure",
    "FailureCategory",
    "FullDeliveryStatus",
    "FullSDLCFinalReport",
    "FullSDLCProjectInput",
    "FullSDLCWorkflowDefinition",
    "SDLCStageSpec",
    "WorkflowLineageReport",
    "build_full_sdlc_workflow_definition",
]
