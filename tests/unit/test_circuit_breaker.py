"""Unit tests for the circuit breaker."""

import time
from unittest.mock import patch

from torq_code.gateway.circuit_breaker import CircuitBreaker, CircuitState


class TestCircuitBreaker:
    """Test circuit breaker state machine."""

    def test_starts_closed(self):
        cb = CircuitBreaker(provider_name="test")
        assert cb.state == CircuitState.CLOSED
        assert cb.is_available

    def test_opens_after_threshold(self):
        cb = CircuitBreaker(provider_name="test", failure_threshold=3)
        cb.record_failure()
        cb.record_failure()
        assert cb.state == CircuitState.CLOSED  # Not yet

        cb.record_failure()
        assert cb.state == CircuitState.OPEN  # Now open
        assert not cb.is_available

    def test_success_resets_count(self):
        cb = CircuitBreaker(provider_name="test", failure_threshold=3)
        cb.record_failure()
        cb.record_failure()
        cb.record_success()

        # Should be back to closed with zero count
        assert cb.state == CircuitState.CLOSED
        cb.record_failure()
        assert cb.state == CircuitState.CLOSED  # Only 1 failure now

    def test_half_open_after_timeout(self):
        cb = CircuitBreaker(provider_name="test", failure_threshold=1, reset_timeout_seconds=0.1)
        cb.record_failure()
        assert cb.state == CircuitState.OPEN

        # Wait for reset timeout
        time.sleep(0.15)
        assert cb.state == CircuitState.HALF_OPEN
        assert cb.is_available

    def test_half_open_success_closes(self):
        cb = CircuitBreaker(provider_name="test", failure_threshold=1, reset_timeout_seconds=0.1)
        cb.record_failure()
        time.sleep(0.15)
        assert cb.state == CircuitState.HALF_OPEN

        cb.record_success()
        assert cb.state == CircuitState.CLOSED

    def test_half_open_failure_reopens(self):
        cb = CircuitBreaker(provider_name="test", failure_threshold=1, reset_timeout_seconds=0.1)
        cb.record_failure()
        time.sleep(0.15)
        assert cb.state == CircuitState.HALF_OPEN

        cb.record_failure()
        assert cb.state == CircuitState.OPEN

    def test_reset_clears_all(self):
        cb = CircuitBreaker(provider_name="test", failure_threshold=1)
        cb.record_failure()
        assert cb.state == CircuitState.OPEN

        cb.reset()
        assert cb.state == CircuitState.CLOSED
        assert cb.is_available

    def test_status_display(self):
        cb = CircuitBreaker(provider_name="gemini")
        status = cb.get_status()
        assert status["provider"] == "gemini"
        assert status["state"] == "closed"
        assert "failure_count" in status
