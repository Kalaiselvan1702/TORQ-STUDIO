"""Safe execution event emission and bounded telemetry for TORQ STUDIO agents."""

from __future__ import annotations

import threading
from typing import Any

from torq_code.agent.events import RunEventBroadcaster
from torq_code.ui.session_store import scrub_secrets
from torq_studio.runtime.contracts import AgentExecutionEvent, AgentInvocation

EVENT_EXECUTION_STARTED = "agent.execution_started"
EVENT_CONTEXT_PREPARED = "agent.context_prepared"
EVENT_MODEL_REQUEST_STARTED = "agent.model_request_started"
EVENT_MODEL_ATTEMPT_FAILED = "agent.model_attempt_failed"
EVENT_PROVIDER_FAILOVER = "agent.provider_failover"
EVENT_TOOL_CALL_REQUESTED = "agent.tool_call_requested"
EVENT_TOOL_CALL_COMPLETED = "agent.tool_call_completed"
EVENT_OUTPUT_VALIDATION_STARTED = "agent.output_validation_started"
EVENT_OUTPUT_VALIDATION_FAILED = "agent.output_validation_failed"
EVENT_OUTPUT_REPAIRED = "agent.output_repaired"
EVENT_EXECUTION_COMPLETED = "agent.execution_completed"
EVENT_EXECUTION_FAILED = "agent.execution_failed"
EVENT_EXECUTION_CANCELLED = "agent.execution_cancelled"

_MAX_EVENTS_PER_EXECUTION = 200
_MAX_TRACKED_EXECUTIONS = 200


class StudioEventEmitter:
    """Emits bounded, secret-scrubbed ``AgentExecutionEvent`` records.

    Forwards events to the inherited ``RunEventBroadcaster`` for live SSE
    streaming while keeping a bounded local audit trail per ``execution_id``.
    """

    def __init__(self, broadcaster: RunEventBroadcaster | None = None) -> None:
        self._broadcaster = broadcaster or RunEventBroadcaster.get_instance()
        self._history: dict[str, list[AgentExecutionEvent]] = {}
        self._lock = threading.Lock()

    def emit(
        self,
        invocation: AgentInvocation,
        event_type: str,
        *,
        message: str = "",
        data: dict[str, Any] | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> AgentExecutionEvent:
        """Record and broadcast a safe agent execution event."""
        safe_message = str(scrub_secrets(message))[:500]
        raw_data = data or {}
        safe_data = scrub_secrets(raw_data)
        if not isinstance(safe_data, dict):
            safe_data = {}

        event = AgentExecutionEvent(
            execution_id=invocation.execution_id,
            agent_id=invocation.agent_id,
            event_type=event_type,
            workflow_id=invocation.workflow_id,
            task_id=invocation.task_id,
            correlation_id=invocation.correlation_id,
            message=safe_message,
            data=safe_data,
        )

        with self._lock:
            if invocation.execution_id not in self._history:
                if len(self._history) >= _MAX_TRACKED_EXECUTIONS:
                    oldest = next(iter(self._history))
                    self._history.pop(oldest, None)
                self._history[invocation.execution_id] = []

            bucket = self._history[invocation.execution_id]
            bucket.append(event)
            if len(bucket) > _MAX_EVENTS_PER_EXECUTION:
                del bucket[:-_MAX_EVENTS_PER_EXECUTION]

        payload = {
            "execution_id": invocation.execution_id,
            "agent_id": invocation.agent_id,
            "workflow_id": invocation.workflow_id,
            "task_id": invocation.task_id,
            "correlation_id": invocation.correlation_id,
            **safe_data,
        }
        self._broadcaster.publish_sync(
            run_id=invocation.execution_id,
            event_type=event_type,
            payload=payload,
            stage=invocation.agent_id,
            message=safe_message,
            provider=provider,
            model=model,
        )
        return event

    def get_events(self, execution_id: str) -> list[AgentExecutionEvent]:
        """Return recorded execution events for ``execution_id``."""
        return list(self._history.get(execution_id, []))


__all__ = [
    "EVENT_CONTEXT_PREPARED",
    "EVENT_EXECUTION_CANCELLED",
    "EVENT_EXECUTION_COMPLETED",
    "EVENT_EXECUTION_FAILED",
    "EVENT_EXECUTION_STARTED",
    "EVENT_MODEL_REQUEST_STARTED",
    "EVENT_OUTPUT_REPAIRED",
    "EVENT_OUTPUT_VALIDATION_FAILED",
    "EVENT_OUTPUT_VALIDATION_STARTED",
    "EVENT_TOOL_CALL_COMPLETED",
    "EVENT_TOOL_CALL_REQUESTED",
    "StudioEventEmitter",
]
