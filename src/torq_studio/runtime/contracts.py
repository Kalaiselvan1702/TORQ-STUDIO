"""Validated Pydantic contracts for TORQ STUDIO agent runtime execution."""

from __future__ import annotations

import enum
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from torq_code.errors import PathTraversalError
from torq_code.ui.session_store import scrub_secrets
from torq_code.workspace import validate_safe_identifier
from torq_studio.runtime.budget import ExecutionBudget
from torq_studio.runtime.permissions import ToolPermissionProfile

_AGENT_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,63}$")

_EMBEDDED_SECRET_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"gsk_[0-9A-Za-z]{20,}"),
    re.compile(r"sk-ant-[0-9A-Za-z\-_]{16,}"),
    re.compile(r"sk-[0-9A-Za-z]{20,}"),
    re.compile(r"(?:ghp|gho|ghu|ghs)_[0-9A-Za-z]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
)


def _utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def _safe_id(value: str, field_name: str) -> str:
    try:
        return validate_safe_identifier(value, field_name)
    except PathTraversalError as exc:
        raise ValueError(str(exc)) from exc


def _validate_no_secrets(text: str, field_name: str) -> str:
    for pattern in _EMBEDDED_SECRET_PATTERNS:
        if pattern.search(text):
            raise ValueError(f"Field '{field_name}' must not contain embedded secrets or keys.")
    return text


def _validate_non_blank(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"Field '{field_name}' cannot be blank.")
    return cleaned


def _validate_schema_spec(value: Any, field_name: str) -> dict[str, Any]:
    """Normalize a schema supplied as a Pydantic BaseModel subclass or JSON Schema dict."""
    if isinstance(value, type) and issubclass(value, BaseModel):
        return value.model_json_schema()
    if isinstance(value, dict):
        schema_type = value.get("type")
        if schema_type is not None and not isinstance(schema_type, str):
            raise ValueError(f"Field '{field_name}' JSON schema 'type' must be a string.")
        return dict(value)
    raise ValueError(
        f"Field '{field_name}' must be a Pydantic BaseModel subclass or JSON Schema dict."
    )


class AgentStatus(enum.StrEnum):
    """Terminal or active status of an agent execution."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    VALIDATION_FAILED = "validation_failed"
    MODEL_FAILED = "model_failed"
    AUTHORIZATION_FAILED = "authorization_failed"
    TIMED_OUT = "timed_out"
    BUDGET_EXHAUSTED = "budget_exhausted"
    CANCELLED = "cancelled"


class ValidationStatus(enum.StrEnum):
    """Structured output validation status."""

    NOT_RUN = "not_run"
    VALID = "valid"
    REPAIRED = "repaired"
    INVALID = "invalid"


class ModelPreference(BaseModel):
    """Configurable model routing preference for an agent definition."""

    model_config = ConfigDict(frozen=True)

    preferred_model: str | None = None
    preferred_provider: str | None = None
    fallback_order: tuple[str, ...] = ()
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    thinking_level: str | None = None
    require_local_only: bool = False
    allow_cloud_inference: bool | None = None
    allow_cloud_code_context: bool | None = None


class AgentContextItem(BaseModel):
    """A single provenance-tracked input context item supplied to an agent."""

    model_config = ConfigDict(frozen=True)

    item_id: str = Field(default_factory=lambda: f"ctx-{uuid.uuid4().hex[:8]}")
    source_type: str = Field(min_length=1)
    source_ref: str = Field(min_length=1)
    title: str = Field(min_length=1)
    content: str
    contains_code: bool = False
    metadata: dict[str, str] = Field(default_factory=dict)

    @field_validator("item_id")
    @classmethod
    def validate_item_id(cls, value: str) -> str:
        return _safe_id(value, "item_id")


class AgentContext(BaseModel):
    """Bounded, provenance-tracked context assembled by ``AgentContextBuilder``."""

    execution_id: str
    agent_id: str
    system_instructions: str
    input_payload: dict[str, Any] = Field(default_factory=dict)
    items: list[AgentContextItem] = Field(default_factory=list)
    total_chars: int = Field(default=0, ge=0)
    truncated_items: int = Field(default=0, ge=0)
    filtered_secret_sources: list[str] = Field(default_factory=list)
    contains_code_context: bool = False
    created_at: datetime = Field(default_factory=_utc_now)


class AgentErrorDetail(BaseModel):
    """Structured, secret-free error detail recorded on an execution result."""

    model_config = ConfigDict(frozen=True)

    code: str
    message: str
    retryable: bool = False
    source: str = "runtime"

    @field_validator("message")
    @classmethod
    def scrub_message(cls, value: str) -> str:
        return str(scrub_secrets(value))


class ValidationResult(BaseModel):
    """Outcome of validating agent output against its declared output schema."""

    status: ValidationStatus
    valid: bool
    parsed_data: dict[str, Any] | None = None
    errors: list[str] = Field(default_factory=list)
    repair_attempted: bool = False
    repair_feedback: str | None = None


class AgentDefinition(BaseModel):
    """Immutable identity, schema contracts, permissions, and limits for an agent."""

    model_config = ConfigDict(frozen=True)

    agent_id: str
    name: str
    description: str
    role: str
    version: str = "1.0.0"
    system_instructions: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    permission_profile: ToolPermissionProfile = Field(default_factory=ToolPermissionProfile)
    model_preferences: ModelPreference = Field(default_factory=ModelPreference)
    execution_budget: ExecutionBudget = Field(default_factory=ExecutionBudget)
    enabled: bool = True

    @field_validator("agent_id")
    @classmethod
    def validate_agent_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not _AGENT_ID_PATTERN.match(cleaned):
            raise ValueError(
                "agent_id must be 2-64 characters matching ^[a-zA-Z0-9][a-zA-Z0-9._-]{1,63}$."
            )
        return _safe_id(cleaned, "agent_id")

    @field_validator("name", "description", "role", "version", "system_instructions")
    @classmethod
    def validate_text_fields(cls, value: str, info: Any) -> str:
        cleaned = _validate_non_blank(value, info.field_name)
        return _validate_no_secrets(cleaned, info.field_name)

    @field_validator("input_schema", "output_schema", mode="before")
    @classmethod
    def normalize_schemas(cls, value: Any, info: Any) -> dict[str, Any]:
        return _validate_schema_spec(value, info.field_name)

    def to_safe_metadata(self) -> dict[str, Any]:
        """Return safe, JSON-serializable metadata for registry/UI inspection."""
        caps = [cat.value for cat in self.permission_profile.allowed_categories]
        access_mode = "Read-only" if self.permission_profile.read_only else "Scoped read/write"
        summary = f"{access_mode} ({self.permission_profile.profile_name})"
        if caps:
            summary += f" · {', '.join(caps)}"
        return {
            "agent_id": self.agent_id,
            "name": self.name,
            "description": self.description,
            "role": self.role,
            "version": self.version,
            "enabled": self.enabled,
            "permission_summary": summary,
            "permission_profile": {
                "profile_name": self.permission_profile.profile_name,
                "read_only": self.permission_profile.read_only,
                "allowed_categories": caps,
                "allowed_tools": list(self.permission_profile.allowed_tools),
                "denied_tools": list(self.permission_profile.denied_tools),
                "allow_validation_tools": self.permission_profile.allow_validation_tools,
            },
            "model_preferences": self.model_preferences.model_dump(mode="json"),
            "execution_budget": self.execution_budget.model_dump(mode="json"),
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
        }


class AgentInvocation(BaseModel):
    """Single validated execution request dispatched to a ``BaseAgent``."""

    execution_id: str = Field(default_factory=lambda: f"exec-{uuid.uuid4().hex[:12]}")
    agent_id: str
    workspace_root: str | None = None
    project_id: str | None = None
    workflow_id: str | None = None
    task_id: str | None = None
    correlation_id: str | None = None
    input_payload: dict[str, Any] = Field(default_factory=dict)
    context_items: list[AgentContextItem] = Field(default_factory=list)
    requested_model: str | None = None
    requested_provider: str | None = None
    created_at: datetime = Field(default_factory=_utc_now)

    @field_validator("execution_id", "agent_id")
    @classmethod
    def validate_required_ids(cls, value: str, info: Any) -> str:
        return _safe_id(value, info.field_name)

    @field_validator("project_id", "workflow_id", "task_id", "correlation_id")
    @classmethod
    def validate_optional_ids(cls, value: str | None, info: Any) -> str | None:
        if value is None:
            return None
        return _safe_id(value, info.field_name)


class AgentExecutionEvent(BaseModel):
    """Structured execution lifecycle event emitted by the Studio runtime."""

    model_config = ConfigDict(frozen=True)

    event_id: str = Field(default_factory=lambda: f"evt-{uuid.uuid4().hex[:10]}")
    execution_id: str
    agent_id: str
    event_type: str
    workflow_id: str | None = None
    task_id: str | None = None
    correlation_id: str | None = None
    message: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=_utc_now)


class AgentExecutionResult(BaseModel):
    """Structured result returned after an agent execution terminates."""

    execution_id: str
    agent_id: str
    status: AgentStatus
    output: str | None = None
    validated_output: dict[str, Any] | None = None
    started_at: datetime
    completed_at: datetime
    duration_ms: float | None = Field(default=None, ge=0.0)
    requested_provider: str | None = None
    requested_model: str | None = None
    actual_provider: str | None = None
    actual_model: str | None = None
    fallback_used: bool = False
    fallback_reason: str | None = None
    iterations_used: int = Field(default=0, ge=0)
    tool_calls_used: int = Field(default=0, ge=0)
    errors: list[AgentErrorDetail] = Field(default_factory=list)
    validation_status: ValidationStatus = ValidationStatus.NOT_RUN
    attempt_id: str | None = None
    attempt_order: int = Field(default=1, ge=1)
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    timeout_stage: str | None = None
    error_category: str | None = None
    http_status: int | None = None
    retry_count: int = Field(default=0, ge=0)
    rate_limit: dict[str, Any] | None = None
    failover_history: list[dict[str, Any]] = Field(default_factory=list)
    timing_breakdown: dict[str, float] = Field(default_factory=dict)
    budget_summary: dict[str, int] = Field(default_factory=dict)


__all__ = [
    "AgentContext",
    "AgentContextItem",
    "AgentDefinition",
    "AgentErrorDetail",
    "AgentExecutionEvent",
    "AgentExecutionResult",
    "AgentInvocation",
    "AgentStatus",
    "ModelPreference",
    "ValidationResult",
    "ValidationStatus",
]
