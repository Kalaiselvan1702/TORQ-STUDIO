"""Central registry for TORQ STUDIO agent definitions and instances."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from torq_studio.errors import AgentExecutionError, StudioError
from torq_studio.runtime.contracts import AgentDefinition

if TYPE_CHECKING:
    from torq_code.tools.registry import ToolRegistry
    from torq_studio.runtime.base_agent import BaseAgent


class AgentRegistryError(StudioError):
    """Raised on invalid, duplicate, missing, or disabled agent lookups."""


@dataclass
class _RegistryEntry:
    definition: AgentDefinition
    agent: BaseAgent | None = None


class AgentRegistry:
    """In-memory registry for validated ``AgentDefinition`` entries.

    Does not perform dynamic module imports or arbitrary plugin loading.
    """

    def __init__(self, tool_registry: ToolRegistry | None = None) -> None:
        self._tool_registry = tool_registry
        self._entries: dict[str, _RegistryEntry] = {}

    def register(
        self,
        definition: AgentDefinition,
        *,
        agent: BaseAgent | None = None,
    ) -> AgentDefinition:
        """Validate and register an agent definition (and optional bound instance)."""
        if not isinstance(definition, AgentDefinition):
            raise AgentRegistryError(
                "Expected a validated AgentDefinition instance.",
                safe_detail="invalid agent definition",
            )
        if definition.agent_id in self._entries:
            raise AgentRegistryError(
                f"Agent '{definition.agent_id}' is already registered.",
                safe_detail="duplicate agent id",
            )
        if self._tool_registry is not None:
            try:
                definition.permission_profile.validate_against_registry(self._tool_registry)
            except ValueError as exc:
                raise AgentRegistryError(
                    str(exc),
                    safe_detail="invalid tool permission profile",
                ) from exc

        if agent is not None and agent.definition.agent_id != definition.agent_id:
            raise AgentRegistryError(
                f"Agent instance ID '{agent.definition.agent_id}' does not match "
                f"definition ID '{definition.agent_id}'.",
                safe_detail="mismatched agent id",
            )

        self._entries[definition.agent_id] = _RegistryEntry(definition=definition, agent=agent)
        return definition

    def register_agent(self, agent: BaseAgent) -> AgentDefinition:
        """Register a ``BaseAgent`` instance using its embedded definition."""
        return self.register(agent.definition, agent=agent)

    def exists(self, agent_id: str) -> bool:
        """Return True if an agent with ``agent_id`` is registered."""
        return agent_id in self._entries

    def get_definition(self, agent_id: str) -> AgentDefinition:
        """Retrieve a registered ``AgentDefinition`` by ID."""
        entry = self._entries.get(agent_id)
        if entry is None:
            raise AgentRegistryError(
                f"Agent '{agent_id}' is not registered.",
                safe_detail="agent not found",
            )
        return entry.definition

    def get_agent(self, agent_id: str) -> BaseAgent:
        """Retrieve a bound, enabled ``BaseAgent`` instance by ID."""
        entry = self._entries.get(agent_id)
        if entry is None:
            raise AgentRegistryError(
                f"Agent '{agent_id}' is not registered.",
                safe_detail="agent not found",
            )
        if not entry.definition.enabled:
            raise AgentExecutionError(
                f"Agent '{agent_id}' is currently disabled.",
                agent_role=entry.definition.role,
                safe_detail="agent disabled",
            )
        if entry.agent is None:
            raise AgentRegistryError(
                f"Agent '{agent_id}' has a definition registered without a runtime instance.",
                safe_detail="agent instance missing",
            )
        return entry.agent

    def list_definitions(self, *, enabled_only: bool = False) -> list[AgentDefinition]:
        """List registered agent definitions in registration order."""
        defs = [entry.definition for entry in self._entries.values()]
        if enabled_only:
            return [d for d in defs if d.enabled]
        return defs

    def set_enabled(self, agent_id: str, enabled: bool) -> AgentDefinition:
        """Enable or disable a registered agent definition."""
        entry = self._entries.get(agent_id)
        if entry is None:
            raise AgentRegistryError(
                f"Agent '{agent_id}' is not registered.",
                safe_detail="agent not found",
            )
        updated = entry.definition.model_copy(update={"enabled": enabled})
        entry.definition = updated
        if entry.agent is not None:
            entry.agent.definition = updated
        return updated

    def enable(self, agent_id: str) -> AgentDefinition:
        """Enable a registered agent."""
        return self.set_enabled(agent_id, True)

    def disable(self, agent_id: str) -> AgentDefinition:
        """Disable a registered agent."""
        return self.set_enabled(agent_id, False)

    def is_enabled(self, agent_id: str) -> bool:
        """Return whether the registered agent is currently enabled."""
        return self.get_definition(agent_id).enabled

    def list_safe_metadata(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        """Return safe JSON-serializable metadata for all matching agents."""
        return [d.to_safe_metadata() for d in self.list_definitions(enabled_only=enabled_only)]


__all__ = [
    "AgentRegistry",
    "AgentRegistryError",
]
