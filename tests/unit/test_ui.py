"""Unit tests for the TORQ CODE Web Dashboard."""

from pathlib import Path
from unittest.mock import AsyncMock, patch
import pytest
from fastapi.testclient import TestClient

from torq_code.agent.state import RunPhase, RunState
from torq_code.config import Settings
from torq_code.ui.app import create_ui_app


@pytest.fixture
def test_client(tmp_path):
    (tmp_path / "hello.py").write_text("print('hello')", encoding="utf-8")
    app = create_ui_app(workspace_root=str(tmp_path), settings=Settings())
    return TestClient(app, headers={"X-TORQ-Token": app.state.api_token})


def test_ui_index_html(test_client):
    response = test_client.get("/")
    assert response.status_code == 200
    assert "TORQ" in response.text
    assert "STUDIO" in response.text


def test_ui_status_api(test_client):
    response = test_client.get("/api/status")
    assert response.status_code == 200
    data = response.json()
    assert "workspace_root" in data
    assert "providers" in data
    assert "ollama" in data["providers"]


def test_ui_workspace_files_api(test_client):
    response = test_client.get("/api/workspace")
    assert response.status_code == 200
    data = response.json()
    assert "files" in data
    assert any("hello.py" in f for f in data["files"])


def test_ui_file_content_api(test_client):
    response = test_client.get("/api/file?path=hello.py")
    assert response.status_code == 200
    data = response.json()
    assert data["path"] == "hello.py"
    assert data["content"] == "print('hello')"


def test_ui_file_content_not_found(test_client):
    response = test_client.get("/api/file?path=nonexistent.py")
    assert response.status_code in (400, 404)


def test_ui_task_execution_api(test_client, tmp_path):
    # Mock AgentController.execute_task
    mock_state = RunState(
        task="Test web task",
        workspace_root=str(tmp_path),
        phase=RunPhase.COMPLETED,
        final_report="Web task completed successfully.",
    )

    with patch("torq_code.ui.app.AgentController.execute_task", new_callable=AsyncMock) as mock_exec:
        mock_exec.return_value = mock_state
        response = test_client.post(
            "/api/task",
            json={"task": "Test web task", "offline": True},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["phase"] == "completed"
        assert data["final_report"] == "Web task completed successfully."


def test_ui_task_execution_modes(test_client: TestClient, tmp_path: Path) -> None:
    """Verify that different execution modes are properly dispatched."""
    from torq_code.agent.memory import ExecutionMode

    for mode in [ExecutionMode.ASK, ExecutionMode.PLAN, ExecutionMode.AGENT]:
        mock_state = RunState(
            task="Mode test",
            workspace_root=str(tmp_path),
            mode=mode,
            phase=RunPhase.COMPLETED,
            final_report=f"Report for {mode.value}",
        )

        with patch("torq_code.ui.app.AgentController.execute_task", new_callable=AsyncMock) as mock_exec:
            mock_exec.return_value = mock_state
            res = test_client.post(
                "/api/task",
                json={"task": "Mode test", "mode": mode.value, "offline": True},
            )
            assert res.status_code == 200
            data = res.json()
            assert data["mode"] == mode.value
            assert "working_memory" in data


def test_ui_html_contains_modes(test_client: TestClient) -> None:
    """Verify that HTML dashboard renders the 3 mode selector buttons."""
    res = test_client.get("/")
    assert res.status_code == 200
    assert "mode-ask-btn" in res.text
    assert "mode-plan-btn" in res.text
    assert "mode-agent-btn" in res.text
    assert "Working Memory" in res.text


def test_ui_projects_api(test_client: TestClient, tmp_path: Path) -> None:
    """Verify registered project endpoints."""
    res = test_client.get("/api/projects")
    assert res.status_code == 200
    data = res.json()
    assert "projects" in data
    assert len(data["projects"]) >= 1

    # Add a project
    sub_dir = tmp_path / "sub_project"
    sub_dir.mkdir()
    res2 = test_client.post("/api/projects/add", json={"path": str(sub_dir)})
    assert res2.status_code == 200
    assert res2.json()["status"] == "added"


def test_ui_file_operations_and_search_api(test_client: TestClient, tmp_path: Path) -> None:
    """Verify file creation, saving, renaming, deleting, and searching."""
    # Create directory
    res_dir = test_client.post("/api/directory/create", json={"path": "src/utils"})
    assert res_dir.status_code == 200

    # Create file
    res_file = test_client.post("/api/file/create", json={"path": "src/utils/math.py", "content": "def square(x):\n    return x * x\n"})
    assert res_file.status_code == 200

    # Save file
    res_save = test_client.post("/api/file/save", json={"path": "src/utils/math.py", "content": "def square(x):\n    return x ** 2\n"})
    assert res_save.status_code == 200

    # Read back
    res_read = test_client.get("/api/file?path=src/utils/math.py")
    assert res_read.status_code == 200
    assert "return x ** 2" in res_read.json()["content"]

    # Search
    res_search = test_client.get("/api/search?q=square")
    assert res_search.status_code == 200
    search_data = res_search.json()
    assert any("math.py" in f for f in search_data["files"]) or len(search_data["code_matches"]) > 0

    # Rename
    res_rename = test_client.post("/api/file/rename", json={"source": "src/utils/math.py", "target": "src/utils/calc.py"})
    assert res_rename.status_code == 200

    # Delete
    res_del = test_client.delete("/api/file?path=src/utils/calc.py")
    assert res_del.status_code == 200


def test_ui_create_project_and_persistence(test_client: TestClient, tmp_path: Path) -> None:
    """Verify creating a new project directory and persistent tracking."""
    parent_dir = tmp_path / "projects_parent"
    parent_dir.mkdir()

    res = test_client.post("/api/projects/create", json={
        "parent_dir": str(parent_dir),
        "project_name": "Inventory App",
        "set_active": True,
    })
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "created"
    assert data["project"]["name"] == "Inventory App"
    assert (parent_dir / "Inventory App" / "README.md").exists()

    # Verify status reflects active workspace
    res_status = test_client.get("/api/status")
    assert res_status.status_code == 200
    assert "Inventory App" in res_status.json()["workspace_root"]


def test_ui_offline_and_privacy_settings(test_client: TestClient) -> None:
    """Verify offline mode toggle and privacy consent management endpoints."""
    # Toggle offline only
    res_off = test_client.post("/api/settings/offline", json={"offline_only": True})
    assert res_off.status_code == 200
    assert res_off.json()["offline_only"] is True

    # Check status
    res_status = test_client.get("/api/status")
    assert res_status.json()["offline_only"] is True
    assert res_status.json()["active_provider"] == "ollama"

    # Toggle privacy consent
    res_priv = test_client.post("/api/settings/privacy", json={
        "allow_cloud_inference": False,
        "allow_cloud_code_context": False,
    })
    assert res_priv.status_code == 200
    assert res_priv.json()["allow_cloud_inference"] is False
    assert res_priv.json()["allow_cloud_code_context"] is False


def test_ui_run_cancellation_endpoints(test_client: TestClient) -> None:
    """Verify run cancellation endpoints for graceful execution stopping."""
    # Cancel unknown run returns not_found
    res = test_client.post("/api/runs/nonexistent-run/cancel")
    assert res.status_code == 200
    assert res.json()["status"] == "not_found"

    # Cancel active task when none is running returns not_found
    res_active = test_client.post("/api/task/cancel")
    assert res_active.status_code == 200
    assert res_active.json()["status"] == "not_found"


def test_ui_index_contains_stop_button_and_offline_popover(test_client: TestClient) -> None:
    """Verify index.html contains offline confirmation and stop button components."""
    res = test_client.get("/")
    assert res.status_code == 200
    html = res.text

    # Offline confirmation popover
    assert "id=\"offline-confirm-popover\"" in html
    assert "Enable Offline Mode?" in html
    assert "openOfflineConfirmPopover" in html
    assert "confirmOfflineToggle" in html

    # Send / Stop button transformation
    assert "id=\"send-btn\"" in html
    assert "handleSendButtonClick" in html
    assert "stopExecution" in html
    assert "updateSendButtonState" in html
    assert "Stopped by you" in html


def test_ui_docker_endpoints(test_client: TestClient) -> None:
    """Verify Docker status, start, and verification endpoints."""
    res_status = test_client.get("/api/docker/status")
    assert res_status.status_code == 200
    data = res_status.json()
    assert "status" in data
    assert "available" in data
    assert "image" in data

    # Verify endpoint probe
    res_verify = test_client.post("/api/docker/verify")
    assert res_verify.status_code == 200
    assert "success" in res_verify.json()


def test_ui_responsive_chat_layout(test_client: TestClient) -> None:
    """Verify index.html contains responsive wide chat containers and table wrappers."""
    res = test_client.get("/")
    assert res.status_code == 200
    html = res.text

    # Response container width upgrade from fixed max-w-3xl to responsive max-w-[1180px]
    assert "max-w-[1180px]" in html
    assert "table-wrapper" in html
    assert "updateMainContentOffset" in html


def test_ui_user_message_whitespace_pre_wrap_dom(test_client: TestClient) -> None:
    """Verify index.html preserves whitespace and multiline formatting with white-space: pre-wrap."""
    res = test_client.get("/")
    assert res.status_code == 200
    html = res.text

    # Ensure appendUserMessage includes pre-wrap and overflow-wrap
    assert "whitespace-pre-wrap" in html
    assert "white-space: pre-wrap;" in html
    assert "overflow-wrap: anywhere;" in html
    assert "user-message-body" in html


def test_ui_multiline_task_persistence_and_agent_dispatch(test_client: TestClient, tmp_path: Path) -> None:
    """Verify Tests A-G: multiple paragraphs, PowerShell errors, indentation, blank lines, and persistence."""
    # Test A: Multiple paragraphs
    test_a_input = "First paragraph.\n\nSecond paragraph.\n\nThird paragraph."
    # Test B: PowerShell error
    test_b_input = (
        "The file exists, but execution fails.\n\n"
        "PS E:\\Aiver\\TORQ\\test_workspace> test test_calculator.py\n\n"
        "test : The term 'test' is not recognized as the name of a cmdlet.\n"
        "Check the spelling of the name, or if a path was included,\n"
        "verify that the path is correct and try again."
    )
    # Test C: Indentation
    test_c_input = (
        "Please inspect this code:\n\n"
        "    def add(a, b):\n"
        "        return a + b\n\n"
        "Explain the implementation."
    )
    # Test D: Multiple consecutive blank lines
    test_d_input = "Line 1\n\n\n\nLine 2"
    # Test E: Long unbroken terminal string
    test_e_input = "Error: " + ("0xDEADBEEF" * 40)

    test_cases = [test_a_input, test_b_input, test_c_input, test_d_input, test_e_input]

    for idx, test_msg in enumerate(test_cases):
        session_id = f"test-multiline-sess-{idx}"
        mock_state = RunState(
            task=test_msg,
            workspace_root=str(tmp_path),
            phase=RunPhase.COMPLETED,
            final_report=f"Handled prompt {idx}",
        )

        with patch("torq_code.ui.app.AgentController.execute_task", new_callable=AsyncMock) as mock_exec:
            mock_exec.return_value = mock_state

            # Submit task
            res = test_client.post(
                "/api/task",
                json={
                    "session_id": session_id,
                    "task": test_msg,
                    "mode": "agent",
                    "offline": True,
                },
            )
            assert res.status_code == 200

            # Test G: Agent context received exact multiline instruction without flattening
            mock_exec.assert_called_once()
            called_task = mock_exec.call_args.kwargs["task"]
            assert test_msg in called_task
            assert called_task == test_msg  # When no attachments, exact match

            # Test F: Persistence retrieval from session history
            res_sess = test_client.get(f"/api/sessions/{session_id}")
            assert res_sess.status_code == 200
            sess_data = res_sess.json()
            assert len(sess_data["history"]) >= 1

            retrieved_user_msg = sess_data["history"][-1]["user"]
            # Verify exact character-for-character equality (lines, blank lines, indentation)
            assert retrieved_user_msg == test_msg
            assert "\n" in retrieved_user_msg or "0xDEADBEEF" in retrieved_user_msg
            if "\n\n" in test_msg:
                assert "\n\n" in retrieved_user_msg
            if "    " in test_msg:
                assert "    " in retrieved_user_msg

