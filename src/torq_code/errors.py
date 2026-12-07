"""TORQ CODE error taxonomy.

All application errors derive from TorqError. Provider errors,
tool errors, workspace errors, and policy errors each have their
own hierarchy for precise error classification and failover decisions.
"""

from __future__ import annotations

from typing import Any


class TorqError(Exception):
    """Base class for all TORQ CODE errors."""

    def __init__(self, message: str, *, safe_detail: str | None = None) -> None:
        super().__init__(message)
        # safe_detail may be shown in logs/UI — never contains secrets
        self.safe_detail = safe_detail


# ── Provider Errors ────────────────────────────────────────────────


class ProviderError(TorqError):
    """Base for all inference provider errors."""

    def __init__(
        self,
        message: str,
        *,
        provider: str = "unknown",
        is_retryable: bool = False,
        is_failover_eligible: bool = False,
        safe_detail: str | None = None,
        http_status: int | None = None,
        rate_limit: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, safe_detail=safe_detail)
        self.provider = provider
        self.is_retryable = is_retryable
        self.is_failover_eligible = is_failover_eligible
        self.http_status = http_status
        self.rate_limit = dict(rate_limit) if rate_limit else {}


class ProviderAuthError(ProviderError):
    """API key invalid, revoked, or missing.

    Failover-eligible: skip this provider, try next.
    Not retryable: re-sending the same key won't help.
    """

    def __init__(
        self,
        message: str,
        *,
        provider: str = "unknown",
        http_status: int | None = None,
        rate_limit: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            provider=provider,
            is_retryable=False,
            is_failover_eligible=True,
            safe_detail=f"{provider}: authentication failed (key invalid or missing)",
            http_status=http_status,
            rate_limit=rate_limit,
        )


class ProviderQuotaError(ProviderError):
    """Quota or rate limit exhausted (HTTP 429 or similar).

    Failover-eligible after bounded retry window.
    """

    def __init__(
        self,
        message: str,
        *,
        provider: str = "unknown",
        retry_after_seconds: float | None = None,
        is_retryable: bool | None = None,
        http_status: int | None = 429,
        rate_limit: dict[str, Any] | None = None,
    ) -> None:
        effective_retryable = (
            is_retryable
            if is_retryable is not None
            else (retry_after_seconds is not None and retry_after_seconds <= 30.0)
        )
        super().__init__(
            message,
            provider=provider,
            is_retryable=effective_retryable,
            is_failover_eligible=True,
            safe_detail=f"{provider}: quota/rate limit reached",
            http_status=http_status,
            rate_limit=rate_limit,
        )
        self.retry_after_seconds = retry_after_seconds


class ProviderTransientError(ProviderError):
    """Transient server errors (5xx), timeouts, network issues.

    Retryable with bounded backoff, then failover.
    """

    def __init__(
        self,
        message: str,
        *,
        provider: str = "unknown",
        http_status: int | None = None,
        rate_limit: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            provider=provider,
            is_retryable=True,
            is_failover_eligible=True,
            safe_detail=f"{provider}: transient error",
            http_status=http_status,
            rate_limit=rate_limit,
        )


class ProviderUnavailableError(ProviderError):
    """Provider unreachable, explicitly unconfigured, or circuit breaker open."""

    def __init__(
        self,
        message: str,
        *,
        provider: str = "unknown",
        http_status: int | None = None,
        rate_limit: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            provider=provider,
            is_retryable=False,
            is_failover_eligible=True,
            safe_detail=f"{provider}: unavailable",
            http_status=http_status,
            rate_limit=rate_limit,
        )


class ProviderResponseError(ProviderError):
    """Provider returned a malformed response or rejected request format.

    One bounded repair retry allowed on malformed response; permanent payload
    errors set ``is_retryable=False``.
    """

    def __init__(
        self,
        message: str,
        *,
        provider: str = "unknown",
        is_retryable: bool = True,
        http_status: int | None = None,
        rate_limit: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            provider=provider,
            is_retryable=is_retryable,
            is_failover_eligible=True,
            safe_detail=f"{provider}: invalid or rejected response format",
            http_status=http_status,
            rate_limit=rate_limit,
        )


class ProviderSafetyRefusalError(ProviderError):
    """Provider refused due to content safety.

    NOT failover-eligible: do not hop providers to bypass safety filters.
    """

    def __init__(
        self,
        message: str,
        *,
        provider: str = "unknown",
        http_status: int | None = None,
        rate_limit: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            provider=provider,
            is_retryable=False,
            is_failover_eligible=False,
            safe_detail=f"{provider}: content safety refusal",
            http_status=http_status,
            rate_limit=rate_limit,
        )


# ── Tool Errors ────────────────────────────────────────────────────


class ToolError(TorqError):
    """Base for tool execution errors — these are NOT provider outages."""


class ToolNotFoundError(ToolError):
    """Requested tool does not exist in the registry."""


class ToolValidationError(ToolError):
    """Tool arguments failed schema validation."""


class ToolExecutionError(ToolError):
    """Tool handler raised an error during execution."""


class ToolTimeoutError(ToolError):
    """Tool exceeded its timeout."""


class ToolPermissionError(ToolError):
    """Tool operation denied by policy or approval requirement."""


# ── Workspace Errors ───────────────────────────────────────────────


class WorkspaceError(TorqError):
    """Base for workspace boundary violations."""


class PathTraversalError(WorkspaceError):
    """Path attempted to escape the workspace boundary."""


class SecretAccessError(WorkspaceError):
    """Attempted access to a secret/sensitive file."""


class FileTooLargeError(WorkspaceError):
    """File exceeds the configured size limit."""


# ── Policy and Authorization Errors ────────────────────────────────


class PolicyError(TorqError):
    """Operation violated a system policy (not failover-eligible)."""


class ApprovalRequiredError(PolicyError):
    """Operation requires human approval before proceeding."""


class CloudConsentError(PolicyError):
    """Cloud operation attempted without user consent."""


class SandboxNotAvailableError(PolicyError):
    """Generated code execution attempted but sandbox is not available."""


# ── Validation Errors ──────────────────────────────────────────────


class ActionValidationError(TorqError):
    """Structured action from model failed schema validation."""


class ConfigurationError(TorqError):
    """Invalid or missing configuration."""
