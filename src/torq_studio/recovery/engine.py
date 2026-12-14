"""Deterministic Phase 2 Self-Healing Recovery Engine.

Implements the bounded deterministic pipeline:
Detect -> Classify -> Diagnose -> Check Eligibility -> Plan -> Execute -> Verify -> Persist
"""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

from torq_studio.orchestration.events import (
    EVENT_FAILURE_CLASSIFIED,
    EVENT_FAILURE_DETECTED,
    EVENT_RECOVERY_ATTEMPTED,
    EVENT_RECOVERY_BLOCKED,
    EVENT_RECOVERY_CANCELLED,
    EVENT_RECOVERY_ELIGIBLE,
    EVENT_RECOVERY_FAILED,
    EVENT_RECOVERY_STARTED,
    EVENT_RECOVERY_SUCCEEDED,
)
from torq_studio.orchestration.models import (
    ApprovalStatus,
    ProjectStatus,
    WorkflowStatus,
    utc_now,
)
from torq_studio.recovery.taxonomy import (
    FailureErrorCode,
    RecoveryActionType,
    StructuredFailureRecord,
    classify_failure,
    sanitize_diagnostic_text,
)

if TYPE_CHECKING:
    from torq_studio.orchestration.events import WorkflowEventBus
    from torq_studio.persistence.factory_store import FactoryStore
    from torq_studio.security.workspace_registry import WorkspaceRegistry


class RecoveryBudgetConfig(BaseModel):
    """Strict upper bounds preventing retry storms and infinite loops."""

    max_retries: int = Field(default=2, ge=0, le=5)
    max_recovery_duration_seconds: float = Field(default=120.0, gt=0.0, le=600.0)
    max_provider_attempts: int = Field(default=3, ge=1, le=6)
    max_token_budget: int = Field(default=64_000, ge=1000)
    max_tool_budget: int = Field(default=20, ge=1)
    base_backoff_seconds: float = Field(default=0.25, ge=0.01, le=30.0)
    max_backoff_seconds: float = Field(default=15.0, ge=0.1, le=60.0)


class RecoveryEligibilityCheck(BaseModel):
    """Explicit safety-gate evaluation prior to running any recovery action."""

    eligible: bool
    reasons: list[str] = Field(default_factory=list)
    checks: dict[str, bool] = Field(default_factory=dict)
    requires_human_intervention: bool = False


class RecoveryPlan(BaseModel):
    """Bounded deterministic execution plan produced from diagnosis and eligibility."""

    recovery_id: str = Field(default_factory=lambda: f"rec-{uuid.uuid4().hex[:12]}")
    failure_id: str
    workflow_id: str | None = None
    project_id: str | None = None
    stage_id: str | None = None
    execution_id: str | None = None
    action: RecoveryActionType
    max_attempts: int = 1
    backoff_seconds: float = 0.0
    correlation_id: str
    notes: str = ""


class RecoveryExecutionResult(BaseModel):
    """Verified outcome returned after executing (or blocking) recovery."""

    recovery_id: str
    failure_id: str
    status: str  # succeeded | failed | blocked | cancelled
    action: RecoveryActionType
    attempts_executed: int = 0
    verified: bool = False
    verification_result: str = ""
    requires_human_intervention: bool = False
    eligibility: RecoveryEligibilityCheck
    failure_record: StructuredFailureRecord
    duration_ms: float = 0.0
    requested_provider: str | None = None
    actual_provider: str | None = None
    requested_model: str | None = None
    actual_model: str | None = None


_NON_RETRY_SAFE_CODES: frozenset[FailureErrorCode] = frozenset({
    FailureErrorCode.PROVIDER_AUTH_ERROR,
    FailureErrorCode.PROVIDER_UNSUPPORTED_REQUEST,
    FailureErrorCode.PROVIDER_CONSENT_BLOCKED,
    FailureErrorCode.PROVIDER_PAID_BLOCKED,
    FailureErrorCode.AGENT_CONTEXT_OVERFLOW,
    FailureErrorCode.AGENT_BUDGET_EXHAUSTED,
    FailureErrorCode.AGENT_CANCELLED,
    FailureErrorCode.WORKFLOW_INVALID_TRANSITION,
    FailureErrorCode.WORKFLOW_MISSING_DEPENDENCY,
    FailureErrorCode.WORKFLOW_MISSING_ARTIFACT,
    FailureErrorCode.WORKFLOW_INCORRECT_ARTIFACT_VERSION,
    FailureErrorCode.WORKFLOW_APPROVAL_MISMATCH,
    FailureErrorCode.WORKFLOW_RECOVERY_INCONSISTENCY,
    FailureErrorCode.WORKFLOW_DUPLICATE_EXECUTION,
    FailureErrorCode.INFRA_DOCKER_UNAVAILABLE,
    FailureErrorCode.INFRA_DB_CORRUPTION,
    FailureErrorCode.INFRA_FILESYSTEM_FAILURE,
    FailureErrorCode.INFRA_ROLLBACK_FAILURE,
})


class SelfHealingRecoveryEngine:
    """Deterministic failure classification, safety gating, bounded recovery, and telemetry."""

    def __init__(
        self,
        store: FactoryStore,
        event_bus: WorkflowEventBus | None = None,
        *,
        workspace_registry: WorkspaceRegistry | None = None,
        budgets: RecoveryBudgetConfig | None = None,
    ) -> None:
        self.store = store
        self.event_bus = event_bus
        self.workspace_registry = workspace_registry
        self.budgets = budgets or RecoveryBudgetConfig()

    def _emit(
        self,
        *,
        event_type: str,
        workflow_id: str | None,
        project_id: str | None,
        stage_id: str | None = None,
        execution_id: str | None = None,
        message: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if self.event_bus is None or not workflow_id or not project_id:
            return
        # Ensure FK-safe persistence only when workflow exists in DB
        if self.store.get_workflow_run(workflow_id) is None:
            return
        meta = dict(metadata or {})
        if execution_id and "execution_id" not in meta:
            meta["execution_id"] = execution_id
        self.event_bus.emit(
            workflow_id=workflow_id,
            project_id=project_id,
            event_type=event_type,
            stage_id=stage_id,
            actor_type="recovery_engine",
            actor_id="self_healing",
            message=sanitize_diagnostic_text(message, max_len=240),
            safe_metadata=meta,
        )

    def detect_and_classify(
        self,
        *,
        error: BaseException | None = None,
        message: str | None = None,
        error_code: FailureErrorCode | str | None = None,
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
        diagnostics: dict[str, Any] | None = None,
    ) -> StructuredFailureRecord:
        """Step 1–3: Detect, classify, diagnose, persist, and emit structured telemetry."""
        raw_msg = message or (str(error) if error is not None else "Execution failure detected")
        self._emit(
            event_type=EVENT_FAILURE_DETECTED,
            workflow_id=workflow_id,
            project_id=project_id,
            stage_id=stage_id,
            execution_id=execution_id,
            message=f"Failure detected: {sanitize_diagnostic_text(raw_msg, max_len=160)}",
            metadata={"agent_id": agent_id, "stage_id": stage_id},
        )
        record = classify_failure(
            error=error,
            message=raw_msg,
            error_code=error_code,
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
            diagnostics=diagnostics,
        )
        self.store.record_failure_tx(record.model_dump(mode="json"))
        self._emit(
            event_type=EVENT_FAILURE_CLASSIFIED,
            workflow_id=workflow_id,
            project_id=project_id,
            stage_id=stage_id,
            execution_id=execution_id,
            message=f"Classified as {record.error_code.value} ({record.category.value})",
            metadata={
                "failure_id": record.failure_id,
                "error_code": record.error_code.value,
                "category": record.category.value,
                "severity": record.severity.value,
                "retryable": record.retryable,
                "recovery_eligible": record.recovery_eligible,
                "recommended_action": record.recommended_action.value,
                "correlation_id": record.correlation_id,
            },
        )
        return record

    def check_eligibility(
        self,
        record: StructuredFailureRecord,
        *,
        operation_idempotent: bool = True,
        inputs_valid: bool = True,
        tokens_used: int = 0,
        tools_used: int = 0,
        cancellation_event: asyncio.Event | None = None,
    ) -> RecoveryEligibilityCheck:
        """Step 4: Deterministic safety-gate verification prior to attempting recovery."""
        reasons: list[str] = []
        checks: dict[str, bool] = {}

        checks["not_cancelled"] = not (
            cancellation_event is not None and cancellation_event.is_set()
        )
        if not checks["not_cancelled"]:
            reasons.append("Cancellation has been requested.")

        checks["retry_safe_error"] = (
            record.recovery_eligible and record.error_code not in _NON_RETRY_SAFE_CODES
        )
        if not checks["retry_safe_error"]:
            reasons.append(f"Error code '{record.error_code.value}' requires manual intervention or is non-retryable.")

        checks["operation_idempotent"] = bool(operation_idempotent)
        if not checks["operation_idempotent"]:
            reasons.append("Operation is marked non-idempotent; refusing automatic replay.")

        checks["inputs_valid"] = bool(inputs_valid)
        if not checks["inputs_valid"]:
            reasons.append("Required stage inputs or artifact versions failed verification.")

        # Prior recovery attempt count vs max_retries
        prior_attempts = 0
        if record.workflow_id:
            prior = self.store.list_recovery_attempts(
                workflow_id=record.workflow_id,
                failure_id=record.failure_id,
            )
            prior_attempts = len([a for a in prior if a.get("status") != "blocked"])
        checks["within_retry_budget"] = (
            prior_attempts < self.budgets.max_retries
            and record.attempt_count <= self.budgets.max_retries + 1
        )
        if not checks["within_retry_budget"]:
            reasons.append(
                f"Bounded retry budget exhausted ({prior_attempts}/{self.budgets.max_retries})."
            )

        checks["within_resource_budget"] = (
            tokens_used <= self.budgets.max_token_budget
            and tools_used <= self.budgets.max_tool_budget
        )
        if not checks["within_resource_budget"]:
            reasons.append("Token or tool recovery budget exceeded.")

        # Project lifecycle & workspace authorization checks
        project_ok = True
        workspace_ok = True
        approval_ok = True
        workflow_state_ok = True

        if record.project_id:
            project = self.store.get_project(record.project_id)
            if project is None:
                project_ok = False
                reasons.append(f"Project '{record.project_id}' no longer exists.")
            elif project.status != ProjectStatus.ACTIVE:
                project_ok = False
                reasons.append(f"Project '{record.project_id}' is '{project.status.value}'; automatic recovery disabled.")
            elif self.workspace_registry is not None:
                workspace_ok = self.workspace_registry.is_authorized(project.workspace_root)
                if not workspace_ok:
                    reasons.append("Project workspace is no longer authorized.")

        if record.workflow_id:
            run = self.store.get_workflow_run(record.workflow_id)
            if run is not None:
                if run.status in (WorkflowStatus.CANCELLED, WorkflowStatus.PAUSED, WorkflowStatus.WAITING_FOR_APPROVAL):
                    workflow_state_ok = False
                    reasons.append(
                        f"Workflow '{run.workflow_id}' is '{run.status.value}' and must not be auto-resumed."
                    )
                approvals = self.store.list_approvals(record.workflow_id)
                if any(a.status == ApprovalStatus.REJECTED for a in approvals):
                    approval_ok = False
                    reasons.append("Workflow contains a rejected human approval gate.")

        checks["project_active"] = project_ok
        checks["workspace_authorized"] = workspace_ok
        checks["approval_valid"] = approval_ok
        checks["workflow_state_safe"] = workflow_state_ok

        eligible = all(checks.values())
        return RecoveryEligibilityCheck(
            eligible=eligible,
            reasons=reasons,
            checks=checks,
            requires_human_intervention=not eligible or record.requires_human_intervention,
        )

    def build_plan(
        self,
        record: StructuredFailureRecord,
        eligibility: RecoveryEligibilityCheck,
        *,
        attempt_order: int = 1,
    ) -> RecoveryPlan:
        """Step 5: Construct a bounded deterministic recovery plan."""
        jitter = random.uniform(0.0, self.budgets.base_backoff_seconds * 0.4)  # noqa: S311
        backoff = min(
            self.budgets.base_backoff_seconds * (2 ** max(0, attempt_order - 1)) + jitter,
            self.budgets.max_backoff_seconds,
        )
        action = record.recommended_action if eligibility.eligible else RecoveryActionType.REQUEST_HUMAN_INTERVENTION
        return RecoveryPlan(
            failure_id=record.failure_id,
            workflow_id=record.workflow_id,
            project_id=record.project_id,
            stage_id=record.stage_id,
            execution_id=record.execution_id,
            action=action,
            max_attempts=self.budgets.max_retries if eligibility.eligible else 0,
            backoff_seconds=round(backoff, 3) if eligibility.eligible else 0.0,
            correlation_id=record.correlation_id,
            notes="; ".join(eligibility.reasons) if eligibility.reasons else f"Planned {action.value}",
        )

    async def execute_and_verify(
        self,
        record: StructuredFailureRecord,
        *,
        recovery_fn: Callable[[RecoveryPlan], Awaitable[dict[str, Any]]] | None = None,
        verify_fn: Callable[[dict[str, Any]], bool] | None = None,
        operation_idempotent: bool = True,
        inputs_valid: bool = True,
        tokens_used: int = 0,
        tools_used: int = 0,
        cancellation_event: asyncio.Event | None = None,
    ) -> RecoveryExecutionResult:
        """Run full Detect/Classify -> Eligibility -> Plan -> Execute -> Verify -> Persist loop."""
        t0 = time.monotonic()
        eligibility = self.check_eligibility(
            record,
            operation_idempotent=operation_idempotent,
            inputs_valid=inputs_valid,
            tokens_used=tokens_used,
            tools_used=tools_used,
            cancellation_event=cancellation_event,
        )
        plan = self.build_plan(record, eligibility, attempt_order=1)

        if cancellation_event is not None and cancellation_event.is_set():
            self.store.record_recovery_attempt_tx({
                "recovery_id": plan.recovery_id,
                "failure_id": record.failure_id,
                "workflow_id": record.workflow_id,
                "project_id": record.project_id,
                "stage_id": record.stage_id,
                "execution_id": record.execution_id,
                "action": plan.action.value,
                "status": "cancelled",
                "attempt_order": 0,
                "eligibility_reason": "Cancelled before recovery execution",
                "verification_result": "cancelled",
                "requires_human_intervention": False,
                "correlation_id": record.correlation_id,
                "started_at": utc_now().isoformat(),
                "completed_at": utc_now().isoformat(),
                "details": {"checks": eligibility.checks},
            })
            self._emit(
                event_type=EVENT_RECOVERY_CANCELLED,
                workflow_id=record.workflow_id,
                project_id=record.project_id,
                stage_id=record.stage_id,
                execution_id=record.execution_id,
                message="Recovery cancelled before execution",
                metadata={"recovery_id": plan.recovery_id, "failure_id": record.failure_id},
            )
            return RecoveryExecutionResult(
                recovery_id=plan.recovery_id,
                failure_id=record.failure_id,
                status="cancelled",
                action=plan.action,
                attempts_executed=0,
                verified=False,
                verification_result="cancelled",
                requires_human_intervention=False,
                eligibility=eligibility,
                failure_record=record,
                duration_ms=(time.monotonic() - t0) * 1000.0,
            )

        if not eligibility.eligible:
            reason_str = "; ".join(eligibility.reasons) or "Failed safety gate eligibility"
            self.store.record_recovery_attempt_tx({
                "recovery_id": plan.recovery_id,
                "failure_id": record.failure_id,
                "workflow_id": record.workflow_id,
                "project_id": record.project_id,
                "stage_id": record.stage_id,
                "execution_id": record.execution_id,
                "action": plan.action.value,
                "status": "blocked",
                "attempt_order": 0,
                "eligibility_reason": reason_str,
                "verification_result": "blocked_by_safety_gate",
                "requires_human_intervention": True,
                "correlation_id": record.correlation_id,
                "started_at": utc_now().isoformat(),
                "completed_at": utc_now().isoformat(),
                "details": {"checks": eligibility.checks, "reasons": eligibility.reasons},
            })
            self._emit(
                event_type=EVENT_RECOVERY_BLOCKED,
                workflow_id=record.workflow_id,
                project_id=record.project_id,
                stage_id=record.stage_id,
                execution_id=record.execution_id,
                message=f"Recovery blocked: {reason_str}",
                metadata={
                    "recovery_id": plan.recovery_id,
                    "failure_id": record.failure_id,
                    "reasons": eligibility.reasons,
                },
            )
            return RecoveryExecutionResult(
                recovery_id=plan.recovery_id,
                failure_id=record.failure_id,
                status="blocked",
                action=plan.action,
                attempts_executed=0,
                verified=False,
                verification_result=reason_str,
                requires_human_intervention=True,
                eligibility=eligibility,
                failure_record=record,
                duration_ms=(time.monotonic() - t0) * 1000.0,
            )

        self._emit(
            event_type=EVENT_RECOVERY_ELIGIBLE,
            workflow_id=record.workflow_id,
            project_id=record.project_id,
            stage_id=record.stage_id,
            execution_id=record.execution_id,
            message=f"Recovery eligible ({plan.action.value})",
            metadata={"recovery_id": plan.recovery_id, "failure_id": record.failure_id},
        )
        self._emit(
            event_type=EVENT_RECOVERY_STARTED,
            workflow_id=record.workflow_id,
            project_id=record.project_id,
            stage_id=record.stage_id,
            execution_id=record.execution_id,
            message=f"Starting recovery action '{plan.action.value}'",
            metadata={"recovery_id": plan.recovery_id, "failure_id": record.failure_id},
        )

        if recovery_fn is None:
            # Dry plan verification only — persist eligible plan without synthetic success claim
            self.store.record_recovery_attempt_tx({
                "recovery_id": plan.recovery_id,
                "failure_id": record.failure_id,
                "workflow_id": record.workflow_id,
                "project_id": record.project_id,
                "stage_id": record.stage_id,
                "execution_id": record.execution_id,
                "action": plan.action.value,
                "status": "planned",
                "attempt_order": 0,
                "eligibility_reason": "Eligible recovery plan generated",
                "verification_result": "awaiting_execution",
                "requires_human_intervention": False,
                "correlation_id": record.correlation_id,
                "started_at": utc_now().isoformat(),
                "completed_at": None,
                "details": {"checks": eligibility.checks},
            })
            return RecoveryExecutionResult(
                recovery_id=plan.recovery_id,
                failure_id=record.failure_id,
                status="planned",
                action=plan.action,
                attempts_executed=0,
                verified=False,
                verification_result="awaiting_execution",
                requires_human_intervention=False,
                eligibility=eligibility,
                failure_record=record,
                duration_ms=(time.monotonic() - t0) * 1000.0,
            )

        attempts_executed = 0
        last_error_msg = ""
        req_prov = record.provider
        act_prov = record.provider
        req_model = record.model
        act_model = record.model

        for attempt_idx in range(1, max(1, plan.max_attempts) + 1):
            elapsed = time.monotonic() - t0
            if elapsed > self.budgets.max_recovery_duration_seconds:
                last_error_msg = f"Recovery duration budget ({self.budgets.max_recovery_duration_seconds}s) exhausted."
                break
            if cancellation_event is not None and cancellation_event.is_set():
                self.store.record_recovery_attempt_tx({
                    "recovery_id": plan.recovery_id,
                    "failure_id": record.failure_id,
                    "workflow_id": record.workflow_id,
                    "project_id": record.project_id,
                    "stage_id": record.stage_id,
                    "execution_id": record.execution_id,
                    "action": plan.action.value,
                    "status": "cancelled",
                    "attempt_order": attempt_idx,
                    "eligibility_reason": "Cancelled during recovery loop",
                    "verification_result": "cancelled",
                    "requires_human_intervention": False,
                    "correlation_id": record.correlation_id,
                    "started_at": utc_now().isoformat(),
                    "completed_at": utc_now().isoformat(),
                    "details": {},
                })
                self._emit(
                    event_type=EVENT_RECOVERY_CANCELLED,
                    workflow_id=record.workflow_id,
                    project_id=record.project_id,
                    stage_id=record.stage_id,
                    execution_id=record.execution_id,
                    message="Recovery cancelled during retry wait",
                    metadata={"recovery_id": plan.recovery_id, "attempt": attempt_idx},
                )
                return RecoveryExecutionResult(
                    recovery_id=plan.recovery_id,
                    failure_id=record.failure_id,
                    status="cancelled",
                    action=plan.action,
                    attempts_executed=attempts_executed,
                    verified=False,
                    verification_result="cancelled",
                    requires_human_intervention=False,
                    eligibility=eligibility,
                    failure_record=record,
                    duration_ms=(time.monotonic() - t0) * 1000.0,
                )

            attempts_executed = attempt_idx
            self._emit(
                event_type=EVENT_RECOVERY_ATTEMPTED,
                workflow_id=record.workflow_id,
                project_id=record.project_id,
                stage_id=record.stage_id,
                execution_id=record.execution_id,
                message=f"Recovery attempt {attempt_idx}/{plan.max_attempts}",
                metadata={"recovery_id": plan.recovery_id, "attempt_order": attempt_idx},
            )
            try:
                outcome = await recovery_fn(plan) or {}
                req_prov = outcome.get("requested_provider") or req_prov
                act_prov = outcome.get("actual_provider") or act_prov
                req_model = outcome.get("requested_model") or req_model
                act_model = outcome.get("actual_model") or act_model
                ok = verify_fn(outcome) if verify_fn is not None else bool(outcome.get("verified", True))
                if ok:
                    self.store.record_recovery_attempt_tx({
                        "recovery_id": plan.recovery_id,
                        "failure_id": record.failure_id,
                        "workflow_id": record.workflow_id,
                        "project_id": record.project_id,
                        "stage_id": record.stage_id,
                        "execution_id": record.execution_id,
                        "action": plan.action.value,
                        "status": "succeeded",
                        "attempt_order": attempt_idx,
                        "eligibility_reason": "All safety gates passed",
                        "verification_result": "verified",
                        "requested_provider": req_prov,
                        "actual_provider": act_prov,
                        "requested_model": req_model,
                        "actual_model": act_model,
                        "requires_human_intervention": False,
                        "correlation_id": record.correlation_id,
                        "started_at": utc_now().isoformat(),
                        "completed_at": utc_now().isoformat(),
                        "details": {"attempts_executed": attempts_executed},
                    })
                    self._emit(
                        event_type=EVENT_RECOVERY_SUCCEEDED,
                        workflow_id=record.workflow_id,
                        project_id=record.project_id,
                        stage_id=record.stage_id,
                        execution_id=record.execution_id,
                        message=f"Recovery succeeded on attempt {attempt_idx}",
                        metadata={
                            "recovery_id": plan.recovery_id,
                            "failure_id": record.failure_id,
                            "actual_provider": act_prov,
                            "actual_model": act_model,
                        },
                    )
                    return RecoveryExecutionResult(
                        recovery_id=plan.recovery_id,
                        failure_id=record.failure_id,
                        status="succeeded",
                        action=plan.action,
                        attempts_executed=attempts_executed,
                        verified=True,
                        verification_result="verified",
                        requires_human_intervention=False,
                        eligibility=eligibility,
                        failure_record=record,
                        duration_ms=(time.monotonic() - t0) * 1000.0,
                        requested_provider=req_prov,
                        actual_provider=act_prov,
                        requested_model=req_model,
                        actual_model=act_model,
                    )
                last_error_msg = str(outcome.get("verification_error") or "Post-recovery verification returned False")
            except asyncio.CancelledError:
                self._emit(
                    event_type=EVENT_RECOVERY_CANCELLED,
                    workflow_id=record.workflow_id,
                    project_id=record.project_id,
                    stage_id=record.stage_id,
                    execution_id=record.execution_id,
                    message="Recovery cancelled via Asyncio cancellation",
                    metadata={"recovery_id": plan.recovery_id, "attempt_order": attempt_idx},
                )
                raise
            except Exception as exc:
                last_error_msg = sanitize_diagnostic_text(str(exc), max_len=300)

            if attempt_idx < plan.max_attempts and plan.backoff_seconds > 0:
                await self._cancellable_sleep(plan.backoff_seconds, cancellation_event)

        self.store.record_recovery_attempt_tx({
            "recovery_id": plan.recovery_id,
            "failure_id": record.failure_id,
            "workflow_id": record.workflow_id,
            "project_id": record.project_id,
            "stage_id": record.stage_id,
            "execution_id": record.execution_id,
            "action": plan.action.value,
            "status": "failed",
            "attempt_order": attempts_executed,
            "eligibility_reason": "Eligible initially; bounded retries exhausted",
            "verification_result": last_error_msg or "failed",
            "requested_provider": req_prov,
            "actual_provider": act_prov,
            "requested_model": req_model,
            "actual_model": act_model,
            "requires_human_intervention": True,
            "correlation_id": record.correlation_id,
            "started_at": utc_now().isoformat(),
            "completed_at": utc_now().isoformat(),
            "details": {"error": last_error_msg, "attempts_executed": attempts_executed},
        })
        self._emit(
            event_type=EVENT_RECOVERY_FAILED,
            workflow_id=record.workflow_id,
            project_id=record.project_id,
            stage_id=record.stage_id,
            execution_id=record.execution_id,
            message=f"Recovery failed after {attempts_executed} attempt(s): {last_error_msg}",
            metadata={"recovery_id": plan.recovery_id, "failure_id": record.failure_id},
        )
        return RecoveryExecutionResult(
            recovery_id=plan.recovery_id,
            failure_id=record.failure_id,
            status="failed",
            action=plan.action,
            attempts_executed=attempts_executed,
            verified=False,
            verification_result=last_error_msg or "failed",
            requires_human_intervention=True,
            eligibility=eligibility,
            failure_record=record,
            duration_ms=(time.monotonic() - t0) * 1000.0,
            requested_provider=req_prov,
            actual_provider=act_prov,
            requested_model=req_model,
            actual_model=act_model,
        )

    @staticmethod
    async def _cancellable_sleep(
        seconds: float, cancellation_event: asyncio.Event | None
    ) -> None:
        if cancellation_event is None:
            await asyncio.sleep(seconds)
            return
        try:
            await asyncio.wait_for(cancellation_event.wait(), timeout=seconds)
        except TimeoutError:
            return


__all__ = [
    "RecoveryBudgetConfig",
    "RecoveryEligibilityCheck",
    "RecoveryExecutionResult",
    "RecoveryPlan",
    "SelfHealingRecoveryEngine",
]
