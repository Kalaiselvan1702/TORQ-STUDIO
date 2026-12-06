# TORQ CODE — BUILD YOUR OWN AI CODING AGENT

**PROJECT 1 — TECHNICAL REPORT**  
**AIVER MENTORSHIP PROGRAMME**

---

## Document Information

| Field | Value |
| :--- | :--- |
| **Project Title** | TORQ CODE — Build Your Own AI Coding Agent |
| **Project Category** | Agentic Artificial Intelligence / Autonomous Software Engineering |
| **Project Version** | v0.2.0 (Hardened Remediation Milestone; package `torq-code` `0.1.0`) |
| **Student Name** | Kalaiselvan K |
| **Roll Number** | 2403717674421020 |
| **Department** | Department of Computing |
| **Programme** | M.Sc. Artificial Intelligence and Machine Learning |
| **Academic Year** | Third Year |
| **Mentorship Programme** | AIVER MENTORSHIP PROGRAMME |
| **Repository URL** | `https://github.com/Kalaiselvan1702/TORQ-Code.git` |
| **Active Git Branch** | `feature/v0.2.0-remediation` (Commit `8886e2e`; Protected baseline: `backup/pre-v0.2.0`) |
| **Core Technology Stack** | Python 3.13, FastAPI, Pydantic v2, Typer, LLM APIs (Groq, Google Gemini), Ollama, Docker, SQLite (WAL), JavaScript, HTML, CSS |

*Table 1: Document identification, author metadata, and verified repository baseline.*

---

## Declaration / Authorship Statement

I hereby state that this technical report documents the architecture, implementation, security hardening, and empirical verification of **TORQ CODE — Build Your Own AI Coding Agent** (`torq-code` `0.1.0`, `v0.2.0` hardened remediation milestone), carried out as Project 1 under the **AIVER Mentorship Programme**. All architectural descriptions, source module inventories, configuration parameters, audit remediation outcomes, and automated test results reported in this document correspond directly to the inspected codebase in `E:\Aiver\TORQ` on branch `feature/v0.2.0-remediation`. Previously recorded milestone demonstrations that were not re-executed in the post-remediation live pass are explicitly labeled with their original milestone attribution, and known engineering limitations are stated transparently.

**Author:** Kalaiselvan K (Roll No. 2403717674421020)

---

## Acknowledgement

I express sincere appreciation to the **AIVER Mentorship Programme** for providing the engineering problem statement, structured security-first expectations, and Project 1 evaluation framework that shaped the development of TORQ CODE. Appreciation is also extended to the maintainers of the open-source libraries and runtimes integrated into this project, including Python, FastAPI, Pydantic, Typer, Docker, SQLite, Ollama, Watchdog, DOMPurify, Marked, and Pytest.

---

## Table of Contents

*(Automatically populated with verified page numbers in the DOCX and A4 PDF editions; Markdown section hierarchy below.)*

- Front Matter: Document Information, Declaration, Acknowledgement, List of Figures, List of Tables, Abbreviations
- Chapter 1 — Executive Summary
- Chapter 2 — Introduction and Problem Definition
- Chapter 3 — Project Objectives and Scope
- Chapter 4 — System Overview and Architecture
- Chapter 5 — Autonomous Agent Execution Engine
- Chapter 6 — Execution Modes and Human Approval
- Chapter 7 — Multi-Provider LLM Architecture
- Chapter 8 — Tool Calling and Capability Architecture
- Chapter 9 — Working Memory, Checkpoints and Persistence
- Chapter 10 — Workspace Safety and Snapshot Management
- Chapter 11 — Docker-Based Execution and Validation
- Chapter 12 — Web Dashboard and CLI
- Chapter 13 — Security Engineering
- Chapter 14 — Implementation Environment and Technology Stack
- Chapter 15 — Testing Methodology and Experimental Evaluation
- Chapter 16 — Engineering Challenges and Resolutions
- Chapter 17 — Limitations and Future Enhancements
- Chapter 18 — Learning Outcomes and Engineering Competencies
- Chapter 19 — Conclusion
- References
- Appendices (Appendices A–F)

---

## List of Figures

- **Figure 1:** Overall TORQ CODE System Architecture Across Presentation, Agent Control, Inference, and Isolation Planes
- **Figure 2:** Autonomous Agent Execution Lifecycle inside `AgentController.execute_task()`
- **Figure 3:** Execution Modes (`ASK`, `PLAN`, `AGENT`) and Human Approval State Transitions
- **Figure 4:** `ModelGateway` Request Routing, Privacy Gating, Error Classification, and Failover Pipeline
- **Figure 5:** Structured Tool Dispatch, Permission Enforcement, JSON Schema Validation, and Output Bounding
- **Figure 6:** Workspace Snapshot Lifecycle and Manifest v2 Human-Oversight Pipeline
- **Figure 7:** Hardened Ephemeral Docker Sandbox Architecture (`torq-sandbox:latest`)
- **Figure 8:** Working Memory, Atomic Checkpointing, and SQLite WAL Persistence Recovery Flow
- **Figure 9:** TORQ CODE Web Dashboard Showing Completed Agent Execution and Applied Snapshot (`demo10_live_dashboard.png`)
- **Figure 10:** Live Ask-Mode Workspace Exploration and Particle Synthesis View (`fig_ui_ask_synthesis_view.png`)
- **Figure 11:** Simplified Configuration & Health Modal Displaying Truthful Provider Readiness and Docker Status (`fig_ui_config_health_modal.png`)

---

## List of Tables

- **Table 1:** Document Metadata and Repository Baseline
- **Table 2:** Abbreviations and Technical Terminology
- **Table 3:** Core Subsystem Modules and Engineering Responsibilities
- **Table 4:** Execution Mode Capabilities and Tool Permission Boundaries
- **Table 5:** Canonical Model and Provider Integration Matrix
- **Table 6:** Error Classifier Taxonomy (`ErrorClassifier`) and Gateway Recovery Actions
- **Table 7:** Summary of Registered Capabilities by Permission Category (17 Tools)
- **Table 8:** Ephemeral Docker Sandbox Resource and Security Controls
- **Table 9:** Verified Implementation Environment and Dependency Matrix
- **Table 10:** Current Test Suite Verification Summary (`289 passed`, Post-Commit `8886e2e`)
- **Table 11:** Summary of Live Multi-Provider Probes and Previously Recorded Demonstrations
- **Table 12:** Summary of Audit Findings (`AUD-01`–`AUD-21`) and Engineering Resolutions
- **Table 13:** Complete Registered 17-Tool Capability Inventory (Appendix A)

---

## Abbreviations and Technical Terminology

| Term / Abbreviation | Definition in TORQ CODE Context |
| :--- | :--- |
| **ADS** | Alternate Data Streams (`file:stream` syntax on Windows NTFS filesystems, blocked by workspace path guards) |
| **CLI** | Command-Line Interface implemented with Typer (`torq doctor`, `run`, `ask`, `plan`, `chat`, `init`, `ui`) |
| **CSRF / XSS** | Cross-Site Request Forgery / Cross-Site Scripting |
| **FIFO** | First-In, First-Out bounded queue used in `ModelGateway._switch_events`, `_run_sticky`, and `RunEventBroadcaster` |
| **ITPM / OTPM** | Input Tokens Per Minute / Output Tokens Per Minute (Groq free-tier rate limits) |
| **KB** | `CommonKnowledgeBase` storing project facts and architecture notes under `.torq/knowledge_base.json` |
| **LLM** | Large Language Model acting as the probabilistic planner inside deterministic runtime guardrails |
| **LOC** | Lines of Code (`13,758` Python source LOC across 46 files; `4,960` HTML/CSS/JS LOC in `ui/index.html`; `7,443` test LOC across 32 files) |
| **NTFS** | New Technology File System (Windows filesystem checked via `FILE_ATTRIBUTE_REPARSE_POINT` for junctions) |
| **OOM** | Out of Memory (`exit_code == 137` without timeout tracked by `DockerSandboxManager`) |
| **RBAC / Gate** | Tool-level capability enforcement (`PermissionCategory`: `READ_ONLY`, `CONTROLLED_WRITE`, `DANGEROUS`, `VALIDATION`) |
| **RPD / TPM / TPD** | Requests Per Day / Tokens Per Minute / Tokens Per Day quota windows enforced by upstream APIs |
| **SSE** | Server-Sent Events streaming real-time agent lifecycle and filesystem watcher telemetry |
| **WAL** | Write-Ahead Logging journal mode (`PRAGMA journal_mode=WAL`) enabled in `SQLiteSessionStore` |

*Table 2: Abbreviations and technical terminology referenced across the report.*

---

## Chapter 1 — Executive Summary

**TORQ CODE** (`torq-code` `0.1.0`, milestone `v0.2.0`) is a local-first autonomous AI coding agent engineered to translate natural-language software tasks into verified workspace changes without relinquishing deterministic host safety. Unlike conversational chat wrappers that copy unverified code snippets into clipboard buffers, TORQ CODE surrounds Large Language Model (LLM) reasoning with an explicit orchestration runtime: structured JSON action parsing, task constraint enforcement, disposable snapshot staging, capability-gated tools, hardened ephemeral Docker sandboxes, durable SQLite/checkpoint persistence, and resilient multi-provider failover.

The system addresses a central tension in agentic software engineering: enabling an autonomous agent to inspect repositories, edit multiple files, and run test suites iteratively while guaranteeing that faulty or prompt-injected model outputs cannot corrupt unrelated user files, leak `.env` credentials, or execute arbitrary uncontained host commands.

Architecturally, TORQ CODE cleanly separates concerns across 46 Python modules (`13,758` source LOC) and a self-contained offline dashboard (`4,960` LOC in `src/torq_code/ui/index.html`) organized into eight subsystems: `agent/`, `gateway/`, `providers/`, `tools/`, `execution/`, `workspace/`, `ui/`, and `cli/` + `config/`. Every mutation requested in **AGENT** mode runs inside an isolated `.torq/snapshots/<run_id>/` copy tracked via Manifest v2 baseline hashes rather than touching the real workspace directly. Automated verification (`run_pytest`, `run_python_compile`) executes exclusively inside ephemeral `--read-only`, `--network none`, non-root (`UID 1000`) Docker containers (`torq-sandbox:latest`), and staged diffs reach the user's real repository only after explicit approval (`Approve & Apply` or CLI `/apply`).

Inference requests pass through `ModelGateway`, unifying four canonical models (`openai/gpt-oss-120b` on Groq, `qwen/qwen3.8-27b` on Groq, `gemini-3.8-flash` on Google Gemini, and local `qwen2.5-coder:7b` on Ollama) behind shared contracts, privacy consent gates, thread-safe `CircuitBreaker` protection, zero-token readiness probing, and context-preserving failover.

Following 21 systematic security and reliability audit fixes (`AUD-01`–`AUD-21`) plus Milestone 9–11 cloud restoration and Windows process hardening, the complete automated regression suite (`tests/unit` and `tests/integration`) achieves **289 passed, 0 failed, and 0 skipped** (including 7/7 live Docker E2E container tests), with clean JavaScript validation (`node --check`) and live browser dashboard verification.

---

## Chapter 2 — Introduction and Problem Definition

### 2.1 Evolution Beyond Passive Code Assistants

First-generation LLM coding assistants operated purely in request-response chat loops. Developers supplied snippets manually, received suggested blocks of code, copied changes back into an editor, executed compilers or test runners by hand, and pasted compiler tracebacks back into the prompt. That manual relay placed the developer in the role of runtime glue—slowing iteration and offering no systematic protection against stale file assumptions or partial edits.

Agentic coding systems invert that loop by connecting model inference to filesystem inspection, patch application, and automated test execution. However, shifting from advisory text generation to autonomous tool invocation creates substantial reliability, security, and systems-engineering challenges that cannot be solved merely by calling an LLM API in a `while` loop.

### 2.2 Failure Modes of Naive LLM Loops

Inspecting real agent runs reveals four structural failure classes in unhardened prototypes:

1. **Unconstrained Filesystem Access and Silent Collateral Edits:** An agent allowed to mutate the working tree in place can overwrite unrelated files, follow symlink or Windows NTFS junction targets outside the repository, read secrets from `.env` or SSH directories into prompts, or recreate reference attachments as workspace modules.
2. **Unsafe Host Execution:** Permitting an agent to invoke raw shell strings (`cmd.exe /c`, `subprocess(shell=True)`) or run unverified tests directly on the host exposes developer credentials, local network interfaces, and host processes to accidental damage or prompt-injection payloads embedded in third-party repositories.
3. **Brittle Model Provider Coupling:** Free-tier cloud APIs experience daily quota exhaustion (`429 RESOURCE_EXHAUSTED`), per-minute token throttling (`TPM`/`TPD`), model-specific tool-call schema errors (`400 tool_use_failed`), and network outages. Systems without strict error classification either hang retrying exhausted quotas, swallow failures by flipping silently between models mid-run, or crash the active session.
4. **Loop Stall, State Corruption, and Desktop Interference:** Without duplicate-call detection, schema validation, atomic persistence, and Win32 subprocess suppression (`CREATE_NO_WINDOW`), long runs oscillate indefinitely, lose progress across restarts, leak SQLite locks (`PermissionError`), or flash distracting Command Prompt windows across desktop environments.

### 2.3 Problem Statement

Design and engineer a local-first, provider-agnostic autonomous coding agent (**TORQ CODE**) that enforces deterministic safety boundaries, snapshot isolation, ephemeral Docker test validation, human-in-the-loop approval gates, durable restart recovery, and resilient cloud-to-local failover across both CLI and offline web dashboard interfaces, verified through repeatable unit, integration, security, and live execution tests.

---

## Chapter 3 — Project Objectives and Scope

### 3.1 Project 1 Engineering Objectives

Within the **AIVER Mentorship Programme** curriculum, Project 1 targets end-to-end ownership of a personal autonomous coding agent built on ten concrete capabilities verified in the current repository:

1. **Autonomous Reasoning and Execution Loop:** Implement `AgentController.execute_task()` realizing **Understand → Reason → Plan → Select Tools → Execute → Observe → Correct → Validate → Deliver**.
2. **Multi-Provider Inference Gateway:** Support four canonical models across Groq (`openai/gpt-oss-120b`, `qwen/qwen3.8-27b`), Google Gemini (`gemini-3.8-flash`), and local zero-egress Ollama (`qwen2.5-coder:7b`) with normalized message, tool, and response contracts.
3. **Structured Tool Calling:** Register and enforce 17 schema-validated, timeout-bounded tools classified across `READ_ONLY`, `CONTROLLED_WRITE`, `DANGEROUS`, and `VALIDATION` permission categories.
4. **Multi-File Code Creation and Controlled Mutation:** Enable cohesive creation, patching, and targeted editing governed by prompt-extracted `TaskConstraints` (`target_files`, negative exclusions, creation restrictions, protected deletions).
5. **Observation and Iterative Error Correction:** Feed `ToolResult` failures, action validation errors, and Docker `pytest` / `py_compile` diagnostics back into bounded repair iterations while halting oscillating cycles.
6. **Workspace Protection and Snapshot Staging:** Restrict all paths strictly inside workspace boundaries (blocking traversal, NTFS junctions, symlinks, and secrets) and isolate all Agent edits in Manifest v2 snapshots until approved.
7. **Isolated Docker Verification:** Run `pytest` and syntax checks inside disposable `--read-only`, `--network none`, non-root containers (`torq-sandbox:latest`) with guaranteed cleanup.
8. **Durable State and Resumption:** Persist conversations, working memory, execution plans, ledger events, and pause checkpoints across server restarts with regex secret scrubbing.
9. **Interactive Web Dashboard and CLI:** Provide a zero-CDN FastAPI + vanilla JS web dashboard with SSE telemetry and a rich Typer CLI (`doctor`, `run`, `ask`, `plan`, `chat`, `init`, `ui`, `config`).
10. **Security Hardening and Clean Packaging:** Remediate XSS, command injection, git flag injection, path traversal, auth bypass, and packaging gaps verified in an isolated wheel installation.

### 3.2 Explicit Scope Boundary (Project 1 vs. Project 2)

TORQ CODE strictly fulfills **Project 1 (Single Autonomous Personal Coding Agent)**. Multi-agent swarm orchestration, IDE extension hosting, distributed worker clusters, and **TORQ STUDIO / Project 2** features are intentionally outside this scope and are not claimed as implemented capabilities.

---

## Chapter 4 — System Overview and Architecture

TORQ CODE adopts a layered control architecture in which the LLM proposes actions asynchronously, while Python subsystems own workspace visibility, security policy, tool dispatch, process control, and persistence.

![Figure 1: Overall TORQ CODE System Architecture](assets/diagrams/fig_01_system_architecture.png)

*Figure 1: Overall TORQ CODE system architecture showing control, inference, workspace/sandbox, and persistence flow across layers.*

```mermaid
flowchart LR
    User["Developer (Web Browser / CLI)"] -->|"X-TORQ-Token + Cookie / Typer"| API["FastAPI App & CLI"]
    API -->|"Single Active Run / Session"| AC["AgentController"]
    AC -->|"Phase + Events"| EB["RunEventBroadcaster (Bounded FIFO SSE)"]
    AC -->|"Constraints & Plan Gate"| TC["TaskConstraints & WorkingMemory"]
    AC -->|"InferenceRequest"| MG["ModelGateway"]
    MG -->|"CircuitBreaker + ErrorClassifier"| PR["Providers: Groq | Gemini | Ollama"]
    AC -->|"ToolCallRequest"| TR["ToolRegistry (17 Tools)"]
    TR -->|"Path & Secret Checks"| WS["Workspace Guard & Manifest v2 Snapshots"]
    TR -->|"pytest / py_compile"| DK["DockerSandboxManager (torq-sandbox:latest)"]
    API -->|"WAL + Secret Scrub"| SQL["SQLiteSessionStore (.torq/sessions.db)"]
```

### 4.1 Subsystem Responsibility Matrix

| Package / Module | Primary Classes / Functions | Core Architectural Responsibility |
| :--- | :--- | :--- |
| `src/torq_code/agent/` | `AgentController`, `TaskConstraints`, `WorkingMemory`, `RunCheckpointManager`, `RunState`, `RunEventBroadcaster`, `ExecutionPlanTracker` | Orchestrates reasoning loop, mode prompts, loop/cycle detection, adaptive budgets, checkpoints, and SSE ledger telemetry |
| `src/torq_code/gateway/` | `ModelGateway`, `ModelRegistry`, `CircuitBreaker`, `classify_error`, `InferenceRequest`, `InferenceResponse` | Provider-agnostic routing, privacy gates, per-run sticky affinity, `RLock` circuit breaking, error classification, and safe model catalog |
| `src/torq_code/providers/` | `GroqProvider`, `GeminiProvider`, `OllamaProvider`, `OllamaRuntimeManager` | Wire-format translation, independent Groq credentials, zero-token probes, cached readiness status, local daemon lifecycle |
| `src/torq_code/tools/` | `ToolRegistry`, `create_default_registry`, filesystem/mutation/testing handlers | Schema validation, mode/approval gating, asyncio timeouts, bounded output truncation, and 17 capability implementations |
| `src/torq_code/execution/` | `DockerSandboxManager`, `DockerHealthManager`, `process.py`, `sandbox.Dockerfile` | Ephemeral non-root `--network none` containers, Windows `CREATE_NO_WINDOW` subprocess safety, and orphan container cleanup |
| `src/torq_code/workspace/` | `resolve_safe_path`, `is_symlink_or_junction`, `is_secret_path`, `WorkspaceSnapshotManager`, `WorkspaceWatcher` | Boundary enforcement, Windows reparse/secret checks, Manifest v2 snapshotting/diff/apply, debounced file change streaming |
| `src/torq_code/ui/` | `create_ui_app`, `SQLiteSessionStore`, `scrub_secrets`, `index.html`, `static/vendor/*` | Localhost API security, auth middleware, 35+ REST/SSE routes, SQLite WAL storage, offline vanilla JS/Tailwind frontend |
| `src/torq_code/config/` & `cli/` | `Settings`, `.env.example`, Typer CLI `app` | Typed environment settings, masked key display, CLI commands (`doctor`, `config`, `run`, `ask`, `plan`, `chat`, `init`, `ui`) |

*Table 3: Core subsystem modules and engineering responsibilities verified in `src/torq_code/`.*

---

## Chapter 5 — Autonomous Agent Execution Engine

An ordinary chatbot generates a single completion conditioned only on static prompt text. By contrast, **TORQ CODE** operates a closed-loop cybernetic controller (`AgentController.execute_task()` in `src/torq_code/agent/controller.py`) in which deterministic Python code manages state, constrains behavior, executes real tools, captures verified environment observations, and iterates until completion criteria or safety guardrails fire.

![Figure 2: Autonomous Agent Execution Lifecycle](assets/diagrams/fig_02_agent_execution_lifecycle.png)

*Figure 2: End-to-end execution lifecycle inside `AgentController.execute_task()`, mapping the nine stages from task understanding to validated delivery.*

```mermaid
flowchart LR
    U["1. Understand"] --> R["2. Reason"]
    R --> P["3. Plan"]
    P --> S["4. Select Tools"]
    S --> E["5. Execute"]
    E --> O["6. Observe"]
    O --> C["7. Correct"]
    C --> V["8. Validate"]
    V --> D["9. Deliver / Stage"]
    C -.->|"Next Bounded Iteration"| R
```

### 5.1 Stage-by-Stage Execution Walkthrough

1. **Understand (`RunPhase.INITIALIZING` & `INSPECTING`):** Upon entry, `execute_task()` either restores an explicit `RunCheckpoint` (`is_resume_intent()`) or generates a fresh `run_id`/`task_id`, extracts immutable `TaskConstraints` via `extract_task_constraints()` (capturing target files, negative exclusions, file creation/deletion permissions, and read-only reference attachments), and tunes `initial_budget` via `determine_adaptive_budget()`. In `ExecutionMode.AGENT`, an isolated snapshot is created at `.torq/snapshots/<run_id>/` and bound as `exec_workspace_root`.
2. **Reason & Plan:** Depending on the mode (`ASK`, `PLAN`, or `AGENT`), `AgentController` injects `ASK_SYSTEM_PROMPT`, `PLAN_SYSTEM_PROMPT`, or `AGENT_SYSTEM_PROMPT` appended with `active_constraints.to_system_prompt_block()`, workspace knowledge notes (`CommonKnowledgeBase`), and structured `WorkingMemory` context into the message list.
3. **Select Tools & Action Parsing (`action_protocol.py`):** Only mode-permitted tool schemas are sent (`PermissionCategory.READ_ONLY` in `ASK`/`PLAN`; all 17 tools in `AGENT`). Additionally, `controller.py` sets `contains_code_context=True` whenever workspace snippets or attachments exist. Provider replies pass through `parse_action_from_response()`, accepting native function calls (`ResponseKind.TOOL_CALLS`) or structured JSON payloads (`tool_call`, `final_response`, `clarification_needed`, `approval_required`). Invalid formats raise `ActionValidationError`, injecting corrective schema guidance back into the conversation without crashing the run.
4. **Execute & Observe:** Before execution, every tool call passes three deterministic filters: (a) mode permission verification, (b) `active_constraints.validate_tool_call()`, and (c) signature loop tracking. Each normalized signature (`tool_name` + serialized arguments) is appended to `tool_call_history` prior to halt checks (`AUD-16`). `ToolRegistry.execute()` enforces `requires_approval` via the active approval callback, validates JSON Schema types, applies `asyncio.wait_for()`, and truncates oversized outputs at `51,200` bytes by default. Outcomes (`TOOL_RESULT.success`) are appended as `MessageRole.TOOL` messages and logged to `RunState.events` + `RunEventBroadcaster`.
5. **Correct & Validate:** Failed tool attempts (missing target file, syntax mismatch, failing pytest assertion) remain in conversation history so the model diagnoses errors and invokes corrective patches (`edit_file`, `apply_patch`, `run_pytest`, `run_python_compile`), bounded by `max_repair_attempts` and loop guards. Both consecutive identical mutation calls and oscillating `A → B → A → B` loops trigger clean `RunPhase.FAILED` halts with `agent.failed` SSE events.
6. **Deliver & Guardrails:** On final synthesis, `AgentController` applies two critical exit safeguards: (a) in `ASK` mode, hitting `max_iterations` after gathering read observations invokes `_synthesize_observations()` with tools disabled so the user receives an answer grounded in inspected files; (b) in `AGENT` mode, if `require_target_modification=True` and zero files changed before iteration exhaustion, the run marks `RunPhase.FAILED` rather than falsely claiming completion.

---

## Chapter 6 — Execution Modes and Human Approval

TORQ CODE isolates user intent across three distinct modes (`ExecutionMode` in `src/torq_code/agent/memory.py`) so exploratory questions or architectural design never risk unintended workspace writes.

![Figure 3: Execution Modes and Human Approval State Transitions](assets/diagrams/fig_03_mode_state_transitions.png)

*Figure 3: Execution mode boundaries and human-in-the-loop approval state machine governing Plan promotion and snapshot application.*

```mermaid
stateDiagram-v2
    [*] --> ASK: "READ_ONLY Tools (6) Only"
    [*] --> PLAN: "READ_ONLY + proposed_plan"
    PLAN --> PLAN_APPROVED: "POST /api/sessions/{sid}/plan/approve"
    PLAN_APPROVED --> AGENT: "Explicit User Agent Trigger"
    [*] --> AGENT: "Snapshot Created + All 17 Tools"
    ASK --> COMPLETED: "Final Synthesis / Zero Mutations"
    AGENT --> AWAITING_APPROVAL: "Snapshot Staged"
    AWAITING_APPROVAL --> COMPLETED: "Approve & Apply"
    AWAITING_APPROVAL --> CANCELLED_FAILED: "Discard"
    AGENT --> PAUSED: "Pause / Iteration Limit (Checkpoint)"
```

### 6.1 Mode Comparison and Oversight Gates

| Execution Mode | Permitted Tool Categories | Mutates Workspace / Snapshot | Human Gate Behavior |
| :--- | :--- | :--- | :--- |
| **ASK (`ask`)** | `READ_ONLY` (6 tools) | None (strictly read-only; skips snapshot creation; preserves existing task WorkingMemory) | Direct read-only answer; observation synthesis if iteration cap reached |
| **PLAN (`plan`)** | `READ_ONLY` (6 tools) | None (`WorkingMemory.proposed_plan` saved with `plan_approved=False`) | Never auto-promotes (`AUD-16`); requires `POST /api/sessions/{sid}/plan/approve` or `approve_plan=True` before AGENT execution |
| **AGENT (`agent`)** | `READ_ONLY`, `CONTROLLED_WRITE`, `DANGEROUS`, `VALIDATION` (all 17 tools) | Mutates `.torq/snapshots/<run_id>/` only | Write/dangerous checks consult approval callback; staged host diff requires explicit **Approve & Apply** (UI) or `--apply` / `/apply` (CLI), or **Discard** |

*Table 4: Execution mode capabilities, mutation scope, and human oversight gates.*

---

## Chapter 7 — Multi-Provider LLM Architecture

To prevent vendor lock-in while accommodating strict zero-cost constraints and offline fallback, inference traverses `ModelGateway` (`src/torq_code/gateway/model_gateway.py`) and immutable cloned specifications in `ModelRegistry` (`src/torq_code/gateway/model_registry.py`).

![Figure 4: ModelGateway Multi-Provider Routing and Failover Pipeline](assets/diagrams/fig_04_model_gateway_routing.png)

*Figure 4: `ModelGateway` request pipeline integrating privacy gating, thread-safe circuit breaking, error classification, and provenance-preserving failover.*

```mermaid
flowchart LR
    Req["InferenceRequest"] --> Cons["Privacy & Consent Gate"]
    Cons --> Ord["Provider Order Builder"]
    Ord --> CB["CircuitBreaker Check (RLock)"]
    CB --> Adp["Selected Provider Adapter"]
    Adp --> Ret["Bounded Retry (TPM <=40s)"]
    Ret --> Cls["ErrorClassifier"]
    Cls -->|"SURFACE"| Surf["Safety Refusal Propagated"]
    Cls -->|"SKIP"| Skip["Auth / 404 Skipped + Cached"]
    Cls -->|"FAILOVER"| Fail["Quota Exhausted -> Next Provider"]
    Cons -.->|"Cloud Disabled"| Local["Ollama Local Fallback"]
```

### 7.1 Canonical Four-Model Registry

| Order | Display Name | Provider | Canonical Model ID | Credential Key (`Settings`) | Notable Protocol / Quota Behavior |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **1** | Groq GPT-OSS 120B | `groq` | `openai/gpt-oss-120b` | `GROQ_API_KEY` | Native tool calling; `8,000 TPM` / `200,000 TPD` free tier; tool turns capped at `1,800 max_tokens` default |
| **2** | Groq Qwen3.8-Coder 27B | `groq` | `qwen/qwen3.8-27b` | `GROQ_QWEN_API_KEY` | Dedicated credential separation (`resolve_groq_credential`); `reasoning_format="parsed"`; tool turns capped at `900 max_tokens` default; multimodal image URL extraction (up to 3) |
| **3** | Gemini 3.8 Flash | `gemini` | `gemini-3.8-flash` | `GEMINI_API_KEY` | `HttpRetryOptions(attempts=1)` fail-fast quota handling; `ThinkingConfig` + `thought_signature` round-trip preservation |
| **4** | Ollama Qwen2.5-Coder 7B | `ollama` | `qwen2.5-coder:7b` | None (Local HTTP) | Zero network egress; case-insensitive installed tag lookup (resolves host `Qwen2.5-Coder:7B`); background auto-start via `OllamaRuntimeManager` |

*Table 5: Canonical model specifications inspected in `ModelRegistry` (`CANONICAL_MODELS`) and provider adapters.*

### 7.2 Gateway Controls, Classification, and Provenance

- **Privacy & Cloud Egress Gates (`_check_cloud_consent`):** Before touching any cloud adapter, `ModelGateway` blocks cloud routing if `allow_cloud_inference=False` and skips cloud providers whenever `contains_code_context=True` while `allow_cloud_code_context=False`, cascading transparently to local `ollama`.
- **Credential Synchronization (`sync_settings`):** Added during Milestone 11 across `ModelGateway`, `GroqProvider`, `GeminiProvider`, and `OllamaProvider` so task-scoped settings propagate into cached SDK clients and clear stale runtime status maps when credentials change.
- **Zero-Token Readiness Probing:** Both `GeminiProvider` (`client.aio.models.get()`) and `GroqProvider` (`client.models.retrieve()`) expose metadata probes paired with TTL runtime caches (`Configured`, `Reachable`, `Rate Limited`, `Quota Exhausted`, `Invalid Credentials`, `Model Unavailable`). `/api/status` and `/api/models` expose truthful readiness instead of optimistically labeling unprobed or quota-exhausted providers `"Ready"`.
- **Groq Stability Fixes:** Removed silent internal cross-model switching inside `GroqProvider.complete()`, classified HTTP `400 tool_use_failed` as `ProviderResponseError` (1 repair retry, zero circuit-breaker poisoning), differentiated short per-minute TPM resets (`<= 45s`) from daily TPD exhaustion (`> 90s` or `"tpd"`), and prevented short TPM waits from tripping long `CircuitBreaker` lockouts.
- **Error Taxonomy and Failover Provenance:** `ErrorClassifier` (`src/torq_code/gateway/error_classifier.py`) maps errors deterministically:

| Exception Type | Gateway `ErrorAction` | Max Retries | Failover Behavior & Provenance |
| :--- | :--- | :---: | :--- |
| `ProviderSafetyRefusalError` | `SURFACE` | 0 | Never fails over across providers (`AUD-08`); surfaces directly |
| `ProviderAuthError` / `ProviderUnavailableError` | `SKIP` | 0 | Skips misconfigured/404 provider immediately and caches status |
| `ProviderQuotaError` | `RETRY` (if `<=40s`) / `FAILOVER` | <=2–3 | Short TPM waits retry primary model; daily quotas (`>40s`) cascade immediately |
| `ProviderTransientError` | `RETRY` | <=2 | Bounded backoff (`min(2**attempt, 5)`s), then cascades |
| `ProviderResponseError` | `RETRY` | 1 | Single repair retry; resets cleanly without tripping outage breaker |

*Table 6: `ErrorClassifier` error taxonomy and failover control flow.*

`ModelGateway` retains `primary_error`, `requested_provider`, `requested_model`, `active_provider`, `active_model`, `fallback_used`, and sanitized `fallback_reason` (attributing the primary failure accurately instead of overwriting it with downstream fallback errors). `CircuitBreaker` uses `threading.RLock()` and single-probe `try_acquire()` in `HALF_OPEN` state (`AUD-15`).

---

## Chapter 8 — Tool Calling and Capability Architecture

The capability boundary in `src/torq_code/tools/` mediates every interaction between model decisions and the filesystem or sandbox. `create_default_registry()` (`src/torq_code/tools/registry.py`) registers **17 tools** across three implementation modules (`filesystem.py`, `mutations.py`, `testing.py`).

![Figure 5: Structured Tool Dispatch and Permission Pipeline](assets/diagrams/fig_05_tool_permission_pipeline.png)

*Figure 5: Deterministic validation and isolation pipeline applied to every tool invocation inside `ToolRegistry.execute()` and `AgentController`.*

```mermaid
flowchart LR
    Act["ToolCallAction"] --> Mode["Mode Gate (ASK/PLAN: READ_ONLY)"]
    Mode --> Cons["TaskConstraints Check"]
    Cons --> Appr["Approval Callback Check"]
    Appr --> Val["JSON Schema Type & Unknown Key Validation"]
    Val --> Exec["asyncio.wait_for(timeout_seconds)"]
    Exec --> Bound["Truncate Output >51,200B -> ToolResult"]
```

### 8.1 Capability Classification Summary

| Category | Count | `requires_approval` | Timeout (s) | Tools (`create_default_registry`) |
| :--- | :---: | :---: | :---: | :--- |
| `read_only` | 6 | `False` | 60 | `list_files`, `get_project_structure`, `read_file`, `search_in_files`, `search_files`, `search_code` |
| `controlled_write` | 6 | `False` (2) / `True` (4) | 60 | `create_file` (`False`), `create_directory` (`False`), `write_file` (`True`), `edit_file` (`True`), `apply_patch` (`True`), `rename_file` (`True`) |
| `dangerous` | 3 | `True` | 60 | `delete_file`, `delete_directory`, `delete_directory_recursive` |
| `validation` | 2 | `False` | 30 / 90 | `run_python_compile` (30s), `run_pytest` (90s) |

*Table 7: Summary of registered tools by permission category, approval defaults, and execution timeouts (complete schema inventory in Appendix A).*

### 8.2 Schema Validation, Approval, and Bounded Feedback

Before a tool executes, `ToolRegistry.validate_arguments()` rejects non-dict payloads, unknown parameter keys, missing required fields, and primitive/array element type mismatches with `ToolValidationError`. Tools whose metadata defines `requires_approval=True` require `approved=True` from the active policy callback (`ToolPermissionError` otherwise; during Agent snapshot execution, mutations inside the isolated snapshot are permitted except for protected secret/system directories such as `.torq`, `.git`, `.venv`, `.env*`, and root `.`). Execution runs under `asyncio.wait_for()`, converts timeouts to `ToolTimeoutError`, truncates UTF-8 outputs exceeding `51,200` bytes cleanly, and feeds structured error messages back to the model for autonomous recovery.

---

## Chapter 9 — Working Memory, Checkpoints and Persistence

Long-running coding tasks span multiple iterations, model switches, and server restarts. TORQ CODE isolates per-task state (`RunState`, `WorkingMemory`), workspace knowledge (`CommonKnowledgeBase`), atomic JSON checkpoints (`RunCheckpointManager`), and durable session records (`SQLiteSessionStore`).

![Figure 8: Persistence, Checkpointing, and Recovery Lifecycle](assets/diagrams/fig_08_persistence_checkpoint_lifecycle.png)

*Figure 8: Unified secret-scrubbed atomic checkpointing and SQLite WAL session persistence pipeline enabling restart and resume recovery.*

```mermaid
flowchart LR
    State["RunState + WorkingMemory + Checklist"] --> Scrub["scrub_secrets()"]
    Scrub --> Temp["Write .tmp -> os.replace()"]
    Scrub --> SQL["SQLiteSessionStore (WAL + closing())"]
    Temp --> CP["RunCheckpointManager (.torq/checkpoints/)"]
    SQL --> Rec["Restart Recovery (last_paused_run_id & resume intent)"]
    CP --> Rec
```

- **Working Memory (`agent/memory.py`):** Captures `task_id`, `task_goal`, `active_mode`, `proposed_plan`, explicit `plan_approved` state, `plan_steps`, `facts_discovered`, `files_modified`, and `decisions_made`, serialized cleanly for context continuity across mid-run provider failovers (`to_failover_context()`). In `ASK` mode, existing session working memory is treated read-only and archived `task_history` is isolated per Agent/Plan task.
- **Run State & Checkpointing (`state.py`, `checkpoint.py`):** Each run records immutable `LedgerEvent` entries and saves `.torq/runs/<run_id>/state.json`. When paused by the user (`Cancel / Pause`) or iteration exhaustion, `RunCheckpointManager.save_checkpoint()` writes `iteration`, `messages`, `working_memory`, `checklist`, `repair_attempts`, `requested_provider/model`, `active_provider/model`, and `snapshot_id` via atomic `.tmp` + `.replace()`. Natural-language resume patterns (`"continue"`, `"resume"`, verified by `is_resume_intent()`) restore exact execution context on subsequent tasks.
- **SQLite Session Storage (`ui/session_store.py`):** Uses Python `sqlite3` with `PRAGMA journal_mode=WAL`, `PRAGMA busy_timeout=5000`, `BEGIN IMMEDIATE` schema migrations, and `contextlib.closing()` wrappers on every database operation to eliminate Windows file-handle `PermissionError` locks. On corruption (`sqlite3.DatabaseError`), TORQ CODE automatically renames the corrupt database and WAL sidecars to `.corrupt.<timestamp>` and rebuilds a clean database.
- **Secret Scrubbing (`scrub_secrets()`):** Recursively redacts API keys (`AIza...`, `gsk_...`, `sk-...`, `sk-ant-...`, GitHub `ghp_`/`github_pat_`, AWS `AKIA...`), PEM private keys, `Bearer` headers, and `KEY=value` pairs before persistence to SQLite, `knowledge_base.json`, `projects.json`, checkpoints, or `RunState`.

---

## Chapter 10 — Workspace Safety and Snapshot Management

Filesystem confinement in `src/torq_code/workspace/__init__.py` and transactional staging in `src/torq_code/workspace/snapshot.py` guarantee that autonomous experimentation never damages the user's real repository or leaks sensitive files.

![Figure 6: Workspace Snapshot Lifecycle and Manifest v2 Pipeline](assets/diagrams/fig_06_snapshot_lifecycle.png)

*Figure 6: Transactional snapshot staging and Manifest v2 application pipeline protecting large binaries and concurrent host additions.*

```mermaid
flowchart LR
    Host["Host Workspace"] --> Guard["Path / Link / Secret Guards"]
    Guard --> Snap["create_snapshot() (Skips >10MB & .git)"]
    Snap --> Man["Manifest v2 (.torq_meta/manifest.json)"]
    Man --> Mut["Isolated AGENT Mutations"]
    Mut --> Diff["get_pending_changes() SHA-256 Diff"]
    Diff --> Dec{"Human Review"}
    Dec -->|"Approve & Apply"| Apply["Write Changes + Protect Uncopied Files"]
    Dec -->|"Discard"| Drop["Delete Snapshot Only"]
```

### 10.1 Confinement, Windows Reparse Handling, and Secret Filtering

- **Canonical Path Resolution & Windows Edge Cases:** `resolve_safe_path()` and `canonicalize_workspace_path()` reject null bytes (`\x00`), Windows drive letters (`C:`), UNC paths (`\\server\share`), NTFS Alternate Data Streams (`:`), and directory traversal (`..`), verifying containment via `.resolve().relative_to(root)`. Trailing spaces and dots in Windows filenames (e.g., `.env `, `.env.`) are normalized prior to `is_secret_path()` matching (`AUD-17`).
- **Symlink & NTFS Junction Detection:** `is_symlink_or_junction()` inspects both `Path.is_symlink()` and Win32 file attributes (`os.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT`). `os.walk(..., followlinks=False)` and strict reparse filtering operate across directory trees, search tools, `/api/search`, snapshot creation, and container diff extraction (`AUD-06`).
- **TaskConstraints Protection:** `extract_task_constraints()` excludes negated file mentions (e.g., `"do not modify notes.md or legacy.py"`), preserves case-insensitive forward-slash relative matching (`_paths_match()`), enforces `allow_file_creation=False` restrictions, and separates read-only reference attachments from workspace mutations (`M9` fix).

### 10.2 Manifest v2 Transactional Snapshots

When creating a snapshot, `WorkspaceSnapshotManager.create_snapshot()` copies repository files (omitting `.git`, `.venv`, `.torq`, secrets, symlinks/junctions, and binary files exceeding `10 MB`) and writes an atomic **Manifest v2** index (`.torq_meta/manifest.json` storing `files` hashes and `dirs`). Because `get_pending_changes()` and `apply_snapshot()` strictly compare removals against the baseline manifest, files over 10 MB that were excluded from copying and concurrent host files added by the developer during a run are **never** mistakenly flagged as deleted or removed upon approval (`AUD-07`).

---

## Chapter 11 — Docker-Based Execution and Validation

Executing model-authored code or `pytest` scripts directly on a developer's workstation presents unacceptable security and stability hazards (network exfiltration, credential reading, fork bombs, or host mutation). TORQ CODE enforces container isolation for all validation actions (`run_pytest`, `run_python_compile`).

![Figure 7: Hardened Ephemeral Docker Sandbox Architecture](assets/diagrams/fig_07_docker_sandbox_architecture.png)

*Figure 7: Ephemeral hardened `torq-sandbox:latest` container isolation controls, resource quotas, and guaranteed cleanup.*

```mermaid
flowchart TB
    Call["Validation Tool (run_pytest / run_python_compile)"] --> HM["DockerHealthManager (Packaged sandbox.Dockerfile)"]
    HM -->|"Arg/Flag Injection Guard"| Run["docker run (torq-sandbox:latest)"]
    subgraph Sandbox["Ephemeral Hardened Container"]
        Flags["--read-only | --user 1000:1000 | --cap-drop ALL | --network none"]
        Limits["512m RAM / swap | 1.5 CPUs | 100 PIDs | --tmpfs /tmp:noexec,nosuid,64m"]
        Mount["Snapshot Mounted /workspace:rw | stdin=DEVNULL | <=256KB Streams"]
    end
    Run --> Sandbox
    Sandbox --> Clean["asyncio.shield(docker rm -f) + OOM (exit 137) + Orphan Reaper"]
```

### 11.1 Sandbox Security Controls and Boundaries

| Hardening Control | Configured Flag / Enforcement (`DockerSandboxManager`) | Mitigated Threat |
| :--- | :--- | :--- |
| Immutable RootFS | `--read-only` | Prevents persistence or tampering with system binaries inside the container |
| Non-Root Runner | `--user 1000:1000` (`sandboxuser` in `sandbox.Dockerfile`) | Drops container root privileges |
| Capability Removal | `--cap-drop ALL --security-opt no-new-privileges` | Blocks kernel capability abuse and privilege escalation via setuid |
| Network Denial | `--network none` (`network_disabled=True` default) | Blocks data exfiltration, C2 traffic, and local LAN/localhost probing |
| Restricted TempFS | `--tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777` | Permits scratch files without executable binaries in `/tmp` |
| Resource Caps | `--memory 512m --memory-swap 512m --cpus=1.5 --pids-limit=100` | Mitigates memory exhaustion and fork bombs; detects OOM (`exit_code == 137`) |
| Execution Hygiene | `stdin=asyncio.subprocess.DEVNULL`, 256 KB stream cap, `asyncio.shield(rm -f)` | Prevents `-i` stdin hangs, log memory floods, and orphaned containers |
| Injection Guards | Rejects target args starting with `-` or escaping snapshot root | Blocks pytest option injection (`-o`, `--import-mode`, arbitrary Python flags) |

*Table 8: Ephemeral Docker sandbox resource and security controls verified in `src/torq_code/execution/sandbox.py`.*

**Isolation Boundaries:** Container isolation assumes standard OS/Docker Engine kernel namespaces and requires Docker Engine/Desktop to be available when executing validation tools (if Docker is unreachable, validation tools fail closed immediately with `SandboxNotAvailableError`). Container isolation does not claim bare-metal hypervisor equivalence against kernel zero-day vulnerabilities, and the base image is tagged (`torq-sandbox:latest`) rather than pinned to an external SHA-256 digest in `sandbox.Dockerfile` (`AUD-20`).

---

## Chapter 12 — Web Dashboard and CLI

TORQ CODE exposes all agent capabilities through a local FastAPI dashboard (`src/torq_code/ui/app.py`, `index.html`) and a full-featured Typer CLI (`src/torq_code/cli/__init__.py`).

### 12.1 Web Dashboard Architecture and Security

- **Offline-First Static Assets:** Following `AUD-11`, all frontend dependencies (Tailwind CSS, DOMPurify, Marked, Highlight.js, FontAwesome CSS/webfonts) are vendored locally under `/static/vendor/` with zero external CDN requests.
- **API & Auth Middleware (`local_api_security_middleware`):** Restricts host origins to localhost (`127.0.0.1`, `localhost`, `::1`, `[::1]`), issues cryptographic per-server `X-TORQ-Token` headers paired with `HttpOnly; SameSite=Strict` cookies (`AUD-12`), enforces HTTP `409 Conflict` against concurrent `/api/task` executions (`AUD-15`), and sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: no-referrer`.
- **REST & Real-Time SSE Surface:** Over 35 routes cover workspace file lazy-loading (`/api/workspace/children`), project creation/removal (`/api/projects*`), IDE launch without shell expansion (`/api/ide/open`), git branch switching (`/api/branch/switch`), read/write file inspection, privacy toggles, simplified model listing/selection (`/api/models*`), live execution event SSE (`/api/runs/{run_id}/stream`), watcher streaming (`/api/workspace/stream`), Plan approval (`/api/sessions/{sid}/plan/approve`), and snapshot Approve & Apply / Discard workflows.
- **Clean User-Facing Model Selector:** UI model cards render strictly clean model names (`Groq GPT-OSS 120B`, `Groq Qwen3.8-Coder 27B`, `Gemini 3.8 Flash`, `Ollama Qwen2.5-Coder 7B`) and minimal live readiness pills (`Active`, `Configured`, `Reachable`, `Rate Limited`, `Quota Exhausted`, `Unavailable`, `Operational`, `Offline`), hiding all internal environment variable names (`GROQ_API_KEY`, `GROQ_QWEN_API_KEY`, `GEMINI_API_KEY`) and endpoint URLs.

### 12.2 Actual Application Dashboard Evidence

![Figure 9: TORQ CODE Web Dashboard Completed Agent Run](assets/screenshots/fig_ui_demo10_dashboard.png)

*Figure 9: Live Web Dashboard (previously recorded Demo 10 evidence) depicting the project explorer, workspace tree, Agent execution trace (`read_file`, `write_file`, `run_python_compile`), and confirmed workspace snapshot application (`Changes approved and applied to workspace`).*

![Figure 10: Ask Mode Synthesis and Workspace Tree](assets/screenshots/fig_ui_ask_synthesis_view.png)

*Figure 10: Web Dashboard during Ask-mode synthesis showing project/file tree navigation, ASK mode selector pill, and the live execution indicator.*

![Figure 11: Simplified Configuration and Health Modal](assets/screenshots/fig_ui_config_health_modal.png)

*Figure 11: Post-remediation Configuration & Health modal displaying truthful live provider statuses (`Groq: Unavailable`, `Gemini: Quota Exhausted`, `Ollama Local: Operational`), the four clean enabled model names without internal configuration strings, workspace limits, and Docker sandbox readiness (`29.8.2`).*

### 12.3 Typer CLI Command Surface

`pyproject.toml` exposes the `torq` entrypoint (`src/torq_code/cli/app.py` delegating to `torq_code.cli.__init__`) with 8 commands: `doctor` (checks keys, Ollama daemon/models, Docker image), `config` (displays safe redacted settings via `to_safe_display_dict()`), `init` (provisions `.env` cleanly from packaged `.env.example`), `run` (executes Agent tasks with `--apply` / interactive snapshot approval), `ask`, `plan`, `chat` (multi-turn terminal REPL supporting `/help`, `/apply`, `/discard`, `/approve`), and `ui` (launches Uvicorn and probes the TCP socket before opening the browser).

---

## Chapter 13 — Security Engineering

Security in TORQ CODE was hardened systematically through an audit-driven defense-in-depth effort resolving P0 (`AUD-01`–`AUD-09`), P1 (`AUD-10`–`AUD-18`), and P2 (`AUD-19`) findings with dedicated automated regression suites (`test_p0_aud01_to_aud09_regressions.py`, `test_p1_aud10_to_aud18_regressions.py`, `test_p0_security_remediation.py`):

1. **XSS Hardening (`AUD-01`):** Model-generated markdown passes through vendored `DOMPurify.sanitize(marked.parse(...))`; card fields (`run_id`, `mode`, `changed_files`, `working_memory`) are HTML-escaped; dynamic handlers bind via `addEventListener()` rather than inline string interpolation.
2. **Command & Git Flag Injection Prevention (`AUD-02`, `AUD-03`):** `/api/ide/open` resolves desktop executables directly via `shutil.which`/`Code.exe` without `cmd.exe /c`; `/api/branch/switch` rejects leading `-` branch names, validates via `git check-ref-format --branch`, and passes `-c core.hooksPath=<devnull>`.
3. **Identifier & Path Traversal Confinement (`AUD-05`, `AUD-06`, `AUD-17`):** `validate_safe_identifier()` sanitizes every `run_id`, `session_id`, and checkpoint ID; `is_symlink_or_junction()` blocks NTFS reparse points; trailing-dot/space normalization closes `.env ` bypasses on Windows.
4. **Safety Refusal Integrity (`AUD-08`):** `ProviderSafetyRefusalError` maps to `ErrorAction.SURFACE`, guaranteeing TORQ CODE never hops providers to circumvent safety policies.
5. **Windows Process & Subprocess Hardening (`process.py`):** Headless utilities and background daemons (`ollama serve`, `git`, `docker`, native folder picker) execute via `CREATE_NO_WINDOW` and `STARTUPINFO(STARTF_USESHOWWINDOW / SW_HIDE)` with `stdin=DEVNULL`, eliminating desktop CMD window flashes without breaking GUI app launches (`gui=True`).

TORQ CODE enforces disciplined workstation-grade engineering controls; however, it is explicitly bounded as a single-developer local agent and does not claim third-party security certification or multi-tenant production isolation.

---

## Chapter 14 — Implementation Environment and Technology Stack

All versions listed below were verified directly inside the active environment on branch `feature/v0.2.0-remediation`:

| Layer | Technology / Library | Verified Version | Role / Scope (`Core` vs `Optional`) |
| :--- | :--- | :--- | :--- |
| Language & Runtime | Python | `3.13.12` (`>=3.11`) | Core runtime |
| Backend Framework | FastAPI / Uvicorn | `0.141.1` / `0.52.4` | Core local API & SSE dashboard server |
| Contracts & Config | Pydantic / Pydantic-Settings / python-dotenv | `2.12.5` / `2.15.0` / `1.2.3` | Core typed contracts, `.env` parsing |
| CLI Interface | Typer / Rich | `0.24.1` / `13.9.4` | Core CLI commands & terminal formatting |
| Cloud LLM SDKs | `groq` / `google-genai` | `0.37.1` / `1.75.0` | Core cloud inference (`Optional` at runtime if offline-only) |
| Local Inference & HTTP | `ollama` CLI / `httpx` | `0.30.7` / `0.28.1` | Core HTTP client; `Ollama` optional/local offline provider |
| Sandboxing & Containers | Docker Engine / Python `docker` SDK | `29.8.2` / `7.2.0` | Core dependency (`docker` SDK); Engine required for sandbox tools |
| Persistence & Watcher | Python `sqlite3` (stdlib) / `watchdog` | stdlib WAL / `6.0.0` | Core durable sessions & live workspace tree sync |
| Logging & Packaging | `structlog` / `pyproject.toml` (`hatchling`) | `26.1.0` / PEP 517 | Core telemetry & wheel build |
| Frontend Stack | HTML5 / CSS3 / Vanilla JS / Vendored Tailwind, DOMPurify, Marked, Highlight.js | Offline `/static/vendor/` | Core browser dashboard |
| Test & Verification | `pytest` / `pytest-asyncio` / `anyio` / `Node.js` | `9.1.1` / `1.5.0` / `4.13.0` | Development/verification tooling (`ruff`/`mypy` declared in `[dev]`, not pre-installed locally) |

*Table 9: Verified implementation environment and technology stack (`E:\Aiver\TORQ`).*

---

## Chapter 15 — Testing Methodology and Experimental Evaluation

Verification combines deterministic mocked unit suites, real local SQLite/FastAPI integration tests, live Docker container end-to-end tests, live multi-provider API checks, and browser UI verification.

### 15.1 Post-Remediation Automated Suite Results (Verified on Commit `8886e2e`)

Re-executing `pytest tests/unit tests/integration -v --tb=short` on the final codebase produced **289 passed, 0 failed, 0 skipped** in **42.20 seconds** across **32 test files** (`7,443` test lines), alongside 1 third-party `DeprecationWarning` inside `google.genai._api_client` (`AiohttpClientSession`).

| Verification Layer | Target / File Scope | Verified Count / Outcome | Evidence Basis |
| :--- | :--- | :--- | :--- |
| Full Unit + Integration Suite | `tests/unit` + `tests/integration` (32 files) | **289 passed**, 0 failed, 0 skipped (`42.20s`) | Fresh `pytest` run post-`8886e2e` |
| Docker Sandbox E2E Tests | `tests/integration/test_sandbox_e2e.py` | **7 / 7 passed** (pytest pass/fail, py_compile, `--network none`, timeout, host immutability, hardening) | Live Docker Engine `29.8.2` |
| Security Audit Regressions | `test_p0_aud01_to_aud09_regressions.py`, `test_p1_aud10_to_aud18_regressions.py`, `test_p0_security_remediation.py` | **All passed** (XSS, IDE shell injection, git flags, traversal, NTFS junctions, Manifest v2, refusal preservation, SQLite recovery, consent) | Fresh `pytest` run post-`8886e2e` |
| Cloud, Ollama & UI Suite | `test_phase1_to_3_cloud_ollama_ui.py`, `test_four_model_integration.py`, `test_ollama_runtime.py`, `test_ui.py` | **All passed** (sync_settings, TPM/TPD handling, concurrent single-spawn Ollama, `CREATE_NO_WINDOW`, clean UI cards) | Fresh `pytest` run post-`8886e2e` |
| Frontend JS Syntax Check | Extracted `<script>` blocks from `ui/index.html` | **Exit 0** (`node --check`) | Post-edit verification check |

*Table 10: Automated test suite and static validation verification summary.*

### 15.2 Live Inference Probes, Browser Verification, and Previously Recorded Demonstrations

| Check / Demonstration | Provider / Scope | Observed / Recorded Result | Status & Attribution |
| :--- | :--- | :--- | :--- |
| Live Groq Qwen3.8-Coder Ask | `groq` / `qwen/qwen3.8-27b` | **2,016.5 ms**, `fallback_used=False`, inspected `sample.py` accurately | Current milestone (`8886e2e`) live test |
| Live Groq Agent Tool Turns | `openai/gpt-oss-120b` & `qwen3.8-27b` | Native tool calls executed (`list_workspace_files`, `read_file`) until shared org `200,000 TPD` reached `199,794`/`198,120`, failing over cleanly to Ollama (`helper.py` created) | Current milestone (`8886e2e`) live test |
| Live Gemini 3.8 Flash | `gemini` / `gemini-3.8-flash` | Zero-token `models.get()` probe succeeded (`Reachable`); `generate_content` hit host daily `429 RESOURCE_EXHAUSTED`, cascading cleanly and reporting `Quota Exhausted` | Current milestone (`8886e2e`) live test |
| Live Local Ollama Offline | `ollama` / `Qwen2.5-Coder:7B` | **14,124.6 ms**, `fallback_used=False`, reused PID `7684` (`MainWindowHandle=0`), zero duplicate spawns | Current milestone (`8886e2e`) live test |
| Live Browser & Win32 Process Audit | `http://127.0.0.1:8765/` + `Get-Process` | `0` console errors; 4 clean model names + badges; Configuration & Health modal verified ([Figure 11](assets/screenshots/fig_ui_config_health_modal.png)); `MainWindowHandle=0` across `ollama`/`cmd`/`conhost` | Current milestone (`8886e2e`) live browser check |
| Demonstrations 1–10 (Coding, Web App, Plan Gate, Recovery, SQLite Restart, Live UI) | Multi-file Python, HTML/CSS/JS, constrained core edit, Docker repair, Ask/Plan/Agent flows | **10 / 10 passed** (`155.1s` Demo 1, `160.9s` Demo 2, `57.6s` Demo 3, `21.7s` Demo 4, `61.0s` Demo 5, `37.4s` Demo 6, `8.6s` Demo 7, `0.2s` Demo 8, `1.9s` Demo 9, [Figure 9](assets/screenshots/fig_ui_demo10_dashboard.png)) | *Previously recorded result* (Milestone 10, `TORQ_CODE_V0.2.0_IMPLEMENTATION_LOG.md`) |
| 17-Tool Registry & Wheel Packaging Sweep | Disposable `venv` + `torq_code-0.1.0-py3-none-any.whl` | `17/17` tools passed; `compileall`, `pip check`, `torq init`, `torq doctor` exit `0` | *Previously recorded result* (Milestones 9–10 baseline; source unchanged for CLI/tools since M10) |

*Table 11: Consolidated live verification results (`8886e2e`) alongside clearly attributed prior milestone demonstrations.*

---

## Chapter 16 — Engineering Challenges and Resolutions

| ID / Domain | Original Issue | Technical Cause | Engineering Solution | Verification Evidence | Remaining Limitation |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `AUD-01` XSS | Raw markdown injection & inline `onclick` quoting breakouts | Unsanitized `marked.parse()` & raw fields rendered into DOM | Added vendored `DOMPurify`, HTML escaping helper, and DOM `addEventListener()` bindings | `test_aud01_*` (`289` passed) | None within local dashboard scope |
| `AUD-06` NTFS Links | Symlinks and Windows junctions escaped directory walks & diffs | `os.walk` / diff code did not check Win32 reparse attributes | Added `is_symlink_or_junction()` (`FILE_ATTRIBUTE_REPARSE_POINT`) & `followlinks=False` everywhere | `test_aud06_*` | Host workspace mutations outside TORQ depend on OS permissions |
| `AUD-07` Snapshot Delete | Approving snapshots deleted >10MB skipped binaries & new user files | Diff engine assumed any host file absent from snapshot was deleted | Built Manifest v2 (`.torq_meta/manifest.json`) restricting deletions strictly to baseline-tracked entries | `test_aud07_*`, `test_deletion_engine.py` | None for manifest-tracked snapshots |
| `AUD-13` SQLite Locks | Intermittent Windows `PermissionError` and unredacted secrets | Unclosed `sqlite3` handles without WAL or corruption recovery | Enforced `closing()`, `WAL`, `busy_timeout=5000`, `.corrupt.<ts>` recovery, `scrub_secrets()` | `test_aud13_*` | Single-node SQLite concurrency ceiling |
| `M9` Gemini Stall | Quota exhaustion stalled runs for >40s before failover | Default SDK retries + naive `re.search` parsing `"13"` from `"13h5m15s"` | Configured `HttpRetryOptions(attempts=1)` & full `retryDelay` duration parsing | `test_gemini_daily_quota_retry_delay_parsing` | Host daily free quota still limits cloud Gemini runs |
| `M9` Constraints | `"do not modify notes.md"` falsely marked `notes.md` as an allowed target | Target regex extracted all filenames regardless of negative phrasing | Added negative clause filtering and strict relative-path matching in `_paths_match()` | `test_constraints_exclude_negative_*` | Complex nested prose outside English negative patterns |
| `M11` Cloud Failover | Cloud providers appeared failing; Groq cross-swapped models silently | Unprobed `"Ready"`, high default `max_tokens`, silent `gpt-oss -> qwen` swap, `400` misclassified | Added `sync_settings()`, metadata `probe_status()`, lower `max_tokens`, separated TPM vs TPD, removed swap | `test_phase1_to_3_cloud_ollama_ui.py` | Groq Free Tier (`8k TPM / 200k TPD`) constrains heavy tool loops |
| `M11` CMD Pop-Ups | Flashing Windows CMD windows during long local sessions | `DETACHED_PROCESS` in `process.py` caused `ollama` children to allocate `conhost.exe` | Switched to `CREATE_NO_WINDOW` + `CREATE_NEW_PROCESS_GROUP`, `STARTUPINFO(SW_HIDE)`, cooldown locks | `test_windows_process_flags_no_console_popup`, live `Get-Process` | Evaluated interactively; multi-minute unattended soak not automated |

*Table 12: Major engineering audit items (`AUD-01`–`AUD-21`) and live-execution defect resolutions.*

---

## Chapter 17 — Limitations and Future Enhancements

In keeping with strict engineering transparency (`AUD-20`, `AUD-21`, and runtime audits), the following limitations remain in the current implementation:

1. **No Token-by-Token Streaming:** `ModelGateway` and `/api/task` deliver turn completions per iteration via SSE phase updates (`agent.completed`, `tool_called`, `model_response`) rather than streaming partial LLM token deltas in real time.
2. **Manual Context Window Management (No Auto-Compaction):** Long multi-turn conversations maintain bounded working memory and tool output truncation (`51,200` bytes), but automatic semantic summarization/compaction for ultra-long threads is deferred.
3. **Unpinned Transitive Lockfile and Container Base Digest:** `pyproject.toml` establishes clean upper/lower version bounds (`>=... , <...`) and `sandbox.Dockerfile` pins `python:3.11-slim`, but neither a cryptographic hash lockfile (`uv.lock`/`pip-compile`) nor an immutable base image `@sha256:` digest is currently committed.
4. **Local Static Analyzer Availability:** `ruff` and `mypy` configurations live in `pyproject.toml`, and `pip check` + `compileall` ran cleanly, but `ruff`, `mypy`, and `pip-audit` binaries were not installed in the local Windows environment.
5. **Cloud Free-Tier Rate Ceilings:** Full 17-tool Agent prompts require ~2,200–3,500 tokens per turn, meaning Groq's free-tier organization quotas (`8,000 TPM` / `200,000 TPD`) and Gemini's free daily allowance constrain prolonged multi-turn cloud loops, making local Ollama indispensable for extended offline runs.
6. **Code Hygiene Scope (`AUD-21`):** Minor non-functional helper consolidation across archive utilities (`_handle_remove_readonly`) was intentionally deferred to avoid churn outside active scope.

### Planned Future Enhancements

- Implement provider-neutral async token streaming across Groq, Gemini, and Ollama SSE adapters.
- Introduce semantic repository indexing (AST symbol maps) alongside automated context compaction to shrink prompt sizes per Agent turn inside free-tier token windows.
- Commit deterministic dependency lockfiles and digest-pinned container base images inside CI pipelines running `ruff`, `mypy`, and `pip-audit`.
- Expand language toolchains in optional sandbox profiles beyond Python (`pytest`, `py_compile`) to support Node.js, Rust, and multi-language verification containers.

---

## Chapter 18 — Learning Outcomes and Engineering Competencies

Building and hardening TORQ CODE from initial architecture through `v0.2.0` remediation developed and demonstrated practical systems-level competencies:

- **Agentic System Architecture:** Designing closed-loop deterministic execution harnesses (`AgentController`) around probabilistic LLM outputs with loop, cycle, constraint, and exit safeguards.
- **Resilient Multi-Provider Orchestration:** Implementing normalized provider contracts, thread-safe circuit breakers (`RLock`), error classification, privacy/consent boundaries, and fast quota failover.
- **Filesystem and Windows OS Engineering:** Enforcing path canonicalization, Windows NTFS reparse point (`FILE_ATTRIBUTE_REPARSE_POINT`) rejection, trailing-space/dot normalization, Win32 `CREATE_NO_WINDOW` / `STARTUPINFO(SW_HIDE)` process control, and atomic snapshot/checkpoint writes.
- **Containerized Security Isolation:** Constructing least-privilege ephemeral Docker sandboxes (`--read-only`, `--cap-drop ALL`, `--network none`, `UID 1000`, resource caps, `asyncio.shield` cleanup).
- **Web Security, Async I/O, and Durable Persistence:** Hardening FastAPI endpoints, SSE event broadcasters, offline vendored frontends (`DOMPurify`), and SQLite WAL databases with secret redaction and corruption recovery.
- **Empirical Verification and Technical Documentation:** Authoring modular unit, integration, and security regression tests and reporting verified outcomes and limitations accurately.

---

## Chapter 19 — Conclusion

TORQ CODE demonstrates that an autonomous local AI coding agent can combine multi-step reasoning and practical developer ergonomics with strict filesystem, process, and execution safeguards. Rather than trusting raw LLM outputs against live project directories, TORQ CODE routes every request through explicit contracts (`ModelGateway`, `TaskConstraints`), enforces capability and approval gates across 17 schema-validated tools, stages all Agent mutations inside Manifest v2 snapshots, validates generated code inside ephemeral `--network none` Docker containers, and preserves progress across restarts via secret-scrubbed SQLite WAL and JSON checkpoints.

With **289 automated unit and integration tests passing**, hardened desktop process control verified on Windows, clean UI presentation across three operating modes (`ASK`, `PLAN`, `AGENT`), and transparent documentation of cloud free-tier quota constraints and deferred enhancements (`AUD-20`/`AUD-21`), TORQ CODE fulfills Project 1 objectives cleanly as an extensible, locally deployable software engineering agent.

---

## References

1. Python Software Foundation, *Python 3.13 Standard Library Documentation* (`asyncio`, `subprocess`, `sqlite3`, `pathlib`, `os.lstat`), https://docs.python.org/3/
2. Sebastián Ramírez, *FastAPI Framework Documentation* (Middleware, Lifespan, StreamingResponse, TestClient), https://fastapi.tiangolo.com/
3. Pydantic Services Inc., *Pydantic v2 & Pydantic-Settings Documentation*, https://docs.pydantic.dev/latest/
4. Tiangolo, *Typer CLI Documentation*, https://typer.tiangolo.com/
5. Docker Inc., *Docker Engine Run Reference & Container Security* (`--read-only`, `--cap-drop`, `--network none`, `--pids-limit`), https://docs.docker.com/engine/containers/run/
6. SQLite Consortium, *Write-Ahead Logging and Concurrency Documentation* (`PRAGMA journal_mode=WAL`), https://www.sqlite.org/wal.html
7. Groq Inc., *Groq Cloud API & Python SDK Documentation* (Tool Use, Reasoning Format, Rate Limits), https://console.groq.com/docs/
8. Google LLC, *Google GenAI Python SDK & Gemini API Documentation* (`google-genai`), https://ai.google.dev/gemini-api/docs
9. Ollama Project, *Ollama REST API & Local Model Runtime Documentation*, https://github.com/ollama/ollama/blob/main/docs/api.md
10. Pytest Development Team, *Pytest & Pytest-Asyncio Documentation*, https://docs.pytest.org/
11. Cure53, *DOMPurify HTML Sanitizer Documentation*, https://github.com/cure53/DOMPurify
12. Gorakhargosh, *Watchdog Python Filesystem Events Monitoring Documentation*, https://python-watchdog.readthedocs.io/

---

## Appendices

### Appendix A — Complete 17-Tool Registry Inventory

Verified from `ToolRegistry` (`create_default_registry()` in `src/torq_code/tools/registry.py`):

| # | Tool Name | Module | Category | `requires_approval` | Timeout (s) | Purpose |
| :---: | :--- | :--- | :--- | :---: | :---: | :--- |
| 1 | `list_files` | `filesystem.py` | `read_only` | `False` | 60 | List workspace files/dirs excluding secrets, binaries, and excluded trees |
| 2 | `get_project_structure` | `filesystem.py` | `read_only` | `False` | 60 | Generate filtered overview of project directory hierarchy |
| 3 | `read_file` | `filesystem.py` | `read_only` | `False` | 60 | Read text files safely; blocks binaries, secrets, and oversized files |
| 4 | `search_in_files` | `filesystem.py` | `read_only` | `False` | 60 | Search text patterns across workspace (`followlinks=False`) |
| 5 | `search_files` | `filesystem.py` | `read_only` | `False` | 60 | Locate files matching glob patterns inside workspace |
| 6 | `search_code` | `filesystem.py` | `read_only` | `False` | 60 | Search code symbols, snippets, or identifiers across workspace |
| 7 | `create_file` | `mutations.py` | `controlled_write` | `False` | 60 | Create a new file; fails if target already exists |
| 8 | `write_file` | `mutations.py` | `controlled_write` | `True` | 60 | Write or overwrite a workspace file |
| 9 | `edit_file` | `mutations.py` | `controlled_write` | `True` | 60 | Exact target-to-replacement string editing |
| 10 | `apply_patch` | `mutations.py` | `controlled_write` | `True` | 60 | Targeted multi-hunk string patch replacement |
| 11 | `rename_file` | `mutations.py` | `controlled_write` | `True` | 60 | Rename or move file/directory inside workspace boundaries |
| 12 | `create_directory` | `mutations.py` | `controlled_write` | `False` | 60 | Create directory and parent folders inside workspace |
| 13 | `delete_file` | `mutations.py` | `dangerous` | `True` | 60 | Delete a single file within workspace |
| 14 | `delete_directory` | `mutations.py` | `dangerous` | `True` | 60 | Delete an empty directory within workspace |
| 15 | `delete_directory_recursive` | `mutations.py` | `dangerous` | `True` | 60 | Recursively remove directory after secret/junction safety scan |
| 16 | `run_pytest` | `testing.py` | `validation` | `False` | 90 | Run `pytest` inside isolated Docker sandbox (`torq-sandbox:latest`) |
| 17 | `run_python_compile` | `testing.py` | `validation` | `False` | 30 | Compile Python target inside isolated Docker sandbox |

*Table 13: Complete 17-tool registry inventory with categories, approval flags, and timeouts.*

### Appendix B — Key Non-Secret Configuration Parameters (`Settings`)

Verified in `src/torq_code/config/__init__.py` and `.env.example` (no actual secret values shown):

- `MODEL_PROVIDER_ORDER`: Default cascade `[gemini, groq, ollama]` (dynamically overridden per selected model or offline flag).
- `ALLOW_CLOUD_INFERENCE` / `ALLOW_CLOUD_CODE_CONTEXT`: Boolean privacy gates (default `False` in `.env.example`; enforced per request by `ModelGateway`).
- `ALLOW_PAID_PROVIDERS`: `False` (strict free-tier / local execution policy).
- `MAX_AGENT_ITERATIONS`: Default `10` (bounded `1–100`), tuned per task by `determine_adaptive_budget()`.
- `MAX_REPAIR_ATTEMPTS`: Default `3` (`0–20`).
- `MODEL_REQUEST_TIMEOUT_SECONDS`: Default `90` (`5–600`).
- `TOOL_TIMEOUT_SECONDS` / `MAX_TOOL_RESULT_BYTES`: Tool timeout and byte truncation limits wired into `ToolRegistry.execute()`.
- `OLLAMA_BASE_URL` / `OLLAMA_MODEL`: `http://localhost:11434` / `qwen2.5-coder:7b`.

### Appendix C — Test Suite File Inventory (32 Test Files, 289 Tests)

Unit tests (`tests/unit/`, 31 files): `test_action_protocol.py`, `test_ask_synthesis_and_fallback.py`, `test_backend_stabilization.py`, `test_circuit_breaker.py`, `test_contracts.py`, `test_controller.py`, `test_deletion_engine.py`, `test_docker_manager.py`, `test_errors.py`, `test_four_model_integration.py`, `test_m9_live_discoveries.py`, `test_memory.py`, `test_milestones_5_to_8_hardening.py`, `test_model_gateway.py`, `test_modes_and_controller.py`, `test_mutations.py`, `test_ollama_runtime.py`, `test_p0_aud01_to_aud09_regressions.py`, `test_p0_security_remediation.py`, `test_p1_aud10_to_aud18_regressions.py`, `test_phase1_to_3_cloud_ollama_ui.py`, `test_project_workspace_settings_repair.py`, `test_resumable_agent.py`, `test_sandbox.py`, `test_settings.py`, `test_signature_processing_animation.py`, `test_state.py`, `test_task_scoped_memory.py`, `test_ui.py`, `test_workspace.py`, `test_workspace_watcher.py`.

Integration tests (`tests/integration/`, 1 file): `test_sandbox_e2e.py` (7 live container tests against `torq-sandbox:latest`).

### Appendix D — Evidence Repository Paths and Technical Glossary

- **Audit & Implementation Ledgers:** `docs/reports/TORQ_CODE_V0.2.0_FINAL_AUDIT.md`, `docs/reports/TORQ_CODE_V0.2.0_IMPLEMENTATION_LOG.md`, `docs/reports/TORQ_CODE_V0.2.0_PROJECT_1_FINAL_EVALUATION.md`, `docs/DEFECT_REGISTER.md`
- **Architecture Decision Records & Mode Specs:** `docs/ADR/ADR-001-runtime-model-cascade.md`, `docs/ADR/ADR-002-docker-sandbox-security-boundary.md`, `docs/ADR/ADR-003-zero-cost-cloud-readiness.md`, `docs/modes/`
- **Rendered Diagrams & Screenshots:** `docs/submission/assets/diagrams/` (`fig_01`–`fig_08`) and `docs/submission/assets/screenshots/` (`fig_ui_demo10_dashboard.png`, `fig_ui_ask_synthesis_view.png`, `fig_ui_config_health_modal.png`)
- **`AgentController.execute_task()`:** Primary async execution state machine coordinating reasoning loops, tool dispatch, error recovery, and exit synthesis.
- **`ModelGateway.complete()`:** Provider-agnostic async router managing privacy gates, retries, `CircuitBreaker` isolation, failover attribution, and per-run sticky affinity.
- **`WorkspaceSnapshotManager`:** Ephemeral staging engine backing Agent edits with SHA-256 diffs and Manifest v2 safety boundaries.
- **`DockerSandboxManager`:** Disposable container runner applying `--read-only`, `--cap-drop ALL`, `--network none`, `--user 1000:1000`, resource limits, and orphan cleanup.
- **`SQLiteSessionStore` / `scrub_secrets()`:** Workspace-scoped WAL session store automatically sanitizing API tokens and keys prior to persistence.
- **`OllamaRuntimeManager`:** Thread-safe and loop-safe singleton managing hidden background `ollama serve` startup (`CREATE_NO_WINDOW`) and cooldown guards.
