"""Human-governed approval gate manager for TORQ STUDIO workflows."""

from __future__ import annotations

from typing import TYPE_CHECKING

from torq_studio.errors import ApprovalRequiredError, ArtifactValidationError, WorkflowError
from torq_studio.orchestration.events import (
    EVENT_APPROVAL_APPROVED,
    EVENT_APPROVAL_CHANGES_REQUESTED,
    EVENT_APPROVAL_CREATED,
    EVENT_APPROVAL_REJECTED,
    WorkflowEventBus,
)
from torq_studio.orchestration.models import (
    ApprovalRequest,
    ApprovalStatus,
    ApprovalType,
    utc_now,
)
from torq_studio.orchestration.state_machine import WorkflowStateMachine

if TYPE_CHECKING:
    from torq_studio.persistence.artifact_store import ArtifactStore
    from torq_studio.persistence.factory_store import FactoryStore


class ApprovalManager:
    """Owns creation, retrieval, and authorized resolution of human approval gates."""

    def __init__(
        self,
        store: FactoryStore,
        artifact_store: ArtifactStore,
        event_bus: WorkflowEventBus,
    ) -> None:
        self._store = store
        self._artifact_store = artifact_store
        self._events = event_bus

    @staticmethod
    def _validate_human_actor(actor_type: str, actor_id: str) -> str:
        clean_type = actor_type.strip().lower()
        clean_id = actor_id.strip()
        if clean_type != "user":
            raise ApprovalRequiredError(
                f"Actor type '{actor_type}' is not authorized to resolve approvals; "
                "only human 'user' actors may resolve gates.",
                safe_detail="unauthorized approval actor",
            )
        if not clean_id:
            raise ApprovalRequiredError(
                "A non-empty user actor_id is required to resolve an approval gate.",
                safe_detail="missing approval actor_id",
            )
        return clean_id

    def create_approval_request(
        self,
        *,
        workflow_id: str,
        stage_id: str,
        artifact_id: str | None = None,
        artifact_version: int | None = None,
        approval_type: ApprovalType = ApprovalType.STAGE_GATE,
        project_id: str | None = None,
    ) -> ApprovalRequest:
        """Create and persist a pending approval gate bound to workflow/stage/artifact."""
        run = self._store.get_workflow_run(workflow_id)
        if run is None:
            raise WorkflowError(
                f"Cannot create approval for unknown workflow '{workflow_id}'.",
                workflow_id=workflow_id,
                stage=stage_id,
            )

        if artifact_id is not None:
            latest = self._artifact_store.get_artifact(artifact_id)
            if latest is None:
                raise ArtifactValidationError(
                    f"Cannot request approval for missing artifact '{artifact_id}'.",
                    artifact_type="unknown",
                )
            resolved_version = artifact_version if artifact_version is not None else latest.version
            if resolved_version != latest.version:
                raise ArtifactValidationError(
                    f"Approval must target latest artifact version ({latest.version}), "
                    f"not stale version {resolved_version}.",
                    artifact_type=latest.artifact_type,
                )
            artifact_version = resolved_version

        approval = ApprovalRequest(
            workflow_id=workflow_id,
            stage_id=stage_id,
            artifact_id=artifact_id,
            artifact_version=artifact_version,
            approval_type=approval_type,
        )
        evt = self._events.build_event(
            workflow_id=workflow_id,
            project_id=project_id or run.project_id,
            stage_id=stage_id,
            event_type=EVENT_APPROVAL_CREATED,
            actor_type="orchestrator",
            actor_id="factory_orchestrator",
            safe_metadata={
                "approval_id": approval.approval_id,
                "artifact_id": artifact_id,
                "artifact_version": artifact_version,
                "approval_type": approval_type.value,
            },
        )
        self._store.create_approval(approval, event=evt)
        self._events.publish_to_sse(evt, message=f"Approval requested for stage '{stage_id}'")
        return approval

    def get_approval(self, approval_id: str) -> ApprovalRequest | None:
        """Retrieve a single approval request by ID."""
        return self._store.get_approval(approval_id)

    def get_pending_approvals(self, workflow_id: str | None = None) -> list[ApprovalRequest]:
        """Return all pending approvals, optionally filtered by workflow."""
        return self._store.list_approvals(workflow_id, status=ApprovalStatus.PENDING)

    def get_approval_history(self, workflow_id: str) -> list[ApprovalRequest]:
        """Return all approval requests for a workflow in chronological order."""
        return self._store.list_approvals(workflow_id)

    def _verify_current_artifact_version(self, approval: ApprovalRequest) -> None:
        if approval.artifact_id is None:
            return
        latest = self._artifact_store.get_artifact(approval.artifact_id)
        if latest is None:
            raise ArtifactValidationError(
                f"Referenced artifact '{approval.artifact_id}' no longer exists.",
                artifact_type="unknown",
            )
        if approval.artifact_version is not None and latest.version != approval.artifact_version:
            raise ArtifactValidationError(
                f"Approval '{approval.approval_id}' targets stale artifact version "
                f"v{approval.artifact_version}; latest version is v{latest.version}.",
                artifact_type=latest.artifact_type,
                safe_detail="stale artifact version",
            )

    def resolve(
        self,
        approval_id: str,
        *,
        decision: ApprovalStatus,
        actor_type: str,
        actor_id: str,
        feedback: str | None = None,
    ) -> ApprovalRequest:
        """Resolve a pending approval gate with strict actor and version verification."""
        clean_actor = self._validate_human_actor(actor_type, actor_id)
        approval = self._store.get_approval(approval_id)
        if approval is None:
            raise WorkflowError(f"Approval request '{approval_id}' not found.")

        run = self._store.get_workflow_run(approval.workflow_id)
        if run is None:
            raise WorkflowError(
                f"Workflow '{approval.workflow_id}' for approval '{approval_id}' not found.",
                workflow_id=approval.workflow_id,
            )

        self._verify_current_artifact_version(approval)

        new_status, record = WorkflowStateMachine.transition_approval(
            approval.status,
            decision,
            workflow_id=approval.workflow_id,
            stage_id=approval.stage_id,
            actor_type="user",
            actor_id=clean_actor,
            reason=feedback or decision.value,
            idempotent=True,
        )
        if record is None:
            return approval

        approval.status = new_status
        approval.resolved_at = utc_now()
        approval.resolved_by = clean_actor
        approval.feedback = feedback

        evt_map = {
            ApprovalStatus.APPROVED: EVENT_APPROVAL_APPROVED,
            ApprovalStatus.REJECTED: EVENT_APPROVAL_REJECTED,
            ApprovalStatus.CHANGES_REQUESTED: EVENT_APPROVAL_CHANGES_REQUESTED,
        }
        evt_type = evt_map.get(decision, "approval.cancelled")
        evt = self._events.build_event(
            workflow_id=approval.workflow_id,
            project_id=run.project_id,
            stage_id=approval.stage_id,
            event_type=evt_type,
            actor_type="user",
            actor_id=clean_actor,
            safe_metadata={
                "approval_id": approval.approval_id,
                "artifact_id": approval.artifact_id,
                "artifact_version": approval.artifact_version,
                "decision": new_status.value,
                "feedback": feedback or "",
            },
        )
        self._store.resolve_approval_tx(approval, event=evt)
        self._events.publish_to_sse(evt, message=f"Approval '{approval_id}' -> {new_status.value}")
        return approval

    def approve(
        self,
        approval_id: str,
        *,
        actor_type: str,
        actor_id: str,
        feedback: str | None = None,
    ) -> ApprovalRequest:
        """Approve a pending approval gate."""
        return self.resolve(
            approval_id,
            decision=ApprovalStatus.APPROVED,
            actor_type=actor_type,
            actor_id=actor_id,
            feedback=feedback,
        )

    def reject(
        self,
        approval_id: str,
        *,
        actor_type: str,
        actor_id: str,
        feedback: str | None = None,
    ) -> ApprovalRequest:
        """Reject a pending approval gate."""
        return self.resolve(
            approval_id,
            decision=ApprovalStatus.REJECTED,
            actor_type=actor_type,
            actor_id=actor_id,
            feedback=feedback,
        )

    def request_changes(
        self,
        approval_id: str,
        *,
        actor_type: str,
        actor_id: str,
        feedback: str,
    ) -> ApprovalRequest:
        """Request changes on a pending approval gate with feedback."""
        return self.resolve(
            approval_id,
            decision=ApprovalStatus.CHANGES_REQUESTED,
            actor_type=actor_type,
            actor_id=actor_id,
            feedback=feedback,
        )

    def cancel_pending_for_workflow(
        self,
        workflow_id: str,
        *,
        actor_type: str,
        actor_id: str,
        reason: str = "workflow cancelled",
    ) -> list[ApprovalRequest]:
        """Cancel any obsolete pending approvals when a workflow is cancelled."""
        cancelled: list[ApprovalRequest] = []
        run = self._store.get_workflow_run(workflow_id)
        for pending in self.get_pending_approvals(workflow_id):
            new_status, record = WorkflowStateMachine.transition_approval(
                pending.status,
                ApprovalStatus.CANCELLED,
                workflow_id=workflow_id,
                stage_id=pending.stage_id,
                actor_type=actor_type,
                actor_id=actor_id,
                reason=reason,
                idempotent=True,
            )
            if record is None:
                continue
            pending.status = new_status
            pending.resolved_at = utc_now()
            pending.resolved_by = actor_id
            pending.feedback = reason
            evt = self._events.build_event(
                workflow_id=workflow_id,
                project_id=run.project_id if run else None,
                stage_id=pending.stage_id,
                event_type="approval.cancelled",
                actor_type=actor_type,
                actor_id=actor_id,
                safe_metadata={"approval_id": pending.approval_id, "reason": reason},
            )
            self._store.resolve_approval_tx(pending, event=evt)
            self._events.publish_to_sse(evt, message=f"Approval '{pending.approval_id}' cancelled")
            cancelled.append(pending)
        return cancelled


__all__ = ["ApprovalManager"]
