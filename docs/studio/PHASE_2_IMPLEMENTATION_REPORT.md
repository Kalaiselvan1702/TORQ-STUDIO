# TORQ STUDIO — Phase 2 Implementation Report

**Phase:** Phase 2 — Agent Runtime Engine & Structured Execution Contracts  
**Date:** 2026-12-06  
**Branch:** `studio/development`  
**Base Commit:** `dd70d22` (Phase 1 foundation)  
**Original Project 1 (`E:\Aiver\TORQ CODE`):** Verified untouched (`feature/v0.2.0-remediation` at `8886e2e`)

---

## 1. Runtime Architecture

Phase 2 establishes the reusable, role-independent multi-agent execution runtime under `src/torq_studio/runtime/` above the inherited `src/torq_code/` infrastructure without modifying `AgentController` or implementing specialist agents/orchestrators prematurely.

```mermaid
flowchart TB
    CALLER["Caller / Future Orchestrator (Phase 3+)"] --> REG["AgentRegistry (runtime/registry.py)"]
    REG --> AGENT["BaseAgent Lifecycle (runtime/base_agent.py)"]
    AGENT --> INVAL["Input Validation (contracts + validator)"]
    AGENT --> CTX["AgentContextBuilder (runtime/context_builder.py)"]
    AGENT --> BUDGET["ExecutionBudget & BudgetTracker (runtime/budget.py)"]
    AGENT --> EXEC["AgentExecutor (runtime/executor.py)"]
    EXEC --> AUTH["ToolAuthorizer (runtime/permissions.py)"]
    AUTH -->|"Level 1: Filter Schemas"| GW["ModelGateway + ModelRegistry (torq_code)"]
    EXEC -->|"Model Loop + Failover"| GW
    AUTH -->|"Level 2: Dispatch Check"| TOOLS["ToolRegistry + TaskConstraints (torq_code)"]
    EXEC --> TOOLS
    AGENT --> OUTVAL["StructuredOutputValidator + 1 Bounded Repair (runtime/validator.py)"]
    AGENT --> EMIT["StudioEventEmitter (runtime/events.py)"]
    EMIT --> SSE["RunEventBroadcaster SSE (torq_code)"]
```

---

## 2. Implemented Subsystems & Responsibilities

### 2.1 Execution Contracts (`src/torq_studio/runtime/contracts.py`)
- **`AgentDefinition` (frozen):** Validates unique/safe `agent_id`, non-blank `name`/`description`/`role`/`system_instructions`, rejects embedded secret patterns, normalizes Pydantic `BaseModel` or JSON Schema `input_schema` and `output_schema`, binds `ToolPermissionProfile`, `ModelPreference`, `ExecutionBudget`, and `enabled`, and exports `to_safe_metadata()`.
- **`AgentInvocation`:** Validates `execution_id`, `agent_id`, and optional correlation IDs (`project_id`, `workflow_id`, `task_id`, `correlation_id`), `input_payload`, `context_items`, and UTC timezone-aware `created_at`.
- **`AgentExecutionResult`:** Records terminal `AgentStatus` (`succeeded`, `validation_failed`, `model_failed`, `authorization_failed`, `timed_out`, `budget_exhausted`, `cancelled`), `output`, `validated_output`, real gateway provenance (`requested_provider`, `requested_model`, `actual_provider`, `actual_model`, `fallback_used`, `fallback_reason`), `iterations_used`, `tool_calls_used`, `validation_status`, and secret-scrubbed `AgentErrorDetail` items.
- **Supporting Types:** `ModelPreference`, `AgentContextItem`, `AgentContext`, `AgentExecutionEvent`, `ValidationResult`, `ValidationStatus`, `AgentStatus`.

### 2.2 Agent Registry (`src/torq_studio/runtime/registry.py`)
- `AgentRegistry` supports `register()`, `register_agent()`, `get_definition()`, `get_agent()`, `list_definitions(enabled_only=...)`, `exists()`, `enable()`, `disable()`, `is_enabled()`, and `list_safe_metadata()`.
- Rejects duplicate `agent_id`s, validates `ToolPermissionProfile` tool names against `ToolRegistry` when supplied, blocks disabled agent retrieval (`AgentExecutionError`), and avoids dynamic module imports or plugin execution.

### 2.3 Bounded Context Construction (`src/torq_studio/runtime/context_builder.py`)
- `AgentContextBuilder` builds provenance-tracked `AgentContext` objects:
  - Blocks secret file references (`.env*`, `.pem`, `.key`, `.ssh/`, etc.) via `is_secret_path()` and records blocked references in `filtered_secret_sources`.
  - Scrubs inline secret patterns via `scrub_secrets()`.
  - Deduplicates identical `(source_type, content)` items via SHA-256 digests.
  - Enforces `budget.max_context_chars` strictly with truncation markers and `truncated_items` accounting.
  - Tracks `contains_code_context` accurately for downstream `ModelGateway` consent checks.

### 2.4 Dual-Level Role-Scoped Permissions (`src/torq_studio/runtime/permissions.py`)
- `ToolPermissionProfile` validates read-only invariants at definition time (forbidding write, dangerous, and validation categories when `read_only=True`).
- `ToolAuthorizer` enforces two independent barriers:
  - **Level 1 (`filter_tool_definitions`):** Exposes only permitted `ToolDefinition` schemas to the model.
  - **Level 2 (`authorize_tool_call`):** Re-validates every model-proposed tool call against `ToolPermissionProfile`, `ToolRegistry` metadata, `TaskConstraints`, and approval flags before `ToolRegistry.execute()` runs—blocking forged or hallucinated tool calls with `ToolAuthorizationError`.

### 2.5 Execution Budget (`src/torq_studio/runtime/budget.py`)
- `ExecutionBudget.clamp_to_global(StudioSettings)` ensures per-agent limits (`max_iterations`, `max_wall_clock_seconds`, `request_timeout_seconds`, `max_schema_repair_attempts`) never exceed global Studio safety limits.
- `BudgetTracker` enforces iteration, tool-call, repair-attempt, and wall-clock time limits, raising `BudgetExhaustedError` or `ExecutionTimeoutError`.

### 2.6 Structured Output Validation (`src/torq_studio/runtime/validator.py`)
- `StructuredOutputValidator` extracts JSON objects (raw or markdown-fenced), validates recursively against JSON Schema and optional Pydantic `BaseModel` classes, detects missing required fields, type mismatches, and unknown fields (`reject_unknown_fields=True`), and emits corrective `repair_feedback` for at most one bounded repair attempt.

### 2.7 Shared Executor & ModelGateway Integration (`src/torq_studio/runtime/executor.py`)
- `AgentExecutor` resolves `ModelPreference` / `AgentInvocation` routing (`ModelRegistry.resolve_model`, `require_local_only` offline enforcement, explicit consent propagation without enabling cloud globally), invokes `ModelGateway.complete()` with `BudgetTracker.next_request_timeout()`, runs Level-2-authorized `ToolRegistry.execute()` calls, preserves real failover provenance, and calls `gateway.release_run(execution_id)` in `finally`.

### 2.8 BaseAgent Lifecycle & Events (`src/torq_studio/runtime/base_agent.py`, `events.py`)
- `BaseAgent` implements the 14-step deterministic lifecycle: identity/enabled guard → input validation → bounded context → message construction → executor loop → output validation → up to 1 bounded repair → terminal `AgentExecutionResult` & event emission.
- `StudioEventEmitter` publishes all 11 lifecycle event types (`agent.execution_started` through `agent.execution_cancelled`) with secret-scrubbed summaries, correlation IDs, bounded local history (200 events/execution), and forwarding to `RunEventBroadcaster`.

---

## 3. Files Created

### Source (`src/torq_studio/runtime/`)
- `src/torq_studio/runtime/__init__.py`
- `src/torq_studio/runtime/contracts.py`
- `src/torq_studio/runtime/budget.py`
- `src/torq_studio/runtime/permissions.py`
- `src/torq_studio/runtime/registry.py`
- `src/torq_studio/runtime/context_builder.py`
- `src/torq_studio/runtime/validator.py`
- `src/torq_studio/runtime/events.py`
- `src/torq_studio/runtime/executor.py`
- `src/torq_studio/runtime/base_agent.py`

### Tests (`tests/unit/` & `tests/integration/`)
- `tests/unit/test_agent_runtime_contracts.py`
- `tests/unit/test_agent_registry.py`
- `tests/unit/test_base_agent.py`
- `tests/unit/test_agent_context_builder.py`
- `tests/unit/test_agent_permissions.py`
- `tests/unit/test_agent_execution_budget.py`
- `tests/unit/test_agent_output_validator.py`
- `tests/unit/test_agent_executor.py`
- `tests/integration/test_agent_runtime_integration.py`

### Documentation
- `docs/studio/PHASE_2_IMPLEMENTATION_REPORT.md`

---

## 4. Verification Results

- **Phase 2 Suite (`9` test files):** `22 passed in 2.10s` (mocked gateway providers + real `ToolRegistry` / `SampleTest1` / `RunEventBroadcaster`).
- **Ruff Lint (all `src/torq_studio` + Phase 2 tests):** `All checks passed!` (`exit 0`).
- **Mypy Strict (`mypy src/torq_studio --follow-imports=silent`):** `Success: no issues found in 15 source files` (`exit 0`).
- **Compileall / Pip Check / JS Check:** All exited `0`.
- **Full Unit + Docker E2E Suite (with Docker Desktop running):** `docker desktop start; .\.venv\Scripts\pytest.exe tests/unit tests/integration -rs -q --tb=short -p no:cacheprovider` → **`319 passed, 0 failed, 0 skipped`** in `60.96s` (`311` unit tests + `8` integration tests including `7/7` Docker sandbox E2E tests and `test_agent_runtime_integration.py`).
- **Fixture Sanity Suites:** `SampleTest1` (`5 passed` in `0.02s`) and `SampleTest2` (`28 passed` in `0.92s`).

---

## 5. Remaining Limitations & Phase 3 Handoff

- Phase 2 unit and integration tests exercise `ModelGateway` using mocked provider adapters for deterministic verification; live multi-provider agent runs are deferred until specialist agents (Phases 4–7) are wired.
- Durable SQLite workflow persistence (`~/.torq/studio.db`), `FactoryOrchestrator`, DAG scheduling, and human approval gates remain intentionally deferred to Phase 3.
