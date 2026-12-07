"""Deterministic DeveloperExecutionManager orchestrating Phase 5 task lifecycle."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from torq_studio.agents.contracts import EngineeringPlan
from torq_studio.development.change_manager import ChangeManager
from torq_studio.development.command_policy import CommandPolicy
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    CodeChangeSet,
    CommandExecutionResult,
    DeveloperChangeProposal,
    DeveloperExecutionReport,
    DeveloperTaskInput,
    ExecutionOutcomeStatus,
    FileChangeRecord,
    FileOperation,
    StructuredCommandRequest,
    TaskSnapshotRecord,
    utc_now,
)
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.sandbox_runner import SandboxRunner
from torq_studio.development.validation_runner import ValidationRunner
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.development.workspace_reader import WorkspaceReader
from torq_studio.errors import AgentExecutionError, WorkflowError, WorkspaceSecurityError
from torq_studio.orchestration.models import (
    ApprovalStatus,
    Project,
    WorkflowRun,
    WorkflowStage,
    WorkItem,
    WorkItemStatus,
)
from torq_studio.runtime.contracts import AgentContextItem, AgentInvocation, AgentStatus
from torq_studio.runtime.registry import AgentRegistryError

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Sequence

    from torq_studio.config import StudioSettings
    from torq_studio.orchestration.events import WorkflowEventBus
    from torq_studio.persistence.artifact_store import ArtifactEnvelope, ArtifactStore
    from torq_studio.persistence.factory_store import FactoryStore
    from torq_studio.runtime.registry import AgentRegistry


@dataclass
class _NullAsyncContext:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_args: object) -> None:
        return None

EVENT_DEV_TASK_STARTED = "developer.task_started"
EVENT_DEV_CONTEXT_BUILT = "developer.context_built"
EVENT_DEV_CHANGE_PROPOSED = "developer.change_proposed"
EVENT_DEV_CHANGE_VALIDATED = "developer.change_validated"
EVENT_DEV_SNAPSHOT_CREATED = "developer.snapshot_created"
EVENT_DEV_CHANGE_APPLIED = "developer.change_applied"
EVENT_DEV_CHANGE_REJECTED = "developer.change_rejected"
EVENT_DEV_SANDBOX_STARTED = "developer.sandbox_started"
EVENT_DEV_COMMAND_STARTED = "developer.command_started"
EVENT_DEV_COMMAND_COMPLETED = "developer.command_completed"
EVENT_DEV_VALIDATION_PASSED = "developer.validation_passed"
EVENT_DEV_VALIDATION_FAILED = "developer.validation_failed"
EVENT_DEV_CORRECTION_STARTED = "developer.correction_started"
EVENT_DEV_ROLLBACK_STARTED = "developer.rollback_started"
EVENT_DEV_ROLLBACK_COMPLETED = "developer.rollback_completed"
EVENT_DEV_TASK_COMPLETED = "developer.task_completed"
EVENT_DEV_TASK_FAILED = "developer.task_failed"
EVENT_DEV_REQUIRES_ATTENTION = "developer.requires_attention"


@dataclass
class DeveloperTaskOutcome:
    """Returned to ``WorkflowEngine`` after running a single developer work item."""

    report: DeveloperExecutionReport
    report_artifact: ArtifactEnvelope | None = None
    changeset_artifact: ArtifactEnvelope | None = None
    validation_artifact: ArtifactEnvelope | None = None
    changeset: CodeChangeSet | None = None
    requires_human_attention: bool = False
    attention_reason: str | None = None


class DeveloperExecutionManager:
    """Enforces approved plan gates, bounded self-correction, sandbox tests, and artifacts."""

    def __init__(
        self,
        *,
        settings: StudioSettings,
        registry: AgentRegistry,
        store: FactoryStore,
        artifact_store: ArtifactStore,
        event_bus: WorkflowEventBus,
        command_policy: CommandPolicy | None = None,
        sandbox_runner_factory: Any | None = None,
        max_correction_cycles: int = 2,
        max_applied_changesets: int = 3,
        max_command_executions: int = 6,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.store = store
        self.artifact_store = artifact_store
        self.events = event_bus
        self.command_policy = command_policy or CommandPolicy()
        self._sandbox_runner_factory = sandbox_runner_factory
        self.max_correction_cycles = max(0, max_correction_cycles)
        self.max_applied_changesets = max(1, max_applied_changesets)
        self.max_command_executions = max(1, max_command_executions)

    def _emit(
        self,
        *,
        workflow_id: str,
        project_id: str,
        stage_id: str,
        work_item_id: str,
        event_type: str,
        actor_type: str,
        actor_id: str,
        safe_metadata: dict[str, Any] | None = None,
        message: str = "",
    ) -> None:
        self.events.emit(
            workflow_id=workflow_id,
            project_id=project_id,
            stage_id=stage_id,
            work_item_id=work_item_id,
            event_type=event_type,
            actor_type=actor_type,
            actor_id=actor_id,
            safe_metadata=safe_metadata or {},
            message=message,
        )

    def verify_authorized_task(
        self,
        *,
        project: Project | None,
        run: WorkflowRun,
        stage: WorkflowStage,
        item: WorkItem,
        task_input: DeveloperTaskInput,
        stage_items: Sequence[WorkItem],
        workspace_policy: WorkspacePolicy,
        execution_workspace_root: Path | None = None,
    ) -> EngineeringPlan:
        """Enforce all 15 Phase 5 pre-execution authorization checks."""
        if project is None or project.project_id != task_input.project_id:
            raise WorkflowError(
                f"Authorized project '{task_input.project_id}' not found.",
                workflow_id=run.workflow_id,
                stage=stage.stage_id,
            )

        expected_root = (
            str(execution_workspace_root.resolve())
            if execution_workspace_root is not None
            else str(project.workspace_root)
        )
        if str(workspace_policy.authorized_project_root) != expected_root:
            raise WorkspaceSecurityError(
                "Task target workspace does not match authorized execution workspace root.",
                safe_detail="workspace mismatch",
            )
        if list(task_input.allowed_workspace_roots) != [project.workspace_root]:
            raise WorkspaceSecurityError(
                "Task allowed_workspace_roots cannot override Project.workspace_root.",
                safe_detail="workspace root override blocked",
            )

        plan_env = self.artifact_store.get_artifact(
            task_input.engineering_plan_artifact_id,
            version=task_input.engineering_plan_version,
            verify_integrity=True,
        )
        if plan_env is None:
            raise WorkflowError(
                f"EngineeringPlan artifact '{task_input.engineering_plan_artifact_id}' "
                f"v{task_input.engineering_plan_version} not found.",
                workflow_id=run.workflow_id,
                stage=stage.stage_id,
            )
        latest_plan = self.artifact_store.get_artifact(task_input.engineering_plan_artifact_id)
        if latest_plan is not None and latest_plan.version != plan_env.version:
            raise WorkflowError(
                f"Stale EngineeringPlan v{plan_env.version}; latest is v{latest_plan.version}.",
                workflow_id=run.workflow_id,
                stage=stage.stage_id,
            )
        if plan_env.approval_status != ApprovalStatus.APPROVED.value:
            raise WorkflowError(
                f"EngineeringPlan '{plan_env.artifact_id}@v{plan_env.version}' is "
                f"'{plan_env.approval_status}', not approved.",
                workflow_id=run.workflow_id,
                stage=stage.stage_id,
            )

        plan = EngineeringPlan.model_validate(json.loads(plan_env.content))
        if not plan.readiness_report.ready_for_developer_execution:
            raise WorkflowError(
                "EngineeringPlan readiness_report.ready_for_developer_execution is False.",
                workflow_id=run.workflow_id,
                stage=stage.stage_id,
            )

        plan_tasks = {t.task_id: t for t in plan.tasks}
        if task_input.task_id not in plan_tasks:
            raise WorkflowError(
                f"Task '{task_input.task_id}' does not exist in approved EngineeringPlan.",
                workflow_id=run.workflow_id,
                stage=stage.stage_id,
            )

        status_by_wi = {wi.work_item_id: wi.status for wi in stage_items}
        for dep_wi in item.dependencies:
            dep_status = status_by_wi.get(dep_wi)
            if dep_status != WorkItemStatus.SUCCEEDED:
                raise WorkflowError(
                    f"WorkItem '{item.work_item_id}' dependency '{dep_wi}' is "
                    f"'{dep_status.value if dep_status else 'missing'}', not 'succeeded'.",
                    workflow_id=run.workflow_id,
                    stage=stage.stage_id,
                )

        if item.status == WorkItemStatus.SUCCEEDED:
            raise WorkflowError(
                f"WorkItem '{item.work_item_id}' has already succeeded.",
                workflow_id=run.workflow_id,
                stage=stage.stage_id,
            )
        eligible_statuses = {
            WorkItemStatus.PENDING,
            WorkItemStatus.READY,
            WorkItemStatus.RUNNING,
        }
        if item.status not in eligible_statuses:
            raise WorkflowError(
                f"WorkItem '{item.work_item_id}' is not eligible in state '{item.status.value}'.",
                workflow_id=run.workflow_id,
                stage=stage.stage_id,
            )

        if item.assigned_agent_id != DEVELOPER_AGENT_ID:
            raise WorkflowError(
                f"WorkItem '{item.work_item_id}' assigned to '{item.assigned_agent_id}', "
                f"expected '{DEVELOPER_AGENT_ID}'.",
                workflow_id=run.workflow_id,
                stage=stage.stage_id,
            )

        try:
            agent = self.registry.get_agent(DEVELOPER_AGENT_ID)
        except (AgentRegistryError, AgentExecutionError) as exc:
            raise WorkflowError(
                f"Developer agent unavailable: {exc}",
                workflow_id=run.workflow_id,
                stage=stage.stage_id,
            ) from exc

        if not agent.definition.enabled:
            raise WorkflowError(
                "Developer agent is disabled.",
                workflow_id=run.workflow_id,
                stage=stage.stage_id,
            )

        budget = agent.definition.execution_budget.clamp_to_global(self.settings)
        if budget.max_iterations < 1 or budget.max_wall_clock_seconds <= 0:
            raise WorkflowError("Invalid execution budget.", workflow_id=run.workflow_id)

        return plan

    def _build_bounded_context_items(
        self,
        *,
        reader: WorkspaceReader,
        task_input: DeveloperTaskInput,
        correction_errors: list[str],
    ) -> list[AgentContextItem]:
        """Inspect relevant workspace files cleanly via ``WorkspaceReader``."""
        items: list[AgentContextItem] = []

        try:
            listing = reader.list_files(".", max_depth=3, max_entries=100)
            items.append(
                AgentContextItem(
                    source_type="workspace_tree",
                    source_ref=".",
                    title="Authorized Workspace Files",
                    content="\n".join(listing) if listing else "(empty workspace)",
                    contains_code=False,
                )
            )
        except WorkspaceSecurityError:
            pass

        manifests = reader.read_project_manifests(max_chars_per_file=4000)
        for mname, mres in manifests.items():
            items.append(
                AgentContextItem(
                    source_type="manifest",
                    source_ref=mname,
                    title=f"Manifest {mname} (sha256={mres.sha256})",
                    content=mres.content,
                    contains_code=False,
                    metadata={"sha256": mres.sha256},
                )
            )

        for tf in task_input.target_files[:10]:
            try:
                read_res = reader.read_file(tf, max_chars=8000)
                items.append(
                    AgentContextItem(
                        source_type="workspace_file",
                        source_ref=read_res.relative_path,
                        title=f"Target {read_res.relative_path} (sha256={read_res.sha256})",
                        content=read_res.content,
                        contains_code=True,
                        metadata={"sha256": read_res.sha256},
                    )
                )
            except WorkspaceSecurityError:
                continue

        for art_id in task_input.context_artifact_ids[:4]:
            env = self.artifact_store.get_artifact(art_id)
            if env is not None:
                items.append(
                    AgentContextItem(
                        source_type="artifact",
                        source_ref=f"{env.artifact_id}@v{env.version}",
                        title=f"{env.artifact_type} (v{env.version})",
                        content=env.content[:6000],
                        contains_code=False,
                        metadata={"artifact_id": env.artifact_id, "version": str(env.version)},
                    )
                )

        if correction_errors:
            items.append(
                AgentContextItem(
                    source_type="validation_failure",
                    source_ref=task_input.task_id,
                    title="Bounded Validation Errors",
                    content="\n".join(correction_errors[:6])[:4000],
                    contains_code=False,
                )
            )

        return items

    async def execute_task(
        self,
        *,
        project: Project,
        run: WorkflowRun,
        stage: WorkflowStage,
        item: WorkItem,
        stage_items: Sequence[WorkItem],
        workspace_policy: WorkspacePolicy | None = None,
        execution_workspace_root: Path | None = None,
        lease_id: str | None = None,
        lease_generation: int | None = None,
        lease_manager: Any | None = None,
        ownership_claim: Any | None = None,
        ownership_manager: Any | None = None,
        resource_manager: Any | None = None,
        execution_id_override: str | None = None,
        cancellation_event: asyncio.Event | None = None,
    ) -> DeveloperTaskOutcome:
        """Execute a single authorized Developer task with bounded correction and artifacts."""
        t0 = time.monotonic()
        execution_id = execution_id_override or f"exec-{uuid.uuid4().hex[:12]}"
        item.execution_id = execution_id
        self.store.save_work_item(item)

        started_at = utc_now()
        self.store.record_agent_execution(
            execution_id=execution_id,
            workflow_id=run.workflow_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            agent_id=DEVELOPER_AGENT_ID,
            status="running",
            started_at=started_at,
        )

        payload_data = dict(item.input_payload)
        payload_data["execution_id"] = execution_id
        task_input = DeveloperTaskInput.model_validate(payload_data)

        effective_ws_root = (
            execution_workspace_root.resolve()
            if execution_workspace_root is not None
            else Path(project.workspace_root)
        )
        policy = workspace_policy or WorkspacePolicy(
            authorized_project_root=effective_ws_root,
            allowed_task_target_files=tuple(task_input.target_files),
        )
        guard = PathGuard(policy)
        reader = WorkspaceReader(policy, path_guard=guard)
        change_mgr = ChangeManager(policy)
        sandbox_runner = (
            self._sandbox_runner_factory(self.command_policy, guard)
            if self._sandbox_runner_factory is not None
            else SandboxRunner(self.command_policy, guard)
        )
        validator_runner = ValidationRunner(
            sandbox_runner, max_commands=self.max_command_executions
        )

        def _persist_artifact(atype: str, data: dict[str, Any]) -> ArtifactEnvelope:
            env = self.artifact_store.create_artifact(
                project_id=project.project_id,
                workflow_id=run.workflow_id,
                stage_id=stage.stage_id,
                artifact_type=atype,
                producer_agent_id=DEVELOPER_AGENT_ID,
                content=json.dumps(data, indent=2, sort_keys=True, default=str),
                content_format="json",
                validation_status="valid",
                metadata={
                    "project_id": project.project_id,
                    "workflow_id": run.workflow_id,
                    "stage_id": stage.stage_id,
                    "work_item_id": item.work_item_id,
                    "execution_id": execution_id,
                    "agent_id": DEVELOPER_AGENT_ID,
                    "agent_version": "1.0.0",
                    "engineering_plan_artifact_id": task_input.engineering_plan_artifact_id,
                    "engineering_plan_version": task_input.engineering_plan_version,
                    "related_requirement_ids": list(task_input.related_requirement_ids),
                    "related_component_ids": list(task_input.related_component_ids),
                },
            )
            updated_outputs = self.store.append_stage_output_artifact(
                run.workflow_id, stage.stage_id, env.artifact_id
            )
            stage.output_artifact_ids = updated_outputs
            return env

        # 1. Verify all 15 authorization invariants
        try:
            self.verify_authorized_task(
                project=project,
                run=run,
                stage=stage,
                item=item,
                task_input=task_input,
                stage_items=stage_items,
                workspace_policy=policy,
                execution_workspace_root=execution_workspace_root,
            )
        except Exception as exc:
            report = DeveloperExecutionReport(
                project_id=project.project_id,
                workflow_id=run.workflow_id,
                task_id=task_input.task_id,
                execution_id=execution_id,
                status=ExecutionOutcomeStatus.FAILED,
                implementation_summary="Task rejected during pre-execution authorization.",
                execution_duration=max(0.0, time.monotonic() - t0),
                failure_details=[str(exc)],
            )
            self.store.record_agent_execution(
                execution_id=execution_id,
                workflow_id=run.workflow_id,
                stage_id=stage.stage_id,
                work_item_id=item.work_item_id,
                agent_id=DEVELOPER_AGENT_ID,
                status=AgentStatus.AUTHORIZATION_FAILED.value,
                started_at=started_at,
                completed_at=utc_now(),
                duration_ms=report.execution_duration * 1000.0,
                validation_status="invalid",
                errors=[{"code": "authorization_failed", "message": str(exc)}],
            )
            rpt_env = _persist_artifact(
                "developer_execution_report", report.model_dump(mode="json")
            )
            self._emit(
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                work_item_id=item.work_item_id,
                event_type=EVENT_DEV_TASK_FAILED,
                actor_type="development_engine",
                actor_id="developer_execution_manager",
                safe_metadata={
                    "execution_id": execution_id,
                    "task_id": task_input.task_id,
                    "error": str(exc),
                },
                message=f"Developer task '{task_input.task_id}' rejected: {exc}",
            )
            return DeveloperTaskOutcome(report=report, report_artifact=rpt_env)

        developer_agent = self.registry.get_agent(DEVELOPER_AGENT_ID)
        self._emit(
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            event_type=EVENT_DEV_TASK_STARTED,
            actor_type="development_engine",
            actor_id="developer_execution_manager",
            safe_metadata={
                "execution_id": execution_id,
                "task_id": task_input.task_id,
                "agent_id": DEVELOPER_AGENT_ID,
                "agent_version": developer_agent.definition.version,
                "engineering_plan_version": task_input.engineering_plan_version,
            },
            message=f"Developer task '{task_input.task_id}' started",
        )

        # Mutable tracking across bounded correction loop
        task_snapshot: TaskSnapshotRecord | None = None
        cumulative_post_hashes: dict[str, str | None] = {}
        all_records: list[FileChangeRecord] = []
        latest_changeset: CodeChangeSet | None = None
        all_command_results: list[CommandExecutionResult] = []
        failure_notes: list[str] = []
        correction_errors: list[str] = []
        applied_changesets_count = 0
        total_commands_run = 0
        retry_count = 0
        last_model_result: Any = None
        final_proposal: DeveloperChangeProposal | None = None
        persisted_changeset_env: ArtifactEnvelope | None = None

        def _persist_or_revise_changeset(
            changeset_obj: CodeChangeSet,
            recs: list[FileChangeRecord],
        ) -> ArtifactEnvelope:
            nonlocal persisted_changeset_env
            chg_payload = changeset_obj.model_dump(mode="json")
            chg_payload["records"] = [r.model_dump(mode="json") for r in recs]
            content_json = json.dumps(chg_payload, indent=2, sort_keys=True, default=str)
            meta = {
                "project_id": project.project_id,
                "workflow_id": run.workflow_id,
                "stage_id": stage.stage_id,
                "work_item_id": item.work_item_id,
                "execution_id": execution_id,
                "agent_id": DEVELOPER_AGENT_ID,
                "agent_version": "1.0.0",
                "engineering_plan_artifact_id": task_input.engineering_plan_artifact_id,
                "engineering_plan_version": task_input.engineering_plan_version,
                "related_requirement_ids": list(task_input.related_requirement_ids),
                "related_component_ids": list(task_input.related_component_ids),
            }
            if persisted_changeset_env is None:
                persisted_changeset_env = _persist_artifact("developer_changeset", chg_payload)
            else:
                persisted_changeset_env = self.artifact_store.create_revision(
                    persisted_changeset_env.artifact_id,
                    producer_agent_id=DEVELOPER_AGENT_ID,
                    content=content_json,
                    content_format="json",
                    validation_status=changeset_obj.validation_status,
                    metadata=meta,
                    reject_duplicate_content=False,
                )
            return persisted_changeset_env

        max_attempts = 1 + self.max_correction_cycles

        for attempt in range(max_attempts):
            if attempt > 0:
                retry_count += 1
                self._emit(
                    workflow_id=run.workflow_id,
                    project_id=project.project_id,
                    stage_id=stage.stage_id,
                    work_item_id=item.work_item_id,
                    event_type=EVENT_DEV_CORRECTION_STARTED,
                    actor_type="development_engine",
                    actor_id="developer_execution_manager",
                    safe_metadata={
                        "execution_id": execution_id,
                        "task_id": task_input.task_id,
                        "retry_count": retry_count,
                    },
                    message=f"Starting bounded correction attempt {retry_count}",
                )

            ctx_items = self._build_bounded_context_items(
                reader=reader,
                task_input=task_input,
                correction_errors=correction_errors,
            )
            self._emit(
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                work_item_id=item.work_item_id,
                event_type=EVENT_DEV_CONTEXT_BUILT,
                actor_type="development_engine",
                actor_id="developer_execution_manager",
                safe_metadata={
                    "execution_id": execution_id,
                    "task_id": task_input.task_id,
                    "context_items_count": len(ctx_items),
                },
                message=f"Built bounded workspace context ({len(ctx_items)} items)",
            )

            iter_payload = task_input.model_dump(mode="json")
            if correction_errors:
                iter_payload["correction_feedback"] = "\n".join(correction_errors)
                iter_payload["previous_validation_errors"] = list(correction_errors)

            inv = AgentInvocation(
                execution_id=f"{execution_id}-a{attempt}",
                agent_id=DEVELOPER_AGENT_ID,
                workspace_root=str(effective_ws_root),
                project_id=project.project_id,
                workflow_id=run.workflow_id,
                task_id=item.work_item_id,
                correlation_id=run.workflow_id,
                input_payload=iter_payload,
                context_items=ctx_items,
            )

            agent_res = await developer_agent.execute(inv, cancellation_event=cancellation_event)
            last_model_result = agent_res

            if agent_res.status == AgentStatus.CANCELLED:
                self._rollback_if_needed(
                    change_mgr,
                    task_snapshot,
                    cumulative_post_hashes,
                    run.workflow_id,
                    project.project_id,
                    stage.stage_id,
                    item.work_item_id,
                    "Execution cancelled",
                )
                return self._finalize_outcome(
                    status=ExecutionOutcomeStatus.CANCELLED,
                    agent_status=AgentStatus.CANCELLED,
                    task_input=task_input,
                    execution_id=execution_id,
                    project=project,
                    run=run,
                    stage=stage,
                    item=item,
                    started_at=started_at,
                    t0=t0,
                    summary="Developer execution cancelled.",
                    records=all_records,
                    commands=all_command_results,
                    failures=["Execution cancelled by caller."],
                    retry_count=retry_count,
                    model_res=last_model_result,
                    changeset=latest_changeset,
                    existing_changeset_artifact=persisted_changeset_env,
                    persist_fn=_persist_artifact,
                )

            if agent_res.status != AgentStatus.SUCCEEDED or agent_res.validated_output is None:
                err_txt = (
                    agent_res.errors[0].message if agent_res.errors else agent_res.status.value
                )
                failure_notes.append(err_txt)
                self._rollback_if_needed(
                    change_mgr,
                    task_snapshot,
                    cumulative_post_hashes,
                    run.workflow_id,
                    project.project_id,
                    stage.stage_id,
                    item.work_item_id,
                    f"Agent failure: {err_txt}",
                )
                return self._finalize_outcome(
                    status=ExecutionOutcomeStatus.FAILED,
                    agent_status=agent_res.status,
                    task_input=task_input,
                    execution_id=execution_id,
                    project=project,
                    run=run,
                    stage=stage,
                    item=item,
                    started_at=started_at,
                    t0=t0,
                    summary=f"DeveloperAgent failed to return a valid proposal: {err_txt}",
                    records=all_records,
                    commands=all_command_results,
                    failures=failure_notes,
                    retry_count=retry_count,
                    model_res=last_model_result,
                    changeset=latest_changeset,
                    existing_changeset_artifact=persisted_changeset_env,
                    persist_fn=_persist_artifact,
                )

            proposal = DeveloperChangeProposal.model_validate(agent_res.validated_output)
            final_proposal = proposal
            self._emit(
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                work_item_id=item.work_item_id,
                event_type=EVENT_DEV_CHANGE_PROPOSED,
                actor_type="agent",
                actor_id=DEVELOPER_AGENT_ID,
                safe_metadata={
                    "execution_id": execution_id,
                    "task_id": task_input.task_id,
                    "proposed_files": len(proposal.proposed_changes),
                    "no_changes_needed": proposal.no_changes_needed,
                    "requires_human_attention": proposal.requires_human_attention,
                },
                message=f"Proposed {len(proposal.proposed_changes)} file change(s)",
            )

            if proposal.requires_human_attention:
                self._emit(
                    workflow_id=run.workflow_id,
                    project_id=project.project_id,
                    stage_id=stage.stage_id,
                    work_item_id=item.work_item_id,
                    event_type=EVENT_DEV_REQUIRES_ATTENTION,
                    actor_type="agent",
                    actor_id=DEVELOPER_AGENT_ID,
                    safe_metadata={
                        "execution_id": execution_id,
                        "task_id": task_input.task_id,
                        "reason": proposal.attention_reason or "",
                    },
                    message=proposal.attention_reason or "Human attention required",
                )
                return self._finalize_outcome(
                    status=ExecutionOutcomeStatus.REQUIRES_ATTENTION,
                    agent_status=AgentStatus.SUCCEEDED,
                    task_input=task_input,
                    execution_id=execution_id,
                    project=project,
                    run=run,
                    stage=stage,
                    item=item,
                    started_at=started_at,
                    t0=t0,
                    summary=proposal.implementation_summary,
                    records=all_records,
                    commands=all_command_results,
                    failures=[proposal.attention_reason or "Human attention requested."],
                    retry_count=retry_count,
                    model_res=last_model_result,
                    changeset=latest_changeset,
                    existing_changeset_artifact=persisted_changeset_env,
                    requires_human_attention=True,
                    attention_reason=proposal.attention_reason,
                    persist_fn=_persist_artifact,
                )

            if proposal.proposed_changes:
                if applied_changesets_count >= self.max_applied_changesets:
                    failure_notes.append(
                        f"Applied changeset limit ({self.max_applied_changesets}) exhausted."
                    )
                    break

                # Phase 8 lease fencing & FileOwnershipManager scope verification
                try:
                    if lease_id is not None and lease_generation is not None:
                        fencing_ok = self.store.verify_lease_fencing(
                            lease_id=lease_id,
                            expected_generation=lease_generation,
                        )
                        if not fencing_ok:
                            raise WorkspaceSecurityError(
                                f"Execution lease '{lease_id}' (gen={lease_generation}) "
                                "expired or superseded; refusing workspace write.",
                                safe_detail="stale_lease_write_blocked",
                            )
                    if ownership_manager is not None and ownership_claim is not None:
                        ownership_manager.verify_claim_and_proposed_paths(
                            claim=ownership_claim,
                            expected_fencing_token=lease_generation
                            or ownership_claim.fencing_token,
                            workspace_root=guard.root,
                            proposed_paths=[ch.relative_path for ch in proposal.proposed_changes],
                            allow_studio_repo_root=policy.allow_self_studio_workspace,
                        )
                except Exception as sec_exc:
                    self._emit(
                        workflow_id=run.workflow_id,
                        project_id=project.project_id,
                        stage_id=stage.stage_id,
                        work_item_id=item.work_item_id,
                        event_type=EVENT_DEV_CHANGE_REJECTED,
                        actor_type="development_engine",
                        actor_id="file_ownership_manager",
                        safe_metadata={
                            "execution_id": execution_id,
                            "task_id": task_input.task_id,
                            "security_violation": True,
                            "error": str(sec_exc),
                        },
                        message=f"Rejected change due to lease/ownership guard: {sec_exc}",
                    )
                    self._rollback_if_needed(
                        change_mgr,
                        task_snapshot,
                        cumulative_post_hashes,
                        run.workflow_id,
                        project.project_id,
                        stage.stage_id,
                        item.work_item_id,
                        str(sec_exc),
                    )
                    return self._finalize_outcome(
                        status=ExecutionOutcomeStatus.FAILED,
                        agent_status=AgentStatus.AUTHORIZATION_FAILED,
                        task_input=task_input,
                        execution_id=execution_id,
                        project=project,
                        run=run,
                        stage=stage,
                        item=item,
                        started_at=started_at,
                        t0=t0,
                        summary=proposal.implementation_summary,
                        records=all_records,
                        commands=all_command_results,
                        failures=[str(sec_exc)],
                        retry_count=retry_count,
                        model_res=last_model_result,
                        changeset=latest_changeset,
                        existing_changeset_artifact=persisted_changeset_env,
                        requires_human_attention=True,
                        attention_reason=str(sec_exc),
                        persist_fn=_persist_artifact,
                    )

                outcome = change_mgr.apply_changes(
                    project_id=project.project_id,
                    workflow_id=run.workflow_id,
                    work_item_id=item.work_item_id,
                    execution_id=execution_id,
                    engineering_plan_version=task_input.engineering_plan_version,
                    task_id=task_input.task_id,
                    proposed_changes=proposal.proposed_changes,
                    allowed_requirement_ids=set(task_input.related_requirement_ids),
                    existing_snapshot=task_snapshot,
                )
                latest_changeset = outcome.changeset
                all_records.extend(outcome.records)
                _persist_or_revise_changeset(outcome.changeset, outcome.records)

                if not outcome.applied:
                    self._emit(
                        workflow_id=run.workflow_id,
                        project_id=project.project_id,
                        stage_id=stage.stage_id,
                        work_item_id=item.work_item_id,
                        event_type=EVENT_DEV_CHANGE_REJECTED,
                        actor_type="development_engine",
                        actor_id="patch_validator",
                        safe_metadata={
                            "execution_id": execution_id,
                            "task_id": task_input.task_id,
                            "security_violation": outcome.security_violation,
                            "errors": outcome.errors,
                        },
                        message=f"Rejected changeset: {'; '.join(outcome.errors)}",
                    )
                    failure_notes.extend(outcome.errors)
                    if outcome.security_violation or attempt >= max_attempts - 1:
                        self._rollback_if_needed(
                            change_mgr,
                            task_snapshot,
                            cumulative_post_hashes,
                            run.workflow_id,
                            project.project_id,
                            stage.stage_id,
                            item.work_item_id,
                            "Patch rejected",
                        )
                        return self._finalize_outcome(
                            status=ExecutionOutcomeStatus.FAILED,
                            agent_status=(
                                AgentStatus.AUTHORIZATION_FAILED
                                if outcome.security_violation
                                else AgentStatus.VALIDATION_FAILED
                            ),
                            task_input=task_input,
                            execution_id=execution_id,
                            project=project,
                            run=run,
                            stage=stage,
                            item=item,
                            started_at=started_at,
                            t0=t0,
                            summary="Proposed changeset failed validation.",
                            records=all_records,
                            commands=all_command_results,
                            failures=failure_notes,
                            retry_count=retry_count,
                            model_res=last_model_result,
                            changeset=latest_changeset,
                            existing_changeset_artifact=persisted_changeset_env,
                            persist_fn=_persist_artifact,
                        )
                    correction_errors = list(outcome.errors)
                    continue

                if task_snapshot is None and outcome.snapshot is not None:
                    task_snapshot = outcome.snapshot
                    self._emit(
                        workflow_id=run.workflow_id,
                        project_id=project.project_id,
                        stage_id=stage.stage_id,
                        work_item_id=item.work_item_id,
                        event_type=EVENT_DEV_SNAPSHOT_CREATED,
                        actor_type="development_engine",
                        actor_id="snapshot_manager",
                        safe_metadata={
                            "execution_id": execution_id,
                            "snapshot_id": task_snapshot.snapshot_id,
                        },
                        message=f"Created task snapshot {task_snapshot.snapshot_id}",
                    )

                cumulative_post_hashes.update(outcome.post_hashes)
                applied_changesets_count += 1

                self._emit(
                    workflow_id=run.workflow_id,
                    project_id=project.project_id,
                    stage_id=stage.stage_id,
                    work_item_id=item.work_item_id,
                    event_type=EVENT_DEV_CHANGE_VALIDATED,
                    actor_type="development_engine",
                    actor_id="patch_validator",
                    safe_metadata={
                        "execution_id": execution_id,
                        "changeset_id": outcome.changeset.changeset_id,
                        "file_count": outcome.changeset.total_files,
                        "patch_bytes": outcome.total_patch_bytes,
                    },
                    message="Changeset validated",
                )
                self._emit(
                    workflow_id=run.workflow_id,
                    project_id=project.project_id,
                    stage_id=stage.stage_id,
                    work_item_id=item.work_item_id,
                    event_type=EVENT_DEV_CHANGE_APPLIED,
                    actor_type="development_engine",
                    actor_id="change_manager",
                    safe_metadata={
                        "execution_id": execution_id,
                        "changeset_id": outcome.changeset.changeset_id,
                        "file_count": outcome.changeset.total_files,
                        "patch_bytes": outcome.total_patch_bytes,
                        "snapshot_id": task_snapshot.snapshot_id if task_snapshot else None,
                    },
                    message=f"Applied {outcome.changeset.total_files} file change(s)",
                )

            # Build verification commands for this attempt
            commands_to_run = self._collect_commands(
                task_input.validation_commands, proposal.requested_validation_commands
            )
            if not commands_to_run and proposal.proposed_changes:
                # Require explicit verification if code changes occurred and no commands supplied
                first_rel = proposal.proposed_changes[0].relative_path
                default_cmd = StructuredCommandRequest(
                    executable="python",
                    arguments=["-m", "py_compile", first_rel]
                    if first_rel.endswith(".py")
                    else [],
                    working_directory=".",
                    purpose="Verify modified Python file syntax",
                    related_task_id=task_input.task_id,
                )
                if default_cmd.arguments:
                    commands_to_run = [default_cmd]

            if total_commands_run + len(commands_to_run) > self.max_command_executions:
                failure_notes.append(
                    f"Command execution budget ({self.max_command_executions}) exhausted."
                )
                break

            if commands_to_run:
                self._emit(
                    workflow_id=run.workflow_id,
                    project_id=project.project_id,
                    stage_id=stage.stage_id,
                    work_item_id=item.work_item_id,
                    event_type=EVENT_DEV_SANDBOX_STARTED,
                    actor_type="development_engine",
                    actor_id="sandbox_runner",
                    safe_metadata={
                        "execution_id": execution_id,
                        "command_count": len(commands_to_run),
                    },
                    message=f"Starting sandbox verification ({len(commands_to_run)} command(s))",
                )
                for cmd_req in commands_to_run:
                    self._emit(
                        workflow_id=run.workflow_id,
                        project_id=project.project_id,
                        stage_id=stage.stage_id,
                        work_item_id=item.work_item_id,
                        event_type=EVENT_DEV_COMMAND_STARTED,
                        actor_type="development_engine",
                        actor_id="sandbox_runner",
                        safe_metadata={
                            "execution_id": execution_id,
                            "command_id": cmd_req.command_id,
                            "executable": cmd_req.executable,
                        },
                        message=f"Running sandbox command '{cmd_req.executable}'",
                    )

                sbx_ctx = (
                    resource_manager.reserve_sandbox_slot()
                    if resource_manager is not None
                    else _NullAsyncContext()
                )
                async with sbx_ctx:
                    batch = await validator_runner.run_validation_commands(commands_to_run)
                total_commands_run += len(commands_to_run)
                all_command_results.extend(batch.results)
                for cmd_res in batch.results:
                    self._emit(
                        workflow_id=run.workflow_id,
                        project_id=project.project_id,
                        stage_id=stage.stage_id,
                        work_item_id=item.work_item_id,
                        event_type=EVENT_DEV_COMMAND_COMPLETED,
                        actor_type="development_engine",
                        actor_id="sandbox_runner",
                        safe_metadata={
                            "execution_id": execution_id,
                            "command_id": cmd_res.command_id,
                            "executable": cmd_res.executable,
                            "exit_code": cmd_res.exit_code,
                            "duration_ms": cmd_res.duration_ms,
                            "validation_passed": cmd_res.validation_passed,
                            "sandbox_id": cmd_res.sandbox_id,
                        },
                        message=(
                            f"Sandbox command '{cmd_res.executable}' finished "
                            f"(exit={cmd_res.exit_code})"
                        ),
                    )

                if batch.security_violation:
                    failure_notes.extend(batch.failure_summary)
                    self._rollback_if_needed(
                        change_mgr,
                        task_snapshot,
                        cumulative_post_hashes,
                        run.workflow_id,
                        project.project_id,
                        stage.stage_id,
                        item.work_item_id,
                        "Command policy violation",
                    )
                    return self._finalize_outcome(
                        status=ExecutionOutcomeStatus.FAILED,
                        agent_status=AgentStatus.AUTHORIZATION_FAILED,
                        task_input=task_input,
                        execution_id=execution_id,
                        project=project,
                        run=run,
                        stage=stage,
                        item=item,
                        started_at=started_at,
                        t0=t0,
                        summary="Sandbox command blocked by CommandPolicy.",
                        records=all_records,
                        commands=all_command_results,
                        failures=failure_notes,
                        retry_count=retry_count,
                        model_res=last_model_result,
                        changeset=latest_changeset,
                        existing_changeset_artifact=persisted_changeset_env,
                        persist_fn=_persist_artifact,
                    )

                if batch.sandbox_unavailable:
                    failure_notes.extend(batch.failure_summary)
                    self._rollback_if_needed(
                        change_mgr,
                        task_snapshot,
                        cumulative_post_hashes,
                        run.workflow_id,
                        project.project_id,
                        stage.stage_id,
                        item.work_item_id,
                        "Docker sandbox unavailable",
                    )
                    self._emit(
                        workflow_id=run.workflow_id,
                        project_id=project.project_id,
                        stage_id=stage.stage_id,
                        work_item_id=item.work_item_id,
                        event_type=EVENT_DEV_REQUIRES_ATTENTION,
                        actor_type="development_engine",
                        actor_id="sandbox_runner",
                        safe_metadata={"execution_id": execution_id, "reason": failure_notes[-1]},
                        message=failure_notes[-1],
                    )
                    return self._finalize_outcome(
                        status=ExecutionOutcomeStatus.REQUIRES_ATTENTION,
                        agent_status=AgentStatus.MODEL_FAILED,
                        task_input=task_input,
                        execution_id=execution_id,
                        project=project,
                        run=run,
                        stage=stage,
                        item=item,
                        started_at=started_at,
                        t0=t0,
                        summary="Validation failed closed because Docker sandbox is unavailable.",
                        records=all_records,
                        commands=all_command_results,
                        failures=failure_notes,
                        retry_count=retry_count,
                        model_res=last_model_result,
                        changeset=latest_changeset,
                        existing_changeset_artifact=persisted_changeset_env,
                        requires_human_attention=True,
                        attention_reason=failure_notes[-1],
                        persist_fn=_persist_artifact,
                    )

                if not batch.all_passed:
                    self._emit(
                        workflow_id=run.workflow_id,
                        project_id=project.project_id,
                        stage_id=stage.stage_id,
                        work_item_id=item.work_item_id,
                        event_type=EVENT_DEV_VALIDATION_FAILED,
                        actor_type="development_engine",
                        actor_id="validation_runner",
                        safe_metadata={
                            "execution_id": execution_id,
                            "attempt": attempt,
                            "errors": batch.failure_summary,
                        },
                        message=f"Validation failed on attempt {attempt}",
                    )
                    correction_errors = list(batch.failure_summary)
                    failure_notes.extend(batch.failure_summary)
                    if attempt < max_attempts - 1:
                        continue
                    break

                self._emit(
                    workflow_id=run.workflow_id,
                    project_id=project.project_id,
                    stage_id=stage.stage_id,
                    work_item_id=item.work_item_id,
                    event_type=EVENT_DEV_VALIDATION_PASSED,
                    actor_type="development_engine",
                    actor_id="validation_runner",
                    safe_metadata={
                        "execution_id": execution_id,
                        "commands_run": len(batch.results),
                    },
                    message="Sandbox validation passed",
                )

            # Task succeeded cleanly (changes applied & verified, or no_changes_needed justified)
            if task_snapshot is not None:
                change_mgr.snapshots.mark_committed(task_snapshot)

            return self._finalize_outcome(
                status=ExecutionOutcomeStatus.SUCCEEDED,
                agent_status=AgentStatus.SUCCEEDED,
                task_input=task_input,
                execution_id=execution_id,
                project=project,
                run=run,
                stage=stage,
                item=item,
                started_at=started_at,
                t0=t0,
                summary=proposal.implementation_summary,
                records=all_records,
                commands=all_command_results,
                failures=[],
                retry_count=retry_count,
                model_res=last_model_result,
                changeset=latest_changeset,
                existing_changeset_artifact=persisted_changeset_env,
                known_limitations=proposal.known_limitations,
                persist_fn=_persist_artifact,
            )

        # Exhausted correction or budget limits -> fail & perform scoped rollback
        self._rollback_if_needed(
            change_mgr,
            task_snapshot,
            cumulative_post_hashes,
            run.workflow_id,
            project.project_id,
            stage.stage_id,
            item.work_item_id,
            "Bounded self-correction attempts exhausted",
        )
        summary_msg = (
            final_proposal.implementation_summary
            if final_proposal
            else "Developer task failed validation within bounded correction attempts."
        )
        return self._finalize_outcome(
            status=ExecutionOutcomeStatus.FAILED,
            agent_status=AgentStatus.MODEL_FAILED,
            task_input=task_input,
            execution_id=execution_id,
            project=project,
            run=run,
            stage=stage,
            item=item,
            started_at=started_at,
            t0=t0,
            summary=summary_msg,
            records=all_records,
            commands=all_command_results,
            failures=failure_notes or ["Self-correction attempts exhausted."],
            retry_count=retry_count,
            model_res=last_model_result,
            changeset=latest_changeset,
            existing_changeset_artifact=persisted_changeset_env,
            persist_fn=_persist_artifact,
        )

    @staticmethod
    def _collect_commands(
        task_cmds: list[StructuredCommandRequest],
        proposed_cmds: list[StructuredCommandRequest],
    ) -> list[StructuredCommandRequest]:
        merged: list[StructuredCommandRequest] = []
        seen: set[tuple[str, tuple[str, ...], str]] = set()
        for cmd in (*task_cmds, *proposed_cmds):
            key = (cmd.executable.lower(), tuple(cmd.arguments), cmd.working_directory)
            if key not in seen:
                seen.add(key)
                merged.append(cmd)
        return merged

    def _rollback_if_needed(
        self,
        change_mgr: ChangeManager,
        snapshot: TaskSnapshotRecord | None,
        post_hashes: dict[str, str | None],
        workflow_id: str,
        project_id: str,
        stage_id: str,
        work_item_id: str,
        reason: str,
    ) -> None:
        if snapshot is None or not post_hashes:
            return
        self._emit(
            workflow_id=workflow_id,
            project_id=project_id,
            stage_id=stage_id,
            work_item_id=work_item_id,
            event_type=EVENT_DEV_ROLLBACK_STARTED,
            actor_type="development_engine",
            actor_id="snapshot_manager",
            safe_metadata={"snapshot_id": snapshot.snapshot_id, "reason": reason},
            message=f"Rolling back task snapshot {snapshot.snapshot_id}",
        )
        audit = change_mgr.rollback(
            snapshot,
            expected_post_hashes=post_hashes,
            actor_type="development_engine",
            actor_id="snapshot_manager",
            reason=reason,
        )
        self._emit(
            workflow_id=workflow_id,
            project_id=project_id,
            stage_id=stage_id,
            work_item_id=work_item_id,
            event_type=EVENT_DEV_ROLLBACK_COMPLETED,
            actor_type="development_engine",
            actor_id="snapshot_manager",
            safe_metadata={
                "rollback_id": audit.rollback_id,
                "snapshot_id": audit.snapshot_id,
                "succeeded": audit.succeeded,
                "restored_files": audit.restored_files,
                "removed_created_files": audit.removed_created_files,
                "conflict_files": audit.conflict_files,
            },
            message=f"Rollback completed (succeeded={audit.succeeded})",
        )

    def _finalize_outcome(
        self,
        *,
        status: ExecutionOutcomeStatus,
        agent_status: AgentStatus,
        task_input: DeveloperTaskInput,
        execution_id: str,
        project: Project,
        run: WorkflowRun,
        stage: WorkflowStage,
        item: WorkItem,
        started_at: Any,
        t0: float,
        summary: str,
        records: list[FileChangeRecord],
        commands: list[CommandExecutionResult],
        failures: list[str],
        retry_count: int,
        model_res: Any,
        changeset: CodeChangeSet | None,
        persist_fn: Any,
        existing_changeset_artifact: ArtifactEnvelope | None = None,
        known_limitations: list[str] | None = None,
        requires_human_attention: bool = False,
        attention_reason: str | None = None,
    ) -> DeveloperTaskOutcome:
        duration_sec = max(0.0, time.monotonic() - t0)
        created = sorted(
            {
                r.relative_path
                for r in records
                if r.operation == FileOperation.CREATE and r.application_status == "applied"
            }
        )
        modified = sorted(
            {
                r.relative_path
                for r in records
                if r.operation == FileOperation.UPDATE and r.application_status == "applied"
            }
        )
        deleted = sorted(
            {
                r.relative_path
                for r in records
                if r.operation == FileOperation.DELETE and r.application_status == "applied"
            }
        )
        changed = sorted({*created, *modified, *deleted})

        chg_env: ArtifactEnvelope | None = existing_changeset_artifact
        if chg_env is None and changeset is not None:
            chg_payload = changeset.model_dump(mode="json")
            chg_payload["records"] = [r.model_dump(mode="json") for r in records]
            chg_env = persist_fn("developer_changeset", chg_payload)

        val_payload = {
            "task_id": task_input.task_id,
            "execution_id": execution_id,
            "all_passed": status == ExecutionOutcomeStatus.SUCCEEDED,
            "commands": [c.model_dump(mode="json") for c in commands],
            "failures": failures,
        }
        val_env = persist_fn("developer_validation_report", val_payload)

        ac_results = dict.fromkeys(
            task_input.acceptance_criteria,
            status == ExecutionOutcomeStatus.SUCCEEDED,
        )
        report = DeveloperExecutionReport(
            project_id=project.project_id,
            workflow_id=run.workflow_id,
            task_id=task_input.task_id,
            execution_id=execution_id,
            agent_id=DEVELOPER_AGENT_ID,
            agent_version="1.0.0",
            status=status,
            implementation_summary=summary,
            changeset_artifact_id=chg_env.artifact_id if chg_env else None,
            changed_files=changed,
            created_files=created,
            modified_files=modified,
            deleted_files=deleted,
            commands_executed=commands,
            validation_results={
                "commands_total": len(commands),
                "commands_passed": sum(1 for c in commands if c.validation_passed),
                "all_passed": status == ExecutionOutcomeStatus.SUCCEEDED,
            },
            acceptance_criteria_results=ac_results,
            execution_duration=duration_sec,
            retry_count=retry_count,
            failure_details=failures,
            known_limitations=known_limitations or [],
            requires_human_attention=requires_human_attention,
        )
        rpt_env = persist_fn("developer_execution_report", report.model_dump(mode="json"))

        self.store.record_agent_execution(
            execution_id=execution_id,
            workflow_id=run.workflow_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            agent_id=DEVELOPER_AGENT_ID,
            status=agent_status.value,
            started_at=started_at,
            completed_at=utc_now(),
            duration_ms=duration_sec * 1000.0,
            requested_provider=getattr(model_res, "requested_provider", None),
            requested_model=getattr(model_res, "requested_model", None),
            actual_provider=getattr(model_res, "actual_provider", None),
            actual_model=getattr(model_res, "actual_model", None),
            fallback_used=bool(getattr(model_res, "fallback_used", False)),
            fallback_reason=getattr(model_res, "fallback_reason", None),
            iterations_used=int(getattr(model_res, "iterations_used", 0)),
            tool_calls_used=int(getattr(model_res, "tool_calls_used", 0)),
            validation_status=(
                model_res.validation_status.value
                if model_res is not None
                else "not_run"
            ),
            errors=[{"code": status.value, "message": f} for f in failures],
            output_preview=summary[:500],
            attempt_id=getattr(model_res, "attempt_id", None),
            attempt_order=int(getattr(model_res, "attempt_order", 1) or 1),
            prompt_tokens=getattr(model_res, "prompt_tokens", None),
            completion_tokens=getattr(model_res, "completion_tokens", None),
            total_tokens=getattr(model_res, "total_tokens", None),
            timeout_stage=getattr(model_res, "timeout_stage", None),
            error_category=getattr(model_res, "error_category", None),
            http_status=getattr(model_res, "http_status", None),
            retry_count=int(getattr(model_res, "retry_count", 0) or 0),
            rate_limit=getattr(model_res, "rate_limit", None),
            failover_history=getattr(model_res, "failover_history", None),
            timing_breakdown=getattr(model_res, "timing_breakdown", None),
        )

        final_event = (
            EVENT_DEV_TASK_COMPLETED
            if status == ExecutionOutcomeStatus.SUCCEEDED
            else EVENT_DEV_TASK_FAILED
        )
        self._emit(
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            event_type=final_event,
            actor_type="development_engine",
            actor_id="developer_execution_manager",
            safe_metadata={
                "execution_id": execution_id,
                "task_id": task_input.task_id,
                "agent_id": DEVELOPER_AGENT_ID,
                "agent_version": "1.0.0",
                "status": status.value,
                "changed_files": changed,
                "retry_count": retry_count,
                "actual_provider": getattr(model_res, "actual_provider", None),
                "actual_model": getattr(model_res, "actual_model", None),
            },
            message=f"Developer task '{task_input.task_id}' -> {status.value}",
        )
        return DeveloperTaskOutcome(
            report=report,
            report_artifact=rpt_env,
            changeset_artifact=chg_env,
            validation_artifact=val_env,
            changeset=changeset,
            requires_human_attention=requires_human_attention,
            attention_reason=attention_reason,
        )


__all__ = [
    "EVENT_DEV_CHANGE_APPLIED",
    "EVENT_DEV_CHANGE_PROPOSED",
    "EVENT_DEV_CHANGE_REJECTED",
    "EVENT_DEV_CHANGE_VALIDATED",
    "EVENT_DEV_COMMAND_COMPLETED",
    "EVENT_DEV_COMMAND_STARTED",
    "EVENT_DEV_CONTEXT_BUILT",
    "EVENT_DEV_CORRECTION_STARTED",
    "EVENT_DEV_REQUIRES_ATTENTION",
    "EVENT_DEV_ROLLBACK_COMPLETED",
    "EVENT_DEV_ROLLBACK_STARTED",
    "EVENT_DEV_SANDBOX_STARTED",
    "EVENT_DEV_TASK_COMPLETED",
    "EVENT_DEV_TASK_FAILED",
    "EVENT_DEV_TASK_STARTED",
    "EVENT_DEV_VALIDATION_FAILED",
    "EVENT_DEV_VALIDATION_PASSED",
    "DeveloperExecutionManager",
    "DeveloperTaskOutcome",
]
