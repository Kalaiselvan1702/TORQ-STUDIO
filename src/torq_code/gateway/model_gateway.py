"""ModelGateway — provider-independent inference routing.

Routes requests through the configured provider cascade
(Groq → Gemini → Ollama), handling failover, retry, and
circuit breaker logic. The Agent Controller only interacts
with the gateway; it never instantiates providers directly.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
import uuid
from collections.abc import Sequence
from typing import Any

from torq_code.config import ProviderName, Settings
from torq_code.errors import (
    ProviderAuthError,
    ProviderError,
    ProviderQuotaError,
    ProviderResponseError,
    ProviderTransientError,
    ProviderUnavailableError,
    CloudConsentError,
)
from torq_code.gateway import InferenceRequest, InferenceResponse
from torq_code.gateway.circuit_breaker import CircuitBreaker
from torq_code.gateway.error_classifier import ErrorAction, classify_error
from torq_code.providers import BaseProvider
from torq_code.providers.gemini_provider import GeminiProvider
from torq_code.providers.groq_provider import GroqProvider
from torq_code.providers.ollama_provider import OllamaProvider

logger = logging.getLogger(__name__)


class ModelGateway:
    """Provider-independent inference gateway.

    Manages the provider cascade, circuit breakers, run-level
    stickiness, and failover logic per v4 §5.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

        # Initialize provider adapters
        self._providers: dict[ProviderName, BaseProvider] = {
            ProviderName.GEMINI: GeminiProvider(settings),
            ProviderName.GROQ: GroqProvider(settings),
            ProviderName.OLLAMA: OllamaProvider(settings),
        }

        # Circuit breakers per provider
        self._circuit_breakers: dict[ProviderName, CircuitBreaker] = {
            name: CircuitBreaker(provider_name=name.value)
            for name in ProviderName
        }

        # Run-level stickiness: once a provider is selected for a run,
        # stick with it unless it fails. Keyed per run_id when provided so
        # concurrent tasks never leak stickiness across runs.
        self._sticky_provider: ProviderName | None = None
        self._run_sticky: dict[str, ProviderName] = {}

        # Event log for provider switches
        self._switch_events: list[dict[str, str]] = []
        # Last observed real provider rate-limit / quota telemetry (never synthetic)
        self._provider_quota: dict[str, dict[str, Any]] = {}
        # Active per-(provider, model) quota cooldown deadlines (monotonic timestamps)
        self._model_cooldowns: dict[tuple[str, str], float] = {}

    def _is_model_in_cooldown(self, provider: str, model: str | None) -> float | None:
        """Return remaining cooldown seconds if (provider, model) is rate-limit cooled down."""
        if not model:
            return None
        key = (provider, model)
        deadline = self._model_cooldowns.get(key)
        if deadline is None:
            return None
        rem = deadline - time.monotonic()
        if rem <= 0:
            self._model_cooldowns.pop(key, None)
            return None
        return rem

    def _record_model_cooldown(self, provider: str, model: str | None, retry_after_seconds: float | None) -> None:
        """Record a bounded monotonic cooldown when a provider reports a long Retry-After (>65s)."""
        if not model or retry_after_seconds is None or retry_after_seconds <= 65.0:
            return
        capped = min(float(retry_after_seconds), 3600.0)
        self._model_cooldowns[(provider, model)] = time.monotonic() + capped

    def get_provider(self, provider: ProviderName | str) -> BaseProvider | None:
        """Return initialized adapter for ``provider``, or ``None`` if invalid/missing."""
        try:
            penum = (
                provider
                if isinstance(provider, ProviderName)
                else ProviderName(str(provider).strip().lower())
            )
        except ValueError:
            return None
        return self._providers.get(penum)

    def sync_settings(self, settings: Settings) -> None:
        """Propagate updated runtime settings across the gateway and all provider adapters."""
        self._settings = settings
        for provider in self._providers.values():
            if hasattr(provider, "sync_settings"):
                provider.sync_settings(settings)

    @property
    def active_provider(self) -> ProviderName | None:
        """Currently active (sticky) provider for this run."""
        return self._sticky_provider

    @property
    def switch_events(self) -> list[dict[str, str]]:
        """Log of provider switch events."""
        return list(self._switch_events)

    def _is_cloud_provider(self, name: ProviderName) -> bool:
        """Check if a provider requires cloud consent."""
        return name in (ProviderName.GEMINI, ProviderName.GROQ)

    def _check_cloud_consent(self, name: ProviderName, request: InferenceRequest | None = None) -> None:
        """Verify cloud inference and code-context consent before using a cloud provider."""
        consent = (
            request.allow_cloud_inference
            if request is not None and request.allow_cloud_inference is not None
            else self._settings.allow_cloud_inference
        )
        if self._is_cloud_provider(name) and not consent:
            raise CloudConsentError(
                f"Cloud inference not enabled. Set ALLOW_CLOUD_INFERENCE=true "
                f"to use {name.value}. Data sent to cloud providers may be used "
                f"per their terms of service."
            )
        if request is not None and request.contains_code_context and self._is_cloud_provider(name):
            code_consent = (
                request.allow_cloud_code_context
                if request.allow_cloud_code_context is not None
                else self._settings.allow_cloud_code_context
            )
            if not code_consent:
                raise CloudConsentError(
                    f"Cloud code context sharing not enabled (ALLOW_CLOUD_CODE_CONTEXT=false) for {name.value}."
                )
        provider_obj = self._providers.get(name)
        is_paid_call = (
            getattr(request, "requires_paid_provider", False) is True
            or getattr(provider_obj, "is_paid", False) is True
        )
        if is_paid_call and self._is_cloud_provider(name):
            paid_consent = (
                request.allow_paid_providers
                if request is not None and getattr(request, "allow_paid_providers", None) is not None
                else getattr(self._settings, "allow_paid_providers", False)
            )
            if not paid_consent:
                raise CloudConsentError(
                    f"Paid provider execution blocked (ALLOW_PAID_PROVIDERS=false) for {name.value}."
                )

    def _get_ordered_providers(self, request: InferenceRequest | None = None) -> list[ProviderName]:
        """Get providers in order, respecting per-request order and concurrency-isolated stickiness."""
        if request is not None and request.provider_order:
            order: list[ProviderName] = []
            for p_str in request.provider_order:
                try:
                    p_enum = ProviderName(p_str)
                    if p_enum not in order:
                        order.append(p_enum)
                except ValueError:
                    continue
            if not order:
                order = list(self._settings.model_provider_order)
        else:
            order = list(self._settings.model_provider_order)

        # Sticky provider scoped to run_id when supplied, else legacy instance stickiness.
        # Never promote local Ollama fallback ahead of cloud fallbacks when caller
        # explicitly requests a primary cloud provider or explicit cloud cascade order.
        sticky = (
            self._run_sticky.get(request.run_id)
            if request is not None and request.run_id
            else self._sticky_provider
        )
        explicit_pref = getattr(request, "provider", None) if request is not None else None
        if sticky and sticky in order:
            if not (sticky == ProviderName.OLLAMA and explicit_pref and explicit_pref != sticky.value):
                order.remove(sticky)
                order.insert(0, sticky)

        return order

    async def complete(self, request: InferenceRequest) -> InferenceResponse:
        """Route an inference request through the provider cascade.

        Implements:
        - Concurrency-safe run-level stickiness (§5.6)
        - Persistent circuit breaker checks across tasks
        - Per-request immutable cloud consent & provider order overrides
        - Bounded retry on retryable errors
        - Failover on eligible errors
        - Direct surfacing of non-failover errors
        """
        providers = self._get_ordered_providers(request)

        # If request explicitly specifies a preferred provider, prioritize it
        if request.provider:
            try:
                preferred_enum = ProviderName(request.provider)
                if getattr(request, "strict_provider", False):
                    providers = [preferred_enum]
                elif preferred_enum in providers:
                    providers.remove(preferred_enum)
                    providers.insert(0, preferred_enum)
                else:
                    providers.insert(0, preferred_enum)
            except ValueError:
                pass

        primary_provider = providers[0]
        primary_provider_name = request.provider or primary_provider.value
        primary_model = request.model or self._providers[primary_provider].model_id
        provider_attempts: list[dict[str, Any]] = []
        hook = getattr(request, "telemetry_hook", None)

        def _emit_telemetry(payload: dict[str, Any]) -> None:
            if callable(hook):
                try:
                    hook(payload)
                except Exception:
                    pass

        _emit_telemetry({
            "event": "gateway_routing",
            "requested_provider": primary_provider_name,
            "requested_model": primary_model,
            "provider_order": [p.value for p in providers],
        })

        last_error: Exception | None = None
        primary_error: Exception | None = None
        provider_failures: list[str] = []

        for provider_name in providers:
            provider = self._providers[provider_name]
            breaker = self._circuit_breakers[provider_name]

            # Check configuration for specific model or default provider model
            if provider_name == ProviderName.GROQ and request.model:
                req_m_lower = request.model.lower()
                is_groq_specific = (
                    provider.is_configured_for_model(request.model)
                    if ("/" in request.model or "qwen3.8" in req_m_lower or "gpt-oss" in req_m_lower)
                    else None
                )
                if is_groq_specific is False:
                    logger.debug("Skipping %s for model %s: not configured", provider_name.value, request.model)
                    err = ProviderUnavailableError(
                        f"Groq credentials for model '{request.model}' not configured",
                        provider=provider_name.value,
                    )
                    last_error = err
                    if provider_name == primary_provider:
                        primary_error = err
                    provider_failures.append(f"{provider_name.value}: credentials missing")
                    # Only fail hard when Groq (or specifically Groq Qwen3.8) was explicitly requested
                    is_groq_qwen = "qwen3.8" in req_m_lower or req_m_lower.startswith("qwen/")
                    if request.provider == "groq" or (provider_name == primary_provider and is_groq_qwen):
                        raise ProviderAuthError(
                            f"GROQ_QWEN_API_KEY is not configured for model '{request.model}'. Please configure it in .env",
                            provider=provider_name.value,
                        )
                    continue
                if is_groq_specific is None and not provider.is_configured():
                    logger.debug("Skipping %s: not configured", provider_name.value)
                    continue
            elif not provider.is_configured():
                logger.debug("Skipping %s: not configured", provider_name.value)
                continue

            # Skip if circuit breaker is open (single-probe guard in HALF_OPEN)
            if hasattr(breaker, "try_acquire"):
                if not breaker.try_acquire():
                    logger.debug("Skipping %s: circuit breaker open/probing", provider_name.value)
                    err = ProviderUnavailableError(
                        f"Provider '{provider_name.value}' temporarily paused after repeated failures",
                        provider=provider_name.value,
                    )
                    last_error = err
                    if provider_name == primary_provider and primary_error is None:
                        primary_error = err
                    provider_failures.append(f"{provider_name.value}: circuit open")
                    skip_entry = {
                        "attempt_id": f"att-{uuid.uuid4().hex[:10]}",
                        "attempt_order": len(provider_attempts) + 1,
                        "provider": provider_name.value,
                        "model": request.model or provider.model_id,
                        "status": "skipped",
                        "duration_ms": 0.0,
                        "error_category": "skip",
                        "error_type": "CircuitBreakerOpen",
                        "http_status": None,
                        "rate_limit": None,
                    }
                    provider_attempts.append(skip_entry)
                    _emit_telemetry({
                        "event": "provider_attempt_skipped",
                        "provider": provider_name.value,
                        "model": skip_entry["model"],
                        "reason": "circuit_breaker_open",
                        "attempts": list(provider_attempts),
                    })
                    continue
            elif not breaker.is_available:
                logger.debug("Skipping %s: circuit breaker open", provider_name.value)
                continue

            # Check cloud consent
            try:
                self._check_cloud_consent(provider_name, request)
            except CloudConsentError as consent_err:
                logger.debug("Skipping %s: cloud consent not given", provider_name.value)
                if getattr(request, "strict_provider", False):
                    raise
                if provider_name == primary_provider and primary_error is None:
                    primary_error = consent_err
                provider_failures.append(f"{provider_name.value}: cloud disabled")
                continue

            # Adjust model ID if failover to a provider with a different model family
            req_model = request.model
            if req_model:
                if provider_name == ProviderName.GROQ:
                    req_m_lower = req_model.lower()
                    if not ("/" in req_model or "qwen3.8" in req_m_lower or "gpt-oss" in req_m_lower):
                        req_model = (
                            self._settings.groq_model
                            if provider.is_configured_for_model(self._settings.groq_model)
                            else self._settings.groq_qwen_model
                        )
                elif provider_name == ProviderName.GEMINI:
                    if not req_model.lower().startswith("gemini"):
                        req_model = self._settings.gemini_model
                elif provider_name == ProviderName.OLLAMA:
                    if req_model != self._settings.ollama_model and not req_model.lower().startswith("qwen2.5"):
                        req_model = self._settings.ollama_model
            elif provider_name == ProviderName.GROQ:
                req_model = (
                    self._settings.groq_model
                    if provider.is_configured_for_model(self._settings.groq_model)
                    else self._settings.groq_qwen_model
                )
            elif provider_name == ProviderName.GEMINI:
                req_model = self._settings.gemini_model
            elif provider_name == ProviderName.OLLAMA:
                req_model = self._settings.ollama_model

            # Respect active long quota cooldowns: switch to non-cooled Gemini fallback or skip cooled provider cleanly
            cooldown_rem = self._is_model_in_cooldown(provider_name.value, req_model)
            if cooldown_rem is not None:
                if (
                    provider_name == ProviderName.GEMINI
                    and not getattr(request, "strict_provider", False)
                ):
                    alt_gem = str(
                        getattr(self._settings, "gemini_fallback_model", "gemini-3.1-flash-lite") or ""
                    ).strip()
                    if alt_gem and alt_gem != req_model and self._is_model_in_cooldown("gemini", alt_gem) is None:
                        provider_attempts.append({
                            "attempt_id": f"att-{uuid.uuid4().hex[:10]}",
                            "attempt_order": len(provider_attempts) + 1,
                            "provider": "gemini",
                            "model": req_model,
                            "status": "skipped",
                            "duration_ms": 0.0,
                            "error_category": "failover",
                            "error_type": "QuotaCooldownActive",
                            "http_status": 429,
                            "rate_limit": {"retry_after_seconds": round(cooldown_rem, 1)},
                        })
                        req_model = alt_gem
                        cooldown_rem = None
                if cooldown_rem is not None:
                    cooldown_err = ProviderQuotaError(
                        f"Provider '{provider_name.value}' ({req_model}) in quota cooldown for {cooldown_rem:.0f}s",
                        provider=provider_name.value,
                        retry_after_seconds=cooldown_rem,
                        is_retryable=False,
                        http_status=429,
                    )
                    last_error = cooldown_err
                    if provider_name == primary_provider and primary_error is None:
                        primary_error = cooldown_err
                    provider_failures.append(f"{provider_name.value}/{req_model}: quota cooldown")
                    skip_entry = {
                        "attempt_id": f"att-{uuid.uuid4().hex[:10]}",
                        "attempt_order": len(provider_attempts) + 1,
                        "provider": provider_name.value,
                        "model": req_model,
                        "status": "skipped",
                        "duration_ms": 0.0,
                        "error_category": "failover",
                        "error_type": "QuotaCooldownActive",
                        "http_status": 429,
                        "rate_limit": {"retry_after_seconds": round(cooldown_rem, 1)},
                    }
                    provider_attempts.append(skip_entry)
                    _emit_telemetry({
                        "event": "provider_attempt_skipped",
                        "provider": provider_name.value,
                        "model": req_model,
                        "reason": "quota_cooldown",
                        "attempts": list(provider_attempts),
                    })
                    continue

            # Determine provider-specific timeout (map first, then explicit pin, then settings)
            provider_timeouts = getattr(request, "provider_timeouts", None)
            req_timeout: float | None
            if isinstance(provider_timeouts, dict) and provider_name.value in provider_timeouts:
                req_timeout = float(provider_timeouts[provider_name.value])
            else:
                pinned_timeout = getattr(request, "timeout_seconds", None)
                if pinned_timeout is not None:
                    req_timeout = float(pinned_timeout)
                elif hasattr(self._settings, "get_provider_timeout"):
                    req_timeout = float(self._settings.get_provider_timeout(provider_name.value))
                else:
                    req_timeout = None

            effective_request = request.model_copy(
                update={
                    "model": req_model,
                    "provider": provider_name.value,
                    "timeout_seconds": req_timeout,
                }
            )
            if hook is not None:
                effective_request.telemetry_hook = hook
            cancel_evt = getattr(request, "cancel_event", None)
            if cancel_evt is not None:
                effective_request.cancel_event = cancel_evt

            # Attempt the request with bounded retry (and intra-provider verified alternate model fallback)
            try:
                try:
                    response, attempts_for_provider = await self._attempt_with_retry(
                        provider,
                        breaker,
                        effective_request,
                        attempt_offset=len(provider_attempts),
                        prior_attempts=provider_attempts,
                        telemetry_hook=hook,
                    )
                except ProviderError as first_err:
                    alt_model: str | None = None
                    if provider_name == ProviderName.GROQ and (
                        getattr(first_err, "http_status", None) == 413
                        or (
                            isinstance(first_err, ProviderResponseError)
                            and getattr(first_err, "http_status", None) == 400
                            and "schema mismatch" in str(first_err).lower()
                        )
                    ):
                        candidate = str(getattr(self._settings, "groq_fallback_model", "openai/gpt-oss-20b") or "").strip()
                        if (
                            candidate
                            and candidate != req_model
                            and provider.is_configured_for_model(candidate)
                            and self._is_model_in_cooldown("groq", candidate) is None
                        ):
                            alt_model = candidate
                    elif provider_name == ProviderName.GEMINI and isinstance(
                        first_err, (ProviderTransientError, ProviderUnavailableError, ProviderQuotaError)
                    ):
                        err_scope = (getattr(first_err, "rate_limit", None) or {}).get("quota_scope")
                        if err_scope != "project_quota":
                            candidate = str(
                                getattr(self._settings, "gemini_fallback_model", "gemini-3.1-flash-lite") or ""
                            ).strip()
                            if (
                                candidate
                                and candidate != req_model
                                and self._is_model_in_cooldown("gemini", candidate) is None
                            ):
                                alt_model = candidate

                    if not alt_model or getattr(request, "strict_provider", False):
                        raise

                    attempts_from_first = getattr(first_err, "_provider_attempts", None)
                    if isinstance(attempts_from_first, list):
                        provider_attempts.extend(attempts_from_first)

                    logger.info(
                        "Provider %s model '%s' failed (%s) — trying alternate model '%s'",
                        provider_name.value,
                        req_model,
                        type(first_err).__name__,
                        alt_model,
                    )
                    provider_failures.append(f"{provider_name.value}/{req_model}: {first_err}")
                    alt_request = effective_request.model_copy(update={"model": alt_model})
                    if hook is not None:
                        alt_request.telemetry_hook = hook
                    if cancel_evt is not None:
                        alt_request.cancel_event = cancel_evt
                    response, attempts_for_provider = await self._attempt_with_retry(
                        provider,
                        breaker,
                        alt_request,
                        attempt_offset=len(provider_attempts),
                        prior_attempts=provider_attempts,
                        telemetry_hook=hook,
                    )
                provider_attempts.extend(attempts_for_provider)

                # Success — establish stickiness and record requested vs actual model identity
                response.requested_provider = primary_provider_name
                response.requested_model = primary_model
                response.provider_attempts = list(provider_attempts)
                if attempts_for_provider:
                    response.attempt_id = attempts_for_provider[-1].get("attempt_id")

                if provider_name.value != primary_provider_name or (request.model and response.model != request.model):
                    response.fallback_used = True
                    if not response.fallback_reason:
                        root_cause = primary_error or last_error or "unavailable"
                        if len(provider_failures) > 1:
                            extra = "; ".join(provider_failures)
                            response.fallback_reason = (
                                f"Failover from {primary_provider_name} ({primary_model}): {root_cause} [{extra}]"
                            )
                        else:
                            response.fallback_reason = (
                                f"Failover from {primary_provider_name} ({primary_model}): {root_cause}"
                            )
                elif not response.fallback_used:
                    response.fallback_used = False
                    response.fallback_reason = None

                prev_sticky = (
                    self._run_sticky.get(request.run_id)
                    if request.run_id
                    else self._sticky_provider
                )
                if prev_sticky != provider_name:
                    from_name = prev_sticky.value if prev_sticky is not None else providers[0].value
                    if from_name != provider_name.value:
                        self._switch_events.append({
                            "from": from_name,
                            "to": provider_name.value,
                            "reason": f"failover from {from_name}",
                        })
                        if len(self._switch_events) > 100:
                            del self._switch_events[:-100]
                    if request.run_id:
                        self._run_sticky[request.run_id] = provider_name
                        if len(self._run_sticky) > 200:
                            oldest_key = next(iter(self._run_sticky))
                            self._run_sticky.pop(oldest_key, None)
                    else:
                        self._sticky_provider = provider_name

                breaker.record_success()
                return response

            except ProviderError as e:
                attempts_from_err = getattr(e, "_provider_attempts", None)
                if isinstance(attempts_from_err, list):
                    provider_attempts.extend(attempts_from_err)
                last_error = e
                if provider_name == primary_provider and primary_error is None:
                    primary_error = e
                classified = classify_error(e)
                provider_failures.append(f"{provider_name.value}: {e}")

                if classified.action == ErrorAction.SURFACE:
                    # Safety refusals and non-failover application/policy errors must NEVER fail over
                    setattr(e, "_provider_attempts", provider_attempts)
                    raise

                # Do not trip long circuit-breaker lockouts on per-minute rate limits
                retry_sec = getattr(e, "retry_after_seconds", None)
                is_short_rate_limit = (
                    isinstance(e, ProviderQuotaError)
                    and retry_sec is not None
                    and retry_sec <= 65.0
                )
                if not is_short_rate_limit:
                    breaker.record_failure()

                logger.info(
                    "Provider %s failed (%s): %s — trying next",
                    provider_name.value,
                    classified.action.value,
                    classified.reason,
                )
                continue

            except Exception as e:
                last_error = e
                if provider_name == primary_provider and primary_error is None:
                    primary_error = e
                provider_failures.append(f"{provider_name.value}: {type(e).__name__}")
                breaker.record_failure()
                logger.warning(
                    "Unexpected error from %s: %s — trying next",
                    provider_name.value,
                    type(e).__name__,
                )
                continue

        # All providers exhausted
        if last_error:
            exhausted = ProviderUnavailableError(
                f"All providers exhausted. Last error: {last_error}",
                provider="gateway",
                http_status=getattr(last_error, "http_status", None),
                rate_limit=getattr(last_error, "rate_limit", None),
            )
            setattr(exhausted, "_provider_attempts", provider_attempts)
            raise exhausted
        if isinstance(primary_error, CloudConsentError):
            raise primary_error
        no_prov = ProviderUnavailableError(
            "No configured providers available. Run 'torq doctor' to check setup.",
            provider="gateway",
        )
        setattr(no_prov, "_provider_attempts", provider_attempts)
        raise no_prov

    async def _attempt_with_retry(
        self,
        provider: BaseProvider,
        breaker: CircuitBreaker,
        request: InferenceRequest,
        *,
        attempt_offset: int = 0,
        prior_attempts: Sequence[dict[str, Any]] | None = None,
        telemetry_hook: Any | None = None,
    ) -> tuple[InferenceResponse, list[dict[str, Any]]]:
        """Attempt a request with bounded retry on retryable errors."""
        raw_cap = getattr(self._settings, "max_model_retry_attempts", 3)
        max_cap = int(3 if raw_cap is None else raw_cap)
        last_error: Exception | None = None
        attempts: list[dict[str, Any]] = []

        attempt = 0
        cancel_evt = getattr(request, "cancel_event", None)
        while True:
            if cancel_evt is not None and cancel_evt.is_set():
                raise asyncio.CancelledError(
                    f"Inference request cancelled prior to attempt on {provider.name}"
                )
            attempt_id = f"att-{uuid.uuid4().hex[:10]}"
            attempt_order = attempt_offset + len(attempts) + 1
            if callable(telemetry_hook):
                try:
                    telemetry_hook({
                        "event": "provider_attempt_started",
                        "attempt_id": attempt_id,
                        "attempt_order": attempt_order,
                        "provider": provider.name,
                        "model": request.model or provider.model_id,
                    })
                except Exception:
                    pass
            started = time.monotonic()
            try:
                per_attempt_timeout = getattr(request, "timeout_seconds", None)
                if per_attempt_timeout is not None and float(per_attempt_timeout) > 0:
                    try:
                        response = await asyncio.wait_for(
                            provider.complete(request),
                            timeout=float(per_attempt_timeout),
                        )
                    except (asyncio.TimeoutError, TimeoutError) as timeout_exc:
                        raise ProviderTransientError(
                            f"{provider.name} request exceeded timeout of {float(per_attempt_timeout):g}s",
                            provider=provider.name,
                            http_status=408,
                        ) from timeout_exc
                else:
                    response = await provider.complete(request)
                attempts.append({
                    "attempt_id": attempt_id,
                    "attempt_order": attempt_order,
                    "provider": provider.name,
                    "model": response.model or request.model or provider.model_id,
                    "status": "succeeded",
                    "duration_ms": round((time.monotonic() - started) * 1000.0, 2),
                    "http_status": (response.rate_limit or {}).get("http_status", 200),
                    "rate_limit": response.rate_limit,
                })
                if isinstance(response.rate_limit, dict) and response.rate_limit:
                    self._provider_quota[provider.name] = {
                        "provider": provider.name,
                        "model": response.model or request.model or provider.model_id,
                        "status": "ok",
                        "http_status": response.rate_limit.get("http_status", 200),
                        "rate_limit": dict(response.rate_limit),
                        "updated_at": time.time(),
                    }
                if callable(telemetry_hook):
                    try:
                        telemetry_hook({
                            "event": "provider_attempt_succeeded",
                            "attempt_id": attempt_id,
                            "attempt_order": attempt_order,
                            "provider": provider.name,
                            "model": response.model or request.model or provider.model_id,
                            "rate_limit": response.rate_limit,
                            "attempts": [*(prior_attempts or []), *attempts],
                        })
                    except Exception:
                        pass
                return response, attempts
            except ProviderError as e:
                classified = classify_error(e)
                allowed_retries = min(classified.max_retries, max_cap) if classified.max_retries > 0 else 0
                attempts.append({
                    "attempt_id": attempt_id,
                    "attempt_order": attempt_order,
                    "provider": provider.name,
                    "model": request.model or provider.model_id,
                    "status": "failed",
                    "duration_ms": round((time.monotonic() - started) * 1000.0, 2),
                    "error_category": classified.action.value,
                    "error_type": type(e).__name__,
                    "http_status": getattr(e, "http_status", None),
                    "rate_limit": getattr(e, "rate_limit", None),
                })
                err_rl = getattr(e, "rate_limit", None)
                err_status = getattr(e, "http_status", None)
                if (isinstance(err_rl, dict) and err_rl) or err_status in (413, 429):
                    failed_model = request.model or provider.model_id
                    retry_sec_err = getattr(e, "retry_after_seconds", None)
                    self._record_model_cooldown(provider.name, failed_model, retry_sec_err)
                    self._provider_quota[provider.name] = {
                        "provider": provider.name,
                        "model": failed_model,
                        "status": classified.action.value,
                        "http_status": err_status,
                        "rate_limit": dict(err_rl) if isinstance(err_rl, dict) else {},
                        "retry_after_seconds": retry_sec_err,
                        "updated_at": time.time(),
                    }
                if callable(telemetry_hook):
                    try:
                        telemetry_hook({
                            "event": "provider_attempt_failed",
                            "attempt_id": attempt_id,
                            "attempt_order": attempt_order,
                            "provider": provider.name,
                            "model": request.model or provider.model_id,
                            "error_category": classified.action.value,
                            "error_type": type(e).__name__,
                            "http_status": getattr(e, "http_status", None),
                            "rate_limit": getattr(e, "rate_limit", None),
                            "attempts": [*(prior_attempts or []), *attempts],
                        })
                    except Exception:
                        pass

                if getattr(e, "http_status", None) == 408:
                    # Do not repeat full multi-minute hangs on the same timed-out model
                    allowed_retries = 0

                if classified.action == ErrorAction.RETRY and attempt < allowed_retries:
                    # Bounded retry with backoff or explicit retry-after header
                    retry_after = getattr(e, "retry_after_seconds", None)
                    if retry_after and retry_after > 65.0:
                        # Long quota lockout (e.g. TPD / daily limit exceeded) — do not sleep; failover immediately
                        setattr(e, "_provider_attempts", attempts)
                        raise
                    if isinstance(e, ProviderQuotaError):
                        wait = min(max(float(retry_after or 2.0) + 0.5, 1.5), 66.0)
                        allowed_retries = min(allowed_retries, 2)
                    elif retry_after and retry_after > 0:
                        wait = retry_after
                    else:
                        base_wait = min(2 ** attempt, 5)
                        wait = base_wait + random.uniform(0.0, min(0.35, base_wait * 0.25))  # noqa: S311
                    logger.info(
                        "Retrying %s (attempt %d/%d) after %.1fs: %s",
                        provider.name,
                        attempt + 1,
                        allowed_retries,
                        wait,
                        classified.reason,
                    )
                    if cancel_evt is not None:
                        if cancel_evt.is_set():
                            raise asyncio.CancelledError(
                                f"Inference cancelled during backoff for {provider.name}"
                            )
                        try:
                            await asyncio.wait_for(cancel_evt.wait(), timeout=wait)
                            raise asyncio.CancelledError(
                                f"Inference cancelled during backoff for {provider.name}"
                            )
                        except TimeoutError:
                            pass
                    else:
                        await asyncio.sleep(wait)
                    last_error = e
                    attempt += 1
                    continue

                # Not retryable or retries exhausted — propagate for failover
                setattr(e, "_provider_attempts", attempts)
                raise

        # Should not reach here, but satisfy type checker
        if last_error:
            setattr(last_error, "_provider_attempts", attempts)
            raise last_error
        exhausted_retry = ProviderUnavailableError(
            f"Retry exhausted for {provider.name}", provider=provider.name
        )
        setattr(exhausted_retry, "_provider_attempts", attempts)
        raise exhausted_retry

    async def health_check_all(self) -> dict[str, dict[str, Any]]:
        """Check health of all providers. Used by `torq doctor`."""
        results: dict[str, dict[str, Any]] = {}

        for name, provider in self._providers.items():
            breaker = self._circuit_breakers[name]
            health = await provider.health_check()

            results[name.value] = {
                "configured": provider.is_configured(),
                "health": health.value,
                "model": provider.model_id,
                "circuit_breaker": breaker.get_status(),
                "is_cloud": self._is_cloud_provider(name),
                "cloud_consent": (
                    self._settings.allow_cloud_inference
                    if self._is_cloud_provider(name)
                    else "n/a"
                ),
            }

        return results

    def get_provider_quota_snapshot(self) -> dict[str, dict[str, Any]]:
        """Return shallow-copied snapshot of real observed rate-limit headers per provider."""
        return {
            k: {
                **v,
                "rate_limit": dict(v.get("rate_limit", {}) or {}),
            }
            for k, v in self._provider_quota.items()
        }

    def get_status(self) -> dict[str, Any]:
        """Safe status for display."""
        return {
            "active_provider": self._sticky_provider.value if self._sticky_provider else None,
            "provider_order": [p.value for p in self._settings.model_provider_order],
            "cloud_inference_enabled": self._settings.allow_cloud_inference,
            "cloud_code_context_enabled": self._settings.allow_cloud_code_context,
            "switch_events": self._switch_events,
            "provider_quota": self.get_provider_quota_snapshot(),
            "circuit_breakers": {
                name.value: breaker.get_status()
                for name, breaker in self._circuit_breakers.items()
            },
        }

    def release_run(self, run_id: str) -> None:
        """Clear run-scoped stickiness once a task completes without touching circuit breakers."""
        self._run_sticky.pop(run_id, None)

    def reset_sticky(self) -> None:
        """Reset provider stickiness (e.g. for a new run)."""
        self._sticky_provider = None
        self._run_sticky.clear()

    def reset_all(self) -> None:
        """Reset all state including circuit breakers."""
        self._sticky_provider = None
        self._run_sticky.clear()
        self._switch_events.clear()
        self._model_cooldowns.clear()
        self._provider_quota.clear()
        for breaker in self._circuit_breakers.values():
            breaker.reset()

    async def aclose(self) -> None:
        """Close all underlying provider clients cleanly during shutdown."""
        for provider in self._providers.values():
            aclose_fn = getattr(provider, "aclose", None)
            if callable(aclose_fn):
                try:
                    await aclose_fn()
                except Exception:
                    pass
