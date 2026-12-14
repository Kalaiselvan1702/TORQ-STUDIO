"""Versioned contracts for Phase 5 Developer Agent and safe workspace execution."""

from __future__ import annotations

import enum
import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from torq_code.ui.session_store import scrub_secrets

DEVELOPMENT_CONTRACT_VERSION = "1.0.0"
DEVELOPER_AGENT_ID = "developer_agent"
DEFAULT_MAX_COMMAND_TIMEOUT_SECONDS = 120
MAX_EXTENDED_COMMAND_TIMEOUT_SECONDS = 300


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def compute_sha256_text(content: str) -> str:
    """Compute canonical UTF-8 SHA-256 hex digest."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _non_blank(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"Field '{field_name}' cannot be blank.")
    return cleaned


class FileOperation(enum.StrEnum):
    """Supported workspace mutation operations."""

    CREATE = "CREATE"
    UPDATE = "UPDATE"
    DELETE = "DELETE"
    RENAME = "RENAME"


class ExecutionOutcomeStatus(enum.StrEnum):
    """Explicit result statuses for Developer Execution Reports."""

    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    PARTIALLY_SUCCEEDED = "PARTIALLY_SUCCEEDED"
    CANCELLED = "CANCELLED"
    REQUIRES_ATTENTION = "REQUIRES_ATTENTION"


class StructuredCommandRequest(BaseModel):
    """Argv-only structured command request for sandbox validation."""

    model_config = ConfigDict(extra="forbid")

    command_id: str = Field(default_factory=lambda: f"cmd-{uuid.uuid4().hex[:10]}")
    executable: str
    arguments: list[str] = Field(default_factory=list)
    working_directory: str = "."
    timeout_seconds: int = Field(
        default=60,
        json_schema_extra={
            "minimum": 1,
            "maximum": DEFAULT_MAX_COMMAND_TIMEOUT_SECONDS,
            "description": (
                f"Sandboxed execution timeout in seconds (1-{DEFAULT_MAX_COMMAND_TIMEOUT_SECONDS}s "
                "default CommandPolicy limit; split long operations into bounded commands <= "
                f"{DEFAULT_MAX_COMMAND_TIMEOUT_SECONDS}s)."
            ),
        },
    )
    purpose: str
    related_task_id: str

    @field_validator("timeout_seconds")
    @classmethod
    def validate_timeout_bounds(cls, value: int) -> int:
        if value < 1 or value > MAX_EXTENDED_COMMAND_TIMEOUT_SECONDS:
            raise ValueError(
                f"timeout_seconds must be between 1 and {MAX_EXTENDED_COMMAND_TIMEOUT_SECONDS}s "
                f"(standard CommandPolicy limit is {DEFAULT_MAX_COMMAND_TIMEOUT_SECONDS}s)."
            )
        return value

    @field_validator("command_id", "executable", "working_directory", "purpose", "related_task_id")
    @classmethod
    def validate_non_blank(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class CommandExecutionResult(BaseModel):
    """Bounded, secret-scrubbed result of a sandboxed command invocation."""

    model_config = ConfigDict(extra="forbid")

    command_id: str
    executable: str
    sanitized_arguments: list[str] = Field(default_factory=list)
    working_directory: str = "."
    exit_code: int | None = None
    started_at: datetime
    completed_at: datetime
    duration_ms: float = Field(ge=0.0)
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    oom_killed: bool = False
    truncated: bool = False
    sandbox_id: str | None = None
    related_task_id: str
    validation_passed: bool

    @field_validator("stdout", "stderr")
    @classmethod
    def scrub_streams(cls, value: str) -> str:
        return str(scrub_secrets(value))[:32_768]


class ProposedFileChange(BaseModel):
    """Structured file modification proposal emitted by DeveloperAgent."""

    model_config = ConfigDict(extra="forbid")

    relative_path: str
    operation: FileOperation
    expected_original_sha256: str | None = None
    new_content: str | None = None
    unified_diff: str | None = None
    new_relative_path: str | None = None
    content_sha256: str | None = None
    reason: str
    related_task_id: str
    related_requirement_ids: list[str] = Field(min_length=1)

    @field_validator("relative_path", "reason", "related_task_id")
    @classmethod
    def validate_required_text(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)

    @model_validator(mode="after")
    def validate_operation_payload(self) -> ProposedFileChange:
        if "\x00" in self.relative_path:
            raise ValueError("relative_path cannot contain null bytes.")
        if self.operation in {FileOperation.CREATE, FileOperation.UPDATE}:
            if self.new_content is None and not self.unified_diff:
                raise ValueError(
                    f"Operation '{self.operation.value}' on '{self.relative_path}' "
                    "requires new_content or unified_diff."
                )
            if self.new_content is not None and self.unified_diff is not None:
                raise ValueError(
                    f"Operation '{self.operation.value}' on '{self.relative_path}' "
                    "cannot supply both new_content and unified_diff."
                )
            if self.operation == FileOperation.UPDATE and not self.expected_original_sha256:
                raise ValueError(
                    f"UPDATE operation on '{self.relative_path}' must provide "
                    "expected_original_sha256."
                )
            if self.new_content is not None and self.content_sha256 is not None:
                actual = compute_sha256_text(self.new_content)
                if actual != self.content_sha256.lower():
                    raise ValueError(
                        f"content_sha256 mismatch for '{self.relative_path}': "
                        f"declared {self.content_sha256}, computed {actual}."
                    )
        elif self.operation == FileOperation.DELETE:
            if not self.expected_original_sha256:
                raise ValueError(
                    f"DELETE operation on '{self.relative_path}' must provide "
                    "expected_original_sha256."
                )
        elif self.operation == FileOperation.RENAME and (
            not self.new_relative_path or not self.new_relative_path.strip()
        ):
            raise ValueError(
                f"RENAME operation on '{self.relative_path}' must provide new_relative_path."
            )
        return self


class CodeChangeSet(BaseModel):
    """Auditable collection of validated changes tied to an approved task execution."""

    model_config = ConfigDict(extra="forbid")

    changeset_id: str = Field(default_factory=lambda: f"chg-{uuid.uuid4().hex[:10]}")
    schema_version: str = Field(default=DEVELOPMENT_CONTRACT_VERSION)
    project_id: str
    workflow_id: str
    work_item_id: str
    execution_id: str
    engineering_plan_version: int = Field(ge=1)
    task_id: str
    changes: list[ProposedFileChange] = Field(default_factory=list)
    total_files: int = Field(ge=0)
    created_at: datetime = Field(default_factory=utc_now)
    validation_status: Literal["pending", "valid", "applied", "rejected", "rolled_back"] = "pending"

    @model_validator(mode="after")
    def check_total_files(self) -> CodeChangeSet:
        if self.total_files != len(self.changes):
            raise ValueError(
                f"total_files ({self.total_files}) does not match "
                f"len(changes) ({len(self.changes)})."
            )
        return self


class FileChangeRecord(BaseModel):
    """Per-file immutable audit record of applied or attempted changes."""

    model_config = ConfigDict(extra="forbid")

    relative_path: str
    operation: FileOperation
    previous_sha256: str | None = None
    new_sha256: str | None = None
    snapshot_id: str | None = None
    application_status: Literal["applied", "rolled_back", "failed", "rejected"]
    validation_status: str
    related_task_id: str
    related_requirement_ids: list[str] = Field(default_factory=list)


class TaskSnapshotRecord(BaseModel):
    """Metadata record describing a task-scoped pre-change snapshot."""

    model_config = ConfigDict(extra="forbid")

    snapshot_id: str
    project_id: str
    workflow_id: str
    task_id: str
    execution_id: str
    workspace_root: str
    baseline_file_hashes: dict[str, str] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)
    status: Literal["active", "committed", "rolled_back", "discarded"] = "active"


class RollbackAuditRecord(BaseModel):
    """Persisted audit record generated on every task rollback attempt."""

    model_config = ConfigDict(extra="forbid")

    rollback_id: str = Field(default_factory=lambda: f"rbk-{uuid.uuid4().hex[:10]}")
    snapshot_id: str
    workflow_id: str
    task_id: str
    execution_id: str
    actor_type: str
    actor_id: str
    reason: str
    restored_files: list[str] = Field(default_factory=list)
    removed_created_files: list[str] = Field(default_factory=list)
    conflict_files: list[str] = Field(default_factory=list)
    succeeded: bool
    created_at: datetime = Field(default_factory=utc_now)


class DeveloperChangeProposal(BaseModel):
    """Structured LLM output contract for ``developer_agent``."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(default=DEVELOPMENT_CONTRACT_VERSION)
    task_id: str
    implementation_summary: str
    no_changes_needed: bool = False
    no_changes_reason: str | None = None
    proposed_changes: list[ProposedFileChange] = Field(default_factory=list)
    requested_validation_commands: list[StructuredCommandRequest] = Field(default_factory=list)
    acceptance_criteria_notes: dict[str, str] = Field(default_factory=dict)
    known_limitations: list[str] = Field(default_factory=list)
    requires_human_attention: bool = False
    attention_reason: str | None = None

    @field_validator("task_id", "implementation_summary")
    @classmethod
    def validate_required(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)

    @model_validator(mode="after")
    def validate_proposal_consistency(self) -> DeveloperChangeProposal:
        if self.no_changes_needed:
            if self.proposed_changes:
                raise ValueError("proposed_changes must be empty when no_changes_needed=True.")
            if not self.no_changes_reason or not self.no_changes_reason.strip():
                raise ValueError("no_changes_reason is required when no_changes_needed=True.")
        elif not self.proposed_changes and not self.requires_human_attention:
            raise ValueError(
                "Proposal must supply proposed_changes unless no_changes_needed=True "
                "or requires_human_attention=True."
            )
        if (
            self.requires_human_attention
            and (not self.attention_reason or not self.attention_reason.strip())
        ):
            raise ValueError(
                "attention_reason is required when requires_human_attention=True."
            )
        for ch in self.proposed_changes:
            if ch.related_task_id != self.task_id:
                raise ValueError(
                    f"Proposed change on '{ch.relative_path}' targets '{ch.related_task_id}', "
                    f"expected '{self.task_id}'."
                )
        for cmd in self.requested_validation_commands:
            if cmd.related_task_id != self.task_id:
                raise ValueError(
                    f"Validation command '{cmd.executable}' targets '{cmd.related_task_id}', "
                    f"expected '{self.task_id}'."
                )
        return self


class DeveloperTaskInput(BaseModel):
    """Validated input contract authorizing a single task execution by DeveloperAgent."""

    model_config = ConfigDict(extra="ignore")

    schema_version: str = Field(default=DEVELOPMENT_CONTRACT_VERSION)
    project_id: str
    workflow_id: str
    stage_id: str
    work_item_id: str
    execution_id: str
    engineering_plan_artifact_id: str
    engineering_plan_version: int = Field(ge=1)
    task_id: str
    task_description: str
    technical_instructions: str
    acceptance_criteria: list[str] = Field(min_length=1)
    dependencies: list[str] = Field(default_factory=list)
    related_requirement_ids: list[str] = Field(min_length=1)
    related_component_ids: list[str] = Field(min_length=1)
    expected_inputs: list[str] = Field(default_factory=list)
    expected_outputs: list[str] = Field(min_length=1)
    target_files: list[str] = Field(default_factory=list)
    allowed_workspace_roots: list[str] = Field(min_length=1)
    validation_commands: list[StructuredCommandRequest] = Field(default_factory=list)
    execution_budget: dict[str, Any] = Field(default_factory=dict)
    context_artifact_ids: list[str] = Field(default_factory=list)
    correction_feedback: str | None = None
    previous_validation_errors: list[str] = Field(default_factory=list)

    @field_validator(
        "project_id",
        "workflow_id",
        "stage_id",
        "work_item_id",
        "execution_id",
        "engineering_plan_artifact_id",
        "task_id",
        "task_description",
        "technical_instructions",
    )
    @classmethod
    def validate_required_strings(cls, value: str, info: Any) -> str:
        return _non_blank(value, info.field_name)


class DeveloperExecutionReport(BaseModel):
    """Versioned execution report persisted for each completed/failed developer task."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(default=DEVELOPMENT_CONTRACT_VERSION)
    report_id: str = Field(default_factory=lambda: f"devrpt-{uuid.uuid4().hex[:10]}")
    project_id: str
    workflow_id: str
    task_id: str
    execution_id: str
    agent_id: str = DEVELOPER_AGENT_ID
    agent_version: str = DEVELOPMENT_CONTRACT_VERSION
    status: ExecutionOutcomeStatus
    implementation_summary: str
    changeset_artifact_id: str | None = None
    changed_files: list[str] = Field(default_factory=list)
    created_files: list[str] = Field(default_factory=list)
    modified_files: list[str] = Field(default_factory=list)
    deleted_files: list[str] = Field(default_factory=list)
    commands_executed: list[CommandExecutionResult] = Field(default_factory=list)
    validation_results: dict[str, Any] = Field(default_factory=dict)
    acceptance_criteria_results: dict[str, bool] = Field(default_factory=dict)
    execution_duration: float = Field(ge=0.0)
    retry_count: int = Field(default=0, ge=0)
    failure_details: list[str] = Field(default_factory=list)
    known_limitations: list[str] = Field(default_factory=list)
    requires_human_attention: bool = False
    created_at: datetime = Field(default_factory=utc_now)


class DevelopmentExecutionSummary(BaseModel):
    """Workflow-level handoff summary generated for Phase 6 review & QA."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(default=DEVELOPMENT_CONTRACT_VERSION)
    summary_id: str = Field(default_factory=lambda: f"devsum-{uuid.uuid4().hex[:10]}")
    project_id: str
    workflow_id: str
    engineering_plan_artifact_id: str
    engineering_plan_version: int = Field(ge=1)
    completed_tasks: list[str] = Field(default_factory=list)
    failed_tasks: list[str] = Field(default_factory=list)
    blocked_tasks: list[str] = Field(default_factory=list)
    changed_files: list[str] = Field(default_factory=list)
    created_files: list[str] = Field(default_factory=list)
    validation_outcomes: dict[str, str] = Field(default_factory=dict)
    unresolved_issues: list[str] = Field(default_factory=list)
    deferred_work: list[str] = Field(default_factory=list)
    known_limitations: list[str] = Field(default_factory=list)
    handoff_status: Literal[
        "awaiting_phase_6_review_and_qa",
        "blocked_requires_attention",
        "failed",
    ]
    ready_for_phase_6_review: bool
    created_at: datetime = Field(default_factory=utc_now)


__all__ = [
    "DEVELOPER_AGENT_ID",
    "DEVELOPMENT_CONTRACT_VERSION",
    "CodeChangeSet",
    "CommandExecutionResult",
    "DeveloperChangeProposal",
    "DeveloperExecutionReport",
    "DeveloperTaskInput",
    "DevelopmentExecutionSummary",
    "ExecutionOutcomeStatus",
    "FileChangeRecord",
    "FileOperation",
    "ProposedFileChange",
    "RollbackAuditRecord",
    "StructuredCommandRequest",
    "TaskSnapshotRecord",
    "compute_sha256_text",
    "utc_now",
]
