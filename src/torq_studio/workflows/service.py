"""High-level Full SDLC Factory Service wrapping orchestration, lineage, and recovery."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from torq_studio.errors import WorkflowError
from torq_studio.workflows.composition import WorkflowCompositionService
from torq_studio.workflows.contracts import (
    ClassifiedFailure,
    FullSDLCFinalReport,
    FullSDLCProjectInput,
    WorkflowLineageReport,
)
from torq_studio.workflows.failure_classifier import FailureClassifier
from torq_studio.workflows.lineage import ArtifactLineageService

if TYPE_CHECKING:
    import asyncio

    from torq_studio.orchestration.models import ApprovalRequest, WorkflowEvent, WorkflowRun
    from torq_studio.orchestration.orchestrator import FactoryOrchestrator
    from torq_studio.persistence.artifact_store import ArtifactEnvelope


class FullSDLCFactoryService:
    """Stable programmatic control plane for TORQ STUDIO's end-to-end SDLC workflow."""

    def __init__(
        self,
        orchestrator: FactoryOrchestrator,
        *,
        allow_studio_repo_root: bool = False,
        max_correction_cycles: int = 2,
        max_review_cycles: int = 2,
        max_qa_remediation_cycles: int = 2,
    ) -> None:
        self.orchestrator = orchestrator
        self.lineage = ArtifactLineageService(
            orchestrator.store,
            orchestrator.artifact_store,
            orchestrator.approval_manager,
        )
        self.classifier = FailureClassifier()
        self.composition = WorkflowCompositionService(
            store=orchestrator.store,
            artifact_store=orchestrator.artifact_store,
            approval_manager=orchestrator.approval_manager,
            event_bus=orchestrator.event_bus,
            lineage_service=self.lineage,
            failure_classifier=self.classifier,
            allow_studio_repo_root=allow_studio_repo_root,
            max_correction_cycles=max_correction_cycles,
            max_review_cycles=max_review_cycles,
            max_qa_remediation_cycles=max_qa_remediation_cycles,
        )

    # ── Brief Submission & Lifecycle Control ─────────────────────────

    def submit_project_brief(
        self,
        project_input: FullSDLCProjectInput,
        *,
        workflow_id: str | None = None,
        actor_id: str = "user",
    ) -> WorkflowRun:
        """Validate workspace & brief safely and initialize canonical ``full_sdlc_v1`` run."""
        return self.composition.initialize_project_workflow(
            project_input, workflow_id=workflow_id, actor_id=actor_id
        )

    async def start_workflow(
        self,
        workflow_id: str,
        *,
        actor_id: str = "user",
        cancellation_event: asyncio.Event | None = None,
    ) -> WorkflowRun:
        """Start or continue executing the canonical SDLC workflow sequentially."""
        return await self.orchestrator.start_workflow(
            workflow_id, actor_id=actor_id, cancellation_event=cancellation_event
        )

    async def resume_workflow(
        self,
        workflow_id: str,
        *,
        actor_id: str = "user",
        cancellation_event: asyncio.Event | None = None,
    ) -> WorkflowRun:
        """Resume a paused, recoverable, or approved SDLC workflow run."""
        return await self.orchestrator.resume_workflow(
            workflow_id, actor_id=actor_id, cancellation_event=cancellation_event
        )

    def pause_workflow(
        self,
        workflow_id: str,
        *,
        actor_id: str = "user",
        reason: str = "paused by user",
    ) -> WorkflowRun:
        """Pause a running SDLC workflow cleanly at stage/item boundary."""
        return self.orchestrator.pause_workflow(
            workflow_id, actor_id=actor_id, reason=reason
        )

    def cancel_workflow(
        self,
        workflow_id: str,
        *,
        actor_id: str = "user",
        reason: str = "cancelled by user",
    ) -> WorkflowRun:
        """Cancel an active SDLC workflow and its pending approvals/stages."""
        return self.orchestrator.cancel_workflow(
            workflow_id, actor_id=actor_id, reason=reason
        )

    # ── Human Approval Gates ─────────────────────────────────────────

    def _resolve_pending_approval_id(
        self,
        workflow_id: str,
        *,
        approval_id: str | None = None,
        stage_id: str | None = None,
    ) -> str:
        pending = self.orchestrator.get_pending_approvals(workflow_id=workflow_id)
        if approval_id is not None:
            match = next((a for a in pending if a.approval_id == approval_id), None)
            if match is None:
                raise WorkflowError(
                    f"Pending approval '{approval_id}' not found for workflow '{workflow_id}'.",
                    workflow_id=workflow_id,
                    stage=stage_id,
                    safe_detail="pending approval not found",
                )
            return match.approval_id

        if stage_id is not None:
            pending = [a for a in pending if a.stage_id == stage_id]
        if not pending:
            raise WorkflowError(
                f"No pending approval found for workflow '{workflow_id}'"
                + (f" stage '{stage_id}'." if stage_id else "."),
                workflow_id=workflow_id,
                stage=stage_id,
                safe_detail="no pending approval",
            )
        if len(pending) > 1:
            raise WorkflowError(
                f"Multiple pending approvals exist for workflow '{workflow_id}'; "
                "specify approval_id or stage_id.",
                workflow_id=workflow_id,
                stage=stage_id,
                safe_detail="ambiguous pending approvals",
            )
        return pending[0].approval_id

    def approve_stage(
        self,
        workflow_id: str,
        *,
        approval_id: str | None = None,
        stage_id: str | None = None,
        actor_id: str = "user",
        feedback: str | None = None,
    ) -> tuple[ApprovalRequest, WorkflowRun]:
        """Approve a pending stage gate and unlock the next sequential stage."""
        resolved_id = self._resolve_pending_approval_id(
            workflow_id, approval_id=approval_id, stage_id=stage_id
        )
        return self.orchestrator.approve_stage(
            resolved_id, actor_id=actor_id, feedback=feedback
        )

    def reject_stage(
        self,
        workflow_id: str,
        *,
        approval_id: str | None = None,
        stage_id: str | None = None,
        actor_id: str = "user",
        feedback: str | None = None,
    ) -> tuple[ApprovalRequest, WorkflowRun]:
        """Reject a pending stage gate and block downstream execution."""
        resolved_id = self._resolve_pending_approval_id(
            workflow_id, approval_id=approval_id, stage_id=stage_id
        )
        return self.orchestrator.reject_stage(
            resolved_id, actor_id=actor_id, feedback=feedback
        )

    def request_stage_changes(
        self,
        workflow_id: str,
        *,
        feedback: str,
        approval_id: str | None = None,
        stage_id: str | None = None,
        actor_id: str = "user",
    ) -> tuple[ApprovalRequest, WorkflowRun]:
        """Request revisions on a pending stage so a new artifact version is generated."""
        resolved_id = self._resolve_pending_approval_id(
            workflow_id, approval_id=approval_id, stage_id=stage_id
        )
        return self.orchestrator.request_stage_changes(
            resolved_id, actor_id=actor_id, feedback=feedback
        )

    async def retry_failed_stage(
        self,
        workflow_id: str,
        stage_id: str,
        *,
        actor_id: str = "user",
        reason: str | None = None,
        resume: bool = True,
        manual_recovery: bool = False,
        confirmed: bool = False,
        idempotency_key: str | None = None,
    ) -> WorkflowRun:
        """Reset a failed stage for bounded retry or manual recovery and optionally resume."""
        run, _stage = self.orchestrator.retry_failed_stage(
            workflow_id,
            stage_id,
            actor_type="user",
            actor_id=actor_id,
            reason=reason,
            manual_recovery=manual_recovery,
            confirmed=confirmed,
            idempotency_key=idempotency_key,
        )
        if resume:
            return await self.orchestrator.resume_workflow(workflow_id, actor_id=actor_id)
        return run

    # ── Status, Artifacts, Lineage, Events, Delivery & Recovery ──────

    def get_workflow_status(self, workflow_id: str) -> dict[str, Any]:
        """Return canonical stage/task/approval status aggregation for ``workflow_id``."""
        return self.composition.aggregate_parent_status(workflow_id)

    def get_concurrency_snapshot(self, workflow_id: str | None = None) -> dict[str, Any]:
        """Return real non-speculative parallel execution, lease, claim, and metric state."""
        ctrl = getattr(self.orchestrator.workflow_engine, "_concurrency_controller", None)
        if ctrl is not None:
            return dict(ctrl.build_live_snapshot(workflow_id=workflow_id).model_dump(mode="json"))
        if workflow_id is not None:
            return dict(
                self.composition.aggregate_parent_status(workflow_id).get(
                    "parallel_execution", {}
                )
            )
        return {"active_task_count": 0, "executing_work_item_ids": []}

    def list_pending_approvals(self, workflow_id: str | None = None) -> list[ApprovalRequest]:
        """Return currently pending human approvals."""
        return self.orchestrator.get_pending_approvals(workflow_id=workflow_id)

    def list_artifacts(
        self, workflow_id: str, *, latest_only: bool = False
    ) -> list[ArtifactEnvelope]:
        """List persisted verified artifacts belonging to a workflow."""
        return self.orchestrator.get_artifacts(workflow_id=workflow_id, latest_only=latest_only)

    def get_lineage(self, workflow_id: str) -> WorkflowLineageReport:
        """Build complete immutable provenance graph for ``workflow_id``."""
        return self.lineage.build_workflow_lineage(workflow_id)

    def get_events(self, workflow_id: str) -> list[WorkflowEvent]:
        """List redacted workflow audit events in persisted order."""
        return self.orchestrator.get_workflow_events(workflow_id)

    def get_final_delivery_report(self, workflow_id: str) -> FullSDLCFinalReport | None:
        """Return persisted ``FullSDLCFinalReport`` if final delivery has executed."""
        envs = self.orchestrator.artifact_store.list_artifacts(
            workflow_id=workflow_id,
            artifact_type="full_sdlc_delivery_report",
            latest_only=True,
            verify_integrity=True,
        )
        if envs:
            return FullSDLCFinalReport.model_validate(json.loads(envs[-1].content))

        # Fall back cleanly if only Phase 6 FinalDeliveryReport exists
        q_envs = self.orchestrator.artifact_store.list_artifacts(
            workflow_id=workflow_id,
            artifact_type="final_delivery_report",
            latest_only=True,
            verify_integrity=True,
        )
        run = self.orchestrator.store.get_workflow_run(workflow_id)
        if q_envs and run is not None:
            from torq_studio.quality.contracts import FinalDeliveryReport

            q_report = FinalDeliveryReport.model_validate(json.loads(q_envs[-1].content))
            return self.composition.build_full_delivery_report(run, quality_report=q_report)
        return None

    def recover_interrupted_workflows(self) -> list[dict[str, Any]]:
        """Recover interrupted workflows on startup and annotate uncertain side effects."""
        recovered_runs = self.orchestrator.recover_on_startup()
        reports: list[dict[str, Any]] = []
        for run in recovered_runs:
            reports.append(self.composition.inspect_uncertain_side_effects(run.workflow_id))
        return reports

    def classify_failure(
        self,
        error: BaseException | str,
        *,
        stage_id: str | None = None,
        docker_available: bool = True,
    ) -> ClassifiedFailure:
        """Classify a workflow/runtime failure without bypassing environment controls."""
        return self.classifier.classify(
            error, stage_id=stage_id, docker_available=docker_available
        )


__all__ = ["FullSDLCFactoryService"]
