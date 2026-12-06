"""Comprehensive P1 reliability and functionality regression suite (AUD-10 through AUD-18)."""

from __future__ import annotations

import asyncio
import typing
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from torq_code.agent.checkpoint import RunCheckpointManager
from torq_code.agent.constraints import extract_task_constraints
from torq_code.agent.controller import AgentController
from torq_code.agent.events import RunEventBroadcaster
from torq_code.agent.memory import ExecutionMode
from torq_code.agent.state import EventType, RunPhase, RunState
from torq_code.cli import app as cli_app
from torq_code.config import ProviderName, Settings
from torq_code.errors import ProviderAuthError, ToolPermissionError
from torq_code.gateway import (
    ConversationMessage,
    InferenceRequest,
    InferenceResponse,
    MessageRole,
    ProviderHealth,
    ResponseKind,
    ToolCallRequest,
)
from torq_code.gateway.circuit_breaker import CircuitBreaker, CircuitState
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.gateway.model_registry import CANONICAL_MODELS, ModelRegistry
from torq_code.providers.gemini_provider import GeminiProvider
from torq_code.providers.groq_provider import GroqProvider
from torq_code.providers.ollama_provider import OllamaProvider
from torq_code.tools.mutations import DeleteDirectoryRecursiveTool
from torq_code.tools.registry import create_default_registry
from torq_code.tools.testing import RunPytestTool
from torq_code.ui.app import create_ui_app
from torq_code.ui.session_store import SQLiteSessionStore, scrub_secrets
from torq_code.workspace.snapshot import WorkspaceSnapshotManager


def test_aud10_cli_run_apply_and_init_env_example(tmp_path: Path) -> None:
    """AUD-10 / AUD-18: `torq run --apply` commits snapshot changes; `torq init` copies bundled `.env.example`."""
    runner = CliRunner()
    ws = tmp_path / "cli_proj"
    ws.mkdir()

    # torq init must find packaged .env.example
    res_init = runner.invoke(cli_app, ["init", str(ws)])
    assert res_init.exit_code == 0
    assert (ws / ".env").is_file()

    # torq run --apply must commit Agent edits to ws instead of abandoning them in .torq/snapshots/
    with patch("torq_code.agent.controller.AgentController.execute_task") as mock_exec:
        async def _fake_exec(task: str, workspace_root: str, **kwargs):
            sdir = WorkspaceSnapshotManager.create_snapshot("cli-apply-1", workspace_root)
            (sdir / "hello_cli.py").write_text("print('applied from cli')\n", encoding="utf-8")
            st = RunState(run_id="cli-apply-1", task=task, workspace_root=workspace_root, mode=ExecutionMode.AGENT)
            st.record_file_change("hello_cli.py", "create_file")
            st.set_phase(RunPhase.COMPLETED)
            st.final_report = "Created hello_cli.py"
            return st

        mock_exec.side_effect = _fake_exec
        with patch("torq_code.config.Settings.get_configured_providers", return_value=[ProviderName.OLLAMA]):
            res_run = runner.invoke(cli_app, ["run", "Create hello_cli.py", "-w", str(ws), "--offline", "--apply"])
        assert res_run.exit_code == 0
        assert (ws / "hello_cli.py").is_file()
        assert "applied from cli" in (ws / "hello_cli.py").read_text(encoding="utf-8")


def test_aud11_offline_static_assets_no_cdn_urls(tmp_path: Path) -> None:
    """AUD-11: Web UI uses zero external CDN URLs and serves all vendor JS/CSS/font assets locally."""
    app = create_ui_app(workspace_root=str(tmp_path), settings=Settings(), projects_file=tmp_path / "projects.json")
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    html = client.get("/").text
    assert "cdn.tailwindcss.com" not in html
    assert "cdn.jsdelivr.net" not in html
    assert "cdnjs.cloudflare.com" not in html
    assert "fonts.googleapis.com" not in html

    for asset_path in (
        "/static/vendor/tailwind.min.css",
        "/static/vendor/purify.min.js",
        "/static/vendor/marked.min.js",
        "/static/vendor/highlight.min.js",
        "/static/vendor/github-dark.min.css",
        "/static/vendor/fa/css/all.min.css",
    ):
        resp = client.get(asset_path)
        assert resp.status_code == 200, f"Missing offline vendor asset: {asset_path}"


def test_aud12_sensitive_get_auth_and_ipv6_localhost(tmp_path: Path) -> None:
    """AUD-12: Sensitive GET endpoints require auth token/cookie while IPv6 [::1]:8000 is allowed."""
    (tmp_path / "main.py").write_text("x = 1\n", encoding="utf-8")
    app = create_ui_app(workspace_root=str(tmp_path), settings=Settings(), projects_file=tmp_path / "projects.json")

    anon = TestClient(app)
    assert anon.get("/api/status").status_code == 200
    assert anon.get("/api/file", params={"path": "main.py"}).status_code == 401
    assert anon.get("/api/search", params={"q": "main"}).status_code == 401
    assert anon.get("/api/workspace").status_code == 401
    assert anon.get("/api/sessions").status_code == 401
    assert anon.get("/api/knowledge").status_code == 401

    auth = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})
    assert auth.get("/api/file", params={"path": "main.py"}).status_code == 200
    ipv6_res = auth.get("/api/status", headers={"Host": "[::1]:8000"})
    assert ipv6_res.status_code == 200


def test_aud13_sqlite_connection_closes_corrupt_recovery_and_secret_scrubbing(tmp_path: Path) -> None:
    """AUD-13: SQLite DB closes handles cleanly on Windows, recovers corrupt DBs, and scrubs expanded tokens."""
    db_file = tmp_path / "sessions.db"
    store = SQLiteSessionStore(db_path=db_file)
    store.save_session(
        str(tmp_path),
        {
            "id": "session-1",
            "name": "Session 1",
            "mode": "agent",
            "working_memory": None,
            "history": [{"user": "token ghp_1234567890abcdefghij123456 and sk-ant-1234567890abcdef12 and AKIAIOSFODNN7EXAMPLE"}],
            "task_history": [],
        },
    )
    loaded = store.load_workspace_sessions(str(tmp_path))
    hist_text = str(loaded["session-1"]["history"])
    assert "ghp_" not in hist_text
    assert "sk-ant-" not in hist_text
    assert "AKIAIOSFODNN7EXAMPLE" not in hist_text
    assert "[REDACTED_SECRET]" in hist_text

    # Unlinking DB immediately while process runs must NOT raise PermissionError on Windows
    db_file.unlink()
    assert not db_file.exists()

    # Corrupt DB recovery
    db_file.write_bytes(b"NOT A VALID SQLITE FILE")
    recovered = SQLiteSessionStore(db_path=db_file)
    assert isinstance(recovered.load_workspace_sessions(str(tmp_path)), dict)

    # Check expanded scrub_secrets patterns directly
    raw_pem = "-----BEGIN RSA PRIVATE KEY-----\nabc123\n-----END RSA PRIVATE KEY-----"
    assert raw_pem not in scrub_secrets(raw_pem)

    # Check RunCheckpointManager & RunState scrub secrets on disk
    st = RunState(run_id="run-scrub-1", task="use Bearer super_secret_token_999", workspace_root=str(tmp_path))
    state_path = st.save_to_disk()
    assert "super_secret_token_999" not in state_path.read_text(encoding="utf-8")
    RunCheckpointManager.save_checkpoint(str(tmp_path), st, "session-1")
    cp_text = (tmp_path / ".torq" / "checkpoints" / "run-scrub-1.json").read_text(encoding="utf-8")
    assert "super_secret_token_999" not in cp_text


@pytest.mark.asyncio
async def test_aud14_gateway_qwen_routing_ollama_model_registry_immutability_and_gemini_timeout() -> None:
    """AUD-14: Ollama qwen2.5-coder routes without GROQ_QWEN_API_KEY, Ollama respects request.model, globals stay immutable, Gemini health times out."""
    settings = Settings(
        groq_api_key="gsk_primary_only",
        groq_qwen_api_key="",
        ollama_model="qwen2.5-coder:7b",
        model_provider_order=[ProviderName.GROQ, ProviderName.OLLAMA],
        allow_cloud_inference=True,
    )
    gw = ModelGateway(settings)

    ollama_mock = MagicMock()
    ollama_mock.is_configured.return_value = True
    ollama_mock.name = "ollama"
    ollama_mock.model_id = "qwen2.5-coder:7b"
    ollama_mock.complete = AsyncMock(
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text="Local Ollama responded cleanly",
        )
    )
    gw._providers[ProviderName.OLLAMA] = ollama_mock

    # Must NOT raise ProviderAuthError for GROQ_QWEN_API_KEY
    resp = await gw.complete(
        InferenceRequest(
            messages=[ConversationMessage(role=MessageRole.USER, content="hi")],
            model="qwen2.5-coder:7b",
            provider=None,
        )
    )
    assert resp.provider == "ollama"

    # OllamaProvider must respect request.model override
    op = OllamaProvider(settings)
    fake_client = MagicMock()
    fake_client.is_closed = False
    fake_client.get = AsyncMock(return_value=MagicMock(status_code=200, json=lambda: {"models": [{"name": "llama3:8b"}]}))
    fake_post_resp = MagicMock()
    fake_post_resp.raise_for_status = MagicMock()
    fake_post_resp.json.return_value = {"message": {"content": '{"action": "final_response", "text": "ok"}'}, "model": "llama3:8b"}
    fake_client.post = AsyncMock(return_value=fake_post_resp)
    op._client = fake_client
    await op.complete(InferenceRequest(messages=[ConversationMessage(role=MessageRole.USER, content="test")], model="llama3:8b"))
    posted_payload = fake_client.post.call_args.kwargs["json"]
    assert posted_payload["model"] == "llama3:8b"

    # ModelRegistry.get_all_models must not mutate global CANONICAL_MODELS
    orig_gemini_id = next(m.model_id for m in CANONICAL_MODELS if m.key == "gemini_3_8_flash")
    custom_models = ModelRegistry.get_all_models(Settings(gemini_model="gemini-custom-test"))
    assert next(m.model_id for m in custom_models if m.key == "gemini_3_8_flash") == "gemini-custom-test"
    assert next(m.model_id for m in CANONICAL_MODELS if m.key == "gemini_3_8_flash") == orig_gemini_id

    # GroqProvider type hints work (`Optional` imported cleanly)
    hints = typing.get_type_hints(GroqProvider.__init__)
    assert "model_id" in hints

    # GeminiProvider.health_check enforces timeout
    gp = GeminiProvider(Settings(gemini_api_key="test-key"))
    slow_client = MagicMock()
    async def _never_returns(*args, **kwargs):
        await asyncio.sleep(60)
    slow_client.aio.models.generate_content = _never_returns
    gp._client = slow_client

    def _timeout_close(coro, *args, **kwargs):
        coro.close()
        raise asyncio.TimeoutError()

    with patch("torq_code.providers.gemini_provider.asyncio.wait_for", side_effect=_timeout_close):
        health = await gp.health_check()
    assert health == ProviderHealth.UNAVAILABLE


@pytest.mark.asyncio
async def test_aud15_concurrent_task_rejection_and_circuit_breaker_half_open_guard(tmp_path: Path) -> None:
    """AUD-15: Concurrent POST /api/task rejects with 409; CircuitBreaker permits single HALF_OPEN probe."""
    app = create_ui_app(workspace_root=str(tmp_path), settings=Settings(), projects_file=tmp_path / "projects.json")
    headers = {"X-TORQ-Token": app.state.api_token}

    async def _slow(*args, **kwargs):
        await asyncio.sleep(0.5)
        return RunState(run_id="r1", task="t", workspace_root=str(tmp_path), phase=RunPhase.COMPLETED)

    with patch("torq_code.ui.app.AgentController.execute_task", side_effect=_slow):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
            t1 = asyncio.create_task(client.post("/api/task", json={"run_id": "run-first", "task": "first", "offline": True}, headers=headers))
            await asyncio.sleep(0.08)
            t2 = await client.post("/api/task", json={"run_id": "run-second", "task": "second", "offline": True}, headers=headers)
            assert t2.status_code == 409
            r1 = await t1
            assert r1.status_code == 200

    # CircuitBreaker single-probe lock in HALF_OPEN
    cb = CircuitBreaker("groq", failure_threshold=1, reset_timeout_seconds=0.0)
    cb.record_failure()
    assert cb.state == CircuitState.HALF_OPEN
    assert cb.try_acquire() is True
    assert cb.try_acquire() is False  # Second concurrent caller blocked until probe resolves


@pytest.mark.asyncio
async def test_aud16_agent_cycle_guard_and_explicit_plan_approval_handoff(tmp_path: Path) -> None:
    """AUD-16: Alternating A->B->A->B cycles halt & emit agent.failed; Plan requires explicit approval before Agent handoff."""
    # 1. Alternating cycle detection
    broadcaster = RunEventBroadcaster.get_instance()
    gw = MagicMock()
    gw.complete = AsyncMock(
        side_effect=[
            InferenceResponse(provider="groq", model="m", kind=ResponseKind.TOOL_CALLS, tool_calls=[ToolCallRequest(call_id="1", name="list_files", arguments={"path": "."})]),
            InferenceResponse(provider="groq", model="m", kind=ResponseKind.TOOL_CALLS, tool_calls=[ToolCallRequest(call_id="2", name="get_project_structure", arguments={})]),
            InferenceResponse(provider="groq", model="m", kind=ResponseKind.TOOL_CALLS, tool_calls=[ToolCallRequest(call_id="3", name="list_files", arguments={"path": "."})]),
            InferenceResponse(provider="groq", model="m", kind=ResponseKind.TOOL_CALLS, tool_calls=[ToolCallRequest(call_id="4", name="get_project_structure", arguments={})]),
        ]
    )
    ctrl = AgentController(settings=Settings(), gateway=gw, registry=create_default_registry())
    st = await ctrl.execute_task("Inspect repo", str(tmp_path), mode=ExecutionMode.ASK, run_id="run-cycle-1", session_id="s-cyc")
    assert st.phase == RunPhase.FAILED
    assert any(ev.event_type == EventType.RUN_FAILED for ev in st.events)

    # 2. Plan Mode must NOT auto-approve; subsequent AGENT task without approve_plan ignores unapproved plan
    app = create_ui_app(workspace_root=str(tmp_path), settings=Settings(), projects_file=tmp_path / "projects.json")
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    with patch("torq_code.agent.controller.AgentController.execute_task") as mock_exec:
        async def _plan_run(task: str, workspace_root: str, mode=ExecutionMode.PLAN, **kwargs):
            ps = RunState(run_id="run-plan-1", task=task, workspace_root=workspace_root, mode=ExecutionMode.PLAN, phase=RunPhase.COMPLETED, final_report="1. Step one\n2. Step two")
            ps.working_memory.proposed_plan = "1. Step one\n2. Step two"
            ps.working_memory.plan_approved = False
            ps.working_memory.approved_plan = None
            return ps

        mock_exec.side_effect = _plan_run
        res_p = client.post("/api/task", json={"session_id": "session-1", "task": "Plan calculator", "mode": "plan", "offline": True})
        assert res_p.status_code == 200
        assert res_p.json()["working_memory"]["approved_plan"] is None
        assert res_p.json()["working_memory"]["plan_approved"] is False

    # Unrelated AGENT call without approve_plan must NOT receive approved_plan
    captured_wm = []
    with patch("torq_code.agent.controller.AgentController.execute_task") as mock_exec:
        async def _agent_run(task: str, workspace_root: str, initial_working_memory=None, **kwargs):
            captured_wm.append(initial_working_memory)
            return RunState(run_id="run-ag-1", task=task, workspace_root=workspace_root, mode=ExecutionMode.AGENT, phase=RunPhase.COMPLETED, final_report="Done")

        mock_exec.side_effect = _agent_run
        client.post("/api/task", json={"session_id": "session-1", "task": "Unrelated agent task", "mode": "agent", "offline": True})
        assert captured_wm[-1].approved_plan is None


@pytest.mark.asyncio
async def test_aud17_windows_case_constraints_numeric_filter_nested_delete_and_pytest_flags(tmp_path: Path) -> None:
    """AUD-17: Constraints normalize case/numbers; DeleteDirectoryRecursive blocks nested secrets; RunPytestTool blocks CLI flags."""
    ws = tmp_path / "ws"
    (ws / "src").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "README.md").write_text("# Docs\n", encoding="utf-8")

    # Version numbers (3.11) and prose abbreviations (e.g.) are ignored; README.md protects case variant readme.md
    c = extract_task_constraints("Update src/utils.py only with Python 3.11 (e.g. helpers). Do not create new files and never delete README.md.", str(ws))
    assert "3.11" not in c.target_files
    assert "e.g" not in c.target_files
    ok_sub, _ = c.validate_tool_call("edit_file", {"path": "tests/utils.py"}, str(ws))
    assert not ok_sub
    ok_del, _ = c.validate_tool_call("delete_file", {"path": "readme.md"}, str(ws))
    assert not ok_del

    # Nested .env inside folder blocks delete_directory_recursive
    sub = ws / "bad_folder"
    sub.mkdir()
    (sub / ".env").write_text("SECRET=1\n", encoding="utf-8")
    del_res = await DeleteDirectoryRecursiveTool().execute({"path": "bad_folder"}, str(ws))
    assert not del_res.success
    assert (sub / ".env").is_file()

    # RunPytestTool blocks CLI flag injection
    py_res = await RunPytestTool().execute({"test_path": "--collect-only"}, str(ws))
    assert not py_res.success
    assert "not permitted" in (py_res.error or "").lower()


@pytest.mark.asyncio
async def test_aud18_cloud_code_context_consent_enforced() -> None:
    """AUD-18: allow_cloud_code_context=False prevents cloud providers from receiving code-context requests."""
    settings = Settings(
        gemini_api_key="gem_key",
        model_provider_order=[ProviderName.GEMINI, ProviderName.OLLAMA],
        allow_cloud_inference=True,
        allow_cloud_code_context=False,
    )
    gw = ModelGateway(settings)

    gem_mock = MagicMock()
    gem_mock.is_configured.return_value = True
    gem_mock.name = "gemini"
    gem_mock.complete = AsyncMock(side_effect=AssertionError("Cloud provider MUST be blocked when allow_cloud_code_context=False"))

    ollama_mock = MagicMock()
    ollama_mock.is_configured.return_value = True
    ollama_mock.name = "ollama"
    ollama_mock.model_id = "qwen2.5-coder:7b"
    ollama_mock.complete = AsyncMock(
        return_value=InferenceResponse(provider="ollama", model="qwen2.5-coder:7b", kind=ResponseKind.FINAL, text="Local")
    )
    gw._providers[ProviderName.GEMINI] = gem_mock
    gw._providers[ProviderName.OLLAMA] = ollama_mock

    resp = await gw.complete(
        InferenceRequest(
            messages=[ConversationMessage(role=MessageRole.USER, content="Inspect repo")],
            allow_cloud_inference=True,
            allow_cloud_code_context=False,
            contains_code_context=True,
        )
    )
    assert resp.provider == "ollama"
    assert gem_mock.complete.call_count == 0
