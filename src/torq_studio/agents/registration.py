"""Dependency-injected registration and composition for Phase 4 specialist agents."""

from __future__ import annotations

from typing import TYPE_CHECKING

from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools.registry import create_default_registry
from torq_studio.agents.contracts import (
    ENGINEERING_PLANNER_ID,
    REQUIREMENTS_ANALYST_ID,
    SOLUTION_ARCHITECT_ID,
)
from torq_studio.agents.definitions import (
    build_engineering_planner_definition,
    build_requirements_analyst_definition,
    build_solution_architect_definition,
)
from torq_studio.agents.engineering_planner import EngineeringPlannerAgent
from torq_studio.agents.requirements_analyst import RequirementsAnalystAgent
from torq_studio.agents.solution_architect import SolutionArchitectAgent
from torq_studio.config import StudioSettings
from torq_studio.runtime.events import StudioEventEmitter
from torq_studio.runtime.executor import AgentExecutor
from torq_studio.runtime.registry import AgentRegistry

if TYPE_CHECKING:
    from torq_code.tools.registry import ToolRegistry
    from torq_studio.orchestration.orchestrator import FactoryOrchestrator
    from torq_studio.runtime.budget import ExecutionBudget
    from torq_studio.runtime.context_builder import AgentContextBuilder
    from torq_studio.runtime.contracts import ModelPreference
    from torq_studio.runtime.validator import StructuredOutputValidator


def register_phase4_specialists(
    *,
    settings: StudioSettings | None = None,
    gateway: ModelGateway | None = None,
    tool_registry: ToolRegistry | None = None,
    executor: AgentExecutor | None = None,
    registry: AgentRegistry | None = None,
    context_builder: AgentContextBuilder | None = None,
    validator: StructuredOutputValidator | None = None,
    emitter: StudioEventEmitter | None = None,
    model_preferences: ModelPreference | None = None,
    execution_budget: ExecutionBudget | None = None,
    enabled_states: dict[str, bool] | None = None,
) -> AgentRegistry:
    """Construct and register the three Phase 4 specialist agents explicitly.

    Safe to call when no external LLM API keys are configured; performs zero
    network requests and zero dynamic module imports.
    """
    resolved_settings = settings or StudioSettings()
    resolved_tools = tool_registry or create_default_registry()
    resolved_emitter = emitter or StudioEventEmitter()
    if executor is None:
        resolved_gateway = gateway or ModelGateway(resolved_settings)
        resolved_executor = AgentExecutor(
            resolved_settings,
            resolved_gateway,
            resolved_tools,
            emitter=resolved_emitter,
        )
    else:
        resolved_executor = executor

    target_registry = registry or AgentRegistry(tool_registry=resolved_tools)
    states = enabled_states or {}

    req_def = build_requirements_analyst_definition(
        enabled=states.get(REQUIREMENTS_ANALYST_ID, True),
        model_preferences=model_preferences,
        execution_budget=execution_budget,
    )
    arch_def = build_solution_architect_definition(
        enabled=states.get(SOLUTION_ARCHITECT_ID, True),
        model_preferences=model_preferences,
        execution_budget=execution_budget,
    )
    plan_def = build_engineering_planner_definition(
        enabled=states.get(ENGINEERING_PLANNER_ID, True),
        model_preferences=model_preferences,
        execution_budget=execution_budget,
    )

    specialists = (
        RequirementsAnalystAgent(
            resolved_executor,
            resolved_settings,
            definition=req_def,
            context_builder=context_builder,
            validator=validator,
            emitter=resolved_emitter,
        ),
        SolutionArchitectAgent(
            resolved_executor,
            resolved_settings,
            definition=arch_def,
            context_builder=context_builder,
            validator=validator,
            emitter=resolved_emitter,
        ),
        EngineeringPlannerAgent(
            resolved_executor,
            resolved_settings,
            definition=plan_def,
            context_builder=context_builder,
            validator=validator,
            emitter=resolved_emitter,
        ),
    )

    for agent in specialists:
        target_registry.register_agent(agent)

    return target_registry


def compose_planning_factory(
    *,
    settings: StudioSettings | None = None,
    gateway: ModelGateway | None = None,
    tool_registry: ToolRegistry | None = None,
    emitter: StudioEventEmitter | None = None,
    model_preferences: ModelPreference | None = None,
    execution_budget: ExecutionBudget | None = None,
) -> FactoryOrchestrator:
    """Compose a ``FactoryOrchestrator`` pre-wired with Phase 4 specialist agents."""
    from torq_studio.orchestration.orchestrator import FactoryOrchestrator

    resolved_settings = settings or StudioSettings()
    resolved_tools = tool_registry or create_default_registry()
    resolved_gateway = gateway or ModelGateway(resolved_settings)
    resolved_emitter = emitter or StudioEventEmitter()
    resolved_executor = AgentExecutor(
        resolved_settings,
        resolved_gateway,
        resolved_tools,
        emitter=resolved_emitter,
    )
    registry = register_phase4_specialists(
        settings=resolved_settings,
        gateway=resolved_gateway,
        tool_registry=resolved_tools,
        executor=resolved_executor,
        emitter=resolved_emitter,
        model_preferences=model_preferences,
        execution_budget=execution_budget,
    )
    return FactoryOrchestrator(settings=resolved_settings, registry=registry)


__all__ = [
    "compose_planning_factory",
    "register_phase4_specialists",
]
