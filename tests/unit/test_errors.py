"""Unit tests for the error taxonomy and error classifier."""

import pytest

from torq_code.errors import (
    ProviderAuthError,
    ProviderQuotaError,
    ProviderResponseError,
    ProviderSafetyRefusalError,
    ProviderTransientError,
    ProviderUnavailableError,
    ToolExecutionError,
    PolicyError,
    ActionValidationError,
    PathTraversalError,
)
from torq_code.gateway.error_classifier import ErrorAction, classify_error


class TestErrorClassification:
    """Test that errors are classified correctly for failover."""

    def test_auth_error_skips_provider(self):
        err = ProviderAuthError("bad key", provider="gemini")
        result = classify_error(err)
        assert result.action == ErrorAction.SKIP

    def test_quota_error_failover(self):
        err = ProviderQuotaError("quota exhausted", provider="gemini")
        result = classify_error(err)
        assert result.action == ErrorAction.FAILOVER

    def test_quota_error_with_short_retry(self):
        """Short retry-after should allow one retry before failover."""
        err = ProviderQuotaError(
            "rate limit", provider="gemini", retry_after_seconds=3.0
        )
        result = classify_error(err)
        assert result.action == ErrorAction.RETRY
        assert result.max_retries >= 1

    def test_transient_error_retries(self):
        err = ProviderTransientError("503 error", provider="gemini")
        result = classify_error(err)
        assert result.action == ErrorAction.RETRY
        assert result.max_retries >= 1

    def test_response_error_retries_once(self):
        err = ProviderResponseError("bad json", provider="groq")
        result = classify_error(err)
        assert result.action == ErrorAction.RETRY
        assert result.max_retries == 1

    def test_safety_refusal_surfaces(self):
        """Safety refusals must NOT trigger failover."""
        err = ProviderSafetyRefusalError("blocked", provider="gemini")
        result = classify_error(err)
        assert result.action == ErrorAction.SURFACE

    def test_unavailable_skips(self):
        err = ProviderUnavailableError("not running", provider="ollama")
        result = classify_error(err)
        assert result.action == ErrorAction.SKIP

    def test_tool_error_surfaces(self):
        """Tool errors should NOT trigger provider failover."""
        err = ToolExecutionError("file not found")
        result = classify_error(err)
        assert result.action == ErrorAction.SURFACE

    def test_policy_error_surfaces(self):
        """Policy errors should NOT trigger provider failover."""
        err = PolicyError("approval required")
        result = classify_error(err)
        assert result.action == ErrorAction.SURFACE

    def test_validation_error_surfaces(self):
        err = ActionValidationError("invalid schema")
        result = classify_error(err)
        assert result.action == ErrorAction.SURFACE

    def test_unknown_error_surfaces(self):
        err = RuntimeError("unexpected")
        result = classify_error(err)
        assert result.action == ErrorAction.SURFACE


class TestErrorProperties:
    """Test error taxonomy properties."""

    def test_provider_error_has_provider(self):
        err = ProviderAuthError("bad key", provider="gemini")
        assert err.provider == "gemini"

    def test_auth_error_not_retryable(self):
        err = ProviderAuthError("bad key", provider="gemini")
        assert not err.is_retryable
        assert err.is_failover_eligible

    def test_safety_refusal_not_failover_eligible(self):
        err = ProviderSafetyRefusalError("blocked", provider="gemini")
        assert not err.is_retryable
        assert not err.is_failover_eligible

    def test_safe_detail_no_secrets(self):
        err = ProviderAuthError("API key sk-12345 is invalid", provider="gemini")
        # safe_detail should not contain the actual key
        assert "sk-12345" not in (err.safe_detail or "")

    def test_path_traversal_error(self):
        err = PathTraversalError("path escapes workspace")
        assert isinstance(err, Exception)
