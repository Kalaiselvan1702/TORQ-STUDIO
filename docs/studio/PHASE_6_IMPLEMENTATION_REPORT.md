# TORQ STUDIO — Phase 6 Implementation Report

**Phase:** Phase 6 — Code Review, QA & Test Engineering, Debugging & Documentation Specialists  
**Date:** 2026-12-06  
**Branch:** `studio/development`  
**Base Commit:** `6a797af` (Phase 5 Developer Agent & Safe Workspace Execution Engine)  
**Original Project 1 (`E:\Aiver\TORQ CODE`):** Verified untouched (`feature/v0.2.0-remediation` at `8886e2e`)  

---

## 1. Four Specialist-Agent Architecture

Phase 6 completes the TORQ STUDIO eight-specialist workforce by introducing **Code Reviewer** (`code_reviewer`), **QA / Test Engineer** (`qa_test_engineer`), **Debugger Agent** (`debugger_agent`), and **Documentation Agent** (`documentation_agent`). All four inherit the Phase 2 `BaseAgent` lifecycle, validate strict Pydantic v2 contracts, execute through `AgentExecutor` + `AgentScheduler` + `ModelGateway`, and collaborate deterministically through services under `src/torq_studio/quality/`.

None of the four new specialists can modify source files, edit test files directly, or bypass the Phase 5 `CommandPolicy` + `SandboxRunner` Docker boundary. All workspace mutations remain exclusively governed by `DeveloperAgent` -> `DeveloperExecutionManager` -> `PatchValidator` -> `TaskSnapshotManager` -> `AtomicPatchApplier`.

### Specialist-Agent Interaction Diagram

```mermaid
flowchart TB
    ENG["WorkflowEngine (workflow_engine.py)"] --> QCOORD["QualityWorkflowCoordinator (quality/quality_workflow.py)"]
    DEV["DeveloperExecutionManager (development/execution_manager.py)"]
    CR_MGR["ReviewManager (quality/review_manager.py)"]
    QA_MGR["QAManager (quality/qa_manager.py)"]
    DBG_MGR["DebuggingManager (quality/debugging_manager.py)"]
    REM_MGR["RemediationManager (quality/remediation_manager.py)"]
    DOC_MGR["DocumentationManager (quality/documentation_manager.py)"]

    QCOORD --> DEV
    QCOORD --> CR_MGR
    QCOORD --> QA_MGR
    QCOORD --> DBG_MGR
    QCOORD --> REM_MGR
    QCOORD --> DOC_MGR

    CR_MGR --> CR_AGENT["CodeReviewerAgent (code_reviewer)"]
    QA_MGR --> QA_AGENT["QAEngineerAgent (qa_test_engineer)"]
    DBG_MGR --> DBG_AGENT["DebuggerAgent (debugger_agent)"]
    DOC_MGR --> DOC_AGENT["DocumentationAgent (documentation_agent)"]

    CR_AGENT & QA_AGENT & DBG_AGENT & DOC_AGENT --> SCHED["AgentScheduler -> AgentExecutor -> ModelGateway (Read-Only Tools)"]
    QA_MGR & DBG_MGR --> TESTRUN["TestRunner -> CommandPolicy -> SandboxRunner (Docker)"]
    REM_MGR --> APR["ApprovalManager (Human Gate)"]
    REM_MGR --> DEV
```

---

## 2. Shared Quality Contracts (`src/torq_studio/quality/contracts.py`)

All contracts use `QUALITY_CONTRACT_VERSION = "1.0.0"`. Agent *Input* contracts use `ConfigDict(extra="ignore")` to accept scheduler enrichment keys smoothly while rejecting missing prerequisites; all *Output* contracts use `ConfigDict(extra="forbid")` with explicit domain invariants:

| Contract | Purpose & Enforced Invariants |
| :--- | :--- |
| `CodeReviewInput` / `CodeReviewReport` | `ReviewFinding` (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`, `INFO`; categories covering Correctness, Security, Reliability, Maintainability, Error handling, Requirement/Architecture compliance, Testing gaps); enforces valid line bounds (`affected_line_end >= affected_line_start`, non-empty `affected_file`) and rejects `verdict == APPROVED` whenever any unresolved `OPEN` `CRITICAL` or `HIGH` finding exists. |
| `QATestInput` / `QATestPlan` / `QATestProposal` / `QATestExecutionReport` | `QATestCase` across `unit`, `integration`, `e2e`, `security`, `performance`, `reliability`; `TestImplementationRequest` for missing test authoring; `QATestExecutionReport` rejects `verdict == PASSED` unless commands ran and passed with zero failures, zero blocked commands, and zero failure notes. |
| `DebuggingInput` / `DebuggingReport` | `RootCauseHypothesis` (`VERIFIED`, `CONFIRMED`, `LIKELY`, `POSSIBLE`, `UNRESOLVED`), `VerifiedRootCause`, `ProposedRemediation` (`engineering_plan_sufficient`, `requires_planning_revision`). Enforces that any hypothesis marked `VERIFIED` or `CONFIRMED` includes non-empty `supporting_evidence`. |
| `RemediationRecord` | Tracks remediation source (`code_review`, `debugging`, `qa_missing_tests`), `within_approved_plan`, `requires_planning_revision`, `requires_human_approval`, bounded `attempt_number`, and `status`. |
| `DocumentationInput` / `DocumentationDocument` / `DocumentationPackage` | Supports Markdown deliverables across `README`, `ARCHITECTURE`, `DEVELOPER`, `API`, `DATABASE`, `USER`, `TESTING`, `DEPLOYMENT`. Automatically scrubs secrets and tracks `completeness_status` and `validation_status`. |
| `FinalDeliveryReport` | Concludes SDLC execution summarizing Code Review verdict, QA outcome, Debugging/Remediation history, Documentation verification status, unresolved findings, known limitations, files changed/created, and `delivery_ready`. |

---

## 3. Code Reviewer Behaviour

- **Module:** `src/torq_studio/agents/code_reviewer/` (`CodeReviewerAgent`) & `src/torq_studio/quality/review_manager.py` (`ReviewManager`).
- Validates fresh approved `RequirementsSpecification`, `ArchitectureSpecification`, and `EngineeringPlan` plus persisted `developer_execution_report` and `developer_changeset` envelopes via `require_fresh_artifact()` in `src/torq_studio/quality/artifact_checks.py`.
- Inspects modified/created workspace files cleanly via `WorkspaceReader` (`PathGuard`), builds `WorkspaceFileEvidence` with exact line counts and SHA-256 digests, and collects read-only git status/diff context.
- Enforces file & line-range truth in two layers: `CodeReviewerAgent.validate_domain_output()` catches unverified file/line citations during output validation, and `ReviewPolicyEvaluator.validate_citations()` demotes any surviving unverified citation to `INCONCLUSIVE` / blocked.
- Supports iterative re-review versioning (`code_review_report` `v1`, `v2`, `v3`, ...) after remediation fixes cleanly.

---

## 4. QA / Test Engineer Behaviour

- **Modules:** `src/torq_studio/agents/qa_engineer/` (`QAEngineerAgent`), `src/torq_studio/quality/test_discovery.py` (`TestDiscoveryService`), `src/torq_studio/quality/test_runner.py` (`TestRunner`, `QAPolicyEvaluator`), `src/torq_studio/quality/qa_manager.py` (`QAManager`).
- Precondition gate (`QAManager._resolve_prerequisites`): Refuses QA execution unless upstream artifacts are fresh & approved AND latest `CodeReviewReport.verdict == ReviewVerdict.APPROVED`.
- `TestDiscoveryService` inspects `pyproject.toml`, `pytest.ini`, `package.json`, and `test_*.py`/`*_test.py` files strictly via `PathGuard` without executing untrusted repo scripts, pre-filtering candidate commands against `CommandPolicy`.
- `QAEngineerAgent` emits a requirement-traceable `QATestProposal` (`QATestPlan`, allowlisted `proposed_commands`, and optional `test_implementation_requests` for missing tests instead of modifying files).
- `TestRunner` checks Docker sandbox availability first (`SandboxRunner.is_available()`), runs approved commands sequentially inside isolated Docker containers (`--network none`, `--read-only`, `--cap-drop ALL`, `--user 1000:1000`), extracts real pytest/unittest counts cleanly via `parse_test_counts_from_result()`, scrubs secrets, and flags missing dependencies/Docker unavailability as `BLOCKED`.

---

## 5. Debugger Behaviour

- **Modules:** `src/torq_studio/agents/debugger/` (`DebuggerAgent`), `src/torq_studio/quality/debugging_manager.py` (`DebuggingManager`, `classify_failure_actionability`).
- Triggered only on actionable failures (`classify_failure_actionability` suppresses pointless debugging on infrastructure outages such as unavailable Docker daemon or cancelled workflows).
- Collects failure artifacts (`developer_execution_report`, `code_review_report`, `qa_test_execution_report`), command logs, prior remediation history, and bounded source excerpts via `WorkspaceReader`.
- Runs up to 3 bounded diagnostic reproduction commands cleanly through `TestRunner` -> `SandboxRunner` when requested in `DebuggingReport.diagnostic_commands`.
- Separates observed evidence & `verified_root_causes` from `root_cause_hypotheses`, flags `needs_planning_revision` when root fixes exceed approved `EngineeringPlan` bounds, and never edits code.

---

## 6. Documentation Agent Behaviour

- **Modules:** `src/torq_studio/agents/documentation/` (`DocumentationAgent`), `src/torq_studio/quality/documentation_manager.py` (`DocumentationManager`, `DocumentationValidator`).
- Synthesizes Markdown documentation strictly from verified workspace files, passing QA execution results, review reports, architecture specs, and detected API routes/DB schemas.
- `DocumentationAgent.validate_domain_output` blocks `API` or `DATABASE` docs claiming `COMPLETE` without verified API surface or database schema evidence.
- Supports human-approved materialization cleanly: `DocumentationManager.build_materialization_work_item()` constructs a `DeveloperTaskInput` work item targeting `developer_agent` so Markdown files are only written via `DeveloperExecutionManager` -> `ChangeManager`.

---

## 7. Permission Matrix

All four specialists inherit strict `ToolPermissionProfile(read_only=True, allow_validation_tools=False)` (`agent.definition.permission_profile`), validated at registration time against `ToolRegistry` and enforced by `ToolAuthorizer` at both schema filtering and tool dispatch:

| Capability | Code Reviewer | QA Engineer | Debugger | Documentation |
| :--- | :---: | :---: | :---: | :---: |
| Model Read Tools (`get_project_structure`, `list_files`, `read_file`, `search_files`, `search_in_files`, `search_code`) | Yes | Yes | Yes | Yes |
| Model Write / Edit / Delete / Host Validation Tools (`write_file`, `edit_file`, `delete_file`, `run_pytest`, `run_python_compile`, ...) | **Denied** | **Denied** | **Denied** | **Denied** |
| Read-only Artifact / Diff / Discovery Services | Yes | Yes | Yes | Yes |
| Sandboxed Test / Diagnostic Execution (`TestRunner -> CommandPolicy -> SandboxRunner`) | No | Yes | Bounded (<=3) | No |
| Propose Conceptual Remediation / Test Requests | Yes | Yes (`TestImplementationRequest`) | Yes | No |
| Direct Workspace File Writes / Git Mutation / Network / Deployment | **No** | **No** | **No** | **No** |

---

## 8. Review Decision Policy (`src/torq_studio/quality/review_policy.py`)

`ReviewPolicyEvaluator` evaluates `CodeReviewReport` against versioned `ReviewPolicyConfig` rules:
- `CRITICAL` OPEN findings (`block_on_critical=True`) -> forces `REJECTED`, blocks progression.
- `HIGH` OPEN findings (`block_on_high=True`) -> forces `CHANGES_REQUIRED`, blocks progression.
- `MEDIUM` OPEN findings (`require_resolution_or_exception_for_medium=True`) -> forces `CHANGES_REQUIRED` until resolved or documented exception configured.
- Invalid/hallucinated file or line-range citations (`require_verified_file_citations=True`) -> forces `INCONCLUSIVE`, blocks progression.
- `ReviewVerdict.APPROVED` enables progression cleanly into QA without constituting human `ApprovalStatus.APPROVED`.

### Code Review and Remediation Cycle

```mermaid
flowchart TB
    IMPL["Stage 1: Implementation"] --> CR["Stage 2: CodeReview (ReviewManager -> CodeReviewerAgent)"]
    CR --> EVAL["ReviewPolicyEvaluator"]
    EVAL -- "APPROVED" --> QA["Stage 3: QA Testing"]
    EVAL -- "CHANGES_REQUIRED (within budget & plan)" --> REM["RemediationManager -> DeveloperExecutionManager"]
    REM --> REREV["Enqueue Fresh Re-Review WorkItem (v2)"] --> CR
    EVAL -- "Scope Overflow / Retries Exhausted / INCONCLUSIVE" --> GATE["ApprovalManager Gate -> WAITING_FOR_APPROVAL"]
    EVAL -- "REJECTED" --> FAIL["Block Downstream Stages & Fail Workflow"]
```

---

## 9. QA Decision Policy (`src/torq_studio/quality/test_runner.py`)

`QAPolicyEvaluator` computes `QAVerdict` purely from real execution outcomes (`TestRunBatchResult`):
- Missing Docker sandbox or blocked mandatory commands -> `BLOCKED` (or `PARTIALLY_PASSED` if other suites ran cleanly).
- Any command exit failure or parsed failed test count > 0 -> `FAILED`.
- Any unauthorized skipped test (`allow_unauthorized_skips=False`) or open `TestImplementationRequest` coverage gap -> `PARTIALLY_PASSED` (cannot be `PASSED`).
- No commands executed -> `INCONCLUSIVE`.
- `PASSED` strictly requires executed commands, `passed_count > 0`, `failed_count == 0`, `blocked_count == 0`, and zero unauthorized skips/gaps.

---

## 10. Root-Cause & Remediation Lifecycle (`quality/debugging_manager.py`, `quality/remediation_manager.py`)

```mermaid
flowchart LR
    QAFAIL["QA FAILED / Unresolved Defects"] --> CLASS{"classify_failure_actionability()"}
    CLASS -- "Outage / Cancelled" --> BLOCK["quality.workflow_blocked -> FAILED"]
    CLASS -- "Actionable" --> DBG["Stage 4: DebuggingManager -> DebuggerAgent + Diagnostic Sandbox"]
    DBG --> SCOPE{"RemediationManager._check_plan_scope() & Budget"}
    SCOPE -- "Outside EngineeringPlan / Budget Exhausted" --> REVGATE["BLOCKED -> Planning Revision Approval Gate"]
    SCOPE -- "Within Plan & Budget" --> APRGATE["Stage 5: Human Remediation Approval Gate (WAITING_FOR_APPROVAL)"]
    APRGATE -- "APPROVED" --> DEVFIX["DeveloperExecutionManager -> ChangeManager -> Sandbox"]
    DEVFIX --> RETEST["Stage 6: Re-Review & QA Retest in Docker"]
    RETEST -- "PASSED" --> DOCS["Stage 7: Documentation"]
    RETEST -- "FAILED (retries remain)" --> DBG
```

---

## 11. Documentation Validation & Delivery Lifecycle

`DocumentationValidator` cross-verifies every generated Markdown document against:
1. Secret patterns (`scrub_secrets`)
2. Cited file paths against real `WorkspaceReader` file listings
3. Architecture component references (`COMP-*`) against `ArchitectureSpecification.system_components`
4. API/DB claims against verified route/schema hints
5. CLI examples against `CommandPolicy` (flagging `curl`, `bash`, `sh`, `powershell`, `rm`, `pip`)
6. Testing pass/fail assertions against actual `QATestExecutionReport.verdict`

### Documentation Delivery Lifecycle

```mermaid
flowchart TB
    STAGE7["Stage 7: DocumentationManager"] --> AGENT["DocumentationAgent -> DocumentationPackage"]
    AGENT --> VALID["DocumentationValidator Cross-Check"]
    VALID -- "FAILED & Retries Left" --> RETRY["Inject Discrepancy Feedback -> Regenerate"] --> AGENT
    VALID -- "VALID / PARTIALLY_VERIFIED" --> ART["Persist Immutable documentation_package Artifact"]
    ART --> STAGE8["Stage 8: Documentation Approval Gate (ApprovalType.DELIVERY)"]
    STAGE8 -- "CHANGES_REQUESTED" --> STAGE7
    STAGE8 -- "APPROVED" --> OPT{"materialize_documentation?"}
    OPT -- Yes --> DEVMAT["DeveloperAgent -> ChangeManager Markdown Write"] --> STAGE9["Stage 9: FinalDeliveryReport"]
    OPT -- No --> STAGE9
```

---

## 12. Complete Quality Lifecycle & Factory Workflow Integration

`SOFTWARE_QUALITY_DELIVERY_WORKFLOW_ID = "software_quality_delivery_v1"` extends Phase 3's `WorkflowEngine` and `WorkflowStateMachine` across 9 deterministic stages:

```mermaid
flowchart LR
    S1["1: implementation (developer_agent)"] --> S2["2: code_review (code_reviewer)"]
    S2 --> S3["3: qa_testing (qa_test_engineer)"]
    S3 --> S4["4: conditional_debugging (debugger_agent)"]
    S4 --> S5["5: remediation (developer_agent + Approval)"]
    S5 --> S6["6: re_review_retest (code_reviewer + qa_test_engineer)"]
    S6 --> S7["7: documentation (documentation_agent)"]
    S7 --> S8["8: documentation_approval (Human Gate)"]
    S8 --> S9["9: final_delivery (FinalDeliveryReport)"]
```

- When QA passes cleanly on Stage 3, Stages 4, 5, and 6 record explicit skip metadata (`debugging_skipped`, `remediation_skipped`, `retest_skipped`) without invoking unnecessary LLM calls.
- Disabled or unregistered specialists fail closed cleanly (`WorkflowError` via `AgentScheduler.verify_agent_eligible`).

---

## 13. Recovery & Bounded Retry Policies

- **Review Loop Bounds:** `max_review_cycles = 2` inside `QualityWorkflowCoordinator`.
- **QA/Debugger Remediation Bounds:** `max_qa_remediation_cycles = 2` (and max 3 diagnostic commands per debugging invocation).
- **Documentation Validation Retries:** `max_validation_retries = 1` inside `DocumentationManager`.
- **Crash / Restart Recovery:** Clean pauses (`WAITING_FOR_APPROVAL`, `PAUSED`) resume from exact persisted stage/approval records via `RecoveryManager` and `WorkflowEngine.resume_workflow`. In-flight interrupted executions (`status == "running"` in `agent_executions`) transition cleanly to `WorkflowStatus.RECOVERY_REQUIRED` requiring explicit `acknowledge_recovery(...)`.

---

## 14. Artifact Persistence (`ArtifactStore` in `~/.torq/studio.db`)

All Phase 6 outputs persist as immutable, SHA-256 checksummed, version-chained artifacts:
- `code_review_report` (`v1`, `v2`, `v3`, ...)
- `qa_test_plan` (`v1`, `v2`, ...)
- `qa_test_execution_report` (`v1`, `v2`, ...)
- `test_implementation_request`
- `debugging_report` (`v1`, `v2`, ...)
- `remediation_request` (`v1`, `v2`, ...)
- `documentation_package` (`v1`, `v2`, ...)
- `final_delivery_report`

---

## 15. Event Integration (`src/torq_studio/quality/events.py`)

All 31 Section 15 lifecycle event constants are defined and emitted cleanly via `WorkflowEventBus` with safe correlation IDs and scrubbed metadata (never exposing raw secrets, prompts, or chain-of-thought):
- `review.{started,completed,findings_created,changes_required,approved,rejected}`
- `qa.{plan_created,execution_started,execution_completed,tests_passed,tests_failed,execution_blocked}`
- `debugging.{started,evidence_collected,root_cause_identified,root_cause_unverified,remediation_proposed,completed}`
- `documentation.{started,generated,validation_completed,approval_pending,approved,completed}`
- `quality.{workflow_blocked,remediation_requested,remediation_approved,retest_started,retest_completed}`
- `delivery.{ready,completed}`

---

## 16. Security Boundaries Verified

- Verified read-only tool filtering & runtime denial of all mutation and host execution tools (`write_file`, `edit_file`, `delete_file`, `run_pytest`, `run_python_compile`) across all four Phase 6 specialists.
- Verified `PathGuard` containment blocks `E:\Aiver\TORQ CODE` and symlink/traversal escapes across `TestDiscoveryService`, `ReviewManager`, `DebuggingManager`, and `DocumentationManager`.
- Verified `CommandPolicy` + `SandboxRunner` block unallowlisted commands (`curl`, shell operators) and execute QA tests inside non-root network-disabled Docker containers (`torq-sandbox:latest`).
- Verified missing Docker daemon marks QA `BLOCKED` and halts workflow rather than issuing a false `PASSED`.

---

## 17. Tests & Verification Results

All checks ran cleanly on branch `studio/development` with Docker Desktop active after the final code edit:

| Check | Result |
| :--- | :--- |
| Phase 6 Suite (10 modules: 9 unit + live Docker SDLC integration) | **25 passed in 19.43s** (`0` failed, `0` skipped) |
| Full Suite (`tests/unit` + `tests/integration`, Phases 0–6 + Docker E2E) | **480 passed, 1 warning in 88.37s** (`0` failed, `0` skipped) |
| `ruff check` (`src/torq_studio` + Phase 6 tests) | **All checks passed!** (exit `0`) |
| `mypy src/torq_studio --follow-imports=silent` | **Success: no issues found in 87 source files** (exit `0`) |
| `python -m compileall -q src tests` | Passed cleanly (exit `0`) |
| `pip check` | **No broken requirements found.** (exit `0`) |
| UI JS `node --check` on extracted `src/torq_code/ui/index.html` `<script>` | Passed cleanly (exit `0`) |

---

## 18. Known Limitations

1. Live cloud LLM provider inference was mocked with deterministic scripted `ModelGateway` responses in unit and integration tests; real SQLite persistence, workspace file I/O, `PathGuard`, `CommandPolicy`, and Docker `torq-sandbox:latest` container test execution ran live end-to-end.
2. Parallel multi-agent scheduling, Git worktrees, and the Factory Workbench frontend UI redesign belong to Phases 8–9 and remain intentionally out of scope.

---

## 19. Handoff Readiness for Phase 7

TORQ STUDIO now contains all eight coordinated production specialists (`requirements_analyst`, `solution_architect`, `engineering_planner`, `developer_agent`, `code_reviewer`, `qa_test_engineer`, `debugger_agent`, `documentation_agent`) orchestrated sequentially with persisted approvals, immutable artifacts, failure diagnosis, bounded remediation, Docker QA verification, restart recovery, and `FinalDeliveryReport` generation—ready for Phase 7 authorization.
