"""FastAPI backend application for TORQ CODE Web Dashboard."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import hmac
import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
from urllib.parse import urlparse
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from torq_code.agent.checkpoint import RunCheckpointManager, is_resume_intent
from torq_code.agent.controller import AgentController
from torq_code.agent.events import RunEventBroadcaster
from torq_code.agent.memory import CommonKnowledgeBase, ExecutionMode, WorkingMemory
from torq_code.agent.state import EventType, RunPhase, RunState
from torq_code.config import ProviderName, Settings
from torq_code.execution.docker_manager import DockerHealthManager
from torq_code.execution.process import get_subprocess_kwargs, popen_safe, run_command_safe
from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.gateway import ProviderHealth
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.gateway.model_registry import ModelRegistry, ModelSpec
from torq_code.providers.ollama_runtime import OllamaRuntimeManager
from torq_code.tools.registry import create_default_registry
from torq_code.workspace import (
    get_workspace_tree,
    is_binary_file,
    is_excluded_dir,
    is_secret_path,
    is_symlink_or_junction,
    resolve_safe_path,
    validate_safe_identifier,
    validate_workspace_access,
    validate_workspace_write_access,
)
from torq_code.workspace.snapshot import WorkspaceSnapshotManager
from torq_code.ui.session_store import SQLiteSessionStore, scrub_secrets
from torq_code.workspace.watcher import WorkspaceWatcher

logger = logging.getLogger(__name__)


class AttachedFile(BaseModel):
    """File attachment passed from the chat interface."""

    name: str
    path: Optional[str] = None
    content: Optional[str] = None
    size: Optional[int] = None


class TaskRequest(BaseModel):
    """Task submission payload with session, mode, and attachments."""

    run_id: Optional[str] = None
    session_id: str = "session-1"
    task: str
    mode: ExecutionMode = ExecutionMode.AGENT
    offline: bool = False
    preferred_provider: Optional[str] = None
    preferred_model: Optional[str] = None
    preferred_model_key: Optional[str] = None
    max_iterations: int = Field(default=15, ge=1, le=50)
    approve_plan: bool = False
    attached_files: list[AttachedFile] = Field(default_factory=list)

    @field_validator("run_id")
    @classmethod
    def _validate_run_id(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        try:
            return validate_safe_identifier(v, "run_id")
        except Exception as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("session_id")
    @classmethod
    def _validate_session_id(cls, v: str) -> str:
        try:
            return validate_safe_identifier(v, "session_id")
        except Exception as exc:
            raise ValueError(str(exc)) from exc


class KnowledgeEntryRequest(BaseModel):
    """Manual addition to common knowledge base."""

    fact: Optional[str] = None
    note: Optional[str] = None


class SessionCreateRequest(BaseModel):
    """Create a new chat column/thread."""

    session_id: str
    name: str
    mode: ExecutionMode = ExecutionMode.AGENT

    @field_validator("session_id")
    @classmethod
    def _validate_session_id(cls, v: str) -> str:
        try:
            return validate_safe_identifier(v, "session_id")
        except Exception as exc:
            raise ValueError(str(exc)) from exc


class WorkspaceSwitchRequest(BaseModel):
    """Request to change active workspace directory."""

    path: str


class BranchSwitchRequest(BaseModel):
    """Request to change active Git branch."""

    branch: str


class ModelSelectRequest(BaseModel):
    """Request to change active primary model provider and specific model."""

    provider: str
    model_id: Optional[str] = None
    model_key: Optional[str] = None


class FileCreateRequest(BaseModel):
    """Request to create a new file."""

    path: str
    content: str = ""


class DirectoryCreateRequest(BaseModel):
    """Request to create a new directory."""

    path: str


class FileRenameRequest(BaseModel):
    """Request to rename a file or directory."""

    source: str
    target: str


class FileSaveRequest(BaseModel):
    """Request to save edited file content."""

    path: str
    content: str
    run_id: Optional[str] = None

    @field_validator("run_id")
    @classmethod
    def _validate_run_id(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        try:
            return validate_safe_identifier(v, "run_id")
        except Exception as exc:
            raise ValueError(str(exc)) from exc


class ProjectAddRequest(BaseModel):
    """Request to add a project path."""

    path: str


class ProjectCreateRequest(BaseModel):
    """Request to create a new project directory."""

    parent_dir: str
    project_name: str
    set_active: bool = True


class ProjectRemoveRequest(BaseModel):
    """Request to remove a project from recent list."""

    path: str


class OfflineToggleRequest(BaseModel):
    """Request to toggle offline only mode."""

    offline_only: bool


class PrivacyUpdateRequest(BaseModel):
    """Request to update privacy consent settings."""

    allow_cloud_inference: Optional[bool] = None
    allow_cloud_code_context: Optional[bool] = None


def _is_transient_test_workspace(path_str: str) -> bool:
    """Return True only for clearly disposable automated-test temp directories."""
    if not path_str:
        return True
    norm = path_str.replace("\\", "/").lower()
    parts = [p for p in norm.split("/") if p]
    if any(
        p.startswith("pytest-of-")
        or p.startswith("torq_sandbox_")
        or p.startswith("torq_4m_")
        or p.startswith("torq_clean_")
        or p.startswith("torq_final_pkg_")
        or p.startswith("test_ui_")
        or p.startswith("test_sqlite_session_persistenc")
        or p.startswith("test_phase9_")
        for p in parts
    ):
        return True
    import re
    if any(re.fullmatch(r"pytest-\d+", p) for p in parts):
        return True
    if "/torq/qa-runs/" in norm or norm.endswith("/torq/qa-runs"):
        return True
    return False


def _get_projects_file(workspace_root: Optional[str] = None) -> Path:
    """Return persistent projects registry JSON path, isolated during pytest runs."""
    env_override = os.environ.get("TORQ_PROJECTS_FILE")
    if env_override:
        p = Path(env_override)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    if os.environ.get("PYTEST_CURRENT_TEST") and workspace_root:
        meta_dir = Path(workspace_root).resolve() / ".torq"
        meta_dir.mkdir(parents=True, exist_ok=True)
        return meta_dir / "projects.json"
    config_dir = Path.home() / ".torq"
    config_dir.mkdir(parents=True, exist_ok=True)
    return config_dir / "projects.json"


def _dedupe_project_paths(paths: list[str]) -> list[str]:
    """Deduplicate workspace paths preserving order and Windows case-insensitivity."""
    seen: set[str] = set()
    result: list[str] = []
    for raw in paths:
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            resolved = str(Path(raw).resolve())
        except Exception:
            continue
        key = os.path.normcase(resolved)
        if key not in seen:
            seen.add(key)
            result.append(resolved)
    return result


def _load_persisted_projects(initial_ws: str, projects_file: Optional[Path] = None) -> list[str]:
    """Load persistent user project list, filtering missing/transient test paths."""
    initial_res = str(Path(initial_ws).resolve())
    is_pytest = bool(os.environ.get("PYTEST_CURRENT_TEST"))
    target_file = projects_file or _get_projects_file(initial_res)
    loaded: list[str] = []
    dirty = False
    try:
        if target_file.exists():
            data = json.loads(target_file.read_text(encoding="utf-8"))
            if isinstance(data, list):
                for p in data:
                    if not isinstance(p, str):
                        dirty = True
                        continue
                    if not is_pytest and _is_transient_test_workspace(p):
                        dirty = True
                        continue
                    try:
                        p_obj = Path(p).resolve()
                        if p_obj.exists() and p_obj.is_dir():
                            loaded.append(str(p_obj))
                        else:
                            dirty = True
                    except Exception:
                        dirty = True
    except Exception as e:
        logger.warning("Could not load persisted projects: %s", e)

    deduped = _dedupe_project_paths(loaded)
    initial_key = os.path.normcase(initial_res)
    if (is_pytest or not _is_transient_test_workspace(initial_res)) and all(
        os.path.normcase(p) != initial_key for p in deduped
    ):
        if Path(initial_res).exists() and Path(initial_res).is_dir():
            deduped.insert(0, initial_res)
            dirty = True

    if dirty and deduped:
        _save_persisted_projects(deduped, projects_file=target_file)

    return deduped or [initial_res]


def _save_persisted_projects(projects: list[str], projects_file: Optional[Path] = None, workspace_root: Optional[str] = None) -> None:
    """Save persistent project list to disk, excluding transient test directories in production."""
    is_pytest = bool(os.environ.get("PYTEST_CURRENT_TEST"))
    try:
        f = projects_file or _get_projects_file(workspace_root)
        f.parent.mkdir(parents=True, exist_ok=True)
        filtered = projects if is_pytest else [p for p in projects if not _is_transient_test_workspace(p)]
        deduped = _dedupe_project_paths(filtered)[:15]
        tmp_f = f.with_suffix(".tmp")
        tmp_f.write_text(json.dumps(deduped, indent=2), encoding="utf-8")
        tmp_f.replace(f)
    except Exception as e:
        logger.warning("Could not persist projects: %s", e)


_TK_PICKER_SCRIPT = """
import sys
from pathlib import Path
import tkinter as tk
from tkinter import filedialog

init_dir = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else str(Path.cwd())
root = tk.Tk()
root.withdraw()
try:
    root.wm_attributes("-topmost", 1)
    root.focus_force()
except Exception:
    pass
folder = filedialog.askdirectory(initialdir=init_dir, title="TORQ STUDIO — Select Project Folder")
root.destroy()
if folder:
    sys.stdout.write(str(Path(folder).resolve()))
"""


def _pick_directory_native(initial_dir: Optional[str] = None) -> Optional[str]:
    """Launch native OS directory picker dialog safely in an isolated Python process."""
    target_init = initial_dir or str(Path.cwd())
    try:
        kwargs = get_subprocess_kwargs(detached=False)
        proc = subprocess.run(
            [sys.executable, "-c", _TK_PICKER_SCRIPT, target_init],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=120.0,
            **kwargs,
        )
        if proc.returncode != 0:
            err_detail = (proc.stderr or "").strip() or f"Picker exited with code {proc.returncode}"
            raise RuntimeError(err_detail)
        selected = (proc.stdout or "").strip()
        return str(Path(selected).resolve()) if selected else None
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Native folder dialog timed out.") from exc
    except Exception as e:
        logger.warning("Native directory picker failed: %s", e)
        raise


def _get_git_info(workspace_dir: str) -> dict[str, Any]:
    """Retrieve current branch and available local branches safely without spawning subprocesses."""
    ws_path = Path(workspace_dir)
    git_dir = ws_path / ".git"

    if not git_dir.exists():
        return {
            "is_git": False,
            "branch": "local",
            "branches": ["local"],
        }

    try:
        # Support worktrees where .git is a file containing "gitdir: ..."
        actual_git_dir = git_dir
        if git_dir.is_file():
            content = git_dir.read_text(encoding="utf-8", errors="ignore").strip()
            if content.startswith("gitdir:"):
                gitdir_target = content[7:].strip()
                target_p = Path(gitdir_target)
                actual_git_dir = target_p if target_p.is_absolute() else (ws_path / target_p).resolve()

        if actual_git_dir.is_dir():
            branch = "main"
            head_file = actual_git_dir / "HEAD"
            if head_file.is_file():
                head_content = head_file.read_text(encoding="utf-8", errors="ignore").strip()
                if head_content.startswith("ref: refs/heads/"):
                    branch = head_content[16:].strip()
                elif head_content:
                    branch = head_content[:8].strip()

            branches_set: set[str] = set()
            if branch:
                branches_set.add(branch)

            # Discover local branches from refs/heads
            heads_dir = actual_git_dir / "refs" / "heads"
            if heads_dir.is_dir():
                for ref_path in heads_dir.rglob("*"):
                    if ref_path.is_file():
                        branches_set.add(ref_path.relative_to(heads_dir).as_posix())

            # Also check packed-refs
            packed_refs = actual_git_dir / "packed-refs"
            if packed_refs.is_file():
                for line in packed_refs.read_text(encoding="utf-8", errors="ignore").splitlines():
                    line = line.strip()
                    if line and not line.startswith(("#", "^")):
                        parts = line.split()
                        if len(parts) >= 2 and parts[1].startswith("refs/heads/"):
                            branches_set.add(parts[1][11:].strip())

            branch_list = sorted(list(branches_set)) if branches_set else [branch]
            return {
                "is_git": True,
                "branch": branch,
                "branches": branch_list,
            }
    except Exception as e:
        logger.debug("Pure Python git read failed for %s: %s; falling back to safe subprocess", workspace_dir, e)

    # Subprocess fallback only if filesystem read encountered an unexpected edge case
    try:
        res_branch = run_command_safe(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=workspace_dir,
            timeout=2.0,
        )
        if res_branch.returncode == 0 and res_branch.stdout.strip():
            branch = res_branch.stdout.strip()
            res_branches = run_command_safe(
                ["git", "branch", "--list", "--format=%(refname:short)"],
                cwd=workspace_dir,
                timeout=2.0,
            )
            branches_raw = res_branches.stdout.split() if res_branches.returncode == 0 else [branch]
            return {
                "is_git": True,
                "branch": branch,
                "branches": branches_raw or [branch],
            }
    except Exception:
        pass

    return {
        "is_git": False,
        "branch": "local",
        "branches": ["local"],
    }


def create_ui_app(
    workspace_root: str,
    settings: Optional[Settings] = None,
    session_db_path: Optional[Path] = None,
    projects_file: Optional[Path] = None,
    studio_db_path: Optional[Path] = None,
    studio_settings: Optional[Any] = None,
    studio_orchestrator: Optional[Any] = None,
) -> FastAPI:
    """Factory creating the FastAPI Web Dashboard app."""
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        startup_tasks: list[asyncio.Task[Any]] = []
        # Asynchronously verify or launch Ollama background service without blocking startup
        try:
            startup_tasks.append(asyncio.create_task(OllamaRuntimeManager.get_instance().ensure_running(timeout=4.0)))
        except Exception as e:
            logger.warning("Ollama background launch task error: %s", e)

        # Asynchronously verify Docker health and auto-detect context non-blocking
        try:
            startup_tasks.append(asyncio.create_task(DockerHealthManager.get_instance().check_health(force_refresh=True)))
        except Exception as e:
            logger.warning("Docker health startup check error: %s", e)

        # Start real-time filesystem watcher for active workspace
        try:
            WorkspaceWatcher.get_instance().start(state_store["ws_root"])
        except Exception as e:
            logger.warning("Failed to start initial workspace watcher: %s", e)

        yield

        # Cancel any still-running background tasks cleanly before closing resources
        for bg_task in startup_tasks:
            if not bg_task.done():
                bg_task.cancel()
        if startup_tasks:
            await asyncio.gather(*startup_tasks, return_exceptions=True)

        # Cleanup persistent ModelGateway HTTP clients on shutdown
        try:
            await shared_gateway.aclose()
        except Exception:
            pass

        # Cleanup watcher and per-app listener on shutdown
        try:
            watcher = WorkspaceWatcher.get_instance()
            watcher.remove_listener(_on_fs_change)
            watcher.stop()
        except Exception:
            pass

        # Cleanup background Ollama process if started by TORQ
        try:
            OllamaRuntimeManager.get_instance().stop_background_process()
        except Exception:
            pass

        # Cleanup Studio Workbench background workflow tasks & listeners
        studio_svc = getattr(app.state, "studio_service", None)
        if studio_svc is not None:
            try:
                studio_svc.shutdown()
            except Exception:
                pass

    app = FastAPI(title="TORQ STUDIO Dashboard", version="0.1.0", lifespan=lifespan)
    static_dir = Path(__file__).parent / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
    settings_injected = settings is not None
    settings = settings or Settings()
    app.state.settings = settings
    shared_gateway = ModelGateway(settings)

    def _resolve_live_settings() -> Settings:
        """Use explicitly injected app settings when provided, else load current env/.env."""
        return settings.model_copy() if settings_injected else Settings()
    app.state.gateway = shared_gateway
    api_token = os.environ.get("TORQ_API_TOKEN") or secrets.token_urlsafe(32)
    app.state.api_token = api_token

    def _require_safe_id(value: str, label: str = "identifier") -> str:
        try:
            return validate_safe_identifier(value, label)
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    def _extract_host_only(raw_host: str) -> str:
        host_val = (raw_host or "").strip().lower()
        if not host_val:
            return ""
        if host_val.startswith("["):
            end_idx = host_val.find("]")
            if end_idx != -1:
                return host_val[: end_idx + 1]
            return host_val
        return host_val.split(":", 1)[0]

    _TRUSTED_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]", "testserver"}
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:8000", "http://localhost:8000"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-TORQ-Token", "Authorization"],
    )

    @app.middleware("http")
    async def local_api_security_middleware(request: Request, call_next):
        """Enforce localhost origin checks, per-server API token, and browser security headers."""
        host_header = _extract_host_only(request.headers.get("host") or "")
        if host_header and host_header not in _TRUSTED_LOCAL_HOSTS:
            return JSONResponse(status_code=403, content={"detail": "Untrusted Host header."})

        path = request.url.path
        _PUBLIC_GET_API_PATHS = {"/api/status", "/api/models", "/api/docker/status"}
        if path.startswith("/api"):
            origin = request.headers.get("origin")
            if origin:
                parsed_origin = urlparse(origin)
                origin_host = (parsed_origin.hostname or "").lower()
                if origin_host not in {"127.0.0.1", "localhost", "::1"}:
                    return JSONResponse(
                        status_code=403,
                        content={"detail": f"Cross-origin request from '{origin}' blocked."},
                    )

            referer = request.headers.get("referer")
            if referer and not origin:
                parsed_ref = urlparse(referer)
                ref_host = (parsed_ref.hostname or "").lower()
                if ref_host and ref_host not in {"127.0.0.1", "localhost", "::1", "testserver"}:
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "Untrusted cross-origin Referer blocked."},
                    )

            if request.method in ("POST", "PUT", "PATCH", "DELETE"):
                header_token = request.headers.get("X-TORQ-Token") or ""
                if not header_token:
                    auth_header = request.headers.get("Authorization") or ""
                    if auth_header.lower().startswith("bearer "):
                        header_token = auth_header[7:].strip()
                if not header_token or not hmac.compare_digest(header_token, api_token):
                    return JSONResponse(
                        status_code=401,
                        content={"detail": "Missing or invalid X-TORQ-Token for writable API operation."},
                    )
            elif request.method == "GET" and path not in _PUBLIC_GET_API_PATHS:
                req_token = request.headers.get("X-TORQ-Token") or ""
                if not req_token:
                    auth_header = request.headers.get("Authorization") or ""
                    if auth_header.lower().startswith("bearer "):
                        req_token = auth_header[7:].strip()
                if not req_token:
                    req_token = request.query_params.get("token") or request.cookies.get("torq_api_session") or ""
                if not req_token or not hmac.compare_digest(req_token, api_token):
                    return JSONResponse(
                        status_code=401,
                        content={"detail": "Missing or invalid authentication token for sensitive API read."},
                    )

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response
    
    initial_ws_resolved = str(Path(workspace_root).resolve())
    resolved_projects_file = projects_file or _get_projects_file(initial_ws_resolved)
    persisted_projects = _load_persisted_projects(initial_ws_resolved, projects_file=resolved_projects_file)

    # Mutable state for active workspace, provider preference, and execution tracking
    state_store = {
        "ws_root": initial_ws_resolved,
        "recent_workspaces": persisted_projects,
        "preferred_provider": None,
        "offline_only": False,
        "allow_cloud_inference": settings.allow_cloud_inference,
        "allow_cloud_code_context": settings.allow_cloud_code_context,
        "active_run_id": None,
    }
    app.state.state_store = state_store

    # Active running tasks registry for instant cancellation
    active_runs: dict[str, dict[str, Any]] = {}

    # Real-time workspace filesystem subscriber queues
    workspace_subscribers: list[asyncio.Queue] = []

    def _on_fs_change(event_data: dict[str, Any]) -> None:
        for q in list(workspace_subscribers):
            try:
                q.put_nowait(event_data)
            except Exception:
                pass

    WorkspaceWatcher.get_instance().add_listener(_on_fs_change)

    # Initialize Knowledge Base
    def _get_knowledge_base() -> CommonKnowledgeBase:
        torq_meta_dir = Path(state_store["ws_root"]) / ".torq"
        torq_meta_dir.mkdir(parents=True, exist_ok=True)
        kb_file = torq_meta_dir / "knowledge_base.json"
        if kb_file.exists():
            try:
                return CommonKnowledgeBase.model_validate_json(kb_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        kb = CommonKnowledgeBase(project_name=Path(state_store["ws_root"]).name)
        readme = Path(state_store["ws_root"]) / "README.md"
        if readme.exists():
            try:
                lines = readme.read_text(encoding="utf-8", errors="replace").splitlines()
                first_lines = [l.strip() for l in lines[:5] if l.strip() and not l.strip().startswith("#")]
                if first_lines:
                    kb.add_global_fact(f"Workspace context: {first_lines[0]}")
            except Exception:
                pass
        return kb

    def _save_knowledge_base(kb: CommonKnowledgeBase) -> None:
        try:
            torq_meta_dir = Path(state_store["ws_root"]) / ".torq"
            torq_meta_dir.mkdir(parents=True, exist_ok=True)
            kb_file = torq_meta_dir / "knowledge_base.json"
            tmp_kb = torq_meta_dir / "knowledge_base.tmp"
            safe_kb = scrub_secrets(kb.model_dump(mode="json"))
            tmp_kb.write_text(json.dumps(safe_kb, indent=2), encoding="utf-8")
            tmp_kb.replace(kb_file)
        except Exception as e:
            logger.warning("Failed to persist knowledge base: %s", e)

    # Durable local SQLite Sessions Store scoped by workspace_root
    session_store = SQLiteSessionStore(db_path=session_db_path)

    def _default_session() -> dict[str, Any]:
        return {
            "id": "session-1",
            "name": "Session 1",
            "mode": ExecutionMode.AGENT.value,
            "working_memory": None,
            "history": [],
            "task_history": [],
            "last_run_id": None,
            "checkpoint_id": None,
        }

    def _load_sessions_for_ws(ws_root_path: str) -> dict[str, dict[str, Any]]:
        loaded = session_store.load_workspace_sessions(ws_root_path)
        if not loaded:
            s1 = _default_session()
            loaded = {"session-1": s1}
            session_store.save_session(ws_root_path, s1)
        return loaded

    def _persist_session(sid: str) -> None:
        if sid in sessions_store:
            session_store.save_session(state_store["ws_root"], sessions_store[sid])

    sessions_store: dict[str, dict[str, Any]] = _load_sessions_for_ws(initial_ws_resolved)
    for sid in sessions_store:
        try:
            cp = RunCheckpointManager.get_latest_paused_checkpoint(initial_ws_resolved, sid)
            if cp and WorkspaceSnapshotManager.snapshot_exists(cp.run_id, initial_ws_resolved):
                state_store["last_paused_run_id"] = cp.run_id
                break
        except Exception:
            pass

    @app.get("/", response_class=HTMLResponse)
    async def get_index() -> HTMLResponse:
        """Serve the dashboard web UI with injected CSRF token and HttpOnly session cookie."""
        html_file = Path(__file__).parent / "index.html"
        if not html_file.exists():
            content = "<h1>TORQ STUDIO</h1>"
        else:
            content = html_file.read_text(encoding="utf-8").replace("__TORQ_API_TOKEN__", api_token, 1)
        resp = HTMLResponse(content=content)
        resp.set_cookie(
            key="torq_api_session",
            value=api_token,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return resp

    @app.get("/api/status")
    async def get_status(probe: bool = Query(False, description="Optionally probe cloud provider metadata")) -> dict[str, Any]:
        """Return system readiness, real configuration, provider availability, git info, and sandbox health."""
        live_settings = _resolve_live_settings()
        ws_path_obj = Path(state_store["ws_root"])
        ws_accessible = ws_path_obj.exists() and ws_path_obj.is_dir()
        ws_writable = bool(ws_accessible and os.access(ws_path_obj, os.W_OK))
        kb = _get_knowledge_base() if ws_accessible else CommonKnowledgeBase(project_name=ws_path_obj.name)
        git_info = _get_git_info(state_store["ws_root"]) if ws_accessible else {"is_git": False, "branch": "unavailable", "branches": []}
        docker_mgr = DockerHealthManager.get_instance()
        docker_status = await docker_mgr.check_health()

        # Check Ollama actual reachability & installed models using runtime manager
        ollama_mgr = OllamaRuntimeManager.get_instance()
        ollama_reachable = await ollama_mgr.is_server_reachable()
        ollama_installed_models: list[str] = []
        ollama_has_model = False

        if ollama_reachable:
            installed = await ollama_mgr.get_installed_models()
            ollama_installed_models = [str(m) for m in installed]
            ollama_has_model = ollama_mgr.is_model_installed_in_list(live_settings.ollama_model, installed)

        gemini_configured = live_settings.is_provider_configured(ProviderName.GEMINI)
        groq_configured = live_settings.is_provider_configured(ProviderName.GROQ)

        groq_prov = shared_gateway._providers[ProviderName.GROQ]
        gemini_prov = shared_gateway._providers[ProviderName.GEMINI]

        cloud_probes: dict[str, str] = {}
        model_status_map: dict[str, str] = {}
        if probe:
            if groq_configured:
                try:
                    groq_health = await groq_prov.health_check()
                    cloud_probes["groq"] = groq_health.value
                    # Probe Qwen model status without consuming tokens when separately configured
                    if live_settings.groq_qwen_api_key and hasattr(groq_prov, "probe_status"):
                        qwen_state, _ = await groq_prov.probe_status(live_settings.groq_qwen_model, force=True)
                        model_status_map["groq_qwen_3_8_27b"] = qwen_state
                    gpt_cached, _ = groq_prov.get_cached_status(live_settings.groq_model) if hasattr(groq_prov, "get_cached_status") else (groq_health.value, None)
                    model_status_map["groq_gpt_oss_120b"] = groq_health.value if groq_health != ProviderHealth.HEALTHY else (
                        "quota_exhausted" if gpt_cached == "quota_exhausted" else "reachable"
                    )
                except Exception:
                    cloud_probes["groq"] = "error"
            if gemini_configured:
                try:
                    if hasattr(gemini_prov, "probe_status"):
                        gem_state, _ = await gemini_prov.probe_status(force=True)
                        cloud_probes["gemini"] = gem_state
                    else:
                        gem_health = await gemini_prov.health_check()
                        cloud_probes["gemini"] = gem_health.value
                except Exception:
                    cloud_probes["gemini"] = "error"
        else:
            if gemini_configured and hasattr(gemini_prov, "get_cached_status"):
                gem_cached, _ = gemini_prov.get_cached_status()
                cloud_probes["gemini"] = gem_cached
            if groq_configured and hasattr(groq_prov, "get_cached_status"):
                gpt_cached, _ = groq_prov.get_cached_status(live_settings.groq_model)
                qwen_cached, _ = groq_prov.get_cached_status(live_settings.groq_qwen_model)
                model_status_map["groq_gpt_oss_120b"] = gpt_cached
                model_status_map["groq_qwen_3_8_27b"] = qwen_cached
                cloud_probes["groq"] = gpt_cached

        if gemini_configured:
            model_status_map["gemini_3_8_flash"] = cloud_probes.get("gemini", "configured")

        # Determine effective active provider (avoid selecting quota-exhausted Gemini as default when Groq is available)
        gem_state_eff = cloud_probes.get("gemini", "configured")
        if state_store.get("offline_only"):
            active_prov = "ollama"
        elif state_store.get("preferred_provider"):
            active_prov = state_store["preferred_provider"]
        elif gemini_configured and gem_state_eff not in {"quota_exhausted", "invalid_credentials", "model_unavailable"}:
            active_prov = "gemini"
        elif groq_configured:
            active_prov = "groq"
        elif gemini_configured:
            active_prov = "gemini"
        else:
            active_prov = "ollama"

        provider_order = [
            p.value if hasattr(p, "value") else str(p)
            for p in (live_settings.model_provider_order if isinstance(live_settings.model_provider_order, list) else [live_settings.model_provider_order])
        ]
        safe_models = [
            spec.to_safe_dict(
                live_settings,
                ollama_reachable=ollama_reachable,
                installed_ollama_models=ollama_installed_models,
                provider_status=model_status_map.get(spec.key),
            )
            for spec in ModelRegistry.get_all_models(live_settings)
        ]

        return {
            "workspace_root": state_store["ws_root"],
            "workspace_name": ws_path_obj.name,
            "workspace_health": {
                "accessible": ws_accessible,
                "writable": ws_writable,
                "path": state_store["ws_root"],
            },
            "recent_workspaces": state_store["recent_workspaces"],
            "git": git_info,
            "offline_only": state_store.get("offline_only", False),
            "active_run_id": state_store.get("active_run_id"),
            "is_executing": state_store.get("active_run_id") is not None,
            "api_health": {
                "status": "healthy",
                "version": "0.1.0",
                "auth_protected": True,
            },
            "providers": {
                "gemini": gemini_configured,
                "groq": groq_configured,
                "ollama": ollama_reachable,
            },
            "provider_details": {
                "gemini": {
                    "configured": gemini_configured,
                    "status": cloud_probes.get("gemini") or ("configured" if gemini_configured else "not_configured"),
                    "model": live_settings.gemini_model,
                    "thinking_level": live_settings.gemini_thinking_level.value,
                },
                "groq": {
                    "configured": groq_configured,
                    "qwen_configured": bool(live_settings.groq_qwen_api_key),
                    "status": cloud_probes.get("groq") or ("configured" if groq_configured else "not_configured"),
                    "model": live_settings.groq_model,
                    "qwen_model": live_settings.groq_qwen_model,
                },
                "ollama": {
                    "configured": True,
                    "reachable": ollama_reachable,
                    "model_available": ollama_has_model,
                    "status": "operational" if ollama_has_model else ("reachable" if ollama_reachable else "offline"),
                    "model": live_settings.ollama_model,
                    "installed_models": ollama_installed_models,
                    "executable_found": ollama_mgr.find_ollama_executable() is not None,
                    "url": live_settings.ollama_base_url,
                },
            },
            "provider_order": provider_order,
            "models": safe_models,
            "limits": {
                "max_agent_iterations": live_settings.max_agent_iterations,
                "max_repair_attempts": live_settings.max_repair_attempts,
                "model_request_timeout_seconds": live_settings.model_request_timeout_seconds,
                "tool_timeout_seconds": live_settings.tool_timeout_seconds,
                "max_file_read_bytes": live_settings.max_file_read_bytes,
            },
            "active_provider": active_prov,
            "cloud_inference": state_store.get("allow_cloud_inference", live_settings.allow_cloud_inference),
            "cloud_code_context": state_store.get("allow_cloud_code_context", live_settings.allow_cloud_code_context),
            "active_model": state_store.get("preferred_model") or (
                live_settings.ollama_model if active_prov == "ollama" else (
                    live_settings.gemini_model if active_prov == "gemini" else live_settings.groq_model
                )
            ),
            "preferred_provider": state_store.get("preferred_provider"),
            "preferred_model": state_store.get("preferred_model"),
            "preferred_model_key": state_store.get("preferred_model_key"),
            "docker_sandbox": docker_status,
            "knowledge_base": {
                "facts_count": len(kb.global_facts),
                "notes_count": len(kb.architecture_notes),
            },
        }

    @app.get("/api/docker/status")
    async def get_docker_status_endpoint() -> dict[str, Any]:
        """Return detailed Docker engine and sandbox image readiness status."""
        docker_mgr = DockerHealthManager.get_instance()
        return await docker_mgr.check_health(force_refresh=True)

    @app.post("/api/docker/start")
    async def start_docker_desktop_endpoint() -> dict[str, Any]:
        """Trigger background startup of Docker Desktop if installed but stopped."""
        docker_mgr = DockerHealthManager.get_instance()
        started = await docker_mgr.try_start_docker_desktop()
        status = await docker_mgr.check_health(force_refresh=True)
        return {"success": started, "status": status}

    @app.post("/api/docker/verify")
    async def verify_docker_sandbox_endpoint() -> dict[str, Any]:
        """Run harmless non-destructive verification probe inside sandbox."""
        docker_mgr = DockerHealthManager.get_instance()
        ok, msg = await docker_mgr.run_harmless_verification_job()
        return {"success": ok, "message": msg}

    @app.post("/api/workspace/pick-folder")
    async def pick_folder_endpoint() -> dict[str, Any]:
        """Invoke native OS directory picker dialog safely in an isolated subprocess."""
        try:
            folder = await asyncio.to_thread(_pick_directory_native, state_store.get("ws_root"))
            if folder:
                p = Path(folder).resolve()
                _validate_workspace_target(p, folder)
                return {"canceled": False, "path": str(p), "name": p.name}
            return {"canceled": True, "path": None}
        except HTTPException as he:
            return {"canceled": True, "path": None, "error": str(he.detail)}
        except Exception as e:
            return {"canceled": True, "path": None, "error": str(e)}

    @app.get("/api/projects")
    async def get_projects() -> dict[str, Any]:
        """Return list of registered/recent projects with active status and git info."""
        active_ws = state_store["ws_root"]
        active_key = os.path.normcase(str(Path(active_ws).resolve()))
        projects = []
        for p in state_store["recent_workspaces"]:
            p_path = Path(p)
            exists = p_path.exists() and p_path.is_dir()
            git_info = _get_git_info(p) if exists else {"is_git": False, "branch": "local"}
            projects.append({
                "name": p_path.name,
                "path": str(p),
                "is_active": os.path.normcase(str(p_path.resolve())) == active_key,
                "git_branch": git_info.get("branch", "local"),
                "exists": exists,
            })
        return {
            "projects": projects,
            "active_project": Path(active_ws).name,
            "active_workspace": active_ws,
        }

    def _validate_workspace_target(target: Path, raw_input: str) -> None:
        if not target.exists() or not target.is_dir():
            raise HTTPException(status_code=400, detail=f"Directory '{raw_input}' does not exist or is inaccessible.")
        if target == target.parent:
            raise HTTPException(status_code=400, detail="Cannot open filesystem root as a TORQ workspace.")
        if is_secret_path(target) or is_symlink_or_junction(target):
            raise HTTPException(status_code=403, detail=f"Workspace target '{raw_input}' violates security policy.")

    def _activate_workspace(target: Path, *, register_recent: bool = True) -> dict[str, Any]:
        """Atomically switch active workspace, watcher, persisted projects, and SQLite sessions."""
        if state_store.get("active_run_id"):
            raise HTTPException(
                status_code=409,
                detail="Cannot switch workspace while an agent task is actively running. Pause or stop it first.",
            )

        _validate_workspace_target(target, str(target))
        target_str = str(target.resolve())

        for sid in list(sessions_store):
            _persist_session(sid)

        state_store["ws_root"] = target_str
        state_store["last_paused_run_id"] = None

        if register_recent:
            target_key = os.path.normcase(target_str)
            cleaned = [p for p in state_store["recent_workspaces"] if os.path.normcase(str(Path(p).resolve())) != target_key]
            cleaned.insert(0, target_str)
            state_store["recent_workspaces"] = cleaned[:15]
            _save_persisted_projects(state_store["recent_workspaces"], projects_file=resolved_projects_file, workspace_root=target_str)

        WorkspaceWatcher.get_instance().switch_workspace(target_str)
        _on_fs_change({"event": "workspace_switched", "workspace_root": target_str})

        sessions_store.clear()
        sessions_store.update(_load_sessions_for_ws(target_str))

        studio_svc = getattr(app.state, "studio_service", None)
        if studio_svc is not None and hasattr(studio_svc, "set_active_workspace"):
            studio_svc.set_active_workspace(target_str)

        return {
            "workspace_root": target_str,
            "workspace_name": Path(target_str).name,
            "git": _get_git_info(target_str),
        }

    app.state._activate_workspace_cb = _activate_workspace

    @app.post("/api/projects/add")
    async def add_project(req: ProjectAddRequest) -> dict[str, Any]:
        """Add an existing project folder and switch to it cleanly."""
        target = Path(req.path).resolve()
        info = _activate_workspace(target, register_recent=True)
        return {
            "status": "added",
            "active_project": info["workspace_name"],
            "active_workspace": info["workspace_root"],
            "git": info["git"],
        }

    @app.post("/api/projects/create")
    async def create_project_endpoint(req: ProjectCreateRequest) -> dict[str, Any]:
        """Create a new project directory under parent_dir and register as active workspace."""
        parent = Path(req.parent_dir).resolve()
        _validate_workspace_target(parent, req.parent_dir)

        clean_name = req.project_name.strip()
        if (
            not clean_name
            or clean_name in (".", "..")
            or any(c in clean_name for c in '<>:"/\\|?*')
            or ".." in clean_name
        ):
            raise HTTPException(status_code=400, detail="Invalid project name. Avoid special characters and path traversal.")

        target = (parent / clean_name).resolve()
        if is_secret_path(target) or clean_name.lower() in {".torq", ".git", ".venv", ".ssh"}:
            raise HTTPException(status_code=403, detail=f"Project name '{clean_name}' is reserved or restricted.")

        if target.exists():
            raise HTTPException(
                status_code=409,
                detail=f"Directory '{target}' already exists. Choose another name or open it directly.",
            )

        if state_store.get("active_run_id") and req.set_active:
            raise HTTPException(
                status_code=409,
                detail="Cannot activate new project while an agent task is actively running.",
            )

        try:
            target.mkdir(parents=False, exist_ok=False)
            readme = target / "README.md"
            readme.write_text(f"# {clean_name}\n\nProject initialized with TORQ STUDIO.\n", encoding="utf-8")
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to create directory: {e}")

        target_str = str(target)
        if req.set_active:
            info = _activate_workspace(target, register_recent=True)
            git_branch = info["git"]["branch"]
        else:
            target_key = os.path.normcase(target_str)
            cleaned = [p for p in state_store["recent_workspaces"] if os.path.normcase(str(Path(p).resolve())) != target_key]
            cleaned.insert(0, target_str)
            state_store["recent_workspaces"] = cleaned[:15]
            _save_persisted_projects(state_store["recent_workspaces"], projects_file=resolved_projects_file, workspace_root=state_store["ws_root"])
            git_branch = _get_git_info(target_str)["branch"]

        return {
            "status": "created",
            "project": {
                "name": target.name,
                "path": target_str,
                "git_branch": git_branch,
                "is_active": req.set_active,
            },
            "active_workspace": state_store["ws_root"],
        }

    @app.delete("/api/projects")
    async def remove_project(req: ProjectRemoveRequest) -> dict[str, Any]:
        """Remove a project from recent list without deleting any files on disk."""
        target_key = os.path.normcase(str(Path(req.path).resolve()))
        matched_idx = next(
            (i for i, p in enumerate(state_store["recent_workspaces"]) if os.path.normcase(str(Path(p).resolve())) == target_key),
            None,
        )
        if matched_idx is not None:
            if len(state_store["recent_workspaces"]) > 1:
                removed_path = state_store["recent_workspaces"].pop(matched_idx)
                active_key = os.path.normcase(str(Path(state_store["ws_root"]).resolve()))
                if active_key == target_key:
                    next_target = Path(state_store["recent_workspaces"][0])
                    if next_target.exists() and next_target.is_dir():
                        _activate_workspace(next_target, register_recent=False)
                _save_persisted_projects(state_store["recent_workspaces"], projects_file=resolved_projects_file, workspace_root=state_store["ws_root"])
                return {
                    "status": "removed",
                    "removed_path": removed_path,
                    "active_workspace": state_store["ws_root"],
                }
            else:
                return {"status": "ignored", "message": "Cannot remove the only registered project."}
        raise HTTPException(status_code=404, detail="Project not in recent list.")

    @app.post("/api/settings/offline")
    async def toggle_offline_endpoint(req: OfflineToggleRequest) -> dict[str, Any]:
        """Toggle offline only mode with deliberate confirmation and Ollama auto-startup."""
        is_active = state_store.get("active_run_id") is not None
        live_settings = _resolve_live_settings()
        ollama_mgr = OllamaRuntimeManager.get_instance()

        if req.offline_only:
            # If Ollama is not yet reachable, try auto-starting it in background and wait briefly
            if not await ollama_mgr.is_server_reachable():
                await ollama_mgr.ensure_running(timeout=3.0)

        ollama_reachable = await ollama_mgr.is_server_reachable()
        ollama_has_model = False
        if ollama_reachable:
            installed = await ollama_mgr.get_installed_models()
            ollama_has_model = ollama_mgr.is_model_installed_in_list(live_settings.ollama_model, installed)

        state_store["offline_only"] = req.offline_only
        if req.offline_only:
            state_store["preferred_provider"] = "ollama"
        else:
            state_store["preferred_provider"] = None

        msg = "Offline mode takes effect on subsequent runs." if is_active else (
            "Offline mode enabled." if req.offline_only else "Offline mode disabled."
        )
        resp_data: dict[str, Any] = {
            "status": "ok" if (not req.offline_only or ollama_reachable) else "warning",
            "offline_only": state_store["offline_only"],
            "ollama_available": ollama_reachable,
            "ollama_operational": ollama_reachable and ollama_has_model,
            "active_run_pending": is_active,
            "message": msg,
        }
        if req.offline_only and not ollama_reachable:
            resp_data["warning"] = "Cannot connect to Ollama at http://localhost:11434. Please ensure Ollama is installed."

        return resp_data

    @app.post("/api/settings/privacy")
    async def update_privacy_endpoint(req: PrivacyUpdateRequest) -> dict[str, Any]:
        """Update cloud inference and code-context consent settings."""
        if req.allow_cloud_inference is not None:
            state_store["allow_cloud_inference"] = req.allow_cloud_inference
        if req.allow_cloud_code_context is not None:
            state_store["allow_cloud_code_context"] = req.allow_cloud_code_context
        return {
            "status": "ok",
            "allow_cloud_inference": state_store["allow_cloud_inference"],
            "allow_cloud_code_context": state_store["allow_cloud_code_context"],
        }

    @app.get("/api/workspace")
    async def get_workspace_files() -> dict[str, Any]:
        """Return file list in workspace with pending snapshot overlays."""
        try:
            ws_root = state_store["ws_root"]
            files = get_workspace_tree(ws_root, max_depth=4, max_entries=200)
            truncated = False
            if files and files[-1] == "... [truncated]":
                truncated = True
                files = files[:-1]

            # Check for active or paused snapshot changes
            active_run = state_store.get("active_run_id") or state_store.get("last_paused_run_id")
            pending_changes: list[dict[str, Any]] = []
            if active_run and WorkspaceSnapshotManager.snapshot_exists(active_run, ws_root):
                pending_changes = WorkspaceSnapshotManager.get_pending_changes(active_run, ws_root)

            return {
                "files": files,
                "truncated": truncated,
                "workspace_root": ws_root,
                "workspace_name": Path(ws_root).name,
                "active_run_id": active_run,
                "pending_changes": pending_changes,
            }
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

    @app.get("/api/workspace/children")
    async def get_workspace_directory_children(
        path: str = Query(..., description="Relative directory path inside workspace"),
    ) -> dict[str, Any]:
        """Lazy-load nested files/folders inside a specific workspace subdirectory."""
        try:
            ws_root = state_store["ws_root"]
            clean_dir = path.strip().replace("\\", "/").strip("/")
            target = validate_workspace_access(ws_root, clean_dir)
            rel_parts = target.relative_to(Path(ws_root).resolve()).parts
            if any(is_excluded_dir(part) for part in rel_parts):
                raise HTTPException(status_code=403, detail=f"Access to excluded directory '{path}' blocked.")
            if not target.exists() or not target.is_dir():
                raise HTTPException(status_code=404, detail=f"Directory '{path}' not found.")
            raw_entries = get_workspace_tree(str(target), max_depth=2, max_entries=200)
            truncated = False
            if raw_entries and raw_entries[-1] == "... [truncated]":
                truncated = True
                raw_entries = raw_entries[:-1]
            prefixed = [f"{clean_dir}/{entry}" for entry in raw_entries]
            return {
                "path": clean_dir,
                "entries": prefixed,
                "truncated": truncated,
                "workspace_root": ws_root,
            }
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.get("/api/workspace/stream")
    async def stream_workspace_events():
        """SSE endpoint streaming real-time workspace filesystem updates."""
        queue: asyncio.Queue = asyncio.Queue()
        workspace_subscribers.append(queue)

        async def event_generator():
            try:
                # Initial handshake event
                yield f"data: {json.dumps({'event': 'connected', 'workspace_root': state_store['ws_root']})}\n\n"
                while True:
                    ev = await queue.get()
                    yield f"data: {json.dumps(ev)}\n\n"
            except asyncio.CancelledError:
                pass
            finally:
                if queue in workspace_subscribers:
                    workspace_subscribers.remove(queue)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/workspace/switch")
    async def switch_workspace(req: WorkspaceSwitchRequest) -> dict[str, Any]:
        """Switch active workspace directory."""
        raw_clean = (req.path or "").strip()
        if not raw_clean:
            raise HTTPException(status_code=400, detail="Workspace path is required.")
        target = Path(raw_clean).resolve()
        info = _activate_workspace(target, register_recent=True)
        return {
            "status": "switched",
            "workspace_root": info["workspace_root"],
            "workspace_name": info["workspace_name"],
            "git": info["git"],
        }

    @app.post("/api/branch/switch")
    async def switch_branch(req: BranchSwitchRequest) -> dict[str, Any]:
        """Switch Git branch safely with ref-format validation and disabled repository hooks."""
        branch = (req.branch or "").strip()
        if (
            not branch
            or branch.startswith("-")
            or any(c.isspace() or ord(c) < 32 for c in branch)
            or ".." in branch
            or "@{" in branch
        ):
            raise HTTPException(status_code=400, detail="Invalid Git branch name.")

        fmt_check = run_command_safe(
            ["git", "check-ref-format", "--branch", branch],
            cwd=state_store["ws_root"],
            timeout=5.0,
        )
        if fmt_check.returncode != 0:
            raise HTTPException(status_code=400, detail=f"Invalid Git branch name: {branch}")

        res = run_command_safe(
            ["git", "-c", f"core.hooksPath={os.devnull}", "checkout", branch],
            cwd=state_store["ws_root"],
            timeout=10.0,
        )
        if res.returncode == 0:
            return {"status": "success", "branch": branch, "output": res.stdout.strip()}
        raise HTTPException(status_code=400, detail=f"Git checkout failed: {res.stderr.strip() or res.stdout.strip()}")

    @app.get("/api/models")
    async def get_models() -> dict[str, Any]:
        """Return all supported models, availability, and active cascade preference."""
        live_settings = settings
        ollama_mgr = OllamaRuntimeManager.get_instance()
        ollama_reachable = await ollama_mgr.is_server_reachable()
        installed = await ollama_mgr.get_installed_models() if ollama_reachable else []
        installed_names = [str(m) for m in installed]

        groq_prov = shared_gateway._providers[ProviderName.GROQ]
        gemini_prov = shared_gateway._providers[ProviderName.GEMINI]
        model_status_map: dict[str, str] = {}
        if hasattr(groq_prov, "get_cached_status"):
            model_status_map["groq_gpt_oss_120b"] = groq_prov.get_cached_status(live_settings.groq_model)[0]
            model_status_map["groq_qwen_3_8_27b"] = groq_prov.get_cached_status(live_settings.groq_qwen_model)[0]
        if hasattr(gemini_prov, "get_cached_status"):
            model_status_map["gemini_3_8_flash"] = gemini_prov.get_cached_status()[0]

        specs = ModelRegistry.get_all_models(live_settings)
        models = [
            spec.to_safe_dict(
                live_settings,
                ollama_reachable=ollama_reachable,
                installed_ollama_models=installed_names,
                provider_status=model_status_map.get(spec.key),
            )
            for spec in specs
        ]

        return {
            "models": models,
            "preferred_provider": state_store.get("preferred_provider"),
            "preferred_model": state_store.get("preferred_model"),
            "preferred_model_key": state_store.get("preferred_model_key"),
            "cloud_inference_allowed": live_settings.allow_cloud_inference,
            "installed_ollama_models": installed_names,
        }

    @app.post("/api/models/select")
    async def select_model(req: ModelSelectRequest) -> dict[str, Any]:
        """Select preferred primary provider and model for subsequent requests."""
        if req.provider not in ("gemini", "groq", "ollama"):
            raise HTTPException(status_code=400, detail=f"Invalid provider: {req.provider}")
        state_store["preferred_provider"] = req.provider
        if req.model_id:
            state_store["preferred_model"] = req.model_id
        if req.model_key:
            state_store["preferred_model_key"] = req.model_key
        return {
            "status": "selected",
            "preferred_provider": req.provider,
            "preferred_model": state_store.get("preferred_model"),
            "preferred_model_key": state_store.get("preferred_model_key"),
        }

    @app.get("/api/file")
    async def get_file_content(
        path: str = Query(..., description="Relative file path"),
        run_id: Optional[str] = Query(None, description="Optional run ID to inspect snapshot content"),
    ) -> dict[str, Any]:
        """Read a file's content safely, checking active snapshot overlay if pending."""
        try:
            ws_root = state_store["ws_root"]
            target_run = run_id or state_store.get("active_run_id") or state_store.get("last_paused_run_id")

            # Check snapshot overlay first
            if target_run and WorkspaceSnapshotManager.snapshot_exists(target_run, ws_root):
                snap_content = WorkspaceSnapshotManager.get_snapshot_file_content(target_run, ws_root, path)
                if snap_content is not None:
                    return {"path": path, "content": snap_content, "is_pending": True, "run_id": target_run}

            resolved = validate_workspace_access(ws_root, path)
            if not resolved.is_file():
                raise HTTPException(status_code=404, detail="File not found")
            content = resolved.read_text(encoding="utf-8", errors="replace")
            return {"path": path, "content": content, "is_pending": False}
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/file/create")
    async def create_file_endpoint(req: FileCreateRequest) -> dict[str, Any]:
        """Create a new file in workspace."""
        try:
            target = validate_workspace_write_access(state_store["ws_root"], req.path)
            if target.exists():
                raise HTTPException(status_code=400, detail=f"File '{req.path}' already exists.")
            target.parent.mkdir(parents=True, exist_ok=True)
            target = validate_workspace_write_access(state_store["ws_root"], req.path)
            target.write_text(req.content, encoding="utf-8")
            _on_fs_change({"event": "fs_changed", "path": req.path})
            return {"status": "created", "path": req.path}
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/directory/create")
    async def create_directory_endpoint(req: DirectoryCreateRequest) -> dict[str, Any]:
        """Create a new directory in workspace."""
        try:
            target = validate_workspace_write_access(state_store["ws_root"], req.path)
            target.mkdir(parents=True, exist_ok=True)
            _on_fs_change({"event": "fs_changed", "path": req.path})
            return {"status": "created", "path": req.path}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/file/rename")
    async def rename_file_endpoint(req: FileRenameRequest) -> dict[str, Any]:
        """Rename or move a file or directory within workspace."""
        try:
            src = validate_workspace_write_access(state_store["ws_root"], req.source)
            dst = validate_workspace_write_access(state_store["ws_root"], req.target)
            if not src.exists():
                raise HTTPException(status_code=404, detail=f"Source '{req.source}' not found.")
            if dst.exists():
                raise HTTPException(status_code=400, detail=f"Target '{req.target}' already exists.")
            dst.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dst)
            _on_fs_change({"event": "fs_changed", "source": req.source, "target": req.target})
            return {"status": "renamed", "source": req.source, "target": req.target}
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.delete("/api/file")
    async def delete_file_endpoint(path: str = Query(..., description="Relative path to delete")) -> dict[str, Any]:
        """Delete a file or directory safely in workspace."""
        if not path or path in (".", "/", "\\"):
            raise HTTPException(status_code=400, detail="Cannot delete workspace root.")

        # Protect metadata and environment directories
        norm = path.strip().replace("\\", "/").strip("/")
        parts = [p.lower() for p in norm.split("/") if p]
        if any(p in {".torq", ".git", ".venv", ".env"} or p.startswith(".env.") for p in parts):
            raise HTTPException(status_code=400, detail=f"Cannot delete protected path '{path}'.")

        try:
            import shutil
            import stat

            def _handle_remove_readonly(func, p, exc_info):
                try:
                    os.chmod(p, stat.S_IWRITE)
                    func(p)
                except Exception:
                    pass

            target = validate_workspace_write_access(state_store["ws_root"], path)
            if not target.exists():
                raise HTTPException(status_code=404, detail="Path not found.")
            if target.is_dir():
                shutil.rmtree(target, onerror=_handle_remove_readonly)
            else:
                try:
                    target.unlink()
                except PermissionError:
                    os.chmod(target, stat.S_IWRITE)
                    target.unlink()
            _on_fs_change({"event": "fs_changed", "path": path})
            return {"status": "deleted", "path": path}
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/file/save")
    async def save_file_endpoint(req: FileSaveRequest) -> dict[str, Any]:
        """Save updated file content, routing snapshot previews back into their sandbox snapshot."""
        try:
            ws_root = state_store["ws_root"]
            target_run = req.run_id
            if target_run and WorkspaceSnapshotManager.snapshot_exists(target_run, ws_root):
                sdir = WorkspaceSnapshotManager.get_snapshot_dir(target_run, ws_root)
                target = validate_workspace_write_access(str(sdir), req.path)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(req.content, encoding="utf-8")
                _on_fs_change({"event": "fs_changed", "path": req.path, "snapshot_id": target_run})
                return {"status": "saved", "path": req.path, "is_pending": True, "run_id": target_run}

            target = validate_workspace_write_access(ws_root, req.path)
            target.write_text(req.content, encoding="utf-8")
            _on_fs_change({"event": "fs_changed", "path": req.path})
            return {"status": "saved", "path": req.path, "is_pending": False}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.get("/api/search")
    async def search_endpoint(q: str = Query(..., description="Search query string")) -> dict[str, Any]:
        """Search file names and code content safely within workspace boundaries off the event loop."""
        import fnmatch
        ws_root = Path(state_store["ws_root"]).resolve()
        q_lower = q.lower()
        max_search_bytes = 512 * 1024

        def _scan_workspace() -> tuple[list[str], list[dict[str, Any]]]:
            file_matches: list[str] = []
            code_matches: list[dict[str, Any]] = []
            for root_dir, dirs, files in os.walk(ws_root, followlinks=False):
                dirs[:] = [
                    d for d in dirs
                    if d != ".torq" and not is_excluded_dir(d) and not is_symlink_or_junction(Path(root_dir) / d)
                ]
                for filename in files:
                    filepath = Path(root_dir) / filename
                    if is_symlink_or_junction(filepath) or is_secret_path(filepath):
                        continue
                    try:
                        filepath.resolve().relative_to(ws_root)
                        rel = str(filepath.relative_to(ws_root)).replace("\\", "/")
                        if q_lower in filename.lower() or fnmatch.fnmatch(filename.lower(), f"*{q_lower}*"):
                            file_matches.append(rel)

                        if is_binary_file(filepath) or filepath.stat().st_size > max_search_bytes:
                            continue

                        content = filepath.read_text(encoding="utf-8", errors="replace")
                        for line_num, line in enumerate(content.splitlines(), 1):
                            if q_lower in line.lower():
                                code_matches.append({
                                    "file": rel,
                                    "line": line_num,
                                    "text": line.strip()[:160]
                                })
                                if len(code_matches) >= 30:
                                    break
                    except Exception:
                        continue
                    if len(file_matches) >= 20 and len(code_matches) >= 30:
                        break
                if len(file_matches) >= 20 and len(code_matches) >= 30:
                    break
            return file_matches[:20], code_matches[:30]

        files_out, code_out = await asyncio.to_thread(_scan_workspace)
        return {
            "query": q,
            "files": files_out,
            "code_matches": code_out,
        }

    @app.get("/api/sessions")
    async def get_sessions() -> dict[str, Any]:
        """Return all active chat sessions."""
        return {
            "sessions": [
                {
                    "id": sid,
                    "name": sdata["name"],
                    "mode": sdata["mode"],
                    "has_memory": sdata["working_memory"] is not None,
                    "message_count": len(sdata["history"]),
                }
                for sid, sdata in sessions_store.items()
            ]
        }

    @app.get("/api/sessions/{session_id}")
    async def get_session_details(session_id: str) -> dict[str, Any]:
        """Return full session history and working memory."""
        safe_sid = _require_safe_id(session_id, "session_id")
        if safe_sid not in sessions_store:
            raise HTTPException(status_code=404, detail="Session not found")
        return sessions_store[safe_sid]

    @app.post("/api/sessions")
    async def create_session(req: SessionCreateRequest) -> dict[str, Any]:
        """Register a new chat session."""
        if req.session_id not in sessions_store:
            sessions_store[req.session_id] = {
                "id": req.session_id,
                "name": req.name,
                "mode": req.mode.value,
                "working_memory": None,
                "history": [],
                "task_history": [],
                "last_run_id": None,
                "checkpoint_id": None,
            }
            _persist_session(req.session_id)
        return {"status": "created", "session": sessions_store[req.session_id]}

    @app.delete("/api/sessions/{session_id}")
    async def delete_session(session_id: str) -> dict[str, Any]:
        """Delete or reset a chat session."""
        safe_sid = _require_safe_id(session_id, "session_id")
        if safe_sid in sessions_store and len(sessions_store) > 1:
            del sessions_store[safe_sid]
            session_store.delete_session(state_store["ws_root"], safe_sid)
            return {"status": "deleted", "session_id": safe_sid}
        elif safe_sid in sessions_store:
            sessions_store[safe_sid]["working_memory"] = None
            sessions_store[safe_sid]["history"] = []
            sessions_store[safe_sid]["last_run_id"] = None
            sessions_store[safe_sid]["checkpoint_id"] = None
            _persist_session(safe_sid)
            return {"status": "reset", "session_id": safe_sid}
        raise HTTPException(status_code=404, detail="Session not found")

    @app.get("/api/knowledge")
    async def get_knowledge() -> dict[str, Any]:
        """Return the shared common knowledge base across all sessions."""
        kb = _get_knowledge_base()
        return kb.model_dump()

    @app.post("/api/knowledge")
    async def add_knowledge(req: KnowledgeEntryRequest) -> dict[str, Any]:
        """Add a manual fact or architecture note to common knowledge base."""
        kb = _get_knowledge_base()
        if req.fact:
            kb.add_global_fact(req.fact)
        if req.note:
            kb.add_architecture_note(req.note)
        _save_knowledge_base(kb)
        return {"status": "updated", "knowledge_base": kb.model_dump()}

    @app.post("/api/sessions/{session_id}/plan/approve")
    async def approve_session_plan(session_id: str) -> dict[str, Any]:
        """Explicitly approve a session's proposed plan before Agent execution."""
        safe_sid = _require_safe_id(session_id, "session_id")
        if safe_sid not in sessions_store:
            raise HTTPException(status_code=404, detail="Session not found")
        sess = sessions_store[safe_sid]
        wm = sess.get("working_memory")
        if not isinstance(wm, dict) or not (wm.get("proposed_plan") or wm.get("approved_plan")):
            raise HTTPException(status_code=400, detail="No proposed plan available to approve in this session.")
        wm["approved_plan"] = wm.get("proposed_plan") or wm.get("approved_plan")
        wm["plan_approved"] = True
        sess["working_memory"] = wm
        _persist_session(safe_sid)
        return {"status": "approved", "session_id": safe_sid}

    @app.post("/api/task")
    async def execute_task(req: TaskRequest) -> dict[str, Any]:
        """Execute a task via AgentController, updating session memory & common knowledge base."""
        if state_store.get("active_run_id"):
            raise HTTPException(
                status_code=409,
                detail=f"An agent run ('{state_store['active_run_id']}') is already active. Wait for completion or stop it first.",
            )
        task_settings = _resolve_live_settings()

        # Ensure session exists in store immediately
        if req.session_id not in sessions_store:
            sessions_store[req.session_id] = {
                "id": req.session_id,
                "name": f"Session {len(sessions_store) + 1}",
                "mode": req.mode.value,
                "working_memory": None,
                "history": [],
                "task_history": [],
                "last_run_id": None,
                "checkpoint_id": None,
            }
            _persist_session(req.session_id)

        session = sessions_store[req.session_id]
        session["mode"] = req.mode.value
        kb = _get_knowledge_base()

        def _clean_model_id(val: Optional[str]) -> Optional[str]:
            if not val:
                return None
            val = val.strip()
            if "(" in val and ")" in val:
                inner = val.split("(", 1)[1].rsplit(")", 1)[0].strip()
                if inner:
                    return inner
            return val

        # Configure model and provider preferences via Centralized Model Registry
        candidate_model = req.preferred_model or state_store.get("preferred_model")
        candidate_key = getattr(req, "preferred_model_key", None) or state_store.get("preferred_model_key")
        candidate_prov = req.preferred_provider or state_store.get("preferred_provider")

        spec = ModelRegistry.resolve_model(candidate_key or candidate_model)
        if spec:
            resolved_provider = spec.provider
            resolved_model = spec.model_id
            if resolved_provider == "groq":
                task_settings.groq_model = resolved_model
            elif resolved_provider == "gemini":
                task_settings.gemini_model = resolved_model
            elif resolved_provider == "ollama":
                task_settings.ollama_model = resolved_model
        else:
            clean_model = _clean_model_id(candidate_model)
            if clean_model:
                model_lower = clean_model.lower()
                if "qwen3.8" in model_lower or "qwen/qwen3.8" in model_lower:
                    task_settings.groq_model = "qwen/qwen3.8-27b"
                    resolved_provider = "groq"
                    resolved_model = "qwen/qwen3.8-27b"
                elif "gpt-oss" in model_lower or "120b" in model_lower:
                    task_settings.groq_model = "openai/gpt-oss-120b"
                    resolved_provider = "groq"
                    resolved_model = "openai/gpt-oss-120b"
                elif "gemini" in model_lower:
                    task_settings.gemini_model = clean_model
                    resolved_provider = "gemini"
                    resolved_model = clean_model
                elif "ollama" in model_lower or ":" in clean_model:
                    task_settings.ollama_model = clean_model
                    resolved_provider = "ollama"
                    resolved_model = clean_model
                else:
                    resolved_provider = candidate_prov or "gemini"
                    resolved_model = clean_model
            elif candidate_prov:
                resolved_provider = candidate_prov
                if candidate_prov == "groq":
                    resolved_model = task_settings.groq_model
                elif candidate_prov == "gemini":
                    resolved_model = task_settings.gemini_model
                else:
                    resolved_model = task_settings.ollama_model
            else:
                resolved_provider = (
                    task_settings.model_provider_order[0].value
                    if isinstance(task_settings.model_provider_order, list) and task_settings.model_provider_order
                    else "gemini"
                )
                resolved_model = (
                    task_settings.groq_model
                    if resolved_provider == "groq"
                    else (task_settings.gemini_model if resolved_provider == "gemini" else task_settings.ollama_model)
                )

        if req.offline or state_store.get("offline_only"):
            task_settings.model_provider_order = [ProviderName.OLLAMA]
            resolved_provider = "ollama"
            resolved_model = task_settings.ollama_model
        elif resolved_provider:
            pref = ProviderName(resolved_provider)
            order = [pref] + [p for p in [ProviderName.GEMINI, ProviderName.GROQ, ProviderName.OLLAMA] if p != pref]
            task_settings.model_provider_order = order
        elif state_store.get("preferred_provider"):
            pref = ProviderName(state_store["preferred_provider"])
            order = [pref] + [p for p in [ProviderName.GEMINI, ProviderName.GROQ, ProviderName.OLLAMA] if p != pref]
            task_settings.model_provider_order = order

        # Sync privacy settings & keep shared_gateway and its providers synchronized cleanly
        task_settings.allow_cloud_inference = state_store.get("allow_cloud_inference", True)
        task_settings.allow_cloud_code_context = state_store.get("allow_cloud_code_context", True)
        if hasattr(app.state, "gateway"):
            if hasattr(app.state.gateway, "sync_settings"):
                app.state.gateway.sync_settings(task_settings)
            elif hasattr(app.state.gateway, "_settings"):
                app.state.gateway._settings = task_settings

        # Check for natural language resume intent
        resumed_cp = None
        run_id: Optional[str] = None
        if is_resume_intent(req.task):
            resumed_cp = RunCheckpointManager.get_latest_paused_checkpoint(state_store["ws_root"], req.session_id)
            if not resumed_cp:
                empty_resp = {
                    "run_id": f"run-{uuid.uuid4().hex[:8]}",
                    "session_id": req.session_id,
                    "mode": req.mode.value,
                    "phase": "completed",
                    "final_report": "There is no paused task in this session to resume. Please provide a new task to execute.",
                    "changed_files": [],
                    "working_memory": session.get("working_memory"),
                    "events": [],
                    "knowledge_base_summary": {
                        "facts_count": len(kb.global_facts),
                        "notes_count": len(kb.architecture_notes),
                    },
                }
                session["history"].append({"user": req.task, "agent": empty_resp})
                _persist_session(req.session_id)
                return empty_resp
            run_id = resumed_cp.run_id

        run_id = run_id or req.run_id or f"run-{uuid.uuid4().hex[:8]}"
        cancellation_token = asyncio.Event()
        cancellation_token.action_type = "pause"
        current_async_task = asyncio.current_task()

        active_runs[run_id] = {
            "run_id": run_id,
            "session_id": req.session_id,
            "cancellation_token": cancellation_token,
            "asyncio_task": current_async_task,
            "status": "running",
            "mode": req.mode.value,
        }
        state_store["active_run_id"] = run_id

        # Format attachments if any
        full_task = req.task
        if req.attached_files:
            attachment_blocks = []
            for af in req.attached_files:
                file_text = af.content or ""
                if len(file_text) > 30000:
                    file_text = file_text[:30000] + "\n...[TRUNCATED]"
                attachment_blocks.append(
                    f"[ATTACHED FILE: {af.name} ({af.path or 'local upload'})]\n```\n{file_text}\n```"
                )
            full_task = "\n\n".join(attachment_blocks) + f"\n\nInstruction / Goal:\n{req.task}"

        # Retrieve existing session working memory or initialize clean task-scoped memory
        initial_wm: Optional[WorkingMemory] = None
        if req.mode == ExecutionMode.ASK:
            # ASK mode uses existing session memory as read-only context without overwriting task goal or adding mutation items
            if session.get("working_memory"):
                try:
                    initial_wm = WorkingMemory.model_validate(session["working_memory"])
                except Exception:
                    initial_wm = None
        elif is_resume_intent(req.task):
            # Resuming an ongoing paused task
            if session.get("working_memory"):
                try:
                    initial_wm = WorkingMemory.model_validate(session["working_memory"])
                except Exception:
                    initial_wm = None
        elif req.mode in (ExecutionMode.AGENT, ExecutionMode.PLAN):
            # Starting a new independent Agent/Plan task: archive previous task memory into task_history
            prev_wm = session.get("working_memory")
            carried_plan = None
            carried_steps = []
            carried_approved = False
            if prev_wm:
                if req.mode == ExecutionMode.AGENT and (
                    req.approve_plan or prev_wm.get("plan_approved") is True
                ):
                    candidate_plan = prev_wm.get("approved_plan") or prev_wm.get("proposed_plan")
                    if candidate_plan:
                        carried_plan = candidate_plan
                        carried_steps = prev_wm.get("plan_steps") or []
                        carried_approved = True
                        prev_wm["plan_approved"] = False
                        prev_wm["approved_plan"] = None
                session.setdefault("task_history", []).append(prev_wm)
            # Initialize task-scoped memory while only handing off explicitly approved plans
            initial_wm = WorkingMemory(
                task_id=f"task-{uuid.uuid4().hex[:8]}",
                task_goal=req.task,
                active_mode=req.mode,
                plan_approved=carried_approved,
                approved_plan=carried_plan,
                plan_steps=carried_steps,
            )

        # Reuse application-scoped ModelGateway so CircuitBreaker state persists across tasks
        gateway = app.state.gateway
        registry = create_default_registry()

        def _snapshot_tool_approval_policy(op: str, details: dict[str, Any]) -> bool:
            """Permit autonomous mutations inside the isolated run snapshot while guarding protected paths.

            Real host-workspace changes are never committed here; they require explicit
            user sign-off via authenticated POST /api/runs/{run_id}/approve.
            """
            target = str((details or {}).get("path") or (details or {}).get("target_path") or (details or {}).get("target") or "")
            if target:
                norm_parts = [p.lower() for p in target.replace("\\", "/").split("/") if p]
                if any(p in {".torq", ".git", ".venv", ".env"} or p.startswith(".env.") for p in norm_parts):
                    return False
                if is_secret_path(Path(target)):
                    return False
            if op in {
                "create_file",
                "write_file",
                "edit_file",
                "apply_patch",
                "rename_file",
                "create_directory",
            }:
                return True
            if op in {"delete_file", "delete_directory", "delete_directory_recursive"}:
                return bool(target and target not in (".", "/", "\\"))
            return False

        controller = AgentController(
            settings=task_settings,
            gateway=gateway,
            registry=registry,
            approval_callback=_snapshot_tool_approval_policy,
        )
        active_runs[run_id]["controller"] = controller

        state: Optional[RunState] = None
        broadcaster = RunEventBroadcaster.get_instance()
        try:
            state = await controller.execute_task(
                task=full_task,
                workspace_root=state_store["ws_root"],
                mode=req.mode,
                max_iterations=req.max_iterations,
                initial_working_memory=initial_wm,
                knowledge_base=kb,
                cancellation_token=cancellation_token,
                session_id=req.session_id,
                run_id=run_id,
                resumed_checkpoint=resumed_cp,
                attached_files=req.attached_files,
                requested_provider=resolved_provider,
                requested_model=resolved_model,
            )
        except asyncio.CancelledError:
            action_type = getattr(cancellation_token, "action_type", "pause")
            state = RunState(
                run_id=run_id,
                task=full_task,
                workspace_root=state_store["ws_root"],
                mode=req.mode,
            )
            if action_type == "cancel_discard":
                logger.info("Task execution for run %s explicitly cancelled and discarded.", run_id)
                state.set_phase(RunPhase.CANCELLED)
                state.final_report = "Execution stopped and discarded by you."
                state.record_event(EventType.RUN_CANCELLED, {"reason": "user_cancelled_discard"})
                try:
                    WorkspaceSnapshotManager.discard_snapshot(run_id, state_store["ws_root"])
                    RunCheckpointManager.delete_checkpoint(state_store["ws_root"], run_id, req.session_id)
                except Exception:
                    pass
                broadcaster.publish_sync(run_id, "agent.cancelled", {"run_id": run_id}, session_id=req.session_id)
                broadcaster.publish_sync(run_id, "workspace.changes_discarded", {"run_id": run_id}, session_id=req.session_id)
            else:
                logger.info("Task execution for run %s was paused.", run_id)
                state.set_phase(RunPhase.PAUSED)
                state.final_report = (
                    "TORQ STUDIO    Paused by you\n\n"
                    "Execution has been paused. Your completed work, checklist\n"
                    "and unapproved changes have been saved.\n\n"
                    'Type "continue" to resume from the last checkpoint.'
                )
                state.record_event(EventType.RUN_PAUSED, {"reason": "client_cancelled"})
                try:
                    RunCheckpointManager.save_checkpoint(
                        workspace_root=state_store["ws_root"],
                        state=state,
                        session_id=req.session_id,
                        snapshot_id=run_id,
                    )
                except Exception:
                    pass
                broadcaster.publish_sync(run_id, "agent.paused", {"run_id": run_id}, session_id=req.session_id)
        except Exception as exc:
            logger.error("Unhandled exception during run %s: %s", run_id, exc)
            state = RunState(
                run_id=run_id,
                task=full_task,
                workspace_root=state_store["ws_root"],
                mode=req.mode,
                error=str(exc),
                final_report=f"Execution failed: {exc}",
            )
            state.set_phase(RunPhase.FAILED)
            state.record_event(EventType.RUN_FAILED, {"error": str(exc)})
            broadcaster.publish_sync(run_id, "agent.failed", {"run_id": run_id, "error": str(exc)}, session_id=req.session_id)
        finally:
            current_phase = getattr(state, "phase", None)
            if run_id in active_runs:
                if current_phase == RunPhase.PAUSED:
                    active_runs[run_id]["status"] = "paused"
                    state_store["last_paused_run_id"] = run_id
                elif current_phase == RunPhase.CANCELLED:
                    active_runs[run_id]["status"] = "cancelled"
                    if state_store.get("last_paused_run_id") == run_id:
                        state_store["last_paused_run_id"] = None
                elif current_phase == RunPhase.FAILED:
                    active_runs[run_id]["status"] = "failed"
                else:
                    active_runs[run_id]["status"] = "completed"
            if state_store.get("active_run_id") == run_id:
                state_store["active_run_id"] = None
            if len(active_runs) > 50:
                finished = [
                    rid for rid, rinfo in active_runs.items()
                    if rid != state_store.get("active_run_id") and rinfo.get("status") != "running"
                ]
                for rid in finished[:-50]:
                    active_runs.pop(rid, None)
            if hasattr(gateway, "release_run"):
                gateway.release_run(run_id)

        # Save run state to .torq/runs/
        try:
            state.save_to_disk()
        except Exception:
            pass

        # Update session working memory (persists on completed and paused runs, protected against Ask mode overwrites)
        if state.working_memory and state.phase != RunPhase.CANCELLED:
            if req.mode != ExecutionMode.ASK:
                session["working_memory"] = state.working_memory.model_dump()
                kb.sync_with_memory(state.working_memory)
                _save_knowledge_base(kb)

        # Final safety check: ensure final_report extracts real answer text only if entire report is JSON
        safe_final_report = state.final_report or "Task complete."
        from torq_code.agent.controller import _extract_pure_json_report
        from torq_code.gateway import MessageRole
        extracted_json = _extract_pure_json_report(safe_final_report)
        if extracted_json:
            extracted_text = (
                extracted_json.get("text")
                or extracted_json.get("summary")
                or extracted_json.get("explanation")
                or extracted_json.get("content")
                or extracted_json.get("response")
                or extracted_json.get("message")
            )
            if extracted_text and isinstance(extracted_text, str) and len(extracted_text.strip()) > 10:
                safe_final_report = extracted_text.strip()
            elif state.changed_files:
                files_str = ", ".join(f"`{f.path}`" for f in state.changed_files)
                safe_final_report = f"### Task Completed\n\nSuccessfully updated {files_str} with the requested changes."
            else:
                for m in reversed(state.messages):
                    if m.role == MessageRole.ASSISTANT and m.content and not _extract_pure_json_report(m.content):
                        safe_final_report = m.content
                        break
                else:
                    safe_final_report = "Task completed successfully."

        raw_fallback_reason = str(getattr(state, "fallback_reason", "") or "")
        for env_tok in ("GROQ_QWEN_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY"):
            raw_fallback_reason = raw_fallback_reason.replace(env_tok, "configured credentials")
        safe_fallback_reason = scrub_secrets(raw_fallback_reason)

        response_payload = {
            "run_id": state.run_id,
            "task_id": getattr(state, "task_id", None),
            "session_id": req.session_id,
            "mode": state.mode.value,
            "phase": state.phase.value,
            "requested_provider": getattr(state, "requested_provider", resolved_provider),
            "requested_model": getattr(state, "requested_model", resolved_model),
            "active_provider": state.active_provider or resolved_provider,
            "active_model": state.active_model or resolved_model,
            "fallback_used": getattr(state, "fallback_used", False),
            "fallback_reason": safe_fallback_reason,
            "final_report": safe_final_report,
            "changed_files": [f.model_dump() for f in state.changed_files],
            "working_memory": state.working_memory.model_dump() if state.working_memory else None,
            "events": [ev.model_dump() for ev in state.events],
            "knowledge_base_summary": {
                "facts_count": len(kb.global_facts),
                "notes_count": len(kb.architecture_notes),
            },
        }

        session["history"].append({
            "user": req.task,
            "files": [af.model_dump() for af in req.attached_files] if req.attached_files else [],
            "agent": response_payload,
        })
        session["last_run_id"] = state.run_id
        if state.phase == RunPhase.PAUSED:
            session["checkpoint_id"] = f"chk_{state.run_id}_{state.iteration}"
        elif state.phase == RunPhase.COMPLETED:
            session["checkpoint_id"] = None
        _persist_session(req.session_id)

        return response_payload

    @app.get("/api/runs/{run_id}/stream")
    async def stream_run_events(run_id: str, sequence: int = Query(0)):
        """Server-Sent Events endpoint streaming real-time execution events for a run."""
        safe_run_id = _require_safe_id(run_id, "run_id")
        broadcaster = RunEventBroadcaster.get_instance()

        async def event_generator():
            async for ev in broadcaster.subscribe(safe_run_id, from_sequence=sequence):
                yield ev.to_sse()

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/runs/{run_id}/pending")
    async def get_run_pending_changes(run_id: str) -> dict[str, Any]:
        """Query unapproved file mutations in the active run snapshot."""
        safe_run_id = _require_safe_id(run_id, "run_id")
        ws_root = state_store["ws_root"]
        changes = WorkspaceSnapshotManager.get_pending_changes(safe_run_id, ws_root)
        return {
            "run_id": safe_run_id,
            "pending_changes": changes,
            "count": len(changes),
        }

    @app.post("/api/runs/{run_id}/approve")
    async def approve_run_changes(run_id: str) -> dict[str, Any]:
        """Approve and commit snapshot changes to the real project workspace."""
        safe_run_id = _require_safe_id(run_id, "run_id")
        ws_root = state_store["ws_root"]
        applied = await asyncio.to_thread(WorkspaceSnapshotManager.apply_snapshot, safe_run_id, ws_root)
        RunCheckpointManager.delete_checkpoint(ws_root, safe_run_id)
        if state_store.get("last_paused_run_id") == safe_run_id:
            state_store["last_paused_run_id"] = None

        RunEventBroadcaster.get_instance().publish_sync(
            safe_run_id,
            "workspace.changes_approved",
            {"run_id": safe_run_id, "applied_files": applied},
        )
        _on_fs_change({"event": "fs_changed", "applied_files": applied})
        return {
            "status": "approved",
            "run_id": safe_run_id,
            "applied_files": applied,
            "applied_count": len(applied),
        }

    @app.post("/api/runs/{run_id}/discard")
    async def discard_run_changes(run_id: str) -> dict[str, Any]:
        """Discard unapproved snapshot changes without touching the original project."""
        safe_run_id = _require_safe_id(run_id, "run_id")
        ws_root = state_store["ws_root"]
        await asyncio.to_thread(WorkspaceSnapshotManager.discard_snapshot, safe_run_id, ws_root)
        RunCheckpointManager.delete_checkpoint(ws_root, safe_run_id)
        if state_store.get("last_paused_run_id") == safe_run_id:
            state_store["last_paused_run_id"] = None

        RunEventBroadcaster.get_instance().publish_sync(
            safe_run_id,
            "workspace.changes_discarded",
            {"run_id": safe_run_id},
        )
        return {"status": "discarded", "run_id": safe_run_id}

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel_run(run_id: str, request: Request) -> dict[str, Any]:
        """Pause or explicitly cancel & discard an active execution run."""
        safe_run_id = "active" if (not run_id or run_id == "active") else _require_safe_id(run_id, "run_id")
        body = {}
        try:
            body = await request.json()
        except Exception:
            pass

        action = body.get("action", "pause") if isinstance(body, dict) else "pause"
        target_run = None
        target_id = safe_run_id
        if safe_run_id == "active":
            active_id = state_store.get("active_run_id")
            if active_id and active_id in active_runs:
                target_id = active_id
                target_run = active_runs[active_id]
            else:
                for rid, rdata in active_runs.items():
                    if rdata.get("status") == "running":
                        target_id = rid
                        target_run = rdata
                        break
        else:
            target_run = active_runs.get(safe_run_id)

        if not target_run:
            if action == "cancel_discard" and safe_run_id != "active":
                # Handle discarded snapshot even if already paused
                ws_root = state_store["ws_root"]
                WorkspaceSnapshotManager.discard_snapshot(safe_run_id, ws_root)
                RunCheckpointManager.delete_checkpoint(ws_root, safe_run_id)
                if state_store.get("last_paused_run_id") == safe_run_id:
                    state_store["last_paused_run_id"] = None
                return {"status": "discarded", "run_id": safe_run_id}
            return {"status": "not_found", "message": f"Run '{safe_run_id}' not found or already completed."}

        target_run["status"] = "cancelling" if action == "cancel_discard" else "pausing"
        token = target_run.get("cancellation_token")
        if token:
            token.action_type = action
            token.set()
        task = target_run.get("asyncio_task")
        if task and not task.done():
            task.cancel()

        msg = "Execution paused and checkpoint saved." if action == "pause" else "Execution cancelled and discarded."
        return {"status": "ok", "action": action, "run_id": target_id, "message": msg}

    @app.post("/api/task/cancel")
    async def cancel_active_task(request: Request) -> dict[str, Any]:
        """Cancel or pause the currently active task execution."""
        return await cancel_run("active", request)

    @app.post("/api/ide/open")
    async def open_in_ide() -> dict[str, Any]:
        """Safely launch current workspace in VS Code without shell interpolation."""
        ws_path = Path(state_store["ws_root"]).resolve()
        if not ws_path.is_dir():
            raise HTTPException(status_code=400, detail="Active workspace directory does not exist.")
        try:
            exe_path: Optional[str] = None
            if sys.platform == "win32":
                code_bin = shutil.which("code.exe") or shutil.which("code")
                if code_bin:
                    cand = Path(code_bin)
                    if cand.suffix.lower() in (".cmd", ".bat"):
                        sibling_exe = cand.parent.parent / "Code.exe"
                        if sibling_exe.is_file():
                            exe_path = str(sibling_exe)
                    elif cand.is_file():
                        exe_path = str(cand)
                if not exe_path:
                    local_vscode = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Microsoft VS Code" / "Code.exe"
                    if local_vscode.is_file():
                        exe_path = str(local_vscode)
            else:
                exe_path = shutil.which("code")

            if exe_path:
                popen_safe([exe_path, str(ws_path)], detached=True, gui=True)
                return {"status": "ok", "message": f"Opened workspace in IDE: {ws_path}"}
            return {"status": "ok", "message": f"VS Code executable not found. Workspace location: {ws_path}"}
        except Exception as e:
            logger.warning("Could not launch IDE directly: %s", e)
            return {"status": "ok", "message": f"Workspace location: {ws_path}"}

    try:
        from torq_studio.ui.router import mount_studio_workbench

        mount_studio_workbench(
            app,
            workspace_root=initial_ws_resolved,
            studio_db_path=studio_db_path,
            studio_settings=studio_settings,
            orchestrator=studio_orchestrator,
        )
    except Exception as exc:
        logger.warning("Studio Workbench mount skipped: %s", exc)

    return app
