"""Durable and live-streamed workflow lifecycle events for TORQ STUDIO."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from torq_code.agent.events import RunEventBroadcaster
from torq_code.ui.session_store import scrub_secrets
from torq_studio.orchestration.models import WorkflowEvent

if TYPE_CHECKING:
    from torq_studio.persistence.factory_store import FactoryStore

EVENT_WORKFLOW_CREATED = "workflow.created"
EVENT_WORKFLOW_STARTED = "workflow.started"
EVENT_WORKFLOW_PAUSED = "workflow.paused"
EVENT_WORKFLOW_RESUMED = "workflow.resumed"
EVENT_WORKFLOW_COMPLETED = "workflow.completed"
EVENT_WORKFLOW_FAILED = "workflow.failed"
EVENT_WORKFLOW_CANCELLED = "workflow.cancelled"
EVENT_WORKFLOW_RECOVERY_REQUIRED = "workflow.recovery_required"

EVENT_STAGE_STARTED = "stage.started"
EVENT_STAGE_COMPLETED = "stage.completed"
EVENT_STAGE_FAILED = "stage.failed"
EVENT_STAGE_BLOCKED = "stage.blocked"

EVENT_APPROVAL_CREATED = "approval.created"
EVENT_APPROVAL_APPROVED = "approval.approved"
EVENT_APPROVAL_REJECTED = "approval.rejected"
EVENT_APPROVAL_CHANGES_REQUESTED = "approval.changes_requested"

EVENT_WORK_ITEM_READY = "work_item.ready"
EVENT_WORK_ITEM_STARTED = "work_item.started"
EVENT_WORK_ITEM_COMPLETED = "work_item.completed"
EVENT_WORK_ITEM_FAILED = "work_item.failed"

EVENT_ARTIFACT_CREATED = "artifact.created"
EVENT_AGENT_DISPATCHED = "agent.dispatched"
EVENT_AGENT_COMPLETED = "agent.completed"
EVENT_AGENT_FAILED = "agent.failed"


class WorkflowEventBus:
    """Persists ``WorkflowEvent`` audit rows and forwards safe SSE updates."""

    def __init__(
        self,
        store: FactoryStore,
        broadcaster: RunEventBroadcaster | None = None,
    ) -> None:
        self._store = store
        self._broadcaster = broadcaster or RunEventBroadcaster.get_instance()

    def build_event(
        self,
        *,
        workflow_id: str,
        event_type: str,
        actor_type: str,
        actor_id: str,
        project_id: str | None = None,
        stage_id: str | None = None,
        work_item_id: str | None = None,
        safe_metadata: dict[str, Any] | None = None,
    ) -> WorkflowEvent:
        """Create a secret-scrubbed ``WorkflowEvent`` without persisting yet."""
        return WorkflowEvent(
            workflow_id=workflow_id,
            project_id=project_id,
            stage_id=stage_id,
            work_item_id=work_item_id,
            event_type=event_type,
            actor_type=actor_type,
            actor_id=actor_id,
            safe_metadata=safe_metadata or {},
        )

    def publish_to_sse(self, event: WorkflowEvent, *, message: str = "") -> None:
        """Broadcast an already-persisted ``WorkflowEvent`` over SSE."""
        safe_msg = str(scrub_secrets(message or event.event_type))[:300]
        payload = {
            "event_id": event.event_id,
            "workflow_id": event.workflow_id,
            "project_id": event.project_id,
            "stage_id": event.stage_id,
            "work_item_id": event.work_item_id,
            "actor_type": event.actor_type,
            "actor_id": event.actor_id,
            "timestamp": event.timestamp.isoformat(),
            **event.safe_metadata,
        }
        self._broadcaster.publish_sync(
            run_id=event.workflow_id,
            event_type=event.event_type,
            payload=payload,
            stage=event.stage_id,
            message=safe_msg,
        )

    def emit(
        self,
        *,
        workflow_id: str,
        event_type: str,
        actor_type: str,
        actor_id: str,
        project_id: str | None = None,
        stage_id: str | None = None,
        work_item_id: str | None = None,
        safe_metadata: dict[str, Any] | None = None,
        message: str = "",
    ) -> WorkflowEvent:
        """Persist event to ``FactoryStore`` and publish to SSE."""
        event = self.build_event(
            workflow_id=workflow_id,
            event_type=event_type,
            actor_type=actor_type,
            actor_id=actor_id,
            project_id=project_id,
            stage_id=stage_id,
            work_item_id=work_item_id,
            safe_metadata=safe_metadata,
        )
        self._store.record_event(event)
        self.publish_to_sse(event, message=message)
        return event


__all__ = [
    "EVENT_AGENT_COMPLETED",
    "EVENT_AGENT_DISPATCHED",
    "EVENT_AGENT_FAILED",
    "EVENT_APPROVAL_APPROVED",
    "EVENT_APPROVAL_CHANGES_REQUESTED",
    "EVENT_APPROVAL_CREATED",
    "EVENT_APPROVAL_REJECTED",
    "EVENT_ARTIFACT_CREATED",
    "EVENT_STAGE_BLOCKED",
    "EVENT_STAGE_COMPLETED",
    "EVENT_STAGE_FAILED",
    "EVENT_STAGE_STARTED",
    "EVENT_WORKFLOW_CANCELLED",
    "EVENT_WORKFLOW_COMPLETED",
    "EVENT_WORKFLOW_CREATED",
    "EVENT_WORKFLOW_FAILED",
    "EVENT_WORKFLOW_PAUSED",
    "EVENT_WORKFLOW_RECOVERY_REQUIRED",
    "EVENT_WORKFLOW_RESUMED",
    "EVENT_WORKFLOW_STARTED",
    "EVENT_WORK_ITEM_COMPLETED",
    "EVENT_WORK_ITEM_FAILED",
    "EVENT_WORK_ITEM_READY",
    "EVENT_WORK_ITEM_STARTED",
    "WorkflowEventBus",
]
