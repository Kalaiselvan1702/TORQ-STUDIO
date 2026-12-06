"""Unit tests for CodeReviewerAgent and ReviewManager."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools.registry import create_default_registry
from torq_studio.agents.code_reviewer import CodeReviewerAgent
from torq_studio.agents.registration import register_phase6_specialists
from torq_studio.config import StudioSettings
from torq_studio.development.contracts import (
    DeveloperExecutionReport,
    ExecutionOutcomeStatus,
)
from torq_studio.errors import ArtifactValidationError, WorkflowError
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
from torq_studio.quality.contracts import CODE_REVIEWER_ID, ReviewVerdict
from torq_studio.quality.review_manager import ReviewManager
from torq_studio.runtime.contracts import AgentStatus

if TYPE_CHECKING:
    from pathlib import Path


def _setup_review_env(
    tmp_path: Path,
    model_outputs: list[dict[str, Any]],
) -> tuple[FactoryOrchestrator, ReviewManager, Path, dict[str, Any]]:
    ws = tmp_path / "proj"
    ws.mkdir()
    (ws / "calc.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8", newline="\n"
    )

    settings = StudioSettings(studio_db_path=tmp_path / "studio.db")
    tools = create_default_registry()
    gateway = ModelGateway(settings)
    idx = 0

    async def _fake_complete(*args: Any, **kwargs: Any) -> InferenceResponse:
        nonlocal idx
        payload = model_outputs[min(idx, len(model_outputs) - 1)]
        idx += 1
        return InferenceResponse(
            kind=ResponseKind.FINAL,
            text=json.dumps(payload),
            model="mock-model",
            provider="mock",
            usage={"prompt_tokens": 20, "completion_tokens": 40},
        )

    gateway.complete = AsyncMock(side_effect=_fake_complete)  # type: ignore[method-assign]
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
    proj = orch.create_project(name="Calc", workspace_root=str(ws))
    defn = WorkflowDefinition(
        workflow_definition_id="rev-test-wf",
        name="Rev Test",
        description="Test",
        stages=[
            StageDefinition(
                stage_id="code_review",
                name="Code Review",
                sequence=1,
                assigned_agent_id=CODE_REVIEWER_ID,
            )
        ],
    )
    wi = WorkItem(
        work_item_id="wi-rev-1",
        workflow_id="placeholder",
        stage_id="code_review",
        title="Review calc",
        description="Inspect calc.py",
        assigned_agent_id=CODE_REVIEWER_ID,
        artifact_type="code_review_report",
    )
    run = orch.create_workflow(project_id=proj.project_id, definition=defn, work_items=[wi])

    # Create approved upstream artifacts + dev report
    req_env = art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="code_review",
        artifact_type="requirements_specification",
        producer_agent_id="requirements_analyst",
        content='{"req": "add"}',
    )
    arch_env = art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="code_review",
        artifact_type="architecture_specification",
        producer_agent_id="solution_architect",
        content='{"arch": "calc"}',
    )
    plan_env = art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="code_review",
        artifact_type="engineering_plan",
        producer_agent_id="engineering_planner",
        content='{"plan": "TASK-001"}',
    )
    for env in (req_env, arch_env, plan_env):
        apr = approvals.create_approval_request(
            workflow_id=run.workflow_id,
            stage_id="code_review",
            artifact_id=env.artifact_id,
            artifact_version=env.version,
        )
        approvals.approve(apr.approval_id, actor_type="user", actor_id="reviewer")
    req_env = art_store.get_artifact(req_env.artifact_id) or req_env
    arch_env = art_store.get_artifact(arch_env.artifact_id) or arch_env
    plan_env = art_store.get_artifact(plan_env.artifact_id) or plan_env

    dev_rpt = DeveloperExecutionReport(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        task_id="TASK-001",
        execution_id="exec-dev-1",
        status=ExecutionOutcomeStatus.SUCCEEDED,
        implementation_summary="Added calc.py",
        created_files=["calc.py"],
        execution_duration=0.2,
    )
    art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="code_review",
        artifact_type="developer_execution_report",
        producer_agent_id="developer_agent",
        content=json.dumps(dev_rpt.model_dump(mode="json")),
    )

    mgr = ReviewManager(
        settings=settings,
        scheduler=scheduler,
        store=store,
        artifact_store=art_store,
        event_bus=bus,
    )
    refs = {
        "proj": proj,
        "run": run,
        "req": req_env,
        "arch": arch_env,
        "plan": plan_env,
    }
    return orch, mgr, ws, refs


@pytest.mark.asyncio
async def test_review_manager_re_review_versioning_and_stale_guard(tmp_path: Path) -> None:
    """ReviewManager executes CodeReviewer, versions v1->v2 reports, and blocks stale refs."""
    base_report = {
        "project_id": "placeholder",
        "workflow_id": "placeholder",
        "execution_id": "rev-exec",
        "review_scope": "Inspect calc.py",
        "engineering_plan_reference": {
            "artifact_id": "p",
            "version": 1,
            "artifact_type": "engineering_plan",
            "approval_status": "approved",
        },
        "requirements_reference": {
            "artifact_id": "r",
            "version": 1,
            "artifact_type": "requirements_specification",
            "approval_status": "approved",
        },
        "architecture_reference": {
            "artifact_id": "a",
            "version": 1,
            "artifact_type": "architecture_specification",
            "approval_status": "approved",
        },
        "verdict": "CHANGES_REQUIRED",
        "findings": [
            {
                "finding_id": "rf-1",
                "severity": "HIGH",
                "category": "Correctness",
                "title": "Missing type validation",
                "description": "Reject non-numeric input",
                "affected_file": "calc.py",
                "affected_line_start": 1,
                "affected_line_end": 2,
                "related_task_ids": ["TASK-001"],
                "related_requirement_ids": ["FR-001"],
                "evidence": "def add(a: int, b: int)",
                "impact": "Type error at runtime",
                "recommendation": "Validate numeric arguments",
                "confidence": "HIGH",
                "status": "OPEN",
            }
        ],
        "checks_performed": ["Correctness", "Security"],
        "files_reviewed": ["calc.py"],
        "security_assessment": "Read-only clean",
        "architecture_compliance": "Matches plan",
    }

    orch, mgr, ws, refs = _setup_review_env(tmp_path, [base_report, base_report])
    proj = refs["proj"]
    run = refs["run"]
    for out in (base_report,):
        out["project_id"] = proj.project_id
        out["workflow_id"] = run.workflow_id
        out["engineering_plan_reference"]["artifact_id"] = refs["plan"].artifact_id
        out["requirements_reference"]["artifact_id"] = refs["req"].artifact_id
        out["architecture_reference"]["artifact_id"] = refs["arch"].artifact_id

    stages = orch.store.get_stages(run.workflow_id)
    items = orch.store.get_work_items(run.workflow_id, "code_review")

    outcome1 = await mgr.execute_review(
        project=proj, run=run, stage=stages[0], item=items[0], stage_items=items
    )
    assert outcome1.report.verdict == ReviewVerdict.CHANGES_REQUIRED
    assert outcome1.policy_decision.allows_progression is False
    assert outcome1.report_artifact.version == 1

    # Re-review approves after finding marked RESOLVED -> creates immutable v2
    approved_report = json.loads(json.dumps(base_report))
    approved_report["verdict"] = "APPROVED"
    approved_report["findings"][0]["status"] = "RESOLVED"
    orch.registry.get_agent(CODE_REVIEWER_ID).executor._gateway.complete = AsyncMock(  # type: ignore[attr-defined]
        return_value=InferenceResponse(
            kind=ResponseKind.FINAL,
            text=json.dumps(approved_report),
            model="mock-model",
            provider="mock",
        )
    )
    outcome2 = await mgr.execute_review(
        project=proj, run=run, stage=stages[0], item=items[0], stage_items=items
    )
    assert outcome2.report.verdict == ReviewVerdict.APPROVED
    assert outcome2.policy_decision.allows_progression is True
    assert outcome2.report_artifact.version == 2
    assert outcome2.report_artifact.artifact_id == outcome1.report_artifact.artifact_id
    # Reviewer never altered calc.py
    assert (ws / "calc.py").read_text(
        encoding="utf-8"
    ) == "def add(a: int, b: int) -> int:\n    return a + b\n"

    # Stale upstream ref must be rejected cleanly
    stale_rev = orch.artifact_store.create_revision(
        refs["plan"].artifact_id,
        producer_agent_id="engineering_planner",
        content='{"plan": "v2"}',
    )
    assert stale_rev.version == 2
    items[0].input_payload["engineering_plan_artifact_ref"] = {
        "artifact_id": refs["plan"].artifact_id,
        "version": 1,
        "artifact_type": "engineering_plan",
        "approval_status": "approved",
    }
    with pytest.raises(ArtifactValidationError, match="Stale reference"):
        await mgr.execute_review(
            project=proj, run=run, stage=stages[0], item=items[0], stage_items=items
        )


@pytest.mark.asyncio
async def test_code_reviewer_agent_rejects_hallucinated_file_reference(tmp_path: Path) -> None:
    """CodeReviewerAgent domain validation catches findings citing nonexistent files."""
    orch, _, _, refs = _setup_review_env(tmp_path, [{}])
    reviewer = orch.registry.get_agent(CODE_REVIEWER_ID)
    assert isinstance(reviewer, CodeReviewerAgent)

    bad_payload = {
        "project_id": refs["proj"].project_id,
        "workflow_id": refs["run"].workflow_id,
        "execution_id": "rev-bad",
        "review_scope": "Check",
        "engineering_plan_reference": {
            "artifact_id": refs["plan"].artifact_id,
            "version": 1,
            "artifact_type": "engineering_plan",
            "approval_status": "approved",
        },
        "requirements_reference": {
            "artifact_id": refs["req"].artifact_id,
            "version": 1,
            "artifact_type": "requirements_specification",
            "approval_status": "approved",
        },
        "architecture_reference": {
            "artifact_id": refs["arch"].artifact_id,
            "version": 1,
            "artifact_type": "architecture_specification",
            "approval_status": "approved",
        },
        "verdict": "CHANGES_REQUIRED",
        "findings": [
            {
                "finding_id": "rf-ghost",
                "severity": "HIGH",
                "category": "Correctness",
                "title": "Ghost",
                "description": "Hallucinated file",
                "affected_file": "nonexistent.py",
                "affected_line_start": 10,
                "evidence": "none",
                "impact": "none",
                "recommendation": "none",
            }
        ],
        "security_assessment": "ok",
        "architecture_compliance": "ok",
    }
    reviewer.executor._gateway.complete = AsyncMock(  # type: ignore[attr-defined]
        return_value=InferenceResponse(
            kind=ResponseKind.FINAL,
            text=json.dumps(bad_payload),
            model="mock-model",
            provider="mock",
        )
    )
    from torq_studio.runtime.contracts import AgentInvocation

    inv = AgentInvocation(
        agent_id=CODE_REVIEWER_ID,
        project_id=refs["proj"].project_id,
        workflow_id=refs["run"].workflow_id,
        workspace_root=refs["proj"].workspace_root,
        input_payload={
            "project_id": refs["proj"].project_id,
            "workflow_id": refs["run"].workflow_id,
            "work_item_id": "wi-1",
            "developer_execution_report_refs": [
                {
                    "artifact_id": "dev-1",
                    "version": 1,
                    "artifact_type": "developer_execution_report",
                    "approval_status": "pending",
                }
            ],
            "engineering_plan_ref": {
                "artifact_id": refs["plan"].artifact_id,
                "version": 1,
                "artifact_type": "engineering_plan",
                "approval_status": "approved",
            },
            "requirements_ref": {
                "artifact_id": refs["req"].artifact_id,
                "version": 1,
                "artifact_type": "requirements_specification",
                "approval_status": "approved",
            },
            "architecture_ref": {
                "artifact_id": refs["arch"].artifact_id,
                "version": 1,
                "artifact_type": "architecture_specification",
                "approval_status": "approved",
            },
            "workspace_inspection_refs": [
                {
                    "relative_path": "calc.py",
                    "sha256": "abc",
                    "total_lines": 2,
                    "excerpt": "def add(a, b): return a + b",
                }
            ],
        },
    )
    res = await reviewer.execute(inv)
    assert res.status == AgentStatus.VALIDATION_FAILED
    assert any("nonexistent.py" in e.message for e in res.errors)

    # Also verify unapproved engineering plan raises WorkflowError inside ReviewManager
    settings = StudioSettings(studio_db_path=tmp_path / "studio2.db")
    store2 = FactoryStore(settings=settings)
    art2 = ArtifactStore(store2, settings=settings)
    bus2 = WorkflowEventBus(store2)
    orch2 = FactoryOrchestrator(
        settings=settings,
        store=store2,
        artifact_store=art2,
        registry=register_phase6_specialists(settings=settings),
        event_bus=bus2,
    )
    proj2 = orch2.create_project(name="Unapproved", workspace_root=refs["proj"].workspace_root)
    run2 = orch2.create_workflow(
        project_id=proj2.project_id,
        definition=WorkflowDefinition(
            workflow_definition_id="u-wf",
            name="U",
            description="U",
            stages=[
                StageDefinition(
                    stage_id="code_review",
                    name="CR",
                    sequence=1,
                    assigned_agent_id=CODE_REVIEWER_ID,
                )
            ],
        ),
        work_items=[
            WorkItem(
                work_item_id="wi-u",
                workflow_id="placeholder",
                stage_id="code_review",
                title="CR",
                description="CR",
                assigned_agent_id=CODE_REVIEWER_ID,
            )
        ],
    )
    for t in ("requirements_specification", "architecture_specification", "engineering_plan"):
        art2.create_artifact(
            project_id=proj2.project_id,
            workflow_id=run2.workflow_id,
            stage_id="code_review",
            artifact_type=t,
            producer_agent_id="tester",
            content="{}",
        )
    mgr2 = ReviewManager(
        settings=settings,
        scheduler=orch2.scheduler,
        store=store2,
        artifact_store=art2,
        event_bus=bus2,
    )
    wi2 = store2.get_work_items(run2.workflow_id, "code_review")[0]
    with pytest.raises(WorkflowError, match="expected 'approved'"):
        await mgr2.execute_review(
            project=proj2,
            run=run2,
            stage=store2.get_stages(run2.workflow_id)[0],
            item=wi2,
            stage_items=[wi2],
        )
