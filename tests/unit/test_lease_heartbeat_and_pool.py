"""Unit tests for ExecutionLeaseManager fencing, WorkerHeartbeatRunner, and BoundedExecutionPool."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from torq_studio.concurrency.contracts import ConcurrencyPolicy, LeaseStatus, utc_now
from torq_studio.concurrency.execution_pool import BoundedExecutionPool
from torq_studio.concurrency.heartbeat import WorkerHeartbeatRunner
from torq_studio.concurrency.lease_manager import ExecutionLeaseManager
from torq_studio.config import StudioSettings
from torq_studio.errors import LeaseConflictError
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import (
    Project,
    StageDefinition,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
    WorkItem,
    WorkItemStatus,
)
from torq_studio.persistence.factory_store import SCHEMA_VERSION, FactoryStore

if TYPE_CHECKING:
    from pathlib import Path


def _seed_store(tmp_path: Path) -> tuple[FactoryStore, WorkflowEventBus, WorkItem, WorkItem, str]:
    settings = StudioSettings(_env_file=None, studio_db_path=tmp_path / "studio.db")
    store = FactoryStore(settings=settings)
    assert store.get_schema_version() == SCHEMA_VERSION == 2
    bus = WorkflowEventBus(store)
    proj = store.save_project(
        Project(project_id="proj-l", name="Lease", workspace_root=str(tmp_path))
    )
    wf_def = WorkflowDefinition(
        workflow_definition_id="def-l",
        name="D",
        description="D",
        stages=[StageDefinition(stage_id="s1", name="S1", sequence=1)],
    )
    store.save_workflow_definition(wf_def)
    run = WorkflowRun(
        workflow_id="wf-l", project_id=proj.project_id, workflow_definition_id="def-l"
    )
    stage = WorkflowStage(workflow_id="wf-l", stage_id="s1", name="S1", sequence=1)
    wi1 = WorkItem(
        work_item_id="wi-a",
        workflow_id="wf-l",
        stage_id="s1",
        title="A",
        assigned_agent_id="developer_agent",
    )
    wi2 = WorkItem(
        work_item_id="wi-b",
        workflow_id="wf-l",
        stage_id="s1",
        title="B",
        assigned_agent_id="developer_agent",
    )
    store.create_workflow_bundle(run, [stage], [wi1, wi2], [])
    return store, bus, wi1, wi2, proj.project_id


@pytest.mark.asyncio
async def test_lease_uniqueness_generation_fencing_and_heartbeat_renewal(
    tmp_path: Path,
) -> None:
    store, bus, wi1, _, proj_id = _seed_store(tmp_path)
    pol = ConcurrencyPolicy(lease_ttl_seconds=2.0, heartbeat_interval_seconds=0.05)
    mgr = ExecutionLeaseManager(store, bus, pol)

    lease1 = mgr.acquire_lease(item=wi1, project_id=proj_id, worker_id="w-1", execution_id="exec-1")
    assert lease1.lease_generation == 1

    # Duplicate active claim for same work item is atomically rejected
    wi1_copy = wi1.model_copy()
    wi1_copy.status = WorkItemStatus.PENDING
    with pytest.raises(LeaseConflictError):
        mgr.acquire_lease(item=wi1_copy, project_id=proj_id, worker_id="w-2", execution_id="exec-2")

    # Background heartbeat actually extends lease and records worker_heartbeats
    hb = WorkerHeartbeatRunner(
        lease=lease1, lease_manager=mgr, event_bus=bus, interval_seconds=0.06, stage_id="s1"
    )
    hb.start()
    await asyncio.sleep(0.18)
    await hb.stop()
    assert hb.beats_emitted >= 2
    assert hb.lease.last_heartbeat_at > lease1.acquired_at

    # Release and re-acquire increments monotonic lease_generation to 2, fencing old token
    assert mgr.release_lease(hb.lease, final_status=LeaseStatus.RELEASED) is True
    wi1_ready = store.get_work_items("wf-l", "s1")[0]
    wi1_ready.status = WorkItemStatus.READY
    store.save_work_item(wi1_ready)

    lease2 = mgr.acquire_lease(
        item=wi1_ready, project_id=proj_id, worker_id="w-3", execution_id="exec-3"
    )
    assert lease2.lease_generation == 2

    with pytest.raises(LeaseConflictError):
        mgr.require_valid_fencing(lease1)

    # Expiry check marks expired leases cleanly
    with store.transaction() as conn:
        past = (utc_now() - timedelta(seconds=10)).isoformat()
        conn.execute(
            "UPDATE execution_leases SET expires_at = ? WHERE lease_id = ?",
            (past, lease2.lease_id),
        )
    expired = mgr.expire_stale_leases()
    assert len(expired) == 1
    assert expired[0]["lease_id"] == lease2.lease_id


@pytest.mark.asyncio
async def test_bounded_execution_pool_proves_real_overlap_via_barrier() -> None:
    pool = BoundedExecutionPool(max_workers=2)
    barrier = asyncio.Barrier(2)
    entered: list[str] = []

    async def overlapped(name: str) -> str:
        entered.append(name)
        await asyncio.wait_for(barrier.wait(), timeout=1.0)
        return name

    # If execution were sequential, Barrier(2) would deadlock and time out!
    results = await pool.run_batch(
        [lambda: overlapped("A"), lambda: overlapped("B")]
    )
    assert results == ["A", "B"]
    assert pool.peak_observed == 2
