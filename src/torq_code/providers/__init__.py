"""Abstract base provider interface.

Every provider adapter (Gemini, Groq, Ollama) implements this interface.
The ModelGateway uses it to route requests without knowing provider details.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from torq_code.gateway import (
    InferenceRequest,
    InferenceResponse,
    ProviderHealth,
    ToolDefinition,
)


class BaseProvider(ABC):
    """Abstract provider adapter.

    Subclasses translate between TORQ's normalized contracts and
    their specific SDK types.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique provider identifier (e.g. 'gemini', 'groq', 'ollama')."""

    @property
    @abstractmethod
    def model_id(self) -> str:
        """Currently configured model ID."""

    @abstractmethod
    async def complete(self, request: InferenceRequest) -> InferenceResponse:
        """Send an inference request and return a normalized response.

        Raises:
            ProviderError subclasses for all provider-level failures.
        """

    @abstractmethod
    async def health_check(self) -> ProviderHealth:
        """Non-destructive health check.

        Should use minimal tokens/quota. Returns current health state.
        """

    @abstractmethod
    def is_configured(self) -> bool:
        """Whether this provider has the minimum required configuration."""

    def translate_tools(self, tools: list[ToolDefinition]) -> object:
        """Translate TORQ tool definitions to provider-specific format.

        Default implementation returns the raw definitions.
        Providers with native function-calling override this.
        """
        return tools
