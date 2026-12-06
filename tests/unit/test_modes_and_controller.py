"""Unit tests for Tri-Modal Execution Guard (Ask / Plan / Agent) and Working Memory tracking."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
import pytest

from torq_code.agent.controller import (
    AGENT_SYSTEM_PROMPT,
    ASK_SYSTEM_PROMPT,
    PLAN_SYSTEM_PROMPT,
    AgentController,
)
from torq_code.agent.memory import ExecutionMode, WorkingMemory
from torq_code.config import Settings
from torq_code.errors import ToolPermissionError
from torq_code.gateway import (
    InferenceResponse,
    ResponseKind,
    ToolCallRequest,
)
from torq_code.tools.registry import create_default_registry


@pytest.fixture
def test_setup(tmp_path: Path):
    settings = Settings()
    gateway = MagicMock()
    registry = create_default_registry()
    controller = AgentController(settings=settings, gateway=gateway, registry=registry)
    return controller, gateway, tmp_path


def test_tool_filtering_by_mode(test_setup) -> None:
    """Verify tool filtering for Ask, Plan, and Agent modes."""
    controller, _, _ = test_setup

    ask_tools = controller.get_tool_definitions_for_mode(ExecutionMode.ASK)
    ask_names = {t.name for t in ask_tools}
    assert ask_names == {"list_files", "get_project_structure", "read_file", "search_in_files", "search_files", "search_code"}
    assert "create_file" not in ask_names
    assert "write_file" not in ask_names
    assert "apply_patch" not in ask_names
    assert "run_pytest" not in ask_names

    plan_tools = controller.get_tool_definitions_for_mode(ExecutionMode.PLAN)
    plan_names = {t.name for t in plan_tools}
    assert plan_names == {"list_files", "get_project_structure", "read_file", "search_in_files", "search_files", "search_code"}

    agent_tools = controller.get_tool_definitions_for_mode(ExecutionMode.AGENT)
    agent_names = {t.name for t in agent_tools}
    assert "create_file" in agent_names
    assert "run_pytest" in agent_names
    assert len(agent_names) >= 7


def test_runtime_permission_validation(test_setup) -> None:
    """Verify that validate_tool_permission_for_mode raises ToolPermissionError."""
    controller, _, _ = test_setup

    # Ask mode: mutations & testing forbidden
    with pytest.raises(ToolPermissionError):
        controller.validate_tool_permission_for_mode("create_file", ExecutionMode.ASK)
    with pytest.raises(ToolPermissionError):
        controller.validate_tool_permission_for_mode("run_pytest", ExecutionMode.ASK)

    # Ask mode: inspections allowed
    controller.validate_tool_permission_for_mode("read_file", ExecutionMode.ASK)
    controller.validate_tool_permission_for_mode("list_files", ExecutionMode.ASK)

    # Plan mode: source file mutations & tests forbidden
    with pytest.raises(ToolPermissionError):
        controller.validate_tool_permission_for_mode("write_file", ExecutionMode.PLAN)
    with pytest.raises(ToolPermissionError):
        controller.validate_tool_permission_for_mode("run_pytest", ExecutionMode.PLAN)

    # Agent mode: everything allowed
    controller.validate_tool_permission_for_mode("create_file", ExecutionMode.AGENT)
    controller.validate_tool_permission_for_mode("run_pytest", ExecutionMode.AGENT)


@pytest.mark.asyncio
async def test_ask_mode_system_prompt_and_tool_guard(test_setup) -> None:
    """Verify Ask Mode injects ASK_SYSTEM_PROMPT and intercepts illegal mutation attempts."""
    controller, gateway, tmp_path = test_setup

    # Turn 1: Model tries to call 'apply_patch' (illegal in Ask mode)
    # Turn 2: Model finishes with explanation
    turn1_response = InferenceResponse(
        provider="mock",
        model="mock-model",
        kind=ResponseKind.TOOL_CALLS,
        tool_calls=[ToolCallRequest(
            call_id="call_1",
            name="apply_patch",
            arguments={"path": "calc.py", "target": "a", "replacement": "b"},
        )],
    )
    turn2_response = InferenceResponse(
        provider="mock",
        model="mock-model",
        kind=ResponseKind.FINAL,
        text="Here is the explanation without modifying files.",
    )

    gateway.complete = AsyncMock(side_effect=[turn1_response, turn2_response])

    state = await controller.execute_task(
        task="Explain how calculator works",
        workspace_root=str(tmp_path),
        mode=ExecutionMode.ASK,
    )

    # Verify Ask system prompt was used
    sys_msg = state.messages[0]
    assert sys_msg.content == ASK_SYSTEM_PROMPT

    # Verify illegal tool was rejected with permission denied observation
    tool_obs_msg = [m for m in state.messages if "Permission Denied" in (m.content or "")]
    assert len(tool_obs_msg) == 1
    assert "strictly forbidden in ASK mode" in tool_obs_msg[0].content

    # Verify no files were modified
    assert len(state.changed_files) == 0
    assert state.final_report == "Here is the explanation without modifying files."


@pytest.mark.asyncio
async def test_working_memory_synchronization_in_loop(test_setup) -> None:
    """Verify that inspection tools add facts to working memory during execution."""
    controller, gateway, tmp_path = test_setup

    sample_file = tmp_path / "app.py"
    sample_file.write_text("print('hello')", encoding="utf-8")

    # Turn 1: Call read_file
    # Turn 2: Final response
    turn1_response = InferenceResponse(
        provider="mock",
        model="mock-model",
        kind=ResponseKind.TOOL_CALLS,
        tool_calls=[ToolCallRequest(
            call_id="call_1",
            name="read_file",
            arguments={"path": "app.py"},
        )],
    )
    turn2_response = InferenceResponse(
        provider="mock",
        model="mock-model",
        kind=ResponseKind.FINAL,
        text="Read app.py and finished.",
    )

    gateway.complete = AsyncMock(side_effect=[turn1_response, turn2_response])

    state = await controller.execute_task(
        task="Check app.py",
        workspace_root=str(tmp_path),
        mode=ExecutionMode.AGENT,
    )

    # Verify fact recorded in working memory
    assert state.working_memory is not None
    assert any("app.py" in f for f in state.working_memory.workspace_facts)


@pytest.mark.asyncio
async def test_failover_continuity_context(test_setup) -> None:
    """Verify that failover context preserves working memory state across provider transitions."""
    wm = WorkingMemory(
        task_goal="Refactor user module",
        active_mode=ExecutionMode.AGENT,
    )
    wm.add_fact("Architecture uses repository pattern")
    s1 = wm.add_plan_step("Create repository interface")
    s2 = wm.add_plan_step("Implement SQLite adapter")
    wm.update_step_status(s1.step_id, status=wm.plan_steps[0].status.DONE)
    wm.record_mutation("src/repo.py", "create", "Added BaseRepository")
    wm.record_verification("run_pytest", True, "8 passed in Docker sandbox")

    # Generate failover context
    failover_str = wm.to_failover_context(from_provider="gemini-3.8-flash", to_provider="groq/gpt-oss-120b")

    assert "MODEL CASCADE FAILOVER" in failover_str
    assert "gemini-3.8-flash to groq/gpt-oss-120b" in failover_str
    assert "<WORKING_MEMORY>" in failover_str
    assert "Architecture uses repository pattern" in failover_str
    assert "[x] Create repository interface" in failover_str
    assert "[ ] Implement SQLite adapter" in failover_str
    assert "`src/repo.py` (create): Added BaseRepository" in failover_str
    assert "run_pytest [PASS]: 8 passed in Docker sandbox" in failover_str

