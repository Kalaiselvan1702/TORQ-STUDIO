"""Phase 6 Debugger specialist package."""

from torq_studio.agents.debugger.agent import DebuggerAgent
from torq_studio.agents.debugger.definitions import (
    DEBUGGER_ALLOWED_TOOLS,
    build_debugger_agent_definition,
)
from torq_studio.agents.debugger.prompts import (
    DEBUGGER_PROMPT_VERSION,
    DEBUGGER_SYSTEM_INSTRUCTIONS,
)

__all__ = [
    "DEBUGGER_ALLOWED_TOOLS",
    "DEBUGGER_PROMPT_VERSION",
    "DEBUGGER_SYSTEM_INSTRUCTIONS",
    "DebuggerAgent",
    "build_debugger_agent_definition",
]
