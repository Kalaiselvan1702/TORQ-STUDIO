"""Documentation specialist agent implementation inheriting BaseAgent."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from torq_code.gateway import ConversationMessage, MessageRole
from torq_studio.agents.documentation.definitions import build_documentation_agent_definition
from torq_studio.quality.contracts import (
    DocumentationCategory,
    DocumentationInput,
    DocumentationPackage,
)
from torq_studio.runtime.base_agent import BaseAgent

if TYPE_CHECKING:
    from torq_studio.config import StudioSettings
    from torq_studio.runtime.context_builder import AgentContextBuilder
    from torq_studio.runtime.contracts import AgentContext, AgentDefinition, AgentInvocation
    from torq_studio.runtime.events import StudioEventEmitter
    from torq_studio.runtime.executor import AgentExecutor
    from torq_studio.runtime.validator import StructuredOutputValidator


class DocumentationAgent(BaseAgent):
    """Generates verified Markdown ``DocumentationPackage`` artifacts read-only."""

    input_model = DocumentationInput
    output_model = DocumentationPackage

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
            definition or build_documentation_agent_definition(),
            executor,
            settings,
            context_builder=context_builder,
            validator=validator,
            emitter=emitter,
        )

    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        """Construct grounded documentation synthesis instructions."""
        rendered = self.context_builder.render_user_prompt(context, self.definition)
        feedback = context.input_payload.get("revision_feedback")
        guidance = (
            "Documentation Synthesis Instructions:\n"
            "- Generate accurate Markdown documents grounded strictly in "
            "verified_workspace_files, verified_test_commands, verified_test_summary, "
            "and approved design artifacts.\n"
            "- Generate API docs ONLY if verified_api_surfaces is non-empty, and Database "
            "docs ONLY if verified_database_schemas is non-empty.\n"
            "- Only cite file paths and commands present in verified evidence.\n"
        )
        if feedback:
            guidance += f"- Address these validation discrepancies cleanly: {feedback}\n"
        return [
            ConversationMessage(role=MessageRole.SYSTEM, content=context.system_instructions),
            ConversationMessage(role=MessageRole.USER, content=f"{guidance}\n{rendered}"),
        ]

    def validate_domain_output(
        self,
        invocation: AgentInvocation,
        parsed_data: dict[str, Any],
    ) -> list[str]:
        """Verify alignment with project/workflow and guard unsupported API/DB claims."""
        doc_in = DocumentationInput.model_validate(invocation.input_payload)
        pkg = DocumentationPackage.model_validate(parsed_data)
        errors: list[str] = []
        if pkg.project_id != doc_in.project_id:
            errors.append("DocumentationPackage.project_id mismatches DocumentationInput.")
        if pkg.workflow_id != doc_in.workflow_id:
            errors.append("DocumentationPackage.workflow_id mismatches DocumentationInput.")
        for doc in pkg.documents:
            if (
                doc.document_type == DocumentationCategory.API
                and not doc_in.verified_api_surfaces
                and doc.completeness_status == "COMPLETE"
            ):
                errors.append(
                    f"API document '{doc.document_id}' cannot claim COMPLETE without "
                    "verified_api_surfaces evidence."
                )
            if (
                doc.document_type == DocumentationCategory.DATABASE
                and not doc_in.verified_database_schemas
                and doc.completeness_status == "COMPLETE"
            ):
                errors.append(
                    f"Database document '{doc.document_id}' cannot claim COMPLETE without "
                    "verified_database_schemas evidence."
                )
        return errors


__all__ = ["DocumentationAgent"]
