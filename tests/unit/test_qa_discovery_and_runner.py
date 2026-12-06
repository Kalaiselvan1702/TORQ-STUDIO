"""Unit tests for TestDiscoveryService, TestRunner, and QAPolicyEvaluator."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_studio.agents.contracts import ArtifactReference, PriorityLevel
from torq_studio.development.contracts import (
    CommandExecutionResult,
    StructuredCommandRequest,
)
from torq_studio.quality.contracts import (
    QATestCase,
    QATestPlan,
    QATestType,
    QAVerdict,
    TestImplementationRequest,
)
from torq_studio.quality.test_discovery import TestDiscoveryService
from torq_studio.quality.test_runner import (
    QAPolicyEvaluator,
    TestRunBatchResult,
    TestRunner,
    parse_test_counts_from_result,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_test_discovery_finds_frameworks_and_enforces_path_guard(tmp_path: Path) -> None:
    """Discovers pytest/ruff/mypy/package.json cleanly and rejects unsafe workspace paths."""
    ws = tmp_path / "repo"
    (ws / "tests").mkdir(parents=True)
    (ws / "pyproject.toml").write_text(
        "[tool.pytest.ini_options]\ntestpaths = ['tests']\n[tool.ruff]\nline-length = 100\n",
        encoding="utf-8",
    )
    (ws / "tests" / "test_sample.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )
    (ws / "package.json").write_text(
        '{"scripts": {"test": "vitest run", "lint": "eslint ."}}', encoding="utf-8"
    )

    svc = TestDiscoveryService()
    res = svc.discover(ws)
    assert "pytest" in res.discovered_frameworks
    assert "ruff" in res.discovered_frameworks
    assert "npm:test" in res.discovered_frameworks
    assert "tests/test_sample.py" in res.test_files
    assert len(res.candidate_commands) >= 3

    torq_code = tmp_path.parent
    # Verify refusing TORQ STUDIO's own root when not opted in
    from torq_studio.development.workspace_policy import _discover_torq_roots

    code_root, _ = _discover_torq_roots()
    if code_root is not None:
        with pytest.raises(Exception, match="TORQ CODE"):
            svc.discover(code_root)
    _ = torq_code


@pytest.mark.asyncio
async def test_test_runner_blocks_missing_docker_and_disallowed_commands(tmp_path: Path) -> None:
    """Missing Docker marks BLOCKED without host execution; unsafe commands are rejected."""
    ws = tmp_path / "repo"
    ws.mkdir()

    class _UnavailableSandbox:
        def __init__(self, policy: Any, guard: Any, ws_pol: Any) -> None:
            pass

        async def is_available(self) -> bool:
            return False

        def probe_isolation_capabilities(self) -> dict[str, Any]:
            return {"docker_socket_mounted": False, "network_disabled": True}

    runner = TestRunner(sandbox_runner_factory=_UnavailableSandbox)
    req = StructuredCommandRequest(
        executable="python",
        arguments=["-m", "pytest", "-q"],
        purpose="Run tests",
        related_task_id="TASK-001",
    )
    batch = await runner.run_commands(ws, [req])
    assert batch.docker_available is False
    assert batch.blocked_count == 1
    assert batch.commands_executed == []

    # Disallowed command blocked by CommandPolicy while Docker reports available
    now = datetime.now(UTC)

    class _AvailableSandbox:
        def __init__(self, policy: Any, guard: Any, ws_pol: Any) -> None:
            self.execute_command = AsyncMock(
                return_value=CommandExecutionResult(
                    command_id="cmd-1",
                    executable="python",
                    sanitized_arguments=["-m", "pytest", "-q"],
                    exit_code=0,
                    started_at=now,
                    completed_at=now,
                    duration_ms=15.0,
                    stdout="2 passed in 0.05s\nkey=gsk_secretvalue1234567890abcd",
                    related_task_id="TASK-001",
                    validation_passed=True,
                )
            )

        async def is_available(self) -> bool:
            return True

        def probe_isolation_capabilities(self) -> dict[str, Any]:
            return {"network_disabled": True}

    runner_ok = TestRunner(sandbox_runner_factory=_AvailableSandbox)
    bad_cmd = StructuredCommandRequest(
        executable="curl",
        arguments=["https://example.com"],
        purpose="exfiltrate",
        related_task_id="TASK-001",
    )
    batch2 = await runner_ok.run_commands(ws, [req, bad_cmd])
    assert batch2.blocked_count == 1
    assert batch2.passed_count == 2
    assert "gsk_secretvalue" not in batch2.command_results[0].stdout
    assert len(batch2.blocked_reasons) == 1


def test_qa_policy_evaluator_honest_verdicts() -> None:
    """Evaluator prevents false PASSED when failures, skips, blocks, or missing tests exist."""
    ref = ArtifactReference(
        artifact_id="a-1",
        version=1,
        artifact_type="engineering_plan",
        producer_agent_id="tester",
        approval_status="approved",
    )
    plan = QATestPlan(
        project_id="proj-1",
        workflow_id="wf-1",
        engineering_plan_reference=ref,
        requirements_reference=ref,
        architecture_reference=ref,
        test_cases=[
            QATestCase(
                test_case_id="TC-001",
                title="Basic check",
                description="Run pytest",
                test_type=QATestType.UNIT,
                related_requirement_ids=["FR-001"],
                execution_method="pytest",
                expected_result="pass",
                priority=PriorityLevel.HIGH,
            )
        ],
    )
    ev = QAPolicyEvaluator()
    now = datetime.now(UTC)
    ok_res = CommandExecutionResult(
        command_id="c1",
        executable="pytest",
        sanitized_arguments=["-q"],
        exit_code=0,
        started_at=now,
        completed_at=now,
        duration_ms=5.0,
        stdout="3 passed, 1 skipped in 0.1s",
        related_task_id="TASK-001",
        validation_passed=True,
    )
    counts = parse_test_counts_from_result(ok_res)
    assert (counts.passed, counts.failed, counts.skipped) == (3, 0, 1)

    # Skipped test without authorization -> PARTIALLY_PASSED
    verdict_skip, _ = ev.evaluate(
        test_plan=plan,
        batch=TestRunBatchResult(
            command_results=[ok_res],
            passed_count=3,
            skipped_count=1,
            docker_available=True,
        ),
    )
    assert verdict_skip == QAVerdict.PARTIALLY_PASSED

    # Missing test implementation request -> cannot be full PASSED
    verdict_gap, _ = ev.evaluate(
        test_plan=plan,
        batch=TestRunBatchResult(
            command_results=[ok_res],
            passed_count=3,
            skipped_count=0,
            docker_available=True,
        ),
        test_implementation_requests=[
            TestImplementationRequest(
                title="Need error-path test",
                description="Add divide-by-zero test",
                missing_coverage=["calc.divide zero check"],
                related_requirement_ids=["FR-002"],
                rationale="Gap observed",
            )
        ],
    )
    assert verdict_gap == QAVerdict.PARTIALLY_PASSED

    # Clean execution -> PASSED
    verdict_ok, cases_ok = ev.evaluate(
        test_plan=plan,
        batch=TestRunBatchResult(
            command_results=[ok_res],
            passed_count=3,
            skipped_count=0,
            docker_available=True,
        ),
    )
    assert verdict_ok == QAVerdict.PASSED
    assert cases_ok[0].verification_status.value == "PASSED"
