# TORQ STUDIO — Developer Execution Command Timeout Policy Remediation

## 1. Reproduced Failure & Database Evidence

- **Workflow ID:** `wf-sdlc-4d9af29135`
- **Project:** `Campus Study Planner` (`proj-d250662b2a`, workspace `TORQ-E2E-STUDY-PLANNER`)
- **Failed Stage:** `implementation` (Stages 1–3 `requirements_analysis`, `solution_architecture`, and `engineering_planning` succeeded with approved artifacts intact)
- **Observed Error:** `Command policy violation: Command timeout 300s exceeds policy limit 120s.`
- **Observed SQLite Evidence (`studio.db`):**
  - `agent_executions`: `exec-f441784c4fc7` (`developer_agent`, `openai/gpt-oss-20b`, `TASK-001`) reached `validation_status='valid'` on the LLM proposal, emitted sandboxed `cmd-install-deps` (`python`) and `cmd-run-tests` (`pytest`), and failed immediately with `authorization_failed` (`retry_count=0`).
  - Upstream artifacts confirmed unmutated and SHA-256 verified (`requirements_specification` v1 `approved`, `architecture_specification` v1 `approved`, `engineering_plan` v1 `approved`). Inspecting `engineering_plan` confirmed `300` was not seeded by the Engineering Plan; it originated in the Developer Agent LLM's `requested_validation_commands`.

---

## 2. Exact Root Cause Chain

Tracing the full execution pipeline identified four synchronized contract breaks:

1. **Tool/Output Schema Advertised `maximum: 300` While Policy Capped at `120s`:**
   - `StructuredCommandRequest.timeout_seconds` (`src/torq_studio/development/contracts.py:64`) declared `Field(default=60, ge=1, le=300)`. When `DeveloperChangeProposal.model_json_schema()` was sent to the Developer LLM, it advertised `timeout_seconds <= 300`, whereas `CommandPolicy.max_timeout_seconds` (`src/torq_studio/development/command_policy.py:113`) defaulted to `120`.
2. **Developer Instructions & Runtime Budget Omitted Timeout Ceiling:**
   - `DEVELOPER_SYSTEM_INSTRUCTIONS` (`src/torq_studio/agents/developer/prompts.py`) and `DeveloperAgent.build_messages` (`src/torq_studio/agents/developer/agent.py`) did not inform the LLM of `CommandPolicy.max_timeout_seconds` (`120s`) or instruct splitting slow builds/suites into bounded commands.
3. **No Pre-Execution Timeout Check in Domain Validation:**
   - Because `300 <= 300` passed Pydantic validation, `DeveloperAgent.validate_domain_output` did not reject oversized timeouts during schema/domain repair.
4. **Hard Abort Without Recoverable Feedback in ValidationRunner / ExecutionManager:**
   - `ValidationRunner.run_validation_commands` (`src/torq_studio/development/validation_runner.py`) treated any `CommandPolicyError` — including timeout excess — as an unrecoverable `security_violation=True`, and `DeveloperExecutionManager` (`src/torq_studio/development/execution_manager.py`) immediately returned `AgentStatus.AUTHORIZATION_FAILED` instead of feeding actionable correction guidance back into the bounded correction loop.

---

## 3. Implemented Architecture & Fixes

| File | Summary of Change |
|---|---|
| `src/torq_studio/development/contracts.py` | Defined `DEFAULT_MAX_COMMAND_TIMEOUT_SECONDS = 120` and `MAX_EXTENDED_COMMAND_TIMEOUT_SECONDS = 300`; aligned `StructuredCommandRequest.timeout_seconds` JSON schema `maximum` to `120` with split-command description while validating `1..300` in Python. |
| `src/torq_studio/development/command_policy.py` | Made `CommandPolicy` authoritative; added `classify_command_category(...)`, opt-in bounded `extended_timeout_seconds` restricted strictly to `extended_timeout_categories = ("test", "build", "lint")`, `effective_max_timeout_for(...)`, `policy_guidance_summary()`, and actionable timeout error messages (`safe_detail="command_timeout_exceeds_policy"`). |
| `src/torq_studio/config.py` | Added documented `developer_command_timeout_seconds` (`default=120, ge=1, le=120`) and `developer_extended_command_timeout_seconds` (`default=None, ge=120, le=300`) + `get_safe_studio_display()` entries. |
| `src/torq_studio/agents/developer/prompts.py` | Converted instructions to f-string embedding `DEFAULT_MAX_COMMAND_TIMEOUT_SECONDS` (`120s`), banning unsupported `300s` requests, and instructing task splitting into smaller bounded commands. |
| `src/torq_studio/agents/developer/definitions.py` | Added `build_developer_output_schema(command_policy=...)` so `StructuredCommandRequest.timeout_seconds.maximum` tracks any configured `CommandPolicy` limit dynamically. |
| `src/torq_studio/agents/developer/agent.py` | Synced `DeveloperAgent` with `CommandPolicy` / `StudioSettings`, injected `max_timeout_seconds` & allowlist guidance into `build_messages`, and validated `requested_validation_commands` against `CommandPolicy.effective_max_timeout_for` inside `validate_domain_output`. |
| `src/torq_studio/development/validation_runner.py` | Separated `timeout_policy_violation: bool` (`safe_detail == "command_timeout_exceeds_policy"`) from genuine `security_violation` blocks (shell injection, forbidden binaries, path escapes). |
| `src/torq_studio/development/execution_manager.py` | Constructed default `CommandPolicy` from `StudioSettings`, populated `execution_budget` with `policy_guidance_summary()`, and routed `timeout_policy_violation` into bounded `correction_errors` retries instead of immediate `AUTHORIZATION_FAILED` on attempt 0. |
| `src/torq_studio/development/sandbox_runner.py` | Added explicit `asyncio.CancelledError` subprocess kill and container cleanup in `_execute_in_subdir`, while passing exact validated `timeout_seconds` cleanly to `DockerSandboxManager`. |
| `src/torq_studio/development/workflow.py` | Threaded optional `command_policy` cleanly through `compose_development_factory` -> `register_developer_agent`. |
| `tests/unit/test_developer_timeout_policy_remediation.py` | Added 6 targeted regression tests covering all 10 Section 6 requirements. |

---

## 4. Verification Results (Post-Final-Edit)

All commands executed inside `E:\Aivar\TORQ STUDIO` using `.\.venv\Scripts\python.exe`; `git -C "E:\Aivar\TORQ CODE" status -s` returned empty (`exit 0`, unmodified).

1. **Targeted Remediation + DeveloperExecutionManager + CommandPolicy Tests:**
   `pytest tests/unit/test_developer_timeout_policy_remediation.py tests/unit/test_developer_execution_manager.py tests/unit/test_command_policy.py -v`
   Result: **`42 passed in 4.39s`** (`exit 0`).
2. **Docker Sandbox & Developer Isolation Integration Tests:**
   `pytest tests/integration/test_sandbox_e2e.py tests/integration/test_developer_execution_pipeline.py tests/integration/test_developer_workspace_isolation.py -v`
   Result: **`11 passed in 16.58s`** (`exit 0`).
3. **Static Analysis & Bytecode Checks:**
   - `python -m compileall -q src`: `exit 0`.
   - `python -m mypy src/torq_studio/development/command_policy.py src/torq_studio/development/contracts.py src/torq_studio/development/validation_runner.py src/torq_studio/development/sandbox_runner.py src/torq_studio/agents/developer/prompts.py src/torq_studio/agents/developer/definitions.py src/torq_studio/agents/developer/agent.py`: `Success: no issues found in 7 source files` (`exit 0`).
   - `python -m ruff check --ignore S608 src/torq_studio/development/command_policy.py src/torq_studio/development/contracts.py src/torq_studio/development/validation_runner.py src/torq_studio/development/sandbox_runner.py src/torq_studio/development/execution_manager.py src/torq_studio/development/workflow.py src/torq_studio/agents/developer/definitions.py`: `All checks passed!` (`exit 0`; `S608` false positives triggered on prose docstrings/prompts containing uppercase `"UPDATE"`).
4. **Full Unit & Integration Suites:**
   `pytest tests/unit tests/integration -q`
   Result: **`549 passed, 5 failed in 133.01s`** (`exit 1`).
   - **Scope Note on the 5 Failures:** All 5 occurred at **Stage 1 (`requirements_analysis`)** in `tests/integration/test_full_sdlc_e2e_lifecycle.py` (2 tests) and `tests/integration/test_parallel_sdlc_e2e_docker.py` (3 tests) due to the pre-existing `RequirementsAnalystAgent.validate_domain_output` rejection `"Quantitative targets must be present in the user brief: NFR 'NFR-001' target: 0"` on `_build_srs(...)`, unrelated to `CommandPolicy` or Stage 4 Developer Agent execution. All unit tests and all Developer/Docker integration tests passed.

---

## 5. Safe Workflow Retry Procedure (`wf-sdlc-4d9af29135`)

Verified cleanly against an isolated SQLite copy of `~/.torq/studio.db` (`WorkflowEngine.retry_failed_stage('wf-sdlc-4d9af29135', 'implementation', ...)` transitioned `run.status='ready'`, `stage.status='ready'`, `retry_count=2`, while preserving all three upstream approved artifacts and without auto-approving any gate):

1. Ensure the live `~/.torq/studio.db` remains backed up before resuming.
2. Reset only the failed `implementation` stage (never recreating the workflow or re-running approved Stages 1–3):
   - Via Studio UI (**Workflows -> `wf-sdlc-4d9af29135` -> Retry Failed Stage (`implementation`)**) or API (`POST /api/studio/workflows/wf-sdlc-4d9af29135/stages/implementation/retry`), then **Resume Workflow**.
3. The updated `DeveloperAgent` now receives the authoritative `120s` `CommandPolicy` limit in both its JSON schema and prompt guidance, and any command exceeding policy will trigger actionable bounded self-correction rather than immediately aborting Stage 4.
