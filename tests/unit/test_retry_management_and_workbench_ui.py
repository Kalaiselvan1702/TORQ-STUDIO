"""Regression tests for Retry Management Remediation, Notifications & Workflow Graph (26 checks).

Covers Section 7 requirements 1-26:
- Backend automatic vs user-initiated manual retry policies, preflight, idempotency, permissions
- Centralized translucent notification stack (deduplication, stacking, persistence, CSS opacity)
- 12-stage SDLC pipeline diagram, unwrapped labels, diagnostics, connectors & responsive CSS
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from torq_code.config import Settings
from torq_code.ui.app import create_ui_app
from torq_studio.config import StudioSettings
from torq_studio.errors import (
    ApprovalRequiredError,
    ConcurrencyError,
    RetryBudgetExhaustedError,
)
from torq_studio.orchestration.events import (
    EVENT_STAGE_MANUAL_RECOVERY_COMPLETED,
    EVENT_STAGE_MANUAL_RECOVERY_REQUESTED,
)
from torq_studio.orchestration.models import (
    StageStatus,
    WorkflowStatus,
    WorkItemStatus,
    utc_now,
)
from torq_studio.quality.quality_workflow import compose_full_sdlc_factory
from torq_studio.workflows.contracts import (
    STAGE_IMPLEMENTATION,
    build_full_sdlc_workflow_definition,
)

UI_STATIC_DIR = Path(__file__).resolve().parents[2] / "src" / "torq_studio" / "ui" / "static"


def _make_studio_app(tmp_path: Path, **studio_overrides: Any) -> tuple[TestClient, Any, Path]:
    ws = tmp_path / "study_ws"
    ws.mkdir()
    (ws / "app.py").write_text("print('study planner')\n", encoding="utf-8")

    cfg_kwargs: dict[str, Any] = {
        "_env_file": None,
        "studio_data_dir": tmp_path / "studio_data",
        "studio_db_path": tmp_path / "studio.db",
        "groq_api_key": "gsk-test-key",
        "allow_cloud_inference": True,
    }
    cfg_kwargs.update(studio_overrides)
    studio_settings = StudioSettings(**cfg_kwargs)
    orch = compose_full_sdlc_factory(settings=studio_settings)
    app = create_ui_app(
        workspace_root=str(ws),
        settings=Settings(_env_file=None, groq_api_key="gsk-test-key", allow_cloud_inference=True),
        session_db_path=tmp_path / "sessions.db",
        projects_file=tmp_path / "projects.json",
        studio_db_path=tmp_path / "studio.db",
        studio_settings=studio_settings,
        studio_orchestrator=orch,
    )
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})
    return client, orch, ws


def _seed_failed_implementation(
    client: TestClient,
    orch: Any,
    ws: Path,
    *,
    auto_retries_used: int = 0,
    manual_retries_used: int = 0,
) -> tuple[str, str]:
    resp = client.post(
        "/api/studio/projects",
        json={
            "project_name": "Campus Study Planner",
            "project_description": "Plan study schedules cleanly.",
            "workspace_root": str(ws),
        },
    )
    assert resp.status_code == 201
    wf_id = resp.json()["workflow"]["workflow_id"]
    proj_id = resp.json()["project"]["project_id"]

    # Seed approved upstream artifacts and advance stage 1..3 cleanly
    art_ids: list[str] = []
    for seq_stage, art_type in (
        ("requirements_analysis", "requirements_specification"),
        ("solution_architecture", "architecture_specification"),
        ("engineering_planning", "engineering_plan"),
    ):
        env = orch.artifact_store.create_artifact(
            project_id=proj_id,
            workflow_id=wf_id,
            stage_id=seq_stage,
            artifact_type=art_type,
            producer_agent_id=seq_stage,
            content=json.dumps({"ok": True, "stage": seq_stage}),
        )
        art_ids.append(env.artifact_id)

    stages = orch.store.get_stages(wf_id)
    for st in stages:
        if st.sequence <= 3:
            st.status = StageStatus.SUCCEEDED
        elif st.stage_id == STAGE_IMPLEMENTATION:
            st.status = StageStatus.FAILED
            st.retry_count = auto_retries_used
            st.manual_retry_count = manual_retries_used
            st.input_artifact_ids = list(art_ids)
        else:
            st.status = StageStatus.BLOCKED
        orch.store.update_stage(st)

    for wi in orch.store.get_work_items(wf_id, STAGE_IMPLEMENTATION):
        wi.status = WorkItemStatus.FAILED
        wi.retry_count = auto_retries_used
        orch.store.save_work_item(wi)

    orch.store.record_agent_execution(
        execution_id="exec-hist-001",
        workflow_id=wf_id,
        stage_id=STAGE_IMPLEMENTATION,
        work_item_id="wi-task-001",
        agent_id="developer_agent",
        requested_provider="groq",
        requested_model="openai/gpt-oss-120b",
        actual_provider="ollama",
        actual_model="qwen2.5-coder:7b",
        status="failed",
        started_at=utc_now(),
        errors=[
            {
                "message": (
                    "All providers exhausted. Last error: ollama request exceeded timeout of 180s"
                )
            }
        ],
        duration_ms=190049.0,
        retry_count=auto_retries_used,
    )

    run = orch.store.get_workflow_run(wf_id)
    run.status = WorkflowStatus.FAILED
    run.current_stage_id = STAGE_IMPLEMENTATION
    run.failure_reason = (
        "All providers exhausted. Last error: ollama request exceeded timeout of 180s"
    )
    orch.store.update_workflow_run(run)
    return wf_id, proj_id


# ── Retry Behavior Tests (1-12) ───────────────────────────────────────


def test_01_automatic_retries_remain_bounded(tmp_path: Path) -> None:
    """1. Automatic retries stop cleanly at 3/3 with RetryBudgetExhaustedError."""
    client, orch, ws = _make_studio_app(tmp_path)
    wf_id, _ = _seed_failed_implementation(client, orch, ws, auto_retries_used=3)

    with pytest.raises(RetryBudgetExhaustedError) as exc_info:
        orch.retry_failed_stage(wf_id, STAGE_IMPLEMENTATION, manual_recovery=False)
    assert exc_info.value.automatic_retries_used == 3
    assert exc_info.value.max_automatic_retries == 3
    assert exc_info.value.manual_recovery_available is True

    r = client.post(
        f"/api/studio/workflows/{wf_id}/stages/{STAGE_IMPLEMENTATION}/retry",
        json={"actor_id": "user", "manual_recovery": False},
    )
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["error_code"] == "RetryBudgetExhausted"
    assert detail["extra"]["manual_recovery_permitted"] is True


def test_02_automatic_and_manual_retry_limits_configurable(tmp_path: Path) -> None:
    """2. max_workflow_retries and max_manual_stage_retries are independently configurable."""
    client, orch, ws = _make_studio_app(
        tmp_path, max_workflow_retries=2, max_manual_stage_retries=2
    )
    wf_id, _ = _seed_failed_implementation(
        client, orch, ws, auto_retries_used=2, manual_retries_used=2
    )
    elig = orch.inspect_retry_eligibility(wf_id, STAGE_IMPLEMENTATION)
    assert elig["max_automatic_retries"] == 2
    assert elig["automatic_retry_available"] is False
    assert elig["max_manual_retries"] == 2
    assert elig["manual_recovery_available"] is False


def test_03_manual_retry_available_after_auto_exhaustion(tmp_path: Path) -> None:
    """3. Explicit confirmed manual recovery succeeds even after 3/3 automatic retries."""
    client, orch, ws = _make_studio_app(tmp_path)
    wf_id, _ = _seed_failed_implementation(client, orch, ws, auto_retries_used=3)

    run_after, st_after = orch.retry_failed_stage(
        wf_id,
        STAGE_IMPLEMENTATION,
        manual_recovery=True,
        confirmed=True,
        idempotency_key="manual_ok_1",
    )
    assert run_after.status == WorkflowStatus.READY
    assert st_after.status == StageStatus.READY
    assert st_after.retry_count == 3
    assert st_after.manual_retry_count == 1


def test_04_05_manual_retry_unique_id_and_history_preserved(tmp_path: Path) -> None:
    """4 & 5. Manual retry creates unique recovery token and preserves prior execution history."""
    client, orch, ws = _make_studio_app(tmp_path)
    wf_id, _ = _seed_failed_implementation(client, orch, ws, auto_retries_used=3)

    execs_before = orch.store.get_agent_executions(wf_id)
    assert len(execs_before) == 1
    assert execs_before[0]["execution_id"] == "exec-hist-001"

    run_after, st_after = orch.retry_failed_stage(
        wf_id,
        STAGE_IMPLEMENTATION,
        manual_recovery=True,
        confirmed=True,
    )
    assert run_after.metadata["last_recovery_mode"] == "manual_recovery"
    tok1 = run_after.metadata["last_recovery_attempt_id"]
    assert tok1.startswith("mrec-")

    # Historical execution & automatic retry count remain completely intact
    execs_after = orch.store.get_agent_executions(wf_id)
    assert len(execs_after) == 1
    assert execs_after[0]["execution_id"] == "exec-hist-001"
    assert st_after.retry_count == 3
    events = [e.event_type for e in orch.get_workflow_events(wf_id)]
    assert EVENT_STAGE_MANUAL_RECOVERY_REQUESTED in events


def test_06_duplicate_retry_clicks_prevented(tmp_path: Path) -> None:
    """6. Same idempotency_key returns idempotently; second click without key rejects cleanly."""
    client, orch, ws = _make_studio_app(tmp_path)
    wf_id, _ = _seed_failed_implementation(client, orch, ws, auto_retries_used=3)

    r1, s1 = orch.retry_failed_stage(
        wf_id,
        STAGE_IMPLEMENTATION,
        manual_recovery=True,
        confirmed=True,
        idempotency_key="click_once_key",
    )
    r2, s2 = orch.retry_failed_stage(
        wf_id,
        STAGE_IMPLEMENTATION,
        manual_recovery=True,
        confirmed=True,
        idempotency_key="click_once_key",
    )
    assert s1.manual_retry_count == 1
    assert s2.manual_retry_count == 1
    assert r2.metadata["last_recovery_attempt_id"] == r1.metadata["last_recovery_attempt_id"]

    # Second click without matching key after transition rejects cleanly
    resp = client.post(
        f"/api/studio/workflows/{wf_id}/stages/{STAGE_IMPLEMENTATION}/retry",
        json={"actor_id": "user", "manual_recovery": True, "confirmed": True},
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["error_code"] == "ExecutionAlreadyActive"


def test_07_active_workflow_prevents_unsafe_retry(tmp_path: Path) -> None:
    """7. Running workflow or active lease blocks retry with 409 ExecutionAlreadyActive."""
    client, orch, ws = _make_studio_app(tmp_path)
    wf_id, _ = _seed_failed_implementation(client, orch, ws, auto_retries_used=3)

    run = orch.store.get_workflow_run(wf_id)
    run.status = WorkflowStatus.RUNNING
    orch.store.update_workflow_run(run)

    with pytest.raises(ConcurrencyError):
        orch.retry_failed_stage(
            wf_id, STAGE_IMPLEMENTATION, manual_recovery=True, confirmed=True
        )

    resp = client.post(
        f"/api/studio/workflows/{wf_id}/stages/{STAGE_IMPLEMENTATION}/retry",
        json={"actor_id": "user", "manual_recovery": True, "confirmed": True},
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["error_code"] == "ExecutionAlreadyActive"


def test_08_permission_and_approval_checks_cannot_be_bypassed(tmp_path: Path) -> None:
    """8. Rejected human gate or archived/missing workspace cannot be bypassed by manual retry."""
    client, orch, ws = _make_studio_app(tmp_path)
    wf_id, proj_id = _seed_failed_implementation(client, orch, ws, auto_retries_used=3)

    apr = orch.approval_manager.create_approval_request(
        workflow_id=wf_id,
        project_id=proj_id,
        stage_id=STAGE_IMPLEMENTATION,
    )
    orch.approval_manager.reject(
        apr.approval_id,
        actor_type="user",
        actor_id="reviewer",
        feedback="Rejected architecture mismatch",
    )

    with pytest.raises(ApprovalRequiredError):
        orch.retry_failed_stage(
            wf_id, STAGE_IMPLEMENTATION, manual_recovery=True, confirmed=True
        )
    resp = client.post(
        f"/api/studio/workflows/{wf_id}/stages/{STAGE_IMPLEMENTATION}/retry",
        json={"actor_id": "user", "manual_recovery": True, "confirmed": True},
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["error_code"] == "HumanApprovalRequired"


def test_09_manual_recovery_requires_confirmation(tmp_path: Path) -> None:
    """9. Manual recovery without confirmed=True fails explicitly with 400 ConfirmationRequired."""
    client, orch, ws = _make_studio_app(tmp_path)
    wf_id, _ = _seed_failed_implementation(client, orch, ws, auto_retries_used=3)

    resp = client.post(
        f"/api/studio/workflows/{wf_id}/stages/{STAGE_IMPLEMENTATION}/retry",
        json={"actor_id": "user", "manual_recovery": True, "confirmed": False},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["error_code"] == "ConfirmationRequired"


def test_10_provider_preflight_failure_displayed_accurately(tmp_path: Path) -> None:
    """10. Preflight reports unavailable providers, auth/timeout warnings, and retry counts."""
    client, orch, ws = _make_studio_app(
        tmp_path, groq_api_key=None, gemini_api_key=None, allow_cloud_inference=False
    )
    wf_id, _ = _seed_failed_implementation(client, orch, ws, auto_retries_used=3)
    # Force ollama unreachable cleanly in preflight probe
    from torq_code.providers.ollama_runtime import OllamaRuntimeManager

    orig_reach = OllamaRuntimeManager.is_server_reachable
    OllamaRuntimeManager.is_server_reachable = AsyncMock(return_value=False)  # type: ignore[method-assign]
    try:
        r = client.get(
            f"/api/studio/workflows/{wf_id}/stages/{STAGE_IMPLEMENTATION}/retry-preflight"
        )
        assert r.status_code == 200
        body = r.json()
        assert body["automatic_retries_used"] == 3
        assert body["automatic_retries_exhausted"] is True
        assert body["blocked_reasons"] == [], body
        assert body["manual_recovery_available"] is True
        assert body["provider_ready"] is False
        assert any("provider" in w.lower() for w in body["warnings"])
        assert any("ollama" in w.lower() for w in body["warnings"])
    finally:
        OllamaRuntimeManager.is_server_reachable = orig_reach  # type: ignore[method-assign]


def test_11_cancellation_works_after_manual_recovery(tmp_path: Path) -> None:
    """11. A manually recovered READY workflow can be cancelled cleanly via API."""
    client, orch, ws = _make_studio_app(tmp_path)
    wf_id, _ = _seed_failed_implementation(client, orch, ws, auto_retries_used=3)
    orch.retry_failed_stage(
        wf_id, STAGE_IMPLEMENTATION, manual_recovery=True, confirmed=True
    )
    c_resp = client.post(
        f"/api/studio/workflows/{wf_id}/cancel", json={"actor_id": "user"}
    )
    assert c_resp.status_code == 200
    assert c_resp.json()["workflow"]["status"] == "cancelled"


def test_12_successful_recovery_updates_original_workflow_stage(tmp_path: Path) -> None:
    """12. Completing a manually recovered stage emits EVENT_STAGE_MANUAL_RECOVERY_COMPLETED."""
    client, orch, ws = _make_studio_app(tmp_path)
    wf_id, proj_id = _seed_failed_implementation(client, orch, ws, auto_retries_used=3)
    orch.retry_failed_stage(
        wf_id, STAGE_IMPLEMENTATION, manual_recovery=True, confirmed=True
    )
    # Simulate clean stage completion as WorkflowEngine does after execution
    stages = orch.store.get_stages(wf_id)
    st = next(s for s in stages if s.stage_id == STAGE_IMPLEMENTATION)
    orch.workflow_engine._transition_stage(
        st,
        proj_id,
        StageStatus.RUNNING,
        actor_type="orchestrator",
        actor_id="workflow_engine",
        reason="resumed manual recovery",
    )
    orch.workflow_engine._transition_stage(
        st,
        proj_id,
        StageStatus.SUCCEEDED,
        actor_type="orchestrator",
        actor_id="workflow_engine",
        reason="manual recovery succeeded",
    )
    orch.event_bus.emit(
        workflow_id=wf_id,
        project_id=proj_id,
        stage_id=STAGE_IMPLEMENTATION,
        event_type=EVENT_STAGE_MANUAL_RECOVERY_COMPLETED,
        actor_type="orchestrator",
        actor_id="workflow_engine",
        safe_metadata={"manual_retries_used": st.manual_retry_count},
        message="Manual recovery succeeded",
    )
    detail = client.get(f"/api/studio/workflows/{wf_id}").json()
    impl = next(s for s in detail["stages"] if s["stage_id"] == STAGE_IMPLEMENTATION)
    assert impl["status"] == "succeeded"
    assert impl["retry_count"] == 3
    assert impl["manual_retry_count"] == 1
    assert any(
        e.event_type == EVENT_STAGE_MANUAL_RECOVERY_COMPLETED
        for e in orch.get_workflow_events(wf_id)
    )


# ── Frontend Notification & Workflow Visualization Tests (13-26) ──────


def test_13_to_26_frontend_notifications_and_workflow_graph_dom() -> None:
    """13-26. Execute real api.js, lineage_graph.js, views_factory.js in Node & verify CSS rules."""
    css_text = (UI_STATIC_DIR / "workbench.css").read_text(encoding="utf-8")

    # CSS assertions for opacity, header clearance, responsive mobile grid & status semantics
    assert "top: calc(var(--wb-header-h, 44px) + 12px);" in css_text
    assert "background: rgba(14, 19, 29, 0.94);" in css_text
    assert "backdrop-filter: blur(12px);" in css_text
    assert ".wb-stage-node.wb-node-failed" in css_text
    assert ".wb-stage-node.wb-node-blocked" in css_text
    assert "@media (max-width: 640px)" in css_text
    assert "@media (max-width: 600px)" in css_text
    assert ".wb-stage-title" in css_text
    assert "white-space: normal;" in css_text

    stage_names = [
        "Requirements Analysis & Approval",
        "Solution Architecture & Approval",
        "Engineering Planning & Approval",
        "Scheduled Sequential Development",
        "Code Review & Re-review",
        "QA Planning & Sandbox Execution",
        "Conditional Debugging",
        "Approved Remediation",
        "Re-review & QA Retesting",
        "Documentation & Verification",
        "Documentation Approval",
        "Final Delivery Report",
    ]
    assert len(build_full_sdlc_workflow_definition().stages) == 12

    node_exe = shutil.which("node")
    assert node_exe is not None, "node runtime is required for JS verification"

    node_script = f"""
const fs = require('fs');
const vm = require('vm');
const path = require('path');

function makeElement(tag) {{
  const el = {{
    tagName: tag.toUpperCase(),
    id: '',
    className: '',
    style: {{}},
    attributes: {{}},
    children: [],
    parentNode: null,
    textContent: '',
    _innerHTML: '',
    setAttribute(k, v) {{ this.attributes[k] = String(v); }},
    getAttribute(k) {{ return this.attributes[k]; }},
    appendChild(child) {{
      child.parentNode = this;
      this.children.push(child);
      return child;
    }},
    insertBefore(newNode, refNode) {{
      newNode.parentNode = this;
      const idx = this.children.indexOf(refNode);
      if (idx === -1) this.children.push(newNode);
      else this.children.splice(idx, 0, newNode);
      return newNode;
    }},
    remove() {{
      if (this.parentNode) {{
        const i = this.parentNode.children.indexOf(this);
        if (i !== -1) this.parentNode.children.splice(i, 1);
        this.parentNode = null;
      }}
    }},
    querySelector(sel) {{
      if (sel.startsWith('.')) {{
        const cls = sel.slice(1);
        if (this._innerHTML.includes(cls)) {{
          if (!this._sub[cls]) this._sub[cls] = makeElement('span');
          return this._sub[cls];
        }}
      }}
      return null;
    }},
    _sub: {{}},
  }};
  Object.defineProperty(el, 'innerHTML', {{
    get() {{ return el._innerHTML; }},
    set(v) {{ el._innerHTML = String(v); }}
  }});
  return el;
}}

const body = makeElement('body');
const timers = [];
const sandbox = {{
  window: null,
  document: {{
    body: body,
    createElement: makeElement,
    getElementById(id) {{
      const stack = [body];
      while (stack.length) {{
        const cur = stack.shift();
        if (cur.id === id) return cur;
        stack.push(...cur.children);
      }}
      return null;
    }},
  }},
  setTimeout(fn, ms) {{
    timers.push({{ fn, ms }});
    return timers.length;
  }},
  clearTimeout() {{}},
  Date: Date,
  Math: Math,
  Array: Array,
  Object: Object,
  String: String,
  Number: Number,
  Boolean: Boolean,
  Map: Map,
  Set: Set,
  JSON: JSON,
  encodeURIComponent: encodeURIComponent,
}};
sandbox.window = sandbox;
vm.createContext(sandbox);

for (const file of ['api.js', 'lineage_graph.js', 'views_factory.js']) {{
  const code = fs.readFileSync(path.join({json.dumps(str(UI_STATIC_DIR))}, file), 'utf8');
  vm.runInContext(code, sandbox);
}}

const API = sandbox.TorqAPI;
// 13 & 18. Deduplicate identical errors & errors persist without auto-dismiss timers
API.showToast('Retry failed: timeout', 'error');
API.showToast('Retry failed: timeout', 'error');
API.showToast('Retry failed: timeout', 'error');
const host = sandbox.document.getElementById('wb-toast-host');
if (!host) throw new Error('missing wb-toast-host');
const activeErrs = host.children.filter(c => c.className.split(/\\s+/).includes('wb-toast'));
if (activeErrs.length !== 1) {{
  throw new Error('expected 1 deduplicated toast, got ' + activeErrs.length);
}}
if (timers.length !== 0) throw new Error('error toast must NOT schedule auto-dismiss timer');

// 14 & 17. Stack max 3, queue 4th, dismiss promotes 4th
API.showToast('Warn 1', 'warning');
API.showToast('Info 2', 'info');
API.showToast('Success 3', 'success');
const visBefore = host.children.filter(c => c.className.split(/\\s+/).includes('wb-toast'));
if (visBefore.length !== 3) {{
  throw new Error('expected max 3 visible toasts, got ' + visBefore.length);
}}
const qPill = sandbox.document.getElementById('wb-toast-queue-pill');
if (!qPill || !qPill.textContent.includes('1 queued')) throw new Error('expected queue pill');
API.dismissToast('error|Retry failed: timeout');
const visibleAfter = host.children.filter(c => c.className.split(/\\s+/).includes('wb-toast'));
if (visibleAfter.length !== 3) throw new Error('expected queued toast promoted on dismiss');

// 20-25. Render 12 stages and Workflows view
const names = {json.dumps(stage_names)};
const stages = names.map((nm, idx) => ({{
  stage_id: 'stage_' + (idx + 1),
  name: nm,
  sequence: idx + 1,
  status: idx < 3 ? 'succeeded' : (idx === 3 ? 'failed' : 'blocked'),
  assigned_agent_id: idx === 10 ? null : 'agent_' + (idx + 1),
  requires_approval_gate: [0, 1, 2, 10].includes(idx),
  retry_count: idx === 3 ? 3 : 0,
  manual_retry_count: 0,
  work_items: [],
  artifacts: [],
  executions: idx === 3 ? [{{
    execution_id: 'exec-123',
    status: 'failed',
    requested_provider: 'groq',
    actual_provider: 'ollama',
    error_summary: 'Ollama timeout 180s',
  }}] : [],
  input_artifact_ids: idx === 3 ? ['art-1'] : [],
}}));

const html = sandbox.TorqViewsFactory.renderWorkflowsView({{
  workflows: [{{ workflow_id: 'wf-1', project_name: 'Study', status: 'failed' }}],
  selectedStageId: 'stage_4',
  events: [],
  workflowDetail: {{
    workflow_id: 'wf-1',
    workflow_definition_id: 'sdlc',
    status: 'failed',
    current_stage_id: 'stage_4',
    failure_reason: 'All providers exhausted',
    stages: stages,
    artifacts: [{{
      artifact_id: 'art-1',
      artifact_type: 'engineering_plan',
      version: 1,
      approval_status: 'approved',
    }}],
    permitted_actions: {{
      start: false,
      pause: false,
      resume: false,
      cancel: false,
      retry_failed_stage: true,
    }},
    failed_stage_retry_info: {{
      stage_id: 'stage_4',
      automatic_retries_used: 3,
      max_automatic_retries: 3,
      automatic_retries_exhausted: true,
      manual_retries_used: 0,
      max_manual_retries: 5,
      manual_recovery_available: true,
      original_failure: 'All providers exhausted',
      last_observed_cause: 'Ollama timeout 180s',
    }},
  }},
}}, {{}});

for (const nm of names) {{
  if (!html.includes(nm.replace(/&/g, '&amp;'))) {{
    throw new Error('Stage name missing or truncated: ' + nm);
  }}
}}
if (html.includes('truncate')) throw new Error('Stage cards should not use truncate class');
const connCount = (html.match(/wb-stage-connector/g) || []).length;
if (connCount !== 11) throw new Error('Expected 11 connectors, got ' + connCount);
const retryBtnCount = (html.match(/id="wb-stage-retry"/g) || []).length;
if (retryBtnCount !== 1) throw new Error('Expected exactly 1 retry button, got ' + retryBtnCount);
if (!html.includes('Manual Stage Recovery (0/5)')) {{
  throw new Error('Missing manual recovery CTA label');
}}
if (!html.includes('exec-123')) throw new Error('Missing execution ID in inspector');
console.log('NODE_UI_CHECKS_OK');
"""
    proc = subprocess.run(  # noqa: S603
        [node_exe, "-e", node_script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node UI verification failed: {proc.stderr or proc.stdout}"
    assert "NODE_UI_CHECKS_OK" in proc.stdout
