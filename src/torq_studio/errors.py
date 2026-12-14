"""Structured exception hierarchy for TORQ STUDIO.

All Studio exceptions derive from ``StudioError`` which itself inherits from
``torq_code.errors.TorqError`` so inherited gateway, provider, tool, and
workspace error handling remains seamlessly compatible.
"""

from __future__ import annotations

from torq_code.errors import TorqError


class StudioError(TorqError):
    """Base exception for all TORQ STUDIO factory domain errors."""


class WorkflowError(StudioError):
    """Base error for factory workflow execution and orchestration failures."""

    def __init__(
        self,
        message: str,
        *,
        workflow_id: str | None = None,
        stage: str | None = None,
        safe_detail: str | None = None,
    ) -> None:
        super().__init__(message, safe_detail=safe_detail)
        self.workflow_id = workflow_id
        self.stage = stage


class WorkflowTransitionError(WorkflowError):
    """Raised when an illegal workflow state transition is attempted."""

    def __init__(
        self,
        message: str,
        *,
        workflow_id: str | None = None,
        from_state: str | None = None,
        to_state: str | None = None,
        safe_detail: str | None = None,
    ) -> None:
        super().__init__(message, workflow_id=workflow_id, safe_detail=safe_detail)
        self.from_state = from_state
        self.to_state = to_state


class RetryBudgetExhaustedError(WorkflowTransitionError):
    """Raised when bounded automatic retries are exhausted and manual recovery may be required."""

    def __init__(
        self,
        message: str,
        *,
        workflow_id: str | None = None,
        stage: str | None = None,
        from_state: str | None = None,
        to_state: str | None = None,
        automatic_retries_used: int = 0,
        max_automatic_retries: int = 3,
        manual_retries_used: int = 0,
        max_manual_retries: int = 5,
        manual_recovery_available: bool = False,
        recovery_blocked_reason: str | None = None,
        safe_detail: str | None = "retry budget exhausted",
    ) -> None:
        super().__init__(
            message,
            workflow_id=workflow_id,
            from_state=from_state,
            to_state=to_state,
            safe_detail=safe_detail,
        )
        self.stage = stage
        self.automatic_retries_used = automatic_retries_used
        self.max_automatic_retries = max_automatic_retries
        self.manual_retries_used = manual_retries_used
        self.max_manual_retries = max_manual_retries
        self.manual_recovery_available = manual_recovery_available
        self.recovery_blocked_reason = recovery_blocked_reason


class DependencyResolutionError(WorkflowError):
    """Raised when work-item dependencies contain cycles or missing references."""


class AgentExecutionError(StudioError):
    """Raised when a specialist agent fails execution, budget, or contract bounds."""

    def __init__(
        self,
        message: str,
        *,
        agent_role: str | None = None,
        work_item_id: str | None = None,
        safe_detail: str | None = None,
    ) -> None:
        super().__init__(message, safe_detail=safe_detail)
        self.agent_role = agent_role
        self.work_item_id = work_item_id


class ArtifactValidationError(StudioError):
    """Raised when a structured SDLC artifact fails schema or invariant validation."""

    def __init__(
        self,
        message: str,
        *,
        artifact_type: str | None = None,
        safe_detail: str | None = None,
    ) -> None:
        super().__init__(message, safe_detail=safe_detail)
        self.artifact_type = artifact_type


class ApprovalRequiredError(StudioError):
    """Raised when workflow progression requires a human approval gate decision."""

    def __init__(
        self,
        message: str,
        *,
        workflow_id: str | None = None,
        gate_id: str | None = None,
        stage: str | None = None,
        safe_detail: str | None = None,
    ) -> None:
        super().__init__(message, safe_detail=safe_detail)
        self.workflow_id = workflow_id
        self.gate_id = gate_id
        self.stage = stage


class WorkspaceSecurityError(StudioError):
    """Raised when a file path, symlink, secret, or workspace rule is violated."""

    def __init__(
        self,
        message: str,
        *,
        path: str | None = None,
        safe_detail: str | None = None,
    ) -> None:
        super().__init__(message, safe_detail=safe_detail)
        self.path = path


class CommandPolicyError(StudioError):
    """Raised when a sandbox command violates the structured command allowlist."""

    def __init__(
        self,
        message: str,
        *,
        executable: str | None = None,
        safe_detail: str | None = None,
    ) -> None:
        super().__init__(message, safe_detail=safe_detail)
        self.executable = executable


class QualityPolicyError(StudioError):
    """Raised when review, QA, debugging, or documentation policy invariants fail."""

    def __init__(
        self,
        message: str,
        *,
        policy_name: str | None = None,
        safe_detail: str | None = None,
    ) -> None:
        super().__init__(message, safe_detail=safe_detail)
        self.policy_name = policy_name


class ConcurrencyError(StudioError):
    """Raised on concurrency limit, scheduling, or resource reservation failure."""

    def __init__(
        self,
        message: str,
        *,
        workflow_id: str | None = None,
        work_item_id: str | None = None,
        safe_detail: str | None = None,
    ) -> None:
        super().__init__(message, safe_detail=safe_detail)
        self.workflow_id = workflow_id
        self.work_item_id = work_item_id


class LeaseConflictError(ConcurrencyError):
    """Raised when an execution lease is missing, stale, expired, or double-claimed."""

    def __init__(
        self,
        message: str,
        *,
        lease_id: str | None = None,
        expected_generation: int | None = None,
        workflow_id: str | None = None,
        work_item_id: str | None = None,
        safe_detail: str | None = None,
    ) -> None:
        super().__init__(
            message,
            workflow_id=workflow_id,
            work_item_id=work_item_id,
            safe_detail=safe_detail,
        )
        self.lease_id = lease_id
        self.expected_generation = expected_generation


class OwnershipConflictError(ConcurrencyError):
    """Raised when file ownership claims conflict or a path escapes claimed scope."""

    def __init__(
        self,
        message: str,
        *,
        conflicting_paths: list[str] | None = None,
        workflow_id: str | None = None,
        work_item_id: str | None = None,
        safe_detail: str | None = None,
    ) -> None:
        super().__init__(
            message,
            workflow_id=workflow_id,
            work_item_id=work_item_id,
            safe_detail=safe_detail,
        )
        self.conflicting_paths = list(conflicting_paths or [])


class MergeConflictError(StudioError):
    """Raised when deterministic batch integration detects conflicting or stale edits."""

    def __init__(
        self,
        message: str,
        *,
        conflict_id: str | None = None,
        affected_paths: list[str] | None = None,
        safe_detail: str | None = None,
    ) -> None:
        super().__init__(message, safe_detail=safe_detail)
        self.conflict_id = conflict_id
        self.affected_paths = list(affected_paths or [])


__all__ = [
    "AgentExecutionError",
    "ApprovalRequiredError",
    "ArtifactValidationError",
    "CommandPolicyError",
    "ConcurrencyError",
    "DependencyResolutionError",
    "LeaseConflictError",
    "MergeConflictError",
    "OwnershipConflictError",
    "QualityPolicyError",
    "RetryBudgetExhaustedError",
    "StudioError",
    "WorkflowError",
    "WorkflowTransitionError",
    "WorkspaceSecurityError",
]
