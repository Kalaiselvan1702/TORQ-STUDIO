"""Normalized request/response contracts for the ModelGateway.

These contracts are provider-independent. Provider adapters translate
to/from their specific SDK types. The Agent Controller only understands
these shared contracts.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, Field


# ── Request Contracts ──────────────────────────────────────────────


class MessageRole(str, enum.Enum):
    """Roles in the conversation history."""

    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class ToolDefinition(BaseModel):
    """Schema for a tool that the model may call."""

    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema for the tool's arguments


class ConversationMessage(BaseModel):
    """A single message in the provider-neutral conversation history."""

    role: MessageRole
    content: str | None = None
    tool_call_id: str | None = None  # for TOOL role: which call this responds to
    tool_calls: list["ToolCallRequest"] | None = None  # for ASSISTANT role


class InferenceRequest(BaseModel):
    """Provider-neutral request to the ModelGateway."""

    messages: list[ConversationMessage]
    tools: list[ToolDefinition] | None = None
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tokens: int | None = None
    thinking_level: str | None = None  # provider-specific, e.g. "MEDIUM" for Gemini
    model: str | None = None  # Specific model ID requested
    provider: str | None = None  # Specific provider requested
    provider_order: list[str] | None = None  # Immutable per-request failover cascade override
    allow_cloud_inference: bool | None = None  # Immutable per-request cloud consent override
    allow_cloud_code_context: bool | None = None  # Immutable per-request cloud code-context consent
    allow_paid_providers: bool | None = None  # Explicit per-request override for paid providers
    requires_paid_provider: bool = False  # True when call targets a billable endpoint/tier
    contains_code_context: bool = False  # True when messages include workspace source snippets/files
    run_id: str | None = None  # Run identifier for concurrency-isolated stickiness
    timeout_seconds: float | None = None  # Effective per-provider timeout override
    provider_timeouts: dict[str, float] | None = None  # Per-provider timeout map across failover cascade
    response_format_json: bool = False  # Prefer JSON object mode when supported and tools unused
    output_schema: dict[str, Any] | None = None  # Optional compact JSON schema for native structured outputs
    strict_provider: bool = False  # True forbids silent failover when caller locks single provider
    telemetry_hook: Any | None = Field(default=None, exclude=True)  # Internal attempt recorder
    cancel_event: Any | None = Field(default=None, exclude=True)  # Asyncio cancellation signal


# ── Response Contracts ─────────────────────────────────────────────


class ResponseKind(str, enum.Enum):
    """Classification of a model response."""

    TOOL_CALLS = "tool_calls"
    FINAL = "final"
    CLARIFICATION = "clarification"
    ERROR = "error"


class ToolCallRequest(BaseModel):
    """A tool call requested by the model."""

    call_id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    thought_signature: str | None = None  # Base64-encoded provider thought signature (e.g. Gemini 3)


class TokenUsage(BaseModel):
    """Token usage statistics, when available."""

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


class InferenceResponse(BaseModel):
    """Normalized response from any provider.

    The Agent Controller uses this to determine the next action.
    """

    provider: str
    model: str
    kind: ResponseKind
    tool_calls: list[ToolCallRequest] = Field(default_factory=list)
    text: str | None = None
    finish_reason: str | None = None
    usage: TokenUsage | None = None
    latency_ms: float | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    safe_diagnostics: dict[str, str] = Field(default_factory=dict)
    requested_provider: str | None = None
    requested_model: str | None = None
    fallback_used: bool = False
    fallback_reason: str | None = None
    attempt_id: str | None = None
    provider_attempts: list[dict[str, Any]] = Field(default_factory=list)
    rate_limit: dict[str, Any] = Field(default_factory=dict)

    @property
    def has_tool_calls(self) -> bool:
        return self.kind == ResponseKind.TOOL_CALLS and len(self.tool_calls) > 0


# ── Tool Result Contract ──────────────────────────────────────────


class ToolResult(BaseModel):
    """Actual result of executing a tool — feeds back to the model."""

    call_id: str
    tool_name: str
    success: bool
    output: str  # bounded text representation of the result
    error: str | None = None
    duration_ms: float | None = None
    truncated: bool = False


# ── Provider Health ────────────────────────────────────────────────


class ProviderHealth(str, enum.Enum):
    """Observed health state of a provider."""

    HEALTHY = "healthy"
    DEGRADED = "degraded"  # responding but with errors/slowness
    UNAVAILABLE = "unavailable"  # confirmed down or quota exhausted
    UNCONFIGURED = "unconfigured"  # no credentials provided
    CIRCUIT_OPEN = "circuit_open"  # circuit breaker tripped


from torq_code.gateway.model_registry import ModelRegistry, ModelSpec
