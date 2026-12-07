"""Execution budget contracts and runtime enforcement for TORQ STUDIO agents."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from torq_studio.errors import AgentExecutionError

if TYPE_CHECKING:
    from torq_studio.config import StudioSettings


class ExecutionBudget(BaseModel):
    """Conservative, validated execution bounds for a single agent invocation."""

    max_iterations: int = Field(default=25, ge=1, le=100)
    max_tool_calls: int = Field(default=60, ge=0, le=200)
    max_wall_clock_seconds: float = Field(default=900.0, ge=1.0, le=3600.0)
    request_timeout_seconds: float = Field(default=180.0, ge=1.0, le=1800.0)
    max_schema_repair_attempts: int = Field(default=1, ge=0, le=3)
    max_context_chars: int = Field(default=96_000, ge=256, le=300_000)
    max_output_tokens: int | None = Field(default=None, ge=64, le=131_072)

    def clamp_to_global(self, settings: StudioSettings) -> ExecutionBudget:
        """Clamp agent-requested limits so global Studio safety caps are never exceeded."""
        return ExecutionBudget(
            max_iterations=min(self.max_iterations, settings.studio_max_agent_iterations),
            max_tool_calls=self.max_tool_calls,
            max_wall_clock_seconds=min(
                self.max_wall_clock_seconds,
                float(settings.agent_execution_timeout_seconds),
            ),
            request_timeout_seconds=min(
                self.request_timeout_seconds,
                float(settings.model_request_timeout_seconds),
            ),
            max_schema_repair_attempts=min(
                self.max_schema_repair_attempts,
                settings.max_repair_attempts,
            ),
            max_context_chars=self.max_context_chars,
            max_output_tokens=self.max_output_tokens,
        )


class BudgetExhaustedError(AgentExecutionError):
    """Raised when an execution exceeds iteration, tool-call, or repair bounds."""


class ExecutionTimeoutError(AgentExecutionError):
    """Raised when an execution exceeds its wall-clock time budget."""


class BudgetTracker:
    """Mutable per-execution tracker enforcing ``ExecutionBudget`` limits."""

    def __init__(self, budget: ExecutionBudget) -> None:
        self.budget = budget
        self.iterations_used = 0
        self.tool_calls_used = 0
        self.repairs_used = 0
        self._start_monotonic = time.monotonic()

    def elapsed_seconds(self) -> float:
        """Elapsed wall-clock time in seconds since execution start."""
        return time.monotonic() - self._start_monotonic

    def remaining_wall_clock_seconds(self) -> float:
        """Remaining wall-clock budget in seconds (clamped >= 0.0)."""
        return max(0.0, self.budget.max_wall_clock_seconds - self.elapsed_seconds())

    def check_wall_clock(self) -> None:
        """Raise ``ExecutionTimeoutError`` if wall-clock budget has expired."""
        if self.elapsed_seconds() >= self.budget.max_wall_clock_seconds:
            raise ExecutionTimeoutError(
                f"Execution exceeded wall-clock limit of {self.budget.max_wall_clock_seconds:g}s.",
                safe_detail="wall-clock timeout",
            )

    def next_request_timeout(self) -> float:
        """Return effective per-attempt timeout bounded by remaining wall-clock budget."""
        remaining = self.remaining_wall_clock_seconds()
        if remaining <= 0.0:
            raise ExecutionTimeoutError(
                f"Execution exceeded wall-clock limit of {self.budget.max_wall_clock_seconds:g}s.",
                safe_detail="wall-clock timeout",
            )
        return min(self.budget.request_timeout_seconds, remaining)

    def resolve_provider_request_timeout(self, provider_timeout: float | None = None) -> float:
        """Return per-attempt timeout respecting both provider policy and remaining wall clock."""
        remaining = self.remaining_wall_clock_seconds()
        if remaining <= 0.0:
            raise ExecutionTimeoutError(
                f"Execution exceeded wall-clock limit of {self.budget.max_wall_clock_seconds:g}s.",
                safe_detail="wall-clock timeout",
            )
        cap = (
            max(self.budget.request_timeout_seconds, float(provider_timeout))
            if provider_timeout is not None
            else self.budget.request_timeout_seconds
        )
        return min(cap, remaining)

    def consume_iteration(self) -> int:
        """Check and consume one model iteration."""
        self.check_wall_clock()
        if self.iterations_used >= self.budget.max_iterations:
            msg = (
                f"Iteration budget exhausted "
                f"({self.iterations_used}/{self.budget.max_iterations})."
            )
            raise BudgetExhaustedError(
                msg,
                safe_detail="iteration budget exhausted",
            )
        self.iterations_used += 1
        return self.iterations_used

    def consume_tool_call(self) -> int:
        """Check and consume one tool-call slot."""
        self.check_wall_clock()
        if self.tool_calls_used >= self.budget.max_tool_calls:
            msg = (
                f"Tool-call budget exhausted "
                f"({self.tool_calls_used}/{self.budget.max_tool_calls})."
            )
            raise BudgetExhaustedError(
                msg,
                safe_detail="tool-call budget exhausted",
            )
        self.tool_calls_used += 1
        return self.tool_calls_used

    def consume_repair(self) -> int:
        """Check and consume one schema-repair attempt."""
        self.check_wall_clock()
        if self.repairs_used >= self.budget.max_schema_repair_attempts:
            raise BudgetExhaustedError(
                f"Schema repair budget exhausted "
                f"({self.repairs_used}/{self.budget.max_schema_repair_attempts}).",
                safe_detail="schema repair budget exhausted",
            )
        self.repairs_used += 1
        return self.repairs_used


__all__ = [
    "BudgetExhaustedError",
    "BudgetTracker",
    "ExecutionBudget",
    "ExecutionTimeoutError",
]
