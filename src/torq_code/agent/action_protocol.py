"""Structured action protocol for TORQ CODE.

Normalizes model decisions into strongly typed, Pydantic-validated actions:
- ToolCallAction: Model wants to invoke a registered tool.
- FinalResponseAction: Model has completed the task and presents the final report.
- ClarificationAction: Model needs user clarification to proceed.
- ApprovalRequestAction: Model requires explicit human approval for a risky operation.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, Field

from torq_code.errors import ActionValidationError


class ActionType(str, Enum):
    """Supported structured action types."""

    TOOL_CALL = "tool_call"
    FINAL_RESPONSE = "final_response"
    CLARIFICATION_NEEDED = "clarification_needed"
    APPROVAL_REQUIRED = "approval_required"


class ToolCallAction(BaseModel):
    """Action representing a model request to run a tool."""

    action: Literal[ActionType.TOOL_CALL] = ActionType.TOOL_CALL
    call_id: Optional[str] = None
    tool_name: str
    tool_arguments: dict[str, Any] = Field(default_factory=dict)
    rationale: Optional[str] = None


class FinalResponseAction(BaseModel):
    """Action representing task completion with findings and artifacts."""

    action: Literal[ActionType.FINAL_RESPONSE] = ActionType.FINAL_RESPONSE
    summary: str
    details: Optional[str] = None
    artifacts_created: list[str] = Field(default_factory=list)


class ClarificationAction(BaseModel):
    """Action requesting clarification from the user."""

    action: Literal[ActionType.CLARIFICATION_NEEDED] = ActionType.CLARIFICATION_NEEDED
    question: str
    context: Optional[str] = None


class ApprovalRequestAction(BaseModel):
    """Action requiring user confirmation before executing a side-effecting action."""

    action: Literal[ActionType.APPROVAL_REQUIRED] = ActionType.APPROVAL_REQUIRED
    operation: str
    target: str
    diff_or_preview: Optional[str] = None
    reason: str


AgentAction = Union[
    ToolCallAction,
    FinalResponseAction,
    ClarificationAction,
    ApprovalRequestAction,
]


KNOWN_TOOL_NAMES = {
    "list_files",
    "get_project_structure",
    "read_file",
    "search_in_files",
    "search_files",
    "search_code",
    "create_file",
    "write_file",
    "edit_file",
    "apply_patch",
    "delete_file",
    "delete_directory",
    "delete_directory_recursive",
    "create_directory",
    "rename_file",
    "run_pytest",
    "run_python_compile",
}


def _extract_json_action(text: str) -> Optional[dict[str, Any]]:
    """Robustly extract structured action JSON from model output text.

    Handles:
    - Pure JSON: {"action": ...}
    - Markdown code fences: ```json ... ``` or ``` ... ```
    - Embedded JSON inside explanatory text
    """
    import json
    import re

    candidates: list[str] = []
    trimmed = text.strip()

    # 1. Check markdown fenced blocks
    for match in re.finditer(r"```(?:json)?\s*([\s\S]*?)\s*```", trimmed):
        candidates.append(match.group(1).strip())

    # 2. Check whole trimmed text
    candidates.append(trimmed)

    # 3. Check bracketed JSON objects inside the text
    for match in re.finditer(r"(\{[\s\S]*\})", trimmed):
        candidates.append(match.group(1).strip())

    for cand in candidates:
        if not (cand.startswith("{") and cand.endswith("}")):
            continue
        try:
            parsed = json.loads(cand)
            if isinstance(parsed, dict) and (
                "action" in parsed
                or "tool_name" in parsed
                or "tool" in parsed
                or "tool_arguments" in parsed
                or (parsed.get("name") in KNOWN_TOOL_NAMES)
            ):
                return parsed
        except Exception:
            continue
    return None


def parse_action_from_response(
    response_kind: str,
    text: Optional[str] = None,
    tool_calls: Optional[list[Any]] = None,
) -> AgentAction:
    """Parse and validate normalized model output into a typed AgentAction."""
    # 1. Native or normalized tool calls
    if tool_calls and len(tool_calls) > 0:
        first_call = tool_calls[0]
        if isinstance(first_call, dict):
            name = first_call.get("name")
            args = first_call.get("arguments", {})
            call_id = first_call.get("call_id")
        else:
            name = getattr(first_call, "name", None)
            args = getattr(first_call, "arguments", None)
            if args is None:
                args = {}
            call_id = getattr(first_call, "call_id", None)

        if not name:
            raise ActionValidationError("Tool call action missing tool name.")

        return ToolCallAction(
            call_id=call_id,
            tool_name=name,
            tool_arguments=args,
        )

    # 2. Check for text containing structured JSON actions
    if text:
        data = _extract_json_action(text)
        if data:
            action_kind = str(data.get("action", "")).strip()
            tool_name = (
                data.get("tool_name")
                or data.get("tool")
                or data.get("name")
                or (action_kind if action_kind in KNOWN_TOOL_NAMES else None)
            )

            # Check if this represents a tool call
            if action_kind == "tool_call" or (tool_name and tool_name in KNOWN_TOOL_NAMES) or "tool_arguments" in data:
                if not tool_name:
                    tool_name = action_kind

                args = next(
                    (data[k] for k in ("tool_arguments", "arguments", "args") if k in data and isinstance(data[k], dict)),
                    None,
                )
                if args is None:
                    args = {
                        k: v for k, v in data.items()
                        if k not in {"action", "tool_name", "tool", "name", "call_id", "rationale", "tool_arguments", "arguments", "args"}
                    }

                return ToolCallAction(
                    call_id=data.get("call_id"),
                    tool_name=tool_name,
                    tool_arguments=args,
                    rationale=data.get("rationale"),
                )
            elif action_kind == "final_response" or ("summary" in data and "action" not in data):
                return FinalResponseAction(
                    summary=data.get("summary") or data.get("text") or "Task completed.",
                    details=data.get("details"),
                    artifacts_created=data.get("artifacts_created", []),
                )
            elif action_kind == "clarification_needed":
                return ClarificationAction(
                    question=data.get("question") or data.get("text") or "",
                    context=data.get("context"),
                )
            elif action_kind == "approval_required":
                return ApprovalRequestAction(
                    operation=data.get("operation", "mutate"),
                    target=data.get("target", ""),
                    diff_or_preview=data.get("diff_or_preview"),
                    reason=data.get("reason", "Operation requires approval"),
                )

        return FinalResponseAction(summary=text)

    # 3. Empty response
    raise ActionValidationError("Model returned empty response without tool calls or text.")
