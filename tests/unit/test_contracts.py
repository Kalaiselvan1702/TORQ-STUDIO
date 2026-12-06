"""Unit tests for normalized gateway contracts."""

from torq_code.gateway import (
    ConversationMessage,
    InferenceRequest,
    InferenceResponse,
    MessageRole,
    ResponseKind,
    TokenUsage,
    ToolCallRequest,
    ToolDefinition,
    ToolResult,
)


class TestToolCallRequest:
    """Test tool call request contracts."""

    def test_auto_generates_call_id(self):
        tc = ToolCallRequest(name="read_file", arguments={"path": "test.py"})
        assert tc.call_id  # Should be auto-generated
        assert len(tc.call_id) == 8

    def test_explicit_call_id(self):
        tc = ToolCallRequest(call_id="abc123", name="read_file", arguments={})
        assert tc.call_id == "abc123"


class TestInferenceResponse:
    """Test inference response contract."""

    def test_has_tool_calls(self):
        resp = InferenceResponse(
            provider="gemini",
            model="gemini-3.8-flash",
            kind=ResponseKind.TOOL_CALLS,
            tool_calls=[ToolCallRequest(name="read_file", arguments={"path": "x.py"})],
        )
        assert resp.has_tool_calls

    def test_no_tool_calls(self):
        resp = InferenceResponse(
            provider="gemini",
            model="gemini-3.8-flash",
            kind=ResponseKind.FINAL,
            text="Done",
        )
        assert not resp.has_tool_calls

    def test_token_usage(self):
        usage = TokenUsage(prompt_tokens=100, completion_tokens=50, total_tokens=150)
        resp = InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text="Hello",
            usage=usage,
        )
        assert resp.usage.total_tokens == 150


class TestConversationMessage:
    """Test conversation message contract."""

    def test_system_message(self):
        msg = ConversationMessage(role=MessageRole.SYSTEM, content="You are TORQ CODE.")
        assert msg.role == MessageRole.SYSTEM

    def test_tool_message_with_id(self):
        msg = ConversationMessage(
            role=MessageRole.TOOL,
            content="file contents here",
            tool_call_id="abc123",
        )
        assert msg.tool_call_id == "abc123"


class TestToolDefinition:
    """Test tool definition contract."""

    def test_definition_schema(self):
        defn = ToolDefinition(
            name="read_file",
            description="Read a file",
            parameters={
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        )
        assert defn.name == "read_file"
        assert "path" in defn.parameters["properties"]


class TestToolResult:
    """Test tool result contract."""

    def test_success_result(self):
        result = ToolResult(
            call_id="abc",
            tool_name="read_file",
            success=True,
            output="file contents",
        )
        assert result.success
        assert not result.truncated

    def test_error_result(self):
        result = ToolResult(
            call_id="abc",
            tool_name="read_file",
            success=False,
            output="",
            error="file not found",
        )
        assert not result.success
        assert result.error
