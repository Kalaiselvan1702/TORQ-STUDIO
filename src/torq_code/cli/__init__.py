"""TORQ CODE CLI application — Typer + Rich terminal interface.

Separates CLI presentation from core logic. All commands
delegate to core services rather than containing business logic.
"""

from __future__ import annotations

import asyncio
import sys
from typing import Any, Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich import box

from torq_code import __app_name__, __version__

if sys.platform == "win32":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

app = typer.Typer(
    name="torq",
    help=f"{__app_name__} — Local-first Agentic Software Factory (compatibility CLI)",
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
        False, "--version", "-V", help="Show version and exit.", callback=_version_callback
    ),
) -> None:
    """TORQ STUDIO — Compatibility CLI for inherited single-agent commands."""


@app.command()
def doctor() -> None:
    """Check runtime, configuration, providers, and environment."""
    from torq_code.config import Settings, ProviderName

    console.print(Panel(
        f"[bold cyan]{__app_name__}[/] v{__version__} — System Check",
        box=box.ROUNDED,
    ))

    # Load settings
    try:
        settings = Settings()
        console.print(f"{ICON_OK} Configuration loaded")
    except Exception as e:
        console.print(f"{ICON_FAIL} Configuration error: {e}")
        raise typer.Exit(1)

    # Python version
    console.print(f"{ICON_OK} Python {sys.version.split()[0]}")

    # Provider status
    table = Table(title="Provider Status", box=box.SIMPLE)
    table.add_column("Provider", style="bold")
    table.add_column("Model")
    table.add_column("Configured")
    table.add_column("Status")

    # Probe Ollama reachability & executable for accurate doctor report
    from torq_code.providers.ollama_runtime import OllamaRuntimeManager
    ollama_mgr = OllamaRuntimeManager.get_instance()
    ollama_reachable = ollama_mgr.is_server_reachable_sync()
    ollama_exe = ollama_mgr.find_ollama_executable()
    ollama_has_model = False
    ollama_models_list: list[str] = []

    if ollama_reachable:
        try:
            import httpx
            resp = httpx.get(f"{settings.ollama_base_url}/api/tags", timeout=2.0)
            if resp.status_code == 200:
                ollama_models_list = [m.get("name", "") for m in resp.json().get("models", [])]
                model_base = settings.ollama_model.split(":")[0].lower()
                ollama_has_model = any(m.lower().startswith(model_base) for m in ollama_models_list)
        except Exception:
            ollama_reachable = False

    for provider in settings.model_provider_order:
        configured = settings.is_provider_configured(provider)
        model = {
            ProviderName.GEMINI: settings.gemini_model,
            ProviderName.GROQ: settings.groq_model,
            ProviderName.OLLAMA: settings.ollama_model,
        }.get(provider, "unknown")

        if provider == ProviderName.OLLAMA:
            if not ollama_reachable:
                if ollama_exe:
                    status = "[yellow]offline (auto-starts with 'torq ui')[/]"
                else:
                    status = "[red]offline (not installed)[/]"
            elif not ollama_has_model:
                status = "[yellow]model missing[/]"
            else:
                status = "[green]operational[/]"
        else:
            status = "[green]configured[/]" if configured else "[yellow]not configured[/]"

        table.add_row(
            provider.value,
            model,
            "[green]yes[/]" if configured else "[red]no[/]",
            status,
        )

    console.print(table)

    # Cloud consent
    if settings.allow_cloud_inference:
        console.print(f"{ICON_WARN} Cloud inference: [bold]ENABLED[/]")
        if settings.allow_cloud_code_context:
            console.print(f"{ICON_WARN} Cloud code context sharing: [bold]ENABLED[/]")
        else:
            console.print("[dim]  Cloud code context sharing: disabled[/]")
    else:
        console.print("[dim]  Cloud inference: disabled (local-only mode)[/]")

    # Ollama detailed status
    if settings.is_provider_configured(ProviderName.OLLAMA):
        if ollama_reachable:
            console.print(f"{ICON_OK} Ollama running — {len(ollama_models_list)} model(s) available")
            if ollama_has_model:
                console.print(f"{ICON_OK} Ollama model '{settings.ollama_model}' available")
            else:
                console.print(
                    f"{ICON_WARN} Ollama model '{settings.ollama_model}' not found. "
                    f"Available: {', '.join(ollama_models_list[:5])}"
                )
        elif ollama_exe:
            console.print(
                f"{ICON_WARN} Ollama not running at {settings.ollama_base_url} (Executable: {ollama_exe}). "
                "It will auto-start in the background on 'torq ui'."
            )
        else:
            console.print(f"{ICON_FAIL} Ollama not found. Install from https://ollama.com to use offline inference.")

    # Docker Sandbox status
    from torq_code.execution.docker_manager import DockerHealthManager
    docker_mgr = DockerHealthManager.get_instance()
    docker_status = asyncio.run(docker_mgr.check_health())
    if docker_status.get("available"):
        console.print(f"{ICON_OK} Docker Sandbox ready — image '{docker_status.get('image')}' on Engine {docker_status.get('engine_version')}")
    elif docker_status.get("running"):
        console.print(f"{ICON_WARN} Docker Engine running but sandbox image '{docker_status.get('image')}' is missing")
    elif docker_status.get("installed"):
        console.print(f"{ICON_WARN} Docker Desktop is installed but stopped. Start Docker Desktop to enable sandboxed tests.")
    else:
        console.print(f"{ICON_FAIL} Docker not found. Install Docker Desktop to enable isolated test execution.")

    console.print()
    console.print("[bold green]Doctor check complete.[/]")


@app.command()
def providers() -> None:
    """Show provider readiness and configuration."""
    from torq_code.config import Settings, ProviderName

    settings = Settings()
    safe_config = settings.get_safe_display()

    console.print(Panel(
        "[bold]Provider Configuration[/]",
        box=box.ROUNDED,
    ))

    table = Table(box=box.SIMPLE)
    table.add_column("Setting", style="bold")
    table.add_column("Value")

    for key, value in safe_config.items():
        table.add_row(key, str(value))

    console.print(table)


@app.command(name="config")
def config_show() -> None:
    """Show safe (non-secret) configuration."""
    from torq_code.config import Settings

    settings = Settings()
    safe = settings.get_safe_display()

    table = Table(title="TORQ STUDIO Configuration", box=box.SIMPLE)
    table.add_column("Setting", style="bold")
    table.add_column("Value")

    for key, value in safe.items():
        table.add_row(key, str(value))

    console.print(table)


@app.command()
def run(
    task: str = typer.Argument(..., help="Development task to execute"),
    workspace: str = typer.Option(".", "--workspace", "-w", help="Workspace path"),
    mode: str = typer.Option("agent", "--mode", "-m", help="Execution mode (ask, plan, agent)"),
    offline: bool = typer.Option(False, "--offline", help="Force offline mode (Ollama only)"),
    max_iterations: int = typer.Option(10, "--max-iterations", "-i", help="Maximum agent loop iterations"),
    apply: Optional[bool] = typer.Option(None, "--apply/--no-apply", help="Apply or discard pending Agent snapshot changes"),
) -> None:
    """Execute a one-shot development task."""
    from pathlib import Path
    from torq_code.config import Settings, ProviderName
    from torq_code.gateway.model_gateway import ModelGateway
    from torq_code.tools.registry import create_default_registry
    from torq_code.agent.controller import AgentController
    from torq_code.agent.checkpoint import RunCheckpointManager
    from torq_code.agent.memory import ExecutionMode
    from torq_code.agent.state import RunPhase
    from torq_code.workspace.snapshot import WorkspaceSnapshotManager

    ws_path = str(Path(workspace).resolve())

    # Parse and validate mode
    try:
        exec_mode = ExecutionMode(mode.lower())
    except ValueError:
        console.print(f"{ICON_FAIL} Invalid mode '{mode}'. Choose from: ask, plan, agent.")
        raise typer.Exit(1)

    console.print(Panel(
        f"[bold cyan]{__app_name__}[/] — Task Execution [{exec_mode.value.upper()} MODE]",
        box=box.ROUNDED,
    ))
    console.print(f"[bold]Task:[/] {task}")
    console.print(f"[bold]Workspace:[/] {ws_path}")
    console.print(f"[bold]Mode:[/] [bold cyan]{exec_mode.value.upper()}[/]")
    if offline:
        console.print("[yellow]Provider:[/] Offline (Ollama only)")

    # Load settings
    settings = Settings()
    if offline:
        settings.model_provider_order = [ProviderName.OLLAMA]

    # Verify at least one provider is configured
    configured = settings.get_configured_providers()
    if not configured:
        console.print(
            f"\n{ICON_FAIL} No inference providers are configured. "
            "Please check Ollama service or set GEMINI_API_KEY in .env."
        )
        raise typer.Exit(1)

    # Initialize gateway and tools
    gateway = ModelGateway(settings)
    registry = create_default_registry()

    def terminal_approval(op: str, details: dict[str, Any]) -> bool:
        console.print(Panel(
            f"[bold yellow]Approval Required[/]\nOperation: [bold]{op}[/]\nTarget: {details}",
            box=box.ROUNDED,
        ))
        return typer.confirm("Do you approve this operation?", default=False)

    controller = AgentController(
        settings=settings,
        gateway=gateway,
        registry=registry,
        approval_callback=terminal_approval,
    )

    console.print(f"\n[dim]Starting model-directed agent loop (max {max_iterations} iterations, mode={exec_mode.value})...[/]\n")

    async def _run_and_close():
        try:
            return await controller.execute_task(
                task=task,
                workspace_root=ws_path,
                mode=exec_mode,
                max_iterations=max_iterations,
            )
        finally:
            if hasattr(gateway, "aclose"):
                await gateway.aclose()

    try:
        state = asyncio.run(_run_and_close())
    except KeyboardInterrupt:
        console.print(f"\n{ICON_WARN} Task execution cancelled by user.")
        raise typer.Exit(130)
    except Exception as e:
        console.print(f"\n{ICON_FAIL} Execution failed: {e}")
        raise typer.Exit(1)

    # Save run state
    saved_file = state.save_to_disk()

    # Display final results
    console.print(Panel(
        f"[bold green]Task Execution Result[/] — Mode: [bold cyan]{exec_mode.value.upper()}[/] | Phase: [bold]{state.phase.value}[/]",
        box=box.ROUNDED,
    ))

    if state.final_report:
        console.print(state.final_report)

    if state.changed_files:
        console.print(f"\n[bold]Files Modified ({len(state.changed_files)}):[/]")
        for f in state.changed_files:
            console.print(f"  {ICON_OK} {f.path} ({f.change_type})")

    if exec_mode == ExecutionMode.AGENT and WorkspaceSnapshotManager.snapshot_exists(state.run_id, ws_path):
        pending = WorkspaceSnapshotManager.get_pending_changes(state.run_id, ws_path)
        if pending and state.phase == RunPhase.COMPLETED:
            should_apply: Optional[bool] = apply
            if should_apply is None:
                import sys
                if sys.stdin and sys.stdin.isatty():
                    should_apply = typer.confirm(
                        f"\nApply {len(pending)} staged snapshot change(s) to '{ws_path}'?",
                        default=True,
                    )
            if should_apply is True:
                applied_paths = WorkspaceSnapshotManager.apply_snapshot(state.run_id, ws_path)
                RunCheckpointManager.delete_checkpoint(ws_path, state.run_id)
                console.print(f"\n{ICON_OK} Applied {len(applied_paths)} change(s) to workspace.")
            elif should_apply is False:
                WorkspaceSnapshotManager.discard_snapshot(state.run_id, ws_path)
                RunCheckpointManager.delete_checkpoint(ws_path, state.run_id)
                console.print(f"\n{ICON_WARN} Discarded staged snapshot changes (workspace untouched).")
            else:
                console.print(f"\n[dim]Staged changes retained in snapshot '{state.run_id}'. Re-run with --apply or review in dashboard.[/]")

    console.print(f"\n[dim]Run state saved to: {saved_file}[/]")


@app.command()
def ask(
    query: str = typer.Argument(..., help="Question or explanation query about the codebase"),
    workspace: str = typer.Option(".", "--workspace", "-w", help="Workspace path"),
    offline: bool = typer.Option(False, "--offline", help="Force offline mode (Ollama only)"),
) -> None:
    """Ask questions about the repository (Read-only, 0 file modifications)."""
    run(task=query, workspace=workspace, mode="ask", offline=offline, max_iterations=6)


@app.command()
def plan(
    objective: str = typer.Argument(..., help="Feature or refactor to architect and plan"),
    workspace: str = typer.Option(".", "--workspace", "-w", help="Workspace path"),
    offline: bool = typer.Option(False, "--offline", help="Force offline mode (Ollama only)"),
) -> None:
    """Formulate a step-by-step implementation plan without modifying code."""
    run(task=objective, workspace=workspace, mode="plan", offline=offline, max_iterations=8)


@app.command()
def chat(
    workspace: str = typer.Option(".", "--workspace", "-w", help="Workspace path"),
    offline: bool = typer.Option(False, "--offline", help="Force offline mode (Ollama only)"),
) -> None:
    """Start an interactive agent session."""
    from pathlib import Path
    from torq_code.config import Settings, ProviderName
    from torq_code.gateway.model_gateway import ModelGateway
    from torq_code.tools.registry import create_default_registry
    from torq_code.agent.controller import AgentController
    from torq_code.agent.checkpoint import RunCheckpointManager
    from torq_code.agent.memory import ExecutionMode, WorkingMemory
    from torq_code.agent.state import RunPhase
    from torq_code.workspace.snapshot import WorkspaceSnapshotManager

    ws_path = str(Path(workspace).resolve())

    console.print(Panel(
        f"[bold cyan]{__app_name__}[/] — Interactive Session\n"
        "Commands: [bold]/ask[/], [bold]/plan[/], [bold]/agent[/], [bold]/memory[/], [bold]/apply[/], [bold]/discard[/] | [bold]exit[/] to quit",
        box=box.ROUNDED,
    ))
    console.print(f"[bold]Workspace:[/] {ws_path}")
    if offline:
        console.print("[yellow]Provider:[/] Offline (Ollama only)")

    settings = Settings()
    if offline:
        settings.model_provider_order = [ProviderName.OLLAMA]

    gateway = ModelGateway(settings)
    registry = create_default_registry()

    def terminal_approval(op: str, details: dict[str, Any]) -> bool:
        console.print(Panel(
            f"[bold yellow]Approval Required[/]\nOperation: [bold]{op}[/]\nTarget: {details}",
            box=box.ROUNDED,
        ))
        return typer.confirm("Do you approve this operation?", default=False)

    controller = AgentController(
        settings=settings,
        gateway=gateway,
        registry=registry,
        approval_callback=terminal_approval,
    )

    current_mode = ExecutionMode.AGENT
    last_state = None
    session_wm: Optional[WorkingMemory] = None
    last_pending_run_id: Optional[str] = None

    try:
        while True:
            try:
                mode_color = {"ask": "cyan", "plan": "magenta", "agent": "green"}.get(current_mode.value, "cyan")
                task = console.input(f"\n[bold {mode_color}]torq:{current_mode.value}>[/] ").strip()
                if not task:
                    continue
                if task.lower() in ("exit", "quit", "q"):
                    console.print("[dim]Exiting session. Goodbye![/]")
                    break

                # Handle slash commands
                if task.lower() == "/ask":
                    current_mode = ExecutionMode.ASK
                    console.print(f"{ICON_OK} Switched to [bold cyan]ASK MODE[/] (Read-only explanations & queries).")
                    continue
                elif task.lower() == "/plan":
                    current_mode = ExecutionMode.PLAN
                    console.print(f"{ICON_OK} Switched to [bold magenta]PLAN MODE[/] (Roadmaps & checklists without edits).")
                    continue
                elif task.lower() == "/agent":
                    current_mode = ExecutionMode.AGENT
                    console.print(f"{ICON_OK} Switched to [bold green]AGENT MODE[/] (Autonomous editing + Docker Sandbox).")
                    continue
                elif task.lower() == "/memory":
                    if last_state and last_state.working_memory:
                        console.print(Panel(last_state.working_memory.to_markdown_context(), title="Active Working Memory", box=box.ROUNDED))
                    else:
                        console.print("[dim]No working memory accumulated yet in this session.[/]")
                    continue
                elif task.lower() == "/apply":
                    if last_pending_run_id and WorkspaceSnapshotManager.snapshot_exists(last_pending_run_id, ws_path):
                        applied = WorkspaceSnapshotManager.apply_snapshot(last_pending_run_id, ws_path)
                        RunCheckpointManager.delete_checkpoint(ws_path, last_pending_run_id)
                        last_pending_run_id = None
                        console.print(f"{ICON_OK} Applied {len(applied)} staged change(s) to workspace.")
                    else:
                        console.print("[dim]No pending snapshot changes to apply.[/]")
                    continue
                elif task.lower() == "/discard":
                    if last_pending_run_id and WorkspaceSnapshotManager.snapshot_exists(last_pending_run_id, ws_path):
                        WorkspaceSnapshotManager.discard_snapshot(last_pending_run_id, ws_path)
                        RunCheckpointManager.delete_checkpoint(ws_path, last_pending_run_id)
                        last_pending_run_id = None
                        console.print(f"{ICON_WARN} Discarded staged snapshot changes.")
                    else:
                        console.print("[dim]No pending snapshot changes to discard.[/]")
                    continue

                state = asyncio.run(controller.execute_task(
                    task=task,
                    workspace_root=ws_path,
                    mode=current_mode,
                    initial_working_memory=session_wm,
                ))
                last_state = state
                if state.working_memory and current_mode != ExecutionMode.ASK:
                    session_wm = state.working_memory

                if state.final_report:
                    console.print(f"\n[bold green]Report ({current_mode.value.upper()}):[/]\n{state.final_report}")
                if current_mode == ExecutionMode.PLAN and state.working_memory and (
                    state.working_memory.approved_plan or state.working_memory.plan_steps
                ):
                    if typer.confirm("Approve this plan for Agent Mode execution?", default=True):
                        if session_wm:
                            session_wm.approved_plan = state.final_report
                        current_mode = ExecutionMode.AGENT
                        console.print(f"{ICON_OK} Plan approved! Switched to [bold green]AGENT MODE[/].")
                    else:
                        if session_wm:
                            session_wm.approved_plan = None
                            session_wm.plan_steps = []
                if state.changed_files:
                    for f in state.changed_files:
                        console.print(f"  {ICON_OK} {f.path} ({f.change_type})")
                if current_mode == ExecutionMode.AGENT and WorkspaceSnapshotManager.snapshot_exists(state.run_id, ws_path):
                    pending = WorkspaceSnapshotManager.get_pending_changes(state.run_id, ws_path)
                    if pending and state.phase == RunPhase.COMPLETED:
                        last_pending_run_id = state.run_id
                        if typer.confirm(f"Apply {len(pending)} staged change(s) to workspace?", default=True):
                            applied = WorkspaceSnapshotManager.apply_snapshot(state.run_id, ws_path)
                            RunCheckpointManager.delete_checkpoint(ws_path, state.run_id)
                            last_pending_run_id = None
                            console.print(f"{ICON_OK} Applied {len(applied)} change(s) to workspace.")
                        else:
                            console.print("[dim]Changes kept in snapshot; run /apply or /discard anytime.[/]")

            except (KeyboardInterrupt, EOFError):
                console.print("\n[dim]Session ended.[/]")
                break
    finally:
        if hasattr(gateway, "aclose"):
            try:
                asyncio.run(gateway.aclose())
            except Exception:
                pass


@app.command()
def init(
    path: str = typer.Argument(".", help="Project path to initialize"),
) -> None:
    """Initialize TORQ STUDIO configuration for a workspace."""
    from pathlib import Path as _Path
    import shutil

    target = _Path(path).resolve()
    env_file = target / ".env"
    packaged_example = _Path(__file__).resolve().parent.parent / "config" / ".env.example"
    repo_example = _Path(__file__).resolve().parent.parent.parent.parent / ".env.example"
    env_example = packaged_example if packaged_example.is_file() else repo_example

    if env_file.exists():
        console.print(f"{ICON_WARN} .env file already exists — not overwriting")
    elif env_example.exists():
        shutil.copy2(env_example, env_file)
        console.print(f"{ICON_OK} Created .env from template at {env_file}")
        console.print("[dim]  Edit .env to add your API keys[/]")
    else:
        console.print(f"{ICON_WARN} .env.example not found — create .env manually")

    console.print(f"{ICON_OK} Initialization complete. Run [bold]torq doctor[/] to verify setup.")


@app.command()
def ui(
    host: str = typer.Option("127.0.0.1", "--host", "-h", help="Host interface to bind"),
    port: int = typer.Option(8000, "--port", "-p", help="Port to listen on"),
    workspace: str = typer.Option(".", "--workspace", "-w", help="Workspace path"),
    open_browser: bool = typer.Option(True, "--open/--no-open", help="Automatically open default browser"),
) -> None:
    """Launch the TORQ STUDIO visual Web Dashboard."""
    import socket
    import threading
    import time
    import webbrowser
    import uvicorn
    from pathlib import Path
    from torq_code.ui import create_ui_app

    ws_path = str(Path(workspace).resolve())
    url = f"http://{host}:{port}"

    # Auto-start Ollama in background if not already reachable
    from torq_code.providers.ollama_runtime import OllamaRuntimeManager
    ollama_mgr = OllamaRuntimeManager.get_instance()
    if not ollama_mgr.is_server_reachable_sync():
        if ollama_mgr.find_ollama_executable():
            console.print("[dim]Starting local Ollama service in background...[/]")
            ollama_mgr.start_background_process()

    console.print(Panel(
        f"[bold cyan]{__app_name__}[/] — Web Dashboard\n"
        f"Server running at: [bold underline cyan]{url}[/]\n"
        f"Workspace: [bold]{ws_path}[/]\n"
        f"Press [bold red]Ctrl+C[/] to stop the server.",
        box=box.ROUNDED,
    ))

    fastapi_app = create_ui_app(workspace_root=ws_path)

    if open_browser:
        def _open_when_ready() -> None:
            probe_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
            for _ in range(30):
                try:
                    with socket.create_connection((probe_host, port), timeout=0.25):
                        break
                except OSError:
                    time.sleep(0.15)
            try:
                webbrowser.open(url)
            except Exception:
                pass

        threading.Thread(target=_open_when_ready, daemon=True).start()

    uvicorn.run(fastapi_app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    app()
