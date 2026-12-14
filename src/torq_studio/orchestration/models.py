"""Validated Pydantic domain models for TORQ STUDIO workflow orchestration."""

from __future__ import annotations

import enum
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from torq_code.errors import PathTraversalError
from torq_code.ui.session_store import scrub_secrets
from torq_code.workspace import is_symlink_or_junction, validate_safe_identifier


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def _safe_id(value: str, field_name: str) -> str:
    try:
        return validate_safe_identifier(value, field_name)
    except PathTraversalError as exc:
        raise ValueError(str(exc)) from exc


def _scrub_metadata(value: dict[str, Any]) -> dict[str, Any]:
    cleaned = scrub_secrets(value)
    return cleaned if isinstance(cleaned, dict) else {}


class ProjectStatus(enum.StrEnum):
    """Lifecycle status of a Studio project."""

    ACTIVE = "active"
    ARCHIVED = "archived"


class WorkflowStatus(enum.StrEnum):
    """Workflow run lifecycle states."""

    CREATED = "created"
    READY = "ready"
    RUNNING = "running"
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    PAUSED = "paused"
    RECOVERY_REQUIRED = "recovery_required"
    FAILED = "failed"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


class StageStatus(enum.StrEnum):
    """Workflow stage lifecycle states."""

    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    PAUSED = "paused"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"


class WorkItemStatus(enum.StrEnum):
    """Work-item execution states."""

    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"


class ApprovalStatus(enum.StrEnum):
    """Human approval gate decision states."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CHANGES_REQUESTED = "changes_requested"
    CANCELLED = "cancelled"


class ApprovalType(enum.StrEnum):
    """Categories of human approval gates."""

    STAGE_GATE = "stage_gate"
    ARTIFACT_REVIEW = "artifact_review"
    DELIVERY = "delivery"


class Project(BaseModel):
    """Independent software project managed by TORQ STUDIO."""

    project_id: str = Field(default_factory=lambda: f"proj-{uuid.uuid4().hex[:10]}")
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    workspace_root: str
    repository_path: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    status: ProjectStatus = ProjectStatus.ACTIVE
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("project_id")
    @classmethod
    def validate_project_id(cls, value: str) -> str:
        return _safe_id(value, "project_id")

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Project name cannot be blank.")
        return cleaned

    @field_validator("metadata")
    @classmethod
    def sanitize_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _scrub_metadata(value)

    @model_validator(mode="after")
    def validate_paths(self) -> Project:
        """Ensure workspace_root is valid and repository_path stays within workspace_root."""
        if "\x00" in self.workspace_root:
            raise ValueError("workspace_root cannot contain null bytes.")
        ws = Path(self.workspace_root).expanduser().resolve()
        if is_symlink_or_junction(ws):
            raise ValueError(f"workspace_root cannot be a symlink or junction: {ws}")
        self.workspace_root = str(ws)

        if self.repository_path is not None:
            if "\x00" in self.repository_path:
                raise ValueError("repository_path cannot contain null bytes.")
            raw_repo = Path(self.repository_path).expanduser()
            repo = raw_repo.resolve() if raw_repo.is_absolute() else (ws / raw_repo).resolve()
            if is_symlink_or_junction(repo):
                raise ValueError(f"repository_path cannot be a symlink or junction: {repo}")
            try:
                repo.relative_to(ws)
            except ValueError as exc:
                raise ValueError(
                    f"repository_path '{repo}' escapes permitted workspace_root '{ws}'."
                ) from exc
            self.repository_path = str(repo)
        else:
            self.repository_path = str(ws)

        return self


class StageDefinition(BaseModel):
    """Blueprint for a stage inside a reusable ``WorkflowDefinition``."""

    stage_id: str
    name: str = Field(min_length=1)
    description: str = ""
    sequence: int = Field(ge=0)
    assigned_agent_id: str | None = None
    depends_on: list[str] = Field(default_factory=list)
    requires_approval: bool = False

    @field_validator("stage_id")
    @classmethod
    def validate_stage_id(cls, value: str) -> str:
        return _safe_id(value, "stage_id")

    @field_validator("assigned_agent_id")
    @classmethod
    def validate_agent_id(cls, value: str | None) -> str | None:
        return _safe_id(value, "assigned_agent_id") if value is not None else None

    @field_validator("depends_on")
    @classmethod
    def validate_depends_on(cls, values: list[str]) -> list[str]:
        return [_safe_id(v, "depends_on") for v in values]


class WorkflowDefinition(BaseModel):
    """Reusable declarative workflow template specifying stages and dependencies."""

    workflow_definition_id: str = Field(default_factory=lambda: f"wfdef-{uuid.uuid4().hex[:10]}")
    name: str = Field(min_length=1)
    description: str = ""
    version: str = "1.0.0"
    stages: list[StageDefinition] = Field(min_length=1)
    created_at: datetime = Field(default_factory=utc_now)
    enabled: bool = True

    @field_validator("workflow_definition_id")
    @classmethod
    def validate_def_id(cls, value: str) -> str:
        return _safe_id(value, "workflow_definition_id")

    @model_validator(mode="after")
    def validate_stages(self) -> WorkflowDefinition:
        seen: set[str] = set()
        for stage in self.stages:
            if stage.stage_id in seen:
                raise ValueError(f"Duplicate stage_id '{stage.stage_id}' in WorkflowDefinition.")
            seen.add(stage.stage_id)
        for stage in self.stages:
            for dep in stage.depends_on:
                if dep == stage.stage_id:
                    raise ValueError(f"Stage '{stage.stage_id}' cannot depend on itself.")
                if dep not in seen:
                    raise ValueError(
                        f"Stage '{stage.stage_id}' depends on unknown stage '{dep}'."
                    )
        return self


class WorkflowRun(BaseModel):
    """Single persisted execution of a workflow."""

    workflow_id: str = Field(default_factory=lambda: f"wf-{uuid.uuid4().hex[:10]}")
    project_id: str
    workflow_definition_id: str
    status: WorkflowStatus = WorkflowStatus.CREATED
    current_stage_id: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    paused_at: datetime | None = None
    cancelled_at: datetime | None = None
    failure_reason: str | None = None
    version: int = Field(default=1, ge=1)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("workflow_id", "project_id", "workflow_definition_id")
    @classmethod
    def validate_ids(cls, value: str, info: Any) -> str:
        return _safe_id(value, info.field_name)

    @field_validator("current_stage_id")
    @classmethod
    def validate_current_stage(cls, value: str | None) -> str | None:
        return _safe_id(value, "current_stage_id") if value is not None else None

    @field_validator("metadata")
    @classmethod
    def sanitize_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _scrub_metadata(value)


class WorkflowStage(BaseModel):
    """Concrete stage instance belonging to a ``WorkflowRun``."""

    stage_id: str
    workflow_id: str
    name: str = Field(min_length=1)
    description: str = ""
    sequence: int = Field(ge=0)
    status: StageStatus = StageStatus.PENDING
    assigned_agent_id: str | None = None
    depends_on: list[str] = Field(default_factory=list)
    input_artifact_ids: list[str] = Field(default_factory=list)
    output_artifact_ids: list[str] = Field(default_factory=list)
    requires_approval: bool = False
    retry_count: int = Field(default=0, ge=0)
    manual_retry_count: int = Field(default=0, ge=0)
    created_at: datetime = Field(default_factory=utc_now)
    started_at: datetime | None = None
    completed_at: datetime | None = None

    @field_validator("stage_id", "workflow_id")
    @classmethod
    def validate_ids(cls, value: str, info: Any) -> str:
        return _safe_id(value, info.field_name)

    @field_validator("assigned_agent_id")
    @classmethod
    def validate_agent(cls, value: str | None) -> str | None:
        return _safe_id(value, "assigned_agent_id") if value is not None else None


class WorkItem(BaseModel):
    """Actionable engineering unit of work inside a ``WorkflowStage``."""

    work_item_id: str = Field(default_factory=lambda: f"wi-{uuid.uuid4().hex[:10]}")
    workflow_id: str
    stage_id: str
    title: str = Field(min_length=1)
    description: str = ""
    status: WorkItemStatus = WorkItemStatus.PENDING
    assigned_agent_id: str
    dependencies: list[str] = Field(default_factory=list)
    target_files: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    priority: int = Field(default=0, ge=-100, le=100)
    retry_count: int = Field(default=0, ge=0)
    execution_id: str | None = None
    input_payload: dict[str, Any] = Field(default_factory=dict)
    artifact_type: str = "stage_output"
    created_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None

    @field_validator("work_item_id", "workflow_id", "stage_id", "assigned_agent_id")
    @classmethod
    def validate_ids(cls, value: str, info: Any) -> str:
        return _safe_id(value, info.field_name)

    @field_validator("dependencies")
    @classmethod
    def validate_deps(cls, values: list[str]) -> list[str]:
        return [_safe_id(v, "dependencies") for v in values]

    @field_validator("execution_id")
    @classmethod
    def validate_exec_id(cls, value: str | None) -> str | None:
        return _safe_id(value, "execution_id") if value is not None else None

    @field_validator("input_payload")
    @classmethod
    def sanitize_payload(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _scrub_metadata(value)


class ApprovalRequest(BaseModel):
    """Auditable human approval gate bound to a workflow, stage, and artifact version."""

    approval_id: str = Field(default_factory=lambda: f"apr-{uuid.uuid4().hex[:10]}")
    workflow_id: str
    stage_id: str
    artifact_id: str | None = None
    artifact_version: int | None = Field(default=None, ge=1)
    approval_type: ApprovalType = ApprovalType.STAGE_GATE
    status: ApprovalStatus = ApprovalStatus.PENDING
    requested_at: datetime = Field(default_factory=utc_now)
    resolved_at: datetime | None = None
    resolved_by: str | None = None
    feedback: str | None = None
    version: int = Field(default=1, ge=1)

    @field_validator("approval_id", "workflow_id", "stage_id")
    @classmethod
    def validate_ids(cls, value: str, info: Any) -> str:
        return _safe_id(value, info.field_name)

    @field_validator("artifact_id")
    @classmethod
    def validate_artifact_id(cls, value: str | None) -> str | None:
        return _safe_id(value, "artifact_id") if value is not None else None


class WorkflowEvent(BaseModel):
    """Immutable audit event persisted for workflow state changes and actions."""

    model_config = ConfigDict(frozen=True)

    event_id: str = Field(default_factory=lambda: f"wfevt-{uuid.uuid4().hex[:10]}")
    workflow_id: str
    project_id: str | None = None
    stage_id: str | None = None
    work_item_id: str | None = None
    event_type: str = Field(min_length=1)
    actor_type: str = Field(min_length=1)
    actor_id: str = Field(min_length=1)
    timestamp: datetime = Field(default_factory=utc_now)
    safe_metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("safe_metadata")
    @classmethod
    def sanitize_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _scrub_metadata(value)


__all__ = [
    "ApprovalRequest",
    "ApprovalStatus",
    "ApprovalType",
    "Project",
    "ProjectStatus",
    "StageDefinition",
    "StageStatus",
    "WorkItem",
    "WorkItemStatus",
    "WorkflowDefinition",
    "WorkflowEvent",
    "WorkflowRun",
    "WorkflowStage",
    "WorkflowStatus",
    "utc_now",
]
