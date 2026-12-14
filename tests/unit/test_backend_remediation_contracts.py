"""Comprehensive regression tests for backend contract, validator, routing, and UI truthfulness remediation."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from torq_code.config import ProviderName, Settings
from torq_code.errors import ProviderQuotaError, ProviderTransientError, ProviderUnavailableError
from torq_code.gateway import (
    ConversationMessage,
    InferenceRequest,
    InferenceResponse,
    MessageRole,
    ResponseKind,
    TokenUsage,
)
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.gateway.model_registry import ModelRegistry
from torq_code.providers.gemini_provider import GeminiProvider
from torq_code.providers.groq_provider import GroqProvider
from torq_code.providers.ollama_provider import OllamaProvider
from torq_studio.agents import (
    ENGINEERING_PLANNER_ID,
    REQUIREMENTS_ANALYST_ID,
    register_all_specialists,
)
from torq_studio.agents.contracts import ArchitectureSpecification, RequirementsSpecification
from torq_studio.config import StudioSettings
from torq_studio.runtime.contracts import AgentInvocation, AgentStatus, ExecutionBudget
from torq_studio.runtime.schema_utils import (
    build_agent_contract_matrix,
    compact_json_schema,
    summarize_output_contract,
)
from torq_studio.runtime.validator import StructuredOutputValidator
from torq_studio.ui.router import mount_studio_workbench


def test_schema_compaction_and_all_eight_specialist_contract_matrix(tmp_path: Path) -> None:
    """All 8 specialist contracts produce valid compact schemas & summaries with zero missing prompts."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    registry = register_all_specialists(settings=settings)
    defs = {d.agent_id: d for d in registry.list_definitions()}
    assert len(defs) == 8

    matrix = build_agent_contract_matrix()
    assert len(matrix) == 8
    for row in matrix:
        assert row["agent_id"] in defs
        assert row["nested_required_paths"], f"Missing required fields for {row['agent_id']}"
        assert row["domain_invariants"]

    req_schema = RequirementsSpecification.model_json_schema()
    compacted = compact_json_schema(req_schema)
    assert len(json.dumps(compacted)) < len(json.dumps(req_schema))
    summary = summarize_output_contract(req_schema)
    assert "executive_summary.project_overview" in summary
    assert "executive_summary.problem_addressed" in summary
    assert "functional_requirements[].requirement_id" in summary


def test_validator_catches_exact_live_failure_patterns_with_ref_resolution() -> None:
    """Validator catches missing nested fields behind $ref/defs and lists clean dotted paths + excerpt."""
    validator = StructuredOutputValidator(reject_unknown_fields=True)

    # Exact failure pattern A: wf-sdlc-0b323004ef
    bad_req = {
        "project_name": "Sample Project",
        "executive_summary": {
            "current_problem": "Need event tracking",
            "expected_outcome": "Clean app",
        },
    }
    res_req = validator.validate(
        bad_req,
        RequirementsSpecification.model_json_schema(),
        pydantic_model=RequirementsSpecification,
    )
    assert res_req.valid is False
    assert any("executive_summary.project_overview" in e for e in res_req.errors)
    assert res_req.repair_feedback is not None
    assert "Previous response excerpt" in res_req.repair_feedback

    # Exact failure pattern B: wf-sdlc-81607c8404
    bad_arch = {
        "project_name": "Campus Event & Club Manager",
        "source_requirements_artifact_id": "req-artifact-12345",
        "source_requirements_version": 1,
        "architecture_overview": {
            "description": "Overview of the system architecture",
        },
    }
    res_arch = validator.validate(
        bad_arch,
        ArchitectureSpecification.model_json_schema(),
        pydantic_model=ArchitectureSpecification,
    )
    assert res_arch.valid is False
    assert any("architecture_overview.summary" in e for e in res_arch.errors)
    assert any("architecture_overview.architectural_style" in e for e in res_arch.errors)


def test_validator_extracts_fenced_and_final_response_wrapped_payloads() -> None:
    """Balanced extractor recovers fenced JSON and action=final_response wrappers without corrupting payload."""
    validator = StructuredOutputValidator(reject_unknown_fields=True)
    schema = {
        "type": "object",
        "properties": {"architecture_overview": {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}},
        "required": ["architecture_overview"],
    }
    wrapped = json.dumps({
        "action": "final_response",
        "text": {"architecture_overview": {"summary": "Modular FastAPI + SQLite architecture"}},
    })
    res = validator.validate(wrapped, schema)
    assert res.valid is True
    assert res.parsed_data == {"architecture_overview": {"summary": "Modular FastAPI + SQLite architecture"}}

    fenced = 'Sure, here is the output:\n```json\n{"architecture_overview": {"summary": "Ok with {braces}"}}\n```\nDone.'
    res2 = validator.validate(fenced, schema)
    assert res2.valid is True
    assert res2.parsed_data == {"architecture_overview": {"summary": "Ok with {braces}"}}


@pytest.mark.asyncio
async def test_ollama_provider_sends_num_ctx_and_preserves_structured_summary_json() -> None:
    """OllamaProvider sends configured num_ctx, skips final_response injection on json mode, and matches exact tag."""
    settings = Settings(_env_file=None, ollama_model="qwen2.5-coder:7b", ollama_num_ctx=16384)
    provider = OllamaProvider(settings)

    captured_payloads: list[dict[str, object]] = []

    class _FakeResponse:
        def __init__(self, status_code: int, body: dict[str, object]) -> None:
            self.status_code = status_code
            self._body = body

        def json(self) -> dict[str, object]:
            return self._body

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=httpx.Request("POST", "http://localhost:11434"), response=httpx.Response(self.status_code))

    class _FakeClient:
        is_closed = False

        async def get(self, url: str) -> _FakeResponse:
            assert url.endswith("/api/tags")
            return _FakeResponse(
                200,
                {"models": [{"name": "Qwen2.5-Coder:1.5B"}, {"name": "Qwen2.5-Coder:7B"}]},
            )

        async def post(self, url: str, *, json: dict[str, object], timeout: float) -> _FakeResponse:  # noqa: A002
            captured_payloads.append(json)
            structured_body = {
                "project_name": "Campus Event & Club Manager",
                "summary": "This top-level key must NOT erase the whole JSON object",
                "executive_summary": {"project_overview": "Event manager overview"},
            }
            return _FakeResponse(
                200,
                {
                    "model": "Qwen2.5-Coder:7B",
                    "message": {"content": __import__("json").dumps(structured_body)},
                    "prompt_eval_count": 321,
                    "eval_count": 111,
                },
            )

    provider._client = _FakeClient()  # type: ignore[assignment]
    resp = await provider.complete(
        InferenceRequest(
            messages=[ConversationMessage(role=MessageRole.USER, content="Produce architecture JSON")],
            response_format_json=True,
            max_tokens=2048,
        )
    )
    assert len(captured_payloads) == 1
    sent = captured_payloads[0]
    assert sent["model"] == "Qwen2.5-Coder:7B"
    assert sent["options"]["num_ctx"] == 16384  # type: ignore[index]
    assert sent["options"]["num_predict"] == 2048  # type: ignore[index]
    sys_msg = sent["messages"][0]["content"]  # type: ignore[index]
    assert "final_response" not in sys_msg
    assert resp.model == "Qwen2.5-Coder:7B"
    parsed = json.loads(resp.text or "{}")
    assert parsed["project_name"] == "Campus Event & Club Manager"
    assert "executive_summary" in parsed

    # If exact requested tag is missing and only 1.5B is present, fail cleanly instead of silent downgrade
    provider_missing = OllamaProvider(Settings(_env_file=None, ollama_model="qwen3.5:4b"))

    class _Only15BClient(_FakeClient):
        async def get(self, url: str) -> _FakeResponse:
            return _FakeResponse(200, {"models": [{"name": "Qwen2.5-Coder:1.5B"}]})

    provider_missing._client = _Only15BClient()  # type: ignore[assignment]
    with pytest.raises(ProviderUnavailableError) as exc_info:
        await provider_missing.complete(
            InferenceRequest(messages=[ConversationMessage(role=MessageRole.USER, content="hi")])
        )
    assert "not installed locally" in str(exc_info.value)


@pytest.mark.asyncio
async def test_gateway_preserves_20b_model_handles_413_and_gemini_alt_fallback_and_quota_snapshot() -> None:
    """Gateway preserves openai/gpt-oss-20b, fails over on 413 and Gemini errors, and records real quota telemetry."""
    assert ModelRegistry.resolve_model("openai/gpt-oss-20b") is not None
    assert ModelRegistry.resolve_model("gemini-3.1-flash-lite") is not None

    settings = Settings(
        _env_file=None,
        groq_api_key="gsk-test-main",
        gemini_api_key="AIza-test-gem",
        allow_cloud_inference=True,
        allow_cloud_code_context=True,
    )
    gateway = ModelGateway(settings)

    groq_models_seen: list[str] = []

    async def _groq_413_then_20b(req: InferenceRequest) -> InferenceResponse:
        groq_models_seen.append(str(req.model))
        if req.model == "openai/gpt-oss-120b":
            raise ProviderQuotaError(
                "Groq TPM/payload limit exceeded (413)",
                provider="groq",
                retry_after_seconds=92.0,
                is_retryable=False,
                http_status=413,
                rate_limit={"x-ratelimit-remaining-tokens": "42", "retry-after": "92"},
            )
        return InferenceResponse(
            provider="groq",
            model=str(req.model),
            kind=ResponseKind.FINAL,
            text='{"ok": true}',
            rate_limit={"http_status": 200, "x-ratelimit-remaining-tokens": "7800"},
        )

    gateway._providers[ProviderName.GROQ].complete = _groq_413_then_20b  # type: ignore[method-assign]
    resp = await gateway.complete(
        InferenceRequest(
            messages=[ConversationMessage(role=MessageRole.USER, content="hi")],
            model="openai/gpt-oss-120b",
        )
    )
    assert groq_models_seen == ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    assert resp.provider == "groq"
    assert resp.model == "openai/gpt-oss-20b"
    assert resp.fallback_used is True

    snap = gateway.get_provider_quota_snapshot()
    assert snap["groq"]["http_status"] == 200
    assert snap["groq"]["rate_limit"]["x-ratelimit-remaining-tokens"] == "7800"

    # Gemini intra-provider fallback from gemini-3.8-flash 500/timeout -> gemini-3.1-flash-lite
    gem_models_seen: list[str] = []

    async def _gem_38_fails_31_succeeds(req: InferenceRequest) -> InferenceResponse:
        gem_models_seen.append(str(req.model))
        if req.model == "gemini-3.8-flash":
            raise ProviderTransientError("Gemini timeout", provider="gemini", http_status=408)
        return InferenceResponse(
            provider="gemini",
            model=str(req.model),
            kind=ResponseKind.FINAL,
            text='{"ok": true}',
        )

    gateway2 = ModelGateway(settings)
    gateway2._providers[ProviderName.GROQ].complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=ProviderUnavailableError("Groq down", provider="groq")
    )
    gateway2._providers[ProviderName.GEMINI].complete = _gem_38_fails_31_succeeds  # type: ignore[method-assign]
    resp2 = await gateway2.complete(
        InferenceRequest(messages=[ConversationMessage(role=MessageRole.USER, content="hi")])
    )
    assert gem_models_seen == ["gemini-3.8-flash", "gemini-3.1-flash-lite"]
    assert resp2.provider == "gemini"
    assert resp2.model == "gemini-3.1-flash-lite"


def test_groq_413_and_small_token_reasoning_guards() -> None:
    """GroqProvider classifies HTTP 413 as non-retryable quota error and Gemini caps tiny-probe thinking_budget."""
    groq_prov = GroqProvider(Settings(_env_file=None, groq_api_key="gsk-test-123"))
    err_413 = httpx.HTTPStatusError(
        "413 Request Entity Too Large",
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
        response=httpx.Response(413, headers={"retry-after": "92", "x-ratelimit-remaining-tokens": "28"}),
    )
    with pytest.raises(ProviderQuotaError) as q_exc:
        groq_prov._classify_and_raise(err_413, "openai/gpt-oss-120b")
    assert q_exc.value.http_status == 413
    assert q_exc.value.is_retryable is False
    assert q_exc.value.retry_after_seconds == pytest.approx(92.0)

    gem_prov = GeminiProvider(Settings(_env_file=None, gemini_api_key="AIza-test-123"))
    cfg = gem_prov._build_config(
        InferenceRequest(
            messages=[ConversationMessage(role=MessageRole.USER, content="hi")],
            max_tokens=32,
        )
    )
    assert cfg["thinking_config"] == {"thinking_budget": 0}


@pytest.mark.asyncio
async def test_executor_clamps_timeout_and_accumulates_repair_tokens(tmp_path: Path) -> None:
    """Executor clamps per-attempt timeout to remaining wall-clock budget and sums tokens across repairs."""
    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path,
        ollama_model="qwen2.5-coder:7b",
        model_provider_order=[ProviderName.OLLAMA],
    )
    registry = register_all_specialists(settings=settings)
    agent = registry.get_agent(REQUIREMENTS_ANALYST_ID)
    assert agent is not None

    seen_timeouts: list[float] = []

    async def _capture_req(req: InferenceRequest) -> InferenceResponse:
        seen_timeouts.append(float(req.timeout_seconds or 0.0))
        raise ProviderTransientError("boom", provider="ollama", http_status=408)

    agent.executor._gateway._providers[ProviderName.OLLAMA].complete = _capture_req  # type: ignore[method-assign]
    agent.definition = agent.definition.model_copy(
        update={
            "execution_budget": ExecutionBudget(
                max_iterations=2,
                max_tool_calls=5,
                max_wall_clock_seconds=2.5,
                request_timeout_seconds=180.0,
            )
        }
    )
    failed = await agent.execute(
        AgentInvocation(
            agent_id=REQUIREMENTS_ANALYST_ID,
            input_payload={"project_name": "Demo", "project_description": "Verify timeout clamp"},
        )
    )
    assert failed.status in (AgentStatus.TIMED_OUT, AgentStatus.MODEL_FAILED)
    assert seen_timeouts and all(t <= 2.6 for t in seen_timeouts)

    # Multi-repair token accumulation on Engineering Planner
    planner = registry.get_agent(ENGINEERING_PLANNER_ID)
    assert planner is not None
    planner.executor._gateway.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text='{"project_name": "bad1"}',
                usage=TokenUsage(prompt_tokens=100, completion_tokens=20, total_tokens=120),
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text='{"project_name": "bad2"}',
                usage=TokenUsage(prompt_tokens=150, completion_tokens=30, total_tokens=180),
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text='{"project_name": "bad3"}',
                usage=TokenUsage(prompt_tokens=200, completion_tokens=40, total_tokens=240),
            ),
        ]
    )
    # Build minimal valid inputs for planner validation check up to repair exhaustion
    from tests.unit.test_engineering_planner import _arch_payload, _srs_payload

    bad_out = await planner.execute(
        AgentInvocation(
            agent_id=ENGINEERING_PLANNER_ID,
            input_payload={
                "requirements_spec": _srs_payload(),
                "requirements_artifact_ref": {
                    "artifact_id": "art-req-1",
                    "version": 1,
                    "artifact_type": "requirements_specification",
                    "approval_status": "approved",
                },
                "architecture_spec": _arch_payload(),
                "architecture_artifact_ref": {
                    "artifact_id": "art-arch-1",
                    "version": 1,
                    "artifact_type": "solution_architecture",
                    "approval_status": "approved",
                },
            },
        )
    )
    assert bad_out.status == AgentStatus.VALIDATION_FAILED
    assert bad_out.total_tokens == 540
    assert bad_out.prompt_tokens == 450


def test_ui_overview_and_settings_report_truthful_provider_consent_and_diagnostics(tmp_path: Path) -> None:
    """Overview & Settings share one truthful provider readiness matrix (consent-off != Cloud Active)."""
    app = FastAPI()
    mount_studio_workbench(
        app,
        workspace_root=tmp_path,
        studio_settings=StudioSettings(
            _env_file=None,
            studio_data_dir=tmp_path / "studio",
            groq_api_key="gsk-secret-ui-check",
            allow_cloud_inference=False,
            allow_cloud_code_context=False,
        ),
        allow_studio_repo_root=True,
    )
    client = TestClient(app)
    overview = client.get("/api/studio/overview").json()
    settings = client.get("/api/studio/settings").json()

    assert overview["providers"] == settings["providers"]
    groq_row = next(p for p in settings["providers"] if p["provider"] == "groq")
    assert groq_row["credentials_configured"] is True
    assert groq_row["inference_permitted"] is False
    assert groq_row["status_label"] == "Disabled (Consent Off)"
