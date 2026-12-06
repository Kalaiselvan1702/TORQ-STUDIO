"""Unit tests for DependencyAwareParallelScheduler, ConcurrencyRecoveryService & metrics."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

from torq_studio.concurrency.contracts import (
    ConcurrencyPolicy,
    LeaseStatus,
    WorktreeStatus,
    utc_now,
)
from torq_studio.concurrency.controller import ConcurrencyController
from torq_studio.concurrency.recovery import ConcurrencyRecoveryService
from torq_studio.concurrency.scheduler import DependencyAwareParallelScheduler
from torq_studio.config import StudioSettings
from torq_studio.development.worktree_manager import GitBaselineStatus
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import (
    Project,
    StageDefinition,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
    WorkflowStatus,
    WorkItem,
    WorkItemStatus,
)
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore

if TYPE_CHECKING:
    from pathlib import Path


def test_dependency_aware_scheduler_waves_and_overlap_serialization(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    git_ok = GitBaselineStatus(ws, True, True, "abc123")
    pol = ConcurrencyPolicy(max_concurrent_developers=2, max_concurrent_agents=2)

    wi_a = WorkItem(
        work_item_id="wi-a",
        workflow_id="wf-1",
        stage_id="implementation",
        title="A",
        assigned_agent_id="developer_agent",
        target_files=["src/a.py"],
        priority=10,
    )
    wi_b = WorkItem(
        work_item_id="wi-b",
        workflow_id="wf-1",
        stage_id="implementation",
        title="B",
        assigned_agent_id="developer_agent",
        target_files=["src/b.py"],
        priority=9,
    )
    wi_overlap = WorkItem(
        work_item_id="wi-overlap",
        workflow_id="wf-1",
        stage_id="implementation",
        title="Overlap",
        assigned_agent_id="developer_agent",
        target_files=["src/a.py"],
        priority=8,
    )
    wi_c = WorkItem(
        work_item_id="wi-c",
        workflow_id="wf-1",
        stage_id="implementation",
        title="C",
        assigned_agent_id="developer_agent",
        dependencies=["wi-a"],
        target_files=["tests/test_a.py"],
        priority=7,
    )

    wave1 = DependencyAwareParallelScheduler.select_next_wave(
        stage_items=[wi_a, wi_b, wi_overlap, wi_c],
        wave_index=0,
        policy=pol,
        git_baseline=git_ok,
        workspace_root=ws,
    )
    assert wave1 is not None
    assert wave1.parallel_mode is True
    assert [w.work_item_id for w in wave1.items] == ["wi-a", "wi-b"]
    assert "wi-overlap" in wave1.deferred_item_ids

    # Until A completes and integrates, C is NOT eligible
    wi_b.status = WorkItemStatus.SUCCEEDED
    wave_wait = DependencyAwareParallelScheduler.select_next_wave(
        stage_items=[wi_a, wi_b, wi_overlap, wi_c],
        wave_index=1,
        policy=pol,
        git_baseline=git_ok,
        workspace_root=ws,
    )
    assert wave_wait is not None
    assert [w.work_item_id for w in wave_wait.items] == ["wi-a"]

    # After A succeeds, overlap & C run concurrently in Wave 2 (different target files)
    wi_a.status = WorkItemStatus.SUCCEEDED
    wave2 = DependencyAwareParallelScheduler.select_next_wave(
        stage_items=[wi_a, wi_b, wi_overlap, wi_c],
        wave_index=2,
        policy=pol,
        git_baseline=git_ok,
        workspace_root=ws,
    )
    assert wave2 is not None
    assert wave2.parallel_mode is True
    assert [w.work_item_id for w in wave2.items] == ["wi-overlap", "wi-c"]


def test_concurrency_recovery_preserves_worktrees_and_flags_ambiguous_leases(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    settings = StudioSettings(_env_file=None, studio_db_path=tmp_path / "studio.db")
    store = FactoryStore(settings=settings)
    arts = ArtifactStore(store, settings=settings)
    bus = WorkflowEventBus(store)
    proj = store.save_project(Project(project_id="proj-r", name="Rec", workspace_root=str(ws)))
    store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="def-r",
            name="R",
            description="R",
            stages=[StageDefinition(stage_id="implementation", name="Impl", sequence=1)],
        )
    )
    run = WorkflowRun(
        workflow_id="wf-r",
        project_id=proj.project_id,
        workflow_definition_id="def-r",
        status=WorkflowStatus.RUNNING,
        current_stage_id="implementation",
    )
    wi1 = WorkItem(
        work_item_id="wi-1",
        workflow_id="wf-r",
        stage_id="implementation",
        title="T1",
        assigned_agent_id="developer_agent",
    )
    wi2 = WorkItem(
        work_item_id="wi-2",
        workflow_id="wf-r",
        stage_id="implementation",
        title="T2",
        assigned_agent_id="developer_agent",
    )
    store.create_workflow_bundle(
        run,
        [WorkflowStage(workflow_id="wf-r", stage_id="implementation", name="Impl", sequence=1)],
        [wi1, wi2],
        [],
    )

    now = utc_now()
    store.acquire_execution_lease_tx(
        lease_id="lease-1",
        workflow_id="wf-r",
        project_id=proj.project_id,
        work_item_id="wi-1",
        execution_id="exec-1",
        worker_id="w-1",
        agent_id="developer_agent",
        acquired_at=now,
        expires_at=now + timedelta(seconds=120),
        max_global=2,
        max_per_workflow=2,
        max_per_project=2,
    )
    store.acquire_execution_lease_tx(
        lease_id="lease-2",
        workflow_id="wf-r",
        project_id=proj.project_id,
        work_item_id="wi-2",
        execution_id="exec-2",
        worker_id="w-2",
        agent_id="developer_agent",
        acquired_at=now,
        expires_at=now + timedelta(seconds=120),
        max_global=2,
        max_per_workflow=2,
        max_per_project=2,
    )
    # Persist a completed report ONLY for exec-1 (unmerged before crash); exec-2 mid-flight
    arts.create_artifact(
        project_id=proj.project_id,
        workflow_id="wf-r",
        stage_id="implementation",
        artifact_type="developer_execution_report",
        producer_agent_id="developer_agent",
        content=json.dumps({"task_id": "T1", "status": "succeeded"}),
        metadata={"execution_id": "exec-1"},
    )
    store.save_worktree_record(
        worktree_id="wt-1",
        project_id=proj.project_id,
        workflow_id="wf-r",
        work_item_id="wi-1",
        execution_id="exec-1",
        batch_id="batch-0",
        branch_name="torq/task/wi-1/exec-1",
        worktree_path=str(tmp_path / "wt1"),
        repo_mirror_path=str(tmp_path / "mirror.git"),
        baseline_commit="abc",
        head_commit="def",
        status=WorktreeStatus.ACTIVE.value,
        created_at=now,
    )
    store.save_parallel_batch(
        batch_id="batch-0",
        workflow_id="wf-r",
        project_id=proj.project_id,
        stage_id="implementation",
        wave_index=0,
        work_item_ids=["wi-1", "wi-2"],
        dispatch_order=["wi-1", "wi-2"],
        status="running",
        peak_concurrency=2,
        fallback_reason=None,
        started_at=now,
        completed_at=None,
    )

    rec = ConcurrencyRecoveryService(store=store, artifact_store=arts, event_bus=bus)
    report = rec.recover_workflow_concurrency("wf-r")
    assert report.recovered_leases == 2
    assert report.completed_but_unmerged_items == ["wi-1"]
    assert report.uncertain_work_item_ids == ["wi-2"]
    assert report.preserved_worktrees == ["wt-1"]
    assert report.incomplete_batches == ["batch-0"]

    refreshed_run = store.get_workflow_run("wf-r")
    assert refreshed_run is not None
    assert refreshed_run.status == WorkflowStatus.RECOVERY_REQUIRED
    leases_after = store.list_execution_leases(workflow_id="wf-r")
    assert all(l_row["status"] == LeaseStatus.RECOVERY_REQUIRED.value for l_row in leases_after)


@pytest.mark.asyncio
async def test_concurrency_controller_pause_and_cancellation_halt_cleanly(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path / "studio_data",
        studio_db_path=tmp_path / "studio.db",
    )
    store = FactoryStore(settings=settings)
    bus = WorkflowEventBus(store)
    proj = store.save_project(Project(project_id="proj-pc", name="PC", workspace_root=str(ws)))
    store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="def-pc",
            name="PC",
            description="PC",
            stages=[StageDefinition(stage_id="implementation", name="Impl", sequence=1)],
        )
    )
    run = WorkflowRun(
        workflow_id="wf-pc",
        project_id=proj.project_id,
        workflow_definition_id="def-pc",
        status=WorkflowStatus.RUNNING,
        current_stage_id="implementation",
    )
    stage = WorkflowStage(workflow_id="wf-pc", stage_id="implementation", name="Impl", sequence=1)
    wi = WorkItem(
        work_item_id="wi-pc",
        workflow_id="wf-pc",
        stage_id="implementation",
        title="Task PC",
        assigned_agent_id="developer_agent",
    )
    store.create_workflow_bundle(run, [stage], [wi], [])

    dev_mgr = MagicMock()
    dev_mgr.command_policy = MagicMock()
    dev_mgr._sandbox_runner_factory = None
    ctrl = ConcurrencyController(
        settings=settings,
        store=store,
        event_bus=bus,
        developer_manager=dev_mgr,
        policy=ConcurrencyPolicy(),
    )

    pause_outcome = await ctrl.execute_implementation_stage(
        project=proj,
        run=run,
        stage=stage,
        pause_requested=lambda _wf_id: True,
    )
    assert pause_outcome.paused is True
    assert pause_outcome.succeeded is False

    cancel_ev = asyncio.Event()
    cancel_ev.set()
    cancel_outcome = await ctrl.execute_implementation_stage(
        project=proj,
        run=run,
        stage=stage,
        pause_requested=lambda _wf_id: False,
        cancellation_event=cancel_ev,
    )
    assert cancel_outcome.cancelled is True
    assert cancel_outcome.succeeded is False
