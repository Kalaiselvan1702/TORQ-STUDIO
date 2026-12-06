"""Sandboxed QA test runner and deterministic QAPolicyEvaluator."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict

from torq_code.errors import SandboxNotAvailableError
from torq_studio.development.command_policy import CommandPolicy
from torq_studio.development.sandbox_runner import SandboxRunner
from torq_studio.errors import CommandPolicyError, WorkspaceSecurityError
from torq_studio.quality.artifact_checks import build_workspace_reader
from torq_studio.quality.contracts import (
    QUALITY_CONTRACT_VERSION,
    QATestCase,
    QATestPlan,
    QAVerdict,
    QAVerificationStatus,
    TestImplementationRequest,
)

if TYPE_CHECKING:
    from pathlib import Path

    from torq_studio.development.contracts import CommandExecutionResult, StructuredCommandRequest

_PYTEST_SUMMARY_TOKEN_RE = re.compile(r"(\d+)\s+(passed|failed|skipped|errors|error)")
_UNITTEST_RAN_RE = re.compile(r"Ran\s+(\d+)\s+test")
_UNITTEST_FAIL_RE = re.compile(r"(failures|errors)=(\d+)")


class QAPolicyConfig(BaseModel):
    """Versioned configurable rules governing honest QA verdict evaluation."""

    model_config = ConfigDict(frozen=True)

    policy_version: str = QUALITY_CONTRACT_VERSION
    max_commands: int = 8
    allow_unauthorized_skips: bool = False
    require_sandbox_available: bool = True
    require_commands_executed: bool = True


@dataclass
class ParsedCounts:
    """Actual test case counts extracted strictly from command output."""

    passed: int = 0
    failed: int = 0
    skipped: int = 0


def parse_test_counts_from_result(result: CommandExecutionResult) -> ParsedCounts:
    """Parse pytest/unittest/generic test counts from stdout/stderr without fabricating numbers."""
    combined = f"{result.stdout}\n{result.stderr}"
    passed = 0
    failed = 0
    skipped = 0

    matches = _PYTEST_SUMMARY_TOKEN_RE.findall(combined)
    if matches:
        for num_str, kind in matches:
            count = int(num_str)
            if kind == "passed":
                passed = max(passed, count)
            elif kind in {"failed", "error", "errors"}:
                failed = max(failed, count)
            elif kind == "skipped":
                skipped = max(skipped, count)
        if not result.validation_passed and failed == 0:
            failed = 1
        return ParsedCounts(passed=passed, failed=failed, skipped=skipped)

    ran_match = _UNITTEST_RAN_RE.search(combined)
    if ran_match:
        ran = int(ran_match.group(1))
        fail_total = sum(int(num) for _, num in _UNITTEST_FAIL_RE.findall(combined))
        if not result.validation_passed and fail_total == 0:
            fail_total = 1
        return ParsedCounts(
            passed=max(0, ran - fail_total),
            failed=fail_total,
            skipped=0,
        )

    # Non-pytest/static command (e.g. ruff/mypy/py_compile): treat clean command as 1 passed check
    if result.validation_passed:
        return ParsedCounts(passed=1, failed=0, skipped=0)
    return ParsedCounts(passed=0, failed=1, skipped=0)


@dataclass
class TestRunBatchResult:
    """Outcome of executing validated QA commands inside ``SandboxRunner``."""

    __test__ = False

    commands_executed: list[StructuredCommandRequest] = field(default_factory=list)
    command_results: list[CommandExecutionResult] = field(default_factory=list)
    passed_count: int = 0
    failed_count: int = 0
    skipped_count: int = 0
    blocked_count: int = 0
    failures: list[str] = field(default_factory=list)
    blocked_reasons: list[str] = field(default_factory=list)
    docker_available: bool = True
    environment_summary: dict[str, Any] = field(default_factory=dict)


class TestRunner:
    """Executes policy-validated QA/diagnostic commands sequentially inside Docker."""

    __test__ = False

    def __init__(
        self,
        *,
        command_policy: CommandPolicy | None = None,
        sandbox_runner_factory: Any | None = None,
        allow_studio_repo_root: bool = False,
        max_commands: int = 8,
    ) -> None:
        self.command_policy = command_policy or CommandPolicy()
        self.sandbox_runner_factory = sandbox_runner_factory
        self.allow_studio_repo_root = allow_studio_repo_root
        self.max_commands = max_commands

    def _build_sandbox(self, workspace_root: str | Path) -> tuple[SandboxRunner, Any]:
        policy, guard, _ = build_workspace_reader(
            workspace_root,
            allow_studio_repo_root=self.allow_studio_repo_root,
        )
        if self.sandbox_runner_factory is not None:
            runner = self.sandbox_runner_factory(self.command_policy, guard, policy)
        else:
            runner = SandboxRunner(self.command_policy, guard)
        return runner, guard

    async def run_commands(
        self,
        workspace_root: str | Path,
        requests: list[StructuredCommandRequest],
    ) -> TestRunBatchResult:
        """Validate and sequentially run permitted QA/diagnostic commands in Docker."""
        runner, guard = self._build_sandbox(workspace_root)
        env_summary = runner.probe_isolation_capabilities()

        available = await runner.is_available()
        if not available:
            return TestRunBatchResult(
                blocked_count=max(1, len(requests)),
                blocked_reasons=[
                    "Isolated Docker sandbox runtime is unavailable; commands cannot execute."
                ],
                docker_available=False,
                environment_summary=env_summary,
            )

        if len(requests) > self.max_commands:
            return TestRunBatchResult(
                blocked_count=len(requests) - self.max_commands,
                blocked_reasons=[
                    f"Requested {len(requests)} commands exceeds max_commands "
                    f"budget ({self.max_commands})."
                ],
                docker_available=True,
                environment_summary=env_summary,
            )

        executed: list[StructuredCommandRequest] = []
        results: list[CommandExecutionResult] = []
        passed = 0
        failed = 0
        skipped = 0
        blocked = 0
        failures: list[str] = []
        blocked_reasons: list[str] = []

        for req in requests:
            try:
                self.command_policy.validate_request(req, guard)
            except (CommandPolicyError, WorkspaceSecurityError) as exc:
                blocked += 1
                blocked_reasons.append(f"Command blocked by policy ({req.executable}): {exc}")
                continue

            try:
                res = await runner.execute_command(req)
            except SandboxNotAvailableError as exc:
                blocked += 1
                blocked_reasons.append(f"Sandbox unavailable during '{req.executable}': {exc}")
                continue

            executed.append(req)
            results.append(res)
            counts = parse_test_counts_from_result(res)
            passed += counts.passed
            failed += counts.failed
            skipped += counts.skipped

            if not res.validation_passed:
                snippet = (res.stderr or res.stdout or f"exit_code={res.exit_code}")[-1500:]
                # Detect missing tool/dependency inside container
                lower_out = snippet.lower()
                if "no module named" in lower_out or "command not found" in lower_out:
                    blocked += 1
                    cmd_str = f"{req.executable} {' '.join(req.arguments)}"
                    blocked_reasons.append(
                        f"Missing test dependency/executable for '{cmd_str}': {snippet}"
                    )
                else:
                    failures.append(
                        f"Command '{res.executable} {' '.join(res.sanitized_arguments)}' "
                        f"failed (exit_code={res.exit_code}, timed_out={res.timed_out}): {snippet}"
                    )

        return TestRunBatchResult(
            commands_executed=executed,
            command_results=results,
            passed_count=passed,
            failed_count=failed,
            skipped_count=skipped,
            blocked_count=blocked,
            failures=failures,
            blocked_reasons=blocked_reasons,
            docker_available=True,
            environment_summary=env_summary,
        )


class QAPolicyEvaluator:
    """Computes an honest deterministic ``QAVerdict`` from real command evidence."""

    def __init__(self, config: QAPolicyConfig | None = None) -> None:
        self.config = config or QAPolicyConfig()

    def evaluate(
        self,
        *,
        test_plan: QATestPlan,
        batch: TestRunBatchResult,
        test_implementation_requests: list[TestImplementationRequest] = (),  # type: ignore[assignment]
    ) -> tuple[QAVerdict, list[QATestCase]]:
        """Derive honest test-case statuses and overall ``QAVerdict`` strictly from evidence."""
        updated_cases: list[QATestCase] = []
        has_blocked = batch.blocked_count > 0 or not batch.docker_available
        has_failures = batch.failed_count > 0 or bool(batch.failures)
        has_executed = bool(batch.command_results)

        for tc in test_plan.test_cases:
            if not batch.docker_available or (batch.blocked_count > 0 and not has_executed):
                status = QAVerificationStatus.BLOCKED
            elif has_failures:
                status = QAVerificationStatus.FAILED
            elif batch.skipped_count > 0 and not self.config.allow_unauthorized_skips:
                status = QAVerificationStatus.SKIPPED
            elif has_executed and batch.passed_count > 0 and not has_blocked:
                status = QAVerificationStatus.PASSED
            else:
                status = QAVerificationStatus.PENDING
            updated_cases.append(tc.model_copy(update={"verification_status": status}))

        if not batch.docker_available:
            return QAVerdict.BLOCKED, updated_cases
        if has_failures:
            return QAVerdict.FAILED, updated_cases
        if has_blocked:
            return (
                QAVerdict.PARTIALLY_PASSED if batch.passed_count > 0 else QAVerdict.BLOCKED,
                updated_cases,
            )
        if not has_executed:
            return QAVerdict.INCONCLUSIVE, updated_cases
        if batch.skipped_count > 0 and not self.config.allow_unauthorized_skips:
            return QAVerdict.PARTIALLY_PASSED, updated_cases
        if test_implementation_requests:
            return QAVerdict.PARTIALLY_PASSED, updated_cases
        if batch.passed_count > 0:
            return QAVerdict.PASSED, updated_cases
        return QAVerdict.INCONCLUSIVE, updated_cases


__all__ = [
    "ParsedCounts",
    "QAPolicyConfig",
    "QAPolicyEvaluator",
    "TestRunBatchResult",
    "TestRunner",
    "parse_test_counts_from_result",
]
