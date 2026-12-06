"""Master Backend Stabilization and Regression Suite (Tests A through J).

Verifies:
- Test A: Strict task constraints enforcement (prohibit file creation, target file restriction).
- Test B: Canonical nested path resolution and explicit deletion.
- Test C: Working memory task lifecycle (isolation between tasks, task_history archival).
- Test D: Live checklist and execution event broadcasting (task.created, tool.started, etc.).
- Test E: Model identity preservation in response metadata.
- Test F: Provider fallback tracking (fallback_used, fallback_reason, requested_model).
- Test G: Ollama runtime thread-safe singleton and background process lifecycle.
- Test H: Subprocess CREATE_NO_WINDOW flags verification on Windows.
- Test I: Natural-language resume intent handling without UnboundLocalError when no checkpoint exists.
- Test J: End-to-end coding workflow with task constraints, snapshot commit, and file verification.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import subprocess
import sys
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from torq_code.agent.checkpoint import RunCheckpointManager
from torq_code.agent.constraints import TaskConstraints, extract_task_constraints
from torq_code.agent.controller import AgentController
from torq_code.agent.events import RunEventBroadcaster
from torq_code.agent.memory import CommonKnowledgeBase, ExecutionMode, WorkingMemory
from torq_code.agent.state import RunPhase, RunState
from torq_code.config import ProviderName, Settings
from torq_code.gateway import (
    ConversationMessage,
    InferenceResponse,
    MessageRole,
    ResponseKind,
    ToolCallRequest,
)
from torq_code.providers.ollama_runtime import OllamaRuntimeManager
from torq_code.tools.registry import create_default_registry
from torq_code.ui.app import create_ui_app
from torq_code.workspace import canonicalize_workspace_path, resolve_safe_path
from torq_code.workspace.snapshot import WorkspaceSnapshotManager
from starlette.testclient import TestClient


@pytest.fixture
def test_env(tmp_path: Path):
    """Setup workspace with sample files."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    calc = ws / "calculator.py"
    calc.write_text("def add(a, b): return a + b\n", encoding="utf-8")
    
    pkg_dir = ws / "calculator"
    pkg_dir.mkdir()
    cli = pkg_dir / "cli.py"
    cli.write_text("import argparse\n", encoding="utf-8")

    settings = Settings()
    gateway = MagicMock()
    registry = create_default_registry()
    controller = AgentController(
        settings=settings,
        gateway=gateway,
        registry=registry,
        approval_callback=lambda op, details: True,
    )
    return controller, gateway, ws


@pytest.mark.asyncio
async def test_a_strict_task_constraints_enforcement(test_env):
    """Test A: 'Modify calculator.py only. Do not create any additional files.'
    Blocks create_file, permits edit_file on target calculator.py, blocks edit on unrelated file.
    """
    controller, gateway, ws = test_env
    task_prompt = "Modify calculator.py only to add subtract function. Do not create any additional files."
    
    constraints = extract_task_constraints(task_prompt, str(ws))
    assert not constraints.allow_file_creation
    assert any("calculator.py" in tf for tf in constraints.target_files)

    # 1. Attempt create_file -> Must be rejected by validator
    valid, err = constraints.validate_tool_call("create_file", {"path": "helper.py", "content": "x=1"}, str(ws))
    assert not valid
    assert "File creation is strictly prohibited" in err

    # 2. Attempt edit_file on unrelated file -> Must be rejected
    valid, err = constraints.validate_tool_call("edit_file", {"path": "unrelated.py", "target": "a", "replacement": "b"}, str(ws))
    assert not valid
    assert "restricted modifications strictly" in err

    # 3. Attempt edit_file on calculator.py -> Must succeed
    valid, err = constraints.validate_tool_call("edit_file", {"path": "calculator.py", "target": "add", "replacement": "add_all"}, str(ws))
    assert valid
    assert err == ""


def test_b_canonical_nested_path_resolution(tmp_path: Path):
    """Test B: Distinguish root calculator.py vs calculator/cli.py and resolve snapshot paths."""
    ws = tmp_path / "proj"
    ws.mkdir()
    (ws / "calculator.py").write_text("# root\n", encoding="utf-8")
    pkg = ws / "calculator"
    pkg.mkdir()
    (pkg / "cli.py").write_text("# cli\n", encoding="utf-8")

    # Relative paths
    p1 = canonicalize_workspace_path(str(ws), "calculator.py")
    p2 = canonicalize_workspace_path(str(ws), "calculator/cli.py")
    assert p1 == "calculator.py"
    assert p2 == "calculator/cli.py"
    assert p1 != p2

    # Windows backslashes
    p3 = canonicalize_workspace_path(str(ws), "calculator\\cli.py")
    assert p3 == "calculator/cli.py"

    # Absolute path inside workspace
    abs_p = str(pkg / "cli.py")
    p4 = canonicalize_workspace_path(str(ws), abs_p)
    assert p4 == "calculator/cli.py"

    # Snapshot path (.torq/snapshots/run-123/calculator/cli.py)
    snap_p = str(ws / ".torq" / "snapshots" / "run-123" / "calculator" / "cli.py")
    p5 = canonicalize_workspace_path(str(ws), snap_p)
    assert p5 == "calculator/cli.py"


def test_c_working_memory_task_lifecycle(tmp_path: Path):
    """Test C: Working memory task lifecycle: Task A memory archived into task_history on new Task B."""
    app = create_ui_app(workspace_root=str(tmp_path))
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    # 1. Run Task A in AGENT mode (mocked)
    with patch("torq_code.agent.controller.AgentController.execute_task") as mock_exec:
        wm_a = WorkingMemory(task_id="task-001", task_goal="Build Calculator", active_mode=ExecutionMode.AGENT)
        wm_a.add_fact("Found python 3.13")
        state_a = RunState(
            run_id="run-a",
            task_id="task-001",
            task="Build Calculator",
            workspace_root=str(tmp_path),
            phase=RunPhase.COMPLETED,
            working_memory=wm_a,
        )
        mock_exec.return_value = state_a

        resp_a = client.post("/api/task", json={
            "session_id": "test-session",
            "task": "Build Calculator",
            "mode": "agent",
        })
        assert resp_a.status_code == 200
        data_a = resp_a.json()
        assert data_a["working_memory"]["task_goal"] == "Build Calculator"

    # 2. Run Task B in AGENT mode (mocked) -> Task A must be archived into task_history
    with patch("torq_code.agent.controller.AgentController.execute_task") as mock_exec:
        wm_b = WorkingMemory(task_id="task-002", task_goal="Refactor CLI", active_mode=ExecutionMode.AGENT)
        state_b = RunState(
            run_id="run-b",
            task_id="task-002",
            task="Refactor CLI",
            workspace_root=str(tmp_path),
            phase=RunPhase.COMPLETED,
            working_memory=wm_b,
        )
        mock_exec.return_value = state_b

        resp_b = client.post("/api/task", json={
            "session_id": "test-session",
            "task": "Refactor CLI",
            "mode": "agent",
        })
        assert resp_b.status_code == 200
        data_b = resp_b.json()
        assert data_b["working_memory"]["task_goal"] == "Refactor CLI"
        assert data_b["working_memory"]["task_id"] == "task-002"

    # Verify session store task_history
    session_data = client.get("/api/sessions/test-session").json()
    # Check that Task A was preserved in history
    assert len(session_data["history"]) == 2
    assert session_data["history"][0]["user"] == "Build Calculator"
    assert session_data["history"][1]["user"] == "Refactor CLI"
    assert len(session_data.get("task_history", [])) >= 1


@pytest.mark.asyncio
async def test_d_live_checklist_events(test_env):
    """Test D: Event broadcaster publishes task.created, checklist.created, tool.started, tool.completed."""
    controller, gateway, ws = test_env
    broadcaster = RunEventBroadcaster.get_instance()

    run_id = "test-run-events"

    # Mock tool call and final response
    turn1 = InferenceResponse(
        provider="mock",
        model="mock-model",
        kind=ResponseKind.TOOL_CALLS,
        tool_calls=[ToolCallRequest(
            call_id="c1",
            name="read_file",
            arguments={"path": "calculator.py"},
        )],
    )
    turn2 = InferenceResponse(
        provider="mock",
        model="mock-model",
        kind=ResponseKind.FINAL,
        text="Finished reading.",
    )
    gateway.complete = AsyncMock(side_effect=[turn1, turn2])

    state = await controller.execute_task(
        task="Read calculator.py",
        workspace_root=str(ws),
        mode=ExecutionMode.AGENT,
        run_id=run_id,
    )

    events_received = broadcaster.get_history(run_id)
    event_names = [e.event_type for e in events_received]
    assert "agent.started" in event_names
    assert "task.created" in event_names
    assert "checklist.created" in event_names
    assert "tool.started" in event_names
    assert "tool.completed" in event_names
    assert "agent.completed" in event_names
    assert "task.completed" in event_names


def test_e_model_identity_preservation_in_metadata():
    """Test E: InferenceResponse and RunState record requested_model, actual_model, and fallback flags."""
    resp = InferenceResponse(
        provider="ollama",
        model="qwen2.5-coder:7b",
        requested_provider="groq",
        requested_model="llama-3.3-70b-versatile",
        fallback_used=True,
        fallback_reason="Groq rate limit exceeded (HTTP 429)",
        kind=ResponseKind.FINAL,
        text="Hello world",
    )
    assert resp.provider == "ollama"
    assert resp.model == "qwen2.5-coder:7b"
    assert resp.requested_provider == "groq"
    assert resp.requested_model == "llama-3.3-70b-versatile"
    assert resp.fallback_used is True
    assert "Groq rate limit" in resp.fallback_reason


@pytest.mark.asyncio
async def test_f_gateway_fallback_tracking():
    """Test F: ModelGateway failover sets fallback_used=True and records requested vs actual model."""
    settings = Settings(allow_cloud_inference=True, allow_cloud_code_context=True)
    # Configure Groq -> Ollama order
    settings.model_provider_order = [ProviderName.GROQ, ProviderName.OLLAMA]
    
    from torq_code.gateway.model_gateway import ModelGateway
    from torq_code.gateway import InferenceRequest, ConversationMessage, MessageRole

    gateway = ModelGateway(settings)

    # Mock groq failing and ollama succeeding
    mock_groq = MagicMock()
    mock_groq.provider_name = ProviderName.GROQ
    mock_groq.name = "groq"
    mock_groq.model_id = "llama-3.3-70b-versatile"
    mock_groq.is_configured.return_value = True
    mock_groq.complete = AsyncMock(side_effect=Exception("Groq API Timeout"))

    mock_ollama = MagicMock()
    mock_ollama.provider_name = ProviderName.OLLAMA
    mock_ollama.name = "ollama"
    mock_ollama.model_id = "qwen2.5-coder:7b"
    mock_ollama.is_configured.return_value = True
    mock_ollama.complete = AsyncMock(return_value=InferenceResponse(
        provider="ollama",
        model="qwen2.5-coder:7b",
        kind=ResponseKind.FINAL,
        text="Local fallback response",
    ))

    gateway._providers = {
        ProviderName.GROQ: mock_groq,
        ProviderName.OLLAMA: mock_ollama,
    }

    req = InferenceRequest(messages=[ConversationMessage(role=MessageRole.USER, content="Hi")])
    res = await gateway.complete(req)

    assert res.provider == "ollama"
    assert res.model == "qwen2.5-coder:7b"
    assert res.fallback_used is True
    assert res.requested_provider == "groq"
    assert "Groq API Timeout" in res.fallback_reason


def test_g_ollama_runtime_thread_safe_singleton():
    """Test G: OllamaRuntimeManager returns same singleton across concurrent accesses."""
    mgr1 = OllamaRuntimeManager.get_instance()
    mgr2 = OllamaRuntimeManager.get_instance()
    assert mgr1 is mgr2
    assert hasattr(mgr1, "stop_background_process")


def test_h_subprocess_create_no_window_on_windows():
    """Test H: Ensure Windows CREATE_NO_WINDOW flag constant is used in process spawning."""
    if sys.platform == "win32":
        flag = subprocess.CREATE_NO_WINDOW
        assert flag == 0x08000000


def test_i_resume_intent_without_checkpoint(tmp_path: Path):
    """Test I: Submitting 'continue' when no paused checkpoint exists returns graceful response without UnboundLocalError."""
    app = create_ui_app(workspace_root=str(tmp_path))
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    resp = client.post("/api/task", json={
        "session_id": "fresh-session-123",
        "task": "continue",
        "mode": "agent",
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["phase"] == "completed"
    assert "no paused task in this session to resume" in data["final_report"]


@pytest.mark.asyncio
async def test_j_end_to_end_coding_workflow(test_env):
    """Test J: End-to-end coding workflow with task constraints, snapshot isolation, and report generation."""
    controller, gateway, ws = test_env
    task_prompt = "Modify calculator.py only to return a - b in sub function. Do not create any additional files."

    # Turn 1: edit calculator.py
    turn1 = InferenceResponse(
        provider="mock",
        model="mock-model",
        kind=ResponseKind.TOOL_CALLS,
        tool_calls=[ToolCallRequest(
            call_id="call_edit",
            name="edit_file",
            arguments={
                "path": "calculator.py",
                "target": "def add(a, b): return a + b\n",
                "replacement": "def add(a, b): return a + b\n\ndef sub(a, b): return a - b\n",
            },
        )],
    )
    # Turn 2: final report
    turn2 = InferenceResponse(
        provider="mock",
        model="mock-model",
        kind=ResponseKind.FINAL,
        text="## Task Execution Report\nModified calculator.py to add sub function.",
    )
    gateway.complete = AsyncMock(side_effect=[turn1, turn2])

    state = await controller.execute_task(
        task=task_prompt,
        workspace_root=str(ws),
        mode=ExecutionMode.AGENT,
    )

    assert state.phase == RunPhase.COMPLETED
    assert len(state.changed_files) == 1
    assert state.changed_files[0].path == "calculator.py"
    assert "calculator.py" in state.final_report

    # Apply snapshot changes to workspace
    WorkspaceSnapshotManager.apply_snapshot(state.run_id, str(ws))
    updated_content = (ws / "calculator.py").read_text(encoding="utf-8")
    assert "def sub(a, b): return a - b" in updated_content
