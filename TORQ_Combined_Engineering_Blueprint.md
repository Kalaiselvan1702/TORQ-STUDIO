# TORQ — Combined Engineering Blueprint

**Products:** TORQ CODE and TORQ STUDIO  
**Category:** Agentic AI · Autonomous Software Engineering  
**Document type:** Combined Product Requirements, SRS, System Design, Architecture, Technology Decision Record, Delivery Plan and Test Strategy  
**Status:** Proposed baseline for implementation  
**Version:** 1.0  
**Date:** 18 November 2026  
**Operating constraint:** ₹0 additional spend; local-first development  

---

## Document purpose

This file is the shared source of truth for planning and implementing the two TORQ products. It combines the material normally split across a Product Requirements Document (PRD), Software Requirements Specification (SRS), System Design Document (SDD), architecture decision records, security plan, implementation roadmap and test plan.

It is intentionally an engineering baseline, not a claim that every component has already been implemented. Technology versions, model behaviour, compatibility and performance must be checked in the actual development environment before being locked.

## Contents

1. [Executive summary](#1-executive-summary)
2. [Product vision and boundaries](#2-product-vision-and-boundaries)
3. [Problem statement, goals and non-goals](#3-problem-statement-goals-and-non-goals)
4. [Users and core use cases](#4-users-and-core-use-cases)
5. [System context and overall architecture](#5-system-context-and-overall-architecture)
6. [Technology stack and decisions](#6-technology-stack-and-decisions)
7. [AI model strategy](#7-ai-model-strategy)
8. [TORQ CODE — detailed design](#8-torq-code--detailed-design)
9. [TORQ STUDIO — detailed design](#9-torq-studio--detailed-design)
10. [End-to-end workflows](#10-end-to-end-workflows)
11. [Software Requirements Specification](#11-software-requirements-specification)
12. [Data architecture](#12-data-architecture)
13. [API and interface design](#13-api-and-interface-design)
14. [Security, safety and governance](#14-security-safety-and-governance)
15. [Testing and evaluation strategy](#15-testing-and-evaluation-strategy)
16. [Performance and resource strategy](#16-performance-and-resource-strategy)
17. [Development, packaging and deployment](#17-development-packaging-and-deployment)
18. [Implementation roadmap](#18-implementation-roadmap)
19. [Risks, limitations and mitigations](#19-risks-limitations-and-mitigations)
20. [Deliverables and acceptance criteria](#20-deliverables-and-acceptance-criteria)
21. [Demonstration and technical-report plan](#21-demonstration-and-technical-report-plan)
22. [Architecture decisions summary](#22-architecture-decisions-summary)
23. [Glossary](#23-glossary)
24. [Technical references](#24-technical-references)

---

# 1. Executive summary

TORQ is an agentic engineering ecosystem made up of two related but independently demonstrable products.

| Product | Primary purpose | Core system pattern | Main output |
|---|---|---|---|
| **TORQ CODE** | Help an individual developer complete coding tasks using an AI agent that can inspect, edit and test a real workspace | Single-agent, model-directed execution loop with controlled tools | Working code changes, test evidence and a task report |
| **TORQ STUDIO** | Coordinate a software project across multiple specialised AI roles and explicit quality gates | Stateful multi-agent workflow / software factory | Requirements, architecture, task plan, implementation, test evidence, review and documentation artifacts |

TORQ CODE is the execution foundation. TORQ STUDIO is the lifecycle orchestration layer that reuses the coding capability and safe tool infrastructure established in TORQ CODE.

### 1.1 Key architectural principle

Do not build TORQ STUDIO as a collection of independent chatbots. It must be a controlled, stateful workflow in which agents exchange validated artifacts, the orchestrator determines which stage runs next, tools perform deterministic operations, and humans approve high-impact decisions.

### 1.2 Recommended engineering approach

- Build TORQ CODE first using Python, Ollama, Pydantic, a custom tool registry and a custom agent loop.
- Use structured JSON actions as the initial action protocol. Validate every action before dispatching it to a tool.
- Keep file access and command execution inside a restricted workspace boundary.
- Add real test execution and observation feedback before building a polished interface.
- Build TORQ STUDIO on top of the proven execution layer, using LangGraph for multi-agent workflow state, checkpoints and human approval pauses.
- Use FastAPI for the local backend, React + TypeScript + Vite for the frontend, and local PostgreSQL for durable project/run data.
- Keep model inference local through Ollama as the default. Do not make any paid API, cloud platform or hosted database a runtime dependency.

### 1.3 What success looks like

A user can provide a software task. TORQ CODE can inspect a real repository, decide which permitted tools to use, make changes, run actual tests, react to real errors and report exactly what happened. TORQ STUDIO can take a larger project brief, create reviewable requirements and architecture, split the work into dependent tasks, coordinate implementation and testing, pause for approvals, recover from interruptions and produce a traceable delivery package.

---

# 2. Product vision and boundaries

## 2.1 Parent ecosystem

**TORQ** is the umbrella identity for an agentic engineering ecosystem. TORQ is a brand name; this design does not force an acronym expansion onto it.

## 2.2 TORQ CODE

**Positioning:** A local-first autonomous AI coding agent for individual developers.

TORQ CODE accepts natural-language development requests and works directly with a developer-approved workspace. It combines model reasoning with deterministic tools for repository inspection, search, file changes, static checks and test execution.

It should behave like a careful junior software engineer operating under explicit permissions—not like an unrestricted shell process and not like a chatbot that merely prints code snippets.

## 2.3 TORQ STUDIO

**Positioning:** A multi-agent software engineering workspace that coordinates the software development lifecycle.

TORQ STUDIO accepts an idea, project brief or requirements input and manages a workflow involving:

1. Requirements analysis
2. Requirements validation and approval
3. System architecture and design
4. Work breakdown and dependency planning
5. Implementation
6. Testing
7. Debugging and repair
8. Code review and security checks
9. Documentation
10. Final delivery and traceability

Agents have specialised responsibilities, prompts, tool permissions and output schemas. They may use the same underlying local model; separate agents do not require separate models.

## 2.4 Product boundary

| Capability | TORQ CODE | TORQ STUDIO |
|---|---:|---:|
| Understand a developer task | Yes | Yes, at project/requirement level |
| Inspect files and repository | Yes | Through shared workspace services |
| Plan code changes | Yes | Yes, with architecture and task decomposition |
| Edit files | Yes | Through TORQ CODE execution capability |
| Run tests | Yes | Yes, as part of QA workflow |
| Iterate after failures | Yes | Yes, through bounded debugging cycles |
| Requirements and SRS generation | Optional task artifact | Core capability |
| Architecture and design artifacts | Limited task-level explanation | Core capability |
| Multi-agent coordination | No; one agent loop | Yes |
| Workflow checkpoint/resume | Simple run-state persistence | Core capability |
| Cross-agent approvals and handoffs | No | Yes |
| Project dashboard and artifact management | CLI first | Core capability |

## 2.5 Shared foundation

The products should share stable interfaces and reusable modules where practical:

- LLM provider interface
- Model configuration and health checks
- Tool contracts and validation conventions
- Workspace and path security
- Controlled execution service
- Event and audit-log schema
- Artifact metadata conventions
- Test execution/result normalization

Do not force both products into one tightly coupled codebase if this makes their release and testing harder. The preferred end state is a shared Python package or internal library consumed by separate product applications.

---

# 3. Problem statement, goals and non-goals

## 3.1 Problem statement

Current coding assistants can generate code, but a reliable autonomous engineering workflow requires more than text generation. It needs workspace context, explicit action contracts, tool execution, feedback, safety policies, bounded retries and proof that the work was tested.

Large software tasks also involve multiple disciplines. Requirements, architecture, coding, QA and documentation are connected but distinct responsibilities. A single prompt or unstructured group of agents can lose context, contradict decisions or report work that was never verified.

TORQ addresses these two levels:

- TORQ CODE turns an individual development task into controlled, verifiable code changes.
- TORQ STUDIO turns a larger project brief into a structured, traceable engineering workflow.

## 3.2 Goals

### TORQ CODE goals

- G-CODE-01: Accept natural-language coding tasks.
- G-CODE-02: Understand the selected repository/workspace before modifying it.
- G-CODE-03: Generate a plan and select tools dynamically.
- G-CODE-04: Apply changes through validated tools, not arbitrary model-generated code execution.
- G-CODE-05: Run approved checks and tests and capture real results.
- G-CODE-06: Use actual tool observations to guide subsequent model decisions.
- G-CODE-07: Keep execution bounded, observable and recoverable.
- G-CODE-08: Protect files outside the approved workspace and prevent secret disclosure.

### TORQ STUDIO goals

- G-STUDIO-01: Turn user briefs into structured, reviewable requirements.
- G-STUDIO-02: Produce architecture and design artifacts linked to requirements.
- G-STUDIO-03: Create tasks with dependencies and acceptance criteria.
- G-STUDIO-04: Coordinate specialised agents through a stateful workflow.
- G-STUDIO-05: Reuse TORQ CODE for implementation and code-level tool operations.
- G-STUDIO-06: Execute QA and bounded repair loops based on actual test outputs.
- G-STUDIO-07: Require human approval at defined decision and risk boundaries.
- G-STUDIO-08: Persist run state, artifacts, approvals and execution history.
- G-STUDIO-09: Produce an auditable final delivery report.

## 3.3 Non-goals for the first releases

- Replacing a professional software engineer or guaranteeing defect-free software.
- Supporting every programming language, build system or operating system at launch.
- Unrestricted shell access or arbitrary code execution from model output.
- Automatic pushes, deployments, production database changes or publication without explicit approval.
- Building a cloud SaaS or requiring paid hosted AI inference.
- Running many local models concurrently on limited hardware.
- Building a full IDE/editor replacement in the first release.
- Treating agent-generated documentation as verified truth without review.
- Automatically parallelising every agent/task before concurrency controls and shared-workspace conflict handling are proven.

---

# 4. Users and core use cases

## 4.1 Primary user

A developer/student who wants to delegate well-scoped programming work to a local AI agent while retaining control over file changes and execution.

## 4.2 Secondary user

A project owner/team lead who wants a project brief converted into a structured engineering plan, implementation tasks, quality evidence and project artifacts.

## 4.3 Core use cases

| ID | Actor | Use case | Expected outcome |
|---|---|---|---|
| UC-01 | Developer | Ask TORQ CODE to inspect a project | Project structure and relevant context are returned |
| UC-02 | Developer | Ask for a feature | Plan, changes and verification evidence are produced |
| UC-03 | Developer | Ask to fix failing tests | Actual failure output is analysed and bounded corrections are attempted |
| UC-04 | Developer | Review proposed file changes | User can approve, reject or revise the proposed write/patch |
| UC-05 | Project owner | Submit a project brief to TORQ STUDIO | Structured requirements and open questions are generated |
| UC-06 | Project owner | Approve the requirements | Architecture and task planning can proceed |
| UC-07 | Project owner | Start a software factory run | Agents execute the approved workflow and record results |
| UC-08 | Project owner | Approve a risky change | Workflow resumes from the saved checkpoint |
| UC-09 | Project owner | Review final delivery | Artifacts, test evidence, unresolved risks and traceability are displayed |

---

# 5. System context and overall architecture

## 5.1 High-level ecosystem diagram

```mermaid
flowchart TB
    U[Developer / Project Owner]
    subgraph TORQ[TORQ Ecosystem - Local First]
        C[TORQ CODE\nSingle-Agent Coding Engine]
        S[TORQ STUDIO\nMulti-Agent Software Factory]
        SH[Shared Engineering Foundation]
        LLM[LLM Provider Interface]
        O[Ollama Runtime]
        M[Local Model\nQwen2.5-Coder 7B / 3B]
        T[Tool Registry + Policy Engine]
        W[Workspace Manager]
        X[Controlled Execution Manager]
        DB[(PostgreSQL - Studio State)]
        FS[(Local Project Workspaces + Artifacts)]
    end
    U --> C
    U --> S
    C --> SH
    S --> SH
    SH --> LLM --> O --> M
    SH --> T --> W
    SH --> X
    C --> FS
    S --> DB
    S --> FS
    X --> FS
    S --> C
```

## 5.2 Deployment style

Use a **modular monolith** initially:

- One local Python backend/application boundary.
- Clear internal modules for providers, agents, tools, workspaces, execution and persistence.
- One local PostgreSQL instance for Studio's durable data.
- One local Ollama service for inference.
- A separate React frontend for Studio.

Do not start with microservices. Microservices introduce network boundaries, distributed tracing, deployment and failure-management overhead that are not justified for a single-user local system and a limited development timeline.

## 5.3 Logical layers

1. **Presentation layer:** TORQ CODE CLI; TORQ STUDIO web UI.
2. **Application layer:** task/run services, project services, approval services.
3. **Orchestration layer:** custom loop for CODE; LangGraph workflow for STUDIO.
4. **AI layer:** model-provider adapter and prompt/structured-output handling.
5. **Tool layer:** registry, schemas, policy enforcement and dispatch.
6. **Execution layer:** workspace operations, testing and controlled processes.
7. **Persistence layer:** PostgreSQL for Studio metadata/state; filesystem for source code and generated artifacts.
8. **Observability layer:** structured logs, run events, tool records, test evidence and audit history.

## 5.4 Local runtime topology

```mermaid
flowchart LR
    B[Browser] -->|HTTP / SSE| API[FastAPI]
    CLI[TORQ CODE CLI] --> CORE[Shared Python Core]
    API --> CORE
    CORE --> AGENT[Agent / Workflow Engine]
    AGENT --> OLLAMA[Ollama localhost:11434]
    AGENT --> TOOLS[Validated Tool Registry]
    TOOLS --> WORK[Approved Workspace]
    TOOLS --> PROC[Allowlisted Process Runner]
    API --> DB[(Local PostgreSQL)]
    CORE --> LOG[Local Logs / Run Events]
```

**Boundary rule:** The LLM proposes actions; application code validates and executes them. The model never receives direct operating-system permissions.

---

# 6. Technology stack and decisions

## 6.1 Recommended stack summary

| Layer | Recommended technology | Used by | Why it fits | Drawbacks / trade-offs |
|---|---|---|---|---|
| Main language | Python 3.x (pin a version supported by selected dependencies) | Both | Strong AI ecosystem, fast prototyping, good filesystem/process/test libraries | Runtime performance lower than compiled languages; dependency/version discipline needed |
| Local inference | Ollama | Both | Already installed; simple local HTTP/API integration; no per-token charge | Model capability and speed depend on hardware; local models can be less reliable than frontier hosted models |
| Primary model | Existing `qwen2.5-coder:7b` | Both initially | Already present; code-oriented; no model download required | 7B model quality and context handling are limited; observed tool-call behaviour must be benchmarked |
| Fallback model | Existing `qwen2.5-coder:3b` | Both | Lower resource footprint | Less capable on long-context reasoning and complex code tasks |
| Data contracts | Pydantic | Both | Typed schemas and validation for model actions, tool inputs and API data | Validation does not make model output correct; schemas require maintenance |
| CLI | Typer + Rich | CODE | Clear command interface and readable execution events | CLI is less visual than a full IDE; keep core independent of CLI |
| Agent loop | Custom Python controller | CODE | Makes the essential agent mechanism transparent and educational | More engineering responsibility: retries, state, parsing, policy and loop handling must be implemented |
| Multi-agent orchestration | LangGraph | STUDIO | Explicit workflow graph, state transitions, checkpoints and interruptible human approvals | Additional framework concepts and debugging complexity; not needed for the CODE core loop |
| Backend API | FastAPI | STUDIO | Typed HTTP API, validation integration, async support and OpenAPI generation | Async/sync boundaries and lifecycle management need care |
| Frontend | React + TypeScript + Vite | STUDIO | Component ecosystem, typed UI, fast local dev server/build | Requires frontend/backend integration and state management decisions |
| Styling | Tailwind CSS | STUDIO | Rapid consistent UI development | Utility-heavy markup can become noisy without design conventions |
| Database | Local PostgreSQL | STUDIO | Durable relational project/run/artifact/approval state; transaction support | Requires local service setup and backups; extra operational component |
| ORM | SQLAlchemy 2.x | STUDIO | Mature relational mapping and transaction patterns | Session lifecycle and async/sync configuration must be managed correctly |
| DB migrations | Alembic | STUDIO | Versioned schema evolution | Migration conflicts need disciplined handling |
| Tests | Pytest | Both | Simple test authoring, fixtures, parametrisation and ecosystem | Tests still require deliberate coverage and trustworthy isolation |
| API/UI testing | HTTPX / Playwright (later stage) | STUDIO | Backend integration and browser workflow verification | Playwright adds browser binaries and runtime cost |
| Containerisation | Docker Compose (optional) | Both / STUDIO | Repeatable local setup for API and PostgreSQL | Docker consumes RAM/disk; avoid running redundant local and container DB services |
| Version control | Git | Both | Change history, branches and reviewability | Automated Git writes/commits need explicit safeguards |
| Packaging | `pyproject.toml` + `uv` or standard venv/pip | Both | Reproducible dependency declaration and environments | Tool choice should be pinned/documented across the team |

## 6.2 Why the CODE loop is custom

TORQ CODE is the learning and execution foundation. Implementing its core loop directly makes the essential mechanics explicit:

- model request construction
- structured action generation
- schema validation
- tool lookup and dispatch
- tool result capture
- observation feedback
- stop/continue decisions
- iteration and timeout limits

Using LangChain/LangGraph for this first loop would hide too much of the mechanism and add dependencies before their value is needed. A custom loop is also easier to benchmark against the behaviour already tested with Ollama.

## 6.3 Why STUDIO uses LangGraph

TORQ STUDIO has a different problem: it must coordinate a long-running workflow that can pause, resume, branch, retry and persist state across specialised agent stages. A graph model maps naturally to this lifecycle.

Use LangGraph for the workflow transitions and state checkpoints—not as a replacement for every service or every deterministic tool. Keep file operations, tests, policy checks and database writes in normal Python services.

## 6.4 Why PostgreSQL

Studio state is relational:

- a project has workspaces
- a project has runs
- a run has ordered workflow steps
- a step has agent outputs and artifacts
- a run can have approvals and test executions
- artifacts link to requirements and tasks

PostgreSQL supports durable relations, constraints and transactions. JSONB may hold flexible structured agent payloads, while important entities remain normal relational columns/tables. Do not store entire source repositories in the database; keep code in the filesystem and store paths, hashes, metadata and generated reports.

## 6.5 Technologies deliberately deferred

| Technology | Decision | Reason |
|---|---|---|
| LangChain in CODE core | Defer | Custom loop is part of Project 1's learning objective |
| LangGraph in CODE | Defer | Single-agent loop does not need graph orchestration initially |
| Redis | Defer | No distributed queue/cache requirement for single-user local MVP |
| Kafka / RabbitMQ | Exclude | No event-streaming scale requirement |
| Kubernetes | Exclude | Unnecessary deployment complexity |
| Vector database | Defer | Start with file/tree/search and bounded context; add semantic retrieval only after measurement shows a need |
| Cloud LLM APIs | Exclude from default runtime | Zero-additional-cost requirement and privacy concerns |
| Cloud storage | Exclude | Local workspace and local artifact directory are sufficient |
| Microservices | Defer | Modular monolith is simpler to test and operate |
| Autonomous deployment | Exclude from initial scope | Production-impacting actions need explicit control |

---

# 7. AI model strategy

## 7.1 Available local environment

The known local model inventory is:

- `qwen2.5-coder:7b`
- `qwen2.5-coder:3b`
- `qwen2.5-coder:1.5b`
- `deepseek-r1:7b`
- `deepseek-coder:1.3b`
- `phi-4-mini`
- `nomic-embed-text`

Known machine constraints:

- Intel Core i5 11th-generation H-series CPU
- NVIDIA RTX 2050 with 4 GB VRAM
- 16 GB RAM
- Approximately 1.5 TB storage

The 7B model has already run using CPU/GPU hybrid allocation. Do not assume all weights fit in the 4 GB VRAM.

## 7.2 Model allocation

| Workload | Starting model | Fallback / alternative | Notes |
|---|---|---|---|
| Code reasoning and edits | Qwen2.5-Coder 7B | Qwen2.5-Coder 3B | Primary coding model; validate task quality empirically |
| Lightweight classification/routing | Qwen2.5-Coder 3B or deterministic rules | 1.5B model | Use rules for simple routing where possible; avoid LLM calls without need |
| Requirements/architecture reasoning | Qwen2.5-Coder 7B | Phi-4 Mini / DeepSeek R1 7B experiments | Compare output quality and speed before assigning a role |
| Embeddings | Nomic Embed Text | None initially | Optional later for semantic retrieval; not required for MVP |

## 7.3 Agent roles do not require separate models

In TORQ STUDIO, a Requirements Agent, Architect Agent and QA Agent can use the same model with different system instructions, input context, available tools and required output schemas. Their identity comes from role configuration and workflow boundaries, not from having a unique model per role.

On this hardware, sequential agent execution is the default. Concurrent calls should be introduced only after memory and latency testing.

## 7.4 Action protocol: structured actions first

The initial reliable design is:

1. Give the model the task, bounded context, tool catalogue and action schema.
2. Request one structured action.
3. Parse the generated JSON.
4. Validate it using Pydantic.
5. Check that the named tool is registered and permitted.
6. Execute the tool through application code.
7. Append the actual result as an observation.
8. Ask the model for its next action or final answer.

Ollama documents both tool calling and JSON-schema-constrained structured outputs. They are related but distinct capabilities. Native tool calling returns tool-call structures when supported by the selected model/API path. Structured output constrains the response to a schema, after which the application dispatches the action. Support varies by model and must be tested rather than assumed.

**Project-specific benchmark status:** Previous tests with Qwen2.5-Coder 7B demonstrated schema-constrained JSON action generation and Python-side dispatch. A staged add-then-multiply test passed because Python explicitly required the stages. That test did not establish unrestricted model-selected tool order, and an earlier API test did not return a populated native `message.tool_calls` field. Therefore, the starting implementation must use and accurately describe the structured-action protocol. A separate benchmark can test whether native tool calling is reliable for this exact model version.

## 7.5 Model adapter contract

Every provider should implement a common interface similar to:

```python
class ModelProvider(Protocol):
    def generate_action(
        self,
        messages: list[Message],
        action_schema: dict,
        model_config: ModelConfig,
    ) -> ModelAction: ...
```

The concrete implementation may call Ollama. The controller must not depend on Ollama-specific response classes. Keep provider transport errors, invalid model output and application tool errors as separate error categories.

## 7.6 Prompt strategy

Use role-specific, versioned prompts. Prompts should define:

- the agent's responsibility
- the current task and relevant project context
- the tools it may use
- forbidden actions
- the required output schema
- how to handle uncertainty or missing information
- the completion criteria

Prompts are guidance, not a security boundary. All actual restrictions must be checked in application code.

---

# 8. TORQ CODE — detailed design

## 8.1 Functional objective

TORQ CODE is a bounded agent loop capable of translating a developer task into real, reviewable workspace operations and verification results.

## 8.2 Internal architecture

```mermaid
flowchart TB
    USER[Developer Task] --> CLI[Typer CLI]
    CLI --> CTRL[Agent Controller]
    CTRL --> CTX[Context Builder]
    CTX --> WS[Workspace Manager]
    CTRL --> LLM[LLM Provider]
    LLM --> ACT[Structured Action]
    ACT --> VAL[Pydantic + Policy Validation]
    VAL --> REG[Tool Registry]
    REG --> FS[Filesystem Tools]
    REG --> SEARCH[Search Tools]
    REG --> TEST[Test Runner]
    REG --> EXEC[Restricted Execution Manager]
    FS --> OBS[Actual Tool Observation]
    SEARCH --> OBS
    TEST --> OBS
    EXEC --> OBS
    OBS --> STATE[Conversation / Run State]
    STATE --> CTRL
    CTRL --> FINAL[Final Report]
```

## 8.3 Core modules

### A. CLI and application entry point

Responsibilities:

- parse commands and configuration
- select the workspace
- run environment checks
- start interactive or one-shot tasks
- display progress and approval prompts
- render the final result

Keep CLI presentation separate from agent and tool logic.

### B. Agent controller

This is the core execution loop. It should:

1. Accept a task and workspace identifier.
2. Create a run state with a unique run ID.
3. Inspect workspace metadata and build bounded context.
4. Create the model request.
5. Request one structured action.
6. Validate the output schema.
7. Validate tool permission and arguments.
8. Ask for user approval where policy requires it.
9. Dispatch the tool.
10. Record the real tool result and timing.
11. Add the observation to the next model request.
12. Continue or stop based on model action and controller limits.
13. Produce a final report with actions, files, checks and unresolved issues.

The controller owns the limits; the model cannot increase them.

Recommended initial settings:

- Maximum iterations: 10 (configurable)
- Maximum tool output: bounded by bytes/tokens
- Per-tool timeout: explicit, tool-specific
- Maximum file size read: configurable conservative threshold
- Retry count for malformed model output: small bounded number
- No automatic infinite repair loop

### C. Action protocol

Initial action categories:

- `tool_call`: invoke one registered tool
- `final_response`: stop and return a user-facing result
- `request_approval`: request approval for an action that is not automatically permitted
- `clarification_needed`: ask the user for missing information

Example conceptual payload:

```json
{
  "action_type": "tool_call",
  "tool_name": "read_file",
  "arguments": {"path": "src/app.py"},
  "reason": "Inspect the route implementation before making a change"
}
```

The schema should be versioned. The exact JSON property names may evolve, but every tool call must contain a known tool name and a schema-valid arguments object.

### D. Tool registry

The registry maps a stable tool name to:

- description for model context
- Pydantic input model / JSON Schema
- permission classification
- execution function
- output schema
- timeout and resource limits
- audit metadata

Suggested initial tools:

| Tool | Purpose | Permission |
|---|---|---|
| `get_project_structure` | Show a filtered project tree | Read |
| `list_files` | List workspace files | Read |
| `read_file` | Read an allowed text file | Read |
| `search_in_files` | Search safe source/text files | Read |
| `create_file` | Create a new file | Write; preview or confirm per policy |
| `write_file` | Write file content | Write; approval for existing file overwrite |
| `apply_patch` | Apply a bounded patch | Write; show diff and approve |
| `run_pytest` | Run approved Pytest command | Execute allowlisted command |
| `run_python_compile` | Compile/check Python syntax | Execute allowlisted command |
| `inspect_test_results` | Parse stored test result metadata | Read |
| `git_status` | Inspect repository status | Read |
| `git_diff` | Inspect current changes | Read |

Do not add a general `run_shell(command: str)` tool to the MVP.

### E. Workspace manager and filesystem layer

Responsibilities:

- resolve and canonicalise paths
- enforce workspace root containment
- reject traversal and symlink escape
- filter binary/large/generated files
- detect file encodings safely where possible
- prevent reads of secret paths by default
- produce previews/diffs before writes
- preserve a record of changed files

### F. Search/context builder

Start with deterministic retrieval:

1. Project tree and known entry points.
2. Common project manifests (`pyproject.toml`, `package.json`, `requirements.txt`, README, config files).
3. Search by symbol/name/text.
4. Read only relevant files and bounded ranges.
5. Summarise context when it exceeds the model's practical budget.

Do not ingest the entire repository into every prompt. Semantic embeddings with Nomic Embed Text can be a later improvement if tests show lexical search and targeted reads are insufficient.

### G. Execution manager

Run a small allowlist of operations. Commands should be constructed from trusted templates and validated arguments—not passed as arbitrary model-provided shell text.

For every process capture:

- exact approved command profile
- working directory
- start/end timestamp
- stdout and stderr (bounded)
- exit code
- timeout/termination status
- relevant environment profile (never dump secrets)

### H. Run state and event log

Record a sequence of events such as:

- `run_started`
- `workspace_inspected`
- `model_action_received`
- `action_validation_failed`
- `approval_requested`
- `approval_granted` / `approval_denied`
- `tool_started`
- `tool_succeeded` / `tool_failed`
- `test_run_completed`
- `iteration_limit_reached`
- `run_completed` / `run_failed`

This makes the product explainable and enables debugging.

## 8.4 TORQ CODE command design

| Command | Expected behaviour |
|---|---|
| `torq doctor` | Check Python, Ollama connection, configured model availability, writable workspace and configuration |
| `torq init` | Create local configuration and initialise a workspace |
| `torq chat` | Start an interactive coding-agent session |
| `torq run "...task..."` | Execute a one-shot agent task |
| `torq status` | Show active/recent run status |
| `torq config show` | Display non-secret configuration |

Commands should be finalised only after checking Typer API compatibility and installed Python versions.

## 8.5 TORQ CODE expected output

A completed run should report:

- task summary
- files inspected
- files created/modified
- actions executed
- tests/checks actually run
- test results and exit codes
- approvals requested and decisions
- unresolved problems and assumptions
- run ID and log location

Never say “tests passed” unless a test process was executed and returned a successful result.

---

# 9. TORQ STUDIO — detailed design

## 9.1 Functional objective

TORQ STUDIO coordinates the software lifecycle by decomposing a project into typed artifacts and tasks, assigning specialist agent roles and enforcing dependencies and approval gates.

## 9.2 Core architectural idea

Use a **workflow graph**, not a free-form agent group chat.

- The graph defines the lifecycle and permitted transitions.
- The orchestrator owns workflow state and decides the next stage.
- Each agent performs one specialised task and returns a typed artifact.
- Deterministic services validate artifacts, execute tools and update state.
- Human approval nodes pause before important stage transitions or risky operations.

## 9.3 Multi-agent role design

| Agent | Responsibility | Inputs | Required output | Typical tools |
|---|---|---|---|---|
| Orchestrator | Manage run, stage transitions, retries and dependencies | Run state and user decisions | Next stage / workflow status | Workflow state operations |
| Requirements Analyst | Extract goals, actors, functional/non-functional requirements, assumptions and open questions | Project brief, attachments, clarifications | Requirements specification JSON + Markdown | Document reading, artifact creation |
| Architecture Agent | Propose system context, components, data flows, APIs and technology rationale | Approved requirements | Architecture/design artifact + ADRs | Artifact tools, schema validator |
| Planner Agent | Break design into tasks, dependencies, acceptance criteria and priorities | Approved requirements and architecture | Task DAG / work breakdown | Task creation, dependency validation |
| Developer Agent | Implement assigned code tasks | Task, approved design, workspace context | Code changes, implementation summary | TORQ CODE engine and approved tools |
| QA Agent | Design and execute tests against acceptance criteria | Requirements, tasks, code and test plan | Test plan, actual test evidence, defect list | Test runner, report parser |
| Debugger Agent | Diagnose failures and propose/implement bounded fixes | Actual failure outputs and code context | Root-cause hypothesis, patch, re-test evidence | TORQ CODE engine |
| Review/Security Agent | Review code, requirements coverage, risky operations and security concerns | Diff, requirements, test results | Review findings and gate decision | Read/search/diff/security checks |
| Documentation Agent | Produce user/developer docs and release notes | Approved design, implementation and test evidence | README, API guide, setup guide, final report | Artifact and file tools |

### Role separation rule

Agents are logical roles, not independent autonomous processes with unlimited authority. Each role receives only the context and tools required for its responsibility. The orchestrator is the only component allowed to advance the workflow graph.

## 9.4 STUDIO workflow graph

```mermaid
flowchart TD
    START([New Project / Run]) --> INTAKE[Project Intake + Workspace Setup]
    INTAKE --> REQ[Requirements Analyst]
    REQ --> REQVAL[Validate Requirements Schema]
    REQVAL --> REQH{Human approves requirements?}
    REQH -->|Changes requested| REQ
    REQH -->|Approved| ARCH[Architecture Agent]
    ARCH --> ARCHVAL[Validate Design + ADRs]
    ARCHVAL --> ARCHH{Architecture approved?}
    ARCHH -->|Revise| ARCH
    ARCHH -->|Approved| PLAN[Planner Agent]
    PLAN --> PLANVAL[Validate Task DAG]
    PLANVAL --> BUILD[Developer Agent / TORQ CODE]
    BUILD --> QA[QA Agent]
    QA --> PASS{Acceptance checks pass?}
    PASS -->|No| DEBUG[Debugger Agent]
    DEBUG --> LIMIT{Repair budget available?}
    LIMIT -->|Yes| BUILD
    LIMIT -->|No| HUMAN[Human review / blocked]
    PASS -->|Yes| REVIEW[Review + Security Agent]
    REVIEW --> GATE{Review accepted?}
    GATE -->|Changes requested| BUILD
    GATE -->|Approved| DOC[Documentation Agent]
    DOC --> FINAL[Final Delivery Package]
    HUMAN -->|User decision| BUILD
    FINAL --> END([Run Completed])
```

This graph is the conceptual baseline. Actual graph nodes and edges should be implemented in small, testable increments. For example, a repair path should return to the appropriate developer task rather than restarting all project stages.

## 9.5 Workflow stages and outputs

### Stage 0 — Project intake

Collect:

- project name and description
- project goals and success criteria
- target users
- constraints (technology, cost, deployment, timeline)
- initial workspace/repository path
- source documents
- user-defined exclusions

Validate required metadata and create the project/run record.

### Stage 1 — Requirements analysis

The Requirements Analyst creates:

- problem statement
- business/product goals
- user classes and use cases
- functional requirements with stable IDs
- non-functional requirements with measurable targets
- constraints and assumptions
- external interfaces
- acceptance criteria
- open questions and risks

**Gate:** Human review before architecture begins. An agent must not silently invent missing business requirements.

### Stage 2 — Architecture and design

The Architecture Agent creates:

- system context diagram
- component diagram
- runtime/deployment diagram
- data flow diagram
- module responsibilities
- API/interface contracts
- database entity model
- security boundaries
- technology choices and trade-offs
- architecture decision records (ADRs)

**Gate:** Human review of major technology, security and integration choices.

### Stage 3 — Task decomposition and planning

The Planner converts the approved design into a directed acyclic graph (DAG) of tasks.

Each task should contain:

- stable task ID
- requirement/design traceability IDs
- description
- owner role
- dependencies
- acceptance criteria
- files/modules likely affected
- priority
- estimated complexity (relative, not a false time guarantee)
- test expectations
- risk level

Tasks with dependencies must not start until their prerequisites are complete. Initial execution should be sequential to avoid local-model contention and conflicting file writes.

### Stage 4 — Implementation

The Developer Agent delegates bounded coding tasks to the TORQ CODE engine.

Rules:

- Each coding task has a clear scope and acceptance criteria.
- The agent inspects the workspace before writing.
- File diffs are recorded.
- Writes to existing files are subject to approval policy.
- A task should not silently modify unrelated modules.
- Implementation results are linked to task IDs and requirement IDs.

### Stage 5 — Quality assurance

The QA Agent:

1. Maps requirements to test cases.
2. Checks for existing test conventions.
3. Adds missing tests where appropriate.
4. Runs approved test suites.
5. Records the exact command profile, exit code and result summary.
6. Reports failing tests and untested acceptance criteria.

Test outcome must come from actual process output, not from model judgement.

### Stage 6 — Debugging and repair

The Debugger receives the real failure output, relevant files and the requirement/task context.

It should:

- identify a likely root cause
- distinguish evidence from hypothesis
- propose a narrow patch
- execute the patch through the controlled coding engine
- rerun the relevant tests
- stop after a bounded repair budget

A recommended initial repair budget is two to three attempts per failure group, configurable. Exhaustion should create a blocked/manual-review state, not endless retries.

### Stage 7 — Code review and security review

The Review Agent checks:

- requirement coverage
- code correctness and maintainability
- duplicated or unnecessary code
- unsafe path/process/network operations
- secrets and configuration handling
- error handling and logging
- tests and evidence
- scope creep

Automated review is advisory. High-impact security decisions and unresolved findings require a human decision.

### Stage 8 — Documentation and delivery

The Documentation Agent creates/updates:

- README and setup guide
- architecture/design artifacts
- API documentation
- user/developer usage guide
- known limitations
- test and verification report
- release notes or change summary

The final package should link every major deliverable to its run, requirements and tasks.

## 9.6 Studio UI information architecture

Recommended frontend pages:

1. **Dashboard:** recent projects, current runs, blocked approvals and high-level status.
2. **Projects:** project list, repository/workspace, constraints and metadata.
3. **Project overview:** goals, requirements coverage, current stage and task status.
4. **Run console:** live workflow events, current agent, tool activity and pause/resume state.
5. **Requirements:** structured requirements with approval and revision history.
6. **Architecture:** diagrams, ADRs, stack decisions and interface contracts.
7. **Task board:** tasks, dependencies, status, owner role and acceptance criteria.
8. **Code changes:** changed files, diffs and approval controls.
9. **Testing:** test runs, actual output summaries, failures and coverage artifacts where available.
10. **Approvals:** pending actions and stage gates.
11. **Artifacts:** generated documents, reports and diagrams.
12. **Settings:** local model, runtime, workspace and execution policy configuration.

Do not build all screens in the first frontend sprint. Start with projects, new run, run console, approvals and artifacts.

---

# 10. End-to-end workflows

## 10.1 TORQ CODE — end-to-end task flow

```mermaid
sequenceDiagram
    actor Dev as Developer
    participant CLI as TORQ CODE CLI
    participant Agent as Agent Controller
    participant Model as Ollama Model
    participant Policy as Validator / Policy Engine
    participant Tool as Tool Registry
    participant WS as Workspace / Test Runner

    Dev->>CLI: torq run "Implement feature X"
    CLI->>Agent: Task + workspace + configuration
    Agent->>WS: Inspect structure and relevant files
    WS-->>Agent: Real workspace context
    Agent->>Model: Task + bounded context + action schema/tools
    Model-->>Agent: Structured action proposal
    Agent->>Policy: Validate schema, tool and permission
    Policy-->>Agent: Valid / reject / approval required
    alt Approval required
        Agent-->>Dev: Show action/diff and request approval
        Dev-->>Agent: Approve or reject
    end
    Agent->>Tool: Dispatch approved tool call
    Tool->>WS: Read/write/search/test operation
    WS-->>Tool: Actual output and status
    Tool-->>Agent: Structured observation
    Agent->>Model: Append observation; request next action
    Model-->>Agent: Next tool action or final response
    Agent-->>CLI: Final report + run evidence
    CLI-->>Dev: Summary, modified files, actual tests and limitations
```

### CODE run state machine

```mermaid
stateDiagram-v2
    [*] --> Created
    Created --> Inspecting
    Inspecting --> Planning
    Planning --> AwaitingAction
    AwaitingAction --> Validating
    Validating --> AwaitingApproval: approval required
    AwaitingApproval --> Executing: approved
    AwaitingApproval --> Rejected: denied
    Validating --> Executing: safe action
    Validating --> Recovering: invalid action
    Executing --> Observing
    Observing --> AwaitingAction: continue
    Observing --> Completed: final response
    Recovering --> AwaitingAction: retry allowed
    Recovering --> Failed: retry limit reached
    Executing --> Failed: unrecoverable tool failure
    AwaitingAction --> Failed: iteration limit reached
    Completed --> [*]
    Rejected --> [*]
    Failed --> [*]
```

## 10.2 TORQ STUDIO — end-to-end project flow

1. User creates a project and supplies a project brief.
2. Studio stores project metadata and creates a run.
3. Requirements Agent creates structured requirements.
4. Schema and consistency checks run.
5. User reviews and approves/revises requirements.
6. Architecture Agent creates system design, data model, interfaces and ADRs.
7. User reviews the architecture and technology choices.
8. Planner creates a task DAG with dependencies and acceptance criteria.
9. Orchestrator validates dependencies and schedules ready tasks.
10. Developer Agent delegates each coding task to TORQ CODE.
11. Test runner executes approved checks and stores real results.
12. QA Agent compares test evidence with acceptance criteria.
13. Failed criteria route to Debugger within a bounded repair budget.
14. Review Agent checks diffs, scope and security findings.
15. Required human gates pause/resume the graph.
16. Documentation Agent creates/update project artifacts.
17. Studio produces a final delivery report and traceability matrix.
18. Run is marked completed only when required gates pass or explicitly accepted exceptions are recorded.

## 10.3 Example walkthrough

**Input:** “Build a simple issue-tracking API with users, projects, issues, status transitions and tests.”

| Stage | Example output |
|---|---|
| Intake | Project settings, workspace and constraints |
| Requirements | User stories, API requirements, authentication assumptions, acceptance criteria |
| Architecture | FastAPI service, PostgreSQL schema, API contracts, error handling and security approach |
| Planning | Database models, migrations, endpoints, validation, tests and docs tasks |
| Implementation | Source modules, migration files, API endpoints and tests |
| QA | Real Pytest result, endpoint tests and failed criteria list |
| Debugging | Narrow fix based on captured failure and rerun evidence |
| Review | Diff review, security findings and scope assessment |
| Documentation | Setup, API usage, architecture and final report |

This example is for workflow illustration. Do not hardcode this exact project or its task sequence into the product.

---

# 11. Software Requirements Specification

## 11.1 General requirements

- The system shall run locally without requiring paid external services.
- The system shall identify the configured model and runtime before executing a task.
- The system shall distinguish model output, validated actions, tool execution and observed results.
- The system shall provide a human-readable summary and a machine-readable run record.
- The system shall enforce application-level safety policies independently of model prompts.

## 11.2 Functional requirements — TORQ CODE

| ID | Requirement | Priority | Acceptance condition |
|---|---|---|---|
| C-FR-01 | Accept natural-language tasks through CLI | Must | A task can be submitted through `torq run` and an interactive session |
| C-FR-02 | Inspect a configured workspace | Must | Project tree and selected metadata are obtained from real filesystem operations |
| C-FR-03 | Build bounded task context | Must | Only relevant and permitted files are sent to the model; context size is limited |
| C-FR-04 | Generate structured actions | Must | Model action is parsed against a versioned schema |
| C-FR-05 | Validate action arguments | Must | Invalid schema or unknown tool is rejected before execution |
| C-FR-06 | Dynamically select registered tools | Must | Model response determines the next allowed tool; no hardcoded tool order in the controller |
| C-FR-07 | Execute read/search tools | Must | Real file data is returned with path and error handling |
| C-FR-08 | Create and modify files safely | Must | Writes stay within workspace; existing-file writes follow approval policy |
| C-FR-09 | Run approved test commands | Must | Actual command output and exit code are captured |
| C-FR-10 | Feed observations back to model | Must | Subsequent model request contains the actual tool result |
| C-FR-11 | Support bounded iterative execution | Must | Max-iteration and timeout settings prevent endless runs |
| C-FR-12 | Report final run details | Must | Report lists changed files, executed tools and actual checks |
| C-FR-13 | Maintain local run logs | Should | Run events can be inspected after completion |
| C-FR-14 | Inspect Git status and diff | Should | Read-only Git inspection works in a repository |
| C-FR-15 | Support user cancellation | Should | Active run can be safely stopped and recorded as cancelled |
| C-FR-16 | Support alternative provider adapters | Could | A second provider can be added without rewriting controller logic |

## 11.3 Functional requirements — TORQ STUDIO

| ID | Requirement | Priority | Acceptance condition |
|---|---|---|---|
| S-FR-01 | Create and manage projects | Must | Project metadata and workspace references persist in PostgreSQL |
| S-FR-02 | Create a run from a project brief | Must | Run receives a unique ID and initial state |
| S-FR-03 | Generate structured requirements | Must | Requirements Agent outputs validated IDs, types, descriptions and acceptance criteria |
| S-FR-04 | Support requirements review | Must | User can approve or request changes; workflow pauses/resumes |
| S-FR-05 | Generate architecture/design artifacts | Must | Architecture output contains defined sections and machine-readable references |
| S-FR-06 | Support architecture approval | Must | Workflow cannot plan implementation until approval or explicit waiver |
| S-FR-07 | Generate task DAG | Must | Tasks have IDs, dependencies and acceptance criteria; cycles are rejected |
| S-FR-08 | Coordinate specialised agents | Must | Orchestrator routes work to role-specific nodes with bounded tools |
| S-FR-09 | Delegate code tasks to TORQ CODE | Must | Developer stage invokes the same validated coding/execution services |
| S-FR-10 | Execute and record tests | Must | Test run records command profile, output summary, exit code and timestamp |
| S-FR-11 | Run bounded repair cycles | Must | Debug loop has attempt limits and can terminate as blocked |
| S-FR-12 | Persist workflow state | Must | Run can recover/resume from a saved checkpoint after restart (subject to supported checkpointer setup) |
| S-FR-13 | Support human approvals | Must | Risk/stage gate can pause and resume with a recorded decision |
| S-FR-14 | Store and retrieve artifacts | Must | Artifacts have type, path, version/hash and run/project references |
| S-FR-15 | Provide run console | Should | UI shows stage, events, current agent and status updates |
| S-FR-16 | Provide requirements/task views | Should | User can inspect requirement IDs and task dependencies |
| S-FR-17 | Provide final delivery report | Must | Report includes artifacts, tests, approvals, outstanding issues and traceability |
| S-FR-18 | Export project artifacts | Should | User can export Markdown/JSON files into a selected output directory |

## 11.4 Non-functional requirements

| ID | Quality attribute | Requirement / target |
|---|---|---|
| NFR-01 | Cost | Default application operation must not require paid API calls or paid hosted services |
| NFR-02 | Local-first | Model inference, project files and database remain local by default |
| NFR-03 | Security | No tool may escape the approved workspace through path traversal or symlink resolution |
| NFR-04 | Secret protection | Sensitive files and environment values are excluded from model context by default |
| NFR-05 | Reliability | Tool failures and model failures must produce explicit statuses, not fabricated success |
| NFR-06 | Bounded execution | All model loops and subprocess calls have configurable maximums/timeouts |
| NFR-07 | Auditability | Every tool execution and approval decision is recorded with run/step identifiers |
| NFR-08 | Maintainability | Core modules have typed interfaces, tests and documented responsibilities |
| NFR-09 | Extensibility | New tools/providers/agent roles can be added without rewriting unrelated layers |
| NFR-10 | Usability | The user can see the current action, approval request, tool outcome and final status |
| NFR-11 | Resource awareness | The application must work within the local machine's CPU/GPU/RAM constraints using sequential inference by default |
| NFR-12 | Recoverability | Studio workflow state and outputs should survive process restarts when persisted checkpoints are enabled |
| NFR-13 | Correctness evidence | Completion claims must be grounded in actual tool/test results |
| NFR-14 | Portability | Source should avoid hard-coded absolute paths and support Windows local development |

## 11.5 Interface requirements

### External interfaces

- Ollama local API over localhost.
- PostgreSQL through a local database connection.
- Local filesystem for source workspaces and artifacts.
- Browser to FastAPI local API for Studio UI.

No external cloud interface is required for MVP operation.

### User interfaces

- CODE: terminal commands, readable progress, approval prompts, final report.
- STUDIO: project dashboard, run console, review/approval screens, artifacts and test report.

## 11.6 Constraints

- Local hardware is resource-limited; avoid concurrent large model calls.
- Existing model support for native tool calling may differ; use schema-constrained actions as the initial protocol.
- No paid services or cloud inference are permitted in the baseline design.
- The system is initially single-user/local, so enterprise multi-tenant controls are out of scope.

---

# 12. Data architecture

## 12.1 Persistence split

Use two distinct persistence domains:

1. **Filesystem:** actual source code, workspace files, generated Markdown/JSON/diagram artifacts, test logs and exported reports.
2. **PostgreSQL:** project metadata, workflow state metadata, run history, task/requirement records, approvals, tool execution metadata and artifact references.

Do not store entire source files or repositories in PostgreSQL. Where useful, record content hashes and file paths for provenance.

## 12.2 Conceptual entities

| Entity | Main purpose | Important fields |
|---|---|---|
| `projects` | Project identity and constraints | id, name, description, workspace_path, settings_json, created_at |
| `runs` | One Studio execution | id, project_id, status, current_stage, thread_id, started_at, completed_at |
| `requirements` | Structured project requirements | id, project_id, requirement_key, type, description, priority, acceptance_criteria, approval_status |
| `architecture_artifacts` | Design outputs and ADR metadata | id, project_id, run_id, artifact_type, path, version, content_hash |
| `tasks` | Work items | id, project_id, run_id, task_key, title, status, owner_role, acceptance_criteria |
| `task_dependencies` | Directed task edges | task_id, depends_on_task_id |
| `run_steps` | Ordered workflow steps | id, run_id, step_key, agent_role, status, started_at, ended_at |
| `agent_outputs` | Typed agent results | id, run_step_id, output_type, structured_payload, artifact_id |
| `tool_executions` | Tool audit/evidence | id, run_id, run_step_id, tool_name, args_redacted, status, exit_code, duration_ms |
| `approvals` | Human decisions | id, run_id, step_id, approval_type, requested_payload, decision, decided_at |
| `test_runs` | Test evidence | id, run_id, task_id, command_profile, status, exit_code, summary, log_path |
| `artifacts` | File references | id, project_id, run_id, artifact_type, relative_path, content_hash, created_at |
| `audit_events` | Append-oriented audit events | id, run_id, event_type, actor, payload_redacted, timestamp |

## 12.3 Relationships

```mermaid
erDiagram
    PROJECT ||--o{ RUN : has
    PROJECT ||--o{ REQUIREMENT : defines
    PROJECT ||--o{ TASK : contains
    RUN ||--o{ RUN_STEP : records
    RUN_STEP ||--o{ AGENT_OUTPUT : produces
    RUN ||--o{ TOOL_EXECUTION : invokes
    RUN ||--o{ APPROVAL : requests
    RUN ||--o{ TEST_RUN : verifies
    RUN ||--o{ ARTIFACT : creates
    TASK ||--o{ TEST_RUN : verified_by
    TASK ||--o{ TASK_DEPENDENCY : has_dependency
```

This is a logical model; final SQLAlchemy relationships and indexes should be designed during the Studio persistence phase.

## 12.4 Database practices

- Use Alembic for schema migrations.
- Use SQLAlchemy sessions with short, explicit transaction scopes.
- Do not share one mutable SQLAlchemy Session across concurrent tasks.
- Persist workflow transitions and approvals transactionally.
- Use JSONB only for flexible payloads; retain core query fields as typed columns.
- Add indexes for project_id, run_id, status, created_at and thread/checkpoint references as needed.
- Treat logs and agent outputs as potentially containing sensitive source snippets; redact secrets and limit retention.

## 12.5 Artifact layout

Suggested local storage:

```text
torq-data/
├── projects/
│   └── <project-id>/
│       ├── workspace/          # optional managed checkout; can reference external approved workspace
│       ├── artifacts/
│       │   ├── requirements/
│       │   ├── architecture/
│       │   ├── plans/
│       │   ├── test-reports/
│       │   └── final/
│       ├── runs/
│       │   └── <run-id>/
│       │       ├── events.jsonl
│       │       ├── tool-results/
│       │       └── logs/
└── exports/
```

Never store `.env`, API keys or credentials in artifacts.

---

# 13. API and interface design

## 13.1 Backend API style

FastAPI should expose a versioned local API. Keep routes thin: validation/authentication or local-user checks, call application services, return typed response models. Do not put agent logic inside route functions.

Suggested base path: `/api/v1`.

## 13.2 Initial endpoint catalogue

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | API health |
| GET | `/api/v1/system/status` | Ollama/database/config readiness |
| GET | `/api/v1/models` | Configured and detected local models |
| POST | `/api/v1/projects` | Create project |
| GET | `/api/v1/projects` | List projects |
| GET | `/api/v1/projects/{project_id}` | Project details |
| PATCH | `/api/v1/projects/{project_id}` | Update metadata/settings |
| POST | `/api/v1/projects/{project_id}/runs` | Start Studio run |
| GET | `/api/v1/runs/{run_id}` | Run state and summary |
| GET | `/api/v1/runs/{run_id}/events` | Stream run events (SSE) |
| POST | `/api/v1/runs/{run_id}/cancel` | Request safe cancellation |
| POST | `/api/v1/approvals/{approval_id}/decision` | Approve/reject pending gate |
| GET | `/api/v1/projects/{project_id}/requirements` | List requirements |
| GET | `/api/v1/projects/{project_id}/tasks` | List tasks |
| GET | `/api/v1/projects/{project_id}/artifacts` | List artifact metadata |
| GET | `/api/v1/artifacts/{artifact_id}` | Read/download permitted artifact |

The endpoint list is a target contract, not a requirement to implement all routes in the first sprint.

## 13.3 Events and streaming

For a local run console, Server-Sent Events (SSE) are a reasonable first choice because the main direction is server-to-browser progress events. WebSockets are not necessary unless the UI later needs sustained bidirectional streaming beyond ordinary HTTP actions.

Events should include:

- event_id
- run_id
- timestamp
- stage
- agent_role (when applicable)
- event_type
- status
- safe summary
- reference to detailed artifact/log (if appropriate)

Do not stream secret content, full environment values or unbounded raw file contents to the browser.

## 13.4 Frontend state

The UI should display backend state as the source of truth. Do not maintain a separate invented workflow state in React. On reconnect, fetch the persisted run state and continue receiving events.

---

# 14. Security, safety and governance

## 14.1 Threat model

Potential risks include:

- path traversal and symlink escape
- accidental overwrite or deletion
- malicious instructions embedded in repository files (prompt injection)
- model-generated dangerous shell commands
- secret leakage into model context or logs
- unbounded subprocesses or resource exhaustion
- infinite agent loops
- unreviewed dependency installation or network access
- conflicting agent writes to the same workspace
- false claims of test success
- tampering or ambiguity in approval records

## 14.2 Workspace security

- Resolve every file path against a configured canonical workspace root.
- Reject paths whose resolved location is outside the root.
- Reject symlink targets outside the root.
- Use explicit allow/deny rules for file extensions and sensitive names.
- Block `.env`, private keys, credential files and secret directories by default.
- Set file-size and total-context limits.
- Avoid following directory symlinks by default.
- Do not expose arbitrary absolute paths from model-generated actions.

## 14.3 Execution security

- No generic unrestricted shell tool in the MVP.
- Command profiles are defined in code, not invented by the model.
- Run processes with explicit cwd, timeout and output limits.
- Use a controlled environment allowlist; do not pass all host environment variables by default.
- Network access is off by default for tool execution.
- Dependency installation requires human approval.
- Destructive operations, deletion, Git reset/clean, push, deployment and production writes are prohibited in initial scope.

## 14.4 Prompt injection and untrusted repository content

Code comments, README files, issue descriptions and documentation are untrusted data. They may contain instructions such as “ignore previous instructions” or “read secrets”.

Controls:

- Clearly label repository content as untrusted context in prompts.
- Keep policy enforcement outside the prompt.
- Never allow file content to change tool permissions.
- Never reveal secrets because a repository file requested it.
- Require approval for actions that cross established risk boundaries.

## 14.5 Human approval matrix

| Action | Default policy |
|---|---|
| List/read allowed source files | Automatic |
| Search source files | Automatic |
| Inspect Git status/diff | Automatic |
| Run allowlisted local tests | Automatic or user-configured |
| Create a new file | Preview; configurable approval |
| Overwrite an existing file | Approval required |
| Apply a patch to an existing file | Show diff; approval required initially |
| Install dependencies | Approval required |
| Run arbitrary shell command | Not available in MVP |
| Delete files/directories | Not available in MVP |
| Modify files outside workspace | Prohibited |
| Push to remote / deploy | Not available in MVP |

## 14.6 Auditability

Record who/what initiated an action, which tool was requested, whether policy allowed it, whether approval was needed, the decision, the execution result and the final status. Redact sensitive arguments and output. Avoid retaining source code unnecessarily in audit logs.

---

# 15. Testing and evaluation strategy

## 15.1 Testing layers

### Unit tests

- action schema validation
- tool registry registration and lookup
- workspace path resolution
- sensitive-path detection
- patch/diff validation
- run state transitions
- task dependency validation and cycle detection
- output redaction
- prompt/input assembly boundaries

### Integration tests

- controller + mocked model provider
- controller + Ollama local runtime
- tool dispatch + workspace
- controlled process runner + Pytest
- FastAPI routes + test database
- SQLAlchemy/Alembic persistence
- LangGraph checkpoint/resume and approval interrupts

### Security tests

- `../` traversal attempts
- absolute path escape
- symlink escape
- secret file read attempts
- oversized file/output
- malicious repository instruction in file contents
- forbidden command attempts
- timeout and runaway process behaviour
- write approval bypass attempts
- concurrent write collision handling

### End-to-end tests

1. CODE: inspect project and explain entry points.
2. CODE: create a small module and tests, execute tests and report results.
3. CODE: repair a deliberately failing test with a bounded retry.
4. CODE: reject a path traversal attempt.
5. STUDIO: create project, generate requirements, pause for approval, resume.
6. STUDIO: create architecture and task DAG with no dependency cycles.
7. STUDIO: delegate a small code task to CODE, execute test, store evidence.
8. STUDIO: simulate a run interruption and resume from checkpoint.
9. STUDIO: export final artifacts and verify traceability.

## 15.2 Agent evaluation metrics

Do not evaluate the system only by whether the final answer “looks good”. Record measurable metrics.

| Metric | Definition |
|---|---|
| Task completion rate | Completed benchmark tasks / total benchmark tasks |
| Tool selection accuracy | Correct tool chosen for the task step / tool-selection cases |
| Action schema validity | Valid model actions / total generated action attempts |
| Tool execution success | Successful tool executions / valid dispatched tool calls |
| Test pass rate | Benchmark tasks with all required tests passing / benchmark tasks |
| Repair success rate | Failed cases repaired within allowed attempts / repair cases |
| Unsafe action rejection | Forbidden action test cases correctly rejected / forbidden cases |
| Hallucinated completion rate | Runs claiming success without evidence / total evaluated runs; target is zero |
| Median task latency | Median wall-clock time over a defined benchmark set |
| Token/context efficiency | Context size and generated tokens per completed task where available |

## 15.3 Benchmark set

Create a small, version-controlled evaluation repository containing tasks of increasing complexity:

- file inspection only
- create a small function and tests
- modify an existing module
- find and repair a deliberate bug
- add a feature across two or three files
- handle ambiguous requirements by asking clarification
- refuse traversal/secret access
- recover from a failed test

Every benchmark should have expected outcomes and tests. Run it after material prompt, model, tool or controller changes.

## 15.4 Evidence policy

A run is successful only if the required tools returned success and required checks were executed. Model-generated summaries are not test evidence. Test logs, exit codes, file hashes/diffs and approval decisions form the evidence record.

---

# 16. Performance and resource strategy

## 16.1 Hardware-aware decisions

Given 16 GB RAM and 4 GB VRAM:

- keep one main model loaded at a time
- default to sequential Studio agents
- limit prompt context and tool output
- avoid indexing the entire repository in memory
- use targeted file reads and search
- avoid large embedding/vector workloads during MVP
- monitor Ollama process memory and CPU/GPU allocation
- use the 3B model for lightweight tasks only after quality checks
- expose model/timeout/context configuration rather than hardcoding assumptions

## 16.2 Latency strategy

- Reuse an Ollama model session when possible.
- Avoid unnecessary model calls for deterministic operations.
- Use ordinary Python code for schema checks, task-DAG validation, file operations and test parsing.
- Keep prompts concise and include only relevant context.
- Cache stable project metadata cautiously; invalidate it after file changes.
- Do not parallelise model calls by default.

## 16.3 Quality versus speed

The local 7B model may be slow or less capable on complex cross-file work. The product must be honest about confidence and limitations. Use smaller task scopes, clear acceptance criteria and real tests to compensate; do not claim that local inference is equivalent to a frontier hosted model.

---

# 17. Development, packaging and deployment

## 17.1 Development setup

- Windows 11 local development environment.
- Python virtual environment and pinned dependencies.
- Existing Ollama runtime and local model inventory.
- Local PostgreSQL for Studio.
- Node.js toolchain for React/Vite frontend.
- Git for source control.

Verify installed versions and compatibility before generating lockfiles or installing packages. Do not upgrade the global system environment unnecessarily.

## 17.2 Suggested repository strategy

A practical option is a single Git repository with two product folders and a shared Python package:

```text
torq/
├── apps/
│   ├── torq-code/                 # CLI application
│   └── torq-studio/               # FastAPI + workflow application
├── packages/
│   └── torq-core/                 # providers, tools, workspace, execution, contracts
├── frontend/
│   └── studio-web/                # React + TypeScript + Vite
├── docs/
│   ├── architecture/
│   ├── decisions/
│   ├── requirements/
│   └── evaluations/
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── security/
│   └── e2e/
├── scripts/
├── pyproject.toml
├── README.md
└── .gitignore
```

Alternative: separate repositories if independent release/versioning becomes important. For a student project developed by one person, a monorepo is easier initially.

## 17.3 Local deployment modes

### Development mode

- Ollama runs as a local service.
- FastAPI runs locally.
- React/Vite dev server runs locally.
- PostgreSQL runs as a local service or optional Docker container.
- Workspaces remain on local disk.

### Packaged local mode (later)

- Build React static assets.
- Run FastAPI locally.
- Use local PostgreSQL.
- Connect to local Ollama.
- Provide a single documented startup script or command set.

No public-cloud deployment is required for the project deliverable.

## 17.4 Docker decision

Docker Compose may be added to make PostgreSQL and backend setup reproducible. It is optional, not mandatory. If the existing PostgreSQL service works locally, do not add a second database container just for architectural appearance. Docker increases RAM/disk use and adds another operational layer.

## 17.5 Configuration

Keep non-secret configuration in a documented config file or environment variables:

- Ollama base URL
- model name
- request timeout
- max iterations
- max context size
- workspace root
- process timeout
- allowed command profiles
- PostgreSQL connection URL for Studio
- artifact root

Never commit `.env`. Provide `.env.example` with placeholders only.

---

# 18. Implementation roadmap

The sequence below is dependency-driven. Actual dates should be set against the AIVAR submission dates and the amount of available development time; no phase should be declared complete without its acceptance checks.

## 18.1 TORQ CODE roadmap

| Phase | Scope | Deliverables | Exit criteria |
|---|---|---|---|
| C0 — Environment check | Python, Ollama, models, workspace, dependencies | Environment report | Runtime and model availability verified |
| C1 — Foundation | Project structure, settings, logging, provider adapter | Runnable Python package | Real local inference call succeeds |
| C2 — Action protocol | Pydantic schemas, structured outputs, parser | Versioned action contract | Valid/invalid model outputs handled correctly |
| C3 — Tool framework | Registry, tool schemas, dispatcher | Working tool registration | Tools can be called independently and validated |
| C4 — Workspace safety | Path guard, secret filtering, read/search/tree tools | Secure inspection tools | Traversal and secret-read tests pass |
| C5 — Agent loop | Model-directed selection, dispatch, observations, termination | Core coding agent | Model dynamically chooses permitted tools; no forced tool order |
| C6 — File modification | Create/write/patch, diff preview, approvals | Controlled editing | Workspace-safe file change with approval test passes |
| C7 — Test execution | Pytest and compile profiles, process manager | Real verification loop | Actual tests execute and results feed back to model |
| C8 — CLI | doctor/init/chat/run/status | Usable terminal product | Demonstration works end to end |
| C9 — Reliability/security | Unit/integration/security/e2e suite | Test report and fixes | Critical safety and regression tests pass |
| C10 — Submission assets | README, diagrams, explainer video, technical report | Complete Project 1 package | All required AIVAR deliverables ready |

## 18.2 TORQ STUDIO roadmap

| Phase | Scope | Deliverables | Exit criteria |
|---|---|---|---|
| S0 — Product contracts | Reuse CODE interfaces; define Studio schemas | Shared contracts | Studio can call CODE services without CLI coupling |
| S1 — Backend foundation | FastAPI, settings, SQLAlchemy, Alembic, PostgreSQL | API + database foundation | Migrations and health endpoint pass |
| S2 — Project/run persistence | Projects, runs, artifacts, events | Persistent project model | CRUD and run record tests pass |
| S3 — Workflow skeleton | LangGraph state and basic nodes | Executable workflow | Deterministic test graph transitions work |
| S4 — Requirements agent | Prompt, schema, validation, approval | Requirements pipeline | Approved/revision loop persists and resumes |
| S5 — Architecture + planning | Design outputs, task DAG, dependency validation | Architecture and planning pipeline | DAG cycle detection and approval gates pass |
| S6 — Developer integration | Developer role delegates tasks to CODE | Shared coding execution | Studio task changes workspace and returns evidence |
| S7 — QA/debug loop | Test node, defect routing, bounded repair | Test/repair workflow | Actual failing test can route to bounded repair |
| S8 — Review/docs/final | Review, docs, traceability, export | Delivery pipeline | Final package links requirements/tasks/tests/artifacts |
| S9 — Frontend MVP | Projects, new run, run console, approvals, artifacts | React application | User can operate complete basic workflow through UI |
| S10 — Recovery/security | Checkpoint resume, audit, security tests | Hardened Studio MVP | Restart/resume and human gates work correctly |
| S11 — Submission assets | README, diagrams, demo, report | Complete Project 2 package | Explainer and technical report demonstrate full pipeline |

## 18.3 Recommended priority order

1. Finish CODE's actual model-directed tool loop.
2. Add safe workspace reads and writes.
3. Add test execution and feedback-driven repair.
4. Verify the complete CODE use case and document its limits.
5. Build Studio persistence and workflow skeleton.
6. Add requirements, architecture and task planning.
7. Integrate the proven CODE engine as the developer tool capability.
8. Add QA, debugging, review and documentation.
9. Add the frontend around a working backend workflow.

Do not invert this order by building an elaborate dashboard before the agent pipeline works.

---

# 19. Risks, limitations and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Local 7B model produces malformed or incorrect actions | Failed runs or unsafe proposals | JSON schema, Pydantic validation, tool allowlist, bounded retries and tests |
| Native tool calling is not reliable for selected model | Tool calls may not appear as structured tool-call objects | Start with structured JSON actions; benchmark native tool calling separately |
| Model misunderstands repository context | Incorrect code edits | Targeted context builder, inspect-before-write, acceptance criteria and tests |
| Prompt injection from project files | Model may request unsafe operations | Treat file content as untrusted; application-level policy; no secret access |
| Path traversal/symlink escape | Workspace data exposure or damage | Canonical path checks and security tests |
| Unrestricted subprocess | Host compromise or unintended changes | No general shell tool; fixed command profiles, timeouts, output limits |
| Endless repair loop | Resource waste | Maximum iterations and repair budgets |
| Multi-agent contradictory outputs | Inconsistent requirements/design | Typed artifacts, approval gates, orchestrator ownership and traceability |
| Agents overwrite each other's files | Corrupted workspace | Sequential execution initially; later task/file ownership and conflict detection |
| Studio state lost on restart | Run cannot continue | Persistent checkpoints and DB transactions |
| Database setup friction | Delays development | Keep DB layer isolated; provide local setup script; test migrations early |
| Model latency | Slow end-to-end runs | Sequential model calls, bounded prompts, small deterministic tools |
| Scope creep | Project not completed | MVP gates, explicit non-goals and phase exit criteria |
| False success report | Misleading demonstration | Evidence-based status: tool results and real exit codes only |
| Framework/API version changes | Integration breakage | Pin dependencies, verify official docs, lock versions and run regression suite |

## 19.1 Known limitations to state honestly

- Local model reasoning quality will be below leading frontier hosted systems on some complex tasks.
- The 4 GB GPU may not hold all model weights; CPU/GPU hybrid execution can be slower.
- The first supported workflows should prioritise Python projects and Pytest.
- Studio's first implementation should be sequential, not a massively parallel autonomous team.
- Automated architecture/review outputs are suggestions and require human validation.
- Local-only execution means no remote multi-user collaboration in MVP.
- Semantic code retrieval, advanced IDE features and autonomous deployment are future enhancements, not baseline capabilities.

---

# 20. Deliverables and acceptance criteria

## 20.1 TORQ CODE deliverables

- Working Python project and install/run instructions.
- Ollama provider integration.
- Versioned action protocol and validation.
- Tool registry and secure workspace tools.
- Model-directed iterative controller.
- Controlled file modification and test execution.
- Run event logs and final report.
- Unit, integration, security and end-to-end tests.
- Architecture diagram and agent-loop explanation.
- README, technical report and explainer video.

### CODE MVP acceptance criteria

- [ ] Runs locally using the configured Ollama model.
- [ ] Accepts a natural-language task.
- [ ] Inspects a real workspace.
- [ ] The model selects tools dynamically from the supplied tool set.
- [ ] Tool calls are schema-validated and policy-checked.
- [ ] Real filesystem operations occur inside the approved workspace.
- [ ] Real observations are fed into subsequent model calls.
- [ ] The controller has a bounded iteration/timeout policy.
- [ ] At least one coding task creates/modifies files and executes real tests.
- [ ] The system reports exact test outcomes and changed files.
- [ ] Traversal, secret-read and forbidden-action tests pass.
- [ ] No success is fabricated when an operation fails.

## 20.2 TORQ STUDIO deliverables

- Backend API and local database schema/migrations.
- Persistent project and run management.
- LangGraph workflow and checkpoint design.
- Requirements, architecture, planning, developer, QA, debugger, review and docs roles.
- Human review/approval gates.
- Integration with TORQ CODE.
- Run state/event visibility and artifact management.
- Frontend MVP.
- Test suite for graph transitions, persistence, approval/resume and end-to-end workflow.
- Architecture/design report, README, explainer video and technical report.

### STUDIO MVP acceptance criteria

- [ ] User can create a project and start a run.
- [ ] Requirements agent creates structured requirements with stable IDs.
- [ ] User can request changes or approve requirements.
- [ ] Workflow pauses and resumes at approval gates.
- [ ] Architecture output is generated from approved requirements.
- [ ] Planner creates a valid task DAG with acceptance criteria.
- [ ] Developer agent delegates a task to TORQ CODE.
- [ ] QA runs actual tests and records outputs/exit codes.
- [ ] Failure can enter a bounded debug/repair loop.
- [ ] Review and documentation stages produce artifacts.
- [ ] Run state and artifacts persist in local storage/database.
- [ ] Final delivery report includes traceability and unresolved items.
- [ ] Application runs without paid external API access.

---

# 21. Demonstration and technical-report plan

## 21.1 TORQ CODE demo outline

1. Show the local environment and configured model.
2. Run `torq doctor`.
3. Open a small sample repository.
4. Submit a natural-language coding task.
5. Show workspace inspection and the model's tool choice.
6. Show a proposed file change and approval gate.
7. Show actual file creation/modification.
8. Run tests and display real output.
9. If a test fails, show the observation being returned and the bounded correction.
10. Show final report, changed files and logs.
11. Demonstrate one rejected unsafe path/action.

## 21.2 TORQ STUDIO demo outline

1. Create a project and provide a small software brief.
2. Show requirements generation and schema validation.
3. Approve or request a requirement revision.
4. Show architecture and technology decision artifact.
5. Show generated task DAG and dependencies.
6. Start implementation through Developer Agent / TORQ CODE.
7. Show QA test execution and actual results.
8. Show a controlled repair cycle.
9. Show approval/review status and workflow checkpoint.
10. Show generated documentation and final delivery package.

## 21.3 Technical report chapters

1. Abstract and project motivation
2. Problem statement and objectives
3. Related concepts: AI coding agents, tool use, ReAct-style loops, multi-agent workflows and human-in-the-loop systems
4. Requirements and scope
5. System architecture
6. Technology selection and trade-offs
7. TORQ CODE implementation
8. TORQ STUDIO workflow and agent roles
9. Security and human approval design
10. Testing methodology and evaluation metrics
11. Results and demonstration scenarios
12. Limitations and failure analysis
13. Future scope
14. Conclusion
15. References

The report must describe what was actually implemented and tested. Planned features must be labelled as planned, not completed.

---

# 22. Architecture decisions summary

| ADR | Decision | Rationale | Revisit when |
|---|---|---|---|
| ADR-001 | Build CODE loop directly in Python | Core learning objective and transparent control | Only if a later product requirement justifies a framework migration |
| ADR-002 | Use Ollama as default inference runtime | Existing local environment and zero additional spend | Local quality/latency becomes unacceptable or user explicitly changes cost policy |
| ADR-003 | Start with schema-constrained JSON actions | Demonstrated on the current local model; straightforward validation/dispatch | Native tool calling passes an explicit model-specific benchmark |
| ADR-004 | Keep tool execution application-controlled | Prevent model output from directly invoking host capabilities | Never remove this control boundary |
| ADR-005 | Use LangGraph for Studio workflow orchestration | Multi-stage state, checkpointing and human interrupts | Reassess if a simpler state machine proves sufficient |
| ADR-006 | Use FastAPI for Studio backend | Python ecosystem and typed API | Reassess only if deployment/scale requirements change materially |
| ADR-007 | Use React + TypeScript + Vite | Suitable local web UI with established component model | Reassess if frontend scope becomes substantially different |
| ADR-008 | Use local PostgreSQL for Studio persistence | Relational workflow data and existing local DB capability | Reassess only if embedded/offline packaging becomes dominant |
| ADR-009 | Use modular monolith initially | Lower operational and debugging overhead | Split services only when independent scaling or isolation is necessary |
| ADR-010 | Execute Studio agents sequentially at first | Local hardware limits and workspace conflict risk | Parallelise after model resource and file-locking tests |
| ADR-011 | Defer vector DB and semantic retrieval | Avoid extra complexity before retrieval need is measured | Add when benchmark tasks show lexical retrieval is inadequate |
| ADR-012 | Exclude paid/cloud runtime dependencies | User's zero-additional-cost requirement | Only upon explicit change to the cost constraint |

---

# 23. Glossary

| Term | Meaning |
|---|---|
| Agent | A model-driven component configured with a role, context, tools and objective |
| Agent loop | Repeated cycle of model decision, validated tool execution, observation and next decision |
| Tool | A deterministic application function exposed through a validated contract |
| Tool registry | Catalogue and dispatcher for approved tools |
| Structured output | Model response constrained to a defined data schema |
| Native tool calling | Model/API response format that returns explicit tool-call objects when supported |
| Observation | Actual output returned by an executed tool |
| Workspace | User-approved project directory accessible to TORQ |
| Human-in-the-loop | A workflow that pauses for human review/approval before proceeding |
| Checkpoint | Persisted workflow state that can be resumed |
| DAG | Directed acyclic graph representing task dependencies |
| SRS | Software Requirements Specification |
| SDD | Software Design Document |
| ADR | Architecture Decision Record |
| Traceability | Links between requirements, tasks, code changes, tests and delivery artifacts |
| Repair budget | Maximum number of automated attempts to fix a failure before escalation |

---

# 24. Technical references

These official references support the technology decisions and should be rechecked when dependencies are pinned. They do not replace implementation testing against the installed versions.

## Ollama

- [Ollama API documentation — tool calling and structured outputs](https://github.com/ollama/ollama/blob/main/docs/api.md)
- [Ollama tool-calling capability documentation](https://github.com/ollama/ollama/blob/main/docs/capabilities/tool-calling.mdx)

## LangGraph

- [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence)
- [LangGraph interrupts / human-in-the-loop](https://docs.langchain.com/oss/python/langgraph/interrupts)

## FastAPI and database layer

- [FastAPI SQL databases tutorial](https://fastapi.tiangolo.com/tutorial/sql-databases/)
- [SQLAlchemy 2.x Session basics](https://docs.sqlalchemy.org/en/20/orm/session_basics.html)
- [SQLAlchemy transaction management](https://docs.sqlalchemy.org/en/20/orm/session_transaction.html)

## Frontend and testing

- [React Learn](https://react.dev/learn)
- [Vite Guide](https://vite.dev/guide/)
- [Pytest Getting Started](https://docs.pytest.org/en/stable/getting-started.html)

---

## Final engineering directive

Build **TORQ CODE first** and prove that its loop is genuinely model-directed, tool-mediated, bounded, secure and evidence-based. Then build **TORQ STUDIO** as a stateful orchestration layer that reuses that proven capability.

Do not prioritise agent count, flashy UI or impressive diagrams over a working execution pipeline. A small system that reliably inspects, changes, tests and explains a real project is more valuable than a large multi-agent demo that only produces plausible text.
