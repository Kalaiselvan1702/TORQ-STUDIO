# TORQ STUDIO — Technical Demonstration Script (10–15 Minutes)

This script guides a reproducible 10–15 minute live demonstration of TORQ STUDIO without requiring paid cloud API keys or risking modification of host project files.

> **Transparency Note:** Zero-cost live demonstrations may replay deterministic mocked `ModelGateway` JSON payloads alongside real SQLite persistence, real Git worktrees, real `PathGuard` / `ChangeManager` workspace writes, and live Docker sandbox test runs. Always distinguish mocked model inference from real filesystem/Docker/orchestration execution during evaluation.

---

## Pre-Demo Preparation (1 Minute)

1. Ensure **Docker Desktop** is running (`docker info` succeeds and `torq-sandbox:latest` is built).
2. Run system readiness checks in terminal:
   ```powershell
   torq-studio --version
   torq-studio doctor
   ```
3. Launch TORQ STUDIO against a disposable demo directory:
   ```powershell
   torq-studio ui --workspace path\to\demo_repo --db path\to\demo_studio.db --port 8766 --no-open
   ```
4. Open `http://127.0.0.1:8766` in a desktop browser (`1440x900`).

---

## Live Demonstration Walkthrough

### Part 1 — Architecture & Specialist Workforce (2 Minutes)
1. Start on **Overview** (`Alt+1`): highlight persisted KPI counts, **Docker Ready** status badge, configured concurrency ceiling (`2 devs max`), and `SSE Stream · connected`.
2. Navigate to **Agents** (`Alt+5`): show all **8 specialist agents** (`Requirements Analyst` through `Documentation Agent`), click **`Inspect`** on one specialist to display its versioned schemas, clamped execution budget, and strict **read-only tool permissions**.

### Part 2 — Governed Planning & Approvals (`#1`–`#3`) (3 Minutes)
3. Navigate to **Workflows** (`Alt+4`): display the **12-stage `full_sdlc_v1` SVG DAG** showing `requirements_analysis` paused at `waiting_for_approval`.
4. Navigate to **Approvals** (`Alt+6`): inspect the pending `requirements_specification` JSON artifact, point out its immutable SHA-256 hash and version pin, and click **`Approve Gate`** -> note immediate badge decrement, `approval.approved` SSE event, and workflow advancement without page reload.

### Part 3 — Safe Workspace Implementation & Live Docker Diffs (3 Minutes)
5. Open **Project Workbench** (`Alt+3`):
   - Click a source file (e.g., `src/calc.py`) in the left **EXPLORER** to show read-only source inspection (`PathGuard`).
   - Switch to **`Diffs`** (`Unified` and `Side-by-Side`) backed by persisted `CodeChangeSet` artifacts (`SHA`, `CREATE`/`UPDATE`, reason).
   - Point to bottom **`Sandbox Output` / `Test Results` / `Changes`** tabs capturing bounded output from ephemeral `--network none` Docker runs.

### Part 4 — Quality, Debugging & Artifact Lineage (2 Minutes)
6. Open **Artifacts** (`Alt+7`): click an artifact to view **Content** and the **Artifact Lineage Graph** SVG confirming `Lineage Integrity: VALID` across brief -> SRS -> architecture -> plan -> changeset -> review -> QA -> docs -> final delivery.
7. *(Command-line supplement or pre-seeded failure workflow)* Show how a deliberately failing test runs in Docker QA, routes to `Debugger Agent`, opens a Remediation Approval gate, fixes cleanly, and passes QA Retest (verified in `test_workbench_full_sdlc_interactions.py` & `test_full_sdlc_e2e_lifecycle.py`).

### Part 5 — Controlled Parallelism & CLI Hygiene (2 Minutes)
8. Open **Execution Monitor** (`Alt+8`) and **Activity Timeline** (`Alt+9`) to explain worktree isolation (`~/.torq/worktrees/`), leases/heartbeats, same-file conflict blocking, and live SSE audit events.
9. Switch briefly to **Agent Chat** to verify the preserved Ask / Plan / Agent chat workspace, then return cleanly to **Overview**.

## Post-Demo Cleanup
Remove the temporary demo workspace/database folder once finished so your working repository stays clean.
