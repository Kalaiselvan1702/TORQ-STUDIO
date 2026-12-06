# TORQ STUDIO — Inherited Architecture Inventory

**Phase:** Phase 0 — Foundation Audit and Safe Cleanup  
**Inherited Codebase:** `src/torq_code/` (TORQ CODE `v0.2.0` snapshot, `84fb7a4`)

---

## 1. Subpackage Inventory (`src/torq_code/`)

| Subpackage | Module | Size (Bytes) | Primary Responsibility & Key Symbols | Reuse Verdict |
|---|---|---:|---|---|
| **Root** | `__init__.py`, `__main__.py`, `main.py`, `errors.py` | ~6.8 KB | App metadata (`0.1.0`), `TorqError` hierarchy (`ProviderError`, `ToolError`, `WorkspaceError`, `PolicyError`, `SandboxNotAvailableError`). | **RETAIN** (`torq_studio.errors` will extend `TorqError`) |
| **`agent/`** | `controller.py` | 92,947 | `AgentController` single-agent 9-stage loop, adaptive budget, mode tool gating (`ASK`/`PLAN`/`AGENT`), observation synthesis. | **REUSE / WRAP** (keep for legacy modes; build `torq_studio.runtime` cleanly above gateway/tools) |
| **`agent/`** | `action_protocol.py` | 7,391 | `ActionType`, `ToolCallAction`, `FinalResponseAction`, `ClarificationAction`, `ApprovalRequestAction`, `parse_action_from_response`. | **RETAIN / REUSE** |
| **`agent/`** | `constraints.py` | 17,406 | `TaskConstraints`, path/creation/deletion/attachment guards (`validate_tool_call`). | **RETAIN / REUSE** (map `WorkItem` ownership into `TaskConstraints`) |
| **`agent/`** | `memory.py` | 9,398 | `ExecutionMode`, `PlanStep`, `MutationEntry`, `VerificationEntry`, `CommonKnowledgeBase`, `WorkingMemory`. | **RETAIN / REUSE** |
| **`agent/`** | `checkpoint.py` | 9,730 | `RunCheckpoint`, `RunCheckpointManager`, `is_resume_intent` (atomic `.torq/checkpoints/` JSON persistence). | **RETAIN** (Studio adds SQLite workflow checkpoints) |
| **`agent/`** | `state.py` | 7,566 | `RunPhase`, `EventType`, `LedgerEvent`, `FileChangeRecord`, `RunState`. | **RETAIN / EXTEND** |
| **`agent/`** | `events.py` | 6,845 | `RunEvent`, `RunEventBroadcaster` (thread/async SSE queues, 200-event replay buffer). | **RETAIN / EXTEND** (add factory workflow/stage/approval events) |
| **`agent/`** | `checklist.py` | 13,469 | `ChecklistTask`, `ExecutionPlanTracker`, `TaskStatus`. | **RETAIN** |
| **`gateway/`** | `model_gateway.py` | 20,934 | `ModelGateway` cascade routing, `_run_sticky` per-`run_id` stickiness, cloud/code-context consent checks, `sync_settings()`. | **RETAIN / REUSE** |
| **`gateway/`** | `model_registry.py` | 10,138 | `ModelSpec`, `CANONICAL_MODELS` (4 models: Groq GPT-OSS 120B, Groq Qwen3.8 27B, Gemini 3.8 Flash, Ollama Qwen2.5-Coder 7B). | **RETAIN / REUSE** |
| **`gateway/`** | `circuit_breaker.py`, `error_classifier.py`, `contracts.py` | ~10.4 KB | `CircuitBreaker` (`RLock` + single-probe `HALF_OPEN`), `ErrorClassifier`, `InferenceRequest`/`InferenceResponse`. | **RETAIN / REUSE** |
| **`providers/`** | `base.py`, `gemini_provider.py`, `groq_provider.py`, `ollama_provider.py`, `ollama_runtime.py` | ~75.6 KB | Provider adapters, zero-token `probe_status`, hidden Win32 `OllamaRuntimeManager`. | **RETAIN** |
| **`tools/`** | `__init__.py`, `registry.py`, `filesystem.py`, `mutations.py`, `testing.py` | ~63.8 KB | `ToolRegistry`, `PermissionCategory` (`READ_ONLY`, `CONTROLLED_WRITE`, `DANGEROUS`, `VALIDATION`), 17 schema-validated tools. | **RETAIN / WRAP** with per-agent `ToolPermissionProfile` |
| **`execution/`** | `sandbox.py`, `docker_manager.py`, `process.py`, `contracts.py`, `sandbox.Dockerfile` | ~38.0 KB | `DockerSandboxManager` (`--network none`, `--read-only`, `--cap-drop ALL`, UID 1000), `DockerHealthManager`, Win32 process helpers. | **RETAIN / REUSE** |
| **`workspace/`** | `__init__.py`, `snapshot.py`, `watcher.py` | ~42.3 KB | Path traversal/NTFS junction/secret confinement, `WorkspaceSnapshotManager` (Manifest v2 `.torq/snapshots/`), `WorkspaceWatcher`. | **RETAIN / EXTEND** (task-scoped snapshots & Phase 8 worktrees) |
| **`ui/`** | `app.py`, `session_store.py`, `index.html`, `static/vendor/*` | ~336 KB code + vendor | FastAPI + SSE server, `X-TORQ-Token` & localhost origin guard, `SQLiteSessionStore` (`WAL`, `scrub_secrets`), offline Tailwind/Marked/DOMPurify/Highlight.js/FA dashboard. | **ADAPT INCREMENTALLY** (Phase 1 branding, Phase 7/9 Factory router & Workbench panels) |
| **`config/`** | `__init__.py`, `settings.py`, `.env.example` | ~8.2 KB | Typed Pydantic v2 `Settings` (`ALLOW_CLOUD_INFERENCE=false`, `ALLOW_CLOUD_CODE_CONTEXT=false` by default). | **RETAIN / EXTEND** |
| **`cli/`** | `__init__.py`, `app.py`, `__main__.py` | ~25.4 KB | Typer CLI (`doctor`, `providers`, `config`, `run`, `ask`, `plan`, `chat`, `init`, `ui`). | **ADAPT** (add `torq-studio` / factory subcommands in Phase 1/7) |

---

## 2. Test Suite Inventory (`tests/`)

- **Unit Suites (`tests/unit/`):** 31 test modules covering action protocol, ask synthesis, backend stabilization, circuit breaker, contracts, controller, deletion engine, Docker manager, errors, four-model integration, live discoveries, memory, milestones 5–8 hardening, model gateway, modes & controller, mutations, Ollama runtime, `P0` AUD-01–09 regressions, `P0` security remediation, `P1` AUD-10–18 regressions, cloud/Ollama UI, workspace/settings repair, resumable agent, sandbox, settings, processing animation, state, task-scoped memory, UI, workspace, and workspace watcher.
- **Integration Suite (`tests/integration/`):** `test_sandbox_e2e.py` (7 live Docker container E2E tests).
- **Standalone QA Harness:** `tests/qa_validation_suite.py` (live end-to-end scenarios A–I).
- **Deterministic Fixtures:** `SampleTest1/`, `SampleTest2/`, `tests/fixtures/web_example/`.
