"""Deterministic sequential workflow execution engine for TORQ STUDIO."""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

from torq_studio.config import StudioSettings
from torq_studio.errors import (
    ApprovalRequiredError,
    ConcurrencyError,
    RetryBudgetExhaustedError,
    WorkflowError,
    WorkflowTransitionError,
    WorkspaceSecurityError,
)
from torq_studio.orchestration.dependency_resolver import TaskDependencyResolver
from torq_studio.orchestration.events import (
    EVENT_ARTIFACT_CREATED,
    EVENT_STAGE_BLOCKED,
    EVENT_STAGE_COMPLETED,
    EVENT_STAGE_FAILED,
    EVENT_STAGE_MANUAL_RECOVERY_COMPLETED,
    EVENT_STAGE_MANUAL_RECOVERY_REQUESTED,
    EVENT_STAGE_RETRIED,
    EVENT_STAGE_RETRY_REQUESTED,
    EVENT_STAGE_STARTED,
    EVENT_WORK_ITEM_COMPLETED,
    EVENT_WORK_ITEM_FAILED,
    EVENT_WORK_ITEM_READY,
    EVENT_WORK_ITEM_STARTED,
    EVENT_WORKFLOW_CANCELLED,
    EVENT_WORKFLOW_COMPLETED,
    EVENT_WORKFLOW_FAILED,
    EVENT_WORKFLOW_PAUSED,
    EVENT_WORKFLOW_RESUMED,
    EVENT_WORKFLOW_STARTED,
    WorkflowEventBus,
)
from torq_studio.orchestration.models import (
    ApprovalRequest,
    ApprovalStatus,
    ApprovalType,
    ProjectStatus,
    StageStatus,
    WorkflowRun,
    WorkflowStage,
    WorkflowStatus,
    WorkItem,
    WorkItemStatus,
    utc_now,
)
from torq_studio.recovery.engine import SelfHealingRecoveryEngine
from torq_studio.orchestration.state_machine import (
    TERMINAL_WORKFLOW_STATES,
    WorkflowStateMachine,
)
from torq_studio.runtime.contracts import AgentContextItem, AgentStatus
from torq_studio.runtime.executor import ExecutionCancelledError

if TYPE_CHECKING:
    from torq_studio.concurrency.controller import ConcurrencyController
    from torq_studio.development.execution_manager import DeveloperExecutionManager
    from torq_studio.orchestration.approval_manager import ApprovalManager
    from torq_studio.orchestration.scheduler import AgentScheduler
    from torq_studio.persistence.artifact_store import ArtifactEnvelope, ArtifactStore
    from torq_studio.persistence.factory_store import FactoryStore
    from torq_studio.quality.quality_workflow import QualityWorkflowCoordinator
    from torq_studio.workflows.composition import WorkflowCompositionService


class WorkflowEngine:
    """Coordinates sequential stage execution, approvals, pause/resume, and cancellation."""

    def __init__(
        self,
        store: FactoryStore,
        artifact_store: ArtifactStore,
        approval_manager: ApprovalManager,
        scheduler: AgentScheduler,
        event_bus: WorkflowEventBus,
        *,
        developer_manager: DeveloperExecutionManager | None = None,
        quality_coordinator: QualityWorkflowCoordinator | None = None,
        composition_service: WorkflowCompositionService | None = None,
        concurrency_controller: ConcurrencyController | None = None,
        settings: StudioSettings | None = None,
    ) -> None:
        self._store = store
        self._artifact_store = artifact_store
        self._approvals = approval_manager
        self._scheduler = scheduler
        self._events = event_bus
        self._developer_manager = developer_manager
        self._quality_coordinator = quality_coordinator
        self._composition_service = composition_service
        self._concurrency_controller = concurrency_controller
        self._settings = settings or StudioSettings()
        self._pause_flags: set[str] = set()
        self._retry_guard_lock = threading.Lock()
        self._processed_retry_keys: dict[tuple[str, str, str], tuple[str, int, int]] = {}

    def _get_composition_service(self) -> WorkflowCompositionService:
        if self._composition_service is None:
            from torq_studio.workflows.composition import WorkflowCompositionService

            self._composition_service = WorkflowCompositionService(
                store=self._store,
                artifact_store=self._artifact_store,
                approval_manager=self._approvals,
                event_bus=self._events,
            )
        return self._composition_service

    def request_pause(self, workflow_id: str) -> None:
        """Signal an in-flight workflow run to pause at the next safe boundary."""
        self._pause_flags.add(workflow_id)

    def _require_run(self, workflow_id: str) -> WorkflowRun:
        run = self._store.get_workflow_run(workflow_id)
        if run is None:
            raise WorkflowError(
                f"Workflow run '{workflow_id}' not found.",
                workflow_id=workflow_id,
                safe_detail="workflow not found",
            )
        return run

    def _transition_run(
        self,
        run: WorkflowRun,
        target: WorkflowStatus,
        *,
        actor_type: str,
        actor_id: str,
        reason: str,
        event_type: str | None = None,
        idempotent: bool = False,
    ) -> WorkflowRun:
        new_status, record = WorkflowStateMachine.transition_workflow(
            run.status,
            target,
            workflow_id=run.workflow_id,
            actor_type=actor_type,
            actor_id=actor_id,
            reason=reason,
            idempotent=idempotent,
        )
        if record is None:
            return run
        run.status = new_status
        now = utc_now()
        if new_status == WorkflowStatus.RUNNING and run.started_at is None:
            run.started_at = now
        elif new_status == WorkflowStatus.PAUSED:
            run.paused_at = now
        elif new_status == WorkflowStatus.CANCELLED:
            run.cancelled_at = now
        elif new_status in {WorkflowStatus.COMPLETED, WorkflowStatus.FAILED}:
            run.completed_at = now

        evt = (
            self._events.build_event(
                workflow_id=run.workflow_id,
                project_id=run.project_id,
                stage_id=run.current_stage_id,
                event_type=event_type,
                actor_type=actor_type,
                actor_id=actor_id,
                safe_metadata={
                    "previous_state": record.previous_state,
                    "new_state": record.new_state,
                    "reason": reason,
                },
            )
            if event_type
            else None
        )
        self._store.update_workflow_run(run, event=evt)
        if evt is not None:
            self._events.publish_to_sse(evt, message=f"Workflow {new_status.value}: {reason}")
        return run

    def _transition_stage(
        self,
        stage: WorkflowStage,
        project_id: str,
        target: StageStatus,
        *,
        actor_type: str,
        actor_id: str,
        reason: str,
        event_type: str | None = None,
        idempotent: bool = False,
    ) -> WorkflowStage:
        new_status, record = WorkflowStateMachine.transition_stage(
            stage.status,
            target,
            workflow_id=stage.workflow_id,
            stage_id=stage.stage_id,
            actor_type=actor_type,
            actor_id=actor_id,
            reason=reason,
            idempotent=idempotent,
        )
        if record is None:
            return stage
        stage.status = new_status
        now = utc_now()
        if new_status == StageStatus.RUNNING and stage.started_at is None:
            stage.started_at = now
        elif new_status in {StageStatus.SUCCEEDED, StageStatus.FAILED, StageStatus.CANCELLED}:
            stage.completed_at = now
        elif new_status == StageStatus.READY:
            stage.completed_at = None

        evt = (
            self._events.build_event(
                workflow_id=stage.workflow_id,
                project_id=project_id,
                stage_id=stage.stage_id,
                event_type=event_type,
                actor_type=actor_type,
                actor_id=actor_id,
                safe_metadata={
                    "previous_state": record.previous_state,
                    "new_state": record.new_state,
                    "reason": reason,
                },
            )
            if event_type
            else None
        )
        self._store.update_stage(stage, event=evt)
        if evt is not None:
            self._events.publish_to_sse(evt, message=f"Stage '{stage.stage_id}' {new_status.value}")
        return stage

    def _transition_work_item(
        self,
        item: WorkItem,
        project_id: str,
        target: WorkItemStatus,
        *,
        actor_type: str,
        actor_id: str,
        reason: str,
        event_type: str | None = None,
    ) -> WorkItem:
        new_status, record = WorkflowStateMachine.transition_work_item(
            item.status,
            target,
            workflow_id=item.workflow_id,
            stage_id=item.stage_id,
            work_item_id=item.work_item_id,
            actor_type=actor_type,
            actor_id=actor_id,
            reason=reason,
        )
        if record is None:
            return item
        item.status = new_status
        if new_status in {
            WorkItemStatus.SUCCEEDED,
            WorkItemStatus.FAILED,
            WorkItemStatus.CANCELLED,
        }:
            item.completed_at = utc_now()
        self._store.save_work_item(item)
        if event_type:
            self._events.emit(
                workflow_id=item.workflow_id,
                project_id=project_id,
                stage_id=item.stage_id,
                work_item_id=item.work_item_id,
                event_type=event_type,
                actor_type=actor_type,
                actor_id=actor_id,
                safe_metadata={
                    "previous_state": record.previous_state,
                    "new_state": record.new_state,
                    "reason": reason,
                },
                message=f"WorkItem '{item.title}' -> {new_status.value}",
            )
        return item

    def _build_stage_context(
        self,
        run: WorkflowRun,
        stage: WorkflowStage,
        *,
        feedback: str | None = None,
    ) -> list[AgentContextItem]:
        """Collect referenced input artifacts and any review feedback as context items."""
        items: list[AgentContextItem] = []
        seen_ids: set[str] = set()
        artifact_ids = list(stage.input_artifact_ids)
        for dep_id in stage.depends_on:
            for st in self._store.get_stages(run.workflow_id):
                if st.stage_id == dep_id:
                    artifact_ids.extend(st.output_artifact_ids)

        for art_id in artifact_ids:
            if art_id in seen_ids:
                continue
            seen_ids.add(art_id)
            env = self._artifact_store.get_artifact(art_id)
            if env is not None:
                items.append(
                    AgentContextItem(
                        source_type="artifact",
                        source_ref=f"{env.artifact_id}@v{env.version}",
                        title=f"{env.artifact_type} (v{env.version})",
                        content=env.content,
                        contains_code=False,
                        metadata={
                            "artifact_id": env.artifact_id,
                            "version": str(env.version),
                            "artifact_type": env.artifact_type,
                            "approval_status": env.approval_status,
                            "producer_agent_id": env.producer_agent_id,
                            "content_hash": env.content_hash,
                        },
                    )
                )

        if feedback:
            items.append(
                AgentContextItem(
                    source_type="approval_feedback",
                    source_ref=f"{run.workflow_id}/{stage.stage_id}",
                    title="Human Change Request Feedback",
                    content=feedback,
                    contains_code=False,
                )
            )
        return items

    def _hydrate_dispatch_work_item(
        self,
        run: WorkflowRun,
        stage: WorkflowStage,
        item: WorkItem,
        *,
        feedback: str | None = None,
    ) -> WorkItem:
        """Return an in-memory copy of ``item`` enriched with latest upstream artifact refs."""
        dispatch_item = item.model_copy(deep=True)
        upstream_ids: list[str] = list(stage.input_artifact_ids)
        stages_by_id = {st.stage_id: st for st in self._store.get_stages(run.workflow_id)}
        for dep_id in stage.depends_on:
            dep_stage = stages_by_id.get(dep_id)
            if dep_stage is not None:
                upstream_ids.extend(dep_stage.output_artifact_ids)

        seen: set[str] = set()
        for art_id in upstream_ids:
            if art_id in seen:
                continue
            seen.add(art_id)
            env = self._artifact_store.get_artifact(art_id)
            if env is None:
                continue
            ref_payload = {
                "artifact_id": env.artifact_id,
                "version": env.version,
                "artifact_type": env.artifact_type,
                "producer_agent_id": env.producer_agent_id,
                "content_hash": env.content_hash,
                "approval_status": env.approval_status,
            }
            if env.artifact_type == "requirements_specification":
                try:
                    parsed = json.loads(env.content)
                except json.JSONDecodeError:
                    parsed = None
                if isinstance(parsed, dict):
                    dispatch_item.input_payload["requirements_spec"] = parsed
                    dispatch_item.input_payload["requirements_artifact_ref"] = ref_payload
                    dispatch_item.input_payload["expected_requirements_version"] = env.version
            elif env.artifact_type == "architecture_specification":
                try:
                    parsed = json.loads(env.content)
                except json.JSONDecodeError:
                    parsed = None
                if isinstance(parsed, dict):
                    dispatch_item.input_payload["architecture_spec"] = parsed
                    dispatch_item.input_payload["architecture_artifact_ref"] = ref_payload
                    dispatch_item.input_payload["expected_architecture_version"] = env.version
            elif env.artifact_type == "engineering_plan":
                try:
                    parsed = json.loads(env.content)
                except json.JSONDecodeError:
                    parsed = None
                if isinstance(parsed, dict):
                    dispatch_item.input_payload["engineering_plan_spec"] = parsed
                    dispatch_item.input_payload["engineering_plan_artifact_ref"] = ref_payload
                    dispatch_item.input_payload["expected_engineering_plan_version"] = env.version

        if stage.output_artifact_ids:
            prev_env = self._artifact_store.get_artifact(stage.output_artifact_ids[-1])
            if prev_env is not None:
                dispatch_item.input_payload["previous_artifact_ref"] = {
                    "artifact_id": prev_env.artifact_id,
                    "version": prev_env.version,
                    "artifact_type": prev_env.artifact_type,
                    "producer_agent_id": prev_env.producer_agent_id,
                    "content_hash": prev_env.content_hash,
                    "approval_status": prev_env.approval_status,
                }

        if feedback:
            dispatch_item.input_payload["revision_feedback"] = feedback

        return dispatch_item

    def _update_completion_readiness_metadata(self, run: WorkflowRun) -> None:
        """Annotate completed planning or development workflows with honest handoff state."""
        tmpl = run.metadata.get("workflow_template")
        if tmpl == "software_implementation":
            self._finalize_development_summary(run)
            return
        if tmpl == "full_sdlc":
            if not run.metadata.get("development_summary_artifact_id"):
                self._finalize_development_summary(run)
            return
        if tmpl != "initial_software_planning":
            return

        artifacts = self._artifact_store.list_artifacts(
            workflow_id=run.workflow_id, latest_only=True
        )
        by_type = {env.artifact_type: env for env in artifacts}
        approved_summary = {
            atype: {
                "artifact_id": env.artifact_id,
                "version": env.version,
                "approval_status": env.approval_status,
                "producer_agent_id": env.producer_agent_id,
            }
            for atype, env in by_type.items()
        }
        run.metadata["approved_artifacts"] = approved_summary

        req_env = by_type.get("requirements_specification")
        arch_env = by_type.get("architecture_specification")
        plan_env = by_type.get("engineering_plan")
        all_approved = (
            req_env is not None
            and arch_env is not None
            and plan_env is not None
            and req_env.approval_status == ApprovalStatus.APPROVED.value
            and arch_env.approval_status == ApprovalStatus.APPROVED.value
            and plan_env.approval_status == ApprovalStatus.APPROVED.value
        )

        plan_ready = False
        if plan_env is not None:
            try:
                plan_data = json.loads(plan_env.content)
                readiness = plan_data.get("readiness_report") or {}
                plan_ready = bool(readiness.get("ready_for_developer_execution", False))
            except (json.JSONDecodeError, TypeError, AttributeError):
                plan_ready = False

        phase_5_ready = bool(all_approved and plan_ready)
        run.metadata["phase_5_ready"] = phase_5_ready
        run.metadata["readiness_status"] = (
            "ready_for_phase_5_development"
            if phase_5_ready
            else "blocked_unresolved_planning_items"
        )

    def _finalize_development_summary(self, run: WorkflowRun) -> None:
        """Persist final Phase 6 Code Review & QA handoff summary on development completion."""
        from torq_studio.development.contracts import (
            DeveloperExecutionReport,
            DevelopmentExecutionSummary,
        )

        is_full_sdlc = run.metadata.get("workflow_template") == "full_sdlc"
        items = self._store.get_work_items(
            run.workflow_id,
            stage_id="implementation" if is_full_sdlc else None,
        )
        completed = [
            str(wi.input_payload.get("task_id", wi.work_item_id))
            for wi in items
            if wi.status == WorkItemStatus.SUCCEEDED
        ]
        failed = [
            str(wi.input_payload.get("task_id", wi.work_item_id))
            for wi in items
            if wi.status == WorkItemStatus.FAILED
        ]
        blocked = [
            str(wi.input_payload.get("task_id", wi.work_item_id))
            for wi in items
            if wi.status not in {WorkItemStatus.SUCCEEDED, WorkItemStatus.FAILED}
        ]
        changed: set[str] = set()
        created: set[str] = set()
        outcomes: dict[str, str] = {}
        unresolved: list[str] = []
        limitations: list[str] = []

        rpts = self._artifact_store.list_artifacts(
            workflow_id=run.workflow_id,
            artifact_type="developer_execution_report",
            latest_only=True,
        )
        for env in rpts:
            rpt = DeveloperExecutionReport.model_validate(json.loads(env.content))
            changed.update(rpt.changed_files)
            created.update(rpt.created_files)
            outcomes[rpt.task_id] = rpt.status.value
            unresolved.extend(rpt.failure_details)
            limitations.extend(rpt.known_limitations)

        ready = len(failed) == 0 and len(blocked) == 0 and len(completed) == len(items)
        summary = DevelopmentExecutionSummary(
            project_id=run.project_id,
            workflow_id=run.workflow_id,
            engineering_plan_artifact_id=str(
                run.metadata.get("engineering_plan_artifact_id", "unknown")
            ),
            engineering_plan_version=int(run.metadata.get("engineering_plan_version", 1)),
            completed_tasks=completed,
            failed_tasks=failed,
            blocked_tasks=blocked,
            changed_files=sorted(changed),
            created_files=sorted(created),
            validation_outcomes=outcomes,
            unresolved_issues=unresolved,
            deferred_work=[],
            known_limitations=sorted(set(limitations)),
            handoff_status="awaiting_phase_6_review_and_qa" if ready else "failed",
            ready_for_phase_6_review=ready,
        )
        sum_env = self._artifact_store.create_artifact(
            project_id=run.project_id,
            workflow_id=run.workflow_id,
            stage_id=run.current_stage_id
            or (
                "implementation"
                if run.metadata.get("workflow_template") == "full_sdlc"
                else "software_implementation"
            ),
            artifact_type="development_execution_summary",
            producer_agent_id="developer_agent",
            content=json.dumps(summary.model_dump(mode="json"), indent=2, sort_keys=True),
            content_format="json",
            validation_status="valid",
        )
        run.metadata["awaiting_phase_6_review_and_qa"] = ready
        run.metadata["ready_for_phase_6_review"] = ready
        run.metadata["handoff_status"] = summary.handoff_status
        run.metadata["development_summary_artifact_id"] = sum_env.artifact_id

    def _persist_work_item_artifact(
        self,
        *,
        project_id: str,
        stage: WorkflowStage,
        item: WorkItem,
        content_dict: dict[str, object],
        validation_status: str,
    ) -> ArtifactEnvelope:
        content_json = json.dumps(content_dict, indent=2, sort_keys=True, default=str)
        existing = self._artifact_store.list_artifacts(
            workflow_id=stage.workflow_id,
            stage_id=stage.stage_id,
            artifact_type=item.artifact_type,
            latest_only=True,
        )
        if existing:
            env = self._artifact_store.create_revision(
                existing[0].artifact_id,
                producer_agent_id=item.assigned_agent_id,
                content=content_json,
                content_format="json",
                validation_status=validation_status,
                metadata={"work_item_id": item.work_item_id},
                reject_duplicate_content=False,
            )
        else:
            env = self._artifact_store.create_artifact(
                project_id=project_id,
                workflow_id=stage.workflow_id,
                stage_id=stage.stage_id,
                artifact_type=item.artifact_type,
                producer_agent_id=item.assigned_agent_id,
                content=content_json,
                content_format="json",
                validation_status=validation_status,
                metadata={"work_item_id": item.work_item_id},
            )
        self._events.emit(
            workflow_id=stage.workflow_id,
            project_id=project_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            event_type=EVENT_ARTIFACT_CREATED,
            actor_type="orchestrator",
            actor_id="artifact_store",
            safe_metadata={
                "artifact_id": env.artifact_id,
                "version": env.version,
                "artifact_type": env.artifact_type,
                "producer_agent_id": env.producer_agent_id,
                "validation_status": env.validation_status,
                "content_hash": env.content_hash,
            },
            message=f"Stored artifact {env.artifact_id} v{env.version}",
        )
        return env

    async def start_or_resume(
        self,
        workflow_id: str,
        *,
        actor_type: str = "user",
        actor_id: str = "system",
        cancellation_event: asyncio.Event | None = None,
        is_resume: bool = False,
    ) -> WorkflowRun:
        """Start a CREATED/READY workflow or resume a PAUSED/approved workflow."""
        self._pause_flags.discard(workflow_id)
        run = self._require_run(workflow_id)

        project = self._store.get_project(run.project_id)
        if project is None:
            raise WorkflowError(
                f"Project '{run.project_id}' for workflow '{workflow_id}' not found.",
                workflow_id=workflow_id,
            )
        if project.status != ProjectStatus.ACTIVE:
            raise WorkflowError(
                f"Cannot execute workflow '{workflow_id}' for archived or inactive project "
                f"'{run.project_id}'.",
                workflow_id=workflow_id,
            )

        if run.status in TERMINAL_WORKFLOW_STATES:
            raise WorkflowTransitionError(
                f"Cannot run workflow '{workflow_id}' in terminal state '{run.status.value}'.",
                workflow_id=workflow_id,
                from_state=run.status.value,
                to_state=WorkflowStatus.RUNNING.value,
            )

        if run.status == WorkflowStatus.WAITING_FOR_APPROVAL:
            pending = self._approvals.get_pending_approvals(workflow_id)
            if pending:
                raise WorkflowTransitionError(
                    f"Workflow '{workflow_id}' is blocked waiting for pending approval "
                    f"'{pending[0].approval_id}'.",
                    workflow_id=workflow_id,
                    from_state=run.status.value,
                    to_state=WorkflowStatus.RUNNING.value,
                )

        if run.status == WorkflowStatus.RECOVERY_REQUIRED:
            raise WorkflowTransitionError(
                f"Workflow '{workflow_id}' requires recovery before execution.",
                workflow_id=workflow_id,
                from_state=run.status.value,
                to_state=WorkflowStatus.RUNNING.value,
            )

        if run.status == WorkflowStatus.CREATED:
            run = self._transition_run(
                run,
                WorkflowStatus.READY,
                actor_type=actor_type,
                actor_id=actor_id,
                reason="workflow initialized",
            )

        if run.status != WorkflowStatus.RUNNING:
            evt_type = EVENT_WORKFLOW_RESUMED if is_resume else EVENT_WORKFLOW_STARTED
            reason = "workflow resumed" if is_resume else "workflow started"
            run = self._transition_run(
                run,
                WorkflowStatus.RUNNING,
                actor_type=actor_type,
                actor_id=actor_id,
                reason=reason,
                event_type=evt_type,
            )

        project = self._store.get_project(run.project_id)
        if project is None:
            raise WorkflowError(
                f"Project '{run.project_id}' for workflow '{workflow_id}' not found.",
                workflow_id=workflow_id,
            )

        stages = self._store.get_stages(workflow_id)
        TaskDependencyResolver.validate_and_order_stages(stages)

        # Retrieve latest change-request feedback if stage is re-running after CHANGES_REQUESTED
        change_feedback: dict[str, str] = {}
        for apr in self._approvals.get_approval_history(workflow_id):
            if apr.status == ApprovalStatus.CHANGES_REQUESTED and apr.feedback:
                change_feedback[apr.stage_id] = apr.feedback
            elif apr.status == ApprovalStatus.APPROVED:
                change_feedback.pop(apr.stage_id, None)

        step_count = 0
        max_steps = int(getattr(self._settings, "max_workflow_steps", 150) or 150)
        stage_timeout_limit = float(
            getattr(self._settings, "workflow_stage_timeout_seconds", 1800) or 1800
        )

        while True:
            step_count += 1
            if step_count > max_steps:
                err_text = f"Workflow '{workflow_id}' exceeded max_workflow_steps ({max_steps})."
                run.failure_reason = err_text
                return self._transition_run(
                    run,
                    WorkflowStatus.FAILED,
                    actor_type="orchestrator",
                    actor_id="workflow_engine",
                    reason=err_text,
                    event_type=EVENT_WORKFLOW_FAILED,
                )
            if cancellation_event is not None and cancellation_event.is_set():
                return self.cancel_workflow(
                    workflow_id,
                    actor_type=actor_type,
                    actor_id=actor_id,
                    reason="cancellation requested",
                )
            if workflow_id in self._pause_flags:
                self._pause_flags.discard(workflow_id)
                return self.pause_workflow(
                    workflow_id,
                    actor_type=actor_type,
                    actor_id=actor_id,
                    reason="pause requested",
                )

            stages = self._store.get_stages(workflow_id)
            if all(st.status == StageStatus.SUCCEEDED for st in stages):
                run.current_stage_id = None
                self._update_completion_readiness_metadata(run)
                return self._transition_run(
                    run,
                    WorkflowStatus.COMPLETED,
                    actor_type="orchestrator",
                    actor_id="workflow_engine",
                    reason="all workflow stages succeeded",
                    event_type=EVENT_WORKFLOW_COMPLETED,
                )

            # Prefer any already-RUNNING stage (on clean restart resume), else next ready stage
            active_stage = next((st for st in stages if st.status == StageStatus.RUNNING), None)
            if active_stage is None:
                ready_stages = TaskDependencyResolver.get_ready_stages(stages)
                if not ready_stages:
                    run.failure_reason = "No eligible stages remain before workflow completion."
                    return self._transition_run(
                        run,
                        WorkflowStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=run.failure_reason,
                        event_type=EVENT_WORKFLOW_FAILED,
                    )
                active_stage = ready_stages[0]

            run.current_stage_id = active_stage.stage_id
            run = self._store.update_workflow_run(run)

            if active_stage.status == StageStatus.PENDING:
                active_stage = self._transition_stage(
                    active_stage,
                    project.project_id,
                    StageStatus.READY,
                    actor_type="orchestrator",
                    actor_id="workflow_engine",
                    reason="dependencies satisfied",
                )
            if active_stage.status == StageStatus.READY:
                active_stage = self._transition_stage(
                    active_stage,
                    project.project_id,
                    StageStatus.RUNNING,
                    actor_type="orchestrator",
                    actor_id="workflow_engine",
                    reason="stage execution started",
                    event_type=EVENT_STAGE_STARTED,
                )

            stage_deadline = time.monotonic() + stage_timeout_limit

            stage_items = self._store.get_work_items(workflow_id, active_stage.stage_id)
            tmpl = run.metadata.get("workflow_template")
            if (
                tmpl == "full_sdlc"
                and active_stage.stage_id == "implementation"
                and not stage_items
            ):
                comp = self._get_composition_service()
                stage_items = comp.schedule_approved_implementation_tasks(workflow_id)
                run = self._require_run(workflow_id)
            if (
                tmpl in {"software_quality_delivery", "full_sdlc"}
                and active_stage.stage_id == "final_delivery"
            ):
                if self._quality_coordinator is None:
                    raise WorkflowError(
                        "Final delivery stage requires a configured QualityWorkflowCoordinator.",
                        workflow_id=workflow_id,
                        stage=active_stage.stage_id,
                    )
                await self._quality_coordinator.execute_final_delivery_stage(
                    project=project, run=run, stage=active_stage
                )
            elif (
                tmpl in {"software_quality_delivery", "full_sdlc"}
                and active_stage.stage_id == "documentation_approval"
            ):
                if self._quality_coordinator is None:
                    raise WorkflowError(
                        "Documentation approval stage requires QualityWorkflowCoordinator.",
                        workflow_id=workflow_id,
                        stage=active_stage.stage_id,
                    )
                doc_env = self._quality_coordinator.prepare_documentation_approval_gate(
                    project=project, run=run, stage=active_stage
                )
                if (
                    doc_env is not None
                    and doc_env.artifact_id not in active_stage.output_artifact_ids
                ):
                    active_stage.output_artifact_ids.append(doc_env.artifact_id)
                    self._store.update_stage(active_stage)

            if not stage_items and active_stage.assigned_agent_id:
                default_item = WorkItem(
                    work_item_id=f"wi-{uuid.uuid4().hex[:8]}",
                    workflow_id=workflow_id,
                    stage_id=active_stage.stage_id,
                    title=active_stage.name,
                    description=active_stage.description or active_stage.name,
                    assigned_agent_id=active_stage.assigned_agent_id,
                )
                self._store.save_work_item(default_item)
                stage_items = [default_item]

            TaskDependencyResolver.validate_and_order(stage_items)
            context_items = self._build_stage_context(
                run,
                active_stage,
                feedback=change_feedback.get(active_stage.stage_id),
            )

            use_parallel_impl = (
                active_stage.stage_id in {"implementation", "software_implementation"}
                and self._concurrency_controller is not None
                and self._concurrency_controller.policy.enabled
                and bool(stage_items)
                and any(wi.assigned_agent_id == "developer_agent" for wi in stage_items)
            )
            if use_parallel_impl:
                assert self._concurrency_controller is not None
                p_outcome = await self._concurrency_controller.execute_implementation_stage(
                    project=project,
                    run=run,
                    stage=active_stage,
                    pause_requested=lambda wf_id: wf_id in self._pause_flags,
                    cancellation_event=cancellation_event,
                )
                run = self._require_run(workflow_id)
                active_stage = next(
                    st
                    for st in self._store.get_stages(workflow_id)
                    if st.stage_id == active_stage.stage_id
                )
                run.metadata["concurrency_metrics"] = p_outcome.metrics.model_dump(mode="json")
                run.metadata["parallel_fallback_reasons"] = list(p_outcome.fallback_reasons)
                run.metadata["peak_concurrent_developers"] = (
                    p_outcome.metrics.peak_concurrent_developers
                )
                self._store.update_workflow_run(run)

                exec_mode_label = (
                    getattr(p_outcome, "execution_mode", None) or "sequential"
                )
                if p_outcome.cancelled:
                    return self.cancel_workflow(
                        workflow_id,
                        actor_type=actor_type,
                        actor_id=actor_id,
                        reason=p_outcome.failure_reason or f"{exec_mode_label} execution cancelled",
                    )
                if p_outcome.paused:
                    self._pause_flags.discard(workflow_id)
                    return self.pause_workflow(
                        workflow_id,
                        actor_type=actor_type,
                        actor_id=actor_id,
                        reason=p_outcome.failure_reason or f"{exec_mode_label} execution paused",
                    )
                if p_outcome.requires_human_attention:
                    self._approvals.create_approval_request(
                        workflow_id=workflow_id,
                        stage_id=active_stage.stage_id,
                        artifact_id=p_outcome.attention_artifact_id,
                        artifact_version=p_outcome.attention_artifact_version,
                        approval_type=ApprovalType.STAGE_GATE,
                        project_id=project.project_id,
                    )
                    self._transition_stage(
                        active_stage,
                        project.project_id,
                        StageStatus.WAITING_FOR_APPROVAL,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=(
                            p_outcome.attention_reason
                            or f"{exec_mode_label} conflict or intervention required"
                        ),
                    )
                    return self._transition_run(
                        run,
                        WorkflowStatus.WAITING_FOR_APPROVAL,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=(
                            p_outcome.attention_reason
                            or f"{exec_mode_label} conflict or intervention required"
                        ),
                    )
                if not p_outcome.succeeded:
                    err_text = (
                        p_outcome.failure_reason.strip()
                        if p_outcome.failure_reason and p_outcome.failure_reason.strip()
                        else f"{exec_mode_label} implementation failed"
                    )
                    self._transition_stage(
                        active_stage,
                        project.project_id,
                        StageStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=err_text,
                        event_type=EVENT_STAGE_FAILED,
                    )
                    self._block_dependent_stages(
                        workflow_id, project.project_id, active_stage.stage_id
                    )
                    run.failure_reason = err_text
                    return self._transition_run(
                        run,
                        WorkflowStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=err_text,
                        event_type=EVENT_WORKFLOW_FAILED,
                    )
                # Parallel implementation stage done; fall through to summary/completion

            while not use_parallel_impl:
                if cancellation_event is not None and cancellation_event.is_set():
                    return self.cancel_workflow(
                        workflow_id,
                        actor_type=actor_type,
                        actor_id=actor_id,
                        reason="cancellation requested",
                    )
                if workflow_id in self._pause_flags:
                    self._pause_flags.discard(workflow_id)
                    self._transition_stage(
                        active_stage,
                        project.project_id,
                        StageStatus.PAUSED,
                        actor_type=actor_type,
                        actor_id=actor_id,
                        reason="workflow paused",
                    )
                    return self.pause_workflow(
                        workflow_id,
                        actor_type=actor_type,
                        actor_id=actor_id,
                        reason="pause requested",
                    )

                stage_items = self._store.get_work_items(workflow_id, active_stage.stage_id)
                newly_blocked = TaskDependencyResolver.propagate_failures(stage_items)
                for blocked_item in newly_blocked:
                    self._store.save_work_item(blocked_item)

                if all(wi.status == WorkItemStatus.SUCCEEDED for wi in stage_items):
                    break

                ready_items = TaskDependencyResolver.get_ready_items(stage_items)
                if not ready_items:
                    # Stage failed or blocked
                    fail_msg = f"Stage '{active_stage.stage_id}' cannot proceed; work items failed."
                    self._transition_stage(
                        active_stage,
                        project.project_id,
                        StageStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=fail_msg,
                        event_type=EVENT_STAGE_FAILED,
                    )
                    self._block_dependent_stages(
                        workflow_id, project.project_id, active_stage.stage_id
                    )
                    run.failure_reason = fail_msg
                    return self._transition_run(
                        run,
                        WorkflowStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=fail_msg,
                        event_type=EVENT_WORKFLOW_FAILED,
                    )

                next_item = ready_items[0]
                if next_item.status == WorkItemStatus.PENDING:
                    next_item = self._transition_work_item(
                        next_item,
                        project.project_id,
                        WorkItemStatus.READY,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason="dependencies satisfied",
                        event_type=EVENT_WORK_ITEM_READY,
                    )
                if next_item.status == WorkItemStatus.READY:
                    next_item = self._transition_work_item(
                        next_item,
                        project.project_id,
                        WorkItemStatus.RUNNING,
                        actor_type="scheduler",
                        actor_id="sequential_scheduler",
                        reason="dispatched to agent",
                        event_type=EVENT_WORK_ITEM_STARTED,
                    )

                dispatch_item = self._hydrate_dispatch_work_item(
                    run,
                    active_stage,
                    next_item,
                    feedback=change_feedback.get(active_stage.stage_id),
                )
                quality_managed_stages = {
                    "code_review",
                    "qa_testing",
                    "conditional_debugging",
                    "remediation",
                    "re_review_retest",
                    "documentation",
                }
                if active_stage.stage_id in quality_managed_stages and (
                    run.metadata.get("workflow_template")
                    in {"software_quality_delivery", "full_sdlc"}
                    or self._quality_coordinator is not None
                ):
                    if self._quality_coordinator is None:
                        raise WorkflowError(
                            f"Quality stage '{active_stage.stage_id}' requires a configured "
                            "QualityWorkflowCoordinator.",
                            workflow_id=workflow_id,
                            stage=active_stage.stage_id,
                        )
                    try:
                        directive = await self._quality_coordinator.execute_stage_item(
                            project=project,
                            run=run,
                            stage=active_stage,
                            item=dispatch_item,
                            stage_items=stage_items,
                            cancellation_event=cancellation_event,
                        )
                    except ExecutionCancelledError:
                        self._transition_work_item(
                            next_item,
                            project.project_id,
                            WorkItemStatus.CANCELLED,
                            actor_type="orchestrator",
                            actor_id="workflow_engine",
                            reason="quality execution cancelled",
                        )
                        return self.cancel_workflow(
                            workflow_id,
                            actor_type=actor_type,
                            actor_id=actor_id,
                            reason="quality execution cancelled",
                        )

                    run = self._require_run(workflow_id)
                    active_stage = next(
                        st
                        for st in self._store.get_stages(workflow_id)
                        if st.stage_id == active_stage.stage_id
                    )
                    if directive.action in {"complete_item", "complete_item_continue"}:
                        self._transition_work_item(
                            next_item,
                            project.project_id,
                            WorkItemStatus.SUCCEEDED,
                            actor_type="orchestrator",
                            actor_id="workflow_engine",
                            reason=directive.reason,
                            event_type=EVENT_WORK_ITEM_COMPLETED,
                        )
                        continue
                    if directive.action == "loop_debugging":
                        break
                    if directive.action == "pause_approval":
                        persisted_item = self._store.get_work_items(
                            workflow_id, active_stage.stage_id
                        )
                        target_reset = next(
                            (
                                wi
                                for wi in persisted_item
                                if wi.work_item_id == next_item.work_item_id
                            ),
                            None,
                        )
                        if (
                            target_reset is not None
                            and target_reset.status != WorkItemStatus.SUCCEEDED
                        ):
                            target_reset.status = WorkItemStatus.PENDING
                            self._store.save_work_item(target_reset)
                        if not self._approvals.get_pending_approvals(workflow_id):
                            latest_aid = (
                                active_stage.output_artifact_ids[-1]
                                if active_stage.output_artifact_ids
                                else None
                            )
                            paused_ver: int | None = None
                            if latest_aid:
                                env_o = self._artifact_store.get_artifact(latest_aid)
                                paused_ver = env_o.version if env_o else None
                            self._approvals.create_approval_request(
                                workflow_id=workflow_id,
                                stage_id=active_stage.stage_id,
                                artifact_id=latest_aid,
                                artifact_version=paused_ver,
                                approval_type=ApprovalType.STAGE_GATE,
                                project_id=project.project_id,
                            )
                        self._transition_stage(
                            active_stage,
                            project.project_id,
                            StageStatus.WAITING_FOR_APPROVAL,
                            actor_type="orchestrator",
                            actor_id="workflow_engine",
                            reason=directive.reason,
                        )
                        return self._transition_run(
                            run,
                            WorkflowStatus.WAITING_FOR_APPROVAL,
                            actor_type="orchestrator",
                            actor_id="workflow_engine",
                            reason=directive.reason,
                        )
                    # directive.action == "fail"
                    self._transition_work_item(
                        next_item,
                        project.project_id,
                        WorkItemStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=directive.reason,
                        event_type=EVENT_WORK_ITEM_FAILED,
                    )
                    newly_blocked = TaskDependencyResolver.propagate_failures(
                        self._store.get_work_items(workflow_id, active_stage.stage_id)
                    )
                    for b_item in newly_blocked:
                        self._store.save_work_item(b_item)
                    self._transition_stage(
                        active_stage,
                        project.project_id,
                        StageStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=directive.reason,
                        event_type=EVENT_STAGE_FAILED,
                    )
                    self._block_dependent_stages(
                        workflow_id, project.project_id, active_stage.stage_id
                    )
                    run.failure_reason = directive.reason
                    return self._transition_run(
                        run,
                        WorkflowStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=directive.reason,
                        event_type=EVENT_WORKFLOW_FAILED,
                    )

                if next_item.assigned_agent_id == "developer_agent":
                    if self._developer_manager is None:
                        raise WorkflowError(
                            "Developer work items require a configured DeveloperExecutionManager.",
                            workflow_id=workflow_id,
                            stage=active_stage.stage_id,
                        )
                    dev_outcome = await self._developer_manager.execute_task(
                        project=project,
                        run=run,
                        stage=active_stage,
                        item=dispatch_item,
                        stage_items=stage_items,
                        cancellation_event=cancellation_event,
                    )
                    from torq_studio.development.contracts import ExecutionOutcomeStatus

                    dev_status = dev_outcome.report.status
                    if dev_status == ExecutionOutcomeStatus.CANCELLED:
                        self._transition_work_item(
                            next_item,
                            project.project_id,
                            WorkItemStatus.CANCELLED,
                            actor_type="orchestrator",
                            actor_id="workflow_engine",
                            reason="developer execution cancelled",
                        )
                        return self.cancel_workflow(
                            workflow_id,
                            actor_type=actor_type,
                            actor_id=actor_id,
                            reason="developer execution cancelled",
                        )
                    if dev_outcome.requires_human_attention:
                        next_item.status = WorkItemStatus.PENDING
                        self._store.save_work_item(next_item)
                        rpt_art = dev_outcome.report_artifact
                        self._approvals.create_approval_request(
                            workflow_id=workflow_id,
                            stage_id=active_stage.stage_id,
                            artifact_id=rpt_art.artifact_id if rpt_art else None,
                            artifact_version=rpt_art.version if rpt_art else None,
                            approval_type=ApprovalType.STAGE_GATE,
                            project_id=project.project_id,
                        )
                        self._transition_stage(
                            active_stage,
                            project.project_id,
                            StageStatus.WAITING_FOR_APPROVAL,
                            actor_type="orchestrator",
                            actor_id="workflow_engine",
                            reason=dev_outcome.attention_reason or "human intervention required",
                        )
                        return self._transition_run(
                            run,
                            WorkflowStatus.WAITING_FOR_APPROVAL,
                            actor_type="orchestrator",
                            actor_id="workflow_engine",
                            reason=dev_outcome.attention_reason or "human intervention required",
                        )
                    if dev_status == ExecutionOutcomeStatus.SUCCEEDED:
                        self._transition_work_item(
                            next_item,
                            project.project_id,
                            WorkItemStatus.SUCCEEDED,
                            actor_type="orchestrator",
                            actor_id="workflow_engine",
                            reason="developer execution succeeded",
                            event_type=EVENT_WORK_ITEM_COMPLETED,
                        )
                        continue
                    err_text = (
                        dev_outcome.report.failure_details[0]
                        if dev_outcome.report.failure_details
                        else dev_status.value
                    )
                    self._transition_work_item(
                        next_item,
                        project.project_id,
                        WorkItemStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=err_text,
                        event_type=EVENT_WORK_ITEM_FAILED,
                    )
                    newly_blocked = TaskDependencyResolver.propagate_failures(
                        self._store.get_work_items(workflow_id, active_stage.stage_id)
                    )
                    for b_item in newly_blocked:
                        self._store.save_work_item(b_item)
                    self._transition_stage(
                        active_stage,
                        project.project_id,
                        StageStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=err_text,
                        event_type=EVENT_STAGE_FAILED,
                    )
                    self._block_dependent_stages(
                        workflow_id, project.project_id, active_stage.stage_id
                    )
                    run.failure_reason = err_text
                    return self._transition_run(
                        run,
                        WorkflowStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=err_text,
                        event_type=EVENT_WORKFLOW_FAILED,
                    )

                try:
                    remaining_stage_timeout = max(0.1, stage_deadline - time.monotonic())
                    exec_res = await asyncio.wait_for(
                        self._scheduler.execute_work_item(
                            dispatch_item,
                            project_id=project.project_id,
                            workspace_root=project.workspace_root,
                            stage_items=stage_items,
                            context_items=context_items,
                            cancellation_event=cancellation_event,
                        ),
                        timeout=remaining_stage_timeout,
                    )
                except TimeoutError:
                    timeout_msg = (
                        f"Workflow stage '{active_stage.stage_id}' exceeded stage timeout "
                        f"of {stage_timeout_limit:g}s."
                    )
                    self._transition_work_item(
                        next_item,
                        project.project_id,
                        WorkItemStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=timeout_msg,
                        event_type=EVENT_WORK_ITEM_FAILED,
                    )
                    self._transition_stage(
                        active_stage,
                        project.project_id,
                        StageStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=timeout_msg,
                        event_type=EVENT_STAGE_FAILED,
                    )
                    self._block_dependent_stages(
                        workflow_id, project.project_id, active_stage.stage_id
                    )
                    run.failure_reason = timeout_msg
                    return self._transition_run(
                        run,
                        WorkflowStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=timeout_msg,
                        event_type=EVENT_WORKFLOW_FAILED,
                    )
                except Exception as exc:
                    self._transition_work_item(
                        next_item,
                        project.project_id,
                        WorkItemStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=str(exc),
                        event_type=EVENT_WORK_ITEM_FAILED,
                    )
                    self._transition_stage(
                        active_stage,
                        project.project_id,
                        StageStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=str(exc),
                        event_type=EVENT_STAGE_FAILED,
                    )
                    self._block_dependent_stages(
                        workflow_id, project.project_id, active_stage.stage_id
                    )
                    run.failure_reason = str(exc)
                    return self._transition_run(
                        run,
                        WorkflowStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=str(exc),
                        event_type=EVENT_WORKFLOW_FAILED,
                    )

                if exec_res.status == AgentStatus.CANCELLED:
                    self._transition_work_item(
                        next_item,
                        project.project_id,
                        WorkItemStatus.CANCELLED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason="agent execution cancelled",
                    )
                    return self.cancel_workflow(
                        workflow_id,
                        actor_type=actor_type,
                        actor_id=actor_id,
                        reason="agent execution cancelled",
                    )

                if exec_res.status == AgentStatus.SUCCEEDED:
                    payload = exec_res.validated_output or {"output": exec_res.output or ""}
                    env = self._persist_work_item_artifact(
                        project_id=project.project_id,
                        stage=active_stage,
                        item=next_item,
                        content_dict=payload,
                        validation_status=exec_res.validation_status.value,
                    )
                    if env.artifact_id not in active_stage.output_artifact_ids:
                        active_stage.output_artifact_ids.append(env.artifact_id)
                        self._store.update_stage(active_stage)

                    self._transition_work_item(
                        next_item,
                        project.project_id,
                        WorkItemStatus.SUCCEEDED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason="agent execution succeeded",
                        event_type=EVENT_WORK_ITEM_COMPLETED,
                    )
                else:
                    err_text = (
                        exec_res.errors[0].message if exec_res.errors else exec_res.status.value
                    )
                    SelfHealingRecoveryEngine(self._store, self._events).detect_and_classify(
                        message=err_text,
                        project_id=project.project_id,
                        workflow_id=workflow_id,
                        execution_id=exec_res.execution_id,
                        stage_id=active_stage.stage_id,
                        work_item_id=next_item.work_item_id,
                        agent_id=next_item.assigned_agent_id,
                        provider=exec_res.actual_provider or exec_res.requested_provider,
                        model=exec_res.actual_model or exec_res.requested_model,
                        http_status=exec_res.http_status,
                        attempt_count=max(1, next_item.retry_count + 1),
                        diagnostics={
                            "error_category": exec_res.error_category,
                            "timeout_stage": exec_res.timeout_stage,
                            "validation_status": exec_res.validation_status.value,
                        },
                    )
                    self._transition_work_item(
                        next_item,
                        project.project_id,
                        WorkItemStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=err_text,
                        event_type=EVENT_WORK_ITEM_FAILED,
                    )
                    newly_blocked = TaskDependencyResolver.propagate_failures(
                        self._store.get_work_items(workflow_id, active_stage.stage_id)
                    )
                    for b_item in newly_blocked:
                        self._store.save_work_item(b_item)
                    self._transition_stage(
                        active_stage,
                        project.project_id,
                        StageStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=err_text,
                        event_type=EVENT_STAGE_FAILED,
                    )
                    self._block_dependent_stages(
                        workflow_id, project.project_id, active_stage.stage_id
                    )
                    run.failure_reason = err_text
                    return self._transition_run(
                        run,
                        WorkflowStatus.FAILED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=err_text,
                        event_type=EVENT_WORKFLOW_FAILED,
                    )

            # Stage work items all succeeded
            if (
                run.metadata.get("workflow_template") == "full_sdlc"
                and active_stage.stage_id == "implementation"
            ):
                self._finalize_development_summary(run)
                self._store.update_workflow_run(run)
                sum_id = run.metadata.get("development_summary_artifact_id")
                if sum_id and str(sum_id) not in active_stage.output_artifact_ids:
                    active_stage.output_artifact_ids.append(str(sum_id))
                    self._store.update_stage(active_stage)

            if active_stage.requires_approval:
                latest_art_id = (
                    active_stage.output_artifact_ids[-1]
                    if active_stage.output_artifact_ids
                    else None
                )
                latest_ver: int | None = None
                if latest_art_id is not None:
                    env_obj = self._artifact_store.get_artifact(latest_art_id)
                    latest_ver = env_obj.version if env_obj else None

                apr_type = (
                    ApprovalType.DELIVERY
                    if active_stage.stage_id == "documentation_approval"
                    else ApprovalType.STAGE_GATE
                )
                self._approvals.create_approval_request(
                    workflow_id=workflow_id,
                    stage_id=active_stage.stage_id,
                    artifact_id=latest_art_id,
                    artifact_version=latest_ver,
                    approval_type=apr_type,
                    project_id=project.project_id,
                )
                self._transition_stage(
                    active_stage,
                    project.project_id,
                    StageStatus.WAITING_FOR_APPROVAL,
                    actor_type="orchestrator",
                    actor_id="workflow_engine",
                    reason="awaiting human approval",
                )
                return self._transition_run(
                    run,
                    WorkflowStatus.WAITING_FOR_APPROVAL,
                    actor_type="orchestrator",
                    actor_id="workflow_engine",
                    reason=f"stage '{active_stage.stage_id}' awaits approval",
                )

            self._transition_stage(
                active_stage,
                project.project_id,
                StageStatus.SUCCEEDED,
                actor_type="orchestrator",
                actor_id="workflow_engine",
                reason="stage completed",
                event_type=EVENT_STAGE_COMPLETED,
            )
            if active_stage.manual_retry_count > 0:
                self._events.emit(
                    workflow_id=workflow_id,
                    project_id=project.project_id,
                    stage_id=active_stage.stage_id,
                    event_type=EVENT_STAGE_MANUAL_RECOVERY_COMPLETED,
                    actor_type="orchestrator",
                    actor_id="workflow_engine",
                    safe_metadata={
                        "manual_retries_used": active_stage.manual_retry_count,
                        "automatic_retries_used": active_stage.retry_count,
                        "output_artifact_ids": list(active_stage.output_artifact_ids),
                    },
                    message=(
                        f"Manual recovery succeeded for stage '{active_stage.stage_id}' "
                        f"(attempt {active_stage.manual_retry_count})."
                    ),
                )

    def _block_dependent_stages(
        self,
        workflow_id: str,
        project_id: str,
        failed_stage_id: str,
    ) -> None:
        stages = self._store.get_stages(workflow_id)
        blocked_ids = {failed_stage_id}
        changed = True
        while changed:
            changed = False
            for st in stages:
                if st.status == StageStatus.PENDING and any(
                    dep in blocked_ids for dep in st.depends_on
                ):
                    self._transition_stage(
                        st,
                        project_id,
                        StageStatus.BLOCKED,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=f"blocked by upstream stage '{failed_stage_id}'",
                        event_type=EVENT_STAGE_BLOCKED,
                    )
                    blocked_ids.add(st.stage_id)
                    changed = True

    def inspect_retry_eligibility(
        self,
        workflow_id: str,
        stage_id: str,
    ) -> dict[str, Any]:
        """Classify failure causes and evaluate automatic vs manual retry eligibility."""
        from torq_studio.recovery.taxonomy import classify_failure

        run = self._require_run(workflow_id)
        project = self._store.get_project(run.project_id)
        stages = self._store.get_stages(workflow_id)
        target_stage = next((st for st in stages if st.stage_id == stage_id), None)
        if target_stage is None:
            raise WorkflowError(
                f"Stage '{stage_id}' not found on workflow '{workflow_id}'.",
                workflow_id=workflow_id,
                stage=stage_id,
                safe_detail="stage not found",
            )

        approvals = self._approvals.get_approval_history(workflow_id)
        active_leases = self._store.list_execution_leases(
            workflow_id=workflow_id, status="active"
        )
        executions = [
            ex
            for ex in self._store.get_agent_executions(workflow_id)
            if str(ex.get("stage_id") or "") == stage_id
        ]
        failure_records = [
            fr
            for fr in self._store.list_failure_records(workflow_id=workflow_id)
            if fr.get("stage_id") in (stage_id, None)
        ]

        max_auto = int(getattr(self._settings, "max_workflow_retries", 3) or 3)
        max_manual = int(getattr(self._settings, "max_manual_stage_retries", 5) or 5)
        auto_used = int(target_stage.retry_count)
        manual_used = int(target_stage.manual_retry_count)

        hard_blocks: list[str] = []
        warnings: list[str] = []

        if project is None or project.status != ProjectStatus.ACTIVE:
            hard_blocks.append("Project is archived or missing.")
        elif not Path(project.workspace_root).is_dir():
            hard_blocks.append(f"Workspace directory not found: {project.workspace_root}")

        if run.status in {WorkflowStatus.COMPLETED, WorkflowStatus.CANCELLED}:
            hard_blocks.append(f"Workflow is in terminal state '{run.status.value}'.")

        if target_stage.status != StageStatus.FAILED:
            hard_blocks.append(
                f"Stage '{stage_id}' is currently '{target_stage.status.value}', not 'failed'."
            )

        if active_leases or run.status == WorkflowStatus.RUNNING or any(
            st.status == StageStatus.RUNNING for st in stages
        ):
            hard_blocks.append("Another execution or active lease is already in progress.")

        rejected = next(
            (
                a
                for a in approvals
                if a.stage_id == stage_id and a.status == ApprovalStatus.REJECTED
            ),
            None,
        )
        if rejected is not None:
            hard_blocks.append(
                f"Stage gate '{rejected.approval_id}' was explicitly rejected by human review."
            )

        for art_id in target_stage.input_artifact_ids:
            env = self._artifact_store.get_artifact(art_id)
            if env is None:
                hard_blocks.append(f"Required approved input artifact '{art_id}' is missing.")

        last_exec = executions[-1] if executions else None
        last_error_text = (
            (last_exec.get("error_summary") if isinstance(last_exec, dict) else None)
            or run.failure_reason
            or ""
        )
        latest_fr = failure_records[0] if failure_records else None
        if latest_fr is not None:
            error_code = str(latest_fr.get("error_code") or "")
            category = str(latest_fr.get("category") or "")
            retryable = bool(latest_fr.get("retryable"))
            recoverable = bool(latest_fr.get("recovery_eligible", True))
            if not last_error_text:
                last_error_text = str(latest_fr.get("summary") or "")
        elif last_error_text:
            classified = classify_failure(
                message=last_error_text,
                workflow_id=workflow_id,
                stage_id=stage_id,
            )
            error_code = classified.error_code.value
            category = classified.category.value
            retryable = classified.retryable
            recoverable = classified.recovery_eligible
        else:
            error_code = "UNKNOWN"
            category = "workflow"
            retryable = True
            recoverable = True

        err_l = last_error_text.lower()
        if "401" in err_l or "unauthorized" in err_l or "api key" in err_l or "auth" in error_code.lower():
            warnings.append(
                "Original failure involved provider credentials or authentication (HTTP 401). "
                "Verify API keys before running manual recovery."
            )
        elif "429" in err_l or "rate limit" in err_l or "quota" in err_l:
            warnings.append(
                "Original failure involved provider rate limiting (HTTP 429). "
                "Respect Retry-After cooldowns before triggering another inference run."
            )
        elif "ollama" in err_l and "timeout" in err_l:
            warnings.append(
                "Original failure hit an Ollama local inference timeout. "
                "Verify local Ollama runtime responsiveness and configured timeout budget."
            )
        elif "docker" in err_l:
            warnings.append(
                "Original failure referenced Docker sandbox availability. "
                "Verify Docker Desktop / daemon status before retrying execution."
            )
        elif "permission" in err_l or "policy" in err_l:
            warnings.append(
                "Original failure involved a command or workspace policy rejection; "
                "remediation may require environment or plan adjustment."
            )

        auto_exhausted = auto_used >= max_auto
        manual_exhausted = manual_used >= max_manual
        if auto_exhausted:
            warnings.append(
                f"Bounded automatic retries exhausted ({auto_used}/{max_auto}). "
                "Explicit user-confirmed manual recovery is required."
            )
        if manual_exhausted:
            hard_blocks.append(
                f"Manual recovery budget exhausted ({manual_used}/{max_manual})."
            )

        return {
            "workflow_id": workflow_id,
            "stage_id": stage_id,
            "stage_name": target_stage.name,
            "stage_status": target_stage.status.value,
            "automatic_retries_used": auto_used,
            "max_automatic_retries": max_auto,
            "automatic_retries_exhausted": auto_exhausted,
            "automatic_retry_available": (not hard_blocks) and (not auto_exhausted),
            "manual_retries_used": manual_used,
            "max_manual_retries": max_manual,
            "manual_recovery_available": (not hard_blocks) and (not manual_exhausted),
            "requires_confirmation": auto_exhausted and (not hard_blocks) and (not manual_exhausted),
            "failure_error_code": error_code,
            "failure_category": category,
            "retryable": retryable,
            "recoverable": recoverable,
            "original_failure": run.failure_reason or last_error_text or None,
            "last_observed_cause": last_error_text or None,
            "latest_execution_id": (
                last_exec.get("execution_id") if isinstance(last_exec, dict) else None
            ),
            "execution_count": len(executions),
            "blocked_reasons": hard_blocks,
            "blocked_reason": hard_blocks[0] if hard_blocks else None,
            "warnings": warnings,
            "reuses_approved_artifacts": list(target_stage.input_artifact_ids),
        }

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
        """Reset a failed stage cleanly, separating bounded auto retries from manual recovery."""
        clean_key = idempotency_key.strip() if isinstance(idempotency_key, str) and idempotency_key.strip() else None
        with self._retry_guard_lock:
            run = self._require_run(workflow_id)
            if clean_key is not None and (
                (workflow_id, stage_id, clean_key) in self._processed_retry_keys
                or run.metadata.get("last_retry_idempotency_key") == clean_key
            ):
                stages_now = self._store.get_stages(workflow_id)
                cur_stage = next((st for st in stages_now if st.stage_id == stage_id), None)
                if cur_stage is not None:
                    return run, cur_stage

            project = self._store.get_project(run.project_id)
            if project is None or project.status != ProjectStatus.ACTIVE:
                raise WorkflowError(
                    f"Cannot retry stage '{stage_id}' for archived or missing project '{run.project_id}'.",
                    workflow_id=workflow_id,
                    stage=stage_id,
                    safe_detail="recovery blocked: project inactive",
                )
            ws_dir = Path(project.workspace_root)
            if not ws_dir.exists() or not ws_dir.is_dir():
                raise WorkspaceSecurityError(
                    f"Authorized workspace directory missing: '{project.workspace_root}'.",
                    path=project.workspace_root,
                    safe_detail="recovery blocked: workspace unavailable",
                )
            if run.status in {WorkflowStatus.COMPLETED, WorkflowStatus.CANCELLED}:
                raise WorkflowTransitionError(
                    f"Cannot retry stage '{stage_id}' on terminal workflow '{workflow_id}' "
                    f"in state '{run.status.value}'.",
                    workflow_id=workflow_id,
                    from_state=run.status.value,
                    to_state=WorkflowStatus.READY.value,
                    safe_detail="recovery blocked: terminal workflow",
                )

            stages = self._store.get_stages(workflow_id)
            target_stage = next((st for st in stages if st.stage_id == stage_id), None)
            if target_stage is None:
                raise WorkflowError(
                    f"Stage '{stage_id}' not found on workflow '{workflow_id}'.",
                    workflow_id=workflow_id,
                    stage=stage_id,
                    safe_detail="stage not found",
                )

            # Deterministically reconcile any orphaned 'running' agent executions on failed/terminal stages
            from torq_studio.concurrency.recovery import ConcurrencyRecoveryService

            ConcurrencyRecoveryService(
                store=self._store,
                artifact_store=self._artifact_store,
                event_bus=self._events,
            ).reconcile_orphaned_executions(workflow_id)

            active_leases = self._store.list_execution_leases(
                workflow_id=workflow_id, status="active"
            )
            if (
                active_leases
                or run.status == WorkflowStatus.RUNNING
                or any(st.status == StageStatus.RUNNING for st in stages)
            ):
                raise ConcurrencyError(
                    f"Another execution is already active on workflow '{workflow_id}'.",
                    workflow_id=workflow_id,
                    safe_detail="execution already active",
                )

            if target_stage.status != StageStatus.FAILED:
                raise WorkflowTransitionError(
                    f"Stage '{stage_id}' is in state '{target_stage.status.value}', not 'failed'.",
                    workflow_id=workflow_id,
                    from_state=target_stage.status.value,
                    to_state=StageStatus.READY.value,
                    safe_detail=(
                        "execution already active"
                        if target_stage.status in {StageStatus.READY, StageStatus.RUNNING}
                        else "recovery blocked"
                    ),
                )

            # Reject retry if a human explicitly REJECTED the stage gate
            for apr in self._approvals.get_approval_history(workflow_id):
                if apr.stage_id == stage_id and apr.status == ApprovalStatus.REJECTED:
                    raise ApprovalRequiredError(
                        f"Stage '{stage_id}' was rejected by human approval '{apr.approval_id}' "
                        "and cannot be retried without creating a new workflow.",
                        workflow_id=workflow_id,
                        gate_id=apr.approval_id,
                        stage=stage_id,
                        safe_detail="human approval rejected",
                    )

            for art_id in target_stage.input_artifact_ids:
                if self._artifact_store.get_artifact(art_id) is None:
                    raise WorkflowError(
                        f"Required approved input artifact '{art_id}' is missing.",
                        workflow_id=workflow_id,
                        stage=stage_id,
                        safe_detail="recovery blocked: missing artifact",
                    )

            max_retries = int(getattr(self._settings, "max_workflow_retries", 3) or 3)
            max_manual = int(getattr(self._settings, "max_manual_stage_retries", 5) or 5)

            if not manual_recovery:
                if target_stage.retry_count >= max_retries:
                    manual_avail = target_stage.manual_retry_count < max_manual
                    raise RetryBudgetExhaustedError(
                        f"Stage '{stage_id}' exceeded maximum bounded automatic retries "
                        f"({target_stage.retry_count}/{max_retries}). "
                        + (
                            "Explicit manual stage recovery is available after confirmation."
                            if manual_avail
                            else f"Manual recovery budget ({target_stage.manual_retry_count}/{max_manual}) is also exhausted."
                        ),
                        workflow_id=workflow_id,
                        stage=stage_id,
                        from_state=StageStatus.FAILED.value,
                        to_state=StageStatus.READY.value,
                        automatic_retries_used=target_stage.retry_count,
                        max_automatic_retries=max_retries,
                        manual_retries_used=target_stage.manual_retry_count,
                        max_manual_retries=max_manual,
                        manual_recovery_available=manual_avail,
                        recovery_blocked_reason=(
                            None if manual_avail else "Manual recovery budget exhausted."
                        ),
                        safe_detail="retry budget exhausted",
                    )
            else:
                if not confirmed:
                    raise ApprovalRequiredError(
                        "Explicit user confirmation is required before initiating manual stage recovery.",
                        workflow_id=workflow_id,
                        stage=stage_id,
                        safe_detail="confirmation required",
                    )
                if target_stage.manual_retry_count >= max_manual:
                    raise RetryBudgetExhaustedError(
                        f"Stage '{stage_id}' exceeded bounded manual recovery attempts "
                        f"({target_stage.manual_retry_count}/{max_manual}).",
                        workflow_id=workflow_id,
                        stage=stage_id,
                        from_state=StageStatus.FAILED.value,
                        to_state=StageStatus.READY.value,
                        automatic_retries_used=target_stage.retry_count,
                        max_automatic_retries=max_retries,
                        manual_retries_used=target_stage.manual_retry_count,
                        max_manual_retries=max_manual,
                        manual_recovery_available=False,
                        recovery_blocked_reason="Manual recovery budget exhausted.",
                        safe_detail="manual retry budget exhausted",
                    )

            retry_reason = reason or (
                f"user-confirmed manual recovery of failed stage '{stage_id}'"
                if manual_recovery
                else f"bounded retry of failed stage '{stage_id}'"
            )
            previous_failure = run.failure_reason
            recovery_attempt_id = f"mrec-{uuid.uuid4().hex[:12]}" if manual_recovery else f"ret-{uuid.uuid4().hex[:12]}"

            if manual_recovery:
                target_stage.manual_retry_count += 1
                self._events.emit(
                    workflow_id=workflow_id,
                    project_id=run.project_id,
                    stage_id=stage_id,
                    event_type=EVENT_STAGE_MANUAL_RECOVERY_REQUESTED,
                    actor_type=actor_type,
                    actor_id=actor_id,
                    safe_metadata={
                        "trigger_mode": "manual_recovery",
                        "recovery_attempt_id": recovery_attempt_id,
                        "manual_attempt": target_stage.manual_retry_count,
                        "max_manual_retries": max_manual,
                        "automatic_retries_used": target_stage.retry_count,
                        "max_workflow_retries": max_retries,
                        "reused_input_artifacts": list(target_stage.input_artifact_ids),
                        "previous_failure": previous_failure,
                    },
                    message=(
                        f"Manual recovery ({target_stage.manual_retry_count}/{max_manual}) "
                        f"initiated for stage '{stage_id}'"
                    ),
                )
            else:
                target_stage.retry_count += 1
                self._events.emit(
                    workflow_id=workflow_id,
                    project_id=run.project_id,
                    stage_id=stage_id,
                    event_type=EVENT_STAGE_RETRY_REQUESTED,
                    actor_type=actor_type,
                    actor_id=actor_id,
                    safe_metadata={
                        "trigger_mode": "automatic_retry",
                        "recovery_attempt_id": recovery_attempt_id,
                        "retry_attempt": target_stage.retry_count,
                        "max_workflow_retries": max_retries,
                        "previous_failure": previous_failure,
                    },
                    message=f"Retry requested for failed stage '{stage_id}'",
                )

            # Reset stage failed -> ready while preserving execution & failure history
            target_stage.completed_at = None
            target_stage = self._transition_stage(
                target_stage,
                run.project_id,
                StageStatus.READY,
                actor_type=actor_type,
                actor_id=actor_id,
                reason=retry_reason,
                event_type=EVENT_STAGE_RETRIED,
            )

            # Reset FAILED / CANCELLED / BLOCKED work items in target stage cleanly
            for wi in self._store.get_work_items(workflow_id, stage_id):
                if wi.status in {WorkItemStatus.FAILED, WorkItemStatus.CANCELLED}:
                    if not manual_recovery:
                        wi.retry_count += 1
                    wi.completed_at = None
                    self._transition_work_item(
                        wi,
                        run.project_id,
                        WorkItemStatus.READY,
                        actor_type=actor_type,
                        actor_id=actor_id,
                        reason=retry_reason,
                        event_type=EVENT_WORK_ITEM_READY,
                    )
                elif wi.status == WorkItemStatus.BLOCKED:
                    wi.completed_at = None
                    self._transition_work_item(
                        wi,
                        run.project_id,
                        WorkItemStatus.PENDING,
                        actor_type=actor_type,
                        actor_id=actor_id,
                        reason=f"unblocked for stage recovery '{stage_id}'",
                    )

            # Unblock downstream stages that were blocked due to this failed stage
            for st in stages:
                if st.stage_id != stage_id and st.status == StageStatus.BLOCKED:
                    st.completed_at = None
                    self._transition_stage(
                        st,
                        run.project_id,
                        StageStatus.PENDING,
                        actor_type="orchestrator",
                        actor_id="workflow_engine",
                        reason=f"unblocked after stage '{stage_id}' recovery",
                    )

            run.failure_reason = None
            run.completed_at = None
            run.current_stage_id = stage_id
            run.metadata = {
                **dict(run.metadata or {}),
                "last_recovery_attempt_id": recovery_attempt_id,
                "last_recovery_mode": "manual_recovery" if manual_recovery else "automatic_retry",
                **({"last_retry_idempotency_key": clean_key} if clean_key else {}),
            }
            if run.status == WorkflowStatus.FAILED:
                run = self._transition_run(
                    run,
                    WorkflowStatus.READY,
                    actor_type=actor_type,
                    actor_id=actor_id,
                    reason=retry_reason,
                )
            else:
                run = self._store.update_workflow_run(run)

            if clean_key is not None:
                self._processed_retry_keys[(workflow_id, stage_id, clean_key)] = (
                    target_stage.status.value,
                    target_stage.retry_count,
                    target_stage.manual_retry_count,
                )
                if len(self._processed_retry_keys) > 256:
                    first_k = next(iter(self._processed_retry_keys))
                    self._processed_retry_keys.pop(first_k, None)

            return run, target_stage

    def pause_workflow(
        self,
        workflow_id: str,
        *,
        actor_type: str = "user",
        actor_id: str = "user",
        reason: str = "paused by user",
    ) -> WorkflowRun:
        """Pause a running or ready workflow."""
        run = self._require_run(workflow_id)
        for st in self._store.get_stages(workflow_id):
            if st.status == StageStatus.RUNNING:
                self._transition_stage(
                    st,
                    run.project_id,
                    StageStatus.PAUSED,
                    actor_type=actor_type,
                    actor_id=actor_id,
                    reason=reason,
                    idempotent=True,
                )
        return self._transition_run(
            run,
            WorkflowStatus.PAUSED,
            actor_type=actor_type,
            actor_id=actor_id,
            reason=reason,
            event_type=EVENT_WORKFLOW_PAUSED,
            idempotent=True,
        )

    def cancel_workflow(
        self,
        workflow_id: str,
        *,
        actor_type: str = "user",
        actor_id: str = "user",
        reason: str = "cancelled by user",
    ) -> WorkflowRun:
        """Cancel a workflow, non-terminal stages/items, and pending approvals."""
        run = self._require_run(workflow_id)
        self._approvals.cancel_pending_for_workflow(
            workflow_id,
            actor_type=actor_type,
            actor_id=actor_id,
            reason=reason,
        )
        for wi in self._store.get_work_items(workflow_id):
            if wi.status in {
                WorkItemStatus.PENDING,
                WorkItemStatus.READY,
                WorkItemStatus.RUNNING,
                WorkItemStatus.BLOCKED,
            }:
                self._transition_work_item(
                    wi,
                    run.project_id,
                    WorkItemStatus.CANCELLED,
                    actor_type=actor_type,
                    actor_id=actor_id,
                    reason=reason,
                )
        for st in self._store.get_stages(workflow_id):
            if st.status in {
                StageStatus.PENDING,
                StageStatus.READY,
                StageStatus.RUNNING,
                StageStatus.WAITING_FOR_APPROVAL,
                StageStatus.PAUSED,
                StageStatus.BLOCKED,
            }:
                self._transition_stage(
                    st,
                    run.project_id,
                    StageStatus.CANCELLED,
                    actor_type=actor_type,
                    actor_id=actor_id,
                    reason=reason,
                    idempotent=True,
                )
        return self._transition_run(
            run,
            WorkflowStatus.CANCELLED,
            actor_type=actor_type,
            actor_id=actor_id,
            reason=reason,
            event_type=EVENT_WORKFLOW_CANCELLED,
            idempotent=True,
        )

    def handle_approval_decision(
        self,
        *,
        approval_id: str,
        decision: ApprovalStatus,
        actor_type: str,
        actor_id: str,
        feedback: str | None = None,
    ) -> tuple[ApprovalRequest, WorkflowRun]:
        """Resolve an approval gate and apply the resulting stage/workflow transition."""
        approval = self._approvals.resolve(
            approval_id,
            decision=decision,
            actor_type=actor_type,
            actor_id=actor_id,
            feedback=feedback,
        )
        run = self._require_run(approval.workflow_id)
        stages = {st.stage_id: st for st in self._store.get_stages(run.workflow_id)}
        stage = stages.get(approval.stage_id)
        if stage is None:
            raise WorkflowError(
                f"Stage '{approval.stage_id}' not found for approval '{approval_id}'.",
                workflow_id=run.workflow_id,
                stage=approval.stage_id,
            )

        if decision == ApprovalStatus.APPROVED:
            if self._quality_coordinator is not None:
                if approval.stage_id == "remediation":
                    rem_id = str(run.metadata.get("pending_remediation_id", approval.approval_id))
                    self._quality_coordinator.remediation_manager.mark_remediation_approved(
                        project_id=run.project_id,
                        workflow_id=run.workflow_id,
                        stage_id=approval.stage_id,
                        remediation_id=rem_id,
                        actor_id=actor_id,
                    )
                elif approval.stage_id == "documentation_approval" and approval.artifact_id:
                    self._quality_coordinator.documentation_manager.emit_documentation_completed(
                        project_id=run.project_id,
                        workflow_id=run.workflow_id,
                        stage_id=approval.stage_id,
                        artifact_id=approval.artifact_id,
                        actor_id=actor_id,
                    )
            if stage.status == StageStatus.WAITING_FOR_APPROVAL:
                remaining_items = [
                    wi
                    for wi in self._store.get_work_items(run.workflow_id, stage.stage_id)
                    if wi.status != WorkItemStatus.SUCCEEDED
                ]
                self._transition_stage(
                    stage,
                    run.project_id,
                    StageStatus.SUCCEEDED,
                    actor_type=actor_type,
                    actor_id=actor_id,
                    reason=feedback or "approved by user",
                    event_type=EVENT_STAGE_COMPLETED if not remaining_items else None,
                )
                if remaining_items:
                    self._transition_stage(
                        stage,
                        run.project_id,
                        StageStatus.READY,
                        actor_type=actor_type,
                        actor_id=actor_id,
                        reason=feedback or "continuing remaining stage work items",
                    )
            return approval, self._store.get_workflow_run(run.workflow_id) or run

        if decision == ApprovalStatus.REJECTED:
            if stage.status == StageStatus.WAITING_FOR_APPROVAL:
                self._transition_stage(
                    stage,
                    run.project_id,
                    StageStatus.FAILED,
                    actor_type=actor_type,
                    actor_id=actor_id,
                    reason=feedback or "rejected by user",
                    event_type=EVENT_STAGE_FAILED,
                )
            self._block_dependent_stages(run.workflow_id, run.project_id, stage.stage_id)
            run.failure_reason = feedback or f"Approval rejected at stage '{stage.stage_id}'."
            updated_run = self._transition_run(
                run,
                WorkflowStatus.FAILED,
                actor_type=actor_type,
                actor_id=actor_id,
                reason=run.failure_reason,
                event_type=EVENT_WORKFLOW_FAILED,
            )
            return approval, updated_run

        if decision == ApprovalStatus.CHANGES_REQUESTED:
            # Route stage back to READY and reset stage work items to PENDING for new version
            if stage.status == StageStatus.WAITING_FOR_APPROVAL:
                self._transition_stage(
                    stage,
                    run.project_id,
                    StageStatus.SUCCEEDED,
                    actor_type="orchestrator",
                    actor_id="workflow_engine",
                    reason="preparing stage revision",
                )
            stage.retry_count += 1
            self._transition_stage(
                stage,
                run.project_id,
                StageStatus.READY,
                actor_type=actor_type,
                actor_id=actor_id,
                reason=feedback or "changes requested by user",
            )
            for wi in self._store.get_work_items(run.workflow_id, stage.stage_id):
                wi.status = WorkItemStatus.PENDING
                wi.retry_count += 1
                wi.completed_at = None
                self._store.save_work_item(wi)

            if approval.stage_id == "documentation_approval":
                doc_stage = stages.get("documentation")
                if doc_stage is not None and doc_stage.status == StageStatus.SUCCEEDED:
                    doc_stage.retry_count += 1
                    self._transition_stage(
                        doc_stage,
                        run.project_id,
                        StageStatus.READY,
                        actor_type=actor_type,
                        actor_id=actor_id,
                        reason=feedback or "documentation revision requested",
                    )
                    for wi in self._store.get_work_items(run.workflow_id, "documentation"):
                        wi.status = WorkItemStatus.PENDING
                        wi.retry_count += 1
                        wi.completed_at = None
                        if feedback:
                            wi.input_payload["revision_feedback"] = feedback
                        self._store.save_work_item(wi)
            return approval, self._store.get_workflow_run(run.workflow_id) or run

        return approval, run


__all__ = ["WorkflowEngine"]
