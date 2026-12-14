# TORQ STUDIO — Phase 2: Autonomous Self-Healing, Failure Intelligence & Workflow Recovery Report

## 1. Architecture Overview

Phase 2 extends TORQ STUDIO's existing modular monolith rather than introducing duplicate state stores or competing schedulers. The new `torq_studio.recovery` package integrates directly with `FactoryOrchestrator`, `WorkflowEngine`, `RecoveryManager`, `AgentExecutor`, `BaseAgent`, `ModelGateway`, `FactoryStore`, `ArtifactStore`, `ExecutionLeaseManager`, `ConcurrencyRecoveryService`, and the FastAPI Workbench UI.

```
Failure Signal / Exception
   │
   ▼  SelfHealingRecoveryEngine.detect_and_classify()
failure.detected ──▶ StructuredFailureRecord (scrubbed) ──▶ SQLite failure_records
   │                                                              │
   ▼  failure.classified                                          ▼
RecoveryEligibilityCheck (9 deterministic safety gates) ◀── FactoryStore / ApprovalManager / ProjectStatus
   ├── Ineligible / Uncertain / Rejected Approval / Archived Project ──▶ recovery.blocked (Human Gate)
   ├── Cancelled Event Signalled ─────────────────────────────────────▶ recovery.cancelled
   └── Eligible ──▶ recovery.eligible ──▶ RecoveryPlan (jittered exponential backoff, bounded budgets)
                       │
                       ▼  recovery.started -> recovery.attempted
                    Execute Bounded Strategy & Post-Verification
                       ├── Verified True  ──▶ recovery.succeeded (persisted in recovery_attempts)
                       └── Verified False / Exhausted ──▶ recovery.failed (requires_human_intervention=True)
```

---

## 2. Centralized Failure Taxonomy (`src/torq_studio/recovery/taxonomy.py`)

`classify_failure(...)` and `FailureClassifier.classify_structured(...)` classify runtime exceptions, HTTP codes, and domain failures into `StructuredFailureRecord` (persisted in `failure_records`). All string fields pass through `sanitize_diagnostic_text(...)` and `scrub_secrets(...)` to redact API keys (`key=...`), Bearer tokens, raw Python `Traceback` headers, and file-frame paths before persistence or UI exposure.

| Domain (`FailureDomain`) | Error Codes (`FailureErrorCode`) | Retryable | Default Action (`RecoveryActionType`) |
|---|---|---|---|
| **Provider** | `PROVIDER_CONNECTION_ERROR`, `PROVIDER_TIMEOUT`, `PROVIDER_RATE_LIMIT`, `PROVIDER_SERVER_ERROR` | `True` | `provider_failover` |
| **Provider** | `PROVIDER_MALFORMED_RESPONSE`, `PROVIDER_EMPTY_RESPONSE`, `PROVIDER_TRUNCATED_RESPONSE` | `True` | `retry_stage` |
| **Provider** | `PROVIDER_INVALID_MODEL` | `False` | `provider_failover` |
| **Provider** | `PROVIDER_AUTH_ERROR`, `PROVIDER_UNSUPPORTED_REQUEST`, `PROVIDER_CONSENT_BLOCKED`, `PROVIDER_PAID_BLOCKED` | `False` | `request_human_intervention` |
| **Agent** | `AGENT_SCHEMA_VALIDATION`, `AGENT_MISSING_REQUIRED_FIELD`, `AGENT_INVALID_STRUCTURED_OUTPUT` | `True` | `schema_repair` |
| **Agent** | `AGENT_TOOL_FAILURE`, `AGENT_EXCEPTION`, `AGENT_TIMEOUT` | `True` | `retry_stage` |
| **Agent** | `AGENT_CONTEXT_OVERFLOW`, `AGENT_BUDGET_EXHAUSTED` | `False` | `request_human_intervention` |
| **Agent** | `AGENT_CANCELLED` | `False` | `none` |
| **Workflow** | `WORKFLOW_INTERRUPTED_STAGE` | `True` | `retry_stage` (manual operator acknowledgement required on startup) |
| **Workflow** | `WORKFLOW_INVALID_TRANSITION`, `WORKFLOW_MISSING_DEPENDENCY`, `WORKFLOW_MISSING_ARTIFACT`, `WORKFLOW_INCORRECT_ARTIFACT_VERSION`, `WORKFLOW_APPROVAL_MISMATCH`, `WORKFLOW_RECOVERY_INCONSISTENCY` | `False` | `request_human_intervention` |
| **Workflow** | `WORKFLOW_DUPLICATE_EXECUTION` | `False` | `none` |
| **Infrastructure** | `INFRA_SANDBOX_STARTUP_FAILURE`, `INFRA_DB_LOCK` | `True` | `retry_stage` |
| **Infrastructure** | `INFRA_STALE_LEASE` | `True` | `expire_stale_lease` |
| **Infrastructure** | `INFRA_SNAPSHOT_FAILURE` | `True` | `rollback_snapshot` |
| **Infrastructure** | `INFRA_WORKTREE_CONFLICT` | `False` | `rollback_snapshot` (`requires_human_intervention=True`) |
| **Infrastructure** | `INFRA_DOCKER_UNAVAILABLE`, `INFRA_DB_CORRUPTION`, `INFRA_FILESYSTEM_FAILURE`, `INFRA_ROLLBACK_FAILURE` | `False` | `request_human_intervention` |

---

## 3. Deterministic Recovery Decision Rules (`src/torq_studio/recovery/engine.py`)

Before running any remediation, `SelfHealingRecoveryEngine.check_eligibility(...)` requires **all 9 boolean gates** to evaluate `True`:

1. `not_cancelled` — `cancellation_event` is unset.
2. `retry_safe_error` — `record.recovery_eligible` is `True` and `record.error_code` is not in `_NON_RETRY_SAFE_CODES`.
3. `operation_idempotent` — stage/operation is marked idempotent.
4. `inputs_valid` — required upstream inputs and immutable artifact versions are intact.
5. `within_retry_budget` — prior non-blocked recovery attempts < `RecoveryBudgetConfig.max_retries` (default `2`) and `attempt_count <= max_retries + 1`.
6. `within_resource_budget` — `tokens_used <= max_token_budget` (default `64,000`) and `tools_used <= max_tool_budget` (default `20`).
7. `project_active` — owning `Project` exists in SQLite and has `ProjectStatus.ACTIVE` (prevents recovering or recreating archived/deleted projects).
8. `workspace_authorized` — project `workspace_root` remains authorized when a `WorkspaceRegistry` is bound.
9. `approval_valid` & `workflow_state_safe` — no rejected `ApprovalRequest` exists on the workflow, and workflow status is not `CANCELLED`, `PAUSED`, or `WAITING_FOR_APPROVAL`.

Backoff delays use bounded exponential scaling with random jitter (`base_backoff_seconds * 2^(attempt-1) + jitter`, capped at `max_backoff_seconds`) and cancel-aware waiting via `_cancellable_sleep`.

---

## 4. Provider Routing, Consent & Concurrency Behavior

- **Gateway Cascade & Paid Gate (`src/torq_code/gateway/model_gateway.py`, `src/torq_code/gateway/__init__.py`):**
  - Preserves `Groq -> Gemini -> Ollama` routing and records `requested_provider`, `requested_model`, `provider` (actual), and `model` (actual).
  - Enforces `allow_paid_providers` alongside `allow_cloud_inference` and `allow_cloud_code_context` in `_check_cloud_consent`, using strict boolean identity checks (`is True`) on `requires_paid_provider` / `provider.is_paid` so test doubles are never misclassified. Surfaces `CloudConsentError` cleanly under `strict_provider=True` or total consent block.
  - Adds jittered exponential backoff and `cancel_event` propagation (`InferenceRequest.cancel_event`) from `AgentExecutor` through `ModelGateway._attempt_with_retry`, aborting retries promptly via `asyncio.CancelledError`.
- **Schema Repair Provenance (`src/torq_studio/runtime/base_agent.py`):**
  - Preserves a scrubbed excerpt (`original_invalid_output`) on `telemetry_sink` and `output_validation_failed` events prior to bounded repair retries. Verified Pydantic validation formatting (`architecture_overview.summary: Field required.`, `executive_summary.project_overview: Field required.`) across `ArchitectureSpecification` and `RequirementsSpecification`, plus validation/repair-exhaustion handling across all 8 specialists registered via `register_all_specialists`.
- **Concurrency & Project Lifecycle Safety:**
  - `FactoryStore.expire_stale_leases` and `ExecutionLeaseManager.expire_stale_leases` now accept `grace_seconds` and `live_worker_check` so a delayed heartbeat from a confirmed live worker does not prematurely revoke leases or release workspace claims, while expired/superseded fencing tokens still raise `LeaseConflictError`.
  - `FactoryOrchestrator.create_workflow`, `WorkflowEngine.start_or_resume`, `WorkflowEngine.retry_failed_stage`, and `RecoveryManager` reject operations on non-active/archived or missing projects without ever silently recreating them.
  - `RecoveryManager.inspect_and_recover` classifies interrupted in-flight runs as `WORKFLOW_INTERRUPTED_STAGE`, emits `recovery.blocked`, and preserves `PAUSED`, `WAITING_FOR_APPROVAL`, `FAILED`, and `CANCELLED` states without auto-resuming.

---

## 5. Files Changed / Added

| File | Purpose |
|---|---|
| `src/torq_studio/recovery/__init__.py` | Public exports for Phase 2 taxonomy and recovery engine |
| `src/torq_studio/recovery/taxonomy.py` | `FailureDomain`, `FailureSeverity`, `FailureErrorCode`, `RecoveryActionType`, `StructuredFailureRecord`, secret scrubbing, `classify_failure` |
| `src/torq_studio/recovery/engine.py` | `SelfHealingRecoveryEngine`, `RecoveryBudgetConfig`, `RecoveryEligibilityCheck`, `RecoveryPlan`, `RecoveryExecutionResult` |
| `src/torq_studio/workflows/failure_classifier.py` | Added `FailureClassifier.classify_structured` bridging to Phase 2 taxonomy while maintaining Phase 7 backwards compatibility |
| `src/torq_studio/persistence/factory_store.py` | Added `failure_records` & `recovery_attempts` auxiliary DDL (preserving `SCHEMA_VERSION = 3`), CRUD/query methods, and `grace_seconds`/`exclude_lease_ids` in `expire_stale_leases` |
| `src/torq_studio/orchestration/events.py` | Added all 9 `failure.*` and `recovery.*` event constants and exports |
| `src/torq_studio/orchestration/recovery.py` | Startup interruption classification (`WORKFLOW_INTERRUPTED_STAGE`), `recovery.blocked` telemetry, and active project lifecycle guard |
| `src/torq_studio/orchestration/orchestrator.py` | Archived/inactive project guard on `create_workflow` and attached `self_healing` engine |
| `src/torq_studio/orchestration/workflow_engine.py` | Active project guard on `start_or_resume` & `retry_failed_stage`; structured failure recording on work item failure (`assigned_agent_id`, `actual_provider`, `actual_model`) |
| `src/torq_studio/concurrency/lease_manager.py` | `grace_seconds` & `live_worker_check` delayed-heartbeat protection |
| `src/torq_studio/concurrency/recovery.py` | Persist `INFRA_STALE_LEASE` failure records during crash lease reconciliation |
| `src/torq_code/gateway/__init__.py` | `allow_paid_providers`, `requires_paid_provider`, and `cancel_event` fields on `InferenceRequest` |
| `src/torq_code/gateway/model_gateway.py` | `allow_paid_providers` enforcement, `CloudConsentError` propagation, jittered backoff, and cancellation-aware sleep |
| `src/torq_studio/runtime/executor.py` | Thread `cancellation_event` into `InferenceRequest.cancel_event` across runs and schema repairs |
| `src/torq_studio/runtime/base_agent.py` | Preserve scrubbed `original_invalid_output` on `telemetry_sink` and validation-failure events |
| `src/torq_studio/ui/service_adapter.py` | Workspace-scoped `list_failures_and_recoveries` and `failure_records` / `recovery_attempts` inclusion in `get_execution_monitor` |
| `src/torq_studio/ui/router.py` | Added `GET /api/studio/failures` and `GET /api/studio/recoveries` endpoints |
| `src/torq_studio/ui/static/views_factory.js` | Execution Monitor cards/tables for **Classified Failure Intelligence** and **Self-Healing Recovery History** + Activity Timeline filters |
| `tests/unit/test_phase2_self_healing_recovery.py` | Phase 2 unit test suite covering taxonomy, secret scrubbing, gateway consent/failover/cancel, 8-agent repair/exhaustion, recovery engine gates/events, lease grace/fencing, DB rollback, and artifact hash integrity |
| `tests/integration/test_phase2_self_healing_integration.py` | Phase 2 integration suite covering archived project isolation, startup recovery state preservation, FastAPI failure/recovery endpoints, and active-run project deletion guard |

---

## 6. Verification Evidence

Executed strictly after final code and UI edits (`E:\Aivar\TORQ CODE` confirmed untouched via `git -C "E:\Aivar\TORQ CODE" status -s` returning empty output):

- **Phase 2 Unit & Integration Tests:**
  `.\.venv\Scripts\python.exe -m pytest tests/unit/test_phase2_self_healing_recovery.py tests/integration/test_phase2_self_healing_integration.py -v`
  Result: **`8 passed`** in `2.52s` (`Command exited with code 0`).
- **Full Unit & Core Integration Suite:**
  `.\.venv\Scripts\python.exe -m pytest tests/unit tests/integration/test_workbench_full_sdlc_interactions.py tests/integration/test_phase2_self_healing_integration.py tests/integration/test_factory_workflow_integration.py tests/integration/test_sdlc_retry_and_groq_pipeline.py -q`
  Result: **`528 passed, 1 warning`** (Starlette `httpx2` deprecation warning only) in `104.62s` (`Command exited with code 0`).
- **Frontend JavaScript Syntax Checks:**
  `node --check` on `views_factory.js`, `workbench_app.js`, and `views_core.js` — all exited with code `0`.

---

## 7. Remaining Limitations

1. Docker-live E2E suites (`tests/integration/test_sandbox_e2e.py`, `tests/integration/test_parallel_sdlc_e2e_docker.py`) and live cloud inference smoke tests were not executed in this verification pass (mocked providers were used for deterministic automated tests, preserving offline safety and avoiding unpermitted paid calls).
2. Live browser DOM rendering screenshots for the two new tables inside `Execution Monitor` were not re-captured via Playwright after editing `views_factory.js`, though JavaScript syntax (`node --check`), FastAPI endpoint payloads (`/api/studio/failures`, `/api/studio/recoveries`, `/api/studio/execution/monitor`), and the full workbench interaction suite passed cleanly.
