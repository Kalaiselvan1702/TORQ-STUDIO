"""Unit and mocked regression tests for ASK-mode tool synthesis, Gemini multi-turn, and fallback."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from torq_code.agent.controller import (
    AgentController,
    _build_synthesis_messages,
    _extract_pure_json_report,
    _is_generic_ask_summary,
)
from torq_code.agent.memory import ExecutionMode
from torq_code.agent.state import EventType, RunPhase
from torq_code.config import ProviderName, Settings
from torq_code.errors import ProviderQuotaError, ProviderTransientError
from torq_code.gateway import (
    ConversationMessage,
    InferenceRequest,
    InferenceResponse,
    MessageRole,
    ResponseKind,
    ToolCallRequest,
)
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.providers.gemini_provider import GeminiProvider
from torq_code.tools.registry import create_default_registry


def _make_settings() -> Settings:
    return Settings(
        gemini_api_key="test-gemini-key",
        groq_api_key="test-groq-key",
        groq_qwen_api_key="test-groq-qwen-key",
        allow_cloud_inference=True,
        allow_cloud_code_context=True,
        model_provider_order=[ProviderName.GEMINI, ProviderName.GROQ, ProviderName.OLLAMA],
    )


def _create_disposable_project(root: Path) -> Path:
    proj = root / "sample_task_app"
    (proj / "app").mkdir(parents=True)
    (proj / "README.md").write_text(
        "# Task CLI\n\nA lightweight CLI task tracker.\nRun with: `python -m app.main`\n",
        encoding="utf-8",
    )
    (proj / "app" / "__init__.py").write_text('"""Task CLI package."""\n', encoding="utf-8")
    (proj / "app" / "storage.py").write_text(
        "def load_tasks() -> list[str]:\n    return ['write tests', 'ship fix']\n",
        encoding="utf-8",
    )
    (proj / "app" / "main.py").write_text(
        "from app.storage import load_tasks\n\ndef main() -> None:\n    for idx, t in enumerate(load_tasks(), 1):\n        print(f'{idx}. {t}')\n\nif __name__ == '__main__':\n    main()\n",
        encoding="utf-8",
    )
    return proj


def test_gemini_build_contents_preserves_thought_signature_and_function_name():
    provider = GeminiProvider(_make_settings())
    sig_bytes = b"sig-12345"
    sig_b64 = base64.b64encode(sig_bytes).decode("ascii")

    req = InferenceRequest(
        messages=[
            ConversationMessage(role=MessageRole.SYSTEM, content="sys"),
            ConversationMessage(role=MessageRole.USER, content="Explain project"),
            ConversationMessage(
                role=MessageRole.ASSISTANT,
                tool_calls=[
                    ToolCallRequest(
                        call_id="call_abc1",
                        name="get_project_structure",
                        arguments={},
                        thought_signature=sig_b64,
                    ),
                    ToolCallRequest(
                        call_id="call_abc2",
                        name="read_file",
                        arguments={"path": "README.md"},
                        thought_signature=sig_b64,
                    ),
                ],
            ),
            ConversationMessage(role=MessageRole.TOOL, tool_call_id="call_abc1", content="README.md"),
            ConversationMessage(role=MessageRole.TOOL, tool_call_id="call_abc2", content="# Task CLI"),
        ]
    )

    contents = provider._build_contents(req)
    assert len(contents) == 3  # user, model, grouped user(function_response x2)
    model_parts = contents[1]["parts"]
    assert len(model_parts) == 2
    assert model_parts[0]["function_call"]["name"] == "get_project_structure"
    assert model_parts[0]["thought_signature"] == sig_bytes

    resp_parts = contents[2]["parts"]
    assert len(resp_parts) == 2
    assert resp_parts[0]["function_response"]["name"] == "get_project_structure"
    assert resp_parts[1]["function_response"]["name"] == "read_file"


def test_extract_pure_json_report_preserves_markdown_with_json_snippets():
    markdown = (
        "### Summary\n\n"
        "The project uses a JSON schema:\n\n"
        "```json\n"
        '{"action": "tool_call", "tool_name": "read_file"}\n'
        "```\n\n"
        "Run `python -m app.main` to execute."
    )
    assert _extract_pure_json_report(markdown) is None
    assert _extract_pure_json_report('{"action": "final_response", "text": "Detailed walkthrough"}') == {
        "action": "final_response",
        "text": "Detailed walkthrough",
    }
    assert _is_generic_ask_summary("Codebase inspection complete. Files observed in workspace.")
    assert not _is_generic_ask_summary(markdown)


@pytest.mark.asyncio
async def test_ask_mode_synthesizes_when_iteration_limit_reached(tmp_path: Path):
    proj = _create_disposable_project(tmp_path)
    settings = _make_settings()
    gateway = ModelGateway(settings)
    registry = create_default_registry()

    captured_requests: list[InferenceRequest] = []

    async def fake_complete(req: InferenceRequest) -> InferenceResponse:
        captured_requests.append(req)
        if len(captured_requests) == 1:
            return InferenceResponse(
                provider="gemini",
                model="gemini-3.8-flash",
                requested_provider="gemini",
                requested_model="gemini-3.8-flash",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[ToolCallRequest(call_id="c1", name="get_project_structure", arguments={})],
            )
        if len(captured_requests) == 2:
            # Force another tool call on final loop iteration (max_iterations=2)
            return InferenceResponse(
                provider="gemini",
                model="gemini-3.8-flash",
                requested_provider="gemini",
                requested_model="gemini-3.8-flash",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[ToolCallRequest(call_id="c2", name="read_file", arguments={"path": "app/main.py"})],
            )
        # Third call must be synthesis with tools=None containing both observations!
        assert req.tools is None
        user_msg = req.messages[-1].content or ""
        assert "get_project_structure" in user_msg
        assert "app/main.py" in user_msg
        assert "from app.storage import load_tasks" in user_msg
        return InferenceResponse(
            provider="gemini",
            model="gemini-3.8-flash",
            requested_provider="gemini",
            requested_model="gemini-3.8-flash",
            kind=ResponseKind.FINAL,
            text="### Summary\n\n`sample_task_app` is a Python CLI task tracker whose entry point is `app/main.py` calling `load_tasks()` from `app/storage.py`.",
        )

    gateway.complete = fake_complete  # type: ignore[method-assign]
    controller = AgentController(settings=settings, gateway=gateway, registry=registry)
    state = await controller.execute_task(
        task="Explain this project folder.",
        workspace_root=str(proj),
        mode=ExecutionMode.ASK,
        max_iterations=2,
        requested_provider="gemini",
        requested_model="gemini-3.8-flash",
    )

    assert len(captured_requests) == 3
    assert state.phase == RunPhase.COMPLETED
    assert "app/main.py" in (state.final_report or "")
    assert not _is_generic_ask_summary(state.final_report)
    # RUN_COMPLETED should only appear after synthesis response
    event_types = [e.event_type for e in state.events]
    assert event_types[-1] == EventType.RUN_COMPLETED


@pytest.mark.asyncio
async def test_ask_mode_batch_tool_calls_and_mid_run_fallback(tmp_path: Path):
    proj = _create_disposable_project(tmp_path)
    settings = _make_settings()
    gateway = ModelGateway(settings)
    registry = create_default_registry()

    gemini_calls = 0

    async def gemini_complete(req: InferenceRequest) -> InferenceResponse:
        nonlocal gemini_calls
        gemini_calls += 1
        if gemini_calls == 1:
            return InferenceResponse(
                provider="gemini",
                model="gemini-3.8-flash",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[
                    ToolCallRequest(call_id="g1", name="read_file", arguments={"path": "app/main.py"}, thought_signature=base64.b64encode(b"sig1").decode()),
                    ToolCallRequest(call_id="g2", name="read_file", arguments={"path": "app/storage.py"}, thought_signature=base64.b64encode(b"sig2").decode()),
                ],
            )
        raise ProviderTransientError("Gemini simulated 503 unavailable", provider="gemini")

    groq_calls = 0

    async def groq_complete(req: InferenceRequest) -> InferenceResponse:
        nonlocal groq_calls
        groq_calls += 1
        # Verify BOTH tool observations reached Groq after Gemini failed over!
        tool_msgs = [m for m in req.messages if m.role == MessageRole.TOOL]
        assert len(tool_msgs) == 2
        assert "from app.storage import load_tasks" in (tool_msgs[0].content or "")
        assert "def load_tasks" in (tool_msgs[1].content or "")
        return InferenceResponse(
            provider="groq",
            model="openai/gpt-oss-120b",
            kind=ResponseKind.FINAL,
            text="### Summary\n\n`sample_task_app` reads tasks in `app/storage.py` and prints them in `app/main.py`.",
        )

    gateway._providers[ProviderName.GEMINI].complete = gemini_complete  # type: ignore[method-assign]
    gateway._providers[ProviderName.GROQ].complete = groq_complete  # type: ignore[method-assign]

    controller = AgentController(settings=settings, gateway=gateway, registry=registry)
    state = await controller.execute_task(
        task="Explain this project folder.",
        workspace_root=str(proj),
        mode=ExecutionMode.ASK,
        requested_provider="gemini",
        requested_model="gemini-3.8-flash",
    )

    assert groq_calls == 1
    assert state.phase == RunPhase.COMPLETED
    assert state.requested_provider == "gemini"
    assert state.requested_model == "gemini-3.8-flash"
    assert state.active_provider == "groq"
    assert state.active_model == "openai/gpt-oss-120b"
    assert state.fallback_used is True
    assert "app/storage.py" in (state.final_report or "")


@pytest.mark.asyncio
async def test_ask_mode_no_tools_question_works_directly(tmp_path: Path):
    proj = _create_disposable_project(tmp_path)
    settings = _make_settings()
    gateway = ModelGateway(settings)
    registry = create_default_registry()

    gateway.complete = AsyncMock(return_value=InferenceResponse(  # type: ignore[method-assign]
        provider="groq",
        model="qwen/qwen3.8-27b",
        requested_provider="groq",
        requested_model="qwen/qwen3.8-27b",
        kind=ResponseKind.FINAL,
        text="HTTP 404 indicates that the requested resource could not be found on the server.",
    ))

    controller = AgentController(settings=settings, gateway=gateway, registry=registry)
    state = await controller.execute_task(
        task="What does HTTP 404 mean?",
        workspace_root=str(proj),
        mode=ExecutionMode.ASK,
        requested_provider="groq",
        requested_model="qwen/qwen3.8-27b",
    )

    assert state.phase == RunPhase.COMPLETED
    assert "404" in (state.final_report or "")
    assert state.active_model == "qwen/qwen3.8-27b"
    assert state.fallback_used is False
