"""Engineering Planner specialist agent implementation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from torq_code.gateway import ConversationMessage, MessageRole
from torq_studio.agents.contracts import (
    EngineeringPlan,
    EngineeringPlanningInput,
    validate_plan_against_upstream,
)
from torq_studio.agents.definitions import build_engineering_planner_definition
from torq_studio.runtime.base_agent import BaseAgent

if TYPE_CHECKING:
    from torq_studio.config import StudioSettings
    from torq_studio.runtime.context_builder import AgentContextBuilder
    from torq_studio.runtime.contracts import AgentContext, AgentDefinition, AgentInvocation
    from torq_studio.runtime.events import StudioEventEmitter
    from torq_studio.runtime.executor import AgentExecutor
    from torq_studio.runtime.validator import StructuredOutputValidator


class EngineeringPlannerAgent(BaseAgent):
    """Translates approved Requirements and Architecture specs into validated DAG plans."""

    input_model = EngineeringPlanningInput
    output_model = EngineeringPlan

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
            definition or build_engineering_planner_definition(),
            executor,
            settings,
            context_builder=context_builder,
            validator=validator,
            emitter=emitter,
        )

    def validate_input(self, invocation: AgentInvocation) -> list[str]:
        """Validate upstream approved artifacts and check context consistency."""
        errors = super().validate_input(invocation)
        if errors:
            return errors

        plan_input = EngineeringPlanningInput.model_validate(invocation.input_payload)
        req_ref = plan_input.requirements_artifact_ref
        arch_ref = plan_input.architecture_artifact_ref

        for item in invocation.context_items:
            if item.source_type != "artifact":
                continue
            atype = item.metadata.get("artifact_type")
            cid = item.metadata.get("artifact_id")
            cver = item.metadata.get("version")
            cstatus = item.metadata.get("approval_status")
            if atype == "requirements_specification":
                if cid and cid != req_ref.artifact_id:
                    errors.append(
                        f"Context requirements artifact '{cid}' mismatches '{req_ref.artifact_id}'."
                    )
                if cver and int(cver) != req_ref.version:
                    errors.append(
                        f"Stale requirements version v{req_ref.version}; context has v{cver}."
                    )
                if cstatus and cstatus != "approved":
                    errors.append(f"Context requirements '{cid}@v{cver}' status is '{cstatus}'.")
            elif atype == "architecture_specification":
                if cid and cid != arch_ref.artifact_id:
                    errors.append(
                        f"Context architecture artifact '{cid}' mismatches "
                        f"'{arch_ref.artifact_id}'."
                    )
                if cver and int(cver) != arch_ref.version:
                    errors.append(
                        f"Stale architecture version v{arch_ref.version}; context has v{cver}."
                    )
                if cstatus and cstatus != "approved":
                    errors.append(f"Context architecture '{cid}@v{cver}' status is '{cstatus}'.")
        return errors

    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        """Build engineering planning prompt referencing approved upstream specifications."""
        rendered = self.context_builder.render_user_prompt(context, self.definition)
        req_ref = context.input_payload.get("requirements_artifact_ref", {})
        arch_ref = context.input_payload.get("architecture_artifact_ref", {})
        feedback = context.input_payload.get("revision_feedback")

        guidance = (
            "Task Instructions:\n"
            f"- Approved Requirements Artifact: id={req_ref.get('artifact_id')}, "
            f"version={req_ref.get('version')}.\n"
            f"- Approved Architecture Artifact: id={arch_ref.get('artifact_id')}, "
            f"version={arch_ref.get('version')}.\n"
            "- Decompose work into EPIC-* and TASK-* work items forming a strict acyclic DAG.\n"
            "- Reference only valid FR-*/NFR-* and COMP-* identifiers.\n"
            "- Do NOT fabricate hour estimates, assign nonexistent agents, or mark "
            "ready_for_developer_execution=true if unresolved decisions remain.\n"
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
        """Validate upstream provenance, component/requirement coverage, and DAG order."""
        plan_input = EngineeringPlanningInput.model_validate(invocation.input_payload)
        plan = EngineeringPlan.model_validate(parsed_data)
        return validate_plan_against_upstream(
            plan,
            plan_input.requirements_spec,
            plan_input.architecture_spec,
            req_ref=plan_input.requirements_artifact_ref,
            arch_ref=plan_input.architecture_artifact_ref,
        )


__all__ = ["EngineeringPlannerAgent"]
