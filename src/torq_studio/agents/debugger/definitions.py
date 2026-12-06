"""Least-privilege AgentDefinition builder for Phase 6 Debugger Agent."""

from __future__ import annotations

from typing import TYPE_CHECKING

from torq_studio.agents.debugger.prompts import (
    DEBUGGER_PROMPT_VERSION,
    DEBUGGER_SYSTEM_INSTRUCTIONS,
)
from torq_studio.agents.definitions import (
    READ_ONLY_ARCHITECTURE_TOOLS,
    build_readonly_permission_profile,
    default_specialist_budget,
    default_specialist_model_preferences,
)
from torq_studio.quality.contracts import DEBUGGER_AGENT_ID, DebuggingInput, DebuggingReport
from torq_studio.runtime.contracts import AgentDefinition, ModelPreference

if TYPE_CHECKING:
    from torq_studio.runtime.budget import ExecutionBudget

# Model-facing DebuggerAgent inspects read-only; approved reproduction commands
# execute strictly through CommandPolicy -> TestRunner -> SandboxRunner (Docker).
DEBUGGER_ALLOWED_TOOLS: tuple[str, ...] = READ_ONLY_ARCHITECTURE_TOOLS


def build_debugger_agent_definition(
    *,
    enabled: bool = True,
    model_preferences: ModelPreference | None = None,
    execution_budget: ExecutionBudget | None = None,
) -> AgentDefinition:
    """Build the immutable ``AgentDefinition`` for ``debugger_agent``."""
    return AgentDefinition(
        agent_id=DEBUGGER_AGENT_ID,
        name="Debugger Agent",
        description=(
            "Root Cause Analysis and Software Diagnostic Specialist producing "
            "evidence-backed DebuggingReports and conceptual remediation plans."
        ),
        role="Root Cause Analysis and Software Diagnostic Specialist",
        version=DEBUGGER_PROMPT_VERSION,
        system_instructions=DEBUGGER_SYSTEM_INSTRUCTIONS,
        input_schema=DebuggingInput.model_json_schema(),
        output_schema=DebuggingReport.model_json_schema(),
        permission_profile=build_readonly_permission_profile(
            "debugger_readonly",
            allowed_tools=DEBUGGER_ALLOWED_TOOLS,
        ),
        model_preferences=model_preferences or default_specialist_model_preferences(),
        execution_budget=execution_budget or default_specialist_budget(),
        enabled=enabled,
    )


__all__ = ["DEBUGGER_ALLOWED_TOOLS", "build_debugger_agent_definition"]
