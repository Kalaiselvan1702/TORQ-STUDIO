"""Unit tests verifying DeveloperAgent read-only LLM permissions and dual enforcement."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import InferenceResponse, ResponseKind, ToolCallRequest
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools import PermissionCategory
from torq_code.tools.registry import create_default_registry
from torq_studio.agents import DENIED_MUTATION_AND_EXECUTION_TOOLS
from torq_studio.agents.developer import (
    DEVELOPER_MODEL_READ_TOOLS,
    build_developer_agent_definition,
)
from torq_studio.config import StudioSettings
from torq_studio.development.contracts import DEVELOPER_AGENT_ID
from torq_studio.development.workflow import register_developer_agent
from torq_studio.runtime.contracts import AgentInvocation, AgentStatus
from torq_studio.runtime.permissions import ToolAuthorizationError, ToolAuthorizer

if TYPE_CHECKING:
    from pathlib import Path


def test_developer_model_profile_blocks_direct_writes_and_shell_validation() -> None:
    """Level 1 and Level 2 authorizer filters & rejects direct mutation or shell tool calls."""
    defn = build_developer_agent_definition()
    assert defn.agent_id == DEVELOPER_AGENT_ID
    assert defn.permission_profile.read_only is True
    assert defn.permission_profile.allow_validation_tools is False
    assert defn.permission_profile.allowed_categories == (PermissionCategory.READ_ONLY,)

    tool_reg = create_default_registry()
    auth = ToolAuthorizer(defn.permission_profile, tool_reg)
    exposed = {t.name for t in auth.filter_tool_definitions()}
    assert exposed == set(DEVELOPER_MODEL_READ_TOOLS)

    for forbidden in DENIED_MUTATION_AND_EXECUTION_TOOLS:
        assert forbidden not in exposed
        with pytest.raises(ToolAuthorizationError):
            auth.authorize_tool_call(forbidden, {}, approved=True)


@pytest.mark.asyncio
async def test_developer_agent_runtime_rejects_direct_write_tool_invocation(
    tmp_path: Path,
) -> None:
    """Attempting direct write_file inside BaseAgent fails closed with AUTHORIZATION_FAILED."""
    ws = tmp_path / "ws"
    ws.mkdir()
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gw = ModelGateway(settings)
    reg = register_developer_agent(settings=settings, gateway=gw)
    agent = reg.get_agent(DEVELOPER_AGENT_ID)

    gw.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.TOOL_CALLS,
            tool_calls=[
                ToolCallRequest(
                    call_id="bad_direct_write",
                    name="write_file",
                    arguments={"path": "hack.py", "content": "print(1)"},
                )
            ],
        )
    )

    res = await agent.execute(
        AgentInvocation(
            agent_id=DEVELOPER_AGENT_ID,
            workspace_root=str(ws),
            input_payload={
                "project_id": "proj-1",
                "workflow_id": "wf-1",
                "stage_id": "software_implementation",
                "work_item_id": "wi-1",
                "execution_id": "exec-1",
                "engineering_plan_artifact_id": "art-plan",
                "engineering_plan_version": 1,
                "task_id": "TASK-001",
                "task_description": "Implement add",
                "technical_instructions": "Use Decimal",
                "acceptance_criteria": ["Unit test passes"],
                "related_requirement_ids": ["FR-001"],
                "related_component_ids": ["COMP-001"],
                "expected_outputs": ["calc.py"],
                "allowed_workspace_roots": [str(ws)],
            },
        )
    )
    assert res.status == AgentStatus.AUTHORIZATION_FAILED
    assert not (ws / "hack.py").exists()
