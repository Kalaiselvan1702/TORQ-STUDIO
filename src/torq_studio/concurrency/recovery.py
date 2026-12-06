"""Crash and restart recovery for active leases, claims, batches, worktrees & merges."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from torq_studio.concurrency.contracts import LeaseStatus, WorktreeStatus, utc_now
from torq_studio.orchestration.events import EVENT_EXECUTION_RECOVERY_REQUIRED, WorkflowEventBus
from torq_studio.orchestration.models import WorkflowStatus, WorkItemStatus

if TYPE_CHECKING:
    from torq_studio.persistence.artifact_store import ArtifactStore
    from torq_studio.persistence.factory_store import FactoryStore


@dataclass
class ConcurrencyRecoveryReport:
    """Deterministic reconciliation summary produced across restart."""

    workflow_id: str
    recovered_leases: int = 0
    expired_leases: int = 0
    preserved_worktrees: list[str] = field(default_factory=list)
    uncertain_work_item_ids: list[str] = field(default_factory=list)
    completed_but_unmerged_items: list[str] = field(default_factory=list)
    incomplete_batches: list[str] = field(default_factory=list)
    released_claims: int = 0
    notes: list[str] = field(default_factory=list)


class ConcurrencyRecoveryService:
    """Reconciles interrupted leases, ownership claims, and worktrees without blind retries."""

    def __init__(
        self,
        *,
        store: FactoryStore,
        artifact_store: ArtifactStore,
        event_bus: WorkflowEventBus,
    ) -> None:
        self.store = store
        self.artifact_store = artifact_store
        self.events = event_bus

    def recover_workflow_concurrency(self, workflow_id: str) -> ConcurrencyRecoveryReport:
        """Inspect interrupted Phase 8 state for ``workflow_id`` and mark ambiguous tasks safely."""
        report = ConcurrencyRecoveryReport(workflow_id=workflow_id)
        now = utc_now()

        # 1. Mark any still-active worker instances as stopped on startup recovery
        for worker in self.store.list_worker_instances(status="active"):
            self.store.mark_worker_stopped(str(worker["worker_id"]), now=now)

        # 2. Expire timed-out leases first
        expired = self.store.expire_stale_leases(now=now)
        for row in expired:
            if row["workflow_id"] == workflow_id:
                report.expired_leases += 1

        # 3. Inspect remaining active leases from previous run (now orphaned on restart)
        active_leases = self.store.list_execution_leases(workflow_id=workflow_id, status="active")
        items_by_id = {wi.work_item_id: wi for wi in self.store.get_work_items(workflow_id)}
        dev_reports = self.artifact_store.list_artifacts(
            workflow_id=workflow_id,
            artifact_type="developer_execution_report",
            latest_only=False,
        )
        completed_exec_ids = set()
        for env in dev_reports:
            exec_id = env.metadata.get("execution_id")
            if exec_id:
                completed_exec_ids.add(str(exec_id))

        integrations = self.store.list_integration_records(workflow_id)
        integrated_exec_ids = {
            str(r["execution_id"])
            for r in integrations
            if r["status"] in {"merged", "applied", "completed"}
        }

        for lease_row in active_leases:
            lease_id = str(lease_row["lease_id"])
            gen = int(lease_row["lease_generation"])
            wi_id = str(lease_row["work_item_id"])
            exec_id = str(lease_row["execution_id"])

            self.store.release_execution_lease_tx(
                lease_id=lease_id,
                expected_generation=gen,
                final_status=LeaseStatus.RECOVERY_REQUIRED.value,
            )
            report.recovered_leases += 1
            if exec_id in completed_exec_ids and exec_id not in integrated_exec_ids:
                report.completed_but_unmerged_items.append(wi_id)
                report.notes.append(
                    f"WorkItem '{wi_id}' (exec={exec_id}) produced a report but was not integrated."
                )
            else:
                report.uncertain_work_item_ids.append(wi_id)
                wi = items_by_id.get(wi_id)
                if wi is not None and wi.status == WorkItemStatus.RUNNING:
                    wi.status = WorkItemStatus.BLOCKED
                    self.store.save_work_item(wi)

            self.events.emit(
                workflow_id=workflow_id,
                project_id=str(lease_row["project_id"]),
                work_item_id=wi_id,
                event_type=EVENT_EXECUTION_RECOVERY_REQUIRED,
                actor_type="recovery",
                actor_id="concurrency_recovery_service",
                safe_metadata={
                    "lease_id": lease_id,
                    "execution_id": exec_id,
                    "completed_unmerged": exec_id in completed_exec_ids,
                },
            )

        # 4. Preserve active worktrees for human/operator inspection (NEVER delete on crash)
        for wt in self.store.list_worktree_records(workflow_id=workflow_id):
            if wt["status"] == WorktreeStatus.ACTIVE.value:
                self.store.save_worktree_record(
                    worktree_id=str(wt["worktree_id"]),
                    project_id=str(wt["project_id"]),
                    workflow_id=workflow_id,
                    work_item_id=wt["work_item_id"],
                    execution_id=wt["execution_id"],
                    batch_id=wt["batch_id"],
                    branch_name=str(wt["branch_name"]),
                    worktree_path=str(wt["worktree_path"]),
                    repo_mirror_path=str(wt["repo_mirror_path"]),
                    baseline_commit=str(wt["baseline_commit"]),
                    head_commit=wt["head_commit"],
                    status=WorktreeStatus.PRESERVED_FOR_RECOVERY.value,
                    created_at=utc_now(),
                )
                report.preserved_worktrees.append(str(wt["worktree_id"]))

        # 5. Reconcile orphaned active workspace claims whose worker is dead
        active_claims = self.store.list_workspace_claims(workflow_id=workflow_id, status="active")
        for cl in active_claims:
            self.store.update_workspace_claim_status(str(cl["claim_id"]), "revoked")
            report.released_claims += 1

        # 6. Flag incomplete batches
        for b in self.store.list_parallel_batches(workflow_id):
            if b["status"] in {"pending", "running", "integrating"}:
                report.incomplete_batches.append(str(b["batch_id"]))

        # 7. Ensure interrupted workflow enters RECOVERY_REQUIRED if ambiguous side effects remain
        run = self.store.get_workflow_run(workflow_id)
        if (
            run is not None
            and (
                report.uncertain_work_item_ids
                or report.incomplete_batches
                or report.completed_but_unmerged_items
            )
            and run.status
            not in {WorkflowStatus.COMPLETED, WorkflowStatus.FAILED, WorkflowStatus.CANCELLED}
        ):
            run.status = WorkflowStatus.RECOVERY_REQUIRED
            run.failure_reason = (
                "Parallel execution interrupted; leases & worktrees preserved safely."
            )
            self.store.update_workflow_run(run)

        return report

    def recover_all_interrupted(self) -> list[ConcurrencyRecoveryReport]:
        """Reconcile all non-terminal workflows holding Phase 8 leases/batches."""
        out: list[ConcurrencyRecoveryReport] = []
        for run in self.store.list_non_terminal_runs():
            has_leases = bool(self.store.list_execution_leases(workflow_id=run.workflow_id))
            has_batches = bool(self.store.list_parallel_batches(run.workflow_id))
            if has_leases or has_batches:
                out.append(self.recover_workflow_concurrency(run.workflow_id))
        return out


__all__ = ["ConcurrencyRecoveryReport", "ConcurrencyRecoveryService"]
