"""Unit tests for AgentRegistry registration, lookup, enable/disable, and safety."""

from __future__ import annotations

import pytest

from torq_code.tools import PermissionCategory
from torq_code.tools.registry import create_default_registry
from torq_studio.errors import AgentExecutionError
from torq_studio.runtime.contracts import AgentDefinition
from torq_studio.runtime.permissions import ToolPermissionProfile
from torq_studio.runtime.registry import AgentRegistry, AgentRegistryError


def _make_def(agent_id: str = "agent_alpha", *, enabled: bool = True) -> AgentDefinition:
    return AgentDefinition(
        agent_id=agent_id,
        name=f"Name {agent_id}",
        description="Registry test agent.",
        role="tester",
        system_instructions="Return JSON.",
        input_schema={"type": "object", "properties": {"task": {"type": "string"}}},
        output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
        permission_profile=ToolPermissionProfile(
            profile_name="ro",
            read_only=True,
            allowed_categories=(PermissionCategory.READ_ONLY,),
            allowed_tools=("read_file",),
        ),
        enabled=enabled,
    )


def test_registry_register_retrieve_list_and_metadata() -> None:
    """Registering valid definitions supports retrieval, existence checks, and safe metadata."""
    reg = AgentRegistry(tool_registry=create_default_registry())
    defn = _make_def("alpha_agent")
    reg.register(defn)

    assert reg.exists("alpha_agent") is True
    assert reg.exists("missing_agent") is False
    assert reg.get_definition("alpha_agent").agent_id == "alpha_agent"
    assert len(reg.list_definitions()) == 1

    meta = reg.list_safe_metadata()
    assert len(meta) == 1
    assert meta[0]["agent_id"] == "alpha_agent"


def test_registry_rejects_duplicates_and_unknown_tools() -> None:
    """Duplicate IDs and unknown tool names are rejected cleanly."""
    reg = AgentRegistry(tool_registry=create_default_registry())
    reg.register(_make_def("dup_agent"))

    with pytest.raises(AgentRegistryError):
        reg.register(_make_def("dup_agent"))

    bad_tool_def = AgentDefinition(
        agent_id="bad_tool_agent",
        name="Bad Tool",
        description="References nonexistent tool.",
        role="tester",
        system_instructions="Return JSON.",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        permission_profile=ToolPermissionProfile(
            profile_name="ro_bad",
            read_only=True,
            allowed_categories=(PermissionCategory.READ_ONLY,),
            allowed_tools=("nonexistent_tool",),
        ),
    )
    with pytest.raises(AgentRegistryError):
        reg.register(bad_tool_def)


def test_registry_enable_disable_and_disabled_lookup_rejection() -> None:
    """Disabling an agent excludes it from enabled_only listing and blocks get_agent."""
    reg = AgentRegistry()
    defn = _make_def("toggle_agent", enabled=True)
    reg.register(defn)

    assert reg.is_enabled("toggle_agent") is True
    reg.disable("toggle_agent")
    assert reg.is_enabled("toggle_agent") is False
    assert reg.list_definitions(enabled_only=True) == []

    with pytest.raises(AgentExecutionError):
        reg.get_agent("toggle_agent")

    reg.enable("toggle_agent")
    assert reg.is_enabled("toggle_agent") is True
    assert len(reg.list_definitions(enabled_only=True)) == 1
