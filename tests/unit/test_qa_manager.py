"""Unit tests for QAManager prerequisites, Docker execution integration, and reporting."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools.registry import create_default_registry
from torq_studio.agents.registration import register_phase6_specialists
from torq_studio.config import StudioSettings
from torq_studio.development.contracts import (
    CommandExecutionResult,
    DeveloperExecutionReport,
    ExecutionOutcomeStatus,
)
from torq_studio.errors import QualityPolicyError
from torq_studio.orchestration.approval_manager import ApprovalManager
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import (
    StageDefinition,
    WorkflowDefinition,
    WorkItem,
)
from torq_studio.orchestration.orchestrator import FactoryOrchestrator
from torq_studio.orchestration.scheduler import AgentScheduler
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore
from torq_studio.quality.contracts import QA_ENGINEER_ID, CodeReviewReport, QAVerdict, ReviewVerdict
from torq_studio.quality.qa_manager import QAManager

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.asyncio
async def test_qa_manager_blocks_on_unapproved_review_and_runs_sandbox_qa(tmp_path: Path) -> None:
    """QAManager rejects blocking reviews, persists QATestPlan, and runs sandboxed tests."""
    ws = tmp_path / "app"
    (ws / "tests").mkdir(parents=True)
    (ws / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (ws / "tests" / "test_calc.py").write_text(
        "from calc import add\ndef test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )

    settings = StudioSettings(studio_db_path=tmp_path / "studio.db")
    tools = create_default_registry()
    gateway = ModelGateway(settings)

    reg = register_phase6_specialists(settings=settings, gateway=gateway, tool_registry=tools)
    store = FactoryStore(settings=settings)
    art_store = ArtifactStore(store, settings=settings)
    bus = WorkflowEventBus(store)
    approvals = ApprovalManager(store, art_store, bus)
    scheduler = AgentScheduler(reg, store, bus, settings)
    orch = FactoryOrchestrator(
        settings=settings,
        store=store,
        artifact_store=art_store,
        registry=reg,
        event_bus=bus,
        approval_manager=approvals,
        scheduler=scheduler,
    )
    proj = orch.create_project(name="QAApp", workspace_root=str(ws))
    defn = WorkflowDefinition(
        workflow_definition_id="qa-wf",
        name="QA",
        description="QA test",
        stages=[
            StageDefinition(
                stage_id="qa_testing",
                name="QA",
                sequence=1,
                assigned_agent_id=QA_ENGINEER_ID,
            )
        ],
    )
    wi = WorkItem(
        work_item_id="wi-qa-1",
        workflow_id="placeholder",
        stage_id="qa_testing",
        title="QA",
        description="Verify calc",
        assigned_agent_id=QA_ENGINEER_ID,
    )
    run = orch.create_workflow(project_id=proj.project_id, definition=defn, work_items=[wi])

    req_e = art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="qa_testing",
        artifact_type="requirements_specification",
        producer_agent_id="ra",
        content="{}",
    )
    arch_e = art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="qa_testing",
        artifact_type="architecture_specification",
        producer_agent_id="sa",
        content="{}",
    )
    plan_e = art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="qa_testing",
        artifact_type="engineering_plan",
        producer_agent_id="ep",
        content="{}",
    )
    for e in (req_e, arch_e, plan_e):
        apr = approvals.create_approval_request(
            workflow_id=run.workflow_id,
            stage_id="qa_testing",
            artifact_id=e.artifact_id,
            artifact_version=e.version,
        )
        approvals.approve(apr.approval_id, actor_type="user", actor_id="user")
    req_e = art_store.get_artifact(req_e.artifact_id) or req_e
    arch_e = art_store.get_artifact(arch_e.artifact_id) or arch_e
    plan_e = art_store.get_artifact(plan_e.artifact_id) or plan_e

    dev_e = art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="qa_testing",
        artifact_type="developer_execution_report",
        producer_agent_id="developer_agent",
        content=json.dumps(
            DeveloperExecutionReport(
                project_id=proj.project_id,
                workflow_id=run.workflow_id,
                task_id="TASK-001",
                execution_id="d1",
                status=ExecutionOutcomeStatus.SUCCEEDED,
                implementation_summary="Done",
                execution_duration=0.1,
            ).model_dump(mode="json")
        ),
    )
    _ = dev_e

    from torq_studio.quality.artifact_checks import to_artifact_reference

    blocking_rev = CodeReviewReport(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        execution_id="rev-1",
        review_scope="core",
        engineering_plan_reference=to_artifact_reference(plan_e),
        requirements_reference=to_artifact_reference(req_e),
        architecture_reference=to_artifact_reference(arch_e),
        verdict=ReviewVerdict.CHANGES_REQUIRED,
        security_assessment="blocked",
        architecture_compliance="blocked",
    )
    rev_e = art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="qa_testing",
        artifact_type="code_review_report",
        producer_agent_id="code_reviewer",
        content=json.dumps(blocking_rev.model_dump(mode="json"), default=str),
    )

    now = datetime.now(UTC)

    class _FakeSandbox:
        def __init__(self, policy: Any, guard: Any, ws_pol: Any) -> None:
            self.execute_command = AsyncMock(
                return_value=CommandExecutionResult(
                    command_id="cmd-qa",
                    executable="python",
                    sanitized_arguments=["-m", "pytest", "-q"],
                    exit_code=0,
                    started_at=now,
                    completed_at=now,
                    duration_ms=25.0,
                    stdout="1 passed in 0.02s",
                    related_task_id="TASK-001",
                    validation_passed=True,
                )
            )

        async def is_available(self) -> bool:
            return True

        def probe_isolation_capabilities(self) -> dict[str, Any]:
            return {"network_disabled": True, "non_root_uid_gid": "1000:1000"}

    mgr = QAManager(
        settings=settings,
        scheduler=scheduler,
        store=store,
        artifact_store=art_store,
        event_bus=bus,
        sandbox_runner_factory=_FakeSandbox,
    )
    stages = store.get_stages(run.workflow_id)
    items = store.get_work_items(run.workflow_id, "qa_testing")

    with pytest.raises(QualityPolicyError, match="CHANGES_REQUIRED"):
        await mgr.execute_qa(
            project=proj, run=run, stage=stages[0], item=items[0], stage_items=items
        )

    # Approve review via v2 revision -> QA proceeds
    rev_ok = blocking_rev.model_copy(update={"verdict": ReviewVerdict.APPROVED})
    art_store.create_revision(
        rev_e.artifact_id,
        producer_agent_id="code_reviewer",
        content=json.dumps(rev_ok.model_dump(mode="json"), default=str),
    )

    proposal_payload = {
        "test_plan": {
            "project_id": proj.project_id,
            "workflow_id": run.workflow_id,
            "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(mode="json"),
            "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
            "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
            "test_suites": ["tests/test_calc.py"],
            "test_cases": [
                {
                    "test_case_id": "TC-001",
                    "title": "Verify calc.add",
                    "description": "Checks add(1, 2) == 3",
                    "test_type": "unit",
                    "related_requirement_ids": ["FR-001"],
                    "related_task_ids": ["TASK-001"],
                    "execution_method": "python -m pytest -q",
                    "expected_result": "1 passed",
                    "priority": "HIGH",
                    "mandatory": True,
                }
            ],
        },
        "proposed_commands": [
            {
                "executable": "python",
                "arguments": ["-m", "pytest", "-q"],
                "working_directory": ".",
                "purpose": "Run unit tests",
                "related_task_id": "TASK-001",
            }
        ],
        "coverage_observations": ["Unit path covered"],
        "limitations": ["No latency NFR numeric target provided"],
    }
    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            kind=ResponseKind.FINAL,
            text=json.dumps(proposal_payload),
            model="mock-model",
            provider="mock",
        )
    )

    qa_out = await mgr.execute_qa(
        project=proj, run=run, stage=stages[0], item=items[0], stage_items=items
    )
    assert qa_out.report.verdict == QAVerdict.PASSED
    assert qa_out.report.passed_count == 1
    assert qa_out.plan_artifact.artifact_type == "qa_test_plan"
    assert qa_out.report_artifact.artifact_type == "qa_test_execution_report"
    assert "No latency NFR numeric target provided" in qa_out.report.limitations
