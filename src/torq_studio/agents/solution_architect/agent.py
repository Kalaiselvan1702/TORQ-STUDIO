"""Solution Architect specialist agent implementation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from torq_code.gateway import ConversationMessage, MessageRole
from torq_studio.agents.contracts import (
    ArchitectureDesignInput,
    ArchitectureSpecification,
    validate_architecture_against_requirements,
)
from torq_studio.agents.definitions import build_solution_architect_definition
from torq_studio.runtime.base_agent import BaseAgent

if TYPE_CHECKING:
    from torq_studio.config import StudioSettings
    from torq_studio.runtime.context_builder import AgentContextBuilder
    from torq_studio.runtime.contracts import AgentContext, AgentDefinition, AgentInvocation
    from torq_studio.runtime.events import StudioEventEmitter
    from torq_studio.runtime.executor import AgentExecutor
    from torq_studio.runtime.validator import StructuredOutputValidator


class SolutionArchitectAgent(BaseAgent):
    """Translates approved RequirementsSpecifications into validated architectures."""

    input_model = ArchitectureDesignInput
    output_model = ArchitectureSpecification

    def __init__(
        self,
        executor: AgentExecutor,
        settings: StudioSettings,
        *,
        definition: AgentDefinition | None = None,
        context_builder: AgentContextBuilder | None = None,
        validator: StructuredOutputValidator | None = None,
        emitter: StudioEventEmitter | None = None,
    ) -> None:
        super().__init__(
            definition or build_solution_architect_definition(),
            executor,
            settings,
            context_builder=context_builder,
            validator=validator,
            emitter=emitter,
        )

    def validate_input(self, invocation: AgentInvocation) -> list[str]:
        """Validate upstream approved requirements and detect stale context contradictions."""
        errors = super().validate_input(invocation)
        if errors:
            return errors

        design_input = ArchitectureDesignInput.model_validate(invocation.input_payload)
        req_ref = design_input.requirements_artifact_ref
        for item in invocation.context_items:
            if item.source_type != "artifact":
                continue
            if item.metadata.get("artifact_type") != "requirements_specification":
                continue
            ctx_art_id = item.metadata.get("artifact_id")
            ctx_ver = item.metadata.get("version")
            ctx_status = item.metadata.get("approval_status")
            if ctx_art_id and ctx_art_id != req_ref.artifact_id:
                errors.append(
                    f"Context requirements artifact '{ctx_art_id}' mismatches payload ref "
                    f"'{req_ref.artifact_id}'."
                )
            if ctx_ver and int(ctx_ver) != req_ref.version:
                errors.append(
                    f"Stale requirements version v{req_ref.version}; context shows v{ctx_ver}."
                )
            if not design_input.diagnostic_mode and ctx_status and ctx_status != "approved":
                errors.append(
                    f"Context requirements artifact '{ctx_art_id}@v{ctx_ver}' is "
                    f"'{ctx_status}', not 'approved'."
                )
        return errors

    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        """Build architecture prompt messages referencing the approved requirements."""
        rendered = self.context_builder.render_user_prompt(context, self.definition)
        req_ref = context.input_payload.get("requirements_artifact_ref", {})
        diagnostic = bool(context.input_payload.get("diagnostic_mode", False))
        feedback = context.input_payload.get("revision_feedback")

        guidance = (
            "Task Instructions:\n"
            f"- Source Requirements Artifact: id={req_ref.get('artifact_id')}, "
            f"version={req_ref.get('version')}, status={req_ref.get('approval_status')}.\n"
            f"- Diagnostic Mode: {diagnostic}. Preserve this accurately in diagnostic_only.\n"
            "- Map every component, ADR, principle, and technology decision to valid FR-*/NFR-* "
            "IDs from the approved RequirementsSpecification.\n"
            "- Ensure architecture_diagram_mermaid uses raw Mermaid syntax and contains every "
            "declared COMP-* ID.\n"
            "- Do NOT implement source code or modify project files.\n"
        )
        if feedback:
            guidance += f"- Address this human review feedback explicitly: {feedback}\n"

        return [
            ConversationMessage(role=MessageRole.SYSTEM, content=context.system_instructions),
            ConversationMessage(role=MessageRole.USER, content=f"{guidance}\n{rendered}"),
        ]

    def validate_domain_output(
        self,
        invocation: AgentInvocation,
        parsed_data: dict[str, Any],
    ) -> list[str]:
        """Verify requirement IDs, artifact versions, and diagnostic flags match input."""
        design_input = ArchitectureDesignInput.model_validate(invocation.input_payload)
        arch = ArchitectureSpecification.model_validate(parsed_data)
        return validate_architecture_against_requirements(
            arch,
            design_input.requirements_spec,
            req_ref=design_input.requirements_artifact_ref,
            diagnostic_mode=design_input.diagnostic_mode,
        )


__all__ = ["SolutionArchitectAgent"]
