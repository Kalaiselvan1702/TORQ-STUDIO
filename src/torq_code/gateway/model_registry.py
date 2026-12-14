"""Centralized typed model registry for TORQ CODE.

Single source of truth for supported inference models, credentials,
capabilities, context limits, and frontend display order.
"""

from __future__ import annotations

from typing import Any, Optional
from pydantic import BaseModel, Field

from torq_code.config import Settings


class ModelSpec(BaseModel):
    """Specification and runtime capabilities for an integrated inference model."""

    key: str
    display_name: str
    provider: str  # "groq" | "gemini" | "ollama"
    model_id: str
    credential_env_var: Optional[str] = None
    endpoint: str
    context_capacity: int
    max_output_tokens: int
    modalities: list[str] = Field(default_factory=lambda: ["text"])
    supports_tools: bool = True
    supports_reasoning: bool = True
    supports_streaming: bool = True
    is_preview: bool = False
    order: int  # 1-based display order
    description: str = ""

    def is_configured(self, settings: Settings) -> bool:
        """Check whether minimum required credentials or local runtime are present."""
        if self.credential_env_var:
            val = getattr(settings, self.credential_env_var.lower(), None)
            return bool(val)
        if self.provider == "ollama":
            return bool(settings.ollama_base_url)
        return False

    def get_availability_status(
        self,
        settings: Settings,
        ollama_reachable: bool = False,
        installed_ollama_models: list[str] | None = None,
        provider_status: Optional[str] = None,
    ) -> str:
        """Return truthful human-readable readiness status without assuming configured == verified."""
        if not self.is_configured(settings):
            if self.credential_env_var:
                return f"Requires {self.credential_env_var}"
            return "Not Configured"

        if self.provider == "ollama":
            if not ollama_reachable:
                return "Offline"
            installed = installed_ollama_models or []
            target = self.model_id.lower()
            if any(target in m.lower() or m.lower() in target for m in installed):
                return "Reachable"
            return "Model Unavailable"

        if not getattr(settings, "allow_cloud_inference", True):
            return "Cloud Disabled"

        status_map = {
            "reachable": "Reachable",
            "healthy": "Reachable",
            "rate_limited": "Rate Limited",
            "quota_exhausted": "Quota Exhausted",
            "invalid_credentials": "Invalid Credentials",
            "model_unavailable": "Model Unavailable",
            "temporarily_unavailable": "Temporarily Unavailable",
            "unavailable": "Temporarily Unavailable",
            "degraded": "Temporarily Unavailable",
            "configured": "Configured",
        }
        if provider_status:
            return status_map.get(str(provider_status).lower(), "Configured")
        return "Configured"

    def get_ui_status_label(
        self,
        settings: Settings,
        ollama_reachable: bool = False,
        installed_ollama_models: list[str] | None = None,
        provider_status: Optional[str] = None,
    ) -> str:
        """Return sanitized UI-only status badge with zero internal env-var names."""
        if not self.is_configured(settings):
            return "Not Configured"
        return self.get_availability_status(
            settings,
            ollama_reachable=ollama_reachable,
            installed_ollama_models=installed_ollama_models,
            provider_status=provider_status,
        )

    def to_safe_dict(
        self,
        settings: Settings,
        ollama_reachable: bool = False,
        installed_ollama_models: list[str] | None = None,
        provider_status: Optional[str] = None,
    ) -> dict[str, Any]:
        """Return safe dictionary for UI presentation and API serialization (no secrets)."""
        configured = self.is_configured(settings)
        status = self.get_availability_status(
            settings,
            ollama_reachable=ollama_reachable,
            installed_ollama_models=installed_ollama_models,
            provider_status=provider_status,
        )
        ui_status = self.get_ui_status_label(
            settings,
            ollama_reachable=ollama_reachable,
            installed_ollama_models=installed_ollama_models,
            provider_status=provider_status,
        )
        return {
            "key": self.key,
            "id": self.key,  # backward compatibility with earlier UI dropdown
            "provider": self.provider,
            "name": self.display_name,
            "model": self.model_id,
            "configured": configured,
            "status": status,
            "status_label": ui_status,
            "cloud": self.provider in ("gemini", "groq"),
            "preview": self.is_preview,
            "order": self.order,
            "context_capacity": self.context_capacity,
            "max_output_tokens": self.max_output_tokens,
            "modalities": self.modalities,
            "supports_tools": self.supports_tools,
            "supports_reasoning": self.supports_reasoning,
            "supports_streaming": self.supports_streaming,
            "description": "",
            "credential_reference": self.credential_env_var,
        }


# ── Canonical Source of Truth Models (Mandatory Order: 1 to 4) ─────────────

CANONICAL_MODELS: list[ModelSpec] = [
    # 1. Groq GPT-OSS 120B
    ModelSpec(
        key="groq_gpt_oss_120b",
        display_name="Groq GPT-OSS 120B",
        provider="groq",
        model_id="openai/gpt-oss-120b",
        credential_env_var="GROQ_API_KEY",
        endpoint="https://api.groq.com/openai/v1",
        context_capacity=131072,
        max_output_tokens=16384,
        modalities=["text"],
        supports_tools=True,
        supports_reasoning=True,
        supports_streaming=True,
        is_preview=False,
        order=1,
        description="",
    ),
    # 2. Groq Qwen3.8-Coder 27B
    ModelSpec(
        key="groq_qwen_3_8_27b",
        display_name="Groq Qwen3.8-Coder 27B",
        provider="groq",
        model_id="qwen/qwen3.8-27b",
        credential_env_var="GROQ_QWEN_API_KEY",
        endpoint="https://api.groq.com/openai/v1",
        context_capacity=131072,
        max_output_tokens=16384,
        modalities=["text", "image"],
        supports_tools=True,
        supports_reasoning=True,
        supports_streaming=True,
        is_preview=True,
        order=2,
        description="",
    ),
    # 3. Gemini 3.8 Flash
    ModelSpec(
        key="gemini_3_8_flash",
        display_name="Gemini 3.8 Flash",
        provider="gemini",
        model_id="gemini-3.8-flash",
        credential_env_var="GEMINI_API_KEY",
        endpoint="https://generativelanguage.googleapis.com",
        context_capacity=1048576,
        max_output_tokens=8192,
        modalities=["text", "image"],
        supports_tools=True,
        supports_reasoning=True,
        supports_streaming=True,
        is_preview=False,
        order=3,
        description="",
    ),
    # 4. Ollama Qwen2.5-Coder 7B
    ModelSpec(
        key="ollama_qwen2_5_coder_7b",
        display_name="Ollama Qwen2.5-Coder 7B",
        provider="ollama",
        model_id="qwen2.5-coder:7b",
        credential_env_var=None,
        endpoint="http://localhost:11434",
        context_capacity=32768,
        max_output_tokens=8192,
        modalities=["text"],
        supports_tools=True,
        supports_reasoning=False,
        supports_streaming=False,
        is_preview=False,
        order=4,
        description="",
    ),
]

# Resolvable intra-provider alternate models for automatic failover without changing
# the mandatory 4-model UI selector list returned by get_all_models().
FALLBACK_MODELS: list[ModelSpec] = [
    ModelSpec(
        key="groq_gpt_oss_20b",
        display_name="Groq GPT-OSS 20B",
        provider="groq",
        model_id="openai/gpt-oss-20b",
        credential_env_var="GROQ_API_KEY",
        endpoint="https://api.groq.com/openai/v1",
        context_capacity=131072,
        max_output_tokens=16384,
        modalities=["text"],
        supports_tools=True,
        supports_reasoning=True,
        supports_streaming=True,
        is_preview=False,
        order=11,
        description="",
    ),
    ModelSpec(
        key="gemini_3_1_flash_lite",
        display_name="Gemini 3.1 Flash-Lite",
        provider="gemini",
        model_id="gemini-3.1-flash-lite",
        credential_env_var="GEMINI_API_KEY",
        endpoint="https://generativelanguage.googleapis.com",
        context_capacity=1048576,
        max_output_tokens=8192,
        modalities=["text", "image"],
        supports_tools=True,
        supports_reasoning=True,
        supports_streaming=True,
        is_preview=False,
        order=12,
        description="",
    ),
]


class ModelRegistry:
    """Central registry lookup and resolver for all integrated models."""

    @staticmethod
    def get_all_models(settings: Optional[Settings] = None) -> list[ModelSpec]:
        """Return fresh ModelSpec copies in exact mandatory display order without mutating globals."""
        models = [m.model_copy() for m in CANONICAL_MODELS]
        # Dynamically sync configured Gemini or Ollama model IDs if settings provided
        if settings:
            for m in models:
                if m.key == "gemini_3_8_flash" and settings.gemini_model:
                    m.model_id = settings.gemini_model
                elif m.key == "ollama_qwen2_5_coder_7b" and settings.ollama_model:
                    m.model_id = settings.ollama_model
        return sorted(models, key=lambda m: m.order)

    @classmethod
    def get_model_by_key(cls, key: str) -> Optional[ModelSpec]:
        """Find model by internal key."""
        for m in (*CANONICAL_MODELS, *FALLBACK_MODELS):
            if m.key == key:
                return m
        return None

    @classmethod
    def get_model_by_id(cls, model_id: str) -> Optional[ModelSpec]:
        """Find model by exact API model ID."""
        for m in (*CANONICAL_MODELS, *FALLBACK_MODELS):
            if m.model_id == model_id:
                return m
        return None

    @classmethod
    def resolve_model(cls, identifier: Optional[str]) -> Optional[ModelSpec]:
        """Flexible resolver matching key, model ID, or fuzzy display name."""
        if not identifier:
            return None
        cleaned = identifier.strip().lower()

        # 1. Exact key match
        for m in (*CANONICAL_MODELS, *FALLBACK_MODELS):
            if m.key.lower() == cleaned:
                return m

        # 2. Exact model ID match
        for m in (*CANONICAL_MODELS, *FALLBACK_MODELS):
            if m.model_id.lower() == cleaned:
                return m

        # 3. Fuzzy identifier matching
        if "qwen3.8" in cleaned or "qwen 3.8" in cleaned or "qwen/qwen3.8" in cleaned:
            return cls.get_model_by_key("groq_qwen_3_8_27b")
        if "gpt-oss-20b" in cleaned or "gpt_oss_20b" in cleaned or "20b" in cleaned:
            return cls.get_model_by_key("groq_gpt_oss_20b")
        if "gpt-oss" in cleaned or "gpt_oss" in cleaned or "120b" in cleaned:
            return cls.get_model_by_key("groq_gpt_oss_120b")
        if "3.1-flash-lite" in cleaned or "flash-lite" in cleaned or "flash_lite" in cleaned:
            return cls.get_model_by_key("gemini_3_1_flash_lite")
        if "gemini" in cleaned or "flash" in cleaned:
            return cls.get_model_by_key("gemini_3_8_flash")
        if "coder" in cleaned or "ollama" in cleaned or "qwen2.5" in cleaned:
            return cls.get_model_by_key("ollama_qwen2_5_coder_7b")

        return None

    @staticmethod
    async def discover_groq_models(
        settings: Any | None = None,
        *,
        timeout_seconds: float = 10.0,
    ) -> dict[str, Any]:
        """Query Groq ``/openai/v1/models`` to verify live model availability without exposing keys."""
        import httpx

        from torq_code.config import Settings

        cfg = settings or Settings()
        keys: list[str] = []
        raw_main = getattr(cfg, "groq_api_key", None)
        if raw_main:
            keys.append(str(raw_main.get_secret_value()) if hasattr(raw_main, "get_secret_value") else str(raw_main))
        raw_qwen = getattr(cfg, "groq_qwen_api_key", None)
        if raw_qwen:
            qval = str(raw_qwen.get_secret_value()) if hasattr(raw_qwen, "get_secret_value") else str(raw_qwen)
            if qval not in keys:
                keys.append(qval)
        if not keys:
            return {"available": False, "reason": "No Groq API key configured", "models": []}

        discovered: dict[str, dict[str, Any]] = {}
        last_error: str | None = None
        headers = {"Authorization": f"Bearer {keys[0]}"}
        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                resp = await client.get("https://api.groq.com/openai/v1/models", headers=headers)
            if resp.status_code != 200:
                return {
                    "available": False,
                    "http_status": resp.status_code,
                    "reason": f"Groq /models returned HTTP {resp.status_code}",
                    "models": [],
                }
            payload = resp.json()
            for item in payload.get("data", []) or []:
                model_id = str(item.get("id", "")).strip()
                if not model_id:
                    continue
                discovered[model_id] = {
                    "id": model_id,
                    "owned_by": item.get("owned_by"),
                    "context_window": item.get("context_window"),
                    "max_completion_tokens": item.get("max_completion_tokens"),
                    "active": item.get("active", True),
                }
        except Exception as exc:
            last_error = str(exc)
            return {"available": False, "reason": last_error, "models": []}

        return {
            "available": True,
            "count": len(discovered),
            "model_ids": sorted(discovered.keys()),
            "models": list(discovered.values()),
            "canonical_present": {
                "openai/gpt-oss-120b": "openai/gpt-oss-120b" in discovered,
                "qwen/qwen3.8-27b": "qwen/qwen3.8-27b" in discovered,
            },
        }
