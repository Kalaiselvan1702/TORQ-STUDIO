"""Unit tests for TORQ STUDIO Phase 2 agent runtime contracts."""

from __future__ import annotations

from datetime import UTC
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from torq_code.tools import PermissionCategory
from torq_studio.runtime.budget import ExecutionBudget
from torq_studio.runtime.contracts import (
    AgentContextItem,
    AgentDefinition,
    AgentErrorDetail,
    AgentExecutionEvent,
    AgentExecutionResult,
    AgentInvocation,
    AgentStatus,
    ModelPreference,
    ValidationStatus,
)
from torq_studio.runtime.permissions import ToolPermissionProfile


class _InputModel(BaseModel):
    goal: str


class _OutputModel(BaseModel):
    summary: str
    score: int


def _valid_definition(**overrides: Any) -> AgentDefinition:
    defaults: dict[str, Any] = {
        "agent_id": "sample_agent_1",
        "name": "Sample Agent",
        "description": "Validates runtime contract behavior.",
        "role": "analyst",
        "version": "1.0.0",
        "system_instructions": "Return strict JSON output.",
        "input_schema": _InputModel,
        "output_schema": _OutputModel,
        "permission_profile": ToolPermissionProfile(
            profile_name="read_only",
            read_only=True,
            allowed_categories=(PermissionCategory.READ_ONLY,),
        ),
        "model_preferences": ModelPreference(preferred_model="gemini-3.8-flash"),
        "execution_budget": ExecutionBudget(),
    }
    defaults.update(overrides)
    return AgentDefinition(**defaults)


def test_agent_definition_valid_and_safe_serialization() -> None:
    """Valid AgentDefinition normalizes Pydantic schemas and serializes safely."""
    defn = _valid_definition()
    assert defn.agent_id == "sample_agent_1"
    assert defn.input_schema["type"] == "object"
    assert "summary" in defn.output_schema["properties"]

    meta = defn.to_safe_metadata()
    assert meta["agent_id"] == "sample_agent_1"
    assert meta["permission_profile"]["read_only"] is True
    assert meta["enabled"] is True


def test_agent_definition_rejects_invalid_ids_blank_fields_and_secrets() -> None:
    """Invalid IDs, blank fields, missing required fields, and embedded secrets fail."""
    with pytest.raises(ValidationError):
        _valid_definition(agent_id="../escape")

    with pytest.raises(ValidationError):
        _valid_definition(agent_id="x")

    with pytest.raises(ValidationError):
        _valid_definition(name="   ")

    with pytest.raises(ValidationError):
        _valid_definition(role="")

    with pytest.raises(ValidationError):
        _valid_definition(system_instructions="Use key gsk_1234567890abcdefghijklmnop")

    with pytest.raises(ValidationError):
        AgentDefinition(
            agent_id="missing_fields",
            name="Missing",
        )  # type: ignore[call-arg]


def test_agent_invocation_and_result_timestamps_and_scrubbing() -> None:
    """Invocation IDs validate safely; timestamps are UTC-aware; errors scrub secrets."""
    inv = AgentInvocation(
        agent_id="sample_agent_1",
        project_id="proj-1",
        workflow_id="wf-10",
        task_id="task-2",
        correlation_id="corr-99",
        input_payload={"goal": "Verify contracts"},
        context_items=[
            AgentContextItem(
                source_type="brief",
                source_ref="brief.md",
                title="Brief",
                content="Build a CLI calculator.",
            )
        ],
    )
    assert inv.created_at.tzinfo == UTC

    with pytest.raises(ValidationError):
        AgentInvocation(agent_id="sample_agent_1", workflow_id="../bad")

    err = AgentErrorDetail(
        code="leak_check",
        message="Failure with token AIzaSecretKeyValue1234567890123",
    )
    assert "AIzaSecretKeyValue1234567890123" not in err.message
    assert "[REDACTED_SECRET]" in err.message

    res = AgentExecutionResult(
        execution_id=inv.execution_id,
        agent_id=inv.agent_id,
        status=AgentStatus.SUCCEEDED,
        output='{"summary": "ok", "score": 1}',
        validated_output={"summary": "ok", "score": 1},
        started_at=inv.created_at,
        completed_at=inv.created_at,
        duration_ms=12.5,
        validation_status=ValidationStatus.VALID,
    )
    assert res.model_dump(mode="json")["status"] == "succeeded"

    evt = AgentExecutionEvent(
        execution_id=inv.execution_id,
        agent_id=inv.agent_id,
        event_type="agent.execution_started",
        message="Started",
    )
    assert evt.timestamp.tzinfo == UTC
