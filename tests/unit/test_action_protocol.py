"""Unit tests for structured action protocol."""

import pytest

from torq_code.agent.action_protocol import (
    ActionType,
    ApprovalRequestAction,
    ClarificationAction,
    FinalResponseAction,
    ToolCallAction,
    parse_action_from_response,
)
from torq_code.errors import ActionValidationError
from torq_code.gateway import ToolCallRequest


def test_parse_native_tool_call():
    tool_calls = [
        ToolCallRequest(call_id="c1", name="read_file", arguments={"path": "foo.py"})
    ]
    action = parse_action_from_response("tool_calls", tool_calls=tool_calls)
    assert isinstance(action, ToolCallAction)
    assert action.action == ActionType.TOOL_CALL
    assert action.tool_name == "read_file"
    assert action.tool_arguments == {"path": "foo.py"}
    assert action.call_id == "c1"


def test_parse_json_tool_call_in_text():
    raw_json = '{"action": "tool_call", "tool_name": "list_files", "tool_arguments": {"path": "."}}'
    action = parse_action_from_response("final", text=raw_json)
    assert isinstance(action, ToolCallAction)
    assert action.tool_name == "list_files"


def test_parse_json_markdown_wrapped_tool_call():
    raw_json = '```json\n{"action": "tool_call", "tool_name": "list_files", "tool_arguments": {"path": "."}}\n```'
    action = parse_action_from_response("final", text=raw_json)
    assert isinstance(action, ToolCallAction)
    assert action.tool_name == "list_files"


def test_parse_final_response():
    text = "The task has been completed successfully."
    action = parse_action_from_response("final", text=text)
    assert isinstance(action, FinalResponseAction)
    assert action.action == ActionType.FINAL_RESPONSE
    assert action.summary == text


def test_parse_clarification_action():
    raw_json = '{"action": "clarification_needed", "question": "Which file should I update?"}'
    action = parse_action_from_response("final", text=raw_json)
    assert isinstance(action, ClarificationAction)
    assert action.question == "Which file should I update?"


def test_parse_approval_action():
    raw_json = '{"action": "approval_required", "operation": "overwrite", "target": "main.py", "reason": "Requires review"}'
    action = parse_action_from_response("final", text=raw_json)
    assert isinstance(action, ApprovalRequestAction)
    assert action.operation == "overwrite"
    assert action.target == "main.py"


def test_empty_response_raises_error():
    with pytest.raises(ActionValidationError):
        parse_action_from_response("final", text=None, tool_calls=None)


def test_parse_raw_action_as_tool_name_edit_file():
    """Verify raw JSON with action="edit_file" is correctly parsed as ToolCallAction."""
    raw_json = (
        '{"action": "edit_file", "tool_name": "edit_file", '
        '"tool_arguments": {"path": "calculator.py", "target": "def add(a, b):", "replacement": "def add(a, b):\\n    return a + b"}}'
    )
    action = parse_action_from_response("final", text=raw_json)
    assert isinstance(action, ToolCallAction)
    assert action.tool_name == "edit_file"
    assert action.tool_arguments["path"] == "calculator.py"
    assert "def add" in action.tool_arguments["target"]


def test_parse_action_as_tool_name_with_flat_arguments():
    """Verify JSON with tool name in action and flat parameters without nested tool_arguments."""
    raw_json = (
        '{"action": "create_file", "path": "calculator/operations.py", "content": "def add(a, b): return a + b"}'
    )
    action = parse_action_from_response("final", text=raw_json)
    assert isinstance(action, ToolCallAction)
    assert action.tool_name == "create_file"
    assert action.tool_arguments["path"] == "calculator/operations.py"
    assert "def add" in action.tool_arguments["content"]


def test_parse_tool_call_embedded_in_markdown_text():
    """Verify tool call extracted from markdown code fence amidst conversational text."""
    text = (
        "I will now update the calculator:\n"
        "```json\n"
        '{"action": "edit_file", "tool_arguments": {"path": "calculator.py", "target": "x", "replacement": "y"}}\n'
        "```\n"
        "Let me know if you need more changes."
    )
    action = parse_action_from_response("final", text=text)
    assert isinstance(action, ToolCallAction)
    assert action.tool_name == "edit_file"
    assert action.tool_arguments["path"] == "calculator.py"

