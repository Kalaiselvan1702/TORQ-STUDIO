"""Unit tests for Phase 7 restart recovery, pause/cancel, and gate rejections."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.agents.contracts import RequirementsAnalysisInput
from torq_studio.config import StudioSettings
from torq_studio.orchestration.models import StageStatus, WorkflowStatus, WorkItemStatus
from torq_studio.quality.quality_workflow import compose_full_sdlc_factory
from torq_studio.workflows.contracts import FullSDLCProjectInput
from torq_studio.workflows.service import FullSDLCFactoryService

if TYPE_CHECKING:
    from pathlib import Path


def _srs_payload(tag: str = "v1") -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "project_name": "RecoverApp",
        "executive_summary": {
            "project_overview": f"Recovery test app ({tag})",
            "problem_addressed": "Needs resilient orchestration.",
            "intended_outcome": "Resumes without repeating completed stages.",
        },
        "problem_definition": {
            "current_problem": "Manual builds fail.",
            "existing_limitations": ["No recovery"],
            "intended_improvement": "Checkpointed SDLC.",
        },
        "objectives": [
            {
                "objective_id": "OBJ-001",
                "title": "Core Objective",
                "description": "Ship cleanly",
                "success_indicator": "Tests pass",
                "confirmation_status": "confirmed",
            }
        ],
        "stakeholders": [
            {
                "stakeholder_id": "STK-001",
                "role": "Developer",
                "needs": ["Resilience"],
                "responsibilities": ["Operate"],
                "source_reference": "brief",
            }
        ],
        "functional_requirements": [
            {
                "requirement_id": "FR-001",
                "title": "Math",
                "description": "Compute",
                "rationale": "Core",
                "priority": "HIGH",
                "acceptance_criteria": ["Works"],
                "source_reference": "brief",
                "confirmation_status": "confirmed",
            }
        ],
        "non_functional_requirements": [
            {
                "requirement_id": "NFR-001",
                "category": "reliability",
                "title": "Recovery",
                "description": "Survives restart",
                "target_metric": None,
                "target_status": "unspecified",
                "priority": "HIGH",
                "acceptance_criteria": ["Resumes cleanly"],
                "source_reference": "derived",
                "confirmation_status": "derived",
            }
        ],
        "constraints": {
            "confirmed_technical": ["Python 3.11+"],
            "budget": [],
            "time": [],
            "platform": ["Local"],
            "regulatory_or_institutional": [],
            "other": [],
            "contradictions_or_ambiguities": [],
        },
        "assumptions": [],
        "out_of_scope": [],
        "risks": [],
        "dependencies": [],
        "open_questions": [],
        "traceability_summary": {
            "objective_to_requirements": {"OBJ-001": ["FR-001", "NFR-001"]},
            "requirement_to_acceptance_criteria": {"FR-001": ["Works"]},
            "requirement_to_assumptions": {},
            "requirement_to_open_questions": {},
        },
    }


@pytest.mark.asyncio
async def test_startup_recovery_and_rejection_blocking_in_full_sdlc(tmp_path: Path) -> None:
    ws = tmp_path / "recover_ws"
    ws.mkdir()
    db = tmp_path / "studio.db"
    settings = StudioSettings(studio_db_path=db)

    gw1 = ModelGateway(settings)
    gw1.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="groq",
            model="fake-model",
            kind=ResponseKind.FINAL,
            text=json.dumps(_srs_payload("v1")),
        )
    )
    orch1 = compose_full_sdlc_factory(settings=settings, gateway=gw1)
    svc1 = FullSDLCFactoryService(orch1)

    run = svc1.submit_project_brief(
        FullSDLCProjectInput(
            project_name="RecoverApp",
            workspace_root=str(ws),
            brief=RequirementsAnalysisInput(
                project_name="RecoverApp",
                project_description="Need clean recovery across restart.",
            ),
            idempotency_key="recover-1",
        )
    )
    run = await svc1.start_workflow(run.workflow_id)
    assert run.status == WorkflowStatus.WAITING_FOR_APPROVAL

    # Approve Requirements -> simulate abrupt mid-stage RUNNING crash state on Architecture
    svc1.approve_stage(run.workflow_id, stage_id="requirements_analysis")
    persisted = orch1.store.get_workflow_run(run.workflow_id)
    assert persisted is not None
    persisted.status = WorkflowStatus.RUNNING
    persisted.current_stage_id = "solution_architecture"
    orch1.store.update_workflow_run(persisted)
    arch_stage = next(
        s for s in orch1.store.get_stages(run.workflow_id) if s.stage_id == "solution_architecture"
    )
    arch_stage.status = StageStatus.RUNNING
    orch1.store.update_stage(arch_stage)

    # Fresh orchestrator/service startup recovers RUNNING workflow cleanly
    gw2 = ModelGateway(settings)
    orch2 = compose_full_sdlc_factory(settings=settings, gateway=gw2)
    svc2 = FullSDLCFactoryService(orch2)
    recovery_reports = svc2.recover_interrupted_workflows()
    assert len(recovery_reports) == 1
    assert recovery_reports[0]["workflow_id"] == run.workflow_id
    assert recovery_reports[0]["workflow_status"] == WorkflowStatus.RECOVERY_REQUIRED.value
    assert recovery_reports[0]["interrupted_stages"] == [
        {"stage_id": "solution_architecture", "status": StageStatus.RUNNING.value}
    ]

    # Pause & cancel behavior on a started workflow
    ws2 = tmp_path / "reject_ws"
    ws2.mkdir()
    run_rej = svc2.submit_project_brief(
        FullSDLCProjectInput(
            project_name="RejectApp",
            workspace_root=str(ws2),
            brief=RequirementsAnalysisInput(
                project_name="RejectApp",
                project_description="Reject gate test.",
            ),
        )
    )
    gw2.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="groq",
            model="fake-model",
            kind=ResponseKind.FINAL,
            text=json.dumps(_srs_payload("v1")),
        )
    )
    await svc2.start_workflow(run_rej.workflow_id)
    paused = svc2.pause_workflow(run_rej.workflow_id, reason="operator hold")
    assert paused.status == WorkflowStatus.PAUSED
    cancelled = svc2.cancel_workflow(run_rej.workflow_id, reason="operator stop")
    assert cancelled.status == WorkflowStatus.CANCELLED


@pytest.mark.asyncio
async def test_planning_gate_rejection_blocks_all_downstream_stages(tmp_path: Path) -> None:
    ws = tmp_path / "rej_ws"
    ws.mkdir()
    settings = StudioSettings(studio_db_path=tmp_path / "studio.db")
    gw = ModelGateway(settings)
    gw.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="groq",
            model="fake-model",
            kind=ResponseKind.FINAL,
            text=json.dumps(_srs_payload("v1")),
        )
    )
    orch = compose_full_sdlc_factory(settings=settings, gateway=gw)
    svc = FullSDLCFactoryService(orch)
    run = svc.submit_project_brief(
        FullSDLCProjectInput(
            project_name="GateBlockApp",
            workspace_root=str(ws),
            brief=RequirementsAnalysisInput(
                project_name="GateBlockApp",
                project_description="Gate rejection test.",
            ),
        )
    )
    run = await svc.start_workflow(run.workflow_id)
    assert run.status == WorkflowStatus.WAITING_FOR_APPROVAL

    _, rejected_run = svc.reject_stage(
        run.workflow_id,
        stage_id="requirements_analysis",
        feedback="Missing compliance details",
    )
    assert rejected_run.status == WorkflowStatus.FAILED
    status_summary = svc.get_workflow_status(run.workflow_id)
    assert status_summary["stage_statuses"]["requirements_analysis"] == StageStatus.FAILED.value
    assert status_summary["stage_statuses"]["implementation"] == StageStatus.BLOCKED.value
    assert status_summary["stage_statuses"]["final_delivery"] == StageStatus.BLOCKED.value
    assert orch.store.get_work_items(run.workflow_id, "implementation") == []
    assert any(
        wi.status == WorkItemStatus.SUCCEEDED
        for wi in orch.store.get_work_items(run.workflow_id, "requirements_analysis")
    )
