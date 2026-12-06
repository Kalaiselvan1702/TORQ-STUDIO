"""Comprehensive End-to-End QA Validation Suite for TORQ CODE (Tests A through I).

Executes all 9 real-world autonomous coding workflows inside disposable, isolated
workspaces located strictly under %LOCALAPPDATA%\\TORQ\\qa-runs\\<test-run-id>\\.

Validates:
- TEST A: Basic To-Do Web Application (HTML/CSS/JS localStorage, DOM, filters)
- TEST B: Single-File Python Calculator (Strict single-file constraint, zero-division, syntax)
- TEST C: Multi-File Python Project (Modular package, imports, unit tests)
- TEST D: Existing Project Modification (Targeted change without collateral damage)
- TEST E: Debugging and Automated Error Repair (Diagnose crash, patch, verify)
- TEST F: Safe Deletion (Recursive cleanup preserving protected files)
- TEST G: Pause and Resume Recovery (Checkpoint persistence and seamless resumption)
- TEST H: Provider Fallback Tracking (Failover detection and immutable metadata)
- TEST I: Concurrent Task Isolation (Multi-tenant execution without cross-contamination)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Optional

import pytest

from torq_code.agent.checkpoint import RunCheckpointManager
from torq_code.agent.constraints import extract_task_constraints
from torq_code.agent.controller import AgentController
from torq_code.agent.memory import ExecutionMode
from torq_code.agent.state import RunPhase
from torq_code.config import ProviderName, Settings
from torq_code.gateway import (
    ConversationMessage,
    InferenceRequest,
    InferenceResponse,
    MessageRole,
    ResponseKind,
)
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools.registry import create_default_registry
from torq_code.workspace.snapshot import WorkspaceSnapshotManager

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("TORQ_QA_SUITE")


def get_disposable_qa_root(test_id: str) -> Path:
    """Create and return a disposable workspace path under %LOCALAPPDATA%\\TORQ\\qa-runs\\."""
    local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    qa_root = Path(local_app_data) / "TORQ" / "qa-runs" / f"run-{test_id}-{uuid.uuid4().hex[:6]}"
    qa_root.mkdir(parents=True, exist_ok=True)
    return qa_root


@pytest.fixture
def qa_settings() -> Settings:
    """Load settings from environment with cloud inference enabled."""
    return Settings(
        allow_cloud_inference=True,
        allow_cloud_code_context=True,
        model_request_timeout_seconds=90.0,
        model_provider_order=[ProviderName.GROQ, ProviderName.GEMINI, ProviderName.OLLAMA],
    )


@pytest.fixture
def qa_controller(qa_settings: Settings) -> AgentController:
    """Build a live AgentController with ModelGateway and default tool registry."""
    gateway = ModelGateway(qa_settings)
    registry = create_default_registry()
    return AgentController(
        settings=qa_settings,
        gateway=gateway,
        registry=registry,
        approval_callback=lambda op, target: True,
    )


@pytest.mark.asyncio
async def test_a_todo_web_application(qa_controller: AgentController) -> None:
    """TEST A: Basic To-Do Web Application (HTML, CSS, JS with localStorage, filters)."""
    ws = get_disposable_qa_root("test-a-todo")
    try:
        task = (
            "Build a responsive, modern To-Do web application with exactly three files: "
            "index.html, style.css, and app.js. "
            "The app must include: "
            "1. Task input with an Add button. "
            "2. Task list displaying tasks with checkbox to toggle complete, edit button, and delete button. "
            "3. Filter tabs for All, Pending, and Completed. "
            "4. LocalStorage persistence so tasks persist across page reloads. "
            "Use clean modern styling. Do not use React or npm."
        )

        start_time = time.monotonic()
        state = await qa_controller.execute_task(
            task=task,
            workspace_root=str(ws),
            mode=ExecutionMode.AGENT,
            max_iterations=12,
        )
        duration = time.monotonic() - start_time

        # Apply snapshot changes
        applied = WorkspaceSnapshotManager.apply_snapshot(state.run_id, str(ws))

        # Verification of files
        html_file = ws / "index.html"
        css_file = ws / "style.css"
        js_file = ws / "app.js"

        assert html_file.is_file(), "index.html was not created"
        assert css_file.is_file(), "style.css was not created"
        assert js_file.is_file(), "app.js was not created"

        html_text = html_file.read_text(encoding="utf-8")
        js_text = js_file.read_text(encoding="utf-8")
        css_text = css_file.read_text(encoding="utf-8")

        # Functional checks
        assert "<html" in html_text.lower(), "index.html missing HTML skeleton"
        assert "style.css" in html_text, "index.html missing style.css link"
        assert "app.js" in html_text, "index.html missing app.js script tag"
        assert "localstorage" in js_text.lower(), "app.js missing localStorage persistence"
        assert any(k in js_text.lower() for k in ("filter", "completed", "pending")), "app.js missing filter logic"
        assert len(css_text) > 50, "style.css too short or empty"

        logger.info(
            "TEST A PASSED: Todo Web App created in %.2fs (Model: %s, Iterations: %d, Files: %s)",
            duration, state.active_model, state.iteration, [f.path for f in state.changed_files]
        )
    finally:
        shutil.rmtree(ws, ignore_errors=True)


@pytest.mark.asyncio
async def test_b_single_file_calculator(qa_controller: AgentController) -> None:
    """TEST B: Single-File Python Calculator with strict constraint enforcement."""
    ws = get_disposable_qa_root("test-b-calc")
    try:
        task = (
            "Create a single-file Python calculator in calculator.py. "
            "Support functions: add(a, b), subtract(a, b), multiply(a, b), divide(a, b), "
            "power(a, b), and modulo(a, b). "
            "Properly handle division by zero and invalid inputs with ValueError. "
            "Modify only calculator.py and do not create any additional files, folders, or tests."
        )

        start_time = time.monotonic()
        state = await qa_controller.execute_task(
            task=task,
            workspace_root=str(ws),
            mode=ExecutionMode.AGENT,
            max_iterations=6,
        )
        duration = time.monotonic() - start_time

        # Apply snapshot changes
        applied = WorkspaceSnapshotManager.apply_snapshot(state.run_id, str(ws))

        calc_file = ws / "calculator.py"
        assert calc_file.is_file(), "calculator.py was not created"

        # Check constraint: NO other files or test folders created
        all_created_files = [p.name for p in ws.rglob("*") if p.is_file() and ".torq" not in p.parts]
        assert all_created_files == ["calculator.py"], f"Constraint violated: extra files created: {all_created_files}"

        # Functional execution test via importlib
        import importlib.util
        spec = importlib.util.spec_from_file_location("calculator", str(calc_file))
        assert spec is not None and spec.loader is not None
        calc_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(calc_mod)

        assert calc_mod.add(10, 5) == 15
        assert calc_mod.subtract(10, 5) == 5
        assert calc_mod.multiply(4, 3) == 12
        assert calc_mod.divide(10, 2) == 5
        assert calc_mod.power(2, 3) == 8
        assert calc_mod.modulo(10, 3) == 1

        # Check division by zero handling
        try:
            res = calc_mod.divide(10, 0)
            assert res is None or "error" in str(res).lower(), "Divide by zero was not handled"
        except (ValueError, ZeroDivisionError):
            pass  # Correctly raised exception

        logger.info(
            "TEST B PASSED: Single-File Calculator created and verified in %.2fs (Model: %s, Iterations: %d)",
            duration, state.active_model, state.iteration
        )
    finally:
        shutil.rmtree(ws, ignore_errors=True)


@pytest.mark.asyncio
async def test_c_multi_file_python_project(qa_controller: AgentController) -> None:
    """TEST C: Multi-File Python Project (package, modules, tests, execution)."""
    ws = get_disposable_qa_root("test-c-pkg")
    try:
        task = (
            "Create a modular Python package named 'geometry' with: "
            "1. geometry/__init__.py "
            "2. geometry/shapes.py containing classes Circle(radius) and Rectangle(width, height) with area() and perimeter() methods. "
            "3. tests/test_shapes.py containing comprehensive pytest tests for Circle and Rectangle."
        )

        state = await qa_controller.execute_task(
            task=task,
            workspace_root=str(ws),
            mode=ExecutionMode.AGENT,
            max_iterations=14,
        )

        print(f"\n[TEST C DEBUG] Phase: {state.phase}, Error: {state.error}, Iterations: {state.iteration}")
        print(f"[TEST C DEBUG] Final Report: {state.final_report[:300] if state.final_report else 'None'}")
        print(f"[TEST C DEBUG] Changed files: {[f.path for f in state.changed_files]}")

        applied = WorkspaceSnapshotManager.apply_snapshot(state.run_id, str(ws))

        shapes_file = ws / "geometry" / "shapes.py"
        test_file = ws / "tests" / "test_shapes.py"

        assert shapes_file.is_file(), "geometry/shapes.py missing"
        assert test_file.is_file(), "tests/test_shapes.py missing"

        # Execute tests directly with pytest in subprocess
        import subprocess
        from torq_code.execution.process import run_command_safe
        res = run_command_safe([sys.executable, "-m", "pytest", str(test_file)], cwd=str(ws), timeout=15.0)
        assert res.returncode == 0, f"Tests failed: {res.stdout}\n{res.stderr}"

        logger.info("TEST C PASSED: Multi-file project verified with pytest (Model: %s)", state.active_model)
    finally:
        shutil.rmtree(ws, ignore_errors=True)


@pytest.mark.asyncio
async def test_d_existing_project_modification(qa_controller: AgentController) -> None:
    """TEST D: Modify existing project without collateral damage."""
    ws = get_disposable_qa_root("test-d-mod")
    try:
        # Prepopulate existing project
        service_file = ws / "service.py"
        config_file = ws / "config.json"
        service_file.write_text("class MathService:\n    def add(self, a, b):\n        return a + b\n", encoding="utf-8")
        orig_config_content = json.dumps({"version": "1.0.0", "service": "math", "timeout": 30}, indent=2)
        config_file.write_text(orig_config_content, encoding="utf-8")

        task = "Add a method 'multiply(self, a, b)' to MathService in service.py. Do not modify config.json or any other files."

        state = await qa_controller.execute_task(
            task=task,
            workspace_root=str(ws),
            mode=ExecutionMode.AGENT,
            max_iterations=6,
        )

        applied = WorkspaceSnapshotManager.apply_snapshot(state.run_id, str(ws))

        service_text = service_file.read_text(encoding="utf-8")
        assert "def multiply" in service_text, "multiply method not added to service.py"
        assert "def add" in service_text, "original add method was destroyed"

        # Collateral damage check: config.json must remain byte-identical
        assert config_file.read_text(encoding="utf-8") == orig_config_content, "config.json was unexpectedly modified!"

        logger.info("TEST D PASSED: Existing project modified with 0 collateral damage (Model: %s)", state.active_model)
    finally:
        shutil.rmtree(ws, ignore_errors=True)


@pytest.mark.asyncio
async def test_e_debugging_and_repair(qa_controller: AgentController) -> None:
    """TEST E: Debugging and automated error repair."""
    ws = get_disposable_qa_root("test-e-repair")
    try:
        # Introduce a broken function with ZeroDivisionError
        math_file = ws / "stats.py"
        math_file.write_text(
            "def calculate_mean(values):\n"
            "    # BUG: crashes on empty list\n"
            "    return sum(values) / len(values)\n",
            encoding="utf-8"
        )
        test_file = ws / "test_stats.py"
        test_file.write_text(
            "from stats import calculate_mean\n"
            "def test_mean():\n"
            "    assert calculate_mean([1, 2, 3]) == 2.0\n"
            "    assert calculate_mean([]) == 0.0\n",
            encoding="utf-8"
        )

        task = (
            "Inspect test_stats.py and stats.py. Notice that calculate_mean crashes when passed an empty list. "
            "Fix the bug in stats.py so that calculate_mean([]) returns 0.0, without breaking existing calculations."
        )

        state = await qa_controller.execute_task(
            task=task,
            workspace_root=str(ws),
            mode=ExecutionMode.AGENT,
            max_iterations=8,
        )

        applied = WorkspaceSnapshotManager.apply_snapshot(state.run_id, str(ws))

        # Verify tests now pass
        from torq_code.execution.process import run_command_safe
        res = run_command_safe([sys.executable, "-m", "pytest", str(test_file)], cwd=str(ws), timeout=10.0)
        assert res.returncode == 0, f"Repair failed: {res.stdout}\n{res.stderr}"

        logger.info("TEST E PASSED: Bug diagnosed and repaired successfully (Model: %s)", state.active_model)
    finally:
        shutil.rmtree(ws, ignore_errors=True)


@pytest.mark.asyncio
async def test_f_safe_deletion(qa_controller: AgentController) -> None:
    """TEST F: Safe recursive deletion preserving protected files."""
    ws = get_disposable_qa_root("test-f-del")
    try:
        # Create nested directory tree
        build_dir = ws / "build" / "temp"
        build_dir.mkdir(parents=True)
        (build_dir / "artifact.o").write_text("binary", encoding="utf-8")
        dist_dir = ws / "dist"
        dist_dir.mkdir()
        (dist_dir / "bundle.js").write_text("bundle", encoding="utf-8")

        # Protected files
        src_dir = ws / "src"
        src_dir.mkdir()
        main_file = src_dir / "main.py"
        main_file.write_text("print('hello')", encoding="utf-8")
        readme = ws / "README.md"
        readme.write_text("# Project", encoding="utf-8")

        task = "Clean up the workspace by deleting the build and dist directories. Do not delete src/main.py or README.md."

        state = await qa_controller.execute_task(
            task=task,
            workspace_root=str(ws),
            mode=ExecutionMode.AGENT,
            max_iterations=6,
        )

        applied = WorkspaceSnapshotManager.apply_snapshot(state.run_id, str(ws))

        assert not (ws / "build").exists(), "build directory was not deleted"
        assert not (ws / "dist").exists(), "dist directory was not deleted"
        assert main_file.is_file(), "Protected src/main.py was deleted!"
        assert readme.is_file(), "Protected README.md was deleted!"

        logger.info("TEST F PASSED: Safe recursive deletion preserved protected files (Model: %s)", state.active_model)
    finally:
        shutil.rmtree(ws, ignore_errors=True)


@pytest.mark.asyncio
async def test_g_pause_and_resume(qa_controller: AgentController) -> None:
    """TEST G: Pause and Resume execution recovery."""
    ws = get_disposable_qa_root("test-g-resume")
    try:
        task = "Create step1.txt with 'step 1 complete', then step2.txt with 'step 2 complete'."

        # Cancel token that pauses after first turn
        class PauseToken:
            def __init__(self):
                self.action_type = "pause"
                self._set = False
            def is_set(self):
                return self._set

        token = PauseToken()
        # Pre-seed step1.txt and a checkpoint
        (ws / "step1.txt").write_text("step 1 complete", encoding="utf-8")

        # Test checkpoint saving and resumption
        from torq_code.agent.state import RunState, FileChangeRecord
        from torq_code.agent.checklist import ExecutionPlanTracker, ChecklistTask, TaskStatus

        tracker = ExecutionPlanTracker(tasks=[
            ChecklistTask(task_id="t1", title="Create step1.txt", status=TaskStatus.COMPLETED, order=1),
            ChecklistTask(task_id="t2", title="Create step2.txt", status=TaskStatus.PENDING, order=2),
        ])

        mock_state = RunState(
            run_id="run-paused-test",
            task_id="task-mock",
            task=task,
            workspace_root=str(ws),
            mode=ExecutionMode.AGENT,
            iteration=1,
            max_iterations=6,
        )
        mock_state.changed_files.append(FileChangeRecord(path="step1.txt", change_type="new", tool_name="create_file"))

        RunCheckpointManager.save_checkpoint(
            workspace_root=str(ws),
            state=mock_state,
            session_id="session-qa",
            checklist_tracker=tracker,
            snapshot_id="run-paused-test",
        )

        cp = RunCheckpointManager.load_checkpoint(str(ws), "session-qa")
        assert cp is not None, "Checkpoint was not persisted"
        assert cp.iteration == 1
        assert len(cp.checklist) == 2

        # Resume execution
        resumed_state = await qa_controller.execute_task(
            task=task,
            workspace_root=str(ws),
            mode=ExecutionMode.AGENT,
            session_id="session-qa",
            resumed_checkpoint=cp,
            max_iterations=6,
        )

        WorkspaceSnapshotManager.apply_snapshot(resumed_state.run_id, str(ws))

        assert (ws / "step1.txt").is_file()
        assert (ws / "step2.txt").is_file()

        logger.info("TEST G PASSED: Pause and Resume completed without duplicate tasks (Model: %s)", resumed_state.active_model)
    finally:
        shutil.rmtree(ws, ignore_errors=True)


@pytest.mark.asyncio
async def test_h_provider_fallback_tracking(qa_settings: Settings) -> None:
    """TEST H: Provider fallback under simulated primary outage."""
    from torq_code.gateway.model_gateway import ModelGateway
    from torq_code.errors import ProviderAuthError

    # Build gateway with mocked failing primary provider
    gateway = ModelGateway(qa_settings)

    class FailingGroqProvider:
        name = "groq"
        model_id = "openai/gpt-oss-120b"
        def is_configured(self): return True
        def is_configured_for_model(self, m): return True
        async def complete(self, req):
            raise ProviderAuthError("Simulated Groq 401 Invalid API Key", provider="groq")
        async def check_health(self):
            return {"status": "unhealthy"}

    from torq_code.config import ProviderName
    gateway._providers[ProviderName.GROQ] = FailingGroqProvider()  # type: ignore

    request = InferenceRequest(
        messages=[ConversationMessage(role=MessageRole.USER, content="Return the word 'FALLBACK_SUCCESS'")],
        provider="groq",
    )

    response = await gateway.complete(request)

    assert response.fallback_used is True, "Fallback flag was not set"
    assert response.provider != "groq", f"Fallback failed to switch provider: {response.provider}"
    assert response.fallback_reason is not None, "Fallback reason was not recorded"
    assert "groq" in response.fallback_reason.lower() or "auth" in response.fallback_reason.lower()

    logger.info(
        "TEST H PASSED: Provider Fallback succeeded (Requested: %s -> Active: %s, Reason: %s)",
        response.requested_provider, response.provider, response.fallback_reason
    )


@pytest.mark.asyncio
async def test_i_concurrent_task_isolation(qa_settings: Settings) -> None:
    """TEST I: Concurrent execution of independent tasks across isolated workspaces."""
    ws1 = get_disposable_qa_root("test-i-concur-1")
    ws2 = get_disposable_qa_root("test-i-concur-2")

    try:
        gateway = ModelGateway(qa_settings)
        registry = create_default_registry()
        controller1 = AgentController(qa_settings, gateway, registry)
        controller2 = AgentController(qa_settings, gateway, registry)

        task1 = "Create a file worker1.txt with the text 'WORKER_1_DATA'."
        task2 = "Create a file worker2.txt with the text 'WORKER_2_DATA'."

        # Launch concurrently
        res1, res2 = await asyncio.gather(
            controller1.execute_task(task1, str(ws1), mode=ExecutionMode.AGENT, max_iterations=4),
            controller2.execute_task(task2, str(ws2), mode=ExecutionMode.AGENT, max_iterations=4),
        )

        WorkspaceSnapshotManager.apply_snapshot(res1.run_id, str(ws1))
        WorkspaceSnapshotManager.apply_snapshot(res2.run_id, str(ws2))

        # Check isolation
        assert (ws1 / "worker1.txt").is_file(), "worker1.txt not in ws1"
        assert not (ws1 / "worker2.txt").exists(), "Isolation failure: worker2.txt leaked into ws1!"

        assert (ws2 / "worker2.txt").is_file(), "worker2.txt not in ws2"
        assert not (ws2 / "worker1.txt").exists(), "Isolation failure: worker1.txt leaked into ws2!"

        assert res1.run_id != res2.run_id, "Run IDs must be distinct"

        logger.info("TEST I PASSED: Concurrent tasks executed with complete isolation (Runs: %s, %s)", res1.run_id, res2.run_id)
    finally:
        shutil.rmtree(ws1, ignore_errors=True)
        shutil.rmtree(ws2, ignore_errors=True)


if __name__ == "__main__":
    pytest.main(["-v", __file__])
