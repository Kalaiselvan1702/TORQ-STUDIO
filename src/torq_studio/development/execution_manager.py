"""Deterministic DeveloperExecutionManager orchestrating Phase 5 task lifecycle."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from contextlib import suppress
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
from torq_studio.development.patch_validator import validate_file_content_integrity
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


def _extract_task_relevant_artifact_context(
    *,
    artifact_type: str,
    content: str,
    task_input: DeveloperTaskInput,
    max_chars: int = 2800,
) -> str:
    """Extract compact, task-scoped context from upstream SDLC JSON artifacts."""
    if not content:
        return ""
    try:
        parsed = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return content[:max_chars]
    if not isinstance(parsed, dict):
        return content[:max_chars]

    req_ids = {str(r).strip() for r in (task_input.related_requirement_ids or []) if str(r).strip()}
    comp_ids = {str(c).strip() for c in (task_input.related_component_ids or []) if str(c).strip()}
    extracted: dict[str, Any]

    if artifact_type == "requirements_specification":
        frs = [r for r in (parsed.get("functional_requirements") or []) if isinstance(r, dict)]
        nfrs = [r for r in (parsed.get("non_functional_requirements") or []) if isinstance(r, dict)]
        matched_fr = [r for r in frs if r.get("requirement_id") in req_ids]
        matched_nfr = [r for r in nfrs if r.get("requirement_id") in req_ids]
        if not matched_fr and frs:
            matched_fr = [
                {
                    "requirement_id": r.get("requirement_id"),
                    "title": r.get("title"),
                    "priority": r.get("priority"),
                }
                for r in frs[:5]
            ]
        if not matched_nfr and nfrs:
            matched_nfr = [
                {
                    "requirement_id": r.get("requirement_id"),
                    "title": r.get("title"),
                    "target_metric": r.get("target_metric"),
                }
                for r in nfrs[:5]
            ]
        other_reqs = [
            r.get("requirement_id")
            for r in (*frs, *nfrs)
            if r.get("requirement_id") and r.get("requirement_id") not in req_ids
        ]
        extracted = {
            "project_name": parsed.get("project_name"),
            "executive_summary": parsed.get("executive_summary"),
            "functional_requirements": matched_fr,
            "non_functional_requirements": matched_nfr,
            "constraints": parsed.get("constraints"),
            "other_requirement_ids": other_reqs,
        }
        trim_order = ("constraints", "other_requirement_ids", "executive_summary")

    elif artifact_type == "architecture_specification":
        comps = [c for c in (parsed.get("system_components") or []) if isinstance(c, dict)]
        matched_comps = [
            c
            for c in comps
            if c.get("component_id") in comp_ids
            or bool({str(x) for x in (c.get("related_requirement_ids") or [])} & req_ids)
        ]
        if not matched_comps and comps:
            matched_comps = [
                {
                    "component_id": c.get("component_id"),
                    "name": c.get("name"),
                    "responsibility": c.get("responsibility"),
                }
                for c in comps[:6]
            ]
        other_comps = [
            c.get("component_id")
            for c in comps
            if c.get("component_id") and c not in matched_comps
        ]
        tech_decisions = [
            {
                "technology": td.get("technology"),
                "purpose": td.get("purpose"),
                "confirmation_status": td.get("confirmation_status"),
            }
            for td in (parsed.get("technology_decisions") or [])
            if isinstance(td, dict)
        ]
        api_design = parsed.get("api_and_integration_design")
        compact_api = None
        if isinstance(api_design, dict):
            compact_api = {
                "api_boundaries": api_design.get("api_boundaries"),
                "error_handling_approach": api_design.get("error_handling_approach"),
                "endpoints_or_contracts": (api_design.get("endpoints_or_contracts") or [])[:6],
            }
        data_arch = parsed.get("data_architecture")
        compact_data = None
        if isinstance(data_arch, dict):
            compact_data = {
                "entities": data_arch.get("entities"),
                "storage_responsibilities": data_arch.get("storage_responsibilities"),
            }
        deploy_arch = parsed.get("deployment_architecture")
        compact_deploy = None
        if isinstance(deploy_arch, dict):
            compact_deploy = {
                "runtime_environment": deploy_arch.get("runtime_environment"),
                "database": deploy_arch.get("database"),
                "configuration_approach": deploy_arch.get("configuration_approach"),
            }
        extracted = {
            "architecture_overview": parsed.get("architecture_overview"),
            "technology_decisions": tech_decisions,
            "system_components": matched_comps,
            "deployment_architecture": compact_deploy,
            "data_architecture": compact_data,
            "api_and_integration_design": compact_api,
            "other_component_ids": other_comps,
        }
        trim_order = (
            "other_component_ids",
            "api_and_integration_design",
            "data_architecture",
            "deployment_architecture",
            "technology_decisions",
        )

    elif artifact_type == "engineering_plan":
        task_id = (task_input.task_id or "").strip()
        dep_ids = {str(d).strip() for d in (task_input.dependencies or []) if str(d).strip()}
        tasks = [t for t in (parsed.get("tasks") or []) if isinstance(t, dict)]
        active_task = next((t for t in tasks if t.get("task_id") == task_id), None)
        dep_tasks = [
            {
                "task_id": t.get("task_id"),
                "title": t.get("title"),
                "expected_outputs": t.get("expected_outputs"),
            }
            for t in tasks
            if t.get("task_id") in dep_ids
        ]
        dep_graph = parsed.get("dependency_graph")
        extracted = {
            "executive_summary": parsed.get("executive_summary"),
            "active_task": active_task,
            "dependency_edges": dep_graph.get(task_id) if isinstance(dep_graph, dict) else None,
            "dependent_tasks": dep_tasks,
            "testing_strategy": parsed.get("testing_strategy"),
        }
        trim_order = ("testing_strategy", "dependent_tasks", "executive_summary", "dependency_edges")

    else:
        compact_generic = json.dumps(parsed, ensure_ascii=True, separators=(",", ":"))
        return compact_generic[:max_chars]

    extracted = {k: v for k, v in extracted.items() if v is not None and v != [] and v != {}}
    compact = json.dumps(extracted, ensure_ascii=True, separators=(",", ":"))
    for drop_key in trim_order:
        if len(compact) <= max_chars:
            break
        if drop_key in extracted:
            extracted.pop(drop_key, None)
            compact = json.dumps(extracted, ensure_ascii=True, separators=(",", ":"))
    if len(compact) <= max_chars:
        return compact
    return compact[:max_chars]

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

    _extract_task_relevant_artifact_context = staticmethod(_extract_task_relevant_artifact_context)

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
        max_correction_cycles: int | None = None,
        max_applied_changesets: int | None = None,
        max_command_executions: int | None = None,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.store = store
        self.artifact_store = artifact_store
        self.events = event_bus
        self.command_policy = command_policy or CommandPolicy(
            max_timeout_seconds=getattr(settings, "developer_command_timeout_seconds", 120),
            extended_timeout_seconds=getattr(
                settings, "developer_extended_command_timeout_seconds", None
            ),
        )
        self._sandbox_runner_factory = sandbox_runner_factory
        self.max_correction_cycles = min(
            max(0, max_correction_cycles)
            if max_correction_cycles is not None
            else settings.max_developer_correction_cycles,
            settings.max_developer_correction_cycles,
        )
        self.max_applied_changesets = min(
            max(1, max_applied_changesets)
            if max_applied_changesets is not None
            else settings.max_applied_changesets_per_task,
            settings.max_applied_changesets_per_task,
        )
        self.max_command_executions = min(
            max(1, max_command_executions)
            if max_command_executions is not None
            else settings.max_command_executions_per_task,
            settings.max_command_executions_per_task,
        )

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

        seen_refs: set[str] = {mres.relative_path for mres in manifests.values()}
        candidate_paths: list[str] = [
            *task_input.target_files[:10],
            *task_input.expected_outputs[:10],
            *task_input.expected_inputs[:6],
        ]
        preloaded_chars = 0
        max_total_code_chars = 18_000
        for tf in candidate_paths:
            clean_tf = str(tf or "").strip()
            if not clean_tf or any(ch in clean_tf for ch in (" ", "{", "}", "*")):
                continue
            if preloaded_chars >= max_total_code_chars:
                break
            try:
                read_res = reader.read_file(clean_tf, max_chars=6000)
                if read_res.relative_path in seen_refs:
                    continue
                seen_refs.add(read_res.relative_path)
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
                preloaded_chars += len(read_res.content)
            except (WorkspaceSecurityError, OSError, ValueError):
                continue

        # When EngineeringPlan work item lacks explicit target/input paths, preload core
        # existing module files cleanly (bounded) so the Developer doesn't burn turns discovering them.
        if preloaded_chars < 6_000 and listing:
            task_hint_text = " ".join(
                [
                    task_input.task_id,
                    task_input.task_description,
                    task_input.technical_instructions,
                    *task_input.target_files,
                    *task_input.expected_outputs,
                    *task_input.expected_inputs,
                ]
            ).lower()
            include_frontend = any(
                tok in task_hint_text
                for tok in ("static/", "frontend", "javascript", "html", "app.js", "client")
            )
            sibling_budget = 10_000 if include_frontend else 8_000
            sibling_limit = 8 if include_frontend else 6
            sibling_used = 0
            sibling_count = 0
            allowed_exts = (
                (".py", ".sql", ".ts", ".js", ".html")
                if include_frontend
                else (".py", ".sql", ".ts", ".js")
            )
            for rel_entry in listing:
                if sibling_count >= sibling_limit or sibling_used >= sibling_budget:
                    break
                norm_entry = str(rel_entry).strip().replace("\\", "/")
                if norm_entry in seen_refs:
                    continue
                if not norm_entry.endswith(allowed_exts):
                    continue
                if norm_entry.startswith(("tests/", "pydantic/")):
                    continue
                if norm_entry.startswith("static/") and not include_frontend:
                    continue
                try:
                    read_res = reader.read_file(norm_entry, max_chars=2500)
                    seen_refs.add(read_res.relative_path)
                    items.append(
                        AgentContextItem(
                            source_type="workspace_file",
                            source_ref=read_res.relative_path,
                            title=f"Existing {read_res.relative_path} (sha256={read_res.sha256})",
                            content=read_res.content,
                            contains_code=True,
                            metadata={"sha256": read_res.sha256},
                        )
                    )
                    sibling_used += len(read_res.content)
                    sibling_count += 1
                except (WorkspaceSecurityError, OSError, ValueError):
                    continue

        # Detect pre-existing malformed workspace files (e.g. broken pyproject.toml from a prior task)
        integrity_alerts = self._scan_workspace_content_integrity(reader, candidate_paths)
        if integrity_alerts:
            items.append(
                AgentContextItem(
                    source_type="workspace_health_alert",
                    source_ref=task_input.task_id,
                    title="Pre-Existing Workspace Syntax/Format Defects (Must Fix)",
                    content="\n".join(integrity_alerts[:8])[:4000],
                    contains_code=False,
                )
            )

        for art_id in task_input.context_artifact_ids[:4]:
            env = self.artifact_store.get_artifact(art_id)
            if env is not None:
                bounded_content = self._extract_task_relevant_artifact_context(
                    artifact_type=env.artifact_type,
                    content=env.content,
                    task_input=task_input,
                )
                items.append(
                    AgentContextItem(
                        source_type="artifact",
                        source_ref=f"{env.artifact_id}@v{env.version}",
                        title=f"{env.artifact_type} (v{env.version})",
                        content=bounded_content,
                        contains_code=False,
                        metadata={
                            "artifact_id": env.artifact_id,
                            "version": str(env.version),
                            "task_scoped": "true",
                        },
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

        payload_data = dict(item.input_payload)
        payload_data["execution_id"] = execution_id
        task_input = DeveloperTaskInput.model_validate(payload_data)

        req_provider: str | None = None
        req_model: str | None = None
        with suppress(Exception):
            dev_agent_pre = self.registry.get_agent(DEVELOPER_AGENT_ID)
            pre_inv = AgentInvocation(
                execution_id=execution_id,
                agent_id=DEVELOPER_AGENT_ID,
                workspace_root=str(
                    execution_workspace_root.resolve()
                    if execution_workspace_root is not None
                    else Path(project.workspace_root)
                ),
                project_id=project.project_id,
                workflow_id=run.workflow_id,
                task_id=item.work_item_id,
                correlation_id=run.workflow_id,
                input_payload=payload_data,
                context_items=[],
            )
            req_provider, req_model, _ = dev_agent_pre.executor.resolve_routing(
                dev_agent_pre.definition, pre_inv
            )

        started_at = utc_now()
        self.store.record_agent_execution(
            execution_id=execution_id,
            workflow_id=run.workflow_id,
            stage_id=stage.stage_id,
            work_item_id=item.work_item_id,
            agent_id=DEVELOPER_AGENT_ID,
            status="running",
            started_at=started_at,
            requested_provider=req_provider,
            requested_model=req_model,
        )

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
        executed_commands_cache: dict[
            tuple[str, tuple[str, ...], str, str], CommandExecutionResult
        ] = {}
        cmd_attempt_counts: dict[tuple[str, tuple[str, ...]], int] = {}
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

        try:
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
                exec_budget_meta = dict(iter_payload.get("execution_budget") or {})
                exec_budget_meta.update(self.command_policy.policy_guidance_summary())
                exec_budget_meta["max_command_timeout_seconds"] = (
                    self.command_policy.max_timeout_seconds
                )
                iter_payload["execution_budget"] = exec_budget_meta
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
                        default_requested_provider=req_provider,
                        default_requested_model=req_model,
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
                        default_requested_provider=req_provider,
                        default_requested_model=req_model,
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
                        default_requested_provider=req_provider,
                        default_requested_model=req_model,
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
                            default_requested_provider=req_provider,
                            default_requested_model=req_model,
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
                                default_requested_provider=req_provider,
                                default_requested_model=req_model,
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

                # Deterministic pre-completion workspace integrity guard (blocks no_changes_needed over broken TOML/JSON/PY)
                precheck_errors = self._scan_workspace_content_integrity(
                    reader,
                    [
                        *task_input.target_files,
                        *task_input.expected_outputs,
                        *[c.relative_path for c in proposal.proposed_changes],
                    ],
                )
                if precheck_errors:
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
                            "errors": precheck_errors,
                        },
                        message=f"Workspace integrity check failed on attempt {attempt}",
                    )
                    correction_errors = list(precheck_errors)
                    failure_notes.extend(precheck_errors)
                    if attempt < max_attempts - 1:
                        continue
                    break

                # Deterministic guard rejecting false-success no_changes_needed when expected outputs do not exist
                if (
                    proposal.no_changes_needed
                    and not proposal.proposed_changes
                    and not proposal.requires_human_attention
                ):
                    missing_expected: list[str] = []
                    for exp_path in task_input.expected_outputs:
                        clean_exp = str(exp_path or "").strip().replace("\\", "/")
                        if (
                            not clean_exp
                            or any(ch in clean_exp for ch in (" ", "*", "?", "{", "}"))
                            or ("/" not in clean_exp and "." not in clean_exp)
                        ):
                            continue
                        try:
                            ws_resolved = effective_ws_root.resolve()
                            resolved_exp = (ws_resolved / clean_exp).resolve()
                            resolved_exp.relative_to(ws_resolved)
                            if not resolved_exp.is_file():
                                missing_expected.append(clean_exp)
                        except (OSError, ValueError):
                            missing_expected.append(clean_exp)

                    rationale_blob = (
                        f"{proposal.implementation_summary} {proposal.no_changes_reason or ''}"
                    ).lower()
                    cites_missing = any(
                        ph in rationale_blob
                        for ph in (
                            "do not exist",
                            "does not exist",
                            "doesn't exist",
                            "don't exist",
                            "not exist",
                            "not found",
                            "missing",
                            "not present",
                            "not created",
                            "not yet created",
                            "no such file",
                        )
                    )
                    reason_blank = not str(proposal.no_changes_reason or "").strip()

                    if missing_expected and (cites_missing or reason_blank):
                        miss_msg = (
                            "Cannot accept no_changes_needed=true: expected output file(s) do not exist "
                            f"in workspace ({', '.join(missing_expected)}). Implement the missing files "
                            "and supply concrete validation commands."
                        )
                        self._emit(
                            workflow_id=run.workflow_id,
                            project_id=project.project_id,
                            stage_id=stage.stage_id,
                            work_item_id=item.work_item_id,
                            event_type=EVENT_DEV_VALIDATION_FAILED,
                            actor_type="development_engine",
                            actor_id="completion_guard",
                            safe_metadata={
                                "execution_id": execution_id,
                                "attempt": attempt,
                                "missing_expected_outputs": missing_expected,
                            },
                            message=miss_msg,
                        )
                        correction_errors = [miss_msg]
                        failure_notes.append(miss_msg)
                        if attempt < max_attempts - 1:
                            continue
                        break

                # Build verification commands for this attempt
                commands_to_run = self._collect_commands(
                    task_input.validation_commands, proposal.requested_validation_commands
                )
                if not commands_to_run and proposal.proposed_changes:
                    # Require explicit verification if code changes occurred and no commands supplied
                    first_py = next(
                        (
                            ch.relative_path
                            for ch in proposal.proposed_changes
                            if ch.relative_path.endswith(".py")
                        ),
                        None,
                    )
                    if first_py is not None:
                        commands_to_run = [
                            StructuredCommandRequest(
                                executable="python",
                                arguments=["-m", "py_compile", first_py],
                                working_directory=".",
                                purpose="Verify modified Python file syntax",
                                related_task_id=task_input.task_id,
                            )
                        ]

                state_sig = json.dumps(cumulative_post_hashes, sort_keys=True)
                cached_hits: list[CommandExecutionResult] = []
                uncached_commands: list[StructuredCommandRequest] = []
                for cmd_req in commands_to_run:
                    cmd_key = (
                        cmd_req.executable,
                        tuple(cmd_req.arguments),
                        cmd_req.working_directory,
                        state_sig,
                    )
                    prev_res = executed_commands_cache.get(cmd_key)
                    if prev_res is not None:
                        cached_hits.append(prev_res)
                    else:
                        uncached_commands.append(cmd_req)

                if total_commands_run + len(uncached_commands) > self.max_command_executions:
                    failure_notes.append(
                        f"Command execution budget ({self.max_command_executions}) exhausted."
                    )
                    break

                if uncached_commands or cached_hits:
                    if uncached_commands:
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
                                "command_count": len(uncached_commands),
                                "cached_reused": len(cached_hits),
                            },
                            message=f"Starting sandbox verification ({len(uncached_commands)} command(s))",
                        )
                        cmd_launch_meta: list[tuple[StructuredCommandRequest, str, Any, int, bool]] = []
                        for cmd_req in uncached_commands:
                            sig_key = (cmd_req.executable, tuple(cmd_req.arguments))
                            cmd_attempt = cmd_attempt_counts.get(sig_key, 0) + 1
                            cmd_attempt_counts[sig_key] = cmd_attempt
                            is_cmd_retry = cmd_attempt > 1
                            cmd_exec_id = f"cmdex-{uuid.uuid4().hex[:12]}"
                            cmd_started_at = utc_now()
                            cmd_launch_meta.append(
                                (cmd_req, cmd_exec_id, cmd_started_at, cmd_attempt, is_cmd_retry)
                            )
                            if hasattr(self.store, "save_command_execution"):
                                self.store.save_command_execution(
                                    {
                                        "command_exec_id": cmd_exec_id,
                                        "workflow_id": run.workflow_id,
                                        "project_id": project.project_id,
                                        "stage_id": stage.stage_id,
                                        "work_item_id": item.work_item_id,
                                        "execution_id": execution_id,
                                        "command_id": cmd_req.command_id,
                                        "executable": cmd_req.executable,
                                        "arguments": list(cmd_req.arguments),
                                        "attempt": cmd_attempt,
                                        "is_retry": is_cmd_retry,
                                        "status": "running",
                                        "started_at": cmd_started_at.isoformat(),
                                    }
                                )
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
                                    "command_exec_id": cmd_exec_id,
                                    "command_id": cmd_req.command_id,
                                    "executable": cmd_req.executable,
                                    "attempt": cmd_attempt,
                                    "is_retry": is_cmd_retry,
                                },
                                message=f"Running sandbox command '{cmd_req.executable}'",
                            )

                        sbx_ctx = (
                            resource_manager.reserve_sandbox_slot()
                            if resource_manager is not None
                            else _NullAsyncContext()
                        )
                        try:
                            async with sbx_ctx:
                                batch = await validator_runner.run_validation_commands(uncached_commands)
                        except Exception as cmd_exc:
                            if hasattr(self.store, "save_command_execution"):
                                for req_obj, cmd_exec_id, cmd_started_at, cmd_attempt, is_cmd_retry in cmd_launch_meta:
                                    self.store.save_command_execution(
                                        {
                                            "command_exec_id": cmd_exec_id,
                                            "workflow_id": run.workflow_id,
                                            "project_id": project.project_id,
                                            "stage_id": stage.stage_id,
                                            "work_item_id": item.work_item_id,
                                            "execution_id": execution_id,
                                            "command_id": req_obj.command_id,
                                            "executable": req_obj.executable,
                                            "arguments": list(req_obj.arguments),
                                            "attempt": cmd_attempt,
                                            "is_retry": is_cmd_retry,
                                            "status": "aborted",
                                            "validation_passed": False,
                                            "safe_output": str(cmd_exc)[:500],
                                            "started_at": cmd_started_at.isoformat(),
                                            "completed_at": utc_now().isoformat(),
                                        }
                                    )
                            raise
                        total_commands_run += len(uncached_commands)
                        for idx_cmd, (req_obj, cmd_exec_id, cmd_started_at, cmd_attempt, is_cmd_retry) in enumerate(cmd_launch_meta):
                            cmd_res_opt = batch.results[idx_cmd] if idx_cmd < len(batch.results) else None
                            if cmd_res_opt is not None:
                                ck = (
                                    req_obj.executable,
                                    tuple(req_obj.arguments),
                                    req_obj.working_directory,
                                    state_sig,
                                )
                                executed_commands_cache[ck] = cmd_res_opt
                                if hasattr(self.store, "save_command_execution"):
                                    cmd_status = (
                                        "rejected"
                                        if getattr(cmd_res_opt, "policy_violation", False)
                                        or getattr(batch, "security_violation", False)
                                        and not cmd_res_opt.validation_passed
                                        and cmd_res_opt.exit_code is None
                                        else ("passed" if cmd_res_opt.validation_passed else "failed")
                                    )
                                    self.store.save_command_execution(
                                        {
                                            "command_exec_id": cmd_exec_id,
                                            "workflow_id": run.workflow_id,
                                            "project_id": project.project_id,
                                            "stage_id": stage.stage_id,
                                            "work_item_id": item.work_item_id,
                                            "execution_id": execution_id,
                                            "command_id": cmd_res_opt.command_id,
                                            "executable": cmd_res_opt.executable,
                                            "arguments": list(req_obj.arguments),
                                            "sandbox_id": cmd_res_opt.sandbox_id,
                                            "attempt": cmd_attempt,
                                            "is_retry": is_cmd_retry,
                                            "status": cmd_status,
                                            "exit_code": cmd_res_opt.exit_code,
                                            "duration_ms": cmd_res_opt.duration_ms,
                                            "validation_passed": cmd_res_opt.validation_passed,
                                            "safe_output": getattr(cmd_res_opt, "safe_output", None)
                                            or getattr(cmd_res_opt, "stderr_tail", None)
                                            or getattr(cmd_res_opt, "stdout_tail", None),
                                            "started_at": cmd_started_at.isoformat(),
                                            "completed_at": utc_now().isoformat(),
                                        }
                                    )
                            elif hasattr(self.store, "save_command_execution"):
                                self.store.save_command_execution(
                                    {
                                        "command_exec_id": cmd_exec_id,
                                        "workflow_id": run.workflow_id,
                                        "project_id": project.project_id,
                                        "stage_id": stage.stage_id,
                                        "work_item_id": item.work_item_id,
                                        "execution_id": execution_id,
                                        "command_id": req_obj.command_id,
                                        "executable": req_obj.executable,
                                        "arguments": list(req_obj.arguments),
                                        "attempt": cmd_attempt,
                                        "is_retry": is_cmd_retry,
                                        "status": "rejected",
                                        "validation_passed": False,
                                        "safe_output": "; ".join(batch.failure_summary)[:500] or "rejected by policy",
                                        "started_at": cmd_started_at.isoformat(),
                                        "completed_at": utc_now().isoformat(),
                                    }
                                )
                    else:
                        from torq_studio.development.validation_runner import ValidationBatchOutcome

                        cmd_launch_meta = []
                        batch = ValidationBatchOutcome(
                            results=list(cached_hits),
                            all_passed=all(r.validation_passed for r in cached_hits),
                            security_violation=False,
                            failure_summary=[
                                f"{r.executable} failed (cached exit={r.exit_code})"
                                for r in cached_hits
                                if not r.validation_passed
                            ],
                        )
                    if cached_hits and uncached_commands:
                        batch.results = [*batch.results, *cached_hits]
                        batch.all_passed = batch.all_passed and all(
                            r.validation_passed for r in cached_hits
                        )
                        batch.failure_summary = [
                            *batch.failure_summary,
                            *[
                                f"{r.executable} failed (cached exit={r.exit_code})"
                                for r in cached_hits
                                if not r.validation_passed
                            ],
                        ]
                    all_command_results.extend(batch.results)
                    for idx_cmd, cmd_res in enumerate(
                        batch.results[: len(uncached_commands)] if uncached_commands else []
                    ):
                        meta_tuple = cmd_launch_meta[idx_cmd] if idx_cmd < len(cmd_launch_meta) else None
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
                                "command_exec_id": meta_tuple[1] if meta_tuple else None,
                                "command_id": cmd_res.command_id,
                                "executable": cmd_res.executable,
                                "attempt": meta_tuple[3] if meta_tuple else 1,
                                "is_retry": meta_tuple[4] if meta_tuple else False,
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

                    if (
                        batch.timeout_policy_violation or batch.recoverable_policy_violation
                    ) and attempt < max_attempts - 1:
                        failure_notes.extend(batch.failure_summary)
                        self._emit(
                            workflow_id=run.workflow_id,
                            project_id=project.project_id,
                            stage_id=stage.stage_id,
                            work_item_id=item.work_item_id,
                            event_type=EVENT_DEV_VALIDATION_FAILED,
                            actor_type="development_engine",
                            actor_id="command_policy",
                            safe_metadata={
                                "execution_id": execution_id,
                                "attempt": attempt,
                                "max_timeout_seconds": self.command_policy.max_timeout_seconds,
                                "recoverable_policy": batch.recoverable_policy_violation,
                                "errors": batch.failure_summary,
                            },
                            message=(
                                "Command failed CommandPolicy formatting/limit check; "
                                "feeding recovery guidance into bounded correction retry"
                            ),
                        )
                        correction_errors = list(batch.failure_summary)
                        continue

                    if (
                        batch.security_violation
                        or batch.timeout_policy_violation
                        or batch.recoverable_policy_violation
                    ):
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
                            default_requested_provider=req_provider,
                            default_requested_model=req_model,
                        )

                    if batch.sandbox_unavailable:
                        failure_notes.extend(batch.failure_summary)
                        rb_ok = self._rollback_if_needed(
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
                            default_requested_provider=req_provider,
                            default_requested_model=req_model,
                            rolled_back=rb_ok,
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
                    default_requested_provider=req_provider,
                    default_requested_model=req_model,
                )
        except asyncio.CancelledError:
            cancel_reason = (
                "Developer execution cancelled by caller."
                if cancellation_event is not None and cancellation_event.is_set()
                else f"Developer execution cancelled or timed out after {max(0.0, time.monotonic() - t0):.1f}s."
            )
            failure_notes.append(cancel_reason)
            self._rollback_if_needed(
                change_mgr,
                task_snapshot,
                cumulative_post_hashes,
                run.workflow_id,
                project.project_id,
                stage.stage_id,
                item.work_item_id,
                cancel_reason,
            )
            self._finalize_outcome(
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
                summary=cancel_reason,
                records=all_records,
                commands=all_command_results,
                failures=failure_notes,
                retry_count=retry_count,
                model_res=last_model_result,
                changeset=latest_changeset,
                existing_changeset_artifact=persisted_changeset_env,
                persist_fn=_persist_artifact,
                default_requested_provider=req_provider,
                default_requested_model=req_model,
                error_category="cancelled",
            )
            raise
        except Exception as exc:
            err_msg = f"Unhandled developer execution error: {exc}"
            failure_notes.append(err_msg)
            self._rollback_if_needed(
                change_mgr,
                task_snapshot,
                cumulative_post_hashes,
                run.workflow_id,
                project.project_id,
                stage.stage_id,
                item.work_item_id,
                err_msg,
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
                summary=err_msg,
                records=all_records,
                commands=all_command_results,
                failures=failure_notes,
                retry_count=retry_count,
                model_res=last_model_result,
                changeset=latest_changeset,
                existing_changeset_artifact=persisted_changeset_env,
                persist_fn=_persist_artifact,
                default_requested_provider=req_provider,
                default_requested_model=req_model,
                error_category="runtime_exception",
            )

        # Exhausted correction or budget limits -> fail & perform scoped rollback
        rb_ok = self._rollback_if_needed(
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
            rolled_back=rb_ok,
            default_requested_provider=req_provider,
            default_requested_model=req_model,
        )

    @staticmethod
    def _scan_workspace_content_integrity(
        reader: WorkspaceReader,
        extra_paths: list[str],
    ) -> list[str]:
        """Inspect key existing workspace files (e.g. pyproject.toml, .py targets) for syntax defects."""
        checked: set[str] = set()
        errors: list[str] = []
        candidates = ["pyproject.toml", *extra_paths]
        for raw_path in candidates:
            clean = str(raw_path or "").strip()
            if not clean or any(ch in clean for ch in (" ", "{", "}", "*")):
                continue
            norm = clean.replace("\\", "/").strip("/")
            if norm in checked:
                continue
            checked.add(norm)
            try:
                res = reader.read_file(norm, max_chars=65536)
            except (WorkspaceSecurityError, OSError, ValueError):
                continue
            err = validate_file_content_integrity(res.relative_path, res.content)
            if err is not None:
                errors.append(f"{err} (current sha256={res.sha256})")
        return errors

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
    ) -> bool:
        if snapshot is None or not post_hashes:
            return False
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
        return bool(audit.succeeded)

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
        default_requested_provider: str | None = None,
        default_requested_model: str | None = None,
        error_category: str | None = None,
        rolled_back: bool = False,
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

        # Enforce truthful developer artifact lifecycle transitions instead of leaving 'pending'
        has_rolled_back = rolled_back or any(
            r.application_status == "rolled_back" for r in records
        )
        is_cancelled = agent_status == AgentStatus.CANCELLED
        if status == ExecutionOutcomeStatus.SUCCEEDED:
            if chg_env is not None:
                chg_env = (
                    self.artifact_store.update_lifecycle_status(
                        chg_env.artifact_id,
                        version=chg_env.version,
                        approval_status="applied",
                        validation_status="valid",
                        lifecycle_state="applied",
                        metadata_updates={"execution_id": execution_id, "applied": True},
                    )
                    or chg_env
                )
            val_env = (
                self.artifact_store.update_lifecycle_status(
                    val_env.artifact_id,
                    version=val_env.version,
                    approval_status="validated",
                    validation_status="valid",
                    lifecycle_state="validated",
                    metadata_updates={"execution_id": execution_id},
                )
                or val_env
            )
            rpt_env = (
                self.artifact_store.update_lifecycle_status(
                    rpt_env.artifact_id,
                    version=rpt_env.version,
                    approval_status="recorded",
                    validation_status="valid",
                    lifecycle_state="succeeded",
                    metadata_updates={"execution_id": execution_id},
                )
                or rpt_env
            )
            # Mark prior failed/pending artifacts for this work_item_id as superseded
            for prev_env in self.artifact_store.list_artifacts(
                workflow_id=run.workflow_id,
                stage_id=stage.stage_id,
                latest_only=True,
                verify_integrity=False,
            ):
                if prev_env.artifact_id in {
                    chg_env.artifact_id if chg_env else None,
                    val_env.artifact_id,
                    rpt_env.artifact_id,
                }:
                    continue
                if (
                    prev_env.artifact_type
                    in {
                        "developer_changeset",
                        "developer_validation_report",
                        "developer_execution_report",
                    }
                    and prev_env.metadata.get("work_item_id") == item.work_item_id
                    and prev_env.metadata.get("execution_id") != execution_id
                    and prev_env.approval_status in {"pending", "failed", "rejected", "rolled_back", "cancelled"}
                ):
                    self.artifact_store.update_lifecycle_status(
                        prev_env.artifact_id,
                        version=prev_env.version,
                        approval_status="superseded",
                        lifecycle_state="superseded",
                        metadata_updates={"superseded_by_execution_id": execution_id},
                    )
        else:
            if chg_env is not None:
                chg_state = "rolled_back" if has_rolled_back else ("cancelled" if is_cancelled else "rejected")
                chg_val = (
                    chg_env.validation_status
                    if chg_env.validation_status in {"rejected", "invalid"}
                    else ("not_run" if is_cancelled else "invalid")
                )
                chg_env = (
                    self.artifact_store.update_lifecycle_status(
                        chg_env.artifact_id,
                        version=chg_env.version,
                        approval_status=chg_state,
                        validation_status=chg_val,
                        lifecycle_state=chg_state,
                        metadata_updates={"execution_id": execution_id, "rolled_back": has_rolled_back},
                    )
                    or chg_env
                )
            fail_state = "cancelled" if is_cancelled else "failed"
            val_env = (
                self.artifact_store.update_lifecycle_status(
                    val_env.artifact_id,
                    version=val_env.version,
                    approval_status=fail_state,
                    validation_status="not_run" if is_cancelled else "failed",
                    lifecycle_state=fail_state,
                    metadata_updates={"execution_id": execution_id},
                )
                or val_env
            )
            rpt_env = (
                self.artifact_store.update_lifecycle_status(
                    rpt_env.artifact_id,
                    version=rpt_env.version,
                    approval_status=fail_state,
                    validation_status="not_run" if is_cancelled else "failed",
                    lifecycle_state=fail_state,
                    metadata_updates={"execution_id": execution_id},
                )
                or rpt_env
            )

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
            requested_provider=getattr(model_res, "requested_provider", None) or default_requested_provider,
            requested_model=getattr(model_res, "requested_model", None) or default_requested_model,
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
            error_category=getattr(model_res, "error_category", None) or error_category,
            http_status=getattr(model_res, "http_status", None),
            retry_count=int(getattr(model_res, "retry_count", 0) or 0),
            rate_limit=getattr(model_res, "rate_limit", None),
            failover_history=getattr(model_res, "failover_history", None),
            timing_breakdown=(
                {
                    **dict(getattr(model_res, "timing_breakdown", None) or {}),
                    **(
                        {"budgets": dict(model_res.budget_summary)}
                        if getattr(model_res, "budget_summary", None)
                        else {}
                    ),
                }
                if model_res is not None
                else None
            ),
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
