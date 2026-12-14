"""Validated Phase 8 concurrency, lease, batch, resource, and telemetry contracts."""

from __future__ import annotations

import enum
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

if TYPE_CHECKING:
    from torq_studio.config import StudioSettings

CONCURRENCY_CONTRACT_VERSION = "1.0.0"
HARD_MAX_CONCURRENT_DEVELOPERS = 4


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class LeaseStatus(enum.StrEnum):
    """Lifecycle states of a durable execution lease."""

    ACTIVE = "active"
    RELEASED = "released"
    EXPIRED = "expired"
    REVOKED = "revoked"
    RECOVERY_REQUIRED = "recovery_required"


class BatchStatus(enum.StrEnum):
    """Lifecycle states of a dependency-wave execution batch."""

    PENDING = "pending"
    RUNNING = "running"
    INTEGRATING = "integrating"
    COMPLETED = "completed"
    BLOCKED = "blocked"
    FAILED = "failed"
    RECOVERY_REQUIRED = "recovery_required"


class ClaimMode(enum.StrEnum):
    """Supported workspace file ownership modes."""

    READ = "READ"
    WRITE = "WRITE"


class ClaimStatus(enum.StrEnum):
    """Lifecycle states of a persisted file ownership claim."""

    ACTIVE = "active"
    RELEASED = "released"
    EXPIRED = "expired"
    REVOKED = "revoked"


class WorktreeStatus(enum.StrEnum):
    """Lifecycle states of an isolated managed Git worktree."""

    ACTIVE = "active"
    COMPLETED = "completed"
    PRESERVED_FOR_RECOVERY = "preserved_for_recovery"
    CLEANED = "cleaned"
    CLEANUP_FAILED = "cleanup_failed"


class ConcurrencyPolicy(BaseModel):
    """Validated Phase 8 policy bounding global, workflow, project, and developer parallelism."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    max_concurrent_agents: int = Field(default=4, ge=1, le=8)
    max_concurrent_developers: int = Field(default=2, ge=1, le=HARD_MAX_CONCURRENT_DEVELOPERS)
    max_concurrent_per_workflow: int = Field(default=2, ge=1, le=4)
    max_concurrent_per_project: int = Field(default=2, ge=1, le=4)
    max_concurrent_model_requests: int = Field(default=2, ge=1, le=8)
    max_concurrent_sandboxes: int = Field(default=2, ge=1, le=4)
    provider_concurrency_limits: dict[str, int] = Field(
        default_factory=lambda: {"gemini": 2, "groq": 2, "ollama": 1}
    )
    max_queued_tasks: int = Field(default=50, ge=1, le=500)
    lease_ttl_seconds: float = Field(default=120.0, ge=2.0, le=3600.0)
    heartbeat_interval_seconds: float = Field(default=15.0, ge=0.05, le=600.0)
    task_start_timeout_seconds: float = Field(default=30.0, ge=0.5, le=600.0)
    task_completion_timeout_seconds: float = Field(default=1200.0, ge=1.0, le=7200.0)
    max_parallel_batches: int = Field(default=20, ge=1, le=100)
    allow_sequential_fallback: bool = True
    require_file_ownership: bool = True
    require_isolated_worktree: bool = True

    @model_validator(mode="after")
    def validate_policy_invariants(self) -> ConcurrencyPolicy:
        if self.max_concurrent_per_workflow > self.max_concurrent_agents:
            raise ValueError(
                "max_concurrent_per_workflow cannot exceed max_concurrent_agents."
            )
        if self.max_concurrent_per_project > self.max_concurrent_agents:
            raise ValueError(
                "max_concurrent_per_project cannot exceed max_concurrent_agents."
            )
        if self.max_concurrent_developers > self.max_concurrent_agents:
            raise ValueError(
                "max_concurrent_developers cannot exceed max_concurrent_agents."
            )
        if self.heartbeat_interval_seconds >= (self.lease_ttl_seconds / 2.0):
            raise ValueError(
                "heartbeat_interval_seconds must be strictly less than half of lease_ttl_seconds."
            )
        for prov, cap in self.provider_concurrency_limits.items():
            if cap < 1 or cap > 8:
                raise ValueError(
                    f"Provider concurrency limit for '{prov}' must be between 1 and 8, got {cap}."
                )
        return self

    def clamp_to_settings(self, settings: StudioSettings) -> ConcurrencyPolicy:
        """Enforce that global ``StudioSettings`` caps always override narrower requests."""
        eff_enabled = bool(self.enabled and settings.concurrency_enabled)
        eff_agents = min(self.max_concurrent_agents, settings.max_concurrent_agents)
        eff_devs = min(
            self.max_concurrent_developers,
            settings.max_concurrent_developers,
            eff_agents,
            HARD_MAX_CONCURRENT_DEVELOPERS,
        )
        eff_wf = min(
            self.max_concurrent_per_workflow, settings.max_concurrent_per_workflow, eff_agents
        )
        eff_proj = min(
            self.max_concurrent_per_project, settings.max_concurrent_per_project, eff_agents
        )
        eff_model = min(self.max_concurrent_model_requests, settings.max_concurrent_model_requests)
        eff_sbx = min(self.max_concurrent_sandboxes, settings.max_concurrent_sandboxes)
        return self.model_copy(
            update={
                "enabled": eff_enabled,
                "max_concurrent_agents": max(1, eff_agents),
                "max_concurrent_developers": max(1, eff_devs),
                "max_concurrent_per_workflow": max(1, eff_wf),
                "max_concurrent_per_project": max(1, eff_proj),
                "max_concurrent_model_requests": max(1, eff_model),
                "max_concurrent_sandboxes": max(1, eff_sbx),
            }
        )


class ExecutionLease(BaseModel):
    """Persisted atomic task execution lease with monotonic fencing generation."""

    model_config = ConfigDict(extra="forbid")

    lease_id: str = Field(default_factory=lambda: f"lease-{uuid.uuid4().hex[:12]}")
    workflow_id: str
    project_id: str
    work_item_id: str
    execution_id: str
    worker_id: str
    lease_generation: int = Field(default=1, ge=1)
    acquired_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime
    last_heartbeat_at: datetime = Field(default_factory=utc_now)
    status: LeaseStatus = LeaseStatus.ACTIVE
    idempotency_key: str | None = None


class WorkerHeartbeat(BaseModel):
    """Real worker lease-renewal heartbeat record."""

    model_config = ConfigDict(extra="forbid")

    heartbeat_id: str = Field(default_factory=lambda: f"hb-{uuid.uuid4().hex[:12]}")
    lease_id: str
    worker_id: str
    execution_id: str
    lease_generation: int = Field(ge=1)
    recorded_at: datetime = Field(default_factory=utc_now)
    metadata: dict[str, Any] = Field(default_factory=dict)


class WorkerInstanceRecord(BaseModel):
    """Persisted identity for an execution worker pool instance."""

    model_config = ConfigDict(extra="forbid")

    worker_id: str
    process_pid: int = Field(ge=1)
    host: str = "localhost"
    status: str = "active"
    started_at: datetime = Field(default_factory=utc_now)
    last_seen_at: datetime = Field(default_factory=utc_now)
    stopped_at: datetime | None = None


class ParallelBatchRecord(BaseModel):
    """Persisted dependency-wave batch execution and outcome summary."""

    model_config = ConfigDict(extra="forbid")

    batch_id: str = Field(default_factory=lambda: f"batch-{uuid.uuid4().hex[:10]}")
    workflow_id: str
    project_id: str
    stage_id: str
    wave_index: int = Field(ge=0)
    work_item_ids: list[str] = Field(min_length=1)
    dispatch_order: list[str] = Field(min_length=1)
    status: BatchStatus = BatchStatus.PENDING
    peak_concurrency: int = Field(default=0, ge=0)
    fallback_reason: str | None = None
    started_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ResourceReservationRecord(BaseModel):
    """Persisted resource capacity reservation audit entry."""

    model_config = ConfigDict(extra="forbid")

    reservation_id: str = Field(default_factory=lambda: f"res-{uuid.uuid4().hex[:10]}")
    workflow_id: str
    project_id: str
    work_item_id: str | None = None
    execution_id: str
    resource_type: str
    resource_key: str
    units: int = Field(default=1, ge=1)
    status: str = "active"
    acquired_at: datetime = Field(default_factory=utc_now)
    released_at: datetime | None = None


class ConcurrencyMetrics(BaseModel):
    """Real observed concurrency & overhead telemetry (never fabricated from config)."""

    model_config = ConfigDict(extra="forbid")

    contract_version: str = CONCURRENCY_CONTRACT_VERSION
    peak_concurrent_agents: int = Field(default=0, ge=0)
    peak_concurrent_developers: int = Field(default=0, ge=0)
    maximum_active_tasks_observed: int = Field(default=0, ge=0)
    parallel_batches_count: int = Field(default=0, ge=0)
    sequential_fallback_tasks_count: int = Field(default=0, ge=0)
    ownership_conflicts_count: int = Field(default=0, ge=0)
    integration_conflicts_count: int = Field(default=0, ge=0)
    stale_leases_count: int = Field(default=0, ge=0)
    recovered_tasks_count: int = Field(default=0, ge=0)
    total_task_queue_time_ms: float = Field(default=0.0, ge=0.0)
    task_execution_durations_ms: dict[str, float] = Field(default_factory=dict)
    worktree_setup_duration_ms: float = Field(default=0.0, ge=0.0)
    integration_duration_ms: float = Field(default=0.0, ge=0.0)
    sandbox_peak_utilization: int = Field(default=0, ge=0)


class ConcurrencySnapshot(BaseModel):
    """Live non-speculative view of active slots, leases, claims, and integration state."""

    model_config = ConfigDict(extra="forbid")

    policy: ConcurrencyPolicy
    active_task_count: int = 0
    active_developer_count: int = 0
    available_agent_slots: int = 0
    available_developer_slots: int = 0
    available_sandbox_slots: int = 0
    queued_work_item_ids: list[str] = Field(default_factory=list)
    executing_work_item_ids: list[str] = Field(default_factory=list)
    active_leases: list[dict[str, Any]] = Field(default_factory=list)
    active_claims: list[dict[str, Any]] = Field(default_factory=list)
    latest_batch_status: str | None = None
    integration_status: str | None = None
    conflict_alerts: list[str] = Field(default_factory=list)
    metrics: ConcurrencyMetrics = Field(default_factory=ConcurrencyMetrics)


__all__ = [
    "CONCURRENCY_CONTRACT_VERSION",
    "HARD_MAX_CONCURRENT_DEVELOPERS",
    "BatchStatus",
    "ClaimMode",
    "ClaimStatus",
    "ConcurrencyMetrics",
    "ConcurrencyPolicy",
    "ConcurrencySnapshot",
    "ExecutionLease",
    "LeaseStatus",
    "ParallelBatchRecord",
    "ResourceReservationRecord",
    "WorkerHeartbeat",
    "WorkerInstanceRecord",
    "WorktreeStatus",
]
