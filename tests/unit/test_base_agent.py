"""Unit tests for BaseAgent lifecycle, repair loop, cancellation, and error mapping."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import (
    ConversationMessage,
    InferenceResponse,
    ResponseKind,
)
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools import PermissionCategory
from torq_code.tools.registry import create_default_registry
from torq_studio.config import StudioSettings
from torq_studio.runtime.base_agent import BaseAgent
from torq_studio.runtime.budget import ExecutionBudget
from torq_studio.runtime.contracts import (
    AgentContext,
    AgentDefinition,
    AgentInvocation,
    AgentStatus,
    ValidationStatus,
)
from torq_studio.runtime.events import (
    EVENT_CONTEXT_PREPARED,
    EVENT_EXECUTION_CANCELLED,
    EVENT_EXECUTION_COMPLETED,
    EVENT_EXECUTION_FAILED,
    EVENT_EXECUTION_STARTED,
    EVENT_OUTPUT_REPAIRED,
    StudioEventEmitter,
)
from torq_studio.runtime.executor import AgentExecutor
from torq_studio.runtime.permissions import ToolPermissionProfile

if TYPE_CHECKING:
    from pathlib import Path


class _TestAgent(BaseAgent):
    """Minimal concrete specialist subclass for runtime testing."""

    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        return super().build_messages(context)


def _make_definition(*, enabled: bool = True, repair_attempts: int = 1) -> AgentDefinition:
    return AgentDefinition(
        agent_id="runtime_test_agent",
        name="Runtime Test Agent",
        description="Tests BaseAgent lifecycle.",
        role="tester",
        system_instructions="Respond only with valid JSON matching the schema.",
        input_schema={
            "type": "object",
            "properties": {"task": {"type": "string"}},
            "required": ["task"],
        },
        output_schema={
            "type": "object",
            "properties": {
                "summary": {"type": "string"},
                "passed": {"type": "boolean"},
            },
            "required": ["summary", "passed"],
        },
        permission_profile=ToolPermissionProfile(
            profile_name="ro",
            read_only=True,
            allowed_categories=(PermissionCategory.READ_ONLY,),
        ),
        execution_budget=ExecutionBudget(
            max_iterations=5,
            max_schema_repair_attempts=repair_attempts,
        ),
        enabled=enabled,
    )


@pytest.mark.asyncio
async def test_base_agent_successful_execution_and_events(tmp_path: Path) -> None:
    """BaseAgent runs lifecycle, validates JSON output, and emits safe events."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gateway = ModelGateway(settings)
    emitter = StudioEventEmitter()
    executor = AgentExecutor(settings, gateway, create_default_registry(), emitter=emitter)
    agent = _TestAgent(_make_definition(), executor, settings, emitter=emitter)

    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text='{"summary": "All good", "passed": true}',
            requested_provider="ollama",
            requested_model="qwen2.5-coder:7b",
        )
    )

    inv = AgentInvocation(
        agent_id="runtime_test_agent",
        workflow_id="wf-1",
        task_id="task-1",
        input_payload={"task": "Verify lifecycle"},
    )
    result = await agent.execute(inv)

    assert result.status == AgentStatus.SUCCEEDED
    assert result.validation_status == ValidationStatus.VALID
    assert result.validated_output == {"summary": "All good", "passed": True}
    assert result.actual_provider == "ollama"
    assert result.actual_model == "qwen2.5-coder:7b"
    assert result.iterations_used == 1

    evt_types = [e.event_type for e in emitter.get_events(inv.execution_id)]
    assert EVENT_EXECUTION_STARTED in evt_types
    assert EVENT_CONTEXT_PREPARED in evt_types
    assert EVENT_EXECUTION_COMPLETED in evt_types


@pytest.mark.asyncio
async def test_base_agent_bounded_repair_and_failure(tmp_path: Path) -> None:
    """BaseAgent performs at most one bounded schema repair and fails if still invalid."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gateway = ModelGateway(settings)
    emitter = StudioEventEmitter()
    executor = AgentExecutor(settings, gateway, emitter=emitter)
    agent = _TestAgent(_make_definition(repair_attempts=1), executor, settings, emitter=emitter)

    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text='{"summary": "missing passed field"}',
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text='{"summary": "Repaired", "passed": true}',
            ),
        ]
    )

    inv = AgentInvocation(agent_id="runtime_test_agent", input_payload={"task": "Repair test"})
    repaired_res = await agent.execute(inv)
    assert repaired_res.status == AgentStatus.SUCCEEDED
    assert repaired_res.validation_status == ValidationStatus.REPAIRED
    assert repaired_res.iterations_used == 2
    assert any(
        e.event_type == EVENT_OUTPUT_REPAIRED for e in emitter.get_events(inv.execution_id)
    )

    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text="not json",
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text="still not json",
            ),
        ]
    )
    inv2 = AgentInvocation(agent_id="runtime_test_agent", input_payload={"task": "Fail repair"})
    failed_res = await agent.execute(inv2)
    assert failed_res.status == AgentStatus.VALIDATION_FAILED
    assert failed_res.validation_status == ValidationStatus.INVALID
    assert failed_res.iterations_used == 2


@pytest.mark.asyncio
async def test_base_agent_rejects_disabled_invalid_input_and_cancelled(tmp_path: Path) -> None:
    """Disabled agents, invalid inputs, and pre-cancelled invocations terminate safely."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gateway = ModelGateway(settings)
    emitter = StudioEventEmitter()
    executor = AgentExecutor(settings, gateway, emitter=emitter)

    disabled_agent = _TestAgent(
        _make_definition(enabled=False), executor, settings, emitter=emitter
    )
    res_disabled = await disabled_agent.execute(
        AgentInvocation(agent_id="runtime_test_agent", input_payload={"task": "x"})
    )
    assert res_disabled.status == AgentStatus.AUTHORIZATION_FAILED

    enabled_agent = _TestAgent(_make_definition(enabled=True), executor, settings, emitter=emitter)
    res_bad_input = await enabled_agent.execute(
        AgentInvocation(agent_id="runtime_test_agent", input_payload={})
    )
    assert res_bad_input.status == AgentStatus.VALIDATION_FAILED
    assert any(
        e.event_type == EVENT_EXECUTION_FAILED
        for e in emitter.get_events(res_bad_input.execution_id)
    )

    cancel_evt = asyncio.Event()
    cancel_evt.set()
    res_cancelled = await enabled_agent.execute(
        AgentInvocation(agent_id="runtime_test_agent", input_payload={"task": "cancel"}),
        cancellation_event=cancel_evt,
    )
    assert res_cancelled.status == AgentStatus.CANCELLED
    assert any(
        e.event_type == EVENT_EXECUTION_CANCELLED
        for e in emitter.get_events(res_cancelled.execution_id)
    )
