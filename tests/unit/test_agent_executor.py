"""Unit tests for AgentExecutor ModelGateway routing, failover provenance, and tools."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest

from torq_code.config import ProviderName
from torq_code.errors import ProviderQuotaError
from torq_code.gateway import (
    InferenceResponse,
    ResponseKind,
    ToolCallRequest,
)
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools import PermissionCategory
from torq_code.tools.registry import create_default_registry
from torq_studio.config import StudioSettings
from torq_studio.runtime.budget import BudgetTracker, ExecutionBudget
from torq_studio.runtime.context_builder import AgentContextBuilder
from torq_studio.runtime.contracts import (
    AgentDefinition,
    AgentInvocation,
    ModelPreference,
)
from torq_studio.runtime.events import (
    EVENT_MODEL_REQUEST_STARTED,
    EVENT_TOOL_CALL_COMPLETED,
    EVENT_TOOL_CALL_REQUESTED,
    StudioEventEmitter,
)
from torq_studio.runtime.executor import AgentExecutor
from torq_studio.runtime.permissions import ToolAuthorizationError, ToolPermissionProfile

if TYPE_CHECKING:
    from pathlib import Path


def _executor_definition(*, require_local_only: bool = False) -> AgentDefinition:
    return AgentDefinition(
        agent_id="exec_agent",
        name="Executor Agent",
        description="Tests AgentExecutor.",
        role="executor",
        system_instructions="Use tools to inspect workspace and return JSON.",
        input_schema={"type": "object"},
        output_schema={"type": "object", "properties": {"content": {"type": "string"}}},
        permission_profile=ToolPermissionProfile(
            profile_name="ro_inspector",
            read_only=True,
            allowed_categories=(PermissionCategory.READ_ONLY,),
        ),
        model_preferences=ModelPreference(
            preferred_model="gemini-3.8-flash",
            require_local_only=require_local_only,
        ),
    )


@pytest.mark.asyncio
async def test_executor_records_actual_provider_provenance_on_failover(tmp_path: Path) -> None:
    """When primary cloud provider fails over to Ollama, actual provenance is recorded."""
    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path,
        gemini_api_key="AIzaMockGeminiKeyForUnitTestOnly1234",
        allow_cloud_inference=True,
        allow_cloud_code_context=True,
        model_provider_order=[ProviderName.GEMINI, ProviderName.OLLAMA],
    )
    gateway = ModelGateway(settings)

    mock_gemini = MagicMock()
    mock_gemini.provider_name = ProviderName.GEMINI
    mock_gemini.name = "gemini"
    mock_gemini.model_id = "gemini-3.8-flash"
    mock_gemini.is_configured.return_value = True
    mock_gemini.complete = AsyncMock(
        side_effect=ProviderQuotaError("429 quota exceeded", provider="gemini")
    )

    mock_ollama = MagicMock()
    mock_ollama.provider_name = ProviderName.OLLAMA
    mock_ollama.name = "ollama"
    mock_ollama.model_id = "qwen2.5-coder:7b"
    mock_ollama.is_configured.return_value = True
    mock_ollama.complete = AsyncMock(
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text='{"content": "fallback ok"}',
        )
    )

    gateway._providers[ProviderName.GEMINI] = mock_gemini
    gateway._providers[ProviderName.OLLAMA] = mock_ollama

    defn = _executor_definition()
    inv = AgentInvocation(agent_id="exec_agent", workspace_root=str(tmp_path))
    budget = ExecutionBudget()
    ctx = AgentContextBuilder().build(defn, inv, budget)
    tracker = BudgetTracker(budget)
    emitter = StudioEventEmitter()
    executor = AgentExecutor(settings, gateway, create_default_registry(), emitter=emitter)

    outcome = await executor.run(defn, inv, ctx, [], tracker)
    assert outcome.requested_provider == "gemini"
    assert outcome.requested_model == "gemini-3.8-flash"
    assert outcome.actual_provider == "ollama"
    assert outcome.actual_model == "qwen2.5-coder:7b"
    assert outcome.fallback_used is True
    assert "429 quota exceeded" in (outcome.fallback_reason or "")
    assert "AIzaMockGeminiKeyForUnitTestOnly1234" not in str(emitter.get_events(inv.execution_id))


@pytest.mark.asyncio
async def test_executor_runs_permitted_tools_handles_tool_errors_and_blocks_unauthorized(
    tmp_path: Path,
) -> None:
    """Executor runs allowed read tools, feeds tool errors back, and blocks write tools."""
    (tmp_path / "notes.txt").write_text("hello studio", encoding="utf-8")
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gateway = ModelGateway(settings)
    emitter = StudioEventEmitter()
    executor = AgentExecutor(settings, gateway, create_default_registry(), emitter=emitter)
    defn = _executor_definition(require_local_only=True)

    # First call requests missing file (tool error), second reads real file, third finishes
    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[
                    ToolCallRequest(
                        call_id="c1",
                        name="read_file",
                        arguments={"path": "missing.txt"},
                    )
                ],
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[
                    ToolCallRequest(
                        call_id="c2",
                        name="read_file",
                        arguments={"path": "notes.txt"},
                    )
                ],
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text='{"content": "hello studio"}',
            ),
        ]
    )

    inv = AgentInvocation(agent_id="exec_agent", workspace_root=str(tmp_path))
    budget = ExecutionBudget()
    ctx = AgentContextBuilder().build(defn, inv, budget)
    tracker = BudgetTracker(budget)

    outcome = await executor.run(defn, inv, ctx, [], tracker)
    assert outcome.raw_output == '{"content": "hello studio"}'
    assert tracker.tool_calls_used == 2
    assert tracker.iterations_used == 3

    evt_types = [e.event_type for e in emitter.get_events(inv.execution_id)]
    assert EVENT_MODEL_REQUEST_STARTED in evt_types
    assert EVENT_TOOL_CALL_REQUESTED in evt_types
    assert EVENT_TOOL_CALL_COMPLETED in evt_types

    # Now model attempts an unauthorized write_file call -> blocked at Level 2 dispatch
    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.TOOL_CALLS,
            tool_calls=[
                ToolCallRequest(
                    call_id="c_bad",
                    name="write_file",
                    arguments={"path": "evil.txt", "content": "x"},
                )
            ],
        )
    )
    inv2 = AgentInvocation(agent_id="exec_agent", workspace_root=str(tmp_path))
    with pytest.raises(ToolAuthorizationError):
        await executor.run(defn, inv2, ctx, [], BudgetTracker(budget))
    assert not (tmp_path / "evil.txt").exists()
