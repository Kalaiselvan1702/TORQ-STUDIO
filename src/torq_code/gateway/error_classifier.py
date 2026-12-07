"""Error classification for provider failover decisions.

Determines whether a ProviderError should trigger a retry,
failover to the next provider, or be surfaced directly.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from torq_code.errors import (
    ProviderAuthError,
    ProviderError,
    ProviderQuotaError,
    ProviderResponseError,
    ProviderSafetyRefusalError,
    ProviderTransientError,
    ProviderUnavailableError,
    ToolError,
    PolicyError,
    ActionValidationError,
)


class ErrorAction(str, Enum):
    """What the gateway should do with this error."""

    RETRY = "retry"           # Retry against the same provider (bounded)
    FAILOVER = "failover"     # Move to the next provider
    SURFACE = "surface"       # Return error to caller, do not failover
    SKIP = "skip"             # Skip this provider (misconfigured), try next


@dataclass
class ClassifiedError:
    """Result of error classification."""

    action: ErrorAction
    error: Exception
    reason: str
    max_retries: int = 0  # Only relevant for RETRY action


def classify_error(error: Exception) -> ClassifiedError:
    """Classify an error for the ModelGateway's failover logic.

    Rules (from v4 §5.5):
    - Quota exhausted / rate limit → failover (after short bounded retry if near reset)
    - Transient 5xx / connection / timeout → retry then failover
    - Auth error → skip provider
    - Safety refusal → surface (do NOT failover to bypass safety)
    - Malformed response → one repair retry, then failover
    - Tool errors → surface (not a provider outage)
    - Policy errors → surface (not a provider outage)
    - Validation errors → surface (application bug)
    """
    if isinstance(error, ProviderAuthError):
        return ClassifiedError(
            action=ErrorAction.SKIP,
            error=error,
            reason=f"Auth failure on {error.provider}: skip to next provider",
        )

    if isinstance(error, ProviderQuotaError):
        if error.is_retryable and error.retry_after_seconds:
            return ClassifiedError(
                action=ErrorAction.RETRY,
                error=error,
                reason=f"Rate limit on {error.provider}: retry after {error.retry_after_seconds}s",
                max_retries=3,
            )
        return ClassifiedError(
            action=ErrorAction.FAILOVER,
            error=error,
            reason=f"Quota exhausted on {error.provider}: failover",
        )

    if isinstance(error, ProviderTransientError):
        return ClassifiedError(
            action=ErrorAction.RETRY,
            error=error,
            reason=f"Transient error on {error.provider}: bounded retry then failover",
            max_retries=2,
        )

    if isinstance(error, ProviderResponseError):
        if getattr(error, "is_retryable", True):
            return ClassifiedError(
                action=ErrorAction.RETRY,
                error=error,
                reason=f"Malformed response from {error.provider}: one repair retry",
                max_retries=1,
            )
        return ClassifiedError(
            action=ErrorAction.FAILOVER,
            error=error,
            reason=f"Non-retryable rejected request on {error.provider}: failover",
        )

    if isinstance(error, ProviderSafetyRefusalError):
        return ClassifiedError(
            action=ErrorAction.SURFACE,
            error=error,
            reason=f"Safety refusal from {error.provider}: do not bypass by switching",
        )

    if isinstance(error, ProviderUnavailableError):
        return ClassifiedError(
            action=ErrorAction.SKIP,
            error=error,
            reason=f"Provider {error.provider} unavailable: skip to next",
        )

    if isinstance(error, ProviderError):
        # Generic provider error — failover eligible
        if error.is_failover_eligible:
            return ClassifiedError(
                action=ErrorAction.FAILOVER,
                error=error,
                reason=f"Provider error on {error.provider}: failover",
            )
        return ClassifiedError(
            action=ErrorAction.SURFACE,
            error=error,
            reason=f"Non-failover provider error: {error.safe_detail}",
        )

    # Non-provider errors should NOT trigger failover
    if isinstance(error, (ToolError, PolicyError, ActionValidationError)):
        return ClassifiedError(
            action=ErrorAction.SURFACE,
            error=error,
            reason=f"Application error (not provider): {type(error).__name__}",
        )

    # Unknown error — surface to avoid masking bugs
    return ClassifiedError(
        action=ErrorAction.SURFACE,
        error=error,
        reason=f"Unclassified error: {type(error).__name__}",
    )
