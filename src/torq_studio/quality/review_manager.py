"""Deterministic ReviewManager coordinating CodeReviewerAgent and policy enforcement."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from torq_studio.agents.contracts import ArtifactReference
from torq_studio.development.contracts import CodeChangeSet, DeveloperExecutionReport
from torq_studio.errors import ArtifactValidationError, QualityPolicyError, WorkflowError
from torq_studio.quality.artifact_checks import (
    build_workspace_reader,
    collect_workspace_file_evidence,
    require_fresh_artifact,
    to_artifact_reference,
)
from torq_studio.quality.contracts import (
    CODE_REVIEWER_ID,
    CodeReviewInput,
    CodeReviewReport,
    ReviewVerdict,
)
from torq_studio.quality.events import (
    EVENT_REVIEW_APPROVED,
    EVENT_REVIEW_CHANGES_REQUIRED,
    EVENT_REVIEW_COMPLETED,
    EVENT_REVIEW_FINDINGS_CREATED,
    EVENT_REVIEW_REJECTED,
    EVENT_REVIEW_STARTED,
)
from torq_studio.quality.review_policy import (
    ReviewPolicyConfig,
    ReviewPolicyDecision,
    ReviewPolicyEvaluator,
)
from torq_studio.runtime.contracts import AgentContextItem, AgentStatus
from torq_studio.runtime.executor import ExecutionCancelledError

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Sequence

    from torq_studio.config import StudioSettings
    from torq_studio.orchestration.events import WorkflowEventBus
    from torq_studio.orchestration.models import (
        Project,
        WorkflowRun,
        WorkflowStage,
        WorkItem,
    )
    from torq_studio.orchestration.scheduler import AgentScheduler
    from torq_studio.persistence.artifact_store import ArtifactEnvelope, ArtifactStore
    from torq_studio.persistence.factory_store import FactoryStore


@dataclass
class ReviewOutcome:
    """Result returned after executing and policy-evaluating a Code Review stage/item."""

    report: CodeReviewReport
    policy_decision: ReviewPolicyDecision
    report_artifact: ArtifactEnvelope


class ReviewManager:
    """Orchestrates evidence-backed ``CodeReviewerAgent`` invocation and artifact history."""

    def __init__(
        self,
        *,
        settings: StudioSettings,
        scheduler: AgentScheduler,
        store: FactoryStore,
        artifact_store: ArtifactStore,
        event_bus: WorkflowEventBus,
        policy_config: ReviewPolicyConfig | None = None,
        allow_studio_repo_root: bool = False,
    ) -> None:
        self.settings = settings
        self.scheduler = scheduler
        self.store = store
        self.artifact_store = artifact_store
        self.event_bus = event_bus
        self.policy = ReviewPolicyEvaluator(policy_config)
        self.allow_studio_repo_root = allow_studio_repo_root

    def _collect_upstream_references(
        self,
        *,
        workflow_id: str,
        item: WorkItem,
    ) -> dict[str, ArtifactEnvelope]:
        payload = item.input_payload
        resolved: dict[str, ArtifactEnvelope] = {}

        def _resolve_ref(
            key: str, artifact_type: str, *, require_approved: bool
        ) -> ArtifactEnvelope:
            raw = payload.get(key)
            if isinstance(raw, dict):
                ref = ArtifactReference.model_validate(raw)
                return require_fresh_artifact(
                    self.artifact_store,
                    ref,
                    expected_type=artifact_type,
                    require_approved=require_approved,
                )
            # Fall back to latest project/workflow artifact if caller omitted ref dict
            found = self.artifact_store.list_artifacts(
                workflow_id=workflow_id,
                artifact_type=artifact_type,
                latest_only=True,
            )
            if not found:
                raise ArtifactValidationError(
                    f"Missing required upstream '{artifact_type}' artifact for code review.",
                    artifact_type=artifact_type,
                    safe_detail="missing review prerequisite",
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

        resolved["requirements"] = _resolve_ref(
            "requirements_artifact_ref", "requirements_specification", require_approved=True
        )
        resolved["architecture"] = _resolve_ref(
            "architecture_artifact_ref", "architecture_specification", require_approved=True
        )
        resolved["engineering_plan"] = _resolve_ref(
            "engineering_plan_artifact_ref", "engineering_plan", require_approved=True
        )
        return resolved

    def _resolve_dev_reports_and_changesets(
        self,
        *,
        workflow_id: str,
        item: WorkItem,
    ) -> tuple[list[ArtifactEnvelope], list[ArtifactEnvelope], list[str], list[str], str]:
        dev_envs = self.artifact_store.list_artifacts(
            workflow_id=workflow_id,
            artifact_type="developer_execution_report",
            latest_only=True,
        )
        if raw_refs := item.input_payload.get("developer_execution_report_refs"):
            dev_envs = [
                require_fresh_artifact(
                    self.artifact_store,
                    ArtifactReference.model_validate(r),
                    expected_type="developer_execution_report",
                )
                for r in raw_refs
            ]
        if not dev_envs:
            raise ArtifactValidationError(
                "Code review requires at least one persisted developer_execution_report.",
                artifact_type="developer_execution_report",
            )

        cs_envs = self.artifact_store.list_artifacts(
            workflow_id=workflow_id,
            artifact_type="developer_changeset",
            latest_only=True,
        )
        if raw_cs := item.input_payload.get("changeset_refs"):
            cs_envs = [
                require_fresh_artifact(
                    self.artifact_store,
                    ArtifactReference.model_validate(r),
                    expected_type="developer_changeset",
                )
                for r in raw_cs
            ]

        target_files: list[str] = []
        val_summary: list[str] = []
        for d_env in dev_envs:
            rpt = DeveloperExecutionReport.model_validate(json.loads(d_env.content))
            for fpath in [*rpt.created_files, *rpt.changed_files]:
                if fpath not in target_files:
                    target_files.append(fpath)
            for cmd in rpt.commands_executed:
                val_summary.append(
                    f"{cmd.executable} {' '.join(cmd.sanitized_arguments)}: "
                    f"passed={cmd.validation_passed} exit_code={cmd.exit_code}"
                )

        diff_parts: list[str] = []
        for cs_env in cs_envs:
            raw_cs = json.loads(cs_env.content)
            raw_records = raw_cs.pop("records", []) if isinstance(raw_cs, dict) else []
            cs = CodeChangeSet.model_validate(raw_cs)
            for ch in cs.changes:
                if ch.relative_path not in target_files:
                    target_files.append(ch.relative_path)
            if isinstance(raw_records, list) and raw_records:
                for rec in raw_records:
                    if isinstance(rec, dict) and rec.get("relative_path"):
                        if rec["relative_path"] not in target_files:
                            target_files.append(str(rec["relative_path"]))
                        diff_parts.append(
                            f"{rec.get('operation')} {rec.get('relative_path')} "
                            f"(before={rec.get('previous_sha256')}, after={rec.get('new_sha256')})"
                        )
            else:
                for ch in cs.changes:
                    diff_parts.append(
                        f"{ch.operation.value} {ch.relative_path} "
                        f"(before={ch.expected_original_sha256}, after={ch.content_sha256})"
                    )

        return dev_envs, cs_envs, target_files, val_summary, "\n".join(diff_parts)

    async def execute_review(
        self,
        *,
        project: Project,
        run: WorkflowRun,
        stage: WorkflowStage,
        item: WorkItem,
        stage_items: Sequence[WorkItem],
        cancellation_event: asyncio.Event | None = None,
    ) -> ReviewOutcome:
        """Execute an independent read-only review pass and persist immutable findings."""
        if item.assigned_agent_id != CODE_REVIEWER_ID:
            raise WorkflowError(
                f"ReviewManager expected '{CODE_REVIEWER_ID}', got '{item.assigned_agent_id}'.",
                workflow_id=run.workflow_id,
                stage=stage.stage_id,
            )

        upstream = self._collect_upstream_references(workflow_id=run.workflow_id, item=item)
        dev_envs, cs_envs, reviewed_paths, val_summary, diff_summary = (
            self._resolve_dev_reports_and_changesets(workflow_id=run.workflow_id, item=item)
        )

        _, _, reader = build_workspace_reader(
            project.workspace_root,
            allow_studio_repo_root=self.allow_studio_repo_root,
        )
        # Also include existing test or source files up to max budget
        if not reviewed_paths:
            reviewed_paths = reader.list_files(".", max_depth=3, max_entries=20)
        file_evidence = collect_workspace_file_evidence(reader, reviewed_paths)
        git_info = reader.inspect_git_status_and_diff()
        git_diff = (
            f"status:\n{git_info.get('status', '')}\ndiff:\n{git_info.get('diff', '')}"
            if isinstance(git_info, dict) and (git_info.get("status") or git_info.get("diff"))
            else ""
        )

        prior_reviews = self.artifact_store.list_artifacts(
            workflow_id=run.workflow_id,
            artifact_type="code_review_report",
            latest_only=True,
        )

        review_exec_id = f"rev-{uuid.uuid4().hex[:10]}"
        review_input = CodeReviewInput(
            project_id=project.project_id,
            workflow_id=run.workflow_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            execution_id=review_exec_id,
            review_scope=item.description or "Implementation changeset verification",
            developer_execution_report_refs=[to_artifact_reference(e) for e in dev_envs],
            changeset_refs=[to_artifact_reference(e) for e in cs_envs],
            engineering_plan_ref=to_artifact_reference(upstream["engineering_plan"]),
            requirements_ref=to_artifact_reference(upstream["requirements"]),
            architecture_ref=to_artifact_reference(upstream["architecture"]),
            workspace_inspection_refs=list(file_evidence.values()),
            prior_review_refs=[to_artifact_reference(e) for e in prior_reviews],
            diff_summary="\n".join(p for p in (diff_summary, git_diff) if p),
            validation_summary=val_summary,
        )

        self.event_bus.emit(
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            event_type=EVENT_REVIEW_STARTED,
            actor_type="orchestrator",
            actor_id="review_manager",
            safe_metadata={
                "reviewed_file_count": len(file_evidence),
                "changeset_count": len(cs_envs),
            },
            message=f"Code review started for stage '{stage.stage_id}'",
        )

        dispatch_item = item.model_copy(
            update={"input_payload": review_input.model_dump(mode="json")}
        )
        context_items = [
            AgentContextItem(
                source_type="artifact",
                source_ref=f"{env.artifact_id}@v{env.version}",
                title=f"{env.artifact_type} v{env.version}",
                content=env.content[:10_000],
                contains_code=env.artifact_type == "developer_changeset",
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
                *dev_envs,
                *cs_envs,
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
            raise ExecutionCancelledError("CodeReviewer execution cancelled.")
        if exec_res.status != AgentStatus.SUCCEEDED or exec_res.validated_output is None:
            err_msg = exec_res.errors[0].message if exec_res.errors else exec_res.status.value
            raise QualityPolicyError(
                f"CodeReviewer execution did not succeed cleanly: {err_msg}",
                policy_name="code_review_execution",
            )

        report = CodeReviewReport.model_validate(exec_res.validated_output)
        decision = self.policy.evaluate(report, file_evidence=file_evidence)

        # Enforce effective policy verdict deterministically if model Verdict contradicted blockers
        persisted_report = (
            report
            if decision.effective_verdict == report.verdict
            else report.model_copy(
                update={
                    "verdict": decision.effective_verdict,
                    "recommendations": [
                        *report.recommendations,
                        *[f"[Policy] {r}" for r in decision.blocking_reasons],
                    ],
                }
            )
        )

        content_json = json.dumps(
            persisted_report.model_dump(mode="json"), indent=2, sort_keys=True
        )
        if prior_reviews:
            report_env = self.artifact_store.create_revision(
                prior_reviews[-1].artifact_id,
                producer_agent_id=CODE_REVIEWER_ID,
                content=content_json,
                content_format="json",
                validation_status="valid",
                metadata={
                    "verdict": persisted_report.verdict.value,
                    "finding_count": len(persisted_report.findings),
                    "allows_progression": decision.allows_progression,
                },
                reject_duplicate_content=False,
            )
        else:
            report_env = self.artifact_store.create_artifact(
                project_id=project.project_id,
                workflow_id=run.workflow_id,
                stage_id=stage.stage_id,
                artifact_type="code_review_report",
                producer_agent_id=CODE_REVIEWER_ID,
                content=content_json,
                content_format="json",
                validation_status="valid",
                metadata={
                    "verdict": persisted_report.verdict.value,
                    "finding_count": len(persisted_report.findings),
                    "allows_progression": decision.allows_progression,
                },
            )

        if persisted_report.findings:
            self.event_bus.emit(
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                work_item_id=item.work_item_id,
                event_type=EVENT_REVIEW_FINDINGS_CREATED,
                actor_type="agent",
                actor_id=CODE_REVIEWER_ID,
                safe_metadata={
                    "report_id": persisted_report.report_id,
                    "artifact_id": report_env.artifact_id,
                    "version": report_env.version,
                    "finding_count": len(persisted_report.findings),
                },
            )

        verdict_event_map = {
            ReviewVerdict.APPROVED: EVENT_REVIEW_APPROVED,
            ReviewVerdict.CHANGES_REQUIRED: EVENT_REVIEW_CHANGES_REQUIRED,
            ReviewVerdict.REJECTED: EVENT_REVIEW_REJECTED,
        }
        verdict_event = verdict_event_map.get(persisted_report.verdict)
        if verdict_event is not None:
            self.event_bus.emit(
                workflow_id=run.workflow_id,
                project_id=project.project_id,
                stage_id=stage.stage_id,
                work_item_id=item.work_item_id,
                event_type=verdict_event,
                actor_type="orchestrator",
                actor_id="review_manager",
                safe_metadata={
                    "report_id": persisted_report.report_id,
                    "artifact_id": report_env.artifact_id,
                    "version": report_env.version,
                    "verdict": persisted_report.verdict.value,
                    "blocking_reasons": decision.blocking_reasons,
                },
            )

        self.event_bus.emit(
            workflow_id=run.workflow_id,
            project_id=project.project_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            event_type=EVENT_REVIEW_COMPLETED,
            actor_type="orchestrator",
            actor_id="review_manager",
            safe_metadata={
                "artifact_id": report_env.artifact_id,
                "version": report_env.version,
                "verdict": persisted_report.verdict.value,
                "allows_progression": decision.allows_progression,
            },
        )

        return ReviewOutcome(
            report=persisted_report,
            policy_decision=decision,
            report_artifact=report_env,
        )


__all__ = ["ReviewManager", "ReviewOutcome"]
