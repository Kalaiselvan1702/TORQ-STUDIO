# TORQ STUDIO — Project 2 Technical Report

**Title:** TORQ STUDIO — Local-First Agentic Software Factory with Deterministic Orchestration, Isolated Sandboxing, and Controlled Parallelism  
**Programme:** AIVER Mentorship Programme — Project 2  
**Version:** `0.1.0` (`studio/development`)  
**Repository:** `https://github.com/Kalaiselvan1702/TORQ-STUDIO.git`  

---

## 1. Abstract

TORQ STUDIO extends the local-first single-agent coding assistant inherited from TORQ CODE into a governed, multi-specialist **Agentic Software Factory**. Eight domain specialists (`requirements_analyst`, `solution_architect`, `engineering_planner`, `developer_agent`, `code_reviewer`, `qa_test_engineer`, `debugger_agent`, and `documentation_agent`) collaborate exclusively through schema-validated, SHA-256 content-hashed versioned artifacts coordinated by a deterministic 12-stage Software Development Lifecycle (`full_sdlc_v1`). All LLM agents remain read-only; workspace edits execute through `PathGuard`, `PatchValidator`, snapshot rollback, and `ChangeManager`, while untrusted tests run inside disposable, network-disabled (`--network none`) non-root Docker containers. When concurrent independent tasks operate on a clean Git repository, isolated Git worktrees, SQLite leases with monotonic fencing tokens, file ownership claims, and conservative merge conflict blocking prevent shared-directory corruption. End-to-end verification across Python `3.13.12` and live Docker Engine `29.8.2` passes `515` automated tests (`493` unit + `22` integration), full static checks, clean isolated wheel installation, and cross-viewport live browser testing with zero console errors.

---

## 2. Introduction

Modern AI coding assistants accelerate small localized edits, yet struggle on multi-phase engineering projects where requirements must precede design, architecture must constrain implementation plans, code review and test verification must gate release readiness, and failures must trigger structured debugging rather than blind retries. TORQ STUDIO solves these gaps by wrapping LLM inference behind an explicit software engineering governance engine.

---

## 3. Problem Statement

Ad-hoc single-agent chat workflows suffer from five structural weaknesses:
1. Unverified progression from brief to code without approved specifications or DAG validation.
2. Direct exposure of host shell/write primitives to probabilistic model outputs.
3. Missing pause/resume/crash-recovery persistence across long multi-stage pipelines.
4. Race conditions and partial overwrites when executing multiple autonomous coding tasks concurrently.
5. Lack of offline-capable, traceable visibility into diffs, test outputs, artifact lineage, and approval gates.

---

## 4. Objectives

1. Construct an immutable contract-driven `AgentRuntime` enforcing least-privilege read-only tool permissions and clamped execution budgets.
2. Persist all workflows, stages, approvals, artifacts, leases, and audit events in WAL-mode SQLite (`~/.torq/studio.db`).
3. Implement all eight specialist roles and wire them into a resumable `full_sdlc_v1` pipeline with conditional debugging and remediation.
4. Enforce fail-closed workspace path confinement and isolated `--network none` Docker validation.
5. Deliver bounded parallel developer execution across isolated Git worktrees without sharing writable directories.
6. Provide an integrated, zero-CDN **Factory Workbench** UI backed by REST and live SSE streams.

---

## 5. Scope

- **In Scope:** Sequential & bounded parallel SDLC execution on local workstations, Windows/POSIX local workspaces, SQLite WAL storage + online backup, local Docker sandbox execution, Gemini/Groq/Ollama inference routing with default-off cloud consent, CLI (`torq-studio` + `torq`), and localhost Factory Workbench UI.
- **Out of Scope:** Remote Kubernetes clusters, multi-user RBAC, autonomous `git push` / PR merges, or unrestricted host shell execution.

---

## 6. Existing System Limitations (Inherited Foundation)

The inherited `src/torq_code/` system provided single-session Ask/Plan/Agent chat, `ModelGateway` failover, 17-tool registry, manifest snapshots, and ephemeral Docker runner, but lacked:
- Role separation across SDLC phases,
- Formal workflow graph persistence and human approval gates,
- Schema-validated inter-agent artifact provenance,
- Concurrency leases, isolated worktree integration, and conflict detection, and
- Multi-view factory observability in the UI.

---

## 7. Proposed System

TORQ STUDIO preserves `src/torq_code/`'s proven model gateway, Docker manager, snapshot engine, and localhost security middleware while layering `src/torq_studio/` cleanly atop it through modular subpackages: `runtime`, `agents`, `orchestration`, `persistence`, `development`, `quality`, `concurrency`, `workflows`, and `ui`.

---

## 8. Technical Architecture

```mermaid
flowchart LR
    UI["Factory Workbench + CLI"] --> API["/api/studio/* + SSE"]
    API --> SVC["FullSDLCFactoryService"]
    SVC --> ENG["WorkflowEngine & StateMachine"]
    ENG --> RT["AgentExecutor (8 Read-Only Specialists)"]
    ENG --> CONC["ConcurrencyController (Worktrees + Leases + Merge)"]
    ENG --> DEV["DeveloperExecutionManager (PathGuard + ChangeManager)"]
    ENG --> QUAL["Review · QA · Debug · Docs Coordinators"]
    DEV --> SBX["DockerSandboxManager (--network none)"]
    QUAL --> SBX
    ENG --> DB[("FactoryStore WAL SQLite v2 + ArtifactStore")]
```

---

## 9. Agent Roles

All 8 specialists (`RequirementsAnalystAgent`, `SolutionArchitectAgent`, `EngineeringPlannerAgent`, `DeveloperAgent`, `CodeReviewerAgent`, `QAEngineerAgent`, `DebuggerAgent`, `DocumentationAgent`) inherit from `BaseAgent`, validate inputs/outputs with Pydantic v2, and bind strictly to read-only `ToolPermissionProfile` definitions.

---

## 10. Model Orchestration

`ModelGateway` routes completions across `gemini` (`google-genai`), `groq` (`groq`), and local `ollama`, enforcing `ALLOW_CLOUD_INFERENCE=false` and `ALLOW_CLOUD_CODE_CONTEXT=false` privacy defaults, circuit breaking, and provider availability checks without triggering paid calls on startup or diagnostics.

---

## 11. Workflow Engine

`WorkflowStateMachine` and `WorkflowEngine` govern 12 sequential stages in `full_sdlc_v1`: Requirements Analysis (+ gate), Architecture Design (+ gate), Engineering Planning (+ gate), Implementation (sequential or bounded parallel waves), Code Review, QA Planning & Docker Execution, Conditional Debugging, Remediation (+ gate + Dev), Re-Review & QA Retest, Documentation, Documentation Approval (+ gate), and `FinalDeliveryReport`. Startup recovery (`RecoveryManager`) surfaces interrupted runs safely rather than blindly replaying partially completed side effects.

---

## 12. Safe Code Execution

1. `DeveloperAgent` emits structured `DeveloperChangeProposal` changesets and `StructuredCommandRequest` proposals.
2. `PathGuard` rejects traversal (`..`), UNC/drive/ADS paths, symlinks, NTFS junctions, hidden files, and `.env`/secret paths.
3. `PatchValidator` checks SHA-256 baseline match (TOCTOU guard) and allowed extensions/scope.
4. `SnapshotManager` + `ChangeManager` apply changes atomically with rollback support.
5. `CommandPolicy` enforces argv-only allowlists (`python`, `pytest`, `ruff`, `mypy`, `node`, `npm`, `npx`, `git status/diff`) blocking shells (`powershell`, `bash`), installers (`pip`, `uv`), and git mutations.
6. `SandboxRunner` executes inside ephemeral `torq-sandbox:latest` containers with `--network none`, `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--user 1000:1000`, CPU/memory/PID/timeout caps, and zero `.env`/`.git` snapshot copies.

---

## 13. Quality Assurance & Delivery

`ReviewManager`, `QAManager`, `DebuggingManager`, `RemediationManager`, `DocumentationManager`, and `QualityWorkflowCoordinator` run evidence-backed code reviews, discover/execute test suites in Docker, classify failure actionability before conditionally invoking `DebuggerAgent`, enforce remediation approvals, validate generated markdown docs against real workspace paths/commands, and emit `FinalDeliveryReport`.

---

## 14. Parallel Development

`ConcurrencyController` coordinates dependency waves (`DependencyAwareParallelScheduler`), `ExecutionLeaseManager` (monotonic `lease_generation` fencing tokens), `WorkerHeartbeatRunner`, `ResourceManager`, `FileOwnershipManager` (READ/WRITE claims), `WorktreeManager` (`~/.torq/worktrees/` mirror + per-task branches), `ConflictDetector`, and `MergeCoordinator`. Non-Git trees, dirty working trees, or `<= 1` independent tasks fall back safely to sequential execution.

---

## 15. Persistence

`FactoryStore` maintains 20 WAL-mode SQLite tables (Schema v2, 35 indexes) with `PRAGMA foreign_keys=ON`, `busy_timeout=5000`, `BEGIN IMMEDIATE` write locks, optimistic workflow `version` checks, rollback-safe migrations (`v1 -> v2`), and verified online backup (`create_consistent_backup`). `ArtifactStore` stores immutable SHA-256 content-hashed artifact versions and lineage edges (`ArtifactLineageService`).

---

## 16. User Interface

The Phase 9 **Factory Workbench** transforms [index.html](file:///E:/Aiver/TORQ%20STUDIO/src/torq_code/ui/index.html) and `src/torq_studio/ui/static/` into a cohesive dark-graphite IDE spanning 11 routes (`Overview`, `Projects`, `Project Workbench`, `Workflows`, `Agents`, `Approvals`, `Artifacts`, `Execution Monitor`, `Activity Timeline`, `Settings`, and preserved `Agent Chat`), backed by `/api/studio/*` endpoints, live SSE event streaming, unified/split diff views, and responsive SVG DAGs—100% locally bundled with zero external CDNs.

---

## 17. Security

Backend routes enforce `local_api_security_middleware` (`127.0.0.1`/`localhost` `Host` and `Origin` checks, `X-TORQ-Token` on REST and SSE endpoints), `_safe_id` input validation, secret scrubbing in logs/errors/DB JSON, DOMPurify HTML sanitization, and backend permission checks that never rely on UI hiding.

---

## 18. Testing Methodology

Verification combines isolated unit tests (`493`), live-Docker/Git integration suites (`22`), schema `v1 -> v2` + interrupted-migration rollback checks, live Docker container build/flag inspection, multi-workload parallel benchmarks, clean wheel installation into a fresh isolated virtualenv, and live Playwright headless browser verification across desktop (`1440x900`, `1280x800`), tablet (`768x1024`), and mobile (`390x844`) viewports.

---

## 19. Results

- **Full Test Battery (Live Docker `29.8.2`):** **`515 passed, 0 failed, 0 skipped`** in `156.73s` (`493` unit + `22` integration).
- **Static Checks:** `ruff`, `mypy` (`111` files), `compileall`, `pip check`, and JS `node --check` all passed with `0` errors.
- **Parallel Benchmark Findings:** On 4 fast (`< 2s`) tasks, sequential (`5.768 s`) outperformed parallel (`10.371 s`, `peak=2`) due to ~3.77s Git worktree + batch merge setup; on 4 heavier (`2.0 s` inference delay) tasks, parallel (`13.621 s`, `peak=2`) outperformed sequential (`14.696 s`); dependency-chained tasks (`8.305 s`) cleanly fell back to sequential (`worktree_setup=0.0 ms`).
- **Live Browser & Packaging:** `torq_studio-0.1.0-py3-none-any.whl` installed and booted cleanly in a standalone virtualenv (`CLEAN_WHEEL_E2E_OK`); browser verification observed `0` console errors and `0` failed API calls across 50 requests.

---

## 20. Limitations

See [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md): automated SDLC tests use mocked `ModelGateway` completions for deterministic reproducibility; live LLM quality requires valid provider credentials or Ollama; Windows Docker Desktop bind mounts emulate POSIX permissions over NTFS snapshot copies; parallel execution requires a clean Git repository with `HEAD`.

---

## 21. Future Enhancements

- Live cloud/local LLM benchmark telemetry harness across multiple model tiers.
- Configurable SQLite event/artifact retention & archival pruning policy.
- Optional streaming sandbox console viewer and multi-workspace concurrency dashboard filters.

---

## 22. Conclusion

TORQ STUDIO fulfills Project 2 objectives as a hardened, auditable, local-first Agentic Software Factory uniting structured specialist collaboration, human governance, isolated sandbox validation, controlled Git worktree parallelism, and live IDE observability inside a single reproducible Python package.
