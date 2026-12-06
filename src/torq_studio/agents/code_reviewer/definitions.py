"""Least-privilege AgentDefinition builder for Phase 6 Code Reviewer."""

from __future__ import annotations

from typing import TYPE_CHECKING

from torq_studio.agents.code_reviewer.prompts import (
    CODE_REVIEWER_PROMPT_VERSION,
    CODE_REVIEWER_SYSTEM_INSTRUCTIONS,
)
from torq_studio.agents.definitions import (
    READ_ONLY_ARCHITECTURE_TOOLS,
    build_readonly_permission_profile,
    default_specialist_budget,
    default_specialist_model_preferences,
)
from torq_studio.quality.contracts import CODE_REVIEWER_ID, CodeReviewInput, CodeReviewReport
from torq_studio.runtime.contracts import AgentDefinition, ModelPreference

if TYPE_CHECKING:
    from torq_studio.runtime.budget import ExecutionBudget

CODE_REVIEWER_ALLOWED_TOOLS: tuple[str, ...] = READ_ONLY_ARCHITECTURE_TOOLS


def build_code_reviewer_definition(
    *,
    enabled: bool = True,
    model_preferences: ModelPreference | None = None,
    execution_budget: ExecutionBudget | None = None,
) -> AgentDefinition:
    """Build the immutable ``AgentDefinition`` for ``code_reviewer``."""
    return AgentDefinition(
        agent_id=CODE_REVIEWER_ID,
        name="Code Reviewer",
        description=(
            "Independent Software Code Review and Architecture Compliance Specialist "
            "performing evidence-backed changeset verification."
        ),
        role="Independent Software Code Review and Architecture Compliance Specialist",
        version=CODE_REVIEWER_PROMPT_VERSION,
        system_instructions=CODE_REVIEWER_SYSTEM_INSTRUCTIONS,
        input_schema=CodeReviewInput.model_json_schema(),
        output_schema=CodeReviewReport.model_json_schema(),
        permission_profile=build_readonly_permission_profile(
            "code_reviewer_readonly",
            allowed_tools=CODE_REVIEWER_ALLOWED_TOOLS,
        ),
        model_preferences=model_preferences or default_specialist_model_preferences(),
        execution_budget=execution_budget or default_specialist_budget(),
        enabled=enabled,
    )


__all__ = ["CODE_REVIEWER_ALLOWED_TOOLS", "build_code_reviewer_definition"]
