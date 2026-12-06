"""Debugger specialist agent implementation inheriting BaseAgent."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from torq_code.gateway import ConversationMessage, MessageRole
from torq_studio.agents.debugger.definitions import build_debugger_agent_definition
from torq_studio.quality.contracts import (
    DebuggingInput,
    DebuggingReport,
    HypothesisVerificationStatus,
)
from torq_studio.runtime.base_agent import BaseAgent

if TYPE_CHECKING:
    from torq_studio.config import StudioSettings
    from torq_studio.runtime.context_builder import AgentContextBuilder
    from torq_studio.runtime.contracts import AgentContext, AgentDefinition, AgentInvocation
    from torq_studio.runtime.events import StudioEventEmitter
    from torq_studio.runtime.executor import AgentExecutor
    from torq_studio.runtime.validator import StructuredOutputValidator


class DebuggerAgent(BaseAgent):
    """Investigates execution/QA/review failures read-only and outputs ``DebuggingReport``."""

    input_model = DebuggingInput
    output_model = DebuggingReport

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
            definition or build_debugger_agent_definition(),
            executor,
            settings,
            context_builder=context_builder,
            validator=validator,
            emitter=emitter,
        )

    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        """Construct diagnostic prompt grounded in observed failures and source evidence."""
        rendered = self.context_builder.render_user_prompt(context, self.definition)
        guidance = (
            "Debugging & Root Cause Analysis Instructions:\n"
            "- Reconstruct the failure from command_results, qa_report_refs, "
            "code_review_finding_refs, and source_references.\n"
            "- Distinguish verified_root_causes from root_cause_hypotheses; record "
            "supporting_evidence and contradictory_evidence.\n"
            "- Never claim VERIFIED without explicit observed evidence.\n"
            "- Propose conceptual remediation via proposed_remediation without applying patches.\n"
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
        """Enforce diagnostic evidence invariants and workflow alignment."""
        dbg_in = DebuggingInput.model_validate(invocation.input_payload)
        report = DebuggingReport.model_validate(parsed_data)
        errors: list[str] = []
        if report.project_id != dbg_in.project_id:
            errors.append("DebuggingReport.project_id mismatches DebuggingInput.")
        if report.workflow_id != dbg_in.workflow_id:
            errors.append("DebuggingReport.workflow_id mismatches DebuggingInput.")
        if not report.observed_evidence:
            errors.append("DebuggingReport must include non-empty observed_evidence.")
        for hyp in report.root_cause_hypotheses:
            if (
                hyp.verification_status
                in {HypothesisVerificationStatus.VERIFIED, HypothesisVerificationStatus.CONFIRMED}
                and not hyp.supporting_evidence
            ):
                errors.append(
                    f"Hypothesis '{hyp.hypothesis_id}' marked verified without supporting_evidence."
                )
        return errors


__all__ = ["DebuggerAgent"]
