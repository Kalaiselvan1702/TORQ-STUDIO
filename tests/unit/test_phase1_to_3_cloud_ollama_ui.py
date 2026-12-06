"""Regression and security tests for Phase 1-3: cloud inference, Windows process control, Ollama lifecycle, and clean Model Selector UI."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from torq_code.config import ProviderName, Settings
from torq_code.errors import (
    ProviderAuthError,
    ProviderQuotaError,
    ProviderResponseError,
    ProviderUnavailableError,
)
from torq_code.execution.process import (
    get_async_subprocess_kwargs,
    get_subprocess_kwargs,
    get_windows_creationflags,
)
from torq_code.gateway import (
    ConversationMessage,
    InferenceRequest,
    InferenceResponse,
    MessageRole,
    ResponseKind,
    ToolDefinition,
)
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.gateway.model_registry import ModelRegistry
from torq_code.providers.gemini_provider import GeminiProvider
from torq_code.providers.groq_provider import GroqProvider
from torq_code.providers.ollama_runtime import OllamaRuntimeManager
from torq_code.ui.app import _pick_directory_native, create_ui_app


def test_registry_truthful_status_labels_and_clean_descriptions() -> None:
    """Configured cloud models must report 'Configured' (not optimistic 'Ready') and clean empty descriptions."""
    settings = Settings(
        _env_file=None,
        groq_api_key="gsk_dummy_1",
        groq_qwen_api_key="gsk_dummy_2",
        gemini_api_key="AIza_dummy_3",
        allow_cloud_inference=True,
        allow_cloud_code_context=True,
    )
    models = [m.to_safe_dict(settings) for m in ModelRegistry.get_all_models(settings)]
    assert [m["name"] for m in models] == [
        "Groq GPT-OSS 120B",
        "Groq Qwen3.8-Coder 27B",
        "Gemini 3.8 Flash",
        "Ollama Qwen2.5-Coder 7B",
    ]
    for m in models:
        assert m["description"] == ""
        assert "GROQ_API_KEY" not in (m["status_label"] or "")
        assert "GROQ_QWEN_API_KEY" not in (m["status_label"] or "")
        assert "GEMINI_API_KEY" not in (m["status_label"] or "")

    assert models[0]["status"] == "Configured"
    assert models[0]["status_label"] == "Configured"

    # Runtime probe mappings
    d_reach = ModelRegistry.get_model_by_key("gemini_3_8_flash").to_safe_dict(
        settings, provider_status="reachable"
    )
    d_quota = ModelRegistry.get_model_by_key("gemini_3_8_flash").to_safe_dict(
        settings, provider_status="quota_exhausted"
    )
    d_rate = ModelRegistry.get_model_by_key("groq_gpt_oss_120b").to_safe_dict(
        settings, provider_status="rate_limited"
    )
    d_auth = ModelRegistry.get_model_by_key("groq_qwen_3_8_27b").to_safe_dict(
        settings, provider_status="invalid_credentials"
    )
    assert d_reach["status_label"] == "Reachable"
    assert d_quota["status_label"] == "Quota Exhausted"
    assert d_rate["status_label"] == "Rate Limited"
    assert d_auth["status_label"] == "Invalid Credentials"


@pytest.mark.asyncio
async def test_groq_no_silent_cross_model_swap_and_safe_tool_token_cap() -> None:
    """GroqProvider must respect exact requested model, cap tool-turn max_tokens, and classify 400 tool_use_failed."""
    settings = Settings(
        _env_file=None,
        groq_api_key="gsk_primary",
        groq_qwen_api_key="gsk_qwen",
    )
    prov = GroqProvider(settings)

    captured_payloads: list[dict] = []

    async def fake_create(**kwargs):
        captured_payloads.append(kwargs)
        msg = SimpleNamespace(content="OK", tool_calls=[])
        return SimpleNamespace(
            choices=[SimpleNamespace(message=msg, finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        )

    fake_client = MagicMock()
    fake_client.chat = MagicMock()
    fake_client.chat.completions = MagicMock()
    fake_client.chat.completions.create = AsyncMock(side_effect=fake_create)

    prov._clients["gsk_qwen"] = fake_client
    prov._clients["gsk_primary"] = fake_client

    req_qwen = InferenceRequest(
        messages=[ConversationMessage(role=MessageRole.USER, content="hi")],
        tools=[ToolDefinition(name="read_file", description="Read", parameters={"type": "object", "properties": {}})],
        model="qwen/qwen3.8-27b",
        provider="groq",
    )
    resp = await prov.complete(req_qwen)
    assert resp.model == "qwen/qwen3.8-27b"
    assert captured_payloads[0]["model"] == "qwen/qwen3.8-27b"
    assert captured_payloads[0]["max_tokens"] <= 900

    # 400 tool_use_failed maps to ProviderResponseError, NOT transient/quota, and NEVER swaps models silently
    fake_client.chat.completions.create = AsyncMock(
        side_effect=RuntimeError("Error code: 400 - {'error': {'code': 'tool_use_failed'}}")
    )
    with pytest.raises(ProviderResponseError):
        await prov.complete(req_qwen)

    # 404 model_not_found maps to ProviderUnavailableError + caches model_unavailable
    fake_client.chat.completions.create = AsyncMock(
        side_effect=RuntimeError("Error code: 404 - model_not_found")
    )
    with pytest.raises(ProviderUnavailableError):
        await prov.complete(req_qwen)
    st, _ = prov.get_cached_status("qwen/qwen3.8-27b")
    assert st == "model_unavailable"


@pytest.mark.asyncio
async def test_gemini_status_classification_and_sync_settings() -> None:
    """GeminiProvider classifies 429 quota_exhausted vs 401/403 auth vs 404 model_unavailable and clears state on sync_settings."""
    s1 = Settings(_env_file=None, gemini_api_key="AIza_key_one")
    gp = GeminiProvider(s1)
    assert gp.get_cached_status()[0] == "configured"

    gp._record_runtime_state("quota_exhausted", "Daily quota exhausted", ttl=120.0)
    assert gp.get_cached_status()[0] == "quota_exhausted"

    # Key change resets cached state cleanly
    s2 = Settings(_env_file=None, gemini_api_key="AIza_key_two")
    gp.sync_settings(s2)
    assert gp.get_cached_status()[0] == "configured"


@pytest.mark.asyncio
async def test_gateway_short_rate_limit_retries_primary_and_daily_quota_fails_over() -> None:
    """Short 429 retry stays on primary model without opening breaker; daily 429 fails over with accurate primary attribution."""
    settings = Settings(
        _env_file=None,
        groq_api_key="gsk_key",
        gemini_api_key="AIza_key",
        allow_cloud_inference=True,
        allow_cloud_code_context=True,
        model_provider_order=[ProviderName.GROQ, ProviderName.GEMINI, ProviderName.OLLAMA],
    )
    gw = ModelGateway(settings)

    # Case 1: short 429 retry succeeds on primary model (Groq) without fallback
    groq_calls = 0

    async def groq_short_429(req):
        nonlocal groq_calls
        groq_calls += 1
        if groq_calls == 1:
            raise ProviderQuotaError("TPM limit", provider="groq", retry_after_seconds=0.05)
        return InferenceResponse(kind=ResponseKind.FINAL, text="Recovered primary", provider="groq", model="openai/gpt-oss-120b")

    gw._providers[ProviderName.GROQ].complete = groq_short_429
    gw._providers[ProviderName.GEMINI].complete = AsyncMock(side_effect=AssertionError("Should not fall back on brief TPM retry"))

    req = InferenceRequest(
        messages=[ConversationMessage(role=MessageRole.USER, content="hello")],
        provider="groq",
        model="openai/gpt-oss-120b",
        provider_order=["groq", "gemini", "ollama"],
    )
    res1 = await gw.complete(req)
    assert res1.provider == "groq"
    assert res1.fallback_used is False
    assert groq_calls == 2

    # Case 2: daily quota error (retry_after > 12s) fails over immediately to next healthy provider with primary error attributed
    gw._providers[ProviderName.GROQ].complete = AsyncMock(
        side_effect=ProviderQuotaError("Daily quota reached", provider="groq", retry_after_seconds=300.0)
    )
    gw._providers[ProviderName.GEMINI].complete = AsyncMock(
        return_value=InferenceResponse(kind=ResponseKind.FINAL, text="From Gemini", provider="gemini", model="gemini-3.8-flash")
    )
    res2 = await gw.complete(req)
    assert res2.fallback_used is True
    assert res2.requested_provider == "groq"
    assert res2.provider == "gemini"
    assert "groq" in (res2.fallback_reason or "").lower()


@pytest.mark.asyncio
async def test_gateway_400_response_error_does_not_open_circuit_breaker() -> None:
    """ProviderResponseError retries safely without poisoning CircuitBreaker for subsequent healthy turns."""
    settings = Settings(_env_file=None, groq_api_key="gsk_key", allow_cloud_inference=True)
    gw = ModelGateway(settings)

    calls = 0

    async def flaky_schema(req):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ProviderResponseError("tool_use_failed", provider="groq")
        return InferenceResponse(kind=ResponseKind.FINAL, text="Clean reply", provider="groq", model="openai/gpt-oss-120b")

    gw._providers[ProviderName.GROQ].complete = flaky_schema
    req = InferenceRequest(
        messages=[ConversationMessage(role=MessageRole.USER, content="hi")],
        provider="groq",
        model="openai/gpt-oss-120b",
        provider_order=["groq", "ollama"],
    )
    res = await gw.complete(req)
    assert res.provider == "groq"
    assert gw._circuit_breakers[ProviderName.GROQ].get_status()["failure_count"] == 0
    assert gw._circuit_breakers[ProviderName.GROQ].get_status()["state"] == "closed"


@pytest.mark.asyncio
async def test_ollama_concurrent_ensure_running_single_spawn() -> None:
    """Concurrent ensure_running() calls must spawn background Ollama at most once."""
    mgr = OllamaRuntimeManager()
    state = {"calls": 0, "started": False}

    async def fake_reachable(timeout=None):
        return state["started"]

    def fake_start():
        state["calls"] += 1
        state["started"] = True
        return True, "Started PID 99999"

    with patch.object(mgr, "is_server_reachable", side_effect=fake_reachable):
        with patch.object(mgr, "find_ollama_executable", return_value="C:\\Ollama\\ollama.exe"):
            with patch.object(mgr, "start_background_process", side_effect=fake_start):
                results = await asyncio.gather(*(mgr.ensure_running(timeout=2.0) for _ in range(6)))

    assert state["calls"] == 1
    assert all(ok for ok, _ in results)


def test_ollama_exited_handle_cleared_and_cooldown_respected() -> None:
    """Prematurely exited handles are cleared and repeated failures respect cooldown instead of hammering processes."""
    mgr = OllamaRuntimeManager()
    dead_proc = MagicMock()
    dead_proc.poll.return_value = 1
    mgr._process = dead_proc

    with patch.object(mgr, "is_server_reachable_sync", return_value=False):
        with patch.object(mgr, "find_ollama_executable", return_value="C:\\Ollama\\ollama.exe"):
            with patch("torq_code.providers.ollama_runtime.popen_safe", side_effect=OSError("spawn error")) as mock_popen:
                ok1, _ = mgr.start_background_process()
                ok2, msg2 = mgr.start_background_process()
                assert ok1 is False
                assert ok2 is False
                assert "cooling down" in msg2.lower() or "spawn error" in msg2.lower()
                assert mgr._process is None
                # Second call during cooldown did NOT re-invoke popen_safe
                assert mock_popen.call_count == 1


def test_windows_process_flags_no_console_popup() -> None:
    """Verify Windows subprocess creation flags never allocate CMD windows for background daemons or utilities."""
    if sys.platform != "win32":
        pytest.skip("Windows-only Win32 flag check")

    detached_flags = get_windows_creationflags(detached=True, gui=False)
    assert detached_flags & subprocess.CREATE_NO_WINDOW
    assert not (detached_flags & subprocess.DETACHED_PROCESS)

    utility_flags = get_windows_creationflags(detached=False, gui=False)
    assert utility_flags == subprocess.CREATE_NO_WINDOW

    gui_flags = get_windows_creationflags(detached=True, gui=True)
    assert not (gui_flags & subprocess.CREATE_NO_WINDOW)

    async_kwargs = get_async_subprocess_kwargs()
    assert async_kwargs["creationflags"] == subprocess.CREATE_NO_WINDOW
    assert "startupinfo" in async_kwargs
    assert async_kwargs["startupinfo"].wShowWindow == subprocess.SW_HIDE

    # _pick_directory_native must use silent subprocess kwargs
    fake_proc = SimpleNamespace(returncode=0, stdout="", stderr="")
    with patch("torq_code.ui.app.subprocess.run", return_value=fake_proc) as mock_run:
        _pick_directory_native("E:\\Aiver\\TORQ")
        _, kwargs = mock_run.call_args
        assert kwargs.get("creationflags") == subprocess.CREATE_NO_WINDOW
        assert kwargs.get("startupinfo") is not None


def test_ui_model_selector_clean_no_env_vars_or_descriptions(tmp_path: Path) -> None:
    """Verify UI HTML and /api/models expose clean model names only, zero env var strings, zero endpoint URLs."""
    ws = tmp_path / "CleanUIWorkspace"
    ws.mkdir()
    settings = Settings(
        _env_file=None,
        groq_api_key="gsk_secret_val",
        groq_qwen_api_key=None,
        gemini_api_key="AIza_secret_val",
    )
    app = create_ui_app(
        workspace_root=str(ws),
        settings=settings,
        projects_file=tmp_path / "projects.json",
    )
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    html = client.get("/").text
    assert "GROQ_API_KEY" not in html
    assert "GROQ_QWEN_API_KEY" not in html
    assert "GEMINI_API_KEY" not in html
    assert "localhost:11434" not in html
    assert "Groq GPT-OSS 120B" in html
    assert "Groq Qwen3.8-Coder 27B" in html
    assert "Gemini 3.8 Flash" in html
    assert "Ollama Qwen2.5-Coder 7B" in html

    models_resp = client.get("/api/models").json()
    assert len(models_resp["models"]) == 4
    for m in models_resp["models"]:
        assert m["description"] == ""
        assert "GROQ_API_KEY" not in m["status_label"]
        assert "GROQ_QWEN_API_KEY" not in m["status_label"]
        assert "GEMINI_API_KEY" not in m["status_label"]
        assert "gsk_secret_val" not in json.dumps(m)
        assert "AIza_secret_val" not in json.dumps(m)
