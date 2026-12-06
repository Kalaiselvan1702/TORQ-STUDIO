"""Phase 6 QA / Test Engineer specialist package."""

from torq_studio.agents.qa_engineer.agent import QAEngineerAgent
from torq_studio.agents.qa_engineer.definitions import (
    QA_ENGINEER_ALLOWED_TOOLS,
    build_qa_engineer_definition,
)
from torq_studio.agents.qa_engineer.prompts import (
    QA_ENGINEER_PROMPT_VERSION,
    QA_ENGINEER_SYSTEM_INSTRUCTIONS,
)

__all__ = [
    "QA_ENGINEER_ALLOWED_TOOLS",
    "QA_ENGINEER_PROMPT_VERSION",
    "QA_ENGINEER_SYSTEM_INSTRUCTIONS",
    "QAEngineerAgent",
    "build_qa_engineer_definition",
]
