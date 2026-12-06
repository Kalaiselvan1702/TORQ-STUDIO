# TORQ STUDIO — Proposed Package & Persistence Structure

**Phase:** Phase 0 — Architectural Alignment  
**Approved by:** Decisions 1, 3, 4, and 5

---

## 1. Dual-Package Modular Monolith Layout (Decision 1)

`src/torq_code/` remains intact as the proven Project 1 infrastructure layer (gateway, providers, 17-tool registry, Docker sandbox, workspace confinement, snapshots, SSE broadcaster, and base FastAPI/UI shell). New Project 2 subsystems are introduced cleanly under `src/torq_studio/`:

```text
src/
├── torq_code/                      # Inherited Project 1 infrastructure layer (RETAINED)
│   ├── agent/                      # Legacy single-agent controller, events, memory, constraints, checkpoints
│   ├── gateway/                    # ModelGateway, ModelRegistry, CircuitBreaker, ErrorClassifier
│   ├── providers/                  # Gemini, Groq, Ollama adapters & OllamaRuntimeManager
│   ├── tools/                      # ToolRegistry & 17 permission-classified tools
│   ├── execution/                  # DockerSandboxManager, DockerHealthManager, process helpers
│   ├── workspace/                  # Path confinement, secret filters, Manifest v2 snapshots, watcher
│   ├── config/                     # Base Pydantic Settings
│   ├── ui/                         # FastAPI shell, SQLiteSessionStore, offline index.html & vendor assets
│   └── cli/                        # Base Typer CLI
│
└── torq_studio/                    # Project 2 Agentic Software Factory layer (Phases 1–10)
    ├── __init__.py                 # Studio version & public exports (Phase 1)
    ├── config.py                   # StudioSettings extending/composing Settings (Phase 1)
    ├── errors.py                   # StudioError, OrchestrationError, ArtifactValidationError (Phase 1)
    ├── logging.py                  # Structured Studio logging setup (Phase 1)
    │
    ├── runtime/                    # Phase 2: Agent Runtime & Contracts
    │   ├── contracts.py            # AgentDefinition, AgentInvocation, AgentExecutionResult, ToolPermissionProfile, ExecutionBudget
    │   ├── registry.py             # AgentRegistry
    │   ├── base_agent.py           # BaseAgent execution abstraction
    │   ├── context_builder.py      # AgentContextBuilder (artifact-driven context assembly)
    │   ├── validator.py            # Pydantic output schema validator & bounded repair
    │   └── executor.py             # Runtime adapter over ModelGateway & ToolRegistry
    │
    ├── persistence/                # Phase 3: Durable Factory State
    │   ├── factory_store.py        # SQLite WAL store at ~/.torq/studio.db (workflows, stages, executions, approvals)
    │   └── artifact_store.py       # Immutable versioned artifact storage + workspace .torq/artifacts/ export
    │
    ├── orchestration/              # Phase 3 & Phase 8: Deterministic Workflow Control
    │   ├── models.py               # WorkflowStatus, StageStatus, ApprovalStatus
    │   ├── state_machine.py        # WorkflowStateMachine (explicit legal transitions)
    │   ├── dependency_resolver.py  # WorkItem DAG cycle check & topological scheduling
    │   ├── approval_manager.py     # Approve / Reject with feedback / Request changes (new version)
    │   ├── scheduler.py            # Sequential (Phase 3/7) & conflict-aware parallel (Phase 8) scheduler
    │   ├── workflow_engine.py      # Execution loop, pause/resume, bounded retry, recovery
    │   └── orchestrator.py         # FactoryOrchestrator (single entry point; no agent bypass)
    │
    ├── artifacts/                  # Phases 4–7: Typed SDLC Schemas
    │   ├── planning.py             # ProjectBrief, RequirementsSpecification, ArchitectureSpecification, ADR, EngineeringWorkPlan, WorkItem
    │   ├── development.py          # ImplementationReport, ChangedFileSummary
    │   ├── quality.py              # CodeReviewReport, TestPlan, QualityAssuranceReport, DefectResolutionReport, DocumentationPackage
    │   └── delivery.py             # DeliveryBundle
    │
    ├── agents/                     # Phases 4–6: The 8 Specialist Agents
    │   ├── requirements_analyst.py
    │   ├── solution_architect.py
    │   ├── engineering_planner.py
    │   ├── developer.py
    │   ├── code_reviewer.py        # Strictly read-only ToolPermissionProfile
    │   ├── qa_engineer.py          # Docker-enforced Python test execution (Decision 5)
    │   ├── debugger.py             # Bounded repair + regression tests
    │   └── documentation.py
    │
    ├── workspace/                  # Phases 5 & 8: Multi-Task Workspace Isolation
    │   ├── task_workspace.py       # Task-scoped snapshot wrapper & diff extraction (Phase 5)
    │   ├── ownership.py            # FileOwnershipManager & overlap/conflict detector (Phase 8)
    │   ├── worktree_manager.py     # Git worktree / snapshot isolation (Phase 8)
    │   └── integrator.py           # Atomic patch merge & rollback (Phase 8)
    │
    ├── workflows/                  # Phase 7: End-to-End SDLC Pipeline Definition
    │   └── sdlc_pipeline.py
    │
    ├── api/                        # Phases 7 & 9: FastAPI Factory Routers
    │   └── factory_routes.py
    │
    └── ui/                         # Phase 9: Incremental Workbench JS Extensions
        └── static/factory_workbench.js
```

---

## 2. Persistence & Artifact Separation (Decision 3 & Decision 4)

- **Global Session Database (Inherited):** `~/.torq/sessions.db` (TORQ CODE chat sessions — untouched).
- **Global Studio Database (New):** `~/.torq/studio.db` (SQLite WAL mode with `scrub_secrets()` applied to all persisted payloads; stores workflows, stages, work items, immutable artifact versions, approval decisions/feedback, and agent execution records indexed by `workspace_root`).
- **Workspace Export Directory:** `<workspace_root>/.torq/artifacts/<workflow_id>/` (gitignored via `.torq/`) for exported Markdown/JSON deliverables and `DeliveryBundle` outputs.
- **Artifact Versioning Invariant:** Approvals (`Approve`, `Reject with feedback`, `Request changes`) never overwrite prior artifact versions; revisions increment `version` (`v1`, `v2`, ...) while preserving immutable history.
