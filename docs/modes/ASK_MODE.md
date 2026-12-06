# TORQ CODE — Ask Mode Specification

## 1. Overview & Purpose
**Ask Mode** is a conversational, advisory, and analytical execution state designed for developer queries, code explanations, architectural deep-dives, debugging suggestions, and repository exploration. It provides direct, evidence-grounded answers without altering any repository state.

---

## 2. Capabilities & Allowed Actions
In Ask Mode, the agent is empowered to:
* **Explore Repository Layout:** Discover folder hierarchies, directory structures, and file locations.
* **Inspect Source Code:** Read and analyze files, modules, configuration files, and documentation.
* **Search Codebase:** Perform regex and keyword searches across workspace files to locate symbol definitions, function calls, and references.
* **Explain & Review Code:** Explain complex algorithms, decipher legacy code, review PRs/diffs, and analyze design patterns.
* **Brainstorm Solutions:** Propose conceptual architectures, pseudo-code, and example snippets directly within the markdown response.
* **Contextual Query Answering:** Answer questions grounded in actual repository contents rather than general LLM speculation.

---

## 3. Strict Limitations & Security Boundary
To guarantee absolute safety in Ask Mode, the following strict limitations are enforced at the runtime policy level:
* **ZERO File Mutations:** The agent cannot create, modify, overwrite, delete, or patch any file in the workspace.
* **ZERO Code Execution:** The agent cannot run test suites, compile scripts, or execute shell commands on the host or inside Docker.
* **Read-Only Confinement:** Any attempt to invoke mutation or execution tools is blocked by the runtime before tool dispatch.
* **Non-Invasive:** Does not modify repository git state, working tree, or staged files.

---

## 4. Tool Access Matrix

| Tool Name | Tool Type | Access in Ask Mode | Runtime Behavior |
|---|---|:---:|---|
| `list_files` | Inspection | **ALLOWED** | Lists directory contents within workspace bounds |
| `get_project_structure` | Inspection | **ALLOWED** | Generates ASCII directory hierarchy |
| `read_file` | Inspection | **ALLOWED** | Reads text file contents with line limits |
| `search_in_files` | Inspection | **ALLOWED** | Searches regex patterns across files |
| `create_file` | Mutation | **BLOCKED** | Unregistered / Denied with `ToolPermissionError` |
| `write_file` | Mutation | **BLOCKED** | Unregistered / Denied with `ToolPermissionError` |
| `apply_patch` | Mutation | **BLOCKED** | Unregistered / Denied with `ToolPermissionError` |
| `run_pytest` | Testing | **BLOCKED** | Unregistered / Denied with `ToolPermissionError` |
| `run_python_compile` | Testing | **BLOCKED** | Unregistered / Denied with `ToolPermissionError` |

---

## 5. Standard Workflow
```mermaid
flowchart LR
    Query[User Query] --> Inspect[Read-Only Inspection Tools]
    Inspect --> Synthesize[Analyze & Formulate Grounded Answer]
    Synthesize --> Output[Structured Ask Mode Response]
    Output --> Transition{User wants changes?}
    Transition -- Yes --> Plan[Switch to Plan Mode or Agent Mode]
    Transition -- No --> Done[Conclude Turn]
```

---

## 6. Mode Transitions
* **Switch to Plan Mode:** Recommended when the user's query reveals a need to plan an architectural refactoring, feature addition, or multi-file change.
* **Switch to Agent Mode:** Recommended if the user approves moving directly to automated implementation.
