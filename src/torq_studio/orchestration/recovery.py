"""Startup restart recovery inspection and safe state reconciliation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

from torq_studio.errors import WorkflowError
from torq_studio.orchestration.events import (
    EVENT_RECOVERY_BLOCKED,
    EVENT_WORKFLOW_RECOVERY_REQUIRED,
    WorkflowEventBus,
)
from torq_studio.orchestration.models import (
    ApprovalStatus,
    ProjectStatus,
    StageStatus,
    WorkflowRun,
    WorkflowStatus,
    WorkItemStatus,
)
from torq_studio.orchestration.state_machine import WorkflowStateMachine
from torq_studio.recovery.engine import SelfHealingRecoveryEngine
from torq_studio.recovery.taxonomy import FailureErrorCode

if TYPE_CHECKING:
    from torq_studio.orchestration.approval_manager import ApprovalManager
    from torq_studio.persistence.factory_store import FactoryStore


class WorkflowRecoveryReport(BaseModel):
    """Recovery inspection outcome for a non-terminal persisted workflow run."""

    workflow_id: str
    previous_status: WorkflowStatus
    recovered_status: WorkflowStatus
    resumable: bool
    pending_approval_ids: list[str] = Field(default_factory=list)
    interrupted_execution_ids: list[str] = Field(default_factory=list)
    reason: str


class RecoveryManager:
    """Inspects non-terminal persisted workflows after restart and prevents unsafe retries."""

    def __init__(
        self,
        store: FactoryStore,
        approval_manager: ApprovalManager,
        event_bus: WorkflowEventBus,
        *,
        concurrency_recovery: Any | None = None,
    ) -> None:
        self._store = store
        self._approvals = approval_manager
        self._events = event_bus
        self._concurrency_recovery = concurrency_recovery
        self._self_healing = SelfHealingRecoveryEngine(store, event_bus)

    def recover_all(self) -> list[WorkflowRecoveryReport]:
        """Scan all non-terminal workflow runs and classify/reconcile their state."""
        reports: list[WorkflowRecoveryReport] = []
        for run in self._store.list_non_terminal_runs():
            reports.append(self.inspect_and_recover(run.workflow_id))
        return reports

    def inspect_and_recover(self, workflow_id: str) -> WorkflowRecoveryReport:
        """Inspect a single persisted workflow run and enforce safe recovery semantics."""
        if self._concurrency_recovery is not None and (
            self._store.list_execution_leases(workflow_id=workflow_id)
            or self._store.list_parallel_batches(workflow_id)
            or self._store.list_worktree_records(workflow_id=workflow_id)
        ):
            self._concurrency_recovery.recover_workflow_concurrency(workflow_id)

        run = self._store.get_workflow_run(workflow_id)
        if run is None:
            raise ValueError(f"Workflow '{workflow_id}' not found for recovery.")

        prev_status = run.status
        project = self._store.get_project(run.project_id)
        if project is None or project.status != ProjectStatus.ACTIVE:
            return WorkflowRecoveryReport(
                workflow_id=workflow_id,
                previous_status=prev_status,
                recovered_status=prev_status,
                resumable=False,
                reason="Owning project is archived or missing; workflow recovery is blocked.",
            )

        stages = self._store.get_stages(workflow_id)
        items = self._store.get_work_items(workflow_id)
        executions = self._store.get_agent_executions(workflow_id)
        pending_approvals = self._approvals.get_pending_approvals(workflow_id)
        pending_ids = [a.approval_id for a in pending_approvals]

        interrupted_exec_ids = [
            ex["execution_id"] for ex in executions if ex.get("status") == "running"
        ]
        running_items = [wi for wi in items if wi.status == WorkItemStatus.RUNNING]
        running_stages = [st for st in stages if st.status == StageStatus.RUNNING]

        if prev_status == WorkflowStatus.PAUSED:
            return WorkflowRecoveryReport(
                workflow_id=workflow_id,
                previous_status=prev_status,
                recovered_status=WorkflowStatus.PAUSED,
                resumable=True,
                pending_approval_ids=pending_ids,
                reason="Workflow was cleanly paused and is safely resumable.",
            )

        if prev_status == WorkflowStatus.WAITING_FOR_APPROVAL:
            if pending_ids:
                return WorkflowRecoveryReport(
                    workflow_id=workflow_id,
                    previous_status=prev_status,
                    recovered_status=WorkflowStatus.WAITING_FOR_APPROVAL,
                    resumable=False,
                    pending_approval_ids=pending_ids,
                    reason="Workflow is waiting on pending human approval.",
                )
            # Approval already resolved before restart; reconcile stage if still waiting
            for st in stages:
                if st.status == StageStatus.WAITING_FOR_APPROVAL:
                    history = [
                        a
                        for a in self._approvals.get_approval_history(workflow_id)
                        if a.stage_id == st.stage_id
                    ]
                    if history and history[-1].status == ApprovalStatus.APPROVED:
                        st.status = StageStatus.SUCCEEDED
                        self._store.update_stage(st)
            return WorkflowRecoveryReport(
                workflow_id=workflow_id,
                previous_status=prev_status,
                recovered_status=WorkflowStatus.WAITING_FOR_APPROVAL,
                resumable=True,
                pending_approval_ids=[],
                reason="Approval already resolved; workflow can safely resume.",
            )

        if prev_status == WorkflowStatus.RECOVERY_REQUIRED:
            return WorkflowRecoveryReport(
                workflow_id=workflow_id,
                previous_status=prev_status,
                recovered_status=WorkflowStatus.RECOVERY_REQUIRED,
                resumable=False,
                pending_approval_ids=pending_ids,
                interrupted_execution_ids=interrupted_exec_ids,
                reason="Workflow remains in RECOVERY_REQUIRED pending operator review.",
            )

        # Any interrupted in-flight agent execution or running work item is ambiguous
        if (
            interrupted_exec_ids
            or running_items
            or (prev_status == WorkflowStatus.RUNNING and running_stages)
        ):
            new_status, _ = WorkflowStateMachine.transition_workflow(
                run.status,
                WorkflowStatus.RECOVERY_REQUIRED,
                workflow_id=workflow_id,
                actor_type="recovery",
                actor_id="recovery_manager",
                reason="interrupted execution detected at startup",
            )
            run.status = new_status
            run.failure_reason = (
                "Interrupted execution detected on startup; manual recovery check required."
            )
            evt = self._events.build_event(
                workflow_id=workflow_id,
                project_id=run.project_id,
                stage_id=run.current_stage_id,
                event_type=EVENT_WORKFLOW_RECOVERY_REQUIRED,
                actor_type="recovery",
                actor_id="recovery_manager",
                safe_metadata={
                    "interrupted_execution_ids": interrupted_exec_ids,
                    "running_work_items": [wi.work_item_id for wi in running_items],
                },
            )
            self._store.update_workflow_run(run, event=evt)
            self._events.publish_to_sse(
                evt,
                message=f"Workflow '{workflow_id}' marked RECOVERY_REQUIRED",
            )
            failure_rec = self._self_healing.detect_and_classify(
                error_code=FailureErrorCode.WORKFLOW_INTERRUPTED_STAGE,
                message=run.failure_reason,
                project_id=run.project_id,
                workflow_id=workflow_id,
                stage_id=run.current_stage_id,
                execution_id=interrupted_exec_ids[0] if interrupted_exec_ids else None,
                diagnostics={
                    "interrupted_execution_ids": interrupted_exec_ids,
                    "running_work_items": [wi.work_item_id for wi in running_items],
                },
            )
            self._events.emit(
                workflow_id=workflow_id,
                project_id=run.project_id,
                stage_id=run.current_stage_id,
                event_type=EVENT_RECOVERY_BLOCKED,
                actor_type="recovery_engine",
                actor_id="recovery_manager",
                message="Startup recovery paused for explicit operator acknowledgement",
                safe_metadata={"failure_id": failure_rec.failure_id},
            )
            return WorkflowRecoveryReport(
                workflow_id=workflow_id,
                previous_status=prev_status,
                recovered_status=WorkflowStatus.RECOVERY_REQUIRED,
                resumable=False,
                pending_approval_ids=pending_ids,
                interrupted_execution_ids=interrupted_exec_ids,
                reason="Uncertain in-flight execution detected; marked RECOVERY_REQUIRED.",
            )

        # Workflow was CREATED, READY, or RUNNING at a clean stage boundary with no in-flight items
        return WorkflowRecoveryReport(
            workflow_id=workflow_id,
            previous_status=prev_status,
            recovered_status=prev_status,
            resumable=True,
            pending_approval_ids=pending_ids,
            reason="Workflow is at a clean deterministic boundary and can safely resume.",
        )

    def acknowledge_recovery(
        self,
        workflow_id: str,
        *,
        actor_id: str,
        reset_interrupted_items: bool = True,
    ) -> WorkflowRun:
        """Transition a ``RECOVERY_REQUIRED`` workflow to ``PAUSED`` for safe resumption."""
        run = self._store.get_workflow_run(workflow_id)
        if run is None:
            raise ValueError(f"Workflow '{workflow_id}' not found.")
        project = self._store.get_project(run.project_id)
        if project is None or project.status != ProjectStatus.ACTIVE:
            raise WorkflowError(
                f"Cannot acknowledge recovery for archived or missing project '{run.project_id}'.",
                workflow_id=workflow_id,
            )
        if reset_interrupted_items:
            for wi in self._store.get_work_items(workflow_id):
                if wi.status == WorkItemStatus.RUNNING:
                    wi.status = WorkItemStatus.PENDING
                    wi.retry_count += 1
                    self._store.save_work_item(wi)
            for st in self._store.get_stages(workflow_id):
                if st.status == StageStatus.RUNNING:
                    st.status = StageStatus.READY
                    self._store.update_stage(st)

        new_status, _ = WorkflowStateMachine.transition_workflow(
            run.status,
            WorkflowStatus.PAUSED,
            workflow_id=workflow_id,
            actor_type="user",
            actor_id=actor_id,
            reason="recovery acknowledged by user",
        )
        run.status = new_status
        run.failure_reason = None
        return self._store.update_workflow_run(run)


__all__ = [
    "RecoveryManager",
    "WorkflowRecoveryReport",
]
