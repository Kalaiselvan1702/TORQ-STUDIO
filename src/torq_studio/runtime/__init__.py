"""Reusable agent execution runtime and contracts for TORQ STUDIO."""

from __future__ import annotations

from torq_studio.runtime.base_agent import BaseAgent
from torq_studio.runtime.budget import (
    BudgetExhaustedError,
    BudgetTracker,
    ExecutionBudget,
    ExecutionTimeoutError,
)
from torq_studio.runtime.context_builder import AgentContextBuilder
from torq_studio.runtime.contracts import (
    AgentContext,
    AgentContextItem,
    AgentDefinition,
    AgentErrorDetail,
    AgentExecutionEvent,
    AgentExecutionResult,
    AgentInvocation,
    AgentStatus,
    ModelPreference,
    ValidationResult,
    ValidationStatus,
)
from torq_studio.runtime.events import (
    EVENT_CONTEXT_PREPARED,
    EVENT_EXECUTION_CANCELLED,
    EVENT_EXECUTION_COMPLETED,
    EVENT_EXECUTION_FAILED,
    EVENT_EXECUTION_STARTED,
    EVENT_MODEL_REQUEST_STARTED,
    EVENT_OUTPUT_REPAIRED,
    EVENT_OUTPUT_VALIDATION_FAILED,
    EVENT_OUTPUT_VALIDATION_STARTED,
    EVENT_TOOL_CALL_COMPLETED,
    EVENT_TOOL_CALL_REQUESTED,
    StudioEventEmitter,
)
from torq_studio.runtime.executor import AgentExecutor, ExecutionCancelledError, ExecutorOutcome
from torq_studio.runtime.permissions import (
    ToolAuthorizationError,
    ToolAuthorizer,
    ToolPermissionProfile,
)
from torq_studio.runtime.registry import AgentRegistry, AgentRegistryError
from torq_studio.runtime.validator import StructuredOutputValidator, extract_json_payload

__all__ = [
    "EVENT_CONTEXT_PREPARED",
    "EVENT_EXECUTION_CANCELLED",
    "EVENT_EXECUTION_COMPLETED",
    "EVENT_EXECUTION_FAILED",
    "EVENT_EXECUTION_STARTED",
    "EVENT_MODEL_REQUEST_STARTED",
    "EVENT_OUTPUT_REPAIRED",
    "EVENT_OUTPUT_VALIDATION_FAILED",
    "EVENT_OUTPUT_VALIDATION_STARTED",
    "EVENT_TOOL_CALL_COMPLETED",
    "EVENT_TOOL_CALL_REQUESTED",
    "AgentContext",
    "AgentContextBuilder",
    "AgentContextItem",
    "AgentDefinition",
    "AgentErrorDetail",
    "AgentExecutionEvent",
    "AgentExecutionResult",
    "AgentExecutor",
    "AgentInvocation",
    "AgentRegistry",
    "AgentRegistryError",
    "AgentStatus",
    "BaseAgent",
    "BudgetExhaustedError",
    "BudgetTracker",
    "ExecutionBudget",
    "ExecutionCancelledError",
    "ExecutionTimeoutError",
    "ExecutorOutcome",
    "ModelPreference",
    "StructuredOutputValidator",
    "StudioEventEmitter",
    "ToolAuthorizationError",
    "ToolAuthorizer",
    "ToolPermissionProfile",
    "ValidationResult",
    "ValidationStatus",
    "extract_json_payload",
]
