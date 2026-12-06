# TORQ CODE — BUILD YOUR OWN AI CODING AGENT

**PROJECT 1 — TECHNICAL REPORT**  
**AIVER MENTORSHIP PROGRAMME**

---

## Document Information

| Attribute | Verified Baseline |
| :--- | :--- |
| **Project Title** | TORQ CODE — Build Your Own AI Coding Agent |
| **Category** | Agentic Artificial Intelligence / Autonomous Software Engineering |
| **Milestone / Package Version** | Milestone `v0.2.0` (Hardened Remediation; package metadata `torq-code` `0.1.0`) |
| **Author** | Kalaiselvan K |
| **Roll Number** | 2403717674421020 |
| **Department** | Department of Computing |
| **Programme & Year** | M.Sc. Artificial Intelligence and Machine Learning — Third Year |
| **Mentorship Track** | AIVER MENTORSHIP PROGRAMME |
| **Repository URL** | `https://github.com/Kalaiselvan1702/TORQ-Code.git` (`feature/v0.2.0-remediation`, `8886e2e`) |
| **Technology Stack** | Python (`3.13.12`), FastAPI, Pydantic v2, Typer, Groq SDK, Google GenAI SDK, Ollama, Docker, SQLite (WAL), HTML5/CSS3/JavaScript |

*Table 1: Project identification, authorship metadata, and inspected repository baseline.*

---

## Declaration

This technical report documents the architectural design, safety engineering, multi-provider orchestration, and empirical evaluation of **TORQ CODE — Build Your Own AI Coding Agent**, developed for Project 1 of the **AIVER Mentorship Programme**. All architectural claims, module descriptions, verification counts, live runtime measurements, and screenshots correspond directly to the inspected codebase on branch `feature/v0.2.0-remediation` (`8886e2e`). Where earlier milestone demonstrations (`Milestone 9–10`) were preserved as recorded verification evidence rather than re-run on the final commit, they are explicitly labeled as previously recorded results. Remaining technical limitations and upstream API quota constraints are reported without omission.

**Author:** Kalaiselvan K (Roll No. 2403717674421020)

---

## Acknowledgement

Acknowledgement is extended to the **AIVER Mentorship Programme** for defining the Project 1 engineering expectations around autonomous agent reliability, host isolation, and evidence-grounded technical communication. Appreciation is also noted for the maintainers of the open-source tools and runtimes used in TORQ CODE, including Python, FastAPI, Pydantic, Typer, Docker, SQLite, Ollama, Watchdog, DOMPurify, Marked, and Pytest.

---

## Table of Contents

*(Automatically populated with exact page numbers in the Word and A4 PDF editions.)*

---

## List of Figures

- **Figure 1:** Seven-Layer TORQ CODE System Architecture and Control Flow
- **Figure 2:** Nine-Stage Autonomous Execution Lifecycle and Deterministic Guardrails
- **Figure 3:** Operating Mode Boundaries (`ASK`, `PLAN`, `AGENT`) and Human Approval State Transitions
- **Figure 4:** Multi-Provider Model Gateway Routing, Privacy Gating, Error Classification, and Failover Pipeline
- **Figure 5:** Capability-Gated Tool Dispatch, Schema Validation, Timeout Enforcement, and Output Bounding
- **Figure 6:** Transactional Workspace Snapshot Lifecycle and Manifest v2 Human Review Flow
- **Figure 7:** Ephemeral Hardened Docker Sandbox Architecture (`torq-sandbox:latest`)
- **Figure 8:** Working Memory, Secret-Scrubbed Checkpointing, and SQLite WAL Recovery Flow
- **Figure 9:** TORQ CODE Web Dashboard Depicting Workspace Explorer, Operating Modes, and Active Cloud Model Selection
- **Figure 10:** Live Browser Agent Execution Trace Confirming Verified Syntax Check and Applied Workspace Changes
- **Figure 11:** Post-Remediation Configuration and Health Interface Showing Truthful Provider States and Docker Readiness
- **Figure 12:** Verified Automated Test Coverage Across Six Functional Domains (289 Passed, 0 Failed)

---

## List of Tables

- **Table 1:** Document Identification and Repository Baseline
- **Table 2:** Seven Architectural Layers and Primary Engineering Responsibilities
- **Table 3:** Operating Modes, Tool Permissions, and Human Approval Gates
- **Table 4:** Canonical Model and Provider Matrix Across Cloud and Local Backends
- **Table 5:** Gateway Error Taxonomy and Deterministic Recovery Actions
- **Table 6:** Summary of the Four Capability Tiers Across 17 Registered Tools
- **Table 7:** Ephemeral Docker Sandbox Hardening Controls and Isolation Boundaries
- **Table 8:** Automated Test Suite Verification Summary (Post-Commit `8886e2e`)
- **Table 9:** Live Provider Checks, Browser Verification, and Previously Recorded Demonstrations
- **Table 10:** Core Implementation Environment and Verified Package Matrix
- **Table 11:** Complete 17-Tool Capability Inventory (Appendix A)
- **Table 12:** Consolidated Audit and Live-Defect Remediation Summary (Appendix B)
- **Table 13:** Core Package Subsystems and Module Roles (Appendix C)

---

## Section 1 — Project Overview

Modern software engineering demands iterative inspection, cross-file edits, compiler or test execution, error diagnosis, and controlled review before code enters a repository. **TORQ CODE** (`torq-code` `0.1.0`, hardened milestone `v0.2.0`) is a local-first autonomous coding agent built to execute that multi-step engineering workflow automatically while keeping destructive risk outside the developer's live workspace.

Rather than treating a Large Language Model (LLM) as an unconstrained shell script generator, TORQ CODE encloses probabilistic model reasoning inside a deterministic Python runtime. A developer submits a natural-language task through an offline-capable FastAPI browser dashboard [2] or a structured Typer command-line interface [4], choosing one of three progressive operating modes: read-only analysis (**ASK**), architecture planning with an explicit approval barrier (**PLAN**), or autonomous implementation (**AGENT**).

When operating in Agent mode, all file modifications run against an isolated staging snapshot protected by a baseline manifest rather than mutating the host project directly. Automated validation runs inside disposable, network-disabled, read-only Docker containers (`torq-sandbox:latest`) [5]. Model inference is routed through a provider-neutral gateway balancing cloud models (Groq and Google Gemini) with offline local inference (Ollama) through strict consent checks, error classification, and stateful failover.

**Explicit Scope Boundary:** TORQ CODE represents Project 1—a single-agent local coding system. Multi-agent orchestration swarms, cloud worker fleets, or integrated studio environments ("Project 2 / TORQ STUDIO") are outside the scope of this project and are not claimed as implemented features.

**Core Technical Contributions:**

- A **9-stage autonomous execution loop** combining structured tool-call parsing, task constraint enforcement, oscillation detection, and synthesis fallbacks when iteration caps are reached.
- A **dual-safety mutation architecture** pairing Manifest v2 workspace snapshots with ephemeral `--read-only --network none` non-root Docker containers before human approval (`Approve & Apply`).
- A **resilient four-model inference gateway** with privacy consent gates, zero-token readiness probes, rate-limit vs. daily-quota separation, circuit breaking, and provenance tracking.
- A **hardened local workstation runtime** eliminating XSS vectors (`DOMPurify`), shell expansion, NTFS junction traversal, SQLite file-handle leaks, and Windows Command Prompt (`conhost.exe`) console pop-ups.

---

## Section 2 — Problem and Motivation

Conversational LLM interfaces fail on multi-file software engineering tasks because text generation alone lacks feedback from a live codebase. Five recurring failure patterns motivated the architecture of TORQ CODE:

1. **Fragile Copy-and-Paste Workflows:** In standard chat sessions, the developer acts as manual middleware—supplying relevant source files, applying diffs into an editor, running tests locally, and pasting compiler errors back into the prompt. Stale mental models and overlooked file paths routinely invalidate generated snippets.
2. **Inconsistent Model Outputs:** Cloud and local models frequently switch between native function-calling objects, markdown-fenced JSON, malformed arguments, or premature completion claims. Without strict schema validation and retry guidance, loops abort on trivial formatting variance.
3. **Uncontrolled Filesystem Modifications:** Granting an autonomous loop direct write access to a user's working directory invites accidental edits to unrelated modules, unintended helper file creation, recreation of reference attachments, or deletion of host files via symlink and Windows NTFS junction traversal.
4. **Unsafe Execution of Generated Code:** Allowing model-generated tests or Python scripts to run natively on the developer host risks credential exfiltration, rogue processes, infinite memory allocation, or accidental destruction outside project folders.
5. **State Loss and Provider Outages During Long Tasks:** Real workflows encounter mid-run API throttling, daily free-tier quota limits, and process restarts. Without durable checkpoints, working memory preservation, and context-preserving local failover, minutes of multi-step reasoning vanish on a single transient error.

TORQ CODE addresses these gaps by decoupling **model decision-making** from **runtime safety and execution control**.

---

## Section 3 — Layered System Architecture

TORQ CODE separates responsibilities cleanly across seven architectural layers so that no single component—especially untrusted model output—can bypass workspace, network, or approval boundaries.

![Figure 1: Seven-Layer TORQ CODE System Architecture](assets/diagrams/fig_01_system_architecture.png)

*Figure 1: Seven-layer TORQ CODE architecture separating user interaction, control logic, inference providers, capability dispatch, snapshot protection, container sandboxing, and durable state.*

```mermaid
flowchart TB
    P["1. Presentation Layer: Web Dashboard (FastAPI + Offline UI) & Developer CLI"] --> C["2. Agent Control Layer: Execution Loop, Task Constraints, Modes & Event Stream"]
    C --> I["3. Inference Layer: ModelGateway, Consent Gates, CircuitBreaker & Providers"]
    C --> T["4. Tool Execution Layer: 17 Schema-Validated Capability Handlers"]
    T --> W["5. Workspace Protection Layer: Path/Junction Guards & Manifest v2 Snapshots"]
    T --> D["6. Docker Validation Layer: Ephemeral --read-only --network none Sandbox"]
    P -.-> S["7. Persistence Layer: SQLite WAL Store, Secret Scrubbing & Checkpoints"]
    C -.-> S
```

| Architectural Layer | Primary Design Purpose | Key Guarantees Enforced |
| :--- | :--- | :--- |
| **1. Presentation Layer** | Delivers offline browser dashboard, local REST/SSE server, and developer CLI | Localhost-only origin enforcement, cryptographic session tokens paired with strict cookies, vendored static assets (zero external CDNs) |
| **2. Agent Control Layer** | Governs autonomous iteration, constraint compliance, mode rules, and live event streaming | Mode separation (`ASK`, `PLAN`, `AGENT`), cycle/repeat halts, explicit plan approval gate, zero-change exit detection |
| **3. Inference Layer** | Unifies Groq, Google Gemini, and local Ollama behind normalized async contracts | Explicit cloud/code-context consent gates, thread-safe circuit breakers, error classification, zero-token readiness probing |
| **4. Tool Execution Layer** | Translates model actions into bounded, schema-checked workspace or validation calls | JSON Schema parameter checking, permission tiers, per-tool async timeouts, 51,200-byte output truncation |
| **5. Workspace Protection Layer** | Enforces canonical boundary rules and isolates uncommitted mutations in disposable staging | Blocks traversal, Windows NTFS junctions, secrets (`.env*`), and >10 MB binary false deletions via Manifest v2 |
| **6. Docker Validation Layer** | Executes `pytest` and Python syntax compilation safely off the host OS | Immutable rootfs (`--read-only`), `--network none`, `UID 1000`, dropped capabilities, CPU/RAM/PID caps, guaranteed container removal |
| **7. Persistence Layer** | Retains conversations, plans, working memory, checkpoints, and telemetry across restarts | SQLite WAL journaling, deterministic handle closure, corrupt DB quarantine/rebuild, recursive regex secret scrubbing |

*Table 2: Seven architectural layers and primary engineering guarantees.*

---

## Section 4 — Autonomous Agent Execution Engine

An autonomous coding agent differs from a chatbot in one defining property: **the runtime owns the loop, validates every decision, and supplies grounded execution observations back into subsequent reasoning steps**.

![Figure 2: Autonomous Agent Execution Lifecycle](assets/diagrams/fig_02_agent_execution_lifecycle.png)

*Figure 2: Nine-stage autonomous execution cycle inside the control engine, linking reasoning, tool execution, deterministic error feedback, Docker validation, and snapshot gating.*

```mermaid
flowchart LR
    U["1. Understand"] --> R["2. Reason"] --> P["3. Plan"] --> S["4. Select Tools"] --> E["5. Execute"]
    E --> O["6. Observe"] --> C["7. Correct"] --> V["8. Validate"] --> D["9. Deliver / Stage"]
    C -.->|"Next Bounded Iteration"| R
```

### 4.1 The Nine-Stage Execution Lifecycle

1. **Understand:** The control engine initializes a fresh run ledger (or restores an interrupted checkpoint), extracts immutable **Task Constraints** from the prompt (identifying allowed target files, prohibited file creation rules, negative exclusions such as files not to modify, and read-only reference attachments), and sets an adaptive iteration budget.
2. **Reason:** Mode-specific system prompts, constrained target rules, accumulated knowledge notes, and recent conversation history are assembled cleanly while tagging whether workspace code context is present.
3. **Plan:** Guided by **Working Memory**, the model establishes an execution checklist (in Plan or Agent mode) and decides whether additional repository inspection or direct implementation comes next.
4. **Select Tools:** Only tools permitted by the active operating mode are exposed in the request schema. Read-only inspection tools remain open across all modes, whereas file mutations and container tests appear exclusively in Agent mode.
5. **Execute:** Provider output passes through a unified **Action Protocol Parser** supporting both native tool-calling payloads and structured JSON responses (`tool_call`, `final_response`, `clarification_needed`, `approval_required`). Each call is verified against mode permissions, Task Constraints, approval policies, and JSON Schema rules before async execution inside the isolated snapshot.
6. **Observe:** Standardized tool outputs—success logs, file contents, compiler diagnostics, or validation exceptions—are truncated safely if oversized and recorded back into conversation history as structured tool observations.
7. **Correct:** When a tool fails (missing target file, argument mismatch, or failing test assertion), the model inspects the failure observation on the next turn to revise arguments or patch code rather than blindly terminating. Simultaneously, deterministic guards record each `(tool_name, args)` signature *before* deciding whether to break—halting consecutive identical mutations or alternating `A → B → A → B` loops cleanly.
8. **Validate:** In coding workflows, the agent invokes container-isolated syntax checks (`run_python_compile`) and unit tests (`run_pytest`) against the staged snapshot.
9. **Deliver:** Once verified, the controller either synthesizes a final report grounded in real inspected observations (even if ASK mode hits its iteration limit mid-inspection) or leaves staged snapshot diffs ready for human review (`Approve & Apply` or `Discard`). Should Agent mode exhaust iterations without making any mutation when target modification was required, it fails explicitly rather than misreporting success.

### 4.2 Operating Modes and Human Oversight

![Figure 3: Execution Modes and Approval State Transitions](assets/diagrams/fig_03_mode_state_transitions.png)

*Figure 3: State-transition governance isolating read-only inquiry (`ASK`), explicit non-mutating planning (`PLAN`), and snapshot-staged execution (`AGENT`).*

```mermaid
stateDiagram-v2
    [*] --> ASK: "Read-Only Tools (6)"
    [*] --> PLAN: "Read-Only + Proposed Plan"
    PLAN --> PLAN_APPROVED: "Explicit Plan Approval"
    PLAN_APPROVED --> AGENT: "User Trigger"
    [*] --> AGENT: "Snapshot Staged + All 17 Tools"
    ASK --> COMPLETED: "Zero Mutations"
    AGENT --> AWAITING_APPROVAL: "Pending Diff"
    AWAITING_APPROVAL --> COMPLETED: "Approve & Apply"
    AWAITING_APPROVAL --> CANCELLED_FAILED: "Discard"
    AGENT --> PAUSED: "Checkpoint Saved"
```

| Operating Mode | Tool Exposure | Snapshot Created? | Oversights & Guardrails |
| :--- | :--- | :---: | :--- |
| **ASK** | 6 read-only inspection tools | No | Strictly non-mutating; reads Working Memory without overwriting active task goals; synthesizes grounded answers if iteration cap expires |
| **PLAN** | 6 read-only inspection tools | No | Produces `proposed_plan` with `plan_approved=False`; auto-promotion is disabled (`AUD-16`), requiring explicit approval action before Agent handoff |
| **AGENT** | All 17 registered tools | Yes | Executes mutations strictly inside `.torq/snapshots/`; enforces approval gates on destructive ops; awaits explicit Apply or Discard |

*Table 3: Operating mode permissions, workspace isolation, and human-in-the-loop gates.*

---

## Section 5 — End-to-End Autonomous Coding Workflow: A Practical Engineering Case Study

To illustrate how TORQ CODE operates beyond architectural theory, this case study examines the system executing a multi-file Python engineering request end to end, drawn directly from recorded repository verification evidence (primarily Milestone 9 Demonstration 1 on local `ollama/qwen2.5-coder:7b` paired with recorded Docker repair evidence from Demonstration 4 and browser snapshot application in Demonstration 10).

### 1. Initial Natural-Language Task

The developer submits an Agent-mode request targeting an isolated temporary workspace: create a multi-file Python statistics package exposing package initialization, arithmetic/statistical functions (`mean`, `median`, and `variance`, raising `ValueError` on empty inputs), and a corresponding `pytest` test suite covering both normal and edge-case inputs, followed by sandboxed verification.

### 2. Workspace Inspection

Before creating any files, TORQ CODE initializes a clean execution ledger and creates an isolated baseline snapshot alongside a **Manifest v2** inventory. On Iteration 1, the runtime injects the Agent mode prompt and extracted Task Constraints, and the model begins with read-only discovery (`list_files`) to verify workspace layout and prevent naming collisions.

### 3. Model Reasoning

From the empty repository listing and prompt specification, the model infers a three-file layout (`math_utils/__init__.py`, `math_utils/stats.py`, and `tests/test_stats.py`) with strict error handling on empty sequences and modular package imports compatible with Docker's `PYTHONPATH=/workspace` environment.

### 4. Tool Selection

Rather than emitting raw code blocks in markdown prose, the model emits structured function-calling actions directed through the Action Protocol Parser (`create_directory` / `create_file`, followed by `run_pytest`). Before any disk write proceeds, the control runtime validates the mode permission (`AGENT`), checks constraint boundaries, and verifies schema arguments.

### 5. File Creation

Across iterations inside the isolated snapshot, the agent creates:

- Package initialization (`math_utils/__init__.py`)
- Implementation module (`math_utils/stats.py`) containing the statistical functions and explicit `ValueError` guards
- Unit test suite (`tests/test_stats.py`) validating valid datasets and empty-list exception handling

At this point, **zero bytes in the user's real host workspace have been altered**; all three files reside solely inside the run's ephemeral snapshot directory.

### 6. Test Execution

The model invokes `run_pytest` targeting `tests/test_stats.py`. TORQ CODE's Docker integration checks that Docker Engine (`29.8.2`) and the hardened `torq-sandbox:latest` image are healthy, builds a strict read-only `docker run` invocation mounting only the snapshot directory at `/workspace:rw` with `--network none`, and collects test output cleanly without blocking stdin.

### 7. Error Observation and Correction

Autonomy becomes valuable specifically when first attempts fail. Across Milestone 9 development and testing, two real error-correction behaviors were observed and verified:

- **Exit Guardrail Prevention (`Demo 1` trace):** During early runs where a model attempted to finalize prematurely before all requested files were verified, TORQ CODE's runtime exit guardrail rejected early finalization (`"Agent attempted to finalize before creating/modifying target file"`), prompting the loop to complete target creation and validation cleanly within **9 iterations** (`155,060 ms` total wall time).
- **Iterative Test-Fix-Retest Loop (`Demo 4`, `invoice.py`):** In the companion recorded bug-diagnosis run, initial Docker execution of `run_pytest` on `test_invoice.py` failed because `compute_total()` subtracted a raw discount amount instead of a percentage (`subtotal - discount_pct`). Observing the pytest failure trace returned in the `ToolResult`, the agent inspected `invoice.py`, applied a targeted patch calculating the percentage discount cleanly, re-ran `run_pytest` inside Docker, and achieved passing verification across **4 iterations (`21.7s`)** without modifying `test_invoice.py`.

### 8. Docker Verification

Returning to the multi-file package workflow (`Demo 1`), the final `run_pytest` execution inside the isolated `torq-sandbox:latest` container returned `docker_pytest_passed: True` across all 3 generated modules, guaranteeing that syntax, package relative imports, and assertions execute cleanly in an unprivileged Linux Python 3.11 environment off the host machine.

### 9. Snapshot Review

With tests green, the run enters `RunPhase.COMPLETED` (`9` iterations elapsed in `155.1s` in Demo 1). The snapshot engine computes SHA-256 diffs between the staged files and the baseline host tree so the developer can inspect every added line and modified file through the UI diff viewer or CLI review prompt.

### 10. User Approval and Final Application

In the interactive web dashboard workflow (verified in **Demonstration 10**, **Figure 10**), clicking **Approve & Apply** commits staged modifications atomically into the real host directory while leaving any large uncopied binaries (`>10 MB`) and concurrent user files untouched (`Changes approved and applied to workspace (1 files)`). Choosing **Discard** instead removes only the disposable snapshot directory with zero host impact.

---

## Section 6 — Multi-Provider Model Gateway and Resilience

Relying on a single hosted LLM endpoint leaves a developer tool vulnerable to daily quota ceilings, rate bursts, and offline travel constraints. TORQ CODE routes all model inference through a centralized **Model Gateway** uniting four canonical models under shared request and response contracts.

![Figure 4: ModelGateway Routing and Failover Pipeline](assets/diagrams/fig_04_model_gateway_routing.png)

*Figure 4: Multi-provider inference routing incorporating privacy consent gates, circuit breakers, bounded TPM retries, error classification, and context-preserving local fallback.*

```mermaid
flowchart LR
    Req["InferenceRequest"] --> Cons["Privacy & Code-Context Consent Gate"]
    Cons --> CB["CircuitBreaker Check (RLock)"]
    CB --> Adapter["Cloud or Local Provider Adapter"]
    Adapter --> Classify["ErrorClassifier + Provenance Tracking"]
    Classify -->|"Safety Refusal"| Surf["Surface Immediately (No Bypass)"]
    Classify -->|"Daily Quota / Auth / 404"| Fail["Failover to Next Provider"]
    Cons -.->|"Offline Only / Cloud Blocked"| Local["Local Ollama (Zero Egress)"]
```

### 6.1 Supported Four-Model Matrix

| Priority | Display Name | Provider | Model Identifier | Credential Policy | Operational Behavior & Constraints |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **1** | Groq GPT-OSS 120B | Groq | `openai/gpt-oss-120b` | `GROQ_API_KEY` | High-speed cloud reasoning & native tool use; subject to free-tier `8,000 TPM` / `200,000 TPD` limits (`max_tokens` defaulted to `1,800` on tool turns) |
| **2** | Groq Qwen3.8-Coder 27B | Groq | `qwen/qwen3.8-27b` | `GROQ_QWEN_API_KEY` (isolated) | Coding & multimodal reasoning (`reasoning_format="parsed"`); tool turns capped at `900` default `max_tokens` to fit free-tier windows cleanly |
| **3** | Gemini 3.8 Flash | Google Gemini | `gemini-3.8-flash` | `GEMINI_API_KEY` | Single-attempt HTTP retry (`attempts=1`) for fast `429` detection; preserves `thought_signature` tokens across tool calls |
| **4** | Ollama Qwen2.5-Coder 7B | Ollama (Local) | `qwen2.5-coder:7b` | None (local HTTP) | Zero network egress; resolves installed host tags case-insensitively (`Qwen2.5-Coder:7B`); managed automatically in background |

*Table 4: Canonical four-model lineup and runtime policies.*

### 6.2 Credential Isolation, Readiness Probing, and Failover

- **Strict Credential Scopes:** Credential lookup isolates Groq's standard key from the preview Qwen key while explicitly ensuring an unset Qwen preview key never blocks local `qwen2.5-coder:7b` inference on Ollama (`AUD-14`). Privacy gates check both `allow_cloud_inference` and `allow_cloud_code_context` on every request containing workspace snippets (`AUD-18`).
- **Truthful Readiness vs. Generation Execution:** Pre-remediation builds marked cloud models `"Ready"` merely because keys were non-empty. TORQ CODE now distinguishes **Configured** (key present), **Reachable** (zero-token API metadata lookup passed via `models.get()` / `models.retrieve()`), **Rate Limited** (short per-minute TPM throttle), **Quota Exhausted** (daily TPD or `RESOURCE_EXHAUSTED`), **Invalid Credentials** (401/403), and **Model Unavailable** (404). Critically, a metadata probe succeeding (`Reachable`) confirms valid credentials and endpoint connectivity—it does **not** guarantee remaining token generation quota on upstream free tiers.
- **Error Classification & Provenance:** Every exception routes through a deterministic **Error Classifier**:

| Condition / Exception Class | Gateway Action | Circuit Breaker Impact & Routing Outcome |
| :--- | :--- | :--- |
| **Safety / Policy Refusal** | `SURFACE` | Raises immediately without attempting fallback (`AUD-08`) |
| **Authentication / 404 Model Not Found** | `SKIP` | Marks provider status in cache and moves immediately to next candidate |
| **Short Per-Minute Rate Limit (`<=40s`)** | `RETRY` | Waits bounded backoff without opening circuit breaker, preserving requested cloud model |
| **Daily Quota Exhaustion (`>40s` / TPD)** | `FAILOVER` | Raises immediately without blocking sleep; updates status to `Quota Exhausted` and fails over |
| **Transient 5xx / Network Error** | `RETRY` | Retries up to twice with backoff, then cascades and trips `RLock` `CircuitBreaker` on repeated faults |
| **Malformed Schema (`400 tool_use_failed`)** | `RETRY` (1x) | Retries once cleanly without silently switching models or poisoning outage breakers |

*Table 5: Error classification rules preserving safety refusals, short TPM retries, and accurate primary failover provenance.*

Whenever fallback occurs, `ModelGateway` preserves the conversation history and records `requested_provider`, `requested_model`, `active_provider`, `active_model`, `fallback_used`, and a sanitized `fallback_reason` attributing the primary failure cleanly.

---

## Section 7 — Capability-Gated Tool Architecture

Allowing an LLM to generate arbitrary shell scripts merges reasoning with unconstrained OS execution. TORQ CODE replaces open shells with **17 explicitly typed, permission-tiered tools** registered at startup (`ToolRegistry`).

![Figure 5: Capability-Gated Tool Dispatch Pipeline](assets/diagrams/fig_05_tool_permission_pipeline.png)

*Figure 5: Sequential validation gates enforced before and after any registered tool executes.*

```mermaid
flowchart LR
    Call["Model Tool Call"] --> Tier["Mode Tier Check"] --> Cons["TaskConstraints Check"] --> Appr["Approval Check"] --> Schema["JSON Schema Validation"] --> Timeout["Async Timeout & Byte Cap"]
```

| Permission Tier | Count | Approval Policy | Timeout (s) | Representative Capabilities |
| :--- | :---: | :--- | :---: | :--- |
| **Read-Only** | 6 | Never requires approval | 60 | `list_files`, `read_file`, `search_in_files`, `get_project_structure` |
| **Controlled Write** | 6 | `write_file`, `edit_file`, `apply_patch`, `rename_file` gated | 60 | `create_file`, `edit_file`, `apply_patch`, `create_directory` |
| **Dangerous** | 3 | Always requires approval | 60 | `delete_file`, `delete_directory`, `delete_directory_recursive` |
| **Validation** | 2 | Executes inside sandbox | 30 / 90 | `run_python_compile` (30s), `run_pytest` (90s) |

*Table 6: Permission classification across TORQ CODE's 17 registered tools (complete tool inventory in Appendix A).*

Every invocation undergoes strict type, required-field, and unknown-key checking against its JSON Schema prior to dispatch. Asynchronous execution wraps every handler in `asyncio.wait_for()`, caps oversized outputs cleanly at `51,200` bytes by default so tool logs cannot overflow model context windows, and maps validation or timeout errors directly into structured `ToolResult` messages for iterative self-correction.

---

## Section 8 — Workspace Protection and Docker Validation

TORQ CODE pairs **filesystem confinement and snapshot staging** with **containerized test isolation** to provide layered defense against accidental damage or malicious repository contents.

![Figure 6: Workspace Snapshot Lifecycle](assets/diagrams/fig_06_snapshot_lifecycle.png)

*Figure 6: Snapshot staging flow isolating Agent writes behind baseline Manifest v2 tracking until explicit human approval.*

```mermaid
flowchart LR
    Host["Host Repository"] --> Walk["Guard Filters (Links, Secrets, >10MB)"] --> Stage["Snapshot Copy + Manifest v2"]
    Stage --> Edits["Agent Edits Isolated in Staging"] --> Diff["SHA-256 Diff Preview"]
    Diff --> Choice{"Developer Review"}
    Choice -->|"Approve & Apply"| Commit["Atomic Host Update"]
    Choice -->|"Discard"| Clean["Remove Staging Only"]
```

### 8.1 Workspace Boundaries and Manifest v2 Snapshots

Every file path accepted from a model or HTTP request undergoes canonical normalization that rejects null bytes, Windows drive letters, UNC network paths, NTFS Alternate Data Streams (`:`), and `..` traversal before verifying containment inside the workspace root. On Windows, filenames are stripped of trailing dots and spaces so bypasses such as `.env ` remain blocked alongside `.pem`, `.key`, and `.ssh/` secrets (`AUD-17`). Both directory walking and diffing enforce `followlinks=False` and check Win32 reparse attributes (`FILE_ATTRIBUTE_REPARSE_POINT`) to neutralize symbolic links and NTFS junctions (`AUD-06`).

To prevent slow disk duplication or memory spikes, snapshot creation omits binaries exceeding `10 MB` and VCS/dependency trees (`.git`, `.venv`, `.torq`). Because naive directory diffing previously misclassified those skipped binaries—as well as new files added by the developer mid-run—as deletions upon approval (`AUD-07`), **Manifest v2** records exact baseline files and directories atomically before edits begin. Host deletions during `Approve & Apply` are strictly restricted to entries tracked in the baseline manifest.

### 8.2 Ephemeral Docker Sandbox Isolation

![Figure 7: Hardened Ephemeral Docker Sandbox Architecture](assets/diagrams/fig_07_docker_sandbox_architecture.png)

*Figure 7: Disposable hardened container boundary executing syntax checks and pytest suites off the developer's host OS.*

```mermaid
flowchart TB
    Req["Validation Request (pytest / py_compile)"] --> Check["Argument Flag Guard & Health Check"]
    Check --> Box["Ephemeral torq-sandbox:latest Container (--read-only, --network none, UID 1000, 512m, 1.5 CPU, 100 PIDs)"]
    Box --> Shield["asyncio.shield Container Removal + Orphan Reaping"]
```

| Security Dimension | Enforced Sandbox Control | Boundary / Known Caveat |
| :--- | :--- | :--- |
| **Filesystem & Privilege** | `--read-only`, `--user 1000:1000`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--tmpfs /tmp:noexec,nosuid,nodev,size=64m` | Mounts only disposable snapshot at `/workspace:rw`; never mounts host Docker socket |
| **Network & Resource Limits** | `--network none`, `--memory 512m`, `--memory-swap 512m`, `--cpus=1.5`, `--pids-limit=100`, `stdin=DEVNULL`, `256 KB` stream limit | Distinguishes OOM (`exit_code == 137`) from wall-clock timeout |
| **Lifecycle & Flag Safety** | `asyncio.shield` `docker rm -f` cleanup, orphan reaper (`torq.sandbox=true`), blocks args starting with `-` | Requires Docker Engine locally; relies on standard Linux namespaces; base image uses versioned tag (`AUD-20`) rather than SHA digest |

*Table 7: Hardened Docker sandbox configuration and honest boundary disclosure.*

---

## Section 9 — Working Memory and Persistent Recovery

Autonomous engineering runs frequently pause for review, hit iteration limits, or span server restarts. TORQ CODE protects continuity across four state stores without leaking sensitive credentials to disk.

![Figure 8: State Persistence and Crash Recovery Lifecycle](assets/diagrams/fig_08_persistence_checkpoint_lifecycle.png)

*Figure 8: Unified secret-scrubbed persistence pipeline connecting SQLite WAL storage, atomic JSON checkpoints, and restart restoration.*

```mermaid
flowchart LR
    Mem["RunState + WorkingMemory + Checklist"] --> Scrub["Recursive Secret Scrubbing"]
    Scrub --> SQL["SQLite WAL Store (closing() + Rebuild)"]
    Scrub --> Atom["Atomic .tmp -> os.replace() Checkpoints"]
    SQL --> Res["Restart Recovery & Resume Intent"]
    Atom --> Res
```

- **Working Memory Isolation:** Structured working memory tracks task goals, explicit Plan approval flags, plan steps, modified files, and discovered architectural facts. Ask-mode queries read active memory without corrupting Agent task state, while failover passes concise memory summaries cleanly across provider switches.
- **SQLite WAL & Windows Handle Discipline:** Session histories reside in a workspace-scoped SQLite store configured with Write-Ahead Logging (`PRAGMA journal_mode=WAL`) [6] and a 5-second busy timeout. Wrapping every connection in deterministic `closing()` context managers eliminates lingering Windows file locks (`PermissionError`), while corruption triggers automatic `.corrupt.<timestamp>` quarantine and schema reconstruction (`AUD-13`).
- **Atomic Checkpointing & Resumption:** Run checkpoints and snapshots synchronize atomically via `.tmp` write-and-replace semantics (`os.replace()`). Natural-language inputs such as `"continue"` or `"resume"` restore the exact paused iteration, message history, checklist status, and snapshot overlay across application restarts.
- **Recursive Secret Scrubbing:** Every persisted payload—sessions, checkpoints, knowledge notes, project lists, and event logs—passes through regex filters redacting API keys (`AIza...`, `gsk_...`, `sk-...`, `ghp_...`, `AKIA...`), PEM keys, and `Bearer` headers before reaching disk.

---

## Section 10 — Interactive Web Dashboard and Developer CLI

TORQ CODE pairs a zero-dependency-CDN browser workspace with a clean developer CLI sharing the same gateway, tool, and snapshot guarantees.

### 10.1 Web Dashboard Security and Workflow Ergonomics

Built on FastAPI (`uvicorn`) [2] and vendored static assets (`/static/vendor/` covering Tailwind CSS, DOMPurify [11], Marked, Highlight.js, and FontAwesome), the dashboard operates completely offline (`AUD-11`). Local API routes restrict access to verified localhost origins (`127.0.0.1`, `localhost`, `[::1]`) authenticated by a cryptographic session token paired with `HttpOnly; SameSite=Strict` cookies (`AUD-12`), enforce security response headers (`nosniff`, `DENY`, `no-referrer`), and reject concurrent task collisions with HTTP `409 Conflict` (`AUD-15`). Server-Sent Events (SSE) stream live tool calls, filesystem watcher updates [12], and completion badges without polling storms.

Following UI simplification fixes, the model selector popover and Configuration modal display only clean model names and honest runtime statuses, removing environment-variable names and endpoint URLs from user-facing chrome.

![Figure 9: TORQ CODE Web Dashboard Workspace Interface](assets/screenshots/fig_ui_welcome_dashboard.png)

*Figure 9: TORQ CODE web dashboard depicting project switching, filtered workspace file explorer, Ask/Plan/Agent mode selector, clean cloud model selection (`Groq Qwen3.8-Coder 27B`), and active Docker sandbox readiness.*

![Figure 10: Live Browser Agent Execution Trace and Applied Workspace Changes](assets/screenshots/fig_ui_demo10_dashboard.png)

*Figure 10: Actual live dashboard Agent execution trace (previously recorded Demo 10 workflow) confirming file inspection (`read_file`), edit (`write_file`), container compilation (`run_python_compile`), and user-approved snapshot application (`Changes approved and applied to workspace`).*

![Figure 11: Configuration and Health Modal Reflecting Real Provider States](assets/screenshots/fig_ui_config_health_modal.png)

*Figure 11: Actual post-remediation Configuration and Health interface displaying truthful provider statuses observed during live verification (`Groq: Unavailable` after hitting daily TPD limits, `Gemini: Quota Exhausted`, `Ollama Local: Operational`), the four clean enabled model cards, execution limits, and Docker Engine (`29.8.2`) readiness.*

### 10.2 Developer CLI Surface

The `torq` CLI exposes eight Typer commands (`doctor`, `config`, `init`, `run`, `ask`, `plan`, `chat`, and `ui`) [4]. Notably, `torq init` provisions `.env` templates offline from packaged package resources without requiring the source git checkout, `torq run` and interactive `torq chat` expose `--apply` / `/apply` / `/discard` snapshot controls aligned with the web UI (`AUD-10`), and `torq ui` probes the local TCP socket cleanly before opening the user's browser.

---

## Section 11 — Security Engineering

Security hardening spans five concrete defense boundaries verified by dedicated regression suites:

1. **Frontend & API Hardening:** All model-generated markdown passes through vendored `DOMPurify` [11], template expressions escape dynamic fields, interactive buttons attach via DOM `addEventListener()`, and sensitive GET/POST endpoints enforce cryptographic tokens and localhost origins (`AUD-01`, `AUD-12`).
2. **Elimination of Shell & Git Flag Injection:** Desktop IDE launches resolve executables directly (`Code.exe` / `shutil.which`) without shell wrappers (`cmd.exe /c`), while branch switching validates branch names via `git check-ref-format --branch` and isolates hooks (`-c core.hooksPath=<devnull>`) (`AUD-02`, `AUD-03`).
3. **Identifier & Filesystem Confinement:** Path traversal validation and `validate_safe_identifier()` lock snapshots, runs, checkpoints, and search queries strictly within authorized project roots, rejecting NTFS reparse junctions and trailing-space secret names (`AUD-05`, `AUD-06`, `AUD-17`).
4. **Refusal Policy Integrity:** Provider safety refusals propagate directly via `ErrorAction.SURFACE`, preventing silent provider hopping (`AUD-08`).
5. **Windows Subprocess Suppression:** Headless child utilities (`git`, `docker`, Python folder picker) and background `ollama serve` processes launch with `CREATE_NO_WINDOW` and hidden `STARTUPINFO` (`SW_HIDE`) plus `DEVNULL` stdin, preventing flashing Windows Command Prompt windows while leaving explicit GUI launches unaffected.

TORQ CODE implements rigorous workstation isolation; it does not claim formal third-party compliance certification or multi-tenant server hardening.

---

## Section 12 — Testing Methodology and Experimental Results

Verification follows a multi-layered pyramid combining fast mocked unit tests, real SQLite/FastAPI integration tests, live ephemeral Docker container checks, live API provider evaluations, browser automation checks, and end-to-end demonstrations.

### 12.1 Fresh Post-Remediation Test Suite (`8886e2e`)

Running the full automated suite (`pytest tests/unit tests/integration -v --tb=short`) [10] after all `v0.2.0` remediation and cloud/UI changes on commit `8886e2e` verified **289 passed, 0 failed, and 0 skipped** in **42.20 seconds** across 32 test files, with **1 third-party `DeprecationWarning`** emitted inside the external `google-genai` SDK (`AiohttpClientSession`). Frontend inline JavaScript passed `node --check` cleanly (`exit 0`).

![Figure 12: Verified Automated Test Coverage Across Domains](assets/diagrams/fig_12_test_coverage_distribution.png)

*Figure 12: Exact test count distribution across the 289 automated unit and integration tests verified after commit `8886e2e`.*

| Verification Layer | Execution Scope | Measured Outcome | Status / Notes |
| :--- | :--- | :--- | :--- |
| **Full Automated Pytest Suite** | 32 files (`tests/unit` + `tests/integration`) | **289 passed, 0 failed, 0 skipped** (`42.20s`) | Freshly verified post-`8886e2e`; 1 external `google-genai` warning |
| **Live Docker Sandbox E2E** | 7 end-to-end container tests | **7 / 7 passed** | Executed against live Docker Engine `29.8.2` & `torq-sandbox:latest` |
| **Frontend JS Static Check** | Extracted `<script>` blocks | **Exit 0** (`node --check`) | Freshly verified post-`8886e2e` |

*Table 8: Post-remediation automated test and static validation baseline.*

### 12.2 Live Inference Checks, Windows Verification, and Recorded Demonstrations

Live provider probes directly expose real free-tier quota boundaries alongside healthy local and cloud execution:

| Check / Demonstration | Target Provider & Model | Measured Outcome | Evidence Timing & Classification |
| :--- | :--- | :--- | :--- |
| **Live Groq Qwen Ask Execution** | Groq `qwen/qwen3.8-27b` | **PASS** — inspected `sample.py` directly on Groq (`fallback_used=False`) | **2,016.5 ms** (fresh post-remediation check) |
| **Live Groq Agent Tool Loops** | Groq `gpt-oss-120b` & `qwen/qwen3.8-27b` | **PARTIAL / QUOTA-LIMITED** — executed initial native tool calls cleanly before hitting shared org `200,000 TPD` limit (`199,794` / `198,120` used), cascading cleanly to Ollama (`helper.py` created) | Fresh post-remediation check (`43.7s` / `51.6s` incl. failover) |
| **Live Gemini Quota Check** | Gemini `gemini-3.8-flash` | **REACHABLE PROBE / QUOTA-EXHAUSTED GENERATION** — zero-token `models.get()` probe passed (`Reachable`); `generate_content()` encountered host `429 RESOURCE_EXHAUSTED`, cascading cleanly and displaying `Quota Exhausted` | **4,046.3 ms** cascade (external daily quota limit, not code defect) |
| **Live Local Ollama Offline** | Ollama `Qwen2.5-Coder:7B` | **PASS** — executed offline (`fallback_used=False`), reusing existing `ollama.exe` PID `7684` with zero extra spawns | **14,124.6 ms** (fresh post-remediation check) |
| **Live Browser UI & Process Check** | FastAPI `127.0.0.1:8765` + Windows `Get-Process` | **PASS** — `0` browser console errors, clean model cards & Configuration modal (**Figure 11**), `MainWindowHandle=0` across `ollama`/`cmd`/`conhost` | Fresh interactive verification (note: not an unattended multi-hour soak test) |
| **End-to-End Demonstrations (1–10)** | Package creation (`math_utils`), Web App, Constrained Edit, Invoice Repair (`invoice.py`), Plan Approval, Error Recovery, Failover, Restart Recovery, Sandbox E2E, Demo 10 Browser | **10 / 10 passed** (`155.1s` Demo 1, `21.7s` Demo 4, `61.0s` Demo 5, **Figure 10**) | *Previously recorded result* (`Milestone 9–10` log baseline) |
| **17-Tool & Wheel Packaging Sweep** | All `17` registry tools + disposable `venv` wheel | **17 / 17 tools passed**; `compileall`, `pip check`, `torq init`, `torq doctor` exit `0` | *Previously recorded result* (`Milestone 9–10` baseline) |

*Table 9: Consolidated live inference results (`8886e2e`) alongside clearly distinguished prior milestone verifications.*

---

## Section 13 — Key Engineering Challenges and Design Decisions

Building TORQ CODE surfaced subtle OS, network, and agentic edge cases whose resolutions drove architectural maturity:

1. **Gemini Daily Quota Timeout Stall:** During live testing, real Google `429 RESOURCE_EXHAUSTED` payloads carrying `"retry in 13h5m15s ... retryDelay: 47115s"` caused the gateway to stall over 40 seconds because the upstream `google-genai` SDK retried internally while a naive regex extracted `"13"` instead of `47,115s`. Configuring single-attempt `HttpRetryOptions(attempts=1)` [8] and full duration string parsing reduced quota failover detection latency to roughly **2.6–4.0 seconds**, verified via unit tests and live quota probes.
2. **Groq Cross-Model Substitution & Rate-Limit Attribution:** Heavy 17-tool prompts routinely collided with Groq's `8,000 TPM` and `200,000 TPD` free-tier caps. Previously, `GroqProvider` silently swapped models internally mid-run on `429`, triggering `400 tool_use_failed` schema errors misclassified as transient outages that locked the `CircuitBreaker` for 60 seconds and masked primary error provenance. Removing silent internal swaps, separating per-minute TPM waits (`<= 40s`) from daily TPD exhaustion, lowering free-tier `max_tokens` defaults, and preserving `primary_error` restored truthful failover diagnostics.
3. **Snapshot Deletion of >10 MB Binaries & Concurrent Host Additions:** When large host assets were skipped from snapshot copying, naive diffing marked them deleted upon snapshot application. Introducing baseline tracking in **Manifest v2** preserved every large uncopied binary and concurrent host edit verified by dedicated deletion-engine regression tests.
4. **Windows Reparse Points & Hidden-Process Management:** Windows introduces two desktop hazards absent on Linux: NTFS junctions (`FILE_ATTRIBUTE_REPARSE_POINT`) bypassing `Path.is_symlink()`, and `DETACHED_PROCESS` forcing headless CLI daemons (`ollama.exe serve`) to allocate flashing `conhost.exe` console windows. Explicitly filtering NTFS reparse attributes across walks/diffs and switching headless background utilities and daemons to `CREATE_NO_WINDOW` with `STARTUPINFO(SW_HIDE)` eliminated both hazards cleanly while keeping explicit GUI launches functional.
5. **Negative Modification Constraints:** Prompts requesting targeted edits alongside exclusions (e.g., *"do not modify `notes.md`"*) initially triggered filename regexes that registered excluded files as valid edit targets. Negative-clause extraction and exact subdirectory canonical matching resolved both issues cleanly.

---

## Section 14 — Limitations, Environment and Future Scope

### 14.1 Verified Runtime Environment

| Component | Verified Version / Baseline | Role |
| :--- | :--- | :--- |
| **Python Runtime & Packaging** | Python `3.13.12` (`>=3.11`), `pyproject.toml` (`hatchling`) | Core application runtime and wheel distribution (`torq-code` `0.1.0`) |
| **API & CLI Core** | FastAPI `0.141.1`, Uvicorn `0.52.4`, Typer `0.24.1`, Pydantic `2.12.5` | Local web dashboard, SSE telemetry, CLI entrypoints, typed settings |
| **Inference Integrations** | `groq` `0.37.1`, `google-genai` `1.75.0`, `httpx` `0.28.1`, Ollama `0.30.7` | Cloud providers and zero-egress local model runner |
| **Isolation & Storage** | Docker Engine `29.8.2`, `docker` SDK `7.2.0`, `sqlite3` (WAL), Watchdog `6.0.0` | Ephemeral sandbox validation, session persistence, live file tree sync |
| **Test Tooling** | Pytest `9.1.1`, `pytest-asyncio` `1.5.0`, Node.js (`--check`) | Automated regression suite (`289` tests) and JS syntax verification |

*Table 10: Verified core implementation and testing environment (`E:\Aiver\TORQ`).*

### 14.2 Current Limitations

- **No Token-by-Token Streaming:** Dashboard SSE channels stream iteration phases and completion cards smoothly rather than incremental LLM token deltas.
- **No Automatic Context Compaction:** Oversized tool outputs are truncated cleanly, yet ultra-long sessions still rely on bounded sliding history rather than automated semantic summarization.
- **Unpinned Lockfile & Container Digest:** `pyproject.toml` specifies clean major/minor bounds and `sandbox.Dockerfile` targets `python:3.11-slim`, while hash lockfiles and external `@sha256:` image digests remain unpinned (`AUD-20`).
- **Absent Local Static Linters:** `ruff`, `mypy`, and `pip-audit` profiles are configured in project metadata and CI workflows, though binaries were absent in the local Windows runtime.
- **Free-Tier Cloud Token Ceilings:** Sending 17 tool schemas consumes ~2,200–3,500 tokens per turn, restricting sustained multi-turn cloud loops on free-tier Groq (`8k TPM / 200k TPD`) and host Gemini quotas—making local Ollama vital for long autonomous tasks.
- **Windows Interactive Verification Window:** Desktop console suppression (`MainWindowHandle=0`) was verified during interactive server and browser testing rather than an unattended multi-hour soak test.

### 14.3 Future Scope & Conclusion

Planned evolution includes provider-neutral async token streaming, AST-backed repository symbol indexing with automated context compaction to cut per-turn token footprint, pinned hash lockfiles paired with digest-pinned container profiles, and multi-language sandbox profiles beyond Python.

**Conclusion:** TORQ CODE demonstrates how deterministic runtime engineering turns LLM reasoning into a reliable, inspectable software development workflow. By combining strict filesystem confinement, Manifest v2 snapshot staging, non-root network-isolated Docker validation, durable WAL persistence, and truthful multi-provider resilience, the system delivers a solid Project 1 autonomous coding foundation verified across **289 passing automated tests** and live end-to-end execution.

---

## References

1. Python Software Foundation, *Python 3.13 Standard Library Documentation* (`asyncio`, `subprocess`, `sqlite3`, `pathlib`, `os.lstat`), https://docs.python.org/3/
2. Sebastián Ramírez, *FastAPI Framework Documentation* (Middleware, Lifespan, `StreamingResponse`, `TestClient`), https://fastapi.tiangolo.com/
3. Pydantic Services Inc., *Pydantic v2 and Pydantic-Settings Documentation*, https://docs.pydantic.dev/latest/
4. Sebastián Ramírez, *Typer CLI Library Documentation*, https://typer.tiangolo.com/
5. Docker Inc., *Docker Engine Run Reference and Container Security* (`--read-only`, `--cap-drop`, `--network none`, `--pids-limit`), https://docs.docker.com/engine/containers/run/
6. SQLite Consortium, *Write-Ahead Logging (`PRAGMA journal_mode=WAL`) and Concurrency Documentation*, https://www.sqlite.org/wal.html
7. Groq Inc., *Groq Cloud API and Python SDK Documentation* (Tool Use, Reasoning Formats, Rate Limits), https://console.groq.com/docs/
8. Google LLC, *Google GenAI Python SDK (`google-genai`) and Gemini API Documentation*, https://ai.google.dev/gemini-api/docs
9. Ollama Project, *Ollama REST API and Local Model Runtime Documentation*, https://github.com/ollama/ollama/blob/main/docs/api.md
10. Pytest Development Team, *Pytest and Pytest-Asyncio Documentation*, https://docs.pytest.org/
11. Cure53, *DOMPurify Client-Side HTML Sanitizer Documentation*, https://github.com/cure53/DOMPurify
12. Gorakhargosh, *Watchdog Python Filesystem Events Documentation*, https://python-watchdog.readthedocs.io/

---

## Appendices

### Appendix A — Complete 17-Tool Capability Inventory

| # | Tool Name | Category | Approval Required | Timeout (s) | Functional Summary |
| :---: | :--- | :--- | :---: | :---: | :--- |
| 1 | `list_files` | `read_only` | No | 60 | Lists workspace directories/files excluding `.git`, `.torq`, binaries, and secrets |
| 2 | `get_project_structure` | `read_only` | No | 60 | Produces filtered repository hierarchy overview |
| 3 | `read_file` | `read_only` | No | 60 | Reads bounded text files; blocks binaries, secrets, and escapes |
| 4 | `search_in_files` | `read_only` | No | 60 | Regex/substring text search across repository (`followlinks=False`) |
| 5 | `search_files` | `read_only` | No | 60 | Glob file discovery strictly inside workspace boundaries |
| 6 | `search_code` | `read_only` | No | 60 | Code symbol and snippet search respecting excluded trees |
| 7 | `create_file` | `controlled_write` | No | 60 | Initializes new workspace file; rejects overwriting existing files |
| 8 | `write_file` | `controlled_write` | Yes | 60 | Writes or replaces target file contents cleanly |
| 9 | `edit_file` | `controlled_write` | Yes | 60 | Exact target-to-replacement string edit |
| 10 | `apply_patch` | `controlled_write` | Yes | 60 | Targeted multi-hunk replacement patch with CRLF/LF tolerance |
| 11 | `rename_file` | `controlled_write` | Yes | 60 | Moves or renames files/directories within workspace root |
| 12 | `create_directory` | `controlled_write` | No | 60 | Creates directories and missing parent paths within workspace |
| 13 | `delete_file` | `dangerous` | Yes | 60 | Removes a single non-secret workspace file |
| 14 | `delete_directory` | `dangerous` | Yes | 60 | Removes an empty workspace directory |
| 15 | `delete_directory_recursive` | `dangerous` | Yes | 60 | Recursive directory delete scanning for nested secrets/junctions first |
| 16 | `run_pytest` | `validation` | No | 90 | Runs `pytest` inside isolated ephemeral Docker container (`torq-sandbox:latest`) |
| 17 | `run_python_compile` | `validation` | No | 30 | Verifies Python syntax inside isolated Docker container |

*Table 11: Complete 17-tool registry extracted from `create_default_registry()`.*

### Appendix B — Consolidated Audit & Defect Remediation Summary

| Identifier Range | Scope Addressed | Key Fixes Implemented | Final Status |
| :--- | :--- | :--- | :--- |
| **`AUD-01` – `AUD-04`** | Frontend XSS, IDE shell execution, Git branch flags, Dockerfile path | Vendored `DOMPurify`, security headers, direct `Code.exe` launch, `git check-ref-format`, packaged `sandbox.Dockerfile` | Fixed (Verified) |
| **`AUD-05` – `AUD-09`** | Traversal IDs, symlinks/junctions, >10MB snapshot deletes, refusals, cancel states | `validate_safe_identifier()`, NTFS reparse checks, Manifest v2 diff/apply, unconditional refusal surface, explicit `CANCELLED` branch | Fixed (Verified) |
| **`AUD-10` – `AUD-15`** | CLI apply, offline assets, GET/IPv6 auth, SQLite locks, Qwen/Ollama routing, races | CLI `--apply`/`/apply`, `/static/vendor/*`, token/cookie auth, WAL + `closing()` + `.corrupt` recovery, `409` guard, `RLock` breaker | Fixed (Verified) |
| **`AUD-16` – `AUD-19`** | Cycle detection, Plan handoff, `.env ` bypass, settings sync, SSE/snapshot UI polish | Ordered history + `A->B->A->B` halt, `/plan/approve`, Windows dot/space normalization, thread offload, restart pause restore | Fixed (Verified) |
| **`AUD-20` – `AUD-21`** | Bounds, `compose.yaml`, CI workflow, token streaming, digest/lockfile pinning | Tightened bounds, CI wheel/JS checks verified; streaming, auto-compaction, lockfile, SHA digest & minor helper cleanup deferred | Partially Fixed (Scoped) |
| **`DEF-001` – `DEF-006`** | Packaging README, env-var list parsing, Windows console cp1252, empty arg dict, switch log, CRLF patches | Added `README.md`, union validator, ASCII console markers, explicit `dict` type check, initial switch tracking, newline patch tolerance | Closed |

*Table 12: Consolidated summary of audit findings (`AUD-01`–`AUD-21`) and tracked defects (`DEF-001`–`DEF-006`).*

### Appendix C — Core Package Subsystem Map (`src/torq_code/`)

| Subsystem Directory | Key Internal Modules | Responsibility |
| :--- | :--- | :--- |
| `agent/` | `controller.py`, `action_protocol.py`, `constraints.py`, `memory.py`, `checkpoint.py`, `state.py`, `events.py`, `checklist.py` | Control loop, action parsing, task constraints, working memory, atomic checkpoints, SSE broadcaster |
| `gateway/` | `__init__.py`, `model_gateway.py`, `model_registry.py`, `circuit_breaker.py`, `error_classifier.py` | Contracts, consent checks, routing, canonical model list, `CircuitBreaker`, `ErrorClassifier` |
| `providers/` | `base.py`, `groq_provider.py`, `gemini_provider.py`, `ollama_provider.py`, `ollama_runtime.py` | Provider adapters, metadata probing, credential isolation, hidden Ollama lifecycle |
| `tools/` | `__init__.py`, `registry.py`, `filesystem.py`, `mutations.py`, `testing.py` | Schema validator, timeout/truncation wrapper, and 17 tool implementations |
| `execution/` | `sandbox.py`, `docker_manager.py`, `process.py`, `contracts.py`, `sandbox.Dockerfile` | Hardened container runner, Docker health check, Win32 `CREATE_NO_WINDOW` subprocess helpers |
| `workspace/` | `__init__.py`, `snapshot.py`, `watcher.py` | Canonical boundary confinement, NTFS junction & secret checks, Manifest v2 snapshots, Watchdog watcher |
| `ui/` & `cli/` & `config/` | `ui/app.py`, `ui/session_store.py`, `ui/index.html`, `cli/__init__.py`, `config/__init__.py` | FastAPI API, SQLite WAL store, secret scrubbing, offline SPA, Typer CLI, Pydantic settings |

*Table 13: Implementation module inventory across the 46 Python files (`13,758` LOC) and frontend SPA (`4,960` LOC).*

### Appendix D — Non-Secret Configuration Keys & Test Suite Inventory

**Non-Secret Environment Settings (`.env.example` / `Settings`):** `MODEL_PROVIDER_ORDER` (default cascade), `ALLOW_CLOUD_INFERENCE` / `ALLOW_CLOUD_CODE_CONTEXT` (boolean egress consent gates), `ALLOW_PAID_PROVIDERS` (`False`), `MAX_AGENT_ITERATIONS` (`10`), `MAX_REPAIR_ATTEMPTS` (`3`), `MODEL_REQUEST_TIMEOUT_SECONDS` (`90`), `TOOL_TIMEOUT_SECONDS`, `MAX_TOOL_RESULT_BYTES`, `OLLAMA_BASE_URL` (`http://localhost:11434`), and `OLLAMA_MODEL` (`qwen2.5-coder:7b`). *Actual API keys are omitted intentionally and stored solely out of version control.*

**Automated Test Inventory (32 Files, 289 Tests):**
- `tests/unit/` (31 files, 282 tests): `test_action_protocol.py`, `test_ask_synthesis_and_fallback.py`, `test_backend_stabilization.py`, `test_circuit_breaker.py`, `test_contracts.py`, `test_controller.py`, `test_deletion_engine.py`, `test_docker_manager.py`, `test_errors.py`, `test_four_model_integration.py`, `test_m9_live_discoveries.py`, `test_memory.py`, `test_milestones_5_to_8_hardening.py`, `test_model_gateway.py`, `test_modes_and_controller.py`, `test_mutations.py`, `test_ollama_runtime.py`, `test_p0_aud01_to_aud09_regressions.py`, `test_p0_security_remediation.py`, `test_p1_aud10_to_aud18_regressions.py`, `test_phase1_to_3_cloud_ollama_ui.py`, `test_project_workspace_settings_repair.py`, `test_resumable_agent.py`, `test_sandbox.py`, `test_settings.py`, `test_signature_processing_animation.py`, `test_state.py`, `test_task_scoped_memory.py`, `test_ui.py`, `test_workspace.py`, `test_workspace_watcher.py`.
- `tests/integration/` (1 file, 7 tests): `test_sandbox_e2e.py`.

### Appendix E — Internal Repository Evidence Provenance

- **Audit & Implementation Reports:** `docs/reports/TORQ_CODE_V0.2.0_FINAL_AUDIT.md`, `docs/reports/TORQ_CODE_V0.2.0_IMPLEMENTATION_LOG.md`, `docs/reports/TORQ_CODE_V0.2.0_PROJECT_1_FINAL_EVALUATION.md`, `docs/DEFECT_REGISTER.md`
- **Architecture Decision Records:** `docs/ADR/ADR-001-runtime-model-cascade.md`, `docs/ADR/ADR-002-docker-sandbox-security-boundary.md`, `docs/ADR/ADR-003-zero-cost-cloud-readiness.md`
- **Recorded Multi-File Run Logs:** `runs/run-fo2rcd70/state.json`, `runs/run-6fat4t2v/state.json`, Milestone 9–10 demonstration scripts and recorded verification summary (`155.1s` Demo 1 `math_utils` verification, `21.7s` Demo 4 `invoice.py` repair loop, `demo10_live_dashboard.png`)
- **UI & Diagram Assets:** `docs/submission/assets/diagrams/` (`fig_01`–`fig_08`, `fig_12`) and `docs/submission/assets/screenshots/` (`fig_ui_welcome_dashboard.png`, `fig_ui_demo10_dashboard.png`, `fig_ui_config_health_modal.png`)
