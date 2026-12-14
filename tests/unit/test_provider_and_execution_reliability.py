"""Unit tests for Groq-primary routing, timeouts/budgets, telemetry & Workbench UI APIs."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from torq_code.config import ProviderName, Settings
from torq_code.errors import ProviderAuthError, ProviderResponseError
from torq_code.gateway import (
    ConversationMessage,
    InferenceRequest,
    InferenceResponse,
    MessageRole,
    ResponseKind,
    TokenUsage,
)
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.providers.groq_provider import GroqProvider
from torq_studio.agents.registration import register_all_specialists
from torq_studio.config import StudioSettings
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import (
    Project,
    StageDefinition,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
    WorkItem,
    WorkItemStatus,
)
from torq_studio.orchestration.scheduler import AgentScheduler
from torq_studio.persistence.factory_store import SCHEMA_VERSION, FactoryStore
from torq_studio.runtime.budget import ExecutionBudget
from torq_studio.runtime.contracts import AgentInvocation, AgentStatus
from torq_studio.ui.router import mount_studio_workbench


def test_groq_is_default_primary_provider_and_expanded_budgets() -> None:
    """Global Settings and StudioSettings default to Groq primary with expanded budgets."""
    code_cfg = Settings(_env_file=None)
    assert code_cfg.model_provider_order == [
        ProviderName.GROQ,
        ProviderName.GEMINI,
        ProviderName.OLLAMA,
    ]
    assert code_cfg.groq_model == "openai/gpt-oss-120b"
    assert code_cfg.model_request_timeout_seconds == 180
    assert code_cfg.get_provider_timeout("groq") == 180
    assert code_cfg.get_provider_timeout("gemini") == 180
    assert code_cfg.get_provider_timeout("ollama") == 300

    studio_cfg = StudioSettings(_env_file=None)
    assert studio_cfg.max_workflow_steps == 150
    assert studio_cfg.workflow_stage_timeout_seconds == 1800
    assert studio_cfg.agent_execution_timeout_seconds == 900
    assert studio_cfg.studio_max_agent_iterations == 30
    assert studio_cfg.max_tool_calls_per_execution == 40
    assert studio_cfg.max_command_executions_per_task == 20
    assert studio_cfg.max_model_retry_attempts == 3
    assert studio_cfg.studio_schema_repair_attempts == 2
    assert studio_cfg.max_developer_correction_cycles == 5
    assert studio_cfg.max_applied_changesets_per_task == 8
    assert studio_cfg.allow_cloud_inference is False


def test_role_based_groq_model_selection_guards_qwen_key() -> None:
    """Qwen 3.8 is only selected if explicitly overridden AND GROQ_QWEN_API_KEY is configured."""
    cfg_no_qwen = StudioSettings(
        _env_file=None,
        groq_api_key="gsk-main-test-key",
        role_model_overrides={"documentation_agent": "qwen/qwen3.8-27b"},
    )
    assert cfg_no_qwen.resolve_role_model("documentation_agent") == ("groq", "openai/gpt-oss-120b")

    cfg_with_qwen = StudioSettings(
        _env_file=None,
        groq_api_key="gsk-main-test-key",
        groq_qwen_api_key="gsk-qwen-test-key",
        role_model_overrides={"documentation_agent": "qwen/qwen3.8-27b"},
    )
    assert cfg_with_qwen.resolve_role_model("documentation_agent") == ("groq", "qwen/qwen3.8-27b")
    assert cfg_with_qwen.resolve_role_model("requirements_analyst") == ("groq", "openai/gpt-oss-120b")


def test_all_eight_specialists_route_to_groq_primary(tmp_path: Path) -> None:
    """All 8 registered specialists resolve Groq primary and never expose [object Object]."""
    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path,
        groq_api_key="gsk-test-1234567890",
        gemini_api_key="AIzaTestKey1234567890",
        allow_cloud_inference=True,
        allow_cloud_code_context=True,
    )
    reg = register_all_specialists(settings=settings)
    agent_ids = [d.agent_id for d in reg.list_definitions()]
    assert len(agent_ids) == 8
    for agent_id in agent_ids:
        agent = reg.get_agent(agent_id)
        inv = AgentInvocation(agent_id=agent_id, workspace_root=str(tmp_path))
        prov, model, order = agent.executor.resolve_routing(agent.definition, inv)
        assert prov == "groq"
        assert model == "openai/gpt-oss-120b"
        assert order is not None and order[0] == "groq"

        meta = agent.definition.to_safe_metadata()
        assert isinstance(meta["permission_summary"], str)
        assert meta["permission_summary"]
        assert isinstance(meta["permission_profile"], dict)
        assert agent.definition.execution_budget.request_timeout_seconds == 180.0
        assert agent.definition.execution_budget.max_wall_clock_seconds == 900.0
        assert agent.definition.execution_budget.max_iterations == 30
        assert agent.definition.execution_budget.max_tool_calls == 40
        assert agent.definition.execution_budget.max_schema_repair_attempts == 2


@pytest.mark.asyncio
async def test_groq_provider_timeout_rate_limits_and_error_classification() -> None:
    """GroqProvider captures raw HTTP headers, supports large max_tokens, and classifies 403/429."""
    settings = Settings(_env_file=None, groq_api_key="gsk-mock-secret-xyz")
    provider = GroqProvider(settings)

    mock_parsed = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content='{"ok": true}', tool_calls=None),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )
    mock_raw_resp = SimpleNamespace(
        status_code=200,
        headers={
            "x-ratelimit-remaining-requests": "999",
            "x-ratelimit-remaining-tokens": "5999",
        },
        parse=lambda: mock_parsed,
    )

    class _FakeRawApi:
        def __init__(self) -> None:
            self.last_kwargs: dict[str, object] = {}

        async def create(self, **kwargs: object) -> object:
            self.last_kwargs = dict(kwargs)
            return mock_raw_resp

    raw_api = _FakeRawApi()
    fake_completions = SimpleNamespace(with_raw_response=raw_api, create=AsyncMock())
    provider._clients["gsk-mock-secret-xyz"] = SimpleNamespace(
        chat=SimpleNamespace(completions=fake_completions)
    )

    resp = await provider.complete(
        InferenceRequest(
            messages=[ConversationMessage(role=MessageRole.USER, content="Return json")],
            model="openai/gpt-oss-120b",
            response_format_json=True,
            max_tokens=12000,
        )
    )
    assert resp.model == "openai/gpt-oss-120b"
    assert resp.rate_limit is not None
    assert resp.rate_limit["http_status"] == 200
    assert resp.rate_limit["x-ratelimit-remaining-requests"] == "999"
    assert raw_api.last_kwargs["max_tokens"] == 12000
    assert raw_api.last_kwargs["timeout"] == 180.0
    assert raw_api.last_kwargs["response_format"] == {"type": "json_object"}

    # 403 permission error is non-retryable auth failure
    err_403 = httpx.HTTPStatusError(
        "403 Forbidden",
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
        response=httpx.Response(403),
    )
    with pytest.raises(ProviderAuthError) as auth_exc:
        provider._classify_and_raise(err_403, "openai/gpt-oss-120b")
    assert auth_exc.value.http_status == 403

    # Permanent 400 (non tool-use) sets is_retryable=False
    err_400 = RuntimeError("400 invalid_request_error: bad parameter")
    with pytest.raises(ProviderResponseError) as resp_exc:
        provider._classify_and_raise(err_400, "openai/gpt-oss-120b")
    assert resp_exc.value.is_retryable is False

    # 400 tool_use_failed containing 'invalid_request_error' + 'key' must NOT misclassify as auth error
    err_400_tool = RuntimeError(
        "Error code: 400 - {'error': {'type': 'invalid_request_error', 'code': 'tool_use_failed', 'message': 'missing key'}}"
    )
    with pytest.raises(ProviderResponseError) as tool_exc:
        provider._classify_and_raise(err_400_tool, "openai/gpt-oss-120b")
    assert tool_exc.value.is_retryable is True

    # 429 with 'ms' unit & 'today' marketing text must remain retryable (never 3600s daily lockout)
    from torq_code.errors import ProviderQuotaError

    err_429_ms = RuntimeError(
        "Error code: 429 - Rate limit reached TPM. Please try again in 500ms. Upgrade to Dev Tier today."
    )
    with pytest.raises(ProviderQuotaError) as q_exc:
        provider._classify_and_raise(err_429_ms, "openai/gpt-oss-120b")
    assert q_exc.value.is_retryable is True
    assert q_exc.value.retry_after_seconds == pytest.approx(0.5)

    # AsyncAPIResponse.parse coroutine + json pseudo-tool fallback without tools
    async def _async_parse() -> object:
        return mock_parsed

    class _JsonToolFallbackRawApi:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        async def create(self, **kwargs: object) -> object:
            self.calls.append(dict(kwargs))
            if len(self.calls) == 1:
                raise RuntimeError(
                    "Error code: 400 - tool_use_failed: attempted to call tool 'json' which was not in request.tools"
                )
            return SimpleNamespace(
                status_code=200,
                headers={"x-ratelimit-remaining-requests": "990"},
                parse=_async_parse,
            )

    fb_raw = _JsonToolFallbackRawApi()
    provider._clients["gsk-mock-secret-xyz"] = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(with_raw_response=fb_raw, create=AsyncMock()))
    )
    from torq_code.gateway import ToolDefinition

    fb_resp = await provider.complete(
        InferenceRequest(
            messages=[ConversationMessage(role=MessageRole.USER, content="Return json")],
            tools=[ToolDefinition(name="list_files", description="List", parameters={"type": "object", "properties": {}})],
            model="openai/gpt-oss-120b",
        )
    )
    assert fb_resp.text == '{"ok": true}'
    assert len(fb_raw.calls) == 2
    assert "tools" not in fb_raw.calls[1]
    assert fb_raw.calls[1]["response_format"] == {"type": "json_object"}


@pytest.mark.asyncio
async def test_gateway_per_attempt_timeout_allows_failover_instead_of_killing_cascade(
    tmp_path: Path,
) -> None:
    """When primary provider times out cleanly at per-attempt limit, gateway fails over to secondary."""
    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path,
        groq_api_key="gsk-primary-test-key",
        gemini_api_key="AIzaSecondaryTestKey",
        allow_cloud_inference=True,
        allow_cloud_code_context=True,
    )
    gateway = ModelGateway(settings)

    async def _slow_groq(_req: InferenceRequest) -> InferenceResponse:
        await asyncio.sleep(2.0)
        return InferenceResponse(provider="groq", model="openai/gpt-oss-120b", kind=ResponseKind.FINAL, text="{}")

    mock_groq = MagicMock()
    mock_groq.name = "groq"
    mock_groq.model_id = "openai/gpt-oss-120b"
    mock_groq.is_configured.return_value = True
    mock_groq.is_configured_for_model.return_value = True
    mock_groq.complete = _slow_groq

    mock_gemini = MagicMock()
    mock_gemini.name = "gemini"
    mock_gemini.model_id = "gemini-3.8-flash"
    mock_gemini.is_configured.return_value = True
    mock_gemini.complete = AsyncMock(
        return_value=InferenceResponse(
            provider="gemini",
            model="gemini-3.8-flash",
            kind=ResponseKind.FINAL,
            text='{"ok": true}',
            usage=TokenUsage(prompt_tokens=8, completion_tokens=4, total_tokens=12),
        )
    )

    gateway._providers[ProviderName.GROQ] = mock_groq
    gateway._providers[ProviderName.GEMINI] = mock_gemini

    # Use short per-attempt timeout so groq times out at 0.05s and fails over to gemini quickly
    resp = await gateway.complete(
        InferenceRequest(
            messages=[ConversationMessage(role=MessageRole.USER, content="hi")],
            provider="groq",
            model="openai/gpt-oss-120b",
            timeout_seconds=0.05,
        )
    )
    assert resp.provider == "gemini"
    assert resp.fallback_used is True
    assert resp.requested_provider == "groq"
    assert len(resp.provider_attempts) >= 2
    assert any(a["status"] == "failed" and a["provider"] == "groq" for a in resp.provider_attempts)


@pytest.mark.asyncio
async def test_failed_and_timed_out_executions_persist_provider_telemetry_and_preserve_v2_migration(
    tmp_path: Path,
) -> None:
    """Timed-out executions record requested/actual provider telemetry (no null/null) and migrate v2->v3."""
    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path,
        groq_api_key="gsk-test-telemetry-123",
        allow_cloud_inference=True,
        allow_cloud_code_context=True,
        agent_execution_timeout_seconds=10,
        model_request_timeout_seconds=5,
        groq_request_timeout_seconds=5,
    )
    reg = register_all_specialists(settings=settings)
    agent = reg.get_agent("requirements_analyst")
    agent._definition = agent.definition.model_copy(
        update={
            "execution_budget": ExecutionBudget(
                max_iterations=2,
                max_tool_calls=5,
                max_wall_clock_seconds=1.0,
                request_timeout_seconds=1.0,
            )
        }
    )

    # Simulate pre-dispatch gateway timeout on strict Groq request
    async def _hang(_req: InferenceRequest) -> InferenceResponse:
        await asyncio.sleep(5.0)
        raise AssertionError("unreachable")

    agent.executor._gateway._providers[ProviderName.GROQ].complete = _hang  # type: ignore[method-assign]
    agent.executor._gateway._providers[ProviderName.GEMINI] = MagicMock(
        name="gemini", is_configured=MagicMock(return_value=False)
    )
    agent.executor._gateway._providers[ProviderName.OLLAMA] = MagicMock(
        name="ollama", is_configured=MagicMock(return_value=False)
    )

    store = FactoryStore(settings=settings)
    assert store.get_schema_version() == SCHEMA_VERSION >= 4
    bus = WorkflowEventBus(store)
    proj = store.save_project(Project(project_id="proj-t", name="T", workspace_root=str(tmp_path)))
    store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="def-t",
            name="T",
            description="T",
            stages=[StageDefinition(stage_id="s1", name="S1", sequence=1, assigned_agent_id="requirements_analyst")],
        )
    )
    store.create_workflow_bundle(
        WorkflowRun(workflow_id="wf-t", project_id=proj.project_id, workflow_definition_id="def-t"),
        [WorkflowStage(workflow_id="wf-t", stage_id="s1", name="S1", description="S1", sequence=1)],
        [],
    )
    wi = WorkItem(
        work_item_id="wi-t1",
        workflow_id="wf-t",
        stage_id="s1",
        title="Req",
        description="Req",
        assigned_agent_id="requirements_analyst",
        input_payload={"project_name": "Demo", "project_description": "A clear test brief"},
        status=WorkItemStatus.READY,
    )
    store.save_work_item(wi)

    scheduler = AgentScheduler(reg, store, bus, settings)
    res = await scheduler.execute_work_item(
        wi,
        project_id=proj.project_id,
        workspace_root=str(tmp_path),
        stage_items=[wi],
        context_items=[],
    )
    assert res.status == AgentStatus.TIMED_OUT
    assert res.requested_provider == "groq"
    assert res.requested_model == "openai/gpt-oss-120b"
    assert res.timeout_stage is not None

    persisted = store.get_agent_executions("wf-t")
    assert len(persisted) == 1
    row = persisted[0]
    assert row["requested_provider"] == "groq"
    assert row["requested_model"] == "openai/gpt-oss-120b"
    assert row["timeout_stage"] is not None


def test_workbench_api_settings_provider_test_and_ui_no_object_object(tmp_path: Path) -> None:
    """Workbench API exposes Groq-primary settings, provider test, and JS avoids [object Object]."""
    js_src = (Path(__file__).resolve().parents[2] / "src" / "torq_studio" / "ui" / "static" / "views_factory.js").read_text(encoding="utf-8")
    assert "Permission Profile:" in js_src
    assert "permission_summary" in js_src
    assert "retryStage" in js_src
    assert "data-test-provider" in js_src

    app = FastAPI()
    mount_studio_workbench(
        app,
        workspace_root=tmp_path,
        studio_settings=StudioSettings(
            _env_file=None,
            studio_data_dir=tmp_path / "studio",
            groq_api_key="gsk-secret-unit-key",
            gemini_api_key="AIzaSecretUnitKey",
            allow_cloud_inference=True,
            allow_cloud_code_context=True,
        ),
        allow_studio_repo_root=True,
    )
    client = TestClient(app)

    cfg_resp = client.get("/api/studio/settings").json()
    assert cfg_resp["providers"][0]["provider"] == "groq"
    assert cfg_resp["providers"][0]["is_primary"] is True
    assert "gsk-secret-unit-key" not in str(cfg_resp)

    agents_resp = client.get("/api/studio/agents").json()
    assert len(agents_resp["agents"]) == 8
    assert agents_resp["agents"][0]["effective_provider"] == "groq"
    assert isinstance(agents_resp["agents"][0]["permission_summary"], str)

    # Non-live provider readiness check via test endpoint
    test_resp = client.post("/api/studio/providers/groq/test", json={"live": False}).json()
    assert test_resp["provider"] == "groq"
    assert test_resp["configured"] is True

    # Provider settings switch without leaking secrets
    upd_resp = client.post(
        "/api/studio/settings/provider",
        json={"model_provider_order": ["groq", "gemini", "ollama"], "groq_request_timeout_seconds": 180},
    )
    assert upd_resp.status_code == 200
    assert upd_resp.json()["settings"]["groq_request_timeout_seconds"] == 180
