"""Deterministic DebuggingManager coordinating failure triage and DebuggerAgent."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from torq_studio.agents.contracts import ArtifactReference
from torq_studio.development.contracts import CommandExecutionResult, DeveloperExecutionReport
from torq_studio.errors import ArtifactValidationError, QualityPolicyError, WorkflowError
from torq_studio.quality.artifact_checks import (
    build_workspace_reader,
    collect_workspace_file_evidence,
    require_fresh_artifact,
    to_artifact_reference,
)
from torq_studio.quality.contracts import (
    DEBUGGER_AGENT_ID,
    CodeReviewReport,
    DebuggingInput,
    DebuggingReport,
    QATestExecutionReport,
)
from torq_studio.quality.events import (
    EVENT_DEBUGGING_COMPLETED,
    EVENT_DEBUGGING_EVIDENCE_COLLECTED,
    EVENT_DEBUGGING_REMEDIATION_PROPOSED,
    EVENT_DEBUGGING_ROOT_CAUSE_IDENTIFIED,
    EVENT_DEBUGGING_ROOT_CAUSE_UNVERIFIED,
    EVENT_DEBUGGING_STARTED,
)
from torq_studio.quality.test_runner import TestRunner
from torq_studio.runtime.contracts import AgentContextItem, AgentStatus
from torq_studio.runtime.executor import ExecutionCancelledError

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Sequence

    from torq_studio.config import StudioSettings
    from torq_studio.development.command_policy import CommandPolicy
    from torq_studio.orchestration.events import WorkflowEventBus
    from torq_studio.orchestration.models import Project, WorkflowRun, WorkflowStage, WorkItem
    from torq_studio.orchestration.scheduler import AgentScheduler
    from torq_studio.persistence.artifact_store import ArtifactEnvelope, ArtifactStore
    from torq_studio.persistence.factory_store import FactoryStore


_NON_ACTIONABLE_MARKERS: tuple[str, ...] = (
    "sandbox unavailable",
    "docker daemon",
    "docker runtime is unavailable",
    "cancelled by user",
)


def classify_failure_actionability(
    *,
    failure_details: list[str],
    docker_available: bool = True,
    cancelled: bool = False,
) -> tuple[bool, str]:
    """Deterministically decide whether DebuggerAgent root-cause analysis is useful."""
    if cancelled:
        return False, "Cancelled execution does not warrant automated debugging."
    if not docker_available:
        return (
            False,
            "Docker sandbox runtime outage requires environment availability, not code diagnosis.",
        )
    joined = " ".join(failure_details).lower()
    if any(marker in joined for marker in _NON_ACTIONABLE_MARKERS) and not any(
        hint in joined for hint in ("assertionerror", "traceback", "failed", "syntaxerror", "error")
    ):
        return False, "Failure stems from sandbox infrastructure unavailability."
    return True, "Failure contains actionable code, test, or specification defects."


@dataclass
class DebuggingOutcome:
    """Outcome emitted after conditional diagnostic execution."""

    invoked: bool
    reason: str
    report: DebuggingReport | None = None
    report_artifact: ArtifactEnvelope | None = None
    diagnostic_results: list[CommandExecutionResult] | None = None


class DebuggingManager:
    """Orchestrates bounded, evidence-based root-cause diagnosis via ``DebuggerAgent``."""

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
        allow_studio_repo_root: bool = False,
        max_diagnostic_commands: int = 3,
    ) -> None:
        self.settings = settings
        self.scheduler = scheduler
        self.store = store
        self.artifact_store = artifact_store
        self.event_bus = event_bus
        self.allow_studio_repo_root = allow_studio_repo_root
        self.runner = TestRunner(
            command_policy=command_policy,
            sandbox_runner_factory=sandbox_runner_factory,
            allow_studio_repo_root=allow_studio_repo_root,
            max_commands=max_diagnostic_commands,
        )

    def _load_upstream_and_failures(
        self,
        *,
        workflow_id: str,
        item: WorkItem,
    ) -> tuple[
        dict[str, ArtifactEnvelope],
        list[ArtifactEnvelope],
        list[ArtifactEnvelope],
        list[ArtifactEnvelope],
        list[CommandExecutionResult],
        list[str],
    ]:
        payload = item.input_payload

        def _get_approved(key: str, artifact_type: str) -> ArtifactEnvelope:
            raw = payload.get(key)
            if isinstance(raw, dict):
                return require_fresh_artifact(
                    self.artifact_store,
                    ArtifactReference.model_validate(raw),
                    expected_type=artifact_type,
                    require_approved=True,
                )
            found = self.artifact_store.list_artifacts(
                workflow_id=workflow_id, artifact_type=artifact_type, latest_only=True
            )
            if not found:
                raise ArtifactValidationError(
                    f"Missing required '{artifact_type}' artifact for debugging.",
                    artifact_type=artifact_type,
                )
            return require_fresh_artifact(
                self.artifact_store,
                to_artifact_reference(found[-1]),
                expected_type=artifact_type,
                require_approved=True,
            )

        upstream = {
            "requirements": _get_approved(
                "requirements_artifact_ref", "requirements_specification"
            ),
            "architecture": _get_approved(
                "architecture_artifact_ref", "architecture_specification"
            ),
            "engineering_plan": _get_approved("engineering_plan_artifact_ref", "engineering_plan"),
        }

        dev_envs = self.artifact_store.list_artifacts(
            workflow_id=workflow_id,
            artifact_type="developer_execution_report",
            latest_only=True,
        )
        rev_envs = self.artifact_store.list_artifacts(
            workflow_id=workflow_id,
            artifact_type="code_review_report",
            latest_only=True,
        )
        qa_envs = self.artifact_store.list_artifacts(
            workflow_id=workflow_id,
            artifact_type="qa_test_execution_report",
            latest_only=True,
        )

        cmd_results: list[CommandExecutionResult] = []
        relevant_files: list[str] = []
        for d_env in dev_envs:
            d_rpt = DeveloperExecutionReport.model_validate(json.loads(d_env.content))
            cmd_results.extend(d_rpt.commands_executed)
            relevant_files.extend([*d_rpt.changed_files, *d_rpt.created_files])
        for q_env in qa_envs:
            q_rpt = QATestExecutionReport.model_validate(json.loads(q_env.content))
            cmd_results.extend(q_rpt.command_results)
        for r_env in rev_envs:
            r_rpt = CodeReviewReport.model_validate(json.loads(r_env.content))
            for f in r_rpt.findings:
                if f.affected_file:
                    relevant_files.append(f.affected_file)

        if explicit_files := payload.get("target_files"):
            for fp in explicit_files:
                relevant_files.append(str(fp))

        return upstream, dev_envs, rev_envs, qa_envs, cmd_results, relevant_files

    async def diagnose_failure(
        self,
        *,
        project: Project,
        run: WorkflowRun,
        stage: WorkflowStage,
        item: WorkItem,
        stage_items: Sequence[WorkItem],
        failure_details: list[str] | None = None,
        docker_available: bool = True,
        cancellation_event: asyncio.Event | None = None,
    ) -> DebuggingOutcome:
        """Conditionally run root-cause analysis and bounded sandbox diagnostic reproduction."""
        if item.assigned_agent_id != DEBUGGER_AGENT_ID:
            raise WorkflowError(
                f"DebuggingManager expected '{DEBUGGER_AGENT_ID}', got '{item.assigned_agent_id}'.",
                workflow_id=run.workflow_id,
                stage=stage.stage_id,
            )

        actionable, reason = classify_failure_actionability(
            failure_details=failure_details or [],
            docker_available=docker_available,
        )
        if not actionable:
            return DebuggingOutcome(invoked=False, reason=reason)

        self.event_bus.emit(
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            event_type=EVENT_DEBUGGING_STARTED,
            actor_type="orchestrator",
            actor_id="debugging_manager",
            safe_metadata={"classification_reason": reason},
        )

        upstream, dev_envs, rev_envs, qa_envs, cmd_results, relevant_files = (
            self._load_upstream_and_failures(workflow_id=run.workflow_id, item=item)
        )

        _, _, reader = build_workspace_reader(
            project.workspace_root,
            allow_studio_repo_root=self.allow_studio_repo_root,
        )
        if not relevant_files:
            relevant_files = reader.list_files(".", max_depth=3, max_entries=20)
        source_ev = collect_workspace_file_evidence(reader, relevant_files)

        rem_envs = self.artifact_store.list_artifacts(
            workflow_id=run.workflow_id,
            artifact_type="remediation_request",
            latest_only=False,
        )
        rem_history = [f"{e.artifact_id}@v{e.version}: {e.content[:300]}" for e in rem_envs]

        self.event_bus.emit(
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            event_type=EVENT_DEBUGGING_EVIDENCE_COLLECTED,
            actor_type="orchestrator",
            actor_id="debugging_manager",
            safe_metadata={
                "source_file_count": len(source_ev),
                "command_result_count": len(cmd_results),
                "qa_report_count": len(qa_envs),
            },
        )

        related_wi = item.input_payload.get("related_work_item_ids") or [item.work_item_id]
        dbg_input = DebuggingInput(
            project_id=project.project_id,
            workflow_id=run.workflow_id,
            related_work_item_ids=[str(w) for w in related_wi],
            developer_report_refs=[to_artifact_reference(e) for e in dev_envs],
            code_review_finding_refs=[to_artifact_reference(e) for e in rev_envs],
            qa_report_refs=[to_artifact_reference(e) for e in qa_envs],
            command_results=cmd_results[-6:],
            source_references=list(source_ev.values()),
            remediation_history=rem_history,
            requirements_ref=to_artifact_reference(upstream["requirements"]),
            architecture_ref=to_artifact_reference(upstream["architecture"]),
            engineering_plan_ref=to_artifact_reference(upstream["engineering_plan"]),
            workspace_root=project.workspace_root,
        )

        dispatch_item = item.model_copy(update={"input_payload": dbg_input.model_dump(mode="json")})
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
                upstream["engineering_plan"],
                *dev_envs,
                *rev_envs,
                *qa_envs,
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
            raise ExecutionCancelledError("Debugger execution cancelled.")
        if exec_res.status != AgentStatus.SUCCEEDED or exec_res.validated_output is None:
            err_msg = exec_res.errors[0].message if exec_res.errors else exec_res.status.value
            raise QualityPolicyError(
                f"DebuggerAgent execution did not succeed cleanly: {err_msg}",
                policy_name="debugging_execution",
            )

        report = DebuggingReport.model_validate(exec_res.validated_output)

        diag_results: list[CommandExecutionResult] = []
        if report.diagnostic_commands:
            batch = await self.runner.run_commands(
                project.workspace_root,
                report.diagnostic_commands[:3],
            )
            diag_results = batch.command_results
            if batch.failures:
                report = report.model_copy(
                    update={
                        "observed_evidence": [
                            *report.observed_evidence,
                            *[f"[Sandbox Reproduction] {f}" for f in batch.failures],
                        ]
                    }
                )

        prior_dbg = self.artifact_store.list_artifacts(
            workflow_id=run.workflow_id,
            artifact_type="debugging_report",
            latest_only=True,
        )
        dbg_json = json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True)
        if prior_dbg:
            dbg_env = self.artifact_store.create_revision(
                prior_dbg[-1].artifact_id,
                producer_agent_id=DEBUGGER_AGENT_ID,
                content=dbg_json,
                content_format="json",
                validation_status="valid",
                metadata={
                    "verified_count": len(report.verified_root_causes),
                    "needs_planning_revision": report.needs_planning_revision,
                },
                reject_duplicate_content=False,
            )
        else:
            dbg_env = self.artifact_store.create_artifact(
                project_id=project.project_id,
                workflow_id=run.workflow_id,
                stage_id=stage.stage_id,
                artifact_type="debugging_report",
                producer_agent_id=DEBUGGER_AGENT_ID,
                content=dbg_json,
                content_format="json",
                validation_status="valid",
                metadata={
                    "verified_count": len(report.verified_root_causes),
                    "needs_planning_revision": report.needs_planning_revision,
                },
            )

        rc_event = (
            EVENT_DEBUGGING_ROOT_CAUSE_IDENTIFIED
            if report.verified_root_causes
            else EVENT_DEBUGGING_ROOT_CAUSE_UNVERIFIED
        )
        self.event_bus.emit(
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            event_type=rc_event,
            actor_type="agent",
            actor_id=DEBUGGER_AGENT_ID,
            safe_metadata={
                "report_id": report.report_id,
                "verified_root_cause_count": len(report.verified_root_causes),
                "hypothesis_count": len(report.root_cause_hypotheses),
            },
        )
        self.event_bus.emit(
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            event_type=EVENT_DEBUGGING_REMEDIATION_PROPOSED,
            actor_type="agent",
            actor_id=DEBUGGER_AGENT_ID,
            safe_metadata={
                "remediation_id": report.proposed_remediation.remediation_id,
                "requires_planning_revision": report.needs_planning_revision
                or report.proposed_remediation.requires_planning_revision,
            },
        )
        self.event_bus.emit(
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            event_type=EVENT_DEBUGGING_COMPLETED,
            actor_type="orchestrator",
            actor_id="debugging_manager",
            safe_metadata={
                "artifact_id": dbg_env.artifact_id,
                "version": dbg_env.version,
            },
        )

        return DebuggingOutcome(
            invoked=True,
            reason=reason,
            report=report,
            report_artifact=dbg_env,
            diagnostic_results=diag_results,
        )


__all__ = [
    "DebuggingManager",
    "DebuggingOutcome",
    "classify_failure_actionability",
]
