"""Bounded environment-aware resource manager with global, provider, and sandbox caps."""

from __future__ import annotations

import asyncio
import time
import uuid
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from torq_studio.concurrency.contracts import ConcurrencyPolicy, utc_now
from torq_studio.orchestration.events import (
    EVENT_CONCURRENCY_LIMIT_REACHED,
    EVENT_CONCURRENCY_SLOT_ACQUIRED,
    EVENT_CONCURRENCY_SLOT_RELEASED,
    WorkflowEventBus,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from torq_studio.persistence.factory_store import FactoryStore


class ResourceManager:
    """Enforces real async semaphores across global, dev, workflow, project, model, and sandbox."""

    def __init__(
        self,
        *,
        policy: ConcurrencyPolicy,
        store: FactoryStore,
        event_bus: WorkflowEventBus,
    ) -> None:
        self.policy = policy
        self.store = store
        self.events = event_bus
        self._lock = asyncio.Lock()

        self._global_sem = asyncio.Semaphore(policy.max_concurrent_agents)
        self._dev_sem = asyncio.Semaphore(policy.max_concurrent_developers)
        self._model_sem = asyncio.Semaphore(policy.max_concurrent_model_requests)
        self._sandbox_sem = asyncio.Semaphore(policy.max_concurrent_sandboxes)

        self._workflow_sems: dict[str, asyncio.Semaphore] = {}
        self._project_sems: dict[str, asyncio.Semaphore] = {}
        self._provider_sems: dict[str, asyncio.Semaphore] = {
            name.lower(): asyncio.Semaphore(limit)
            for name, limit in policy.provider_concurrency_limits.items()
        }

        self.active_agents = 0
        self.active_developers = 0
        self.active_sandboxes = 0
        self.peak_agents = 0
        self.peak_developers = 0
        self.peak_sandboxes = 0
        self.total_queue_wait_ms = 0.0

    def _get_workflow_sem(self, workflow_id: str) -> asyncio.Semaphore:
        sem = self._workflow_sems.get(workflow_id)
        if sem is None:
            sem = asyncio.Semaphore(self.policy.max_concurrent_per_workflow)
            self._workflow_sems[workflow_id] = sem
        return sem

    def _get_project_sem(self, project_id: str) -> asyncio.Semaphore:
        sem = self._project_sems.get(project_id)
        if sem is None:
            sem = asyncio.Semaphore(self.policy.max_concurrent_per_project)
            self._project_sems[project_id] = sem
        return sem

    def _get_provider_sem(self, provider: str) -> asyncio.Semaphore:
        key = provider.lower()
        sem = self._provider_sems.get(key)
        if sem is None:
            cap = self.policy.provider_concurrency_limits.get(
                key, self.policy.max_concurrent_model_requests
            )
            sem = asyncio.Semaphore(max(1, cap))
            self._provider_sems[key] = sem
        return sem

    @asynccontextmanager
    async def reserve_execution_slot(
        self,
        *,
        workflow_id: str,
        project_id: str,
        work_item_id: str,
        execution_id: str,
        is_developer: bool,
        stage_id: str | None = None,
    ) -> AsyncIterator[str]:
        """Acquire global, project, workflow, and (if dev) developer slots deterministically."""
        t0 = time.monotonic()
        res_id = f"res-{uuid.uuid4().hex[:10]}"
        wf_sem = self._get_workflow_sem(workflow_id)
        proj_sem = self._get_project_sem(project_id)

        if self.active_agents >= self.policy.max_concurrent_agents or (
            is_developer and self.active_developers >= self.policy.max_concurrent_developers
        ):
            self.events.emit(
                workflow_id=workflow_id,
                project_id=project_id,
                stage_id=stage_id,
                work_item_id=work_item_id,
                event_type=EVENT_CONCURRENCY_LIMIT_REACHED,
                actor_type="resource_manager",
                actor_id="resource_manager",
                safe_metadata={
                    "active_agents": self.active_agents,
                    "active_developers": self.active_developers,
                },
            )

        await self._global_sem.acquire()
        try:
            await proj_sem.acquire()
            try:
                await wf_sem.acquire()
                try:
                    if is_developer:
                        await self._dev_sem.acquire()
                    try:
                        waited_ms = max(0.0, (time.monotonic() - t0) * 1000.0)
                        async with self._lock:
                            self.total_queue_wait_ms += waited_ms
                            self.active_agents += 1
                            self.peak_agents = max(self.peak_agents, self.active_agents)
                            if is_developer:
                                self.active_developers += 1
                                self.peak_developers = max(
                                    self.peak_developers, self.active_developers
                                )
                        self.store.save_resource_reservation(
                            reservation_id=res_id,
                            workflow_id=workflow_id,
                            project_id=project_id,
                            work_item_id=work_item_id,
                            execution_id=execution_id,
                            resource_type="developer_slot" if is_developer else "agent_slot",
                            resource_key=project_id,
                            units=1,
                            acquired_at=utc_now(),
                        )
                        self.events.emit(
                            workflow_id=workflow_id,
                            project_id=project_id,
                            stage_id=stage_id,
                            work_item_id=work_item_id,
                            event_type=EVENT_CONCURRENCY_SLOT_ACQUIRED,
                            actor_type="resource_manager",
                            actor_id="resource_manager",
                            safe_metadata={
                                "reservation_id": res_id,
                                "execution_id": execution_id,
                                "active_agents": self.active_agents,
                                "active_developers": self.active_developers,
                            },
                        )
                        yield res_id
                    finally:
                        async with self._lock:
                            self.active_agents = max(0, self.active_agents - 1)
                            if is_developer:
                                self.active_developers = max(0, self.active_developers - 1)
                        self.store.release_resource_reservation(res_id)
                        self.events.emit(
                            workflow_id=workflow_id,
                            project_id=project_id,
                            stage_id=stage_id,
                            work_item_id=work_item_id,
                            event_type=EVENT_CONCURRENCY_SLOT_RELEASED,
                            actor_type="resource_manager",
                            actor_id="resource_manager",
                            safe_metadata={"reservation_id": res_id, "execution_id": execution_id},
                        )
                        if is_developer:
                            self._dev_sem.release()
                finally:
                    wf_sem.release()
            finally:
                proj_sem.release()
        finally:
            self._global_sem.release()

    @asynccontextmanager
    async def reserve_model_slot(self, provider: str | None = None) -> AsyncIterator[None]:
        """Queue safely for both global model request capacity and provider-specific quota."""
        await self._model_sem.acquire()
        prov_sem = self._get_provider_sem(provider) if provider else None
        try:
            if prov_sem is not None:
                await prov_sem.acquire()
            try:
                yield
            finally:
                if prov_sem is not None:
                    prov_sem.release()
        finally:
            self._model_sem.release()

    @asynccontextmanager
    async def reserve_sandbox_slot(self) -> AsyncIterator[None]:
        """Bound simultaneous Docker container invocations cleanly."""
        await self._sandbox_sem.acquire()
        async with self._lock:
            self.active_sandboxes += 1
            self.peak_sandboxes = max(self.peak_sandboxes, self.active_sandboxes)
        try:
            yield
        finally:
            async with self._lock:
                self.active_sandboxes = max(0, self.active_sandboxes - 1)
            self._sandbox_sem.release()


__all__ = ["ResourceManager"]
