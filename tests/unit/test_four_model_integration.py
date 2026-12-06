"""Comprehensive test suite for TORQ CODE Four-Model Inference Integration.

Validates:
1. Model Registry: canonical 4-model configuration and exact display order
2. Credential Separation: independent GROQ_API_KEY vs GROQ_QWEN_API_KEY mapping
3. Groq Qwen 3.8 27B Adapter: dual-mode reasoning ('parsed'), max tokens, and native tool use
4. ModelGateway Routing & Identity: requested vs actual model, fallback tracking
5. UI Endpoints: /api/models, /api/models/select, /api/task with four-model metadata
6. Multimodal support and limits
7. Zero-cost mock safeguards
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from pathlib import Path
import pytest
from starlette.testclient import TestClient

from torq_code.config import ProviderName, Settings
from torq_code.errors import ProviderAuthError, ProviderQuotaError
from torq_code.gateway import (
    ConversationMessage,
    InferenceRequest,
    InferenceResponse,
    MessageRole,
    ResponseKind,
    ToolCallRequest,
    ToolDefinition,
)
from torq_code.gateway.model_registry import ModelRegistry, ModelSpec, CANONICAL_MODELS
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.providers.groq_provider import GroqProvider
from torq_code.agent.state import RunState, RunPhase
from torq_code.ui.app import create_ui_app


# ── Test 1: Model Registry Specifications and Mandatory Display Order ──────

def test_model_registry_exact_four_model_order() -> None:
    """Verify that ModelRegistry contains exactly four models in mandatory display order."""
    models = ModelRegistry.get_all_models()
    assert len(models) == 4

    # Order 1: Groq GPT-OSS 120B
    assert models[0].order == 1
    assert models[0].key == "groq_gpt_oss_120b"
    assert models[0].provider == "groq"
    assert models[0].model_id == "openai/gpt-oss-120b"
    assert models[0].credential_env_var == "GROQ_API_KEY"
    assert models[0].is_preview is False
    assert models[0].context_capacity == 131072

    # Order 2: Groq Qwen 3.8 27B
    assert models[1].order == 2
    assert models[1].key == "groq_qwen_3_8_27b"
    assert models[1].provider == "groq"
    assert models[1].model_id == "qwen/qwen3.8-27b"
    assert models[1].credential_env_var == "GROQ_QWEN_API_KEY"
    assert models[1].is_preview is True
    assert models[1].context_capacity == 131072
    assert models[1].max_output_tokens == 16384
    assert "image" in models[1].modalities

    # Order 3: Gemini 3.8 Flash
    assert models[2].order == 3
    assert models[2].key == "gemini_3_8_flash"
    assert models[2].provider == "gemini"
    assert models[2].credential_env_var == "GEMINI_API_KEY"
    assert models[2].is_preview is False

    # Order 4: Ollama Qwen2.5-Coder 7B
    assert models[3].order == 4
    assert models[3].key == "ollama_qwen2_5_coder_7b"
    assert models[3].provider == "ollama"
    assert models[3].model_id == "qwen2.5-coder:7b"
    assert models[3].credential_env_var is None
    assert models[3].is_preview is False


def test_model_registry_resolution_and_safe_dict() -> None:
    """Test resolution by key, model ID, and fuzzy strings, plus safe dictionary serialization."""
    settings = Settings(
        groq_api_key="dummy_groq",
        groq_qwen_api_key="dummy_qwen",
        gemini_api_key="dummy_gemini",
    )

    # Resolution
    m_qwen = ModelRegistry.resolve_model("qwen/qwen3.8-27b")
    assert m_qwen is not None
    assert m_qwen.key == "groq_qwen_3_8_27b"

    m_gpt = ModelRegistry.resolve_model("openai/gpt-oss-120b")
    assert m_gpt is not None
    assert m_gpt.key == "groq_gpt_oss_120b"

    m_fuzzy = ModelRegistry.resolve_model("qwen 3.8")
    assert m_fuzzy is not None
    assert m_fuzzy.key == "groq_qwen_3_8_27b"

    # Safe serialization never includes secret values
    safe = m_qwen.to_safe_dict(settings)
    assert safe["key"] == "groq_qwen_3_8_27b"
    assert safe["preview"] is True
    assert safe["configured"] is True
    assert safe["credential_reference"] == "GROQ_QWEN_API_KEY"
    # Ensure raw secret string is NOT in the dict
    assert "dummy_qwen" not in str(safe)


# ── Test 2: Credential Separation and Environment Protection ───────────────

def test_credential_separation_mapping() -> None:
    """Test that GROQ_API_KEY and GROQ_QWEN_API_KEY are strictly independent."""
    # Only GPT-OSS configured
    s1 = Settings(groq_api_key="gpt_key_val", groq_qwen_api_key=None)
    assert s1.resolve_groq_credential("openai/gpt-oss-120b") == "gpt_key_val"
    assert s1.resolve_groq_credential("qwen/qwen3.8-27b") is None
    assert s1.is_model_configured("openai/gpt-oss-120b") is True
    assert s1.is_model_configured("qwen/qwen3.8-27b") is False

    # Only Qwen configured
    s2 = Settings(groq_api_key=None, groq_qwen_api_key="qwen_key_val")
    assert s2.resolve_groq_credential("openai/gpt-oss-120b") is None
    assert s2.resolve_groq_credential("qwen/qwen3.8-27b") == "qwen_key_val"
    assert s2.is_model_configured("openai/gpt-oss-120b") is False
    assert s2.is_model_configured("qwen/qwen3.8-27b") is True

    # Both configured
    s3 = Settings(groq_api_key="gpt_key_val", groq_qwen_api_key="qwen_key_val")
    assert s3.resolve_groq_credential("openai/gpt-oss-120b") == "gpt_key_val"
    assert s3.resolve_groq_credential("qwen/qwen3.8-27b") == "qwen_key_val"

    # Safe display check: secrets must be masked
    safe_disp = s3.get_safe_display()
    assert safe_disp.get("groq_api_key") == "***configured***"
    assert safe_disp.get("groq_qwen_api_key") == "***configured***"
    assert "gpt_key_val" not in str(safe_disp)
    assert "qwen_key_val" not in str(safe_disp)


# ── Test 3: GroqProvider Qwen3.8-27B Parameter Handling and Tool Calls ─────

@pytest.mark.asyncio
async def test_groq_provider_qwen_reasoning_and_parameters() -> None:
    """Verify Qwen reasoning_format='parsed', max_tokens cap, and no reasoning leak in text."""
    settings = Settings(groq_qwen_api_key="mock_qwen_key")
    provider = GroqProvider(settings, model_id="qwen/qwen3.8-27b")

    mock_client = AsyncMock()
    mock_choice = MagicMock()
    mock_choice.finish_reason = "stop"
    mock_choice.message.content = "def calculate(): return 42"
    mock_choice.message.reasoning = "Thinking deeply about calculating the answer..."
    mock_choice.message.tool_calls = None
    mock_response = MagicMock(choices=[mock_choice], usage=None)
    mock_client.chat.completions.create.return_value = mock_response

    with patch.object(provider, "_get_client_for_model", return_value=mock_client):
        req = InferenceRequest(
            messages=[ConversationMessage(role=MessageRole.USER, content="Compute the answer")],
            max_tokens=30000,  # exceeds 16384 cap
        )
        resp = await provider.complete(req)

        # Check call arguments passed to Groq API
        mock_client.chat.completions.create.assert_called_once()
        kwargs = mock_client.chat.completions.create.call_args.kwargs
        assert kwargs["model"] == "qwen/qwen3.8-27b"
        assert kwargs["reasoning_format"] == "parsed"
        assert kwargs["max_tokens"] == 16384  # Clamped to documented max output limit

        # Verify response normalization
        assert resp.model == "qwen/qwen3.8-27b"
        assert resp.text == "def calculate(): return 42"
        # Reasoning must not pollute the clean response text
        assert "Thinking deeply" not in resp.text
        assert resp.safe_diagnostics.get("reasoning_present") == "true"


@pytest.mark.asyncio
async def test_groq_provider_qwen_native_tool_calling() -> None:
    """Verify that GroqProvider cleanly extracts native tool calls for Qwen."""
    settings = Settings(groq_qwen_api_key="mock_qwen_key")
    provider = GroqProvider(settings, model_id="qwen/qwen3.8-27b")

    mock_client = AsyncMock()
    mock_choice = MagicMock()
    mock_choice.finish_reason = "tool_calls"
    mock_choice.message.content = ""
    mock_choice.message.reasoning = "Selecting create_file tool"

    # Simulate native OpenAI/Groq tool call
    mock_tc = MagicMock()
    mock_tc.id = "call_abc123"
    mock_tc.function.name = "create_file"
    mock_tc.function.arguments = '{"path": "test.py", "content": "print(1)"}'
    mock_choice.message.tool_calls = [mock_tc]

    mock_response = MagicMock(choices=[mock_choice], usage=None)
    mock_client.chat.completions.create.return_value = mock_response

    with patch.object(provider, "_get_client_for_model", return_value=mock_client):
        tool_def = ToolDefinition(
            name="create_file",
            description="Create file",
            parameters={"type": "object", "properties": {"path": {"type": "string"}}},
        )
        req = InferenceRequest(
            messages=[ConversationMessage(role=MessageRole.USER, content="Create test.py")],
            tools=[tool_def],
        )
        resp = await provider.complete(req)

        assert resp.kind == ResponseKind.TOOL_CALLS
        assert len(resp.tool_calls) == 1
        assert resp.tool_calls[0].name == "create_file"
        assert resp.tool_calls[0].arguments == {"path": "test.py", "content": "print(1)"}
        assert resp.tool_calls[0].call_id == "call_abc123"


@pytest.mark.asyncio
async def test_groq_provider_missing_key_raises_auth_error() -> None:
    """Attempting Qwen inference without GROQ_QWEN_API_KEY must raise ProviderAuthError."""
    settings = Settings(groq_api_key="some_key", groq_qwen_api_key=None)
    provider = GroqProvider(settings, model_id="qwen/qwen3.8-27b")

    req = InferenceRequest(
        messages=[ConversationMessage(role=MessageRole.USER, content="Hi")],
    )
    with pytest.raises(ProviderAuthError) as exc_info:
        await provider.complete(req)
    assert "GROQ_QWEN_API_KEY" in str(exc_info.value)


# ── Test 4: Multimodal / Image Handling for Qwen ───────────────────────────

def test_groq_provider_multimodal_message_construction() -> None:
    """Verify that image data URLs are formatted for Qwen up to the 3-image cap."""
    settings = Settings(groq_qwen_api_key="mock_key")
    provider = GroqProvider(settings, model_id="qwen/qwen3.8-27b")

    multimodal_text = (
        "Inspect this screenshot:\n"
        "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==\n"
        "data:image/png;base64,secondimage\n"
        "data:image/png;base64,thirdimage\n"
        "data:image/png;base64,fourthimage_exceeds_limit\n"
        "Please fix the bug."
    )
    req = InferenceRequest(
        messages=[ConversationMessage(role=MessageRole.USER, content=multimodal_text)]
    )

    messages = provider._build_messages(req, model_id="qwen/qwen3.8-27b")
    assert len(messages) == 1
    user_msg = messages[0]
    assert user_msg["role"] == "user"
    assert isinstance(user_msg["content"], list)

    image_parts = [p for p in user_msg["content"] if p.get("type") == "image_url"]
    text_parts = [p for p in user_msg["content"] if p.get("type") == "text"]

    # Maximum 3 images per Groq specification
    assert len(image_parts) == 3
    assert len(text_parts) >= 1
    assert "Inspect this screenshot" in text_parts[0]["text"]


# ── Test 5: ModelGateway Routing, Identity, and Fallback Policy ────────────

@pytest.mark.asyncio
async def test_model_gateway_qwen_request_identity() -> None:
    """Verify that ModelGateway records requested vs actual model identity correctly."""
    settings = Settings(
        groq_qwen_api_key="mock_qwen_key",
        allow_cloud_inference=True,
        allow_cloud_code_context=True,
    )
    gateway = ModelGateway(settings)

    mock_resp = InferenceResponse(
        provider="groq",
        model="qwen/qwen3.8-27b",
        kind=ResponseKind.FINAL,
        text="I am Qwen 3.8",
    )

    with patch.object(gateway._providers[ProviderName.GROQ], "complete", new_callable=AsyncMock) as mock_complete:
        mock_complete.return_value = mock_resp

        req = InferenceRequest(
            messages=[ConversationMessage(role=MessageRole.USER, content="Hello")],
            model="qwen/qwen3.8-27b",
            provider="groq",
        )
        resp = await gateway.complete(req)

        assert resp.requested_model == "qwen/qwen3.8-27b"
        assert resp.model == "qwen/qwen3.8-27b"
        assert resp.fallback_used is False
        assert resp.fallback_reason is None


@pytest.mark.asyncio
async def test_model_gateway_qwen_fallback_to_gemini() -> None:
    """Verify fallback occurs cleanly when Groq Qwen fails, recording fallback reason."""
    settings = Settings(
        groq_qwen_api_key="mock_qwen_key",
        gemini_api_key="mock_gemini_key",
        model_provider_order=[ProviderName.GROQ, ProviderName.GEMINI, ProviderName.OLLAMA],
        allow_cloud_inference=True,
    )
    gateway = ModelGateway(settings)

    # Groq fails with quota limit
    with patch.object(gateway._providers[ProviderName.GROQ], "complete", new_callable=AsyncMock) as mock_groq_fail:
        mock_groq_fail.side_effect = ProviderQuotaError("Groq Qwen 429 rate limit", provider="groq")

        # Gemini succeeds
        gemini_resp = InferenceResponse(
            provider="gemini",
            model="gemini-3.8-flash",
            kind=ResponseKind.FINAL,
            text="I am Gemini fallback",
        )
        with patch.object(gateway._providers[ProviderName.GEMINI], "complete", new_callable=AsyncMock) as mock_gemini_succ:
            mock_gemini_succ.return_value = gemini_resp

            req = InferenceRequest(
                messages=[ConversationMessage(role=MessageRole.USER, content="Hello")],
                model="qwen/qwen3.8-27b",
                provider="groq",
            )
            resp = await gateway.complete(req)

            # Verification of immutable identity
            assert resp.requested_model == "qwen/qwen3.8-27b"
            assert resp.requested_provider == "groq"
            assert resp.model == "gemini-3.8-flash"
            assert resp.provider == "gemini"
            assert resp.fallback_used is True
            assert "Failover from groq" in str(resp.fallback_reason)


# ── Test 6: UI Endpoints and Four-Model Selection Matrix ───────────────────

def test_ui_api_models_four_options_order(tmp_path: Path) -> None:
    """Verify GET /api/models returns all 4 models in exact required order."""
    settings = Settings(
        groq_api_key="mock_groq",
        groq_qwen_api_key=None,  # Preview not yet set
        gemini_api_key="mock_gemini",
        allow_cloud_inference=True,
    )
    app = create_ui_app(workspace_root=str(tmp_path), settings=settings)
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    res = client.get("/api/models")
    assert res.status_code == 200
    data = res.json()

    models = data["models"]
    assert len(models) == 4

    # 1: Groq GPT-OSS 120B
    assert models[0]["name"] == "Groq GPT-OSS 120B"
    assert models[0]["model"] == "openai/gpt-oss-120b"
    assert models[0]["configured"] is True

    # 2: Groq Qwen3.8-Coder 27B
    assert models[1]["name"] == "Groq Qwen3.8-Coder 27B"
    assert models[1]["model"] == "qwen/qwen3.8-27b"
    assert models[1]["configured"] is False  # Key is None
    assert models[1]["preview"] is True
    assert "Requires GROQ_QWEN_API_KEY" in models[1]["status"]

    # 3: Gemini 3.8 Flash
    assert models[2]["name"] == "Gemini 3.8 Flash"
    assert models[2]["configured"] is True

    # 4: Ollama Qwen2.5-Coder 7B
    assert models[3]["name"] == "Ollama Qwen2.5-Coder 7B"
    assert models[3]["model"] == "qwen2.5-coder:7b"


def test_ui_api_models_select_qwen(tmp_path: Path) -> None:
    """Verify POST /api/models/select accepts Qwen selection."""
    settings = Settings(allow_cloud_inference=True)
    app = create_ui_app(workspace_root=str(tmp_path), settings=settings)
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    res = client.post(
        "/api/models/select",
        json={
            "provider": "groq",
            "model_id": "qwen/qwen3.8-27b",
            "model_key": "groq_qwen_3_8_27b",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "selected"
    assert body["preferred_provider"] == "groq"
    assert body["preferred_model"] == "qwen/qwen3.8-27b"
    assert body["preferred_model_key"] == "groq_qwen_3_8_27b"


def test_ui_api_task_dispatch_preserves_qwen_identity(tmp_path: Path) -> None:
    """Verify /api/task captures requested and actual model metadata in response and session."""
    settings = Settings(
        groq_qwen_api_key="mock_qwen_key",
        allow_cloud_inference=True,
        allow_cloud_code_context=True,
    )
    app = create_ui_app(workspace_root=str(tmp_path), settings=settings)
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    mock_state = RunState(
        task="Create a hello world program",
        workspace_root=str(tmp_path),
        phase=RunPhase.COMPLETED,
        final_report="Created hello.py",
        requested_provider="groq",
        requested_model="qwen/qwen3.8-27b",
        active_provider="groq",
        active_model="qwen/qwen3.8-27b",
    )

    with patch("torq_code.ui.app.AgentController.execute_task", new_callable=AsyncMock) as mock_exec:
        mock_exec.return_value = mock_state

        res = client.post(
            "/api/task",
            json={
                "session_id": "session-test-qwen",
                "task": "Create hello world",
                "mode": "agent",
                "preferred_provider": "groq",
                "preferred_model": "qwen/qwen3.8-27b",
                "preferred_model_key": "groq_qwen_3_8_27b",
            },
        )
        assert res.status_code == 200
        data = res.json()

        assert data["requested_model"] == "qwen/qwen3.8-27b"
        assert data["active_model"] == "qwen/qwen3.8-27b"
        assert data["requested_provider"] == "groq"
        assert data["active_provider"] == "groq"
        assert data["fallback_used"] is False

        # Session history persistence check
        sess_res = client.get("/api/sessions/session-test-qwen")
        assert sess_res.status_code == 200
        sess_data = sess_res.json()
        assert len(sess_data["history"]) == 1
        agent_card = sess_data["history"][0]["agent"]
        assert agent_card["requested_model"] == "qwen/qwen3.8-27b"
        assert agent_card["active_model"] == "qwen/qwen3.8-27b"


# ── Test 7: Concurrency & Isolation across Four Models ─────────────────────

@pytest.mark.asyncio
async def test_concurrency_no_model_crossover(tmp_path: Path) -> None:
    """Verify concurrent requests requesting different models maintain strict isolation."""
    settings = Settings(
        groq_api_key="mock_gpt",
        groq_qwen_api_key="mock_qwen",
        gemini_api_key="mock_gemini",
        allow_cloud_inference=True,
    )
    app = create_ui_app(workspace_root=str(tmp_path), settings=settings)
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    models_to_test = [
        ("groq", "openai/gpt-oss-120b", "groq_gpt_oss_120b"),
        ("groq", "qwen/qwen3.8-27b", "groq_qwen_3_8_27b"),
        ("gemini", "gemini-3.8-flash", "gemini_3_8_flash"),
        ("ollama", "qwen2.5-coder:7b", "ollama_qwen2_5_coder_7b"),
    ]

    async def run_single(idx: int, prov: str, model_id: str, key: str):
        mock_state = RunState(
            run_id=f"run-conc-{idx}",
            task=f"Task {idx}",
            workspace_root=str(tmp_path),
            phase=RunPhase.COMPLETED,
            requested_provider=prov,
            requested_model=model_id,
            active_provider=prov,
            active_model=model_id,
        )
        with patch("torq_code.ui.app.AgentController.execute_task", new_callable=AsyncMock) as mock_exec:
            mock_exec.return_value = mock_state
            res = client.post(
                "/api/task",
                json={
                    "session_id": f"sess-conc-{idx}",
                    "task": f"Task {idx}",
                    "mode": "agent",
                    "preferred_provider": prov,
                    "preferred_model": model_id,
                    "preferred_model_key": key,
                },
            )
            assert res.status_code == 200
            data = res.json()
            assert data["requested_model"] == model_id
            assert data["active_model"] == model_id
            assert data["requested_provider"] == prov

    # Run all 4 requests concurrently
    tasks = [
        run_single(i, prov, mid, key)
        for i, (prov, mid, key) in enumerate(models_to_test)
    ]
    await asyncio.gather(*tasks)


# ── Test 8: End-to-End Agent Tool Execution with Qwen ──────────────────────

@pytest.mark.asyncio
async def test_agent_tool_execution_with_qwen(tmp_path: Path) -> None:
    """Verify complete AgentController loop executing native tools with Qwen."""
    from torq_code.agent.controller import AgentController
    from torq_code.tools.registry import create_default_registry

    settings = Settings(
        groq_qwen_api_key="mock_qwen_key",
        allow_cloud_inference=True,
        allow_cloud_code_context=True,
    )
    gateway = ModelGateway(settings)
    registry = create_default_registry()
    controller = AgentController(
        settings=settings,
        gateway=gateway,
        registry=registry,
        approval_callback=lambda op, details: True,
    )

    # Step 1: Qwen requests tool call 'create_file'
    tc_response = InferenceResponse(
        provider="groq",
        model="qwen/qwen3.8-27b",
        kind=ResponseKind.TOOL_CALLS,
        tool_calls=[
            ToolCallRequest(
                call_id="call_create_1",
                name="create_file",
                arguments={"path": "calc.py", "content": "def add(a, b): return a + b\n"},
            )
        ],
    )
    # Step 2: Qwen concludes with final summary
    final_response = InferenceResponse(
        provider="groq",
        model="qwen/qwen3.8-27b",
        kind=ResponseKind.FINAL,
        text="Successfully implemented calculator in calc.py.",
    )

    with patch.object(gateway._providers[ProviderName.GROQ], "complete", new_callable=AsyncMock) as mock_complete:
        mock_complete.side_effect = [tc_response, final_response]

        state = await controller.execute_task(
            task="Create calculator module",
            workspace_root=str(tmp_path),
            requested_provider="groq",
            requested_model="qwen/qwen3.8-27b",
        )

        assert state.phase == RunPhase.COMPLETED
        assert state.requested_model == "qwen/qwen3.8-27b"
        assert state.active_model == "qwen/qwen3.8-27b"
        assert len(state.changed_files) == 1
        assert state.changed_files[0].path == "calc.py"
        assert state.final_report == "Successfully implemented calculator in calc.py."
