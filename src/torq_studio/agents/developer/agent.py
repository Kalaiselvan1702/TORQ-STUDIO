"""Developer Agent specialist implementation inheriting Phase 2 BaseAgent."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from torq_code.gateway import ConversationMessage, MessageRole
from torq_studio.agents.developer.definitions import build_developer_agent_definition
from torq_studio.development.contracts import DeveloperChangeProposal, DeveloperTaskInput
from torq_studio.runtime.base_agent import BaseAgent

if TYPE_CHECKING:
    from torq_studio.config import StudioSettings
    from torq_studio.runtime.context_builder import AgentContextBuilder
    from torq_studio.runtime.contracts import AgentContext, AgentDefinition, AgentInvocation
    from torq_studio.runtime.events import StudioEventEmitter
    from torq_studio.runtime.executor import AgentExecutor
    from torq_studio.runtime.validator import StructuredOutputValidator


class DeveloperAgent(BaseAgent):
    """Produces schema-validated ``DeveloperChangeProposal`` objects for approved tasks."""

    input_model = DeveloperTaskInput
    output_model = DeveloperChangeProposal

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
            definition or build_developer_agent_definition(),
            executor,
            settings,
            context_builder=context_builder,
            validator=validator,
            emitter=emitter,
        )

    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        """Build structured task implementation prompt from bounded context."""
        rendered = self.context_builder.render_user_prompt(context, self.definition)
        task_id = context.input_payload.get("task_id", "")
        correction = context.input_payload.get("correction_feedback")
        guidance = (
            "Task Execution Instructions:\n"
            f"- Authorized Task ID: {task_id}.\n"
            "- Propose minimal, high-quality code/test edits strictly aligned to "
            "acceptance_criteria and related_requirement_ids.\n"
            "- Include exact expected_original_sha256 hashes for every UPDATE operation.\n"
            "- Request only allowlisted sandbox validation commands.\n"
        )
        if correction:
            guidance += (
                "- Prior validation failed. Address ONLY these bounded errors cleanly:\n"
                f"  {correction}\n"
            )
        return [
            ConversationMessage(role=MessageRole.SYSTEM, content=context.system_instructions),
            ConversationMessage(role=MessageRole.USER, content=f"{guidance}\n{rendered}"),
        ]

    def validate_domain_output(
        self,
        invocation: AgentInvocation,
        parsed_data: dict[str, Any],
    ) -> list[str]:
        """Ensure proposal strictly matches the invoked task and requirement scope."""
        task_input = DeveloperTaskInput.model_validate(invocation.input_payload)
        proposal = DeveloperChangeProposal.model_validate(parsed_data)
        errors: list[str] = []
        if proposal.task_id != task_input.task_id:
            errors.append(
                f"Proposal task_id '{proposal.task_id}' does not match '{task_input.task_id}'."
            )
        return errors


__all__ = ["DeveloperAgent"]
