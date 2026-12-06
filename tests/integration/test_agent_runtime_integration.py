"""Integration tests for Phase 2 multi-agent runtime stack end-to-end."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from torq_code.agent.events import RunEventBroadcaster
from torq_code.gateway import (
    ConversationMessage,
    InferenceResponse,
    ResponseKind,
    ToolCallRequest,
)
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools import PermissionCategory
from torq_code.tools.registry import create_default_registry
from torq_studio.config import StudioSettings
from torq_studio.runtime import (
    AgentContext,
    AgentContextItem,
    AgentDefinition,
    AgentExecutor,
    AgentInvocation,
    AgentRegistry,
    AgentStatus,
    BaseAgent,
    ExecutionBudget,
    ModelPreference,
    StudioEventEmitter,
    ToolPermissionProfile,
    ValidationStatus,
)


class _SampleSpecialistAgent(BaseAgent):
    """Test-only specialist implementation exercising BaseAgent + Registry + Tools."""

    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        return super().build_messages(context)


@pytest.mark.asyncio
async def test_runtime_end_to_end_with_sample_fixture_and_sse_telemetry() -> None:
    """Exercise Registry -> BaseAgent -> ContextBuilder -> Executor -> ToolRegistry -> Events."""
    repo_root = Path(__file__).resolve().parents[2]
    sample_ws = repo_root / "SampleTest1"
    assert sample_ws.is_dir()

    settings = StudioSettings(_env_file=None)
    gateway = ModelGateway(settings)
    tool_registry = create_default_registry()
    broadcaster = RunEventBroadcaster.get_instance()
    emitter = StudioEventEmitter(broadcaster=broadcaster)
    executor = AgentExecutor(settings, gateway, tool_registry, emitter=emitter)

    defn = AgentDefinition(
        agent_id="fixture_inspector",
        name="Fixture Inspector",
        description="Reads SampleTest1 files and returns structured JSON summary.",
        role="inspector",
        system_instructions="Inspect SampleTest1 cleanly using read-only tools.",
        input_schema={
            "type": "object",
            "properties": {"target": {"type": "string"}},
            "required": ["target"],
        },
        output_schema={
            "type": "object",
            "properties": {
                "module": {"type": "string"},
                "functions": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["module", "functions"],
        },
        permission_profile=ToolPermissionProfile(
            profile_name="readonly_inspector",
            read_only=True,
            allowed_categories=(PermissionCategory.READ_ONLY,),
            allowed_tools=("list_files", "read_file"),
        ),
        model_preferences=ModelPreference(require_local_only=True),
        execution_budget=ExecutionBudget(max_iterations=4, max_tool_calls=4),
    )

    registry = AgentRegistry(tool_registry=tool_registry)
    agent = _SampleSpecialistAgent(defn, executor, settings, emitter=emitter)
    registry.register_agent(agent)

    # Simulate model reading SampleTest1/calculator/operations.py via ToolRegistry
    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[
                    ToolCallRequest(
                        call_id="read_ops",
                        name="read_file",
                        arguments={"path": "calculator/operations.py"},
                    )
                ],
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=(
                    '{"module": "calculator/operations.py", '
                    '"functions": ["add", "subtract", "multiply", "divide"]}'
                ),
            ),
        ]
    )

    inv = AgentInvocation(
        agent_id="fixture_inspector",
        workspace_root=str(sample_ws),
        workflow_id="wf-smoke",
        task_id="task-inspect",
        input_payload={"target": "calculator/operations.py"},
        context_items=[
            AgentContextItem(
                source_type="secret_probe",
                source_ref=".env",
                title="Blocked Env",
                content="SECRET=123",
            ),
            AgentContextItem(
                source_type="brief",
                source_ref="README.md",
                title="Sample Readme",
                content="SampleTest1 arithmetic module.",
            ),
        ],
    )

    resolved_agent = registry.get_agent("fixture_inspector")
    result = await resolved_agent.execute(inv)

    assert result.status == AgentStatus.SUCCEEDED
    assert result.validation_status == ValidationStatus.VALID
    assert result.validated_output == {
        "module": "calculator/operations.py",
        "functions": ["add", "subtract", "multiply", "divide"],
    }
    assert result.iterations_used == 2
    assert result.tool_calls_used == 1
    assert result.actual_provider == "ollama"

    sse_history = broadcaster.get_history(inv.execution_id)
    assert any(ev.event_type == "agent.execution_completed" for ev in sse_history)
    assert "SECRET=123" not in str(sse_history)

    # Verify unauthorized tool call from model is rejected cleanly with AUTHORIZATION_FAILED
    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.TOOL_CALLS,
            tool_calls=[
                ToolCallRequest(
                    call_id="forged_del",
                    name="delete_file",
                    arguments={"path": "README.md"},
                )
            ],
        )
    )
    inv_bad = AgentInvocation(
        agent_id="fixture_inspector",
        workspace_root=str(sample_ws),
        input_payload={"target": "README.md"},
    )
    blocked_res = await resolved_agent.execute(inv_bad)
    assert blocked_res.status == AgentStatus.AUTHORIZATION_FAILED
    assert (sample_ws / "README.md").exists()
