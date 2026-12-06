"""Canonical Full SDLC workflow composition, dynamic scheduling, and delivery builder."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from torq_studio.agents.contracts import EngineeringPlan
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    DeveloperExecutionReport,
    DevelopmentExecutionSummary,
    StructuredCommandRequest,
)
from torq_studio.development.workflow import build_development_work_items
from torq_studio.errors import WorkflowError, WorkspaceSecurityError
from torq_studio.orchestration.dependency_resolver import TaskDependencyResolver
from torq_studio.orchestration.events import EVENT_STAGE_STARTED, EVENT_WORKFLOW_CREATED
from torq_studio.orchestration.models import (
    Project,
    StageStatus,
    WorkflowRun,
    WorkflowStage,
    WorkflowStatus,
    WorkItem,
    WorkItemStatus,
)
from torq_studio.quality.artifact_checks import (
    build_workspace_reader,
    require_fresh_artifact,
    to_artifact_reference,
)
from torq_studio.quality.contracts import (
    CODE_REVIEWER_ID,
    DEBUGGER_AGENT_ID,
    DOCUMENTATION_AGENT_ID,
    QA_ENGINEER_ID,
    FinalDeliveryReport,
)
from torq_studio.workflows.contracts import (
    FULL_SDLC_WORKFLOW_ID,
    STAGE_CODE_REVIEW,
    STAGE_CONDITIONAL_DEBUGGING,
    STAGE_DOCUMENTATION,
    STAGE_ENGINEERING_PLANNING,
    STAGE_IMPLEMENTATION,
    STAGE_PROJECT_INIT,
    STAGE_QA_TESTING,
    STAGE_RE_REVIEW_RETEST,
    STAGE_REMEDIATION,
    STAGE_REQUIREMENTS_ANALYSIS,
    STAGE_SOLUTION_ARCHITECTURE,
    FullDeliveryStatus,
    FullSDLCFinalReport,
    FullSDLCProjectInput,
    build_full_sdlc_workflow_definition,
)
from torq_studio.workflows.failure_classifier import FailureClassifier
from torq_studio.workflows.lineage import ArtifactLineageService

if TYPE_CHECKING:
    from torq_studio.orchestration.approval_manager import ApprovalManager
    from torq_studio.orchestration.events import WorkflowEventBus
    from torq_studio.persistence.artifact_store import ArtifactEnvelope, ArtifactStore
    from torq_studio.persistence.factory_store import FactoryStore


class WorkflowCompositionService:
    """Binds planning, implementation, quality, lineage, and delivery under ``full_sdlc_v1``."""

    def __init__(
        self,
        *,
        store: FactoryStore,
        artifact_store: ArtifactStore,
        approval_manager: ApprovalManager,
        event_bus: WorkflowEventBus,
        lineage_service: ArtifactLineageService | None = None,
        failure_classifier: FailureClassifier | None = None,
        allow_studio_repo_root: bool = False,
        max_correction_cycles: int = 2,
        max_review_cycles: int = 2,
        max_qa_remediation_cycles: int = 2,
    ) -> None:
        self.store = store
        self.artifact_store = artifact_store
        self.approvals = approval_manager
        self.event_bus = event_bus
        self.lineage = lineage_service or ArtifactLineageService(
            store, artifact_store, approval_manager
        )
        self.classifier = failure_classifier or FailureClassifier()
        self.allow_studio_repo_root = allow_studio_repo_root
        self.max_correction_cycles = max_correction_cycles
        self.max_review_cycles = max_review_cycles
        self.max_qa_remediation_cycles = max_qa_remediation_cycles

    # ── Stage 1: Project Initialization & Safe Brief Intake ──────────

    def initialize_project_workflow(
        self,
        project_input: FullSDLCProjectInput,
        *,
        workflow_id: str | None = None,
        actor_id: str = "user",
    ) -> WorkflowRun:
        """Create (or idempotently retrieve) a ``full_sdlc_v1`` workflow run."""
        if project_input.idempotency_key:
            with self.store.read_connection() as conn:
                if project_input.project_id:
                    rows = conn.execute(
                        "SELECT workflow_id, metadata_json FROM workflow_runs "
                        "WHERE project_id = ? ORDER BY created_at ASC",
                        (project_input.project_id,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT workflow_id, metadata_json FROM workflow_runs "
                        "ORDER BY created_at ASC"
                    ).fetchall()
            for row in rows:
                try:
                    meta = json.loads(row["metadata_json"] or "{}")
                except json.JSONDecodeError:
                    meta = {}
                if meta.get("idempotency_key") == project_input.idempotency_key:
                    found = self.store.get_workflow_run(str(row["workflow_id"]))
                    if found is not None:
                        return found

        ws_path = Path(project_input.workspace_root).resolve()
        if not ws_path.exists() or not ws_path.is_dir():
            raise WorkflowError(
                f"Target workspace '{project_input.workspace_root}' does not exist "
                "or is not a directory.",
                safe_detail="invalid workspace root",
            )

        # Validate workspace root via PathGuard/WorkspacePolicy without writing anything
        try:
            _, _, reader = build_workspace_reader(
                ws_path, allow_studio_repo_root=self.allow_studio_repo_root
            )
            workspace_entries = reader.list_files(".", max_entries=60)
        except ValidationError as exc:
            raise WorkspaceSecurityError(
                str(exc),
                path=str(ws_path),
                safe_detail="workspace policy rejected",
            ) from exc

        project = self._resolve_or_create_project(
            project_id=project_input.project_id,
            project_name=project_input.project_name,
            workspace_root=str(ws_path),
            actor_id=actor_id,
            description=(
                project_input.brief.problem_statement or project_input.brief.project_description
            ),
        )

        resolved_wf_id = workflow_id or f"wf-sdlc-{uuid.uuid4().hex[:10]}"
        sdlc_def = build_full_sdlc_workflow_definition(
            max_correction_cycles=self.max_correction_cycles,
            max_review_cycles=self.max_review_cycles,
            max_qa_remediation_cycles=self.max_qa_remediation_cycles,
        )
        wf_def = sdlc_def.to_workflow_definition()
        self.store.save_workflow_definition(wf_def)

        existing_ctx = project_input.brief.existing_project_context
        if not existing_ctx and workspace_entries:
            existing_ctx = "Detected workspace entries (read-only): " + ", ".join(
                workspace_entries[:25]
            )

        brief_payload = project_input.brief.model_dump(mode="json")
        if existing_ctx:
            brief_payload["existing_project_context"] = existing_ctx

        work_items = [
            WorkItem(
                work_item_id=f"wi-req-{uuid.uuid4().hex[:8]}",
                workflow_id=resolved_wf_id,
                stage_id=STAGE_REQUIREMENTS_ANALYSIS,
                title="Requirements Analysis",
                description="Produce structured RequirementsSpecification from user project brief.",
                assigned_agent_id="requirements_analyst",
                artifact_type="requirements_specification",
                input_payload=brief_payload,
            ),
            WorkItem(
                work_item_id=f"wi-arch-{uuid.uuid4().hex[:8]}",
                workflow_id=resolved_wf_id,
                stage_id=STAGE_SOLUTION_ARCHITECTURE,
                title="Solution Architecture",
                description=(
                    "Produce ArchitectureSpecification from latest approved "
                    "RequirementsSpecification."
                ),
                assigned_agent_id="solution_architect",
                artifact_type="architecture_specification",
                input_payload={
                    "project_metadata": dict(project_input.brief.project_metadata),
                    "existing_repository_context": existing_ctx,
                    "confirmed_technology_constraints": list(
                        project_input.confirmed_technology_constraints
                    ),
                    "architectural_preferences": list(project_input.architectural_preferences),
                },
            ),
            WorkItem(
                work_item_id=f"wi-plan-{uuid.uuid4().hex[:8]}",
                workflow_id=resolved_wf_id,
                stage_id=STAGE_ENGINEERING_PLANNING,
                title="Engineering Planning",
                description=(
                    "Produce dependency-validated EngineeringPlan from approved Requirements "
                    "and Architecture specifications."
                ),
                assigned_agent_id="engineering_planner",
                artifact_type="engineering_plan",
                input_payload={
                    "project_metadata": dict(project_input.brief.project_metadata),
                    "existing_workspace_context": existing_ctx,
                    "confirmed_development_constraints": list(
                        project_input.confirmed_development_constraints
                    ),
                    "planning_preferences": list(project_input.planning_preferences),
                },
            ),
            WorkItem(
                work_item_id=f"wi-cr-{uuid.uuid4().hex[:8]}",
                workflow_id=resolved_wf_id,
                stage_id=STAGE_CODE_REVIEW,
                title="Independent Code Review",
                description="Review implemented changesets against approved specs and conventions.",
                assigned_agent_id=CODE_REVIEWER_ID,
                artifact_type="code_review_report",
                input_payload={},
            ),
            WorkItem(
                work_item_id=f"wi-qa-{uuid.uuid4().hex[:8]}",
                workflow_id=resolved_wf_id,
                stage_id=STAGE_QA_TESTING,
                title="QA Test Planning & Sandbox Execution",
                description="Discover tests, build QATestPlan, execute Docker verification suite.",
                assigned_agent_id=QA_ENGINEER_ID,
                artifact_type="qa_test_execution_report",
                input_payload={},
            ),
            WorkItem(
                work_item_id=f"wi-dbg-{uuid.uuid4().hex[:8]}",
                workflow_id=resolved_wf_id,
                stage_id=STAGE_CONDITIONAL_DEBUGGING,
                title="Conditional Root Cause Diagnosis",
                description="Analyze actionable failures and propose bounded remediation.",
                assigned_agent_id=DEBUGGER_AGENT_ID,
                artifact_type="debugging_report",
                input_payload={},
            ),
            WorkItem(
                work_item_id=f"wi-rem-{uuid.uuid4().hex[:8]}",
                workflow_id=resolved_wf_id,
                stage_id=STAGE_REMEDIATION,
                title="Approved Remediation Implementation",
                description="Execute approved remediation tasks through DeveloperAgent.",
                assigned_agent_id=DEVELOPER_AGENT_ID,
                artifact_type="developer_execution_report",
                input_payload={"remediation_placeholder": True},
            ),
            WorkItem(
                work_item_id=f"wi-ret-{uuid.uuid4().hex[:8]}",
                workflow_id=resolved_wf_id,
                stage_id=STAGE_RE_REVIEW_RETEST,
                title="Re-Review and QA Retest",
                description="Re-verify remediated changesets via Code Reviewer and QA Engineer.",
                assigned_agent_id=QA_ENGINEER_ID,
                artifact_type="qa_test_execution_report",
                input_payload={},
            ),
            WorkItem(
                work_item_id=f"wi-doc-{uuid.uuid4().hex[:8]}",
                workflow_id=resolved_wf_id,
                stage_id=STAGE_DOCUMENTATION,
                title="Verified Documentation Generation",
                description="Produce evidence-grounded DocumentationPackage.",
                assigned_agent_id=DOCUMENTATION_AGENT_ID,
                artifact_type="documentation_package",
                input_payload={},
            ),
        ]

        serialized_cmds = {
            task_id: [cmd.model_dump(mode="json") for cmd in cmds]
            for task_id, cmds in project_input.validation_commands_by_task.items()
        }
        run = WorkflowRun(
            workflow_id=resolved_wf_id,
            project_id=project.project_id,
            workflow_definition_id=wf_def.workflow_definition_id,
            status=WorkflowStatus.CREATED,
            metadata={
                "workflow_template": "full_sdlc",
                "contract_version": sdlc_def.version,
                "brief_project_name": project_input.brief.project_name,
                "phase_5_ready": False,
                "materialize_documentation": project_input.materialize_documentation,
                "target_files_by_task": {
                    k: list(v) for k, v in project_input.target_files_by_task.items()
                },
                "validation_commands_by_task": serialized_cmds,
                "review_cycle": 0,
                "qa_remediation_cycle": 0,
                "qa_passed": False,
                "child_workflow_ids": [],
                **(
                    {"idempotency_key": project_input.idempotency_key}
                    if project_input.idempotency_key
                    else {}
                ),
            },
        )
        stages = [
            WorkflowStage(
                stage_id=sd.stage_id,
                workflow_id=resolved_wf_id,
                name=sd.name,
                description=sd.description,
                sequence=sd.sequence,
                assigned_agent_id=sd.assigned_agent_id,
                depends_on=list(sd.depends_on),
                requires_approval=sd.requires_approval,
            )
            for sd in wf_def.stages
        ]
        TaskDependencyResolver.validate_and_order_stages(stages)
        created_event = self.event_bus.build_event(
            workflow_id=resolved_wf_id,
            project_id=project.project_id,
            event_type=EVENT_WORKFLOW_CREATED,
            actor_type="user" if actor_id == "user" else "system",
            actor_id=actor_id,
            safe_metadata={
                "workflow_definition_id": FULL_SDLC_WORKFLOW_ID,
                "stage_count": len(stages),
                "work_item_count": len(work_items),
            },
        )
        self.store.create_workflow_bundle(run, stages, work_items, [created_event])

        # Persist immutable user_project_brief provenance artifact bound to Stage 1 FK
        brief_env = self.artifact_store.create_artifact(
            project_id=project.project_id,
            workflow_id=resolved_wf_id,
            stage_id=STAGE_REQUIREMENTS_ANALYSIS,
            artifact_type="user_project_brief",
            producer_agent_id=actor_id,
            content=json.dumps(brief_payload, indent=2, sort_keys=True),
            content_format="json",
            validation_status="valid",
            metadata={
                "intake_phase": STAGE_PROJECT_INIT,
                "project_name": project_input.project_name,
                "workspace_entry_count": len(workspace_entries),
            },
        )
        run.metadata["brief_artifact_id"] = brief_env.artifact_id
        self.store.update_workflow_run(run)
        return run

    def _resolve_or_create_project(
        self,
        *,
        project_id: str | None,
        project_name: str,
        workspace_root: str,
        actor_id: str,
        description: str,
    ) -> Project:
        if project_id:
            existing = self.store.get_project(project_id)
            if existing is not None:
                if Path(existing.workspace_root).resolve() != Path(workspace_root).resolve():
                    raise WorkflowError(
                        f"Project '{project_id}' already exists with workspace_root "
                        f"'{existing.workspace_root}', cannot bind conflicting root "
                        f"'{workspace_root}'.",
                        safe_detail="project workspace conflict",
                    )
                return existing
            proj = Project(
                project_id=project_id,
                name=project_name,
                description=description,
                workspace_root=workspace_root,
                metadata={"created_by": actor_id},
            )
            return self.store.save_project(proj)

        resolved_id = f"proj-{uuid.uuid4().hex[:10]}"
        proj = Project(
            project_id=resolved_id,
            name=project_name,
            description=description,
            workspace_root=workspace_root,
            metadata={"created_by": actor_id},
        )
        return self.store.save_project(proj)

    # ── Stage 8/9: Dynamic Developer Task Scheduling from Approved Plan ──

    def _latest_approved_artifact(
        self, workflow_id: str, artifact_type: str
    ) -> ArtifactEnvelope:
        envs = self.artifact_store.list_artifacts(
            workflow_id=workflow_id,
            artifact_type=artifact_type,
            latest_only=True,
            verify_integrity=True,
        )
        if not envs:
            raise WorkflowError(
                f"Workflow '{workflow_id}' missing required upstream artifact '{artifact_type}'.",
                workflow_id=workflow_id,
                safe_detail="missing approved upstream artifact",
            )
        latest_env = envs[-1]
        return require_fresh_artifact(
            self.artifact_store,
            to_artifact_reference(latest_env),
            expected_type=artifact_type,
            require_approved=True,
        )

    def schedule_approved_implementation_tasks(self, workflow_id: str) -> list[WorkItem]:
        """Populate ``STAGE_IMPLEMENTATION`` from the latest approved ``EngineeringPlan``."""
        run = self.store.get_workflow_run(workflow_id)
        if run is None:
            raise WorkflowError(f"Workflow '{workflow_id}' not found.")
        project = self.store.get_project(run.project_id)
        if project is None:
            raise WorkflowError(f"Project '{run.project_id}' not found.", workflow_id=workflow_id)

        existing_items = self.store.get_work_items(workflow_id, STAGE_IMPLEMENTATION)
        if existing_items:
            return existing_items

        req_env = self._latest_approved_artifact(workflow_id, "requirements_specification")
        arch_env = self._latest_approved_artifact(workflow_id, "architecture_specification")
        plan_env = self._latest_approved_artifact(workflow_id, "engineering_plan")

        plan = EngineeringPlan.model_validate(json.loads(plan_env.content))
        if not plan.readiness_report.ready_for_developer_execution:
            raise WorkflowError(
                f"EngineeringPlan '{plan_env.artifact_id}@v{plan_env.version}' is not marked "
                "ready_for_developer_execution=True.",
                workflow_id=workflow_id,
                stage=STAGE_IMPLEMENTATION,
                safe_detail="plan not ready for developer execution",
            )

        raw_targets = run.metadata.get("target_files_by_task", {})
        targets_map: dict[str, list[str]] = (
            {str(k): [str(p) for p in v] for k, v in raw_targets.items() if isinstance(v, list)}
            if isinstance(raw_targets, dict)
            else {}
        )
        raw_cmds = run.metadata.get("validation_commands_by_task", {})
        cmds_map: dict[str, list[StructuredCommandRequest]] = {}
        if isinstance(raw_cmds, dict):
            for tid, cmd_list in raw_cmds.items():
                if isinstance(cmd_list, list):
                    cmds_map[str(tid)] = [
                        StructuredCommandRequest.model_validate(c) for c in cmd_list
                    ]

        dev_items = build_development_work_items(
            project_id=project.project_id,
            workspace_root=project.workspace_root,
            engineering_plan=plan,
            engineering_plan_artifact_id=plan_env.artifact_id,
            engineering_plan_version=plan_env.version,
            stage_id=STAGE_IMPLEMENTATION,
            workflow_id=workflow_id,
            validation_commands_by_task=cmds_map,
            target_files_by_task=targets_map,
            context_artifact_ids=[
                req_env.artifact_id,
                arch_env.artifact_id,
                plan_env.artifact_id,
            ],
        )
        ordered = list(TaskDependencyResolver.validate_and_order(dev_items))
        for wi in ordered:
            self.store.save_work_item(wi)

        # Bind approved refs into run metadata & pre-seeded Phase 6 stage work items
        shared_refs = {
            "requirements_artifact_ref": to_artifact_reference(req_env).model_dump(mode="json"),
            "architecture_artifact_ref": to_artifact_reference(arch_env).model_dump(mode="json"),
            "engineering_plan_artifact_ref": to_artifact_reference(plan_env).model_dump(
                mode="json"
            ),
        }
        for q_stage_id in (
            STAGE_CODE_REVIEW,
            STAGE_QA_TESTING,
            STAGE_CONDITIONAL_DEBUGGING,
            STAGE_REMEDIATION,
            STAGE_RE_REVIEW_RETEST,
            STAGE_DOCUMENTATION,
        ):
            for q_wi in self.store.get_work_items(workflow_id, q_stage_id):
                q_wi.input_payload = {**q_wi.input_payload, **shared_refs}
                self.store.save_work_item(q_wi)

        run.metadata.update(
            {
                "requirements_artifact_id": req_env.artifact_id,
                "requirements_version": req_env.version,
                "architecture_artifact_id": arch_env.artifact_id,
                "architecture_version": arch_env.version,
                "engineering_plan_artifact_id": plan_env.artifact_id,
                "engineering_plan_version": plan_env.version,
                "phase_5_ready": True,
                "scheduled_task_count": len(ordered),
            }
        )
        self.store.update_workflow_run(run)

        self.event_bus.emit(
            workflow_id=workflow_id,
            project_id=project.project_id,
            stage_id=STAGE_IMPLEMENTATION,
            event_type=EVENT_STAGE_STARTED,
            actor_type="orchestrator",
            actor_id="workflow_composition_service",
            safe_metadata={
                "event": "implementation_tasks_scheduled",
                "task_count": len(ordered),
                "engineering_plan_artifact_id": plan_env.artifact_id,
                "engineering_plan_version": plan_env.version,
            },
        )
        return ordered

    # ── Status Aggregation & Full Delivery Report Construction ───────

    def aggregate_parent_status(self, workflow_id: str) -> dict[str, Any]:
        """Compute canonical SDLC status summary across stages, approvals, and child runs."""
        run = self.store.get_workflow_run(workflow_id)
        if run is None:
            raise WorkflowError(f"Workflow '{workflow_id}' not found.")

        stages = self.store.get_stages(workflow_id)
        work_items = self.store.get_work_items(workflow_id)
        pending_approvals = self.approvals.get_pending_approvals(workflow_id=workflow_id)
        child_ids = list(run.metadata.get("child_workflow_ids", []))
        child_statuses: dict[str, str] = {}
        for cid in child_ids:
            child_run = self.store.get_workflow_run(str(cid))
            child_statuses[str(cid)] = (
                child_run.status.value if child_run is not None else "missing"
            )

        active_leases = self.store.list_execution_leases(workflow_id=workflow_id, status="active")
        active_claims = self.store.list_workspace_claims(workflow_id=workflow_id, status="active")
        batches = self.store.list_parallel_batches(workflow_id)
        conflicts = self.store.list_conflict_reports(workflow_id)

        return {
            "workflow_id": run.workflow_id,
            "project_id": run.project_id,
            "workflow_definition_id": run.workflow_definition_id,
            "status": run.status.value,
            "current_stage_id": run.current_stage_id,
            "stages": [
                {
                    "stage_id": st.stage_id,
                    "sequence": st.sequence,
                    "status": st.status.value,
                    "requires_approval": st.requires_approval,
                    "retry_count": st.retry_count,
                    "output_artifact_ids": list(st.output_artifact_ids),
                }
                for st in sorted(stages, key=lambda s: s.sequence)
            ],
            "work_item_counts": {
                "total": len(work_items),
                "succeeded": sum(1 for wi in work_items if wi.status == WorkItemStatus.SUCCEEDED),
                "failed": sum(1 for wi in work_items if wi.status == WorkItemStatus.FAILED),
                "pending": sum(1 for wi in work_items if wi.status == WorkItemStatus.PENDING),
                "running": sum(1 for wi in work_items if wi.status == WorkItemStatus.RUNNING),
                "skipped": sum(
                    1
                    for wi in work_items
                    if wi.stage_id
                    in {STAGE_CONDITIONAL_DEBUGGING, STAGE_REMEDIATION, STAGE_RE_REVIEW_RETEST}
                ),
            },
            "stage_statuses": {st.stage_id: st.status.value for st in stages},
            "pending_approvals": [
                {
                    "approval_id": apr.approval_id,
                    "stage_id": apr.stage_id,
                    "artifact_id": apr.artifact_id,
                    "artifact_version": apr.artifact_version,
                    "approval_type": apr.approval_type.value,
                }
                for apr in pending_approvals
            ],
            "child_workflow_statuses": child_statuses,
            "delivery_ready": bool(run.metadata.get("delivery_ready", False)),
            "handoff_status": run.metadata.get("handoff_status"),
            "parallel_execution": {
                "active_task_count": len(active_leases),
                "executing_work_item_ids": [
                    str(lease_row["work_item_id"]) for lease_row in active_leases
                ],
                "queued_work_item_ids": [
                    wi.work_item_id
                    for wi in work_items
                    if wi.status in {WorkItemStatus.PENDING, WorkItemStatus.READY}
                ],
                "active_leases": active_leases,
                "active_claims": active_claims,
                "latest_batch_status": str(batches[-1]["status"]) if batches else None,
                "conflict_alerts": [str(c["details"]) for c in conflicts],
                "fallback_reasons": run.metadata.get("parallel_fallback_reasons", []),
                "metrics": run.metadata.get("concurrency_metrics"),
            },
            "failure_reason": run.failure_reason,
            "classification": (
                self.classifier.classify(
                    run.failure_reason, stage_id=run.current_stage_id
                ).model_dump(mode="json")
                if run.failure_reason
                else None
            ),
        }

    def build_full_delivery_report(
        self,
        run: WorkflowRun,
        *,
        quality_report: FinalDeliveryReport,
    ) -> FullSDLCFinalReport:
        """Assemble the canonical ``FullSDLCFinalReport`` preserving honest completion state."""
        lineage_report = self.lineage.build_workflow_lineage(run.workflow_id)
        approval_history = self.lineage.summarize_approval_history(run.workflow_id)

        sum_envs = self.artifact_store.list_artifacts(
            workflow_id=run.workflow_id,
            artifact_type="development_execution_summary",
            latest_only=True,
        )
        dev_summary = (
            DevelopmentExecutionSummary.model_validate(json.loads(sum_envs[-1].content))
            if sum_envs
            else None
        )

        impl_items = self.store.get_work_items(run.workflow_id, STAGE_IMPLEMENTATION)
        completed_tasks = [
            str(wi.input_payload.get("task_id", wi.work_item_id))
            for wi in impl_items
            if wi.status == WorkItemStatus.SUCCEEDED
        ]
        incomplete_tasks = [
            str(wi.input_payload.get("task_id", wi.work_item_id))
            for wi in impl_items
            if wi.status != WorkItemStatus.SUCCEEDED
        ]

        dev_envs = self.artifact_store.list_artifacts(
            workflow_id=run.workflow_id,
            artifact_type="developer_execution_report",
            latest_only=False,
        )
        total_cmds = 0
        for env in dev_envs:
            dr = DeveloperExecutionReport.model_validate(json.loads(env.content))
            total_cmds += len(dr.commands_executed)

        if quality_report.delivery_ready:
            has_limits = bool(quality_report.known_limitations) or bool(incomplete_tasks)
            final_status = (
                FullDeliveryStatus.COMPLETED_WITH_LIMITATIONS
                if has_limits
                else FullDeliveryStatus.COMPLETED
            )
        elif run.status == WorkflowStatus.WAITING_FOR_APPROVAL:
            final_status = FullDeliveryStatus.REQUIRES_HUMAN_ATTENTION
        elif run.status == WorkflowStatus.FAILED:
            final_status = FullDeliveryStatus.FAILED
        else:
            final_status = FullDeliveryStatus.BLOCKED

        stages = self.store.get_stages(run.workflow_id)
        skipped_count = (
            int(bool(run.metadata.get("debugging_skipped")))
            + int(bool(run.metadata.get("remediation_skipped")))
            + int(bool(run.metadata.get("retest_skipped")))
        )
        retry_count = sum(st.retry_count for st in stages)

        return FullSDLCFinalReport(
            project_id=run.project_id,
            workflow_id=run.workflow_id,
            workflow_definition_id=run.workflow_definition_id,
            final_status=final_status,
            requirements_version=int(run.metadata.get("requirements_version", 1)),
            architecture_version=int(run.metadata.get("architecture_version", 1)),
            engineering_plan_version=int(run.metadata.get("engineering_plan_version", 1)),
            development_summary=dev_summary,
            completed_task_ids=completed_tasks,
            failed_or_deferred_task_ids=incomplete_tasks,
            quality_delivery_report=quality_report,
            human_approval_history=approval_history,
            artifact_lineage=lineage_report.artifacts,
            execution_metrics={
                "total_stages": len(stages),
                "skipped_stages": skipped_count,
                "stage_retry_count": retry_count,
                "implementation_work_items": len(impl_items),
                "developer_commands_executed": total_cmds,
                "artifact_count": len(lineage_report.artifacts),
                "lineage_valid": lineage_report.lineage_valid,
            },
        )

    def inspect_uncertain_side_effects(self, workflow_id: str) -> dict[str, Any]:
        """Identify any work items or execution steps left uncertain across restart/crash."""
        run = self.store.get_workflow_run(workflow_id)
        if run is None:
            raise WorkflowError(f"Workflow '{workflow_id}' not found.")
        stages = self.store.get_stages(workflow_id)
        items = self.store.get_work_items(workflow_id)
        uncertain_items = [
            {
                "work_item_id": wi.work_item_id,
                "stage_id": wi.stage_id,
                "title": wi.title,
                "status": wi.status.value,
                "assigned_agent_id": wi.assigned_agent_id,
            }
            for wi in items
            if wi.status == WorkItemStatus.RUNNING
        ]
        interrupted_stages = [
            {"stage_id": st.stage_id, "status": st.status.value}
            for st in stages
            if st.status in {StageStatus.RUNNING, StageStatus.WAITING_FOR_APPROVAL}
        ]
        return {
            "workflow_id": workflow_id,
            "workflow_status": run.status.value,
            "current_stage_id": run.current_stage_id,
            "uncertain_running_items": uncertain_items,
            "interrupted_stages": interrupted_stages,
            "safe_to_resume": run.status
            in {
                WorkflowStatus.PAUSED,
                WorkflowStatus.RECOVERY_REQUIRED,
                WorkflowStatus.WAITING_FOR_APPROVAL,
                WorkflowStatus.CREATED,
                WorkflowStatus.READY,
            },
        }


__all__ = ["WorkflowCompositionService"]
