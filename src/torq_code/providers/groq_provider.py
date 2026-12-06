"""Groq provider adapter using the official groq SDK.

Translates between TORQ normalized contracts and Groq's
OpenAI-compatible API format.
"""

from __future__ import annotations

import asyncio
import time
import logging
from typing import Any, Optional

from torq_code.config import Settings
from torq_code.errors import (
    ProviderAuthError,
    ProviderQuotaError,
    ProviderResponseError,
    ProviderSafetyRefusalError,
    ProviderTransientError,
    ProviderUnavailableError,
)
from torq_code.gateway import (
    InferenceRequest,
    InferenceResponse,
    MessageRole,
    ProviderHealth,
    ResponseKind,
    TokenUsage,
    ToolCallRequest,
    ToolDefinition,
)
from torq_code.providers import BaseProvider

logger = logging.getLogger(__name__)


class GroqProvider(BaseProvider):
    """Groq API provider adapter.

    Uses the official groq Python SDK. Free-tier only.
    Supports both Groq GPT-OSS 120B and Groq Qwen 3.8 27B with
    independent credential resolution.
    """

    def __init__(self, settings: Settings, model_id: Optional[str] = None) -> None:
        self._settings = settings
        self._clients: dict[str, Any] = {}
        self._model_id = model_id or settings.groq_model
        self._runtime_status: dict[str, tuple[str, Optional[str], float, float]] = {}

    def sync_settings(self, settings: Settings) -> None:
        """Synchronize updated settings safely, pruning clients only if credentials changed."""
        old_main = self._settings.groq_api_key
        old_qwen = self._settings.groq_qwen_api_key
        self._settings = settings
        self._model_id = settings.groq_model
        if settings.groq_api_key != old_main or settings.groq_qwen_api_key != old_qwen:
            self._clients.clear()
            self._runtime_status.clear()

    def _record_runtime_state(
        self, model_id: str, status: str, detail: Optional[str] = None, ttl: float = 60.0
    ) -> None:
        self._runtime_status[model_id] = (status, detail, time.monotonic(), ttl)

    def get_cached_status(self, model_id: Optional[str] = None) -> tuple[str, Optional[str]]:
        """Return truthful cached readiness state for model_id."""
        target = model_id or self._model_id
        if not self.is_configured_for_model(target):
            return ("not_configured", "Credentials missing")
        entry = self._runtime_status.get(target)
        if entry:
            st, detail, ts, ttl = entry
            if time.monotonic() - ts < ttl:
                return (st, detail)
        return ("configured", "Configured (not yet verified)")

    @property
    def name(self) -> str:
        return "groq"

    @property
    def model_id(self) -> str:
        return self._model_id

    def set_model(self, model_id: str) -> None:
        """Dynamically switch active default model for this provider instance."""
        self._model_id = model_id

    def is_configured(self) -> bool:
        """Check whether the active model has a configured API key."""
        return bool(self._settings.resolve_groq_credential(self._model_id))

    def is_configured_for_model(self, model_id: str) -> bool:
        """Check whether a specific model has its mapped API key configured."""
        return bool(self._settings.resolve_groq_credential(model_id))

    def _get_client_for_model(self, model_id: Optional[str] = None) -> Any:
        """Lazy-initialize a Groq client for the specified model's credential."""
        target_model = model_id or self._model_id
        api_key = self._settings.resolve_groq_credential(target_model)

        if not api_key:
            cred_name = "GROQ_QWEN_API_KEY" if "qwen" in target_model.lower() else "GROQ_API_KEY"
            raise ProviderAuthError(
                f"Groq API key for '{target_model}' ({cred_name}) is not configured",
                provider=self.name,
            )

        if api_key not in self._clients:
            try:
                from groq import AsyncGroq

                req_timeout = float(getattr(self._settings, "model_request_timeout_seconds", 45) or 45)
                self._clients[api_key] = AsyncGroq(api_key=api_key, timeout=req_timeout, max_retries=0)
            except ImportError:
                raise ProviderUnavailableError(
                    "groq SDK not installed. Run: pip install groq",
                    provider=self.name,
                )
            except Exception as e:
                raise ProviderUnavailableError(
                    f"Failed to initialize Groq client: {type(e).__name__}",
                    provider=self.name,
                )

        return self._clients[api_key]

    def _get_client(self) -> Any:
        """Backward-compatible client accessor for default active model."""
        return self._get_client_for_model(self._model_id)

    def translate_tools(self, tools: list[ToolDefinition]) -> list[dict[str, Any]]:
        """Translate to OpenAI-compatible tool format used by Groq."""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            }
            for tool in tools
        ]

    def _build_messages(
        self, request: InferenceRequest, model_id: Optional[str] = None
    ) -> list[dict[str, Any]]:
        """Convert normalized messages to Groq/OpenAI message format with multimodal support."""
        messages: list[dict[str, Any]] = []
        target_model = (model_id or self._model_id).lower()
        is_qwen = "qwen" in target_model

        for msg in request.messages:
            if msg.role == MessageRole.SYSTEM:
                messages.append({"role": "system", "content": msg.content or ""})
            elif msg.role == MessageRole.USER:
                content = msg.content or ""
                # Check for image data URLs if Qwen vision model is active
                if is_qwen and ("data:image/" in content or "http" in content and any(ext in content.lower() for ext in (".png", ".jpg", ".jpeg", ".webp"))):
                    parts: list[dict[str, Any]] = []
                    lines = content.split("\n")
                    text_lines = []
                    image_count = 0

                    for line in lines:
                        trimmed = line.strip()
                        if trimmed.startswith("data:image/") or (trimmed.startswith("http") and any(trimmed.lower().endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".webp"))):
                            if image_count < 3:  # Hard limit of 3 images for Groq Qwen
                                parts.append({"type": "image_url", "image_url": {"url": trimmed}})
                                image_count += 1
                        else:
                            text_lines.append(line)

                    clean_text = "\n".join(text_lines).strip()
                    if clean_text:
                        parts.insert(0, {"type": "text", "text": clean_text})

                    if parts:
                        messages.append({"role": "user", "content": parts})
                    else:
                        messages.append({"role": "user", "content": content})
                else:
                    messages.append({"role": "user", "content": content})
            elif msg.role == MessageRole.ASSISTANT:
                entry: dict[str, Any] = {"role": "assistant"}
                if msg.content:
                    entry["content"] = msg.content
                if msg.tool_calls:
                    entry["tool_calls"] = [
                        {
                            "id": tc.call_id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": self._serialize_args(tc.arguments),
                            },
                        }
                        for tc in msg.tool_calls
                    ]
                messages.append(entry)
            elif msg.role == MessageRole.TOOL:
                messages.append({
                    "role": "tool",
                    "tool_call_id": msg.tool_call_id or "",
                    "content": msg.content or "",
                })

        return messages

    @staticmethod
    def _serialize_args(args: dict[str, Any]) -> str:
        import json
        return json.dumps(args)

    async def complete(self, request: InferenceRequest) -> InferenceResponse:
        """Send inference request to Groq with model-specific parameter handling."""
        target_model = request.model or self._model_id
        client = self._get_client_for_model(target_model)
        start = time.monotonic()

        try:
            messages = self._build_messages(request, target_model)
            kwargs: dict[str, Any] = {
                "model": target_model,
                "messages": messages,
                "temperature": request.temperature,
            }
            if "qwen" in target_model.lower():
                max_cap = 16384
                default_max = 900 if request.tools else 1536
                kwargs["max_tokens"] = min(request.max_tokens or default_max, max_cap)
            else:
                default_max = 1800 if request.tools else 2048
                kwargs["max_tokens"] = min(request.max_tokens or default_max, 4096)

            # Model-specific parameter handling
            if "qwen" in target_model.lower():
                # Groq Qwen dual-mode reasoning:
                # 'parsed' separates chain-of-thought into message.reasoning while keeping message.content clean
                # Note: 'raw' is not supported with tools or json_mode and causes a 400 error.
                kwargs["reasoning_format"] = "parsed"

            if request.tools:
                kwargs["tools"] = self.translate_tools(request.tools)
                kwargs["tool_choice"] = "auto"

            req_timeout = float(getattr(self._settings, "model_request_timeout_seconds", 45) or 45)
            response = await asyncio.wait_for(client.chat.completions.create(**kwargs), timeout=req_timeout)
            latency_ms = (time.monotonic() - start) * 1000
            self._record_runtime_state(target_model, "reachable", "Reachable and authenticated", ttl=120.0)

            return self._normalize_response(response, latency_ms, target_model)

        except ProviderUnavailableError:
            raise
        except Exception as e:
            self._classify_and_raise(e, target_model)
            raise  # unreachable, but satisfies type checker

    def _normalize_response(
        self, response: Any, latency_ms: float, target_model: str
    ) -> InferenceResponse:
        """Convert Groq response to normalized format."""
        choice = response.choices[0] if response.choices else None

        tool_calls: list[ToolCallRequest] = []
        text: str | None = None
        finish_reason: str | None = None
        safe_diagnostics: dict[str, str] = {}

        if choice:
            finish_reason = choice.finish_reason
            msg = choice.message

            if msg.content:
                text = msg.content

            # Internal chain-of-thought reasoning from Groq reasoning models
            # Stored safely in diagnostics; never leaks raw internal thoughts into text
            if hasattr(msg, "reasoning") and msg.reasoning:
                safe_diagnostics["reasoning_length"] = str(len(msg.reasoning))
                safe_diagnostics["reasoning_present"] = "true"

            if msg.tool_calls:
                import json
                for tc in msg.tool_calls:
                    args = {}
                    if tc.function.arguments:
                        try:
                            args = json.loads(tc.function.arguments)
                        except json.JSONDecodeError:
                            args = {"_raw": tc.function.arguments}
                    tool_calls.append(ToolCallRequest(
                        call_id=tc.id or "",
                        name=tc.function.name,
                        arguments=args,
                    ))

            # Fallback extraction: if model emitted JSON tool call in content text
            if not tool_calls and text:
                from torq_code.agent.action_protocol import _extract_json_action, KNOWN_TOOL_NAMES
                extracted = _extract_json_action(text)
                if extracted:
                    action_kind = str(extracted.get("action", "")).strip()
                    tool_name = (
                        extracted.get("tool_name")
                        or extracted.get("tool")
                        or extracted.get("name")
                        or (action_kind if action_kind in KNOWN_TOOL_NAMES else None)
                    )
                    if action_kind == "tool_call" or (tool_name and tool_name in KNOWN_TOOL_NAMES) or "tool_arguments" in extracted:
                        if not tool_name:
                            tool_name = action_kind
                        tool_args = next(
                            (extracted[k] for k in ("tool_arguments", "arguments", "args") if k in extracted and isinstance(extracted[k], dict)),
                            None,
                        )
                        if tool_args is None:
                            tool_args = {
                                k: v for k, v in extracted.items()
                                if k not in {"action", "tool_name", "tool", "name", "call_id", "rationale", "text", "tool_arguments", "arguments", "args"}
                            }
                        if tool_name:
                            tool_calls.append(ToolCallRequest(
                                call_id=extracted.get("call_id") or "groq_parsed_tc_0",
                                name=tool_name,
                                arguments=tool_args,
                            ))

        kind = ResponseKind.TOOL_CALLS if tool_calls else ResponseKind.FINAL

        usage = None
        if response.usage:
            usage = TokenUsage(
                prompt_tokens=response.usage.prompt_tokens,
                completion_tokens=response.usage.completion_tokens,
                total_tokens=response.usage.total_tokens,
            )

        return InferenceResponse(
            provider=self.name,
            model=target_model,
            kind=kind,
            tool_calls=tool_calls,
            text=text,
            finish_reason=finish_reason,
            usage=usage,
            latency_ms=latency_ms,
            safe_diagnostics=safe_diagnostics,
        )

    def _classify_and_raise(self, error: Exception, model_id: Optional[str] = None) -> None:
        """Classify Groq errors into the TORQ error taxonomy without exposing secrets."""
        error_str = str(error).lower()
        error_type = type(error).__name__
        target_model = model_id or self._model_id

        if "401" in error_str or "invalid_api_key" in error_str or ("invalid" in error_str and "key" in error_str):
            self._record_runtime_state(target_model, "invalid_credentials", "Invalid credentials", ttl=120.0)
            raise ProviderAuthError(f"Groq authentication failed ({error_type})", provider=self.name)

        if "404" in error_str or "model_not_found" in error_str or "does not exist" in error_str:
            self._record_runtime_state(target_model, "model_unavailable", "Selected model unavailable", ttl=120.0)
            raise ProviderUnavailableError(
                f"Groq model '{target_model}' unavailable ({error_type})", provider=self.name
            )

        if "429" in error_str or "rate" in error_str or "quota" in error_str:
            retry_after = 2.0
            import re
            m = re.search(r"try again in (?:(\d+)h)?(?:(\d+)m)?(\d+(?:\.\d+)?)s", error_str)
            if m:
                try:
                    hrs = float(m.group(1)) if m.group(1) else 0.0
                    mins = float(m.group(2)) if m.group(2) else 0.0
                    secs = float(m.group(3)) if m.group(3) else 0.0
                    retry_after = hrs * 3600.0 + mins * 60.0 + secs
                except Exception:
                    pass
            elif "tpd" in error_str or "per day" in error_str or "day" in error_str:
                retry_after = 3600.0
            is_daily = "tpd" in error_str or "per day" in error_str or retry_after > 90.0
            if is_daily:
                self._record_runtime_state(
                    target_model, "quota_exhausted", "Daily quota exhausted", ttl=min(retry_after, 600.0)
                )
            else:
                self._record_runtime_state(
                    target_model, "rate_limited", "Rate limit reached", ttl=max(retry_after, 10.0)
                )
            raise ProviderQuotaError(
                f"Groq rate/quota limit ({error_type})",
                provider=self.name,
                retry_after_seconds=retry_after,
            )

        if "400" in error_str or "badrequesterror" in error_type.lower() or "tool_use_failed" in error_str:
            if "tool_use_failed" in error_str or "tool call validation failed" in error_str:
                raise ProviderResponseError(
                    "Groq tool call schema mismatch (malformed model arguments)",
                    provider=self.name,
                )
            raise ProviderResponseError(
                f"Groq rejected request format ({error_type})",
                provider=self.name,
            )

        if any(kw in error_str for kw in ("500", "502", "503", "504", "internal")):
            self._record_runtime_state(target_model, "temporarily_unavailable", "Provider server error", ttl=45.0)
            raise ProviderTransientError(
                f"Groq server error: {error_type}", provider=self.name
            )

        if any(kw in error_str for kw in ("timeout", "connection", "network")):
            self._record_runtime_state(target_model, "temporarily_unavailable", "Connection timeout", ttl=30.0)
            raise ProviderTransientError(
                f"Groq connection error: {error_type}", provider=self.name
            )

        if "safety" in error_str or ("content" in error_str and "policy" in error_str):
            raise ProviderSafetyRefusalError(
                f"Groq safety refusal: {error_type}", provider=self.name
            )

        logger.warning("Unclassified Groq error: %s: %s", error_type, error_str[:200])
        self._record_runtime_state(target_model, "temporarily_unavailable", f"Error: {error_type}", ttl=30.0)
        raise ProviderTransientError(
            f"Groq unexpected error: {error_type}", provider=self.name
        )

    async def probe_status(self, model_id: Optional[str] = None, force: bool = False) -> tuple[str, str]:
        """Lightweight zero-token metadata probe for a specific Groq model."""
        target = model_id or self._model_id
        if not self.is_configured_for_model(target):
            return ("not_configured", "Credentials missing")
        if not force:
            cached_state, cached_detail = self.get_cached_status(target)
            if cached_state != "configured":
                return (cached_state, cached_detail or cached_state)
        try:
            client = self._get_client_for_model(target)
            model_info = await asyncio.wait_for(client.models.retrieve(target), timeout=8.0)
            if model_info and getattr(model_info, "id", None):
                # Keep active daily quota exhaustion warning if known within TTL
                prev = self._runtime_status.get(target)
                if prev and prev[0] == "quota_exhausted" and (time.monotonic() - prev[2] < prev[3]):
                    return (prev[0], prev[1] or "Quota exhausted")
                self._record_runtime_state(target, "reachable", "Reachable and authenticated", ttl=60.0)
                return ("reachable", "Reachable and authenticated")
            self._record_runtime_state(target, "temporarily_unavailable", "Metadata probe incomplete", ttl=30.0)
            return ("temporarily_unavailable", "Metadata probe incomplete")
        except Exception as e:
            err_str = str(e).lower()
            if "401" in err_str or "invalid_api_key" in err_str or ("invalid" in err_str and "key" in err_str):
                self._record_runtime_state(target, "invalid_credentials", "Invalid credentials", ttl=120.0)
                return ("invalid_credentials", "Invalid credentials")
            if "404" in err_str or "not found" in err_str or "does not exist" in err_str:
                self._record_runtime_state(target, "model_unavailable", "Model unavailable", ttl=120.0)
                return ("model_unavailable", "Model unavailable")
            if "429" in err_str or "rate" in err_str or "quota" in err_str:
                self._record_runtime_state(target, "rate_limited", "Rate limit reached", ttl=30.0)
                return ("rate_limited", "Rate limit reached")
            self._record_runtime_state(target, "temporarily_unavailable", f"Unavailable: {type(e).__name__}", ttl=30.0)
            return ("temporarily_unavailable", f"Unavailable: {type(e).__name__}")

    async def health_check(self) -> ProviderHealth:
        """Lightweight non-inference health check for Groq."""
        state, _ = await self.probe_status(self._model_id, force=True)
        if state == "not_configured":
            return ProviderHealth.UNCONFIGURED
        if state == "reachable":
            return ProviderHealth.HEALTHY
        if state in {"invalid_credentials", "model_unavailable", "quota_exhausted"}:
            return ProviderHealth.UNAVAILABLE
        return ProviderHealth.DEGRADED

    async def aclose(self) -> None:
        """Close all cached AsyncGroq HTTP clients cleanly on shutdown."""
        for client in list(self._clients.values()):
            try:
                if hasattr(client, "close"):
                    await client.close()
            except Exception:
                pass
        self._clients.clear()
