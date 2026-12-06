# TORQ CODE — Agent Mode Specification

## 1. Overview & Purpose
**Agent Mode** is the fully autonomous, model-directed execution state of TORQ CODE. In this state, the agent iterates dynamically through the engineering loop: inspecting the workspace, planning micro-steps, creating and patching files, running automated tests inside a hardened Docker sandbox, auto-repairing errors, and delivering evidence-backed verification.

---

## 2. Capabilities & Allowed Actions
In Agent Mode, the agent is empowered to:
* **Full Workspace Inspection:** Read any authorized file, list directories, and perform regex searches across the codebase.
* **Controlled Code Mutations:** Create new files, update existing files, and apply targeted surgical patches with unified diff previews.
* **Docker Sandboxed Test Execution:** Run full test suites (`pytest`) and syntax compilation checks inside the disposable `torq-sandbox:latest` container with `--network none`.
* **Autonomous Error Diagnosis & Self-Repair:** If a sandboxed test fails, the agent analyzes the traceback, inspects the relevant code, formulates a repair hypothesis, and applies a fix (bounded by `max_repair_attempts`).
* **Multi-Turn Working Memory:** Maintains an active, provider-neutral working memory ledger tracking completed steps, current hypotheses, applied changes, and sandbox results.
* **Continuous Failover Resilience:** Seamlessly transitions across model providers (Gemini $\to$ Groq $\to$ Ollama) mid-task without losing execution state.

---

## 3. Strict Limitations & Security Boundary
Even in Agent Mode, strict safeguards protect the host and user:
* **Zero Host Code Execution (ADR-002):** Model-generated code and test suites **NEVER execute directly on the Windows host**. All executions route strictly through the Docker sandbox container.
* **Human-in-the-Loop Mutation Approval:** File modifications require explicit user sign-off (via CLI prompt or Web UI approval card) before changes are permanently committed to the host workspace.
* **Network Isolation:** Sandboxed code runs with `--network none` to prevent data exfiltration, phone-home scripts, and external network attacks.
* **Bounded Iterations:** Execution is strictly limited by `max_agent_iterations` (default 10) and `max_repair_attempts` (default 3) to prevent runaway loops and token exhaustion.
* **Secret Protection:** Automatic redaction and access denial for sensitive files (`.env`, `.pem`, `id_rsa`, `.key`).

---

## 4. Tool Access Matrix

| Tool Name | Tool Type | Access in Agent Mode | Runtime Behavior |
|---|---|:---:|---|
| `list_files` | Inspection | **ALLOWED** | Explores workspace files and folders |
| `get_project_structure` | Inspection | **ALLOWED** | Generates directory hierarchy |
| `read_file` | Inspection | **ALLOWED** | Reads source code and config files |
| `search_in_files` | Inspection | **ALLOWED** | Locates symbols and references |
| `create_file` | Mutation | **ALLOWED (Approval Required)** | Creates new file; presents diff preview to user |
| `write_file` | Mutation | **ALLOWED (Approval Required)** | Overwrites file; presents diff preview to user |
| `apply_patch` | Mutation | **ALLOWED (Approval Required)** | Applies surgical patch; presents diff preview to user |
| `run_pytest` | Testing | **ALLOWED (Sandboxed)** | Runs `pytest` inside `torq-sandbox:latest` container |
| `run_python_compile` | Testing | **ALLOWED (Sandboxed)** | Verifies Python syntax inside Docker sandbox |

---

## 5. Standard Workflow
```mermaid
flowchart TD
    Start[User Task / Approved Plan] --> Memory[Initialize / Resume Working Memory]
    Memory --> Inspect[Inspect Relevant Files]
    Inspect --> Mutate[Propose Mutation / Patch]
    Mutate --> Approval{User Approves Diff?}
    Approval -- Rejected --> Repair[Adjust Strategy / Ask Guidance]
    Approval -- Approved --> Apply[Apply to Workspace]
    Apply --> Sandbox[Execute Tests in Docker Sandbox]
    Sandbox --> Eval{Tests Pass?}
    Eval -- No & Retries Left --> AutoRepair[Diagnose & Generate Fix]
    AutoRepair --> Mutate
    Eval -- No & Max Retries --> ReportFail[Report Failure with Evidence]
    Eval -- Yes --> ReportPass[Report Evidence-Backed Success]
```

---

## 6. Mode Transitions
* **Revert to Ask Mode:** Triggered when the agent requires strategic human guidance or code clarification before proceeding with further mutations.
* **Revert to Plan Mode:** Triggered if unexpected architectural complexity is discovered that invalidates the original task scope.
