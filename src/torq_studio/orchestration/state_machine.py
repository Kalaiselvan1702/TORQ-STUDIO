"""Deterministic workflow, stage, work-item, and approval state machine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from torq_studio.errors import WorkflowTransitionError
from torq_studio.orchestration.models import (
    ApprovalStatus,
    StageStatus,
    WorkflowStatus,
    WorkItemStatus,
    utc_now,
)

if TYPE_CHECKING:
    from datetime import datetime

WORKFLOW_TRANSITIONS: dict[WorkflowStatus, frozenset[WorkflowStatus]] = {
    WorkflowStatus.CREATED: frozenset({WorkflowStatus.READY, WorkflowStatus.CANCELLED}),
    WorkflowStatus.READY: frozenset(
        {
            WorkflowStatus.RUNNING,
            WorkflowStatus.PAUSED,
            WorkflowStatus.CANCELLED,
            WorkflowStatus.FAILED,
        }
    ),
    WorkflowStatus.RUNNING: frozenset(
        {
            WorkflowStatus.WAITING_FOR_APPROVAL,
            WorkflowStatus.PAUSED,
            WorkflowStatus.RECOVERY_REQUIRED,
            WorkflowStatus.FAILED,
            WorkflowStatus.CANCELLED,
            WorkflowStatus.COMPLETED,
        }
    ),
    WorkflowStatus.WAITING_FOR_APPROVAL: frozenset(
        {
            WorkflowStatus.RUNNING,
            WorkflowStatus.PAUSED,
            WorkflowStatus.FAILED,
            WorkflowStatus.CANCELLED,
            WorkflowStatus.RECOVERY_REQUIRED,
        }
    ),
    WorkflowStatus.PAUSED: frozenset(
        {
            WorkflowStatus.RUNNING,
            WorkflowStatus.CANCELLED,
            WorkflowStatus.RECOVERY_REQUIRED,
        }
    ),
    WorkflowStatus.RECOVERY_REQUIRED: frozenset(
        {
            WorkflowStatus.RUNNING,
            WorkflowStatus.PAUSED,
            WorkflowStatus.FAILED,
            WorkflowStatus.CANCELLED,
        }
    ),
    WorkflowStatus.FAILED: frozenset({WorkflowStatus.READY}),  # explicit bounded failed-stage retry
    WorkflowStatus.CANCELLED: frozenset(),
    WorkflowStatus.COMPLETED: frozenset(),
}

STAGE_TRANSITIONS: dict[StageStatus, frozenset[StageStatus]] = {
    StageStatus.PENDING: frozenset(
        {
            StageStatus.READY,
            StageStatus.BLOCKED,
            StageStatus.CANCELLED,
        }
    ),
    StageStatus.READY: frozenset(
        {
            StageStatus.RUNNING,
            StageStatus.PAUSED,
            StageStatus.BLOCKED,
            StageStatus.CANCELLED,
        }
    ),
    StageStatus.RUNNING: frozenset(
        {
            StageStatus.WAITING_FOR_APPROVAL,
            StageStatus.PAUSED,
            StageStatus.SUCCEEDED,
            StageStatus.FAILED,
            StageStatus.CANCELLED,
        }
    ),
    StageStatus.WAITING_FOR_APPROVAL: frozenset(
        {
            StageStatus.RUNNING,
            StageStatus.SUCCEEDED,
            StageStatus.FAILED,
            StageStatus.PAUSED,
            StageStatus.CANCELLED,
        }
    ),
    StageStatus.PAUSED: frozenset(
        {
            StageStatus.READY,
            StageStatus.RUNNING,
            StageStatus.CANCELLED,
        }
    ),
    StageStatus.SUCCEEDED: frozenset({StageStatus.READY}),  # allow changes-requested re-run
    StageStatus.FAILED: frozenset({StageStatus.READY}),  # bounded stage retry
    StageStatus.BLOCKED: frozenset({StageStatus.PENDING, StageStatus.CANCELLED}),
    StageStatus.CANCELLED: frozenset(),
}

WORK_ITEM_TRANSITIONS: dict[WorkItemStatus, frozenset[WorkItemStatus]] = {
    WorkItemStatus.PENDING: frozenset(
        {
            WorkItemStatus.READY,
            WorkItemStatus.BLOCKED,
            WorkItemStatus.CANCELLED,
        }
    ),
    WorkItemStatus.READY: frozenset(
        {
            WorkItemStatus.RUNNING,
            WorkItemStatus.BLOCKED,
            WorkItemStatus.CANCELLED,
        }
    ),
    WorkItemStatus.RUNNING: frozenset(
        {
            WorkItemStatus.SUCCEEDED,
            WorkItemStatus.FAILED,
            WorkItemStatus.CANCELLED,
        }
    ),
    WorkItemStatus.SUCCEEDED: frozenset(),
    WorkItemStatus.FAILED: frozenset({WorkItemStatus.READY}),  # bounded retry
    WorkItemStatus.BLOCKED: frozenset({WorkItemStatus.PENDING, WorkItemStatus.CANCELLED}),
    WorkItemStatus.CANCELLED: frozenset({WorkItemStatus.READY}),  # bounded retry after worker cancel
}

APPROVAL_TRANSITIONS: dict[ApprovalStatus, frozenset[ApprovalStatus]] = {
    ApprovalStatus.PENDING: frozenset(
        {
            ApprovalStatus.APPROVED,
            ApprovalStatus.REJECTED,
            ApprovalStatus.CHANGES_REQUESTED,
            ApprovalStatus.CANCELLED,
        }
    ),
    ApprovalStatus.APPROVED: frozenset(),
    ApprovalStatus.REJECTED: frozenset(),
    ApprovalStatus.CHANGES_REQUESTED: frozenset(),
    ApprovalStatus.CANCELLED: frozenset(),
}

TERMINAL_WORKFLOW_STATES = frozenset(
    {WorkflowStatus.COMPLETED, WorkflowStatus.FAILED, WorkflowStatus.CANCELLED}
)


@dataclass(frozen=True)
class StateTransitionRecord:
    """Structured audit record emitted for every accepted state transition."""

    entity_type: str
    previous_state: str
    new_state: str
    actor_type: str
    actor_id: str
    reason: str
    timestamp: datetime
    workflow_id: str
    stage_id: str | None = None
    work_item_id: str | None = None


class WorkflowStateMachine:
    """Explicit transition validator for workflows, stages, work items, and approvals."""

    @staticmethod
    def transition_workflow(
        current: WorkflowStatus,
        target: WorkflowStatus,
        *,
        workflow_id: str,
        actor_type: str,
        actor_id: str,
        reason: str = "",
        idempotent: bool = False,
    ) -> tuple[WorkflowStatus, StateTransitionRecord | None]:
        """Validate and perform a workflow status transition."""
        if current == target:
            if idempotent and target in {
                WorkflowStatus.CANCELLED,
                WorkflowStatus.PAUSED,
                WorkflowStatus.READY,
            }:
                return current, None
            raise WorkflowTransitionError(
                f"Workflow '{workflow_id}' is already in state '{current.value}'.",
                workflow_id=workflow_id,
                from_state=current.value,
                to_state=target.value,
                safe_detail="duplicate workflow transition",
            )

        allowed = WORKFLOW_TRANSITIONS.get(current, frozenset())
        if target not in allowed:
            raise WorkflowTransitionError(
                f"Illegal workflow transition for '{workflow_id}': "
                f"{current.value} -> {target.value}.",
                workflow_id=workflow_id,
                from_state=current.value,
                to_state=target.value,
                safe_detail="illegal workflow transition",
            )

        record = StateTransitionRecord(
            entity_type="workflow",
            previous_state=current.value,
            new_state=target.value,
            actor_type=actor_type,
            actor_id=actor_id,
            reason=reason,
            timestamp=utc_now(),
            workflow_id=workflow_id,
        )
        return target, record

    @staticmethod
    def transition_stage(
        current: StageStatus,
        target: StageStatus,
        *,
        workflow_id: str,
        stage_id: str,
        actor_type: str,
        actor_id: str,
        reason: str = "",
        idempotent: bool = False,
    ) -> tuple[StageStatus, StateTransitionRecord | None]:
        """Validate and perform a stage status transition."""
        if current == target:
            if idempotent and target in {StageStatus.CANCELLED, StageStatus.PAUSED}:
                return current, None
            raise WorkflowTransitionError(
                f"Stage '{stage_id}' is already in state '{current.value}'.",
                workflow_id=workflow_id,
                from_state=current.value,
                to_state=target.value,
                safe_detail="duplicate stage transition",
            )

        allowed = STAGE_TRANSITIONS.get(current, frozenset())
        if target not in allowed:
            raise WorkflowTransitionError(
                f"Illegal stage transition for '{stage_id}': "
                f"{current.value} -> {target.value}.",
                workflow_id=workflow_id,
                from_state=current.value,
                to_state=target.value,
                safe_detail="illegal stage transition",
            )

        record = StateTransitionRecord(
            entity_type="stage",
            previous_state=current.value,
            new_state=target.value,
            actor_type=actor_type,
            actor_id=actor_id,
            reason=reason,
            timestamp=utc_now(),
            workflow_id=workflow_id,
            stage_id=stage_id,
        )
        return target, record

    @staticmethod
    def transition_work_item(
        current: WorkItemStatus,
        target: WorkItemStatus,
        *,
        workflow_id: str,
        stage_id: str,
        work_item_id: str,
        actor_type: str,
        actor_id: str,
        reason: str = "",
        idempotent: bool = False,
    ) -> tuple[WorkItemStatus, StateTransitionRecord | None]:
        """Validate and perform a work-item status transition."""
        if current == target:
            if idempotent and target == WorkItemStatus.CANCELLED:
                return current, None
            raise WorkflowTransitionError(
                f"WorkItem '{work_item_id}' is already in state '{current.value}'.",
                workflow_id=workflow_id,
                from_state=current.value,
                to_state=target.value,
                safe_detail="duplicate work_item transition",
            )

        allowed = WORK_ITEM_TRANSITIONS.get(current, frozenset())
        if target not in allowed:
            raise WorkflowTransitionError(
                f"Illegal work_item transition for '{work_item_id}': "
                f"{current.value} -> {target.value}.",
                workflow_id=workflow_id,
                from_state=current.value,
                to_state=target.value,
                safe_detail="illegal work_item transition",
            )

        record = StateTransitionRecord(
            entity_type="work_item",
            previous_state=current.value,
            new_state=target.value,
            actor_type=actor_type,
            actor_id=actor_id,
            reason=reason,
            timestamp=utc_now(),
            workflow_id=workflow_id,
            stage_id=stage_id,
            work_item_id=work_item_id,
        )
        return target, record

    @staticmethod
    def transition_approval(
        current: ApprovalStatus,
        target: ApprovalStatus,
        *,
        workflow_id: str,
        stage_id: str,
        actor_type: str,
        actor_id: str,
        reason: str = "",
        idempotent: bool = False,
    ) -> tuple[ApprovalStatus, StateTransitionRecord | None]:
        """Validate and perform an approval status transition."""
        if current == target:
            if idempotent and target in {
                ApprovalStatus.APPROVED,
                ApprovalStatus.CANCELLED,
            }:
                return current, None
            raise WorkflowTransitionError(
                f"Approval for stage '{stage_id}' is already '{current.value}'.",
                workflow_id=workflow_id,
                from_state=current.value,
                to_state=target.value,
                safe_detail="duplicate approval transition",
            )

        allowed = APPROVAL_TRANSITIONS.get(current, frozenset())
        if target not in allowed:
            raise WorkflowTransitionError(
                f"Illegal approval transition for stage '{stage_id}': "
                f"{current.value} -> {target.value}.",
                workflow_id=workflow_id,
                from_state=current.value,
                to_state=target.value,
                safe_detail="illegal approval transition",
            )

        record = StateTransitionRecord(
            entity_type="approval",
            previous_state=current.value,
            new_state=target.value,
            actor_type=actor_type,
            actor_id=actor_id,
            reason=reason,
            timestamp=utc_now(),
            workflow_id=workflow_id,
            stage_id=stage_id,
        )
        return target, record


__all__ = [
    "APPROVAL_TRANSITIONS",
    "STAGE_TRANSITIONS",
    "TERMINAL_WORKFLOW_STATES",
    "WORKFLOW_TRANSITIONS",
    "WORK_ITEM_TRANSITIONS",
    "StateTransitionRecord",
    "WorkflowStateMachine",
]
