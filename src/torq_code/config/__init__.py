"""TORQ CODE configuration — typed settings with Pydantic."""

from __future__ import annotations

import enum
from pathlib import Path
from typing import Optional

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ThinkingLevel(str, enum.Enum):
    """Supported Gemini thinking levels."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class ProviderName(str, enum.Enum):
    """Runtime inference providers."""

    GEMINI = "gemini"
    GROQ = "groq"
    OLLAMA = "ollama"


# Project Root and Canonical .env Resolution
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
_PROJECT_ENV = _PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    """TORQ CODE runtime settings.

    Loaded from environment variables and project-root .env file.
    Secrets are never logged or exposed through CLI output.
    """

    model_config = SettingsConfigDict(
        env_file=(_PROJECT_ENV, ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Gemini Provider ────────────────────────────────────────────
    gemini_api_key: Optional[str] = Field(default=None, repr=False)
    gemini_model: str = "gemini-3.8-flash"
    gemini_fallback_model: str = "gemini-3.1-flash-lite"
    gemini_thinking_level: ThinkingLevel = ThinkingLevel.MEDIUM

    # ── Groq Provider ──────────────────────────────────────────────
    groq_api_key: Optional[str] = Field(default=None, repr=False)
    groq_model: str = "openai/gpt-oss-120b"
    groq_fallback_model: str = "openai/gpt-oss-20b"
    groq_qwen_api_key: Optional[str] = Field(default=None, repr=False)
    groq_qwen_model: str = "qwen/qwen3.8-27b"
    enable_live_groq_qwen_tests: bool = Field(default=False)

    # ── Ollama Provider ────────────────────────────────────────────
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5-coder:7b"
    ollama_num_ctx: int = Field(default=16384, ge=4096, le=65536)

    # ── Provider Routing ───────────────────────────────────────────
    model_provider_order: list[ProviderName] | str = Field(
        default=[ProviderName.GROQ, ProviderName.GEMINI, ProviderName.OLLAMA]
    )
    allow_paid_providers: bool = False
    allow_cloud_inference: bool = False
    allow_cloud_code_context: bool = False

    # ── Agent Limits & Provider Timeouts ───────────────────────────
    max_agent_iterations: int = Field(default=30, ge=1, le=100)
    max_repair_attempts: int = Field(default=2, ge=0, le=20)
    model_request_timeout_seconds: int = Field(default=180, ge=5, le=1800)
    groq_request_timeout_seconds: int = Field(default=180, ge=5, le=1800)
    gemini_request_timeout_seconds: int = Field(default=180, ge=5, le=1800)
    ollama_request_timeout_seconds: int = Field(default=300, ge=5, le=1800)
    tool_timeout_seconds: int = Field(default=60, ge=5, le=300)

    # ── Tool Result Limits ─────────────────────────────────────────
    max_tool_result_bytes: int = Field(default=51200, ge=1024)  # 50 KB default
    max_file_read_bytes: int = Field(default=102400, ge=1024)   # 100 KB default

    @field_validator("model_provider_order", mode="before")
    @classmethod
    def parse_provider_order(cls, v: object) -> list[ProviderName]:
        """Accept comma-separated string or list."""
        if isinstance(v, str):
            return [ProviderName(name.strip().lower()) for name in v.split(",") if name.strip()]
        if isinstance(v, list):
            return [ProviderName(name) if isinstance(name, str) else name for name in v]
        return v  # type: ignore[return-value]

    @model_validator(mode="after")
    def validate_safety_invariants(self) -> "Settings":
        """Enforce safety invariants that must never be violated."""
        if self.allow_paid_providers:
            import warnings

            warnings.warn(
                "ALLOW_PAID_PROVIDERS=true detected. TORQ CODE is designed for "
                "free-tier providers only. Paid billing will NOT be triggered, "
                "but this setting may affect provider selection warnings.",
                UserWarning,
                stacklevel=2,
            )
        return self

    def resolve_groq_credential(self, model_id: str) -> Optional[str]:
        """Resolve the specific Groq API credential mapped to model_id.

        Credential mapping:
        - openai/gpt-oss-120b -> GROQ_API_KEY
        - qwen/qwen3.8-27b -> GROQ_QWEN_API_KEY
        """
        if "qwen" in model_id.lower():
            return self.groq_qwen_api_key
        return self.groq_api_key

    def is_provider_configured(self, provider: ProviderName) -> bool:
        """Check whether a provider has the minimum required configuration."""
        if provider == ProviderName.GEMINI:
            return bool(self.gemini_api_key)
        if provider == ProviderName.GROQ:
            return bool(self.groq_api_key) or bool(self.groq_qwen_api_key)
        if provider == ProviderName.OLLAMA:
            # Ollama only requires the base URL — no API key needed
            return bool(self.ollama_base_url)
        return False

    def is_model_configured(self, model_id_or_key: str) -> bool:
        """Check whether a specific model has its required credential/endpoint configured."""
        m_lower = model_id_or_key.lower()
        if "qwen3.8" in m_lower or "qwen/qwen3.8" in m_lower or "groq_qwen" in m_lower:
            return bool(self.groq_qwen_api_key)
        if "gpt-oss" in m_lower or "groq_gpt" in m_lower or "openai/gpt" in m_lower:
            return bool(self.groq_api_key)
        if "gemini" in m_lower:
            return bool(self.gemini_api_key)
        if "ollama" in m_lower or "qwen2.5" in m_lower:
            return bool(self.ollama_base_url)
        return False

    def get_configured_providers(self) -> list[ProviderName]:
        """Return providers in order, filtered to those with valid configuration."""
        order = self.model_provider_order if isinstance(self.model_provider_order, list) else [self.model_provider_order]
        return [p for p in order if self.is_provider_configured(p)]

    def get_provider_timeout(self, provider: ProviderName | str) -> float:
        """Return configured HTTP/request timeout in seconds for the given provider."""
        name = provider.value if isinstance(provider, ProviderName) else str(provider).strip().lower()
        if name == ProviderName.GROQ.value:
            return float(self.groq_request_timeout_seconds)
        if name == ProviderName.GEMINI.value:
            return float(self.gemini_request_timeout_seconds)
        if name == ProviderName.OLLAMA.value:
            return float(self.ollama_request_timeout_seconds)
        return float(self.model_request_timeout_seconds)

    def get_safe_display(self) -> dict[str, object]:
        """Return settings safe for display — secrets are masked."""
        data: dict[str, object] = {}
        for field_name, field_info in self.__class__.model_fields.items():
            value = getattr(self, field_name)
            # Mask secret fields
            if field_info.repr is False and value:
                data[field_name] = "***configured***"
            elif field_info.repr is False:
                data[field_name] = "not set"
            elif isinstance(value, list):
                data[field_name] = [v.value if isinstance(v, enum.Enum) else str(v) for v in value]
            elif isinstance(value, enum.Enum):
                data[field_name] = value.value
            else:
                data[field_name] = value
        return data
