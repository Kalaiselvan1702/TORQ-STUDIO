"""Developer Agent specialist implementation inheriting Phase 2 BaseAgent."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from torq_code.gateway import ConversationMessage, MessageRole
from torq_studio.agents.developer.definitions import build_developer_agent_definition
from torq_studio.development.command_policy import CommandPolicy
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
        command_policy: CommandPolicy | None = None,
    ) -> None:
        self.command_policy = command_policy or CommandPolicy(
            max_timeout_seconds=getattr(settings, "developer_command_timeout_seconds", 120),
            extended_timeout_seconds=getattr(
                settings, "developer_extended_command_timeout_seconds", None
            ),
        )
        super().__init__(
            definition or build_developer_agent_definition(command_policy=self.command_policy),
            executor,
            settings,
            context_builder=context_builder,
            validator=validator,
            emitter=emitter,
        )

    def _effective_policy_for_invocation(self, payload: dict[str, Any]) -> CommandPolicy:
        budget = payload.get("execution_budget") or {}
        if not isinstance(budget, dict):
            return self.command_policy
        max_to = budget.get("max_command_timeout_seconds")
        ext_to = budget.get("extended_timeout_seconds")
        if max_to is None and ext_to is None:
            return self.command_policy
        return CommandPolicy(
            allowed_executables=self.command_policy.allowed_executables,
            max_timeout_seconds=int(max_to or self.command_policy.max_timeout_seconds),
            extended_timeout_seconds=(
                int(ext_to) if ext_to is not None else self.command_policy.extended_timeout_seconds
            ),
            extended_timeout_categories=self.command_policy.extended_timeout_categories,
            max_arguments=self.command_policy.max_arguments,
            allow_package_installs=self.command_policy.allow_package_installs,
            allow_git_mutations=self.command_policy.allow_git_mutations,
            allow_network=self.command_policy.allow_network,
        )

    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        """Build structured task implementation prompt from bounded context."""
        rendered = self.context_builder.render_user_prompt(context, self.definition)
        task_id = context.input_payload.get("task_id", "")
        correction = context.input_payload.get("correction_feedback")
        policy = self._effective_policy_for_invocation(context.input_payload)
        ext_note = (
            f" (extended up to {policy.extended_timeout_seconds}s only for "
            f"{'/'.join(policy.extended_timeout_categories)})"
            if policy.extended_timeout_seconds is not None
            else ""
        )
        guidance = (
            "Task Execution Instructions:\n"
            f"- Authorized Task ID: {task_id}.\n"
            "- Propose minimal, high-quality code/test edits strictly aligned to "
            "acceptance_criteria and related_requirement_ids.\n"
            "- Do NOT repeatedly read files already preloaded in context; read only missing "
            "integration targets once, then emit your DeveloperChangeProposal JSON promptly.\n"
            "- Never return no_changes_needed=true if any expected_outputs file does not exist.\n"
            "- Include exact expected_original_sha256 hashes for every UPDATE operation.\n"
            "- Use read-only tools for discovery and request only allowlisted argv "
            f"validation commands ({', '.join(policy.allowed_executables)}). Commands execute via "
            "argv inside Docker (never concatenate shell strings; pass ['-c', '<code_str>'] "
            "for read-only stdlib checks).\n"
            "- CommandPolicy maximum timeout_seconds per command is "
            f"{policy.max_timeout_seconds}s{ext_note}. "
            f"Never set timeout_seconds above {policy.max_timeout_seconds}s "
            "for standard commands; split longer test suites or checks "
            "into smaller targeted commands.\n"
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
        policy = self._effective_policy_for_invocation(invocation.input_payload)
        for cmd in proposal.requested_validation_commands:
            max_allowed = policy.effective_max_timeout_for(cmd.executable, cmd.arguments)
            if cmd.timeout_seconds > max_allowed:
                errors.append(
                    f"Validation command '{cmd.command_id}' ({cmd.executable}) specifies "
                    f"timeout_seconds={cmd.timeout_seconds}s which exceeds CommandPolicy maximum "
                    f"{max_allowed}s. Reduce timeout_seconds to <= {max_allowed}s or split the "
                    "operation into smaller bounded commands."
                )
        return errors


__all__ = ["DeveloperAgent"]
