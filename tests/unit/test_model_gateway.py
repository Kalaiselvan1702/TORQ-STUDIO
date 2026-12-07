"""Unit and failover tests for the ModelGateway."""

from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from torq_code.config import ProviderName, Settings
from torq_code.errors import (
    CloudConsentError,
    ProviderAuthError,
    ProviderQuotaError,
    ProviderUnavailableError,
)
from torq_code.gateway import (
    ConversationMessage,
    InferenceRequest,
    InferenceResponse,
    MessageRole,
    ResponseKind,
)
from torq_code.gateway.model_gateway import ModelGateway


@pytest.fixture
def base_request():
    return InferenceRequest(
        messages=[ConversationMessage(role=MessageRole.USER, content="Hello")],
    )


@pytest.mark.asyncio
async def test_gateway_skips_unconfigured_providers(base_request):
    """When Gemini and Groq have no keys, gateway should skip them and use Ollama."""
    settings = Settings(
        gemini_api_key=None,
        groq_api_key=None,
        allow_cloud_inference=True,
    )
    gateway = ModelGateway(settings)

    # Mock Ollama provider
    mock_resp = InferenceResponse(
        provider="ollama",
        model="qwen2.5-coder:7b",
        kind=ResponseKind.FINAL,
        text="Offline response",
    )
    gateway._providers[ProviderName.OLLAMA].complete = AsyncMock(return_value=mock_resp)

    resp = await gateway.complete(base_request)
    assert resp.provider == "ollama"
    assert gateway.active_provider == ProviderName.OLLAMA


@pytest.mark.asyncio
async def test_gateway_cloud_consent_denial_skips_to_offline(base_request):
    """When cloud consent is False, cloud providers are skipped even if keys are set."""
    settings = Settings(
        gemini_api_key="test-key",
        allow_cloud_inference=False,  # Denied
    )
    gateway = ModelGateway(settings)

    mock_resp = InferenceResponse(
        provider="ollama",
        model="qwen2.5-coder:7b",
        kind=ResponseKind.FINAL,
        text="Offline fallback",
    )
    gateway._providers[ProviderName.OLLAMA].complete = AsyncMock(return_value=mock_resp)

    resp = await gateway.complete(base_request)
    assert resp.provider == "ollama"


@pytest.mark.asyncio
async def test_gateway_failover_gemini_to_groq(base_request):
    """When Gemini-first cascade returns 429 quota exhausted, gateway fails over to Groq."""
    settings = Settings(
        _env_file=None,
        gemini_api_key="gem-key",
        groq_api_key="groq-key",
        allow_cloud_inference=True,
        model_provider_order=[ProviderName.GEMINI, ProviderName.GROQ, ProviderName.OLLAMA],
    )
    gateway = ModelGateway(settings)

    # Gemini raises QuotaError
    gateway._providers[ProviderName.GEMINI].complete = AsyncMock(
        side_effect=ProviderQuotaError("Quota exceeded", provider="gemini")
    )

    # Groq succeeds
    mock_groq_resp = InferenceResponse(
        provider="groq",
        model="openai/gpt-oss-120b",
        kind=ResponseKind.FINAL,
        text="Groq response",
    )
    gateway._providers[ProviderName.GROQ].complete = AsyncMock(return_value=mock_groq_resp)

    resp = await gateway.complete(base_request)
    assert resp.provider == "groq"
    assert gateway.active_provider == ProviderName.GROQ
    assert len(gateway.switch_events) == 1
    assert gateway.switch_events[0]["to"] == "groq"


@pytest.mark.asyncio
async def test_gateway_default_groq_to_gemini_failover(base_request):
    """With default Groq-first cascade, Groq quota exhaustion fails over to Gemini cleanly."""
    settings = Settings(
        _env_file=None,
        groq_api_key="groq-key",
        gemini_api_key="gem-key",
        allow_cloud_inference=True,
    )
    gateway = ModelGateway(settings)
    gateway._providers[ProviderName.GROQ].complete = AsyncMock(
        side_effect=ProviderQuotaError("Daily TPD exhausted", provider="groq")
    )
    gateway._providers[ProviderName.GEMINI].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="gemini",
            model="gemini-3.8-flash",
            kind=ResponseKind.FINAL,
            text="Gemini fallback response",
        )
    )
    resp = await gateway.complete(base_request)
    assert resp.provider == "gemini"
    assert resp.fallback_used is True
    assert resp.requested_provider == "groq"
    assert gateway.active_provider == ProviderName.GEMINI
    assert len(gateway.switch_events) == 1
    assert gateway.switch_events[0]["from"] == "groq"
    assert gateway.switch_events[0]["to"] == "gemini"


@pytest.mark.asyncio
async def test_gateway_stickiness_after_failover(base_request):
    """After failover to Groq, subsequent requests stick to Groq first."""
    settings = Settings(
        _env_file=None,
        gemini_api_key="gem-key",
        groq_api_key="groq-key",
        allow_cloud_inference=True,
        model_provider_order=[ProviderName.GEMINI, ProviderName.GROQ, ProviderName.OLLAMA],
    )
    gateway = ModelGateway(settings)

    gateway._providers[ProviderName.GEMINI].complete = AsyncMock(
        side_effect=ProviderQuotaError("Quota exceeded", provider="gemini")
    )
    gateway._providers[ProviderName.GROQ].complete = AsyncMock(return_value=InferenceResponse(
        provider="groq",
        model="openai/gpt-oss-120b",
        kind=ResponseKind.FINAL,
        text="Groq 1",
    ))

    # First call: fails over to Groq
    await gateway.complete(base_request)
    assert gateway.active_provider == ProviderName.GROQ

    # Second call: Groq should be tried first without calling Gemini
    gateway._providers[ProviderName.GEMINI].complete.reset_mock()
    await gateway.complete(base_request)
    assert gateway._providers[ProviderName.GEMINI].complete.call_count == 0


@pytest.mark.asyncio
async def test_gateway_all_providers_exhausted(base_request):
    """When all providers fail, gateway raises ProviderUnavailableError."""
    settings = Settings(
        gemini_api_key="gem-key",
        groq_api_key="groq-key",
        allow_cloud_inference=True,
    )
    gateway = ModelGateway(settings)

    gateway._providers[ProviderName.GEMINI].complete = AsyncMock(
        side_effect=ProviderUnavailableError("Gemini down", provider="gemini")
    )
    gateway._providers[ProviderName.GROQ].complete = AsyncMock(
        side_effect=ProviderUnavailableError("Groq down", provider="groq")
    )
    gateway._providers[ProviderName.OLLAMA].complete = AsyncMock(
        side_effect=ProviderUnavailableError("Ollama down", provider="ollama")
    )

    with pytest.raises(ProviderUnavailableError) as exc_info:
        await gateway.complete(base_request)
    assert "All providers exhausted" in str(exc_info.value)
