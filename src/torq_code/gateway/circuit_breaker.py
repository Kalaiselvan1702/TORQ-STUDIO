"""Circuit breaker for provider health management.

Implements the standard closed → open → half-open state machine
to prevent hammering a failing provider.
"""

from __future__ import annotations

import time
import enum
import logging
import threading
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


class CircuitState(str, enum.Enum):
    CLOSED = "closed"      # Normal operation
    OPEN = "open"          # Provider failed; block requests
    HALF_OPEN = "half_open"  # Probing recovery


@dataclass
class CircuitBreaker:
    """Per-provider circuit breaker.

    After `failure_threshold` consecutive failures, opens the circuit
    for `reset_timeout_seconds`. After the timeout, enters half-open
    state to probe recovery with a single request.
    """

    provider_name: str
    failure_threshold: int = 3
    reset_timeout_seconds: float = 60.0

    # Internal state
    _state: CircuitState = field(default=CircuitState.CLOSED, init=False)
    _failure_count: int = field(default=0, init=False)
    _last_failure_time: float = field(default=0.0, init=False)
    _last_state_change: float = field(default_factory=time.monotonic, init=False)
    _probe_in_flight: bool = field(default=False, init=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, init=False, repr=False)

    @property
    def state(self) -> CircuitState:
        """Current circuit state, checking for automatic reset."""
        with self._lock:
            if self._state == CircuitState.OPEN:
                elapsed = time.monotonic() - self._last_failure_time
                if elapsed >= self.reset_timeout_seconds:
                    self._state = CircuitState.HALF_OPEN
                    self._probe_in_flight = False
                    self._last_state_change = time.monotonic()
                    logger.info(
                        "Circuit breaker %s: OPEN -> HALF_OPEN (probing recovery after %.0fs)",
                        self.provider_name,
                        elapsed,
                    )
            return self._state

    @property
    def is_available(self) -> bool:
        """Whether requests should be attempted."""
        with self._lock:
            st = self.state
            if st == CircuitState.CLOSED:
                return True
            if st == CircuitState.HALF_OPEN:
                return not self._probe_in_flight
            return False

    def try_acquire(self) -> bool:
        """Acquire permission to run a request, enforcing single-probe in HALF_OPEN."""
        with self._lock:
            st = self.state
            if st == CircuitState.CLOSED:
                return True
            if st == CircuitState.HALF_OPEN and not self._probe_in_flight:
                self._probe_in_flight = True
                return True
            return False

    def record_success(self) -> None:
        """Record a successful request."""
        with self._lock:
            if self._state != CircuitState.CLOSED:
                logger.info(
                    "Circuit breaker %s: %s -> CLOSED (success)",
                    self.provider_name,
                    self._state.value,
                )
            self._failure_count = 0
            self._probe_in_flight = False
            self._state = CircuitState.CLOSED
            self._last_state_change = time.monotonic()

    def record_failure(self) -> None:
        """Record a failed request."""
        with self._lock:
            self._failure_count += 1
            self._last_failure_time = time.monotonic()
            self._probe_in_flight = False

            if self._state == CircuitState.HALF_OPEN:
                # Probe failed — go back to open
                self._state = CircuitState.OPEN
                self._last_state_change = time.monotonic()
                logger.warning(
                    "Circuit breaker %s: HALF_OPEN -> OPEN (probe failed)",
                    self.provider_name,
                )
            elif self._failure_count >= self.failure_threshold:
                prev = self._state
                self._state = CircuitState.OPEN
                self._last_state_change = time.monotonic()
                logger.warning(
                    "Circuit breaker %s: %s -> OPEN (failed %d times)",
                    self.provider_name,
                    prev.value,
                    self._failure_count,
                )

    def reset(self) -> None:
        """Force reset the circuit breaker."""
        with self._lock:
            self._state = CircuitState.CLOSED
            self._failure_count = 0
            self._probe_in_flight = False
            self._last_failure_time = 0.0
            self._last_state_change = time.monotonic()

    def get_status(self) -> dict[str, str | int | float]:
        """Safe status for display."""
        with self._lock:
            return {
                "provider": self.provider_name,
                "state": self.state.value,
                "failure_count": self._failure_count,
                "threshold": self.failure_threshold,
                "reset_timeout": self.reset_timeout_seconds,
            }
