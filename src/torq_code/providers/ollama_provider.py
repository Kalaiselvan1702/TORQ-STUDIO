"""Ollama provider adapter using HTTP API (httpx).

Schema-constrained JSON action protocol as the baseline.
Native tool_calls not assumed to work until proven by test.
"""

from __future__ import annotations

import json
import time
import logging
from typing import Any

import httpx

from torq_code.config import Settings
from torq_code.errors import (
    ProviderResponseError,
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


# JSON schema for the structured action protocol
ACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["tool_call", "final_response", "clarification_needed", "approval_required"],
        },
        "tool_name": {"type": "string"},
        "tool_arguments": {"type": "object"},
        "text": {"type": "string"},
    },
    "required": ["action"],
}


class OllamaProvider(BaseProvider):
    """Local Ollama provider adapter.

    Uses schema-constrained JSON for structured output since
    native tool_calls were not demonstrated to work reliably
    with Qwen2.5-Coder:7B in prior benchmarks.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._base_url = settings.ollama_base_url.rstrip("/")
        self._model_id = settings.ollama_model
        self._resolved_model_id: str | None = None
        self._num_ctx = int(getattr(settings, "ollama_num_ctx", 16384) or 16384)
        self._timeout = float(
            settings.get_provider_timeout("ollama")
            if hasattr(settings, "get_provider_timeout")
            else settings.model_request_timeout_seconds
        )
        self._client: httpx.AsyncClient | None = None

    def sync_settings(self, settings: Settings) -> None:
        """Synchronize updated settings safely, refreshing base URL/timeout if changed."""
        new_base = settings.ollama_base_url.rstrip("/")
        if new_base != self._base_url:
            self._base_url = new_base
            self._resolved_model_id = None
            if self._client and not self._client.is_closed:
                # Client will be recreated lazily when needed
                self._client = None
        self._settings = settings
        self._model_id = settings.ollama_model
        self._num_ctx = int(getattr(settings, "ollama_num_ctx", 16384) or 16384)
        self._timeout = float(
            settings.get_provider_timeout("ollama")
            if hasattr(settings, "get_provider_timeout")
            else settings.model_request_timeout_seconds
        )

    async def _get_client(self) -> httpx.AsyncClient:
        """Get or lazily create a persistent, pooled HTTP client for local Ollama."""
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=self._timeout)
        return self._client

    async def aclose(self) -> None:
        """Close persistent HTTP client on shutdown."""
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    @property
    def name(self) -> str:
        return "ollama"

    @property
    def model_id(self) -> str:
        return self._model_id

    def is_configured(self) -> bool:
        return bool(self._base_url)

    def _build_messages(self, request: InferenceRequest) -> list[dict[str, str]]:
        """Convert normalized messages to Ollama chat format."""
        messages: list[dict[str, str]] = []
        call_id_to_name: dict[str, str] = {}

        for msg in request.messages:
            if msg.role == MessageRole.SYSTEM:
                messages.append({"role": "system", "content": msg.content or ""})
            elif msg.role == MessageRole.USER:
                messages.append({"role": "user", "content": msg.content or ""})
            elif msg.role == MessageRole.ASSISTANT:
                content = msg.content or ""
                if msg.tool_calls:
                    for tc in msg.tool_calls:
                        if tc.call_id:
                            call_id_to_name[tc.call_id] = tc.name
                    # Encode tool calls as JSON in content for Ollama
                    tc_data = [
                        {"action": "tool_call", "tool_name": tc.name, "tool_arguments": tc.arguments}
                        for tc in msg.tool_calls
                    ]
                    content = json.dumps(tc_data[0] if len(tc_data) == 1 else tc_data)
                messages.append({"role": "assistant", "content": content})
            elif msg.role == MessageRole.TOOL:
                # Ollama doesn't have a native tool role — inject as user message with resolved tool name
                tool_name = call_id_to_name.get(msg.tool_call_id or "", msg.tool_call_id or "tool")
                tool_result = f"[Tool Result for {tool_name} ({msg.tool_call_id or ''})]:\n{msg.content or ''}"
                messages.append({"role": "user", "content": tool_result})

        return messages

    def _inject_schema_instruction(
        self,
        messages: list[dict[str, str]],
        tools: list[ToolDefinition] | None,
        *,
        response_format_json: bool = False,
    ) -> list[dict[str, str]]:
        """Inject structured action schema into the system prompt for Ollama."""
        if tools:
            tool_list = []
            for tool in tools:
                tool_list.append(
                    f"- {tool.name}: {tool.description}\n"
                    f"  Parameters: {json.dumps(tool.parameters, indent=2)}"
                )
            tool_descriptions = "\n\nAvailable tools:\n" + "\n".join(tool_list)
            schema_instruction = (
                "You MUST respond with a valid JSON object in one of the following formats:\n\n"
                "1. To invoke a tool:\n"
                '{"action": "tool_call", "tool_name": "<tool_name>", "tool_arguments": {"<param>": "<value>"}}\n\n'
                "2. When done or answering directly:\n"
                '{"action": "final_response", "text": "<your complete, structured markdown answer here>"}\n\n'
                f"{tool_descriptions}\n\n"
                "CRITICAL: Do NOT return a JSON Schema definition. Respond ONLY with a valid JSON object with action and either tool_arguments or text."
            )
        elif response_format_json:
            schema_instruction = (
                "Respond ONLY with a single raw JSON object that directly satisfies the requested output schema. "
                "Output the target fields directly at the top level and do NOT output markdown prose."
            )
        else:
            schema_instruction = (
                "Tools are NOT available in this step. Do NOT emit tool_call.\n"
                "You MUST respond with a single valid JSON object containing your complete markdown answer:\n"
                '{"action": "final_response", "text": "<your complete, structured markdown answer here>"}'
            )

        # Prepend or merge with existing system message
        if messages and messages[0]["role"] == "system":
            messages[0]["content"] = messages[0]["content"] + "\n\n" + schema_instruction
        else:
            messages.insert(0, {"role": "system", "content": schema_instruction})

        return messages

    async def _resolve_actual_model_name(
        self,
        client: httpx.AsyncClient | None = None,
        requested_model: str | None = None,
    ) -> str:
        """Resolve exact model name case-insensitively against installed Ollama models."""
        target = (requested_model or "").strip() or self._model_id
        if target == self._model_id and self._resolved_model_id:
            return self._resolved_model_id

        models: list[str] | None = None
        try:
            should_close = False
            if client is None:
                client = httpx.AsyncClient(timeout=3.0)
                should_close = True
            try:
                resp = await client.get(f"{self._base_url}/api/tags")
                if resp.status_code == 200:
                    data = resp.json()
                    models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
                    target_lower = target.lower()
                    for m in models:
                        if m.lower() == target_lower:
                            if target == self._model_id:
                                self._resolved_model_id = m
                            return m
                    # Only match "<base>:<tag>" automatically when caller gave an untagged base name
                    if ":" not in target_lower:
                        for m in models:
                            if m.lower().startswith(f"{target_lower}:"):
                                if target == self._model_id:
                                    self._resolved_model_id = m
                                return m
            finally:
                if should_close:
                    await client.aclose()
        except Exception:
            pass

        if models is not None:
            raise ProviderUnavailableError(
                f"Ollama model '{target}' is not installed locally (available: {', '.join(models[:10]) or 'none'}). "
                f"Pull it with `ollama pull {target}` or select an installed model.",
                provider=self.name,
            )

        return target

    async def complete(self, request: InferenceRequest) -> InferenceResponse:
        """Send inference request to local Ollama."""
        start = time.monotonic()
        requested_target = (request.model or "").strip() or self._model_id
        response_format_json = bool(getattr(request, "response_format_json", False))

        try:
            messages = self._build_messages(request)
            messages = self._inject_schema_instruction(
                messages,
                request.tools,
                response_format_json=response_format_json,
            )

            client = await self._get_client()
            model_name = await self._resolve_actual_model_name(client, requested_model=requested_target)
            options: dict[str, Any] = {"num_ctx": self._num_ctx}
            if request.temperature is not None:
                options["temperature"] = request.temperature
            if request.max_tokens is not None:
                options["num_predict"] = int(request.max_tokens)

            payload: dict[str, Any] = {
                "model": model_name,
                "messages": messages,
                "stream": False,
                "format": "json",  # Request JSON output mode
                "options": options,
            }

            req_timeout = float(getattr(request, "timeout_seconds", None) or self._timeout or 300.0)
            response = await client.post(
                f"{self._base_url}/api/chat",
                json=payload,
                timeout=httpx.Timeout(req_timeout, connect=min(10.0, req_timeout)),
            )
            response.raise_for_status()
            data = response.json()
            if isinstance(data, dict) and data.get("error"):
                raise ProviderTransientError(
                    f"Ollama returned error: {data['error']}",
                    provider=self.name,
                )

            latency_ms = (time.monotonic() - start) * 1000
            return self._normalize_response(
                data,
                latency_ms,
                model_name=model_name,
                response_format_json=response_format_json,
            )

        except httpx.ConnectError:
            raise ProviderUnavailableError(
                f"Cannot connect to Ollama at {self._base_url}. "
                "Ensure Ollama is running: ollama serve",
                provider=self.name,
            )
        except httpx.TimeoutException:
            eff_timeout = float(getattr(request, "timeout_seconds", None) or self._timeout or 300.0)
            raise ProviderTransientError(
                f"Ollama request timed out after {eff_timeout:g}s",
                provider=self.name,
                http_status=408,
            )
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                raise ProviderUnavailableError(
                    f"Ollama model '{requested_target}' not found. "
                    f"Check available models: ollama list",
                    provider=self.name,
                )
            raise ProviderTransientError(
                f"Ollama HTTP error {e.response.status_code}",
                provider=self.name,
            )
        except (ProviderUnavailableError, ProviderTransientError, ProviderResponseError):
            raise
        except Exception as e:
            raise ProviderTransientError(
                f"Ollama unexpected error: {type(e).__name__}: {e}",
                provider=self.name,
            )

    def _normalize_response(
        self,
        data: dict[str, Any],
        latency_ms: float,
        *,
        model_name: str | None = None,
        response_format_json: bool = False,
    ) -> InferenceResponse:
        """Parse Ollama's JSON response and normalize it."""
        message = data.get("message", {}) if isinstance(data, dict) else {}
        content = message.get("content", "") if isinstance(message, dict) else ""
        if not isinstance(content, str) or not content.strip():
            raise ProviderResponseError(
                "Ollama returned empty message content",
                provider=self.name,
            )

        # Try to parse as structured JSON action
        tool_calls: list[ToolCallRequest] = []
        text: str | None = None
        kind = ResponseKind.FINAL

        try:
            parsed = json.loads(content)
            if not isinstance(parsed, dict):
                text = content
                kind = ResponseKind.FINAL
            else:
                action = str(parsed.get("action", "")).strip()
                tool_name = (
                    parsed.get("tool_name")
                    or parsed.get("tool")
                    or parsed.get("name")
                    or (action if action in {
                        "list_files", "get_project_structure", "read_file", "search_in_files",
                        "search_files", "search_code", "create_file", "write_file", "edit_file",
                        "apply_patch", "delete_file", "delete_directory", "delete_directory_recursive",
                        "create_directory", "rename_file", "run_pytest", "run_python_compile"
                    } else None)
                )

                if action == "tool_call" or (tool_name and (action == "tool_call" or "tool_arguments" in parsed or "arguments" in parsed)):
                    if not tool_name:
                        tool_name = action
                    tool_args = next(
                        (parsed[k] for k in ("tool_arguments", "arguments", "args") if k in parsed and isinstance(parsed[k], dict)),
                        None,
                    )
                    if tool_args is None:
                        tool_args = {
                            k: v for k, v in parsed.items()
                            if k not in {"action", "tool_name", "tool", "name", "call_id", "rationale", "text", "tool_arguments", "arguments", "args"}
                        }
                    if tool_name:
                        tool_calls.append(ToolCallRequest(
                            name=tool_name,
                            arguments=tool_args,
                        ))
                        kind = ResponseKind.TOOL_CALLS
                    else:
                        text = content
                        kind = ResponseKind.FINAL

                elif action == "final_response":
                    inner = parsed.get("text")
                    if isinstance(inner, dict):
                        text = json.dumps(inner)
                    elif inner:
                        text = str(inner)
                    else:
                        text = content
                    kind = ResponseKind.FINAL

                elif action == "clarification_needed":
                    text = parsed.get("question") or parsed.get("text") or content
                    kind = ResponseKind.CLARIFICATION

                elif action == "approval_required":
                    text = parsed.get("reason") or parsed.get("text") or content
                    kind = ResponseKind.CLARIFICATION

                elif "properties" in parsed and "type" in parsed and "$schema" in str(parsed):
                    # Model echoed raw schema instead of generating response — trigger retry/failover
                    logger.warning("Ollama returned raw schema definition")
                    raise ProviderResponseError(
                        "Ollama echoed JSON schema instead of generating a valid response",
                        provider=self.name,
                    )

                elif response_format_json:
                    # Preserve full structured JSON object intact without unwrapping subkeys like summary/text
                    text = content
                    kind = ResponseKind.FINAL

                elif "summary" in parsed and len(parsed) == 1 and isinstance(parsed.get("summary"), str):
                    text = parsed["summary"]
                    kind = ResponseKind.FINAL

                elif "text" in parsed and len(parsed) <= 2 and isinstance(parsed.get("text"), str):
                    text = parsed["text"]
                    kind = ResponseKind.FINAL

                else:
                    text = content
                    kind = ResponseKind.FINAL

        except (json.JSONDecodeError, TypeError, KeyError):
            # Non-JSON response — treat as final text
            text = content
            kind = ResponseKind.FINAL
            logger.debug("Ollama returned non-JSON response, treating as final text")

        # Token usage & timing diagnostics from Ollama (helps observe CPU/GPU offload latency)
        usage = None
        if "prompt_eval_count" in data or "eval_count" in data:
            usage = TokenUsage(
                prompt_tokens=data.get("prompt_eval_count"),
                completion_tokens=data.get("eval_count"),
                total_tokens=(data.get("prompt_eval_count") or 0) + (data.get("eval_count") or 0),
            )
        safe_diag: dict[str, str] = {}
        if isinstance(data, dict):
            for key in ("load_duration", "prompt_eval_duration", "eval_duration", "total_duration"):
                val = data.get(key)
                if isinstance(val, (int, float)) and val >= 0:
                    safe_diag[f"{key}_ms"] = f"{val / 1_000_000.0:.2f}"

        return InferenceResponse(
            provider=self.name,
            model=data.get("model") or model_name or self._model_id,
            kind=kind,
            tool_calls=tool_calls,
            text=text,
            finish_reason="stop",
            usage=usage,
            latency_ms=latency_ms,
            safe_diagnostics=safe_diag,
        )

    async def probe_status(self, force: bool = False) -> tuple[str, str]:
        """Lightweight zero-token check for Ollama availability and configured model."""
        if not self.is_configured():
            return ("not_configured", "Ollama URL missing")
        health = await self.health_check()
        if health == ProviderHealth.HEALTHY:
            return ("reachable", f"Local endpoint reachable ({self._resolved_model_id or self._model_id})")
        if health == ProviderHealth.DEGRADED:
            return ("model_unavailable", f"Ollama running but model '{self._model_id}' not installed")
        return ("temporarily_unavailable", f"Cannot connect to Ollama at {self._base_url}")

    async def health_check(self) -> ProviderHealth:
        """Check if Ollama is running and the model is available."""
        if not self.is_configured():
            return ProviderHealth.UNCONFIGURED
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                # Check Ollama is running
                response = await client.get(f"{self._base_url}/api/tags")
                response.raise_for_status()
                data = response.json()

                # Check if the configured model is available (case-insensitive)
                models = [m.get("name", "") for m in data.get("models", [])]
                target_lower = self._model_id.lower()
                for m in models:
                    if m.lower() == target_lower or (":" not in target_lower and m.lower().startswith(f"{target_lower}:")):
                        self._resolved_model_id = m
                        return ProviderHealth.HEALTHY

                logger.info(
                    "Ollama running but model '%s' not found. Available: %s",
                    self._model_id,
                    ", ".join(models[:10]),
                )
                return ProviderHealth.DEGRADED

        except httpx.ConnectError:
            return ProviderHealth.UNAVAILABLE
        except Exception as e:
            logger.debug("Ollama health check failed: %s", e)
            return ProviderHealth.UNAVAILABLE
