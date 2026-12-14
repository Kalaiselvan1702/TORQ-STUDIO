"""Reusable abstract BaseAgent execution lifecycle for TORQ STUDIO."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

from torq_code.errors import ProviderError
from torq_code.gateway import ConversationMessage, MessageRole
from torq_studio.errors import AgentExecutionError
from torq_studio.runtime.budget import BudgetExhaustedError, BudgetTracker, ExecutionTimeoutError
from torq_studio.runtime.context_builder import AgentContextBuilder
from torq_studio.runtime.contracts import (
    AgentContext,
    AgentDefinition,
    AgentErrorDetail,
    AgentExecutionResult,
    AgentInvocation,
    AgentStatus,
    ValidationResult,
    ValidationStatus,
    _utc_now,
)
from torq_studio.runtime.events import (
    EVENT_CONTEXT_PREPARED,
    EVENT_EXECUTION_CANCELLED,
    EVENT_EXECUTION_COMPLETED,
    EVENT_EXECUTION_FAILED,
    EVENT_EXECUTION_STARTED,
    EVENT_OUTPUT_REPAIRED,
    EVENT_OUTPUT_VALIDATION_FAILED,
    EVENT_OUTPUT_VALIDATION_STARTED,
    StudioEventEmitter,
)
from torq_studio.runtime.executor import (
    AgentExecutor,
    ExecutionCancelledError,
    ExecutorOutcome,
    count_provider_retry_metrics,
    merge_attempt_history,
)
from torq_studio.runtime.permissions import ToolAuthorizationError
from torq_studio.runtime.validator import StructuredOutputValidator, _validate_against_json_schema

if TYPE_CHECKING:
    import asyncio

    from pydantic import BaseModel

    from torq_code.agent.constraints import TaskConstraints
    from torq_studio.config import StudioSettings


class BaseAgent(ABC):
    """Abstract base execution contract shared by all TORQ STUDIO specialist agents."""

    input_model: type[BaseModel] | None = None
    output_model: type[BaseModel] | None = None

    def __init__(
        self,
        definition: AgentDefinition,
        executor: AgentExecutor,
        settings: StudioSettings,
        *,
        context_builder: AgentContextBuilder | None = None,
        validator: StructuredOutputValidator | None = None,
        emitter: StudioEventEmitter | None = None,
    ) -> None:
        self.definition = definition
        self.executor = executor
        self.settings = settings
        self.context_builder = context_builder or AgentContextBuilder()
        self.validator = validator or StructuredOutputValidator()
        self.emitter = emitter or StudioEventEmitter()

    def validate_input(self, invocation: AgentInvocation) -> list[str]:
        """Validate ``invocation.input_payload`` against ``definition.input_schema``."""
        errors = _validate_against_json_schema(
            invocation.input_payload,
            self.definition.input_schema,
            reject_unknown_fields=False,
        )
        if not errors and self.input_model is not None:
            try:
                self.input_model.model_validate(invocation.input_payload)
            except Exception as exc:
                errors.append(str(exc))
        return errors

    def prepare_context(
        self,
        invocation: AgentInvocation,
        budget_tracker: BudgetTracker,
    ) -> AgentContext:
        """Construct bounded, provenance-tracked ``AgentContext``."""
        return self.context_builder.build(
            self.definition,
            invocation,
            budget_tracker.budget,
        )

    @abstractmethod
    def build_messages(self, context: AgentContext) -> list[ConversationMessage]:
        """Convert prepared context into provider-neutral conversation messages."""
        user_prompt = self.context_builder.render_user_prompt(context, self.definition)
        return [
            ConversationMessage(role=MessageRole.SYSTEM, content=context.system_instructions),
            ConversationMessage(role=MessageRole.USER, content=user_prompt),
        ]

    def validate_output(
        self,
        raw_output: str | None,
        *,
        repaired: bool = False,
    ) -> ValidationResult:
        """Validate raw model text against ``definition.output_schema``."""
        return self.validator.validate(
            raw_output,
            self.definition.output_schema,
            pydantic_model=self.output_model,
            repaired=repaired,
        )

    def validate_domain_output(
        self,
        invocation: AgentInvocation,
        parsed_data: dict[str, Any],
    ) -> list[str]:
        """Validate domain or cross-artefact invariants beyond schema syntax."""
        return []

    def _validate_with_domain_checks(
        self,
        invocation: AgentInvocation,
        raw_output: str | None,
        *,
        repaired: bool = False,
    ) -> ValidationResult:
        val_res = self.validate_output(raw_output, repaired=repaired)
        if val_res.valid and val_res.parsed_data is not None:
            domain_errors = self.validate_domain_output(invocation, val_res.parsed_data)
            if domain_errors:
                return ValidationResult(
                    status=ValidationStatus.INVALID,
                    valid=False,
                    errors=domain_errors,
                    repair_attempted=repaired,
                    repair_feedback=self.validator._build_repair_feedback(
                        domain_errors,
                        self.definition.output_schema,
                        raw_output=raw_output,
                    ),
                )
        return val_res

    def handle_error(
        self,
        exc: Exception,
    ) -> tuple[AgentStatus, AgentErrorDetail]:
        """Map runtime exceptions into deterministic terminal ``AgentStatus`` & error detail."""
        if isinstance(exc, ExecutionCancelledError):
            return (
                AgentStatus.CANCELLED,
                AgentErrorDetail(code="execution_cancelled", message=str(exc), source="runtime"),
            )
        if isinstance(exc, ExecutionTimeoutError):
            return (
                AgentStatus.TIMED_OUT,
                AgentErrorDetail(code="execution_timeout", message=str(exc), source="budget"),
            )
        if isinstance(exc, BudgetExhaustedError):
            return (
                AgentStatus.BUDGET_EXHAUSTED,
                AgentErrorDetail(code="budget_exhausted", message=str(exc), source="budget"),
            )
        if isinstance(exc, ToolAuthorizationError):
            return (
                AgentStatus.AUTHORIZATION_FAILED,
                AgentErrorDetail(
                    code="tool_authorization_failed", message=str(exc), source="permissions"
                ),
            )
        if isinstance(exc, ProviderError):
            return (
                AgentStatus.MODEL_FAILED,
                AgentErrorDetail(
                    code="provider_error",
                    message=str(exc),
                    retryable=exc.is_retryable,
                    source="gateway",
                ),
            )
        if isinstance(exc, AgentExecutionError):
            return (
                AgentStatus.MODEL_FAILED,
                AgentErrorDetail(code="agent_execution_error", message=str(exc), source="runtime"),
            )
        return (
            AgentStatus.MODEL_FAILED,
            AgentErrorDetail(
                code=type(exc).__name__,
                message=str(exc),
                source="runtime",
            ),
        )

    async def execute(
        self,
        invocation: AgentInvocation,
        *,
        task_constraints: TaskConstraints | None = None,
        cancellation_event: asyncio.Event | None = None,
        approved_tools: bool = False,
    ) -> AgentExecutionResult:
        """Run the full 14-step controlled agent execution lifecycle."""
        started_at = _utc_now()
        effective_budget = self.definition.execution_budget.clamp_to_global(self.settings)
        tracker = BudgetTracker(effective_budget)
        outcome: ExecutorOutcome | None = None
        req_provider, req_model, _ = self.executor.resolve_routing(self.definition, invocation)
        telemetry_sink: dict[str, Any] = {
            "requested_provider": req_provider,
            "requested_model": req_model,
        }
        timing_ms: dict[str, float] = {}

        input_artifacts = [
            item.source_ref
            for item in invocation.context_items
            if item.source_type == "artifact"
        ]
        self.emitter.emit(
            invocation,
            EVENT_EXECUTION_STARTED,
            message=f"Agent '{self.definition.agent_id}' execution started",
            data={
                "role": self.definition.role,
                "agent_version": self.definition.version,
                "version": self.definition.version,
                "input_artifacts": input_artifacts,
            },
        )

        def _finish(
            status: AgentStatus,
            *,
            raw_output: str | None = None,
            validated_output: dict[str, Any] | None = None,
            validation_status: ValidationStatus = ValidationStatus.NOT_RUN,
            errors: list[AgentErrorDetail] | None = None,
        ) -> AgentExecutionResult:
            completed_at = _utc_now()
            duration_ms = max(0.0, (completed_at - started_at).total_seconds() * 1000.0)
            timing_breakdown = {
                **timing_ms,
                "model_request_ms": float(
                    outcome.model_request_ms
                    if outcome is not None and outcome.model_request_ms
                    else telemetry_sink.get("model_request_ms", 0.0)
                ),
                "tool_execution_ms": float(
                    outcome.tool_execution_ms
                    if outcome is not None and outcome.tool_execution_ms
                    else telemetry_sink.get("tool_execution_ms", 0.0)
                ),
                "total_ms": round(duration_ms, 2),
            }
            failover_history = (
                list(outcome.failover_history)
                if outcome is not None and outcome.failover_history
                else list(telemetry_sink.get("failover_history") or [])
            )
            timeout_stage = telemetry_sink.get("timeout_stage")
            if timeout_stage is None and status == AgentStatus.TIMED_OUT:
                timeout_stage = "gateway_request"
            error_cat = telemetry_sink.get("error_category")
            if error_cat is None and errors:
                error_cat = errors[0].code
            return AgentExecutionResult(
                execution_id=invocation.execution_id,
                agent_id=self.definition.agent_id,
                status=status,
                output=raw_output,
                validated_output=validated_output,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                requested_provider=(
                    outcome.requested_provider if outcome and outcome.requested_provider else telemetry_sink.get("requested_provider")
                ),
                requested_model=(
                    outcome.requested_model if outcome and outcome.requested_model else telemetry_sink.get("requested_model")
                ),
                actual_provider=(
                    outcome.actual_provider if outcome and outcome.actual_provider else telemetry_sink.get("actual_provider")
                ),
                actual_model=(
                    outcome.actual_model if outcome and outcome.actual_model else telemetry_sink.get("actual_model")
                ),
                fallback_used=outcome.fallback_used if outcome else False,
                fallback_reason=outcome.fallback_reason if outcome else None,
                iterations_used=tracker.iterations_used,
                tool_calls_used=tracker.tool_calls_used,
                errors=errors or [],
                validation_status=validation_status,
                budget_summary=tracker.to_summary(),
                attempt_id=outcome.attempt_id if outcome and outcome.attempt_id else telemetry_sink.get("attempt_id"),
                attempt_order=outcome.attempt_order if outcome else int(telemetry_sink.get("attempt_order") or 1),
                prompt_tokens=outcome.prompt_tokens if outcome else telemetry_sink.get("prompt_tokens"),
                completion_tokens=outcome.completion_tokens if outcome else telemetry_sink.get("completion_tokens"),
                total_tokens=outcome.total_tokens if outcome else telemetry_sink.get("total_tokens"),
                timeout_stage=timeout_stage,
                error_category=error_cat,
                http_status=outcome.http_status if outcome and outcome.http_status is not None else telemetry_sink.get("http_status"),
                retry_count=outcome.retry_count if outcome else int(telemetry_sink.get("retry_count") or 0),
                rate_limit=outcome.rate_limit if outcome and outcome.rate_limit else telemetry_sink.get("rate_limit"),
                failover_history=failover_history,
                timing_breakdown=timing_breakdown,
            )

        # 1. Verify identity & enabled status
        if invocation.agent_id != self.definition.agent_id:
            err = AgentErrorDetail(
                code="agent_id_mismatch",
                message=(
                    f"Invocation agent_id '{invocation.agent_id}' does not match "
                    f"'{self.definition.agent_id}'."
                ),
                source="runtime",
            )
            self.emitter.emit(
                invocation, EVENT_EXECUTION_FAILED, message=err.message, data={"code": err.code}
            )
            return _finish(AgentStatus.AUTHORIZATION_FAILED, errors=[err])

        if not self.definition.enabled:
            err = AgentErrorDetail(
                code="agent_disabled",
                message=f"Agent '{self.definition.agent_id}' is disabled.",
                source="registry",
            )
            self.emitter.emit(
                invocation, EVENT_EXECUTION_FAILED, message=err.message, data={"code": err.code}
            )
            return _finish(AgentStatus.AUTHORIZATION_FAILED, errors=[err])

        # 2. Validate input payload
        input_errors = self.validate_input(invocation)
        if input_errors:
            details = [
                AgentErrorDetail(code="input_validation_error", message=msg, source="validator")
                for msg in input_errors
            ]
            self.emitter.emit(
                invocation,
                EVENT_EXECUTION_FAILED,
                message="Input payload validation failed",
                data={"errors": input_errors},
            )
            return _finish(AgentStatus.VALIDATION_FAILED, errors=details)

        try:
            # 3. Prepare bounded context & build messages
            t_ctx = time.monotonic()
            context = self.prepare_context(invocation, tracker)
            timing_ms["context_build_ms"] = round((time.monotonic() - t_ctx) * 1000.0, 2)
            ctx_msg = (
                f"Prepared {len(context.items)} context items "
                f"({context.total_chars} chars)"
            )
            self.emitter.emit(
                invocation,
                EVENT_CONTEXT_PREPARED,
                message=ctx_msg,
                data={
                    "items_count": len(context.items),
                    "total_chars": context.total_chars,
                    "truncated_items": context.truncated_items,
                    "filtered_secret_sources_count": len(context.filtered_secret_sources),
                },
            )
            messages = self.build_messages(context)

            # 4. Run shared executor (model routing + permission-enforced tool loop)
            outcome = await self.executor.run(
                self.definition,
                invocation,
                context,
                messages,
                tracker,
                task_constraints=task_constraints,
                cancellation_event=cancellation_event,
                approved_tools=approved_tools,
                telemetry_sink=telemetry_sink,
                release_sticky=False,
            )

            def _accumulate_outcome(base: ExecutorOutcome, nxt: ExecutorOutcome) -> ExecutorOutcome:
                p_tok = (base.prompt_tokens or 0) + (nxt.prompt_tokens or 0)
                c_tok = (base.completion_tokens or 0) + (nxt.completion_tokens or 0)
                t_tok = (base.total_tokens or 0) + (nxt.total_tokens or 0)
                has_tok = any(
                    v is not None
                    for v in (
                        base.prompt_tokens,
                        nxt.prompt_tokens,
                        base.completion_tokens,
                        nxt.completion_tokens,
                        base.total_tokens,
                        nxt.total_tokens,
                    )
                )
                combined_attempts = merge_attempt_history(
                    base.failover_history, nxt.failover_history
                )
                return ExecutorOutcome(
                    raw_output=nxt.raw_output,
                    messages=nxt.messages,
                    requested_provider=base.requested_provider or nxt.requested_provider,
                    requested_model=base.requested_model or nxt.requested_model,
                    actual_provider=nxt.actual_provider,
                    actual_model=nxt.actual_model,
                    fallback_used=bool(base.fallback_used or nxt.fallback_used),
                    fallback_reason=nxt.fallback_reason or base.fallback_reason,
                    attempt_id=nxt.attempt_id or base.attempt_id,
                    attempt_order=len(combined_attempts) if combined_attempts else nxt.attempt_order,
                    prompt_tokens=p_tok if has_tok else None,
                    completion_tokens=c_tok if has_tok else None,
                    total_tokens=t_tok if has_tok else None,
                    http_status=nxt.http_status if nxt.http_status is not None else base.http_status,
                    retry_count=count_provider_retry_metrics(combined_attempts)[
                        "failed_provider_attempts"
                    ],
                    rate_limit=nxt.rate_limit or base.rate_limit,
                    failover_history=combined_attempts,
                    model_request_ms=round(base.model_request_ms + nxt.model_request_ms, 2),
                    tool_execution_ms=round(base.tool_execution_ms + nxt.tool_execution_ms, 2),
                )

            # 5. Validate structured output + bounded multi-attempt schema repair loop
            t_val = time.monotonic()
            self.emitter.emit(
                invocation,
                EVENT_OUTPUT_VALIDATION_STARTED,
                message="Validating agent structured output",
                data={"agent_version": self.definition.version},
            )
            val_res = self._validate_with_domain_checks(
                invocation, outcome.raw_output, repaired=False
            )
            if not val_res.valid and telemetry_sink is not None:
                from torq_code.ui.session_store import scrub_secrets

                telemetry_sink.setdefault(
                    "original_invalid_output",
                    str(scrub_secrets((outcome.raw_output or "")[:2000])),
                )
                telemetry_sink["validation_errors_initial"] = list(val_res.errors[:15])

            while (
                not val_res.valid
                and tracker.repairs_used < tracker.budget.max_schema_repair_attempts
            ):
                self.emitter.emit(
                    invocation,
                    EVENT_OUTPUT_VALIDATION_FAILED,
                    message=(
                        f"Output failed validation (repair {tracker.repairs_used + 1}/"
                        f"{tracker.budget.max_schema_repair_attempts})"
                    ),
                    data={
                        "errors": val_res.errors[:15],
                        "error_count": len(val_res.errors),
                        "repair_attempt": tracker.repairs_used + 1,
                        "agent_version": self.definition.version,
                    },
                )
                tracker.consume_repair()
                base_msgs = [
                    m
                    for m in outcome.messages
                    if m.role != MessageRole.ASSISTANT or m.tool_calls
                ]
                repair_messages = [
                    *base_msgs,
                    ConversationMessage(
                        role=MessageRole.ASSISTANT,
                        content=(outcome.raw_output or "")[:3500],
                    ),
                ]
                repair_outcome = await self.executor.run_repair(
                    self.definition,
                    invocation,
                    context,
                    repair_messages,
                    val_res.repair_feedback or "Return valid JSON matching the schema.",
                    tracker,
                    cancellation_event=cancellation_event,
                    telemetry_sink=telemetry_sink,
                    release_sticky=False,
                    preferred_provider=outcome.actual_provider,
                    preferred_model=outcome.actual_model,
                )
                outcome = _accumulate_outcome(outcome, repair_outcome)
                if telemetry_sink is not None:
                    if outcome.prompt_tokens is not None:
                        telemetry_sink["prompt_tokens"] = outcome.prompt_tokens
                    if outcome.completion_tokens is not None:
                        telemetry_sink["completion_tokens"] = outcome.completion_tokens
                    if outcome.total_tokens is not None:
                        telemetry_sink["total_tokens"] = outcome.total_tokens
                    telemetry_sink["failover_history"] = list(outcome.failover_history)
                    telemetry_sink["retry_count"] = outcome.retry_count
                val_res = self._validate_with_domain_checks(
                    invocation, outcome.raw_output, repaired=True
                )
                if val_res.valid:
                    self.emitter.emit(
                        invocation,
                        EVENT_OUTPUT_REPAIRED,
                        message="Structured output repaired and validated",
                        data={
                            "agent_version": self.definition.version,
                            "repair_attempts_used": tracker.repairs_used,
                        },
                    )
            timing_ms["validation_ms"] = round((time.monotonic() - t_val) * 1000.0, 2)

            if not val_res.valid:
                self.emitter.emit(
                    invocation,
                    EVENT_OUTPUT_VALIDATION_FAILED,
                    message="Structured output validation failed",
                    data={
                        "errors": val_res.errors,
                        "agent_version": self.definition.version,
                        "original_invalid_output": telemetry_sink.get("original_invalid_output", ""),
                    },
                )
                details = [
                    AgentErrorDetail(
                        code="output_validation_error",
                        message=msg,
                        source="validator",
                    )
                    for msg in val_res.errors
                ]
                result = _finish(
                    AgentStatus.VALIDATION_FAILED,
                    raw_output=outcome.raw_output,
                    validation_status=ValidationStatus.INVALID,
                    errors=details,
                )
                self.emitter.emit(
                    invocation,
                    EVENT_EXECUTION_FAILED,
                    message="Agent execution failed output validation",
                    data={
                        "status": AgentStatus.VALIDATION_FAILED.value,
                        "agent_version": self.definition.version,
                        "validation_status": ValidationStatus.INVALID.value,
                        "requested_provider": result.requested_provider,
                        "requested_model": result.requested_model,
                        "actual_provider": result.actual_provider,
                        "actual_model": result.actual_model,
                        "duration_ms": result.duration_ms,
                    },
                    provider=outcome.actual_provider,
                    model=outcome.actual_model,
                )
                return result

            result = _finish(
                AgentStatus.SUCCEEDED,
                raw_output=outcome.raw_output,
                validated_output=val_res.parsed_data,
                validation_status=val_res.status,
            )
            self.emitter.emit(
                invocation,
                EVENT_EXECUTION_COMPLETED,
                message=f"Agent '{self.definition.agent_id}' completed successfully",
                data={
                    "agent_version": self.definition.version,
                    "iterations_used": tracker.iterations_used,
                    "tool_calls_used": tracker.tool_calls_used,
                    "validation_status": val_res.status.value,
                    "requested_provider": result.requested_provider,
                    "requested_model": result.requested_model,
                    "actual_provider": result.actual_provider,
                    "actual_model": result.actual_model,
                    "fallback_used": result.fallback_used,
                    "duration_ms": result.duration_ms,
                    "input_artifacts": input_artifacts,
                },
                provider=outcome.actual_provider,
                model=outcome.actual_model,
            )
            return result

        except Exception as exc:
            status, detail = self.handle_error(exc)
            if isinstance(exc, ProviderError):
                if getattr(exc, "http_status", None) is not None:
                    telemetry_sink["http_status"] = int(exc.http_status)  # type: ignore[arg-type]
                if getattr(exc, "rate_limit", None):
                    telemetry_sink["rate_limit"] = exc.rate_limit
                attempts_err = getattr(exc, "_provider_attempts", None)
                if isinstance(attempts_err, list) and attempts_err:
                    merged_err = merge_attempt_history(
                        telemetry_sink.get("failover_history"), attempts_err
                    )
                    telemetry_sink["failover_history"] = merged_err
                    telemetry_sink["attempt_id"] = merged_err[-1].get("attempt_id")
                    telemetry_sink["attempt_order"] = len(merged_err)
                    telemetry_sink["retry_count"] = count_provider_retry_metrics(
                        merged_err
                    )["failed_provider_attempts"]
                    telemetry_sink["actual_provider"] = merged_err[-1].get("provider")
                    telemetry_sink["actual_model"] = merged_err[-1].get("model")
            terminal_evt = (
                EVENT_EXECUTION_CANCELLED
                if status == AgentStatus.CANCELLED
                else EVENT_EXECUTION_FAILED
            )
            result = _finish(
                status,
                raw_output=outcome.raw_output if outcome else None,
                errors=[detail],
            )
            self.emitter.emit(
                invocation,
                terminal_evt,
                message=detail.message,
                data={
                    "status": status.value,
                    "code": detail.code,
                    "agent_version": self.definition.version,
                    "duration_ms": result.duration_ms,
                    "requested_provider": result.requested_provider,
                    "requested_model": result.requested_model,
                    "actual_provider": result.actual_provider,
                    "actual_model": result.actual_model,
                    "timeout_stage": result.timeout_stage,
                    "error_category": result.error_category,
                    "http_status": result.http_status,
                    "retry_count": result.retry_count,
                },
                provider=result.actual_provider,
                model=result.actual_model,
            )
            return result
        finally:
            self.executor.release_run(invocation.execution_id)


__all__ = ["BaseAgent"]
