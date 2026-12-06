"""QA / Test Engineer specialist agent implementation inheriting BaseAgent."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from torq_code.gateway import ConversationMessage, MessageRole
from torq_studio.agents.qa_engineer.definitions import build_qa_engineer_definition
from torq_studio.quality.contracts import QATestInput, QATestProposal
from torq_studio.runtime.base_agent import BaseAgent

if TYPE_CHECKING:
    from torq_studio.config import StudioSettings
    from torq_studio.runtime.context_builder import AgentContextBuilder
    from torq_studio.runtime.contracts import AgentContext, AgentDefinition, AgentInvocation
    from torq_studio.runtime.events import StudioEventEmitter
    from torq_studio.runtime.executor import AgentExecutor
    from torq_studio.runtime.validator import StructuredOutputValidator


class QAEngineerAgent(BaseAgent):
    """Designs requirement-traceable ``QATestPlan`` and sandbox commands without writing files."""

    input_model = QATestInput
    output_model = QATestProposal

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
            definition or build_qa_engineer_definition(),
            executor,
            settings,
            context_builder=context_builder,
            validator=validator,
            emitter=emitter,
        )

    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        """Construct bounded QA planning and test command selection instructions."""
        rendered = self.context_builder.render_user_prompt(context, self.definition)
        previous_qa = context.input_payload.get("previous_qa_report_refs") or []
        guidance = (
            "QA Engineering Task Instructions:\n"
            "- Design a QATestPlan covering applicable unit, integration, e2e, security, "
            "and reliability checks traced to requirement IDs.\n"
            "- Propose only allowlisted StructuredCommandRequest commands matching discovered "
            "test frameworks.\n"
            "- Do NOT fabricate numerical performance targets if absent in requirements.\n"
            "- Request new tests via test_implementation_requests rather than editing files.\n"
        )
        if previous_qa:
            guidance += "- This is a QA retest: include regression coverage for fixed failures.\n"
        return [
            ConversationMessage(role=MessageRole.SYSTEM, content=context.system_instructions),
            ConversationMessage(role=MessageRole.USER, content=f"{guidance}\n{rendered}"),
        ]

    def validate_domain_output(
        self,
        invocation: AgentInvocation,
        parsed_data: dict[str, Any],
    ) -> list[str]:
        """Validate QA proposal alignment with project, workflow, and upstream specs."""
        qa_input = QATestInput.model_validate(invocation.input_payload)
        proposal = QATestProposal.model_validate(parsed_data)
        errors: list[str] = []
        if proposal.test_plan.project_id != qa_input.project_id:
            errors.append("QATestPlan.project_id mismatches QATestInput.")
        if proposal.test_plan.workflow_id != qa_input.workflow_id:
            errors.append("QATestPlan.workflow_id mismatches QATestInput.")
        if (
            proposal.test_plan.requirements_reference.artifact_id
            != qa_input.requirements_ref.artifact_id
        ):
            errors.append("QATestPlan.requirements_reference mismatches input.")
        return errors


__all__ = ["QAEngineerAgent"]
