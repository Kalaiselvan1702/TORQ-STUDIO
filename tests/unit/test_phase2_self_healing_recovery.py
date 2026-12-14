"""Phase 2 Unit Tests: Failure Taxonomy, Self-Healing Recovery Engine, ModelGateway & 8-Agent Repair."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from torq_code.config import ProviderName, Settings
from torq_code.errors import (
    CloudConsentError,
    ProviderAuthError,
    ProviderQuotaError,
    ProviderTransientError,
    SandboxNotAvailableError,
)
from torq_code.gateway import (
    ConversationMessage,
    InferenceRequest,
    InferenceResponse,
    MessageRole,
    ProviderHealth,
    ResponseKind,
)
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.providers import BaseProvider
from torq_studio.agents.contracts import ArchitectureSpecification, RequirementsSpecification
from torq_studio.agents.registration import register_all_specialists
from torq_studio.concurrency.contracts import ConcurrencyPolicy
from torq_studio.concurrency.lease_manager import ExecutionLeaseManager
from torq_studio.config import StudioSettings
from torq_studio.errors import ArtifactValidationError, ConcurrencyError, LeaseConflictError
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import (
    ApprovalRequest,
    ApprovalStatus,
    ApprovalType,
    Project,
    ProjectStatus,
    StageDefinition,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
    WorkflowStatus,
    WorkItem,
    WorkItemStatus,
    utc_now,
)
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore
from torq_studio.recovery import (
    FailureDomain,
    FailureErrorCode,
    RecoveryActionType,
    RecoveryBudgetConfig,
    SelfHealingRecoveryEngine,
    classify_failure,
)
from torq_studio.runtime.contracts import AgentInvocation, AgentStatus
from torq_studio.runtime.validator import StructuredOutputValidator


class _MockProvider(BaseProvider):
    """Deterministic scripted provider adapter for gateway failover & cancellation tests."""

    def __init__(
        self,
        name_val: str,
        model_val: str,
        *,
        configured: bool = True,
        is_paid: bool = False,
        handler: Any = None,
    ) -> None:
        self._name = name_val
        self._model = model_val
        self._configured = configured
        self.is_paid = is_paid
        self._handler = handler
        self.calls: list[InferenceRequest] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def model_id(self) -> str:
        return self._model

    def is_configured(self) -> bool:
        return self._configured

    def is_configured_for_model(self, model_id: str) -> bool:
        return self._configured

    async def health_check(self) -> ProviderHealth:
        return ProviderHealth.HEALTHY if self._configured else ProviderHealth.UNCONFIGURED

    async def complete(self, request: InferenceRequest) -> InferenceResponse:
        self.calls.append(request)
        if self._handler is not None:
            res = self._handler(request, len(self.calls))
            if asyncio.iscoroutine(res):
                return await res
            return res
        return InferenceResponse(
            provider=self._name,
            model=request.model or self._model,
            kind=ResponseKind.FINAL,
            text='{"ok": true}',
        )


def _setup_store_and_workflow(tmp_path: Path) -> tuple[FactoryStore, WorkflowEventBus, Project, WorkflowRun]:
    settings = StudioSettings(data_dir=tmp_path / "studio_data", studio_db_path=tmp_path / "studio.db")
    store = FactoryStore(db_path=tmp_path / "studio.db", settings=settings)
    bus = WorkflowEventBus(store)
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    proj = Project(project_id="proj-p2", name="Phase2 Proj", workspace_root=str(ws))
    store.save_project(proj)
    defn = WorkflowDefinition(
        workflow_definition_id="def-p2",
        name="Phase2 Def",
        stages=[StageDefinition(stage_id="req", name="Requirements", sequence=1, agent_id="requirements_analyst")],
    )
    store.save_workflow_definition(defn)
    run = WorkflowRun(workflow_id="wf-p2", project_id="proj-p2", workflow_definition_id="def-p2", status=WorkflowStatus.RUNNING)
    stage = WorkflowStage(workflow_id="wf-p2", stage_id="req", name="Requirements", sequence=1)
    wi = WorkItem(work_item_id="wi-p2", workflow_id="wf-p2", stage_id="req", title="Analyze", assigned_agent_id="requirements_analyst", status=WorkItemStatus.READY)
    store.create_workflow_bundle(run, [stage], [wi])
    return store, bus, proj, run


def test_taxonomy_covers_all_domains_and_scrubs_secrets() -> None:
    cases = [
        (ProviderTransientError("request timed out", provider="groq", http_status=408), FailureErrorCode.PROVIDER_TIMEOUT, FailureDomain.PROVIDER, True),
        (ProviderQuotaError("HTTP 429 rate limit exceeded", provider="groq", http_status=429), FailureErrorCode.PROVIDER_RATE_LIMIT, FailureDomain.PROVIDER, True),
        (ProviderAuthError("invalid api key", provider="gemini", http_status=401), FailureErrorCode.PROVIDER_AUTH_ERROR, FailureDomain.PROVIDER, False),
        (CloudConsentError("Cloud inference not enabled (ALLOW_CLOUD_INFERENCE=false)"), FailureErrorCode.PROVIDER_CONSENT_BLOCKED, FailureDomain.PROVIDER, False),
        (SandboxNotAvailableError("Docker daemon unreachable"), FailureErrorCode.INFRA_DOCKER_UNAVAILABLE, FailureDomain.INFRASTRUCTURE, False),
        (ArtifactValidationError("checksum mismatch"), FailureErrorCode.WORKFLOW_INCORRECT_ARTIFACT_VERSION, FailureDomain.WORKFLOW, False),
        (ConcurrencyError("worktree merge conflict"), FailureErrorCode.INFRA_WORKTREE_CONFLICT, FailureDomain.INFRASTRUCTURE, False),
    ]
    for exc, expected_code, expected_domain, expected_retryable in cases:
        rec = classify_failure(error=exc, workflow_id="wf-1", execution_id="ex-1")
        assert rec.error_code == expected_code
        assert rec.category == expected_domain
        assert rec.retryable is expected_retryable

    secret_msg = (
        'Traceback (most recent call last):\n'
        'File "E:/Aivar/secret.py", line 42, in run\n'
        'api_key=gsk_supersecret1234567890 Bearer eyJhbGciOi.topsecret.jwt'
    )
    scrubbed = classify_failure(message=secret_msg, http_status=502, workflow_id="wf-1")
    assert scrubbed.error_code == FailureErrorCode.PROVIDER_SERVER_ERROR
    assert "gsk_supersecret1234567890" not in scrubbed.summary
    assert "topsecret.jwt" not in scrubbed.summary
    assert "Traceback" not in scrubbed.summary


@pytest.mark.asyncio
async def test_gateway_failover_consent_paid_gate_and_cancel() -> None:
    settings = Settings(
        groq_api_key="test-groq-key",
        gemini_api_key="test-gemini-key",
        allow_cloud_inference=True,
        allow_cloud_code_context=True,
        allow_paid_providers=False,
        max_model_retry_attempts=1,
    )
    gateway = ModelGateway(settings)

    def groq_timeout(req: InferenceRequest, n: int) -> InferenceResponse:
        raise ProviderTransientError("timeout", provider="groq", http_status=408)

    def gemini_ok(req: InferenceRequest, n: int) -> InferenceResponse:
        return InferenceResponse(provider="gemini", model="gemini-3.8-flash", kind=ResponseKind.FINAL, text='{"ok": true}')

    gateway._providers[ProviderName.GROQ] = _MockProvider("groq", "openai/gpt-oss-120b", handler=groq_timeout)  # type: ignore[assignment]
    gateway._providers[ProviderName.GEMINI] = _MockProvider("gemini", "gemini-3.8-flash", handler=gemini_ok)  # type: ignore[assignment]
    gateway._providers[ProviderName.OLLAMA] = _MockProvider("ollama", "qwen2.5-coder:7b")  # type: ignore[assignment]

    resp = await gateway.complete(InferenceRequest(messages=[ConversationMessage(role=MessageRole.USER, content="hi")]))
    assert resp.provider == "gemini"
    assert resp.requested_provider == "groq"
    assert resp.fallback_used is True

    # Paid provider guard: blocks billable cloud calls when allow_paid_providers=False
    gateway._providers[ProviderName.GROQ] = _MockProvider("groq", "paid-model", is_paid=True)  # type: ignore[assignment]
    with pytest.raises(CloudConsentError, match="ALLOW_PAID_PROVIDERS=false"):
        await gateway.complete(
            InferenceRequest(
                messages=[ConversationMessage(role=MessageRole.USER, content="hi")],
                provider="groq",
                strict_provider=True,
                requires_paid_provider=True,
            )
        )

    # Disabled cloud inference blocks cloud completely
    with pytest.raises(CloudConsentError, match="Cloud inference not enabled"):
        await gateway.complete(
            InferenceRequest(
                messages=[ConversationMessage(role=MessageRole.USER, content="hi")],
                provider="gemini",
                strict_provider=True,
                allow_cloud_inference=False,
            )
        )

    # Cancellation during retry/backoff aborts promptly
    cancel_evt = asyncio.Event()

    def groq_429_then_cancel(req: InferenceRequest, n: int) -> InferenceResponse:
        cancel_evt.set()
        raise ProviderQuotaError("429 limit", provider="groq", http_status=429, retry_after_seconds=30.0)

    gateway._providers[ProviderName.GROQ] = _MockProvider("groq", "openai/gpt-oss-120b", handler=groq_429_then_cancel)  # type: ignore[assignment]
    with pytest.raises(asyncio.CancelledError):
        await gateway.complete(
            InferenceRequest(
                messages=[ConversationMessage(role=MessageRole.USER, content="hi")],
                provider="groq",
                strict_provider=True,
                cancel_event=cancel_evt,
            )
        )


@pytest.mark.asyncio
async def test_schema_validation_regressions_and_all_8_specialists(tmp_path: Path) -> None:
    validator = StructuredOutputValidator()

    # Exact regressions requested in Section 6
    arch_res = validator.validate(
        '{"architecture_overview": {}}',
        output_schema=ArchitectureSpecification.model_json_schema(),
        pydantic_model=ArchitectureSpecification,
    )
    assert not arch_res.valid
    assert any("architecture_overview.summary: Field required." in err for err in arch_res.errors)

    req_res = validator.validate(
        '{"executive_summary": {}}',
        output_schema=RequirementsSpecification.model_json_schema(),
        pydantic_model=RequirementsSpecification,
    )
    assert not req_res.valid
    assert any("executive_summary.project_overview: Field required." in err for err in req_res.errors)

    # All 8 specialist agents reject malformed JSON + repair exhaustion gracefully without schema relaxation
    studio_settings = StudioSettings(
        data_dir=tmp_path / "data",
        studio_db_path=tmp_path / "studio_8.db",
        allow_cloud_inference=False,
        allow_paid_providers=False,
    )
    gateway = ModelGateway(studio_settings)

    def always_bad_json(req: InferenceRequest, n: int) -> InferenceResponse:
        return InferenceResponse(provider="ollama", model="qwen2.5-coder:7b", kind=ResponseKind.FINAL, text="{not valid json")

    gateway._providers[ProviderName.OLLAMA] = _MockProvider("ollama", "qwen2.5-coder:7b", handler=always_bad_json)  # type: ignore[assignment]
    registry = register_all_specialists(settings=studio_settings, gateway=gateway)
    defs = registry.list_definitions()
    assert len(defs) == 8

    ws = tmp_path / "agent_ws"
    ws.mkdir(parents=True, exist_ok=True)
    for idx, defn in enumerate(defs):
        agent = registry.get_agent(defn.agent_id)
        inv = AgentInvocation(
            workflow_id=f"wf-8-{idx}",
            stage_id="test",
            work_item_id=f"wi-{idx}",
            agent_id=defn.agent_id,
            workspace_root=str(ws),
            task_title="Test validation failure",
            task_description="Trigger malformed JSON repair exhaustion.",
            input_payload={},
            requested_provider="ollama",
            requested_model="qwen2.5-coder:7b",
        )
        res = await agent.execute(inv)
        assert res.status == AgentStatus.VALIDATION_FAILED
        # Also verify every specialist's output contract enforces structured schema validation cleanly
        schema_dict = (
            defn.output_schema.model_json_schema()
            if hasattr(defn.output_schema, "model_json_schema")
            else defn.output_schema
        )
        out_res = validator.validate(
            "{not valid json",
            output_schema=schema_dict,
            pydantic_model=defn.output_schema if isinstance(defn.output_schema, type) else None,
        )
        assert not out_res.valid
        assert out_res.repair_feedback is not None


@pytest.mark.asyncio
async def test_recovery_engine_pipeline_gates_and_events(tmp_path: Path) -> None:
    store, bus, proj, run = _setup_store_and_workflow(tmp_path)
    engine = SelfHealingRecoveryEngine(store, bus, budgets=RecoveryBudgetConfig(max_retries=2, base_backoff_seconds=0.01))

    # 1. Transient failure -> Eligible -> Execute -> Verify -> Persist
    rec_transient = engine.detect_and_classify(
        error=ProviderTransientError("503 backend busy", provider="groq", http_status=503),
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="req",
        execution_id="ex-transient",
        agent_id="requirements_analyst",
        model="openai/gpt-oss-120b",
    )
    attempts_seen = 0

    async def _recover(plan: Any) -> dict[str, Any]:
        nonlocal attempts_seen
        attempts_seen += 1
        return {
            "verified": attempts_seen >= 2,
            "requested_provider": "groq",
            "actual_provider": "gemini",
            "requested_model": "openai/gpt-oss-120b",
            "actual_model": "gemini-3.8-flash",
        }

    res = await engine.execute_and_verify(rec_transient, recovery_fn=_recover)
    assert res.status == "succeeded"
    assert res.verified is True
    assert res.attempts_executed == 2
    assert res.actual_provider == "gemini"

    events = [e.event_type for e in store.list_recent_events(workflow_id=run.workflow_id, limit=50)]
    for expected_evt in ("failure.detected", "failure.classified", "recovery.eligible", "recovery.started", "recovery.attempted", "recovery.succeeded"):
        assert expected_evt in events

    # 2. Non-retryable failure -> Blocked at safety gate (no auto retry)
    rec_auth = engine.detect_and_classify(
        error=ProviderAuthError("bad key sk-secret999", provider="groq", http_status=401),
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="req",
    )
    blocked = await engine.execute_and_verify(rec_auth, recovery_fn=_recover)
    assert blocked.status == "blocked"
    assert blocked.requires_human_intervention is True
    assert "recovery.blocked" in [e.event_type for e in store.list_recent_events(workflow_id=run.workflow_id, limit=50)]

    # 3. Rejected approval blocks even transient error recovery
    apr = ApprovalRequest(
        approval_id="apr-rej",
        workflow_id=run.workflow_id,
        project_id=proj.project_id,
        stage_id="req",
        approval_type=ApprovalType.STAGE_GATE,
        status=ApprovalStatus.REJECTED,
    )
    store.create_approval(apr)
    blocked_apr = await engine.execute_and_verify(rec_transient, recovery_fn=_recover)
    assert blocked_apr.status == "blocked"
    assert blocked_apr.eligibility.checks["approval_valid"] is False

    # 4. Persisted DB telemetry contains scrubbed failures and recoveries
    assert len(store.list_failure_records(workflow_id=run.workflow_id)) == 2
    assert len(store.list_recovery_attempts(workflow_id=run.workflow_id)) >= 2


def test_lease_delayed_heartbeat_protection_and_db_rollback(tmp_path: Path) -> None:
    store, bus, proj, run = _setup_store_and_workflow(tmp_path)
    wi = store.get_work_items(run.workflow_id)[0]
    mgr = ExecutionLeaseManager(
        store,
        bus,
        ConcurrencyPolicy(lease_ttl_seconds=2.0, heartbeat_interval_seconds=0.5),
    )
    lease = mgr.acquire_lease(item=wi, project_id=proj.project_id, worker_id="live-w", execution_id="ex-1")

    # Force expires_at slightly in past (delayed heartbeat)
    with store.transaction() as conn:
        slightly_past = (utc_now() - timedelta(seconds=1.0)).isoformat()
        conn.execute("UPDATE execution_leases SET expires_at = ? WHERE lease_id = ?", (slightly_past, lease.lease_id))

    # Delayed heartbeat of live worker within grace window or active check MUST NOT expire lease
    assert mgr.expire_stale_leases(grace_seconds=5.0) == []
    assert mgr.expire_stale_leases(live_worker_check=lambda wid: wid == "live-w") == []

    # Confirmed dead worker beyond grace expires cleanly and old fencing token is rejected
    expired = mgr.expire_stale_leases(grace_seconds=0.0, live_worker_check=lambda wid: False)
    assert len(expired) == 1
    with pytest.raises(LeaseConflictError):
        mgr.require_valid_fencing(lease)

    # DB rollback leaves zero partial state
    with pytest.raises(RuntimeError):
        with store.transaction() as conn:
            conn.execute(
                "INSERT INTO failure_records (failure_id, error_code, category, severity, occurred_at, summary, safe_diagnostics_json, recommended_action, correlation_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("fail-rollback", "AGENT_EXCEPTION", "agent", "error", utc_now().isoformat(), "tmp", "{}", "none", "corr-rb"),
            )
            raise RuntimeError("simulated DB rollback")
    assert store.get_failure_record("fail-rollback") is None

    # Artifact checksum mismatch detection
    art_store = ArtifactStore(store)
    env = art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="req",
        artifact_type="requirements_specification",
        producer_agent_id="requirements_analyst",
        content='{"ok": true}',
    )
    with store.transaction() as conn:
        conn.execute("UPDATE artifact_versions SET content = '{\"tampered\": true}' WHERE artifact_id = ?", (env.artifact_id,))
    with pytest.raises(ArtifactValidationError):
        art_store.get_artifact(env.artifact_id, verify_integrity=True)
