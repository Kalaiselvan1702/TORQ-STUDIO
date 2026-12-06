"""Code Reviewer specialist agent implementation inheriting BaseAgent."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from torq_code.gateway import ConversationMessage, MessageRole
from torq_studio.agents.code_reviewer.definitions import build_code_reviewer_definition
from torq_studio.quality.contracts import CodeReviewInput, CodeReviewReport, ReviewVerdict
from torq_studio.runtime.base_agent import BaseAgent

if TYPE_CHECKING:
    from torq_studio.config import StudioSettings
    from torq_studio.runtime.context_builder import AgentContextBuilder
    from torq_studio.runtime.contracts import AgentContext, AgentDefinition, AgentInvocation
    from torq_studio.runtime.events import StudioEventEmitter
    from torq_studio.runtime.executor import AgentExecutor
    from torq_studio.runtime.validator import StructuredOutputValidator


class CodeReviewerAgent(BaseAgent):
    """Inspects changesets and workspace files read-only to emit ``CodeReviewReport``."""

    input_model = CodeReviewInput
    output_model = CodeReviewReport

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
            definition or build_code_reviewer_definition(),
            executor,
            settings,
            context_builder=context_builder,
            validator=validator,
            emitter=emitter,
        )

    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        """Construct review instructions grounded strictly in workspace evidence."""
        rendered = self.context_builder.render_user_prompt(context, self.definition)
        prior_refs = context.input_payload.get("prior_review_refs") or []
        guidance = (
            "Code Review Task Instructions:\n"
            "- Inspect the changeset_refs, developer_execution_report_refs, and actual "
            "workspace_inspection_refs.\n"
            "- Verify correctness, architecture compliance, security, reliability, "
            "maintainability, testing gaps, and requirement traceability.\n"
            "- Cite ONLY actual file paths and valid line ranges observed in the files.\n"
            "- Never use APPROVED when any OPEN CRITICAL or HIGH finding remains.\n"
        )
        if prior_refs:
            guidance += (
                "- Re-review context provided: verify whether prior review findings were "
                "properly resolved.\n"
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
        """Verify review IDs, upstream refs, and line-range evidence integrity."""
        rev_input = CodeReviewInput.model_validate(invocation.input_payload)
        report = CodeReviewReport.model_validate(parsed_data)
        errors: list[str] = []
        if report.project_id != rev_input.project_id:
            errors.append("CodeReviewReport.project_id mismatches CodeReviewInput.")
        if report.workflow_id != rev_input.workflow_id:
            errors.append("CodeReviewReport.workflow_id mismatches CodeReviewInput.")
        if (
            report.engineering_plan_reference.artifact_id
            != rev_input.engineering_plan_ref.artifact_id
        ):
            errors.append("CodeReviewReport.engineering_plan_reference mismatches input.")

        # Validate cited file paths and line bounds against inspected workspace evidence
        ev_by_path = {ev.relative_path: ev for ev in rev_input.workspace_inspection_refs}
        if ev_by_path:
            for finding in report.findings:
                if not finding.affected_file:
                    continue
                ev = ev_by_path.get(finding.affected_file)
                if ev is None:
                    errors.append(
                        f"Finding '{finding.finding_id}' cites unverified file "
                        f"'{finding.affected_file}'."
                    )
                    continue
                if finding.affected_line_start is not None:
                    max_line = max(ev.total_lines, 1)
                    if finding.affected_line_start > max_line or (
                        finding.affected_line_end is not None
                        and finding.affected_line_end > max_line
                    ):
                        errors.append(
                            f"Finding '{finding.finding_id}' line range "
                            f"{finding.affected_line_start}-{finding.affected_line_end} "
                            f"exceeds '{finding.affected_file}' ({ev.total_lines} lines)."
                        )

        if (
            report.verdict == ReviewVerdict.INCONCLUSIVE
            and not report.uncovered_files
            and not report.checks_performed
        ):
            errors.append("INCONCLUSIVE review must record checks_performed.")
        return errors


__all__ = ["CodeReviewerAgent"]
