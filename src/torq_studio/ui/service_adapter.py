"""Service adapter connecting TORQ STUDIO Workbench API to real factory services."""

from __future__ import annotations

import asyncio
import contextlib
import difflib
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from torq_code.config import ProviderName
from torq_code.execution.docker_manager import DockerHealthManager
from torq_code.gateway import ConversationMessage, InferenceRequest, MessageRole
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.gateway.model_registry import ModelRegistry
from torq_code.providers.ollama_runtime import OllamaRuntimeManager
from torq_code.ui.session_store import scrub_secrets
from torq_code.workspace import is_excluded_dir, is_symlink_or_junction, validate_safe_identifier
from torq_studio import __version__
from torq_studio.agents.contracts import RequirementsAnalysisInput
from torq_studio.config import StudioSettings
from torq_studio.development.contracts import (
    CodeChangeSet,
    DeveloperExecutionReport,
    FileOperation,
)
from torq_studio.errors import (
    ApprovalRequiredError,
    WorkflowError,
    WorkspaceSecurityError,
)
from torq_studio.orchestration.models import ApprovalStatus, WorkflowStatus, WorkItemStatus
from torq_studio.quality.artifact_checks import build_workspace_reader
from torq_studio.quality.contracts import (
    DebuggingReport,
    QATestExecutionReport,
)
from torq_studio.quality.quality_workflow import compose_full_sdlc_factory
from torq_studio.workflows.contracts import (
    FullSDLCProjectInput,
    build_full_sdlc_workflow_definition,
)
from torq_studio.workflows.service import FullSDLCFactoryService

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from torq_studio.orchestration.models import (
        ApprovalRequest,
        Project,
        WorkflowEvent,
        WorkflowRun,
    )
    from torq_studio.orchestration.orchestrator import FactoryOrchestrator
    from torq_studio.ui.schemas import (
        StudioApprovalDecisionRequest,
        StudioCreateProjectWorkflowRequest,
        StudioProviderSettingsRequest,
        StudioWorkflowActionRequest,
    )

logger = logging.getLogger(__name__)


def _utc_iso() -> str:
    return datetime.now(UTC).isoformat()


def _safe_str(val: Any) -> str:
    return str(scrub_secrets(str(val or "")))


class StudioWorkbenchService:
    """Authoritative facade exposing TORQ STUDIO services to HTTP/SSE without SQL in routes."""

    def __init__(
        self,
        *,
        workspace_root: str | Path,
        settings: StudioSettings | None = None,
        orchestrator: FactoryOrchestrator | None = None,
        allow_studio_repo_root: bool = False,
    ) -> None:
        self.workspace_root = Path(workspace_root).expanduser().resolve()
        self.settings = settings or StudioSettings()
        self.allow_studio_repo_root = allow_studio_repo_root
        self.orchestrator: FactoryOrchestrator = orchestrator or compose_full_sdlc_factory(
            settings=self.settings,
            allow_studio_repo_root=allow_studio_repo_root,
        )
        self.factory = FullSDLCFactoryService(
            self.orchestrator,
            allow_studio_repo_root=allow_studio_repo_root,
        )
        self.store = self.orchestrator.store
        self.artifact_store = self.orchestrator.artifact_store
        self.registry = self.orchestrator.scheduler._registry
        self._active_tasks: dict[str, asyncio.Task[Any]] = {}
        self._stream_subscribers: list[tuple[str | None, asyncio.Queue[dict[str, Any]]]] = []
        self._event_listener = self._on_workflow_event
        self.orchestrator.event_bus.add_listener(self._event_listener)

    def shutdown(self) -> None:
        """Detach event listeners and cancel background workflow execution tasks."""
        self.orchestrator.event_bus.remove_listener(self._event_listener)
        for task in list(self._active_tasks.values()):
            if not task.done():
                task.cancel()
        self._active_tasks.clear()

    def _on_workflow_event(self, event: WorkflowEvent, message: str) -> None:
        payload = self._serialize_event(event, message=message)
        for filter_wf_id, queue in list(self._stream_subscribers):
            if filter_wf_id is not None and event.workflow_id != filter_wf_id:
                continue
            with contextlib.suppress(Exception):
                queue.put_nowait(payload)

    @staticmethod
    def _serialize_event(event: WorkflowEvent, *, message: str | None = None) -> dict[str, Any]:
        meta = scrub_secrets(dict(event.safe_metadata))
        msg = message or meta.get("message") or event.event_type
        return {
            "event_id": event.event_id,
            "workflow_id": event.workflow_id,
            "project_id": event.project_id,
            "stage_id": event.stage_id,
            "work_item_id": event.work_item_id,
            "event_type": event.event_type,
            "actor_type": event.actor_type,
            "actor_id": event.actor_id,
            "timestamp": event.timestamp.isoformat(),
            "message": _safe_str(msg)[:300],
            "safe_metadata": meta,
        }

    # ── Overview & Resource Telemetry ────────────────────────────────

    async def get_overview(self) -> dict[str, Any]:
        """Aggregate real factory overview metrics, recents, and resource capacity."""
        projects, projects_total = self.store.list_projects(limit=25, offset=0)
        runs, runs_total = self.store.list_workflow_runs(limit=50, offset=0)
        pending_approvals = self.factory.list_pending_approvals()
        recent_events = self.store.list_recent_events(limit=25, offset=0)
        agent_defs = self.registry.list_definitions()
        executions = self.store.list_agent_executions(limit=50, offset=0)
        active_leases = self.store.list_execution_leases(status="active")
        active_batches = [
            b
            for wf in runs[:15]
            for b in self.store.list_parallel_batches(wf.workflow_id)
            if b.get("status") == "running"
        ]
        work_items_active: list[dict[str, Any]] = []
        queued_count = 0
        executing_count = 0
        for run in runs[:20]:
            for wi in self.store.get_work_items(run.workflow_id):
                if wi.status == WorkItemStatus.RUNNING:
                    executing_count += 1
                    work_items_active.append(wi.model_dump(mode="json"))
                elif wi.status in {WorkItemStatus.PENDING, WorkItemStatus.READY}:
                    queued_count += 1

        docker_health = await DockerHealthManager.get_instance().check_health()

        active_statuses = {
            WorkflowStatus.READY,
            WorkflowStatus.RUNNING,
            WorkflowStatus.PAUSED,
            WorkflowStatus.RECOVERY_REQUIRED,
        }
        waiting_approval_count = sum(
            1 for r in runs if r.status == WorkflowStatus.WAITING_FOR_APPROVAL
        )
        completed_count = sum(1 for r in runs if r.status == WorkflowStatus.COMPLETED)
        failed_blocked_count = sum(
            1
            for r in runs
            if r.status in {WorkflowStatus.FAILED, WorkflowStatus.RECOVERY_REQUIRED}
        )
        active_workflows_count = sum(1 for r in runs if r.status in active_statuses)

        # Distinguish truly running agents vs registered agents
        running_execs = [ex for ex in executions if ex.get("status") == "running"]
        active_agent_ids = {str(ex.get("agent_id")) for ex in running_execs}
        for wi_dict in work_items_active:
            if wi_dict.get("assigned_agent_id"):
                active_agent_ids.add(str(wi_dict["assigned_agent_id"]))

        latest_run_by_proj: dict[str, WorkflowRun] = {}
        for r in runs:
            if r.project_id not in latest_run_by_proj:
                latest_run_by_proj[r.project_id] = r

        proj_map = {p.project_id: p for p in projects}
        recent_projects: list[dict[str, Any]] = []
        for p in projects[:8]:
            lr = latest_run_by_proj.get(p.project_id)
            delivery = (
                self.factory.get_final_delivery_report(lr.workflow_id)
                if lr is not None
                else None
            )
            recent_projects.append(
                {
                    "project_id": p.project_id,
                    "name": p.name,
                    "workspace_root": p.workspace_root,
                    "status": p.status.value,
                    "updated_at": p.updated_at.isoformat(),
                    "latest_workflow": (
                        {
                            "workflow_id": lr.workflow_id,
                            "status": lr.status.value,
                            "current_stage_id": lr.current_stage_id,
                            "final_delivery_status": (
                                delivery.final_status.value if delivery else None
                            ),
                        }
                        if lr is not None
                        else None
                    ),
                }
            )

        pending_by_wf: dict[str, int] = {}
        for apr in pending_approvals:
            pending_by_wf[apr.workflow_id] = pending_by_wf.get(apr.workflow_id, 0) + 1

        recent_workflows: list[dict[str, Any]] = []
        for r in runs[:10]:
            proj = proj_map.get(r.project_id)
            stages = self.store.get_stages(r.workflow_id)
            cur_stage = next((s for s in stages if s.stage_id == r.current_stage_id), None)
            active_agent = cur_stage.assigned_agent_id if cur_stage else None
            recent_workflows.append(
                {
                    "workflow_id": r.workflow_id,
                    "workflow_definition_id": r.workflow_definition_id,
                    "project_id": r.project_id,
                    "project_name": proj.name if proj else r.project_id,
                    "current_stage_id": r.current_stage_id,
                    "status": r.status.value,
                    "active_agent": active_agent,
                    "pending_approvals": pending_by_wf.get(r.workflow_id, 0),
                    "updated_at": (
                        r.completed_at or r.paused_at or r.started_at or r.created_at
                    ).isoformat(),
                }
            )

        snap = self.factory.get_concurrency_snapshot()
        observed_devs = len(active_leases) or int(snap.get("active_task_count", 0) or 0)
        cfg_devs = (
            self.settings.max_concurrent_developers
            if self.settings.concurrency_enabled
            else 1
        )
        available_slots = max(0, self.settings.max_concurrent_agents - len(active_leases))

        return {
            "version": __version__,
            "metrics": {
                "active_projects": sum(1 for p in projects if p.status.value == "active"),
                "total_projects": projects_total,
                "active_workflows": active_workflows_count,
                "total_workflows": runs_total,
                "waiting_approval_workflows": waiting_approval_count,
                "completed_workflows": completed_count,
                "failed_or_blocked_workflows": failed_blocked_count,
                "registered_agents": len(agent_defs),
                "enabled_agents": sum(1 for a in agent_defs if a.enabled),
                "active_agents": len(active_agent_ids),
                "queued_work_items": queued_count,
                "executing_tasks": executing_count,
                "pending_approvals": len(pending_approvals),
            },
            "resources": {
                "concurrency_enabled": self.settings.concurrency_enabled,
                "configured_max_developers": cfg_devs,
                "observed_active_developers": observed_devs,
                "configured_max_agents": self.settings.max_concurrent_agents,
                "configured_max_sandboxes": self.settings.max_concurrent_sandboxes,
                "available_execution_slots": available_slots,
                "active_execution_leases": len(active_leases),
                "active_integration_batches": len(active_batches),
                "docker_available": bool(docker_health.get("available")),
                "docker_status": docker_health,
            },
            "recent_projects": recent_projects,
            "recent_workflows": recent_workflows,
            "recent_events": [self._serialize_event(ev) for ev in recent_events],
        }

    # ── Global Search ────────────────────────────────────────────────

    def search_factory(self, query: str, *, limit: int = 20) -> dict[str, Any]:
        """Bounded service-layer search across projects, workflows, agents, artifacts, tasks."""
        q = query.strip().lower()
        safe_limit = max(1, min(limit, 50))
        if not q:
            return {
                "query": "",
                "projects": [],
                "workflows": [],
                "agents": [],
                "artifacts": [],
                "approvals": [],
                "tasks": [],
            }

        projects, _ = self.store.list_projects(query=q, limit=safe_limit)
        workflows, _ = self.store.list_workflow_runs(query=q, limit=safe_limit)
        artifacts, _ = self.store.list_artifacts_catalog(query=q, limit=safe_limit)
        agents = [
            d.to_safe_metadata()
            for d in self.registry.list_definitions()
            if q in d.agent_id.lower() or q in d.name.lower() or q in d.role.lower()
        ][:safe_limit]
        approvals = [
            a.model_dump(mode="json")
            for a in self.store.list_approvals()
            if q in a.approval_id.lower()
            or q in a.stage_id.lower()
            or q in a.workflow_id.lower()
            or (a.artifact_id and q in a.artifact_id.lower())
        ][:safe_limit]

        recent_runs, _ = self.store.list_workflow_runs(limit=25)
        tasks_found: list[dict[str, Any]] = []
        for run in recent_runs:
            for wi in self.store.get_work_items(run.workflow_id):
                if (
                    q in wi.work_item_id.lower()
                    or q in wi.title.lower()
                    or q in wi.stage_id.lower()
                ):
                    tasks_found.append(wi.model_dump(mode="json"))
                    if len(tasks_found) >= safe_limit:
                        break
            if len(tasks_found) >= safe_limit:
                break

        return {
            "query": query.strip(),
            "projects": [p.model_dump(mode="json") for p in projects],
            "workflows": [w.model_dump(mode="json") for w in workflows],
            "agents": agents,
            "artifacts": artifacts,
            "approvals": approvals,
            "tasks": tasks_found,
        }

    # ── Projects ─────────────────────────────────────────────────────

    def list_authorized_workspace_roots(self) -> dict[str, Any]:
        """List safe workspace candidates without allowing unrestricted traversal."""
        candidates: list[dict[str, Any]] = []
        seen: set[str] = set()

        def _add(label: str, p: Path, kind: str) -> None:
            resolved = p.resolve()
            key = str(resolved).lower()
            if key in seen or not resolved.is_dir() or is_symlink_or_junction(resolved):
                return
            seen.add(key)
            candidates.append(
                {
                    "label": label,
                    "path": str(resolved),
                    "kind": kind,
                    "is_git_repo": (resolved / ".git").exists(),
                }
            )

        _add("Active Workspace", self.workspace_root, "active")
        repo_root = Path(__file__).resolve().parents[3]
        for sample_name in ("SampleTest1", "SampleTest2"):
            cand = repo_root / sample_name
            if cand.is_dir():
                _add(f"Fixture: {sample_name}", cand, "fixture")

        for proj in self.store.list_projects(limit=25)[0]:
            _add(f"Project: {proj.name}", Path(proj.workspace_root), "project")

        # Safe workspace sub-folders if active root contains child repos
        if self.workspace_root.is_dir():
            for child in sorted(self.workspace_root.iterdir(), key=lambda c: c.name.lower())[:20]:
                is_cand_dir = (
                    child.is_dir()
                    and not child.name.startswith(".")
                    and not is_excluded_dir(child.name)
                    and not is_symlink_or_junction(child)
                )
                if is_cand_dir and (
                    child.name.lower() in {"sampletest1", "sampletest2"}
                    or (child / ".git").exists()
                ):
                    _add(child.name, child, "subdirectory")

        return {
            "active_workspace_root": str(self.workspace_root),
            "candidates": candidates,
        }

    def list_projects(
        self, *, query: str | None = None, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        """List persisted Studio projects with latest workflow summary."""
        projects, total = self.store.list_projects(query=query, limit=limit, offset=offset)
        items: list[dict[str, Any]] = []
        for p in projects:
            runs, wf_total = self.store.list_workflow_runs(project_id=p.project_id, limit=10)
            latest = runs[0] if runs else None
            delivery = (
                self.factory.get_final_delivery_report(latest.workflow_id)
                if latest is not None
                else None
            )
            items.append(
                {
                    **p.model_dump(mode="json"),
                    "workflow_count": wf_total,
                    "latest_workflow": (
                        {
                            "workflow_id": latest.workflow_id,
                            "status": latest.status.value,
                            "current_stage_id": latest.current_stage_id,
                            "final_delivery_status": (
                                delivery.final_status.value if delivery else None
                            ),
                        }
                        if latest is not None
                        else None
                    ),
                }
            )
        return {"projects": items, "total": total, "limit": limit, "offset": offset}

    def get_project_detail(self, project_id: str) -> dict[str, Any]:
        """Return project metadata, workflow history, artifacts, and delivery reports."""
        proj = self.store.get_project(project_id)
        if proj is None:
            raise WorkflowError(
                f"Project '{project_id}' was not found.",
                safe_detail="project not found",
            )
        runs, wf_total = self.store.list_workflow_runs(project_id=project_id, limit=50)
        artifacts, art_total = self.store.list_artifacts_catalog(
            project_id=project_id, latest_only=False, limit=100
        )
        deliveries: list[dict[str, Any]] = []
        for r in runs:
            rep = self.factory.get_final_delivery_report(r.workflow_id)
            if rep is not None:
                deliveries.append(rep.model_dump(mode="json"))

        return {
            "project": proj.model_dump(mode="json"),
            "workflows": [r.model_dump(mode="json") for r in runs],
            "workflow_count": wf_total,
            "artifacts": artifacts,
            "artifact_count": art_total,
            "delivery_reports": deliveries,
        }

    async def create_project_workflow(
        self, req: StudioCreateProjectWorkflowRequest
    ) -> dict[str, Any]:
        """Initialize a canonical Full SDLC project & workflow via FullSDLCFactoryService."""
        allow_self = (
            req.allow_studio_repo_root
            if req.allow_studio_repo_root is not None
            else self.allow_studio_repo_root
        )
        constraints = [c.strip() for c in req.technical_constraints if c.strip()]
        platforms = [t.strip() for t in req.target_platform if t.strip()]
        preferred = [s.strip() for s in req.preferred_stack if s.strip()]
        brief = RequirementsAnalysisInput(
            project_name=req.project_name.strip(),
            project_description=req.project_description.strip(),
            objectives=[g.strip() for g in req.user_goals if g.strip()],
            target_users=[u.strip() for u in req.target_users if u.strip()],
            known_constraints=[*constraints, *platforms],
            preferred_features=preferred,
            project_metadata={k: str(v) for k, v in req.metadata.items()},
        )
        project_input = FullSDLCProjectInput(
            project_name=req.project_name.strip(),
            workspace_root=req.workspace_root.strip(),
            brief=brief,
            confirmed_technology_constraints=constraints,
            architectural_preferences=preferred,
            idempotency_key=req.idempotency_key,
        )

        prev_allow = self.factory.composition.allow_studio_repo_root
        if allow_self != prev_allow:
            self.factory.composition.allow_studio_repo_root = allow_self
        try:
            run = self.factory.submit_project_brief(project_input, actor_id="user")
        finally:
            self.factory.composition.allow_studio_repo_root = prev_allow

        if req.auto_start:
            self.launch_workflow_background(run.workflow_id, action="start", actor_id="user")

        project = self.store.get_project(run.project_id)
        return {
            "project": project.model_dump(mode="json") if project else None,
            "workflow": run.model_dump(mode="json"),
            "auto_started": req.auto_start,
            "detail": self.get_workflow_detail(run.workflow_id),
        }

    # ── Workflows ────────────────────────────────────────────────────

    def list_workflows(
        self,
        *,
        project_id: str | None = None,
        status: str | None = None,
        query: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """List persisted workflow runs with project name and stage summary."""
        runs, total = self.store.list_workflow_runs(
            project_id=project_id,
            status=status,
            query=query,
            limit=limit,
            offset=offset,
        )
        proj_cache: dict[str, Project | None] = {}
        items: list[dict[str, Any]] = []
        for r in runs:
            if r.project_id not in proj_cache:
                proj_cache[r.project_id] = self.store.get_project(r.project_id)
            proj = proj_cache[r.project_id]
            pending = self.factory.list_pending_approvals(workflow_id=r.workflow_id)
            stages = self.store.get_stages(r.workflow_id)
            cur = next((s for s in stages if s.stage_id == r.current_stage_id), None)
            items.append(
                {
                    **r.model_dump(mode="json"),
                    "project_name": proj.name if proj else r.project_id,
                    "workspace_root": proj.workspace_root if proj else "",
                    "active_agent": cur.assigned_agent_id if cur else None,
                    "pending_approvals": len(pending),
                    "stage_count": len(stages),
                }
            )
        return {"workflows": items, "total": total, "limit": limit, "offset": offset}

    def get_workflow_detail(self, workflow_id: str) -> dict[str, Any]:
        """Return canonical Full SDLC workflow state, stages, work items, approvals & telemetry."""
        run = self.store.get_workflow_run(workflow_id)
        if run is None:
            raise WorkflowError(
                f"Workflow '{workflow_id}' was not found.",
                workflow_id=workflow_id,
                safe_detail="workflow not found",
            )
        proj = self.store.get_project(run.project_id)
        status_payload = self.factory.get_workflow_status(workflow_id)
        definition_obj = self.store.get_workflow_definition(run.workflow_definition_id)
        if definition_obj is None:
            definition = build_full_sdlc_workflow_definition()
            def_stages = {s.stage_id: s.to_stage_definition() for s in definition.stages}
            def_payload = definition.model_dump(mode="json")
        else:
            def_stages = {s.stage_id: s for s in definition_obj.stages}
            def_payload = definition_obj.model_dump(mode="json")
        stages = self.store.get_stages(workflow_id)
        work_items = self.store.get_work_items(workflow_id)
        approvals = self.store.list_approvals(workflow_id=workflow_id)
        executions = self.store.get_agent_executions(workflow_id)
        artifacts, _ = self.store.list_artifacts_catalog(workflow_id=workflow_id, limit=250)
        delivery = self.factory.get_final_delivery_report(workflow_id)

        wi_by_stage: dict[str, list[dict[str, Any]]] = {}
        for wi in work_items:
            wi_by_stage.setdefault(wi.stage_id, []).append(wi.model_dump(mode="json"))

        apr_by_stage: dict[str, list[dict[str, Any]]] = {}
        for apr in approvals:
            apr_by_stage.setdefault(apr.stage_id, []).append(apr.model_dump(mode="json"))

        exec_by_stage: dict[str, list[dict[str, Any]]] = {}
        for ex in executions:
            exec_by_stage.setdefault(str(ex.get("stage_id") or ""), []).append(ex)

        art_by_stage: dict[str, list[dict[str, Any]]] = {}
        for art in artifacts:
            art_by_stage.setdefault(str(art.get("stage_id") or ""), []).append(art)

        enriched_stages: list[dict[str, Any]] = []
        for st in stages:
            sd = def_stages.get(st.stage_id)
            enriched_stages.append(
                {
                    **st.model_dump(mode="json"),
                    "description": sd.description if sd else "",
                    "requires_approval_gate": bool(sd.requires_approval) if sd else False,
                    "work_items": wi_by_stage.get(st.stage_id, []),
                    "approvals": apr_by_stage.get(st.stage_id, []),
                    "executions": exec_by_stage.get(st.stage_id, []),
                    "artifacts": art_by_stage.get(st.stage_id, []),
                }
            )

        bg_task = self._active_tasks.get(workflow_id)
        is_bg_running = bool(bg_task is not None and not bg_task.done())

        return {
            **status_payload,
            "project": proj.model_dump(mode="json") if proj else None,
            "definition": def_payload,
            "stages": enriched_stages,
            "work_items": [w.model_dump(mode="json") for w in work_items],
            "approvals": [a.model_dump(mode="json") for a in approvals],
            "executions": executions,
            "artifacts": artifacts,
            "final_delivery_report": delivery.model_dump(mode="json") if delivery else None,
            "is_task_active": is_bg_running,
            "permitted_actions": {
                **self._compute_permitted_actions(run),
                "retry_failed_stage": any(
                    st.get("status") == "failed" for st in enriched_stages
                )
                and not any(a.status == ApprovalStatus.REJECTED for a in approvals),
            },
        }

    @staticmethod
    def _compute_permitted_actions(run: WorkflowRun) -> dict[str, bool]:
        st = run.status
        return {
            "start": st in {WorkflowStatus.CREATED, WorkflowStatus.READY},
            "pause": st == WorkflowStatus.RUNNING,
            "resume": st
            in {
                WorkflowStatus.PAUSED,
                WorkflowStatus.RECOVERY_REQUIRED,
                WorkflowStatus.READY,
                WorkflowStatus.WAITING_FOR_APPROVAL,
            },
            "cancel": st
            not in {
                WorkflowStatus.COMPLETED,
                WorkflowStatus.FAILED,
                WorkflowStatus.CANCELLED,
            },
        }

    def get_stage_detail(self, workflow_id: str, stage_id: str) -> dict[str, Any]:
        """Return detailed metadata, artifacts, work items, approvals & transitions for a stage."""
        detail = self.get_workflow_detail(workflow_id)
        stage_obj = next((s for s in detail["stages"] if s["stage_id"] == stage_id), None)
        if stage_obj is None:
            raise WorkflowError(
                f"Stage '{stage_id}' not found on workflow '{workflow_id}'.",
                workflow_id=workflow_id,
                stage=stage_id,
                safe_detail="stage not found",
            )
        events = [
            self._serialize_event(ev)
            for ev in self.store.get_workflow_events(workflow_id)
            if ev.stage_id == stage_id
        ]
        return {
            **stage_obj,
            "events": events,
            "workflow_status": detail["status"],
        }

    def launch_workflow_background(
        self,
        workflow_id: str,
        *,
        action: str,
        actor_id: str = "user",
    ) -> dict[str, Any]:
        """Launch start or resume asynchronously so SSE emits live events during execution."""
        existing = self._active_tasks.get(workflow_id)
        if existing is not None and not existing.done():
            run = self.store.get_workflow_run(workflow_id)
            return {
                "workflow_id": workflow_id,
                "accepted": True,
                "already_running": True,
                "status": run.status.value if run else "running",
            }

        async def _runner() -> None:
            try:
                if action == "start":
                    await self.factory.start_workflow(workflow_id, actor_id=actor_id)
                else:
                    await self.factory.resume_workflow(workflow_id, actor_id=actor_id)
            except asyncio.CancelledError:
                logger.info("Background workflow task cancelled for %s", workflow_id)
            except Exception as exc:
                logger.warning("Background workflow %s (%s) halted: %s", workflow_id, action, exc)

        task = asyncio.create_task(_runner(), name=f"torq-studio-{action}-{workflow_id}")
        self._active_tasks[workflow_id] = task
        run = self.store.get_workflow_run(workflow_id)
        return {
            "workflow_id": workflow_id,
            "accepted": True,
            "action": action,
            "status": run.status.value if run else "running",
        }

    async def start_workflow(
        self, workflow_id: str, req: StudioWorkflowActionRequest
    ) -> dict[str, Any]:
        run = self.store.get_workflow_run(workflow_id)
        if run is None:
            raise WorkflowError(
                f"Workflow '{workflow_id}' not found.",
                workflow_id=workflow_id,
                safe_detail="workflow not found",
            )
        if not self._compute_permitted_actions(run)["start"]:
            raise WorkflowError(
                f"Workflow '{workflow_id}' cannot be started from state '{run.status.value}'.",
                workflow_id=workflow_id,
                safe_detail="invalid transition",
            )
        if req.wait:
            updated = await self.factory.start_workflow(workflow_id, actor_id=req.actor_id)
            return {
                "workflow": updated.model_dump(mode="json"),
                "detail": self.get_workflow_detail(workflow_id),
            }
        return self.launch_workflow_background(workflow_id, action="start", actor_id=req.actor_id)

    async def resume_workflow(
        self, workflow_id: str, req: StudioWorkflowActionRequest
    ) -> dict[str, Any]:
        run = self.store.get_workflow_run(workflow_id)
        if run is None:
            raise WorkflowError(
                f"Workflow '{workflow_id}' not found.",
                workflow_id=workflow_id,
                safe_detail="workflow not found",
            )
        if not self._compute_permitted_actions(run)["resume"]:
            raise WorkflowError(
                f"Workflow '{workflow_id}' cannot be resumed from state '{run.status.value}'.",
                workflow_id=workflow_id,
                safe_detail="invalid transition",
            )
        if req.wait:
            updated = await self.factory.resume_workflow(workflow_id, actor_id=req.actor_id)
            return {
                "workflow": updated.model_dump(mode="json"),
                "detail": self.get_workflow_detail(workflow_id),
            }
        return self.launch_workflow_background(workflow_id, action="resume", actor_id=req.actor_id)

    async def retry_stage(
        self,
        workflow_id: str,
        stage_id: str,
        req: StudioWorkflowActionRequest,
    ) -> dict[str, Any]:
        """Reset a failed stage cleanly and resume execution while preserving audit history."""
        run = self.store.get_workflow_run(workflow_id)
        if run is None:
            raise WorkflowError(
                f"Workflow '{workflow_id}' not found.",
                workflow_id=workflow_id,
                safe_detail="workflow not found",
            )
        if req.wait:
            updated = await self.factory.retry_failed_stage(
                workflow_id,
                stage_id,
                actor_id=req.actor_id,
                reason=req.reason,
                resume=True,
            )
            return {
                "workflow": updated.model_dump(mode="json"),
                "detail": self.get_workflow_detail(workflow_id),
            }
        self.orchestrator.retry_failed_stage(
            workflow_id,
            stage_id,
            actor_type="user",
            actor_id=req.actor_id,
            reason=req.reason,
        )
        return self.launch_workflow_background(workflow_id, action="resume", actor_id=req.actor_id)

    def pause_workflow(
        self, workflow_id: str, req: StudioWorkflowActionRequest
    ) -> dict[str, Any]:
        run = self.store.get_workflow_run(workflow_id)
        if run is None:
            raise WorkflowError(
                f"Workflow '{workflow_id}' not found.",
                workflow_id=workflow_id,
                safe_detail="workflow not found",
            )
        if not self._compute_permitted_actions(run)["pause"]:
            raise WorkflowError(
                f"Workflow '{workflow_id}' cannot be paused from state '{run.status.value}'.",
                workflow_id=workflow_id,
                safe_detail="invalid transition",
            )
        updated = self.factory.pause_workflow(
            workflow_id,
            actor_id=req.actor_id,
            reason=req.reason or "Paused via Workbench UI",
        )
        return {
            "workflow": updated.model_dump(mode="json"),
            "detail": self.get_workflow_detail(workflow_id),
        }

    def cancel_workflow(
        self, workflow_id: str, req: StudioWorkflowActionRequest
    ) -> dict[str, Any]:
        run = self.store.get_workflow_run(workflow_id)
        if run is None:
            raise WorkflowError(
                f"Workflow '{workflow_id}' not found.",
                workflow_id=workflow_id,
                safe_detail="workflow not found",
            )
        if not self._compute_permitted_actions(run)["cancel"]:
            raise WorkflowError(
                f"Workflow '{workflow_id}' cannot be cancelled from state '{run.status.value}'.",
                workflow_id=workflow_id,
                safe_detail="invalid transition",
            )
        task = self._active_tasks.pop(workflow_id, None)
        if task is not None and not task.done():
            task.cancel()
        updated = self.factory.cancel_workflow(
            workflow_id,
            actor_id=req.actor_id,
            reason=req.reason or "Cancelled via Workbench UI",
        )
        return {
            "workflow": updated.model_dump(mode="json"),
            "detail": self.get_workflow_detail(workflow_id),
        }

    def get_workflow_lineage(self, workflow_id: str) -> dict[str, Any]:
        run = self.store.get_workflow_run(workflow_id)
        if run is None:
            raise WorkflowError(
                f"Workflow '{workflow_id}' not found.",
                workflow_id=workflow_id,
                safe_detail="workflow not found",
            )
        return self.factory.get_lineage(workflow_id).model_dump(mode="json")

    def get_workflow_delivery(self, workflow_id: str) -> dict[str, Any]:
        run = self.store.get_workflow_run(workflow_id)
        if run is None:
            raise WorkflowError(
                f"Workflow '{workflow_id}' not found.",
                workflow_id=workflow_id,
                safe_detail="workflow not found",
            )
        report = self.factory.get_final_delivery_report(workflow_id)
        if report is None:
            return {"workflow_id": workflow_id, "available": False, "report": None}
        return {
            "workflow_id": workflow_id,
            "available": True,
            "report": report.model_dump(mode="json"),
        }

    def recover_workflows(self) -> dict[str, Any]:
        reports = self.factory.recover_interrupted_workflows()
        return {"recovered_count": len(reports), "reports": reports}

    # ── Agents ───────────────────────────────────────────────────────

    def _resolve_agent_routing_preview(self, defn: Any) -> tuple[str, str, list[str]]:
        configured = [p.value for p in self.settings.get_configured_providers()]
        first_order = self.settings.model_provider_order[0]
        default_prim = (
            first_order.value if isinstance(first_order, ProviderName) else str(first_order)
        )
        primary_prov = configured[0] if configured else default_prim
        eff_provider = defn.model_preferences.preferred_provider or primary_prov
        eff_model = defn.model_preferences.preferred_model or (
            self.settings.resolve_role_model(defn.agent_id)[1]
            if eff_provider == "groq"
            else (
                self.settings.gemini_model
                if eff_provider == "gemini"
                else self.settings.ollama_model
            )
        )
        return eff_provider, eff_model, configured

    def list_agents(self) -> dict[str, Any]:
        """Expose registered specialists with real telemetry (never secrets or prompts)."""
        defs = self.registry.list_definitions()
        recent_execs = self.store.list_agent_executions(limit=250, offset=0)
        execs_by_agent: dict[str, list[dict[str, Any]]] = {}
        for ex in recent_execs:
            execs_by_agent.setdefault(str(ex.get("agent_id") or ""), []).append(ex)

        non_terminal = self.store.list_non_terminal_runs()
        running_wi_agents: set[str] = set()
        for run in non_terminal:
            for wi in self.store.get_work_items(run.workflow_id):
                if wi.status == WorkItemStatus.RUNNING and wi.assigned_agent_id:
                    running_wi_agents.add(wi.assigned_agent_id)

        agents_out: list[dict[str, Any]] = []
        for d in defs:
            safe = d.to_safe_metadata()
            eff_provider, eff_model, configured = self._resolve_agent_routing_preview(d)
            hist = execs_by_agent.get(d.agent_id, [])
            running_hist = [h for h in hist if h.get("status") == "running"]
            is_active = bool(running_hist or d.agent_id in running_wi_agents)
            last_exec = hist[0] if hist else None
            agents_out.append(
                {
                    **safe,
                    "effective_provider": eff_provider,
                    "effective_model": eff_model,
                    "configured_providers": configured,
                    "current_state": (
                        "executing"
                        if is_active
                        else ("disabled" if not d.enabled else "idle")
                    ),
                    "total_recent_executions": len(hist),
                    "last_execution": last_exec,
                    "recent_executions": hist[:10],
                }
            )
        return {"agents": agents_out, "total": len(agents_out)}

    def get_agent_detail(self, agent_id: str) -> dict[str, Any]:
        """Return safe agent contract details, execution history & produced artifacts."""
        defn = self.registry.get_definition(agent_id)
        hist = self.store.list_agent_executions(agent_id=agent_id, limit=50, offset=0)
        artifacts, _ = self.store.list_artifacts_catalog(agent_id=agent_id, limit=50, offset=0)
        running_hist = [h for h in hist if h.get("status") == "running"]
        eff_provider, eff_model, configured = self._resolve_agent_routing_preview(defn)
        return {
            **defn.to_safe_metadata(),
            "effective_provider": eff_provider,
            "effective_model": eff_model,
            "configured_providers": configured,
            "current_state": (
                "executing"
                if running_hist
                else ("disabled" if not defn.enabled else "idle")
            ),
            "executions": hist,
            "produced_artifacts": artifacts,
        }

    def toggle_agent(self, agent_id: str, enabled: bool) -> dict[str, Any]:
        """Enable or disable a specialist cleanly through AgentRegistry."""
        updated = self.registry.set_enabled(agent_id, enabled)
        return {
            "agent_id": updated.agent_id,
            "enabled": updated.enabled,
            "agent": self.get_agent_detail(updated.agent_id),
        }

    # ── Approvals ────────────────────────────────────────────────────

    def _enrich_approval(self, apr: ApprovalRequest) -> dict[str, Any]:
        run = self.store.get_workflow_run(apr.workflow_id)
        proj = self.store.get_project(run.project_id) if run else None
        stages = self.store.get_stages(apr.workflow_id)
        stage_obj = next((s for s in stages if s.stage_id == apr.stage_id), None)

        artifact_payload: dict[str, Any] | None = None
        if apr.artifact_id is not None:
            env = self.artifact_store.get_artifact(
                apr.artifact_id,
                version=apr.artifact_version,
                verify_integrity=True,
            )
            if env is not None:
                parsed: Any = None
                with contextlib.suppress(Exception):
                    parsed = json.loads(env.content)
                cat_rows, _ = self.store.list_artifacts_catalog(query=env.artifact_id, limit=25)
                latest_ver = max(
                    [
                        int(r["latest_version"])
                        for r in cat_rows
                        if r["artifact_id"] == env.artifact_id
                    ],
                    default=env.version,
                )
                artifact_payload = {
                    "artifact_id": env.artifact_id,
                    "version": env.version,
                    "latest_version": latest_ver,
                    "is_latest": env.version == latest_ver,
                    "artifact_type": env.artifact_type,
                    "producer_agent_id": env.producer_agent_id,
                    "validation_status": env.validation_status,
                    "approval_status": env.approval_status,
                    "content_hash": env.content_hash,
                    "created_at": env.created_at.isoformat(),
                    "content": _safe_str(env.content[:100_000]),
                    "parsed_content": scrub_secrets(parsed) if parsed is not None else None,
                }

        return {
            **apr.model_dump(mode="json"),
            "project_id": proj.project_id if proj else None,
            "project_name": proj.name if proj else None,
            "workflow_status": run.status.value if run else None,
            "related_agent_id": stage_obj.assigned_agent_id if stage_obj else None,
            "artifact": artifact_payload,
        }

    def list_approvals(
        self,
        *,
        workflow_id: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        """List human approval requests optionally filtered by workflow or status."""
        rows = self.store.list_approvals(workflow_id=workflow_id)
        if status and status.strip():
            rows = [r for r in rows if r.status.value == status.strip()]
        rows_sorted = sorted(
            rows,
            key=lambda a: (
                0 if a.status == ApprovalStatus.PENDING else 1,
                -a.requested_at.timestamp(),
            ),
        )
        enriched = [self._enrich_approval(r) for r in rows_sorted[:100]]
        return {
            "approvals": enriched,
            "pending_count": sum(1 for r in rows if r.status == ApprovalStatus.PENDING),
            "total": len(rows),
        }

    def get_approval_detail(self, approval_id: str) -> dict[str, Any]:
        apr = self.store.get_approval(approval_id)
        if apr is None:
            raise ApprovalRequiredError(
                f"Approval '{approval_id}' was not found.",
                safe_detail="approval not found",
            )
        return self._enrich_approval(apr)

    def _guard_approval_preconditions(
        self, approval_id: str, req: StudioApprovalDecisionRequest
    ) -> ApprovalRequest:
        apr = self.store.get_approval(approval_id)
        if apr is None:
            raise ApprovalRequiredError(
                f"Approval '{approval_id}' was not found.",
                safe_detail="approval not found",
            )
        if apr.status != ApprovalStatus.PENDING:
            raise ApprovalRequiredError(
                f"Approval '{approval_id}' is already '{apr.status.value}' "
                "and cannot be decided again.",
                workflow_id=apr.workflow_id,
                gate_id=approval_id,
                safe_detail="approval not pending",
            )
        if req.expected_artifact_id is not None and apr.artifact_id != req.expected_artifact_id:
            raise ApprovalRequiredError(
                f"Approval '{approval_id}' targets artifact '{apr.artifact_id}', "
                f"not '{req.expected_artifact_id}'.",
                workflow_id=apr.workflow_id,
                gate_id=approval_id,
                safe_detail="artifact mismatch",
            )
        if (
            req.expected_artifact_version is not None
            and apr.artifact_version != req.expected_artifact_version
        ):
            raise ApprovalRequiredError(
                f"Stale artifact version v{req.expected_artifact_version}; "
                f"current pending gate is v{apr.artifact_version}.",
                workflow_id=apr.workflow_id,
                gate_id=approval_id,
                safe_detail="stale artifact version",
            )
        return apr

    def approve_gate(
        self, approval_id: str, req: StudioApprovalDecisionRequest
    ) -> dict[str, Any]:
        apr = self._guard_approval_preconditions(approval_id, req)
        resolved_apr, updated_run = self.factory.approve_stage(
            apr.workflow_id,
            approval_id=approval_id,
            actor_id=req.actor_id,
            feedback=req.feedback,
        )
        return {
            "approval": self._enrich_approval(resolved_apr),
            "workflow": updated_run.model_dump(mode="json"),
        }

    def reject_gate(
        self, approval_id: str, req: StudioApprovalDecisionRequest
    ) -> dict[str, Any]:
        apr = self._guard_approval_preconditions(approval_id, req)
        resolved_apr, updated_run = self.factory.reject_stage(
            apr.workflow_id,
            approval_id=approval_id,
            actor_id=req.actor_id,
            feedback=req.feedback,
        )
        return {
            "approval": self._enrich_approval(resolved_apr),
            "workflow": updated_run.model_dump(mode="json"),
        }

    def request_changes_gate(
        self, approval_id: str, req: StudioApprovalDecisionRequest
    ) -> dict[str, Any]:
        if not req.feedback or not req.feedback.strip():
            raise ApprovalRequiredError(
                "Written feedback is required when requesting changes.",
                gate_id=approval_id,
                safe_detail="feedback required",
            )
        apr = self._guard_approval_preconditions(approval_id, req)
        resolved_apr, updated_run = self.factory.request_stage_changes(
            apr.workflow_id,
            approval_id=approval_id,
            actor_id=req.actor_id,
            feedback=req.feedback.strip(),
        )
        return {
            "approval": self._enrich_approval(resolved_apr),
            "workflow": updated_run.model_dump(mode="json"),
        }

    # ── Artifacts ────────────────────────────────────────────────────

    def list_artifacts(
        self,
        *,
        project_id: str | None = None,
        workflow_id: str | None = None,
        stage_id: str | None = None,
        agent_id: str | None = None,
        artifact_type: str | None = None,
        approval_status: str | None = None,
        validation_status: str | None = None,
        query: str | None = None,
        latest_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """List immutable artifact metadata rows via FactoryStore."""
        items, total = self.store.list_artifacts_catalog(
            project_id=project_id,
            workflow_id=workflow_id,
            stage_id=stage_id,
            agent_id=agent_id,
            artifact_type=artifact_type,
            approval_status=approval_status,
            validation_status=validation_status,
            query=query,
            latest_only=latest_only,
            limit=limit,
            offset=offset,
        )
        return {"artifacts": items, "total": total, "limit": limit, "offset": offset}

    def get_artifact_detail(
        self, artifact_id: str, *, version: int | None = None
    ) -> dict[str, Any]:
        """Retrieve verified immutable artifact envelope, version history, and input lineage."""
        env = self.artifact_store.get_artifact(
            artifact_id,
            version=version,
            verify_integrity=True,
        )
        if env is None:
            raise WorkflowError(
                f"Artifact '{artifact_id}'"
                + (f" v{version}" if version is not None else "")
                + " was not found.",
                safe_detail="artifact not found",
            )
        cat_rows, _ = self.store.list_artifacts_catalog(query=artifact_id, limit=50)
        latest_ver = max(
            [int(r["latest_version"]) for r in cat_rows if r["artifact_id"] == artifact_id],
            default=env.version,
        )
        versions_history: list[dict[str, Any]] = []
        for v in range(1, latest_ver + 1):
            v_env = self.artifact_store.get_artifact(artifact_id, version=v, verify_integrity=False)
            if v_env is not None:
                versions_history.append(
                    {
                        "version": v_env.version,
                        "is_latest": v_env.version == latest_ver,
                        "approval_status": v_env.approval_status,
                        "validation_status": v_env.validation_status,
                        "content_hash": v_env.content_hash,
                        "created_at": v_env.created_at.isoformat(),
                    }
                )

        parsed: Any = None
        with contextlib.suppress(Exception):
            parsed = json.loads(env.content)

        input_refs: list[dict[str, Any]] = []
        with contextlib.suppress(Exception):
            lineage_report = self.factory.get_lineage(env.workflow_id)
            for node in lineage_report.artifacts:
                if node.artifact_id == env.artifact_id and node.version == env.version:
                    input_refs = [ref.model_dump(mode="json") for ref in node.input_artifact_refs]
                    break

        return {
            "artifact_id": env.artifact_id,
            "version": env.version,
            "latest_version": latest_ver,
            "is_latest": env.version == latest_ver,
            "project_id": env.project_id,
            "workflow_id": env.workflow_id,
            "stage_id": env.stage_id,
            "artifact_type": env.artifact_type,
            "producer_agent_id": env.producer_agent_id,
            "created_at": env.created_at.isoformat(),
            "content_format": env.content_format,
            "content_hash": env.content_hash,
            "validation_status": env.validation_status,
            "approval_status": env.approval_status,
            "supersedes_artifact_id": env.supersedes_artifact_id,
            "metadata": scrub_secrets(dict(env.metadata)),
            "content": _safe_str(env.content[:200_000]),
            "parsed_content": scrub_secrets(parsed) if parsed is not None else None,
            "version_history": versions_history,
            "input_artifacts": input_refs,
        }

    # ── Safe Workspace Explorer, Diffs & Execution Output ────────────

    def _resolve_project_and_reader(self, project_id: str | None) -> tuple[Project | None, Any]:
        proj = self.store.get_project(project_id) if project_id else None
        if project_id and proj is None:
            raise WorkflowError(
                f"Project '{project_id}' was not found.",
                safe_detail="project not found",
            )
        target_root = Path(proj.workspace_root) if proj is not None else self.workspace_root
        if not target_root.is_dir():
            raise WorkspaceSecurityError(
                f"Project workspace directory '{target_root}' does not exist.",
                path=str(target_root),
                safe_detail="workspace missing",
            )
        allow_self = self.allow_studio_repo_root or (
            proj is None and target_root == self.workspace_root
        )
        _, _, reader = build_workspace_reader(target_root, allow_studio_repo_root=allow_self)
        return proj, reader

    def get_workspace_tree(
        self,
        *,
        project_id: str | None = None,
        workflow_id: str | None = None,
        relative_path: str = ".",
        max_depth: int = 4,
    ) -> dict[str, Any]:
        """List authorized directories & files plus persisted changeset/ownership overlays."""
        _, reader = self._resolve_project_and_reader(project_id)
        dirs = reader.list_directories(relative_path, max_depth=max(1, min(max_depth, 6)))
        files = reader.list_files(
            relative_path, max_depth=max(1, min(max_depth, 6)), max_entries=300
        )

        modified_paths: set[str] = set()
        ownership_by_path: dict[str, dict[str, Any]] = {}
        if workflow_id:
            for cs_meta in self.store.list_artifacts_catalog(
                workflow_id=workflow_id, artifact_type="developer_changeset", limit=100
            )[0]:
                env = self.artifact_store.get_artifact(
                    cs_meta["artifact_id"], version=cs_meta["version"], verify_integrity=False
                )
                if env is None:
                    continue
                with contextlib.suppress(Exception):
                    raw_cs = json.loads(env.content)
                    if isinstance(raw_cs, dict):
                        cs_clean = {k: v for k, v in raw_cs.items() if k != "records"}
                        cs = CodeChangeSet.model_validate(cs_clean)
                        for chg in cs.changes:
                            modified_paths.add(chg.relative_path.replace("\\", "/"))
            for claim in self.store.list_workspace_claims(workflow_id=workflow_id, status="active"):
                for rp in claim.get("relative_paths", []):
                    ownership_by_path[str(rp).replace("\\", "/")] = {
                        "work_item_id": claim["work_item_id"],
                        "claim_mode": claim["claim_mode"],
                        "worker_id": claim["worker_id"],
                    }

        return {
            "workspace_root": str(reader.root),
            "directories": dirs,
            "files": files,
            "modified_paths": sorted(modified_paths),
            "ownership_by_path": ownership_by_path,
        }

    def read_workspace_file(
        self,
        *,
        relative_path: str,
        project_id: str | None = None,
        start_line: int | None = None,
        end_line: int | None = None,
    ) -> dict[str, Any]:
        """Bounded, PathGuard-enforced read-only source file viewer."""
        _, reader = self._resolve_project_and_reader(project_id)
        result = reader.read_file(
            relative_path,
            start_line=start_line,
            end_line=end_line,
            max_chars=48_000,
        )
        return {
            **result.model_dump(mode="json"),
            "read_only": True,
        }

    def get_workspace_diffs(self, *, workflow_id: str) -> dict[str, Any]:
        """Build actual persisted file diffs from developer_changeset artifacts."""
        run = self.store.get_workflow_run(workflow_id)
        if run is None:
            raise WorkflowError(
                f"Workflow '{workflow_id}' was not found.",
                workflow_id=workflow_id,
                safe_detail="workflow not found",
            )
        integrations = {
            str(r["execution_id"]): r
            for r in self.store.list_integration_records(workflow_id)
        }
        cs_rows, _ = self.store.list_artifacts_catalog(
            workflow_id=workflow_id,
            artifact_type="developer_changeset",
            limit=200,
        )

        diffs_out: list[dict[str, Any]] = []
        for row in reversed(cs_rows):
            env = self.artifact_store.get_artifact(
                row["artifact_id"], version=row["version"], verify_integrity=True
            )
            if env is None:
                continue
            raw_cs = json.loads(env.content)
            records_raw = raw_cs.get("records", []) if isinstance(raw_cs, dict) else []
            rec_by_path: dict[str, dict[str, Any]] = {
                str(rec.get("relative_path", "")).replace("\\", "/"): rec
                for rec in records_raw
                if isinstance(rec, dict)
            }
            cs_clean = {k: v for k, v in raw_cs.items() if k != "records"}
            cs = CodeChangeSet.model_validate(cs_clean)
            integ = integrations.get(cs.execution_id)
            for chg in cs.changes:
                rec = rec_by_path.get(chg.relative_path.replace("\\", "/"), {})
                diff_text = chg.unified_diff or str(rec.get("unified_diff") or "")
                if (
                    not diff_text
                    and chg.operation == FileOperation.CREATE
                    and chg.new_content is not None
                ):
                    diff_text = "".join(
                        difflib.unified_diff(
                            [],
                            chg.new_content.splitlines(keepends=True),
                            fromfile="/dev/null",
                            tofile=f"b/{chg.relative_path}",
                        )
                    )
                elif (
                    not diff_text
                    and chg.operation == FileOperation.UPDATE
                    and chg.new_content is not None
                ):
                    diff_text = "".join(
                        difflib.unified_diff(
                            [],
                            chg.new_content.splitlines(keepends=True),
                            fromfile=f"a/{chg.relative_path}",
                            tofile=f"b/{chg.relative_path}",
                        )
                    )
                diffs_out.append(
                    {
                        "changeset_id": cs.changeset_id,
                        "artifact_id": env.artifact_id,
                        "artifact_version": env.version,
                        "task_id": cs.task_id,
                        "work_item_id": cs.work_item_id,
                        "execution_id": cs.execution_id,
                        "validation_status": cs.validation_status,
                        "integration_status": integ["status"] if integ else None,
                        "relative_path": chg.relative_path,
                        "operation": chg.operation.value,
                        "previous_sha256": chg.expected_original_sha256,
                        "new_sha256": chg.content_sha256,
                        "reason": _safe_str(chg.reason),
                        "unified_diff": _safe_str(diff_text[:48_000]),
                        "new_content": _safe_str((chg.new_content or "")[:48_000]),
                    }
                )
        return {"workflow_id": workflow_id, "diffs": diffs_out, "total": len(diffs_out)}

    def get_execution_outputs(self, *, workflow_id: str) -> dict[str, Any]:
        """Return bounded, sanitized SandboxRunner command outputs & test/debug findings."""
        run = self.store.get_workflow_run(workflow_id)
        if run is None:
            raise WorkflowError(
                f"Workflow '{workflow_id}' was not found.",
                workflow_id=workflow_id,
                safe_detail="workflow not found",
            )

        commands: list[dict[str, Any]] = []
        tests: list[dict[str, Any]] = []
        problems: list[dict[str, Any]] = []

        for art in self.store.list_artifacts_catalog(
            workflow_id=workflow_id, latest_only=True, limit=200
        )[0]:
            atype = art["artifact_type"]
            env = self.artifact_store.get_artifact(
                art["artifact_id"], version=art["version"], verify_integrity=False
            )
            if env is None:
                continue
            if atype == "developer_execution_report":
                with contextlib.suppress(Exception):
                    rep = DeveloperExecutionReport.model_validate(json.loads(env.content))
                    for c in rep.commands_executed:
                        commands.append(
                            {
                                **c.model_dump(mode="json"),
                                "source": "developer_agent",
                                "work_item_id": rep.task_id,
                                "execution_id": rep.execution_id,
                            }
                        )
                    for e_msg in rep.failure_details:
                        problems.append(
                            {
                                "source": f"developer:{rep.task_id}",
                                "severity": "ERROR",
                                "message": _safe_str(e_msg),
                            }
                        )
            elif atype == "qa_test_execution_report":
                with contextlib.suppress(Exception):
                    qrep = QATestExecutionReport.model_validate(json.loads(env.content))
                    tests.append(qrep.model_dump(mode="json"))
                    for c_res in qrep.command_results:
                        commands.append(
                            {
                                **c_res.model_dump(mode="json"),
                                "source": "qa_test_engineer",
                                "work_item_id": "qa",
                                "execution_id": qrep.report_id,
                            }
                        )
                    for fail_msg in qrep.failures:
                        problems.append(
                            {
                                "source": f"qa:{qrep.test_plan_id}",
                                "severity": "ERROR",
                                "message": _safe_str(fail_msg),
                            }
                        )
            elif atype == "debugging_report":
                with contextlib.suppress(Exception):
                    drep = DebuggingReport.model_validate(json.loads(env.content))
                    for h in drep.root_cause_hypotheses:
                        problems.append(
                            {
                                "source": f"debugger:{h.category.value}",
                                "severity": "WARNING",
                                "message": _safe_str(
                                    f"[{h.verification_status.value}] {h.description}"
                                ),
                            }
                        )

        return {
            "workflow_id": workflow_id,
            "commands": commands,
            "qa_reports": tests,
            "problems": problems,
        }

    # ── Execution Monitor (Phase 8 Concurrency Telemetry) ────────────

    async def get_execution_monitor(self, *, workflow_id: str | None = None) -> dict[str, Any]:
        """Aggregate real worker instances, leases, heartbeats, claims, worktrees & conflicts."""
        workers = self.store.list_worker_instances()
        leases = self.store.list_execution_leases(workflow_id=workflow_id)
        heartbeats = self.store.list_worker_heartbeats(workflow_id=workflow_id, limit=100)
        claims = self.store.list_workspace_claims(workflow_id=workflow_id)
        worktrees = self.store.list_worktree_records(workflow_id=workflow_id)
        batches = self.store.list_parallel_batches(workflow_id=workflow_id)
        integrations = self.store.list_integration_records(workflow_id=workflow_id)
        conflicts = self.store.list_conflict_reports(workflow_id=workflow_id)
        reservations = self.store.list_resource_reservations(status=None)
        if workflow_id is not None:
            reservations = [r for r in reservations if r.get("workflow_id") == workflow_id]

        # Tasks status inventory across active or selected workflow
        target_runs = (
            [r for r in [self.store.get_workflow_run(workflow_id)] if r is not None]
            if workflow_id is not None
            else self.store.list_workflow_runs(limit=25)[0]
        )
        all_items = [wi for r in target_runs for wi in self.store.get_work_items(r.workflow_id)]
        running_items = [wi for wi in all_items if wi.status == WorkItemStatus.RUNNING]
        queued_items = [
            wi for wi in all_items if wi.status in {WorkItemStatus.PENDING, WorkItemStatus.READY}
        ]
        completed_items = [wi for wi in all_items if wi.status == WorkItemStatus.SUCCEEDED]
        failed_items = [wi for wi in all_items if wi.status == WorkItemStatus.FAILED]
        blocked_items = [wi for wi in all_items if wi.status == WorkItemStatus.BLOCKED]

        snapshot = self.factory.get_concurrency_snapshot(workflow_id=workflow_id)
        docker_health = await DockerHealthManager.get_instance().check_health()

        active_leases = [l_row for l_row in leases if l_row.get("status") == "active"]
        expired_leases = [l_row for l_row in leases if l_row.get("status") == "expired"]
        active_claims = [c for c in claims if c.get("status") == "active"]

        # Map auxiliary metadata for parallel task cards
        hb_by_lease: dict[str, dict[str, Any]] = {}
        for hb in heartbeats:
            lid = str(hb.get("lease_id"))
            if lid not in hb_by_lease:
                hb_by_lease[lid] = hb

        wt_by_wi: dict[str, dict[str, Any]] = {
            str(w.get("work_item_id")): w for w in worktrees if w.get("work_item_id")
        }
        claim_by_wi: dict[str, dict[str, Any]] = {
            str(c.get("work_item_id")): c for c in claims if c.get("work_item_id")
        }
        integ_by_wi: dict[str, dict[str, Any]] = {
            str(i.get("work_item_id")): i for i in integrations if i.get("work_item_id")
        }
        lease_by_wi: dict[str, dict[str, Any]] = {
            str(l_row.get("work_item_id")): l_row for l_row in leases
        }

        task_cards: list[dict[str, Any]] = []
        now = datetime.now(UTC)
        for wi in running_items + queued_items[:20]:
            l_row_opt = lease_by_wi.get(wi.work_item_id)
            hb_rec: dict[str, Any] | None = (
                hb_by_lease.get(str(l_row_opt["lease_id"])) if l_row_opt else None
            )
            wt = wt_by_wi.get(wi.work_item_id)
            clm = claim_by_wi.get(wi.work_item_id)
            integ = integ_by_wi.get(wi.work_item_id)
            elapsed_s: float | None = None
            if wi.status == WorkItemStatus.RUNNING:
                raw_start = (
                    datetime.fromisoformat(str(l_row_opt["acquired_at"]))
                    if l_row_opt and l_row_opt.get("acquired_at")
                    else wi.created_at
                )
                start_dt = (
                    raw_start
                    if raw_start.tzinfo is not None
                    else raw_start.replace(tzinfo=UTC)
                )
                elapsed_s = max(0.0, round((now - start_dt).total_seconds(), 2))
            task_cards.append(
                {
                    "work_item_id": wi.work_item_id,
                    "title": wi.title,
                    "agent_id": wi.assigned_agent_id,
                    "workflow_id": wi.workflow_id,
                    "stage_id": wi.stage_id,
                    "status": wi.status.value,
                    "worker_id": l_row_opt.get("worker_id") if l_row_opt else None,
                    "execution_id": l_row_opt.get("execution_id") if l_row_opt else wi.execution_id,
                    "lease_id": l_row_opt.get("lease_id") if l_row_opt else None,
                    "lease_status": l_row_opt.get("status") if l_row_opt else None,
                    "lease_generation": l_row_opt.get("lease_generation") if l_row_opt else None,
                    "worktree_id": wt.get("worktree_id") if wt else None,
                    "worktree_status": wt.get("status") if wt else None,
                    "claim_paths": clm.get("relative_paths", []) if clm else [],
                    "claim_status": clm.get("status") if clm else None,
                    "latest_heartbeat_at": (
                        hb_rec.get("recorded_at")
                        if hb_rec
                        else (l_row_opt.get("last_heartbeat_at") if l_row_opt else None)
                    ),
                    "integration_status": integ.get("status") if integ else None,
                    "elapsed_seconds": elapsed_s,
                }
            )

        metrics = snapshot.get("metrics") if isinstance(snapshot, dict) else None
        peak_devs = (
            int(metrics.get("peak_concurrent_developers", 0))
            if isinstance(metrics, dict)
            else 0
        )
        cfg_devs = (
            self.settings.max_concurrent_developers
            if self.settings.concurrency_enabled
            else 1
        )
        active_sandbox_res = [
            r
            for r in reservations
            if r.get("status") == "active" and r.get("resource_type") == "sandbox"
        ]

        return {
            "workflow_id": workflow_id,
            "policy": {
                "concurrency_enabled": self.settings.concurrency_enabled,
                "configured_max_developers": cfg_devs,
                "configured_max_agents": self.settings.max_concurrent_agents,
                "configured_max_per_workflow": self.settings.max_concurrent_per_workflow,
                "configured_max_per_project": self.settings.max_concurrent_per_project,
                "configured_max_model_requests": self.settings.max_concurrent_model_requests,
                "configured_max_sandboxes": self.settings.max_concurrent_sandboxes,
            },
            "utilization": {
                "active_workers": sum(1 for w in workers if w.get("status") == "running"),
                "active_developers": len(active_leases),
                "peak_concurrent_developers": peak_devs,
                "available_developer_slots": max(0, cfg_devs - len(active_leases)),
                "active_sandboxes": len(active_sandbox_res),
                "docker_available": bool(docker_health.get("available")),
                "sequential_fallback_active": not self.settings.concurrency_enabled
                or bool(snapshot.get("fallback_reasons")),
                "fallback_reasons": snapshot.get("fallback_reasons", []),
            },
            "counts": {
                "registered_agents": len(self.registry.list_definitions()),
                "queued_tasks": len(queued_items),
                "executing_tasks": len(running_items),
                "completed_tasks": len(completed_items),
                "failed_tasks": len(failed_items),
                "blocked_tasks": len(blocked_items),
                "active_leases": len(active_leases),
                "expired_leases": len(expired_leases),
                "active_claims": len(active_claims),
                "worktrees": len(worktrees),
                "parallel_batches": len(batches),
                "conflicts": len(conflicts),
            },
            "snapshot": snapshot,
            "task_cards": task_cards,
            "workers": workers,
            "leases": leases,
            "heartbeats": heartbeats[:50],
            "claims": claims,
            "worktrees": worktrees,
            "batches": batches,
            "integrations": integrations,
            "conflicts": conflicts,
            "reservations": reservations,
        }

    # ── Timeline & SSE Streaming ─────────────────────────────────────

    def list_events(
        self,
        *,
        workflow_id: str | None = None,
        project_id: str | None = None,
        event_type: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return bounded chronological/newest redacted workflow events."""
        rows = self.store.list_recent_events(
            workflow_id=workflow_id,
            project_id=project_id,
            event_type=event_type,
            limit=limit,
            offset=offset,
        )
        return {
            "events": [self._serialize_event(ev) for ev in rows],
            "count": len(rows),
            "limit": limit,
            "offset": offset,
        }

    async def stream_events(
        self,
        *,
        workflow_id: str | None = None,
        since_event_id: str | None = None,
    ) -> AsyncGenerator[str, None]:
        """Yield SSE frames for live workflow events with safe reconnect catch-up & heartbeats."""
        if workflow_id is not None:
            validate_safe_identifier(workflow_id, "workflow_id")

        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)
        entry = (workflow_id, queue)
        self._stream_subscribers.append(entry)
        try:
            # Catch up recent persisted events unseen since since_event_id
            recent = list(
                reversed(
                    self.store.list_recent_events(
                        workflow_id=workflow_id,
                        limit=50,
                        offset=0,
                    )
                )
            )
            emit_flag = since_event_id is None
            for ev in recent:
                if emit_flag:
                    payload = self._serialize_event(ev)
                    frame = json.dumps(payload)
                    yield f"id: {payload['event_id']}\nevent: message\ndata: {frame}\n\n"
                elif ev.event_id == since_event_id:
                    emit_flag = True

            while True:
                try:
                    ev_payload = await asyncio.wait_for(queue.get(), timeout=15.0)
                    frame = json.dumps(ev_payload)
                    yield f"id: {ev_payload['event_id']}\nevent: message\ndata: {frame}\n\n"
                except TimeoutError:
                    yield f"event: heartbeat\ndata: {json.dumps({'ts': _utc_iso()})}\n\n"
        except asyncio.CancelledError:
            return
        finally:
            if entry in self._stream_subscribers:
                self._stream_subscribers.remove(entry)

    # ── Safe Configuration Display ───────────────────────────────────

    def _resolve_gateway(self) -> ModelGateway:
        for defn in self.registry.list_definitions():
            agent = self.registry.get_agent(defn.agent_id)
            gw = getattr(getattr(agent, "executor", None), "_gateway", None)
            if isinstance(gw, ModelGateway):
                return gw
        return ModelGateway(self.settings)

    def _build_provider_matrix(self) -> list[dict[str, Any]]:
        order = [
            p.value if isinstance(p, ProviderName) else str(p)
            for p in self.settings.model_provider_order
        ]
        configured_list = [p.value for p in self.settings.get_configured_providers()]
        primary = configured_list[0] if configured_list else (order[0] if order else "groq")
        ollama_reachable = OllamaRuntimeManager.get_instance().is_server_reachable_sync()
        rows: list[dict[str, Any]] = []
        for idx, pname in enumerate(order):
            penum = ProviderName(pname)
            is_cfg = self.settings.is_provider_configured(penum)
            if pname == "groq":
                model = self.settings.groq_model
                qwen_cfg = bool(self.settings.groq_qwen_api_key)
                cred_summary = (
                    "GROQ_API_KEY configured"
                    + (" + GROQ_QWEN_API_KEY configured" if qwen_cfg else "")
                    if is_cfg
                    else "GROQ_API_KEY not configured"
                )
            elif pname == "gemini":
                model = self.settings.gemini_model
                cred_summary = "GEMINI_API_KEY configured" if is_cfg else "GEMINI_API_KEY not configured"
            else:
                model = self.settings.ollama_model
                cred_summary = (
                    f"Local endpoint reachable ({self.settings.ollama_base_url})"
                    if ollama_reachable
                    else f"Local endpoint offline ({self.settings.ollama_base_url})"
                )
            rows.append({
                "provider": pname,
                "priority_rank": idx + 1,
                "is_primary": pname == primary,
                "configured": is_cfg,
                "active_model": model,
                "timeout_seconds": self.settings.get_provider_timeout(pname),
                "credential_status": cred_summary,
                "cloud": pname != "ollama",
                "cloud_consent_enabled": (
                    bool(self.settings.allow_cloud_inference) if pname != "ollama" else True
                ),
            })
        return rows

    async def get_safe_settings(self) -> dict[str, Any]:
        """Return safe non-secret TORQ STUDIO runtime settings + provider matrix + Docker."""
        safe = self.settings.get_safe_studio_display()
        docker_health = await DockerHealthManager.get_instance().check_health()
        providers = self._build_provider_matrix()
        return {
            "studio_version": __version__,
            "workspace_root": str(self.workspace_root),
            "settings": scrub_secrets(safe),
            "providers": providers,
            "docker": docker_health,
            "allow_studio_repo_root": self.allow_studio_repo_root,
        }

    async def test_provider(
        self,
        provider_name: str,
        *,
        model: str | None = None,
        live: bool = True,
    ) -> dict[str, Any]:
        """Verify provider configuration, model discovery, and optional tiny live smoke probe."""
        cleaned = provider_name.strip().lower()
        try:
            penum = ProviderName(cleaned)
        except ValueError as exc:
            raise WorkflowError(
                f"Unknown provider '{provider_name}'. Expected groq, gemini, or ollama.",
                safe_detail="invalid provider",
            ) from exc

        gateway = self._resolve_gateway()
        provider = gateway.get_provider(penum)
        if provider is None:
            return {
                "provider": cleaned,
                "configured": False,
                "status": "unavailable",
                "message": f"Provider '{cleaned}' is not initialized in ModelGateway.",
            }

        configured = (
            provider.is_configured_for_model(model)
            if (penum == ProviderName.GROQ and model and hasattr(provider, "is_configured_for_model"))
            else provider.is_configured()
        )
        discovery: dict[str, Any] | None = None
        if penum == ProviderName.GROQ and configured:
            discovery = await ModelRegistry.discover_groq_models(self.settings)

        probe_state = "not_configured"
        probe_detail = "Credentials missing"
        if penum == ProviderName.GROQ and hasattr(provider, "probe_status"):
            probe_state, probe_detail = await provider.probe_status(model, force=True)
        elif hasattr(provider, "probe_status"):
            probe_state, probe_detail = await provider.probe_status(force=True)
        else:
            health = await provider.health_check()
            probe_state = health.value
            probe_detail = f"health={health.value}"

        result: dict[str, Any] = {
            "provider": cleaned,
            "model": model or provider.model_id,
            "configured": configured,
            "metadata_status": probe_state,
            "metadata_detail": str(scrub_secrets(probe_detail)),
            "discovery": discovery,
            "live_tested": False,
            "ok": configured and probe_state == "reachable",
        }
        if not live or not configured:
            return result

        if penum != ProviderName.OLLAMA and not self.settings.allow_cloud_inference:
            result["live_skipped_reason"] = "ALLOW_CLOUD_INFERENCE=false"
            return result

        req = InferenceRequest(
            messages=[
                ConversationMessage(
                    role=MessageRole.USER,
                    content='Respond with exact JSON: {"ok": true}',
                )
            ],
            provider=cleaned,
            model=model or provider.model_id,
            max_tokens=32,
            temperature=0.0,
            timeout_seconds=min(float(self.settings.get_provider_timeout(cleaned)), 30.0),
            response_format_json=cleaned != "ollama",
            strict_provider=True,
            allow_cloud_inference=self.settings.allow_cloud_inference,
            allow_cloud_code_context=self.settings.allow_cloud_code_context,
        )
        try:
            resp = await gateway.complete(req)
            result.update({
                "live_tested": True,
                "ok": True,
                "actual_provider": resp.provider,
                "actual_model": resp.model,
                "latency_ms": round(resp.latency_ms or 0.0, 2),
                "tokens": resp.usage.model_dump(mode="json") if resp.usage else None,
                "rate_limit": resp.rate_limit,
                "http_status": (resp.rate_limit or {}).get("http_status", 200),
            })
        except Exception as exc:
            result.update({
                "live_tested": True,
                "ok": False,
                "error": str(scrub_secrets(str(exc))),
                "http_status": getattr(exc, "http_status", None),
                "rate_limit": getattr(exc, "rate_limit", None),
            })
        return result

    async def update_provider_settings(
        self, req: StudioProviderSettingsRequest
    ) -> dict[str, Any]:
        """Update non-secret runtime provider order, active models, and timeout limits cleanly."""
        if req.model_provider_order is not None:
            parsed_order: list[ProviderName] = []
            for p_str in req.model_provider_order:
                try:
                    pe = ProviderName(p_str.strip().lower())
                except ValueError as exc:
                    raise WorkflowError(
                        f"Unsupported provider '{p_str}'.",
                        safe_detail="invalid provider",
                    ) from exc
                if pe not in parsed_order:
                    parsed_order.append(pe)
            if not parsed_order:
                raise WorkflowError("Provider order must not be empty.", safe_detail="empty order")
            self.settings.model_provider_order = parsed_order

        if req.groq_model is not None:
            self.settings.groq_model = req.groq_model.strip()
        if req.gemini_model is not None:
            self.settings.gemini_model = req.gemini_model.strip()
        if req.ollama_model is not None:
            self.settings.ollama_model = req.ollama_model.strip()
        if req.groq_request_timeout_seconds is not None:
            self.settings.groq_request_timeout_seconds = req.groq_request_timeout_seconds
        if req.gemini_request_timeout_seconds is not None:
            self.settings.gemini_request_timeout_seconds = req.gemini_request_timeout_seconds
        if req.ollama_request_timeout_seconds is not None:
            self.settings.ollama_request_timeout_seconds = req.ollama_request_timeout_seconds
        if req.role_model_overrides is not None:
            self.settings.role_model_overrides = {
                str(k).strip(): str(v).strip()
                for k, v in req.role_model_overrides.items()
                if str(k).strip() and str(v).strip()
            }

        # Synchronize live gateway & provider adapters with updated non-secret settings
        self._resolve_gateway().sync_settings(self.settings)
        return await self.get_safe_settings()


__all__ = ["StudioWorkbenchService"]
