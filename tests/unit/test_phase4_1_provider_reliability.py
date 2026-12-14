"""Phase 4.1 Provider Reliability, Quota Classification & Developer Context Regression Tests.

Covers all 22 Section 12 test scenarios using deterministic mocked provider responses:
 1. Groq successful request.
 2. Groq HTTP 429.
 3. Groq authentication failure.
 4. Gemini HTTP 429.
 5. Gemini unsupported model.
 6. Gemini server error.
 7. Ollama successful inference.
 8. Ollama timeout.
 9. Provider exhaustion.
10. Correct fallback ordering.
11. Retry-After handling.
12. Invalid credential handling.
13. Disabled cloud inference.
14. Disabled paid provider.
15. Structured-output failure.
16. Provider-specific timeout precedence.
17. Parent deadline enforcement.
18. Cancellation.
19. Duplicate request prevention.
20. Accurate provider telemetry.
21. Developer Agent context sizing.
22. CommandPolicy Python argument regression.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from torq_code.config import ProviderName, Settings
from torq_code.errors import (
    CloudConsentError,
    ProviderAuthError,
    ProviderQuotaError,
    ProviderResponseError,
    ProviderTransientError,
    ProviderUnavailableError,
)
from torq_code.gateway import (
    ConversationMessage,
    InferenceRequest,
    InferenceResponse,
    MessageRole,
    ProviderHealth,
    ResponseKind,
    TokenUsage,
    ToolCallRequest,
)
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.providers.gemini_provider import GeminiProvider
from torq_code.providers.groq_provider import GroqProvider
from torq_code.providers.ollama_provider import OllamaProvider
from torq_code.tools.registry import create_default_registry
from torq_studio.agents.developer import DeveloperAgent
from torq_studio.agents.developer.definitions import build_developer_agent_definition
from torq_studio.concurrency.contracts import ConcurrencyPolicy
from torq_studio.concurrency.lease_manager import ExecutionLeaseManager
from torq_studio.config import StudioSettings
from torq_studio.development.command_policy import CommandPolicy
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    DeveloperTaskInput,
    StructuredCommandRequest,
)
from torq_studio.development.execution_manager import (
    DeveloperExecutionManager,
    _extract_task_relevant_artifact_context,
)
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.development.workspace_reader import WorkspaceReader
from torq_studio.errors import CommandPolicyError, ConcurrencyError, LeaseConflictError
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import (
    Project,
    StageDefinition,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
    WorkItem,
)
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore
from torq_studio.runtime.budget import BudgetTracker, ExecutionBudget, ExecutionTimeoutError
from torq_studio.runtime.contracts import AgentContext, AgentInvocation, AgentStatus
from torq_studio.runtime.executor import (
    AgentExecutor,
    ExecutionCancelledError,
    compact_tool_history,
)
from torq_studio.runtime.registry import AgentRegistry
from torq_studio.ui.service_adapter import StudioWorkbenchService


def _gateway_settings(**overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "_env_file": None,
        "groq_api_key": "gsk-main-test",
        "groq_qwen_api_key": "gsk-qwen-test",
        "gemini_api_key": "AIza-gem-test",
        "allow_cloud_inference": True,
        "allow_cloud_code_context": True,
        "allow_paid_providers": False,
        "model_provider_order": [ProviderName.GROQ, ProviderName.GEMINI, ProviderName.OLLAMA],
        "groq_request_timeout_seconds": 180,
        "gemini_request_timeout_seconds": 180,
        "ollama_request_timeout_seconds": 300,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _studio_settings(tmp_path: Path, **overrides: Any) -> StudioSettings:
    defaults: dict[str, Any] = {
        "_env_file": None,
        "studio_data_dir": tmp_path / "studio_data",
        "groq_api_key": "gsk-main-test",
        "groq_qwen_api_key": "gsk-qwen-test",
        "gemini_api_key": "AIza-gem-test",
        "allow_cloud_inference": True,
        "allow_cloud_code_context": True,
        "allow_paid_providers": False,
        "model_provider_order": [ProviderName.GROQ, ProviderName.GEMINI, ProviderName.OLLAMA],
        "max_model_retry_attempts": 1,
    }
    defaults.update(overrides)
    return StudioSettings(**defaults)


def _req(**overrides: Any) -> InferenceRequest:
    defaults: dict[str, Any] = {
        "messages": [ConversationMessage(role=MessageRole.USER, content="Implement task")],
        "contains_code_context": False,
    }
    defaults.update(overrides)
    return InferenceRequest(**defaults)


@pytest.mark.asyncio
async def test_01_groq_successful_request() -> None:
    """1. Groq adapter executes a chat completion and returns normalized response + rate headers."""
    gp = GroqProvider(_gateway_settings())
    fake_choice = SimpleNamespace(
        finish_reason="stop",
        message=SimpleNamespace(content='{"ok": true}', tool_calls=None, reasoning=None),
    )
    fake_resp = SimpleNamespace(
        choices=[fake_choice],
        usage=SimpleNamespace(prompt_tokens=40, completion_tokens=12, total_tokens=52),
    )
    fake_raw = SimpleNamespace(
        status_code=200,
        headers={
            "x-ratelimit-limit-tokens": "8000",
            "x-ratelimit-remaining-tokens": "7948",
            "x-ratelimit-remaining-requests": "999",
        },
        parse=lambda: fake_resp,
    )
    gp._clients["gsk-main-test"] = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(
                with_raw_response=SimpleNamespace(create=AsyncMock(return_value=fake_raw))
            )
        )
    )
    res = await gp.complete(_req(model="openai/gpt-oss-120b"))
    assert res.provider == "groq"
    assert res.model == "openai/gpt-oss-120b"
    assert res.usage is not None and res.usage.total_tokens == 52
    assert res.rate_limit is not None and res.rate_limit["x-ratelimit-limit-tokens"] == "8000"


@pytest.mark.asyncio
async def test_02_groq_http_429_rate_limit() -> None:
    """2. Groq HTTP 429 extracts retry-after + headers cleanly into ProviderQuotaError."""
    gp = GroqProvider(_gateway_settings())
    fake_resp_obj = SimpleNamespace(
        status_code=429,
        headers={
            "retry-after": "1309",
            "x-ratelimit-limit-tokens": "8000",
            "x-ratelimit-remaining-requests": "979",
        },
    )
    exc = Exception("Error code: 429 - rate_limit_exceeded")
    setattr(exc, "status_code", 429)
    setattr(exc, "response", fake_resp_obj)
    with pytest.raises(ProviderQuotaError) as ei:
        gp._classify_and_raise(exc, model_id="qwen/qwen3.8-27b")
    assert ei.value.http_status == 429
    assert ei.value.retry_after_seconds == 1309.0
    assert ei.value.is_retryable is False
    assert ei.value.rate_limit["retry-after"] == "1309"


@pytest.mark.asyncio
async def test_03_groq_authentication_failure() -> None:
    """3. Groq HTTP 401 raises non-retryable ProviderAuthError without exposing secret key."""
    gp = GroqProvider(_gateway_settings())
    exc = Exception("Error code: 401 - invalid_api_key provided")
    setattr(exc, "status_code", 401)
    with pytest.raises(ProviderAuthError) as ei:
        gp._classify_and_raise(exc, model_id="openai/gpt-oss-120b")
    assert ei.value.http_status == 401
    assert ei.value.is_retryable is False
    assert gp.get_cached_status("openai/gpt-oss-120b")[0] == "invalid_credentials"


@pytest.mark.asyncio
async def test_04_gemini_http_429_parses_quota_and_falls_back_to_lite() -> None:
    """4. Gemini 429 extracts daily RPD metric/retryDelay cleanly and ModelGateway tries gemini_fallback_model."""
    settings = _gateway_settings(groq_api_key=None, groq_qwen_api_key=None, max_model_retry_attempts=0)
    gp = GeminiProvider(settings)

    class ClientError(Exception):
        code = 429

    real_429 = ClientError(
        "429 RESOURCE_EXHAUSTED. Quota exceeded for metric: "
        "generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 20, "
        "model: gemini-3.8-flash, Please retry in 23h17m8.55s."
    )
    with pytest.raises(ProviderQuotaError) as ei:
        gp._classify_and_raise(real_429, 100.0, model_id="gemini-3.8-flash")
    assert ei.value.http_status == 429
    assert ei.value.rate_limit["quota_scope"] == "daily_request_quota"
    assert ei.value.rate_limit["quota_limit"] == 20
    assert ei.value.retry_after_seconds is not None and ei.value.retry_after_seconds > 80_000
    assert "daily_request_quota" in str(ei.value)

    # Gateway falls back from exhausted gemini-3.8-flash -> healthy gemini-3.1-flash-lite
    gw = ModelGateway(settings)

    async def _gem_complete(req: InferenceRequest) -> InferenceResponse:
        if req.model == "gemini-3.8-flash":
            raise ei.value
        return InferenceResponse(
            provider="gemini",
            model=str(req.model),
            kind=ResponseKind.FINAL,
            text='{"ok": true}',
        )

    gw._providers[ProviderName.GEMINI].complete = AsyncMock(side_effect=_gem_complete)
    res = await gw.complete(_req())
    assert res.provider == "gemini"
    assert res.model == "gemini-3.1-flash-lite"
    assert gw._is_model_in_cooldown("gemini", "gemini-3.8-flash") is not None


@pytest.mark.asyncio
async def test_05_gemini_unsupported_model() -> None:
    """5. Gemini 404 / unsupported model raises ProviderUnavailableError with model_unavailable state."""
    gp = GeminiProvider(_gateway_settings())

    class ClientError(Exception):
        code = 404

    with pytest.raises(ProviderUnavailableError) as ei:
        gp._classify_and_raise(
            ClientError("404 NOT_FOUND. Model models/nonexistent is not supported"),
            20.0,
            model_id="gemini-nonexistent",
        )
    assert ei.value.http_status == 404
    assert gp.get_cached_status("gemini-nonexistent")[0] == "model_unavailable"


@pytest.mark.asyncio
async def test_06_gemini_server_error() -> None:
    """6. Gemini 503 server error classifies as retryable ProviderTransientError(http_status=503)."""
    gp = GeminiProvider(_gateway_settings())

    class ServerError(Exception):
        code = 503

    with pytest.raises(ProviderTransientError) as ei:
        gp._classify_and_raise(ServerError("503 UNAVAILABLE"), 50.0, model_id="gemini-3.8-flash")
    assert ei.value.http_status == 503
    assert ei.value.is_retryable is True


@pytest.mark.asyncio
async def test_07_ollama_successful_inference() -> None:
    """7. Ollama adapter completes inference, extracts token usage & eval durations, and supports zero-token probe."""
    op = OllamaProvider(_gateway_settings())
    mock_http_resp = MagicMock()
    mock_http_resp.status_code = 200
    mock_http_resp.raise_for_status = MagicMock()
    mock_http_resp.json.return_value = {
        "model": "Qwen2.5-Coder:7B",
        "message": {"content": json.dumps({"action": "final_response", "text": "implemented"})},
        "prompt_eval_count": 320,
        "eval_count": 48,
        "load_duration": 150_000_000,
        "prompt_eval_duration": 500_000_000,
        "eval_duration": 4_200_000_000,
    }
    mock_client = SimpleNamespace(post=AsyncMock(return_value=mock_http_resp))
    op._get_client = AsyncMock(return_value=mock_client)
    op._resolve_actual_model_name = AsyncMock(return_value="Qwen2.5-Coder:7B")

    res = await op.complete(_req(timeout_seconds=300.0))
    assert res.provider == "ollama"
    assert res.model == "Qwen2.5-Coder:7B"
    assert res.text == "implemented"
    assert res.usage is not None and res.usage.total_tokens == 368
    assert float(res.safe_diagnostics["eval_duration_ms"]) == pytest.approx(4200.0, rel=0.01)


@pytest.mark.asyncio
async def test_08_ollama_timeout() -> None:
    """8. Ollama request timeout reports effective 300s timeout and HTTP 408 cleanly."""
    op = OllamaProvider(_gateway_settings(ollama_request_timeout_seconds=300))
    mock_client = SimpleNamespace(post=AsyncMock(side_effect=httpx.ReadTimeout("read timed out")))
    op._get_client = AsyncMock(return_value=mock_client)
    op._resolve_actual_model_name = AsyncMock(return_value="qwen2.5-coder:7b")

    with pytest.raises(ProviderTransientError) as ei:
        await op.complete(_req())
    assert ei.value.http_status == 408
    assert "300s" in str(ei.value)


@pytest.mark.asyncio
async def test_09_provider_exhaustion() -> None:
    """9. Exhausting Groq -> Gemini (primary + fallback) -> Ollama raises ProviderUnavailableError with full history."""
    gw = ModelGateway(_gateway_settings(max_model_retry_attempts=0))
    gw._providers[ProviderName.GROQ].complete = AsyncMock(
        side_effect=ProviderQuotaError("Groq 429", provider="groq", http_status=429, retry_after_seconds=120.0)
    )
    gw._providers[ProviderName.GEMINI].complete = AsyncMock(
        side_effect=ProviderQuotaError("Gemini 429", provider="gemini", http_status=429, retry_after_seconds=3600.0)
    )
    gw._providers[ProviderName.OLLAMA].complete = AsyncMock(
        side_effect=ProviderTransientError("Ollama 408", provider="ollama", http_status=408)
    )

    with pytest.raises(ProviderUnavailableError) as ei:
        await gw.complete(_req())
    assert "All providers exhausted" in str(ei.value)
    attempts = getattr(ei.value, "_provider_attempts", [])
    providers_hit = [a["provider"] for a in attempts]
    assert providers_hit == ["groq", "gemini", "gemini", "ollama"]


@pytest.mark.asyncio
async def test_10_correct_fallback_ordering_and_sticky_guard(tmp_path: Path) -> None:
    """10. Cascade follows Groq -> Gemini -> Ollama and sticky Ollama never skips healthy Gemini when Groq is requested."""
    gw = ModelGateway(_studio_settings(tmp_path, max_model_retry_attempts=0))
    call_order: list[str] = []

    async def _groq_fail(req: InferenceRequest) -> InferenceResponse:
        call_order.append("groq")
        raise ProviderUnavailableError("Groq down", provider="groq")

    async def _gem_fail_then_recover(req: InferenceRequest) -> InferenceResponse:
        call_order.append(f"gemini:{req.model}")
        if not gem_recovered:
            raise ProviderTransientError("Gemini blip", provider="gemini", http_status=503)
        return InferenceResponse(provider="gemini", model=str(req.model), kind=ResponseKind.FINAL, text="gem ok")

    gem_recovered = False
    async def _ollama_ok(req: InferenceRequest) -> InferenceResponse:
        call_order.append("ollama")
        return InferenceResponse(provider="ollama", model="qwen2.5-coder:7b", kind=ResponseKind.FINAL, text="oll ok")

    gw._providers[ProviderName.GROQ].complete = AsyncMock(side_effect=_groq_fail)
    gw._providers[ProviderName.GEMINI].complete = AsyncMock(side_effect=_gem_fail_then_recover)
    gw._providers[ProviderName.OLLAMA].complete = AsyncMock(side_effect=_ollama_ok)

    # Turn 1 fails over Groq -> Gemini (primary & alt) -> Ollama (sticky=OLLAMA)
    r1 = await gw.complete(_req(provider="groq", run_id="run-sticky-check"))
    assert r1.provider == "ollama"
    assert call_order[0] == "groq" and call_order[-1] == "ollama"

    # Turn 2 explicitly requests provider="groq"; healthy Gemini must NOT be pushed behind sticky Ollama
    gem_recovered = True
    call_order.clear()
    r2 = await gw.complete(_req(provider="groq", run_id="run-sticky-check"))
    assert r2.provider == "gemini"
    assert "ollama" not in call_order


@pytest.mark.asyncio
async def test_11_retry_after_handling() -> None:
    """11. Long Retry-After (>65s) triggers immediate failover and enforces cooldown on the next request."""
    gw = ModelGateway(_gateway_settings(max_model_retry_attempts=1))
    groq_mock = AsyncMock(
        side_effect=ProviderQuotaError(
            "Groq daily limit", provider="groq", http_status=429, retry_after_seconds=900.0
        )
    )
    gw._providers[ProviderName.GROQ].complete = groq_mock
    gw._providers[ProviderName.GEMINI].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="gemini", model="gemini-3.8-flash", kind=ResponseKind.FINAL, text="ok"
        )
    )
    r1 = await gw.complete(_req(provider="groq", model="openai/gpt-oss-120b"))
    assert r1.provider == "gemini"
    assert groq_mock.await_count == 1

    # Second call respects active cooldown without hammering Groq again
    r2 = await gw.complete(_req(provider="groq", model="openai/gpt-oss-120b"))
    assert r2.provider == "gemini"
    assert groq_mock.await_count == 1
    assert any(
        a["provider"] == "groq" and a["status"] == "skipped" and a["error_type"] == "QuotaCooldownActive"
        for a in r2.provider_attempts
    )


@pytest.mark.asyncio
async def test_12_invalid_credential_handling() -> None:
    """12. Invalid credentials (401) are never retried blindly and fail over safely."""
    gw = ModelGateway(_gateway_settings(max_model_retry_attempts=3))
    groq_mock = AsyncMock(side_effect=ProviderAuthError("Invalid API key", provider="groq", http_status=401))
    gw._providers[ProviderName.GROQ].complete = groq_mock
    gw._providers[ProviderName.GEMINI].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="gemini", model="gemini-3.8-flash", kind=ResponseKind.FINAL, text="gem ok"
        )
    )
    res = await gw.complete(_req())
    assert res.provider == "gemini"
    assert groq_mock.await_count == 1


@pytest.mark.asyncio
async def test_13_disabled_cloud_inference() -> None:
    """13. When allow_cloud_inference=False, cloud providers are bypassed and local Ollama runs offline."""
    gw = ModelGateway(_gateway_settings(allow_cloud_inference=False))
    gw._providers[ProviderName.GROQ].complete = AsyncMock(side_effect=AssertionError("Cloud forbidden"))
    gw._providers[ProviderName.GEMINI].complete = AsyncMock(side_effect=AssertionError("Cloud forbidden"))
    gw._providers[ProviderName.OLLAMA].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="ollama", model="qwen2.5-coder:7b", kind=ResponseKind.FINAL, text="local ok"
        )
    )
    res = await gw.complete(_req())
    assert res.provider == "ollama"

    # Strict cloud provider raises CloudConsentError rather than calling cloud
    with pytest.raises(CloudConsentError):
        await gw.complete(_req(provider="groq", strict_provider=True, allow_cloud_inference=False))


@pytest.mark.asyncio
async def test_14_disabled_paid_provider() -> None:
    """14. Paid provider calls remain blocked when ALLOW_PAID_PROVIDERS=false."""
    gw = ModelGateway(_gateway_settings(allow_paid_providers=False))
    gw._providers[ProviderName.GROQ].is_paid = True  # type: ignore[attr-defined]
    gw._providers[ProviderName.GROQ].complete = AsyncMock(side_effect=AssertionError("Paid call forbidden"))
    with pytest.raises(CloudConsentError):
        await gw.complete(_req(provider="groq", strict_provider=True, requires_paid_provider=True))


@pytest.mark.asyncio
async def test_15_structured_output_failure_and_schema_fallback(tmp_path: Path) -> None:
    """15. Groq 400 tool/schema mismatch on Qwen falls back to groq_fallback_model cleanly."""
    gw = ModelGateway(_studio_settings(tmp_path, max_model_retry_attempts=0))
    seen_models: list[str | None] = []

    async def _groq_schema(req: InferenceRequest) -> InferenceResponse:
        seen_models.append(req.model)
        if req.model == "qwen/qwen3.8-27b":
            raise ProviderResponseError(
                "Groq tool/JSON schema mismatch (malformed model arguments)",
                provider="groq",
                is_retryable=True,
                http_status=400,
            )
        return InferenceResponse(
            provider="groq", model=str(req.model), kind=ResponseKind.FINAL, text='{"ok": true}'
        )

    gw._providers[ProviderName.GROQ].complete = AsyncMock(side_effect=_groq_schema)
    res = await gw.complete(_req(provider="groq", model="qwen/qwen3.8-27b"))
    assert res.provider == "groq"
    assert res.model == "openai/gpt-oss-20b"
    assert seen_models == ["qwen/qwen3.8-27b", "openai/gpt-oss-20b"]


@pytest.mark.asyncio
async def test_16_provider_specific_timeout_precedence(tmp_path: Path) -> None:
    """16. AgentExecutor supplies 180s for Groq/Gemini and 300s for Ollama without overwriting Ollama's 300s."""
    settings = _studio_settings(
        tmp_path,
        groq_request_timeout_seconds=180,
        gemini_request_timeout_seconds=180,
        ollama_request_timeout_seconds=300,
        max_model_retry_attempts=0,
    )
    gw = ModelGateway(settings)
    seen: dict[str, float | None] = {}

    async def _g_fail(req: InferenceRequest) -> InferenceResponse:
        seen["groq"] = req.timeout_seconds
        raise ProviderTransientError("g down", provider="groq", http_status=503)

    async def _gem_fail(req: InferenceRequest) -> InferenceResponse:
        seen["gemini"] = req.timeout_seconds
        raise ProviderTransientError("gem down", provider="gemini", http_status=503)

    async def _oll_ok(req: InferenceRequest) -> InferenceResponse:
        seen["ollama"] = req.timeout_seconds
        return InferenceResponse(provider="ollama", model="qwen2.5-coder:7b", kind=ResponseKind.FINAL, text="{}")

    gw._providers[ProviderName.GROQ].complete = AsyncMock(side_effect=_g_fail)
    gw._providers[ProviderName.GEMINI].complete = AsyncMock(side_effect=_gem_fail)
    gw._providers[ProviderName.OLLAMA].complete = AsyncMock(side_effect=_oll_ok)

    executor = AgentExecutor(settings=settings, gateway=gw)
    defn = build_developer_agent_definition()
    budget = BudgetTracker(ExecutionBudget(request_timeout_seconds=180.0, max_wall_clock_seconds=900.0))
    inv = AgentInvocation(
        execution_id="exec-p41-16",
        agent_id=DEVELOPER_AGENT_ID,
        workspace_root=str(tmp_path),
        input_payload={"task_id": "TASK-002"},
    )
    ctx = AgentContext(execution_id="exec-p41-16", agent_id=DEVELOPER_AGENT_ID, system_instructions="Dev")
    req = executor._build_inference_request(
        defn, inv, ctx, [ConversationMessage(role=MessageRole.USER, content="hi")], budget, None, contains_code_context=False
    )
    res = await executor._invoke_gateway(req, budget)
    assert res.provider == "ollama"
    assert seen == {"groq": 180.0, "gemini": 180.0, "ollama": 300.0}


@pytest.mark.asyncio
async def test_17_parent_deadline_enforcement(tmp_path: Path) -> None:
    """17. Parent BudgetTracker wall-clock deadline clamps and cancels slower provider attempts."""
    settings = _studio_settings(tmp_path)
    gw = ModelGateway(settings)

    async def _slow(req: InferenceRequest) -> InferenceResponse:
        await asyncio.sleep(2.0)
        return InferenceResponse(provider="groq", model="m", kind=ResponseKind.FINAL, text="{}")

    gw._providers[ProviderName.GROQ].complete = AsyncMock(side_effect=_slow)
    executor = AgentExecutor(settings=settings, gateway=gw)
    defn = build_developer_agent_definition()
    budget = BudgetTracker(ExecutionBudget(request_timeout_seconds=10.0, max_wall_clock_seconds=1.0))
    inv = AgentInvocation(
        execution_id="exec-p41-17",
        agent_id=DEVELOPER_AGENT_ID,
        workspace_root=str(tmp_path),
        input_payload={"task_id": "TASK-002"},
    )
    ctx = AgentContext(execution_id="exec-p41-17", agent_id=DEVELOPER_AGENT_ID, system_instructions="Dev")
    req = executor._build_inference_request(
        defn, inv, ctx, [ConversationMessage(role=MessageRole.USER, content="hi")], budget, None, contains_code_context=False
    )
    sink: dict[str, Any] = {}
    with pytest.raises(ExecutionTimeoutError):
        await executor._invoke_gateway(req, budget, telemetry_sink=sink)
    assert sink.get("error_category") == "timeout"


@pytest.mark.asyncio
async def test_18_cancellation_propagation(tmp_path: Path) -> None:
    """18. Cancellation event aborts backoff sleeps cleanly across gateway and AgentExecutor."""
    settings = _studio_settings(tmp_path, max_model_retry_attempts=3)
    gw = ModelGateway(settings)
    cancel_evt = asyncio.Event()

    async def _rate_limited(req: InferenceRequest) -> InferenceResponse:
        cancel_evt.set()
        raise ProviderQuotaError("TPM limit", provider="groq", retry_after_seconds=10.0, is_retryable=True)

    gw._providers[ProviderName.GROQ].complete = AsyncMock(side_effect=_rate_limited)
    executor = AgentExecutor(settings=settings, gateway=gw)
    defn = build_developer_agent_definition()
    budget = BudgetTracker(ExecutionBudget(request_timeout_seconds=30.0, max_wall_clock_seconds=60.0))
    inv = AgentInvocation(
        execution_id="exec-p41-18",
        agent_id=DEVELOPER_AGENT_ID,
        workspace_root=str(tmp_path),
        input_payload={"task_id": "TASK-002"},
    )
    ctx = AgentContext(execution_id="exec-p41-18", agent_id=DEVELOPER_AGENT_ID, system_instructions="Dev")
    with pytest.raises((asyncio.CancelledError, ExecutionCancelledError)):
        await executor.run(
            defn,
            inv,
            ctx,
            [ConversationMessage(role=MessageRole.USER, content="hi")],
            budget,
            cancellation_event=cancel_evt,
        )


def test_19_duplicate_request_prevention(tmp_path: Path) -> None:
    """19. ExecutionLeaseManager blocks duplicate concurrent leases for the same work_item."""
    store = FactoryStore(tmp_path / "studio.db")
    bus = WorkflowEventBus(store)
    store.save_project(Project(project_id="proj-dup", name="DupTest", workspace_root=str(tmp_path)))
    store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="full_sdlc_v1",
            name="Full SDLC",
            stages=[StageDefinition(stage_id="implementation", name="Implementation", sequence=4)],
        )
    )
    item = WorkItem(
        work_item_id="wi-task-002",
        workflow_id="wf-dup",
        stage_id="implementation",
        title="TASK-002",
        description="Implement repos",
        assigned_agent_id=DEVELOPER_AGENT_ID,
    )
    store.create_workflow_bundle(
        WorkflowRun(
            workflow_id="wf-dup",
            project_id="proj-dup",
            workflow_definition_id="full_sdlc_v1",
        ),
        [WorkflowStage(stage_id="implementation", workflow_id="wf-dup", name="Implementation", sequence=4)],
        [item],
    )
    leases = ExecutionLeaseManager(store, bus, ConcurrencyPolicy())
    l1 = leases.acquire_lease(
        item=item,
        project_id="proj-dup",
        worker_id="worker-1",
        execution_id="exec-1",
    )
    assert l1.execution_id == "exec-1"
    with pytest.raises((ConcurrencyError, LeaseConflictError)):
        leases.acquire_lease(
            item=item,
            project_id="proj-dup",
            worker_id="worker-2",
            execution_id="exec-2",
        )


@pytest.mark.asyncio
async def test_20_accurate_provider_telemetry_and_health_separation(tmp_path: Path) -> None:
    """20. Multi-turn attempts never clobber prior turns, and Gemini health_check is zero-token."""
    settings = _studio_settings(tmp_path, max_model_retry_attempts=0)
    gw = ModelGateway(settings)

    # Zero-token health check verifies models.get is called (NOT generate_content)
    gp = gw.get_provider(ProviderName.GEMINI)
    assert isinstance(gp, GeminiProvider)
    mock_gem_client = MagicMock()
    mock_gem_client.aio.models.get = AsyncMock(return_value=SimpleNamespace(name="models/gemini-3.8-flash"))
    mock_gem_client.aio.models.generate_content = AsyncMock(side_effect=AssertionError("Must not burn quota"))
    gp._client = mock_gem_client
    health = await gp.health_check()
    assert health == ProviderHealth.HEALTHY
    assert mock_gem_client.aio.models.get.await_count == 1

    # Multi-turn agent execution: Turn 1 Groq succeeds (tool_call), Turn 2 all fail -> history keeps BOTH turns
    registry = create_default_registry()
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    turn = 0

    async def _groq_turn(req: InferenceRequest) -> InferenceResponse:
        nonlocal turn
        turn += 1
        if turn == 1:
            return InferenceResponse(
                provider="groq",
                model="qwen/qwen3.8-27b",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[ToolCallRequest(call_id="tc1", name="read_file", arguments={"relative_path": "app.py"})],
                usage=TokenUsage(prompt_tokens=100, completion_tokens=20, total_tokens=120),
            )
        raise ProviderQuotaError("Groq 429", provider="groq", http_status=429, retry_after_seconds=300.0)

    gw._providers[ProviderName.GROQ].complete = AsyncMock(side_effect=_groq_turn)
    gw._providers[ProviderName.GEMINI].complete = AsyncMock(
        side_effect=ProviderQuotaError("Gemini 429", provider="gemini", http_status=429, retry_after_seconds=3600.0)
    )
    gw._providers[ProviderName.OLLAMA].complete = AsyncMock(
        side_effect=ProviderTransientError("Ollama 408", provider="ollama", http_status=408)
    )

    executor = AgentExecutor(settings=settings, gateway=gw, tool_registry=registry)
    agent = DeveloperAgent(executor, settings)
    task_payload = DeveloperTaskInput(
        project_id="p",
        workflow_id="w",
        stage_id="implementation",
        work_item_id="wi-task-002",
        execution_id="exec-multi-turn-20",
        engineering_plan_artifact_id="art-1",
        engineering_plan_version=1,
        task_id="TASK-002",
        task_description="Implement repositories",
        technical_instructions="Implement SQLite CRUD repositories",
        acceptance_criteria=["Tests pass"],
        related_requirement_ids=["FR-001"],
        related_component_ids=["COMP-001"],
        expected_outputs=["app/repositories/subject_repo.py"],
        allowed_workspace_roots=[str(tmp_path)],
    ).model_dump(mode="json")
    inv = AgentInvocation(
        execution_id="exec-multi-turn-20",
        agent_id=DEVELOPER_AGENT_ID,
        workspace_root=str(tmp_path),
        input_payload=task_payload,
    )
    res = await agent.execute(inv)
    assert res.status == AgentStatus.TIMED_OUT
    providers_recorded = [a["provider"] for a in res.failover_history]
    # Turn 1 (groq succeeded) MUST still appear alongside Turn 2 (groq, gemini, ollama)!
    assert providers_recorded[0] == "groq"
    assert res.failover_history[0]["status"] == "succeeded"
    assert "gemini" in providers_recorded
    assert "ollama" in providers_recorded
    assert [a["attempt_order"] for a in res.failover_history] == list(range(1, len(res.failover_history) + 1))

    # Provider matrix separates reachability from quota exhaustion
    gp._record_runtime_state("quota_exhausted", "RPD exhausted", ttl=300.0, model_id=settings.gemini_model)
    svc = StudioWorkbenchService(settings=settings, workspace_root=tmp_path)
    svc._resolve_gateway = lambda: gw  # type: ignore[method-assign]
    rows = svc._build_provider_matrix(ollama_reachable=True, installed_ollama_models=["qwen2.5-coder:7b"])
    gem_row = next(r for r in rows if r["provider"] == "gemini")
    assert gem_row["credentials_configured"] is True
    assert gem_row["reachable"] is True
    assert gem_row["quota_state"] == "exhausted"


def test_21_developer_agent_context_sizing(tmp_path: Path) -> None:
    """21. Developer context preloads sibling modules when target_files empty, stays bounded, and compacts history."""
    (tmp_path / "app" / "database").mkdir(parents=True)
    (tmp_path / "app" / "database" / "connection.py").write_text("def get_db():\n    pass\n", encoding="utf-8")
    (tmp_path / "app" / "schemas").mkdir(parents=True)
    (tmp_path / "app" / "schemas" / "subject.py").write_text("class Subject: pass\n", encoding="utf-8")

    settings = _studio_settings(tmp_path)
    store = FactoryStore(settings.resolve_studio_db_path())
    artifacts = ArtifactStore(store)
    mgr = DeveloperExecutionManager(
        store=store,
        artifact_store=artifacts,
        event_bus=WorkflowEventBus(store),
        registry=AgentRegistry(),
        settings=settings,
    )
    ti = DeveloperTaskInput(
        project_id="p",
        workflow_id="w",
        stage_id="implementation",
        work_item_id="wi-task-002",
        execution_id="exec-ctx-21",
        engineering_plan_artifact_id="art-plan",
        engineering_plan_version=1,
        task_id="TASK-002",
        task_description="Implement repositories",
        technical_instructions="Implement CRUD",
        acceptance_criteria=["Tests pass"],
        related_requirement_ids=["FR-001"],
        related_component_ids=["COMP-001"],
        expected_outputs=["app/repositories/subject_repo.py"],
        allowed_workspace_roots=[str(tmp_path)],
        target_files=[],
    )
    policy = WorkspacePolicy(authorized_project_root=tmp_path)
    reader = WorkspaceReader(policy, path_guard=PathGuard(policy))
    items = mgr._build_bounded_context_items(reader=reader, task_input=ti, correction_errors=[])
    refs = {it.source_ref for it in items}
    assert "app/database/connection.py" in refs
    assert "app/schemas/subject.py" in refs

    # Large upstream artifact extracts scoped compactly
    big_srs = json.dumps({
        "project_name": "Planner",
        "functional_requirements": [
            {"requirement_id": "FR-001", "title": "Core", "description": "Match"},
            *[{"requirement_id": f"FR-{i:03d}", "title": "Unrelated", "description": "x" * 400} for i in range(2, 30)],
        ],
    })
    compact = _extract_task_relevant_artifact_context(
        artifact_type="requirements_specification", content=big_srs, task_input=ti, max_chars=2800
    )
    assert "FR-001" in compact
    assert len(compact) <= 2800

    # Multi-turn history compacts stale oversized TOOL responses while keeping recent turns
    msgs = [
        ConversationMessage(role=MessageRole.SYSTEM, content="system"),
        ConversationMessage(role=MessageRole.USER, content="user task"),
    ]
    for i in range(12):
        msgs.append(ConversationMessage(role=MessageRole.ASSISTANT, content="call"))
        msgs.append(
            ConversationMessage(
                role=MessageRole.TOOL,
                tool_call_id=f"c{i}",
                content=f"sha256: abc{i}\n" + ("line of code\n" * 200),
            )
        )
    compacted = compact_tool_history(msgs, char_threshold=5000, keep_recent_messages=4)
    assert sum(len(m.content or "") for m in compacted) < sum(len(m.content or "") for m in msgs)
    assert "sha256: abc0" in (compacted[3].content or "")
    assert len(compacted[-1].content or "") == len(msgs[-1].content or "")


def test_22_command_policy_python_argument_regression(tmp_path: Path) -> None:
    """22. CommandPolicy allows Python -c read-only semicolons via argv while blocking shell chaining."""
    policy = CommandPolicy(max_timeout_seconds=120)
    guard = PathGuard(WorkspacePolicy(authorized_project_root=tmp_path))
    cmd = StructuredCommandRequest(
        command_id="py-inspect",
        executable="python",
        arguments=[
            "-c",
            (
                "import pathlib, sys; idx=pathlib.Path('static/index.html'); "
                "css=pathlib.Path('static/css/style.css'); "
                "print('index exists', idx.exists()); print('css exists', css.exists()); "
                "print('overdue' in css.read_text())"
            ),
        ],
        working_directory=".",
        timeout_seconds=30,
        purpose="Inspect static files safely",
        related_task_id="TASK-006",
    )
    exe, argv, _wd = policy.validate_request(cmd, guard)
    assert exe == "python" and argv[0] == "-c"

    # Unquoted shell chaining MUST still raise CommandPolicyError
    bad_cmd = StructuredCommandRequest(
        command_id="bad-chain",
        executable="pytest",
        arguments=["tests/unit", "&&", "cat", ".env"],
        working_directory=".",
        timeout_seconds=30,
        purpose="Prohibited shell operator test",
        related_task_id="TASK-006",
    )
    with pytest.raises(CommandPolicyError):
        policy.validate_request(bad_cmd, guard)
