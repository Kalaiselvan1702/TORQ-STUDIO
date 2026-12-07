"""Gemini provider adapter using the official google-genai SDK.

Translates between TORQ normalized contracts and the Google Gen AI
SDK types. Uses native function-calling where supported.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
import uuid
from typing import Any

from torq_code.config import Settings, ThinkingLevel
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


class GeminiProvider(BaseProvider):
    """Google Gemini API provider adapter.

    Uses the official google-genai SDK with native function-calling
    and thinking level support.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: Any = None
        self._model_id = settings.gemini_model
        self._thinking_level = settings.gemini_thinking_level
        self._runtime_status: Optional[str] = None
        self._runtime_detail: Optional[str] = None
        self._runtime_checked_at: float = 0.0
        self._runtime_ttl: float = 60.0

    def sync_settings(self, settings: Settings) -> None:
        """Synchronize updated settings safely, resetting client only if key changed."""
        old_key = self._settings.gemini_api_key
        self._settings = settings
        self._model_id = settings.gemini_model
        self._thinking_level = settings.gemini_thinking_level
        if settings.gemini_api_key != old_key:
            self._client = None
            self._runtime_status = None
            self._runtime_detail = None
            self._runtime_checked_at = 0.0

    def _record_runtime_state(self, status: str, detail: Optional[str] = None, ttl: float = 60.0) -> None:
        self._runtime_status = status
        self._runtime_detail = detail
        self._runtime_checked_at = time.monotonic()
        self._runtime_ttl = ttl

    def get_cached_status(self) -> tuple[str, Optional[str]]:
        """Return truthful readiness state without claiming 'Ready' from key presence alone."""
        if not self.is_configured():
            return ("not_configured", "Credentials missing")
        if self._runtime_status and (time.monotonic() - self._runtime_checked_at < self._runtime_ttl):
            return (self._runtime_status, self._runtime_detail)
        return ("configured", "Configured (not yet verified)")

    @property
    def name(self) -> str:
        return "gemini"

    @property
    def model_id(self) -> str:
        return self._model_id

    def is_configured(self) -> bool:
        return bool(self._settings.gemini_api_key)

    def _get_client(self) -> Any:
        """Lazy-initialize the Gemini client."""
        if self._client is None:
            if not self.is_configured():
                raise ProviderUnavailableError(
                    "Gemini API key not configured", provider=self.name
                )
            try:
                from google import genai
                from google.genai import types as genai_types

                # Disable SDK-level silent exponential retries so ModelGateway controls retries & fast failover
                http_opts = genai_types.HttpOptions(
                    retry_options=genai_types.HttpRetryOptions(attempts=1)
                )
                self._client = genai.Client(api_key=self._settings.gemini_api_key, http_options=http_opts)
            except ImportError:
                raise ProviderUnavailableError(
                    "google-genai SDK not installed. Run: pip install google-genai",
                    provider=self.name,
                )
            except Exception as e:
                raise ProviderUnavailableError(
                    f"Failed to initialize Gemini client: {type(e).__name__}",
                    provider=self.name,
                )
        return self._client

    def translate_tools(self, tools: list[ToolDefinition]) -> list[dict[str, Any]]:
        """Translate TORQ tool definitions to Gemini function declarations."""
        declarations = []
        for tool in tools:
            declarations.append({
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
            })
        return declarations

    def _build_contents(self, request: InferenceRequest) -> list[dict[str, Any]]:
        """Convert normalized messages to Gemini content format.

        Preserves thought_signature on function_call parts (required by Gemini 3+)
        and maps tool_call_id back to the original function name for function_response.
        Consecutive TOOL messages are grouped into a single user turn to match
        parallel function calls 1:1.
        """
        contents: list[dict[str, Any]] = []
        call_id_to_name: dict[str, str] = {}

        for msg in request.messages:
            if msg.role == MessageRole.SYSTEM:
                # System messages handled via system_instruction in generate_content
                continue
            elif msg.role == MessageRole.USER:
                contents.append({"role": "user", "parts": [{"text": msg.content or ""}]})
            elif msg.role == MessageRole.ASSISTANT:
                parts: list[dict[str, Any]] = []
                if msg.content:
                    parts.append({"text": msg.content})
                if msg.tool_calls:
                    for tc in msg.tool_calls:
                        if tc.call_id:
                            call_id_to_name[tc.call_id] = tc.name
                        fc_part: dict[str, Any] = {
                            "function_call": {
                                "name": tc.name,
                                "args": tc.arguments,
                            }
                        }
                        if tc.thought_signature:
                            try:
                                fc_part["thought_signature"] = base64.b64decode(tc.thought_signature)
                            except Exception:
                                fc_part["thought_signature"] = tc.thought_signature
                        else:
                            # Allow cross-provider failover into Gemini when earlier calls came from Groq/Ollama
                            fc_part["thought_signature"] = b"skip_thought_signature_validator"
                        parts.append(fc_part)
                if parts:
                    contents.append({"role": "model", "parts": parts})
            elif msg.role == MessageRole.TOOL:
                func_name = call_id_to_name.get(msg.tool_call_id or "", msg.tool_call_id or "unknown")
                resp_part = {
                    "function_response": {
                        "name": func_name,
                        "response": {"result": msg.content or ""},
                    }
                }
                if contents and contents[-1].get("role") == "user" and any(
                    "function_response" in p for p in contents[-1].get("parts", [])
                ):
                    contents[-1]["parts"].append(resp_part)
                else:
                    contents.append({
                        "role": "user",
                        "parts": [resp_part],
                    })

        return contents

    def _get_system_instruction(self, request: InferenceRequest) -> str | None:
        """Extract system instruction from messages."""
        system_parts = [
            msg.content for msg in request.messages
            if msg.role == MessageRole.SYSTEM and msg.content
        ]
        return "\n\n".join(system_parts) if system_parts else None

    def _build_config(self, request: InferenceRequest) -> dict[str, Any]:
        """Build Gemini generation config."""
        config: dict[str, Any] = {}

        if request.temperature is not None:
            config["temperature"] = request.temperature
        if request.max_tokens is not None:
            config["max_output_tokens"] = request.max_tokens
        if getattr(request, "response_format_json", False) and not request.tools:
            config["response_mime_type"] = "application/json"

        # Apply thinking level
        budget_map = {
            "LOW": 1024,
            "MEDIUM": 2048,
            "HIGH": 4096,
        }
        thinking_level = request.thinking_level or self._thinking_level.value
        if isinstance(thinking_level, str) and thinking_level.upper() in budget_map:
            config["thinking_config"] = {"thinking_budget": budget_map[thinking_level.upper()]}
        elif isinstance(thinking_level, int):
            config["thinking_config"] = {"thinking_budget": thinking_level}

        return config

    async def complete(self, request: InferenceRequest) -> InferenceResponse:
        """Send inference request to Gemini and normalize the response."""
        client = self._get_client()
        start = time.monotonic()

        try:
            from google import genai
            from google.genai import types

            # Build the request components
            contents = self._build_contents(request)
            system_instruction = self._get_system_instruction(request)
            gen_config = self._build_config(request)
            target_model = (request.model or "").strip() or self._model_id

            # Prepare kwargs
            kwargs: dict[str, Any] = {
                "model": target_model,
                "contents": contents,
            }
            if system_instruction:
                kwargs["config"] = types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    **gen_config,
                )
            elif gen_config:
                kwargs["config"] = types.GenerateContentConfig(**gen_config)

            # Add tools if provided
            if request.tools:
                tool_declarations = self.translate_tools(request.tools)
                if "config" in kwargs:
                    # Tools go into the config
                    kwargs["config"].tools = [
                        types.Tool(function_declarations=[
                            types.FunctionDeclaration(**decl) for decl in tool_declarations
                        ])
                    ]
                else:
                    kwargs["config"] = types.GenerateContentConfig(
                        tools=[types.Tool(function_declarations=[
                            types.FunctionDeclaration(**decl) for decl in tool_declarations
                        ])],
                    )

            # Make the API call with provider-specific timeout
            req_timeout = float(
                getattr(request, "timeout_seconds", None)
                or (
                    self._settings.get_provider_timeout("gemini")
                    if hasattr(self._settings, "get_provider_timeout")
                    else self._settings.model_request_timeout_seconds
                )
                or 180.0
            )
            response = await asyncio.wait_for(
                client.aio.models.generate_content(**kwargs),
                timeout=req_timeout,
            )

            latency_ms = (time.monotonic() - start) * 1000
            self._record_runtime_state("reachable", "Reachable and authenticated", ttl=120.0)
            return self._normalize_response(response, latency_ms, model_id=target_model)

        except ProviderUnavailableError:
            raise
        except Exception as e:
            latency_ms = (time.monotonic() - start) * 1000
            return self._classify_and_raise(e, latency_ms)

    def _normalize_response(
        self,
        response: Any,
        latency_ms: float,
        model_id: str | None = None,
    ) -> InferenceResponse:
        """Convert Gemini response to normalized InferenceResponse."""
        tool_calls: list[ToolCallRequest] = []
        text_parts: list[str] = []

        # Extract from candidates
        if response.candidates:
            candidate = response.candidates[0]
            if candidate.content and candidate.content.parts:
                for part in candidate.content.parts:
                    if hasattr(part, "function_call") and part.function_call:
                        fc = part.function_call
                        ts = getattr(part, "thought_signature", None)
                        ts_b64: str | None = None
                        if isinstance(ts, (bytes, bytearray)):
                            ts_b64 = base64.b64encode(bytes(ts)).decode("ascii")
                        elif isinstance(ts, str) and ts:
                            ts_b64 = ts
                        fc_id = getattr(fc, "id", None) or f"fc_{uuid.uuid4().hex[:8]}"
                        tool_calls.append(ToolCallRequest(
                            call_id=fc_id,
                            name=fc.name,
                            arguments=dict(fc.args) if fc.args else {},
                            thought_signature=ts_b64,
                        ))
                    elif hasattr(part, "text") and part.text:
                        # Skip thinking text if present
                        if not (hasattr(part, "thought") and part.thought):
                            text_parts.append(part.text)

        # Determine response kind
        if tool_calls:
            kind = ResponseKind.TOOL_CALLS
        elif text_parts:
            kind = ResponseKind.FINAL
        else:
            kind = ResponseKind.FINAL

        # Extract usage
        usage = None
        if hasattr(response, "usage_metadata") and response.usage_metadata:
            um = response.usage_metadata
            usage = TokenUsage(
                prompt_tokens=getattr(um, "prompt_token_count", None),
                completion_tokens=getattr(um, "candidates_token_count", None),
                total_tokens=getattr(um, "total_token_count", None),
            )

        # Extract finish reason
        finish_reason = None
        if response.candidates and hasattr(response.candidates[0], "finish_reason"):
            finish_reason = str(response.candidates[0].finish_reason)

        return InferenceResponse(
            provider=self.name,
            model=model_id or self._model_id,
            kind=kind,
            tool_calls=tool_calls,
            text="\n".join(text_parts) if text_parts else None,
            finish_reason=finish_reason,
            usage=usage,
            latency_ms=latency_ms,
        )

    def _classify_and_raise(self, error: Exception, latency_ms: float) -> InferenceResponse:
        """Classify a Gemini SDK exception into the TORQ error taxonomy."""
        error_str = str(error).lower()
        error_type = type(error).__name__

        # Check for quota / rate limits first to avoid misclassifying advisory text
        if "429" in error_str or "quota" in error_str or "rate" in error_str or "resource_exhausted" in error_str or "exhausted" in error_str:
            # Extract retry-after accurately (prefer explicit retryDelay seconds or XhYmZs duration over bare digits)
            retry_after: float | None = None
            import re
            delay_match = re.search(r"retrydelay['\":\s]+(\d+(?:\.\d+)?)s?", error_str)
            hms_match = re.search(r"retry\s+in\s+(?:(\d+)h)?(?:(\d+)m)?(\d+(?:\.\d+)?)s", error_str)
            if delay_match:
                try:
                    retry_after = float(delay_match.group(1))
                except Exception:
                    pass
            elif hms_match:
                try:
                    hrs = float(hms_match.group(1) or 0)
                    mins = float(hms_match.group(2) or 0)
                    secs = float(hms_match.group(3) or 0)
                    retry_after = hrs * 3600.0 + mins * 60.0 + secs
                except Exception:
                    pass
            elif "retry" in error_str:
                match = re.search(r"retry.*?(\d+(?:\.\d+)?)\s*(s|sec|second|m|min|h|hour)", error_str)
                if match:
                    try:
                        val = float(match.group(1))
                        unit = match.group(2)
                        retry_after = val * (3600.0 if unit.startswith("h") else 60.0 if unit.startswith("m") else 1.0)
                    except Exception:
                        pass
            if retry_after is None and ("per day" in error_str or "per_day" in error_str or "daily" in error_str):
                retry_after = 3600.0
            is_daily_quota = (
                (retry_after is not None and retry_after > 15.0)
                or "per day" in error_str
                or "daily" in error_str
                or "freetier" in error_str
            )
            if is_daily_quota:
                self._record_runtime_state(
                    "quota_exhausted",
                    "Daily API quota exhausted",
                    ttl=min(float(retry_after or 300.0), 600.0),
                )
            else:
                self._record_runtime_state("rate_limited", "Rate limit reached", ttl=float(retry_after or 30.0))
            raise ProviderQuotaError(
                f"Gemini quota/rate limit: {error_type}",
                provider=self.name,
                retry_after_seconds=retry_after,
            )

        # Check for authentication / permission errors
        if "invalid" in error_str and ("api_key" in error_str or "api key" in error_str):
            self._record_runtime_state("invalid_credentials", "Invalid credentials", ttl=120.0)
            raise ProviderAuthError(
                f"Gemini authentication failed: {error_type}",
                provider=self.name,
            )

        if "401" in error_str or "403" in error_str or "permission" in error_str:
            self._record_runtime_state("invalid_credentials", "Authentication failed", ttl=120.0)
            raise ProviderAuthError(
                f"Gemini auth error: {error_type}",
                provider=self.name,
            )

        if "404" in error_str or "not found" in error_str or "is not supported" in error_str:
            self._record_runtime_state("model_unavailable", "Selected model unavailable", ttl=120.0)
            raise ProviderUnavailableError(
                f"Gemini model unavailable: {error_type}",
                provider=self.name,
            )

        if "safety" in error_str or "blocked" in error_str or "harmful" in error_str:
            raise ProviderSafetyRefusalError(
                f"Gemini safety refusal: {error_type}",
                provider=self.name,
            )

        if any(kw in error_str for kw in ("500", "502", "503", "504", "internal", "unavailable")):
            self._record_runtime_state("temporarily_unavailable", "Provider temporarily unavailable", ttl=45.0)
            raise ProviderTransientError(
                f"Gemini server error: {error_type}",
                provider=self.name,
            )

        if any(kw in error_str for kw in ("timeout", "timed out", "deadline")):
            self._record_runtime_state("temporarily_unavailable", "Request timed out", ttl=30.0)
            raise ProviderTransientError(
                f"Gemini timeout: {error_type}",
                provider=self.name,
            )

        if any(kw in error_str for kw in ("connection", "network", "dns", "resolve")):
            self._record_runtime_state("temporarily_unavailable", "Connection error", ttl=30.0)
            raise ProviderTransientError(
                f"Gemini connection error: {error_type}",
                provider=self.name,
            )

        # Catch malformed response issues
        if any(kw in error_str for kw in ("400", "invalid_argument", "parse", "decode", "json", "invalid response")):
            raise ProviderResponseError(
                f"Gemini rejected request or malformed response: {error_type}",
                provider=self.name,
            )

        # Unknown error — treat as transient for failover eligibility
        logger.warning(
            "Unclassified Gemini error: %s: %s", error_type, error_str[:200]
        )
        raise ProviderTransientError(
            f"Gemini unexpected error: {error_type}",
            provider=self.name,
        )

    async def probe_status(self, force: bool = False) -> tuple[str, str]:
        """Lightweight cached readiness probe using zero-token model metadata lookup."""
        if not self.is_configured():
            return ("not_configured", "Credentials missing")
        if not force:
            cached_state, cached_detail = self.get_cached_status()
            if cached_state != "configured":
                return (cached_state, cached_detail or cached_state)
        # Preserve recent quota/rate-limit knowledge unless TTL expired
        if self._runtime_status in {"quota_exhausted", "rate_limited"} and (
            time.monotonic() - self._runtime_checked_at < self._runtime_ttl
        ):
            return (self._runtime_status, self._runtime_detail or self._runtime_status)
        try:
            client = self._get_client()
            model_info = await asyncio.wait_for(
                client.aio.models.get(model=self._model_id),
                timeout=8.0,
            )
            if model_info and getattr(model_info, "name", None):
                self._record_runtime_state("reachable", "Reachable and authenticated", ttl=60.0)
                return ("reachable", "Reachable and authenticated")
            self._record_runtime_state("temporarily_unavailable", "Metadata check incomplete", ttl=30.0)
            return ("temporarily_unavailable", "Metadata check incomplete")
        except Exception as e:
            err_str = str(e).lower()
            if "401" in err_str or "403" in err_str or "api key" in err_str or "permission" in err_str:
                self._record_runtime_state("invalid_credentials", "Invalid credentials", ttl=120.0)
                return ("invalid_credentials", "Invalid credentials")
            if "404" in err_str or "not found" in err_str:
                self._record_runtime_state("model_unavailable", "Model unavailable", ttl=120.0)
                return ("model_unavailable", "Model unavailable")
            if "429" in err_str or "quota" in err_str or "resource_exhausted" in err_str:
                self._record_runtime_state("quota_exhausted", "Quota exhausted", ttl=300.0)
                return ("quota_exhausted", "Quota exhausted")
            self._record_runtime_state("temporarily_unavailable", f"Unavailable: {type(e).__name__}", ttl=30.0)
            return ("temporarily_unavailable", f"Unavailable: {type(e).__name__}")

    async def health_check(self) -> ProviderHealth:
        """Lightweight health check for Gemini."""
        if not self.is_configured():
            return ProviderHealth.UNCONFIGURED
        try:
            client = self._get_client()
            from google.genai import types

            # Minimal bounded request to verify connectivity (never hang 60s+)
            response = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=self._model_id,
                    contents=[{"role": "user", "parts": [{"text": "ping"}]}],
                    config=types.GenerateContentConfig(max_output_tokens=5),
                ),
                timeout=10.0,
            )
            if response.candidates:
                self._record_runtime_state("reachable", "Reachable and authenticated", ttl=60.0)
                return ProviderHealth.HEALTHY
            return ProviderHealth.DEGRADED
        except Exception as e:
            err_str = str(e).lower()
            if "429" in err_str or "quota" in err_str or "resource_exhausted" in err_str:
                self._record_runtime_state("quota_exhausted", "Quota exhausted", ttl=300.0)
            elif "401" in err_str or "403" in err_str or "api key" in err_str:
                self._record_runtime_state("invalid_credentials", "Invalid credentials", ttl=120.0)
            elif "404" in err_str or "not found" in err_str:
                self._record_runtime_state("model_unavailable", "Model unavailable", ttl=120.0)
            logger.debug("Gemini health check failed: %s", e)
            return ProviderHealth.UNAVAILABLE

    async def aclose(self) -> None:
        """Close cached Gemini async/sync client resources cleanly on shutdown."""
        if self._client is not None:
            try:
                aio = getattr(self._client, "aio", None)
                if aio is not None and hasattr(aio, "aclose"):
                    await aio.aclose()
                elif hasattr(self._client, "close"):
                    self._client.close()
            except Exception:
                pass
            self._client = None
