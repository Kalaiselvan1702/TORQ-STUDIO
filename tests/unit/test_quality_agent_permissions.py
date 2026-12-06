"""Unit tests for Phase 6 agent registration, least-privilege profiles, and tool security."""

from __future__ import annotations

import pytest

from torq_code.tools import PermissionCategory
from torq_code.tools.registry import create_default_registry
from torq_studio.agents import (
    CODE_REVIEWER_ALLOWED_TOOLS,
    DEBUGGER_ALLOWED_TOOLS,
    DENIED_MUTATION_AND_EXECUTION_TOOLS,
    DOCUMENTATION_ALLOWED_TOOLS,
    QA_ENGINEER_ALLOWED_TOOLS,
    register_all_specialists,
    register_phase6_specialists,
)
from torq_studio.quality.contracts import (
    CODE_REVIEWER_ID,
    DEBUGGER_AGENT_ID,
    DOCUMENTATION_AGENT_ID,
    QA_ENGINEER_ID,
)
from torq_studio.runtime.base_agent import BaseAgent
from torq_studio.runtime.permissions import ToolAuthorizationError, ToolAuthorizer


@pytest.mark.parametrize(
    ("agent_id", "expected_tools"),
    [
        (CODE_REVIEWER_ID, CODE_REVIEWER_ALLOWED_TOOLS),
        (QA_ENGINEER_ID, QA_ENGINEER_ALLOWED_TOOLS),
        (DEBUGGER_AGENT_ID, DEBUGGER_ALLOWED_TOOLS),
        (DOCUMENTATION_AGENT_ID, DOCUMENTATION_ALLOWED_TOOLS),
    ],
)
def test_phase6_agents_strictly_readonly_and_denied_writes_and_host_exec(
    agent_id: str,
    expected_tools: tuple[str, ...],
) -> None:
    """All four Phase 6 specialists only see read-only tools and deny writes & host exec."""
    tools = create_default_registry()
    reg = register_phase6_specialists(tool_registry=tools)
    agent = reg.get_agent(agent_id)
    assert isinstance(agent, BaseAgent)

    profile = agent.definition.permission_profile
    assert profile.read_only is True
    assert profile.allow_validation_tools is False
    assert profile.allowed_categories == (PermissionCategory.READ_ONLY,)
    assert profile.allowed_tools == expected_tools

    profile.validate_against_registry(tools)
    authorizer = ToolAuthorizer(profile, tools)
    filtered = {d.name for d in authorizer.filter_tool_definitions()}
    assert filtered == set(expected_tools)

    for forbidden in (
        *DENIED_MUTATION_AND_EXECUTION_TOOLS,
        "write_file",
        "edit_file",
        "delete_file",
        "run_pytest",
        "run_python_compile",
    ):
        with pytest.raises(ToolAuthorizationError):
            authorizer.authorize_tool_call(forbidden, {}, approved=True)


def test_registration_idempotent_and_supports_enabled_states() -> None:
    """register_all_specialists registers all 8 specialists idempotently and respects flags."""
    tools = create_default_registry()
    reg = register_all_specialists(
        tool_registry=tools,
        enabled_states={CODE_REVIEWER_ID: False, QA_ENGINEER_ID: True},
    )
    # Idempotent repeat call must not raise duplicate error
    reg2 = register_all_specialists(tool_registry=tools, registry=reg)
    assert reg2 is reg

    for expected_id in (
        "requirements_analyst",
        "solution_architect",
        "engineering_planner",
        "developer_agent",
        CODE_REVIEWER_ID,
        QA_ENGINEER_ID,
        DEBUGGER_AGENT_ID,
        DOCUMENTATION_AGENT_ID,
    ):
        assert reg.exists(expected_id)

    assert reg.get_definition(CODE_REVIEWER_ID).enabled is False
    assert reg.get_definition(QA_ENGINEER_ID).enabled is True
