"""Phase 6 Documentation specialist package."""

from torq_studio.agents.documentation.agent import DocumentationAgent
from torq_studio.agents.documentation.definitions import (
    DOCUMENTATION_ALLOWED_TOOLS,
    build_documentation_agent_definition,
)
from torq_studio.agents.documentation.prompts import (
    DOCUMENTATION_PROMPT_VERSION,
    DOCUMENTATION_SYSTEM_INSTRUCTIONS,
)

__all__ = [
    "DOCUMENTATION_ALLOWED_TOOLS",
    "DOCUMENTATION_PROMPT_VERSION",
    "DOCUMENTATION_SYSTEM_INSTRUCTIONS",
    "DocumentationAgent",
    "build_documentation_agent_definition",
]
