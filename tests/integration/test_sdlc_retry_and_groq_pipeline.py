"""Integration test for failed-stage retry, Groq-primary SDLC execution, and history preservation."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from torq_code.config import ProviderName
from torq_code.gateway import InferenceResponse, ResponseKind, TokenUsage
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.agents.contracts import RequirementsAnalysisInput
from torq_studio.config import StudioSettings
from torq_studio.orchestration.models import StageStatus, WorkflowStatus
from torq_studio.quality.quality_workflow import compose_full_sdlc_factory
from torq_studio.workflows.contracts import FullSDLCProjectInput
from torq_studio.workflows.service import FullSDLCFactoryService


def _valid_srs_json(project_name: str) -> str:
    payload = {
        "schema_version": "1.0.0",
        "project_name": project_name,
        "executive_summary": {
            "project_overview": "Platform for managing campus events, clubs, RSVPs, and approvals.",
            "problem_addressed": "Student clubs lack centralized event coordination and registration.",
            "intended_outcome": "Centralized club event creation, approval, and RSVP tracking.",
        },
        "problem_definition": {
            "current_problem": "Clubs coordinate events across fragmented tools.",
            "existing_limitations": ["Manual spreadsheets"],
            "intended_improvement": "Unified web application with clear approval workflows.",
        },
        "objectives": [
            {
                "objective_id": "OBJ-001",
                "title": "Centralize Club Event Management",
                "description": "Provide unified creation, approval, and RSVP tracking for campus events.",
                "success_indicator": "Clubs can publish events and collect RSVPs end-to-end.",
                "confirmation_status": "confirmed",
            }
        ],
        "stakeholders": [
            {
                "stakeholder_id": "STK-001",
                "role": "Club Organizer",
                "needs": ["Create and manage club events"],
                "responsibilities": ["Publish event details"],
                "source_reference": "User brief: project_name",
            }
        ],
        "functional_requirements": [
            {
                "requirement_id": "FR-001",
                "title": "Create Campus Event",
                "description": "Club organizers can publish campus events with schedule and venue details.",
                "rationale": "Core event management workflow.",
                "priority": "HIGH",
                "acceptance_criteria": ["Published event appears in event catalog with title and date."],
                "source_reference": "User brief: project_name",
                "confirmation_status": "derived",
            }
        ],
        "non_functional_requirements": [
            {
                "requirement_id": "NFR-001",
                "category": "security",
                "title": "Role-Based Access Control",
                "description": "Only authorized club officers may edit or publish events for their club.",
                "target_metric": None,
                "target_status": "unspecified",
                "priority": "HIGH",
                "acceptance_criteria": ["Unauthorized edit attempts return permission denied."],
                "source_reference": "derived",
                "confirmation_status": "recommended",
            }
        ],
        "constraints": {
            "confirmed_technical": [],
            "budget": [],
            "time": [],
            "platform": [],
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
            "requirement_to_acceptance_criteria": {
                "FR-001": ["Published event appears in event catalog with title and date."],
                "NFR-001": ["Unauthorized edit attempts return permission denied."],
            },
            "requirement_to_assumptions": {},
            "requirement_to_open_questions": {},
        },
    }
    return json.dumps(payload)


@pytest.mark.asyncio
async def test_failed_requirements_stage_retries_with_groq_and_preserves_history(
    tmp_path: Path,
) -> None:
    """Failed workflow stage recovers via retry_failed_stage without erasing prior failed telemetry."""
    ws_dir = tmp_path / "campus-events"
    ws_dir.mkdir()
    db_dir = tmp_path / "studio_data"

    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=db_dir,
        groq_api_key="gsk-integration-key-123",
        gemini_api_key="AIzaIntegrationKey123",
        allow_cloud_inference=True,
        allow_cloud_code_context=True,
    )
    gateway = ModelGateway(settings)

    mock_groq = MagicMock()
    mock_groq.name = "groq"
    mock_groq.model_id = "openai/gpt-oss-120b"
    mock_groq.is_configured.return_value = True
    mock_groq.is_configured_for_model.return_value = True

    # First attempt fails cleanly; retry attempt succeeds with RequirementsSpecification via Groq
    mock_groq.complete = AsyncMock(
        side_effect=[
            InferenceResponse(
                provider="groq",
                model="openai/gpt-oss-120b",
                kind=ResponseKind.FINAL,
                text="",  # Empty response triggers schema repair -> also empty -> VALIDATION_FAILED
                usage=TokenUsage(prompt_tokens=100, completion_tokens=0, total_tokens=100),
            ),
            InferenceResponse(
                provider="groq",
                model="openai/gpt-oss-120b",
                kind=ResponseKind.FINAL,
                text="",
                usage=TokenUsage(prompt_tokens=100, completion_tokens=0, total_tokens=100),
            ),
            InferenceResponse(
                provider="groq",
                model="openai/gpt-oss-120b",
                kind=ResponseKind.FINAL,
                text="",
                usage=TokenUsage(prompt_tokens=100, completion_tokens=0, total_tokens=100),
            ),
            InferenceResponse(
                provider="groq",
                model="openai/gpt-oss-120b",
                kind=ResponseKind.FINAL,
                text=_valid_srs_json("Campus Event & Club Manager"),
                usage=TokenUsage(prompt_tokens=220, completion_tokens=410, total_tokens=630),
                rate_limit={"http_status": 200, "x-ratelimit-remaining-requests": "998"},
            ),
        ]
    )
    gateway._providers[ProviderName.GROQ] = mock_groq
    gateway._providers[ProviderName.GEMINI] = MagicMock(
        name="gemini", is_configured=MagicMock(return_value=False)
    )
    gateway._providers[ProviderName.OLLAMA] = MagicMock(
        name="ollama", is_configured=MagicMock(return_value=False)
    )

    orchestrator = compose_full_sdlc_factory(
        settings=settings,
        gateway=gateway,
        allow_studio_repo_root=True,
    )
    service = FullSDLCFactoryService(orchestrator, allow_studio_repo_root=True)

    run = service.submit_project_brief(
        FullSDLCProjectInput(
            project_name="Campus Event & Club Manager",
            workspace_root=str(ws_dir),
            brief=RequirementsAnalysisInput(
                project_name="Campus Event & Club Manager",
                project_description="Manage campus events, clubs, RSVPs, and approvals.",
            ),
        )
    )

    failed_run = await service.start_workflow(run.workflow_id)
    assert failed_run.status == WorkflowStatus.FAILED
    stages_after_fail = orchestrator.get_stages(run.workflow_id)
    req_stage_fail = next(s for s in stages_after_fail if s.stage_id == "requirements_analysis")
    assert req_stage_fail.status == StageStatus.FAILED
    assert any(s.status == StageStatus.BLOCKED for s in stages_after_fail)

    before_execs = orchestrator.store.get_agent_executions(run.workflow_id)
    assert len(before_execs) == 1
    assert before_execs[0]["requested_provider"] == "groq"
    assert before_execs[0]["requested_model"] == "openai/gpt-oss-120b"

    # Now retry failed stage via service without deleting first failed execution
    retried_run = await service.retry_failed_stage(
        run.workflow_id,
        "requirements_analysis",
        actor_id="test_operator",
        reason="Retry Requirements Analysis using Groq",
    )
    assert retried_run.status == WorkflowStatus.WAITING_FOR_APPROVAL

    after_execs = orchestrator.store.get_agent_executions(run.workflow_id)
    assert len(after_execs) == 2
    assert after_execs[0]["execution_id"] == before_execs[0]["execution_id"]
    assert after_execs[1]["status"] == "succeeded"
    assert after_execs[1]["actual_provider"] == "groq"
    assert after_execs[1]["actual_model"] == "openai/gpt-oss-120b"
    assert after_execs[1]["total_tokens"] == 630

    stages_after_retry = orchestrator.get_stages(run.workflow_id)
    req_stage_ok = next(s for s in stages_after_retry if s.stage_id == "requirements_analysis")
    assert req_stage_ok.status == StageStatus.WAITING_FOR_APPROVAL
    assert req_stage_ok.retry_count == 1
    assert all(s.status != StageStatus.BLOCKED for s in stages_after_retry)
