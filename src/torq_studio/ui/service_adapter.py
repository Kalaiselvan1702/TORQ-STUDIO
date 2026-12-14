"""Service adapter connecting TORQ STUDIO Workbench API to real factory services."""

from __future__ import annotations

import asyncio
import contextlib
import difflib
import json
import logging
import os
import shutil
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
from torq_code.workspace import (
    is_excluded_dir,
    is_secret_path,
    is_symlink_or_junction,
    validate_safe_identifier,
)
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
    ConcurrencyError,
    WorkflowError,
    WorkspaceSecurityError,
)
from torq_studio.observability import ExecutionMonitorService
from torq_studio.runtime.executor import count_provider_retry_metrics, merge_attempt_history
from torq_studio.orchestration.models import (
    ApprovalStatus,
    ProjectStatus,
    WorkflowStatus,
    WorkItemStatus,
)
from torq_studio.ui.schemas import StudioProjectLifecycleRequest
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
        StudioProjectDeleteRequest,
        StudioProjectLifecycleRequest,
        StudioProjectUpdateRequest,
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
        self.monitor_service = ExecutionMonitorService(
            store=self.store,
            artifact_store=self.artifact_store,
            registry=self.registry,
            settings=self.settings,
            get_scope_sets_fn=self._get_workspace_project_sets,
            get_concurrency_snapshot_fn=self.factory.get_concurrency_snapshot,
        )
        self._active_tasks: dict[str, asyncio.Task[Any]] = {}
        self._stream_subscribers: list[tuple[str | None, str | None, asyncio.Queue[dict[str, Any]]]] = []
        self._event_listener = self._on_workflow_event
        self.orchestrator.event_bus.add_listener(self._event_listener)

    def shutdown(self) -> None:
        """Detach event listeners and cancel background workflow execution tasks."""
        self.orchestrator.event_bus.remove_listener(self._event_listener)
        for task in list(self._active_tasks.values()):
            if not task.done():
                task.cancel()
        self._active_tasks.clear()

    @staticmethod
    def _normalize_ws_key(path: str | Path | None) -> str:
        if path is None:
            return ""
        raw = str(path).strip()
        if not raw:
            return ""
        try:
            resolved = str(Path(raw).expanduser().resolve())
        except Exception:
            resolved = raw
        return os.path.normcase(resolved.rstrip("/\\") or resolved)

    @staticmethod
    def _validate_scope(scope: str | None) -> str:
        cleaned = (scope or "all").strip().lower()
        if cleaned not in {"active", "historical", "all"}:
            raise ValueError(f"Invalid workspace scope '{scope}'. Expected 'active', 'historical', or 'all'.")
        return cleaned

    def get_active_workspace_context(self) -> dict[str, Any]:
        """Return authoritative active workspace metadata."""
        resolved = self.workspace_root.resolve()
        return {
            "workspace_root": str(resolved),
            "workspace_name": resolved.name or str(resolved),
            "is_git_repo": (resolved / ".git").exists(),
        }

    def set_active_workspace(self, workspace_root: str | Path) -> dict[str, Any]:
        """Validate and atomically update the active workspace root for Workbench scoping."""
        raw = str(workspace_root).strip()
        if not raw:
            raise WorkspaceSecurityError("Workspace directory path is required.", safe_detail="empty workspace")
        target = Path(raw).expanduser().resolve()
        if not target.exists() or not target.is_dir():
            raise WorkspaceSecurityError(
                f"Workspace directory '{raw}' does not exist or is inaccessible.",
                path=str(target),
                safe_detail="workspace missing",
            )
        if target == target.parent:
            raise WorkspaceSecurityError(
                "Cannot open filesystem root as a TORQ STUDIO workspace.",
                path=str(target),
                safe_detail="forbidden workspace root",
            )
        if is_secret_path(target) or is_symlink_or_junction(target):
            raise WorkspaceSecurityError(
                f"Workspace target '{raw}' violates PathGuard security policy.",
                path=str(target),
                safe_detail="workspace security blocked",
            )
        self.workspace_root = target
        return self.get_active_workspace_context()

    def _get_workspace_project_sets(
        self, *, scope: str = "all", workspace_root: str | None = None
    ) -> tuple[str, str, list[Project], set[str], int, int]:
        """Partition stored projects by authorized workspace ownership."""
        clean_scope = self._validate_scope(scope)
        active_key = self._normalize_ws_key(self.workspace_root)
        target_key = self._normalize_ws_key(workspace_root) if workspace_root else active_key
        all_projects, _ = self.store.list_projects(limit=200, offset=0)
        active_count = sum(1 for p in all_projects if self._normalize_ws_key(p.workspace_root) == active_key)
        historical_count = len(all_projects) - active_count

        if clean_scope == "active" or workspace_root:
            matched = [p for p in all_projects if self._normalize_ws_key(p.workspace_root) == target_key]
        elif clean_scope == "historical":
            matched = [p for p in all_projects if self._normalize_ws_key(p.workspace_root) != active_key]
        else:
            matched = all_projects
        return clean_scope, target_key, matched, {p.project_id for p in matched}, active_count, historical_count

    def _on_workflow_event(self, event: WorkflowEvent, message: str) -> None:
        payload = self._serialize_event(event, message=message)
        ev_ws_key: str | None = None
        if event.project_id:
            proj = self.store.get_project(event.project_id)
            if proj is not None:
                ev_ws_key = self._normalize_ws_key(proj.workspace_root)
        for filter_wf_id, filter_ws_key, queue in list(self._stream_subscribers):
            if filter_wf_id is not None and event.workflow_id != filter_wf_id:
                continue
            if filter_ws_key is not None and ev_ws_key != filter_ws_key:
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

    async def get_overview(
        self,
        *,
        scope: str = "all",
        workspace_root: str | None = None,
    ) -> dict[str, Any]:
        """Aggregate factory overview metrics, recents, and capacity scoped by workspace."""
        clean_scope, target_key, scoped_projects, scoped_proj_ids, active_ws_proj_cnt, hist_proj_cnt = (
            self._get_workspace_project_sets(scope=scope, workspace_root=workspace_root)
        )
        active_key = self._normalize_ws_key(self.workspace_root)
        all_runs, _ = self.store.list_workflow_runs(limit=200, offset=0)
        if clean_scope != "all" or workspace_root:
            runs = [r for r in all_runs if r.project_id in scoped_proj_ids]
        else:
            runs = all_runs
        projects_total = len(scoped_projects)
        runs_total = len(runs)
        scoped_wf_ids = {r.workflow_id for r in runs}

        all_pending = self.factory.list_pending_approvals()
        if clean_scope != "all" or workspace_root:
            pending_approvals = [a for a in all_pending if a.workflow_id in scoped_wf_ids]
            recent_events = [
                ev
                for ev in self.store.list_recent_events(limit=150, offset=0)
                if (ev.project_id in scoped_proj_ids) or (ev.workflow_id in scoped_wf_ids)
            ][:25]
        else:
            pending_approvals = all_pending
            recent_events = self.store.list_recent_events(limit=25, offset=0)

        agent_defs = self.registry.list_definitions()
        executions = self.store.list_agent_executions(limit=150, offset=0)
        if clean_scope != "all" or workspace_root:
            executions = [ex for ex in executions if ex.get("workflow_id") in scoped_wf_ids]

        all_leases = self.store.list_execution_leases(status="active")
        active_leases = (
            [l_row for l_row in all_leases if l_row.get("workflow_id") in scoped_wf_ids]
            if (clean_scope != "all" or workspace_root)
            else all_leases
        )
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
            w_items = self.store.get_work_items(run.workflow_id)
            w_stages = self.store.get_stages(run.workflow_id)
            classified_wi = ExecutionMonitorService.classify_work_items(w_items, w_stages)
            executing_count += len(classified_wi["executing"])
            queued_count += len(classified_wi["queued_ready"])
            for wi in classified_wi["executing"]:
                work_items_active.append(wi.model_dump(mode="json"))

        docker_health = await DockerHealthManager.get_instance().check_health()
        providers = await self._build_provider_matrix_async()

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

        proj_map = {p.project_id: p for p in scoped_projects}
        active_proj_list = [p for p in scoped_projects if p.status == ProjectStatus.ACTIVE]
        recent_projects: list[dict[str, Any]] = []
        for p in active_proj_list[:8]:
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
                    "belongs_to_active_workspace": (
                        self._normalize_ws_key(p.workspace_root) == active_key
                    ),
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
            proj = proj_map.get(r.project_id) or self.store.get_project(r.project_id)
            stages = self.store.get_stages(r.workflow_id)
            cur_stage = next((s for s in stages if s.stage_id == r.current_stage_id), None)
            active_agent = cur_stage.assigned_agent_id if cur_stage else None
            recent_workflows.append(
                {
                    "workflow_id": r.workflow_id,
                    "workflow_definition_id": r.workflow_definition_id,
                    "project_id": r.project_id,
                    "project_name": proj.name if proj else r.project_id,
                    "workspace_root": proj.workspace_root if proj else "",
                    "belongs_to_active_workspace": (
                        bool(proj and self._normalize_ws_key(proj.workspace_root) == active_key)
                    ),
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
        if (clean_scope != "all" or workspace_root) and not active_leases:
            observed_devs = 0
        cfg_devs = (
            self.settings.max_concurrent_developers
            if self.settings.concurrency_enabled
            else 1
        )
        available_slots = max(0, self.settings.max_concurrent_agents - len(active_leases))

        return {
            "version": __version__,
            "scope": clean_scope,
            "active_workspace": self.get_active_workspace_context(),
            "historical_metrics": {
                "other_workspace_projects": hist_proj_cnt,
                "active_workspace_projects": active_ws_proj_cnt,
                "total_stored_runs": len(all_runs),
            },
            "metrics": {
                "active_projects": sum(1 for p in scoped_projects if p.status == ProjectStatus.ACTIVE),
                "archived_projects": sum(1 for p in scoped_projects if p.status == ProjectStatus.ARCHIVED),
                "total_projects": sum(1 for p in scoped_projects if p.status == ProjectStatus.ACTIVE),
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
            "providers": providers,
        }

    # ── Global Search ────────────────────────────────────────────────

    def search_factory(
        self,
        query: str,
        *,
        limit: int = 20,
        scope: str = "all",
        workspace_root: str | None = None,
    ) -> dict[str, Any]:
        """Bounded service-layer search scoped optionally by active/historical workspace."""
        clean_scope, _, scoped_projects, scoped_proj_ids, _, _ = self._get_workspace_project_sets(
            scope=scope, workspace_root=workspace_root
        )
        q = query.strip().lower()
        safe_limit = max(1, min(limit, 50))
        if not q:
            return {
                "query": "",
                "scope": clean_scope,
                "projects": [],
                "workflows": [],
                "agents": [],
                "artifacts": [],
                "approvals": [],
                "tasks": [],
            }

        restrict_ws = clean_scope != "all" or bool(workspace_root)
        projects, _ = self.store.list_projects(query=q, limit=200)
        if restrict_ws:
            projects = [p for p in projects if p.project_id in scoped_proj_ids]
        projects = projects[:safe_limit]

        workflows, _ = self.store.list_workflow_runs(query=q, limit=200)
        if restrict_ws:
            workflows = [w for w in workflows if w.project_id in scoped_proj_ids]
        workflows = workflows[:safe_limit]

        artifacts, _ = self.store.list_artifacts_catalog(query=q, limit=200)
        if restrict_ws:
            artifacts = [a for a in artifacts if a.get("project_id") in scoped_proj_ids]
        artifacts = artifacts[:safe_limit]

        agents = [
            d.to_safe_metadata()
            for d in self.registry.list_definitions()
            if q in d.agent_id.lower() or q in d.name.lower() or q in d.role.lower()
        ][:safe_limit]

        all_runs_for_scope, _ = self.store.list_workflow_runs(limit=200)
        scoped_wf_ids = {r.workflow_id for r in all_runs_for_scope if r.project_id in scoped_proj_ids}

        approvals = [
            a.model_dump(mode="json")
            for a in self.store.list_approvals()
            if (not restrict_ws or a.workflow_id in scoped_wf_ids)
            and (
                q in a.approval_id.lower()
                or q in a.stage_id.lower()
                or q in a.workflow_id.lower()
                or (a.artifact_id and q in a.artifact_id.lower())
            )
        ][:safe_limit]

        recent_runs = [
            r for r in all_runs_for_scope if (not restrict_ws or r.project_id in scoped_proj_ids)
        ][:25]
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
            "scope": clean_scope,
            "active_workspace_root": str(self.workspace_root),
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
        active_key = self._normalize_ws_key(self.workspace_root)

        def _add(label: str, p: Path, kind: str) -> None:
            try:
                resolved = p.resolve()
            except Exception:
                return
            key = self._normalize_ws_key(resolved)
            if key in seen or not resolved.is_dir() or is_symlink_or_junction(resolved):
                return
            seen.add(key)
            candidates.append(
                {
                    "label": label,
                    "name": resolved.name or str(resolved),
                    "path": str(resolved),
                    "kind": kind,
                    "is_active": key == active_key,
                    "is_git_repo": (resolved / ".git").exists(),
                }
            )

        _add("Active Workspace", self.workspace_root, "active")
        repo_root = Path(__file__).resolve().parents[3]
        for sample_name in ("SampleTest1", "SampleTest2"):
            cand = repo_root / sample_name
            if cand.is_dir():
                _add(f"Fixture: {sample_name}", cand, "fixture")

        for proj in self.store.list_projects(limit=50)[0]:
            _add(f"Workspace: {Path(proj.workspace_root).name}", Path(proj.workspace_root), "project")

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
            "active_workspace_name": self.workspace_root.name or str(self.workspace_root),
            "candidates": candidates,
        }

    def list_projects(
        self,
        *,
        query: str | None = None,
        scope: str = "all",
        status: str | None = None,
        workspace_root: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """List Studio projects separated cleanly by active vs historical workspace ownership."""
        clean_scope, target_key, _, _, _, hist_proj_cnt = (
            self._get_workspace_project_sets(scope=scope, workspace_root=workspace_root)
        )
        active_key = self._normalize_ws_key(self.workspace_root)
        all_matched, _ = self.store.list_projects(query=query, limit=200, offset=0)

        active_ws_active_cnt = sum(
            1
            for p in self.store.list_projects(limit=200, offset=0)[0]
            if self._normalize_ws_key(p.workspace_root) == active_key
            and p.status == ProjectStatus.ACTIVE
        )
        archived_ws_cnt = sum(
            1
            for p in self.store.list_projects(limit=200, offset=0)[0]
            if self._normalize_ws_key(p.workspace_root) == active_key
            and p.status == ProjectStatus.ARCHIVED
        )

        if clean_scope == "active" or workspace_root:
            filtered = [p for p in all_matched if self._normalize_ws_key(p.workspace_root) == target_key]
        elif clean_scope == "historical":
            filtered = [p for p in all_matched if self._normalize_ws_key(p.workspace_root) != active_key]
        else:
            filtered = all_matched

        if status is not None and status.strip().lower() in {"active", "archived"}:
            st_val = status.strip().lower()
            filtered = [p for p in filtered if p.status.value == st_val]

        total = len(filtered)
        page_items = filtered[offset : offset + max(1, min(limit, 200))]
        items: list[dict[str, Any]] = []
        for p in page_items:
            runs, wf_total = self.store.list_workflow_runs(project_id=p.project_id, limit=10)
            latest = runs[0] if runs else None
            delivery = (
                self.factory.get_final_delivery_report(latest.workflow_id)
                if latest is not None
                else None
            )
            last_activity = (
                (latest.completed_at or latest.paused_at or latest.started_at or latest.created_at)
                if latest is not None
                else p.updated_at
            )
            items.append(
                {
                    **p.model_dump(mode="json"),
                    "belongs_to_active_workspace": (
                        self._normalize_ws_key(p.workspace_root) == active_key
                    ),
                    "workflow_count": wf_total,
                    "last_activity_at": last_activity.isoformat(),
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
        return {
            "scope": clean_scope,
            "active_workspace_root": str(self.workspace_root),
            "active_workspace_name": self.workspace_root.name or str(self.workspace_root),
            "active_workspace_project_count": active_ws_active_cnt,
            "archived_project_count": archived_ws_cnt,
            "historical_project_count": hist_proj_cnt,
            "projects": items,
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    def get_project_detail(self, project_id: str) -> dict[str, Any]:
        """Return project metadata, workflow history, artifacts, and delivery reports."""
        proj = self.store.get_project(project_id)
        if proj is None:
            raise WorkflowError(
                f"Project '{project_id}' was not found.",
                safe_detail="project not found",
            )
        active_key = self._normalize_ws_key(self.workspace_root)
        belongs = self._normalize_ws_key(proj.workspace_root) == active_key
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
            "belongs_to_active_workspace": belongs,
            "active_workspace_root": str(self.workspace_root),
            "active_workspace_name": self.workspace_root.name or str(self.workspace_root),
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

    # ── Safe Project Lifecycle Management (Rename, Archive, Delete) ─

    def _emit_project_lifecycle_sse(
        self,
        *,
        event_type: str,
        project_id: str,
        project_name: str,
        workspace_root: str,
        actor_id: str,
        message: str,
    ) -> None:
        payload = {
            "event_id": f"evt-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}",
            "workflow_id": "",
            "project_id": project_id,
            "stage_id": None,
            "work_item_id": None,
            "event_type": event_type,
            "actor_type": "user",
            "actor_id": actor_id,
            "timestamp": _utc_iso(),
            "message": _safe_str(message)[:300],
            "safe_metadata": {
                "project_id": project_id,
                "project_name": project_name,
                "workspace_root": workspace_root,
            },
        }
        ws_key = self._normalize_ws_key(workspace_root)
        for filter_wf_id, filter_ws_key, queue in list(self._stream_subscribers):
            if filter_wf_id is not None:
                continue
            if filter_ws_key is not None and ws_key != filter_ws_key:
                continue
            with contextlib.suppress(Exception):
                queue.put_nowait(payload)

    def _validate_project_ownership(
        self, project_id: str, expected_workspace_root: str | None
    ) -> Project:
        proj = self.store.get_project(project_id)
        if proj is None:
            raise WorkflowError(
                f"Project '{project_id}' was not found.",
                safe_detail="project not found",
            )
        ws_path = Path(proj.workspace_root).expanduser()
        if is_symlink_or_junction(ws_path):
            raise WorkspaceSecurityError(
                f"Project '{proj.name}' points to an unsafe symlink/junction workspace.",
                path=proj.workspace_root,
                safe_detail="unsafe workspace symlink",
            )
        if expected_workspace_root and expected_workspace_root.strip():
            exp_raw = expected_workspace_root.strip()
            exp_path = Path(exp_raw).expanduser()
            if is_symlink_or_junction(exp_path):
                raise WorkspaceSecurityError(
                    "Expected workspace root cannot be a symlink or junction.",
                    path=exp_raw,
                    safe_detail="unsafe workspace symlink",
                )
            if self._normalize_ws_key(proj.workspace_root) != self._normalize_ws_key(exp_path.resolve()):
                raise WorkspaceSecurityError(
                    f"Project '{proj.name}' belongs to '{proj.workspace_root}', not the requested workspace '{exp_path.resolve()}'.",
                    path=proj.workspace_root,
                    safe_detail="unauthorized workspace ownership",
                )
        return proj

    def _live_bg_blockers(self, project_id: str) -> list[str]:
        blockers: list[str] = []
        runs, _ = self.store.list_workflow_runs(project_id=project_id, limit=200)
        for r in runs:
            task = self._active_tasks.get(r.workflow_id)
            if task is not None and not task.done():
                blockers.append(f"active background task for workflow '{r.workflow_id}'")
        return blockers

    def _cleanup_project_managed_worktrees(
        self, project_id: str, owned_worktrees: list[dict[str, str]]
    ) -> int:
        """Remove strictly isolated ~/.torq/worktrees subdirs owned by this project (never workspace_root)."""
        try:
            wt_root = self.settings.resolve_studio_worktrees_dir(create=False).resolve()
        except Exception:
            return 0
        if not wt_root.is_dir() or is_symlink_or_junction(wt_root):
            return 0

        cleaned = 0
        candidates: list[Path] = [wt_root / validate_safe_identifier(project_id, "project_id")]
        for wt in owned_worktrees:
            for k in ("worktree_path", "repo_mirror_path"):
                raw = wt.get(k)
                if raw:
                    candidates.append(Path(raw))

        for cand in candidates:
            try:
                if not cand.exists() or is_symlink_or_junction(cand):
                    continue
                resolved = cand.resolve()
                resolved.relative_to(wt_root)
                if resolved == wt_root:
                    continue
                if resolved.is_dir():
                    shutil.rmtree(resolved, ignore_errors=True)
                    cleaned += 1
            except Exception:
                continue
        return cleaned

    def rename_project(
        self, project_id: str, req: StudioProjectUpdateRequest
    ) -> dict[str, Any]:
        """Safely rename or update description of a workspace-owned project."""
        proj = self._validate_project_ownership(project_id, req.expected_workspace_root)
        updated = self.store.rename_project_tx(
            proj.project_id,
            new_name=req.name,
            new_description=req.description,
            actor_id=req.actor_id,
        )
        self._emit_project_lifecycle_sse(
            event_type="project.renamed",
            project_id=updated.project_id,
            project_name=updated.name,
            workspace_root=updated.workspace_root,
            actor_id=req.actor_id,
            message=f"Project '{proj.name}' renamed to '{updated.name}'.",
        )
        return self.get_project_detail(updated.project_id)

    def archive_project(
        self, project_id: str, req: StudioProjectLifecycleRequest
    ) -> dict[str, Any]:
        """Soft-delete / archive a project cleanly after verifying active execution safety."""
        proj = self._validate_project_ownership(project_id, req.expected_workspace_root)
        live_blockers = self._live_bg_blockers(proj.project_id)
        if live_blockers:
            raise ConcurrencyError(
                f"Cannot archive project '{proj.name}' while active execution exists: "
                + "; ".join(live_blockers),
                safe_detail="active execution conflict",
            )
        updated, already_archived = self.store.set_project_status_tx(
            proj.project_id,
            status=ProjectStatus.ARCHIVED,
            actor_id=req.actor_id,
            reason=req.reason,
            require_no_active_blockers=True,
        )
        if not already_archived:
            self._emit_project_lifecycle_sse(
                event_type="project.archived",
                project_id=updated.project_id,
                project_name=updated.name,
                workspace_root=updated.workspace_root,
                actor_id=req.actor_id,
                message=f"Project '{updated.name}' archived safely; history and workspace files preserved.",
            )
        return {
            "status": "archived",
            "idempotent": already_archived,
            "already_archived": already_archived,
            "project": updated.model_dump(mode="json"),
            "workspace_files_preserved": True,
        }

    def restore_project(
        self, project_id: str, req: StudioProjectLifecycleRequest
    ) -> dict[str, Any]:
        """Restore an archived project back to Active status cleanly."""
        proj = self._validate_project_ownership(project_id, req.expected_workspace_root)
        updated, already_active = self.store.set_project_status_tx(
            proj.project_id,
            status=ProjectStatus.ACTIVE,
            actor_id=req.actor_id,
            reason=req.reason,
            require_no_active_blockers=False,
        )
        if not already_active:
            self._emit_project_lifecycle_sse(
                event_type="project.restored",
                project_id=updated.project_id,
                project_name=updated.name,
                workspace_root=updated.workspace_root,
                actor_id=req.actor_id,
                message=f"Project '{updated.name}' restored to active registry.",
            )
        return {
            "status": "active",
            "idempotent": already_active,
            "project": updated.model_dump(mode="json"),
        }

    def get_project_deletion_preview(
        self,
        project_id: str,
        *,
        expected_workspace_root: str | None = None,
    ) -> dict[str, Any]:
        """Inspect project ownership, owned record counts, and active blockers before deletion."""
        proj = self._validate_project_ownership(project_id, expected_workspace_root)
        guard = self.store.inspect_project_active_blockers(proj.project_id)
        live = self._live_bg_blockers(proj.project_id)
        all_reasons = list(guard["reasons"]) + live
        active_key = self._normalize_ws_key(self.workspace_root)
        return {
            "project_id": proj.project_id,
            "project_name": proj.name,
            "status": proj.status.value,
            "workspace_root": proj.workspace_root,
            "belongs_to_active_workspace": self._normalize_ws_key(proj.workspace_root) == active_key,
            "blocked": bool(all_reasons),
            "blocker_reasons": all_reasons,
            "can_archive": not bool(all_reasons),
            "can_permanently_delete": not bool(all_reasons),
            "counts": guard["counts"],
            "active_workflows": guard["active_workflows"],
            "active_leases_count": len(guard["active_leases"]),
            "active_worktrees_count": len(guard["active_worktrees"]),
            "active_claims_count": len(guard["active_claims"]),
            "workspace_files_preserved": True,
            "audit_history_preserved": True,
        }

    def delete_project(
        self, project_id: str, req: StudioProjectDeleteRequest
    ) -> dict[str, Any]:
        """Archive (default safe) or permanently delete a project and strictly project-owned DB records."""
        existing = self.store.get_project(project_id)
        if existing is None and req.mode == "permanent":
            # Idempotent re-check via audit log if previously deleted
            audits = self.store.list_project_lifecycle_audit(project_id=project_id, limit=5)
            prev_del = next((a for a in audits if a["action"] == "permanent_delete"), None)
            if prev_del is not None:
                if req.expected_workspace_root and req.expected_workspace_root.strip():
                    exp_resolved = Path(req.expected_workspace_root.strip()).expanduser().resolve()
                    if self._normalize_ws_key(prev_del["workspace_root"]) != self._normalize_ws_key(exp_resolved):
                        raise WorkspaceSecurityError(
                            "Project deletion record belongs to another workspace.",
                            path=prev_del["workspace_root"],
                            safe_detail="unauthorized workspace ownership",
                        )
                return {
                    "status": "deleted",
                    "mode": "permanent",
                    "idempotent": True,
                    "already_deleted": True,
                    "project_id": project_id,
                    "project_name": prev_del["project_name"],
                    "workspace_root": prev_del["workspace_root"],
                    "audit_id": prev_del["audit_id"],
                    "counts_removed": prev_del.get("details") or {},
                    "workspace_files_preserved": True,
                }

        proj = self._validate_project_ownership(project_id, req.expected_workspace_root)
        if req.mode == "archive":
            res = self.archive_project(
                proj.project_id,
                StudioProjectLifecycleRequest(
                    actor_id=req.actor_id,
                    expected_workspace_root=req.expected_workspace_root,
                    reason=req.reason,
                ),
            )
            res["mode"] = "archive"
            return res

        # Permanent deletion requires explicit confirmation of project name + zero live blockers
        if (req.confirm_project_name or "").strip() != proj.name:
            raise ValueError(
                f"Permanent deletion requires exact project name confirmation ('{proj.name}')."
            )
        live_blockers = self._live_bg_blockers(proj.project_id)
        if live_blockers:
            raise ConcurrencyError(
                f"Cannot permanently delete project '{proj.name}' while active execution exists: "
                + "; ".join(live_blockers),
                safe_detail="active execution conflict",
            )

        deleted = self.store.delete_project_permanently_tx(
            proj.project_id,
            actor_id=req.actor_id,
            reason=req.reason,
        )
        cleaned_wts = self._cleanup_project_managed_worktrees(
            proj.project_id, deleted.get("owned_worktrees") or []
        )
        deleted["mode"] = "permanent"
        deleted["managed_worktrees_cleaned"] = cleaned_wts
        self._emit_project_lifecycle_sse(
            event_type="project.deleted",
            project_id=proj.project_id,
            project_name=proj.name,
            workspace_root=proj.workspace_root,
            actor_id=req.actor_id,
            message=f"Project '{proj.name}' permanently removed from Studio DB (audit trail & workspace files preserved).",
        )
        return deleted

    # ── Workflows ────────────────────────────────────────────────────

    def list_workflows(
        self,
        *,
        project_id: str | None = None,
        status: str | None = None,
        query: str | None = None,
        scope: str = "all",
        workspace_root: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """List persisted workflow runs with project name, workspace ownership, and stage summary."""
        clean_scope, _, _, scoped_proj_ids, _, _ = self._get_workspace_project_sets(
            scope=scope, workspace_root=workspace_root
        )
        active_key = self._normalize_ws_key(self.workspace_root)
        all_runs, _ = self.store.list_workflow_runs(
            project_id=project_id,
            status=status,
            query=query,
            limit=200,
            offset=0,
        )
        if clean_scope != "all" or workspace_root:
            all_runs = [r for r in all_runs if r.project_id in scoped_proj_ids]
        total = len(all_runs)
        runs = all_runs[offset : offset + max(1, min(limit, 200))]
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
                    "belongs_to_active_workspace": (
                        bool(proj and self._normalize_ws_key(proj.workspace_root) == active_key)
                    ),
                    "active_agent": cur.assigned_agent_id if cur else None,
                    "pending_approvals": len(pending),
                    "stage_count": len(stages),
                }
            )
        return {
            "scope": clean_scope,
            "active_workspace_root": str(self.workspace_root),
            "workflows": items,
            "total": total,
            "limit": limit,
            "offset": offset,
        }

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

        exec_by_id: dict[str, dict[str, Any]] = {}
        exec_by_stage: dict[str, list[dict[str, Any]]] = {}
        for raw_ex in executions:
            ex = dict(raw_ex)
            has_prov = bool(ex.get("requested_provider") or ex.get("actual_provider"))
            ex["telemetry_status"] = "complete" if has_prov else "telemetry_unavailable"
            if not has_prov:
                ex["requested_provider"] = ex.get("requested_provider") or "telemetry_unavailable"
                ex["requested_model"] = ex.get("requested_model") or "telemetry_unavailable"
            exec_by_id[str(ex.get("execution_id") or "")] = ex
            exec_by_stage.setdefault(str(ex.get("stage_id") or ""), []).append(ex)

        # Compute latest valid artifact per (work_item_id, artifact_type) so Stage 4 retries
        # clearly show current vs historical/superseded attempts without erasing history.
        latest_art_by_scope: dict[tuple[str, str], str] = {}
        for art in artifacts:
            raw_meta = art.get("metadata")
            meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
            wi_key = str(meta.get("work_item_id") or art.get("stage_id") or "")
            atype = str(art.get("artifact_type") or "")
            aid = str(art.get("artifact_id") or "")
            exec_id = str(meta.get("execution_id") or "")
            ex_row = exec_by_id.get(exec_id)
            ex_status = str(ex_row.get("status") or "") if ex_row else ""
            if art.get("validation_status") == "valid" and ex_status not in {"failed", "cancelled"}:
                latest_art_by_scope.setdefault((wi_key, atype), aid)

        art_by_stage: dict[str, list[dict[str, Any]]] = {}
        enriched_artifacts: list[dict[str, Any]] = []
        for raw_art in artifacts:
            art = dict(raw_art)
            raw_meta2 = art.get("metadata")
            meta2: dict[str, Any] = raw_meta2 if isinstance(raw_meta2, dict) else {}
            wi_key = str(meta2.get("work_item_id") or art.get("stage_id") or "")
            atype = str(art.get("artifact_type") or "")
            exec_id = str(meta2.get("execution_id") or "")
            ex_row = exec_by_id.get(exec_id)
            art["execution_id"] = exec_id or None
            art["work_item_id"] = meta2.get("work_item_id")
            art["execution_status"] = ex_row.get("status") if ex_row else None
            current_aid = latest_art_by_scope.get((wi_key, atype))
            art["is_superseded"] = bool(current_aid and current_aid != art.get("artifact_id"))
            enriched_artifacts.append(art)
            art_by_stage.setdefault(str(art.get("stage_id") or ""), []).append(art)

        enriched_executions = [exec_by_id[str(e.get("execution_id") or "")] for e in executions]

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

        active_key = self._normalize_ws_key(self.workspace_root)
        failed_stage_obj = next((st for st in stages if st.status.value == "failed"), None)
        failed_retry_info: dict[str, Any] | None = None
        if failed_stage_obj is not None:
            with contextlib.suppress(Exception):
                failed_retry_info = self.orchestrator.inspect_retry_eligibility(
                    workflow_id, failed_stage_obj.stage_id
                )
        return {
            **status_payload,
            "project": proj.model_dump(mode="json") if proj else None,
            "belongs_to_active_workspace": (
                bool(proj and self._normalize_ws_key(proj.workspace_root) == active_key)
            ),
            "active_workspace_root": str(self.workspace_root),
            "definition": def_payload,
            "stages": enriched_stages,
            "work_items": [w.model_dump(mode="json") for w in work_items],
            "approvals": [a.model_dump(mode="json") for a in approvals],
            "executions": enriched_executions,
            "artifacts": enriched_artifacts,
            "final_delivery_report": delivery.model_dump(mode="json") if delivery else None,
            "is_task_active": is_bg_running,
            "failed_stage_retry_info": failed_retry_info,
            "permitted_actions": {
                **self._compute_permitted_actions(run),
                "retry_failed_stage": any(
                    st.get("status") == "failed" for st in enriched_stages
                )
                and not any(a.status == ApprovalStatus.REJECTED for a in approvals),
                "automatic_retry_available": bool(
                    failed_retry_info and failed_retry_info.get("automatic_retry_available")
                ),
                "manual_recovery_available": bool(
                    failed_retry_info and failed_retry_info.get("manual_recovery_available")
                ),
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

    @staticmethod
    def _classify_execution_event(event_type: str) -> str:
        et = str(event_type or "").lower()
        if et in {"developer.task_started", "agent.dispatched", "agent.execution_started", "sequential.worker_started", "parallel.worker_started"}:
            return "started"
        if et in {"agent.model_request_started"}:
            return "model_request"
        if et in {"agent.model_attempt_failed", "agent.provider_failover", "developer.correction_started", "stage.retry_requested", "stage.manual_recovery_requested"}:
            return "retry_fallback"
        if et in {"agent.tool_call_requested"}:
            return "tool_invocation"
        if et in {"agent.tool_call_completed", "agent.tool_call.completed"}:
            return "tool_result"
        if et in {"developer.change_proposed"}:
            return "changeset"
        if et in {"developer.change_validated", "developer.change_rejected", "developer.validation_passed", "developer.validation_failed", "agent.output_validation_started", "agent.output_validation_failed", "agent.output_repaired"}:
            return "validation"
        if et in {"developer.change_applied", "developer.snapshot_created", "developer.rollback_started", "developer.rollback_completed"}:
            return "patch"
        if et in {"developer.command_started", "developer.command_completed", "developer.sandbox_started"}:
            return "command"
        if et in {"developer.task_completed", "developer.task_failed", "sequential.worker_completed", "sequential.worker_failed", "parallel.worker_completed", "parallel.worker_failed", "agent.completed", "agent.execution_completed", "agent.execution_failed", "agent.execution_cancelled", "sequential.worker_cancelled", "parallel.worker_cancelled"}:
            return "completed_failed"
        return "lifecycle"

    def get_execution_detail(
        self,
        execution_id: str,
        *,
        workflow_id: str | None = None,
        workspace_root: str | None = None,
        scope: str = "active",
    ) -> dict[str, Any]:
        """Return authorized, secret-scrubbed persisted details & timeline for ``execution_id`` or ``attempt_id``."""
        requested_id = validate_safe_identifier(execution_id.strip(), "execution_id")
        resolved = self.store.resolve_agent_execution_by_identifier(
            requested_id, workflow_id=workflow_id
        )
        if resolved is None:
            raise WorkflowError(
                f"Execution '{requested_id}' was not found.",
                workflow_id=workflow_id,
                safe_detail="execution not found",
            )
        resolved_from, ex, matched_attempt = resolved
        eid = str(ex.get("execution_id") or requested_id)
        exec_wf_id = str(ex.get("workflow_id") or "")
        if workflow_id is not None and exec_wf_id != workflow_id:
            raise WorkflowError(
                f"Execution '{requested_id}' belongs to workflow '{exec_wf_id}', conflicting with requested workflow '{workflow_id}'.",
                workflow_id=workflow_id,
                safe_detail="execution workflow conflict",
            )

        run = self.store.get_workflow_run(exec_wf_id) if exec_wf_id else None
        if exec_wf_id and run is None:
            raise WorkflowError(
                f"Parent workflow '{exec_wf_id}' for execution '{eid}' was not found.",
                workflow_id=exec_wf_id,
                safe_detail="workflow not found",
            )
        proj = self.store.get_project(run.project_id) if run is not None else None
        clean_scope = self._validate_scope(scope)
        if workspace_root and workspace_root.strip() and clean_scope != "historical":
            req_key = self._normalize_ws_key(workspace_root)
            proj_key = self._normalize_ws_key(proj.workspace_root) if proj is not None else ""
            if not proj_key or req_key != proj_key:
                raise WorkspaceSecurityError(
                    f"Execution '{eid}' does not belong to authorized workspace.",
                    path=eid,
                    safe_detail="unauthorized workspace access",
                )

        stages = self.store.get_stages(exec_wf_id) if exec_wf_id else []
        stage_obj = next((s for s in stages if s.stage_id == ex.get("stage_id")), None)
        work_items = self.store.get_work_items(exec_wf_id) if exec_wf_id else []
        wi_id = str(ex.get("work_item_id") or "")
        wi_obj = next((w for w in work_items if w.work_item_id == wi_id), None)

        all_execs = self.store.get_agent_executions(exec_wf_id) if exec_wf_id else [ex]
        wi_attempt_count = sum(1 for row in all_execs if str(row.get("work_item_id") or "") == wi_id) if wi_id else 1

        failover_history = scrub_secrets(merge_attempt_history(ex.get("failover_history"), []))
        provider_stats = count_provider_retry_metrics(failover_history)

        wf_events = self.store.get_workflow_events(exec_wf_id) if exec_wf_id else []
        exec_events = [
            ev
            for ev in wf_events
            if str((ev.safe_metadata or {}).get("execution_id") or "") == eid
        ]
        timeline = []
        seen_cmd_ids_in_events: set[str] = set()
        for ev in exec_events:
            ser = self._serialize_event(ev)
            raw_meta_ev = ser.get("safe_metadata")
            meta_ev: dict[str, Any] = raw_meta_ev if isinstance(raw_meta_ev, dict) else {}
            if meta_ev.get("command_exec_id"):
                seen_cmd_ids_in_events.add(str(meta_ev["command_exec_id"]))
            timeline.append(
                {
                    **ser,
                    "correlation_id": meta_ev.get("correlation_id"),
                    "category": self._classify_execution_event(ev.event_type),
                }
            )

        cmd_exec_rows = (
            self.store.list_command_executions(execution_id=eid)
            if hasattr(self.store, "list_command_executions")
            else []
        )
        cmd_reconciled = ExecutionMonitorService._reconcile_command_records(
            command_execs=cmd_exec_rows, events=exec_events
        )
        commands = scrub_secrets(cmd_reconciled["records"])
        for ce in commands:
            ceid = str(ce.get("command_exec_id") or "")
            if ce.get("source") != "legacy_event" and ceid and ceid not in seen_cmd_ids_in_events and ce.get("started_at"):
                timeline.append(
                    {
                        "event_id": ceid,
                        "workflow_id": exec_wf_id,
                        "project_id": run.project_id if run else None,
                        "stage_id": ce.get("stage_id"),
                        "work_item_id": ce.get("work_item_id"),
                        "event_type": f"command.{ce.get('status') or 'completed'}",
                        "actor_type": "sandbox_runner",
                        "actor_id": ce.get("sandbox_id") or "sandbox_runner",
                        "timestamp": ce.get("completed_at") or ce.get("started_at"),
                        "correlation_id": None,
                        "category": "command",
                        "message": f"Sandbox command '{ce.get('executable')}' ({ce.get('status')}, exit={ce.get('exit_code')})",
                        "safe_metadata": {"command_exec_id": ceid, "executable": ce.get("executable"), "exit_code": ce.get("exit_code")},
                    }
                )
        timeline.sort(key=lambda item: str(item.get("timestamp") or ""))

        tool_events = [
            t
            for t in timeline
            if t["event_type"] in {"agent.tool_call_requested", "agent.tool_call_completed", "agent.tool_call.completed"}
        ]
        validation_events = [
            t
            for t in timeline
            if t["event_type"]
            in {
                "developer.change_validated",
                "developer.change_rejected",
                "developer.validation_passed",
                "developer.validation_failed",
            }
        ]
        correction_events = [
            t
            for t in timeline
            if t["event_type"]
            in {
                "developer.correction_started",
                "agent.output_validation_started",
                "agent.output_validation_failed",
                "agent.output_repaired",
            }
        ]

        tb = ex.get("timing_breakdown") if isinstance(ex.get("timing_breakdown"), dict) else {}
        budgets = tb.get("budgets") if isinstance(tb, dict) and isinstance(tb.get("budgets"), dict) else None
        tool_calls_used = int(ex.get("tool_calls_used") or 0)
        tool_history_available = bool(tool_events) or (budgets is not None) or tool_calls_used == 0

        cancel_ev = next(
            (t for t in reversed(timeline) if "cancel" in str(t.get("event_type") or "").lower()),
            None,
        )
        errors_list = scrub_secrets(ex.get("errors") or [])
        cancellation_reason: str | None = None
        if str(ex.get("status") or "").lower() == "cancelled" or cancel_ev is not None:
            cancellation_reason = (
                (cancel_ev.get("message") if cancel_ev else None)
                or (
                    errors_list[0].get("message")
                    if errors_list and isinstance(errors_list[0], dict)
                    else None
                )
                or "Cancelled"
            )

        all_artifacts, _ = (
            self.store.list_artifacts_catalog(workflow_id=exec_wf_id, limit=250)
            if exec_wf_id
            else ([], 0)
        )
        art_by_id = {str(a.get("artifact_id")): a for a in all_artifacts}
        input_art_ids: list[str] = []
        if stage_obj is not None:
            for aid in stage_obj.input_artifact_ids:
                if aid not in input_art_ids:
                    input_art_ids.append(aid)
        if wi_obj is not None and isinstance(wi_obj.input_payload, dict):
            for key in ("engineering_plan_artifact_id", "architecture_artifact_id", "requirements_artifact_id"):
                val = wi_obj.input_payload.get(key)
                if isinstance(val, str) and val and val not in input_art_ids:
                    input_art_ids.append(val)

        input_artifacts: list[dict[str, Any]] = []
        for aid in input_art_ids:
            row = art_by_id.get(aid)
            input_artifacts.append(
                {
                    "artifact_id": aid,
                    "artifact_type": row.get("artifact_type") if row else "upstream_artifact",
                    "version": row.get("version", 1) if row else 1,
                    "approval_status": row.get("approval_status", "approved") if row else "approved",
                    "stage_id": row.get("stage_id") if row else None,
                }
            )

        output_artifacts: list[dict[str, Any]] = []
        changesets: list[dict[str, Any]] = []
        for raw_a in all_artifacts:
            raw_art_meta = raw_a.get("metadata")
            meta: dict[str, Any] = raw_art_meta if isinstance(raw_art_meta, dict) else {}
            if str(meta.get("execution_id") or "") == eid:
                art_entry = {
                    "artifact_id": raw_a.get("artifact_id"),
                    "artifact_type": raw_a.get("artifact_type"),
                    "version": raw_a.get("version", 1),
                    "approval_status": raw_a.get("approval_status", "pending"),
                    "validation_status": raw_a.get("validation_status", "valid"),
                    "stage_id": raw_a.get("stage_id"),
                }
                output_artifacts.append(art_entry)
                if str(raw_a.get("artifact_type") or "") == "developer_changeset":
                    chg_env = self.artifact_store.get_artifact(
                        str(raw_a.get("artifact_id")),
                        version=int(raw_a.get("version") or 1),
                        verify_integrity=False,
                    )
                    chg_files: list[str] = []
                    if chg_env is not None:
                        with contextlib.suppress(Exception):
                            parsed_c = json.loads(chg_env.content)
                            recs_c = parsed_c.get("records") or parsed_c.get("proposed_changes") or []
                            chg_files = [
                                str(r.get("relative_path") or "")
                                for r in recs_c
                                if isinstance(r, dict) and r.get("relative_path")
                            ]
                    changesets.append({**art_entry, "changed_files": chg_files})

        failures_all = (
            self.store.list_failure_records(workflow_id=exec_wf_id, limit=100)
            if exec_wf_id
            else []
        )
        matching_failures = [
            f
            for f in failures_all
            if str(f.get("execution_id") or "") == eid
        ]

        has_prov = bool(ex.get("requested_provider") or ex.get("actual_provider"))
        has_tokens = any(
            ex.get(k) is not None for k in ("prompt_tokens", "completion_tokens", "total_tokens")
        )
        active_key = self._normalize_ws_key(self.workspace_root)
        error_summary = None
        if errors_list:
            first_e = errors_list[0]
            error_summary = _safe_str(
                first_e.get("message") if isinstance(first_e, dict) else first_e
            )

        schema_repairs_count: int | None = None
        if budgets is not None and "repairs_used" in budgets:
            schema_repairs_count = int(budgets.get("repairs_used") or 0)
        elif str(ex.get("validation_status") or "").lower() == "repaired" or correction_events:
            schema_repairs_count = max(
                1 if str(ex.get("validation_status") or "").lower() == "repaired" else 0,
                sum(1 for ce in correction_events if "output_validation_failed" in str(ce.get("event_type") or "") or "repaired" in str(ce.get("event_type") or "")),
            )

        return {
            "execution_id": eid,
            "requested_identifier": requested_id,
            "resolved_from": resolved_from,
            "matched_attempt": scrub_secrets(matched_attempt) if matched_attempt else None,
            "workflow_id": exec_wf_id or None,
            "workflow_status": run.status.value if run else None,
            "project_id": run.project_id if run else None,
            "project_name": proj.name if proj else None,
            "belongs_to_active_workspace": bool(
                proj and self._normalize_ws_key(proj.workspace_root) == active_key
            ),
            "stage_id": ex.get("stage_id"),
            "stage_name": stage_obj.name if stage_obj else ex.get("stage_id"),
            "work_item_id": wi_id or None,
            "agent_id": ex.get("agent_id"),
            "status": ex.get("status"),
            "started_at": ex.get("started_at"),
            "completed_at": ex.get("completed_at"),
            "duration_ms": ex.get("duration_ms"),
            "telemetry_status": "complete" if has_prov else "telemetry_unavailable",
            "requested_provider": ex.get("requested_provider"),
            "requested_model": ex.get("requested_model"),
            "actual_provider": ex.get("actual_provider"),
            "actual_model": ex.get("actual_model"),
            "fallback_used": bool(ex.get("fallback_used")) or provider_stats["provider_fallbacks"] > 0,
            "fallback_reason": scrub_secrets(ex.get("fallback_reason")),
            "attempt_id": ex.get("attempt_id"),
            "attempt_order": ex.get("attempt_order", 1),
            "http_status": ex.get("http_status"),
            "rate_limit": scrub_secrets(ex.get("rate_limit")),
            "provider_requests": provider_stats["provider_requests"],
            "provider_requests_succeeded": provider_stats["provider_succeeded"],
            "provider_retry_attempts": provider_stats["provider_retry_attempts"],
            "provider_fallbacks": provider_stats["provider_fallbacks"],
            "failover_history": failover_history,
            "tokens": {
                "available": has_tokens,
                "prompt_tokens": ex.get("prompt_tokens"),
                "completion_tokens": ex.get("completion_tokens"),
                "total_tokens": ex.get("total_tokens"),
                "missing_reason": None if has_tokens else "Token usage was not returned by provider or persisted for this execution.",
            },
            "iterations_used": int(ex.get("iterations_used") or 0),
            "tool_calls_used": tool_calls_used,
            "timing_breakdown": scrub_secrets(tb),
            "budget_consumption": {
                "available": budgets is not None,
                "budgets": scrub_secrets(budgets),
                "missing_reason": None if budgets is not None else "Detailed per-budget counters were not persisted in historical timing_breakdown.",
            },
            "tool_call_history": {
                "available": tool_history_available,
                "total_count": tool_calls_used,
                "events": tool_events,
                "missing_reason": None if tool_history_available else "Per-tool invocation records were not persisted in historical logs (total tool_calls_used preserved).",
            },
            "command_history": commands,
            "changesets": changesets,
            "validation_status": ex.get("validation_status"),
            "validation_attempts": validation_events,
            "correction_attempts": correction_events,
            "schema_repairs_count": schema_repairs_count,
            "errors": errors_list,
            "error_category": ex.get("error_category"),
            "error_summary": error_summary,
            "cancellation_reason": cancellation_reason,
            "output_preview": scrub_secrets(ex.get("output_preview")),
            "timeline": timeline,
            "traceability": {
                "work_item": (
                    {
                        "work_item_id": wi_obj.work_item_id,
                        "title": wi_obj.title,
                        "status": wi_obj.status.value,
                        "stage_id": wi_obj.stage_id,
                        "attempt_count": wi_attempt_count,
                        "dependencies": list(wi_obj.dependencies),
                    }
                    if wi_obj is not None
                    else ({"work_item_id": wi_id, "attempt_count": wi_attempt_count} if wi_id else None)
                ),
                "input_artifacts": input_artifacts,
                "output_artifacts": output_artifacts,
                "provider_requests_count": provider_stats["provider_requests"],
                "failure_records": scrub_secrets(matching_failures),
            },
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

    async def get_stage_retry_preflight(
        self,
        workflow_id: str,
        stage_id: str,
    ) -> dict[str, Any]:
        """Run non-destructive eligibility, provider, and Docker sandbox preflight checks."""
        eligibility = self.orchestrator.inspect_retry_eligibility(workflow_id, stage_id)
        bg_task = self._active_tasks.get(workflow_id)
        if bg_task is not None and not bg_task.done():
            eligibility["blocked_reasons"] = list(
                {*eligibility.get("blocked_reasons", []), "Background workflow task is currently active."}
            )
            eligibility["blocked_reason"] = eligibility["blocked_reasons"][0]
            eligibility["automatic_retry_available"] = False
            eligibility["manual_recovery_available"] = False

        providers = await self._build_provider_matrix_async()
        ready_providers = [
            p
            for p in providers
            if p.get("configured")
            and p.get("inference_permitted")
            and p.get("status_label")
            not in {"Offline", "Model Missing", "Invalid Credentials", "Disabled (Consent Off)"}
            and not (
                p.get("quota_state") == "exhausted"
                and p.get("fallback_model_state") in {"quota_exhausted", "invalid_credentials", "model_unavailable", None}
                and p.get("provider") != "gemini"
            )
        ]
        # Treat Gemini as unusable only if BOTH primary and fallback models are exhausted/unavailable
        ready_providers = [
            p
            for p in ready_providers
            if not (
                p.get("quota_state") == "exhausted"
                and (
                    not p.get("fallback_model")
                    or p.get("fallback_model_state") in {"quota_exhausted", "invalid_credentials", "model_unavailable"}
                )
            )
        ]
        provider_ready = bool(ready_providers)
        warnings = list(eligibility.get("warnings", []))
        for p in providers:
            if p.get("quota_state") == "exhausted":
                fb = p.get("fallback_model")
                if fb and p.get("fallback_model_state") not in {"quota_exhausted", "invalid_credentials", "model_unavailable"}:
                    warnings.append(
                        f"Provider '{p.get('provider')}' primary model '{p.get('active_model')}' quota is exhausted; "
                        f"fallback model '{fb}' remains eligible."
                    )
                else:
                    warnings.append(
                        f"Provider '{p.get('provider')}' ({p.get('active_model')}) quota is currently exhausted."
                    )
        if not provider_ready:
            warnings.append(
                "No configured inference provider is currently reachable; verify API keys or start local Ollama."
            )

        docker_health: dict[str, Any] | None = None
        if stage_id in {"implementation", "qa_testing", "remediation", "re_review_retest"}:
            try:
                docker_health = await DockerHealthManager.get_instance().check_health()
                if not docker_health.get("available"):
                    warnings.append(
                        f"Docker sandbox reported unavailable ({docker_health.get('error') or 'daemon offline'}). "
                        "Sandboxed command execution will be blocked until Docker is running."
                    )
            except Exception as exc:
                docker_health = {"available": False, "error": str(exc)}
                warnings.append("Docker sandbox health check failed; verify Docker daemon status.")

        return {
            **eligibility,
            "warnings": warnings,
            "provider_ready": provider_ready,
            "providers": [
                {
                    "provider": p.get("provider"),
                    "active_model": p.get("active_model"),
                    "fallback_model": p.get("fallback_model"),
                    "fallback_model_state": p.get("fallback_model_state"),
                    "status_label": p.get("status_label"),
                    "timeout_seconds": p.get("timeout_seconds"),
                    "configured": p.get("configured"),
                    "credentials_configured": p.get("credentials_configured"),
                    "reachable": p.get("reachable"),
                    "model_available": p.get("model_available"),
                    "inference_permitted": p.get("inference_permitted"),
                    "quota_state": p.get("quota_state"),
                    "last_outcome": p.get("last_outcome"),
                }
                for p in providers
            ],
            "docker": docker_health,
        }

    async def retry_stage(
        self,
        workflow_id: str,
        stage_id: str,
        req: StudioWorkflowActionRequest,
    ) -> dict[str, Any]:
        """Reset a failed stage via bounded auto retry or user-confirmed manual recovery."""
        run = self.store.get_workflow_run(workflow_id)
        if run is None:
            raise WorkflowError(
                f"Workflow '{workflow_id}' not found.",
                workflow_id=workflow_id,
                safe_detail="workflow not found",
            )
        existing = self._active_tasks.get(workflow_id)
        if existing is not None and not existing.done():
            raise ConcurrencyError(
                f"Another execution is already active for workflow '{workflow_id}'.",
                workflow_id=workflow_id,
                safe_detail="execution already active",
            )
        if req.wait:
            updated = await self.factory.retry_failed_stage(
                workflow_id,
                stage_id,
                actor_id=req.actor_id,
                reason=req.reason,
                resume=True,
                manual_recovery=req.manual_recovery,
                confirmed=req.confirmed,
                idempotency_key=req.idempotency_key,
            )
            return {
                "workflow": updated.model_dump(mode="json"),
                "detail": self.get_workflow_detail(workflow_id),
                "recovery_mode": "manual_recovery" if req.manual_recovery else "automatic_retry",
            }
        self.orchestrator.retry_failed_stage(
            workflow_id,
            stage_id,
            actor_type="user",
            actor_id=req.actor_id,
            reason=req.reason,
            manual_recovery=req.manual_recovery,
            confirmed=req.confirmed,
            idempotency_key=req.idempotency_key,
        )
        launched = self.launch_workflow_background(workflow_id, action="resume", actor_id=req.actor_id)
        return {
            **launched,
            "recovery_mode": "manual_recovery" if req.manual_recovery else "automatic_retry",
        }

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
        scope: str = "all",
        workspace_root: str | None = None,
    ) -> dict[str, Any]:
        """List human approval requests optionally filtered by workflow, status, or workspace scope."""
        clean_scope, _, _, scoped_proj_ids, _, _ = self._get_workspace_project_sets(
            scope=scope, workspace_root=workspace_root
        )
        rows = self.store.list_approvals(workflow_id=workflow_id)
        if clean_scope != "all" or workspace_root:
            all_runs, _ = self.store.list_workflow_runs(limit=200, offset=0)
            scoped_wf_ids = {r.workflow_id for r in all_runs if r.project_id in scoped_proj_ids}
            rows = [r for r in rows if r.workflow_id in scoped_wf_ids]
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
            "scope": clean_scope,
            "active_workspace_root": str(self.workspace_root),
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
        scope: str = "all",
        workspace_root: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """List immutable artifact metadata rows via FactoryStore, optionally workspace-scoped."""
        clean_scope, _, _, scoped_proj_ids, _, _ = self._get_workspace_project_sets(
            scope=scope, workspace_root=workspace_root
        )
        restrict_ws = (clean_scope != "all" or bool(workspace_root)) and project_id is None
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
            limit=300 if restrict_ws else limit,
            offset=0 if restrict_ws else offset,
        )
        if restrict_ws:
            filtered = [a for a in items if a.get("project_id") in scoped_proj_ids]
            total = len(filtered)
            items = filtered[offset : offset + max(1, min(limit, 300))]
        return {
            "scope": clean_scope,
            "active_workspace_root": str(self.workspace_root),
            "artifacts": items,
            "total": total,
            "limit": limit,
            "offset": offset,
        }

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

    async def get_execution_monitor(
        self,
        *,
        workflow_id: str | None = None,
        project_id: str | None = None,
        scope: str = "all",
        workspace_root: str | None = None,
        time_window: str = "all",
    ) -> dict[str, Any]:
        """Aggregate accurate scoped execution monitor metrics via ``ExecutionMonitorService``."""
        return await self.monitor_service.get_execution_monitor(
            workflow_id=workflow_id,
            project_id=project_id,
            scope=scope,
            workspace_root=workspace_root,
            time_window=time_window,
        )

    def get_execution_monitor_drilldown(
        self,
        metric_key: str,
        *,
        workflow_id: str | None = None,
        project_id: str | None = None,
        scope: str = "all",
        workspace_root: str | None = None,
        time_window: str = "all",
    ) -> dict[str, Any]:
        """Return drill-down executions or events backing a single monitor metric."""
        return self.monitor_service.get_metric_drilldown(
            metric_key,
            workflow_id=workflow_id,
            project_id=project_id,
            scope=scope,
            workspace_root=workspace_root,
            time_window=time_window,
        )

    def list_failures_and_recoveries(
        self,
        *,
        workflow_id: str | None = None,
        project_id: str | None = None,
        scope: str = "all",
        workspace_root: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Return workspace-scoped secret-scrubbed failure records and recovery attempts."""
        clean_scope, _, _, scoped_proj_ids, _, _ = self._get_workspace_project_sets(
            scope=scope, workspace_root=workspace_root
        )
        restrict_ws = (
            (clean_scope != "all" or bool(workspace_root))
            and workflow_id is None
            and project_id is None
        )
        failures = self.store.list_failure_records(
            workflow_id=workflow_id,
            project_id=project_id,
            limit=limit,
        )
        recoveries = self.store.list_recovery_attempts(
            workflow_id=workflow_id,
            project_id=project_id,
            limit=limit,
        )
        if restrict_ws:
            all_runs_list, _ = self.store.list_workflow_runs(limit=200, offset=0)
            scoped_wf_ids = {r.workflow_id for r in all_runs_list if r.project_id in scoped_proj_ids}
            failures = [
                f for f in failures
                if (f.get("project_id") in scoped_proj_ids) or (f.get("workflow_id") in scoped_wf_ids)
            ]
            recoveries = [
                r for r in recoveries
                if (r.get("project_id") in scoped_proj_ids) or (r.get("workflow_id") in scoped_wf_ids)
            ]
        return {
            "failure_records": failures,
            "recovery_attempts": recoveries,
        }

    # ── Timeline & SSE Streaming ─────────────────────────────────────

    def list_events(
        self,
        *,
        workflow_id: str | None = None,
        project_id: str | None = None,
        event_type: str | None = None,
        scope: str = "all",
        workspace_root: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return bounded chronological/newest redacted workflow events."""
        clean_scope, _, _, scoped_proj_ids, _, _ = self._get_workspace_project_sets(
            scope=scope, workspace_root=workspace_root
        )
        restrict_ws = (clean_scope != "all" or bool(workspace_root)) and workflow_id is None and project_id is None
        rows = self.store.list_recent_events(
            workflow_id=workflow_id,
            project_id=project_id,
            event_type=event_type,
            limit=300 if restrict_ws else limit,
            offset=0 if restrict_ws else offset,
        )
        if restrict_ws:
            all_runs, _ = self.store.list_workflow_runs(limit=200, offset=0)
            scoped_wf_ids = {r.workflow_id for r in all_runs if r.project_id in scoped_proj_ids}
            rows = [
                ev
                for ev in rows
                if (ev.project_id in scoped_proj_ids) or (ev.workflow_id in scoped_wf_ids)
            ][offset : offset + max(1, min(limit, 500))]
        return {
            "scope": clean_scope,
            "active_workspace_root": str(self.workspace_root),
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
        workspace_root: str | None = None,
    ) -> AsyncGenerator[str, None]:
        """Yield SSE frames for live workflow events with safe reconnect catch-up & heartbeats."""
        if workflow_id is not None:
            validate_safe_identifier(workflow_id, "workflow_id")

        ws_key = self._normalize_ws_key(workspace_root) if workspace_root else None
        scoped_wf_ids: set[str] | None = None
        if ws_key and workflow_id is None:
            _, _, _, scoped_proj_ids, _, _ = self._get_workspace_project_sets(
                scope="active", workspace_root=workspace_root
            )
            all_runs, _ = self.store.list_workflow_runs(limit=200, offset=0)
            scoped_wf_ids = {r.workflow_id for r in all_runs if r.project_id in scoped_proj_ids}

        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)
        entry = (workflow_id, ws_key, queue)
        self._stream_subscribers.append(entry)
        try:
            # Catch up recent persisted events unseen since since_event_id
            recent = list(
                reversed(
                    self.store.list_recent_events(
                        workflow_id=workflow_id,
                        limit=80 if scoped_wf_ids is not None else 50,
                        offset=0,
                    )
                )
            )
            if scoped_wf_ids is not None:
                recent = [ev for ev in recent if ev.workflow_id in scoped_wf_ids]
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

    def _build_provider_matrix(
        self,
        *,
        ollama_reachable: bool | None = None,
        installed_ollama_models: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        order = [
            p.value if isinstance(p, ProviderName) else str(p)
            for p in self.settings.model_provider_order
        ]
        configured_list = [p.value for p in self.settings.get_configured_providers()]
        primary = configured_list[0] if configured_list else (order[0] if order else "groq")
        if ollama_reachable is None:
            ollama_reachable = OllamaRuntimeManager.get_instance().is_server_reachable_sync()
        installed_list = list(installed_ollama_models or [])
        gateway = self._resolve_gateway()
        quota_snapshot = (
            gateway.get_provider_quota_snapshot()
            if hasattr(gateway, "get_provider_quota_snapshot")
            else {}
        )
        rows: list[dict[str, Any]] = []
        for idx, pname in enumerate(order):
            penum = ProviderName(pname)
            is_cfg = self.settings.is_provider_configured(penum)
            inference_permitted = (
                bool(self.settings.allow_cloud_inference) if pname != "ollama" else True
            )
            provider_adapter = gateway.get_provider(penum) if hasattr(gateway, "get_provider") else None
            fallback_model: str | None = None
            reachable: bool | None = None
            installed_models: list[str] = []

            if pname == "groq":
                model = self.settings.groq_model
                fallback_model = getattr(self.settings, "groq_fallback_model", "openai/gpt-oss-20b")
                qwen_cfg = bool(self.settings.groq_qwen_api_key)
                cred_summary = (
                    "GROQ_API_KEY configured"
                    + (" + GROQ_QWEN_API_KEY configured" if qwen_cfg else "")
                    if is_cfg
                    else "GROQ_API_KEY not configured"
                )
            elif pname == "gemini":
                model = self.settings.gemini_model
                fallback_model = getattr(self.settings, "gemini_fallback_model", "gemini-3.1-flash-lite")
                cred_summary = "GEMINI_API_KEY configured" if is_cfg else "GEMINI_API_KEY not configured"
            else:
                model = self.settings.ollama_model
                reachable = bool(ollama_reachable)
                installed_models = installed_list
                cred_summary = (
                    f"Local endpoint reachable ({self.settings.ollama_base_url})"
                    if ollama_reachable
                    else f"Local endpoint offline ({self.settings.ollama_base_url})"
                )

            cached_state = None
            cached_detail = None
            fallback_model_state = None
            model_available: bool | None = None
            quota_state = "unknown"
            if pname != "ollama" and provider_adapter is not None and hasattr(provider_adapter, "get_cached_status"):
                try:
                    cached_state, cached_detail = (
                        provider_adapter.get_cached_status(model)
                        if pname in {"groq", "gemini"}
                        else provider_adapter.get_cached_status()
                    )
                    if fallback_model and pname in {"groq", "gemini"}:
                        fallback_model_state, _ = provider_adapter.get_cached_status(fallback_model)
                except Exception:
                    cached_state = None
                if cached_state in {"reachable", "quota_exhausted", "rate_limited"}:
                    reachable = True
                    model_available = True
                elif cached_state == "model_unavailable":
                    reachable = True
                    model_available = False
                elif cached_state in ("invalid_credentials", "unavailable"):
                    reachable = False
            elif pname == "ollama" and is_cfg:
                if ollama_reachable:
                    reachable = True
                    model_available = (
                        True
                        if not installed_models
                        else OllamaRuntimeManager.get_instance().is_model_installed_in_list(
                            model, installed_models
                        )
                    )
                    quota_state = "known_ok" if model_available else "unknown"
                else:
                    reachable = False
                    model_available = False

            last_quota_rec = quota_snapshot.get(pname)
            if cached_state == "quota_exhausted" or (
                isinstance(last_quota_rec, dict)
                and last_quota_rec.get("http_status") == 429
                and float(last_quota_rec.get("retry_after_seconds") or 0) > 65.0
            ):
                quota_state = "exhausted"
            elif cached_state == "rate_limited" or (
                isinstance(last_quota_rec, dict) and last_quota_rec.get("http_status") in (413, 429)
            ):
                quota_state = "rate_limited"
            elif cached_state == "reachable":
                quota_state = "known_ok"

            last_outcome = None
            if isinstance(last_quota_rec, dict):
                last_outcome = {
                    "status": last_quota_rec.get("status"),
                    "http_status": last_quota_rec.get("http_status"),
                    "model": last_quota_rec.get("model"),
                    "retry_after_seconds": last_quota_rec.get("retry_after_seconds"),
                    "quota_scope": (last_quota_rec.get("rate_limit") or {}).get("quota_scope"),
                    "updated_at": last_quota_rec.get("updated_at"),
                }

            if not is_cfg:
                status_label = "Not Configured"
            elif pname == "ollama":
                if not ollama_reachable:
                    status_label = "Offline"
                elif installed_models and not OllamaRuntimeManager.get_instance().is_model_installed_in_list(
                    model, installed_models
                ):
                    status_label = "Model Missing"
                else:
                    status_label = "Reachable"
            elif not inference_permitted:
                status_label = "Disabled (Consent Off)"
            elif cached_state == "reachable":
                status_label = "Reachable"
            elif cached_state == "rate_limited":
                status_label = "Rate Limited"
            elif cached_state == "quota_exhausted":
                status_label = "Quota Exhausted"
            elif cached_state == "invalid_credentials":
                status_label = "Invalid Credentials"
            elif cached_state == "model_unavailable":
                status_label = "Model Unavailable"
            elif cached_state in ("temporarily_unavailable", "degraded", "unavailable"):
                status_label = "Temporarily Unavailable"
            else:
                status_label = "Configured"

            rows.append({
                "provider": pname,
                "priority_rank": idx + 1,
                "is_primary": pname == primary,
                "configured": is_cfg,
                "credentials_configured": is_cfg,
                "inference_permitted": inference_permitted,
                "reachable": reachable,
                "model_available": model_available,
                "quota_state": quota_state,
                "quota_detail": cached_detail,
                "last_outcome": last_outcome,
                "installed_models": installed_models,
                "active_model": model,
                "fallback_model": fallback_model,
                "fallback_model_state": fallback_model_state,
                "status_label": status_label,
                "timeout_seconds": self.settings.get_provider_timeout(pname),
                "credential_status": cred_summary,
                "cloud": pname != "ollama",
                "cloud_consent_enabled": inference_permitted,
                "last_quota": last_quota_rec,
            })
        return rows

    async def _build_provider_matrix_async(self) -> list[dict[str, Any]]:
        ollama_mgr = OllamaRuntimeManager.get_instance()
        ollama_reachable = False
        installed_models: list[str] = []
        try:
            ollama_reachable = await ollama_mgr.is_server_reachable()
            if ollama_reachable:
                installed_models = [str(m) for m in await ollama_mgr.get_installed_models()]
        except Exception:
            ollama_reachable = ollama_mgr.is_server_reachable_sync()
        return self._build_provider_matrix(
            ollama_reachable=ollama_reachable,
            installed_ollama_models=installed_models,
        )

    async def get_safe_settings(self) -> dict[str, Any]:
        """Return safe non-secret TORQ STUDIO runtime settings + provider matrix + Docker."""
        safe = self.settings.get_safe_studio_display()
        docker_health = await DockerHealthManager.get_instance().check_health()
        providers = await self._build_provider_matrix_async()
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
