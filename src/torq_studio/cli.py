"""TORQ STUDIO CLI entry point (Phase 1 foundation).

Exposes ``torq-studio`` commands for environment diagnostics, safe
configuration inspection, workspace initialization, and launching the
dashboard while delegating core execution services to inherited modules.
"""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

import typer
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from torq_code.execution.docker_manager import DockerHealthManager
from torq_code.providers.ollama_runtime import OllamaRuntimeManager
from torq_studio import __app_name__, __app_tagline__, __version__
from torq_studio.config import ProviderName, StudioSettings
from torq_studio.logging import configure_studio_logging

if TYPE_CHECKING:
    from torq_studio.workflows.service import FullSDLCFactoryService

if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        _reconfigure = getattr(_stream, "reconfigure", None)
        if callable(_reconfigure):
            with suppress(Exception):
                _reconfigure(encoding="utf-8", errors="replace")

app = typer.Typer(
    name="torq-studio",
    help=f"{__app_name__} — {__app_tagline__}",
    no_args_is_help=True,
    rich_markup_mode="rich",
)
console = Console(highlight=False)

ICON_OK = "[green][+][/]"
ICON_FAIL = "[red][-][/]"
ICON_WARN = "[yellow][!][/]"


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"[bold cyan]{__app_name__}[/] v{__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        help="Show TORQ STUDIO version and exit.",
        callback=_version_callback,
        is_eager=True,
    ),
) -> None:
    """TORQ STUDIO — Local-first Agentic Software Factory."""


@app.command()
def doctor(
    db_path: str | None = typer.Option(None, "--db", help="Optional path to studio.db"),
) -> None:
    """Check TORQ STUDIO runtime, configuration, DB, UI assets, providers, and Docker."""
    import sqlite3

    console.print(
        Panel(
            f"[bold cyan]{__app_name__}[/] v{__version__} — System Check",
            box=box.ROUNDED,
        )
    )

    has_failed = False

    def _emit_status(level: str, text: str) -> None:
        nonlocal has_failed
        if level == "HEALTHY":
            console.print(f"{ICON_OK} [green][HEALTHY][/] {text}")
        elif level == "WARNING":
            console.print(f"{ICON_WARN} [yellow][WARNING][/] {text}")
        elif level == "UNAVAILABLE":
            console.print(f"{ICON_WARN} [dim][UNAVAILABLE][/] {text}")
        else:
            has_failed = True
            console.print(f"{ICON_FAIL} [red][FAILED][/] {text}")

    try:
        settings = (
            StudioSettings(studio_db_path=Path(db_path).expanduser().resolve())
            if db_path is not None
            else StudioSettings()
        )
        configure_studio_logging(level=settings.studio_log_level)
        _emit_status("HEALTHY", "Studio configuration loaded")
    except Exception as exc:
        _emit_status("FAILED", f"Configuration error: {exc}")
        raise typer.Exit(1) from exc

    _emit_status("HEALTHY", f"TORQ STUDIO v{__version__} on Python {sys.version.split()[0]}")

    resolved_db = settings.resolve_studio_db_path(create_parent=False)
    from torq_studio.persistence.factory_store import SCHEMA_VERSION

    if resolved_db.exists():
        try:
            conn = sqlite3.connect(f"file:{resolved_db}?mode=ro", uri=True, timeout=3.0)
            try:
                ic_row = conn.execute("PRAGMA integrity_check").fetchone()
                ic_val = str(ic_row[0]) if ic_row else "unknown"
                has_mig = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
                ).fetchone()
                schema_ver = 0
                if has_mig:
                    v_row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
                    schema_ver = int(v_row[0]) if v_row and v_row[0] is not None else 0
            finally:
                conn.close()

            if ic_val.lower() != "ok":
                _emit_status(
                    "FAILED",
                    f"Studio DB integrity check failed ({resolved_db}): {ic_val}",
                )
            elif schema_ver < SCHEMA_VERSION:
                _emit_status(
                    "WARNING",
                    f"Studio DB at {resolved_db} schema v{schema_ver} "
                    f"(pending migration to v{SCHEMA_VERSION})",
                )
            else:
                _emit_status(
                    "HEALTHY",
                    f"Studio DB {resolved_db} "
                    f"(schema v{schema_ver}/{SCHEMA_VERSION}, integrity={ic_val})",
                )
        except Exception as exc:
            _emit_status("FAILED", f"Studio DB unreadable ({resolved_db}): {exc}")
    else:
        _emit_status(
            "UNAVAILABLE",
            f"Studio DB not initialized yet at {resolved_db} "
            f"(auto-created on first run, target schema v{SCHEMA_VERSION})",
        )

    # Workspace safety, budgets & concurrency invariants
    try:
        wt_dir = settings.resolve_studio_worktrees_dir(create=False)
        _emit_status(
            "HEALTHY",
            f"Workspace safety: artifact subpath={settings.artifact_storage_relpath}, "
            f"worktrees={wt_dir}, concurrency_enabled={settings.concurrency_enabled} "
            f"(dev_cap={settings.max_concurrent_developers}, "
            f"agent_cap={settings.max_concurrent_agents})",
        )
        _emit_status(
            "HEALTHY",
            f"Execution budgets: groq={settings.get_provider_timeout('groq')}s, "
            f"gemini={settings.get_provider_timeout('gemini')}s, "
            f"ollama={settings.get_provider_timeout('ollama')}s, "
            f"agent={settings.agent_execution_timeout_seconds}s, "
            f"stage={settings.workflow_stage_timeout_seconds}s, "
            f"iters={settings.studio_max_agent_iterations}, "
            f"tools={settings.max_tool_calls_per_execution}",
        )
    except Exception as exc:
        _emit_status("FAILED", f"Workspace safety configuration invalid: {exc}")

    # Local offline UI assets verification
    code_ui_dir = Path(__file__).resolve().parent.parent / "torq_code" / "ui"
    studio_ui_dir = Path(__file__).resolve().parent / "ui" / "static"
    required_assets = [
        code_ui_dir / "index.html",
        code_ui_dir / "static" / "vendor" / "tailwind.min.css",
        code_ui_dir / "static" / "vendor" / "purify.min.js",
        code_ui_dir / "static" / "vendor" / "marked.min.js",
        studio_ui_dir / "workbench.css",
        studio_ui_dir / "workbench_app.js",
    ]
    missing_assets = [p.name for p in required_assets if not p.is_file()]
    if missing_assets:
        _emit_status("WARNING", f"UI static assets incomplete (missing: {missing_assets})")
    else:
        _emit_status(
            "HEALTHY",
            f"UI static assets verified ({len(required_assets)} core offline bundles present)",
        )

    table = Table(title="Provider Status (no external paid API probes)", box=box.SIMPLE)
    table.add_column("Priority / Provider", style="bold")
    table.add_column("Model")
    table.add_column("Timeout")
    table.add_column("Configured")
    table.add_column("Status")

    ollama_mgr = OllamaRuntimeManager.get_instance()
    ollama_reachable = ollama_mgr.is_server_reachable_sync()
    ollama_exe = ollama_mgr.find_ollama_executable()
    ollama_has_model = False
    if ollama_reachable:
        with suppress(Exception):
            import httpx

            resp = httpx.get(f"{settings.ollama_base_url}/api/tags", timeout=2.0)
            if resp.status_code == 200:
                models_list = [m.get("name", "") for m in resp.json().get("models", [])]
                model_base = settings.ollama_model.split(":")[0].lower()
                ollama_has_model = any(m.lower().startswith(model_base) for m in models_list)

    configured_providers = settings.get_configured_providers()
    first_cfg = settings.model_provider_order[0]
    fallback_prim = first_cfg if isinstance(first_cfg, ProviderName) else ProviderName(str(first_cfg))
    primary_provider = configured_providers[0] if configured_providers else fallback_prim
    ordered_providers: list[ProviderName] = [
        p if isinstance(p, ProviderName) else ProviderName(str(p))
        for p in settings.model_provider_order
    ]
    for p in ProviderName:
        if p not in ordered_providers:
            ordered_providers.append(p)

    for rank, provider in enumerate(ordered_providers, start=1):
        configured = settings.is_provider_configured(provider)
        role_tag = " [PRIMARY]" if provider == primary_provider else ""
        t_sec = f"{settings.get_provider_timeout(provider.value)}s"
        if provider == ProviderName.GROQ:
            model = settings.groq_model
            qwen_note = " + Qwen3.8" if settings.groq_qwen_api_key else ""
            status = (
                f"[green]HEALTHY (configured{qwen_note})[/]"
                if configured
                else "[dim]UNAVAILABLE (not configured)[/]"
            )
        elif provider == ProviderName.GEMINI:
            model = settings.gemini_model
            status = (
                "[green]HEALTHY (configured, secondary)[/]"
                if configured
                else "[dim]UNAVAILABLE (not configured)[/]"
            )
        else:
            model = settings.ollama_model
            if ollama_reachable and ollama_has_model:
                status = f"[green]HEALTHY ({model})[/]"
            elif ollama_reachable:
                status = f"[yellow]WARNING (model '{model}' missing)[/]"
            elif ollama_exe:
                status = "[yellow]WARNING (offline; auto-starts with 'torq-studio ui')[/]"
            else:
                status = "[dim]UNAVAILABLE (not installed)[/]"

        table.add_row(
            f"#{rank} {provider.value}{role_tag}",
            model,
            t_sec,
            "yes" if configured else "no",
            status,
        )

    console.print(table)

    if settings.allow_cloud_inference:
        _emit_status("WARNING", "Cloud inference enabled (ALLOW_CLOUD_INFERENCE=true)")
    else:
        _emit_status("HEALTHY", "Cloud inference disabled (local-only privacy default)")

    try:
        health = asyncio.run(DockerHealthManager.get_instance().check_health(force_refresh=True))
    except Exception:
        health = {"available": False, "status": "error", "message": "Docker probe failed."}

    if health.get("available"):
        ver = health.get("engine_version") or "ready"
        img = health.get("image")
        _emit_status("HEALTHY", f"Docker Sandbox ready — image '{img}' on Engine {ver}")
    elif health.get("running") and health.get("status") == "image_missing":
        _emit_status("WARNING", f"Docker running, sandbox image missing: {health.get('message')}")
    else:
        _emit_status("UNAVAILABLE", f"Docker Sandbox unavailable: {health.get('message')}")

    console.print()
    if has_failed:
        console.print("[bold red]Doctor check detected FAILED subsystem(s).[/]")
        raise typer.Exit(1)
    console.print("[bold green]Doctor check complete.[/]")


@app.command(name="provider-test")
def provider_test(
    provider: str = typer.Option(
        "groq", "--provider", "-p", help="Provider name: groq, gemini, or ollama"
    ),
    model: str | None = typer.Option(None, "--model", "-m", help="Optional model ID override"),
    live: bool = typer.Option(
        True, "--live/--metadata-only", help="Run a minimal single-turn completion test"
    ),
) -> None:
    """Explicitly test a provider's configuration, discovery, and live inference readiness."""
    from torq_code.gateway import ConversationMessage, InferenceRequest, MessageRole
    from torq_code.gateway.model_gateway import ModelGateway
    from torq_code.gateway.model_registry import ModelRegistry

    settings = StudioSettings()
    cleaned = provider.strip().lower()
    try:
        penum = ProviderName(cleaned)
    except ValueError as exc:
        console.print(f"{ICON_FAIL} Unknown provider '{provider}'. Use groq, gemini, or ollama.")
        raise typer.Exit(1) from exc

    gateway = ModelGateway(settings)
    adapter = gateway.get_provider(penum)
    if adapter is None:
        console.print(f"{ICON_FAIL} Provider '{cleaned}' is not initialized.")
        raise typer.Exit(1)

    target_model = model or adapter.model_id
    configured = (
        adapter.is_configured_for_model(target_model)
        if penum == ProviderName.GROQ and hasattr(adapter, "is_configured_for_model")
        else adapter.is_configured()
    )
    if not configured:
        console.print(f"{ICON_FAIL} Provider '{cleaned}' ({target_model}) is not configured.")
        raise typer.Exit(1)

    async def _run() -> dict[str, object]:
        discovery: dict[str, object] | None = None
        if penum == ProviderName.GROQ:
            discovery = await ModelRegistry.discover_groq_models(settings)
        if hasattr(adapter, "probe_status"):
            if penum == ProviderName.GROQ:
                probe_state, probe_detail = await adapter.probe_status(target_model, force=True)
            else:
                probe_state, probe_detail = await adapter.probe_status(force=True)
        else:
            probe_state, probe_detail = ("configured", "ready")

        out: dict[str, object] = {
            "provider": cleaned,
            "model": target_model,
            "configured": configured,
            "metadata_status": probe_state,
            "metadata_detail": probe_detail,
            "discovery": discovery,
        }
        if not live:
            return out
        if penum != ProviderName.OLLAMA and not settings.allow_cloud_inference:
            out["ok"] = False
            out["error"] = "ALLOW_CLOUD_INFERENCE=false"
            return out
        req = InferenceRequest(
            messages=[
                ConversationMessage(
                    role=MessageRole.USER,
                    content='Respond with exact JSON: {"ok": true}',
                )
            ],
            provider=cleaned,
            model=target_model,
            max_tokens=32,
            temperature=0.0,
            timeout_seconds=min(float(settings.get_provider_timeout(cleaned)), 30.0),
            response_format_json=cleaned != "ollama",
            strict_provider=True,
            allow_cloud_inference=settings.allow_cloud_inference,
            allow_cloud_code_context=settings.allow_cloud_code_context,
        )
        resp = await gateway.complete(req)
        out.update({
            "ok": True,
            "actual_provider": resp.provider,
            "actual_model": resp.model,
            "latency_ms": round(resp.latency_ms or 0.0, 2),
            "tokens": resp.usage.model_dump(mode="json") if resp.usage else None,
            "rate_limit": resp.rate_limit,
        })
        return out

    try:
        summary = asyncio.run(_run())
    except Exception as exc:
        console.print(f"{ICON_FAIL} Provider test failed: {exc}")
        raise typer.Exit(1) from exc

    typer.echo(json.dumps(summary, indent=2, default=str))
    if not summary.get("ok", summary.get("metadata_status") == "reachable"):
        raise typer.Exit(1)


@app.command(name="config")
def config_show() -> None:
    """Show safe (non-secret) TORQ STUDIO configuration."""
    settings = StudioSettings()
    safe = settings.get_safe_studio_display()

    table = Table(title="TORQ STUDIO Configuration", box=box.SIMPLE)
    table.add_column("Setting", style="bold")
    table.add_column("Value")

    for key, value in safe.items():
        table.add_row(key, str(value))

    console.print(table)


@app.command()
def ui(
    host: str = typer.Option("127.0.0.1", "--host", "-h", help="Host interface to bind"),
    port: int = typer.Option(8000, "--port", "-p", help="Port to listen on"),
    workspace: str = typer.Option(".", "--workspace", "-w", help="Workspace path"),
    db_path: str | None = typer.Option(None, "--db", help="Optional path to studio.db"),
    open_browser: bool = typer.Option(True, "--open/--no-open", help="Automatically open browser"),
) -> None:
    """Launch the TORQ STUDIO Factory Workbench Web UI."""
    import threading
    import time
    import webbrowser

    import uvicorn

    from torq_code.ui import create_ui_app

    ws_path = str(Path(workspace).resolve())
    resolved_db = Path(db_path).expanduser().resolve() if db_path else None
    url = f"http://{host}:{port}"
    fastapi_app = create_ui_app(
        workspace_root=ws_path,
        studio_db_path=resolved_db,
    )
    if open_browser:
        def _open_later() -> None:
            time.sleep(1.1)
            webbrowser.open(url)

        threading.Thread(target=_open_later, daemon=True).start()
    console.print(f"[bold cyan]{__app_name__}[/] Factory Workbench running at [underline]{url}[/]")
    uvicorn.run(fastapi_app, host=host, port=port, log_level="info")


@app.command()
def init(
    path: str = typer.Argument(".", help="Project path to initialize"),
) -> None:
    """Initialize TORQ STUDIO configuration for a workspace."""
    from torq_code.cli import init as legacy_init

    legacy_init(path=path)


workflow_app = typer.Typer(
    name="workflow",
    help="Inspect and control TORQ STUDIO Full SDLC workflows.",
)
app.add_typer(workflow_app, name="workflow")


def _build_workflow_service(db_path: str | None = None) -> FullSDLCFactoryService:
    from torq_studio.quality.quality_workflow import compose_full_sdlc_factory
    from torq_studio.workflows.service import FullSDLCFactoryService

    settings = (
        StudioSettings(studio_db_path=Path(db_path))
        if db_path is not None
        else StudioSettings()
    )
    orchestrator = compose_full_sdlc_factory(settings=settings)
    return FullSDLCFactoryService(orchestrator)


@workflow_app.command(name="status")
def workflow_status(
    workflow_id: str = typer.Argument(..., help="Workflow run identifier"),
    db_path: str | None = typer.Option(None, "--db", help="Optional path to studio.db"),
    as_json: bool = typer.Option(False, "--json", help="Emit JSON status payload"),
) -> None:
    """Display consolidated SDLC workflow status."""
    svc = _build_workflow_service(db_path)
    status = svc.get_workflow_status(workflow_id)
    if as_json:
        typer.echo(json.dumps(status, indent=2, default=str))
        return
    table = Table(title=f"Workflow {workflow_id} ({status['status']})", box=box.SIMPLE)
    table.add_column("Seq", style="bold")
    table.add_column("Stage")
    table.add_column("Status")
    table.add_column("Retries")
    for st in status["stages"]:
        table.add_row(str(st["sequence"]), st["stage_id"], st["status"], str(st["retry_count"]))
    console.print(table)


@workflow_app.command(name="events")
def workflow_events(
    workflow_id: str = typer.Argument(..., help="Workflow run identifier"),
    db_path: str | None = typer.Option(None, "--db", help="Optional path to studio.db"),
) -> None:
    """List redacted workflow audit events."""
    svc = _build_workflow_service(db_path)
    events = svc.get_events(workflow_id)
    typer.echo(json.dumps([ev.model_dump(mode="json") for ev in events], indent=2))


@workflow_app.command(name="artifacts")
def workflow_artifacts(
    workflow_id: str = typer.Argument(..., help="Workflow run identifier"),
    latest_only: bool = typer.Option(False, "--latest", help="Only list latest versions"),
    db_path: str | None = typer.Option(None, "--db", help="Optional path to studio.db"),
) -> None:
    """List verified immutable artifacts for a workflow."""
    svc = _build_workflow_service(db_path)
    artifacts = svc.list_artifacts(workflow_id, latest_only=latest_only)
    typer.echo(
        json.dumps(
            [
                {
                    "artifact_id": a.artifact_id,
                    "version": a.version,
                    "artifact_type": a.artifact_type,
                    "stage_id": a.stage_id,
                    "approval_status": a.approval_status,
                    "content_hash": a.content_hash,
                }
                for a in artifacts
            ],
            indent=2,
        )
    )


@workflow_app.command(name="lineage")
def workflow_lineage(
    workflow_id: str = typer.Argument(..., help="Workflow run identifier"),
    db_path: str | None = typer.Option(None, "--db", help="Optional path to studio.db"),
) -> None:
    """Display full immutable artifact provenance graph."""
    svc = _build_workflow_service(db_path)
    report = svc.get_lineage(workflow_id)
    typer.echo(json.dumps(report.model_dump(mode="json"), indent=2))


@workflow_app.command(name="approvals")
def workflow_approvals(
    workflow_id: str | None = typer.Option(None, "--workflow-id", help="Filter by workflow"),
    db_path: str | None = typer.Option(None, "--db", help="Optional path to studio.db"),
) -> None:
    """List pending human approval gates."""
    svc = _build_workflow_service(db_path)
    pending = svc.list_pending_approvals(workflow_id=workflow_id)
    typer.echo(json.dumps([p.model_dump(mode="json") for p in pending], indent=2))


@workflow_app.command(name="approve")
def workflow_approve(
    workflow_id: str = typer.Argument(..., help="Workflow run identifier"),
    approval_id: str | None = typer.Option(None, "--approval-id", help="Approval ID"),
    stage_id: str | None = typer.Option(None, "--stage-id", help="Stage ID"),
    actor_id: str = typer.Option("user", "--actor", help="Approver actor ID"),
    feedback: str | None = typer.Option(None, "--feedback", help="Optional feedback"),
    db_path: str | None = typer.Option(None, "--db", help="Optional path to studio.db"),
) -> None:
    """Approve a pending stage gate."""
    svc = _build_workflow_service(db_path)
    apr, run = svc.approve_stage(
        workflow_id,
        approval_id=approval_id,
        stage_id=stage_id,
        actor_id=actor_id,
        feedback=feedback,
    )
    typer.echo(
        json.dumps(
            {
                "approval_id": apr.approval_id,
                "status": apr.status.value,
                "workflow_status": run.status.value,
            },
            indent=2,
        )
    )


@workflow_app.command(name="reject")
def workflow_reject(
    workflow_id: str = typer.Argument(..., help="Workflow run identifier"),
    approval_id: str | None = typer.Option(None, "--approval-id", help="Approval ID"),
    stage_id: str | None = typer.Option(None, "--stage-id", help="Stage ID"),
    actor_id: str = typer.Option("user", "--actor", help="Approver actor ID"),
    feedback: str | None = typer.Option(None, "--feedback", help="Rejection reason"),
    db_path: str | None = typer.Option(None, "--db", help="Optional path to studio.db"),
) -> None:
    """Reject a pending stage gate and block downstream execution."""
    svc = _build_workflow_service(db_path)
    apr, run = svc.reject_stage(
        workflow_id,
        approval_id=approval_id,
        stage_id=stage_id,
        actor_id=actor_id,
        feedback=feedback,
    )
    typer.echo(
        json.dumps(
            {
                "approval_id": apr.approval_id,
                "status": apr.status.value,
                "workflow_status": run.status.value,
            },
            indent=2,
        )
    )


@workflow_app.command(name="request-changes")
def workflow_request_changes(
    workflow_id: str = typer.Argument(..., help="Workflow run identifier"),
    feedback: str = typer.Option(..., "--feedback", help="Required revision feedback"),
    approval_id: str | None = typer.Option(None, "--approval-id", help="Approval ID"),
    stage_id: str | None = typer.Option(None, "--stage-id", help="Stage ID"),
    actor_id: str = typer.Option("user", "--actor", help="Reviewer actor ID"),
    db_path: str | None = typer.Option(None, "--db", help="Optional path to studio.db"),
) -> None:
    """Request revisions on a pending stage approval gate."""
    svc = _build_workflow_service(db_path)
    apr, run = svc.request_stage_changes(
        workflow_id,
        feedback=feedback,
        approval_id=approval_id,
        stage_id=stage_id,
        actor_id=actor_id,
    )
    typer.echo(
        json.dumps(
            {
                "approval_id": apr.approval_id,
                "status": apr.status.value,
                "workflow_status": run.status.value,
            },
            indent=2,
        )
    )


@workflow_app.command(name="pause")
def workflow_pause(
    workflow_id: str = typer.Argument(..., help="Workflow run identifier"),
    actor_id: str = typer.Option("user", "--actor", help="Actor ID"),
    reason: str = typer.Option("paused via CLI", "--reason", help="Pause reason"),
    db_path: str | None = typer.Option(None, "--db", help="Optional path to studio.db"),
) -> None:
    """Pause an active workflow cleanly."""
    svc = _build_workflow_service(db_path)
    run = svc.pause_workflow(workflow_id, actor_id=actor_id, reason=reason)
    typer.echo(json.dumps({"workflow_id": run.workflow_id, "status": run.status.value}, indent=2))


@workflow_app.command(name="cancel")
def workflow_cancel(
    workflow_id: str = typer.Argument(..., help="Workflow run identifier"),
    actor_id: str = typer.Option("user", "--actor", help="Actor ID"),
    reason: str = typer.Option("cancelled via CLI", "--reason", help="Cancellation reason"),
    db_path: str | None = typer.Option(None, "--db", help="Optional path to studio.db"),
) -> None:
    """Cancel an active workflow and pending approvals."""
    svc = _build_workflow_service(db_path)
    run = svc.cancel_workflow(workflow_id, actor_id=actor_id, reason=reason)
    typer.echo(json.dumps({"workflow_id": run.workflow_id, "status": run.status.value}, indent=2))


@workflow_app.command(name="retry")
def workflow_retry(
    workflow_id: str = typer.Argument(..., help="Workflow run identifier"),
    stage_id: str = typer.Argument(..., help="Failed stage identifier to retry"),
    actor_id: str = typer.Option("user", "--actor", help="Actor ID"),
    reason: str = typer.Option("manual retry via CLI", "--reason", help="Retry reason"),
    wait: bool = typer.Option(
        True, "--wait/--prepare-only", help="Resume workflow execution immediately"
    ),
    db_path: str | None = typer.Option(None, "--db", help="Optional path to studio.db"),
) -> None:
    """Safely retry a failed workflow stage while preserving previous failed telemetry."""
    svc = _build_workflow_service(db_path)
    run = asyncio.run(
        svc.retry_failed_stage(
            workflow_id,
            stage_id,
            actor_id=actor_id,
            reason=reason,
            resume=wait,
        )
    )
    typer.echo(
        json.dumps(
            {
                "workflow_id": run.workflow_id,
                "status": run.status.value,
                "current_stage_id": run.current_stage_id,
                "failure_reason": run.failure_reason,
            },
            indent=2,
        )
    )


@workflow_app.command(name="delivery")
def workflow_delivery(
    workflow_id: str = typer.Argument(..., help="Workflow run identifier"),
    db_path: str | None = typer.Option(None, "--db", help="Optional path to studio.db"),
) -> None:
    """Print persisted FullSDLCFinalReport for a completed/blocked workflow."""
    svc = _build_workflow_service(db_path)
    report = svc.get_final_delivery_report(workflow_id)
    if report is None:
        console.print(f"[yellow]No delivery report found for workflow '{workflow_id}'.[/]")
        raise typer.Exit(code=1)
    typer.echo(json.dumps(report.model_dump(mode="json"), indent=2))


if __name__ == "__main__":
    app()
