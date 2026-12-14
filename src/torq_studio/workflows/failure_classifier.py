"""Deterministic SDLC failure classifier separating env outages from actionable bugs."""

from __future__ import annotations

from torq_code.errors import ProviderError, SandboxNotAvailableError
from torq_studio.errors import (
    AgentExecutionError,
    ApprovalRequiredError,
    ArtifactValidationError,
    CommandPolicyError,
    DependencyResolutionError,
    QualityPolicyError,
    WorkflowError,
    WorkflowTransitionError,
    WorkspaceSecurityError,
)
from torq_studio.recovery.taxonomy import (
    StructuredFailureRecord,
    classify_failure as classify_structured_failure,
)
from torq_studio.runtime.budget import BudgetExhaustedError, ExecutionTimeoutError
from torq_studio.runtime.permissions import ToolAuthorizationError
from torq_studio.workflows.contracts import ClassifiedFailure, FailureCategory


class FailureClassifier:
    """Classifies exceptions and failure messages without forwarding outages to LLMs."""

    @classmethod
    def classify_structured(
        cls,
        error: BaseException | str,
        *,
        project_id: str | None = None,
        workflow_id: str | None = None,
        execution_id: str | None = None,
        stage_id: str | None = None,
        work_item_id: str | None = None,
        agent_id: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        http_status: int | None = None,
        attempt_count: int = 1,
        correlation_id: str | None = None,
        docker_available: bool = True,
    ) -> StructuredFailureRecord:
        """Classify a failure using the Phase 2 structured failure taxonomy."""
        exc = error if isinstance(error, BaseException) else None
        msg = str(error)
        if not docker_available and "docker" not in msg.lower():
            msg = f"Docker daemon unavailable: {msg}"
        return classify_structured_failure(
            error=exc,
            message=msg,
            project_id=project_id,
            workflow_id=workflow_id,
            execution_id=execution_id,
            stage_id=stage_id,
            work_item_id=work_item_id,
            agent_id=agent_id,
            provider=provider,
            model=model,
            http_status=http_status,
            attempt_count=attempt_count,
            correlation_id=correlation_id,
        )

    @classmethod
    def classify(
        cls,
        error: BaseException | str,
        *,
        stage_id: str | None = None,
        docker_available: bool = True,
    ) -> ClassifiedFailure:
        """Deterministically classify a failure into one of the five Phase 7 categories."""
        msg = str(error)
        lower = msg.lower()

        # 1. Environment failures (NEVER invoke LLM debugger)
        if isinstance(error, SandboxNotAvailableError) or not docker_available or any(
            k in lower
            for k in (
                "docker",
                "sandbox unavailable",
                "no module named",
                "command not found",
                "disk",
                "storage",
                "sqlite",
                "permission denied on disk",
            )
        ):
            sub = (
                "docker_unavailable"
                if not docker_available or "docker" in lower
                else "tool_or_env"
            )
            return ClassifiedFailure(
                category=FailureCategory.ENVIRONMENT_FAILURE,
                subcategory=sub,
                summary=msg,
                recoverable=True,
                requires_human_attention=True,
                should_invoke_llm_debugger=False,
                recommended_action=(
                    "Restore environment prerequisite (Docker daemon, sandbox image, or storage) "
                    "before retrying workflow."
                ),
                stage_id=stage_id,
            )

        # 2. Agent runtime failures
        if isinstance(
            error,
            (
                ProviderError,
                ToolAuthorizationError,
                BudgetExhaustedError,
                ExecutionTimeoutError,
                AgentExecutionError,
            ),
        ) or any(
            k in lower
            for k in (
                "provider",
                "timeout",
                "timed out",
                "budget",
                "authorization",
                "invalid json",
                "validation_failed",
            )
        ):
            sub = "agent_runtime"
            if isinstance(error, ProviderError) or "provider" in lower:
                sub = "provider_unavailable"
            elif isinstance(error, ToolAuthorizationError) or "authorization" in lower:
                sub = "permission_rejection"
            elif isinstance(error, BudgetExhaustedError) or "budget" in lower:
                sub = "budget_exhausted"
            elif (
                isinstance(error, ExecutionTimeoutError)
                or "timeout" in lower
                or "timed out" in lower
            ):
                sub = "execution_timeout"
            return ClassifiedFailure(
                category=FailureCategory.AGENT_FAILURE,
                subcategory=sub,
                summary=msg,
                recoverable=sub != "permission_rejection",
                requires_human_attention=True,
                should_invoke_llm_debugger=False,
                recommended_action="Inspect agent execution logs/budgets or provider connectivity.",
                stage_id=stage_id,
            )

        # 3. Workflow governance failures
        if isinstance(
            error,
            (
                WorkflowTransitionError,
                DependencyResolutionError,
                ApprovalRequiredError,
                ArtifactValidationError,
                WorkflowError,
            ),
        ) or any(
            k in lower
            for k in (
                "stale",
                "approval",
                "dependency",
                "transition",
                "missing artifact",
                "not 'approved'",
                "expected 'approved'",
            )
        ):
            return ClassifiedFailure(
                category=FailureCategory.WORKFLOW_FAILURE,
                subcategory="workflow_governance",
                summary=msg,
                recoverable=False,
                requires_human_attention=True,
                should_invoke_llm_debugger=False,
                recommended_action=(
                    "Resolve missing dependency, stale artifact, or required human approval."
                ),
                stage_id=stage_id,
            )

        # 4. Development & sandbox execution failures
        if isinstance(error, (WorkspaceSecurityError, CommandPolicyError)) or any(
            k in lower
            for k in (
                "patch",
                "conflict",
                "pathguard",
                "outside task's authorized",
                "command policy",
            )
        ):
            return ClassifiedFailure(
                category=FailureCategory.DEVELOPMENT_FAILURE,
                subcategory="workspace_or_patch_guard",
                summary=msg,
                recoverable=True,
                requires_human_attention=True,
                should_invoke_llm_debugger=False,
                recommended_action=(
                    "Resolve workspace conflict, patch hash mismatch, or scope boundary."
                ),
                stage_id=stage_id,
            )

        # 5. Quality / test failure (actionable for DebuggerAgent)
        if isinstance(error, QualityPolicyError) or any(
            k in lower
            for k in (
                "assertionerror",
                "failed",
                "code review",
                "blocking finding",
                "test failure",
                "changes_required",
                "rejected",
            )
        ):
            return ClassifiedFailure(
                category=FailureCategory.QUALITY_FAILURE,
                subcategory="review_or_qa_failure",
                summary=msg,
                recoverable=True,
                requires_human_attention=False,
                should_invoke_llm_debugger=True,
                recommended_action=(
                    "Invoke DebuggerAgent for root-cause analysis and route approved remediation."
                ),
                stage_id=stage_id,
            )

        return ClassifiedFailure(
            category=FailureCategory.DEVELOPMENT_FAILURE,
            subcategory="unclassified_execution_failure",
            summary=msg,
            recoverable=True,
            requires_human_attention=True,
            should_invoke_llm_debugger=True,
            recommended_action="Investigate execution report or escalate to human attention.",
            stage_id=stage_id,
        )


__all__ = ["FailureClassifier"]
