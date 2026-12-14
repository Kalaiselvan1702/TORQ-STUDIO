"""ConcurrencyController uniting leases, heartbeats, ownership, worktrees & merge."""

from __future__ import annotations

import asyncio
import functools
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from torq_studio.concurrency.contracts import (
    BatchStatus,
    ClaimMode,
    ConcurrencyMetrics,
    ConcurrencyPolicy,
    ConcurrencySnapshot,
    LeaseStatus,
    utc_now,
)
from torq_studio.concurrency.execution_pool import BoundedExecutionPool
from torq_studio.concurrency.heartbeat import WorkerHeartbeatRunner
from torq_studio.concurrency.lease_manager import ExecutionLeaseManager
from torq_studio.concurrency.policy import policy_from_settings
from torq_studio.concurrency.resource_manager import ResourceManager
from torq_studio.concurrency.scheduler import (
    DependencyAwareParallelScheduler,
    extract_task_target_paths,
)
from torq_studio.development.conflict_detector import ConflictDetector, TaskChangesetBundle
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    ExecutionOutcomeStatus,
    StructuredCommandRequest,
)
from torq_studio.development.file_ownership import FileOwnershipClaim, FileOwnershipManager
from torq_studio.development.merge_coordinator import (
    MergeCoordinator,
    snapshot_workspace_text_hashes,
)
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.development.worktree_manager import ManagedWorktree, WorktreeManager
from torq_studio.errors import ConcurrencyError, LeaseConflictError, MergeConflictError
from torq_studio.orchestration.dependency_resolver import TaskDependencyResolver
from torq_studio.orchestration.events import (
    EVENT_CONCURRENCY_BATCH_CREATED,
    EVENT_PARALLEL_WORKER_CANCELLED,
    EVENT_PARALLEL_WORKER_COMPLETED,
    EVENT_PARALLEL_WORKER_FAILED,
    EVENT_PARALLEL_WORKER_STARTED,
    EVENT_SEQUENTIAL_WORKER_CANCELLED,
    EVENT_SEQUENTIAL_WORKER_COMPLETED,
    EVENT_SEQUENTIAL_WORKER_FAILED,
    EVENT_SEQUENTIAL_WORKER_STARTED,
    WorkflowEventBus,
)
from torq_studio.orchestration.models import (
    Project,
    StageStatus,
    WorkflowRun,
    WorkflowStage,
    WorkItem,
    WorkItemStatus,
)

if TYPE_CHECKING:
    from torq_studio.config import StudioSettings
    from torq_studio.development.execution_manager import (
        DeveloperExecutionManager,
        DeveloperTaskOutcome,
    )
    from torq_studio.persistence.factory_store import FactoryStore


@dataclass
class ParallelStageOutcome:
    """Final result returned to ``WorkflowEngine`` after running implementation waves."""

    succeeded: bool
    paused: bool = False
    cancelled: bool = False
    requires_human_attention: bool = False
    attention_reason: str | None = None
    attention_artifact_id: str | None = None
    attention_artifact_version: int | None = None
    failure_reason: str | None = None
    execution_mode: str = "sequential"
    metrics: ConcurrencyMetrics = field(default_factory=ConcurrencyMetrics)
    fallback_reasons: list[str] = field(default_factory=list)


class ConcurrencyController:
    """Orchestrates parallel developer waves safely with zero shared writable directories."""

    def __init__(
        self,
        *,
        settings: StudioSettings,
        store: FactoryStore,
        event_bus: WorkflowEventBus,
        developer_manager: DeveloperExecutionManager,
        policy: ConcurrencyPolicy | None = None,
        allow_studio_repo_root: bool = False,
    ) -> None:
        self.settings = settings
        self.store = store
        self.events = event_bus
        self.developer_manager = developer_manager
        self.policy = policy_from_settings(settings, policy)
        self.allow_studio_repo_root = allow_studio_repo_root

        self.resources = ResourceManager(policy=self.policy, store=store, event_bus=event_bus)
        self.leases = ExecutionLeaseManager(store=store, event_bus=event_bus, policy=self.policy)
        self.ownership = FileOwnershipManager(
            store=store,
            event_bus=event_bus,
            default_ttl_seconds=self.policy.lease_ttl_seconds,
        )
        self.worktrees = WorktreeManager(settings=settings, store=store, event_bus=event_bus)
        self.conflicts = ConflictDetector(store=store, event_bus=event_bus)
        self.merger = MergeCoordinator(
            store=store,
            event_bus=event_bus,
            worktree_manager=self.worktrees,
            conflict_detector=self.conflicts,
            command_policy=developer_manager.command_policy,
            sandbox_runner_factory=developer_manager._sandbox_runner_factory,
            allow_studio_repo_root=allow_studio_repo_root,
        )
        self.metrics = ConcurrencyMetrics()
        self._active_workflow_id: str | None = None

    def _finalize_after_check(self) -> None:
        return None

    def build_live_snapshot(self, workflow_id: str | None = None) -> ConcurrencySnapshot:
        """Assemble real non-speculative concurrency state for API / status inspection."""
        leases = self.store.list_execution_leases(workflow_id=workflow_id, status="active")
        claims = self.ownership.inspect_active_claims(workflow_id=workflow_id)
        batches = self.store.list_parallel_batches(workflow_id) if workflow_id else []
        conflicts = self.store.list_conflict_reports(workflow_id) if workflow_id else []
        queued: list[str] = []
        if workflow_id:
            st_by_id = {st.stage_id: st for st in self.store.get_stages(workflow_id)}
            queued = [
                wi.work_item_id
                for wi in self.store.get_work_items(workflow_id)
                if wi.status == WorkItemStatus.READY
                and (
                    wi.stage_id not in st_by_id
                    or st_by_id[wi.stage_id].status in {StageStatus.READY, StageStatus.RUNNING}
                )
            ]
        return ConcurrencySnapshot(
            policy=self.policy,
            active_task_count=self.resources.active_agents,
            active_developer_count=self.resources.active_developers,
            available_agent_slots=max(
                0, self.policy.max_concurrent_agents - self.resources.active_agents
            ),
            available_developer_slots=max(
                0, self.policy.max_concurrent_developers - self.resources.active_developers
            ),
            available_sandbox_slots=max(
                0, self.policy.max_concurrent_sandboxes - self.resources.active_sandboxes
            ),
            queued_work_item_ids=queued,
            executing_work_item_ids=[str(row["work_item_id"]) for row in leases],
            active_leases=leases,
            active_claims=claims,
            latest_batch_status=str(batches[-1]["status"]) if batches else None,
            integration_status=str(batches[-1]["status"]) if batches else None,
            conflict_alerts=[str(c["details"]) for c in conflicts],
            metrics=self.metrics.model_copy(),
        )

    async def execute_implementation_stage(
        self,
        *,
        project: Project,
        run: WorkflowRun,
        stage: WorkflowStage,
        pause_requested: Any,
        cancellation_event: asyncio.Event | None = None,
    ) -> ParallelStageOutcome:
        """Execute ready Developer tasks cleanly in waves or safe sequential fallback."""
        self.metrics = ConcurrencyMetrics()
        self._active_workflow_id = run.workflow_id
        worker_pool_id = f"pool-{uuid.uuid4().hex[:8]}"
        self.store.register_worker_instance(
            worker_id=worker_pool_id,
            process_pid=os.getpid(),
        )

        baseline = self.worktrees.inspect_project_baseline(project.workspace_root)
        mirror_path: Path | None = None
        integration_wt: ManagedWorktree | None = None
        initial_workspace_hashes: dict[str, str] = {}
        current_integration_commit: str | None = baseline.baseline_commit
        task_owners_by_path: dict[str, tuple[str, str, list[str]]] = {}
        fallback_notes: list[str] = []

        try:
            wave_idx = 0
            stage_attempt = (
                int(getattr(stage, "retry_count", 0) or 0)
                + int(getattr(stage, "manual_retry_count", 0) or 0)
                + 1
            )
            completed_worktrees_to_clean: list[ManagedWorktree] = []

            while wave_idx < self.policy.max_parallel_batches:
                if cancellation_event is not None and cancellation_event.is_set():
                    return ParallelStageOutcome(
                        succeeded=False,
                        cancelled=True,
                        failure_reason="Parallel execution cancelled.",
                        metrics=self._finalize_metrics(),
                        fallback_reasons=fallback_notes,
                    )
                if callable(pause_requested) and pause_requested(run.workflow_id):
                    return ParallelStageOutcome(
                        succeeded=False,
                        paused=True,
                        failure_reason="Parallel execution paused cleanly at wave boundary.",
                        metrics=self._finalize_metrics(),
                        fallback_reasons=fallback_notes,
                    )

                stage_items = self.store.get_work_items(run.workflow_id, stage.stage_id)
                if all(wi.status == WorkItemStatus.SUCCEEDED for wi in stage_items):
                    break

                # If blocked/failed already happened on an item with no runnable left
                wave = DependencyAwareParallelScheduler.select_next_wave(
                    stage_items=stage_items,
                    wave_index=wave_idx,
                    policy=self.policy,
                    git_baseline=baseline,
                    workspace_root=project.workspace_root,
                    allow_studio_repo_root=self.allow_studio_repo_root,
                )
                if wave is None:
                    unresolved = [
                        wi.work_item_id
                        for wi in stage_items
                        if wi.status != WorkItemStatus.SUCCEEDED
                    ]
                    return ParallelStageOutcome(
                        succeeded=False,
                        failure_reason=(
                            f"No ready tasks remain; blocked items: {', '.join(unresolved)}."
                        ),
                        metrics=self._finalize_metrics(),
                        fallback_reasons=fallback_notes,
                    )

                fallback_notes.extend(wave.fallback_reasons)
                use_worktree_isolation = (
                    wave.parallel_mode
                    and self.policy.require_isolated_worktree
                    and baseline.is_git_repo
                    and baseline.is_clean
                    and baseline.baseline_commit is not None
                )
                wave_meta = {
                    "parallel_mode": wave.parallel_mode,
                    "execution_mode": "parallel" if use_worktree_isolation else "sequential",
                    "stage_attempt": stage_attempt,
                    "deferred_item_ids": list(wave.deferred_item_ids),
                }
                batch_id = f"batch-{wave_idx}-{uuid.uuid4().hex[:8]}"
                self.store.save_parallel_batch(
                    batch_id=batch_id,
                    workflow_id=run.workflow_id,
                    project_id=project.project_id,
                    stage_id=stage.stage_id,
                    wave_index=wave_idx,
                    work_item_ids=[wi.work_item_id for wi in wave.items],
                    dispatch_order=[wi.work_item_id for wi in wave.items],
                    status=BatchStatus.RUNNING.value,
                    peak_concurrency=0,
                    fallback_reason=(
                        "; ".join(wave.fallback_reasons) if wave.fallback_reasons else None
                    ),
                    started_at=utc_now(),
                    completed_at=None,
                    metadata=wave_meta,
                )
                self.events.emit(
                    workflow_id=run.workflow_id,
                    project_id=project.project_id,
                    stage_id=stage.stage_id,
                    event_type=EVENT_CONCURRENCY_BATCH_CREATED,
                    actor_type="concurrency_controller",
                    actor_id="concurrency_controller",
                    safe_metadata={
                        "batch_id": batch_id,
                        "wave_index": wave_idx,
                        "stage_attempt": stage_attempt,
                        "parallel_mode": wave.parallel_mode,
                        "execution_mode": wave_meta["execution_mode"],
                        "work_item_ids": [w.work_item_id for w in wave.items],
                        "fallback_reasons": wave.fallback_reasons,
                    },
                )

                # Initialize isolated mirror + integration tree on first parallel wave
                if use_worktree_isolation:
                    wt_t0 = time.monotonic()
                    if mirror_path is None:
                        initial_workspace_hashes = snapshot_workspace_text_hashes(
                            Path(project.workspace_root)
                        )
                        assert baseline.baseline_commit is not None
                        mirror_path = self.worktrees.ensure_managed_mirror(
                            project_id=project.project_id,
                            workflow_id=run.workflow_id,
                            source_workspace=project.workspace_root,
                            baseline_commit=baseline.baseline_commit,
                        )
                        integration_wt = self.worktrees.create_or_get_integration_worktree(
                            project_id=project.project_id,
                            workflow_id=run.workflow_id,
                            mirror_path=mirror_path,
                            base_commit=baseline.baseline_commit,
                        )
                        current_integration_commit = self.worktrees.get_worktree_head(
                            integration_wt.worktree_path,
                            project_id=project.project_id,
                            workflow_id=run.workflow_id,
                        ) or baseline.baseline_commit
                    self.metrics.parallel_batches_count += 1
                    self.metrics.worktree_setup_duration_ms += max(
                        0.0, (time.monotonic() - wt_t0) * 1000.0
                    )
                else:
                    self.metrics.sequential_fallback_tasks_count += len(wave.items)

                wave_outcome = await self._execute_wave(
                    batch_id=batch_id,
                    wave_index=wave_idx,
                    items=wave.items,
                    parallel_mode=use_worktree_isolation,
                    project=project,
                    run=run,
                    stage=stage,
                    stage_items=stage_items,
                    mirror_path=mirror_path,
                    integration_wt=integration_wt,
                    baseline_commit=current_integration_commit,
                    task_owners_by_path=task_owners_by_path,
                    completed_worktrees_to_clean=completed_worktrees_to_clean,
                    cancellation_event=cancellation_event,
                )

                if wave_outcome.cancelled or wave_outcome.paused or not wave_outcome.succeeded:
                    return wave_outcome

                if use_worktree_isolation and integration_wt is not None:
                    current_integration_commit = (
                        self.worktrees.get_worktree_head(
                            integration_wt.worktree_path,
                            project_id=project.project_id,
                            workflow_id=run.workflow_id,
                        )
                        or current_integration_commit
                    )

                wave_idx += 1

            # Apply finalized integrated diff cleanly to user project workspace via ChangeManager
            if (
                integration_wt is not None
                and baseline.baseline_commit is not None
                and current_integration_commit != baseline.baseline_commit
            ):
                plan_ver = int(run.metadata.get("engineering_plan_version", 1))
                try:
                    self.merger.apply_integrated_to_project_workspace(
                        project_id=project.project_id,
                        workflow_id=run.workflow_id,
                        stage_id=stage.stage_id,
                        project_workspace_root=project.workspace_root,
                        integration_worktree=integration_wt,
                        initial_baseline_commit=baseline.baseline_commit,
                        initial_workspace_hashes=initial_workspace_hashes,
                        engineering_plan_version=plan_ver,
                        task_owners_by_path=task_owners_by_path,
                    )
                except MergeConflictError as exc:
                    self.worktrees.mark_preserved_for_recovery(integration_wt)
                    return ParallelStageOutcome(
                        succeeded=False,
                        requires_human_attention=True,
                        attention_reason=str(exc),
                        failure_reason=str(exc),
                        metrics=self._finalize_metrics(),
                        fallback_reasons=fallback_notes,
                    )

            # Safe cleanup ONLY after integration + user-workspace apply succeeded cleanly
            for wt in completed_worktrees_to_clean:
                self.worktrees.remove_worktree(wt)
            if integration_wt is not None:
                self.worktrees.remove_worktree(integration_wt, force=True)

            return ParallelStageOutcome(
                succeeded=True,
                metrics=self._finalize_metrics(),
                fallback_reasons=fallback_notes,
            )
        finally:
            self.store.mark_worker_stopped(worker_pool_id)

    def _finalize_metrics(self) -> ConcurrencyMetrics:
        self.metrics.peak_concurrent_agents = self.resources.peak_agents
        self.metrics.peak_concurrent_developers = self.resources.peak_developers
        self.metrics.maximum_active_tasks_observed = max(
            self.metrics.maximum_active_tasks_observed,
            self.resources.peak_agents,
        )
        self.metrics.total_task_queue_time_ms = self.resources.total_queue_wait_ms
        self.metrics.sandbox_peak_utilization = self.resources.peak_sandboxes
        if self._active_workflow_id:
            conflicts = self.store.list_conflict_reports(self._active_workflow_id)
            self.metrics.ownership_conflicts_count = sum(
                1 for c in conflicts if "ownership" in str(c.get("conflict_type", ""))
            )
            self.metrics.integration_conflicts_count = max(
                self.metrics.integration_conflicts_count, len(conflicts)
            )
        return self.metrics.model_copy()

    async def _execute_wave(
        self,
        *,
        batch_id: str,
        wave_index: int,
        items: list[WorkItem],
        parallel_mode: bool,
        project: Project,
        run: WorkflowRun,
        stage: WorkflowStage,
        stage_items: list[WorkItem],
        mirror_path: Path | None,
        integration_wt: ManagedWorktree | None,
        baseline_commit: str | None,
        task_owners_by_path: dict[str, tuple[str, str, list[str]]],
        completed_worktrees_to_clean: list[ManagedWorktree],
        cancellation_event: asyncio.Event | None,
    ) -> ParallelStageOutcome:
        pool_size = min(len(items), self.policy.max_concurrent_developers) if parallel_mode else 1
        pool = BoundedExecutionPool(max_workers=max(1, pool_size))

        task_bundles: list[
            tuple[WorkItem, TaskChangesetBundle | None, DeveloperTaskOutcome | None]
        ] = []

        async def _run_one(
            item: WorkItem,
        ) -> tuple[
            WorkItem, TaskChangesetBundle | None, DeveloperTaskOutcome | None, LeaseStatus
        ]:
            # Idempotency check: never re-dispatch a work item already marked SUCCEEDED
            latest_items = {
                w.work_item_id: w
                for w in self.store.get_work_items(run.workflow_id, stage.stage_id)
            }
            cur_item = latest_items.get(item.work_item_id)
            if cur_item is not None and cur_item.status == WorkItemStatus.SUCCEEDED:
                raise ConcurrencyError(
                    f"Duplicate dispatch blocked: work item '{item.work_item_id}' is already SUCCEEDED.",
                    workflow_id=run.workflow_id,
                    safe_detail="duplicate_completed_work_item",
                )

            exec_id = f"exec-{uuid.uuid4().hex[:12]}"
            worker_id = f"worker-{item.work_item_id}-{uuid.uuid4().hex[:6]}"
            is_dev = item.assigned_agent_id == DEVELOPER_AGENT_ID
            claim: FileOwnershipClaim | None = None
            worktree: ManagedWorktree | None = None
            hb: WorkerHeartbeatRunner | None = None
            lease = self.leases.acquire_lease(
                item=item,
                project_id=project.project_id,
                worker_id=worker_id,
                execution_id=exec_id,
            )

            final_lease_status = LeaseStatus.RELEASED
            was_cancelled_or_failed: str | None = None
            t_task = time.monotonic()
            try:
                async with self.resources.reserve_execution_slot(
                    workflow_id=run.workflow_id,
                    project_id=project.project_id,
                    work_item_id=item.work_item_id,
                    execution_id=exec_id,
                    is_developer=is_dev,
                    stage_id=stage.stage_id,
                ):
                    if parallel_mode:
                        targets = extract_task_target_paths(item)
                        claim = self.ownership.acquire_claim(
                            project_id=project.project_id,
                            workflow_id=run.workflow_id,
                            work_item_id=item.work_item_id,
                            execution_id=exec_id,
                            worker_id=worker_id,
                            workspace_root=project.workspace_root,
                            relative_paths=targets,
                            fencing_token=lease.lease_generation,
                            claim_mode=ClaimMode.WRITE,
                            allow_studio_repo_root=self.allow_studio_repo_root,
                            stage_id=stage.stage_id,
                        )
                        assert mirror_path is not None and baseline_commit is not None
                        worktree = self.worktrees.create_task_worktree(
                            project_id=project.project_id,
                            workflow_id=run.workflow_id,
                            work_item_id=item.work_item_id,
                            execution_id=exec_id,
                            batch_id=batch_id,
                            mirror_path=mirror_path,
                            base_commit=baseline_commit,
                        )
                        self.worktrees.verify_worktree_identity(worktree)

                    exec_mode = "parallel" if parallel_mode else "sequential"
                    hb = WorkerHeartbeatRunner(
                        lease=lease,
                        lease_manager=self.leases,
                        event_bus=self.events,
                        interval_seconds=self.policy.heartbeat_interval_seconds,
                        stage_id=stage.stage_id,
                        execution_mode=exec_mode,
                    )
                    hb.start()
                    self.events.emit(
                        workflow_id=run.workflow_id,
                        project_id=project.project_id,
                        stage_id=stage.stage_id,
                        work_item_id=item.work_item_id,
                        event_type=(
                            EVENT_PARALLEL_WORKER_STARTED
                            if parallel_mode
                            else EVENT_SEQUENTIAL_WORKER_STARTED
                        ),
                        actor_type="worker",
                        actor_id=worker_id,
                        safe_metadata={
                            "batch_id": batch_id,
                            "execution_id": exec_id,
                            "execution_mode": exec_mode,
                            "lease_id": lease.lease_id,
                            "worktree_id": worktree.worktree_id if worktree else None,
                        },
                    )

                    ws_policy: WorkspacePolicy | None = None
                    if worktree is not None:
                        ws_policy = WorkspacePolicy(
                            authorized_project_root=worktree.worktree_path,
                            allowed_task_target_files=tuple(extract_task_target_paths(item)),
                            allow_self_studio_workspace=False,
                        )

                    # Run Developer task strictly in isolated worktree or fallback workspace
                    dev_outcome = await self.developer_manager.execute_task(
                        project=project,
                        run=run,
                        stage=stage,
                        item=item,
                        stage_items=stage_items,
                        workspace_policy=ws_policy,
                        execution_workspace_root=worktree.worktree_path if worktree else None,
                        lease_id=lease.lease_id,
                        lease_generation=lease.lease_generation,
                        lease_manager=self.leases,
                        ownership_claim=claim,
                        ownership_manager=self.ownership if claim is not None else None,
                        resource_manager=self.resources,
                        execution_id_override=exec_id,
                        cancellation_event=cancellation_event,
                    )

                    # Verify fencing & heartbeat integrity before accepting result
                    self.leases.require_valid_fencing(lease)
                    if hb.lease_lost:
                        raise LeaseConflictError(
                            f"Worker '{worker_id}' lost lease during execution.",
                            lease_id=lease.lease_id,
                            expected_generation=lease.lease_generation,
                        )

                    elapsed_ms = max(0.0, (time.monotonic() - t_task) * 1000.0)
                    self.metrics.task_execution_durations_ms[item.work_item_id] = elapsed_ms

                    if dev_outcome.report.status == ExecutionOutcomeStatus.SUCCEEDED:
                        self.events.emit(
                            workflow_id=run.workflow_id,
                            project_id=project.project_id,
                            stage_id=stage.stage_id,
                            work_item_id=item.work_item_id,
                            event_type=(
                                EVENT_PARALLEL_WORKER_COMPLETED
                                if parallel_mode
                                else EVENT_SEQUENTIAL_WORKER_COMPLETED
                            ),
                            actor_type="worker",
                            actor_id=worker_id,
                            safe_metadata={
                                "execution_id": exec_id,
                                "execution_mode": exec_mode,
                                "duration_ms": elapsed_ms,
                            },
                        )
                        task_id_str = str(item.input_payload.get("task_id", item.work_item_id))
                        plan_ver = int(item.input_payload.get("engineering_plan_version", 1))
                        changed_list = sorted(
                            {*dev_outcome.report.changed_files, *dev_outcome.report.created_files}
                        )
                        bundle = TaskChangesetBundle(
                            work_item_id=item.work_item_id,
                            task_id=task_id_str,
                            execution_id=exec_id,
                            baseline_commit=baseline_commit or "",
                            engineering_plan_version=plan_ver,
                            changeset=dev_outcome.changeset,
                            worktree=worktree,
                            claim=claim,
                            actual_modified_paths=changed_list,
                        )
                        return item, bundle, dev_outcome, LeaseStatus.RELEASED

                    self.events.emit(
                        workflow_id=run.workflow_id,
                        project_id=project.project_id,
                        stage_id=stage.stage_id,
                        work_item_id=item.work_item_id,
                        event_type=(
                            EVENT_PARALLEL_WORKER_FAILED
                            if parallel_mode
                            else EVENT_SEQUENTIAL_WORKER_FAILED
                        ),
                        actor_type="worker",
                        actor_id=worker_id,
                        safe_metadata={
                            "execution_id": exec_id,
                            "execution_mode": exec_mode,
                            "status": dev_outcome.report.status.value,
                        },
                    )
                    if worktree is not None:
                        self.worktrees.mark_preserved_for_recovery(worktree)
                    return item, None, dev_outcome, LeaseStatus.RELEASED
            except asyncio.CancelledError:
                final_lease_status = LeaseStatus.REVOKED
                was_cancelled_or_failed = "cancelled"
                if worktree is not None:
                    self.worktrees.mark_preserved_for_recovery(worktree)
                self.events.emit(
                    workflow_id=run.workflow_id,
                    project_id=project.project_id,
                    stage_id=stage.stage_id,
                    work_item_id=item.work_item_id,
                    event_type=(
                        EVENT_PARALLEL_WORKER_CANCELLED
                        if parallel_mode
                        else EVENT_SEQUENTIAL_WORKER_CANCELLED
                    ),
                    actor_type="worker",
                    actor_id=worker_id,
                    safe_metadata={"execution_id": exec_id, "execution_mode": exec_mode},
                )
                raise
            except Exception:
                was_cancelled_or_failed = "failed"
                raise
            finally:
                if hb is not None:
                    await hb.stop()
                if claim is not None:
                    self.ownership.release_claim(claim, stage_id=stage.stage_id)
                self.leases.release_lease(lease, final_status=final_lease_status)
                if was_cancelled_or_failed is not None:
                    existing_ex = next(
                        (
                            row
                            for row in self.store.get_agent_executions(run.workflow_id)
                            if row.get("execution_id") == exec_id
                        ),
                        None,
                    )
                    if existing_ex is not None and existing_ex.get("status") == "running":
                        self.store.record_agent_execution(
                            execution_id=exec_id,
                            workflow_id=run.workflow_id,
                            stage_id=stage.stage_id,
                            work_item_id=item.work_item_id,
                            agent_id=item.assigned_agent_id,
                            status=was_cancelled_or_failed,
                            started_at=lease.acquired_at,
                            completed_at=utc_now(),
                            error_category=was_cancelled_or_failed,
                            output_preview=f"Worker {was_cancelled_or_failed} before agent completion.",
                        )

        raw_results = await pool.run_batch(
            [functools.partial(_run_one, wi) for wi in items],
            timeout_seconds=self.policy.task_completion_timeout_seconds,
        )
        self.metrics.maximum_active_tasks_observed = max(
            self.metrics.maximum_active_tasks_observed,
            pool.peak_observed,
        )

        mode_label = "parallel" if parallel_mode else "sequential"

        # Inspect worker outcomes in deterministic order
        cancelled_any = False
        first_failure: str | None = None
        attention_outcome: ParallelStageOutcome | None = None

        for wi, res in zip(items, raw_results, strict=True):
            if isinstance(res, asyncio.CancelledError):
                cancelled_any = True
                wi.status = WorkItemStatus.CANCELLED
                self.store.save_work_item(wi)
                continue
            if isinstance(res, BaseException):
                if isinstance(res, ConcurrencyError):
                    self.metrics.ownership_conflicts_count += 1
                wi.status = WorkItemStatus.FAILED
                self.store.save_work_item(wi)
                if first_failure is None:
                    if isinstance(res, TimeoutError):
                        first_failure = (
                            f"Worker timed out after {self.policy.task_completion_timeout_seconds:g}s "
                            f"during {mode_label} execution of '{wi.title}'."
                        )
                    else:
                        first_failure = str(res) or f"{type(res).__name__} during {mode_label} execution."
                continue

            item_done, bundle, dev_out, _ = res
            if dev_out is not None and dev_out.report.status == ExecutionOutcomeStatus.CANCELLED:
                cancelled_any = True
                item_done.status = WorkItemStatus.CANCELLED
                self.store.save_work_item(item_done)
            elif dev_out is not None and dev_out.requires_human_attention:
                item_done.status = WorkItemStatus.PENDING
                self.store.save_work_item(item_done)
                if attention_outcome is None:
                    attention_outcome = ParallelStageOutcome(
                        succeeded=False,
                        requires_human_attention=True,
                        attention_reason=dev_out.attention_reason or "human intervention required",
                        attention_artifact_id=(
                            dev_out.report_artifact.artifact_id if dev_out.report_artifact else None
                        ),
                        attention_artifact_version=(
                            dev_out.report_artifact.version if dev_out.report_artifact else None
                        ),
                        execution_mode=mode_label,
                        metrics=self._finalize_metrics(),
                    )
            elif bundle is not None:
                task_bundles.append((item_done, bundle, dev_out))
            else:
                item_done.status = WorkItemStatus.FAILED
                self.store.save_work_item(item_done)
                if first_failure is None and dev_out is not None:
                    first_failure = (
                        dev_out.report.failure_details[0]
                        if dev_out.report.failure_details
                        else dev_out.report.status.value
                    )

        if cancelled_any:
            self.store.save_parallel_batch(
                batch_id=batch_id,
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                wave_index=wave_index,
                work_item_ids=[wi.work_item_id for wi in items],
                dispatch_order=[wi.work_item_id for wi in items],
                status=BatchStatus.FAILED.value,
                peak_concurrency=pool.peak_observed,
                fallback_reason="cancelled",
                started_at=utc_now(),
                completed_at=utc_now(),
            )
            return ParallelStageOutcome(
                succeeded=False,
                cancelled=True,
                failure_reason=(
                    "Parallel execution cancelled."
                    if parallel_mode
                    else "Sequential execution cancelled."
                ),
                execution_mode=mode_label,
                metrics=self._finalize_metrics(),
            )

        if attention_outcome is not None:
            self.store.save_parallel_batch(
                batch_id=batch_id,
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                wave_index=wave_index,
                work_item_ids=[wi.work_item_id for wi in items],
                dispatch_order=[wi.work_item_id for wi in items],
                status=BatchStatus.BLOCKED.value,
                peak_concurrency=pool.peak_observed,
                fallback_reason=attention_outcome.attention_reason,
                started_at=utc_now(),
                completed_at=utc_now(),
            )
            return attention_outcome

        if first_failure is not None:
            all_stage = self.store.get_work_items(run.workflow_id, stage.stage_id)
            for b_wi in TaskDependencyResolver.propagate_failures(all_stage):
                self.store.save_work_item(b_wi)
            self.store.save_parallel_batch(
                batch_id=batch_id,
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                wave_index=wave_index,
                work_item_ids=[wi.work_item_id for wi in items],
                dispatch_order=[wi.work_item_id for wi in items],
                status=BatchStatus.FAILED.value,
                peak_concurrency=pool.peak_observed,
                fallback_reason=first_failure,
                started_at=utc_now(),
                completed_at=utc_now(),
            )
            return ParallelStageOutcome(
                succeeded=False,
                failure_reason=first_failure,
                execution_mode=mode_label,
                metrics=self._finalize_metrics(),
            )

        # Integrate completed parallel worktrees deterministically before unlocking next wave
        if parallel_mode and integration_wt is not None and baseline_commit is not None:
            bundles_only = [b for _, b, _ in task_bundles if b is not None]
            # Collect unique validation commands from batch work items for integrated check
            val_cmds: list[StructuredCommandRequest] = []
            seen_cmds: set[tuple[str, tuple[str, ...]]] = set()
            for wi, b, _ in task_bundles:
                raw_cmds = wi.input_payload.get("validation_commands", [])
                if isinstance(raw_cmds, list):
                    for rc in raw_cmds:
                        req = StructuredCommandRequest.model_validate(rc)
                        ckey = (req.executable, tuple(req.arguments))
                        if ckey not in seen_cmds:
                            seen_cmds.add(ckey)
                            val_cmds.append(req)
                if b is not None:
                    req_ids = [str(r) for r in wi.input_payload.get("related_requirement_ids", [])]
                    for p in b.actual_modified_paths:
                        task_owners_by_path[p] = (b.task_id, wi.work_item_id, req_ids)

            int_outcome = await self.merger.integrate_batch(
                batch_id=batch_id,
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                integration_worktree=integration_wt,
                expected_baseline_commit=baseline_commit,
                expected_plan_version=int(run.metadata.get("engineering_plan_version", 1)),
                bundles=bundles_only,
                validation_commands=val_cmds,
            )
            self.metrics.integration_duration_ms += int_outcome.duration_ms
            if not int_outcome.succeeded:
                if int_outcome.conflict_report is not None:
                    self.metrics.integration_conflicts_count += len(
                        int_outcome.conflict_report.findings
                    )
                self.store.save_parallel_batch(
                    batch_id=batch_id,
                    workflow_id=run.workflow_id,
                    project_id=project.project_id,
                    stage_id=stage.stage_id,
                    wave_index=wave_index,
                    work_item_ids=[wi.work_item_id for wi in items],
                    dispatch_order=[wi.work_item_id for wi in items],
                    status=BatchStatus.BLOCKED.value,
                    peak_concurrency=pool.peak_observed,
                    fallback_reason=int_outcome.error_message,
                    started_at=utc_now(),
                    completed_at=utc_now(),
                )
                return ParallelStageOutcome(
                    succeeded=False,
                    requires_human_attention=bool(
                        int_outcome.conflict_report
                        and int_outcome.conflict_report.requires_human_intervention
                    ),
                    attention_reason=int_outcome.error_message,
                    failure_reason=int_outcome.error_message,
                    execution_mode=mode_label,
                    metrics=self._finalize_metrics(),
                )

            for _, b, _ in task_bundles:
                if b is not None and b.worktree is not None:
                    completed_worktrees_to_clean.append(b.worktree)

        # Mark wave work items SUCCEEDED only after wave integration verified!
        for done_wi, _, _ in task_bundles:
            done_wi.status = WorkItemStatus.SUCCEEDED
            done_wi.completed_at = utc_now()
            self.store.save_work_item(done_wi)

        self.store.save_parallel_batch(
            batch_id=batch_id,
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            wave_index=wave_index,
            work_item_ids=[wi.work_item_id for wi in items],
            dispatch_order=[wi.work_item_id for wi in items],
            status=BatchStatus.COMPLETED.value,
            peak_concurrency=pool.peak_observed,
            fallback_reason=None,
            started_at=utc_now(),
            completed_at=utc_now(),
        )
        return ParallelStageOutcome(
            succeeded=True,
            execution_mode=mode_label,
            metrics=self._finalize_metrics(),
        )


__all__ = ["ConcurrencyController", "ParallelStageOutcome"]
