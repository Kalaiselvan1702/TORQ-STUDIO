"""Real async heartbeat emitter renewing active worker execution leases."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import TYPE_CHECKING

from torq_studio.errors import LeaseConflictError
from torq_studio.orchestration.events import (
    EVENT_PARALLEL_WORKER_HEARTBEAT,
    EVENT_SEQUENTIAL_WORKER_HEARTBEAT,
)

if TYPE_CHECKING:
    from torq_studio.concurrency.contracts import ExecutionLease
    from torq_studio.concurrency.lease_manager import ExecutionLeaseManager
    from torq_studio.orchestration.events import WorkflowEventBus


class WorkerHeartbeatRunner:
    """Periodically renews an active ``ExecutionLease`` while worker execution is running."""

    def __init__(
        self,
        *,
        lease: ExecutionLease,
        lease_manager: ExecutionLeaseManager,
        event_bus: WorkflowEventBus,
        interval_seconds: float,
        stage_id: str | None = None,
        execution_mode: str = "parallel",
    ) -> None:
        self.lease = lease
        self._lease_manager = lease_manager
        self._events = event_bus
        self._interval = max(0.05, float(interval_seconds))
        self._stage_id = stage_id
        self._execution_mode = "sequential" if execution_mode == "sequential" else "parallel"
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.lease_lost: bool = False
        self.beats_emitted: int = 0

    def start(self) -> None:
        """Start background heartbeat loop inside current running event loop."""
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        """Signal loop exit and await clean shutdown."""
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._interval)
                break
            except TimeoutError:
                pass
            try:
                self.lease = self._lease_manager.renew_lease(
                    self.lease,
                    stage_id=self._stage_id,
                    metadata={"beat": self.beats_emitted + 1},
                )
                self.beats_emitted += 1
                self._events.emit(
                    workflow_id=self.lease.workflow_id,
                    project_id=self.lease.project_id,
                    stage_id=self._stage_id,
                    work_item_id=self.lease.work_item_id,
                    event_type=(
                        EVENT_SEQUENTIAL_WORKER_HEARTBEAT
                        if self._execution_mode == "sequential"
                        else EVENT_PARALLEL_WORKER_HEARTBEAT
                    ),
                    actor_type="worker",
                    actor_id=self.lease.worker_id,
                    safe_metadata={
                        "lease_id": self.lease.lease_id,
                        "execution_id": self.lease.execution_id,
                        "execution_mode": self._execution_mode,
                        "beat": self.beats_emitted,
                    },
                )
            except LeaseConflictError:
                self.lease_lost = True
                break


__all__ = ["WorkerHeartbeatRunner"]
