"""Least-privilege AgentDefinition builder for Phase 6 Documentation Agent."""

from __future__ import annotations

from typing import TYPE_CHECKING

from torq_studio.agents.definitions import (
    READ_ONLY_ARCHITECTURE_TOOLS,
    build_readonly_permission_profile,
    default_specialist_budget,
    default_specialist_model_preferences,
)
from torq_studio.agents.documentation.prompts import (
    DOCUMENTATION_PROMPT_VERSION,
    DOCUMENTATION_SYSTEM_INSTRUCTIONS,
)
from torq_studio.quality.contracts import (
    DOCUMENTATION_AGENT_ID,
    DocumentationInput,
    DocumentationPackage,
)
from torq_studio.runtime.contracts import AgentDefinition, ModelPreference

if TYPE_CHECKING:
    from torq_studio.runtime.budget import ExecutionBudget

DOCUMENTATION_ALLOWED_TOOLS: tuple[str, ...] = READ_ONLY_ARCHITECTURE_TOOLS


def build_documentation_agent_definition(
    *,
    enabled: bool = True,
    model_preferences: ModelPreference | None = None,
    execution_budget: ExecutionBudget | None = None,
) -> AgentDefinition:
    """Build the immutable ``AgentDefinition`` for ``documentation_agent``."""
    return AgentDefinition(
        agent_id=DOCUMENTATION_AGENT_ID,
        name="Documentation Agent",
        description=(
            "Technical and Developer Documentation Specialist producing evidence-verified "
            "Markdown documentation packages without modifying workspace files directly."
        ),
        role="Technical Documentation and Developer Documentation Specialist",
        version=DOCUMENTATION_PROMPT_VERSION,
        system_instructions=DOCUMENTATION_SYSTEM_INSTRUCTIONS,
        input_schema=DocumentationInput.model_json_schema(),
        output_schema=DocumentationPackage.model_json_schema(),
        permission_profile=build_readonly_permission_profile(
            "documentation_readonly",
            allowed_tools=DOCUMENTATION_ALLOWED_TOOLS,
        ),
        model_preferences=model_preferences or default_specialist_model_preferences(),
        execution_budget=execution_budget or default_specialist_budget(),
        enabled=enabled,
    )


__all__ = ["DOCUMENTATION_ALLOWED_TOOLS", "build_documentation_agent_definition"]
