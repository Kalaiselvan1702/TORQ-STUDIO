"""Unit tests for WorkflowStateMachine legal/illegal transitions and idempotency."""

from __future__ import annotations

import pytest

from torq_studio.errors import WorkflowTransitionError
from torq_studio.orchestration.models import (
    ApprovalStatus,
    StageStatus,
    WorkflowStatus,
    WorkItemStatus,
)
from torq_studio.orchestration.state_machine import WorkflowStateMachine


def test_legal_workflow_transitions_and_audit_records() -> None:
    """Legal transitions succeed and emit structured StateTransitionRecords."""
    st, rec = WorkflowStateMachine.transition_workflow(
        WorkflowStatus.CREATED,
        WorkflowStatus.READY,
        workflow_id="wf-1",
        actor_type="user",
        actor_id="alice",
        reason="init",
    )
    assert st == WorkflowStatus.READY
    assert rec is not None
    assert rec.previous_state == "created"
    assert rec.new_state == "ready"

    for cur, nxt in (
        (WorkflowStatus.READY, WorkflowStatus.RUNNING),
        (WorkflowStatus.RUNNING, WorkflowStatus.WAITING_FOR_APPROVAL),
        (WorkflowStatus.WAITING_FOR_APPROVAL, WorkflowStatus.RUNNING),
        (WorkflowStatus.RUNNING, WorkflowStatus.PAUSED),
        (WorkflowStatus.PAUSED, WorkflowStatus.RUNNING),
        (WorkflowStatus.RUNNING, WorkflowStatus.RECOVERY_REQUIRED),
        (WorkflowStatus.RECOVERY_REQUIRED, WorkflowStatus.PAUSED),
        (WorkflowStatus.RUNNING, WorkflowStatus.COMPLETED),
        (WorkflowStatus.RUNNING, WorkflowStatus.FAILED),
        (WorkflowStatus.RUNNING, WorkflowStatus.CANCELLED),
    ):
        new_st, new_rec = WorkflowStateMachine.transition_workflow(
            cur,
            nxt,
            workflow_id="wf-1",
            actor_type="orchestrator",
            actor_id="engine",
        )
        assert new_st == nxt
        assert new_rec is not None


def test_illegal_terminal_and_idempotent_transitions() -> None:
    """Illegal transitions raise WorkflowTransitionError; idempotent cancel/approve no-ops."""
    with pytest.raises(WorkflowTransitionError):
        WorkflowStateMachine.transition_workflow(
            WorkflowStatus.CREATED,
            WorkflowStatus.COMPLETED,
            workflow_id="wf-1",
            actor_type="agent",
            actor_id="bad_agent",
        )

    for terminal in (WorkflowStatus.COMPLETED, WorkflowStatus.FAILED, WorkflowStatus.CANCELLED):
        with pytest.raises(WorkflowTransitionError):
            WorkflowStateMachine.transition_workflow(
                terminal,
                WorkflowStatus.RUNNING,
                workflow_id="wf-1",
                actor_type="user",
                actor_id="alice",
            )

    # Idempotent cancel returns same status with None record
    st, rec = WorkflowStateMachine.transition_workflow(
        WorkflowStatus.CANCELLED,
        WorkflowStatus.CANCELLED,
        workflow_id="wf-1",
        actor_type="user",
        actor_id="alice",
        idempotent=True,
    )
    assert st == WorkflowStatus.CANCELLED
    assert rec is None

    # Idempotent approval vs conflicting approval
    ast, arec = WorkflowStateMachine.transition_approval(
        ApprovalStatus.APPROVED,
        ApprovalStatus.APPROVED,
        workflow_id="wf-1",
        stage_id="s1",
        actor_type="user",
        actor_id="alice",
        idempotent=True,
    )
    assert ast == ApprovalStatus.APPROVED
    assert arec is None

    with pytest.raises(WorkflowTransitionError):
        WorkflowStateMachine.transition_approval(
            ApprovalStatus.APPROVED,
            ApprovalStatus.REJECTED,
            workflow_id="wf-1",
            stage_id="s1",
            actor_type="user",
            actor_id="alice",
            idempotent=True,
        )

    # Stage & work-item illegal jump
    with pytest.raises(WorkflowTransitionError):
        WorkflowStateMachine.transition_stage(
            StageStatus.PENDING,
            StageStatus.SUCCEEDED,
            workflow_id="wf-1",
            stage_id="s1",
            actor_type="orchestrator",
            actor_id="engine",
        )

    with pytest.raises(WorkflowTransitionError):
        WorkflowStateMachine.transition_work_item(
            WorkItemStatus.SUCCEEDED,
            WorkItemStatus.RUNNING,
            workflow_id="wf-1",
            stage_id="s1",
            work_item_id="wi-1",
            actor_type="orchestrator",
            actor_id="engine",
        )
