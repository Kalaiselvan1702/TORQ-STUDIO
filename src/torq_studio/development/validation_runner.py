"""Bounded sandbox validation command runner and failure digest builder."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from torq_code.errors import SandboxNotAvailableError
from torq_studio.errors import CommandPolicyError

if TYPE_CHECKING:
    from torq_studio.development.contracts import CommandExecutionResult, StructuredCommandRequest
    from torq_studio.development.sandbox_runner import SandboxRunner


_RECOVERABLE_POLICY_DETAILS = frozenset(
    {
        "command_timeout_exceeds_policy",
        "recoverable_command_format",
        "recoverable_python_syntax",
        "disallowed python module",
        "ruff --fix blocked",
        "ruff subcommand blocked",
        "missing module",
        "missing npm subcommand",
        "missing git subcommand",
    }
)


@dataclass
class ValidationBatchOutcome:
    """Aggregated outcome of running bounded sandbox validation commands."""

    all_passed: bool
    results: list[CommandExecutionResult] = field(default_factory=list)
    failure_summary: list[str] = field(default_factory=list)
    security_violation: bool = False
    timeout_policy_violation: bool = False
    recoverable_policy_violation: bool = False
    sandbox_unavailable: bool = False


class ValidationRunner:
    """Runs bounded sequences of ``StructuredCommandRequest`` inside ``SandboxRunner``."""

    def __init__(self, sandbox_runner: SandboxRunner, *, max_commands: int = 20) -> None:
        self.sandbox_runner = sandbox_runner
        self.max_commands = max_commands

    async def run_validation_commands(
        self,
        commands: list[StructuredCommandRequest],
    ) -> ValidationBatchOutcome:
        """Execute up to ``max_commands`` validation requests cleanly and summarize results."""
        if len(commands) > self.max_commands:
            return ValidationBatchOutcome(
                all_passed=False,
                failure_summary=[
                    f"Command count ({len(commands)}) exceeds task budget ({self.max_commands})."
                ],
                security_violation=False,
            )

        results: list[CommandExecutionResult] = []
        failures: list[str] = []
        for req in commands:
            try:
                res = await self.sandbox_runner.execute_command(req)
            except CommandPolicyError as exc:
                detail = str(getattr(exc, "safe_detail", None) or "")
                is_timeout_mismatch = detail == "command_timeout_exceeds_policy"
                is_recoverable = (not is_timeout_mismatch) and (
                    detail in _RECOVERABLE_POLICY_DETAILS
                )
                return ValidationBatchOutcome(
                    all_passed=False,
                    results=results,
                    failure_summary=[f"Command policy violation: {exc}"],
                    security_violation=not (is_timeout_mismatch or is_recoverable),
                    timeout_policy_violation=is_timeout_mismatch,
                    recoverable_policy_violation=is_recoverable,
                )
            except SandboxNotAvailableError as exc:
                return ValidationBatchOutcome(
                    all_passed=False,
                    results=results,
                    failure_summary=[f"Sandbox unavailable: {exc}"],
                    sandbox_unavailable=True,
                )

            results.append(res)
            if not res.validation_passed:
                snippet = (res.stderr or res.stdout or f"exit_code={res.exit_code}")[-2000:]
                failures.append(
                    f"Command '{res.executable} {' '.join(res.sanitized_arguments)}' "
                    f"failed (exit_code={res.exit_code}, timed_out={res.timed_out}): {snippet}"
                )

        return ValidationBatchOutcome(
            all_passed=len(failures) == 0,
            results=results,
            failure_summary=failures,
        )


__all__ = ["ValidationBatchOutcome", "ValidationRunner"]
