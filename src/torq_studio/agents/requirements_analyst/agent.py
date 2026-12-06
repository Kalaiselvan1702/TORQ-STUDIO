"""Requirements Analyst specialist agent implementation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from torq_code.gateway import ConversationMessage, MessageRole
from torq_studio.agents.contracts import (
    RequirementsAnalysisInput,
    RequirementsSpecification,
)
from torq_studio.agents.definitions import build_requirements_analyst_definition
from torq_studio.runtime.base_agent import BaseAgent

if TYPE_CHECKING:
    from torq_studio.config import StudioSettings
    from torq_studio.runtime.context_builder import AgentContextBuilder
    from torq_studio.runtime.contracts import AgentContext, AgentDefinition, AgentInvocation
    from torq_studio.runtime.events import StudioEventEmitter
    from torq_studio.runtime.executor import AgentExecutor
    from torq_studio.runtime.validator import StructuredOutputValidator


class RequirementsAnalystAgent(BaseAgent):
    """Converts natural-language project briefs into validated RequirementsSpecifications."""

    input_model = RequirementsAnalysisInput
    output_model = RequirementsSpecification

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
            definition or build_requirements_analyst_definition(),
            executor,
            settings,
            context_builder=context_builder,
            validator=validator,
            emitter=emitter,
        )

    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        """Build structured prompt messages from the bounded brief context."""
        rendered = self.context_builder.render_user_prompt(context, self.definition)
        feedback = context.input_payload.get("revision_feedback")
        guidance = (
            "Task Instructions:\n"
            "- Analyze the project brief thoroughly without inventing unsupported features, "
            "stakeholders, or quantitative NFR numbers.\n"
            "- Capture missing details as open_questions or explicit assumptions.\n"
            "- If revision_feedback is present, revise the specification while preserving "
            "accurate confirmed facts and stable identifiers.\n"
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
        """Ensure output preserves core project identity and passes SRS invariants."""
        spec = RequirementsSpecification.model_validate(parsed_data)
        brief_name = str(invocation.input_payload.get("project_name", "")).strip()
        if brief_name and not spec.project_name.strip():
            return ["RequirementsSpecification.project_name must be populated from the brief."]
        return []


__all__ = ["RequirementsAnalystAgent"]
