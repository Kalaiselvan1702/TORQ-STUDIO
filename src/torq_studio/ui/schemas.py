"""Pydantic v2 request and response schemas for TORQ STUDIO Factory Workbench API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator

from torq_code.workspace import validate_safe_identifier


def _safe_opt_id(value: str | None, label: str) -> str | None:
    if value is None or not value.strip():
        return None
    return validate_safe_identifier(value.strip(), label)


class StudioCreateProjectWorkflowRequest(BaseModel):
    """Input payload for creating/opening a Studio project and its Full SDLC workflow."""

    project_name: str = Field(min_length=1, max_length=120)
    project_description: str = Field(min_length=5, max_length=8000)
    workspace_root: str = Field(min_length=1, max_length=512)
    repository_path: str | None = Field(default=None, max_length=512)
    user_goals: list[str] = Field(default_factory=list, max_length=25)
    target_users: list[str] = Field(default_factory=list, max_length=25)
    technical_constraints: list[str] = Field(default_factory=list, max_length=25)
    target_platform: list[str] = Field(default_factory=list, max_length=25)
    preferred_stack: list[str] = Field(default_factory=list, max_length=25)
    out_of_scope: list[str] = Field(default_factory=list, max_length=25)
    idempotency_key: str | None = Field(default=None, max_length=80)
    auto_start: bool = False
    allow_studio_repo_root: bool | None = None
    metadata: dict[str, str] = Field(default_factory=dict)

    @field_validator("idempotency_key")
    @classmethod
    def _validate_idempotency(cls, value: str | None) -> str | None:
        return _safe_opt_id(value, "idempotency_key")


class StudioWorkflowActionRequest(BaseModel):
    """Request body for start, pause, resume, or cancel operations."""

    actor_id: str = Field(default="user", min_length=1, max_length=64)
    reason: str | None = Field(default=None, max_length=500)
    wait: bool = False

    @field_validator("actor_id")
    @classmethod
    def _validate_actor(cls, value: str) -> str:
        return validate_safe_identifier(value.strip(), "actor_id")


class StudioApprovalDecisionRequest(BaseModel):
    """Decision request for approve, reject, or request-changes actions."""

    actor_id: str = Field(default="user", min_length=1, max_length=64)
    feedback: str | None = Field(default=None, max_length=2000)
    expected_artifact_id: str | None = Field(default=None, max_length=80)
    expected_artifact_version: int | None = Field(default=None, ge=1)

    @field_validator("actor_id")
    @classmethod
    def _validate_actor(cls, value: str) -> str:
        return validate_safe_identifier(value.strip(), "actor_id")

    @field_validator("expected_artifact_id")
    @classmethod
    def _validate_artifact_id(cls, value: str | None) -> str | None:
        return _safe_opt_id(value, "expected_artifact_id")


class StudioAgentToggleRequest(BaseModel):
    """Enable or disable a registered specialist agent cleanly."""

    enabled: bool


class StudioProviderTestRequest(BaseModel):
    """Optional parameters for non-secret provider readiness/connectivity probe."""

    model: str | None = Field(default=None, max_length=120)
    live: bool = True


class StudioProviderSettingsRequest(BaseModel):
    """Safe non-secret provider priority, model, timeout, and role override updates."""

    model_provider_order: list[str] | None = Field(default=None, min_length=1, max_length=3)
    groq_model: str | None = Field(default=None, max_length=120)
    gemini_model: str | None = Field(default=None, max_length=120)
    ollama_model: str | None = Field(default=None, max_length=120)
    groq_request_timeout_seconds: int | None = Field(default=None, ge=5, le=1800)
    gemini_request_timeout_seconds: int | None = Field(default=None, ge=5, le=1800)
    ollama_request_timeout_seconds: int | None = Field(default=None, ge=5, le=1800)
    role_model_overrides: dict[str, str] | None = None


class StudioErrorResponse(BaseModel):
    """Safe, consistent JSON error envelope with zero raw tracebacks or secrets."""

    detail: str
    error_code: str = "studio_error"
    safe_detail: str | None = None
    workflow_id: str | None = None
    stage: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)
