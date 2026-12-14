"""FastAPI router and mounting helper for TORQ STUDIO Factory Workbench (/api/studio/*)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from torq_code.errors import ProviderUnavailableError
from torq_code.ui.session_store import scrub_secrets
from torq_code.workspace import validate_safe_identifier
from torq_studio.config import StudioSettings
from torq_studio.errors import (
    ApprovalRequiredError,
    ConcurrencyError,
    RetryBudgetExhaustedError,
    StudioError,
    WorkflowError,
    WorkspaceSecurityError,
)
from torq_studio.ui.schemas import (
    StudioAgentToggleRequest,
    StudioApprovalDecisionRequest,
    StudioCreateProjectWorkflowRequest,
    StudioErrorResponse,
    StudioProjectDeleteRequest,
    StudioProjectLifecycleRequest,
    StudioProjectUpdateRequest,
    StudioProviderSettingsRequest,
    StudioProviderTestRequest,
    StudioWorkflowActionRequest,
    StudioWorkspaceSwitchRequest,
)
from torq_studio.ui.service_adapter import StudioWorkbenchService

if TYPE_CHECKING:
    from fastapi import FastAPI

    from torq_studio.orchestration.orchestrator import FactoryOrchestrator


def _safe_id(value: str, label: str) -> str:
    try:
        return validate_safe_identifier(value.strip(), label)
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=StudioErrorResponse(
                detail=str(scrub_secrets(str(exc))),
                error_code="invalid_identifier",
                safe_detail=f"invalid {label}",
            ).model_dump(mode="json"),
        ) from exc


def _raise_studio_http(exc: Exception) -> NoReturn:
    if isinstance(exc, HTTPException):
        raise exc
    if isinstance(exc, ProviderUnavailableError):
        detail_msg = str(scrub_secrets(str(exc)))
        raise HTTPException(
            status_code=503,
            detail=StudioErrorResponse(
                detail=detail_msg,
                error_code="ProviderUnavailable",
                safe_detail="provider unavailable",
            ).model_dump(mode="json"),
        ) from exc
    if isinstance(exc, RetryBudgetExhaustedError):
        detail_msg = str(scrub_secrets(str(exc)))
        raise HTTPException(
            status_code=409,
            detail=StudioErrorResponse(
                detail=detail_msg,
                error_code="RetryBudgetExhausted",
                safe_detail=exc.safe_detail or "retry budget exhausted",
                workflow_id=exc.workflow_id,
                stage=exc.stage,
                extra={
                    "automatic_retries_used": exc.automatic_retries_used,
                    "max_automatic_retries": exc.max_automatic_retries,
                    "manual_retries_used": exc.manual_retries_used,
                    "max_manual_retries": exc.max_manual_retries,
                    "manual_recovery_permitted": exc.manual_recovery_available,
                    "recovery_blocked_reason": exc.recovery_blocked_reason,
                },
            ).model_dump(mode="json"),
        ) from exc
    if isinstance(exc, StudioError):
        detail_msg = str(scrub_secrets(str(exc)))
        safe_l = (exc.safe_detail or "").lower()
        status_code = 400
        error_code = type(exc).__name__
        if exc.safe_detail and "not found" in safe_l:
            status_code = 404
        elif isinstance(exc, ConcurrencyError):
            status_code = 409
            if "active" in safe_l or "already" in safe_l:
                error_code = "ExecutionAlreadyActive"
        elif isinstance(exc, ApprovalRequiredError):
            if "confirmation required" in safe_l:
                status_code = 400
                error_code = "ConfirmationRequired"
            else:
                status_code = 409
                error_code = "HumanApprovalRequired"
        elif isinstance(exc, WorkspaceSecurityError):
            status_code = 403
            if "recovery blocked" in safe_l:
                error_code = "RecoveryBlocked"
        elif exc.safe_detail and any(
            kw in safe_l
            for kw in ("stale", "conflict", "not pending", "invalid transition", "mismatch", "active", "blocked")
        ):
            status_code = 409
            if "recovery blocked" in safe_l:
                error_code = "RecoveryBlocked"
            elif "execution already active" in safe_l:
                error_code = "ExecutionAlreadyActive"
        elif isinstance(exc, WorkflowError) and "not found" in detail_msg.lower():
            status_code = 404
        raise HTTPException(
            status_code=status_code,
            detail=StudioErrorResponse(
                detail=detail_msg,
                error_code=error_code,
                safe_detail=exc.safe_detail,
                workflow_id=getattr(exc, "workflow_id", None),
                stage=getattr(exc, "stage", None),
            ).model_dump(mode="json"),
        ) from exc
    if isinstance(exc, ValueError):
        raise HTTPException(
            status_code=422,
            detail=StudioErrorResponse(
                detail=str(scrub_secrets(str(exc))),
                error_code="ValidationError",
                safe_detail="validation failed",
            ).model_dump(mode="json"),
        ) from exc
    raise HTTPException(
        status_code=500,
        detail=StudioErrorResponse(
            detail="Internal TORQ STUDIO service error.",
            error_code="InternalError",
            safe_detail="internal error",
        ).model_dump(mode="json"),
    ) from exc


def create_studio_router(service: StudioWorkbenchService) -> APIRouter:
    """Create FastAPI router for all TORQ STUDIO Factory Workbench endpoints."""
    router = APIRouter(prefix="/api/studio", tags=["studio-workbench"])

    # ── Overview & Search ────────────────────────────────────────────

    @router.get("/overview")
    async def studio_overview(
        scope: str = Query("all"),
        workspace_root: str | None = Query(None),
    ) -> dict[str, Any]:
        try:
            return await service.get_overview(scope=scope, workspace_root=workspace_root)
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/search")
    async def studio_search(
        q: str = Query(..., min_length=1, max_length=200),
        limit: int = Query(20, ge=1, le=50),
        scope: str = Query("all"),
        workspace_root: str | None = Query(None),
    ) -> dict[str, Any]:
        try:
            return service.search_factory(
                q, limit=limit, scope=scope, workspace_root=workspace_root
            )
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/settings")
    async def studio_settings() -> dict[str, Any]:
        return await service.get_safe_settings()

    @router.post("/settings/provider")
    async def studio_update_provider_settings(
        req: StudioProviderSettingsRequest,
    ) -> dict[str, Any]:
        try:
            return await service.update_provider_settings(req)
        except Exception as exc:
            _raise_studio_http(exc)

    @router.post("/providers/{provider_name}/test")
    async def studio_test_provider(
        provider_name: str, req: StudioProviderTestRequest | None = None
    ) -> dict[str, Any]:
        pname = _safe_id(provider_name, "provider_name")
        payload = req or StudioProviderTestRequest()
        try:
            return await service.test_provider(
                pname, model=payload.model, live=payload.live
            )
        except Exception as exc:
            _raise_studio_http(exc)

    # ── Workspaces & Projects ────────────────────────────────────────

    @router.get("/workspaces/roots")
    async def studio_workspace_roots() -> dict[str, Any]:
        return service.list_authorized_workspace_roots()

    @router.get("/workspaces/active")
    async def studio_active_workspace() -> dict[str, Any]:
        return service.get_active_workspace_context()

    @router.post("/workspaces/switch")
    async def studio_switch_workspace(
        req: StudioWorkspaceSwitchRequest, request: Request
    ) -> dict[str, Any]:
        try:
            cb = getattr(request.app.state, "_activate_workspace_cb", None)
            if callable(cb):
                info = cb(Path(req.path.strip()).resolve(), register_recent=True)
                return {
                    **service.get_active_workspace_context(),
                    "git": info.get("git"),
                }
            return service.set_active_workspace(req.path)
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/projects")
    async def studio_list_projects(
        q: str | None = Query(None, max_length=120),
        scope: str = Query("all"),
        status: str | None = Query(None),
        workspace_root: str | None = Query(None),
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ) -> dict[str, Any]:
        try:
            return service.list_projects(
                query=q,
                scope=scope,
                status=status,
                workspace_root=workspace_root,
                limit=limit,
                offset=offset,
            )
        except Exception as exc:
            _raise_studio_http(exc)

    @router.post("/projects", status_code=201)
    async def studio_create_project(req: StudioCreateProjectWorkflowRequest) -> dict[str, Any]:
        try:
            return await service.create_project_workflow(req)
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/projects/{project_id}")
    async def studio_get_project(project_id: str) -> dict[str, Any]:
        pid = _safe_id(project_id, "project_id")
        try:
            return service.get_project_detail(pid)
        except Exception as exc:
            _raise_studio_http(exc)

    @router.patch("/projects/{project_id}")
    async def studio_update_project(
        project_id: str, req: StudioProjectUpdateRequest
    ) -> dict[str, Any]:
        pid = _safe_id(project_id, "project_id")
        try:
            return service.rename_project(pid, req)
        except Exception as exc:
            _raise_studio_http(exc)

    @router.post("/projects/{project_id}/archive")
    async def studio_archive_project(
        project_id: str, req: StudioProjectLifecycleRequest | None = None
    ) -> dict[str, Any]:
        pid = _safe_id(project_id, "project_id")
        try:
            return service.archive_project(pid, req or StudioProjectLifecycleRequest())
        except Exception as exc:
            _raise_studio_http(exc)

    @router.post("/projects/{project_id}/restore")
    async def studio_restore_project(
        project_id: str, req: StudioProjectLifecycleRequest | None = None
    ) -> dict[str, Any]:
        pid = _safe_id(project_id, "project_id")
        try:
            return service.restore_project(pid, req or StudioProjectLifecycleRequest())
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/projects/{project_id}/deletion-preview")
    async def studio_project_deletion_preview(
        project_id: str,
        expected_workspace_root: str | None = Query(None),
    ) -> dict[str, Any]:
        pid = _safe_id(project_id, "project_id")
        try:
            return service.get_project_deletion_preview(
                pid, expected_workspace_root=expected_workspace_root
            )
        except Exception as exc:
            _raise_studio_http(exc)

    @router.delete("/projects/{project_id}")
    async def studio_delete_project(
        project_id: str,
        mode: str | None = Query(None),
        expected_workspace_root: str | None = Query(None),
        confirm_project_name: str | None = Query(None),
        reason: str | None = Query(None),
        req: StudioProjectDeleteRequest | None = None,
    ) -> dict[str, Any]:
        pid = _safe_id(project_id, "project_id")
        try:
            payload = req or StudioProjectDeleteRequest(
                mode="permanent" if mode == "permanent" else "archive",
                expected_workspace_root=expected_workspace_root,
                confirm_project_name=confirm_project_name,
                reason=reason,
            )
            return service.delete_project(pid, payload)
        except Exception as exc:
            _raise_studio_http(exc)

    # ── Workflows ────────────────────────────────────────────────────

    @router.get("/workflows")
    async def studio_list_workflows(
        project_id: str | None = Query(None),
        status: str | None = Query(None),
        q: str | None = Query(None, max_length=120),
        scope: str = Query("all"),
        workspace_root: str | None = Query(None),
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ) -> dict[str, Any]:
        pid = _safe_id(project_id, "project_id") if project_id else None
        try:
            return service.list_workflows(
                project_id=pid,
                status=status,
                query=q,
                scope=scope,
                workspace_root=workspace_root,
                limit=limit,
                offset=offset,
            )
        except Exception as exc:
            _raise_studio_http(exc)

    @router.post("/workflows", status_code=201)
    async def studio_create_workflow(req: StudioCreateProjectWorkflowRequest) -> dict[str, Any]:
        try:
            return await service.create_project_workflow(req)
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/workflows/{workflow_id}")
    async def studio_get_workflow(workflow_id: str) -> dict[str, Any]:
        wid = _safe_id(workflow_id, "workflow_id")
        try:
            return service.get_workflow_detail(wid)
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/workflows/{workflow_id}/stages/{stage_id}")
    async def studio_get_stage(workflow_id: str, stage_id: str) -> dict[str, Any]:
        wid = _safe_id(workflow_id, "workflow_id")
        sid = _safe_id(stage_id, "stage_id")
        try:
            return service.get_stage_detail(wid, sid)
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/workflows/{workflow_id}/executions/{execution_id}")
    async def studio_get_workflow_execution(
        workflow_id: str,
        execution_id: str,
        workspace_root: str | None = Query(None),
        scope: str = Query("active"),
    ) -> dict[str, Any]:
        wid = _safe_id(workflow_id, "workflow_id")
        eid = _safe_id(execution_id, "execution_id")
        try:
            return service.get_execution_detail(
                eid, workflow_id=wid, workspace_root=workspace_root, scope=scope
            )
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/executions/{execution_id}")
    async def studio_get_execution(
        execution_id: str,
        workflow_id: str | None = Query(None),
        workspace_root: str | None = Query(None),
        scope: str = Query("active"),
    ) -> dict[str, Any]:
        eid = _safe_id(execution_id, "execution_id")
        wid = _safe_id(workflow_id, "workflow_id") if workflow_id else None
        try:
            return service.get_execution_detail(
                eid, workflow_id=wid, workspace_root=workspace_root, scope=scope
            )
        except Exception as exc:
            _raise_studio_http(exc)

    @router.post("/workflows/{workflow_id}/start")
    async def studio_start_workflow(
        workflow_id: str, req: StudioWorkflowActionRequest | None = None
    ) -> dict[str, Any]:
        wid = _safe_id(workflow_id, "workflow_id")
        try:
            return await service.start_workflow(wid, req or StudioWorkflowActionRequest())
        except Exception as exc:
            _raise_studio_http(exc)

    @router.post("/workflows/{workflow_id}/pause")
    async def studio_pause_workflow(
        workflow_id: str, req: StudioWorkflowActionRequest | None = None
    ) -> dict[str, Any]:
        wid = _safe_id(workflow_id, "workflow_id")
        try:
            return service.pause_workflow(wid, req or StudioWorkflowActionRequest())
        except Exception as exc:
            _raise_studio_http(exc)

    @router.post("/workflows/{workflow_id}/resume")
    async def studio_resume_workflow(
        workflow_id: str, req: StudioWorkflowActionRequest | None = None
    ) -> dict[str, Any]:
        wid = _safe_id(workflow_id, "workflow_id")
        try:
            return await service.resume_workflow(wid, req or StudioWorkflowActionRequest())
        except Exception as exc:
            _raise_studio_http(exc)

    @router.post("/workflows/{workflow_id}/cancel")
    async def studio_cancel_workflow(
        workflow_id: str, req: StudioWorkflowActionRequest | None = None
    ) -> dict[str, Any]:
        wid = _safe_id(workflow_id, "workflow_id")
        try:
            return service.cancel_workflow(wid, req or StudioWorkflowActionRequest())
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/workflows/{workflow_id}/stages/{stage_id}/retry-preflight")
    async def studio_stage_retry_preflight(
        workflow_id: str,
        stage_id: str,
    ) -> dict[str, Any]:
        wid = _safe_id(workflow_id, "workflow_id")
        sid = _safe_id(stage_id, "stage_id")
        try:
            return await service.get_stage_retry_preflight(wid, sid)
        except Exception as exc:
            _raise_studio_http(exc)

    @router.post("/workflows/{workflow_id}/stages/{stage_id}/retry")
    async def studio_retry_workflow_stage(
        workflow_id: str,
        stage_id: str,
        req: StudioWorkflowActionRequest | None = None,
    ) -> dict[str, Any]:
        wid = _safe_id(workflow_id, "workflow_id")
        sid = _safe_id(stage_id, "stage_id")
        try:
            return await service.retry_stage(
                wid, sid, req or StudioWorkflowActionRequest()
            )
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/workflows/{workflow_id}/lineage")
    async def studio_workflow_lineage(workflow_id: str) -> dict[str, Any]:
        wid = _safe_id(workflow_id, "workflow_id")
        try:
            return service.get_workflow_lineage(wid)
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/workflows/{workflow_id}/delivery")
    async def studio_workflow_delivery(workflow_id: str) -> dict[str, Any]:
        wid = _safe_id(workflow_id, "workflow_id")
        try:
            return service.get_workflow_delivery(wid)
        except Exception as exc:
            _raise_studio_http(exc)

    @router.post("/workflows/recover")
    async def studio_recover_workflows() -> dict[str, Any]:
        try:
            return service.recover_workflows()
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/failures")
    async def studio_list_failures(
        workflow_id: str | None = Query(None),
        project_id: str | None = Query(None),
        scope: str = Query("all"),
        workspace_root: str | None = Query(None),
        limit: int = Query(100, ge=1, le=500),
    ) -> dict[str, Any]:
        try:
            data = service.list_failures_and_recoveries(
                workflow_id=_safe_id(workflow_id, "workflow_id") if workflow_id else None,
                project_id=_safe_id(project_id, "project_id") if project_id else None,
                scope=scope,
                workspace_root=workspace_root,
                limit=limit,
            )
            return {"failure_records": data["failure_records"]}
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/recoveries")
    async def studio_list_recoveries(
        workflow_id: str | None = Query(None),
        project_id: str | None = Query(None),
        scope: str = Query("all"),
        workspace_root: str | None = Query(None),
        limit: int = Query(100, ge=1, le=500),
    ) -> dict[str, Any]:
        try:
            data = service.list_failures_and_recoveries(
                workflow_id=_safe_id(workflow_id, "workflow_id") if workflow_id else None,
                project_id=_safe_id(project_id, "project_id") if project_id else None,
                scope=scope,
                workspace_root=workspace_root,
                limit=limit,
            )
            return {"recovery_attempts": data["recovery_attempts"]}
        except Exception as exc:
            _raise_studio_http(exc)

    # ── Specialist Agents ────────────────────────────────────────────

    @router.get("/agents")
    async def studio_list_agents() -> dict[str, Any]:
        return service.list_agents()

    @router.get("/agents/{agent_id}")
    async def studio_get_agent(agent_id: str) -> dict[str, Any]:
        aid = _safe_id(agent_id, "agent_id")
        try:
            return service.get_agent_detail(aid)
        except Exception as exc:
            _raise_studio_http(exc)

    @router.post("/agents/{agent_id}/toggle")
    async def studio_toggle_agent(agent_id: str, req: StudioAgentToggleRequest) -> dict[str, Any]:
        aid = _safe_id(agent_id, "agent_id")
        try:
            return service.toggle_agent(aid, req.enabled)
        except Exception as exc:
            _raise_studio_http(exc)

    # ── Human Approvals ──────────────────────────────────────────────

    @router.get("/approvals")
    async def studio_list_approvals(
        workflow_id: str | None = Query(None),
        status: str | None = Query(None),
        scope: str = Query("all"),
        workspace_root: str | None = Query(None),
    ) -> dict[str, Any]:
        wid = _safe_id(workflow_id, "workflow_id") if workflow_id else None
        try:
            return service.list_approvals(
                workflow_id=wid,
                status=status,
                scope=scope,
                workspace_root=workspace_root,
            )
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/approvals/{approval_id}")
    async def studio_get_approval(approval_id: str) -> dict[str, Any]:
        apid = _safe_id(approval_id, "approval_id")
        try:
            return service.get_approval_detail(apid)
        except Exception as exc:
            _raise_studio_http(exc)

    @router.post("/approvals/{approval_id}/approve")
    async def studio_approve_gate(
        approval_id: str, req: StudioApprovalDecisionRequest | None = None
    ) -> dict[str, Any]:
        apid = _safe_id(approval_id, "approval_id")
        try:
            return service.approve_gate(apid, req or StudioApprovalDecisionRequest())
        except Exception as exc:
            _raise_studio_http(exc)

    @router.post("/approvals/{approval_id}/reject")
    async def studio_reject_gate(
        approval_id: str, req: StudioApprovalDecisionRequest | None = None
    ) -> dict[str, Any]:
        apid = _safe_id(approval_id, "approval_id")
        try:
            return service.reject_gate(apid, req or StudioApprovalDecisionRequest())
        except Exception as exc:
            _raise_studio_http(exc)

    @router.post("/approvals/{approval_id}/request-changes")
    async def studio_request_changes_gate(
        approval_id: str, req: StudioApprovalDecisionRequest
    ) -> dict[str, Any]:
        apid = _safe_id(approval_id, "approval_id")
        try:
            return service.request_changes_gate(apid, req)
        except Exception as exc:
            _raise_studio_http(exc)

    # ── Artifacts ────────────────────────────────────────────────────

    @router.get("/artifacts")
    async def studio_list_artifacts(
        project_id: str | None = Query(None),
        workflow_id: str | None = Query(None),
        stage_id: str | None = Query(None),
        agent_id: str | None = Query(None),
        artifact_type: str | None = Query(None),
        approval_status: str | None = Query(None),
        validation_status: str | None = Query(None),
        q: str | None = Query(None, max_length=120),
        latest_only: bool = Query(False),
        scope: str = Query("all"),
        workspace_root: str | None = Query(None),
        limit: int = Query(100, ge=1, le=300),
        offset: int = Query(0, ge=0),
    ) -> dict[str, Any]:
        try:
            return service.list_artifacts(
                project_id=_safe_id(project_id, "project_id") if project_id else None,
                workflow_id=_safe_id(workflow_id, "workflow_id") if workflow_id else None,
                stage_id=_safe_id(stage_id, "stage_id") if stage_id else None,
                agent_id=_safe_id(agent_id, "agent_id") if agent_id else None,
                artifact_type=artifact_type,
                approval_status=approval_status,
                validation_status=validation_status,
                query=q,
                latest_only=latest_only,
                scope=scope,
                workspace_root=workspace_root,
                limit=limit,
                offset=offset,
            )
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/artifacts/{artifact_id}")
    async def studio_get_artifact(
        artifact_id: str,
        version: int | None = Query(None, ge=1),
    ) -> dict[str, Any]:
        aid = _safe_id(artifact_id, "artifact_id")
        try:
            return service.get_artifact_detail(aid, version=version)
        except Exception as exc:
            _raise_studio_http(exc)

    # ── Safe Workspace Explorer, Diffs & Execution Output ────────────

    @router.get("/workspace/tree")
    async def studio_workspace_tree(
        project_id: str | None = Query(None),
        workflow_id: str | None = Query(None),
        path: str = Query(".", max_length=256),
        max_depth: int = Query(4, ge=1, le=6),
    ) -> dict[str, Any]:
        try:
            return service.get_workspace_tree(
                project_id=_safe_id(project_id, "project_id") if project_id else None,
                workflow_id=_safe_id(workflow_id, "workflow_id") if workflow_id else None,
                relative_path=path,
                max_depth=max_depth,
            )
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/workspace/file")
    async def studio_workspace_file(
        path: str = Query(..., min_length=1, max_length=512),
        project_id: str | None = Query(None),
        start_line: int | None = Query(None, ge=1),
        end_line: int | None = Query(None, ge=1),
    ) -> dict[str, Any]:
        try:
            return service.read_workspace_file(
                relative_path=path,
                project_id=_safe_id(project_id, "project_id") if project_id else None,
                start_line=start_line,
                end_line=end_line,
            )
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/workspace/diffs")
    async def studio_workspace_diffs(workflow_id: str = Query(...)) -> dict[str, Any]:
        wid = _safe_id(workflow_id, "workflow_id")
        try:
            return service.get_workspace_diffs(workflow_id=wid)
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/workspace/execution-outputs")
    async def studio_execution_outputs(workflow_id: str = Query(...)) -> dict[str, Any]:
        wid = _safe_id(workflow_id, "workflow_id")
        try:
            return service.get_execution_outputs(workflow_id=wid)
        except Exception as exc:
            _raise_studio_http(exc)

    # ── Execution Monitor & Live Events ──────────────────────────────

    @router.get("/execution/monitor")
    async def studio_execution_monitor(
        workflow_id: str | None = Query(None),
        project_id: str | None = Query(None),
        scope: str = Query("all"),
        workspace_root: str | None = Query(None),
        time_window: str = Query("all"),
    ) -> dict[str, Any]:
        wid = _safe_id(workflow_id, "workflow_id") if workflow_id else None
        pid = _safe_id(project_id, "project_id") if project_id else None
        try:
            return await service.get_execution_monitor(
                workflow_id=wid,
                project_id=pid,
                scope=scope,
                workspace_root=workspace_root,
                time_window=time_window,
            )
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/execution/monitor/drilldown")
    async def studio_execution_monitor_drilldown(
        metric: str = Query(...),
        workflow_id: str | None = Query(None),
        project_id: str | None = Query(None),
        scope: str = Query("all"),
        workspace_root: str | None = Query(None),
        time_window: str = Query("all"),
    ) -> dict[str, Any]:
        wid = _safe_id(workflow_id, "workflow_id") if workflow_id else None
        pid = _safe_id(project_id, "project_id") if project_id else None
        try:
            return service.get_execution_monitor_drilldown(
                metric,
                workflow_id=wid,
                project_id=pid,
                scope=scope,
                workspace_root=workspace_root,
                time_window=time_window,
            )
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/events")
    async def studio_list_events(
        workflow_id: str | None = Query(None),
        project_id: str | None = Query(None),
        event_type: str | None = Query(None),
        scope: str = Query("all"),
        workspace_root: str | None = Query(None),
        limit: int = Query(100, ge=1, le=500),
        offset: int = Query(0, ge=0),
    ) -> dict[str, Any]:
        try:
            return service.list_events(
                workflow_id=_safe_id(workflow_id, "workflow_id") if workflow_id else None,
                project_id=_safe_id(project_id, "project_id") if project_id else None,
                event_type=event_type,
                scope=scope,
                workspace_root=workspace_root,
                limit=limit,
                offset=offset,
            )
        except Exception as exc:
            _raise_studio_http(exc)

    @router.get("/events/stream")
    async def studio_stream_events(
        request: Request,
        workflow_id: str | None = Query(None),
        workspace_root: str | None = Query(None),
        last_event_id: str | None = Query(None),
    ) -> StreamingResponse:
        wid = _safe_id(workflow_id, "workflow_id") if workflow_id else None
        hdr_last = request.headers.get("Last-Event-ID")
        since = last_event_id or hdr_last
        return StreamingResponse(
            service.stream_events(
                workflow_id=wid,
                since_event_id=since,
                workspace_root=workspace_root,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return router


def mount_studio_workbench(
    app: FastAPI,
    *,
    workspace_root: str | Path,
    studio_db_path: Path | None = None,
    studio_settings: StudioSettings | None = None,
    orchestrator: FactoryOrchestrator | None = None,
    allow_studio_repo_root: bool = False,
) -> StudioWorkbenchService:
    """Mount Studio Workbench API routes & static assets onto a FastAPI app cleanly."""
    resolved_settings = studio_settings
    if resolved_settings is None:
        resolved_settings = (
            StudioSettings(studio_db_path=studio_db_path)
            if studio_db_path is not None
            else StudioSettings()
        )
    service = StudioWorkbenchService(
        workspace_root=workspace_root,
        settings=resolved_settings,
        orchestrator=orchestrator,
        allow_studio_repo_root=allow_studio_repo_root,
    )
    app.state.studio_service = service

    static_studio_dir = Path(__file__).parent / "static"
    static_studio_dir.mkdir(parents=True, exist_ok=True)
    app.mount(
        "/studio-assets",
        StaticFiles(directory=str(static_studio_dir)),
        name="studio-assets",
    )

    router = create_studio_router(service)
    app.include_router(router)

    # Ensure HTTPException from Studio endpoints keeps a clean flat JSON envelope
    @app.exception_handler(StudioError)
    async def _studio_error_handler(_request: Request, exc: StudioError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content=StudioErrorResponse(
                detail=str(scrub_secrets(str(exc))),
                error_code=type(exc).__name__,
                safe_detail=exc.safe_detail,
                workflow_id=getattr(exc, "workflow_id", None),
                stage=getattr(exc, "stage", None),
            ).model_dump(mode="json"),
        )

    return service


__all__ = [
    "create_studio_router",
    "mount_studio_workbench",
]
