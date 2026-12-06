"""Deterministic QAManager coordinating discovery, QAEngineerAgent, and Docker tests."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from torq_studio.agents.contracts import ArtifactReference
from torq_studio.errors import ArtifactValidationError, QualityPolicyError, WorkflowError
from torq_studio.quality.artifact_checks import require_fresh_artifact, to_artifact_reference
from torq_studio.quality.contracts import (
    QA_ENGINEER_ID,
    CodeReviewReport,
    QATestExecutionReport,
    QATestInput,
    QATestProposal,
    QAVerdict,
    ReviewVerdict,
)
from torq_studio.quality.events import (
    EVENT_QA_EXECUTION_BLOCKED,
    EVENT_QA_EXECUTION_COMPLETED,
    EVENT_QA_EXECUTION_STARTED,
    EVENT_QA_PLAN_CREATED,
    EVENT_QA_TESTS_FAILED,
    EVENT_QA_TESTS_PASSED,
)
from torq_studio.quality.test_discovery import TestDiscoveryService
from torq_studio.quality.test_runner import QAPolicyConfig, QAPolicyEvaluator, TestRunner
from torq_studio.runtime.contracts import AgentContextItem, AgentStatus
from torq_studio.runtime.executor import ExecutionCancelledError

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Sequence

    from torq_studio.config import StudioSettings
    from torq_studio.development.command_policy import CommandPolicy
    from torq_studio.development.contracts import StructuredCommandRequest
    from torq_studio.orchestration.events import WorkflowEventBus
    from torq_studio.orchestration.models import Project, WorkflowRun, WorkflowStage, WorkItem
    from torq_studio.orchestration.scheduler import AgentScheduler
    from torq_studio.persistence.artifact_store import ArtifactEnvelope, ArtifactStore
    from torq_studio.persistence.factory_store import FactoryStore


@dataclass
class QAOutcome:
    """Result returned after QA planning, sandbox execution, and verdict evaluation."""

    proposal: QATestProposal
    report: QATestExecutionReport
    plan_artifact: ArtifactEnvelope
    report_artifact: ArtifactEnvelope
    test_request_artifact: ArtifactEnvelope | None = None


class QAManager:
    """Coordinates ``QAEngineerAgent``, ``TestDiscoveryService``, and ``TestRunner``."""

    def __init__(
        self,
        *,
        settings: StudioSettings,
        scheduler: AgentScheduler,
        store: FactoryStore,
        artifact_store: ArtifactStore,
        event_bus: WorkflowEventBus,
        command_policy: CommandPolicy | None = None,
        sandbox_runner_factory: Any | None = None,
        qa_policy_config: QAPolicyConfig | None = None,
        allow_studio_repo_root: bool = False,
    ) -> None:
        self.settings = settings
        self.scheduler = scheduler
        self.store = store
        self.artifact_store = artifact_store
        self.event_bus = event_bus
        self.allow_studio_repo_root = allow_studio_repo_root
        self.policy_config = qa_policy_config or QAPolicyConfig()
        self.policy_evaluator = QAPolicyEvaluator(self.policy_config)
        self.discovery = TestDiscoveryService(
            command_policy=command_policy,
            allow_studio_repo_root=allow_studio_repo_root,
        )
        self.runner = TestRunner(
            command_policy=command_policy,
            sandbox_runner_factory=sandbox_runner_factory,
            allow_studio_repo_root=allow_studio_repo_root,
            max_commands=self.policy_config.max_commands,
        )

    def _resolve_prerequisites(
        self,
        *,
        workflow_id: str,
        item: WorkItem,
    ) -> tuple[
        dict[str, ArtifactEnvelope],
        ArtifactEnvelope,
        list[ArtifactEnvelope],
        list[ArtifactEnvelope],
    ]:
        payload = item.input_payload

        def _get_one(key: str, artifact_type: str, *, require_approved: bool) -> ArtifactEnvelope:
            raw = payload.get(key)
            if isinstance(raw, dict):
                return require_fresh_artifact(
                    self.artifact_store,
                    ArtifactReference.model_validate(raw),
                    expected_type=artifact_type,
                    require_approved=require_approved,
                )
            found = self.artifact_store.list_artifacts(
                workflow_id=workflow_id, artifact_type=artifact_type, latest_only=True
            )
            if not found:
                raise ArtifactValidationError(
                    f"Missing required '{artifact_type}' artifact for QA stage.",
                    artifact_type=artifact_type,
                )
            env = found[-1]
            if require_approved:
                return require_fresh_artifact(
                    self.artifact_store,
                    to_artifact_reference(env),
                    expected_type=artifact_type,
                    require_approved=True,
                )
            return env

        upstream = {
            "requirements": _get_one(
                "requirements_artifact_ref", "requirements_specification", require_approved=True
            ),
            "architecture": _get_one(
                "architecture_artifact_ref", "architecture_specification", require_approved=True
            ),
            "engineering_plan": _get_one(
                "engineering_plan_artifact_ref", "engineering_plan", require_approved=True
            ),
        }
        review_env = _get_one(
            "code_review_report_ref", "code_review_report", require_approved=False
        )
        review_report = CodeReviewReport.model_validate(json.loads(review_env.content))
        if review_report.verdict != ReviewVerdict.APPROVED:
            raise QualityPolicyError(
                f"QA cannot proceed while CodeReviewReport verdict is "
                f"'{review_report.verdict.value}'.",
                policy_name="qa_review_gate",
            )

        dev_envs = self.artifact_store.list_artifacts(
            workflow_id=workflow_id,
            artifact_type="developer_execution_report",
            latest_only=True,
        )
        if not dev_envs:
            raise ArtifactValidationError(
                "QA requires at least one developer_execution_report artifact.",
                artifact_type="developer_execution_report",
            )
        cs_envs = self.artifact_store.list_artifacts(
            workflow_id=workflow_id,
            artifact_type="developer_changeset",
            latest_only=True,
        )
        return upstream, review_env, dev_envs, cs_envs

    async def execute_qa(
        self,
        *,
        project: Project,
        run: WorkflowRun,
        stage: WorkflowStage,
        item: WorkItem,
        stage_items: Sequence[WorkItem],
        cancellation_event: asyncio.Event | None = None,
    ) -> QAOutcome:
        """Discover tests, generate QA plan, execute in Docker sandbox, and evaluate verdict."""
        if item.assigned_agent_id != QA_ENGINEER_ID:
            raise WorkflowError(
                f"QAManager expected '{QA_ENGINEER_ID}', got '{item.assigned_agent_id}'.",
                workflow_id=run.workflow_id,
                stage=stage.stage_id,
            )

        upstream, review_env, dev_envs, cs_envs = self._resolve_prerequisites(
            workflow_id=run.workflow_id, item=item
        )

        discovery = self.discovery.discover(project.workspace_root, task_id=item.work_item_id)
        prev_qa_envs = self.artifact_store.list_artifacts(
            workflow_id=run.workflow_id,
            artifact_type="qa_test_execution_report",
            latest_only=True,
        )
        prev_plan_envs = self.artifact_store.list_artifacts(
            workflow_id=run.workflow_id,
            artifact_type="qa_test_plan",
            latest_only=True,
        )

        qa_input = QATestInput(
            project_id=project.project_id,
            workflow_id=run.workflow_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            requirements_ref=to_artifact_reference(upstream["requirements"]),
            architecture_ref=to_artifact_reference(upstream["architecture"]),
            engineering_plan_ref=to_artifact_reference(upstream["engineering_plan"]),
            developer_report_refs=[to_artifact_reference(e) for e in dev_envs],
            changeset_refs=[to_artifact_reference(e) for e in cs_envs],
            code_review_report_ref=to_artifact_reference(review_env),
            previous_qa_report_refs=[to_artifact_reference(e) for e in prev_qa_envs],
            workspace_root=project.workspace_root,
            discovered_test_files=discovery.test_files,
            discovered_frameworks=discovery.discovered_frameworks,
            command_policy_summary=[
                f"{c.executable} {' '.join(c.arguments)}" for c in discovery.candidate_commands
            ],
        )

        dispatch_item = item.model_copy(update={"input_payload": qa_input.model_dump(mode="json")})
        context_items = [
            AgentContextItem(
                source_type="artifact",
                source_ref=f"{env.artifact_id}@v{env.version}",
                title=f"{env.artifact_type} v{env.version}",
                content=env.content[:10_000],
                contains_code=False,
                metadata={
                    "artifact_id": env.artifact_id,
                    "version": str(env.version),
                    "artifact_type": env.artifact_type,
                },
            )
            for env in (
                upstream["requirements"],
                upstream["architecture"],
                upstream["engineering_plan"],
                review_env,
                *dev_envs,
            )
        ]

        exec_res = await self.scheduler.execute_work_item(
            dispatch_item,
            project_id=project.project_id,
            workspace_root=project.workspace_root,
            stage_items=stage_items,
            context_items=context_items,
            cancellation_event=cancellation_event,
        )
        if exec_res.status == AgentStatus.CANCELLED:
            raise ExecutionCancelledError("QAEngineer execution cancelled.")
        if exec_res.status != AgentStatus.SUCCEEDED or exec_res.validated_output is None:
            err_msg = exec_res.errors[0].message if exec_res.errors else exec_res.status.value
            raise QualityPolicyError(
                f"QAEngineerAgent execution did not succeed cleanly: {err_msg}",
                policy_name="qa_agent_execution",
            )

        proposal = QATestProposal.model_validate(exec_res.validated_output)
        plan_json = json.dumps(proposal.test_plan.model_dump(mode="json"), indent=2, sort_keys=True)
        if prev_plan_envs:
            plan_env = self.artifact_store.create_revision(
                prev_plan_envs[-1].artifact_id,
                producer_agent_id=QA_ENGINEER_ID,
                content=plan_json,
                content_format="json",
                validation_status="valid",
                reject_duplicate_content=False,
            )
        else:
            plan_env = self.artifact_store.create_artifact(
                project_id=project.project_id,
                workflow_id=run.workflow_id,
                stage_id=stage.stage_id,
                artifact_type="qa_test_plan",
                producer_agent_id=QA_ENGINEER_ID,
                content=plan_json,
                content_format="json",
                validation_status="valid",
            )

        self.event_bus.emit(
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            event_type=EVENT_QA_PLAN_CREATED,
            actor_type="agent",
            actor_id=QA_ENGINEER_ID,
            safe_metadata={
                "test_plan_id": proposal.test_plan.test_plan_id,
                "artifact_id": plan_env.artifact_id,
                "version": plan_env.version,
                "test_case_count": len(proposal.test_plan.test_cases),
            },
        )

        # Merge proposed commands with mandatory discovered test commands cleanly (deduplicated)
        merged_cmds: list[StructuredCommandRequest] = []
        seen_sigs: set[tuple[str, tuple[str, ...], str]] = set()
        for cmd in [*proposal.proposed_commands, *discovery.candidate_commands]:
            sig = (cmd.executable, tuple(cmd.arguments), cmd.working_directory)
            if sig not in seen_sigs:
                seen_sigs.add(sig)
                merged_cmds.append(cmd)

        self.event_bus.emit(
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            event_type=EVENT_QA_EXECUTION_STARTED,
            actor_type="orchestrator",
            actor_id="qa_manager",
            safe_metadata={"command_count": len(merged_cmds)},
        )

        batch = await self.runner.run_commands(project.workspace_root, merged_cmds)
        verdict, updated_cases = self.policy_evaluator.evaluate(
            test_plan=proposal.test_plan,
            batch=batch,
            test_implementation_requests=proposal.test_implementation_requests,
        )

        limitations = sorted(
            {
                *proposal.limitations,
                *discovery.warnings,
                *batch.blocked_reasons,
                *(
                    ["Docker runtime was unavailable; sandbox execution could not proceed."]
                    if not batch.docker_available
                    else []
                ),
            }
        )
        qa_exec_id = f"qaex-{uuid.uuid4().hex[:10]}"
        report = QATestExecutionReport(
            project_id=project.project_id,
            workflow_id=run.workflow_id,
            execution_id=qa_exec_id,
            test_plan_id=proposal.test_plan.test_plan_id,
            test_cases=updated_cases,
            commands_executed=batch.commands_executed,
            command_results=batch.command_results,
            passed_count=batch.passed_count,
            failed_count=batch.failed_count,
            skipped_count=batch.skipped_count,
            blocked_count=batch.blocked_count,
            coverage_observations=proposal.coverage_observations,
            environment_summary={
                **batch.environment_summary,
                "docker_available": batch.docker_available,
                "discovered_frameworks": discovery.discovered_frameworks,
            },
            failures=batch.failures,
            limitations=limitations,
            test_implementation_requests=proposal.test_implementation_requests,
            verdict=verdict,
        )

        rpt_json = json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True)
        if prev_qa_envs:
            report_env = self.artifact_store.create_revision(
                prev_qa_envs[-1].artifact_id,
                producer_agent_id=QA_ENGINEER_ID,
                content=rpt_json,
                content_format="json",
                validation_status="valid",
                metadata={
                    "verdict": verdict.value,
                    "passed_count": batch.passed_count,
                    "failed_count": batch.failed_count,
                    "blocked_count": batch.blocked_count,
                },
                reject_duplicate_content=False,
            )
        else:
            report_env = self.artifact_store.create_artifact(
                project_id=project.project_id,
                workflow_id=run.workflow_id,
                stage_id=stage.stage_id,
                artifact_type="qa_test_execution_report",
                producer_agent_id=QA_ENGINEER_ID,
                content=rpt_json,
                content_format="json",
                validation_status="valid",
                metadata={
                    "verdict": verdict.value,
                    "passed_count": batch.passed_count,
                    "failed_count": batch.failed_count,
                    "blocked_count": batch.blocked_count,
                },
            )

        req_env: ArtifactEnvelope | None = None
        if proposal.test_implementation_requests:
            req_env = self.artifact_store.create_artifact(
                project_id=project.project_id,
                workflow_id=run.workflow_id,
                stage_id=stage.stage_id,
                artifact_type="test_implementation_request",
                producer_agent_id=QA_ENGINEER_ID,
                content=json.dumps(
                    [r.model_dump(mode="json") for r in proposal.test_implementation_requests],
                    indent=2,
                    sort_keys=True,
                ),
                content_format="json",
                validation_status="valid",
            )

        if verdict == QAVerdict.PASSED:
            self.event_bus.emit(
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                work_item_id=item.work_item_id,
                event_type=EVENT_QA_TESTS_PASSED,
                actor_type="orchestrator",
                actor_id="qa_manager",
                safe_metadata={
                    "report_id": report.report_id,
                    "passed_count": report.passed_count,
                },
            )
        elif verdict == QAVerdict.BLOCKED or not batch.docker_available:
            self.event_bus.emit(
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                work_item_id=item.work_item_id,
                event_type=EVENT_QA_EXECUTION_BLOCKED,
                actor_type="orchestrator",
                actor_id="qa_manager",
                safe_metadata={
                    "report_id": report.report_id,
                    "blocked_count": report.blocked_count,
                    "blocked_reasons": batch.blocked_reasons,
                },
            )
        else:
            self.event_bus.emit(
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                work_item_id=item.work_item_id,
                event_type=EVENT_QA_TESTS_FAILED,
                actor_type="orchestrator",
                actor_id="qa_manager",
                safe_metadata={
                    "report_id": report.report_id,
                    "verdict": verdict.value,
                    "failed_count": report.failed_count,
                },
            )

        self.event_bus.emit(
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            event_type=EVENT_QA_EXECUTION_COMPLETED,
            actor_type="orchestrator",
            actor_id="qa_manager",
            safe_metadata={
                "artifact_id": report_env.artifact_id,
                "version": report_env.version,
                "verdict": verdict.value,
            },
        )

        return QAOutcome(
            proposal=proposal,
            report=report,
            plan_artifact=plan_env,
            report_artifact=report_env,
            test_request_artifact=req_env,
        )


__all__ = ["QAManager", "QAOutcome"]
