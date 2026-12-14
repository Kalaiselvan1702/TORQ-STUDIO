"""Centralized Phase 2 Failure Taxonomy & Deterministic Classification.

Produces deterministic, secret-scrubbed ``StructuredFailureRecord`` objects
for Provider, Agent, Workflow, and Infrastructure failures without leaking API
keys, host environment dumps, or internal raw tracebacks.
"""

from __future__ import annotations

import enum
import re
import sqlite3
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from torq_code.errors import (
    ActionValidationError,
    CloudConsentError,
    ProviderAuthError,
    ProviderError,
    ProviderQuotaError,
    ProviderResponseError,
    ProviderSafetyRefusalError,
    ProviderTransientError,
    ProviderUnavailableError,
    SandboxNotAvailableError,
    ToolError,
    ToolTimeoutError,
    WorkspaceError,
)
from torq_code.ui.session_store import scrub_secrets
from torq_studio.errors import (
    AgentExecutionError,
    ApprovalRequiredError,
    ArtifactValidationError,
    ConcurrencyError,
    DependencyResolutionError,
    LeaseConflictError,
    MergeConflictError,
    OwnershipConflictError,
    StudioError,
    WorkflowError,
    WorkflowTransitionError,
    WorkspaceSecurityError,
)
from torq_studio.orchestration.models import utc_now

_TRACEBACK_RE = re.compile(r'File\s+"[^"]+",\s+line\s+\d+[^\n]*', re.IGNORECASE)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_KEY_PARAM_RE = re.compile(
    r"((?:api[_-]?key|token|secret|password|authorization)\s*[=:]\s*)([^\s,;'\"]+)",
    re.IGNORECASE,
)


class FailureDomain(str, enum.Enum):
    """Top-level failure taxonomy category."""

    PROVIDER = "provider"
    AGENT = "agent"
    WORKFLOW = "workflow"
    INFRASTRUCTURE = "infrastructure"


class FailureSeverity(str, enum.Enum):
    """Operational severity of a structured failure."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class FailureErrorCode(str, enum.Enum):
    """Stable deterministic error codes covering all failure classes."""

    # Provider failures
    PROVIDER_CONNECTION_ERROR = "PROVIDER_CONNECTION_ERROR"
    PROVIDER_TIMEOUT = "PROVIDER_TIMEOUT"
    PROVIDER_RATE_LIMIT = "PROVIDER_RATE_LIMIT"
    PROVIDER_SERVER_ERROR = "PROVIDER_SERVER_ERROR"
    PROVIDER_AUTH_ERROR = "PROVIDER_AUTH_ERROR"
    PROVIDER_INVALID_MODEL = "PROVIDER_INVALID_MODEL"
    PROVIDER_UNSUPPORTED_REQUEST = "PROVIDER_UNSUPPORTED_REQUEST"
    PROVIDER_MALFORMED_RESPONSE = "PROVIDER_MALFORMED_RESPONSE"
    PROVIDER_EMPTY_RESPONSE = "PROVIDER_EMPTY_RESPONSE"
    PROVIDER_TRUNCATED_RESPONSE = "PROVIDER_TRUNCATED_RESPONSE"
    PROVIDER_CONSENT_BLOCKED = "PROVIDER_CONSENT_BLOCKED"
    PROVIDER_PAID_BLOCKED = "PROVIDER_PAID_BLOCKED"

    # Agent failures
    AGENT_SCHEMA_VALIDATION = "AGENT_SCHEMA_VALIDATION"
    AGENT_MISSING_REQUIRED_FIELD = "AGENT_MISSING_REQUIRED_FIELD"
    AGENT_INVALID_STRUCTURED_OUTPUT = "AGENT_INVALID_STRUCTURED_OUTPUT"
    AGENT_TOOL_FAILURE = "AGENT_TOOL_FAILURE"
    AGENT_CONTEXT_OVERFLOW = "AGENT_CONTEXT_OVERFLOW"
    AGENT_EXCEPTION = "AGENT_EXCEPTION"
    AGENT_TIMEOUT = "AGENT_TIMEOUT"
    AGENT_BUDGET_EXHAUSTED = "AGENT_BUDGET_EXHAUSTED"
    AGENT_CANCELLED = "AGENT_CANCELLED"

    # Workflow failures
    WORKFLOW_INVALID_TRANSITION = "WORKFLOW_INVALID_TRANSITION"
    WORKFLOW_MISSING_DEPENDENCY = "WORKFLOW_MISSING_DEPENDENCY"
    WORKFLOW_MISSING_ARTIFACT = "WORKFLOW_MISSING_ARTIFACT"
    WORKFLOW_INCORRECT_ARTIFACT_VERSION = "WORKFLOW_INCORRECT_ARTIFACT_VERSION"
    WORKFLOW_APPROVAL_MISMATCH = "WORKFLOW_APPROVAL_MISMATCH"
    WORKFLOW_INTERRUPTED_STAGE = "WORKFLOW_INTERRUPTED_STAGE"
    WORKFLOW_RECOVERY_INCONSISTENCY = "WORKFLOW_RECOVERY_INCONSISTENCY"
    WORKFLOW_DUPLICATE_EXECUTION = "WORKFLOW_DUPLICATE_EXECUTION"

    # Infrastructure failures
    INFRA_DOCKER_UNAVAILABLE = "INFRA_DOCKER_UNAVAILABLE"
    INFRA_SANDBOX_STARTUP_FAILURE = "INFRA_SANDBOX_STARTUP_FAILURE"
    INFRA_DB_LOCK = "INFRA_DB_LOCK"
    INFRA_DB_CORRUPTION = "INFRA_DB_CORRUPTION"
    INFRA_FILESYSTEM_FAILURE = "INFRA_FILESYSTEM_FAILURE"
    INFRA_STALE_LEASE = "INFRA_STALE_LEASE"
    INFRA_WORKTREE_CONFLICT = "INFRA_WORKTREE_CONFLICT"
    INFRA_SNAPSHOT_FAILURE = "INFRA_SNAPSHOT_FAILURE"
    INFRA_ROLLBACK_FAILURE = "INFRA_ROLLBACK_FAILURE"


class RecoveryActionType(str, enum.Enum):
    """Deterministic recovery strategy associated with a failure code."""

    RETRY_STAGE = "retry_stage"
    PROVIDER_FAILOVER = "provider_failover"
    SCHEMA_REPAIR = "schema_repair"
    EXPIRE_STALE_LEASE = "expire_stale_lease"
    ROLLBACK_SNAPSHOT = "rollback_snapshot"
    REQUEST_HUMAN_INTERVENTION = "request_human_intervention"
    NONE = "none"


def sanitize_diagnostic_text(raw: str | None, *, max_len: int = 800) -> str:
    """Scrub secrets, Bearer tokens, key=value params, and raw stack trace lines."""
    if not raw:
        return ""
    cleaned = scrub_secrets(str(raw))
    cleaned = _BEARER_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = _KEY_PARAM_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = _TRACEBACK_RE.sub("[internal-frame]", cleaned)
    cleaned = cleaned.replace("Traceback (most recent call last):", "[stacktrace-omitted]")
    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    compact = " | ".join(lines[:8])
    if len(compact) > max_len:
        return compact[: max_len - 3] + "..."
    return compact


class StructuredFailureRecord(BaseModel):
    """Structured telemetry record produced for every classified failure."""

    failure_id: str = Field(default_factory=lambda: f"fail-{uuid.uuid4().hex[:12]}")
    error_code: FailureErrorCode
    category: FailureDomain
    severity: FailureSeverity
    project_id: str | None = None
    workflow_id: str | None = None
    execution_id: str | None = None
    stage_id: str | None = None
    work_item_id: str | None = None
    agent_id: str | None = None
    timestamp: datetime = Field(default_factory=utc_now)
    summary: str
    safe_diagnostics: dict[str, Any] = Field(default_factory=dict)
    retryable: bool = False
    recovery_eligible: bool = False
    recommended_action: RecoveryActionType = RecoveryActionType.NONE
    requires_human_intervention: bool = True
    attempt_count: int = 1
    correlation_id: str = Field(default_factory=lambda: f"corr-{uuid.uuid4().hex[:12]}")
    provider: str | None = None
    model: str | None = None
    http_status: int | None = None

    def model_post_init(self, __context: Any) -> None:
        self.summary = sanitize_diagnostic_text(self.summary, max_len=400)
        self.safe_diagnostics = _sanitize_dict(self.safe_diagnostics)


def _sanitize_dict(data: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in data.items():
        key_l = str(k).lower()
        if any(s in key_l for s in ("secret", "password", "token", "api_key", "credential")):
            out[str(k)] = "[REDACTED]"
        elif isinstance(v, str):
            out[str(k)] = sanitize_diagnostic_text(v, max_len=500)
        elif isinstance(v, dict):
            out[str(k)] = _sanitize_dict(v)
        elif isinstance(v, list):
            out[str(k)] = [
                sanitize_diagnostic_text(item, max_len=300)
                if isinstance(item, str)
                else (_sanitize_dict(item) if isinstance(item, dict) else item)
                for item in v[:20]
            ]
        else:
            out[str(k)] = v
    return out


_CODE_DEFAULTS: dict[
    FailureErrorCode,
    tuple[FailureDomain, FailureSeverity, bool, bool, RecoveryActionType, bool],
] = {
    # code: (domain, severity, retryable, recovery_eligible, action, requires_human)
    # Provider
    FailureErrorCode.PROVIDER_CONNECTION_ERROR: (
        FailureDomain.PROVIDER, FailureSeverity.WARNING, True, True, RecoveryActionType.PROVIDER_FAILOVER, False,
    ),
    FailureErrorCode.PROVIDER_TIMEOUT: (
        FailureDomain.PROVIDER, FailureSeverity.WARNING, True, True, RecoveryActionType.PROVIDER_FAILOVER, False,
    ),
    FailureErrorCode.PROVIDER_RATE_LIMIT: (
        FailureDomain.PROVIDER, FailureSeverity.WARNING, True, True, RecoveryActionType.PROVIDER_FAILOVER, False,
    ),
    FailureErrorCode.PROVIDER_SERVER_ERROR: (
        FailureDomain.PROVIDER, FailureSeverity.WARNING, True, True, RecoveryActionType.PROVIDER_FAILOVER, False,
    ),
    FailureErrorCode.PROVIDER_AUTH_ERROR: (
        FailureDomain.PROVIDER, FailureSeverity.ERROR, False, False, RecoveryActionType.REQUEST_HUMAN_INTERVENTION, True,
    ),
    FailureErrorCode.PROVIDER_INVALID_MODEL: (
        FailureDomain.PROVIDER, FailureSeverity.ERROR, False, True, RecoveryActionType.PROVIDER_FAILOVER, False,
    ),
    FailureErrorCode.PROVIDER_UNSUPPORTED_REQUEST: (
        FailureDomain.PROVIDER, FailureSeverity.ERROR, False, False, RecoveryActionType.REQUEST_HUMAN_INTERVENTION, True,
    ),
    FailureErrorCode.PROVIDER_MALFORMED_RESPONSE: (
        FailureDomain.PROVIDER, FailureSeverity.WARNING, True, True, RecoveryActionType.RETRY_STAGE, False,
    ),
    FailureErrorCode.PROVIDER_EMPTY_RESPONSE: (
        FailureDomain.PROVIDER, FailureSeverity.WARNING, True, True, RecoveryActionType.RETRY_STAGE, False,
    ),
    FailureErrorCode.PROVIDER_TRUNCATED_RESPONSE: (
        FailureDomain.PROVIDER, FailureSeverity.WARNING, True, True, RecoveryActionType.RETRY_STAGE, False,
    ),
    FailureErrorCode.PROVIDER_CONSENT_BLOCKED: (
        FailureDomain.PROVIDER, FailureSeverity.ERROR, False, False, RecoveryActionType.REQUEST_HUMAN_INTERVENTION, True,
    ),
    FailureErrorCode.PROVIDER_PAID_BLOCKED: (
        FailureDomain.PROVIDER, FailureSeverity.ERROR, False, False, RecoveryActionType.REQUEST_HUMAN_INTERVENTION, True,
    ),
    # Agent
    FailureErrorCode.AGENT_SCHEMA_VALIDATION: (
        FailureDomain.AGENT, FailureSeverity.WARNING, True, True, RecoveryActionType.SCHEMA_REPAIR, False,
    ),
    FailureErrorCode.AGENT_MISSING_REQUIRED_FIELD: (
        FailureDomain.AGENT, FailureSeverity.WARNING, True, True, RecoveryActionType.SCHEMA_REPAIR, False,
    ),
    FailureErrorCode.AGENT_INVALID_STRUCTURED_OUTPUT: (
        FailureDomain.AGENT, FailureSeverity.WARNING, True, True, RecoveryActionType.SCHEMA_REPAIR, False,
    ),
    FailureErrorCode.AGENT_TOOL_FAILURE: (
        FailureDomain.AGENT, FailureSeverity.ERROR, True, True, RecoveryActionType.RETRY_STAGE, False,
    ),
    FailureErrorCode.AGENT_CONTEXT_OVERFLOW: (
        FailureDomain.AGENT, FailureSeverity.ERROR, False, False, RecoveryActionType.REQUEST_HUMAN_INTERVENTION, True,
    ),
    FailureErrorCode.AGENT_EXCEPTION: (
        FailureDomain.AGENT, FailureSeverity.ERROR, True, True, RecoveryActionType.RETRY_STAGE, False,
    ),
    FailureErrorCode.AGENT_TIMEOUT: (
        FailureDomain.AGENT, FailureSeverity.WARNING, True, True, RecoveryActionType.RETRY_STAGE, False,
    ),
    FailureErrorCode.AGENT_BUDGET_EXHAUSTED: (
        FailureDomain.AGENT, FailureSeverity.ERROR, False, False, RecoveryActionType.REQUEST_HUMAN_INTERVENTION, True,
    ),
    FailureErrorCode.AGENT_CANCELLED: (
        FailureDomain.AGENT, FailureSeverity.INFO, False, False, RecoveryActionType.NONE, False,
    ),
    # Workflow
    FailureErrorCode.WORKFLOW_INVALID_TRANSITION: (
        FailureDomain.WORKFLOW, FailureSeverity.ERROR, False, False, RecoveryActionType.REQUEST_HUMAN_INTERVENTION, True,
    ),
    FailureErrorCode.WORKFLOW_MISSING_DEPENDENCY: (
        FailureDomain.WORKFLOW, FailureSeverity.ERROR, False, False, RecoveryActionType.REQUEST_HUMAN_INTERVENTION, True,
    ),
    FailureErrorCode.WORKFLOW_MISSING_ARTIFACT: (
        FailureDomain.WORKFLOW, FailureSeverity.ERROR, False, False, RecoveryActionType.REQUEST_HUMAN_INTERVENTION, True,
    ),
    FailureErrorCode.WORKFLOW_INCORRECT_ARTIFACT_VERSION: (
        FailureDomain.WORKFLOW, FailureSeverity.ERROR, False, False, RecoveryActionType.REQUEST_HUMAN_INTERVENTION, True,
    ),
    FailureErrorCode.WORKFLOW_APPROVAL_MISMATCH: (
        FailureDomain.WORKFLOW, FailureSeverity.WARNING, False, False, RecoveryActionType.REQUEST_HUMAN_INTERVENTION, True,
    ),
    FailureErrorCode.WORKFLOW_INTERRUPTED_STAGE: (
        FailureDomain.WORKFLOW, FailureSeverity.WARNING, True, True, RecoveryActionType.RETRY_STAGE, True,
    ),
    FailureErrorCode.WORKFLOW_RECOVERY_INCONSISTENCY: (
        FailureDomain.WORKFLOW, FailureSeverity.CRITICAL, False, False, RecoveryActionType.REQUEST_HUMAN_INTERVENTION, True,
    ),
    FailureErrorCode.WORKFLOW_DUPLICATE_EXECUTION: (
        FailureDomain.WORKFLOW, FailureSeverity.WARNING, False, False, RecoveryActionType.NONE, True,
    ),
    # Infrastructure
    FailureErrorCode.INFRA_DOCKER_UNAVAILABLE: (
        FailureDomain.INFRASTRUCTURE, FailureSeverity.CRITICAL, False, False, RecoveryActionType.REQUEST_HUMAN_INTERVENTION, True,
    ),
    FailureErrorCode.INFRA_SANDBOX_STARTUP_FAILURE: (
        FailureDomain.INFRASTRUCTURE, FailureSeverity.ERROR, True, True, RecoveryActionType.RETRY_STAGE, False,
    ),
    FailureErrorCode.INFRA_DB_LOCK: (
        FailureDomain.INFRASTRUCTURE, FailureSeverity.WARNING, True, True, RecoveryActionType.RETRY_STAGE, False,
    ),
    FailureErrorCode.INFRA_DB_CORRUPTION: (
        FailureDomain.INFRASTRUCTURE, FailureSeverity.CRITICAL, False, False, RecoveryActionType.REQUEST_HUMAN_INTERVENTION, True,
    ),
    FailureErrorCode.INFRA_FILESYSTEM_FAILURE: (
        FailureDomain.INFRASTRUCTURE, FailureSeverity.ERROR, False, False, RecoveryActionType.REQUEST_HUMAN_INTERVENTION, True,
    ),
    FailureErrorCode.INFRA_STALE_LEASE: (
        FailureDomain.INFRASTRUCTURE, FailureSeverity.WARNING, True, True, RecoveryActionType.EXPIRE_STALE_LEASE, False,
    ),
    FailureErrorCode.INFRA_WORKTREE_CONFLICT: (
        FailureDomain.INFRASTRUCTURE, FailureSeverity.ERROR, False, True, RecoveryActionType.ROLLBACK_SNAPSHOT, True,
    ),
    FailureErrorCode.INFRA_SNAPSHOT_FAILURE: (
        FailureDomain.INFRASTRUCTURE, FailureSeverity.ERROR, True, True, RecoveryActionType.ROLLBACK_SNAPSHOT, True,
    ),
    FailureErrorCode.INFRA_ROLLBACK_FAILURE: (
        FailureDomain.INFRASTRUCTURE, FailureSeverity.CRITICAL, False, False, RecoveryActionType.REQUEST_HUMAN_INTERVENTION, True,
    ),
}


def _detect_error_code(
    *,
    error: BaseException | None,
    message: str,
    http_status: int | None,
    explicit_code: FailureErrorCode | str | None,
) -> FailureErrorCode:
    if isinstance(explicit_code, FailureErrorCode):
        return explicit_code
    if isinstance(explicit_code, str) and explicit_code in FailureErrorCode._value2member_map_:
        return FailureErrorCode(explicit_code)

    low = message.lower()

    # Consent & paid provider blocks
    if isinstance(error, CloudConsentError) or "allow_cloud_inference" in low or "allow_cloud_code_context" in low:
        return FailureErrorCode.PROVIDER_CONSENT_BLOCKED
    if "allow_paid_providers" in low or "paid provider" in low:
        return FailureErrorCode.PROVIDER_PAID_BLOCKED

    # Explicit typed exceptions first
    if isinstance(error, SandboxNotAvailableError) or (
        "docker" in low and ("unavailable" in low or "not running" in low or "unreachable" in low)
    ):
        return FailureErrorCode.INFRA_DOCKER_UNAVAILABLE
    if "sandbox" in low and ("startup" in low or "failed to start" in low or "container" in low):
        return FailureErrorCode.INFRA_SANDBOX_STARTUP_FAILURE
    if http_status == 408 or (isinstance(error, ProviderTransientError) and "timeout" in low):
        return FailureErrorCode.PROVIDER_TIMEOUT
    if isinstance(error, ProviderQuotaError) or http_status == 429 or "rate limit" in low or "quota" in low:
        return FailureErrorCode.PROVIDER_RATE_LIMIT
    if isinstance(error, ProviderAuthError) or http_status in (401, 403) or "unauthorized" in low or "invalid api key" in low:
        return FailureErrorCode.PROVIDER_AUTH_ERROR
    if isinstance(error, ProviderUnavailableError):
        return FailureErrorCode.PROVIDER_CONNECTION_ERROR
    if isinstance(error, ProviderResponseError):
        if "model" in low and ("not found" in low or "invalid" in low or "unknown" in low):
            return FailureErrorCode.PROVIDER_INVALID_MODEL
        if "empty" in low:
            return FailureErrorCode.PROVIDER_EMPTY_RESPONSE
        if "truncat" in low:
            return FailureErrorCode.PROVIDER_TRUNCATED_RESPONSE
        if "malformed" in low or "json" in low:
            return FailureErrorCode.PROVIDER_MALFORMED_RESPONSE
        return FailureErrorCode.PROVIDER_UNSUPPORTED_REQUEST
    if isinstance(error, ProviderSafetyRefusalError):
        return FailureErrorCode.PROVIDER_UNSUPPORTED_REQUEST
    if isinstance(error, ProviderError):
        if http_status is not None and 500 <= http_status < 600:
            return FailureErrorCode.PROVIDER_SERVER_ERROR
        if "empty" in low:
            return FailureErrorCode.PROVIDER_EMPTY_RESPONSE
        if "truncat" in low:
            return FailureErrorCode.PROVIDER_TRUNCATED_RESPONSE
        if "malformed" in low or "json" in low:
            return FailureErrorCode.PROVIDER_MALFORMED_RESPONSE
        return FailureErrorCode.PROVIDER_CONNECTION_ERROR

    # SQLite / DB errors
    if isinstance(error, sqlite3.DatabaseError):
        if "malformed" in low or "corrupt" in low:
            return FailureErrorCode.INFRA_DB_CORRUPTION
        if "locked" in low or "busy" in low:
            return FailureErrorCode.INFRA_DB_LOCK

    # Studio domain errors
    if isinstance(error, ApprovalRequiredError) or ("approval" in low and ("mismatch" in low or "rejected" in low or "invalid" in low)):
        return FailureErrorCode.WORKFLOW_APPROVAL_MISMATCH
    if isinstance(error, ArtifactValidationError):
        if "version" in low or "checksum" in low or "hash" in low:
            return FailureErrorCode.WORKFLOW_INCORRECT_ARTIFACT_VERSION
        return FailureErrorCode.WORKFLOW_MISSING_ARTIFACT
    if isinstance(error, (WorkspaceSecurityError, WorkspaceError)):
        return FailureErrorCode.INFRA_FILESYSTEM_FAILURE
    if isinstance(error, MergeConflictError):
        return FailureErrorCode.INFRA_WORKTREE_CONFLICT
    if isinstance(error, (LeaseConflictError, OwnershipConflictError, ConcurrencyError)):
        if "worktree" in low or "merge conflict" in low or "conflict" in low:
            return FailureErrorCode.INFRA_WORKTREE_CONFLICT
        if "lease" in low or "fencing" in low:
            return FailureErrorCode.INFRA_STALE_LEASE
    if isinstance(error, DependencyResolutionError):
        return FailureErrorCode.WORKFLOW_MISSING_DEPENDENCY
    if isinstance(error, WorkflowTransitionError):
        return FailureErrorCode.WORKFLOW_INVALID_TRANSITION
    if isinstance(error, ToolTimeoutError):
        return FailureErrorCode.AGENT_TIMEOUT
    if isinstance(error, ToolError):
        return FailureErrorCode.AGENT_TOOL_FAILURE
    if isinstance(error, ActionValidationError) or "field required" in low or "missing required field" in low:
        if "field required" in low or "missing required field" in low:
            return FailureErrorCode.AGENT_MISSING_REQUIRED_FIELD
        return FailureErrorCode.AGENT_SCHEMA_VALIDATION

    # Keyword fallbacks
    if "cancelled" in low or "canceled" in low or "cancellation" in low:
        return FailureErrorCode.AGENT_CANCELLED
    if "field required" in low or "missing required field" in low:
        return FailureErrorCode.AGENT_MISSING_REQUIRED_FIELD
    if "schema validation" in low or "repair exhaustion" in low or "repair budget" in low:
        if "budget" in low or "exhaust" in low:
            return FailureErrorCode.AGENT_BUDGET_EXHAUSTED
        return FailureErrorCode.AGENT_SCHEMA_VALIDATION
    if "invalid json" in low or "malformed json" in low or "structured output" in low or "json decode" in low:
        return FailureErrorCode.AGENT_INVALID_STRUCTURED_OUTPUT
    if "context" in low and ("overflow" in low or "too long" in low or "max_tokens" in low or "context length" in low):
        return FailureErrorCode.AGENT_CONTEXT_OVERFLOW
    if "truncat" in low and "response" in low:
        return FailureErrorCode.PROVIDER_TRUNCATED_RESPONSE
    if "empty response" in low or "empty output" in low:
        return FailureErrorCode.PROVIDER_EMPTY_RESPONSE
    if "tool" in low and ("failed" in low or "error" in low or "denied" in low):
        return FailureErrorCode.AGENT_TOOL_FAILURE
    if "budget" in low and ("exhaust" in low or "exceeded" in low):
        return FailureErrorCode.AGENT_BUDGET_EXHAUSTED
    if "timeout" in low or "timed out" in low or isinstance(error, TimeoutError):
        if http_status == 408 or "provider" in low or "gateway" in low:
            return FailureErrorCode.PROVIDER_TIMEOUT
        return FailureErrorCode.AGENT_TIMEOUT
    if http_status is not None:
        if http_status == 429:
            return FailureErrorCode.PROVIDER_RATE_LIMIT
        if http_status in (401, 403):
            return FailureErrorCode.PROVIDER_AUTH_ERROR
        if http_status in (400, 404, 422):
            return FailureErrorCode.PROVIDER_UNSUPPORTED_REQUEST
        if 500 <= http_status < 600:
            return FailureErrorCode.PROVIDER_SERVER_ERROR
    if "duplicate execution" in low or "already active" in low or "idempotency" in low:
        return FailureErrorCode.WORKFLOW_DUPLICATE_EXECUTION
    if "artifact" in low and ("hash" in low or "checksum" in low or "version" in low or "mismatch" in low):
        return FailureErrorCode.WORKFLOW_INCORRECT_ARTIFACT_VERSION
    if "missing artifact" in low or "artifact not found" in low:
        return FailureErrorCode.WORKFLOW_MISSING_ARTIFACT
    if "missing dependency" in low or "unmet dependency" in low:
        return FailureErrorCode.WORKFLOW_MISSING_DEPENDENCY
    if "invalid transition" in low or "cannot transition" in low or "state transition" in low:
        return FailureErrorCode.WORKFLOW_INVALID_TRANSITION
    if "interrupted" in low or "startup recovery" in low:
        return FailureErrorCode.WORKFLOW_INTERRUPTED_STAGE
    if "recovery inconsistency" in low or "reconciliation" in low:
        return FailureErrorCode.WORKFLOW_RECOVERY_INCONSISTENCY
    if "worktree" in low or "merge conflict" in low:
        return FailureErrorCode.INFRA_WORKTREE_CONFLICT
    if "stale lease" in low or "lease expired" in low or "fencing" in low:
        return FailureErrorCode.INFRA_STALE_LEASE
    if "rollback" in low and "fail" in low:
        return FailureErrorCode.INFRA_ROLLBACK_FAILURE
    if "snapshot" in low and "fail" in low:
        return FailureErrorCode.INFRA_SNAPSHOT_FAILURE
    if "database is locked" in low or "sqlite" in low and "locked" in low:
        return FailureErrorCode.INFRA_DB_LOCK
    if "database" in low and ("corrupt" in low or "malformed" in low):
        return FailureErrorCode.INFRA_DB_CORRUPTION
    if "connection" in low or "dns" in low or "network unreachable" in low:
        return FailureErrorCode.PROVIDER_CONNECTION_ERROR
    if isinstance(error, OSError):
        return FailureErrorCode.INFRA_FILESYSTEM_FAILURE
    if isinstance(error, WorkflowError):
        return FailureErrorCode.WORKFLOW_INVALID_TRANSITION
    if isinstance(error, AgentExecutionError) or isinstance(error, StudioError):
        return FailureErrorCode.AGENT_EXCEPTION
    return FailureErrorCode.AGENT_EXCEPTION


def classify_failure(
    *,
    error: BaseException | None = None,
    message: str | None = None,
    error_code: FailureErrorCode | str | None = None,
    project_id: str | None = None,
    workflow_id: str | None = None,
    execution_id: str | None = None,
    stage_id: str | None = None,
    work_item_id: str | None = None,
    agent_id: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    http_status: int | None = None,
    attempt_count: int = 1,
    correlation_id: str | None = None,
    diagnostics: dict[str, Any] | None = None,
) -> StructuredFailureRecord:
    """Classify any runtime exception or error signal into a structured record."""
    raw_msg = message or (str(error) if error is not None else "Unknown failure")
    inferred_http = http_status if http_status is not None else getattr(error, "http_status", None)
    inferred_provider = provider if provider is not None else getattr(error, "provider", None)

    code = _detect_error_code(
        error=error,
        message=raw_msg,
        http_status=inferred_http,
        explicit_code=error_code,
    )
    domain, severity, retryable, eligible, action, human = _CODE_DEFAULTS[code]
    safe_diag = dict(diagnostics or {})
    if error is not None:
        safe_diag.setdefault("exception_type", type(error).__name__)
    if inferred_http is not None:
        safe_diag.setdefault("http_status", inferred_http)
    if inferred_provider:
        safe_diag.setdefault("provider", inferred_provider)
    if model:
        safe_diag.setdefault("model", model)

    return StructuredFailureRecord(
        error_code=code,
        category=domain,
        severity=severity,
        project_id=project_id,
        workflow_id=workflow_id,
        execution_id=execution_id,
        stage_id=stage_id,
        work_item_id=work_item_id,
        agent_id=agent_id,
        summary=sanitize_diagnostic_text(raw_msg, max_len=400),
        safe_diagnostics=safe_diag,
        retryable=retryable,
        recovery_eligible=eligible,
        recommended_action=action,
        requires_human_intervention=human,
        attempt_count=max(1, int(attempt_count)),
        correlation_id=correlation_id or f"corr-{uuid.uuid4().hex[:12]}",
        provider=inferred_provider,
        model=model,
        http_status=inferred_http,
    )


__all__ = [
    "FailureDomain",
    "FailureErrorCode",
    "FailureSeverity",
    "RecoveryActionType",
    "StructuredFailureRecord",
    "classify_failure",
    "sanitize_diagnostic_text",
]
