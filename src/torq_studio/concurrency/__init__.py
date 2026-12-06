"""TORQ STUDIO Phase 8 — Controlled Multi-Agent Parallelism Subsystem."""

from __future__ import annotations

from typing import TYPE_CHECKING

from torq_studio.concurrency.contracts import (
    CONCURRENCY_CONTRACT_VERSION,
    HARD_MAX_CONCURRENT_DEVELOPERS,
    BatchStatus,
    ClaimMode,
    ClaimStatus,
    ConcurrencyMetrics,
    ConcurrencyPolicy,
    ConcurrencySnapshot,
    ExecutionLease,
    LeaseStatus,
    ParallelBatchRecord,
    ResourceReservationRecord,
    WorkerHeartbeat,
    WorkerInstanceRecord,
    WorktreeStatus,
)
from torq_studio.concurrency.execution_pool import BoundedExecutionPool
from torq_studio.concurrency.heartbeat import WorkerHeartbeatRunner
from torq_studio.concurrency.lease_manager import ExecutionLeaseManager
from torq_studio.concurrency.policy import evaluate_parallel_eligibility, policy_from_settings
from torq_studio.concurrency.resource_manager import ResourceManager
from torq_studio.concurrency.scheduler import (
    DependencyAwareParallelScheduler,
    ScheduledWave,
    extract_task_target_paths,
)

if TYPE_CHECKING:
    from torq_studio.concurrency.controller import ConcurrencyController, ParallelStageOutcome
    from torq_studio.concurrency.recovery import (
        ConcurrencyRecoveryReport,
        ConcurrencyRecoveryService,
    )

__all__ = [
    "CONCURRENCY_CONTRACT_VERSION",
    "HARD_MAX_CONCURRENT_DEVELOPERS",
    "BatchStatus",
    "BoundedExecutionPool",
    "ClaimMode",
    "ClaimStatus",
    "ConcurrencyController",
    "ConcurrencyMetrics",
    "ConcurrencyPolicy",
    "ConcurrencyRecoveryReport",
    "ConcurrencyRecoveryService",
    "ConcurrencySnapshot",
    "DependencyAwareParallelScheduler",
    "ExecutionLease",
    "ExecutionLeaseManager",
    "LeaseStatus",
    "ParallelBatchRecord",
    "ParallelStageOutcome",
    "ResourceManager",
    "ResourceReservationRecord",
    "ScheduledWave",
    "WorkerHeartbeat",
    "WorkerHeartbeatRunner",
    "WorkerInstanceRecord",
    "WorktreeStatus",
    "evaluate_parallel_eligibility",
    "extract_task_target_paths",
    "policy_from_settings",
]


def __getattr__(name: str) -> object:
    if name in {"ConcurrencyController", "ParallelStageOutcome"}:
        from torq_studio.concurrency import controller

        return getattr(controller, name)
    if name in {"ConcurrencyRecoveryReport", "ConcurrencyRecoveryService"}:
        from torq_studio.concurrency import recovery

        return getattr(recovery, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
