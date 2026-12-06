"""P0 Security & Architecture Remediation Tests for TORQ CODE."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from torq_code.agent.controller import AgentController
from torq_code.agent.memory import ExecutionMode
from torq_code.agent.state import RunPhase
from torq_code.config import Settings
from torq_code.errors import SandboxNotAvailableError
from torq_code.execution.contracts import SandboxJobRequest, SandboxResult, SandboxStatus
from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.gateway import InferenceResponse, ResponseKind, ToolCallRequest
from torq_code.tools.registry import ToolRegistry, create_default_registry
from torq_code.tools.testing import RunPytestTool, RunPythonCompileTool


@pytest.mark.asyncio
async def test_agent_verification_routes_through_docker_never_host(tmp_path):
    """P0-1: Agent test verification must execute strictly in DockerSandboxManager, never host."""
    sandbox_mgr = DockerSandboxManager()
    executed_requests = []

    async def fake_execute_job(req):
        executed_requests.append(req)
        return SandboxResult(
            status=SandboxStatus.SUCCESS,
            exit_code=0,
            stdout="1 passed in 0.12s",
            stderr="",
            duration_ms=120.0,
        )

    registry = create_default_registry()
    registry.register(RunPytestTool(sandbox_manager=sandbox_mgr))
    registry.register(RunPythonCompileTool(sandbox_manager=sandbox_mgr))

    gateway = MagicMock()
    gateway.complete = AsyncMock(side_effect=[
        InferenceResponse(
            provider="groq",
            model="openai/gpt-oss-120b",
            kind=ResponseKind.TOOL_CALLS,
            tool_calls=[
                ToolCallRequest(
                    call_id="c1",
                    name="create_file",
                    arguments={"path": "tests/test_math.py", "content": "def test_add():\n    assert 1 + 1 == 2\n"},
                )
            ],
        ),
        InferenceResponse(
            provider="groq",
            model="openai/gpt-oss-120b",
            kind=ResponseKind.FINAL,
            text="Created tests/test_math.py.",
        ),
    ])

    controller = AgentController(
        settings=Settings(),
        gateway=gateway,
        registry=registry,
        approval_callback=lambda op, details: True,
    )

    with patch.object(sandbox_mgr, "execute_job", side_effect=fake_execute_job), patch(
        "torq_code.execution.process.run_command_safe",
        side_effect=AssertionError("Host run_command_safe must NEVER be called for agent verification"),
    ):
        state = await controller.execute_task(
            "Create unit tests in tests/test_math.py",
            str(tmp_path),
            mode=ExecutionMode.AGENT,
        )

    assert state.phase == RunPhase.COMPLETED
    assert len(executed_requests) == 1
    assert executed_requests[0].command == ["pytest", "-v", "tests/test_math.py"]
    # Must point at the isolated snapshot, not the raw host workspace root
    assert ".torq" in executed_requests[0].workspace_root
    # Test file must NOT be rewritten with host regex injections
    snap_test = Path(executed_requests[0].workspace_root) / "tests" / "test_math.py"
    assert snap_test.read_text(encoding="utf-8") == "def test_add():\n    assert 1 + 1 == 2\n"


@pytest.mark.asyncio
async def test_agent_verification_blocks_when_docker_unavailable(tmp_path):
    """P0-1: When Docker is offline, Agent must NOT fall back to host pytest and must report BLOCKED."""
    sandbox_mgr = DockerSandboxManager()

    registry = create_default_registry()
    registry.register(RunPytestTool(sandbox_manager=sandbox_mgr))

    gateway = MagicMock()
    gateway.complete = AsyncMock(side_effect=[
        InferenceResponse(
            provider="groq",
            model="openai/gpt-oss-120b",
            kind=ResponseKind.TOOL_CALLS,
            tool_calls=[
                ToolCallRequest(
                    call_id="c1",
                    name="create_file",
                    arguments={"path": "test_calc.py", "content": "def test_ok():\n    assert True\n"},
                )
            ],
        ),
        InferenceResponse(
            provider="groq",
            model="openai/gpt-oss-120b",
            kind=ResponseKind.FINAL,
            text="Created test_calc.py.",
        ),
    ])

    controller = AgentController(
        settings=Settings(),
        gateway=gateway,
        registry=registry,
        approval_callback=lambda op, details: True,
    )

    with patch.object(sandbox_mgr, "is_docker_available", new_callable=AsyncMock, return_value=False), patch(
        "torq_code.execution.process.run_command_safe",
        side_effect=AssertionError("Host fallback must not execute when Docker is unavailable"),
    ):
        state = await controller.execute_task(
            "Create test_calc.py",
            str(tmp_path),
            mode=ExecutionMode.AGENT,
        )

    assert state.phase == RunPhase.COMPLETED
    assert "Verification Status (Blocked)" in (state.final_report or "")
    assert "Host execution is strictly blocked" in (state.final_report or "")
    assert state.working_memory is not None
    assert any(not v.passed and "BLOCKED" in v.summary for v in state.working_memory.verifications)


@pytest.mark.asyncio
async def test_agent_sandbox_repair_loop_captures_errors_and_stops_on_stall(tmp_path):
    """P0-1: Real sandbox failure triggers repair; repeated identical error with no edits halts repair loop."""
    sandbox_mgr = DockerSandboxManager()

    async def failing_job(req):
        return SandboxResult(
            status=SandboxStatus.FAILED,
            exit_code=1,
            stdout="FAILED test_app.py::test_bug - assert 1 == 2",
            stderr="",
            duration_ms=50.0,
        )

    registry = create_default_registry()
    registry.register(RunPytestTool(sandbox_manager=sandbox_mgr))

    gateway = MagicMock()
    gateway.complete = AsyncMock(side_effect=[
        InferenceResponse(
            provider="groq",
            model="openai/gpt-oss-120b",
            kind=ResponseKind.TOOL_CALLS,
            tool_calls=[
                ToolCallRequest(
                    call_id="c1",
                    name="create_file",
                    arguments={"path": "test_app.py", "content": "def test_bug():\n    assert 1 == 2\n"},
                )
            ],
        ),
        # First finalize attempt -> triggers sandbox verification -> fails -> repair prompt
        InferenceResponse(
            provider="groq",
            model="openai/gpt-oss-120b",
            kind=ResponseKind.FINAL,
            text="Done.",
        ),
        # Second finalize attempt WITHOUT editing anything -> repeats identical failure -> must stop repairing
        InferenceResponse(
            provider="groq",
            model="openai/gpt-oss-120b",
            kind=ResponseKind.FINAL,
            text="Still done.",
        ),
    ])

    controller = AgentController(
        settings=Settings(max_repair_attempts=3),
        gateway=gateway,
        registry=registry,
        approval_callback=lambda op, details: True,
    )

    with patch.object(sandbox_mgr, "execute_job", side_effect=failing_job):
        state = await controller.execute_task(
            "Create test_app.py",
            str(tmp_path),
            mode=ExecutionMode.AGENT,
        )

    assert state.phase == RunPhase.COMPLETED
    assert state.repair_attempts == 1
    assert any("assert 1 == 2" in (m.content or "") for m in state.messages if m.role.value == "user")
    assert "Verification Status (Blocked)" in (state.final_report or "")


def test_sandbox_command_includes_all_hardening_flags(tmp_path):
    """P0-3: Verify hardened Docker flags (read-only, cap-drop ALL, non-root, tmpfs, name)."""
    mgr = DockerSandboxManager()
    req = SandboxJobRequest(command=["pytest", "-v"], workspace_root=str(tmp_path))
    cmd = mgr.build_docker_run_command(
        docker_bin="docker",
        container_name="torq-sbx-unit123",
        image="torq-sandbox:latest",
        snapshot_dir=tmp_path,
        request=req,
    )
    assert "--read-only" in cmd
    cap_idx = cmd.index("--cap-drop")
    assert cmd[cap_idx + 1] == "ALL"
    user_idx = cmd.index("--user")
    assert cmd[user_idx + 1] == "1000:1000"
    assert "--tmpfs" in cmd
    tmpfs_val = cmd[cmd.index("--tmpfs") + 1]
    assert tmpfs_val.startswith("/tmp:rw,noexec,nosuid,nodev")
    assert "--name" in cmd and cmd[cmd.index("--name") + 1] == "torq-sbx-unit123"
    assert "--privileged" not in cmd
    assert not any("docker.sock" in arg for arg in cmd)


@pytest.mark.asyncio
async def test_docker_health_fails_closed_when_image_missing_no_root_fallback():
    """P0-3: Missing sandbox image must NOT fall back to python:3.11-slim."""
    from torq_code.execution.docker_manager import DockerHealthManager

    mgr = DockerHealthManager(sandbox_image="torq-nonexistent-sandbox:latest")
    mock_client = MagicMock()
    mock_client.version.return_value = {"Version": "29.0"}
    mock_client.images.get.side_effect = Exception("image not found")

    mock_docker_mod = MagicMock()
    mock_docker_mod.from_env.return_value = mock_client

    with patch.object(mgr, "find_docker_executable", return_value="docker"), patch.object(
        mgr, "is_engine_reachable_sync", return_value=True
    ), patch.object(mgr, "ensure_default_context_sync", return_value=True), patch.dict(
        "sys.modules", {"docker": mock_docker_mod}
    ):
        health = await mgr.check_health(force_refresh=True)

    assert health["available"] is False
    assert health["status"] == "image_missing"
    assert health["image"] == "torq-nonexistent-sandbox:latest"
    DockerHealthManager._instance = None


def test_docker_health_rejects_root_user_image():
    """P0-3: Images with empty or root USER metadata must fail security validation."""
    from torq_code.execution.docker_manager import DockerHealthManager

    ok_root, _ = DockerHealthManager.validate_image_security({"Config": {"User": "root"}})
    ok_empty, _ = DockerHealthManager.validate_image_security({"Config": {"User": ""}})
    ok_nonroot, _ = DockerHealthManager.validate_image_security({"Config": {"User": "sandboxuser"}})

    assert not ok_root
    assert not ok_empty
    assert ok_nonroot


@pytest.mark.asyncio
async def test_mutation_tools_block_secrets_and_metadata(tmp_path):
    """P0-4: All mutation tools reject .env, .ssh, secrets, and .torq metadata."""
    from torq_code.tools.mutations import (
        CreateDirectoryTool,
        CreateFileTool,
        DeleteDirectoryRecursiveTool,
        DeleteFileTool,
        EditFileTool,
        RenameFileTool,
        WriteFileTool,
    )

    cf = CreateFileTool()
    cd = CreateDirectoryTool()
    wf = WriteFileTool()
    ef = EditFileTool()
    rf = RenameFileTool()
    df = DeleteFileTool()
    dr = DeleteDirectoryRecursiveTool()

    # Create secret files & dirs must be rejected
    for secret_path in (".env", ".env.production", ".ssh/id_rsa", "config/secrets.json", ".torq/evil.json"):
        res = await cf.execute({"path": secret_path, "content": "KEY=VAL"}, str(tmp_path))
        assert not res.success, f"Expected create_file({secret_path}) to fail"

    for secret_dir in (".ssh", "sub/.ssh/keys", ".aws", ".torq/injected"):
        res = await cd.execute({"path": secret_dir}, str(tmp_path))
        assert not res.success, f"Expected create_directory({secret_dir}) to fail"

    # Write & edit on secret targets must fail
    assert not (await wf.execute({"path": ".env", "content": "X=1"}, str(tmp_path))).success
    assert not (await ef.execute({"path": ".env", "target": "X", "replacement": "Y"}, str(tmp_path))).success

    # Rename into secret path must fail
    (tmp_path / "safe.txt").write_text("ok", encoding="utf-8")
    assert not (await rf.execute({"source_path": "safe.txt", "target_path": ".env"}, str(tmp_path))).success

    # Delete secret or protected dir must fail
    (tmp_path / ".env").write_text("KEEP=1", encoding="utf-8")
    assert not (await df.execute({"path": ".env"}, str(tmp_path))).success
    assert (tmp_path / ".env").exists()

    torq_dir = tmp_path / ".torq" / "runs"
    torq_dir.mkdir(parents=True)
    assert not (await dr.execute({"path": ".torq"}, str(tmp_path))).success
    assert torq_dir.exists()

    # Normal source file creation must still work
    ok_res = await cf.execute({"path": "src/main.py", "content": "print('ok')\n"}, str(tmp_path))
    assert ok_res.success
    assert (tmp_path / "src" / "main.py").is_file()


@pytest.mark.asyncio
async def test_workspace_blocks_symlink_and_windows_junction_escape(tmp_path):
    """P0-4: Symlinks and Windows NTFS junctions pointing outside workspace are rejected."""
    import subprocess
    import sys
    from torq_code.errors import PathTraversalError
    from torq_code.tools.mutations import CreateFileTool
    from torq_code.workspace import is_symlink_or_junction, resolve_safe_path

    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("outside", encoding="utf-8")

    # Test real Windows NTFS junction (works unprivileged on Windows)
    link_path = ws / "linked_out"
    created_real_link = False
    if sys.platform == "win32":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(outside)],
            capture_output=True,
            text=True,
        )
        created_real_link = proc.returncode == 0
    else:
        try:
            link_path.symlink_to(outside, target_is_directory=True)
            created_real_link = True
        except OSError:
            created_real_link = False

    if created_real_link:
        assert is_symlink_or_junction(link_path) is True
        with pytest.raises(PathTraversalError):
            resolve_safe_path(str(ws), "linked_out/secret.txt")
        cf = CreateFileTool()
        res = await cf.execute({"path": "linked_out/pwn.txt", "content": "x"}, str(ws))
        assert not res.success
        assert not (outside / "pwn.txt").exists()
    else:
        # Fallback mocked junction check if OS blocks link creation
        link_path.mkdir()
        with patch("torq_code.workspace.is_symlink_or_junction", side_effect=lambda p: p.name == "linked_out"):
            with pytest.raises(PathTraversalError):
                resolve_safe_path(str(ws), "linked_out/secret.txt")


@pytest.mark.asyncio
async def test_shared_gateway_concurrent_isolation_and_circuit_breaker():
    """P0-5: Single ModelGateway shares CircuitBreakers across runs while isolating concurrent run selections."""
    import asyncio
    from torq_code.config import ProviderName
    from torq_code.errors import ProviderUnavailableError
    from torq_code.gateway import ConversationMessage, InferenceRequest, MessageRole
    from torq_code.gateway.circuit_breaker import CircuitState
    from torq_code.gateway.model_gateway import ModelGateway

    settings = Settings(
        gemini_api_key="gem-test",
        groq_api_key="groq-test",
        groq_qwen_api_key="qwen-test",
        allow_cloud_inference=True,
    )
    gw = ModelGateway(settings)

    async def fake_gemini(req):
        await asyncio.sleep(0.02)
        return InferenceResponse(
            provider="gemini",
            model=req.model or "gemini-3.8-flash",
            kind=ResponseKind.FINAL,
            text="gemini ok",
        )

    async def fake_groq(req):
        await asyncio.sleep(0.01)
        return InferenceResponse(
            provider="groq",
            model=req.model or "openai/gpt-oss-120b",
            kind=ResponseKind.FINAL,
            text="groq ok",
        )

    gw._providers[ProviderName.GEMINI].complete = fake_gemini
    gw._providers[ProviderName.GROQ].complete = fake_groq

    req_a = InferenceRequest(
        messages=[ConversationMessage(role=MessageRole.USER, content="A")],
        provider="gemini",
        model="gemini-2.5-flash",
        provider_order=["gemini", "groq", "ollama"],
        allow_cloud_inference=True,
        run_id="run-concurrent-a",
    )
    req_b = InferenceRequest(
        messages=[ConversationMessage(role=MessageRole.USER, content="B")],
        provider="groq",
        model="qwen/qwen3.8-27b",
        provider_order=["groq", "gemini", "ollama"],
        allow_cloud_inference=True,
        run_id="run-concurrent-b",
    )

    resp_a, resp_b = await asyncio.gather(gw.complete(req_a), gw.complete(req_b))
    assert resp_a.provider == "gemini"
    assert resp_a.model == "gemini-2.5-flash"
    assert resp_b.provider == "groq"
    assert resp_b.model == "qwen/qwen3.8-27b"

    # Trip Gemini circuit breaker cleanly and confirm OPEN persists on subsequent calls
    gw._providers[ProviderName.GEMINI].complete = AsyncMock(
        side_effect=ProviderUnavailableError("Gemini down", provider="gemini")
    )
    for idx in range(3):
        await gw.complete(InferenceRequest(
            messages=[ConversationMessage(role=MessageRole.USER, content=f"fail-{idx}")],
            provider_order=["gemini", "groq"],
            allow_cloud_inference=True,
            run_id=f"run-trip-{idx}",
        ))

    assert gw._circuit_breakers[ProviderName.GEMINI].state == CircuitState.OPEN
    gw._providers[ProviderName.GEMINI].complete.reset_mock()

    # Next task must skip Gemini automatically because circuit is open
    resp_after = await gw.complete(InferenceRequest(
        messages=[ConversationMessage(role=MessageRole.USER, content="next")],
        provider_order=["gemini", "groq"],
        allow_cloud_inference=True,
        run_id="run-after-open",
    ))
    assert resp_after.provider == "groq"
    assert gw._providers[ProviderName.GEMINI].complete.call_count == 0
    await gw.aclose()


@pytest.mark.asyncio
async def test_gemini_provider_respects_request_model_override():
    """P1 (6.1): GeminiProvider uses request.model rather than ignoring it for self._model_id."""
    from torq_code.gateway import ConversationMessage, InferenceRequest, MessageRole
    from torq_code.providers.gemini_provider import GeminiProvider

    provider = GeminiProvider(Settings(gemini_api_key="gem-key", gemini_model="gemini-3.8-flash"))
    mock_part = MagicMock()
    mock_part.function_call = None
    mock_part.text = "Overridden model reply"
    mock_part.thought = False
    mock_candidate = MagicMock()
    mock_candidate.content.parts = [mock_part]
    mock_candidate.finish_reason = "STOP"
    mock_raw = MagicMock()
    mock_raw.candidates = [mock_candidate]
    mock_raw.usage_metadata = None

    mock_client = MagicMock()
    mock_client.aio.models.generate_content = AsyncMock(return_value=mock_raw)
    provider._client = mock_client

    req = InferenceRequest(
        messages=[ConversationMessage(role=MessageRole.USER, content="hi")],
        model="gemini-2.5-flash",
    )
    resp = await provider.complete(req)
    assert mock_client.aio.models.generate_content.call_args.kwargs["model"] == "gemini-2.5-flash"
    assert resp.model == "gemini-2.5-flash"


@pytest.mark.asyncio
async def test_tool_registry_schema_validation_and_async_timeout(tmp_path):
    """P1 (6.2): ToolRegistry validates schema args and enforces real asyncio.wait_for timeouts."""
    import asyncio
    from torq_code.errors import ToolTimeoutError, ToolValidationError
    from torq_code.tools import PermissionCategory, ToolHandler, ToolMetadata, ToolResult

    class SlowTool(ToolHandler):
        def get_metadata(self) -> ToolMetadata:
            return ToolMetadata(
                name="slow_test_tool",
                description="Slow tool",
                parameters={
                    "type": "object",
                    "properties": {"count": {"type": "integer"}},
                    "required": ["count"],
                },
                permission=PermissionCategory.READ_ONLY,
                requires_approval=False,
                timeout_seconds=1,
            )

        async def execute(self, arguments, workspace_root: str) -> ToolResult:
            await asyncio.sleep(2.5)
            return ToolResult(success=True, output="done")

    reg = create_default_registry()
    reg.register(SlowTool())

    with pytest.raises(ToolValidationError):
        await reg.execute("slow_test_tool", {}, str(tmp_path))
    with pytest.raises(ToolValidationError):
        await reg.execute("slow_test_tool", {"count": "not_an_int"}, str(tmp_path))
    with pytest.raises(ToolValidationError):
        await reg.execute("slow_test_tool", {"count": True}, str(tmp_path))
    with pytest.raises(ToolValidationError):
        await reg.execute("slow_test_tool", {"count": 1, "extra_unknown": "x"}, str(tmp_path))

    with pytest.raises(ToolTimeoutError):
        await reg.execute("slow_test_tool", {"count": 1}, str(tmp_path))


@pytest.mark.asyncio
async def test_plan_mode_persists_plan_artifact_and_checkpoint_provenance(tmp_path):
    """P1 (6.3 & 6.4): Plan mode persists .torq/plans/<run_id>.md; checkpoints keep full provenance."""
    from torq_code.agent.checkpoint import RunCheckpointManager
    from torq_code.errors import ToolPermissionError

    gateway = MagicMock()
    gateway.complete = AsyncMock(return_value=InferenceResponse(
        provider="groq",
        model="qwen/qwen3.8-27b",
        kind=ResponseKind.FINAL,
        text="## Implementation Plan: Demo\n- [ ] Step 1: Add core\n- [ ] Step 2: Test",
    ))

    controller = AgentController(settings=Settings(), gateway=gateway, registry=create_default_registry())
    with pytest.raises(ToolPermissionError):
        controller.validate_tool_permission_for_mode("create_file", ExecutionMode.PLAN)

    plan_state = await controller.execute_task(
        "Design demo plan",
        str(tmp_path),
        mode=ExecutionMode.PLAN,
        run_id="run-plan-123",
        requested_provider="groq",
        requested_model="qwen/qwen3.8-27b",
    )
    plan_file = tmp_path / ".torq" / "plans" / "run-plan-123.md"
    assert plan_file.is_file()
    assert "Implementation Plan: Demo" in plan_file.read_text(encoding="utf-8")

    # Save checkpoint with fallback provenance and confirm restore preserves it
    plan_state.fallback_used = True
    plan_state.fallback_reason = "Failover from groq to gemini"
    plan_state.active_provider = "gemini"
    plan_state.active_model = "gemini-3.8-flash"
    cp = RunCheckpointManager.save_checkpoint(str(tmp_path), plan_state, "sess-p1")
    loaded = RunCheckpointManager.get_latest_paused_checkpoint(str(tmp_path), "sess-p1")
    assert loaded is not None
    assert loaded.requested_provider == "groq"
    assert loaded.requested_model == "qwen/qwen3.8-27b"
    assert loaded.fallback_used is True
    assert loaded.fallback_reason == "Failover from groq to gemini"
    assert loaded.active_provider == "gemini"
    assert loaded.active_model == "gemini-3.8-flash"

    gateway2 = MagicMock()
    gateway2.complete = AsyncMock(return_value=InferenceResponse(
        provider="gemini",
        model="gemini-3.8-flash",
        kind=ResponseKind.FINAL,
        text="Resumed cleanly.",
    ))
    resumed_ctrl = AgentController(settings=Settings(), gateway=gateway2, registry=create_default_registry())
    resumed_state = await resumed_ctrl.execute_task(
        "continue",
        str(tmp_path),
        resumed_checkpoint=loaded,
    )
    assert resumed_state.requested_provider == "groq"
    assert resumed_state.requested_model == "qwen/qwen3.8-27b"
    assert resumed_state.fallback_used is True


def test_sqlite_session_persistence_across_restart_and_workspace_switch(tmp_path):
    """P1 (6.5): Conversations survive restart, workspace switches, and scrub secret tokens."""
    from starlette.testclient import TestClient
    from torq_code.agent.state import RunState
    from torq_code.ui.app import create_ui_app

    ws_a = tmp_path / "proj_a"
    ws_b = tmp_path / "proj_b"
    ws_a.mkdir()
    ws_b.mkdir()
    db_file = tmp_path / "sessions.db"

    app1 = create_ui_app(workspace_root=str(ws_a), settings=Settings(), session_db_path=db_file)
    c1 = TestClient(app1, headers={"X-TORQ-Token": getattr(app1.state, "api_token", "")})

    mock_state = RunState(
        run_id="run-persist-1",
        task="Inspect GEMINI_API_KEY=AIzaSySecret1234567890abcdef",
        workspace_root=str(ws_a),
        phase=RunPhase.COMPLETED,
        final_report="Checked safely without leaking secrets.",
    )
    with patch("torq_code.ui.app.AgentController.execute_task", new_callable=AsyncMock, return_value=mock_state):
        res = c1.post("/api/task", json={
            "session_id": "session-1",
            "task": "Inspect GEMINI_API_KEY=AIzaSySecret1234567890abcdef",
            "offline": True,
        })
        assert res.status_code == 200

    # Switch to Workspace B -> initializes B cleanly without erasing A
    sw_b = c1.post("/api/workspace/switch", json={"path": str(ws_b)})
    assert sw_b.status_code == 200
    assert c1.get("/api/sessions/session-1").json()["history"] == []

    # Simulate full server restart pointing back to Workspace A
    app2 = create_ui_app(workspace_root=str(ws_a), settings=Settings(), session_db_path=db_file)
    anon_restart = TestClient(app2)
    assert anon_restart.get("/api/sessions/session-1").status_code == 401
    c2 = TestClient(app2, headers={"X-TORQ-Token": getattr(app2.state, "api_token", "")})
    restored = c2.get("/api/sessions/session-1").json()
    assert len(restored["history"]) == 1
    assert "AIzaSySecret1234567890abcdef" not in str(restored)
    assert "[REDACTED_SECRET]" in str(restored)


def test_local_api_auth_cors_origin_and_file_boundaries(tmp_path):
    """Phase 7: Unauthenticated writes, cross-origin reads/writes, secret creation, & unsafe workspace switches blocked."""
    from starlette.testclient import TestClient
    from torq_code.ui.app import create_ui_app
    from torq_code.workspace.snapshot import WorkspaceSnapshotManager

    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / ".env").write_text("KEEP_SECRET=1\n", encoding="utf-8")
    ssh_dir = tmp_path / ".ssh"
    ssh_dir.mkdir()

    app = create_ui_app(
        workspace_root=str(tmp_path),
        settings=Settings(),
        session_db_path=tmp_path / "sec_sessions.db",
    )

    # 1. Unauthenticated client (no X-TORQ-Token)
    anon = TestClient(app)
    assert anon.post("/api/file/create", json={"path": "pwn.py", "content": "x"}).status_code == 401
    assert anon.post("/api/file/save", json={"path": "app.py", "content": "pwn"}).status_code == 401
    assert anon.delete("/api/file?path=app.py").status_code == 401
    assert anon.post("/api/workspace/switch", json={"path": str(tmp_path)}).status_code == 401
    assert anon.post("/api/runs/run-1/approve").status_code == 401
    assert anon.post("/api/runs/run-1/discard").status_code == 401
    assert anon.post("/api/task", json={"task": "hello", "offline": True}).status_code == 401
    assert not (tmp_path / "pwn.py").exists()

    # 2. Cross-origin requests blocked even on GET endpoints
    cross_get = anon.get("/api/file?path=app.py", headers={"Origin": "https://evil.example"})
    assert cross_get.status_code == 403
    assert "access-control-allow-origin" not in {k.lower() for k in cross_get.headers}

    cross_post = anon.post(
        "/api/task",
        json={"task": "hello"},
        headers={"Origin": "https://evil.example", "X-TORQ-Token": app.state.api_token},
    )
    assert cross_post.status_code == 403

    # 3. GET / injects per-session API token into meta tag for legitimate browser UI
    index_res = anon.get("/")
    assert index_res.status_code == 200
    assert f'<meta name="torq-api-token" content="{app.state.api_token}">' in index_res.text

    # 4. Authenticated client enforces secret, protected metadata, and workspace switch boundaries
    auth = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})
    assert auth.post("/api/file/create", json={"path": ".env.secret", "content": "X=1"}).status_code == 400
    assert auth.post("/api/directory/create", json={"path": ".ssh/keys"}).status_code == 400
    assert auth.delete("/api/file?path=.env").status_code == 400
    assert auth.delete("/api/file?path=.torq").status_code == 400
    assert auth.post("/api/workspace/switch", json={"path": str(ssh_dir)}).status_code == 403

    # 5. Snapshot apply blocks secret writes injected inside snapshot while applying valid files
    run_id = "run-sec-apply"
    snap_dir = WorkspaceSnapshotManager.create_snapshot(run_id, str(tmp_path))
    (snap_dir / "feature.py").write_text("print('safe')\n", encoding="utf-8")
    (snap_dir / ".env").write_text("OVERWRITTEN=BAD\n", encoding="utf-8")
    applied = WorkspaceSnapshotManager.apply_snapshot(run_id, str(tmp_path))
    assert "feature.py" in applied
    assert ".env" not in applied
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "KEEP_SECRET=1\n"
    assert (tmp_path / "feature.py").is_file()


@pytest.mark.asyncio
async def test_phase9_ollama_single_flight_and_lifespan_shutdown(tmp_path):
    """Phase 9: OllamaRuntimeManager reuses live process and FastAPI lifespan shuts down cleanly."""
    from starlette.testclient import TestClient
    from torq_code.providers.ollama_runtime import OllamaRuntimeManager
    from torq_code.ui.app import create_ui_app
    from torq_code.workspace.watcher import WorkspaceWatcher

    mgr = OllamaRuntimeManager()
    mock_proc = MagicMock()
    mock_proc.pid = 42424
    mock_proc.poll.return_value = None  # Still running

    with patch.object(mgr, "find_ollama_executable", return_value="ollama.exe"), patch.object(
        mgr, "is_server_reachable_sync", return_value=False
    ), patch("torq_code.providers.ollama_runtime.popen_safe", return_value=mock_proc) as mock_popen:
        ok1, _ = mgr.start_background_process()
        ok2, msg2 = mgr.start_background_process()
        assert ok1 is True and ok2 is True
        assert "Reusing" in msg2
        assert mock_popen.call_count == 1
        mgr.stop_background_process()
        mock_proc.terminate.assert_called_once()

    app = create_ui_app(
        workspace_root=str(tmp_path),
        settings=Settings(),
        session_db_path=tmp_path / "lifespan.db",
    )
    with patch.object(app.state.gateway, "aclose", new_callable=AsyncMock) as mock_aclose, patch.object(
        WorkspaceWatcher.get_instance(), "stop"
    ) as mock_watcher_stop:
        with TestClient(app) as client:
            assert client.get("/api/status").status_code == 200
            calls_during_run = mock_watcher_stop.call_count
        mock_aclose.assert_awaited_once()
        assert mock_watcher_stop.call_count == calls_during_run + 1
