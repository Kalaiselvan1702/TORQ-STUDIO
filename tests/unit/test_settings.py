"""Unit tests for TORQ CODE settings and configuration."""

import os
import pytest
from unittest.mock import patch

from torq_code.config import Settings, ProviderName, ThinkingLevel


class TestSettingsDefaults:
    """Test default settings values."""

    def test_default_provider_order(self):
        settings = Settings(_env_file=None)
        assert settings.model_provider_order == [
            ProviderName.GROQ, ProviderName.GEMINI, ProviderName.OLLAMA
        ]

    def test_default_gemini_model(self):
        settings = Settings(_env_file=None)
        assert settings.gemini_model == "gemini-3.8-flash"

    def test_default_thinking_level(self):
        settings = Settings(_env_file=None)
        assert settings.gemini_thinking_level == ThinkingLevel.MEDIUM

    def test_default_groq_model(self):
        settings = Settings(_env_file=None)
        assert settings.groq_model == "openai/gpt-oss-120b"

    def test_default_ollama_model(self):
        settings = Settings(_env_file=None)
        assert settings.ollama_model == "qwen2.5-coder:7b"

    def test_default_ollama_url(self):
        settings = Settings(_env_file=None)
        assert settings.ollama_base_url == "http://localhost:11434"

    def test_default_iteration_limits(self):
        settings = Settings(_env_file=None)
        assert settings.max_agent_iterations == 10
        assert settings.max_repair_attempts == 3

    def test_cloud_defaults_disabled(self):
        settings = Settings(_env_file=None)
        assert settings.allow_cloud_inference is False
        assert settings.allow_cloud_code_context is False
        assert settings.allow_paid_providers is False

    def test_secrets_not_in_repr(self):
        """API keys must not appear in string representation."""
        with patch.dict(os.environ, {"GEMINI_API_KEY": "sk-secret123"}):
            settings = Settings()
            repr_str = repr(settings)
            assert "sk-secret123" not in repr_str

    def test_secrets_masked_in_safe_display(self):
        """API keys must be masked in safe display."""
        with patch.dict(os.environ, {"GEMINI_API_KEY": "sk-secret123"}):
            settings = Settings()
            display = settings.get_safe_display()
            assert display["gemini_api_key"] == "***configured***"
            assert "sk-secret123" not in str(display)

    def test_unconfigured_key_display(self):
        settings = Settings(_env_file=None, gemini_api_key=None, groq_api_key=None)
        display = settings.get_safe_display()
        assert display["gemini_api_key"] == "not set"


class TestProviderConfiguration:
    """Test provider configuration detection."""

    def test_gemini_unconfigured_by_default(self):
        settings = Settings(_env_file=None, gemini_api_key=None, groq_api_key=None)
        assert not settings.is_provider_configured(ProviderName.GEMINI)

    def test_groq_unconfigured_by_default(self):
        settings = Settings(_env_file=None, gemini_api_key=None, groq_api_key=None)
        assert not settings.is_provider_configured(ProviderName.GROQ)

    def test_ollama_configured_by_default(self):
        """Ollama is configured by default (needs only base URL)."""
        settings = Settings(_env_file=None, gemini_api_key=None, groq_api_key=None)
        assert settings.is_provider_configured(ProviderName.OLLAMA)

    def test_gemini_configured_with_key(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            settings = Settings(_env_file=None)
            assert settings.is_provider_configured(ProviderName.GEMINI)

    def test_configured_providers_filters_correctly(self):
        """Only configured providers appear in the filtered list."""
        settings = Settings(_env_file=None, gemini_api_key=None, groq_api_key=None)
        configured = settings.get_configured_providers()
        # By default only Ollama is configured
        assert ProviderName.OLLAMA in configured
        assert ProviderName.GEMINI not in configured
        assert ProviderName.GROQ not in configured


class TestProviderOrderParsing:
    """Test the provider order field validator."""

    def test_parse_comma_separated_string(self):
        with patch.dict(os.environ, {"MODEL_PROVIDER_ORDER": "ollama,gemini"}):
            settings = Settings()
            assert settings.model_provider_order == [ProviderName.OLLAMA, ProviderName.GEMINI]

    def test_parse_with_spaces(self):
        with patch.dict(os.environ, {"MODEL_PROVIDER_ORDER": "gemini, groq, ollama"}):
            settings = Settings()
            assert len(settings.model_provider_order) == 3


class TestSettingsValidation:
    """Test settings validation."""

    def test_iteration_limits_bounded(self):
        with patch.dict(os.environ, {"MAX_AGENT_ITERATIONS": "0"}):
            with pytest.raises(Exception):
                Settings()

    def test_timeout_minimum(self):
        with patch.dict(os.environ, {"MODEL_REQUEST_TIMEOUT_SECONDS": "1"}):
            with pytest.raises(Exception):
                Settings()
