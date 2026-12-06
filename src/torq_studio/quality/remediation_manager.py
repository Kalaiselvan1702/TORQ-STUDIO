"""Deterministic RemediationManager routing approved fixes through DeveloperAgent."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from torq_studio.agents.contracts import ArtifactReference, EngineeringPlan
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    DeveloperTaskInput,
)
from torq_studio.orchestration.models import (
    ApprovalRequest,
    ApprovalType,
    WorkItem,
)
from torq_studio.quality.artifact_checks import require_fresh_artifact
from torq_studio.quality.contracts import (
    CodeReviewReport,
    DebuggingReport,
    FindingSeverity,
    FindingStatus,
    RemediationRecord,
    TestImplementationRequest,
)
from torq_studio.quality.events import (
    EVENT_QUALITY_REMEDIATION_APPROVED,
    EVENT_QUALITY_REMEDIATION_REQUESTED,
    EVENT_QUALITY_WORKFLOW_BLOCKED,
)

if TYPE_CHECKING:
    from torq_studio.orchestration.approval_manager import ApprovalManager
    from torq_studio.orchestration.events import WorkflowEventBus
    from torq_studio.persistence.artifact_store import ArtifactEnvelope, ArtifactStore


@dataclass
class RemediationRouteResult:
    """Result of validating scope and routing a remediation request."""

    record: RemediationRecord
    record_artifact: ArtifactEnvelope
    developer_work_items: list[WorkItem]
    blocked_for_planning_revision: bool = False
    approval_request: ApprovalRequest | None = None


class RemediationManager:
    """Validates remediation scope against ``EngineeringPlan`` and routes to DeveloperAgent."""

    def __init__(
        self,
        *,
        artifact_store: ArtifactStore,
        approval_manager: ApprovalManager,
        event_bus: WorkflowEventBus,
        max_remediation_cycles: int = 2,
    ) -> None:
        self.artifact_store = artifact_store
        self.approval_manager = approval_manager
        self.event_bus = event_bus
        self.max_remediation_cycles = max_remediation_cycles

    @staticmethod
    def _load_approved_plan(
        artifact_store: ArtifactStore,
        plan_ref: ArtifactReference,
    ) -> tuple[ArtifactEnvelope, EngineeringPlan]:
        env = require_fresh_artifact(
            artifact_store,
            plan_ref,
            expected_type="engineering_plan",
            require_approved=True,
        )
        return env, EngineeringPlan.model_validate(json.loads(env.content))

    @staticmethod
    def _check_plan_scope(
        plan: EngineeringPlan,
        *,
        target_task_ids: list[str],
        affected_files: list[str],
    ) -> tuple[bool, str]:
        tasks_by_id = {t.task_id: t for t in plan.tasks}
        known_files: set[str] = set()
        for t in plan.tasks:
            known_files.update(f.replace("\\", "/") for f in t.expected_outputs)
            known_files.update(f.replace("\\", "/") for f in t.expected_inputs)

        for tid in target_task_ids:
            if tid not in tasks_by_id:
                return False, f"Task '{tid}' is outside the approved EngineeringPlan."

        out_of_scope = [
            fp.replace("\\", "/")
            for fp in affected_files
            if fp.replace("\\", "/") not in known_files
        ]
        if out_of_scope:
            return (
                False,
                f"Files outside approved EngineeringPlan task scope: {out_of_scope}",
            )
        return True, "Remediation stays within approved EngineeringPlan scope."

    def _persist_record(
        self,
        *,
        project_id: str,
        workflow_id: str,
        stage_id: str,
        record: RemediationRecord,
    ) -> ArtifactEnvelope:
        prior = self.artifact_store.list_artifacts(
            workflow_id=workflow_id,
            artifact_type="remediation_request",
            latest_only=True,
        )
        payload = json.dumps(record.model_dump(mode="json"), indent=2, sort_keys=True)
        if prior:
            return self.artifact_store.create_revision(
                prior[-1].artifact_id,
                producer_agent_id="remediation_manager",
                content=payload,
                content_format="json",
                validation_status="valid",
                metadata={
                    "status": record.status,
                    "within_approved_plan": record.within_approved_plan,
                },
                reject_duplicate_content=False,
            )
        return self.artifact_store.create_artifact(
            project_id=project_id,
            workflow_id=workflow_id,
            stage_id=stage_id,
            artifact_type="remediation_request",
            producer_agent_id="remediation_manager",
            content=payload,
            content_format="json",
            validation_status="valid",
            metadata={"status": record.status, "within_approved_plan": record.within_approved_plan},
        )

    def create_from_code_review(
        self,
        *,
        project_id: str,
        workflow_id: str,
        stage_id: str,
        remediation_stage_id: str,
        review_report: CodeReviewReport,
        plan_ref: ArtifactReference,
        attempt_number: int = 1,
        require_human_approval: bool = False,
        workspace_root: str = ".",
    ) -> RemediationRouteResult:
        """Convert blocking/changes-required review findings into scoped Developer work items."""
        plan_env, plan = self._load_approved_plan(self.artifact_store, plan_ref)
        open_findings = [
            f
            for f in review_report.findings
            if f.status == FindingStatus.OPEN
            and f.severity
            in {FindingSeverity.CRITICAL, FindingSeverity.HIGH, FindingSeverity.MEDIUM}
        ]
        affected_files = sorted({f.affected_file for f in open_findings if f.affected_file})
        task_ids = sorted({tid for f in open_findings for tid in f.related_task_ids})
        if not task_ids and plan.tasks:
            # Match by affected file back to owning plan task
            norm_affected = {p.replace("\\", "/") for p in affected_files}
            task_ids = [
                t.task_id
                for t in plan.tasks
                if any(tf.replace("\\", "/") in norm_affected for tf in t.expected_outputs)
            ] or [plan.tasks[0].task_id]

        within_plan, scope_reason = self._check_plan_scope(
            plan,
            target_task_ids=task_ids,
            affected_files=affected_files,
        )
        return self._finalize_route(
            project_id=project_id,
            workflow_id=workflow_id,
            stage_id=stage_id,
            remediation_stage_id=remediation_stage_id,
            source_type="code_review",
            source_report_id=review_report.report_id,
            task_ids=task_ids,
            affected_files=affected_files,
            within_plan=within_plan,
            requires_planning_revision=not within_plan,
            rationale=scope_reason,
            feedback_lines=[
                f"[{f.severity.value}] {f.title} ({f.affected_file}:{f.affected_line_start}): "
                f"{f.recommendation}"
                for f in open_findings
            ],
            plan=plan,
            plan_env=plan_env,
            attempt_number=attempt_number,
            require_human_approval=require_human_approval or not within_plan,
            workspace_root=workspace_root,
        )

    def create_from_debugging(
        self,
        *,
        project_id: str,
        workflow_id: str,
        stage_id: str,
        remediation_stage_id: str,
        debugging_report: DebuggingReport,
        plan_ref: ArtifactReference,
        attempt_number: int = 1,
        require_human_approval: bool = True,
        workspace_root: str = ".",
    ) -> RemediationRouteResult:
        """Validate ``DebuggingReport.proposed_remediation`` and route approved fixes."""
        plan_env, plan = self._load_approved_plan(self.artifact_store, plan_ref)
        prop = debugging_report.proposed_remediation
        within_plan, scope_reason = self._check_plan_scope(
            plan,
            target_task_ids=prop.related_failed_task_ids,
            affected_files=prop.affected_files,
        )
        needs_plan_rev = (
            debugging_report.needs_planning_revision
            or prop.requires_planning_revision
            or not prop.engineering_plan_sufficient
            or not within_plan
        )
        if needs_plan_rev and within_plan:
            scope_reason = "Debugger flagged that remediation requires an EngineeringPlan revision."

        return self._finalize_route(
            project_id=project_id,
            workflow_id=workflow_id,
            stage_id=stage_id,
            remediation_stage_id=remediation_stage_id,
            source_type="debugging",
            source_report_id=debugging_report.report_id,
            task_ids=prop.related_failed_task_ids,
            affected_files=prop.affected_files,
            within_plan=not needs_plan_rev,
            requires_planning_revision=needs_plan_rev,
            rationale=scope_reason,
            feedback_lines=[
                f"Root cause analysis ({debugging_report.report_id}): {prop.conceptual_changes}",
                f"Expected result: {prop.expected_result}",
            ],
            plan=plan,
            plan_env=plan_env,
            attempt_number=attempt_number,
            require_human_approval=require_human_approval or needs_plan_rev,
            workspace_root=workspace_root,
        )

    def create_from_qa_test_requests(
        self,
        *,
        project_id: str,
        workflow_id: str,
        stage_id: str,
        remediation_stage_id: str,
        requests: list[TestImplementationRequest],
        plan_ref: ArtifactReference,
        attempt_number: int = 1,
        require_human_approval: bool = True,
        workspace_root: str = ".",
    ) -> RemediationRouteResult:
        """Route missing QA test implementation requests through approval -> DeveloperAgent."""
        plan_env, plan = self._load_approved_plan(self.artifact_store, plan_ref)
        target_files = sorted({f for r in requests for f in r.target_test_files})
        task_ids = sorted({t for r in requests for t in r.related_task_ids}) or (
            [plan.tasks[0].task_id] if plan.tasks else []
        )
        within_plan, scope_reason = self._check_plan_scope(
            plan,
            target_task_ids=task_ids,
            affected_files=target_files,
        )
        return self._finalize_route(
            project_id=project_id,
            workflow_id=workflow_id,
            stage_id=stage_id,
            remediation_stage_id=remediation_stage_id,
            source_type="qa_missing_tests",
            source_report_id=requests[0].request_id if requests else "qa_tests",
            task_ids=task_ids,
            affected_files=target_files,
            within_plan=within_plan,
            requires_planning_revision=not within_plan,
            rationale=scope_reason,
            feedback_lines=[
                f"Implement missing test coverage ({r.request_id}): {r.description}"
                for r in requests
            ],
            plan=plan,
            plan_env=plan_env,
            attempt_number=attempt_number,
            require_human_approval=require_human_approval or not within_plan,
            workspace_root=workspace_root,
        )

    def _finalize_route(
        self,
        *,
        project_id: str,
        workflow_id: str,
        stage_id: str,
        remediation_stage_id: str,
        source_type: str,
        source_report_id: str,
        task_ids: list[str],
        affected_files: list[str],
        within_plan: bool,
        requires_planning_revision: bool,
        rationale: str,
        feedback_lines: list[str],
        plan: EngineeringPlan,
        plan_env: ArtifactEnvelope,
        attempt_number: int,
        require_human_approval: bool,
        workspace_root: str = ".",
    ) -> RemediationRouteResult:
        rem_id = f"remrec-{uuid.uuid4().hex[:8]}"
        if attempt_number > self.max_remediation_cycles or requires_planning_revision:
            status_val = "BLOCKED"
        elif require_human_approval:
            status_val = "PENDING_APPROVAL"
        else:
            status_val = "DISPATCHED"

        record = RemediationRecord(
            remediation_id=rem_id,
            source_type=source_type,  # type: ignore[arg-type]
            source_report_id=source_report_id,
            target_task_ids=task_ids,
            target_files=affected_files,
            within_approved_plan=within_plan,
            requires_planning_revision=requires_planning_revision,
            requires_human_approval=require_human_approval,
            attempt_number=attempt_number,
            status=status_val,  # type: ignore[arg-type]
            rationale=rationale,
        )
        rec_env = self._persist_record(
            project_id=project_id,
            workflow_id=workflow_id,
            stage_id=stage_id,
            record=record,
        )

        self.event_bus.emit(
            workflow_id=workflow_id,
            project_id=project_id,
            stage_id=stage_id,
            event_type=EVENT_QUALITY_REMEDIATION_REQUESTED,
            actor_type="orchestrator",
            actor_id="remediation_manager",
            safe_metadata={
                "remediation_id": rem_id,
                "source_type": source_type,
                "within_approved_plan": within_plan,
                "requires_planning_revision": requires_planning_revision,
                "attempt_number": attempt_number,
            },
        )

        if requires_planning_revision or attempt_number > self.max_remediation_cycles:
            self.event_bus.emit(
                workflow_id=workflow_id,
                project_id=project_id,
                stage_id=stage_id,
                event_type=EVENT_QUALITY_WORKFLOW_BLOCKED,
                actor_type="orchestrator",
                actor_id="remediation_manager",
                safe_metadata={
                    "remediation_id": rem_id,
                    "reason": rationale,
                    "requires_planning_revision": requires_planning_revision,
                },
            )
            apr_blocked = self.approval_manager.create_approval_request(
                workflow_id=workflow_id,
                stage_id=stage_id,
                artifact_id=rec_env.artifact_id,
                artifact_version=rec_env.version,
                approval_type=ApprovalType.STAGE_GATE,
                project_id=project_id,
            )
            return RemediationRouteResult(
                record=record,
                record_artifact=rec_env,
                developer_work_items=[],
                blocked_for_planning_revision=requires_planning_revision,
                approval_request=apr_blocked,
            )

        tasks_by_id = {t.task_id: t for t in plan.tasks}
        dev_items: list[WorkItem] = []
        feedback_text = "\n".join(feedback_lines)
        for tid in task_ids:
            task = tasks_by_id[tid]
            wi_id = f"wi-rem-{uuid.uuid4().hex[:8]}"
            dev_input = DeveloperTaskInput(
                project_id=project_id,
                workflow_id=workflow_id,
                stage_id=remediation_stage_id,
                work_item_id=wi_id,
                execution_id="pending",
                engineering_plan_artifact_id=plan_env.artifact_id,
                engineering_plan_version=plan_env.version,
                task_id=task.task_id,
                task_description=task.description,
                technical_instructions=f"{task.technical_instructions}\nRemediation:\n{feedback_text}",
                acceptance_criteria=list(task.acceptance_criteria),
                dependencies=list(task.dependencies),
                related_requirement_ids=list(task.related_requirement_ids),
                related_component_ids=list(task.related_component_ids),
                expected_inputs=list(task.expected_inputs),
                expected_outputs=list(task.expected_outputs),
                target_files=list(task.expected_outputs),
                allowed_workspace_roots=[workspace_root],
                validation_commands=[],
                correction_feedback=feedback_text,
                previous_validation_errors=feedback_lines,
            )
            payload = dev_input.model_dump(mode="json")
            payload.update(
                {
                    "task_title": task.title,
                    "remediation_id": rem_id,
                    "remediation_source_type": source_type,
                    "remediation_source_report_id": source_report_id,
                }
            )
            wi = WorkItem(
                work_item_id=wi_id,
                workflow_id=workflow_id,
                stage_id=remediation_stage_id,
                title=f"Remediation ({tid}): {task.title}",
                description=f"{task.description}\n\nRemediation directives:\n{feedback_text}",
                assigned_agent_id=DEVELOPER_AGENT_ID,
                target_files=list(task.expected_outputs),
                acceptance_criteria=list(task.acceptance_criteria),
                artifact_type="developer_execution_report",
                input_payload=payload,
            )
            dev_items.append(wi)

        apr: ApprovalRequest | None = None
        if require_human_approval:
            apr = self.approval_manager.create_approval_request(
                workflow_id=workflow_id,
                stage_id=stage_id,
                artifact_id=rec_env.artifact_id,
                artifact_version=rec_env.version,
                approval_type=ApprovalType.STAGE_GATE,
                project_id=project_id,
            )

        return RemediationRouteResult(
            record=record,
            record_artifact=rec_env,
            developer_work_items=dev_items,
            blocked_for_planning_revision=False,
            approval_request=apr,
        )

    def mark_remediation_approved(
        self,
        *,
        project_id: str,
        workflow_id: str,
        stage_id: str,
        remediation_id: str,
        actor_id: str,
    ) -> None:
        """Emit audit telemetry when human governance approves bounded remediation."""
        self.event_bus.emit(
            workflow_id=workflow_id,
            project_id=project_id,
            stage_id=stage_id,
            event_type=EVENT_QUALITY_REMEDIATION_APPROVED,
            actor_type="user",
            actor_id=actor_id,
            safe_metadata={"remediation_id": remediation_id},
        )


__all__ = ["RemediationManager", "RemediationRouteResult"]
