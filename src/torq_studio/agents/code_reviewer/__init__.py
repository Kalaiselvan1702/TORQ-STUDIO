"""Phase 6 Code Reviewer specialist package."""

from torq_studio.agents.code_reviewer.agent import CodeReviewerAgent
from torq_studio.agents.code_reviewer.definitions import (
    CODE_REVIEWER_ALLOWED_TOOLS,
    build_code_reviewer_definition,
)
from torq_studio.agents.code_reviewer.prompts import (
    CODE_REVIEWER_PROMPT_VERSION,
    CODE_REVIEWER_SYSTEM_INSTRUCTIONS,
)

__all__ = [
    "CODE_REVIEWER_ALLOWED_TOOLS",
    "CODE_REVIEWER_PROMPT_VERSION",
    "CODE_REVIEWER_SYSTEM_INSTRUCTIONS",
    "CodeReviewerAgent",
    "build_code_reviewer_definition",
]
