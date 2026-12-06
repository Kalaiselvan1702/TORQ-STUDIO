# TORQ STUDIO — System Architecture

**Version:** `0.1.0`  
**Packages:** `src/torq_studio/` (Factory Runtime, SDLC & Workbench) + `src/torq_code/` (Gateway, Providers, Tools, Sandbox, Base UI Server)

---

## 1. High-Level System Architecture

```mermaid
flowchart TB
    User["Engineer / Operator (Browser & CLI)"]

    subgraph UI["Application & Presentation Layer"]
        WebUI["Factory Workbench UI + Agent Chat<br/>(src/torq_code/ui/index.html + src/torq_studio/ui/static/)"]
        API["FastAPI + Local Security Middleware<br/>(/api/studio/* REST & SSE + /api/* Legacy)"]
        CLI["Typer CLI (torq-studio & torq)"]
    end

    subgraph Orch["Deterministic Orchestration & SDLC Layer"]
        Service["FullSDLCFactoryService (workflows/service.py)"]
        Engine["WorkflowEngine + WorkflowStateMachine"]
        Approval["ApprovalManager (Human Governance Gates)"]
        Recovery["RecoveryManager & Failure Classifier"]
        EventBus["WorkflowEventBus (Broadcast + Persistence)"]
    end

    subgraph Runtime["Agent Runtime & 8 Specialists"]
        Registry["AgentRegistry (8 Specialist Definitions)"]
        Exec["AgentExecutor + BudgetTracker + OutputValidator"]
        Gov["ToolPermissionProfile & ToolAuthorizer (Read-Only)"]
        Specs["8 Specialists: Req · Arch · Plan · Dev · Review · QA · Debug · Docs"]
    end

    subgraph ExecIso["Execution, Quality & Concurrency Layer"]
        DevMgr["DeveloperExecutionManager (PathGuard · PatchValidator · ChangeManager · Snapshots)"]
        QualMgr["QualityWorkflowCoordinator (Review · QA · Debug · Remediation · Docs)"]
        ConcCtrl["ConcurrencyController (Leases · Heartbeats · FileOwnership · Worktrees · Merge)"]
        Sandbox["SandboxRunner -> DockerSandboxManager (torq-sandbox:latest, --network none)"]
    end

    subgraph Persist["Durable Storage Layer"]
        DB[("SQLite WAL FactoryStore (~/.torq/studio.db, Schema v2)")]
        ArtStore["ArtifactStore (SHA-256 Versioned JSON + Lineage)"]
        WT[("Isolated Git Worktrees (~/.torq/worktrees/)")]
        UserWS["Authorized Project Workspace"]
    end

    Gateway["ModelGateway (Gemini / Groq / Local Ollama)"]

    User --> WebUI --> API
    User --> CLI
    API --> Service
    CLI --> Service
    Service --> Engine
    Engine --> Approval
    Engine --> Recovery
    Engine --> EventBus
    Engine --> ConcCtrl
    Engine --> QualMgr
    Engine --> Exec
    Exec --> Registry
    Exec --> Gov
    Exec --> Specs
    Specs --> Gateway
    DevMgr --> Sandbox
    ConcCtrl --> DevMgr
    ConcCtrl --> WT
    ConcCtrl --> UserWS
    DevMgr --> UserWS
    Engine --> DB
    Service --> ArtStore
    ArtStore --> DB
    EventBus --> API
```

---

## 2. Eight-Agent Specialist Architecture & Capability Matrix

Every specialist agent inherits from `BaseAgent`, runs through `AgentExecutor` with clamped `ExecutionBudget`, validates strict JSON outputs via `OutputValidator`, and operates strictly under **read-only** `ToolPermissionProfile` (`read_only=True`, `allow_validation_tools=False`):

| Agent ID | Class | Input Schema | Output Schema | Budget (Iter / Tools / Wall / Ctx) |
|---|---|---|---|---|
| `requirements_analyst` | `RequirementsAnalystAgent` | `RequirementsAnalysisInput` | `RequirementsSpecification` | 6 / 12 / 240s / 48k |
| `solution_architect` | `SolutionArchitectAgent` | `ArchitectureDesignInput` | `ArchitectureSpecification` | 6 / 12 / 240s / 48k |
| `engineering_planner` | `EngineeringPlannerAgent` | `EngineeringPlanningInput` | `EngineeringPlan` | 6 / 12 / 240s / 48k |
| `developer_agent` | `DeveloperAgent` | `DeveloperTaskInput` | `DeveloperChangeProposal` | 5 / 12 / 240s / 48k |
| `code_reviewer` | `CodeReviewerAgent` | `CodeReviewInput` | `CodeReviewReport` | 6 / 12 / 240s / 48k |
| `qa_test_engineer` | `QAEngineerAgent` | `QATestInput` | `QATestProposal` | 6 / 12 / 240s / 48k |
| `debugger_agent` | `DebuggerAgent` | `DebuggingInput` | `DebuggingReport` | 6 / 12 / 240s / 48k |
| `documentation_agent` | `DocumentationAgent` | `DocumentationInput` | `DocumentationPackage` | 6 / 12 / 240s / 48k |

**Key Isolation Principle:** Even `DeveloperAgent` cannot directly write workspace files or run shell tools. It emits a typed `DeveloperChangeProposal`, which `DeveloperExecutionManager` validates through `PathGuard` + `PatchValidator`, stages via `SnapshotManager` + `ChangeManager`, and validates in an ephemeral Docker container.

---

## 3. Canonical Full SDLC Workflow (`full_sdlc_v1`)

```mermaid
flowchart LR
    S1["1. Requirements Analysis<br/>(Gate)"] --> S2["2. Architecture Design<br/>(Gate)"]
    S2 --> S3["3. Engineering Planning<br/>(Gate)"]
    S3 --> S4["4. Implementation<br/>(Sequential or Parallel Waves)"]
    S4 --> S5["5. Code Review"]
    S5 -->|"Approved"| S6["6. QA Planning & Docker Tests"]
    S5 -->|"Fixable Findings"| S8["8. Remediation (Gate + Dev)"]
    S6 -->|"Pass"| S10["10. Documentation & Verification"]
    S6 -->|"Actionable Failure"| S7["7. Debugging Analysis"]
    S7 --> S8
    S8 --> S9["9. Re-Review & QA Retest"]
    S9 -->|"Pass"| S10
    S10 --> S11["11. Documentation Approval<br/>(Gate)"]
    S11 --> S12["12. Final Delivery Report"]
```

Human approval gates enforce `expected_artifact_id` and `expected_artifact_version` optimistic checks (`HTTP 409` if stale) and pause downstream stages automatically on rejection or change request.

---

## 4. Database Design & Artifact Versioning (`FactoryStore` Schema v2)

`~/.torq/studio.db` runs in SQLite **WAL mode** (`PRAGMA journal_mode=WAL`, `PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout=5000`) with `BEGIN IMMEDIATE` write transactions guarded by an `RLock` and optimistic `version` checks on `WorkflowRun`.

- **v1 Tables (11):** `schema_migrations`, `projects`, `workflow_definitions`, `workflow_runs`, `workflow_stages`, `work_items`, `approvals`, `artifacts`, `artifact_versions`, `agent_executions`, `workflow_events`.
- **v2 Phase 8 Concurrency Tables (9):** `parallel_batches`, `execution_leases`, `worker_instances`, `worker_heartbeats`, `workspace_claims`, `worktree_records`, `integration_records`, `conflict_reports`, `resource_reservations`.
- **Total:** 20 tables, 35 indexes. Artifact payloads are immutable once written (`artifact_id` + `version`, SHA-256 `content_hash`), and revisions create incremented versions (`v2`, `v3`) linked via parent provenance edges (`ArtifactLineageService`).

---

## 5. Parallel Scheduling & Worktree Isolation

```mermaid
flowchart TB
    Plan["DAG Tasks (EngineeringPlan)"] --> Elig{"evaluate_parallel_eligibility"}
    Elig -->|"<=1 ready, non-Git, dirty tree, allow_studio_repo_root, or disabled"| Seq["Sequential Execution"]
    Elig -->|"Clean Git Repo & >=2 Independent Tasks"| Wave["Select Dependency-Safe Disjoint Wave"]
    Wave --> Leases["Acquire Lease + Fencing Token + FileOwnershipClaims"]
    Leases --> WT["Create Isolated Worktrees (~/.torq/worktrees/...)"]
    WT --> Pool["BoundedExecutionPool (Workers + Heartbeats)"]
    Pool --> Conflict{"ConflictDetector (Paths & User Tree SHA-256)"}
    Conflict -->|"Conflict"| Block["Block Integration (ConflictReport + Recovery)"]
    Conflict -->|"Clean"| Merge["MergeCoordinator -> Integration Worktree + ChangeManager -> User Workspace"]
```

---

## 6. Security Boundaries

1. **Filesystem:** `PathGuard` blocks traversal (`..`), UNC/drive/ADS syntax, percent-encoded escapes, symlinks/NTFS junctions, hidden dirs, `.env`/secret files, and out-of-scope extension writes.
2. **Commands:** `CommandPolicy` validates strict `(executable, arguments[])` tuples, rejecting shells (`powershell`, `cmd`, `bash`, `sh`), package installers (`pip`, `uv`), `git push`/`commit`, shell metacharacters, and embedded secret tokens.
3. **Docker Sandbox:** `DockerSandboxManager` enforces `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--user 1000:1000`, `--network none`, memory/CPU/PID bounds, and copies workspaces to disposable snapshots excluding `.env` and `.git`.
4. **UI/API:** `local_api_security_middleware` enforces trusted localhost `Host`/`Origin` headers and `X-TORQ-Token` verification on REST and SSE endpoints; frontend rendering escapes HTML and sanitizes markdown with local `DOMPurify` + `marked`.
