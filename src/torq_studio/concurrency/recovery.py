"""Crash and restart recovery for active leases, claims, batches, worktrees & merges."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from torq_studio.concurrency.contracts import LeaseStatus, WorktreeStatus, utc_now
from torq_studio.orchestration.events import EVENT_EXECUTION_RECOVERY_REQUIRED, WorkflowEventBus
from torq_studio.orchestration.models import StageStatus, WorkflowStatus, WorkItemStatus
from torq_studio.recovery.engine import SelfHealingRecoveryEngine
from torq_studio.recovery.taxonomy import FailureErrorCode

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
    reconciled_executions: list[str] = field(default_factory=list)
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
            SelfHealingRecoveryEngine(self.store, self.events).detect_and_classify(
                error_code=FailureErrorCode.INFRA_STALE_LEASE,
                message=f"Orphaned active lease '{lease_id}' moved to recovery_required.",
                project_id=str(lease_row["project_id"]),
                workflow_id=workflow_id,
                work_item_id=wi_id,
                execution_id=exec_id,
                diagnostics={"lease_id": lease_id, "generation": gen},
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

        # 7. Ensure orphaned 'running' agent executions cannot remain on terminal/revoked state
        report.reconciled_executions.extend(self.reconcile_orphaned_executions(workflow_id))

        # 8. Ensure interrupted workflow enters RECOVERY_REQUIRED if ambiguous side effects remain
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
                "Execution interrupted; leases & worktrees preserved safely."
            )
            self.store.update_workflow_run(run)

        return report

    def reconcile_orphaned_executions(
        self,
        workflow_id: str,
        *,
        default_provider: str | None = None,
        default_model: str | None = None,
    ) -> list[str]:
        """Deterministically transition orphaned 'running' executions to terminal state."""
        executions = self.store.get_agent_executions(workflow_id)
        running_rows = [ex for ex in executions if str(ex.get("status") or "") == "running"]
        if not running_rows:
            return []

        run = self.store.get_workflow_run(workflow_id)
        stages = {st.stage_id: st for st in self.store.get_stages(workflow_id)}
        items = {wi.work_item_id: wi for wi in self.store.get_work_items(workflow_id)}
        leases_by_exec = {
            str(lr.get("execution_id") or ""): lr
            for lr in self.store.list_execution_leases(workflow_id=workflow_id)
        }
        events = self.store.get_workflow_events(workflow_id)
        terminal_wf = run is not None and run.status in {
            WorkflowStatus.FAILED,
            WorkflowStatus.CANCELLED,
            WorkflowStatus.COMPLETED,
        }
        terminal_stage_statuses = {
            StageStatus.FAILED,
            StageStatus.CANCELLED,
            StageStatus.SUCCEEDED,
        }
        terminal_wi_statuses = {
            WorkItemStatus.FAILED,
            WorkItemStatus.CANCELLED,
            WorkItemStatus.SUCCEEDED,
            WorkItemStatus.BLOCKED,
        }

        reconciled: list[str] = []
        now = utc_now()
        for ex in running_rows:
            exec_id = str(ex["execution_id"])
            stage_id = str(ex.get("stage_id") or "")
            wi_id = str(ex.get("work_item_id") or "")
            st = stages.get(stage_id)
            wi = items.get(wi_id)
            lease_row = leases_by_exec.get(exec_id)

            stage_terminal = st is not None and st.status in terminal_stage_statuses
            wi_terminal = wi is not None and wi.status in terminal_wi_statuses
            lease_inactive = lease_row is not None and str(lease_row.get("status") or "") in {
                LeaseStatus.REVOKED.value,
                LeaseStatus.RELEASED.value,
                LeaseStatus.EXPIRED.value,
                LeaseStatus.RECOVERY_REQUIRED.value,
            }
            if not (terminal_wf or stage_terminal or wi_terminal or lease_inactive):
                continue

            exec_events = [
                ev
                for ev in events
                if str((ev.safe_metadata or {}).get("execution_id") or "") == exec_id
            ]
            was_cancelled = any("worker_cancelled" in ev.event_type or ev.event_type.endswith(".cancelled") for ev in exec_events)
            target_status = "cancelled" if was_cancelled else "failed"

            started_raw = ex.get("started_at")
            try:
                started_dt = (
                    datetime.fromisoformat(str(started_raw))
                    if started_raw
                    else now
                )
            except ValueError:
                started_dt = now

            completed_dt = now
            if exec_events:
                with_ts = sorted(exec_events, key=lambda e: e.timestamp)
                completed_dt = with_ts[-1].timestamp
            elif st is not None and st.completed_at is not None:
                completed_dt = st.completed_at
            duration_ms = max(0.0, (completed_dt - started_dt).total_seconds() * 1000.0)

            req_provider = ex.get("requested_provider") or default_provider
            req_model = ex.get("requested_model") or default_model
            actual_provider = ex.get("actual_provider")
            actual_model = ex.get("actual_model")
            for ev in exec_events:
                meta: dict[str, Any] = dict(ev.safe_metadata or {})
                if not req_provider and meta.get("requested_provider"):
                    req_provider = str(meta["requested_provider"])
                if not req_model and meta.get("requested_model"):
                    req_model = str(meta["requested_model"])
                if not actual_provider and meta.get("actual_provider"):
                    actual_provider = str(meta["actual_provider"])
                if not actual_model and meta.get("actual_model"):
                    actual_model = str(meta["actual_model"])

            reconcile_reason = (
                "Reconciled orphaned 'running' execution after "
                + ("worker cancellation." if was_cancelled else "terminal stage failure.")
            )
            self.store.record_agent_execution(
                execution_id=exec_id,
                workflow_id=workflow_id,
                stage_id=stage_id or None,
                work_item_id=wi_id or None,
                agent_id=str(ex.get("agent_id") or "developer_agent"),
                status=target_status,
                started_at=started_dt,
                completed_at=completed_dt,
                duration_ms=duration_ms,
                requested_provider=req_provider,
                requested_model=req_model,
                actual_provider=actual_provider,
                actual_model=actual_model,
                validation_status=str(ex.get("validation_status") or "not_run"),
                error_category="cancelled" if was_cancelled else "interrupted",
                errors=[
                    {
                        "code": "ORPHANED_EXECUTION_RECONCILED",
                        "message": reconcile_reason,
                    }
                ],
                output_preview=reconcile_reason,
            )

            if wi is not None and wi.status == WorkItemStatus.RUNNING:
                wi.status = WorkItemStatus.CANCELLED if was_cancelled else WorkItemStatus.FAILED
                wi.completed_at = completed_dt
                self.store.save_work_item(wi)

            for pending_env in self.artifact_store.list_artifacts(
                workflow_id=workflow_id,
                stage_id=stage_id or None,
                latest_only=True,
                verify_integrity=False,
            ):
                if (
                    pending_env.approval_status == "pending"
                    and pending_env.metadata.get("execution_id") == exec_id
                    and pending_env.artifact_type
                    in {
                        "developer_changeset",
                        "developer_validation_report",
                        "developer_execution_report",
                    }
                ):
                    self.artifact_store.update_lifecycle_status(
                        pending_env.artifact_id,
                        version=pending_env.version,
                        approval_status=target_status,
                        validation_status="not_run" if was_cancelled else "failed",
                        lifecycle_state=target_status,
                        metadata_updates={
                            "reconciled": True,
                            "reconciled_execution_id": exec_id,
                        },
                    )

            if run is not None:
                SelfHealingRecoveryEngine(self.store, self.events).detect_and_classify(
                    error_code=FailureErrorCode.WORKFLOW_INTERRUPTED_STAGE,
                    message=reconcile_reason,
                    project_id=run.project_id,
                    workflow_id=workflow_id,
                    stage_id=stage_id or None,
                    work_item_id=wi_id or None,
                    execution_id=exec_id,
                    diagnostics={
                        "reconciled_to": target_status,
                        "lease_status": str(lease_row.get("status")) if lease_row else None,
                    },
                )
            reconciled.append(exec_id)

        return reconciled

    def recover_all_interrupted(self) -> list[ConcurrencyRecoveryReport]:
        """Reconcile all interrupted or orphaned workflows holding Phase 8 leases/executions."""
        out: list[ConcurrencyRecoveryReport] = []
        seen_wf: set[str] = set()
        for run in self.store.list_non_terminal_runs():
            has_leases = bool(self.store.list_execution_leases(workflow_id=run.workflow_id))
            has_batches = bool(self.store.list_parallel_batches(run.workflow_id))
            has_running_execs = any(
                str(ex.get("status") or "") == "running"
                for ex in self.store.get_agent_executions(run.workflow_id)
            )
            if has_leases or has_batches or has_running_execs:
                seen_wf.add(run.workflow_id)
                out.append(self.recover_workflow_concurrency(run.workflow_id))
        runs_list, _ = self.store.list_workflow_runs(limit=200)
        for wf in runs_list:
            if wf.workflow_id in seen_wf:
                continue
            if any(
                str(ex.get("status") or "") == "running"
                for ex in self.store.get_agent_executions(wf.workflow_id)
            ):
                seen_wf.add(wf.workflow_id)
                out.append(self.recover_workflow_concurrency(wf.workflow_id))
        return out


__all__ = ["ConcurrencyRecoveryReport", "ConcurrencyRecoveryService"]
