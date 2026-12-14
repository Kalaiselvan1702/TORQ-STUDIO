"""Public FactoryOrchestrator facade governing TORQ STUDIO workflows."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from torq_studio.config import StudioSettings
from torq_studio.errors import WorkflowError
from torq_studio.orchestration.approval_manager import ApprovalManager
from torq_studio.orchestration.dependency_resolver import TaskDependencyResolver
from torq_studio.orchestration.events import EVENT_WORKFLOW_CREATED, WorkflowEventBus
from torq_studio.orchestration.models import (
    ApprovalRequest,
    ApprovalStatus,
    Project,
    ProjectStatus,
    WorkflowDefinition,
    WorkflowEvent,
    WorkflowRun,
    WorkflowStage,
    WorkItem,
)
from torq_studio.orchestration.recovery import RecoveryManager, WorkflowRecoveryReport
from torq_studio.orchestration.scheduler import AgentScheduler
from torq_studio.orchestration.workflow_engine import WorkflowEngine
from torq_studio.persistence.artifact_store import ArtifactEnvelope, ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore
from torq_studio.recovery.engine import SelfHealingRecoveryEngine

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Sequence

    from torq_studio.runtime.registry import AgentRegistry


class FactoryOrchestrator:
    """Sole orchestrator authority for creating, running, approving, and recovering workflows."""

    def __init__(
        self,
        *,
        settings: StudioSettings | None = None,
        store: FactoryStore | None = None,
        artifact_store: ArtifactStore | None = None,
        registry: AgentRegistry | None = None,
        event_bus: WorkflowEventBus | None = None,
        approval_manager: ApprovalManager | None = None,
        scheduler: AgentScheduler | None = None,
        workflow_engine: WorkflowEngine | None = None,
        recovery_manager: RecoveryManager | None = None,
    ) -> None:
        from torq_studio.runtime.registry import AgentRegistry as _AgentRegistry

        self.settings = settings or StudioSettings()
        self.store = store or FactoryStore(settings=self.settings)
        self.artifact_store = artifact_store or ArtifactStore(self.store, settings=self.settings)
        self.registry = registry or _AgentRegistry()
        self.event_bus = event_bus or WorkflowEventBus(self.store)
        self.approval_manager = approval_manager or ApprovalManager(
            self.store, self.artifact_store, self.event_bus
        )
        self.scheduler = scheduler or AgentScheduler(
            self.registry, self.store, self.event_bus, self.settings
        )
        self.workflow_engine = workflow_engine or WorkflowEngine(
            self.store,
            self.artifact_store,
            self.approval_manager,
            self.scheduler,
            self.event_bus,
            settings=self.settings,
        )
        self.recovery_manager = recovery_manager or RecoveryManager(
            self.store, self.approval_manager, self.event_bus
        )
        self.self_healing = SelfHealingRecoveryEngine(self.store, self.event_bus)

    # ── Projects ──────────────────────────────────────────────────────

    def create_project(
        self,
        *,
        name: str,
        workspace_root: str,
        description: str = "",
        repository_path: str | None = None,
        project_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Project:
        """Register and persist an independent TORQ STUDIO project."""
        kwargs: dict[str, Any] = {
            "name": name,
            "workspace_root": workspace_root,
            "description": description,
            "repository_path": repository_path,
            "metadata": metadata or {},
        }
        if project_id is not None:
            kwargs["project_id"] = project_id
        project = Project(**kwargs)
        return self.store.save_project(project)

    def get_project(self, project_id: str) -> Project | None:
        """Retrieve a persisted project by ID."""
        return self.store.get_project(project_id)

    # ── Workflows ─────────────────────────────────────────────────────

    def create_workflow(
        self,
        *,
        project_id: str,
        definition: WorkflowDefinition,
        work_items: Sequence[WorkItem] = (),
        workflow_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        actor_type: str = "user",
        actor_id: str = "user",
    ) -> WorkflowRun:
        """Create and atomically persist a workflow run, its stages, and work items."""
        project = self.store.get_project(project_id)
        if project is None:
            raise WorkflowError(f"Project '{project_id}' not found.")
        if project.status != ProjectStatus.ACTIVE:
            raise WorkflowError(
                f"Cannot create workflow for archived or inactive project '{project_id}'."
            )
        if not definition.enabled:
            raise WorkflowError(
                f"WorkflowDefinition '{definition.workflow_definition_id}' is disabled."
            )

        self.store.save_workflow_definition(definition)
        run_kwargs: dict[str, Any] = {
            "project_id": project_id,
            "workflow_definition_id": definition.workflow_definition_id,
            "metadata": metadata or {},
        }
        if workflow_id is not None:
            run_kwargs["workflow_id"] = workflow_id
        run = WorkflowRun(**run_kwargs)

        stages = [
            WorkflowStage(
                stage_id=sd.stage_id,
                workflow_id=run.workflow_id,
                name=sd.name,
                description=sd.description,
                sequence=sd.sequence,
                assigned_agent_id=sd.assigned_agent_id,
                depends_on=list(sd.depends_on),
                requires_approval=sd.requires_approval,
            )
            for sd in definition.stages
        ]
        TaskDependencyResolver.validate_and_order_stages(stages)

        normalized_items: list[WorkItem] = []
        stage_ids = {s.stage_id for s in stages}
        for wi in work_items:
            copied = wi.model_copy(update={"workflow_id": run.workflow_id})
            if copied.stage_id not in stage_ids:
                raise WorkflowError(
                    f"WorkItem '{copied.work_item_id}' references unknown stage "
                    f"'{copied.stage_id}'."
                )
            normalized_items.append(copied)

        # Validate per-stage work-item DAGs before persisting
        for sid in stage_ids:
            stage_wi = [wi for wi in normalized_items if wi.stage_id == sid]
            if stage_wi:
                TaskDependencyResolver.validate_and_order(stage_wi)

        created_evt = self.event_bus.build_event(
            workflow_id=run.workflow_id,
            project_id=project_id,
            event_type=EVENT_WORKFLOW_CREATED,
            actor_type=actor_type,
            actor_id=actor_id,
            safe_metadata={
                "workflow_definition_id": definition.workflow_definition_id,
                "stage_count": len(stages),
                "work_item_count": len(normalized_items),
            },
        )
        self.store.create_workflow_bundle(
            run,
            stages,
            normalized_items,
            initial_events=[created_evt],
        )
        self.event_bus.publish_to_sse(
            created_evt, message=f"Workflow '{run.workflow_id}' created"
        )
        return run

    def get_workflow(self, workflow_id: str) -> WorkflowRun | None:
        """Retrieve a workflow run by ID."""
        return self.store.get_workflow_run(workflow_id)

    def get_stages(self, workflow_id: str) -> list[WorkflowStage]:
        """Retrieve ordered stages for a workflow run."""
        return self.store.get_stages(workflow_id)

    def get_work_items(
        self,
        workflow_id: str,
        stage_id: str | None = None,
    ) -> list[WorkItem]:
        """Retrieve work items for a workflow run."""
        return self.store.get_work_items(workflow_id, stage_id=stage_id)

    async def start_workflow(
        self,
        workflow_id: str,
        *,
        actor_type: str = "user",
        actor_id: str = "user",
        cancellation_event: asyncio.Event | None = None,
    ) -> WorkflowRun:
        """Start executing a workflow run."""
        return await self.workflow_engine.start_or_resume(
            workflow_id,
            actor_type=actor_type,
            actor_id=actor_id,
            cancellation_event=cancellation_event,
            is_resume=False,
        )

    def pause_workflow(
        self,
        workflow_id: str,
        *,
        actor_type: str = "user",
        actor_id: str = "user",
        reason: str = "paused by user",
    ) -> WorkflowRun:
        """Pause a workflow run cleanly."""
        self.workflow_engine.request_pause(workflow_id)
        return self.workflow_engine.pause_workflow(
            workflow_id,
            actor_type=actor_type,
            actor_id=actor_id,
            reason=reason,
        )

    async def resume_workflow(
        self,
        workflow_id: str,
        *,
        actor_type: str = "user",
        actor_id: str = "user",
        cancellation_event: asyncio.Event | None = None,
    ) -> WorkflowRun:
        """Resume a paused or approved workflow run."""
        return await self.workflow_engine.start_or_resume(
            workflow_id,
            actor_type=actor_type,
            actor_id=actor_id,
            cancellation_event=cancellation_event,
            is_resume=True,
        )

    def inspect_retry_eligibility(
        self,
        workflow_id: str,
        stage_id: str,
    ) -> dict[str, Any]:
        """Inspect failure diagnostics and automatic/manual retry eligibility."""
        return self.workflow_engine.inspect_retry_eligibility(workflow_id, stage_id)

    def retry_failed_stage(
        self,
        workflow_id: str,
        stage_id: str,
        *,
        actor_type: str = "user",
        actor_id: str = "user",
        reason: str | None = None,
        manual_recovery: bool = False,
        confirmed: bool = False,
        idempotency_key: str | None = None,
    ) -> tuple[WorkflowRun, WorkflowStage]:
        """Reset a failed stage to READY for bounded retry or confirmed manual recovery."""
        return self.workflow_engine.retry_failed_stage(
            workflow_id,
            stage_id,
            actor_type=actor_type,
            actor_id=actor_id,
            reason=reason,
            manual_recovery=manual_recovery,
            confirmed=confirmed,
            idempotency_key=idempotency_key,
        )

    def cancel_workflow(
        self,
        workflow_id: str,
        *,
        actor_type: str = "user",
        actor_id: str = "user",
        reason: str = "cancelled by user",
    ) -> WorkflowRun:
        """Cancel a workflow run and all pending stages/items/approvals."""
        return self.workflow_engine.cancel_workflow(
            workflow_id,
            actor_type=actor_type,
            actor_id=actor_id,
            reason=reason,
        )

    # ── Approvals ─────────────────────────────────────────────────────

    def approve_stage(
        self,
        approval_id: str,
        *,
        actor_id: str,
        actor_type: str = "user",
        feedback: str | None = None,
    ) -> tuple[ApprovalRequest, WorkflowRun]:
        """Approve a pending stage approval gate."""
        return self.workflow_engine.handle_approval_decision(
            approval_id=approval_id,
            decision=ApprovalStatus.APPROVED,
            actor_type=actor_type,
            actor_id=actor_id,
            feedback=feedback,
        )

    def reject_stage(
        self,
        approval_id: str,
        *,
        actor_id: str,
        actor_type: str = "user",
        feedback: str | None = None,
    ) -> tuple[ApprovalRequest, WorkflowRun]:
        """Reject a pending stage approval gate and block downstream execution."""
        return self.workflow_engine.handle_approval_decision(
            approval_id=approval_id,
            decision=ApprovalStatus.REJECTED,
            actor_type=actor_type,
            actor_id=actor_id,
            feedback=feedback,
        )

    def request_stage_changes(
        self,
        approval_id: str,
        *,
        actor_id: str,
        feedback: str,
        actor_type: str = "user",
    ) -> tuple[ApprovalRequest, WorkflowRun]:
        """Request changes on a stage approval gate so a revised artifact version is generated."""
        return self.workflow_engine.handle_approval_decision(
            approval_id=approval_id,
            decision=ApprovalStatus.CHANGES_REQUESTED,
            actor_type=actor_type,
            actor_id=actor_id,
            feedback=feedback,
        )

    # ── Queries & Recovery ────────────────────────────────────────────

    def get_workflow_events(self, workflow_id: str) -> list[WorkflowEvent]:
        """Return persisted audit events for a workflow."""
        return self.store.get_workflow_events(workflow_id)

    def get_pending_approvals(self, workflow_id: str | None = None) -> list[ApprovalRequest]:
        """Return pending human approval requests."""
        return self.approval_manager.get_pending_approvals(workflow_id)

    def get_artifacts(
        self,
        *,
        workflow_id: str | None = None,
        stage_id: str | None = None,
        latest_only: bool = True,
    ) -> list[ArtifactEnvelope]:
        """Return persisted artifacts."""
        return self.artifact_store.list_artifacts(
            workflow_id=workflow_id,
            stage_id=stage_id,
            latest_only=latest_only,
        )

    def recover_on_startup(self) -> list[WorkflowRecoveryReport]:
        """Inspect all non-terminal persisted workflows after restart."""
        return self.recovery_manager.recover_all()


__all__ = ["FactoryOrchestrator"]
