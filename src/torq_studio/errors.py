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


__all__ = [
    "AgentExecutionError",
    "ApprovalRequiredError",
    "ArtifactValidationError",
    "CommandPolicyError",
    "DependencyResolutionError",
    "QualityPolicyError",
    "StudioError",
    "WorkflowError",
    "WorkflowTransitionError",
    "WorkspaceSecurityError",
]
