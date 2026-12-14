"""Unit tests for ExecutionBudget clamping and BudgetTracker bounds."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import ConversationMessage, InferenceResponse, ResponseKind, ToolCallRequest
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools import PermissionCategory
from torq_code.tools.registry import create_default_registry
from torq_studio.config import StudioSettings
from torq_studio.runtime.base_agent import BaseAgent
from torq_studio.runtime.budget import (
    BudgetExhaustedError,
    BudgetTracker,
    ExecutionBudget,
    ExecutionTimeoutError,
)
from torq_studio.runtime.contracts import (
    AgentContext,
    AgentDefinition,
    AgentInvocation,
    AgentStatus,
)
from torq_studio.runtime.executor import AgentExecutor
from torq_studio.runtime.permissions import ToolPermissionProfile

if TYPE_CHECKING:
    from pathlib import Path


class _LoopAgent(BaseAgent):
    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        return super().build_messages(context)


def test_budget_clamps_to_global_studio_safety_limits() -> None:
    """Agent definitions cannot override global Studio safety ceilings."""
    settings = StudioSettings(
        _env_file=None,
        studio_max_agent_iterations=6,
        max_agent_iterations=10,
        agent_execution_timeout_seconds=120,
        model_request_timeout_seconds=45,
        max_repair_attempts=1,
        studio_schema_repair_attempts=2,
        max_tool_calls_per_execution=4,
    )
    requested = ExecutionBudget(
        max_iterations=50,
        max_tool_calls=100,
        max_wall_clock_seconds=900.0,
        request_timeout_seconds=200.0,
        max_schema_repair_attempts=3,
    )
    clamped = requested.clamp_to_global(settings)
    assert clamped.max_iterations == 6
    assert clamped.max_wall_clock_seconds == 120.0
    assert clamped.request_timeout_seconds == 45.0
    assert clamped.max_tool_calls == 4
    assert clamped.max_schema_repair_attempts == 1


def test_budget_tracker_caps_iterations_tools_repairs_and_wall_clock() -> None:
    """BudgetTracker raises deterministic errors when each cap is exceeded."""
    tracker = BudgetTracker(
        ExecutionBudget(
            max_iterations=2,
            max_tool_calls=1,
            max_wall_clock_seconds=10.0,
            max_schema_repair_attempts=1,
        )
    )
    assert tracker.consume_iteration() == 1
    assert tracker.consume_iteration() == 2
    with pytest.raises(BudgetExhaustedError):
        tracker.consume_iteration()

    assert tracker.consume_tool_call() == 1
    with pytest.raises(BudgetExhaustedError):
        tracker.consume_tool_call()

    assert tracker.consume_repair() == 1
    with pytest.raises(BudgetExhaustedError):
        tracker.consume_repair()

    expired = BudgetTracker(ExecutionBudget(max_wall_clock_seconds=1.0))
    expired._start_monotonic = time.monotonic() - 2.0
    with pytest.raises(ExecutionTimeoutError):
        expired.check_wall_clock()


@pytest.mark.asyncio
async def test_base_agent_terminates_on_iteration_cap_and_timeout(tmp_path: Path) -> None:
    """Infinite tool loops terminate cleanly via BUDGET_EXHAUSTED or TIMED_OUT."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gateway = ModelGateway(settings)
    executor = AgentExecutor(settings, gateway, create_default_registry())

    defn = AgentDefinition(
        agent_id="budget_loop_agent",
        name="Loop Agent",
        description="Tests iteration and timeout termination.",
        role="tester",
        system_instructions="Return JSON.",
        input_schema={"type": "object"},
        output_schema={"type": "object", "properties": {"done": {"type": "boolean"}}},
        permission_profile=ToolPermissionProfile(
            profile_name="ro",
            read_only=True,
            allowed_categories=(PermissionCategory.READ_ONLY,),
        ),
        execution_budget=ExecutionBudget(max_iterations=2, max_tool_calls=10),
    )
    agent = _LoopAgent(defn, executor, settings)

    # Always asks for list_files -> hits max_iterations=2
    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.TOOL_CALLS,
            tool_calls=[ToolCallRequest(name="list_files", arguments={"path": "."})],
        )
    )

    res = await agent.execute(
        AgentInvocation(agent_id="budget_loop_agent", workspace_root=str(tmp_path))
    )
    assert res.status == AgentStatus.BUDGET_EXHAUSTED
    assert res.iterations_used == 2

    # Slow request -> hits request timeout
    slow_defn = defn.model_copy(
        update={
            "execution_budget": ExecutionBudget(
                max_iterations=2,
                max_wall_clock_seconds=1.0,
                request_timeout_seconds=1.0,
            )
        }
    )
    slow_agent = _LoopAgent(slow_defn, executor, settings)

    async def _slow_complete(_req: object) -> InferenceResponse:
        await asyncio.sleep(2.0)
        return InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text='{"done": true}',
        )

    gateway.complete = _slow_complete  # type: ignore[method-assign]
    res_to = await slow_agent.execute(
        AgentInvocation(agent_id="budget_loop_agent", workspace_root=str(tmp_path))
    )
    assert res_to.status == AgentStatus.TIMED_OUT
