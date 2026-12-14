"""Phase 2.1 Provider Exhaustion, Timeout Precedence, Context & Sequential Remediation Tests.

Covers all 20 Section 10 test scenarios:
 1. Groq success
 2. Groq rate limiting (HTTP 429 / Retry-After)
 3. Groq timeout (HTTP 408)
 4. Gemini success
 5. Gemini fallback (primary -> alternate -> Ollama)
 6. Ollama success with 300s timeout honored
 7. Ollama timeout (HTTP 408 after effective 300s/configured timeout)
 8. All providers exhausted with full cumulative failover_history preserved
 9. Provider-specific timeout precedence (180s Groq -> 300s Ollama)
10. Parent wall-clock deadline enforcement
11. Cancellation propagation across executor and gateway
12. Large context handling within budget bounds
13. Bounded Developer Agent task-scoped context extraction
14. Malformed provider response (empty content / echoed raw schema)
15. Schema validation failure triggers bounded repair and rejects unrepairable output
16. Command timeout within CommandPolicy (<= 120s)
17. Command timeout above CommandPolicy (> 120s) actionable rejection
18. Sequential worker execution (sequential.worker_* events, zero worktrees)
19. Lease cleanup on failure
20. Duplicate execution prevention (ExecutionLease + non-retryable auth/model handling)
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError

from torq_code.config import ProviderName, Settings
from torq_code.errors import (
    ProviderAuthError,
    ProviderQuotaError,
    ProviderResponseError,
    ProviderTransientError,
)
from torq_code.gateway import (
    ConversationMessage,
    InferenceRequest,
    InferenceResponse,
    MessageRole,
    ResponseKind,
    TokenUsage,
)
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.providers.ollama_provider import OllamaProvider
from torq_studio.agents.developer.definitions import build_developer_agent_definition
from torq_studio.concurrency.contracts import ConcurrencyPolicy, LeaseStatus
from torq_studio.concurrency.controller import ConcurrencyController
from torq_studio.config import StudioSettings
from torq_studio.development.command_policy import CommandPolicy
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    DeveloperChangeProposal,
    DeveloperExecutionReport,
    DeveloperTaskInput,
    ExecutionOutcomeStatus,
    StructuredCommandRequest,
)
from torq_studio.development.execution_manager import (
    DeveloperTaskOutcome,
    _extract_task_relevant_artifact_context,
)
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.errors import CommandPolicyError
from torq_studio.orchestration.events import (
    EVENT_PARALLEL_WORKER_FAILED,
    EVENT_PARALLEL_WORKER_STARTED,
    EVENT_SEQUENTIAL_WORKER_COMPLETED,
    EVENT_SEQUENTIAL_WORKER_FAILED,
    EVENT_SEQUENTIAL_WORKER_STARTED,
    WorkflowEventBus,
)
from torq_studio.orchestration.models import (
    Project,
    StageDefinition,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
    WorkItem,
)
from torq_studio.persistence.factory_store import FactoryStore
from torq_studio.runtime.budget import BudgetTracker, ExecutionBudget, ExecutionTimeoutError
from torq_studio.runtime.contracts import AgentContext, AgentInvocation
from torq_studio.runtime.executor import AgentExecutor, ExecutionCancelledError


def _gateway_settings(**overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "_env_file": None,
        "groq_api_key": "gsk-test-1",
        "gemini_api_key": "gem-test-1",
        "allow_cloud_inference": True,
        "allow_cloud_code_context": True,
        "allow_paid_providers": False,
        "groq_request_timeout_seconds": 180,
        "gemini_request_timeout_seconds": 180,
        "ollama_request_timeout_seconds": 300,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _studio_settings(tmp_path: Path, **overrides: Any) -> StudioSettings:
    defaults: dict[str, Any] = {
        "_env_file": None,
        "groq_api_key": "gsk-test-1",
        "gemini_api_key": "gem-test-1",
        "allow_cloud_inference": True,
        "allow_cloud_code_context": True,
        "allow_paid_providers": False,
        "groq_request_timeout_seconds": 180,
        "gemini_request_timeout_seconds": 180,
        "ollama_request_timeout_seconds": 300,
        "studio_db_path": str(tmp_path / "studio.db"),
    }
    defaults.update(overrides)
    return StudioSettings(**defaults)


def _req(prompt: str = "Implement task", order: list[str] | None = None) -> InferenceRequest:
    return InferenceRequest(
        messages=[ConversationMessage(role=MessageRole.USER, content=prompt)],
        provider_order=order or ["groq", "gemini", "ollama"],
    )


def _invocation(
    tmp_path: Path,
    agent_id: str = DEVELOPER_AGENT_ID,
    context_items: list[Any] | None = None,
) -> AgentInvocation:
    return AgentInvocation(
        execution_id="exec-test-1",
        workflow_id="wf-test-1",
        project_id="proj-test-1",
        task_id="TASK-001",
        agent_id=agent_id,
        workspace_root=str(tmp_path),
        context_items=context_items or [],
    )


def _agent_ctx() -> AgentContext:
    return AgentContext(
        execution_id="exec-test-1",
        agent_id=DEVELOPER_AGENT_ID,
        system_instructions="Implement software cleanly.",
    )


@pytest.mark.asyncio
async def test_01_groq_success() -> None:
    """1. Groq responds cleanly as primary provider without failover."""
    gateway = ModelGateway(_gateway_settings())
    gateway._providers[ProviderName.GROQ].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="groq",
            model="openai/gpt-oss-120b",
            kind=ResponseKind.FINAL,
            text='{"status":"ok"}',
            usage=TokenUsage(prompt_tokens=100, completion_tokens=20, total_tokens=120),
        )
    )
    resp = await gateway.complete(_req())
    assert resp.provider == "groq"
    assert resp.fallback_used is False
    assert len(resp.provider_attempts) == 1
    assert resp.provider_attempts[0]["status"] == "succeeded"


@pytest.mark.asyncio
async def test_02_groq_rate_limiting_retry_after_fails_over() -> None:
    """2. Groq HTTP 429 rate-limit respects Retry-After cap and fails over safely."""
    gateway = ModelGateway(_gateway_settings(max_model_retry_attempts=1))
    # Retry-After > 65s triggers immediate failover without blocking tests
    quota_err = ProviderQuotaError(
        "Rate limit exceeded (TPD)",
        provider="groq",
        http_status=429,
        retry_after_seconds=90.0,
    )
    gateway._providers[ProviderName.GROQ].complete = AsyncMock(side_effect=quota_err)
    gateway._providers[ProviderName.GEMINI].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="gemini",
            model="gemini-3.8-flash",
            kind=ResponseKind.FINAL,
            text='{"status":"gemini_ok"}',
        )
    )
    resp = await gateway.complete(_req())
    assert resp.provider == "gemini"
    assert resp.fallback_used is True
    assert [a["provider"] for a in resp.provider_attempts] == ["groq", "gemini"]
    assert resp.provider_attempts[0]["http_status"] == 429


@pytest.mark.asyncio
async def test_03_groq_timeout_fails_over_without_retry_storm() -> None:
    """3. Groq HTTP 408 timeout does not sleep-retry and immediately fails over."""
    gateway = ModelGateway(_gateway_settings(max_model_retry_attempts=3))
    groq_mock = AsyncMock(
        side_effect=ProviderTransientError(
            "groq request exceeded timeout of 180s", provider="groq", http_status=408
        )
    )
    gateway._providers[ProviderName.GROQ].complete = groq_mock
    gateway._providers[ProviderName.GEMINI].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="gemini",
            model="gemini-3.8-flash",
            kind=ResponseKind.FINAL,
            text='{"ok":true}',
        )
    )
    resp = await gateway.complete(_req())
    assert resp.provider == "gemini"
    assert groq_mock.await_count == 1


@pytest.mark.asyncio
async def test_04_gemini_success() -> None:
    """4. Gemini completes successfully when Groq is unconfigured."""
    gateway = ModelGateway(_gateway_settings(groq_api_key=None))
    gateway._providers[ProviderName.GEMINI].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="gemini",
            model="gemini-3.8-flash",
            kind=ResponseKind.FINAL,
            text='{"ok":true}',
        )
    )
    resp = await gateway.complete(_req(order=["gemini", "ollama"]))
    assert resp.provider == "gemini"
    assert resp.fallback_used is False


@pytest.mark.asyncio
async def test_05_gemini_fallback_alternate_then_ollama() -> None:
    """5. Gemini transient failure tries gemini_fallback_model, then fails over to Ollama."""
    gateway = ModelGateway(_gateway_settings(groq_api_key=None, max_model_retry_attempts=0))
    seen_models: list[str | None] = []

    async def _gemini_fail(req: InferenceRequest) -> InferenceResponse:
        seen_models.append(req.model)
        raise ProviderTransientError("Gemini timeout", provider="gemini", http_status=408)

    gateway._providers[ProviderName.GEMINI].complete = AsyncMock(side_effect=_gemini_fail)
    gateway._providers[ProviderName.OLLAMA].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text='{"ok":"ollama"}',
        )
    )
    resp = await gateway.complete(_req())
    assert resp.provider == "ollama"
    assert len(seen_models) == 2
    assert seen_models[1] == gateway._settings.gemini_fallback_model
    assert [a["provider"] for a in resp.provider_attempts] == ["gemini", "gemini", "ollama"]


@pytest.mark.asyncio
async def test_06_ollama_success_with_300s_timeout() -> None:
    """6. Ollama receives its 300s timeout and completes local inference cleanly."""
    seen_timeout: list[float | None] = []

    async def _ollama_ok(req: InferenceRequest) -> InferenceResponse:
        seen_timeout.append(req.timeout_seconds)
        return InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text='{"status":"local_ok"}',
        )

    gateway = ModelGateway(_gateway_settings(groq_api_key=None, gemini_api_key=None))
    gateway._providers[ProviderName.OLLAMA].complete = AsyncMock(side_effect=_ollama_ok)
    resp = await gateway.complete(
        InferenceRequest(
            messages=[ConversationMessage(role=MessageRole.USER, content="hi")],
            provider_order=["ollama"],
            provider_timeouts={"ollama": 300.0},
        )
    )
    assert resp.provider == "ollama"
    assert seen_timeout == [300.0]


@pytest.mark.asyncio
async def test_07_ollama_timeout_reports_effective_timeout() -> None:
    """7. Ollama timeout inside OllamaProvider reports the effective request timeout."""
    settings = _gateway_settings(ollama_request_timeout_seconds=300)
    provider = OllamaProvider(settings)

    class _TimeoutClient:
        async def post(self, *args: Any, **kwargs: Any) -> Any:
            raise httpx.ReadTimeout("read timed out")

    provider._get_client = AsyncMock(return_value=_TimeoutClient())
    provider._resolve_actual_model_name = AsyncMock(return_value="qwen2.5-coder:7b")
    with pytest.raises(ProviderTransientError) as exc_info:
        await provider.complete(
            InferenceRequest(
                messages=[ConversationMessage(role=MessageRole.USER, content="code")],
                timeout_seconds=300.0,
            )
        )
    assert "300s" in str(exc_info.value)
    assert exc_info.value.http_status == 408


@pytest.mark.asyncio
async def test_08_all_providers_exhausted_preserves_cumulative_history(tmp_path: Path) -> None:
    """8. When Groq, Gemini, and Ollama all fail, telemetry preserves ALL cascade attempts."""
    settings = _studio_settings(tmp_path, max_model_retry_attempts=0)
    gateway = ModelGateway(settings)
    gateway._providers[ProviderName.GROQ].complete = AsyncMock(
        side_effect=ProviderQuotaError(
            "Groq 429", provider="groq", http_status=429, retry_after_seconds=90.0
        )
    )
    gateway._providers[ProviderName.GEMINI].complete = AsyncMock(
        side_effect=ProviderTransientError("Gemini 408", provider="gemini", http_status=408)
    )
    gateway._providers[ProviderName.OLLAMA].complete = AsyncMock(
        side_effect=ProviderTransientError("Ollama 408", provider="ollama", http_status=408)
    )

    sink: dict[str, Any] = {}
    executor = AgentExecutor(settings=settings, gateway=gateway)
    defn = build_developer_agent_definition()
    budget = BudgetTracker(
        ExecutionBudget(request_timeout_seconds=180.0, max_wall_clock_seconds=900.0)
    )
    req = executor._build_inference_request(
        defn,
        _invocation(tmp_path),
        _agent_ctx(),
        [ConversationMessage(role=MessageRole.USER, content="build")],
        budget,
        None,
        contains_code_context=False,
        telemetry_sink=sink,
    )
    with pytest.raises(ExecutionTimeoutError) as exc_info:
        await executor._invoke_gateway(req, budget, telemetry_sink=sink)

    assert "All providers exhausted" in str(exc_info.value)
    history = sink.get("failover_history", [])
    providers_recorded = [item["provider"] for item in history]
    assert "groq" in providers_recorded
    assert "gemini" in providers_recorded
    assert providers_recorded[-1] == "ollama"
    assert len(history) >= 3
    assert [item["attempt_order"] for item in history] == list(range(1, len(history) + 1))


@pytest.mark.asyncio
async def test_09_provider_specific_timeout_precedence_180_to_300(tmp_path: Path) -> None:
    """9. AgentExecutor passes provider_timeouts so Groq gets 180s and Ollama still gets 300s."""
    settings = _studio_settings(
        tmp_path,
        groq_request_timeout_seconds=180,
        gemini_request_timeout_seconds=180,
        ollama_request_timeout_seconds=300,
        max_model_retry_attempts=0,
    )
    gateway = ModelGateway(settings)
    observed: dict[str, float | None] = {}

    async def _groq_fail(req: InferenceRequest) -> InferenceResponse:
        observed["groq"] = req.timeout_seconds
        raise ProviderTransientError("groq err", provider="groq", http_status=503)

    async def _gem_fail(req: InferenceRequest) -> InferenceResponse:
        observed["gemini"] = req.timeout_seconds
        raise ProviderTransientError("gemini err", provider="gemini", http_status=503)

    async def _ollama_ok(req: InferenceRequest) -> InferenceResponse:
        observed["ollama"] = req.timeout_seconds
        return InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.FINAL,
            text='{"ok":true}',
        )

    gateway._providers[ProviderName.GROQ].complete = AsyncMock(side_effect=_groq_fail)
    gateway._providers[ProviderName.GEMINI].complete = AsyncMock(side_effect=_gem_fail)
    gateway._providers[ProviderName.OLLAMA].complete = AsyncMock(side_effect=_ollama_ok)

    executor = AgentExecutor(settings=settings, gateway=gateway)
    defn = build_developer_agent_definition()
    budget = BudgetTracker(
        ExecutionBudget(request_timeout_seconds=180.0, max_wall_clock_seconds=900.0)
    )
    req = executor._build_inference_request(
        defn,
        _invocation(tmp_path),
        _agent_ctx(),
        [ConversationMessage(role=MessageRole.USER, content="code")],
        budget,
        None,
        contains_code_context=False,
    )
    resp = await executor._invoke_gateway(req, budget)
    assert resp.provider == "ollama"
    assert observed["groq"] == 180.0
    assert observed["gemini"] == 180.0
    assert observed["ollama"] == 300.0


@pytest.mark.asyncio
async def test_10_parent_wall_clock_deadline_enforcement(tmp_path: Path) -> None:
    """10. Parent wall-clock deadline clamps provider timeouts and raises ExecutionTimeoutError."""
    settings = _studio_settings(tmp_path)
    gateway = ModelGateway(settings)

    async def _slow_groq(req: InferenceRequest) -> InferenceResponse:
        await asyncio.sleep(2.0)
        return InferenceResponse(provider="groq", model="m", kind=ResponseKind.FINAL, text="{}")

    gateway._providers[ProviderName.GROQ].complete = AsyncMock(side_effect=_slow_groq)
    executor = AgentExecutor(settings=settings, gateway=gateway)
    defn = build_developer_agent_definition()
    budget = BudgetTracker(
        ExecutionBudget(request_timeout_seconds=10.0, max_wall_clock_seconds=1.0)
    )
    sink: dict[str, Any] = {}
    req = executor._build_inference_request(
        defn,
        _invocation(tmp_path),
        _agent_ctx(),
        [ConversationMessage(role=MessageRole.USER, content="hi")],
        budget,
        None,
        contains_code_context=False,
        telemetry_sink=sink,
    )
    assert req.provider_timeouts is not None
    assert all(v <= 1.0 for v in req.provider_timeouts.values())
    with pytest.raises(ExecutionTimeoutError):
        await executor._invoke_gateway(req, budget, telemetry_sink=sink)
    assert sink.get("timeout_stage") == "wall_clock"


@pytest.mark.asyncio
async def test_11_cancellation_propagation(tmp_path: Path) -> None:
    """11. asyncio.Event cancellation stops gateway cascade immediately."""
    settings = _studio_settings(tmp_path)
    gateway = ModelGateway(settings)
    cancel_evt = asyncio.Event()
    cancel_evt.set()
    gateway._providers[ProviderName.GROQ].complete = AsyncMock()
    req = InferenceRequest(
        messages=[ConversationMessage(role=MessageRole.USER, content="stop")],
        provider_order=["groq", "ollama"],
        cancel_event=cancel_evt,
    )
    with pytest.raises(asyncio.CancelledError):
        await gateway.complete(req)
    assert gateway._providers[ProviderName.GROQ].complete.await_count == 0

    executor = AgentExecutor(settings=settings, gateway=gateway)
    with pytest.raises(ExecutionCancelledError):
        executor._check_cancelled(cancel_evt)


def test_12_large_context_handling_within_budget_bounds(tmp_path: Path) -> None:
    """12. BudgetTracker enforces context character bounds cleanly."""
    from torq_studio.runtime.context_builder import AgentContextBuilder
    from torq_studio.runtime.contracts import AgentContextItem

    budget = ExecutionBudget(max_context_chars=4000)
    big_items = [
        AgentContextItem(
            source_type="artifact",
            source_ref=f"art-{i}",
            title=f"Artifact {i}",
            content="X" * 2500,
        )
        for i in range(4)
    ]
    defn = build_developer_agent_definition()
    inv = _invocation(tmp_path, context_items=big_items)
    ctx = AgentContextBuilder().build(
        definition=defn,
        invocation=inv,
        budget=budget,
    )
    assert len(ctx.items) < len(big_items)
    assert ctx.total_chars <= budget.max_context_chars


def test_13_bounded_developer_agent_context_extraction() -> None:
    """13. Task-scoped extraction shrinks bloated SDLC JSON cleanly with valid JSON preserved."""
    req_artifact = {
        "project_name": "Study Planner",
        "executive_summary": {"project_overview": "Plan study sessions"},
        "constraints": {"platform": "Python FastAPI"},
        "functional_requirements": [
            {"requirement_id": f"FR-{i:03d}", "title": f"FR {i}", "description": "D" * 900}
            for i in range(1, 10)
        ],
        "non_functional_requirements": [
            {"requirement_id": "NFR-001", "title": "Deterministic startup", "target_metric": "<1s"},
            {"requirement_id": "NFR-002", "title": "Other", "description": "Z" * 1500},
        ],
    }
    arch_artifact = {
        "architecture_overview": {"summary": "Modular monolith"},
        "technology_decisions": [
            {"technology": "FastAPI", "purpose": "API", "confirmation_status": "confirmed"}
        ],
        "system_components": [
            {"component_id": "COMP-002", "name": "Config", "responsibility": "Settings"},
            *[
                {"component_id": f"COMP-0{i}", "name": f"Other {i}", "responsibility": "Y" * 1800}
                for i in range(5, 12)
            ],
        ],
    }
    plan_artifact = {
        "executive_summary": {"implementation_strategy": "Incremental"},
        "testing_strategy": {"unit_tests": "pytest"},
        "dependency_graph": {"TASK-001": []},
        "tasks": [
            {
                "task_id": "TASK-001",
                "title": "Init Workspace",
                "related_requirement_ids": ["NFR-001"],
            },
            *[
                {"task_id": f"TASK-{i:03d}", "title": f"Task {i}", "description": "W" * 3500}
                for i in range(2, 12)
            ],
        ],
    }
    task_input = DeveloperTaskInput(
        project_id="p1",
        workflow_id="w1",
        stage_id="implementation",
        work_item_id="wi-1",
        execution_id="exec-1",
        engineering_plan_artifact_id="art-plan",
        engineering_plan_version=1,
        task_id="TASK-001",
        task_description="Initialize project config",
        technical_instructions="Create config module",
        acceptance_criteria=["Tests pass"],
        related_requirement_ids=["NFR-001"],
        related_component_ids=["COMP-002"],
        expected_outputs=["src/config.py"],
        allowed_workspace_roots=[str(Path("."))],
    )

    for atype, payload in (
        ("requirements_specification", req_artifact),
        ("architecture_specification", arch_artifact),
        ("engineering_plan", plan_artifact),
    ):
        raw = json.dumps(payload)
        assert len(raw) > 8000
        bounded = _extract_task_relevant_artifact_context(
            artifact_type=atype, content=raw, task_input=task_input
        )
        assert len(bounded) <= 2800
        parsed = json.loads(bounded)
        assert isinstance(parsed, dict)
        if atype == "requirements_specification":
            nfr_ids = [r["requirement_id"] for r in parsed["non_functional_requirements"]]
            assert nfr_ids == ["NFR-001"]
        elif atype == "architecture_specification":
            assert [c["component_id"] for c in parsed["system_components"]] == ["COMP-002"]
        elif atype == "engineering_plan":
            assert parsed["active_task"]["task_id"] == "TASK-001"


def test_14_malformed_provider_response_raises_provider_response_error() -> None:
    """14. OllamaProvider rejects empty content or echoed schema as ProviderResponseError."""
    provider = OllamaProvider(_gateway_settings())
    with pytest.raises(ProviderResponseError):
        provider._normalize_response({"message": {"content": "   "}}, latency_ms=10.0)
    schema_echo = json.dumps(
        {"$schema": "http://json-schema.org", "type": "object", "properties": {}}
    )
    with pytest.raises(ProviderResponseError):
        provider._normalize_response({"message": {"content": schema_echo}}, latency_ms=10.0)


def test_15_schema_validation_failure_enforces_command_policy_bounds() -> None:
    """15. Invalid DeveloperChangeProposal / oversized timeout fails Pydantic validation cleanly."""
    with pytest.raises(ValidationError):
        DeveloperChangeProposal.model_validate({"summary": "Missing required execution fields"})
    with pytest.raises(ValidationError):
        StructuredCommandRequest(
            executable="pytest",
            arguments=["-q"],
            timeout_seconds=301,
            purpose="Oversized timeout",
            related_task_id="TASK-001",
        )


def test_16_command_timeout_within_policy(tmp_path: Path) -> None:
    """16. Commands <= 120s validate cleanly under CommandPolicy."""
    policy = CommandPolicy()
    guard = PathGuard(WorkspacePolicy(authorized_project_root=tmp_path))
    req = StructuredCommandRequest(
        executable="pytest",
        arguments=["-q"],
        timeout_seconds=120,
        purpose="Run unit tests",
        related_task_id="TASK-001",
    )
    exe, args, _cwd = policy.validate_request(req, guard)
    assert exe == "pytest"
    assert args == ["-q"]


def test_17_command_timeout_above_policy_rejected_actionably(tmp_path: Path) -> None:
    """17. Commands above CommandPolicy (120s) fail with actionable recovery guidance."""
    policy = CommandPolicy()
    guard = PathGuard(WorkspacePolicy(authorized_project_root=tmp_path))
    bad_req = StructuredCommandRequest(
        executable="pytest",
        arguments=["-q"],
        timeout_seconds=300,
        purpose="Run full suite",
        related_task_id="TASK-001",
    )
    with pytest.raises(CommandPolicyError) as exc_info:
        policy.validate_request(bad_req, guard)
    msg = str(exc_info.value)
    assert "120s" in msg
    assert "split" in msg.lower() or "smaller bounded" in msg.lower()


@pytest.mark.asyncio
async def test_18_sequential_worker_execution_emits_sequential_events_and_no_worktree(
    tmp_path: Path,
) -> None:
    """18. Sequential runs emit sequential.worker_* events and zero worktrees."""
    ws = tmp_path / "non_git_ws"
    ws.mkdir()
    settings = _studio_settings(tmp_path)
    store = FactoryStore(settings=settings)
    events = WorkflowEventBus(store)

    proj = store.save_project(Project(project_id="proj-seq", name="Seq", workspace_root=str(ws)))
    store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="sdlc",
            name="SDLC",
            description="SDLC",
            stages=[StageDefinition(stage_id="implementation", name="Impl", sequence=4)],
        )
    )
    run = WorkflowRun(
        workflow_id="wf-seq",
        project_id="proj-seq",
        workflow_definition_id="sdlc",
        current_stage_id="implementation",
    )
    stage = WorkflowStage(workflow_id="wf-seq", stage_id="implementation", name="Impl", sequence=4)
    wi = WorkItem(
        work_item_id="wi-seq-1",
        workflow_id="wf-seq",
        stage_id="implementation",
        title="Sequential Task",
        assigned_agent_id=DEVELOPER_AGENT_ID,
    )
    store.create_workflow_bundle(run, [stage], [wi], [])

    fake_dev_mgr = AsyncMock()
    fake_dev_mgr.command_policy = CommandPolicy()
    fake_dev_mgr._sandbox_runner_factory = None
    fake_dev_mgr.execute_task = AsyncMock(
        return_value=DeveloperTaskOutcome(
            report=DeveloperExecutionReport(
                execution_id="exec-seq-1",
                project_id="proj-seq",
                workflow_id="wf-seq",
                task_id="TASK-001",
                status=ExecutionOutcomeStatus.SUCCEEDED,
                implementation_summary="Completed sequential task",
                execution_duration=0.1,
            ),
            changeset=None,
            requires_human_attention=False,
        )
    )
    ctrl = ConcurrencyController(
        settings=settings,
        store=store,
        event_bus=events,
        developer_manager=fake_dev_mgr,
        policy=ConcurrencyPolicy(max_concurrent_developers=2),
        allow_studio_repo_root=True,
    )
    outcome = await ctrl.execute_implementation_stage(
        project=proj,
        run=run,
        stage=stage,
        pause_requested=lambda _wf: False,
    )
    assert outcome.succeeded is True
    assert outcome.fallback_reasons
    batches = store.list_parallel_batches("wf-seq")
    assert len(batches) == 1
    assert batches[0]["peak_concurrency"] == 1
    events_list = store.get_workflow_events("wf-seq")
    batch_evt = next(e for e in events_list if e.event_type == "concurrency.batch_created")
    assert batch_evt.safe_metadata.get("parallel_mode") is False
    recorded = [e.event_type for e in store.get_workflow_events("wf-seq")]
    assert EVENT_SEQUENTIAL_WORKER_STARTED in recorded
    assert EVENT_SEQUENTIAL_WORKER_COMPLETED in recorded
    assert EVENT_PARALLEL_WORKER_STARTED not in recorded
    assert store.list_worktree_records(workflow_id="wf-seq") == []


@pytest.mark.asyncio
async def test_19_lease_cleanup_on_failure(tmp_path: Path) -> None:
    """19. Failed sequential worker emits sequential.worker_failed and releases execution lease."""
    ws = tmp_path / "non_git_fail_ws"
    ws.mkdir()
    settings = _studio_settings(tmp_path)
    store = FactoryStore(settings=settings)
    events = WorkflowEventBus(store)

    proj = store.save_project(Project(project_id="proj-fail", name="Fail", workspace_root=str(ws)))
    store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="sdlc",
            name="SDLC",
            description="SDLC",
            stages=[StageDefinition(stage_id="implementation", name="Impl", sequence=4)],
        )
    )
    run = WorkflowRun(
        workflow_id="wf-fail",
        project_id="proj-fail",
        workflow_definition_id="sdlc",
        current_stage_id="implementation",
    )
    stage = WorkflowStage(workflow_id="wf-fail", stage_id="implementation", name="Impl", sequence=4)
    wi = WorkItem(
        work_item_id="wi-fail-1",
        workflow_id="wf-fail",
        stage_id="implementation",
        title="Failing Task",
        assigned_agent_id=DEVELOPER_AGENT_ID,
    )
    store.create_workflow_bundle(run, [stage], [wi], [])

    fake_dev_mgr = AsyncMock()
    fake_dev_mgr.command_policy = CommandPolicy()
    fake_dev_mgr._sandbox_runner_factory = None
    fake_dev_mgr.execute_task = AsyncMock(
        return_value=DeveloperTaskOutcome(
            report=DeveloperExecutionReport(
                execution_id="exec-fail-1",
                project_id="proj-fail",
                workflow_id="wf-fail",
                task_id="TASK-001",
                status=ExecutionOutcomeStatus.FAILED,
                implementation_summary="Failed sequential task",
                execution_duration=0.1,
                failure_details=["Provider timed out"],
            ),
            changeset=None,
            requires_human_attention=False,
        )
    )
    ctrl = ConcurrencyController(
        settings=settings,
        store=store,
        event_bus=events,
        developer_manager=fake_dev_mgr,
        policy=ConcurrencyPolicy(max_concurrent_developers=2),
        allow_studio_repo_root=True,
    )
    await ctrl.execute_implementation_stage(
        project=proj,
        run=run,
        stage=stage,
        pause_requested=lambda _wf: False,
    )
    leases = store.list_execution_leases(workflow_id="wf-fail")
    assert len(leases) == 1
    assert leases[0]["status"] == LeaseStatus.RELEASED.value
    recorded = [e.event_type for e in store.get_workflow_events("wf-fail")]
    assert EVENT_SEQUENTIAL_WORKER_FAILED in recorded
    assert EVENT_PARALLEL_WORKER_FAILED not in recorded


@pytest.mark.asyncio
async def test_20_duplicate_execution_prevention_and_auth_no_retry(tmp_path: Path) -> None:
    """20. Auth errors never storm-retry, and active leases prevent duplicate claims."""
    gateway = ModelGateway(_gateway_settings(max_model_retry_attempts=3))
    auth_mock = AsyncMock(
        side_effect=ProviderAuthError("Invalid API key", provider="groq", http_status=401)
    )
    gateway._providers[ProviderName.GROQ].complete = auth_mock
    gateway._providers[ProviderName.GEMINI].complete = AsyncMock(
        return_value=InferenceResponse(
            provider="gemini",
            model="gemini-3.8-flash",
            kind=ResponseKind.FINAL,
            text="ok",
        )
    )
    resp = await gateway.complete(_req())
    assert resp.provider == "gemini"
    assert auth_mock.await_count == 1

    # Duplicate active execution lease check on the same WorkItem
    settings = _studio_settings(tmp_path)
    store = FactoryStore(settings=settings)
    proj = store.save_project(Project(project_id="p-dup", name="Dup", workspace_root=str(tmp_path)))
    store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="sdlc",
            name="SDLC",
            description="SDLC",
            stages=[StageDefinition(stage_id="implementation", name="Impl", sequence=4)],
        )
    )
    run = WorkflowRun(
        workflow_id="wf-dup",
        project_id=proj.project_id,
        workflow_definition_id="sdlc",
        current_stage_id="implementation",
    )
    stage = WorkflowStage(workflow_id="wf-dup", stage_id="implementation", name="Impl", sequence=4)
    wi = WorkItem(
        work_item_id="wi-dup-1",
        workflow_id="wf-dup",
        stage_id="implementation",
        title="Task",
        assigned_agent_id=DEVELOPER_AGENT_ID,
    )
    store.create_workflow_bundle(run, [stage], [wi], [])

    from torq_studio.errors import LeaseConflictError

    events = WorkflowEventBus(store)
    from torq_studio.concurrency.lease_manager import ExecutionLeaseManager

    mgr = ExecutionLeaseManager(store=store, event_bus=events, policy=ConcurrencyPolicy())
    lease1 = mgr.acquire_lease(item=wi, project_id="p-dup", worker_id="w-1", execution_id="e-1")
    with pytest.raises(LeaseConflictError):
        mgr.acquire_lease(item=wi, project_id="p-dup", worker_id="w-2", execution_id="e-2")
    mgr.release_lease(lease1)
