# TORQ STUDIO — User Guide

This guide explains how engineers operate the **TORQ STUDIO Factory Workbench** (`torq-studio ui`) and CLI (`torq-studio`) across a complete `full_sdlc_v1` workflow.

---

## 1. Navigation & Global Workspace Layout

- **Left Navigation Rail (`#studio-nav-rail`):** Switches between `Overview` (`Alt+1`), `Projects` (`Alt+2`), `Project Workbench` (`Alt+3`), `Workflows` (`Alt+4`), `Agents` (`Alt+5`), `Approvals` (`Alt+6`), `Artifacts` (`Alt+7`), `Execution Monitor` (`Alt+8`), `Activity Timeline` (`Alt+9`), `Settings` (`Alt+0`), and `Agent Chat`. Collapse/expand via `Ctrl+B`.
- **Top Command Bar:** Displays the active workspace switcher, active workflow pill, `Search factory...` (`Ctrl+K`), live `Approvals` count pill, live `SSE Stream` status indicator (`connected` / `reconnecting` / `polling`), model provider cascade indicator, and system settings modal.

---

## 2. Creating a Project & Starting `full_sdlc_v1`

1. On **Overview** or **Projects**, click **`+ New Project & SDLC Run`**.
2. Enter the **Project Name**, select an authorized **Workspace Root**, and describe the engineering goals, constraints, target platform, and out-of-scope items.
3. Choose whether to start immediately (`auto_start`) or open the workflow first, then submit.
4. Click **`Start`** (or **`Resume`** when returning from an approval gate) on the **Workflows** view.

---

## 3. Working Through the 12 SDLC Stages & Human Gates

### Planning Stages (`#1`–`#3`)
1. **Requirements Analysis (`#1`):** `Requirements Analyst` produces `requirements_specification`. Inspect the JSON & summary on **Approvals** or **Artifacts** before deciding:
   - **`Approve Gate`:** Locks the approved version and unblocks `Solution Architect`.
   - **`Request Changes`:** Supply actionable feedback so a new revision (`v2`, etc.) can be generated.
   - **`Reject`:** Stops downstream stages safely (`blocked` / `rejected`).
2. **Solution Architecture (`#2`):** `Solution Architect` produces `architecture_specification` grounded in the approved SRS. Approve via **Approvals**.
3. **Engineering Planning (`#3`):** `Engineering Planner` builds a cycle-free DAG `engineering_plan` with task scopes and waves. Approve via **Approvals** to authorize development.

### Development, Review & QA (`#4`–`#9`)
4. **Implementation (`#4`):** `Developer Agent` proposes scoped `CodeChangeSet` operations validated by `PathGuard` and `PatchValidator`, applied via `SnapshotManager`, and executed inside ephemeral Docker containers (`torq-sandbox:latest`). Inspect source files (`Source`), `Unified` / `Side-by-Side` diffs (`Diffs`), and Docker output (`Sandbox Output`) inside **Project Workbench**.
5. **Code Review (`#5`):** `Code Reviewer` inspects files against requirements and architecture rules, producing `CodeReviewReport`.
6. **QA Planning & Sandbox Execution (`#6`):** `QA / Test Engineer` discovers/runs real tests inside Docker (`QATestExecutionReport`).
7. **Conditional Debugging & Remediation (`#7`–`#9`):** Only when actionable code/test defects fail Review or QA, `Debugger Agent` produces a `DebuggingReport` and opens a **Remediation Approval** gate (`#8`). Approving remediation routes fixes through `Developer Agent` -> `Code Reviewer` -> `QA Retest`.

### Documentation & Final Delivery (`#10`–`#12`)
8. **Documentation & Verification (`#10`–`#11`):** `Documentation Agent` generates `DocumentationPackage` validated strictly against actual files/commands in the workspace. Approve the final documentation gate (`#11`) on **Approvals**.
9. **Final Delivery Report (`#12`):** Produces `FinalDeliveryReport` summarizing requirements coverage, review verdict, QA pass status, artifact hashes, and provenance integrity (**Artifacts** -> **Lineage**).

---

## 4. Monitoring Concurrency & Conflict States

Open **Execution Monitor** (`Alt+8`) during multi-task builds:
- Displays configured vs observed capacity (`Concurrency Mode`, `Configured Dev Cap`, `Active Developers`, `Available Slots`, `Active Leases`).
- Lists isolated Git worktrees (`wt-*` under `~/.torq/worktrees/`), active worker heartbeats, and file ownership claims.
- If concurrent tasks target overlapping paths or a user edits a file mid-run, `ConflictDetector` blocks integration (`Conflict Reports`) so no work is silently overwritten.
- Open **Activity Timeline** (`Alt+9`) for live SSE events and **Settings** (`Alt+0`) for Groq-first provider routing controls, `Test Provider`, redacted runtime configuration, and `Run Startup Recovery Check`.

---

## 5. Retrying Failed Stages & Testing Providers

- **UI Failed-Stage Retry:** On **Workflows**, when a stage enters `failed`, click **`Retry Failed Stage`** (toolbar or stage inspector). `WorkflowEngine` increments the stage `retry_count`, resets downstream `blocked` stages back to `pending`, preserves previous failed execution records (`agent_executions`), and resumes from the failed stage.
- **CLI Failed-Stage Retry & Diagnostics:**
  ```powershell
  torq-studio doctor
  torq-studio provider-test --provider groq
  torq-studio workflow retry <workflow_id> <stage_id> --wait
  ```
