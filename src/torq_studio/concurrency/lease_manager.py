"""Atomic persisted ExecutionLease manager with monotonic generation fencing."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from torq_studio.concurrency.contracts import (
    ConcurrencyPolicy,
    ExecutionLease,
    LeaseStatus,
    utc_now,
)
from torq_studio.errors import LeaseConflictError
from torq_studio.orchestration.events import (
    EVENT_EXECUTION_LEASE_ACQUIRED,
    EVENT_EXECUTION_LEASE_EXPIRED,
    EVENT_EXECUTION_LEASE_REJECTED,
    EVENT_EXECUTION_LEASE_RELEASED,
    EVENT_EXECUTION_LEASE_RENEWED,
    EVENT_EXECUTION_RECOVERY_REQUIRED,
    WorkflowEventBus,
)
from torq_studio.persistence.factory_store import ConcurrencyConflictError, FactoryStore

if TYPE_CHECKING:
    from torq_studio.orchestration.models import WorkItem


class ExecutionLeaseManager:
    """Enforces single active worker ownership and fencing tokens via SQLite."""

    def __init__(
        self,
        store: FactoryStore,
        event_bus: WorkflowEventBus,
        policy: ConcurrencyPolicy,
    ) -> None:
        self.store = store
        self.events = event_bus
        self.policy = policy

    def acquire_lease(
        self,
        *,
        item: WorkItem,
        project_id: str,
        worker_id: str,
        execution_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> ExecutionLease:
        """Atomically acquire an exclusive lease for ``item`` or raise ``LeaseConflictError``."""
        exec_id = execution_id or f"exec-{uuid.uuid4().hex[:12]}"
        lease_id = f"lease-{uuid.uuid4().hex[:12]}"
        now = utc_now()
        expires_at = now + timedelta(seconds=self.policy.lease_ttl_seconds)

        try:
            gen = self.store.acquire_execution_lease_tx(
                lease_id=lease_id,
                workflow_id=item.workflow_id,
                project_id=project_id,
                work_item_id=item.work_item_id,
                execution_id=exec_id,
                worker_id=worker_id,
                agent_id=item.assigned_agent_id,
                acquired_at=now,
                expires_at=expires_at,
                max_global=self.policy.max_concurrent_agents,
                max_per_workflow=self.policy.max_concurrent_per_workflow,
                max_per_project=self.policy.max_concurrent_per_project,
                idempotency_key=idempotency_key,
            )
        except ConcurrencyConflictError as exc:
            self.events.emit(
                workflow_id=item.workflow_id,
                project_id=project_id,
                stage_id=item.stage_id,
                work_item_id=item.work_item_id,
                event_type=EVENT_EXECUTION_LEASE_REJECTED,
                actor_type="lease_manager",
                actor_id="execution_lease_manager",
                safe_metadata={"worker_id": worker_id, "reason": str(exc)},
                message=f"Lease rejected for '{item.work_item_id}': {exc}",
            )
            raise LeaseConflictError(
                str(exc),
                workflow_id=item.workflow_id,
                work_item_id=item.work_item_id,
                safe_detail="lease_acquisition_rejected",
            ) from exc

        lease = ExecutionLease(
            lease_id=lease_id,
            workflow_id=item.workflow_id,
            project_id=project_id,
            work_item_id=item.work_item_id,
            execution_id=exec_id,
            worker_id=worker_id,
            lease_generation=gen,
            acquired_at=now,
            expires_at=expires_at,
            last_heartbeat_at=now,
            status=LeaseStatus.ACTIVE,
            idempotency_key=idempotency_key,
        )
        self.events.emit(
            workflow_id=item.workflow_id,
            project_id=project_id,
            stage_id=item.stage_id,
            work_item_id=item.work_item_id,
            event_type=EVENT_EXECUTION_LEASE_ACQUIRED,
            actor_type="lease_manager",
            actor_id=worker_id,
            safe_metadata={
                "lease_id": lease.lease_id,
                "execution_id": lease.execution_id,
                "worker_id": worker_id,
                "lease_generation": gen,
                "expires_at": expires_at.isoformat(),
            },
            message=f"Acquired lease '{lease.lease_id}' (gen={gen})",
        )
        return lease

    def renew_lease(
        self,
        lease: ExecutionLease,
        *,
        stage_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ExecutionLease:
        """Extend ``lease`` expiry iff generation and active status match in SQLite."""
        now = utc_now()
        new_expires = now + timedelta(seconds=self.policy.lease_ttl_seconds)
        hb_id = f"hb-{uuid.uuid4().hex[:12]}"
        ok = self.store.renew_execution_lease_tx(
            lease_id=lease.lease_id,
            expected_generation=lease.lease_generation,
            worker_id=lease.worker_id,
            execution_id=lease.execution_id,
            heartbeat_id=hb_id,
            now=now,
            new_expires_at=new_expires,
            metadata=metadata,
        )
        if not ok:
            raise LeaseConflictError(
                f"Lease '{lease.lease_id}' (gen={lease.lease_generation}) is no longer active.",
                lease_id=lease.lease_id,
                expected_generation=lease.lease_generation,
                workflow_id=lease.workflow_id,
                work_item_id=lease.work_item_id,
                safe_detail="stale_lease_renewal_rejected",
            )
        updated = lease.model_copy(
            update={"last_heartbeat_at": now, "expires_at": new_expires}
        )
        self.events.emit(
            workflow_id=lease.workflow_id,
            project_id=lease.project_id,
            stage_id=stage_id,
            work_item_id=lease.work_item_id,
            event_type=EVENT_EXECUTION_LEASE_RENEWED,
            actor_type="worker",
            actor_id=lease.worker_id,
            safe_metadata={
                "lease_id": lease.lease_id,
                "execution_id": lease.execution_id,
                "lease_generation": lease.lease_generation,
            },
            message=f"Lease '{lease.lease_id}' renewed",
        )
        return updated

    def require_valid_fencing(self, lease: ExecutionLease) -> None:
        """Verify fencing generation and active lease validity before any apply or merge."""
        valid = self.store.verify_lease_fencing(
            lease_id=lease.lease_id,
            expected_generation=lease.lease_generation,
        )
        if not valid:
            raise LeaseConflictError(
                f"Fencing validation failed for lease '{lease.lease_id}' "
                f"(gen={lease.lease_generation}).",
                lease_id=lease.lease_id,
                expected_generation=lease.lease_generation,
                workflow_id=lease.workflow_id,
                work_item_id=lease.work_item_id,
                safe_detail="fencing_token_rejected",
            )

    def release_lease(
        self,
        lease: ExecutionLease,
        *,
        final_status: LeaseStatus = LeaseStatus.RELEASED,
    ) -> bool:
        """Release or finalize ``lease`` iff generation matches."""
        released = self.store.release_execution_lease_tx(
            lease_id=lease.lease_id,
            expected_generation=lease.lease_generation,
            final_status=final_status.value,
        )
        if released:
            self.events.emit(
                workflow_id=lease.workflow_id,
                project_id=lease.project_id,
                work_item_id=lease.work_item_id,
                event_type=EVENT_EXECUTION_LEASE_RELEASED,
                actor_type="lease_manager",
                actor_id=lease.worker_id,
                safe_metadata={
                    "lease_id": lease.lease_id,
                    "execution_id": lease.execution_id,
                    "lease_generation": lease.lease_generation,
                    "final_status": final_status.value,
                },
                message=f"Lease '{lease.lease_id}' transitioned to {final_status.value}",
            )
        return released

    def expire_stale_leases(
        self,
        *,
        grace_seconds: float = 0.0,
        live_worker_check: Callable[[str], bool] | None = None,
    ) -> list[dict[str, Any]]:
        """Expire active leases past their TTL + grace unless the worker is confirmed live."""
        excluded_ids: list[str] = []
        if live_worker_check is not None:
            for row in self.store.list_execution_leases(status="active"):
                worker_id = str(row.get("worker_id") or "")
                try:
                    if worker_id and live_worker_check(worker_id):
                        excluded_ids.append(str(row["lease_id"]))
                except Exception:
                    continue

        expired = self.store.expire_stale_leases(
            grace_seconds=grace_seconds,
            exclude_lease_ids=excluded_ids,
        )
        for row in expired:
            self.events.emit(
                workflow_id=str(row["workflow_id"]),
                project_id=str(row["project_id"]),
                work_item_id=str(row["work_item_id"]),
                event_type=EVENT_EXECUTION_LEASE_EXPIRED,
                actor_type="lease_manager",
                actor_id="execution_lease_manager",
                safe_metadata={
                    "lease_id": row["lease_id"],
                    "execution_id": row["execution_id"],
                    "worker_id": row["worker_id"],
                    "lease_generation": int(row["lease_generation"]),
                },
                message=f"Lease '{row['lease_id']}' expired",
            )
            self.events.emit(
                workflow_id=str(row["workflow_id"]),
                project_id=str(row["project_id"]),
                work_item_id=str(row["work_item_id"]),
                event_type=EVENT_EXECUTION_RECOVERY_REQUIRED,
                actor_type="lease_manager",
                actor_id="execution_lease_manager",
                safe_metadata={"lease_id": row["lease_id"], "reason": "lease_expired"},
            )
        return expired


__all__ = ["ExecutionLeaseManager"]
