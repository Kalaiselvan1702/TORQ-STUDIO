# TORQ STUDIO — Project Overview

**Project Title:** TORQ STUDIO — Local-First Agentic Software Factory  
**Programme:** AIVER Mentorship Programme — Project 2  
**Package / Version:** `torq-studio` `v0.1.0`  

---

## 1. Problem Statement

Single-agent coding assistants operate inside unstructured prompt-response chat loops. When applied to multi-step software engineering tasks, chat-only workflows exhibit five recurring failure modes:

1. **Context drift and ambiguity propagation:** Implementation begins before requirements, architecture, or task dependencies are agreed upon.
2. **Unsafe host execution:** Agents given raw shell or filesystem write tools can corrupt host files, leak credentials (`.env`), or execute unverified shell commands.
3. **Lack of governance:** Human engineers lack structured approval checkpoints between design, coding, remediation, and final delivery.
4. **Concurrency hazards:** Running multiple coding agents concurrently against one shared directory causes overwritten edits, broken tests, and partial state corruption.
5. **Non-auditable outputs:** Final deliverables lack cryptographic artifact provenance, review findings, or reproducible execution telemetry.

---

## 2. Proposed Solution

**TORQ STUDIO** re-architects the single-agent coding assistant foundation (`src/torq_code/`) into a deterministic, human-governed **Agentic Software Factory** (`src/torq_studio/`). Instead of passing freeform chat text between personas, eight specialized AI agents execute under strict read-only permissions, produce schema-validated versioned artifacts persisted in SQLite (`~/.torq/studio.db`), pause at explicit human approval gates, and delegate all workspace mutations and command validation to policy-enforced execution managers and disposable, network-disabled Docker sandboxes.

---

## 3. Core Objectives

1. Enforce strict schema contracts, budgets, and least-privilege permission profiles across every AI agent via a unified `AgentRuntime`.
2. Model the Software Development Lifecycle (`full_sdlc_v1`) as a deterministic 12-stage orchestrated workflow with durable state transitions and human gates.
3. Confine file mutations strictly within authorized project workspaces using `PathGuard`, `PatchValidator`, `ChangeManager`, and snapshot rollback.
4. Confine untrusted validation commands (`pytest`, `py_compile`, `ruff`, `mypy`, etc.) to hardened ephemeral Docker containers (`torq-sandbox:latest`, `--network none`, non-root `1000:1000`).
5. Support controlled multi-agent parallel development using per-task Git worktrees, SQLite execution leases, heartbeats, file ownership claims, and conservative merge conflict blocking.
6. Expose the complete factory lifecycle through both a rich CLI (`torq-studio`) and an offline-capable **Factory Workbench** browser IDE with real-time SSE telemetry.

---

## 4. Key Differentiators

| Capability | Typical Chat Coding Tool | TORQ STUDIO Agentic Software Factory |
|---|---|---|
| Specialist Structure | Single prompt or ad-hoc personas | 8 typed `BaseAgent` specialists with Pydantic input/output validation |
| Agent Tool Access | Broad host write/shell permissions | **All 8 agents strictly read-only**; writes & commands gated by runtime policy |
| Orchestration | Ad-hoc loop | Deterministic 12-stage `WorkflowStateMachine` with 4 human governance gates |
| Artifact Tracking | Ephemeral chat messages | SHA-256 content-hashed immutable artifacts + directed provenance graph |
| Execution Isolation | Direct host shell | Disposable Docker (`--network none`, `--read-only`, `--cap-drop ALL`) |
| Parallel Coding | Unsafe shared folder edits | Per-task Git worktrees (`~/.torq/worktrees/`), fencing leases, conflict blocking |
| Frontend Dependencies | External CDNs / cloud UI | 100% locally bundled assets + localhost/token-protected FastAPI server |

---

## 5. Target Users

- **Software Engineers & Tech Leads** seeking auditable, gate-governed AI assistance from specification through tested delivery.
- **Educators & Mentors** reviewing reproducible, security-bounded agentic workflows and architecture patterns.
- **Privacy-Sensitive Developers** requiring default-off cloud consent (`ALLOW_CLOUD_INFERENCE=false`) and optional local Ollama execution.

---

## 6. High-Level Summary of Current Limitations

- Live end-to-end tests exercise deterministic mocked `ModelGateway` outputs alongside real SQLite persistence, real Git worktrees, and live Docker sandboxes; live cloud provider quality remains dependent on external keys/quotas.
- Windows Docker Desktop bind mounts emulate container POSIX permissions over NTFS snapshot copies.
- Parallel worktree execution requires a clean Git repository with an existing `HEAD` commit; non-Git or dirty trees fall back to sequential execution.
- See [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md) for the complete capability classification.
