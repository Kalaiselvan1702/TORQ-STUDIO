# TORQ CODE — Complete Product Architecture, Capability Gap & Deployment Readiness Audit

> **Context for ChatGPT:** This document is a verified, evidence-based technical architecture, security, capability gap, and deployment readiness audit of the **TORQ CODE** (`torq-code` `v0.1.0`) repository (`E:\Aiver\TORQ`). All file paths, line ranges, symbol names, and test counts below were observed directly from the codebase. Benchmarks use publicly documented capabilities of **Google Antigravity** and **OpenAI Codex / OpenAI Agents SDK**.

**Audit Date:** 2026-12-05  
**Target Repository:** `torq-code` `v0.1.0` (`E:\Aiver\TORQ`)  
**Verified Baseline Tests:** `pytest tests/unit tests/integration -q` → `228 passed in 24.39s` (including live Docker E2E isolation tests in `tests/integration/test_sandbox_e2e.py`). Live-model `tests/qa_validation_suite.py` (Tests A–I) was not executed during this audit.

---

## 1. Executive Summary & Readiness Verdict

TORQ CODE has built an unusually well-structured **early core runtime** for a local-first Python coding agent: it features a typed exception hierarchy (`src/torq_code/errors.py`), a provider-neutral model cascade (`Groq GPT-OSS 120B` → `Groq Qwen 3.8 27B` → `Gemini 3.8 Flash` → `Ollama Qwen2.5-Coder 7B`), atomic run checkpoints, workspace snapshot isolation before host writes, Docker network-isolated (`--network none`) Python test/compile execution, real-time SSE execution status, and a 228-test unit/integration suite (`228 passed in 24.39s` verified in this audit).

However, **TORQ CODE is currently NOT production- or GA-ready** — it sits at **Level 1.5 (Local Engineering Alpha approaching Controlled Beta)** with an overall weighted readiness score of **2.40 / 5.00**.

Several **P0 security, packaging, and architectural gaps** must be resolved before broader team or external release:
1. **ADR-002 Host Execution Bypass:** `src/torq_code/agent/controller.py#L780-L784` executes `pytest` directly on the Windows host via `run_command_safe([sys.executable, "-m", "pytest", ...])` during Agent Mode's post-generation verification loop, bypassing the Docker sandbox boundary.
2. **Sandbox & Secret Boundary Discrepancies:** `src/torq_code/execution/sandbox.py#L133-L144` omits `--read-only` rootfs and `--cap-drop ALL` despite its docstring claims; `src/torq_code/execution/docker_manager.py#L198` falls back to root-user `python:3.11-slim` when `torq-sandbox:latest` is missing; and `CreateFileTool` (`src/torq_code/tools/mutations.py#L74`) / `CreateDirectoryTool` (`src/torq_code/tools/mutations.py#L431`) check `resolve_safe_path` without `validate_workspace_access` secret checks (`is_secret_path`).
3. **Broken Container/Clean Packaging:** `pyproject.toml#L13-L25` omits `docker` (`7.2.0` locally) and `watchdog` (`6.0.0` locally) from runtime dependencies, causing clean wheel installs (including `Dockerfile`) to fail at runtime with `ModuleNotFoundError`.
4. **Control-Plane Fragility & Ephemerality:** `src/torq_code/ui/app.py#L1261` instantiates a fresh `ModelGateway` per `/api/task` request (wiping `CircuitBreaker` failure memory between tasks), stores `sessions_store` solely in memory (wiped on restart or workspace switch), lacks authentication/CORS boundaries, and blocks on non-streaming HTTP task calls.
5. **Product & Verification Depth Gaps:** TORQ lacks a general sandboxed terminal/shell tool, non-Python build/test support, AST/LSP symbol intelligence, interactive inline unified diff rendering in the approval bar, offline-bundled UI assets (CDN dependencies break true offline UI rendering), `AGENTS.md`/`TORQ.md` repo instructions, Skills, and MCP extensibility.

**Final Readiness Verdict:** **NO-GO for Beta/GA Production; CONDITIONAL GO for Controlled Local Developer Alpha** once `P0` host-execution bypass, packaging dependencies, secret-path creation guard, and per-request gateway circuit breaker reset are remediated.

---

## 2. Product Positioning & Target Use Cases

Based on `README.md`, `docs/ADR/ADR-001-runtime-model-cascade.md`, `docs/ADR/ADR-003-zero-cost-cloud-readiness.md`, and `src/torq_code/cli/__init__.py`:

- **Core Value Proposition:** A local-first, zero-additional-cost autonomous coding agent combining free-tier cloud LLMs (`Groq`, `Gemini`) with automatic fallback to zero-egress local inference (`Ollama`) and isolated execution (`Docker` + `.torq/snapshots/`).
- **Primary Delivery Surfaces:**
  - **FastAPI Web Dashboard** (`python -m torq_code ui` or `torq ui`) serving `src/torq_code/ui/index.html` (`4,126` lines).
  - **Typer CLI** (`torq doctor`, `providers`, `config`, `run`, `ask`, `plan`, `chat`, `init`, `ui`).
- **Execution Modes:** `Ask` (read-only explanation), `Plan` (architectural planning), `Agent` (autonomous edit + test + self-repair).
- **Current Realistic Scope:** Small-to-medium local Python and vanilla web (`HTML/CSS/JS`) repositories on Windows/Linux workstations where free-tier cloud quotas or local Ollama 7B inference suffice and users accept non-Git snapshot workflows.

---

## 3. Current System Architecture

### 3.1 Observed Runtime & Data Flow

```mermaid
flowchart TD
    User["User (Web UI / CLI)"] --> API["FastAPI ui/app.py (Unauthenticated, In-Memory sessions_store)"]
    API -->|"POST /api/task (Non-Streaming)"| SnapMgr["WorkspaceSnapshotManager (.torq/snapshots/run_id)"]
    API -->|"Per-Request New Instance"| GW["ModelGateway (CircuitBreaker + Stickiness)"]
    API --> Ctrl["AgentController (Ask / Plan / Agent, 1,457 LOC)"]

    Ctrl -->|"SSE Progress Events"| SSE["RunEventBroadcaster (/api/runs/{id}/events)"]
    Ctrl -->|"Persist Checkpoints"| Ckpt["RunCheckpointManager (.torq/runs/)"]
    Ctrl -->|"Prompt Context"| Mem["WorkingMemory + CommonKnowledgeBase"]

    GW -->|"Order 1 & 2"| Groq["GroqProvider (GPT-OSS 120B / Qwen3.8-27B)"]
    GW -->|"Order 3"| Gemini["GeminiProvider (Gemini 3.8 Flash + thought_signature)"]
    GW -->|"Order 4 / Offline"| Ollama["OllamaProvider (qwen2.5-coder:7b JSON Schema)"]
    Ollama --> OllamaRT["OllamaRuntimeManager (Hidden Windows Process)"]

    Ctrl -->|"Tool Dispatch"| Reg["ToolRegistry (17 Tools)"]
    Reg -->|"6 Read + 9 Mutation Tools"| HostSnap["Snapshot Workspace Copy"]
    Reg -->|"run_pytest / run_python_compile"| Docker["DockerSandboxManager (--network none, memory/cpu/pids)"]

    Ctrl -->|"DEFECT L780: Post-Gen Loop"| HostExec["HOST OS sys.executable -m pytest (ADR-002 BYPASS)"]
    SnapMgr -->|"User Approve (/apply)"| HostWS["Target Host Workspace"]
```

### 3.2 Subsystem & Module Inventory

| Subsystem | Key Modules (Verified) | Primary Responsibility & Notes |
|---|---|---|
| **CLI & Entrypoint** | `src/torq_code/cli/__init__.py` | Typer CLI (`doctor`, `providers`, `config`, `run`, `ask`, `plan`, `chat`, `init`, `ui`). |
| **Config & Errors** | `src/torq_code/config/__init__.py`, `src/torq_code/errors.py` | Pydantic `Settings` (`SecretStr` keys, privacy opt-in defaults `False`), `TorqError` hierarchy. |
| **Model Gateway** | `src/torq_code/gateway/__init__.py`, `model_gateway.py`, `model_registry.py`, `circuit_breaker.py`, `error_classifier.py` | Provider-neutral contracts, 4-model registry, cascade fallback, bounded retries, error classification, circuit breaker. |
| **LLM Providers** | `src/torq_code/providers/groq_provider.py`, `gemini_provider.py`, `ollama_provider.py`, `ollama_runtime.py` | Dual-key Groq SDK client, `google-genai` client with `thought_signature` & grouped responses, local Ollama HTTP client + background Windows `ollama serve` manager. |
| **Agent Orchestrator** | `src/torq_code/agent/controller.py`, `action_protocol.py`, `checklist.py`, `checkpoint.py`, `constraints.py`, `events.py`, `memory.py`, `state.py` | Core `AgentController` (`1,457` lines), Ask/Plan/Agent system prompts, regex constraints, heuristic checklist tracker, JSON run checkpoints, SSE broadcaster. |
| **Workspace & Diffs** | `src/torq_code/workspace/__init__.py`, `snapshot.py`, `watcher.py` | Path canonicalization, secret filtering, full-copy snapshots & unified diff generation, `watchdog` FS watcher (`0.2s` debounce). |
| **Tools** | `src/torq_code/tools/registry.py`, `filesystem.py`, `mutations.py`, `testing.py` | 17 tools: 6 read-only, 9 mutations, 2 Docker Python verification tools. |
| **Execution & Sandbox** | `src/torq_code/execution/process.py`, `docker_manager.py`, `sandbox.py`, `contracts.py` | Windows windowless subprocess helpers (`SW_HIDE`, `CREATE_NO_WINDOW`), Docker daemon health/context recovery, ephemeral container runner. |
| **Web Dashboard & Packaging** | `src/torq_code/ui/app.py`, `src/torq_code/ui/index.html`, `pyproject.toml`, `Dockerfile`, `docker/sandbox.Dockerfile`, `.github/workflows/ci.yml` | FastAPI dashboard (`1,522` LOC) + monolithic HTML/JS frontend (`4,126` LOC), wheel/Docker packaging, GitHub Actions workflow. |

---

## 4. Competitive Benchmark Summary (Publicly Documented Capabilities)

Evaluated strictly against publicly documented architecture and product capabilities (no UI copying intended):

### 4.1 Google Antigravity (`antigravity.google/docs/`)
- **Agent-Centric Workspace & Manager Surface:** Dedicated Manager view orchestrating asynchronous single or multi-agent tasks across workspaces alongside a VS Code-based Editor view.
- **Core Surface Triad:** Autonomous coordination across **Reasoning Core**, **Terminal Execution** (shell commands + real-time stdout/stderr), and an integrated **Browser Actuation** surface (`browser` / Chrome DevTools integration) for visual UI verification and interactive web debugging.
- **First-Class Artifacts & Asynchronous Review:** Structured deliverables (implementation plans, task checklists, visual previews, screenshots, browser recordings) with inline user comment/review workflows rather than raw chat blobs alone.
- **Extensibility via Progressive Skills & MCP:** Modular `SKILL.md` capability discovery on demand and Model Context Protocol (`mcp_config.json`) tool/resource server integration, plus global/workspace customization rules.

### 4.2 OpenAI Codex & OpenAI Agents SDK (`developers.openai.com/`)
- **Reusable Agent Harness Architecture:** Decoupled **Codex CLI** (`codex exec`), **TypeScript/Python Codex SDK**, and **Codex App Server** (JSON-RPC managing auth, conversation threads, streaming item diffs, and human-in-the-loop approvals).
- **Hardened Sandboxed Compute & Terminal Lifecycle:** Isolated sandboxes supporting general command/build/test execution, explicit network/filesystem permission scopes, and automated environment lifecycle management.
- **Repository Instruction Layer (`AGENTS.md`) & MCP:** Hierarchical repository guidance (`AGENTS.md`) loaded directly into agent context alongside native MCP server connectivity.
- **Composable Agents SDK Primitives:** Formal typed **Handoffs** (`input_type`, `on_handoff`), **Input/Output/Tool Guardrails** with tripwires, typed `@tool` schema-validated execution, and structured **Span-Based Tracing** (exportable via OpenTelemetry).

---

## 5. Capability Gap Matrix (30 Core Engineering Capabilities)

| # | Domain | Capability | TORQ Status | Observed TORQ Evidence | Antigravity / Codex Benchmark | Gap Impact | Priority |
|---:|---|---|---:|---|---|---|---|
| 1 | Security | Zero host execution for untrusted/test code | **Broken** | `src/torq_code/agent/controller.py#L780-L784` runs host `pytest`; contradicts `docs/ADR/ADR-002-docker-sandbox-security-boundary.md` | Codex Sandboxes / Antigravity sandboxed execution | High | **P0** |
| 2 | Security | Container hardening (`--read-only`, `--cap-drop`) | **Partial** | `src/torq_code/execution/sandbox.py#L133-L144` omits `--read-only` & `--cap-drop ALL` claimed in docstring; fallback uses root `python:3.11-slim` | Hardened least-privilege worker containers | High | **P0** |
| 3 | Security | Container leak prevention on timeout | **Partial** | `src/torq_code/execution/sandbox.py` terminates host CLI process on timeout without `docker rm -f <name>` | Managed sandbox lifecycle cleanup | Medium | **P0** |
| 4 | Security | Secret protection across ALL mutation tools | **Partial** | `CreateFileTool` (`mutations.py#L74`) & `CreateDirectoryTool` (`mutations.py#L431`) use `resolve_safe_path` instead of `validate_workspace_access` | Strict secret read/write policy boundary | High | **P0** |
| 5 | Packaging | Complete declared runtime dependencies | **Broken** | `pyproject.toml#L13-L25` omits `docker` & `watchdog` imported by `docker_manager.py` & `watcher.py` | Reproducible CLI / wheel / container builds | High | **P0** |
| 6 | Security | Host-side symlink / junction traversal safety | **Fragile** | `resolve_safe_path` (`workspace/__init__.py#L149-L176`) relies on `.resolve()` after segment check; host vs snapshot semantics need hardening | Strict sandbox path virtualization | Medium | **P1** |
| 7 | Auth / API | Dashboard API authentication & CORS policy | **Missing** | `src/torq_code/ui/app.py` exposes `/api/*` & `/api/file` writes with zero auth tokens or CORS/origin checks | App Server token/auth + localhost origin binding | High | **P1** |
| 8 | Gateway | Persistent circuit breaker & failover health | **Fragile** | `src/torq_code/ui/app.py#L1261` creates fresh `ModelGateway` per request, resetting `CircuitBreaker` every task | Persistent daemon-level provider health state | Medium | **P0** |
| 9 | Gateway | Explicit model routing fidelity | **Partial** | `GeminiProvider` (`providers/gemini_provider.py`) ignores `request.model` and uses constructor `self._model_id`; Qwen `is_preview=True` in registry | Deterministic per-request model routing | Low | **P1** |
| 10 | Gateway | True token & tool-call streaming | **Stubbed** | `supports_streaming=True` in `gateway/model_registry.py`; providers & `/api/task` are non-streaming | Codex App Server / Antigravity live token streaming | High | **P1** |
| 11 | Execution | General sandboxed shell / terminal tool | **Missing** | Only `run_pytest` & `run_python_compile` in `src/torq_code/tools/testing.py` | First-class Terminal surface / sandboxed `exec` | Critical | **P1** |
| 12 | Execution | Multi-language build, lint & test verification | **Missing** | Python-only (`pytest`, `py_compile`); no `npm`, `tsc`, `ruff`, `mypy`, `go`, `cargo` sandbox tools | Polyglot compiler/linter/test feedback loop | Critical | **P1** |
| 13 | Verification | Browser / UI runtime verification | **Missing** | Zero Playwright/browser/DOM verification (`QA` only checks substrings in `tests/qa_validation_suite.py`) | Antigravity built-in Browser Actuation | High | **P2** |
| 14 | Code Intel | AST, LSP, or symbol-graph indexing | **Missing** | `src/torq_code/tools/filesystem.py` uses `os.walk` substring matching & `200`-entry tree cap | Semantic symbol lookup, LSP diagnostics | High | **P2** |
| 15 | Tooling | JSON Schema argument & async timeout enforcement | **Fragile** | `ToolRegistry.execute` (`tools/registry.py`) does not validate args against `schema` or wrap execution in `asyncio.wait_for` | Typed `@tool` / Pydantic schema + hard timeouts | Medium | **P1** |
| 16 | Agent Modes | Plan Mode specification alignment & persistence | **Partial** | `docs/modes/PLAN_MODE.md#L35` promises `plans/*.md` creation; `controller.py#L318` blocks `create_file` completely in Plan Mode | Persistent reviewable plan artifacts | Medium | **P1** |
| 17 | Agent Core | Guardrails & constraint generalization | **Fragile** | `agent/constraints.py` & `agent/checklist.py` rely on English regex/heuristics | OpenAI Agents SDK typed guardrails & structured state | Medium | **P1** |
| 18 | Agent Core | Auto-repair code cleanliness | **Fragile** | `src/torq_code/agent/controller.py#L756-L776` applies regex hotfixes directly to test files on the host | Model-directed repair inside sandbox | High | **P0** |
| 19 | Architecture | Modularity & separation of concerns | **Fragile** | `controller.py` is `1,457` LOC; `ui/index.html` is `4,126` LOC; `ui/app.py` is `1,522` LOC | Decoupled App Server / state store / UI bundles | Medium | **P2** |
| 20 | Persistence | Session history durability across restarts | **Broken** | `sessions_store` in `ui/app.py#L403-L411` is RAM-only & cleared on project switch/create (`L618`, `L776`) | Persistent thread DB (SQLite/JSONL store) | High | **P1** |
| 21 | Persistence | Checkpoint model-identity completeness | **Partial** | `RunCheckpoint` (`agent/checkpoint.py`) omits `requested_provider`, `requested_model`, `fallback_*` fields present in `RunState` | Full resumable thread & provenance parity | Low | **P1** |
| 22 | Context | Repository instructions (`AGENTS.md` / `TORQ.md`) | **Missing** | No automatic loading of repo-level instruction files (only manual `CommonKnowledgeBase`) | Codex `AGENTS.md` / Antigravity rules hierarchy | High | **P1** |
| 23 | Context | Token budgeting & history compaction | **Minimal** | Basic message tracking; no AST-aware/token-accurate compaction or summarization for long runs | Context compaction / token budget management | Medium | **P2** |
| 24 | Extensibility | MCP (Model Context Protocol) support | **Missing** | Zero MCP client or server integration | Codex & Antigravity first-class MCP ecosystem | High | **P2** |
| 25 | Extensibility | Modular Skills (`SKILL.md`) system | **Missing** | No progressive capability/skill loader | Antigravity progressive `SKILL.md` architecture | Medium | **P2** |
| 26 | Multi-Agent | Subagent delegation & handoffs | **Missing** | Single-agent loop only | Antigravity Manager subagents / Agents SDK Handoffs | Medium | **P3** |
| 27 | UI / Diffs | Interactive inline unified diff approval | **Partial** | `/api/runs/{run_id}/pending` returns diffs, but `ui/index.html#L2440-L2462` only shows pending count + `NEW`/`MOD` badges | Side-by-side / inline hunk diff & selective apply | High | **P1** |
| 28 | UI / Offline | Airgapped / `--offline` frontend operation | **Broken** | `ui/index.html#L7-L14` loads Tailwind, Marked, Highlight.js, FontAwesome, Google Fonts from public CDNs | Locally bundled static assets | High | **P1** |
| 29 | Snapshot I/O | Scalable snapshot & atomic conflict-safe apply | **Fragile** | `workspace/snapshot.py` deep-copies entire workspace per run; `apply_snapshot` overwrites without conflict detection or rollback | Copy-on-write / incremental delta + pre-apply check | Medium | **P2** |
| 30 | Observability | Structured tracing & OpenTelemetry export | **Partial** | `RunState` events & `structlog` declared, but no distributed trace spans, token/cost telemetry dashboard, or OTel export | OpenAI Agents SDK span tracing / OTel | Low | **P2** |

---

## 6. Agent Execution, Planning & Multi-Agent Assessment

### 6.1 Execution Loop & Mode Enforcement
- **Loop Architecture:** `AgentController` (`src/torq_code/agent/controller.py#L290`) executes `UNDERSTAND → INSPECT → PLAN → ACT → OBSERVE → EVALUATE → ITERATE → REPORT` with adaptive iteration budgets (`controller.py#L155-L181`), bounded repair attempts (`max_repair_attempts`), and live event emission via `RunEventBroadcaster`.
- **ASK Mode Verification:** After prior prompt fixes (`ASK_SYSTEM_PROMPT` grounding + generic placeholder rejection via `_is_generic_ask_summary` at `controller.py#L205-L220`), read-only enforcement is respected at runtime via `validate_tool_permission_for_mode` (`controller.py#L301-L319`).
- **PLAN Mode Drift:** `docs/modes/PLAN_MODE.md#L35` specifies `create_file` as `RESTRICTED` (allowed for `plans/*.md`), whereas `controller.py#L318-L319` unconditionally blocks `create_file` in `ExecutionMode.PLAN`. Plans live only inside chat responses / in-memory `WorkingMemory`.
- **Heuristic Fragility:** `_calculate_adaptive_budget` (`controller.py#L155-L181`), `TaskConstraints` (`src/torq_code/agent/constraints.py`), and `ExecutionPlanTracker` (`src/torq_code/agent/checklist.py`) rely on English keyword matching (e.g., `"calculator.py"`, `"package"`, `"docker compose"`), which is brittle on varied developer phrasing or polyglot codebases.

### 6.2 Multi-Agent / Subagent Readiness Verdict
**Architectural Recommendation:** TORQ CODE should **NOT** introduce Antigravity-style multi-agent swarms or OpenAI Agents SDK handoffs yet.

Why single-agent hardening must come first:
1. Monolithic orchestration (`src/torq_code/agent/controller.py` at `1,457` lines) still blends prompt assembly, JSON fallback parsing, adaptive budgeting, host test hotfixing, and checkpointing in one class.
2. Snapshots deep-copy the workspace per run; parallel subagents operating simultaneously on large repos would multiply disk I/O and conflict risk without merge/lock primitives.
3. Missing general terminal tools, streaming, and persistent session state would compound failures across multiple concurrent agents.

Once `P0`/`P1` foundations are complete, a **bounded read-only Research Subagent** or **isolated Verification Subagent** can be added cleanly atop refactored `AgentController` interfaces.

---

## 7. Tooling, Terminal, Browser & Extensibility Assessment

- **Current Tool Surface (17 Tools):** `src/torq_code/tools/registry.py` registers 6 inspection tools (`list_files`, `get_project_structure`, `read_file`, `search_in_files`, `search_files`, `search_code` [alias]), 9 workspace mutation tools (`create_file`, `write_file`, `apply_patch`, `edit_file`, `rename_file`, `create_directory`, `delete_file`, `delete_directory`, `delete_directory_recursive`), and 2 Docker Python verification tools (`run_pytest`, `run_python_compile`).
- **Missing Enforcement in `ToolRegistry.execute`:** `ToolMetadata.timeout_seconds` is checked *after* awaiting `handler.execute(...)` rather than wrapping execution in `asyncio.wait_for(...)`, and arguments are not validated against each tool's JSON schema before dispatch.
- **No Sandboxed Shell / Terminal Tool:** Without a sandboxed command tool (allowlisted/Dockerized `npm test`, `ruff`, `mypy`, `node`, `pytest`, `pip check`), TORQ cannot autonomously verify JavaScript/TypeScript, Rust, Go, or Python packages beyond basic `pytest`/`py_compile`.
- **No Browser or Visual Runtime Verification:** Web UI generation (`TEST A` in `tests/qa_validation_suite.py#L115-L133`) only checks static file existence and substring presence (`<html`, `localstorage`), not DOM behavior or console errors via headless Chromium/Playwright.
- **Zero Ecosystem Extensibility:** Neither **MCP** servers/tools nor **Skills** (`SKILL.md`) nor **`AGENTS.md`** repository instructions are supported.

---

## 8. Model Gateway, Context & Memory Assessment

### 8.1 Four-Model Cascade & Provider Audit

| Order | Display Name | Model Identifier | Auth Env Var | Capabilities & Verified Findings |
|---:|---|---|---|---|
| 1 | `Groq GPT-OSS 120B` | `openai/gpt-oss-120b` | `GROQ_API_KEY` | Native tool calling via `AsyncGroq`; supports internal 429 cross-model failover to Qwen. Non-streaming. |
| 2 | `Groq Qwen 3.8 27B` *(Preview in registry)* | `qwen/qwen3.8-27b` | `GROQ_QWEN_API_KEY` | `reasoning_format="parsed"`, image URL/data-URI multimodal support; `model_registry.py` still sets `is_preview=True` even though UI preview badge was hidden. |
| 3 | `Gemini 3.8 Flash` | `gemini-3.8-flash` | `GEMINI_API_KEY` | `google-genai` async SDK; handles `thought_signature` & grouped `function_response`; **bug:** ignores `request.model` and uses `self._model_id`. Non-streaming. |
| 4 | `Ollama Qwen2.5-Coder 7B` | `qwen2.5-coder:7b` | Local HTTP (`localhost:11434`) | Zero-egress offline fallback via `httpx.AsyncClient` and hidden background `OllamaRuntimeManager`; relies on schema-constrained `format="json"` rather than native Ollama tool calling. |

### 8.2 Critical Runtime State Bugs Found
1. **Per-Request Gateway Instantiation (`src/torq_code/ui/app.py#L1261`):** A new `ModelGateway(task_settings)` is constructed on every `/api/task` HTTP call. Therefore `CircuitBreaker` (`failure_threshold=3`, `reset_timeout_seconds=60.0` in `circuit_breaker.py`) forgets open circuits and rate-limit backoffs between user turns, causing repeated dead-provider retries.
2. **Volatile Conversation History:** `sessions_store` (`src/torq_code/ui/app.py#L403-L411`) lives purely in Python RAM and explicitly executes `sessions_store.clear()` on project creation/workspace switch (`L618`, `L776`).
3. **Checkpoint Provenance Gap:** `RunCheckpoint` in `src/torq_code/agent/checkpoint.py` omits `requested_provider`, `requested_model`, and fallback fields tracked in `RunState`.
4. **Blocking Inference & `supports_streaming=True` Drift:** All four providers implement single-shot completion despite `ModelSpec.supports_streaming=True`.

---

## 9. Security, Privacy & Sandbox Audit

### 9.1 Verified Security Strengths
- **Opt-In Cloud Privacy Defaults:** `Settings` (`src/torq_code/config/__init__.py`) defaults `allow_cloud_inference=False` and `allow_cloud_code_context=False`, enforces `SecretStr` wrapping for API credentials, and exposes non-destructive metadata health checks.
- **Network-Disabled Docker E2E Verification:** `tests/integration/test_sandbox_e2e.py` verifies live `--network none` socket blocking, timeout capture, and host immutability inside `torq-sandbox:latest`.
- **Snapshot Quarantine:** Agent Mode executes file mutations inside `.torq/snapshots/<run_id>` rather than directly mutating host workspace files during inference loops.

### 9.2 Critical & High Security Findings

- **CRITICAL-01 — Host-OS Test Execution Bypass (`src/torq_code/agent/controller.py#L755-L786`):**  
  During Agent Mode post-generation verification, `controller.py#L780` invokes `run_command_safe([sys.executable, "-m", "pytest", str(tf)], cwd=exec_workspace_root, timeout=10.0)` directly on the host Windows OS and mutates test files via regex (`L756-L776`). This breaks `docs/ADR/ADR-002-docker-sandbox-security-boundary.md` and exposes the host machine to untrusted LLM-generated Python imports and top-level test code outside Docker isolation.

- **HIGH-01 — Incomplete Container Hardening & Insecure Fallback:**
  - `src/torq_code/execution/sandbox.py#L133-L144` documents `--read-only` rootfs and `--cap-drop ALL`, **neither of which is passed** in `docker_cmd`.
  - `src/torq_code/execution/docker_manager.py#L198` falls back to `python:3.11-slim` (running as UID 0 `root`, without `pytest`) if `torq-sandbox:latest` is absent.
  - Timed-out containers are not forcibly killed via `docker rm -f <container_name>` when `asyncio` kills the host CLI subprocess.

- **HIGH-02 — Secret Write Guard Bypass in File/Dir Creation Tools:**
  - `CreateFileTool` (`src/torq_code/tools/mutations.py#L74`) and `CreateDirectoryTool` (`src/torq_code/tools/mutations.py#L431`) call `resolve_safe_path(...)` instead of `validate_workspace_access(...)`, skipping `is_secret_path()` enforcement on newly created paths (e.g., creating `.env` or `.ssh/` files).

- **HIGH-03 — Unauthenticated Web API & Approval Bypass:**
  - `src/torq_code/ui/app.py` binds no bearer token/session cookie, configures no `CORSMiddleware` allowlist, exposes arbitrary path switching & file write endpoints (`/api/workspace*`, `/api/file*`), and passes `approval_callback=lambda op, details: True` (`L1269`) for snapshot tool calls.

- **MEDIUM-01 — Host Path / Symlink Edge Risks:**
  - `resolve_safe_path` (`src/torq_code/workspace/__init__.py#L149-L176`) relies on `.resolve()` after segment counting; symlinks/junctions inside snapshots (`shutil.copytree` behavior) and TOCTOU races between check and I/O need `symlinks=False` / explicit `is_symlink()` denial.

---

## 10. UI, Diffing, Artifacts & Developer Experience Audit

- **Strengths Observed in `src/torq_code/ui/index.html` & Live Screenshots:**
  - Clean dark workspace layout with project switcher, live workspace watcher SSE updates (`/api/workspace/stream`), high-DPI `TorqProcessingAnimation` canvas with live SSE execution phase messages, ordered 4-model cascade popover, and Working Memory + Common Knowledge slide-over drawer.
- **UX & Architecture Gaps:**
  - **Missing Diff Preview in Approval Flow:** Although `WorkspaceSnapshotManager.get_pending_changes()` computes unified diffs and `/api/runs/{run_id}/pending` returns them, `src/torq_code/ui/index.html#L2440-L2462` only shows `"Isolated Sandbox Changes (N pending files)"`, `Approve & Apply` / `Discard` buttons, and `NEW`/`MOD` sidebar badges. Users cannot inspect line-by-line hunks inline before approving or selectively accept/reject individual files.
  - **Broken Offline UI Guarantee:** `src/torq_code/ui/index.html#L7-L14` loads Tailwind CSS, Marked, Highlight.js, FontAwesome, and Google Fonts from external CDNs, degrading styling and Markdown rendering on truly offline environments.
  - **Frontend Monolith:** `4,126` lines of inline HTML/CSS/JS with global state make automated UI regression testing difficult and block component reuse (diff viewer, terminal output drawer, structured artifact viewer).

---

## 11. Reliability, Packaging, CI/CD & Production Operations Audit

- **Packaging Defect (`pyproject.toml` vs Code):** `pip check` passed in the current host virtualenv (`docker==7.2.0`, `watchdog==6.0.0`, `torq-code==0.1.0`), **but** `pyproject.toml#L13-L25` does not declare `docker` or `watchdog` in `[project.dependencies]`. Building `Dockerfile` produces a runtime wheel missing both packages.
- **Onboarding Config Missing:** `.env.example` does not exist in the repository (`Test-Path` returned `False`), forcing manual key discovery from docs/code.
- **Snapshot Scalability & Apply Safety:** `WorkspaceSnapshotManager` (`src/torq_code/workspace/snapshot.py`) copies the whole workspace into `.torq/snapshots/<run_id>` per task, and `apply_snapshot` writes directly (`shutil.copy2` / `unlink`) without three-way conflict detection if host files changed mid-run or atomic rollback backups.
- **Verified Test Coverage:**
  - `pytest tests/unit tests/integration -q` → **`228 passed in 24.39s`** (including 6 live Docker E2E isolation tests in `tests/integration/test_sandbox_e2e.py` with 0 skipped in this environment).
  - Live-model `tests/qa_validation_suite.py` (Tests A–I) was **NOT executed** during this audit (`TORQ_ENABLE_LIVE_GROQ_QWEN_TESTS=false` / audit quota safeguard) — end-to-end multi-provider live success rates remain unmeasured by this audit run.
- **CI Workflow (`.github/workflows/ci.yml`):** Runs Python `3.11`–`3.13` unit/integration tests and builds Dockerfiles, but does not run `ruff`, `mypy`, frontend E2E tests, or pip wheel smoke checks (`torq doctor` inside built wheel).

---

## 12. Prioritized Improvement Roadmap (`P0`–`P3`)

| Priority | ID | Initiative | Exact File Targets | Acceptance Criteria | Effort |
|---|---|---|---|---|---|
| **P0** | **P0-1** | Remove host `pytest` execution & regex test edits; route verification loop strictly through `DockerSandboxManager` | `src/torq_code/agent/controller.py#L755-L786` | Zero `run_command_safe` / `sys.executable` test calls on host; unit test asserts all verification invokes sandbox manager. | **S** |
| **P0** | **P0-2** | Fix `pyproject.toml` missing runtime dependencies (`docker`, `watchdog`) & add `.env.example` | `pyproject.toml`, `.env.example` (new) | Fresh venv `pip install .` + `docker build .` executes `torq doctor` cleanly with 0 `ModuleNotFoundError`. | **S** |
| **P0** | **P0-3** | Enforce `--read-only`, `--cap-drop ALL`, writable `/tmp` tmpfs, named container `docker rm -f` cleanup on timeout, & remove root fallback | `src/torq_code/execution/sandbox.py#L133-L144`, `src/torq_code/execution/docker_manager.py#L198` | `docker run` includes `--read-only --cap-drop ALL --tmpfs /tmp`; no orphaned containers after timeout; non-root `torq-sandbox` enforced unless unsafe dev override explicitly enabled. | **M** |
| **P0** | **P0-4** | Enforce `validate_workspace_access` (`is_secret_path` + symlink rejection) in `CreateFileTool` & `CreateDirectoryTool` | `src/torq_code/tools/mutations.py#L74`, `L431`, `src/torq_code/workspace/__init__.py` | Attempting `create_file(".env")` or symlink escape raises `SecretAccessError` / `PathTraversalError`. | **S** |
| **P0** | **P0-5** | Persist singleton `ModelGateway` (per app lifespan) so `CircuitBreaker` state survives across tasks | `src/torq_code/ui/app.py#L1261`, `src/torq_code/gateway/model_gateway.py` | Provider circuit trips persist across consecutive `/api/task` runs while respecting per-task settings overrides. | **S** |
| **P1** | **P1-1** | Add inline unified diff viewer & per-file selective Approve/Discard UI using existing `/api/runs/{id}/pending` payload | `src/torq_code/ui/index.html#L2440-L2462`, `src/torq_code/workspace/snapshot.py` | User inspects colorized +/- hunks per file before applying snapshot; atomic backup/conflict check on apply. | **M** |
| **P1** | **P1-2** | Persist `sessions_store` & full `RunCheckpoint` provenance (`requested_provider`, `requested_model`, fallback fields) to disk (SQLite/JSONL) | `src/torq_code/ui/app.py#L403-L411`, `src/torq_code/agent/checkpoint.py` | Chat history & paused runs survive FastAPI restart & project switches. | **M** |
| **P1** | **P1-3** | Implement true token/tool streaming & align `GeminiProvider` `request.model` + Plan Mode `plans/*.md` artifact persistence | `src/torq_code/providers/gemini_provider.py`, `groq_provider.py`, `agent/controller.py#L318` | Real-time token deltas emitted over SSE; Plan Mode writes scoped `plans/*.md` artifacts matching `PLAN_MODE.md`. | **L** |
| **P1** | **P1-4** | Add sandboxed general command/terminal tool (`run_sandbox_command`), `ToolRegistry` schema + `asyncio.wait_for` timeout enforcement, & `AGENTS.md`/`TORQ.md` repo rules loader | `src/torq_code/tools/testing.py`, `registry.py`, `agent/controller.py` | Sandboxed `ruff`/`mypy`/`npm test`/build commands execute inside Docker `--network none`; repo `AGENTS.md`/`TORQ.md` auto-injected. | **L** |
| **P1** | **P1-5** | Add local session/API token auth, strict localhost CORS/origin middleware, & self-hosted offline UI assets (bundle CSS/Markdown/HLJS locally) | `src/torq_code/ui/app.py`, `src/torq_code/ui/index.html#L7-L14` | Dashboard rejects cross-origin forged requests and renders 100% cleanly with zero internet access. | **M** |
| **P2** | **P2-1** | Split monolithic `controller.py` (`1,457` LOC), `ui/app.py` (`1,522` LOC), and `ui/index.html` (`4,126` LOC) into modular services/components + CI lint/type gates (`ruff`, `mypy`) | `src/torq_code/agent/`, `src/torq_code/ui/`, `.github/workflows/ci.yml` | Modular routers/components; CI enforces `ruff`, `mypy`, wheel smoke test, and unit/integration suite. | **L** |
| **P2** | **P2-2** | Add MCP client integration, progressive `SKILL.md` discovery, AST/LSP symbol search, and optional Playwright browser verification | New `mcp/`, `skills/`, `index/` modules | Agent discovers project symbols accurately, consumes MCP servers, and verifies generated web UIs visually. | **XL** |
| **P2** | **P2-3** | Incremental/CoW snapshot storage + OTel span tracing across gateway/tool calls | `src/torq_code/workspace/snapshot.py`, `src/torq_code/agent/events.py` | Large-repo runs avoid full-tree recursive copies; per-run latency/token spans exportable cleanly. | **L** |
| **P3** | **P3-1** | Bounded multi-agent delegation (read-only research subagent / parallel verifier) & optional Git worktree/branch integration | Agent runtime & workspace layer | Parallel subagents operate on isolated workspaces with typed handoffs after single-agent stability GA. | **XL** |

---

## 13. Recommended Target Architecture

```mermaid
flowchart TB
    Client["Web Dashboard (Bundled Offline Assets) / CLI"] -->|"Bearer Token + Localhost Origin Check"| AppServer["Persistent FastAPI Control Plane + SSE Token/Event Stream"]

    AppServer --> Store["SQLite / JSONL Persistence (Sessions, Checkpoints, Provenance, Traces)"]
    AppServer --> GW["App-Scoped Singleton ModelGateway (Persistent CircuitBreaker + Streaming + OTel)"]

    GW --> Providers["Groq (GPT-OSS / Qwen) · Gemini · Local Ollama"]

    AppServer --> Runtime["Modular Agent Harness (Context: AGENTS.md + WorkingMemory + AST/LSP Index)"]
    Runtime --> Guard["Typed Guardrails & Schema/Timeout Enforced ToolRegistry"]
    Guard --> Builtin["Read / Patch / Plan Artifacts / MCP Tools / Progressive Skills"]
    Guard --> WorkerPlane["Hardened Docker Worker Plane (--network none, --read-only, --cap-drop ALL, rm -f Timeout)"]

    WorkerPlane --> Polyglot["Pytest / Ruff / Mypy / Node / General Shell + Ephemeral CoW Diff"]
    WorkerPlane -->|"Unified Hunk Diffs + Conflict Check"| Approval["Interactive Diff Review Gate -> Atomic Host Apply"]
```

---

## 14. Deployment Readiness Scorecard & Release Criteria

### 14.1 Weighted Deployment Readiness Scorecard (`0.00` – `5.00`)

| Dimension | Weight | Score (0–5) | Weighted | Evidence Summary |
|---|---:|---:|---:|---|
| Architecture & Modularity | 15% | 2.5 | 0.375 | Strong gateway/error contracts, undermined by monolithic `controller.py`/`index.html` and per-request `ModelGateway`. |
| Agent Core & Planning | 15% | 2.5 | 0.375 | Working Ask/Plan/Agent modes & checkpoints, weakened by regex constraints, Plan `create_file` drift, & non-streaming loop. |
| Model Cascade & Inference | 15% | 3.5 | 0.525 | Strong 4-model registry, Groq dual-key, Gemini `thought_signature`, hidden Ollama lifecycle; needs persistent breakers & streaming. |
| Security & Sandbox Isolation | 20% | 1.5 | 0.300 | Host `pytest` bypass in `controller.py` L780, missing `--read-only`/`--cap-drop ALL`, `CreateFileTool` secret skip, unauthenticated API. |
| Tooling & Verification Depth | 10% | 2.0 | 0.200 | Solid snapshot & Python `pytest`/`py_compile`, but lacks shell/terminal, polyglot build/lint, AST/LSP, MCP, Skills, & browser checks. |
| UI / UX & Diff Workflow | 10% | 2.5 | 0.250 | Crisp dark dashboard, live SSE status & Working Memory drawer; lacks inline diff viewer, bundled offline assets, & persistent sessions. |
| Persistence & Reliability | 10% | 2.5 | 0.250 | Atomic `RunCheckpointManager` & 228 passing unit/integration tests; offset by volatile RAM `sessions_store` & non-atomic `apply_snapshot`. |
| Packaging, CI/CD & Ops | 5% | 2.5 | 0.125 | Clean `Dockerfile`, `sandbox.Dockerfile`, & CI workflow, broken by missing `docker`/`watchdog` in `pyproject.toml` & absent `.env.example`. |
| **Total Weighted Readiness Score** | **100%** | — | **2.40 / 5.00** | **Level 1.5 — Local Engineering Alpha** |

### 14.2 Staged Progression Standard & Release Gates

1. **Level 1 — Local Prototype *(Surpassed)***: Works manually on author's machine.
2. **Level 2 — Controlled Developer Alpha *(Target Next Gate)***: Requires completing all **`P0` items (`P0-1` through `P0-5`)** — zero host execution bypass, hardened `--read-only`/`--cap-drop ALL` Docker execution, complete `pyproject.toml` deps + clean wheel/container boot, secret-safe creation tools, and persistent `ModelGateway` circuit breakers.
3. **Level 3 — External Early-Access Beta**: Requires completing **`P1` (`P1-1` through `P1-5`)** — inline hunk diff review, persistent SQLite/JSONL sessions, real streaming + `AGENTS.md`, sandboxed polyglot terminal/build tools, API token auth, and 100% offline-bundled UI assets.
4. **Level 4 — Production / Team GA**: Requires completing **`P2` (`P2-1` through `P2-3`)** — modularized codebase, `ruff`/`mypy`/browser CI gates, MCP & progressive Skills, AST/LSP code intelligence, CoW/incremental snapshots, OTel tracing, and full live-provider evaluation pass (`qa_validation_suite.py` Tests A–I).
