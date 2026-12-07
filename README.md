# TORQ STUDIO — Local-First Agentic Software Factory

**TORQ STUDIO** (AIVER Mentorship Programme — Project 2) extends the single-agent coding foundation inherited from TORQ CODE into a reproducible, human-governed, local-first **Agentic Software Factory** with an integrated engineering Factory Workbench UI.

**Current Status:** Phases 0–10 Complete (`torq-studio` v0.1.0, branch `studio/development`).

---

## Core Architecture & Capabilities

TORQ STUDIO coordinates **8 structured specialist agents** through a deterministic workflow engine, immutable artifact persistence, human approval gates, isolated Docker validation sandboxes, and controlled multi-agent Git worktree parallelism:

1. **Requirements Analyst** (`requirements_analyst`) -> `RequirementsSpecification`
2. **Solution Architect** (`solution_architect`) -> `ArchitectureSpecification`
3. **Engineering Planner** (`engineering_planner`) -> `EngineeringPlan` (DAG validated)
4. **Developer Agent** (`developer_agent`) -> `DeveloperChangeProposal` -> `PatchValidator` -> `ChangeManager` -> `SnapshotManager` -> `DockerSandboxManager`
5. **Code Reviewer** (`code_reviewer`) -> `CodeReviewReport`
6. **QA / Test Engineer** (`qa_test_engineer`) -> `QATestProposal` + live Docker sandbox execution (`QATestExecutionReport`)
7. **Debugger Agent** (`debugger_agent`) -> `DebuggingReport` (conditional remediation routing)
8. **Documentation Agent** (`documentation_agent`) -> `DocumentationPackage` + `FinalDeliveryReport`

---

## Package Structure

| Package | Responsibility |
|---|---|
| `src/torq_studio/runtime/` | `BaseAgent`, `AgentRegistry`, `AgentExecutor`, `ToolAuthorizer`, `ExecutionBudget`, `AgentContextBuilder`, `OutputValidator` |
| `src/torq_studio/agents/` | Production specialist agents (`requirements_analyst`, `solution_architect`, `engineering_planner`, `developer_agent`, `code_reviewer`, `qa_test_engineer`, `debugger_agent`, `documentation_agent`) |
| `src/torq_studio/orchestration/` | `FactoryOrchestrator`, `WorkflowEngine`, `WorkflowStateMachine`, `ApprovalManager`, `TaskDependencyResolver`, `RecoveryManager`, `WorkflowEventBus` |
| `src/torq_studio/persistence/` | WAL SQLite `FactoryStore` (`~/.torq/studio.db`, Schema v3) & SHA-256 versioned `ArtifactStore` |
| `src/torq_studio/development/` | `WorkspacePolicy`, `PathGuard`, `WorkspaceReader`, `PatchValidator`, `ChangeManager`, `CommandPolicy`, `SandboxRunner`, `DeveloperExecutionManager`, `WorktreeManager`, `FileOwnershipManager`, `ConflictDetector`, `MergeCoordinator` |
| `src/torq_studio/quality/` | `ReviewManager`, `QAManager`, `DebuggingManager`, `RemediationManager`, `DocumentationManager`, `QualityWorkflowCoordinator`, `FullSDLCFactory` composition |
| `src/torq_studio/concurrency/` | `ConcurrencyController`, `ConcurrencyPolicy`, `ResourceManager`, `ExecutionLeaseManager`, `WorkerHeartbeatRunner`, `BoundedExecutionPool`, `DependencyAwareParallelScheduler`, `ConcurrencyRecoveryService` |
| `src/torq_studio/workflows/` | `FullSDLCFactoryService`, `ArtifactLineageService`, failure classification, `full_sdlc_v1` workflow contracts |
| `src/torq_studio/ui/` | `/api/studio/*` FastAPI router, `StudioWorkbenchService`, SSE `/api/studio/events/stream`, offline Factory Workbench HTML/CSS/JS assets (`/studio-assets/*`) |
| `src/torq_code/` | Inherited `ModelGateway` (Groq primary / Gemini secondary / Ollama local), `ToolRegistry`, `DockerSandboxManager`, `WorkspaceSnapshotManager`, `local_api_security_middleware`, Ask/Plan/Agent chat UI, and `torq` compatibility CLI |

---

## Quick Start (Windows / Python >= 3.11)

```powershell
# 1. Create and activate virtual environment
python -m venv .venv
.\.venv\Scripts\activate

# 2. Install TORQ STUDIO
pip install -e ".[dev]"

# 3. Build hardened Docker sandbox image (requires Docker Desktop)
docker build -f docker/sandbox.Dockerfile -t torq-sandbox:latest .

# 4. Run system diagnostics (no paid external API calls made)
torq-studio doctor

# 5. Launch the Factory Workbench UI
torq-studio ui --workspace path\to\project --port 8000 --open
```

Legacy single-agent CLI compatibility (`torq --help`, `torq run`, `torq ask`, `torq plan`, `torq chat`, `torq ui`) remains intact.

---

## Security Highlights

- **Strict Agent Read-Only Boundaries:** All 8 LLM specialist agents run with read-only workspace inspection profiles (`read_only=True`, `allow_validation_tools=False`). Host writes and command executions are exclusively gated by `PathGuard`, `PatchValidator`, `ChangeManager`, `CommandPolicy`, and `SandboxRunner`.
- **Hardened Disposable Docker Sandbox:** `torq-sandbox:latest` enforces `--network none`, `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--user 1000:1000`, memory/CPU/PID bounds, and explicit environment allowlisting with zero `.env`/`.git` snapshot copies or host Docker socket mounts.
- **Git Worktree Parallel Isolation:** Concurrent tasks run in isolated worktrees under `~/.torq/worktrees/` guarded by monotonic lease fencing tokens and conservative `ConflictDetector` checks—multiple agents never share one writable project directory.
- **UI & API Protection:** `local_api_security_middleware` enforces trusted localhost `Host`/`Origin` checks, `X-TORQ-Token` authentication, DOMPurify HTML sanitization, scrubbed JSON errors, and zero external CDNs.

---

## Submission Documentation (`docs/submission/`)

- [Project Overview](docs/submission/PROJECT_OVERVIEW.md)
- [System Architecture](docs/submission/SYSTEM_ARCHITECTURE.md)
- [Installation & Setup Guide](docs/submission/INSTALLATION_AND_SETUP.md)
- [User Guide](docs/submission/USER_GUIDE.md)
- [Technical Report](docs/submission/TECHNICAL_REPORT.md)
- [Test & Verification Report](docs/submission/TEST_AND_VERIFICATION_REPORT.md)
- [Demonstration Script](docs/submission/DEMONSTRATION_SCRIPT.md)
- [Known Limitations](docs/submission/KNOWN_LIMITATIONS.md)
- [Release Notes](RELEASE_NOTES.md), [Phase 10 Hardening Report](docs/studio/PHASE_10_IMPLEMENTATION_REPORT.md) & [Provider & Execution Reliability Report](docs/studio/PROVIDER_AND_EXECUTION_RELIABILITY_REPORT.md)

Historical Project 1 documentation is preserved under `docs/archive/project1/`.
