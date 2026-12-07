"""Immutable Phase 4 specialist ``AgentDefinition`` builders and least-privilege profiles."""

from __future__ import annotations

from torq_code.tools import PermissionCategory
from torq_studio.agents.contracts import (
    ENGINEERING_PLANNER_ID,
    REQUIREMENTS_ANALYST_ID,
    SOLUTION_ARCHITECT_ID,
    ArchitectureDesignInput,
    ArchitectureSpecification,
    EngineeringPlan,
    EngineeringPlanningInput,
    RequirementsAnalysisInput,
    RequirementsSpecification,
)
from torq_studio.agents.prompts import (
    ENGINEERING_PLANNER_PROMPT_VERSION,
    ENGINEERING_PLANNER_SYSTEM_INSTRUCTIONS,
    REQUIREMENTS_ANALYST_PROMPT_VERSION,
    REQUIREMENTS_ANALYST_SYSTEM_INSTRUCTIONS,
    SOLUTION_ARCHITECT_PROMPT_VERSION,
    SOLUTION_ARCHITECT_SYSTEM_INSTRUCTIONS,
)
from torq_studio.runtime.budget import ExecutionBudget
from torq_studio.runtime.contracts import AgentDefinition, ModelPreference
from torq_studio.runtime.permissions import ToolPermissionProfile

READ_ONLY_ANALYSIS_TOOLS: tuple[str, ...] = (
    "get_project_structure",
    "list_files",
    "read_file",
    "search_files",
)

READ_ONLY_ARCHITECTURE_TOOLS: tuple[str, ...] = (
    "get_project_structure",
    "list_files",
    "read_file",
    "search_files",
    "search_in_files",
    "search_code",
)

DENIED_MUTATION_AND_EXECUTION_TOOLS: tuple[str, ...] = (
    "create_file",
    "write_file",
    "edit_file",
    "apply_patch",
    "rename_file",
    "create_directory",
    "delete_file",
    "delete_directory",
    "delete_directory_recursive",
    "run_pytest",
    "run_python_compile",
)


def build_readonly_permission_profile(
    profile_name: str,
    *,
    allowed_tools: tuple[str, ...] = READ_ONLY_ARCHITECTURE_TOOLS,
) -> ToolPermissionProfile:
    """Create a strictly least-privilege read-only ``ToolPermissionProfile``."""
    return ToolPermissionProfile(
        profile_name=profile_name,
        read_only=True,
        allowed_categories=(PermissionCategory.READ_ONLY,),
        allowed_tools=allowed_tools,
        denied_tools=DENIED_MUTATION_AND_EXECUTION_TOOLS,
        allow_validation_tools=False,
        require_approval_for_writes=True,
        require_approval_for_dangerous=True,
    )


def default_specialist_model_preferences() -> ModelPreference:
    """Return conservative model preferences preserving configured cloud/local policy."""
    return ModelPreference(
        temperature=0.1,
        require_local_only=False,
        allow_cloud_inference=None,
        allow_cloud_code_context=None,
    )


def default_specialist_budget() -> ExecutionBudget:
    """Return expanded bounded execution limits for planning & quality specialists."""
    return ExecutionBudget(
        max_iterations=25,
        max_tool_calls=60,
        max_wall_clock_seconds=900.0,
        request_timeout_seconds=180.0,
        max_schema_repair_attempts=1,
        max_context_chars=96_000,
        max_output_tokens=16384,
    )


def build_requirements_analyst_definition(
    *,
    enabled: bool = True,
    model_preferences: ModelPreference | None = None,
    execution_budget: ExecutionBudget | None = None,
) -> AgentDefinition:
    """Build the validated ``AgentDefinition`` for Requirements Analyst."""
    return AgentDefinition(
        agent_id=REQUIREMENTS_ANALYST_ID,
        name="Requirements Analyst",
        description=(
            "Transforms project briefs into structured, traceable Software Requirements "
            "Specifications without inventing unsupported scope or metrics."
        ),
        role="Software Requirements Analysis Specialist",
        version=REQUIREMENTS_ANALYST_PROMPT_VERSION,
        system_instructions=REQUIREMENTS_ANALYST_SYSTEM_INSTRUCTIONS,
        input_schema=RequirementsAnalysisInput.model_json_schema(),
        output_schema=RequirementsSpecification.model_json_schema(),
        permission_profile=build_readonly_permission_profile(
            "requirements_analyst_readonly",
            allowed_tools=READ_ONLY_ANALYSIS_TOOLS,
        ),
        model_preferences=model_preferences or default_specialist_model_preferences(),
        execution_budget=execution_budget or default_specialist_budget(),
        enabled=enabled,
    )


def build_solution_architect_definition(
    *,
    enabled: bool = True,
    model_preferences: ModelPreference | None = None,
    execution_budget: ExecutionBudget | None = None,
) -> AgentDefinition:
    """Build the validated ``AgentDefinition`` for Solution Architect."""
    return AgentDefinition(
        agent_id=SOLUTION_ARCHITECT_ID,
        name="Solution Architect",
        description=(
            "Translates approved RequirementsSpecifications into requirement-driven "
            "ArchitectureSpecifications with ADRs, security boundaries, and Mermaid diagrams."
        ),
        role="Software Architecture and Technical Design Specialist",
        version=SOLUTION_ARCHITECT_PROMPT_VERSION,
        system_instructions=SOLUTION_ARCHITECT_SYSTEM_INSTRUCTIONS,
        input_schema=ArchitectureDesignInput.model_json_schema(),
        output_schema=ArchitectureSpecification.model_json_schema(),
        permission_profile=build_readonly_permission_profile(
            "solution_architect_readonly",
            allowed_tools=READ_ONLY_ARCHITECTURE_TOOLS,
        ),
        model_preferences=model_preferences or default_specialist_model_preferences(),
        execution_budget=execution_budget or default_specialist_budget(),
        enabled=enabled,
    )


def build_engineering_planner_definition(
    *,
    enabled: bool = True,
    model_preferences: ModelPreference | None = None,
    execution_budget: ExecutionBudget | None = None,
) -> AgentDefinition:
    """Build the validated ``AgentDefinition`` for Engineering Planner."""
    return AgentDefinition(
        agent_id=ENGINEERING_PLANNER_ID,
        name="Engineering Planner",
        description=(
            "Translates approved Requirements and Architecture specifications into a "
            "dependency-validated EngineeringPlan ready for sequential Phase 5 delivery."
        ),
        role="Software Engineering Planning Specialist",
        version=ENGINEERING_PLANNER_PROMPT_VERSION,
        system_instructions=ENGINEERING_PLANNER_SYSTEM_INSTRUCTIONS,
        input_schema=EngineeringPlanningInput.model_json_schema(),
        output_schema=EngineeringPlan.model_json_schema(),
        permission_profile=build_readonly_permission_profile(
            "engineering_planner_readonly",
            allowed_tools=READ_ONLY_ARCHITECTURE_TOOLS,
        ),
        model_preferences=model_preferences or default_specialist_model_preferences(),
        execution_budget=execution_budget or default_specialist_budget(),
        enabled=enabled,
    )


def build_phase4_specialist_definitions(
    *,
    model_preferences: ModelPreference | None = None,
    execution_budget: ExecutionBudget | None = None,
) -> tuple[AgentDefinition, AgentDefinition, AgentDefinition]:
    """Return all three Phase 4 specialist ``AgentDefinition`` objects."""
    return (
        build_requirements_analyst_definition(
            model_preferences=model_preferences,
            execution_budget=execution_budget,
        ),
        build_solution_architect_definition(
            model_preferences=model_preferences,
            execution_budget=execution_budget,
        ),
        build_engineering_planner_definition(
            model_preferences=model_preferences,
            execution_budget=execution_budget,
        ),
    )


def build_phase6_specialist_definitions(
    *,
    model_preferences: ModelPreference | None = None,
    execution_budget: ExecutionBudget | None = None,
) -> tuple[AgentDefinition, AgentDefinition, AgentDefinition, AgentDefinition]:
    """Return all four Phase 6 specialist ``AgentDefinition`` objects."""
    from torq_studio.agents.code_reviewer.definitions import build_code_reviewer_definition
    from torq_studio.agents.debugger.definitions import build_debugger_agent_definition
    from torq_studio.agents.documentation.definitions import build_documentation_agent_definition
    from torq_studio.agents.qa_engineer.definitions import build_qa_engineer_definition

    return (
        build_code_reviewer_definition(
            model_preferences=model_preferences,
            execution_budget=execution_budget,
        ),
        build_qa_engineer_definition(
            model_preferences=model_preferences,
            execution_budget=execution_budget,
        ),
        build_debugger_agent_definition(
            model_preferences=model_preferences,
            execution_budget=execution_budget,
        ),
        build_documentation_agent_definition(
            model_preferences=model_preferences,
            execution_budget=execution_budget,
        ),
    )


__all__ = [
    "DENIED_MUTATION_AND_EXECUTION_TOOLS",
    "READ_ONLY_ANALYSIS_TOOLS",
    "READ_ONLY_ARCHITECTURE_TOOLS",
    "build_engineering_planner_definition",
    "build_phase4_specialist_definitions",
    "build_phase6_specialist_definitions",
    "build_readonly_permission_profile",
    "build_requirements_analyst_definition",
    "build_solution_architect_definition",
    "default_specialist_budget",
    "default_specialist_model_preferences",
]
