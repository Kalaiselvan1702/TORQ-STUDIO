"""Shared agent executor coordinating ModelGateway and ToolRegistry."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from torq_code.errors import ProviderError, ToolError, ToolPermissionError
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
    EVENT_MODEL_ATTEMPT_FAILED,
    EVENT_MODEL_REQUEST_STARTED,
    EVENT_PROVIDER_FAILOVER,
    EVENT_TOOL_CALL_COMPLETED,
    EVENT_TOOL_CALL_REQUESTED,
    StudioEventEmitter,
)
from torq_studio.runtime.permissions import ToolAuthorizer, map_tool_permission_error
from torq_studio.runtime.schema_utils import compact_json_schema

if TYPE_CHECKING:
    from torq_code.agent.constraints import TaskConstraints
    from torq_code.gateway.model_gateway import ModelGateway
    from torq_code.tools.registry import ToolRegistry
    from torq_studio.config import StudioSettings
    from torq_studio.runtime.contracts import AgentContext, AgentDefinition, AgentInvocation


class ExecutionCancelledError(AgentExecutionError):
    """Raised when an execution is cancelled via cancellation event."""


def merge_attempt_history(
    existing: list[dict[str, Any]] | None,
    incoming: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Merge multi-turn provider attempts chronologically without losing earlier turns."""
    merged: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in [*(existing or []), *(incoming or [])]:
        if not isinstance(item, dict):
            continue
        aid = str(item.get("attempt_id") or "")
        if aid:
            if aid in seen_ids:
                merged = [m for m in merged if str(m.get("attempt_id") or "") != aid]
            seen_ids.add(aid)
        merged.append(dict(item))
    for idx, entry in enumerate(merged, start=1):
        entry["attempt_order"] = idx
    return merged


def count_provider_retry_metrics(
    attempts: list[dict[str, Any]] | None,
) -> dict[str, int]:
    """Derive separated HTTP request, same-provider retry, and fallback counts from attempts."""
    dedup = merge_attempt_history(attempts, [])
    provider_requests = len(dedup)
    provider_succeeded = 0
    provider_retry_attempts = 0
    provider_fallbacks = 0
    for idx, entry in enumerate(dedup):
        st = str(entry.get("status") or entry.get("outcome") or "").strip().lower()
        ec = str(entry.get("error_category") or "").strip().lower()
        has_err = bool(entry.get("error_type") or entry.get("error_message"))
        is_failed = (
            (st != "" and st != "succeeded")
            or has_err
            or ec in {"retry", "failover", "rate_limit", "timeout", "transient"}
        )
        if not is_failed:
            provider_succeeded += 1
            continue
        switched = False
        if idx + 1 < len(dedup):
            nxt = dedup[idx + 1]
            switched = (
                nxt.get("provider") != entry.get("provider")
                or nxt.get("model") != entry.get("model")
            )
        if ec == "failover" or switched:
            provider_fallbacks += 1
        else:
            provider_retry_attempts += 1
    return {
        "provider_requests": provider_requests,
        "provider_succeeded": provider_succeeded,
        "provider_retry_attempts": provider_retry_attempts,
        "provider_fallbacks": provider_fallbacks,
        "failed_provider_attempts": provider_retry_attempts + provider_fallbacks,
    }


def compact_tool_history(
    messages: list[ConversationMessage],
    *,
    char_threshold: int = 28_000,
    keep_recent_messages: int = 12,
    max_stale_tool_chars: int = 800,
) -> list[ConversationMessage]:
    """Compact older oversized TOOL observations when multi-turn history grows too large.

    Always preserves initial system/user prompt messages, assistant messages,
    recent turns intact, and SHA-256 lines from older file reads.
    """
    total_chars = sum(len(m.content or "") for m in messages)
    if total_chars <= char_threshold or len(messages) <= keep_recent_messages + 2:
        return messages
    cutoff = len(messages) - keep_recent_messages
    compacted: list[ConversationMessage] = []
    for idx, msg in enumerate(messages):
        if (
            idx >= 2
            and idx < cutoff
            and msg.role == MessageRole.TOOL
            and len(msg.content or "") > max_stale_tool_chars
        ):
            raw = msg.content or ""
            sha_lines = [line for line in raw.splitlines() if "sha256" in line.lower()][:2]
            prefix = raw[:max_stale_tool_chars].rstrip()
            note = "\n... [earlier tool output compacted to keep context bounded]"
            extra = ("\n" + "\n".join(sha_lines)) if sha_lines else ""
            compacted.append(msg.model_copy(update={"content": f"{prefix}{extra}{note}"}))
        else:
            compacted.append(msg)
    return compacted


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
    attempt_id: str | None = None
    attempt_order: int = 1
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    http_status: int | None = None
    retry_count: int = 0
    rate_limit: dict[str, Any] | None = None
    failover_history: list[dict[str, Any]] = field(default_factory=list)
    model_request_ms: float = 0.0
    tool_execution_ms: float = 0.0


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

    def release_run(self, execution_id: str) -> None:
        """Clear gateway run-level stickiness cleanly at execution teardown."""
        if hasattr(self._gateway, "release_run"):
            self._gateway.release_run(execution_id)

    def resolve_routing(
        self,
        definition: AgentDefinition,
        invocation: AgentInvocation,
    ) -> tuple[str | None, str | None, list[str] | None]:
        """Resolve preferred provider, model, and Groq-first failover order cleanly."""
        prefs = definition.model_preferences
        if prefs.require_local_only:
            return "ollama", self._settings.ollama_model, ["ollama"]

        candidate_model = invocation.requested_model or prefs.preferred_model
        candidate_provider = invocation.requested_provider or prefs.preferred_provider

        configured_order = [p.value for p in self._settings.get_configured_providers()]
        raw_order = self._settings.model_provider_order
        default_order = (
            [p.value for p in raw_order]
            if isinstance(raw_order, list)
            else [p.strip() for p in str(raw_order).split(",") if p.strip()]
        )
        base_order = default_order or configured_order or ["groq", "gemini", "ollama"]
        for p in configured_order:
            if p not in base_order:
                base_order.append(p)

        spec = ModelRegistry.resolve_model(candidate_model) if candidate_model else None
        resolved_provider: str | None
        resolved_model: str | None
        if spec is not None:
            resolved_provider = candidate_provider or spec.provider
            resolved_model = spec.model_id
        else:
            resolved_provider = candidate_provider or (base_order[0] if base_order else "groq")
            if candidate_model:
                resolved_model = candidate_model
            elif resolved_provider == "groq":
                if hasattr(self._settings, "resolve_role_model"):
                    _rp, resolved_model = self._settings.resolve_role_model(definition.agent_id)
                else:
                    resolved_model = self._settings.groq_model
            elif resolved_provider == "gemini":
                resolved_model = self._settings.gemini_model
            elif resolved_provider == "ollama":
                resolved_model = self._settings.ollama_model
            else:
                resolved_model = None

        if prefs.fallback_order:
            provider_order = list(prefs.fallback_order)
        else:
            provider_order = [resolved_provider] + [
                p for p in base_order if p != resolved_provider
            ]

        return resolved_provider, resolved_model, provider_order

    @staticmethod
    def _workspace_has_inspectable_code(workspace_root: str | None) -> bool:
        """Return True when workspace contains non-placeholder source/docs beyond README/.git/.torq."""
        if not workspace_root:
            return False
        from pathlib import Path

        root = Path(workspace_root)
        if not root.is_dir():
            return False
        ignored = {".git", ".torq", "__pycache__", ".venv", "venv", "node_modules"}
        placeholders = {"readme.md", "readme.txt", ".gitignore", ".gitattributes"}
        try:
            for entry in root.iterdir():
                name_l = entry.name.lower()
                if name_l in ignored or name_l in placeholders:
                    continue
                return True
        except OSError:
            return False
        return False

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
        telemetry_sink: dict[str, Any] | None = None,
        cancellation_event: asyncio.Event | None = None,
        force_disable_tools: bool = False,
    ) -> InferenceRequest:
        prefs = definition.model_preferences
        resolved_provider, resolved_model, provider_order = self.resolve_routing(
            definition, invocation
        )
        expose_tools = not force_disable_tools
        if (
            expose_tools
            and definition.agent_id
            in {
                "requirements_analyst",
                "solution_architect",
                "engineering_planner",
                "documentation_agent",
            }
            and not self._workspace_has_inspectable_code(invocation.workspace_root)
        ):
            expose_tools = False
        exposed_tools = (
            authorizer.filter_tool_definitions() if (authorizer and expose_tools) else []
        )

        if prefs.require_local_only:
            allow_cloud: bool | None = False
            allow_code_ctx: bool | None = False
        else:
            allow_cloud = prefs.allow_cloud_inference
            allow_code_ctx = prefs.allow_cloud_code_context

        per_provider_timeouts: dict[str, float] = {}
        for pname in (provider_order or []):
            ptimeout = (
                self._settings.get_provider_timeout(pname)
                if hasattr(self._settings, "get_provider_timeout")
                else None
            )
            if ptimeout is not None:
                per_provider_timeouts[pname] = budget_tracker.resolve_provider_request_timeout(
                    float(ptimeout)
                )

        provider_timeout = (
            self._settings.get_provider_timeout(resolved_provider)
            if resolved_provider and hasattr(self._settings, "get_provider_timeout")
            else None
        )
        per_attempt_timeout = (
            per_provider_timeouts[resolved_provider]
            if resolved_provider and resolved_provider in per_provider_timeouts
            else (
                budget_tracker.resolve_provider_request_timeout(float(provider_timeout))
                if provider_timeout is not None
                else budget_tracker.next_request_timeout()
            )
        )

        if telemetry_sink is not None:
            telemetry_sink.setdefault("requested_provider", resolved_provider)
            telemetry_sink.setdefault("requested_model", resolved_model)

        def _hook(evt: dict[str, Any]) -> None:
            kind = evt.get("event")
            if telemetry_sink is not None:
                if evt.get("requested_provider"):
                    telemetry_sink["requested_provider"] = evt["requested_provider"]
                if evt.get("requested_model"):
                    telemetry_sink["requested_model"] = evt["requested_model"]
                if evt.get("provider"):
                    prev_provider = telemetry_sink.get("actual_provider")
                    telemetry_sink["actual_provider"] = evt["provider"]
                    if prev_provider and prev_provider != evt["provider"] and kind == "provider_attempt_started":
                        self._emitter.emit(
                            invocation,
                            EVENT_PROVIDER_FAILOVER,
                            message=f"Provider failover from {prev_provider} to {evt['provider']}",
                            data={"from_provider": prev_provider, "to_provider": evt["provider"], "model": evt.get("model")},
                            provider=evt["provider"],
                            model=evt.get("model"),
                        )
                if evt.get("model"):
                    telemetry_sink["actual_model"] = evt["model"]
                if evt.get("attempt_id"):
                    telemetry_sink["attempt_id"] = evt["attempt_id"]
                if evt.get("attempt_order") is not None:
                    telemetry_sink["attempt_order"] = int(evt["attempt_order"])
                if evt.get("http_status") is not None:
                    telemetry_sink["http_status"] = int(evt["http_status"])
                if evt.get("error_category"):
                    telemetry_sink["error_category"] = evt["error_category"]
                if evt.get("rate_limit"):
                    telemetry_sink["rate_limit"] = evt["rate_limit"]
                if isinstance(evt.get("attempts"), list):
                    merged = merge_attempt_history(
                        telemetry_sink.get("failover_history"), evt["attempts"]
                    )
                    telemetry_sink["failover_history"] = merged
                    telemetry_sink["retry_count"] = count_provider_retry_metrics(merged)[
                        "failed_provider_attempts"
                    ]
            if kind == "provider_attempt_failed":
                self._emitter.emit(
                    invocation,
                    EVENT_MODEL_ATTEMPT_FAILED,
                    message=f"Provider '{evt.get('provider')}' attempt failed ({evt.get('error_type')})",
                    data={k: v for k, v in evt.items() if k != "attempts"},
                    provider=evt.get("provider"),
                    model=evt.get("model"),
                )

        return InferenceRequest(
            messages=messages,
            tools=exposed_tools or None,
            temperature=prefs.temperature,
            max_tokens=budget_tracker.budget.max_output_tokens,
            thinking_level=prefs.thinking_level,
            model=resolved_model,
            provider=resolved_provider,
            provider_order=provider_order,
            timeout_seconds=per_attempt_timeout,
            provider_timeouts=per_provider_timeouts or None,
            response_format_json=not bool(exposed_tools),
            output_schema=(
                compact_json_schema(definition.output_schema)
                if not exposed_tools and isinstance(definition.output_schema, dict)
                else None
            ),
            telemetry_hook=_hook,
            cancel_event=cancellation_event,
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
        *,
        telemetry_sink: dict[str, Any] | None = None,
    ) -> InferenceResponse:
        budget_tracker.consume_model_request()
        attempt_timeout = float(request.timeout_seconds or budget_tracker.next_request_timeout())
        remaining = budget_tracker.remaining_wall_clock_seconds()
        if remaining <= 0.0:
            if telemetry_sink is not None:
                telemetry_sink["timeout_stage"] = "wall_clock"
            budget_tracker.check_wall_clock()
        clamped_attempt_timeout = min(attempt_timeout, remaining)
        raw_provider_timeouts = getattr(request, "provider_timeouts", None)
        clamped_provider_timeouts: dict[str, float] | None = None
        if isinstance(raw_provider_timeouts, dict) and raw_provider_timeouts:
            clamped_provider_timeouts = {
                str(k): min(float(v), remaining)
                for k, v in raw_provider_timeouts.items()
            }
        updates: dict[str, Any] = {}
        if clamped_attempt_timeout < attempt_timeout:
            updates["timeout_seconds"] = clamped_attempt_timeout
        if clamped_provider_timeouts is not None and clamped_provider_timeouts != raw_provider_timeouts:
            updates["provider_timeouts"] = clamped_provider_timeouts
        effective_request = request.model_copy(update=updates) if updates else request
        if getattr(request, "telemetry_hook", None) is not None and effective_request is not request:
            effective_request.telemetry_hook = request.telemetry_hook
        if getattr(request, "cancel_event", None) is not None and effective_request is not request:
            effective_request.cancel_event = request.cancel_event
        order = list(request.provider_order or [])
        if clamped_provider_timeouts:
            cascade_targets = (
                [clamped_provider_timeouts.get(p, clamped_attempt_timeout) for p in order]
                if order
                else list(clamped_provider_timeouts.values())
            )
            cascade_timeout = sum(cascade_targets) if cascade_targets else clamped_attempt_timeout
        else:
            provider_count = len(order) if order else 1
            cascade_timeout = clamped_attempt_timeout * max(1, provider_count)
        outer_timeout = min(
            remaining,
            max(clamped_attempt_timeout, cascade_timeout),
        )
        max_provider_timeout = (
            max(clamped_provider_timeouts.values())
            if clamped_provider_timeouts
            else clamped_attempt_timeout
        )
        try:
            if self._resource_manager is not None:
                async with self._resource_manager.reserve_model_slot(request.provider):
                    return await asyncio.wait_for(
                        self._gateway.complete(effective_request), timeout=outer_timeout
                    )
            return await asyncio.wait_for(self._gateway.complete(effective_request), timeout=outer_timeout)
        except TimeoutError as exc:
            if telemetry_sink is not None:
                telemetry_sink["timeout_stage"] = (
                    "wall_clock" if outer_timeout >= remaining else "gateway_request"
                )
                telemetry_sink["error_category"] = "timeout"
            raise ExecutionTimeoutError(
                f"Model request exceeded timeout of {outer_timeout:g}s.",
                safe_detail="model request timeout",
            ) from exc
        except ProviderError as exc:
            if getattr(exc, "http_status", None) == 408 or "exceeded timeout" in str(exc).lower():
                if telemetry_sink is not None:
                    telemetry_sink["timeout_stage"] = (
                        "wall_clock" if max_provider_timeout >= remaining else "gateway_request"
                    )
                    telemetry_sink["error_category"] = "timeout"
                raise ExecutionTimeoutError(
                    str(exc),
                    safe_detail="model request timeout",
                ) from exc
            raise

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
        telemetry_sink: dict[str, Any] | None = None,
        release_sticky: bool = True,
    ) -> ExecutorOutcome:
        """Execute bounded model-tool loop through ``ModelGateway`` and ``ToolRegistry``."""
        messages = list(initial_messages)
        authorizer = (
            ToolAuthorizer(definition.permission_profile, self._tool_registry)
            if self._tool_registry is not None
            else None
        )
        contains_code_ctx = context.contains_code_context
        model_request_ms = 0.0
        tool_execution_ms = 0.0
        prompt_tokens_total = 0
        completion_tokens_total = 0
        total_tokens_total = 0
        has_token_usage = False
        seen_tool_calls: dict[str, str] = {}
        force_final_json = False

        try:
            while True:
                self._check_cancelled(cancellation_event)
                iteration = budget_tracker.consume_iteration()
                prompt_messages = compact_tool_history(messages)

                req = self._build_inference_request(
                    definition,
                    invocation,
                    context,
                    prompt_messages,
                    budget_tracker,
                    authorizer,
                    contains_code_context=contains_code_ctx,
                    telemetry_sink=telemetry_sink,
                    cancellation_event=cancellation_event,
                    force_disable_tools=force_final_json,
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

                t_req = time.monotonic()
                resp = await self._invoke_gateway(
                    req, budget_tracker, telemetry_sink=telemetry_sink
                )
                model_request_ms += (time.monotonic() - t_req) * 1000.0
                turn_attempts = list(getattr(resp, "provider_attempts", []) or [])
                if telemetry_sink is not None:
                    telemetry_sink["model_request_ms"] = round(model_request_ms, 2)
                    if turn_attempts:
                        merged_turn = merge_attempt_history(
                            telemetry_sink.get("failover_history"), turn_attempts
                        )
                        telemetry_sink["failover_history"] = merged_turn
                        telemetry_sink["retry_count"] = count_provider_retry_metrics(
                            merged_turn
                        )["failed_provider_attempts"]
                if resp.usage is not None:
                    has_token_usage = True
                    prompt_tokens_total += int(resp.usage.prompt_tokens or 0)
                    completion_tokens_total += int(resp.usage.completion_tokens or 0)
                    total_tokens_total += int(resp.usage.total_tokens or 0)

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

                        args_key = json.dumps(tc.arguments or {}, sort_keys=True, default=str)
                        sig = f"{tc.name}:{args_key}"
                        is_duplicate = sig in seen_tool_calls

                        t_tool = time.monotonic()
                        try:
                            if is_duplicate:
                                tool_success = True
                                obs_text = (
                                    f"DUPLICATE_TOOL_CALL ({tc.name}): You already inspected this exact "
                                    "target in this run. Do NOT repeat identical tool reads; use the "
                                    "context already gathered and return your final JSON output now."
                                )
                            else:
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
                                if tool_success:
                                    seen_tool_calls[sig] = obs_text
                        except ToolPermissionError as perm_exc:
                            raise map_tool_permission_error(perm_exc) from perm_exc
                        except ToolError as tool_exc:
                            obs_text = f"ERROR: {tool_exc}"
                            tool_success = False
                        finally:
                            tool_execution_ms += (time.monotonic() - t_tool) * 1000.0
                            if telemetry_sink is not None:
                                telemetry_sink["tool_execution_ms"] = round(tool_execution_ms, 2)

                        budget_tracker.record_tool_outcome(
                            tool_name=tc.name,
                            success=tool_success,
                            is_duplicate=is_duplicate,
                            action_sig=sig,
                        )

                        contains_code_ctx = True
                        self._emitter.emit(
                            invocation,
                            EVENT_TOOL_CALL_COMPLETED,
                            message=f"Tool '{tc.name}' completed (success={tool_success})",
                            data={
                                "tool_name": tc.name,
                                "call_id": tc.call_id,
                                "success": tool_success,
                                "duplicate": is_duplicate,
                            },
                        )
                        messages.append(
                            ConversationMessage(
                                role=MessageRole.TOOL,
                                tool_call_id=tc.call_id,
                                content=obs_text,
                            )
                        )
                    # If the model keeps repeating/consuming nearly the whole budget on tools,
                    # disable tools on the next turn so it synthesizes its final JSON proposal.
                    near_iter_cap = (
                        budget_tracker.budget.max_iterations >= 4
                        and budget_tracker.iterations_used >= budget_tracker.budget.max_iterations - 2
                    )
                    if (
                        near_iter_cap
                        or budget_tracker.duplicate_tool_calls >= 2
                        or budget_tracker.no_progress_turns
                        >= max(3, budget_tracker.budget.max_consecutive_no_progress_turns - 1)
                    ):
                        force_final_json = True
                        messages.append(
                            ConversationMessage(
                                role=MessageRole.USER,
                                content=(
                                    "Workspace context gathering is complete and tools are now disabled. "
                                    "Return ONLY your complete, valid final JSON object now without calling tools."
                                ),
                            )
                        )
                    continue

                attempts = merge_attempt_history(
                    telemetry_sink.get("failover_history") if telemetry_sink is not None else None,
                    list(getattr(resp, "provider_attempts", []) or []),
                )
                retry_stats = count_provider_retry_metrics(attempts)
                if telemetry_sink is not None:
                    telemetry_sink["failover_history"] = attempts
                    telemetry_sink["retry_count"] = retry_stats["failed_provider_attempts"]
                if telemetry_sink is not None and has_token_usage:
                    telemetry_sink["prompt_tokens"] = prompt_tokens_total
                    telemetry_sink["completion_tokens"] = completion_tokens_total
                    telemetry_sink["total_tokens"] = total_tokens_total
                return ExecutorOutcome(
                    raw_output=resp.text,
                    messages=messages,
                    requested_provider=resp.requested_provider or req.provider,
                    requested_model=resp.requested_model or req.model,
                    actual_provider=resp.provider,
                    actual_model=resp.model,
                    fallback_used=resp.fallback_used,
                    fallback_reason=resp.fallback_reason,
                    attempt_id=getattr(resp, "attempt_id", None)
                    or (attempts[-1].get("attempt_id") if attempts else None),
                    attempt_order=len(attempts) if attempts else 1,
                    prompt_tokens=prompt_tokens_total if has_token_usage else None,
                    completion_tokens=completion_tokens_total if has_token_usage else None,
                    total_tokens=total_tokens_total if has_token_usage else None,
                    http_status=(resp.rate_limit or {}).get("http_status", 200),
                    retry_count=retry_stats["failed_provider_attempts"],
                    rate_limit=getattr(resp, "rate_limit", None),
                    failover_history=attempts,
                    model_request_ms=round(model_request_ms, 2),
                    tool_execution_ms=round(tool_execution_ms, 2),
                )
        finally:
            if release_sticky:
                self.release_run(invocation.execution_id)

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
        telemetry_sink: dict[str, Any] | None = None,
        release_sticky: bool = True,
        preferred_provider: str | None = None,
        preferred_model: str | None = None,
    ) -> ExecutorOutcome:
        """Execute a bounded schema-repair request without exposing tools."""
        self._check_cancelled(cancellation_event)
        iteration = budget_tracker.consume_iteration()

        repair_messages = [
            *messages,
            ConversationMessage(role=MessageRole.USER, content=repair_feedback),
        ]
        repair_invocation = invocation
        if preferred_provider:
            repair_invocation = invocation.model_copy(
                update={
                    "requested_provider": preferred_provider,
                    "requested_model": preferred_model or invocation.requested_model,
                }
            )
        req = self._build_inference_request(
            definition,
            repair_invocation,
            context,
            repair_messages,
            budget_tracker,
            authorizer=None,
            contains_code_context=context.contains_code_context,
            telemetry_sink=telemetry_sink,
            cancellation_event=cancellation_event,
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
            t_req = time.monotonic()
            resp = await self._invoke_gateway(
                req, budget_tracker, telemetry_sink=telemetry_sink
            )
            repair_ms = (time.monotonic() - t_req) * 1000.0
            attempts = merge_attempt_history(
                telemetry_sink.get("failover_history") if telemetry_sink is not None else None,
                list(getattr(resp, "provider_attempts", []) or []),
            )
            retry_stats = count_provider_retry_metrics(attempts)
            if telemetry_sink is not None:
                telemetry_sink["failover_history"] = attempts
                telemetry_sink["retry_count"] = retry_stats["failed_provider_attempts"]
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
                attempt_id=getattr(resp, "attempt_id", None)
                or (attempts[-1].get("attempt_id") if attempts else None),
                attempt_order=len(attempts) if attempts else 1,
                prompt_tokens=resp.usage.prompt_tokens if resp.usage else None,
                completion_tokens=resp.usage.completion_tokens if resp.usage else None,
                total_tokens=resp.usage.total_tokens if resp.usage else None,
                http_status=(resp.rate_limit or {}).get("http_status", 200),
                retry_count=retry_stats["failed_provider_attempts"],
                rate_limit=getattr(resp, "rate_limit", None),
                failover_history=attempts,
                model_request_ms=round(repair_ms, 2),
            )
        finally:
            if release_sticky:
                self.release_run(invocation.execution_id)


__all__ = [
    "AgentExecutor",
    "ExecutionCancelledError",
    "ExecutorOutcome",
    "count_provider_retry_metrics",
    "merge_attempt_history",
]
