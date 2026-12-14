"""End-to-end Software Quality and Delivery Workflow coordinator & composition helpers."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools.registry import create_default_registry
from torq_studio.agents.contracts import ArtifactReference
from torq_studio.agents.registration import register_all_specialists
from torq_studio.config import StudioSettings
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    DeveloperExecutionReport,
    ExecutionOutcomeStatus,
)
from torq_studio.errors import WorkflowError
from torq_studio.orchestration.models import (
    ApprovalType,
    Project,
    StageDefinition,
    StageStatus,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
    WorkItem,
    WorkItemStatus,
)
from torq_studio.quality.artifact_checks import to_artifact_reference
from torq_studio.quality.contracts import (
    CODE_REVIEWER_ID,
    DEBUGGER_AGENT_ID,
    DOCUMENTATION_AGENT_ID,
    QA_ENGINEER_ID,
    CodeReviewReport,
    DebuggingReport,
    DocumentationPackage,
    FinalDeliveryReport,
    QATestExecutionReport,
    QAVerdict,
    RemediationRecord,
    ReviewVerdict,
)
from torq_studio.quality.debugging_manager import DebuggingManager
from torq_studio.quality.documentation_manager import DocumentationManager
from torq_studio.quality.events import (
    EVENT_DELIVERY_COMPLETED,
    EVENT_DELIVERY_READY,
    EVENT_QUALITY_RETEST_COMPLETED,
    EVENT_QUALITY_RETEST_STARTED,
    EVENT_QUALITY_WORKFLOW_BLOCKED,
)
from torq_studio.quality.qa_manager import QAManager
from torq_studio.quality.remediation_manager import RemediationManager
from torq_studio.quality.review_manager import ReviewManager
from torq_studio.runtime.events import StudioEventEmitter
from torq_studio.runtime.executor import AgentExecutor

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Sequence

    from torq_code.tools.registry import ToolRegistry
    from torq_studio.agents.contracts import EngineeringPlan
    from torq_studio.development.command_policy import CommandPolicy
    from torq_studio.development.execution_manager import DeveloperExecutionManager
    from torq_studio.orchestration.approval_manager import ApprovalManager
    from torq_studio.orchestration.events import WorkflowEventBus
    from torq_studio.orchestration.orchestrator import FactoryOrchestrator
    from torq_studio.orchestration.scheduler import AgentScheduler
    from torq_studio.persistence.artifact_store import ArtifactEnvelope, ArtifactStore
    from torq_studio.persistence.factory_store import FactoryStore
    from torq_studio.quality.review_policy import ReviewPolicyConfig
    from torq_studio.quality.test_runner import QAPolicyConfig

SOFTWARE_QUALITY_DELIVERY_WORKFLOW_ID = "software_quality_delivery_v1"
SOFTWARE_QUALITY_DELIVERY_WORKFLOW_NAME = "Software Quality and Delivery Workflow"

STAGE_IMPLEMENTATION = "implementation"
STAGE_CODE_REVIEW = "code_review"
STAGE_QA_TESTING = "qa_testing"
STAGE_CONDITIONAL_DEBUGGING = "conditional_debugging"
STAGE_REMEDIATION = "remediation"
STAGE_RE_REVIEW_RETEST = "re_review_retest"
STAGE_DOCUMENTATION = "documentation"
STAGE_DOCUMENTATION_APPROVAL = "documentation_approval"
STAGE_FINAL_DELIVERY = "final_delivery"


def build_software_quality_delivery_workflow_definition() -> WorkflowDefinition:
    """Return the canonical 9-stage Phase 5+6 implementation, review, QA, debug & docs workflow."""
    return WorkflowDefinition(
        workflow_definition_id=SOFTWARE_QUALITY_DELIVERY_WORKFLOW_ID,
        name=SOFTWARE_QUALITY_DELIVERY_WORKFLOW_NAME,
        description=(
            "Coordinates implementation, independent code review, sandboxed QA testing, "
            "conditional debugging, approved remediation, retest, verified documentation, "
            "human delivery approval, and final auditable handoff."
        ),
        version="1.0.0",
        stages=[
            StageDefinition(
                stage_id=STAGE_IMPLEMENTATION,
                name="Implementation",
                description="Execute approved EngineeringPlan tasks via DeveloperAgent.",
                sequence=1,
                assigned_agent_id=DEVELOPER_AGENT_ID,
                depends_on=[],
                requires_approval=False,
            ),
            StageDefinition(
                stage_id=STAGE_CODE_REVIEW,
                name="Code Review",
                description="Independent read-only CodeReviewer inspection.",
                sequence=2,
                assigned_agent_id=CODE_REVIEWER_ID,
                depends_on=[STAGE_IMPLEMENTATION],
                requires_approval=False,
            ),
            StageDefinition(
                stage_id=STAGE_QA_TESTING,
                name="QA Testing",
                description="Structured QA planning and Docker sandbox verification.",
                sequence=3,
                assigned_agent_id=QA_ENGINEER_ID,
                depends_on=[STAGE_CODE_REVIEW],
                requires_approval=False,
            ),
            StageDefinition(
                stage_id=STAGE_CONDITIONAL_DEBUGGING,
                name="Conditional Debugging",
                description="Root-cause diagnosis triggered only for actionable failures.",
                sequence=4,
                assigned_agent_id=DEBUGGER_AGENT_ID,
                depends_on=[STAGE_QA_TESTING],
                requires_approval=False,
            ),
            StageDefinition(
                stage_id=STAGE_REMEDIATION,
                name="Remediation",
                description="Approved DeveloperAgent remediation within EngineeringPlan bounds.",
                sequence=5,
                assigned_agent_id=DEVELOPER_AGENT_ID,
                depends_on=[STAGE_CONDITIONAL_DEBUGGING],
                requires_approval=False,
            ),
            StageDefinition(
                stage_id=STAGE_RE_REVIEW_RETEST,
                name="Re-Review & QA Retest",
                description="Verify approved remediations with fresh Code Review and QA tests.",
                sequence=6,
                assigned_agent_id=QA_ENGINEER_ID,
                depends_on=[STAGE_REMEDIATION],
                requires_approval=False,
            ),
            StageDefinition(
                stage_id=STAGE_DOCUMENTATION,
                name="Documentation",
                description="Generate verified Markdown DocumentationPackage.",
                sequence=7,
                assigned_agent_id=DOCUMENTATION_AGENT_ID,
                depends_on=[STAGE_RE_REVIEW_RETEST],
                requires_approval=False,
            ),
            StageDefinition(
                stage_id=STAGE_DOCUMENTATION_APPROVAL,
                name="Documentation Approval",
                description="Human review and governance sign-off of DocumentationPackage.",
                sequence=8,
                assigned_agent_id=None,
                depends_on=[STAGE_DOCUMENTATION],
                requires_approval=True,
            ),
            StageDefinition(
                stage_id=STAGE_FINAL_DELIVERY,
                name="Final Delivery",
                description="Persist auditable FinalDeliveryReport concluding SDLC verification.",
                sequence=9,
                assigned_agent_id=None,
                depends_on=[STAGE_DOCUMENTATION_APPROVAL],
                requires_approval=False,
            ),
        ],
    )


def create_quality_delivery_workflow(
    orchestrator: FactoryOrchestrator,
    *,
    project_id: str,
    engineering_plan: EngineeringPlan,
    engineering_plan_artifact: ArtifactEnvelope,
    requirements_artifact: ArtifactEnvelope,
    architecture_artifact: ArtifactEnvelope,
    task_ids: list[str] | None = None,
    workflow_id: str | None = None,
    materialize_documentation: bool = False,
) -> WorkflowRun:
    """Create a complete 9-stage ``Software Quality and Delivery Workflow`` run."""
    from torq_studio.development.workflow import build_development_work_items

    project = orchestrator.get_project(project_id)
    if project is None:
        raise WorkflowError(f"Project '{project_id}' not found.")
    definition = build_software_quality_delivery_workflow_definition()
    impl_items = build_development_work_items(
        project_id=project_id,
        workspace_root=project.workspace_root,
        engineering_plan=engineering_plan,
        engineering_plan_artifact_id=engineering_plan_artifact.artifact_id,
        engineering_plan_version=engineering_plan_artifact.version,
        stage_id=STAGE_IMPLEMENTATION,
        task_ids=task_ids,
    )
    shared_refs = {
        "requirements_artifact_ref": to_artifact_reference(requirements_artifact).model_dump(
            mode="json"
        ),
        "architecture_artifact_ref": to_artifact_reference(architecture_artifact).model_dump(
            mode="json"
        ),
        "engineering_plan_artifact_ref": to_artifact_reference(
            engineering_plan_artifact
        ).model_dump(mode="json"),
    }

    quality_items = [
        WorkItem(
            work_item_id=f"wi-cr-{uuid.uuid4().hex[:8]}",
            workflow_id="placeholder",
            stage_id=STAGE_CODE_REVIEW,
            title="Independent Code Review",
            description="Review implemented changesets against approved specs and conventions.",
            assigned_agent_id=CODE_REVIEWER_ID,
            artifact_type="code_review_report",
            input_payload={**shared_refs},
        ),
        WorkItem(
            work_item_id=f"wi-qa-{uuid.uuid4().hex[:8]}",
            workflow_id="placeholder",
            stage_id=STAGE_QA_TESTING,
            title="QA Test Planning & Sandbox Execution",
            description="Discover tests, build QATestPlan, execute Docker verification suite.",
            assigned_agent_id=QA_ENGINEER_ID,
            artifact_type="qa_test_execution_report",
            input_payload={**shared_refs},
        ),
        WorkItem(
            work_item_id=f"wi-dbg-{uuid.uuid4().hex[:8]}",
            workflow_id="placeholder",
            stage_id=STAGE_CONDITIONAL_DEBUGGING,
            title="Conditional Root Cause Diagnosis",
            description="Analyze actionable failures and propose bounded remediation.",
            assigned_agent_id=DEBUGGER_AGENT_ID,
            artifact_type="debugging_report",
            input_payload={**shared_refs},
        ),
        WorkItem(
            work_item_id=f"wi-rem-{uuid.uuid4().hex[:8]}",
            workflow_id="placeholder",
            stage_id=STAGE_REMEDIATION,
            title="Approved Remediation Implementation",
            description="Execute approved remediation tasks through DeveloperAgent.",
            assigned_agent_id=DEVELOPER_AGENT_ID,
            artifact_type="developer_execution_report",
            input_payload={**shared_refs, "remediation_placeholder": True},
        ),
        WorkItem(
            work_item_id=f"wi-ret-{uuid.uuid4().hex[:8]}",
            workflow_id="placeholder",
            stage_id=STAGE_RE_REVIEW_RETEST,
            title="Re-Review and QA Retest",
            description="Re-verify remediated changesets via Code Reviewer and QA Engineer.",
            assigned_agent_id=QA_ENGINEER_ID,
            artifact_type="qa_test_execution_report",
            input_payload={**shared_refs},
        ),
        WorkItem(
            work_item_id=f"wi-doc-{uuid.uuid4().hex[:8]}",
            workflow_id="placeholder",
            stage_id=STAGE_DOCUMENTATION,
            title="Verified Documentation Generation",
            description="Produce evidence-grounded DocumentationPackage.",
            assigned_agent_id=DOCUMENTATION_AGENT_ID,
            artifact_type="documentation_package",
            input_payload={**shared_refs},
        ),
    ]

    all_items = [*impl_items, *quality_items]
    return orchestrator.create_workflow(
        project_id=project_id,
        definition=definition,
        work_items=all_items,
        workflow_id=workflow_id,
        metadata={
            "workflow_template": "software_quality_delivery",
            "engineering_plan_artifact_id": engineering_plan_artifact.artifact_id,
            "engineering_plan_version": engineering_plan_artifact.version,
            "requirements_artifact_id": requirements_artifact.artifact_id,
            "requirements_version": requirements_artifact.version,
            "architecture_artifact_id": architecture_artifact.artifact_id,
            "architecture_version": architecture_artifact.version,
            "materialize_documentation": materialize_documentation,
            "review_cycle": 0,
            "qa_remediation_cycle": 0,
            "qa_passed": False,
        },
    )


def build_final_delivery_report(
    artifact_store: ArtifactStore,
    run: WorkflowRun,
) -> FinalDeliveryReport:
    """Aggregate all persisted SDLC evidence into an auditable ``FinalDeliveryReport``."""
    rev_envs = artifact_store.list_artifacts(
        workflow_id=run.workflow_id, artifact_type="code_review_report", latest_only=False
    )
    qa_envs = artifact_store.list_artifacts(
        workflow_id=run.workflow_id, artifact_type="qa_test_execution_report", latest_only=False
    )
    dbg_envs = artifact_store.list_artifacts(
        workflow_id=run.workflow_id, artifact_type="debugging_report", latest_only=False
    )
    rem_envs = artifact_store.list_artifacts(
        workflow_id=run.workflow_id, artifact_type="remediation_request", latest_only=False
    )
    doc_envs = artifact_store.list_artifacts(
        workflow_id=run.workflow_id, artifact_type="documentation_package", latest_only=True
    )
    dev_envs = artifact_store.list_artifacts(
        workflow_id=run.workflow_id, artifact_type="developer_execution_report", latest_only=False
    )

    latest_rev = CodeReviewReport.model_validate(json.loads(rev_envs[-1].content))
    latest_qa = QATestExecutionReport.model_validate(json.loads(qa_envs[-1].content))
    latest_doc = (
        DocumentationPackage.model_validate(json.loads(doc_envs[-1].content)) if doc_envs else None
    )

    changed: set[str] = set()
    created: set[str] = set()
    limitations: set[str] = set(latest_qa.limitations)
    for d_env in dev_envs:
        dr = DeveloperExecutionReport.model_validate(json.loads(d_env.content))
        changed.update(dr.changed_files)
        created.update(dr.created_files)
        limitations.update(dr.known_limitations)

    dbg_history = []
    for d in dbg_envs:
        dr_obj = DebuggingReport.model_validate(json.loads(d.content))
        dbg_history.append(
            f"{d.artifact_id}@v{d.version} ({dr_obj.report_id}): "
            f"{len(dr_obj.verified_root_causes)} verified cause(s)"
        )

    rem_history = []
    for r in rem_envs:
        rec = RemediationRecord.model_validate(json.loads(r.content))
        rem_history.append(
            f"{r.artifact_id}@v{r.version} ({rec.remediation_id}): "
            f"status={rec.status} attempt={rec.attempt_number}"
        )

    unresolved_findings = [
        f"[{f.severity.value}] {f.title} ({f.status.value})"
        for f in latest_rev.findings
        if f.status.value == "OPEN"
    ]
    if latest_doc:
        unresolved_findings.extend(latest_doc.unresolved_documentation_items)

    verification_evidence = [
        f"CodeReview {rev_envs[-1].artifact_id}@v{rev_envs[-1].version}: "
        f"{latest_rev.verdict.value}",
        f"QA {qa_envs[-1].artifact_id}@v{qa_envs[-1].version}: {latest_qa.verdict.value} "
        f"(passed={latest_qa.passed_count}, failed={latest_qa.failed_count}, "
        f"blocked={latest_qa.blocked_count})",
    ]
    if doc_envs and latest_doc:
        verification_evidence.append(
            f"Docs {doc_envs[-1].artifact_id}@v{doc_envs[-1].version}: "
            f"{latest_doc.verification_status}"
        )

    doc_status = latest_doc.verification_status if latest_doc else "MISSING"
    delivery_ready = (
        latest_rev.verdict == ReviewVerdict.APPROVED
        and latest_qa.verdict == QAVerdict.PASSED
        and latest_doc is not None
        and latest_doc.verification_status in {"VERIFIED", "PARTIALLY_VERIFIED"}
    )

    return FinalDeliveryReport(
        project_id=run.project_id,
        workflow_id=run.workflow_id,
        code_review_outcome=latest_rev.verdict,
        code_review_report_ids=[f"{e.artifact_id}@v{e.version}" for e in rev_envs],
        qa_outcome=latest_qa.verdict,
        qa_report_ids=[f"{e.artifact_id}@v{e.version}" for e in qa_envs],
        debugging_history=dbg_history,
        remediation_history=rem_history,
        documentation_status=doc_status,
        documentation_package_id=latest_doc.documentation_id if latest_doc else None,
        unresolved_findings=sorted(set(unresolved_findings)),
        known_limitations=sorted(limitations),
        outstanding_risks=list(latest_qa.failures),
        files_changed=sorted(changed),
        files_created=sorted(created),
        verification_evidence=verification_evidence,
        delivery_ready=delivery_ready,
    )


@dataclass
class StageDispatchDirective:
    """Instruction returned from ``QualityWorkflowCoordinator`` to ``WorkflowEngine``."""

    action: str  # "continue" | "stage_succeeded" | "pause_approval" | "fail"
    reason: str = ""


class QualityWorkflowCoordinator:
    """Coordinates Phase 6 specialist managers inside ``WorkflowEngine`` without bypass."""

    def __init__(
        self,
        *,
        settings: StudioSettings,
        store: FactoryStore,
        artifact_store: ArtifactStore,
        approval_manager: ApprovalManager,
        scheduler: AgentScheduler,
        event_bus: WorkflowEventBus,
        developer_manager: DeveloperExecutionManager,
        command_policy: CommandPolicy | None = None,
        sandbox_runner_factory: Any | None = None,
        review_policy_config: ReviewPolicyConfig | None = None,
        qa_policy_config: QAPolicyConfig | None = None,
        allow_studio_repo_root: bool = False,
        max_review_cycles: int = 2,
        max_qa_remediation_cycles: int = 2,
    ) -> None:
        self.settings = settings
        self.store = store
        self.artifact_store = artifact_store
        self.approvals = approval_manager
        self.scheduler = scheduler
        self.event_bus = event_bus
        self.developer_manager = developer_manager
        self.allow_studio_repo_root = allow_studio_repo_root
        self.max_review_cycles = max_review_cycles
        self.max_qa_remediation_cycles = max_qa_remediation_cycles

        self.review_manager = ReviewManager(
            settings=settings,
            scheduler=scheduler,
            store=store,
            artifact_store=artifact_store,
            event_bus=event_bus,
            policy_config=review_policy_config,
            allow_studio_repo_root=allow_studio_repo_root,
        )
        self.qa_manager = QAManager(
            settings=settings,
            scheduler=scheduler,
            store=store,
            artifact_store=artifact_store,
            event_bus=event_bus,
            command_policy=command_policy,
            sandbox_runner_factory=sandbox_runner_factory,
            qa_policy_config=qa_policy_config,
            allow_studio_repo_root=allow_studio_repo_root,
        )
        self.debugging_manager = DebuggingManager(
            settings=settings,
            scheduler=scheduler,
            store=store,
            artifact_store=artifact_store,
            event_bus=event_bus,
            command_policy=command_policy,
            sandbox_runner_factory=sandbox_runner_factory,
            allow_studio_repo_root=allow_studio_repo_root,
        )
        self.remediation_manager = RemediationManager(
            artifact_store=artifact_store,
            approval_manager=approval_manager,
            event_bus=event_bus,
            max_remediation_cycles=max(max_review_cycles, max_qa_remediation_cycles),
        )
        self.documentation_manager = DocumentationManager(
            settings=settings,
            scheduler=scheduler,
            artifact_store=artifact_store,
            event_bus=event_bus,
            command_policy=command_policy,
            allow_studio_repo_root=allow_studio_repo_root,
        )

    @staticmethod
    def _plan_ref_from_run(run: WorkflowRun) -> ArtifactReference:
        art_id = run.metadata.get("engineering_plan_artifact_id")
        ver = run.metadata.get("engineering_plan_version", 1)
        if not art_id:
            raise WorkflowError(
                "Quality workflow missing engineering_plan_artifact_id metadata.",
                workflow_id=run.workflow_id,
            )
        return ArtifactReference(
            artifact_id=str(art_id),
            version=int(ver),
            artifact_type="engineering_plan",
            producer_agent_id="engineering_planner",
            approval_status="approved",
        )

    def _shared_refs_from_run(self, run: WorkflowRun) -> dict[str, Any]:
        return {
            "requirements_artifact_ref": {
                "artifact_id": run.metadata["requirements_artifact_id"],
                "version": int(run.metadata.get("requirements_version", 1)),
                "artifact_type": "requirements_specification",
                "producer_agent_id": "requirements_analyst",
                "approval_status": "approved",
            },
            "architecture_artifact_ref": {
                "artifact_id": run.metadata["architecture_artifact_id"],
                "version": int(run.metadata.get("architecture_version", 1)),
                "artifact_type": "architecture_specification",
                "producer_agent_id": "solution_architect",
                "approval_status": "approved",
            },
            "engineering_plan_artifact_ref": self._plan_ref_from_run(run).model_dump(mode="json"),
        }

    async def execute_stage_item(
        self,
        *,
        project: Project,
        run: WorkflowRun,
        stage: WorkflowStage,
        item: WorkItem,
        stage_items: Sequence[WorkItem],
        cancellation_event: asyncio.Event | None = None,
    ) -> StageDispatchDirective:
        """Route a quality workflow stage work item to its deterministic manager."""
        sid = stage.stage_id

        if sid == STAGE_CODE_REVIEW:
            outcome = await self.review_manager.execute_review(
                project=project,
                run=run,
                stage=stage,
                item=item,
                stage_items=stage_items,
                cancellation_event=cancellation_event,
            )
            if outcome.report_artifact.artifact_id not in stage.output_artifact_ids:
                stage.output_artifact_ids.append(outcome.report_artifact.artifact_id)
                self.store.update_stage(stage)

            decision = outcome.policy_decision
            run.metadata["code_review_verdict"] = outcome.report.verdict.value
            if decision.allows_progression:
                self.store.update_workflow_run(run)
                return StageDispatchDirective(action="complete_item", reason="code review approved")

            if decision.requires_remediation:
                cycle = int(run.metadata.get("review_cycle", 0))
                plan_ref = self._plan_ref_from_run(run)
                route = self.remediation_manager.create_from_code_review(
                    project_id=project.project_id,
                    workflow_id=run.workflow_id,
                    stage_id=stage.stage_id,
                    remediation_stage_id=STAGE_REMEDIATION,
                    review_report=outcome.report,
                    plan_ref=plan_ref,
                    attempt_number=cycle + 1,
                    require_human_approval=False,
                    workspace_root=project.workspace_root,
                )
                if route.blocked_for_planning_revision or cycle >= self.max_review_cycles:
                    self.event_bus.emit(
                        workflow_id=run.workflow_id,
                        project_id=project.project_id,
                        stage_id=stage.stage_id,
                        event_type=EVENT_QUALITY_WORKFLOW_BLOCKED,
                        actor_type="orchestrator",
                        actor_id="quality_coordinator",
                        safe_metadata={"reason": route.record.rationale, "review_cycle": cycle},
                    )
                    if route.approval_request is None:
                        self.approvals.create_approval_request(
                            workflow_id=run.workflow_id,
                            stage_id=stage.stage_id,
                            artifact_id=outcome.report_artifact.artifact_id,
                            artifact_version=outcome.report_artifact.version,
                            approval_type=ApprovalType.STAGE_GATE,
                            project_id=project.project_id,
                        )
                    self.store.update_workflow_run(run)
                    return StageDispatchDirective(
                        action="pause_approval",
                        reason=route.record.rationale,
                    )

                # Execute scoped remediation via DeveloperExecutionManager and schedule re-review
                rem_stage = next(
                    (
                        s
                        for s in self.store.get_stages(run.workflow_id)
                        if s.stage_id == STAGE_REMEDIATION
                    ),
                    stage,
                )
                for dev_wi in route.developer_work_items:
                    self.store.save_work_item(dev_wi)
                    dev_out = await self.developer_manager.execute_task(
                        project=project,
                        run=run,
                        stage=rem_stage,
                        item=dev_wi,
                        stage_items=route.developer_work_items,
                        cancellation_event=cancellation_event,
                    )
                    if dev_out.report.status != ExecutionOutcomeStatus.SUCCEEDED:
                        return StageDispatchDirective(
                            action="fail",
                            reason=(
                                dev_out.report.failure_details[0]
                                if dev_out.report.failure_details
                                else "Code-review remediation failed in DeveloperAgent."
                            ),
                        )
                    dev_wi.status = WorkItemStatus.SUCCEEDED
                    self.store.save_work_item(dev_wi)

                run.metadata["review_cycle"] = cycle + 1
                self.store.update_workflow_run(run)
                # Queue a fresh re-review work item on STAGE_CODE_REVIEW
                rereview_wi = WorkItem(
                    work_item_id=f"wi-rerev-{uuid.uuid4().hex[:8]}",
                    workflow_id=run.workflow_id,
                    stage_id=STAGE_CODE_REVIEW,
                    title=f"Re-Review Cycle {cycle + 1}",
                    description="Verify code-review remediation changeset.",
                    assigned_agent_id=CODE_REVIEWER_ID,
                    artifact_type="code_review_report",
                    input_payload={**self._shared_refs_from_run(run)},
                )
                self.store.save_work_item(rereview_wi)
                return StageDispatchDirective(
                    action="complete_item_continue",
                    reason="remediation applied; re-review queued",
                )

            # REJECTED -> fail progression; INCONCLUSIVE -> pause for human attention
            self.event_bus.emit(
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                event_type=EVENT_QUALITY_WORKFLOW_BLOCKED,
                actor_type="orchestrator",
                actor_id="quality_coordinator",
                safe_metadata={
                    "verdict": outcome.report.verdict.value,
                    "blocking_reasons": decision.blocking_reasons,
                },
            )
            if decision.effective_verdict == ReviewVerdict.REJECTED:
                return StageDispatchDirective(
                    action="fail",
                    reason="; ".join(decision.blocking_reasons) or "Code review REJECTED.",
                )
            self.approvals.create_approval_request(
                workflow_id=run.workflow_id,
                stage_id=stage.stage_id,
                artifact_id=outcome.report_artifact.artifact_id,
                artifact_version=outcome.report_artifact.version,
                approval_type=ApprovalType.STAGE_GATE,
                project_id=project.project_id,
            )
            return StageDispatchDirective(
                action="pause_approval",
                reason="Code review returned INCONCLUSIVE; human decision required.",
            )

        if sid == STAGE_QA_TESTING:
            qa_out = await self.qa_manager.execute_qa(
                project=project,
                run=run,
                stage=stage,
                item=item,
                stage_items=stage_items,
                cancellation_event=cancellation_event,
            )
            if qa_out.report_artifact.artifact_id not in stage.output_artifact_ids:
                stage.output_artifact_ids.append(qa_out.report_artifact.artifact_id)
                self.store.update_stage(stage)

            docker_ok = bool(qa_out.report.environment_summary.get("docker_available", True))
            run.metadata["qa_verdict"] = qa_out.report.verdict.value
            run.metadata["qa_passed"] = qa_out.report.verdict == QAVerdict.PASSED
            run.metadata["qa_failures"] = list(qa_out.report.failures)
            run.metadata["docker_available"] = docker_ok
            run.metadata["qa_needs_debugging"] = qa_out.report.verdict == QAVerdict.FAILED or bool(
                qa_out.report.failures
            )
            run.metadata["qa_missing_tests"] = bool(qa_out.report.test_implementation_requests)
            self.store.update_workflow_run(run)
            return StageDispatchDirective(
                action="complete_item",
                reason=f"QA completed with verdict {qa_out.report.verdict.value}",
            )

        if sid == STAGE_CONDITIONAL_DEBUGGING:
            if run.metadata.get("qa_passed") is True and not run.metadata.get("qa_missing_tests"):
                run.metadata["debugging_skipped"] = True
                self.store.update_workflow_run(run)
                return StageDispatchDirective(
                    action="complete_item",
                    reason="QA passed cleanly; conditional debugging skipped",
                )

            docker_ok = bool(run.metadata.get("docker_available", True))
            failures = list(run.metadata.get("qa_failures", []))
            if not docker_ok:
                self.event_bus.emit(
                    workflow_id=run.workflow_id,
                    project_id=project.project_id,
                    stage_id=stage.stage_id,
                    event_type=EVENT_QUALITY_WORKFLOW_BLOCKED,
                    actor_type="orchestrator",
                    actor_id="quality_coordinator",
                    safe_metadata={"reason": "Docker sandbox unavailable for QA"},
                )
                return StageDispatchDirective(
                    action="fail",
                    reason=(
                        "QA execution was BLOCKED because isolated Docker sandbox is unavailable."
                    ),
                )

            if not run.metadata.get("qa_needs_debugging") and run.metadata.get("qa_missing_tests"):
                run.metadata["debugging_skipped"] = True
                self.store.update_workflow_run(run)
                return StageDispatchDirective(
                    action="complete_item",
                    reason="Missing QA coverage requested; proceeding to remediation approval",
                )

            dbg_out = await self.debugging_manager.diagnose_failure(
                project=project,
                run=run,
                stage=stage,
                item=item,
                stage_items=stage_items,
                failure_details=failures,
                docker_available=docker_ok,
                cancellation_event=cancellation_event,
            )
            if not dbg_out.invoked:
                return StageDispatchDirective(action="fail", reason=dbg_out.reason)

            if (
                dbg_out.report_artifact is not None
                and dbg_out.report_artifact.artifact_id not in stage.output_artifact_ids
            ):
                stage.output_artifact_ids.append(dbg_out.report_artifact.artifact_id)
                self.store.update_stage(stage)

            run.metadata["has_debugging_report"] = True
            self.store.update_workflow_run(run)
            return StageDispatchDirective(
                action="complete_item",
                reason="Root-cause diagnosis completed",
            )

        if sid == STAGE_REMEDIATION:
            # If this item is an already-approved concrete Developer remediation task:
            if not item.input_payload.get("remediation_placeholder"):
                dev_out = await self.developer_manager.execute_task(
                    project=project,
                    run=run,
                    stage=stage,
                    item=item,
                    stage_items=stage_items,
                    cancellation_event=cancellation_event,
                )
                if dev_out.report.status != ExecutionOutcomeStatus.SUCCEEDED:
                    err = (
                        dev_out.report.failure_details[0]
                        if dev_out.report.failure_details
                        else dev_out.report.status.value
                    )
                    return StageDispatchDirective(action="fail", reason=err)
                run.metadata["needs_retest"] = True
                self.store.update_workflow_run(run)
                return StageDispatchDirective(
                    action="complete_item",
                    reason="approved remediation applied by DeveloperAgent",
                )

            # Placeholder evaluation item: skip cleanly if QA already passed
            if run.metadata.get("qa_passed") is True and not run.metadata.get("qa_missing_tests"):
                run.metadata["remediation_skipped"] = True
                self.store.update_workflow_run(run)
                return StageDispatchDirective(
                    action="complete_item",
                    reason="QA passed cleanly; remediation not required",
                )

            qa_cycle = int(run.metadata.get("qa_remediation_cycle", 0)) + 1
            run.metadata["qa_remediation_cycle"] = qa_cycle
            plan_ref = self._plan_ref_from_run(run)

            dbg_envs = self.artifact_store.list_artifacts(
                workflow_id=run.workflow_id,
                artifact_type="debugging_report",
                latest_only=True,
            )
            qa_req_envs = self.artifact_store.list_artifacts(
                workflow_id=run.workflow_id,
                artifact_type="test_implementation_request",
                latest_only=True,
            )
            if dbg_envs:
                dbg_report = DebuggingReport.model_validate(json.loads(dbg_envs[-1].content))
                route = self.remediation_manager.create_from_debugging(
                    project_id=project.project_id,
                    workflow_id=run.workflow_id,
                    stage_id=stage.stage_id,
                    remediation_stage_id=STAGE_REMEDIATION,
                    debugging_report=dbg_report,
                    plan_ref=plan_ref,
                    attempt_number=qa_cycle,
                    require_human_approval=True,
                    workspace_root=project.workspace_root,
                )
            elif qa_req_envs:
                from torq_studio.quality.contracts import TestImplementationRequest

                req_list = [
                    TestImplementationRequest.model_validate(x)
                    for x in json.loads(qa_req_envs[-1].content)
                ]
                route = self.remediation_manager.create_from_qa_test_requests(
                    project_id=project.project_id,
                    workflow_id=run.workflow_id,
                    stage_id=stage.stage_id,
                    remediation_stage_id=STAGE_REMEDIATION,
                    requests=req_list,
                    plan_ref=plan_ref,
                    attempt_number=qa_cycle,
                    require_human_approval=True,
                    workspace_root=project.workspace_root,
                )
            else:
                return StageDispatchDirective(
                    action="fail",
                    reason="QA failed without an actionable DebuggingReport or test request.",
                )

            if qa_cycle > self.max_qa_remediation_cycles:
                return StageDispatchDirective(
                    action="fail",
                    reason=(
                        f"Exceeded max_qa_remediation_cycles ({self.max_qa_remediation_cycles})."
                    ),
                )

            if route.blocked_for_planning_revision:
                self.store.update_workflow_run(run)
                return StageDispatchDirective(
                    action="pause_approval",
                    reason=route.record.rationale,
                )

            # Mark placeholder complete and persist concrete Developer remediation items
            item.status = WorkItemStatus.SUCCEEDED
            self.store.save_work_item(item)
            for dev_wi in route.developer_work_items:
                self.store.save_work_item(dev_wi)
            run.metadata["pending_remediation_id"] = route.record.remediation_id
            run.metadata["needs_retest"] = True
            self.store.update_workflow_run(run)
            return StageDispatchDirective(
                action="pause_approval",
                reason="Human approval required before executing QA remediation fix.",
            )

        if sid == STAGE_RE_REVIEW_RETEST:
            if not run.metadata.get("needs_retest", False):
                run.metadata["retest_skipped"] = True
                self.store.update_workflow_run(run)
                return StageDispatchDirective(
                    action="complete_item",
                    reason="No remediation occurred; retest skipped cleanly",
                )

            self.event_bus.emit(
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                work_item_id=item.work_item_id,
                event_type=EVENT_QUALITY_RETEST_STARTED,
                actor_type="orchestrator",
                actor_id="quality_coordinator",
            )

            shared_payload = self._shared_refs_from_run(run)
            rev_item = item.model_copy(
                update={
                    "assigned_agent_id": CODE_REVIEWER_ID,
                    "input_payload": shared_payload,
                }
            )
            rev_out = await self.review_manager.execute_review(
                project=project,
                run=run,
                stage=stage,
                item=rev_item,
                stage_items=[rev_item],
                cancellation_event=cancellation_event,
            )
            if not rev_out.policy_decision.allows_progression:
                self.event_bus.emit(
                    workflow_id=run.workflow_id,
                    project_id=project.project_id,
                    stage_id=stage.stage_id,
                    event_type=EVENT_QUALITY_RETEST_COMPLETED,
                    actor_type="orchestrator",
                    actor_id="quality_coordinator",
                    safe_metadata={"passed": False, "reason": "re-review failed"},
                )
                return self._handle_retest_failure(
                    project=project,
                    run=run,
                    stage=stage,
                    item=item,
                    reason="; ".join(rev_out.policy_decision.blocking_reasons)
                    or "Re-review did not approve remediation.",
                )

            qa_out = await self.qa_manager.execute_qa(
                project=project,
                run=run,
                stage=stage,
                item=item,
                stage_items=stage_items,
                cancellation_event=cancellation_event,
            )
            if qa_out.report_artifact.artifact_id not in stage.output_artifact_ids:
                stage.output_artifact_ids.append(qa_out.report_artifact.artifact_id)
                self.store.update_stage(stage)

            passed = qa_out.report.verdict == QAVerdict.PASSED
            self.event_bus.emit(
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                event_type=EVENT_QUALITY_RETEST_COMPLETED,
                actor_type="orchestrator",
                actor_id="quality_coordinator",
                safe_metadata={
                    "passed": passed,
                    "verdict": qa_out.report.verdict.value,
                },
            )
            run.metadata["qa_verdict"] = qa_out.report.verdict.value
            run.metadata["qa_passed"] = passed
            run.metadata["qa_failures"] = list(qa_out.report.failures)
            run.metadata["docker_available"] = bool(
                qa_out.report.environment_summary.get("docker_available", True)
            )

            if passed:
                run.metadata["needs_retest"] = False
                run.metadata["qa_needs_debugging"] = False
                run.metadata["qa_missing_tests"] = False
                self.store.update_workflow_run(run)
                return StageDispatchDirective(
                    action="complete_item",
                    reason="Re-review and QA retest both passed",
                )

            self.store.update_workflow_run(run)
            return self._handle_retest_failure(
                project=project,
                run=run,
                stage=stage,
                item=item,
                reason="; ".join(qa_out.report.failures)
                or f"QA retest returned {qa_out.report.verdict.value}.",
            )

        if sid == STAGE_DOCUMENTATION:
            doc_out = await self.documentation_manager.generate_documentation(
                project=project,
                run=run,
                stage=stage,
                item=item,
                stage_items=stage_items,
                cancellation_event=cancellation_event,
            )
            if doc_out.package_artifact.artifact_id not in stage.output_artifact_ids:
                stage.output_artifact_ids.append(doc_out.package_artifact.artifact_id)
                self.store.update_stage(stage)

            run.metadata["documentation_artifact_id"] = doc_out.package_artifact.artifact_id
            run.metadata["documentation_verification_status"] = doc_out.package.verification_status
            self.store.update_workflow_run(run)

            if doc_out.package.verification_status == "FAILED":
                return StageDispatchDirective(
                    action="fail",
                    reason="; ".join(doc_out.validation.discrepancies)
                    or "Documentation failed verification.",
                )
            return StageDispatchDirective(
                action="complete_item",
                reason="DocumentationPackage verified and persisted",
            )

        raise WorkflowError(
            f"Unexpected stage '{sid}' routed to QualityWorkflowCoordinator.",
            workflow_id=run.workflow_id,
            stage=sid,
        )

    def _handle_retest_failure(
        self,
        *,
        project: Project,
        run: WorkflowRun,
        stage: WorkflowStage,
        item: WorkItem,
        reason: str,
    ) -> StageDispatchDirective:
        qa_cycle = int(run.metadata.get("qa_remediation_cycle", 1))
        if qa_cycle >= self.max_qa_remediation_cycles:
            self.event_bus.emit(
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                event_type=EVENT_QUALITY_WORKFLOW_BLOCKED,
                actor_type="orchestrator",
                actor_id="quality_coordinator",
                safe_metadata={"qa_cycle": qa_cycle, "reason": reason},
            )
            return StageDispatchDirective(
                action="fail",
                reason=f"QA retest still failing after {qa_cycle} cycle(s): {reason}",
            )

        # Reset debugging/remediation/retest stages cleanly for another bounded pass
        stages_by_id = {st.stage_id: st for st in self.store.get_stages(run.workflow_id)}
        shared_refs = self._shared_refs_from_run(run)
        for target_sid, agent_id, is_rem in (
            (STAGE_CONDITIONAL_DEBUGGING, DEBUGGER_AGENT_ID, False),
            (STAGE_REMEDIATION, DEVELOPER_AGENT_ID, True),
            (STAGE_RE_REVIEW_RETEST, QA_ENGINEER_ID, False),
        ):
            st = stages_by_id.get(target_sid)
            if st is not None and st.status == StageStatus.SUCCEEDED:
                st.status = StageStatus.READY
                st.completed_at = None
                st.retry_count += 1
                self.store.update_stage(st)
            payload = {**shared_refs, **({"remediation_placeholder": True} if is_rem else {})}
            self.store.save_work_item(
                WorkItem(
                    work_item_id=f"wi-loop-{uuid.uuid4().hex[:8]}",
                    workflow_id=run.workflow_id,
                    stage_id=target_sid,
                    title=f"Retry Cycle {qa_cycle + 1}: {target_sid}",
                    description="Bounded retry pass after QA retest failure.",
                    assigned_agent_id=agent_id,
                    artifact_type="qa_test_execution_report"
                    if agent_id == QA_ENGINEER_ID
                    else "debugging_report"
                    if agent_id == DEBUGGER_AGENT_ID
                    else "developer_execution_report",
                    input_payload=payload,
                )
            )
        run.metadata["qa_needs_debugging"] = True
        run.metadata["qa_passed"] = False
        self.store.update_workflow_run(run)
        # Transition active retest stage to READY so engine loops to debugging
        stage.status = StageStatus.READY
        self.store.update_stage(stage)
        item.status = WorkItemStatus.SUCCEEDED
        self.store.save_work_item(item)
        return StageDispatchDirective(
            action="loop_debugging",
            reason="Re-routed to conditional debugging for bounded second remediation pass",
        )

    def prepare_documentation_approval_gate(
        self,
        *,
        project: Project,
        run: WorkflowRun,
        stage: WorkflowStage,
    ) -> ArtifactEnvelope | None:
        """Bind STAGE_DOCUMENTATION_APPROVAL gate to latest DocumentationPackage artifact."""
        doc_envs = self.artifact_store.list_artifacts(
            workflow_id=run.workflow_id,
            artifact_type="documentation_package",
            latest_only=True,
        )
        return doc_envs[-1] if doc_envs else None

    async def execute_final_delivery_stage(
        self,
        *,
        project: Project,
        run: WorkflowRun,
        stage: WorkflowStage,
    ) -> FinalDeliveryReport:
        """Build, persist, and announce final delivery artifact on STAGE_FINAL_DELIVERY."""
        # Optionally materialize approved docs through DeveloperAgent before delivery if requested
        if run.metadata.get("materialize_documentation") and not run.metadata.get(
            "documentation_materialized"
        ):
            doc_envs = self.artifact_store.list_artifacts(
                workflow_id=run.workflow_id,
                artifact_type="documentation_package",
                latest_only=True,
            )
            if doc_envs:
                pkg = DocumentationPackage.model_validate(json.loads(doc_envs[-1].content))
                from torq_studio.agents.contracts import EngineeringPlan

                plan_ref = self._plan_ref_from_run(run)
                plan_env = self.artifact_store.get_artifact(
                    plan_ref.artifact_id, version=plan_ref.version
                )
                if plan_env is not None:
                    plan = EngineeringPlan.model_validate(json.loads(plan_env.content))
                    if plan.tasks:
                        mat_wi = self.documentation_manager.build_materialization_work_item(
                            project_id=project.project_id,
                            workflow_id=run.workflow_id,
                            stage_id=stage.stage_id,
                            package=pkg,
                            plan_ref=plan_ref,
                            target_task_id=plan.tasks[0].task_id,
                            target_files=list(plan.tasks[0].expected_outputs),
                            workspace_root=project.workspace_root,
                        )
                        self.store.save_work_item(mat_wi)
                        await self.developer_manager.execute_task(
                            project=project,
                            run=run,
                            stage=stage,
                            item=mat_wi,
                            stage_items=[mat_wi],
                        )
                        run.metadata["documentation_materialized"] = True

        delivery = build_final_delivery_report(self.artifact_store, run)
        deliv_env = self.artifact_store.create_artifact(
            project_id=project.project_id,
            workflow_id=run.workflow_id,
            stage_id=stage.stage_id,
            artifact_type="final_delivery_report",
            producer_agent_id="quality_coordinator",
            content=json.dumps(delivery.model_dump(mode="json"), indent=2, sort_keys=True),
            content_format="json",
            validation_status="valid",
            metadata={"delivery_ready": delivery.delivery_ready},
        )
        if deliv_env.artifact_id not in stage.output_artifact_ids:
            stage.output_artifact_ids.append(deliv_env.artifact_id)
            self.store.update_stage(stage)

        run.metadata["final_delivery_artifact_id"] = deliv_env.artifact_id
        run.metadata["delivery_ready"] = delivery.delivery_ready
        run.metadata["handoff_status"] = "delivered" if delivery.delivery_ready else "blocked"

        if run.metadata.get("workflow_template") == "full_sdlc":
            from torq_studio.workflows.composition import WorkflowCompositionService

            comp = WorkflowCompositionService(
                store=self.store,
                artifact_store=self.artifact_store,
                approval_manager=self.approvals,
                event_bus=self.event_bus,
                allow_studio_repo_root=self.allow_studio_repo_root,
                max_review_cycles=self.max_review_cycles,
                max_qa_remediation_cycles=self.max_qa_remediation_cycles,
            )
            full_report = comp.build_full_delivery_report(run, quality_report=delivery)
            full_env = self.artifact_store.create_artifact(
                project_id=project.project_id,
                workflow_id=run.workflow_id,
                stage_id=stage.stage_id,
                artifact_type="full_sdlc_delivery_report",
                producer_agent_id="workflow_composition_service",
                content=json.dumps(full_report.model_dump(mode="json"), indent=2, sort_keys=True),
                content_format="json",
                validation_status="valid",
                metadata={"final_status": full_report.final_status.value},
            )
            if full_env.artifact_id not in stage.output_artifact_ids:
                stage.output_artifact_ids.append(full_env.artifact_id)
                self.store.update_stage(stage)
            run.metadata["full_sdlc_delivery_artifact_id"] = full_env.artifact_id
            run.metadata["full_delivery_status"] = full_report.final_status.value

        self.store.update_workflow_run(run)

        self.event_bus.emit(
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            event_type=EVENT_DELIVERY_READY,
            actor_type="orchestrator",
            actor_id="quality_coordinator",
            safe_metadata={
                "delivery_id": delivery.delivery_id,
                "artifact_id": deliv_env.artifact_id,
                "delivery_ready": delivery.delivery_ready,
            },
        )
        self.event_bus.emit(
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            event_type=EVENT_DELIVERY_COMPLETED,
            actor_type="orchestrator",
            actor_id="quality_coordinator",
            safe_metadata={
                "delivery_id": delivery.delivery_id,
                "artifact_id": deliv_env.artifact_id,
            },
        )
        return delivery


def compose_full_sdlc_factory(
    *,
    settings: StudioSettings | None = None,
    gateway: ModelGateway | None = None,
    tool_registry: ToolRegistry | None = None,
    command_policy: CommandPolicy | None = None,
    sandbox_runner_factory: Any | None = None,
    max_correction_cycles: int | None = None,
    max_review_cycles: int = 2,
    max_qa_remediation_cycles: int = 2,
    allow_studio_repo_root: bool = False,
    enabled_states: dict[str, bool] | None = None,
    concurrency_policy: Any | None = None,
) -> FactoryOrchestrator:
    """Compose a complete ``FactoryOrchestrator`` with all 8 specialists & quality pipeline."""
    from torq_studio.concurrency.controller import ConcurrencyController
    from torq_studio.concurrency.recovery import ConcurrencyRecoveryService
    from torq_studio.development.execution_manager import DeveloperExecutionManager
    from torq_studio.orchestration.approval_manager import ApprovalManager
    from torq_studio.orchestration.events import WorkflowEventBus
    from torq_studio.orchestration.orchestrator import FactoryOrchestrator
    from torq_studio.orchestration.recovery import RecoveryManager
    from torq_studio.orchestration.scheduler import AgentScheduler
    from torq_studio.orchestration.workflow_engine import WorkflowEngine
    from torq_studio.persistence.artifact_store import ArtifactStore
    from torq_studio.persistence.factory_store import FactoryStore

    resolved_settings = settings or StudioSettings()
    resolved_correction_cycles = (
        max_correction_cycles
        if max_correction_cycles is not None
        else resolved_settings.max_developer_correction_cycles
    )
    resolved_tools = tool_registry or create_default_registry()
    resolved_gateway = gateway or ModelGateway(resolved_settings)
    emitter = StudioEventEmitter()
    executor = AgentExecutor(resolved_settings, resolved_gateway, resolved_tools, emitter=emitter)
    registry = register_all_specialists(
        settings=resolved_settings,
        gateway=resolved_gateway,
        tool_registry=resolved_tools,
        executor=executor,
        emitter=emitter,
        enabled_states=enabled_states,
    )

    store = FactoryStore(settings=resolved_settings)
    artifact_store = ArtifactStore(store, settings=resolved_settings)
    event_bus = WorkflowEventBus(store)
    approvals = ApprovalManager(store, artifact_store, event_bus)
    dev_mgr = DeveloperExecutionManager(
        settings=resolved_settings,
        registry=registry,
        store=store,
        artifact_store=artifact_store,
        event_bus=event_bus,
        command_policy=command_policy,
        sandbox_runner_factory=sandbox_runner_factory,
        max_correction_cycles=resolved_correction_cycles,
    )
    concurrency_controller = ConcurrencyController(
        settings=resolved_settings,
        store=store,
        event_bus=event_bus,
        developer_manager=dev_mgr,
        policy=concurrency_policy,
        allow_studio_repo_root=allow_studio_repo_root,
    )
    executor.set_resource_manager(concurrency_controller.resources)
    scheduler = AgentScheduler(
        registry,
        store,
        event_bus,
        resolved_settings,
        concurrency_policy=concurrency_controller.policy,
        resource_manager=concurrency_controller.resources,
    )
    quality_coord = QualityWorkflowCoordinator(
        settings=resolved_settings,
        store=store,
        artifact_store=artifact_store,
        approval_manager=approvals,
        scheduler=scheduler,
        event_bus=event_bus,
        developer_manager=dev_mgr,
        command_policy=command_policy,
        sandbox_runner_factory=sandbox_runner_factory,
        allow_studio_repo_root=allow_studio_repo_root,
        max_review_cycles=max_review_cycles,
        max_qa_remediation_cycles=max_qa_remediation_cycles,
    )
    from torq_studio.workflows.composition import WorkflowCompositionService

    composition_service = WorkflowCompositionService(
        store=store,
        artifact_store=artifact_store,
        approval_manager=approvals,
        event_bus=event_bus,
        allow_studio_repo_root=allow_studio_repo_root,
        max_correction_cycles=resolved_correction_cycles,
        max_review_cycles=max_review_cycles,
        max_qa_remediation_cycles=max_qa_remediation_cycles,
    )
    engine = WorkflowEngine(
        store,
        artifact_store,
        approvals,
        scheduler,
        event_bus,
        developer_manager=dev_mgr,
        quality_coordinator=quality_coord,
        composition_service=composition_service,
        concurrency_controller=concurrency_controller,
        settings=resolved_settings,
    )
    concurrency_recovery = ConcurrencyRecoveryService(
        store=store,
        artifact_store=artifact_store,
        event_bus=event_bus,
    )
    recovery = RecoveryManager(
        store,
        approvals,
        event_bus,
        concurrency_recovery=concurrency_recovery,
    )
    return FactoryOrchestrator(
        settings=resolved_settings,
        store=store,
        artifact_store=artifact_store,
        registry=registry,
        event_bus=event_bus,
        approval_manager=approvals,
        scheduler=scheduler,
        workflow_engine=engine,
        recovery_manager=recovery,
    )


__all__ = [
    "SOFTWARE_QUALITY_DELIVERY_WORKFLOW_ID",
    "SOFTWARE_QUALITY_DELIVERY_WORKFLOW_NAME",
    "STAGE_CODE_REVIEW",
    "STAGE_CONDITIONAL_DEBUGGING",
    "STAGE_DOCUMENTATION",
    "STAGE_DOCUMENTATION_APPROVAL",
    "STAGE_FINAL_DELIVERY",
    "STAGE_IMPLEMENTATION",
    "STAGE_QA_TESTING",
    "STAGE_REMEDIATION",
    "STAGE_RE_REVIEW_RETEST",
    "QualityWorkflowCoordinator",
    "StageDispatchDirective",
    "build_final_delivery_report",
    "build_software_quality_delivery_workflow_definition",
    "compose_full_sdlc_factory",
    "create_quality_delivery_workflow",
]
