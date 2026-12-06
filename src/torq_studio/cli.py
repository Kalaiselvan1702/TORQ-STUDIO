"""TORQ STUDIO CLI entry point (Phase 1 foundation).

Exposes ``torq-studio`` commands for environment diagnostics, safe
configuration inspection, workspace initialization, and launching the
dashboard while delegating core execution services to inherited modules.
"""

from __future__ import annotations

import asyncio
import sys
from contextlib import suppress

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
def doctor() -> None:
    """Check TORQ STUDIO runtime, configuration, storage paths, providers, and Docker."""
    console.print(
        Panel(
            f"[bold cyan]{__app_name__}[/] v{__version__} — System Check",
            box=box.ROUNDED,
        )
    )

    try:
        settings = StudioSettings()
        configure_studio_logging(level=settings.studio_log_level)
        console.print(f"{ICON_OK} Studio configuration loaded")
    except Exception as exc:
        console.print(f"{ICON_FAIL} Configuration error: {exc}")
        raise typer.Exit(1) from exc

    console.print(f"{ICON_OK} Python {sys.version.split()[0]}")
    console.print(f"{ICON_OK} Studio DB path configured: {settings.resolve_studio_db_path()}")
    console.print(
        f"{ICON_OK} Artifact export subpath: {settings.artifact_storage_relpath} "
        f"(concurrency={settings.max_concurrent_developers})"
    )

    table = Table(title="Provider Status", box=box.SIMPLE)
    table.add_column("Provider", style="bold")
    table.add_column("Model")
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

    for provider in ProviderName:
        configured = settings.is_provider_configured(provider)
        if provider == ProviderName.GEMINI:
            model = settings.gemini_model
            status = "[green]configured[/]" if configured else "[dim]not configured[/]"
        elif provider == ProviderName.GROQ:
            model = settings.groq_model
            status = "[green]configured[/]" if configured else "[dim]not configured[/]"
        else:
            model = settings.ollama_model
            if ollama_reachable and ollama_has_model:
                status = f"[green]operational ({model})[/]"
            elif ollama_reachable:
                status = f"[yellow]reachable (model '{model}' missing)[/]"
            elif ollama_exe:
                status = "[yellow]offline (auto-starts with 'torq-studio ui')[/]"
            else:
                status = "[dim]not installed[/]"

        table.add_row(provider.value, model, "yes" if configured else "no", status)

    console.print(table)

    if settings.allow_cloud_inference:
        console.print("  Cloud inference: [yellow]enabled[/]")
    else:
        console.print("  Cloud inference: [green]disabled[/] (local-only mode)")

    try:
        health = asyncio.run(DockerHealthManager.get_instance().check_health(force_refresh=True))
    except Exception:
        health = {"available": False, "status": "error", "message": "Docker probe failed."}

    if health.get("available"):
        ver = health.get("engine_version") or "ready"
        img = health.get("image")
        console.print(f"{ICON_OK} Docker Sandbox ready — image '{img}' on Engine {ver}")
    else:
        console.print(f"{ICON_WARN} Docker Sandbox unavailable: {health.get('message')}")

    console.print()
    console.print("[bold green]Doctor check complete.[/]")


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
    open_browser: bool = typer.Option(True, "--open/--no-open", help="Automatically open browser"),
) -> None:
    """Launch the TORQ STUDIO Web Dashboard."""
    from torq_code.cli import ui as legacy_ui

    legacy_ui(host=host, port=port, workspace=workspace, open_browser=open_browser)


@app.command()
def init(
    path: str = typer.Argument(".", help="Project path to initialize"),
) -> None:
    """Initialize TORQ STUDIO configuration for a workspace."""
    from torq_code.cli import init as legacy_init

    legacy_init(path=path)


if __name__ == "__main__":
    app()
