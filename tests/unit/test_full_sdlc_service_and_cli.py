"""Unit tests for FullSDLCFactoryService control plane and Typer workflow CLI."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from typer.testing import CliRunner

from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.agents.contracts import RequirementsAnalysisInput
from torq_studio.cli import app
from torq_studio.config import StudioSettings
from torq_studio.errors import WorkflowError
from torq_studio.quality.quality_workflow import compose_full_sdlc_factory
from torq_studio.workflows.contracts import FullSDLCProjectInput
from torq_studio.workflows.service import FullSDLCFactoryService

if TYPE_CHECKING:
    from pathlib import Path


def _srs_min() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "project_name": "CliApp",
        "executive_summary": {
            "project_overview": "CLI smoke project",
            "problem_addressed": "Needs CLI visibility",
            "intended_outcome": "Inspectable SDLC workflow",
        },
        "problem_definition": {
            "current_problem": "Opaque state",
            "existing_limitations": ["None"],
            "intended_improvement": "CLI control",
        },
        "objectives": [
            {
                "objective_id": "OBJ-001",
                "title": "CLI control",
                "description": "Inspect status",
                "success_indicator": "Clean CLI exit without error",
                "confirmation_status": "confirmed",
            }
        ],
        "stakeholders": [
            {
                "stakeholder_id": "STK-001",
                "role": "Operator",
                "needs": ["Status"],
                "responsibilities": ["Approve"],
                "source_reference": "brief",
            }
        ],
        "functional_requirements": [
            {
                "requirement_id": "FR-001",
                "title": "Status",
                "description": "Show status",
                "rationale": "Ops",
                "priority": "HIGH",
                "acceptance_criteria": ["JSON output"],
                "source_reference": "brief",
                "confirmation_status": "confirmed",
            }
        ],
        "non_functional_requirements": [
            {
                "requirement_id": "NFR-001",
                "category": "reliability",
                "title": "Idempotency",
                "description": "Clean CLI",
                "target_metric": None,
                "target_status": "unspecified",
                "priority": "MEDIUM",
                "acceptance_criteria": ["Repeatable"],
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
            "requirement_to_acceptance_criteria": {"FR-001": ["JSON output"]},
            "requirement_to_assumptions": {},
            "requirement_to_open_questions": {},
        },
    }


@pytest.mark.asyncio
async def test_service_and_cli_commands_delegate_cleanly(tmp_path: Path) -> None:
    ws = tmp_path / "cli_ws"
    ws.mkdir()
    db_path = tmp_path / "studio.db"
    settings = StudioSettings(studio_db_path=db_path)

    gw = ModelGateway(settings)
    gw.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="groq",
            model="fake-model",
            kind=ResponseKind.FINAL,
            text=json.dumps(_srs_min()),
        )
    )
    orch = compose_full_sdlc_factory(settings=settings, gateway=gw)
    svc = FullSDLCFactoryService(orch)
    run = svc.submit_project_brief(
        FullSDLCProjectInput(
            project_name="CliApp",
            workspace_root=str(ws),
            brief=RequirementsAnalysisInput(
                project_name="CliApp",
                project_description="Need inspectable SDLC workflow.",
            ),
            idempotency_key="cli-1",
        )
    )
    await svc.start_workflow(run.workflow_id)

    runner = CliRunner()

    res_status = runner.invoke(
        app, ["workflow", "status", run.workflow_id, "--db", str(db_path), "--json"]
    )
    assert res_status.exit_code == 0
    parsed_status = json.loads(res_status.stdout)
    assert parsed_status["workflow_id"] == run.workflow_id
    assert parsed_status["status"] == "waiting_for_approval"

    res_aprs = runner.invoke(
        app, ["workflow", "approvals", "--workflow-id", run.workflow_id, "--db", str(db_path)]
    )
    assert res_aprs.exit_code == 0
    aprs = json.loads(res_aprs.stdout)
    assert len(aprs) == 1
    assert aprs[0]["stage_id"] == "requirements_analysis"

    res_lineage = runner.invoke(app, ["workflow", "lineage", run.workflow_id, "--db", str(db_path)])
    assert res_lineage.exit_code == 0
    lineage_data = json.loads(res_lineage.stdout)
    assert lineage_data["lineage_valid"] is True

    res_approve = runner.invoke(
        app,
        [
            "workflow",
            "approve",
            run.workflow_id,
            "--stage-id",
            "requirements_analysis",
            "--db",
            str(db_path),
        ],
    )
    assert res_approve.exit_code == 0
    assert json.loads(res_approve.stdout)["status"] == "approved"

    with pytest.raises(WorkflowError, match="No pending approval"):
        svc.approve_stage(run.workflow_id, stage_id="requirements_analysis")

    res_events = runner.invoke(app, ["workflow", "events", run.workflow_id, "--db", str(db_path)])
    assert res_events.exit_code == 0
    assert len(json.loads(res_events.stdout)) >= 3

    res_arts = runner.invoke(
        app, ["workflow", "artifacts", run.workflow_id, "--latest", "--db", str(db_path)]
    )
    assert res_arts.exit_code == 0
    assert len(json.loads(res_arts.stdout)) >= 2

    res_cancel = runner.invoke(app, ["workflow", "cancel", run.workflow_id, "--db", str(db_path)])
    assert res_cancel.exit_code == 0
    assert json.loads(res_cancel.stdout)["status"] == "cancelled"
