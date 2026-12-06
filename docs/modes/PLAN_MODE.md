# TORQ CODE — Plan Mode Specification

## 1. Overview & Purpose
**Plan Mode** is an architectural planning, scoping, and task-structuring state. It enables the agent to investigate existing code, analyze technical requirements, trace dependencies, map potential risks, and generate an actionable, step-by-step implementation plan before touching a single line of production code.

---

## 2. Capabilities & Allowed Actions
In Plan Mode, the agent is empowered to:
* **Deep Workspace Reconnaissance:** Inspect repository architecture, package declarations (`pyproject.toml`), existing test suites, and database models.
* **Dependency & Impact Analysis:** Identify which modules, interfaces, and test files will be affected by a proposed change.
* **Structured Roadmap Generation:** Break down complex feature requests or bug fixes into atomic, sequenced tasks with explicit acceptance criteria.
* **Testing Strategy Formulation:** Formulate a verification strategy specifying which unit tests, integration tests, or edge-case tests need to be authored or executed.
* **Risk & Tradeoff Assessment:** Highlight potential breaking changes, performance bottlenecks, and security considerations.
* **Working Memory Population:** Populate the `WorkingMemory` subsystem with facts, affected file lists, and checklist milestones for seamless handoff to Agent Mode.

---

## 3. Strict Limitations & Security Boundary
* **ZERO Source Code Modifications:** The agent is strictly prohibited from altering, creating, or deleting application code files during Plan Mode.
* **ZERO Execution of Untrusted Code:** Test execution and compilation tools remain disabled.
* **Application-Managed Plan Persistence:** Plan mode tools remain strictly read-only for workspace files. When Plan Mode finishes, TORQ automatically persists the structured plan artifact into `.torq/plans/<run_id>.md` and `WorkingMemory.approved_plan` for direct handoff to Agent Mode.
* **Guaranteed Safe Exploration:** Developers can safely use Plan Mode on critical production repositories without risk of accidental regressions or unwanted file changes.

---

## 4. Tool Access Matrix

| Tool Name | Tool Type | Access in Plan Mode | Runtime Behavior |
|---|---|:---:|---|
| `list_files` | Inspection | **ALLOWED** | Explores directories to identify relevant modules |
| `get_project_structure` | Inspection | **ALLOWED** | Examines architectural organization |
| `read_file` | Inspection | **ALLOWED** | Reads source code, docstrings, and tests |
| `search_in_files` | Inspection | **ALLOWED** | Discovers references, callers, and call sites |
| `create_file` | Mutation | **BLOCKED (App Persists `.torq/plans/*.md`)** | Unregistered / Denied with `ToolPermissionError`; controller persists final plan to `.torq/plans/<run_id>.md` |
| `write_file` | Mutation | **BLOCKED** | Unregistered / Denied with `ToolPermissionError` |
| `apply_patch` | Mutation | **BLOCKED** | Unregistered / Denied with `ToolPermissionError` |
| `run_pytest` | Testing | **BLOCKED** | Unregistered / Denied with `ToolPermissionError` |
| `run_python_compile` | Testing | **BLOCKED** | Unregistered / Denied with `ToolPermissionError` |

---

## 5. Standard Workflow
```mermaid
flowchart TD
    Task[User Goal or Feature Request] --> Recon[Investigate Codebase & Dependencies]
    Recon --> Analyze[Evaluate Trade-offs & Test Requirements]
    Analyze --> Structure[Assemble Phased Checklist & Impact Matrix]
    Structure --> Present[Present Structured Plan Card]
    Present --> Action{User Reviews Plan}
    Action -- "Execute Plan" --> AgentMode[Transition to Agent Mode with Plan Context]
    Action -- "Refine Plan" --> Recon
```

---

## 6. Mode Transitions
* **One-Click Transition to Agent Mode:** The plan is formatted with an interactive trigger (CLI command or UI button). When approved, the plan steps are automatically loaded into the Agent's `WorkingMemory` checklist, and execution begins seamlessly without re-asking or re-planning.
