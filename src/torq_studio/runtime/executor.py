"""Shared agent executor coordinating ModelGateway and ToolRegistry."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from torq_code.errors import ToolError, ToolPermissionError
from torq_code.gateway import (
    ConversationMessage,
    InferenceRequest,
    InferenceResponse,
    MessageRole,
    ResponseKind,
)
from torq_code.gateway.model_registry import ModelRegistry
from torq_studio.errors import AgentExecutionError
from torq_studio.runtime.budget import BudgetTracker, ExecutionTimeoutError
from torq_studio.runtime.events import (
    EVENT_MODEL_REQUEST_STARTED,
    EVENT_TOOL_CALL_COMPLETED,
    EVENT_TOOL_CALL_REQUESTED,
    StudioEventEmitter,
)
from torq_studio.runtime.permissions import ToolAuthorizer, map_tool_permission_error

if TYPE_CHECKING:
    from torq_code.agent.constraints import TaskConstraints
    from torq_code.gateway.model_gateway import ModelGateway
    from torq_code.tools.registry import ToolRegistry
    from torq_studio.config import StudioSettings
    from torq_studio.runtime.contracts import AgentContext, AgentDefinition, AgentInvocation


class ExecutionCancelledError(AgentExecutionError):
    """Raised when an execution is cancelled via cancellation event."""


@dataclass
class ExecutorOutcome:
    """Normalized execution output and provider provenance from ``AgentExecutor``."""

    raw_output: str | None
    messages: list[ConversationMessage]
    requested_provider: str | None
    requested_model: str | None
    actual_provider: str | None
    actual_model: str | None
    fallback_used: bool
    fallback_reason: str | None


class AgentExecutor:
    """Coordinates ``ModelGateway`` and ``ToolRegistry`` for any ``BaseAgent``."""

    def __init__(
        self,
        settings: StudioSettings,
        gateway: ModelGateway,
        tool_registry: ToolRegistry | None = None,
        emitter: StudioEventEmitter | None = None,
        resource_manager: Any | None = None,
    ) -> None:
        self._settings = settings
        self._gateway = gateway
        self._tool_registry = tool_registry
        self._emitter = emitter or StudioEventEmitter()
        self._resource_manager = resource_manager

    def set_resource_manager(self, resource_manager: Any | None) -> None:
        """Bind or clear bounded provider/model semaphore manager."""
        self._resource_manager = resource_manager

    def resolve_routing(
        self,
        definition: AgentDefinition,
        invocation: AgentInvocation,
    ) -> tuple[str | None, str | None, list[str] | None]:
        """Resolve preferred provider, model, and failover order without inventing defaults."""
        prefs = definition.model_preferences
        if prefs.require_local_only:
            return "ollama", self._settings.ollama_model, ["ollama"]

        candidate_model = invocation.requested_model or prefs.preferred_model
        candidate_provider = invocation.requested_provider or prefs.preferred_provider

        spec = ModelRegistry.resolve_model(candidate_model) if candidate_model else None
        resolved_provider: str | None
        resolved_model: str | None
        if spec is not None:
            resolved_provider = candidate_provider or spec.provider
            resolved_model = spec.model_id
        else:
            resolved_provider = candidate_provider
            resolved_model = candidate_model

        provider_order: list[str] | None = None
        if prefs.fallback_order:
            provider_order = list(prefs.fallback_order)
        elif resolved_provider:
            base_order = [p.value for p in self._settings.get_configured_providers()]
            if not base_order:
                raw_order = self._settings.model_provider_order
                if isinstance(raw_order, list):
                    base_order = [p.value for p in raw_order]
                else:
                    base_order = [p.strip() for p in str(raw_order).split(",") if p.strip()]
            provider_order = [resolved_provider] + [
                p for p in base_order if p != resolved_provider
            ]

        return resolved_provider, resolved_model, provider_order

    def _build_inference_request(
        self,
        definition: AgentDefinition,
        invocation: AgentInvocation,
        context: AgentContext,
        messages: list[ConversationMessage],
        budget_tracker: BudgetTracker,
        authorizer: ToolAuthorizer | None,
        *,
        contains_code_context: bool,
    ) -> InferenceRequest:
        prefs = definition.model_preferences
        resolved_provider, resolved_model, provider_order = self.resolve_routing(
            definition, invocation
        )
        exposed_tools = authorizer.filter_tool_definitions() if authorizer else []

        if prefs.require_local_only:
            allow_cloud: bool | None = False
            allow_code_ctx: bool | None = False
        else:
            allow_cloud = prefs.allow_cloud_inference
            allow_code_ctx = prefs.allow_cloud_code_context

        return InferenceRequest(
            messages=messages,
            tools=exposed_tools or None,
            temperature=prefs.temperature,
            max_tokens=budget_tracker.budget.max_output_tokens,
            thinking_level=prefs.thinking_level,
            model=resolved_model,
            provider=resolved_provider,
            provider_order=provider_order,
            allow_cloud_inference=allow_cloud,
            allow_cloud_code_context=allow_code_ctx,
            contains_code_context=contains_code_context,
            run_id=invocation.execution_id,
        )

    @staticmethod
    def _check_cancelled(cancellation_event: asyncio.Event | None) -> None:
        if cancellation_event is not None and cancellation_event.is_set():
            raise ExecutionCancelledError(
                "Agent execution cancelled by caller.",
                safe_detail="execution cancelled",
            )

    async def _invoke_gateway(
        self,
        request: InferenceRequest,
        budget_tracker: BudgetTracker,
    ) -> InferenceResponse:
        timeout = budget_tracker.next_request_timeout()
        try:
            if self._resource_manager is not None:
                async with self._resource_manager.reserve_model_slot(request.provider):
                    return await asyncio.wait_for(
                        self._gateway.complete(request), timeout=timeout
                    )
            return await asyncio.wait_for(self._gateway.complete(request), timeout=timeout)
        except TimeoutError as exc:
            raise ExecutionTimeoutError(
                f"Model request exceeded timeout of {timeout:g}s.",
                safe_detail="model request timeout",
            ) from exc

    async def run(
        self,
        definition: AgentDefinition,
        invocation: AgentInvocation,
        context: AgentContext,
        initial_messages: list[ConversationMessage],
        budget_tracker: BudgetTracker,
        *,
        task_constraints: TaskConstraints | None = None,
        cancellation_event: asyncio.Event | None = None,
        approved_tools: bool = False,
    ) -> ExecutorOutcome:
        """Execute bounded model-tool loop through ``ModelGateway`` and ``ToolRegistry``."""
        messages = list(initial_messages)
        authorizer = (
            ToolAuthorizer(definition.permission_profile, self._tool_registry)
            if self._tool_registry is not None
            else None
        )
        contains_code_ctx = context.contains_code_context

        try:
            while True:
                self._check_cancelled(cancellation_event)
                iteration = budget_tracker.consume_iteration()

                req = self._build_inference_request(
                    definition,
                    invocation,
                    context,
                    messages,
                    budget_tracker,
                    authorizer,
                    contains_code_context=contains_code_ctx,
                )
                self._emitter.emit(
                    invocation,
                    EVENT_MODEL_REQUEST_STARTED,
                    message=f"Model request started (iteration {iteration})",
                    data={
                        "iteration": iteration,
                        "requested_provider": req.provider,
                        "requested_model": req.model,
                        "tools_exposed": len(req.tools) if req.tools else 0,
                    },
                    provider=req.provider,
                    model=req.model,
                )

                resp = await self._invoke_gateway(req, budget_tracker)

                if resp.kind == ResponseKind.ERROR:
                    raise AgentExecutionError(
                        resp.text or "Model returned an error response.",
                        agent_role=definition.role,
                        work_item_id=invocation.task_id,
                        safe_detail="model error response",
                    )

                if resp.has_tool_calls:
                    if authorizer is None or self._tool_registry is None:
                        raise AgentExecutionError(
                            "Model requested tool calls, but no ToolRegistry is configured.",
                            agent_role=definition.role,
                            safe_detail="tool registry unavailable",
                        )

                    messages.append(
                        ConversationMessage(
                            role=MessageRole.ASSISTANT,
                            content=resp.text,
                            tool_calls=resp.tool_calls,
                        )
                    )

                    ws_root = invocation.workspace_root or "."
                    for tc in resp.tool_calls:
                        self._check_cancelled(cancellation_event)
                        budget_tracker.consume_tool_call()

                        self._emitter.emit(
                            invocation,
                            EVENT_TOOL_CALL_REQUESTED,
                            message=f"Tool call requested: {tc.name}",
                            data={"tool_name": tc.name, "call_id": tc.call_id},
                        )

                        # Level 2 runtime authorization (raises ToolAuthorizationError on violation)
                        effective_approved = authorizer.authorize_tool_call(
                            tc.name,
                            tc.arguments,
                            ws_root,
                            task_constraints=task_constraints,
                            approved=approved_tools,
                        )

                        try:
                            tool_res = await self._tool_registry.execute(
                                name=tc.name,
                                arguments=tc.arguments,
                                workspace_root=ws_root,
                                approved=effective_approved,
                            )
                            obs_text = (
                                tool_res.output
                                if tool_res.success
                                else f"ERROR: {tool_res.error or 'Tool execution failed'}\n"
                                f"{tool_res.output}".strip()
                            )
                            tool_success = tool_res.success
                        except ToolPermissionError as perm_exc:
                            raise map_tool_permission_error(perm_exc) from perm_exc
                        except ToolError as tool_exc:
                            obs_text = f"ERROR: {tool_exc}"
                            tool_success = False

                        contains_code_ctx = True
                        self._emitter.emit(
                            invocation,
                            EVENT_TOOL_CALL_COMPLETED,
                            message=f"Tool '{tc.name}' completed (success={tool_success})",
                            data={
                                "tool_name": tc.name,
                                "call_id": tc.call_id,
                                "success": tool_success,
                            },
                        )
                        messages.append(
                            ConversationMessage(
                                role=MessageRole.TOOL,
                                tool_call_id=tc.call_id,
                                content=obs_text,
                            )
                        )
                    continue

                return ExecutorOutcome(
                    raw_output=resp.text,
                    messages=messages,
                    requested_provider=resp.requested_provider or req.provider,
                    requested_model=resp.requested_model or req.model,
                    actual_provider=resp.provider,
                    actual_model=resp.model,
                    fallback_used=resp.fallback_used,
                    fallback_reason=resp.fallback_reason,
                )
        finally:
            self._gateway.release_run(invocation.execution_id)

    async def run_repair(
        self,
        definition: AgentDefinition,
        invocation: AgentInvocation,
        context: AgentContext,
        messages: list[ConversationMessage],
        repair_feedback: str,
        budget_tracker: BudgetTracker,
        *,
        cancellation_event: asyncio.Event | None = None,
    ) -> ExecutorOutcome:
        """Execute a single bounded schema-repair request without exposing tools."""
        self._check_cancelled(cancellation_event)
        iteration = budget_tracker.consume_iteration()

        repair_messages = [
            *messages,
            ConversationMessage(role=MessageRole.USER, content=repair_feedback),
        ]
        req = self._build_inference_request(
            definition,
            invocation,
            context,
            repair_messages,
            budget_tracker,
            authorizer=None,
            contains_code_context=context.contains_code_context,
        )
        self._emitter.emit(
            invocation,
            EVENT_MODEL_REQUEST_STARTED,
            message=f"Schema repair model request started (iteration {iteration})",
            data={"iteration": iteration, "repair": True},
            provider=req.provider,
            model=req.model,
        )
        try:
            resp = await self._invoke_gateway(req, budget_tracker)
            return ExecutorOutcome(
                raw_output=resp.text,
                messages=[
                    *repair_messages,
                    ConversationMessage(role=MessageRole.ASSISTANT, content=resp.text),
                ],
                requested_provider=resp.requested_provider or req.provider,
                requested_model=resp.requested_model or req.model,
                actual_provider=resp.provider,
                actual_model=resp.model,
                fallback_used=resp.fallback_used,
                fallback_reason=resp.fallback_reason,
            )
        finally:
            self._gateway.release_run(invocation.execution_id)


__all__ = [
    "AgentExecutor",
    "ExecutionCancelledError",
    "ExecutorOutcome",
]
