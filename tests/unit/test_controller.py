"""Unit tests for the model-directed AgentController."""

from unittest.mock import AsyncMock, MagicMock
import pytest

from torq_code.agent.controller import AgentController
from torq_code.agent.state import RunPhase
from torq_code.config import Settings
from torq_code.gateway import (
    InferenceRequest,
    InferenceResponse,
    ResponseKind,
    ToolCallRequest,
)
from torq_code.tools.registry import create_default_registry


@pytest.mark.asyncio
async def test_controller_immediate_final_response(tmp_path):
    settings = Settings()
    gateway = MagicMock()
    gateway.complete = AsyncMock(return_value=InferenceResponse(
        provider="gemini",
        model="gemini-3.8-flash",
        kind=ResponseKind.FINAL,
        text="I have analyzed the project and it looks great.",
    ))

    registry = create_default_registry()
    controller = AgentController(settings=settings, gateway=gateway, registry=registry)

    state = await controller.execute_task("Analyze project", str(tmp_path))

    assert state.phase == RunPhase.COMPLETED
    assert state.final_report == "I have analyzed the project and it looks great."
    assert state.iteration == 1
    assert gateway.complete.call_count == 1


@pytest.mark.asyncio
async def test_controller_tool_call_loop_to_completion(tmp_path):
    (tmp_path / "hello.py").write_text("print('hello')", encoding="utf-8")

    settings = Settings()
    gateway = MagicMock()

    # Turn 1: call read_file
    resp_turn_1 = InferenceResponse(
        provider="gemini",
        model="gemini-3.8-flash",
        kind=ResponseKind.TOOL_CALLS,
        tool_calls=[ToolCallRequest(
            call_id="call_1",
            name="read_file",
            arguments={"path": "hello.py"},
        )],
    )

    # Turn 2: final report after observing tool output
    resp_turn_2 = InferenceResponse(
        provider="gemini",
        model="gemini-3.8-flash",
        kind=ResponseKind.FINAL,
        text="The file hello.py contains a print statement.",
    )

    gateway.complete = AsyncMock(side_effect=[resp_turn_1, resp_turn_2])

    registry = create_default_registry()
    controller = AgentController(settings=settings, gateway=gateway, registry=registry)

    state = await controller.execute_task("Check hello.py", str(tmp_path))

    assert state.phase == RunPhase.COMPLETED
    assert state.final_report == "The file hello.py contains a print statement."
    assert state.iteration == 2
    assert gateway.complete.call_count == 2

    # Check conversation history contains the tool observation
    tool_msgs = [m for m in state.messages if m.role.value == "tool"]
    assert len(tool_msgs) == 1
    assert "print('hello')" in tool_msgs[0].content


@pytest.mark.asyncio
async def test_controller_respects_iteration_limit(tmp_path):
    settings = Settings()
    gateway = MagicMock()

    # Infinite loop of tool calls
    gateway.complete = AsyncMock(return_value=InferenceResponse(
        provider="gemini",
        model="gemini-3.8-flash",
        kind=ResponseKind.TOOL_CALLS,
        tool_calls=[ToolCallRequest(
            call_id="loop_call",
            name="get_project_structure",
            arguments={},
        )],
    ))

    registry = create_default_registry()
    controller = AgentController(settings=settings, gateway=gateway, registry=registry)

    state = await controller.execute_task("Loop test", str(tmp_path), max_iterations=3)

    assert state.phase == RunPhase.COMPLETED
    assert "maximum allowed iterations" in state.final_report
    assert state.iteration == 3
    assert gateway.complete.call_count == 3


@pytest.mark.asyncio
async def test_controller_cancellation_token(tmp_path):
    import asyncio
    settings = Settings()
    gateway = MagicMock()

    gateway.complete = AsyncMock(return_value=InferenceResponse(
        provider="gemini",
        model="gemini-3.8-flash",
        kind=ResponseKind.TOOL_CALLS,
        tool_calls=[ToolCallRequest(
            call_id="call_1",
            name="get_project_structure",
            arguments={},
        )],
    ))

    registry = create_default_registry()
    controller = AgentController(settings=settings, gateway=gateway, registry=registry)

    cancel_event = asyncio.Event()
    cancel_event.set()

    state = await controller.execute_task(
        "Cancel test",
        str(tmp_path),
        cancellation_token=cancel_event,
    )

    assert state.phase == RunPhase.CANCELLED
    assert state.final_report == "Execution stopped by you."
    assert gateway.complete.call_count == 0
