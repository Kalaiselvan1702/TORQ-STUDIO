"""Durable and live-streamed workflow lifecycle events for TORQ STUDIO."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Any

from torq_code.agent.events import RunEventBroadcaster
from torq_code.ui.session_store import scrub_secrets
from torq_studio.orchestration.models import WorkflowEvent

if TYPE_CHECKING:
    from collections.abc import Callable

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
EVENT_STAGE_RETRY_REQUESTED = "stage.retry_requested"
EVENT_STAGE_RETRIED = "stage.retried"
EVENT_STAGE_MANUAL_RECOVERY_REQUESTED = "stage.manual_recovery_requested"
EVENT_STAGE_MANUAL_RECOVERY_COMPLETED = "stage.manual_recovery_completed"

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

# Phase 8 Controlled Multi-Agent Parallelism Events
EVENT_CONCURRENCY_SLOT_ACQUIRED = "concurrency.slot_acquired"
EVENT_CONCURRENCY_SLOT_RELEASED = "concurrency.slot_released"
EVENT_CONCURRENCY_LIMIT_REACHED = "concurrency.limit_reached"
EVENT_CONCURRENCY_TASK_QUEUED = "concurrency.task_queued"
EVENT_CONCURRENCY_BATCH_CREATED = "concurrency.batch_created"

EVENT_EXECUTION_LEASE_ACQUIRED = "execution.lease_acquired"
EVENT_EXECUTION_LEASE_RELEASED = "execution.lease_released"
EVENT_EXECUTION_LEASE_RENEWED = "execution.lease_renewed"
EVENT_EXECUTION_LEASE_EXPIRED = "execution.lease_expired"
EVENT_EXECUTION_LEASE_REJECTED = "execution.lease_rejected"
EVENT_EXECUTION_RECOVERY_REQUIRED = "execution.recovery_required"

EVENT_WORKSPACE_CLAIM_ACQUIRED = "workspace.claim_acquired"
EVENT_WORKSPACE_CLAIM_CONFLICT = "workspace.claim_conflict"
EVENT_WORKSPACE_CLAIM_RELEASED = "workspace.claim_released"
EVENT_WORKSPACE_CLAIM_EXPIRED = "workspace.claim_expired"

EVENT_WORKTREE_CREATED = "worktree.created"
EVENT_WORKTREE_VERIFIED = "worktree.verified"
EVENT_WORKTREE_PRESERVED = "worktree.preserved"
EVENT_WORKTREE_REMOVED = "worktree.removed"
EVENT_WORKTREE_CLEANUP_FAILED = "worktree.cleanup_failed"

EVENT_INTEGRATION_STARTED = "integration.started"
EVENT_INTEGRATION_TASK_MERGED = "integration.task_merged"
EVENT_INTEGRATION_CONFLICT_DETECTED = "integration.conflict_detected"
EVENT_INTEGRATION_BATCH_COMPLETED = "integration.batch_completed"
EVENT_INTEGRATION_BATCH_FAILED = "integration.batch_failed"
EVENT_INTEGRATION_WORKSPACE_APPLIED = "integration.workspace_applied"

EVENT_PARALLEL_WORKER_STARTED = "parallel.worker_started"
EVENT_PARALLEL_WORKER_HEARTBEAT = "parallel.worker_heartbeat"
EVENT_PARALLEL_WORKER_COMPLETED = "parallel.worker_completed"
EVENT_PARALLEL_WORKER_FAILED = "parallel.worker_failed"
EVENT_PARALLEL_WORKER_CANCELLED = "parallel.worker_cancelled"
EVENT_SEQUENTIAL_WORKER_STARTED = "sequential.worker_started"
EVENT_SEQUENTIAL_WORKER_HEARTBEAT = "sequential.worker_heartbeat"
EVENT_SEQUENTIAL_WORKER_COMPLETED = "sequential.worker_completed"
EVENT_SEQUENTIAL_WORKER_FAILED = "sequential.worker_failed"
EVENT_SEQUENTIAL_WORKER_CANCELLED = "sequential.worker_cancelled"

# Phase 2 Self-Healing, Failure Intelligence & Recovery Events
EVENT_FAILURE_DETECTED = "failure.detected"
EVENT_FAILURE_CLASSIFIED = "failure.classified"
EVENT_RECOVERY_ELIGIBLE = "recovery.eligible"
EVENT_RECOVERY_STARTED = "recovery.started"
EVENT_RECOVERY_ATTEMPTED = "recovery.attempted"
EVENT_RECOVERY_SUCCEEDED = "recovery.succeeded"
EVENT_RECOVERY_FAILED = "recovery.failed"
EVENT_RECOVERY_BLOCKED = "recovery.blocked"
EVENT_RECOVERY_CANCELLED = "recovery.cancelled"


class WorkflowEventBus:
    """Persists ``WorkflowEvent`` audit rows and forwards safe SSE updates."""

    def __init__(
        self,
        store: FactoryStore,
        broadcaster: RunEventBroadcaster | None = None,
    ) -> None:
        self._store = store
        self._broadcaster = broadcaster or RunEventBroadcaster.get_instance()
        self._listeners: list[Callable[[WorkflowEvent, str], None]] = []

    def add_listener(self, callback: Callable[[WorkflowEvent, str], None]) -> None:
        """Register a listener invoked with ``(event, message)`` on emit."""
        if callback not in self._listeners:
            self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[WorkflowEvent, str], None]) -> None:
        """Unregister a previously attached event listener."""
        if callback in self._listeners:
            self._listeners.remove(callback)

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
        for listener in list(self._listeners):
            with contextlib.suppress(Exception):
                listener(event, message)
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
    "EVENT_CONCURRENCY_BATCH_CREATED",
    "EVENT_CONCURRENCY_LIMIT_REACHED",
    "EVENT_CONCURRENCY_SLOT_ACQUIRED",
    "EVENT_CONCURRENCY_SLOT_RELEASED",
    "EVENT_CONCURRENCY_TASK_QUEUED",
    "EVENT_EXECUTION_LEASE_ACQUIRED",
    "EVENT_EXECUTION_LEASE_EXPIRED",
    "EVENT_EXECUTION_LEASE_REJECTED",
    "EVENT_EXECUTION_LEASE_RELEASED",
    "EVENT_EXECUTION_LEASE_RENEWED",
    "EVENT_EXECUTION_RECOVERY_REQUIRED",
    "EVENT_FAILURE_CLASSIFIED",
    "EVENT_FAILURE_DETECTED",
    "EVENT_INTEGRATION_BATCH_COMPLETED",
    "EVENT_INTEGRATION_BATCH_FAILED",
    "EVENT_INTEGRATION_CONFLICT_DETECTED",
    "EVENT_INTEGRATION_STARTED",
    "EVENT_INTEGRATION_TASK_MERGED",
    "EVENT_INTEGRATION_WORKSPACE_APPLIED",
    "EVENT_PARALLEL_WORKER_CANCELLED",
    "EVENT_PARALLEL_WORKER_COMPLETED",
    "EVENT_PARALLEL_WORKER_FAILED",
    "EVENT_PARALLEL_WORKER_HEARTBEAT",
    "EVENT_PARALLEL_WORKER_STARTED",
    "EVENT_RECOVERY_ATTEMPTED",
    "EVENT_RECOVERY_BLOCKED",
    "EVENT_RECOVERY_CANCELLED",
    "EVENT_RECOVERY_ELIGIBLE",
    "EVENT_RECOVERY_FAILED",
    "EVENT_RECOVERY_STARTED",
    "EVENT_RECOVERY_SUCCEEDED",
    "EVENT_SEQUENTIAL_WORKER_CANCELLED",
    "EVENT_SEQUENTIAL_WORKER_COMPLETED",
    "EVENT_SEQUENTIAL_WORKER_FAILED",
    "EVENT_SEQUENTIAL_WORKER_HEARTBEAT",
    "EVENT_SEQUENTIAL_WORKER_STARTED",
    "EVENT_STAGE_BLOCKED",
    "EVENT_STAGE_COMPLETED",
    "EVENT_STAGE_FAILED",
    "EVENT_STAGE_MANUAL_RECOVERY_COMPLETED",
    "EVENT_STAGE_MANUAL_RECOVERY_REQUESTED",
    "EVENT_STAGE_RETRIED",
    "EVENT_STAGE_RETRY_REQUESTED",
    "EVENT_STAGE_STARTED",
    "EVENT_WORKFLOW_CANCELLED",
    "EVENT_WORKFLOW_COMPLETED",
    "EVENT_WORKFLOW_CREATED",
    "EVENT_WORKFLOW_FAILED",
    "EVENT_WORKFLOW_PAUSED",
    "EVENT_WORKFLOW_RECOVERY_REQUIRED",
    "EVENT_WORKFLOW_RESUMED",
    "EVENT_WORKFLOW_STARTED",
    "EVENT_WORKSPACE_CLAIM_ACQUIRED",
    "EVENT_WORKSPACE_CLAIM_CONFLICT",
    "EVENT_WORKSPACE_CLAIM_EXPIRED",
    "EVENT_WORKSPACE_CLAIM_RELEASED",
    "EVENT_WORKTREE_CLEANUP_FAILED",
    "EVENT_WORKTREE_CREATED",
    "EVENT_WORKTREE_PRESERVED",
    "EVENT_WORKTREE_REMOVED",
    "EVENT_WORKTREE_VERIFIED",
    "EVENT_WORK_ITEM_COMPLETED",
    "EVENT_WORK_ITEM_FAILED",
    "EVENT_WORK_ITEM_READY",
    "EVENT_WORK_ITEM_STARTED",
    "WorkflowEventBus",
]
