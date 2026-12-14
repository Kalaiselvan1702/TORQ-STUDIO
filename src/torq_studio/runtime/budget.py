"""Execution budget contracts and runtime enforcement for TORQ STUDIO agents."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

from torq_studio.errors import AgentExecutionError

if TYPE_CHECKING:
    from torq_studio.config import StudioSettings


class ExecutionBudget(BaseModel):
    """Conservative, separated execution bounds for a single agent invocation."""

    max_iterations: int = Field(default=30, ge=1, le=100)
    max_model_requests: int = Field(default=60, ge=1, le=200)
    max_tool_calls: int = Field(default=40, ge=0, le=200)
    max_command_executions: int = Field(default=20, ge=0, le=100)
    max_wall_clock_seconds: float = Field(default=900.0, ge=1.0, le=3600.0)
    request_timeout_seconds: float = Field(default=180.0, ge=1.0, le=1800.0)
    max_schema_repair_attempts: int = Field(default=2, ge=0, le=3)
    max_duplicate_tool_calls: int = Field(default=3, ge=1, le=20)
    max_consecutive_no_progress_turns: int = Field(default=6, ge=2, le=30)
    max_context_chars: int = Field(default=96_000, ge=256, le=300_000)
    max_output_tokens: int | None = Field(default=None, ge=64, le=131_072)

    def clamp_to_global(self, settings: StudioSettings) -> ExecutionBudget:
        """Clamp agent-requested limits so global Studio safety caps are never exceeded."""
        clamped_iters = min(
            self.max_iterations,
            settings.max_agent_iterations,
            settings.studio_max_agent_iterations,
        )
        return ExecutionBudget(
            max_iterations=clamped_iters,
            max_model_requests=min(
                max(self.max_model_requests, clamped_iters),
                max(clamped_iters * 2, int(settings.studio_max_agent_iterations) * 2),
            ),
            max_tool_calls=min(
                self.max_tool_calls,
                settings.max_tool_calls_per_execution,
            ),
            max_command_executions=min(
                self.max_command_executions,
                int(getattr(settings, "max_command_executions_per_task", 20) or 20),
            ),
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
                settings.studio_schema_repair_attempts,
            ),
            max_duplicate_tool_calls=self.max_duplicate_tool_calls,
            max_consecutive_no_progress_turns=self.max_consecutive_no_progress_turns,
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
        self.model_requests_used = 0
        self.tool_calls_used = 0
        self.tool_calls_failed = 0
        self.duplicate_tool_calls = 0
        self.command_executions_used = 0
        self.repairs_used = 0
        self.no_progress_turns = 0
        self.progress_events: list[dict[str, str]] = []
        self._start_monotonic = time.monotonic()

    def consume_model_request(self) -> int:
        """Track actual gateway inference calls independently of reasoning iterations."""
        self.check_wall_clock()
        effective_cap = max(self.budget.max_model_requests, self.budget.max_iterations + self.budget.max_schema_repair_attempts)
        if self.model_requests_used >= effective_cap:
            raise BudgetExhaustedError(
                f"Model request budget exhausted ({self.model_requests_used}/{effective_cap}).",
                safe_detail="model request budget exhausted",
            )
        self.model_requests_used += 1
        return self.model_requests_used

    def consume_command_execution(self) -> int:
        """Track sandbox command runs separately from model tool calls."""
        self.check_wall_clock()
        if self.command_executions_used >= self.budget.max_command_executions:
            raise BudgetExhaustedError(
                f"Command execution budget exhausted ({self.command_executions_used}/{self.budget.max_command_executions}).",
                safe_detail="command budget exhausted",
            )
        self.command_executions_used += 1
        return self.command_executions_used

    def record_progress(self, kind: str, detail: str = "") -> None:
        """Record concrete forward progress and reset consecutive no-progress counter."""
        self.no_progress_turns = 0
        self.progress_events.append({"kind": kind, "detail": detail[:160]})
        if len(self.progress_events) > 50:
            del self.progress_events[:-50]

    def record_tool_outcome(
        self,
        *,
        tool_name: str,
        success: bool,
        is_duplicate: bool = False,
        action_sig: str = "",
    ) -> None:
        """Update failure/duplicate counters and detect repeated no-progress tool loops."""
        if not success:
            self.tool_calls_failed += 1
        if is_duplicate:
            self.duplicate_tool_calls += 1
            self.no_progress_turns += 1
            if self.duplicate_tool_calls >= self.budget.max_duplicate_tool_calls:
                raise BudgetExhaustedError(
                    f"Repeated no-progress loop detected: duplicate tool call '{tool_name}' "
                    f"({action_sig[:80]}) repeated {self.duplicate_tool_calls}/"
                    f"{self.budget.max_duplicate_tool_calls} times.",
                    safe_detail="no_progress_loop",
                )
        elif not success:
            self.no_progress_turns += 1
        else:
            self.record_progress("tool_read", tool_name)

        if self.no_progress_turns >= self.budget.max_consecutive_no_progress_turns:
            raise BudgetExhaustedError(
                f"Consecutive no-progress loop detected after {self.no_progress_turns} turns "
                f"(last tool: '{tool_name}').",
                safe_detail="no_progress_loop",
            )

    def to_summary(self) -> dict[str, Any]:
        """Return structured non-overlapping telemetry summary of all budget dimensions."""
        return {
            "iterations_used": self.iterations_used,
            "max_iterations": self.budget.max_iterations,
            "model_requests_used": self.model_requests_used,
            "max_model_requests": self.budget.max_model_requests,
            "tool_calls_used": self.tool_calls_used,
            "max_tool_calls": self.budget.max_tool_calls,
            "tool_calls_failed": self.tool_calls_failed,
            "duplicate_tool_calls": self.duplicate_tool_calls,
            "command_executions_used": self.command_executions_used,
            "max_command_executions": self.budget.max_command_executions,
            "repairs_used": self.repairs_used,
            "max_schema_repair_attempts": self.budget.max_schema_repair_attempts,
            "no_progress_turns": self.no_progress_turns,
            "progress_count": len(self.progress_events),
        }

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
