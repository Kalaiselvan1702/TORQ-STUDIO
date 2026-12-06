"""Deterministic factory orchestration engine for TORQ STUDIO."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from torq_studio.orchestration.approval_manager import ApprovalManager
    from torq_studio.orchestration.dependency_resolver import TaskDependencyResolver
    from torq_studio.orchestration.events import (
        EVENT_AGENT_COMPLETED,
        EVENT_AGENT_DISPATCHED,
        EVENT_AGENT_FAILED,
        EVENT_APPROVAL_APPROVED,
        EVENT_APPROVAL_CHANGES_REQUESTED,
        EVENT_APPROVAL_CREATED,
        EVENT_APPROVAL_REJECTED,
        EVENT_ARTIFACT_CREATED,
        EVENT_STAGE_BLOCKED,
        EVENT_STAGE_COMPLETED,
        EVENT_STAGE_FAILED,
        EVENT_STAGE_STARTED,
        EVENT_WORK_ITEM_COMPLETED,
        EVENT_WORK_ITEM_FAILED,
        EVENT_WORK_ITEM_READY,
        EVENT_WORK_ITEM_STARTED,
        EVENT_WORKFLOW_CANCELLED,
        EVENT_WORKFLOW_COMPLETED,
        EVENT_WORKFLOW_CREATED,
        EVENT_WORKFLOW_FAILED,
        EVENT_WORKFLOW_PAUSED,
        EVENT_WORKFLOW_RECOVERY_REQUIRED,
        EVENT_WORKFLOW_RESUMED,
        EVENT_WORKFLOW_STARTED,
        WorkflowEventBus,
    )
    from torq_studio.orchestration.models import (
        ApprovalRequest,
        ApprovalStatus,
        ApprovalType,
        Project,
        ProjectStatus,
        StageDefinition,
        StageStatus,
        WorkflowDefinition,
        WorkflowEvent,
        WorkflowRun,
        WorkflowStage,
        WorkflowStatus,
        WorkItem,
        WorkItemStatus,
    )
    from torq_studio.orchestration.orchestrator import FactoryOrchestrator
    from torq_studio.orchestration.recovery import RecoveryManager, WorkflowRecoveryReport
    from torq_studio.orchestration.scheduler import AgentScheduler
    from torq_studio.orchestration.state_machine import (
        TERMINAL_WORKFLOW_STATES,
        StateTransitionRecord,
        WorkflowStateMachine,
    )
    from torq_studio.orchestration.workflow_engine import WorkflowEngine

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "ApprovalManager": ("torq_studio.orchestration.approval_manager", "ApprovalManager"),
    "TaskDependencyResolver": (
        "torq_studio.orchestration.dependency_resolver",
        "TaskDependencyResolver",
    ),
    "FactoryOrchestrator": ("torq_studio.orchestration.orchestrator", "FactoryOrchestrator"),
    "RecoveryManager": ("torq_studio.orchestration.recovery", "RecoveryManager"),
    "WorkflowRecoveryReport": ("torq_studio.orchestration.recovery", "WorkflowRecoveryReport"),
    "AgentScheduler": ("torq_studio.orchestration.scheduler", "AgentScheduler"),
    "WorkflowEngine": ("torq_studio.orchestration.workflow_engine", "WorkflowEngine"),
    "TERMINAL_WORKFLOW_STATES": (
        "torq_studio.orchestration.state_machine",
        "TERMINAL_WORKFLOW_STATES",
    ),
    "StateTransitionRecord": (
        "torq_studio.orchestration.state_machine",
        "StateTransitionRecord",
    ),
    "WorkflowStateMachine": (
        "torq_studio.orchestration.state_machine",
        "WorkflowStateMachine",
    ),
    "WorkflowEventBus": ("torq_studio.orchestration.events", "WorkflowEventBus"),
    **{
        sym: ("torq_studio.orchestration.events", sym)
        for sym in (
            "EVENT_AGENT_COMPLETED",
            "EVENT_AGENT_DISPATCHED",
            "EVENT_AGENT_FAILED",
            "EVENT_APPROVAL_APPROVED",
            "EVENT_APPROVAL_CHANGES_REQUESTED",
            "EVENT_APPROVAL_CREATED",
            "EVENT_APPROVAL_REJECTED",
            "EVENT_ARTIFACT_CREATED",
            "EVENT_STAGE_BLOCKED",
            "EVENT_STAGE_COMPLETED",
            "EVENT_STAGE_FAILED",
            "EVENT_STAGE_STARTED",
            "EVENT_WORK_ITEM_COMPLETED",
            "EVENT_WORK_ITEM_FAILED",
            "EVENT_WORK_ITEM_READY",
            "EVENT_WORK_ITEM_STARTED",
            "EVENT_WORKFLOW_CANCELLED",
            "EVENT_WORKFLOW_COMPLETED",
            "EVENT_WORKFLOW_CREATED",
            "EVENT_WORKFLOW_FAILED",
            "EVENT_WORKFLOW_PAUSED",
            "EVENT_WORKFLOW_RECOVERY_REQUIRED",
            "EVENT_WORKFLOW_RESUMED",
            "EVENT_WORKFLOW_STARTED",
        )
    },
    **{
        sym: ("torq_studio.orchestration.models", sym)
        for sym in (
            "ApprovalRequest",
            "ApprovalStatus",
            "ApprovalType",
            "Project",
            "ProjectStatus",
            "StageDefinition",
            "StageStatus",
            "WorkflowDefinition",
            "WorkflowEvent",
            "WorkflowRun",
            "WorkflowStage",
            "WorkflowStatus",
            "WorkItem",
            "WorkItemStatus",
        )
    },
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod = import_module(target[0])
    value = getattr(mod, target[1])
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted([*globals(), *__all__])

__all__ = [
    "EVENT_AGENT_COMPLETED",
    "EVENT_AGENT_DISPATCHED",
    "EVENT_AGENT_FAILED",
    "EVENT_APPROVAL_APPROVED",
    "EVENT_APPROVAL_CHANGES_REQUESTED",
    "EVENT_APPROVAL_CREATED",
    "EVENT_APPROVAL_REJECTED",
    "EVENT_ARTIFACT_CREATED",
    "EVENT_STAGE_BLOCKED",
    "EVENT_STAGE_COMPLETED",
    "EVENT_STAGE_FAILED",
    "EVENT_STAGE_STARTED",
    "EVENT_WORKFLOW_CANCELLED",
    "EVENT_WORKFLOW_COMPLETED",
    "EVENT_WORKFLOW_CREATED",
    "EVENT_WORKFLOW_FAILED",
    "EVENT_WORKFLOW_PAUSED",
    "EVENT_WORKFLOW_RECOVERY_REQUIRED",
    "EVENT_WORKFLOW_RESUMED",
    "EVENT_WORKFLOW_STARTED",
    "EVENT_WORK_ITEM_COMPLETED",
    "EVENT_WORK_ITEM_FAILED",
    "EVENT_WORK_ITEM_READY",
    "EVENT_WORK_ITEM_STARTED",
    "TERMINAL_WORKFLOW_STATES",
    "AgentScheduler",
    "ApprovalManager",
    "ApprovalRequest",
    "ApprovalStatus",
    "ApprovalType",
    "FactoryOrchestrator",
    "Project",
    "ProjectStatus",
    "RecoveryManager",
    "StageDefinition",
    "StageStatus",
    "StateTransitionRecord",
    "TaskDependencyResolver",
    "WorkItem",
    "WorkItemStatus",
    "WorkflowDefinition",
    "WorkflowEngine",
    "WorkflowEvent",
    "WorkflowEventBus",
    "WorkflowRecoveryReport",
    "WorkflowRun",
    "WorkflowStage",
    "WorkflowStateMachine",
    "WorkflowStatus",
]
