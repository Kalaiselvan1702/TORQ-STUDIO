"""Least-privilege AgentDefinition builder for Phase 6 QA / Test Engineer."""

from __future__ import annotations

from typing import TYPE_CHECKING

from torq_studio.agents.definitions import (
    READ_ONLY_ARCHITECTURE_TOOLS,
    build_readonly_permission_profile,
    default_specialist_budget,
    default_specialist_model_preferences,
)
from torq_studio.agents.qa_engineer.prompts import (
    QA_ENGINEER_PROMPT_VERSION,
    QA_ENGINEER_SYSTEM_INSTRUCTIONS,
)
from torq_studio.quality.contracts import QA_ENGINEER_ID, QATestInput, QATestProposal
from torq_studio.runtime.contracts import AgentDefinition, ModelPreference

if TYPE_CHECKING:
    from torq_studio.runtime.budget import ExecutionBudget

# Model-facing QA agent inspects read-only; all test execution routes deterministically
# through CommandPolicy -> TestRunner -> SandboxRunner (Docker).
QA_ENGINEER_ALLOWED_TOOLS: tuple[str, ...] = READ_ONLY_ARCHITECTURE_TOOLS


def build_qa_engineer_definition(
    *,
    enabled: bool = True,
    model_preferences: ModelPreference | None = None,
    execution_budget: ExecutionBudget | None = None,
) -> AgentDefinition:
    """Build the immutable ``AgentDefinition`` for ``qa_test_engineer``."""
    return AgentDefinition(
        agent_id=QA_ENGINEER_ID,
        name="QA / Test Engineer",
        description=(
            "Software Quality Assurance and Test Engineering Specialist designing traceable "
            "test plans and sandboxed verification suites."
        ),
        role="Software Quality Assurance and Test Engineering Specialist",
        version=QA_ENGINEER_PROMPT_VERSION,
        system_instructions=QA_ENGINEER_SYSTEM_INSTRUCTIONS,
        input_schema=QATestInput.model_json_schema(),
        output_schema=QATestProposal.model_json_schema(),
        permission_profile=build_readonly_permission_profile(
            "qa_engineer_readonly",
            allowed_tools=QA_ENGINEER_ALLOWED_TOOLS,
        ),
        model_preferences=model_preferences or default_specialist_model_preferences(),
        execution_budget=execution_budget or default_specialist_budget(),
        enabled=enabled,
    )


__all__ = ["QA_ENGINEER_ALLOWED_TOOLS", "build_qa_engineer_definition"]
