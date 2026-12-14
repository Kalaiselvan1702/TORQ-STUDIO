"""Immutable AgentDefinition and least-privilege profile for Phase 5 Developer Agent."""

from __future__ import annotations

import copy
from typing import Any

from torq_studio.agents.definitions import build_readonly_permission_profile
from torq_studio.agents.developer.prompts import (
    DEVELOPER_PROMPT_VERSION,
    DEVELOPER_SYSTEM_INSTRUCTIONS,
)
from torq_studio.development.command_policy import CommandPolicy
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    DeveloperChangeProposal,
    DeveloperTaskInput,
)
from torq_studio.runtime.budget import ExecutionBudget
from torq_studio.runtime.contracts import AgentDefinition, ModelPreference

# Model-facing DeveloperAgent is strictly read-only; all mutations & commands route
# through PatchValidator -> AtomicPatchApplier -> CommandPolicy -> Docker SandboxRunner.
DEVELOPER_MODEL_READ_TOOLS: tuple[str, ...] = (
    "get_project_structure",
    "list_files",
    "read_file",
    "search_files",
    "search_in_files",
    "search_code",
)


def default_developer_budget() -> ExecutionBudget:
    """Bounded runtime budget enforced on DeveloperAgent."""
    return ExecutionBudget(
        max_iterations=30,
        max_tool_calls=40,
        max_wall_clock_seconds=900.0,
        request_timeout_seconds=180.0,
        max_schema_repair_attempts=2,
        max_context_chars=96_000,
        max_output_tokens=16384,
    )


def default_developer_model_preferences() -> ModelPreference:
    """Conservative deterministic temperature preserving Studio consent defaults."""
    return ModelPreference(
        temperature=0.1,
        require_local_only=False,
        allow_cloud_inference=None,
        allow_cloud_code_context=None,
    )


def build_developer_output_schema(
    command_policy: CommandPolicy | None = None,
) -> dict[str, Any]:
    """Return DeveloperChangeProposal JSON Schema synchronized with CommandPolicy limits."""
    policy = command_policy or CommandPolicy()
    schema = copy.deepcopy(DeveloperChangeProposal.model_json_schema())
    defs = schema.get("$defs")
    if isinstance(defs, dict):
        cmd_def = defs.get("StructuredCommandRequest")
        if isinstance(cmd_def, dict):
            props = cmd_def.get("properties")
            if isinstance(props, dict) and isinstance(props.get("timeout_seconds"), dict):
                props["timeout_seconds"]["maximum"] = int(policy.max_timeout_seconds)
                props["timeout_seconds"]["description"] = (
                    f"Command timeout in seconds (1-{int(policy.max_timeout_seconds)}s per "
                    "CommandPolicy). Split long runs into bounded commands."
                )
    return schema


def build_developer_agent_definition(
    *,
    enabled: bool = True,
    model_preferences: ModelPreference | None = None,
    execution_budget: ExecutionBudget | None = None,
    command_policy: CommandPolicy | None = None,
) -> AgentDefinition:
    """Construct the validated ``AgentDefinition`` for ``developer_agent``."""
    return AgentDefinition(
        agent_id=DEVELOPER_AGENT_ID,
        name="Developer Agent",
        description=(
            "Autonomous Software Implementation Specialist that inspects authorized workspace "
            "files and produces structured, hash-verified code change proposals."
        ),
        role="Autonomous Software Implementation Specialist",
        version=DEVELOPER_PROMPT_VERSION,
        system_instructions=DEVELOPER_SYSTEM_INSTRUCTIONS,
        input_schema=DeveloperTaskInput.model_json_schema(),
        output_schema=build_developer_output_schema(command_policy),
        permission_profile=build_readonly_permission_profile(
            "developer_agent_proposal_only",
            allowed_tools=DEVELOPER_MODEL_READ_TOOLS,
        ),
        model_preferences=model_preferences or default_developer_model_preferences(),
        execution_budget=execution_budget or default_developer_budget(),
        enabled=enabled,
    )


__all__ = [
    "DEVELOPER_MODEL_READ_TOOLS",
    "build_developer_agent_definition",
    "build_developer_output_schema",
    "default_developer_budget",
    "default_developer_model_preferences",
]
