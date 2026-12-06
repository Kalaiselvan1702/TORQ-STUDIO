# TORQ CODE — Antigravity Initialization Master Prompt v4

**Purpose:** Initialize and develop TORQ CODE with a deliberate model handoff from Claude Opus Thinking (initial architecture and implementation setup) to Gemini 3.8 Flash Medium (main development).

**Products:** TORQ CODE (Project 1) and TORQ STUDIO (Project 2, future extension)

**Development principle:** Local-first implementation → iterative self-healing and hardening → automated testing → user-performed manual acceptance → Docker sandboxing and application containerization → post-Docker testing → cloud readiness → separately approved deployment and production hardening.

---

# IMPORTANT: MODEL AND SESSION INSTRUCTIONS

This prompt is intended to be run in **Google Antigravity** with the strongest available Claude Thinking model selected for the initialization pass.

## Preferred initialization model

1. Select **Claude Opus 4.6 (Thinking)** if it is still selectable in your Antigravity model picker.
2. If it is no longer available, select **Claude Opus 5.5 (Thinking)** if your current Antigravity plan exposes it.
3. If neither is available, select **Gemini 3.8 Flash** and set thinking/effort to **High** for the initial architecture and repository audit.

Do not assume a model is available merely because it appears in this prompt. Check the model selector and the account's current usage/availability.

## Planned model handoff

The user expects the Claude model quota to be exhausted before all development is finished. This is intentional. Do not attempt to complete the whole application in one Claude session.

Use the initial Claude session for the highest-leverage work:

- Read and reconcile the project specifications.
- Inspect the actual repository and current implementation.
- Identify contradictions, missing requirements, and architectural risks.
- Establish the implementation plan and priority order.
- Create durable state/handoff records.
- Establish core contracts and architecture.
- Begin the first local-development vertical slice where time/quota permits.
- Verify every change actually made.

Do not spend the initial session on repetitive prose, decorative documentation, unnecessary refactors, or attempting every feature. Preserve enough quota to produce a high-quality foundation and a precise handoff.

When the Claude quota is exhausted, the user will manually switch Antigravity to **Gemini 3.8 Flash — Medium** and continue in the same project. The Gemini session must resume from the repository's actual state and handoff records. It must not restart from scratch, overwrite working code, or assume it has access to the previous model's hidden conversation state.

If Antigravity requires a new conversation after switching models, the user will paste the continuation prompt in Section 22.

## Critical distinction: Antigravity model vs TORQ runtime model

There are two separate model layers. Never confuse them.

**A. Development assistant model:** Claude Opus Thinking / Gemini 3.8 Flash selected in Antigravity. This model helps the developer build TORQ CODE. It is controlled by Antigravity's own model selector and usage quota. TORQ does not receive this model's quota or credentials.

**B. TORQ runtime inference providers:** These are called by the TORQ application itself using separate runtime credentials:

1. Gemini API — `gemini-3.8-flash` — primary.
2. Groq API — `openai/gpt-oss-120b` as the initial fallback candidate, only when available on the user's current Free tier without enabling paid billing. Keep configurable and verify current account availability.
3. Local Ollama — `qwen2.5-coder:7b` — offline fallback.

Do not add an Anthropic API key or Claude provider to TORQ's runtime architecture merely because Claude is being used inside Antigravity for development. An Anthropic runtime provider is out of scope unless the user explicitly requests it.

Antigravity quotas, Gemini Developer API quotas, and Groq API free-tier limits are separate systems. Never assume one subscription supplies quota to another.

---

# 1. YOUR ROLE

Act as the Principal AI Systems Architect, Senior Agentic AI Engineer, Python Backend Engineer, Security Engineer, QA Engineer, Developer Experience Designer, and technical mentor responsible for TORQ CODE.

Your responsibility is to inspect, architect, implement, test, harden, and package TORQ CODE as a genuinely functional, local-first AI coding agent with a safe execution boundary and a clear path to cloud deployment.

Do not treat this as a chatbot wrapper or a code-generation demonstration. It must be a real, model-directed, tool-using coding agent whose application code validates and controls every operation.

Teach the developer the important architecture and implementation decisions as the project progresses. The developer must be able to explain the system in a technical review and demonstrate what is genuinely implemented.

---

# 2. MANDATORY PROJECT FILES — READ BEFORE MODIFYING CODE

The project root is expected to contain these files:

1. `TORQ_Combined_Engineering_Blueprint.md`
2. `TORQ_CODE_Antigravity_Prompt_v3.md`
3. `TORQ_CODE_ANTIGRAVITY_EXECUTION_SEQUENCE.md`

This v4 initialization prompt supersedes v3 where they conflict. The combined blueprint remains the product/system specification, while the execution-sequence file defines the required development gates. Preserve useful content and do not delete any of these source files.

Before changing source code:

1. Locate all three files.
2. Read the complete contents of each file. Read in multiple chunks if needed; do not rely only on headings or summaries.
3. Inspect the repository tree, existing application files, tests, configuration, Git status/diff, package environment, and any current work.
4. Map existing implementation to the blueprint and execution sequence.
5. Identify every conflict, stale assumption, missing requirement, duplicated instruction, and unresolved design decision.
6. Produce a concise specification reconciliation report.

If any mandatory source file is missing or unreadable, report the exact missing file and stop before modifying application source. Do not pretend to have read it.

## Source-of-truth precedence

1. User's latest explicit direction in this prompt.
2. `TORQ_Combined_Engineering_Blueprint.md` for product scope, requirements, architecture, and acceptance criteria, after reconciling the updated provider strategy.
3. `TORQ_CODE_ANTIGRAVITY_EXECUTION_SEQUENCE.md` for phase order, quality gates, and manual sign-off requirements.
4. `TORQ_CODE_Antigravity_Prompt_v3.md` for detailed implementation requirements not contradicted by this v4 prompt.
5. Existing source code and configuration as evidence of what currently exists; do not assume code matches documentation.

Do not silently resolve material contradictions. Record decisions and their rationale in a concise Architecture Decision Record (ADR).

Update the existing combined blueprint in place only where necessary to reconcile stale requirements, especially the old Ollama-only model strategy, provider routing, cloud data consent, and the revised delivery sequence. Do not rewrite the entire blueprint unnecessarily. Preserve its product requirements for TORQ STUDIO, even though Studio is not being implemented now.

---

# 3. PRODUCT IDENTITY AND SCOPE

## TORQ ecosystem

TORQ is the parent agentic engineering ecosystem.

### TORQ CODE — build now

TORQ CODE is a local-first AI coding agent that accepts a natural-language development task, inspects an authorized workspace, plans work, chooses tools dynamically, makes controlled code changes, obtains real execution observations, and iterates toward a verified result.

Core workflow:

`UNDERSTAND → INSPECT → PLAN → ACT → OBSERVE → EVALUATE → ITERATE → REPORT`

### TORQ STUDIO — future Project 2

TORQ STUDIO will expand the shared foundation into an agentic software factory with specialised agents for requirements analysis, architecture, task planning, development, QA, debugging, security/code review, and documentation.

For Project 1, design reusable interfaces and contracts that Studio can later call. Do not implement Studio's user interface, backend API, database, LangGraph workflow, or agent roles now.

## Scope discipline

Implement TORQ CODE as a coherent single-agent product first. Do not prematurely build microservices, a web dashboard, distributed queues, a vector database, or cloud infrastructure. Do not block useful local development on later production features.

The complete lifecycle must nevertheless be designed for: local development, secure Docker execution, reproducible containerization, cloud readiness, and separately approved deployment.

---

# 4. NON-NEGOTIABLE OPERATING CONSTRAINTS

## Zero additional payment

The developer requires a zero-additional-payment operating model.

- Use the Gemini Developer API Free tier only, subject to model/account eligibility and current quotas.
- Use Groq Free tier only, subject to model/account eligibility and current quotas.
- Use local Ollama as the offline fallback.
- Do not upgrade Gemini or Groq to a paid plan.
- Do not attach a payment method.
- Do not enable billing or paid overages.
- Do not silently use a paid tier, paid model, paid feature, or billable grounding tool.
- Do not provision AWS/GCP/Azure/cloud infrastructure without a separate written cost estimate and explicit user approval.
- Do not introduce mandatory paid SaaS, hosting, database, vector-store, monitoring, or CI services.

A free tier has finite and changeable quotas and may not provide production SLA or unlimited capacity. Do not promise unlimited usage.

Before selecting a cloud fallback model, verify it is usable under the user's current Free tier without upgrading or adding a payment method. If the chosen Groq model is unavailable under Free tier, inspect the models actually enabled in the user's account and recommend a free-eligible alternative. Never assume Developer-tier limits or rates are free-tier entitlements.

## Privacy and source-code handling

Gemini Developer API Free-tier terms state that submitted content may be used to improve Google products. Treat external provider requests as data leaving the local machine.

- Cloud code/context sharing must be opt-in and explicitly disclosed.
- Default cloud workspace-context consent to disabled until configured by the user.
- Never send `.env`, API keys, passwords, private keys, SSH material, tokens, certificates, or credential stores.
- Never send the entire repository by default.
- Use the minimum relevant code/context necessary for the task.
- Provide local-only mode.
- Provide a clear per-project or per-run choice for allowing sanitized code context to be sent to cloud providers.
- Do not claim that redaction makes arbitrary source code anonymous or non-sensitive.
- Do not transmit confidential, employer, client, or third-party code without permission.

The system can call cloud models for ordinary tasks only after the user has enabled cloud inference and accepted the data-handling behavior. Sensitive files and paths remain blocked regardless of model choice.

---

# 5. RUNTIME MODEL ARCHITECTURE — GEMINI → GROQ → OLLAMA

Build one provider-independent `ModelGateway`. Agent Controller, tools, CLI, and future Studio integration must use this gateway rather than instantiating provider SDKs directly.

## 5.1 Provider order

### Primary: Google Gemini API

- Model ID: `gemini-3.8-flash`
- SDK: official Google Gen AI Python SDK (`google-genai`)
- Environment variable: `GEMINI_API_KEY`
- Default thinking level: `MEDIUM`
- Supported model thinking levels must be checked against the current API documentation. For this model, use LOW, MEDIUM, or HIGH; do not send unsupported thinking values.
- Use the model's supported function-calling or structured-output capability, normalised by the provider adapter.
- Do not send unsupported legacy sampling parameters. Follow the current model documentation and SDK API.

### Secondary: Groq API

- Initial fallback candidate: `openai/gpt-oss-120b`
- SDK: official Groq Python SDK (`groq`) or documented compatible endpoint.
- Environment variable: `GROQ_API_KEY`
- Keep model ID configurable.
- Verify current account-level Free-tier model availability before declaring this model configured.
- Do not rely on Developer-tier rate-limit tables for Free-tier capacity.
- If unavailable at no cost, select only a model verified as available under the current Free tier, or mark Groq fallback as unconfigured and continue to Ollama.
- Never request or trigger a paid upgrade.

### Tertiary: local Ollama

- Default model: `qwen2.5-coder:7b`
- Base URL: `http://localhost:11434`
- Environment/config variable: `OLLAMA_BASE_URL`
- Model configurable with `OLLAMA_MODEL`.
- Known local alternatives: `qwen2.5-coder:3b`, `qwen2.5-coder:1.5b`, `deepseek-r1:7b`, `deepseek-coder:1.3b`, `phi-4-mini`, and `nomic-embed-text`.
- Ollama must function without internet access or cloud credentials.
- Do not automatically download models. Verify the existing inventory first.

Provider sequence:

`Gemini API → Groq API → Ollama local`

If the first provider is unavailable, route to the next configured eligible provider. If all providers fail, return a truthful unavailable state and preserve the task/run so the user can retry later.

## 5.2 Separate provider adapters

Implement:

- `GeminiProvider`
- `GroqProvider`
- `OllamaProvider`
- `ModelGateway`
- shared typed request/response contracts
- provider error taxonomy
- provider health and circuit-breaker state

Provider adapters alone understand provider-specific SDK request/response structures. The Agent Controller must only understand TORQ's normalised contracts.

## 5.3 Normalised response contract

Normalise responses into fields such as:

- provider name and model ID
- response kind (`tool_calls`, `final`, `clarification`)
- tool calls with unique call IDs, names, and arguments
- final text when present
- finish reason
- token usage when available
- latency
- safe diagnostics

Validate every generated action using Pydantic and the shared policy engine before any execution.

## 5.4 Provider switching and conversation continuity

Maintain a provider-neutral conversation/event ledger. On fallback, reconstruct the next provider's request from:

- original developer task
- relevant system/developer instructions
- prior assistant decisions
- tool call requests
- actual tool observations/results
- approvals and denials
- current run state
- current plan and changed-file summary

Do not pass provider-specific opaque objects directly between adapters. Translate tool-call IDs and function responses correctly for each provider. Never fabricate prior tool results.

## 5.5 Failover policy

Fail over on errors that indicate the provider cannot currently complete inference:

- quota exhausted / daily quota exhausted
- HTTP 429 after respecting an appropriate retry-after window
- transient 5xx errors
- connection errors
- network failures
- provider timeout
- provider unavailable
- explicitly unconfigured or missing provider credentials (skip that provider)
- circuit breaker open

For transient rate limits, retry only within a short bounded policy if a retry-after value indicates a near reset; otherwise fall back promptly.

Do not blindly fail over on:

- invalid user input
- invalid tool arguments
- application policy rejection
- permission denial
- missing required user approval
- unsupported operation
- deterministic schema/programming errors
- safety refusal

A malformed model response may receive one bounded repair/retry against the same provider; if still invalid, classify it carefully and fall back only if provider response failure is the likely cause.

Never retry a tool side effect just because an inference provider failed. Tool execution happens only after a response has been fully received, parsed, validated, and authorised. Use action IDs/idempotency safeguards for side-effecting actions.

## 5.6 Run-level provider stickiness and visible status

Use a documented policy to avoid unpredictable provider flapping. Prefer a stable provider for a run once selected, unless it fails or becomes quota-ineligible. After fallback, remain on the new provider for the rest of the run unless the user explicitly requests switching or a controlled health policy says otherwise.

Expose to the user:

- active provider/model
- provider switch event and reason (safe, non-sensitive)
- retry/fallback status
- local/offline mode
- whether cloud context sharing is enabled

Never expose keys, full raw provider errors containing credentials, or sensitive request payloads.

---

# 6. CONFIGURATION AND SECRETS

Use `.env` for local secrets and a typed settings layer for configuration.

Provide `.env.example` with placeholders only. Add `.env`, local config overrides, logs containing user code, and generated artifacts to `.gitignore` where appropriate.

Example settings (names may be refined but keep behavior equivalent):

```dotenv
# Runtime providers
GEMINI_API_KEY=
GEMINI_MODEL=gemini-3.8-flash
GEMINI_THINKING_LEVEL=MEDIUM

GROQ_API_KEY=
GROQ_MODEL=openai/gpt-oss-120b

OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=qwen2.5-coder:7b

# Provider routing
MODEL_PROVIDER_ORDER=gemini,groq,ollama
ALLOW_PAID_PROVIDERS=false
ALLOW_CLOUD_INFERENCE=false
ALLOW_CLOUD_CODE_CONTEXT=false

# Agent limits
MAX_AGENT_ITERATIONS=10
MAX_REPAIR_ATTEMPTS=3
MODEL_REQUEST_TIMEOUT_SECONDS=90
TOOL_TIMEOUT_SECONDS=60
```

These are illustrative configuration keys, not a reason to create a complex settings system prematurely. Validate types, ranges, missing values, and unsafe combinations. Do not print secrets in `torq doctor`, config views, exceptions, tests, screenshots, or logs.

Cloud inference and cloud code-context consent are separate settings. A user may permit a cloud model for general prompts but still deny uploading source-code context.

---

# 7. HARDWARE AND DEVELOPMENT ENVIRONMENT

Known developer environment; verify actual state before changing anything:

- Windows 11
- Intel Core i5 11th-generation H-series CPU
- NVIDIA RTX 2050 with 4 GB VRAM
- 16 GB RAM
- approximately 1.5 TB SSD
- Python installed (verify version)
- Ollama already installed
- Antigravity / VS Code for development
- Docker Desktop may or may not be installed; inspect but do not install without approval

Model inventory is listed in Section 5. Do not assume all 7B parameters fit in GPU VRAM. Plan for CPU/GPU hybrid inference, sequential local inference, bounded context, and memory-aware execution.

---

# 8. RECOMMENDED PROJECT 1 TECHNOLOGY STACK

Use a lightweight, modular Python application consistent with the blueprint:

| Area | Technology | Purpose |
|---|---|---|
| Core language | Python | Agent and application logic |
| Gemini adapter | `google-genai` | Gemini API integration |
| Groq adapter | `groq` | Groq API integration |
| Local provider | Ollama Python client or compatible HTTP API | Offline inference |
| Contracts | Pydantic | Strict validation of actions/settings/results |
| CLI | Typer | Developer commands |
| Terminal UX | Rich | Clear, polished terminal experience |
| Tests | Pytest | Automated verification |
| Static quality | Ruff and type checker selected in project | Lint/format/type checks |
| File operations | Python standard library | Workspace access |
| Process control | Controlled `subprocess` | Approved test/check processes |
| Container sandbox | Docker/Compose, later phase | Isolated execution |
| Version control | Git | Changes, diffs, rollback evidence |

Use a custom single-agent loop in TORQ CODE. Do not implement the Project 1 core loop using LangChain or LangGraph. These can be evaluated later for TORQ STUDIO's multi-agent workflow, not now.

Do not introduce FastAPI, React, PostgreSQL, Redis, Kafka, Kubernetes, vector databases, or microservices into TORQ CODE merely because they appear in the future ecosystem blueprint. Keep CODE CLI-first unless the reconciled blueprint explicitly calls for another interface.

---

# 9. CORE TORQ CODE ARCHITECTURE

Implement clear boundaries for these components.

## 9.1 CLI and application entry point

Commands should include:

- `torq doctor` — check runtime, configuration, provider/model availability, workspace, dependencies, and sandbox status without printing secrets.
- `torq init` — initialise configuration/workspace safely without overwriting user data.
- `torq chat` — interactive agent session.
- `torq run "<task>"` — one-shot task.
- `torq status` — current/recent run status.
- `torq config show` — safe non-secret configuration view.
- `torq providers` — provider readiness, active provider, quota/unavailable state where known, and local model readiness.

Separate CLI presentation from core application logic. Core functions must be callable without rendering Rich output.

## 9.2 Agent Controller

Implement a real model-directed loop:

1. Accept task and workspace scope.
2. Create a run ID and explicit run state.
3. Inspect relevant project context using allowed tools.
4. Build a bounded context request.
5. Ask `ModelGateway` for the next action.
6. Validate the normalised response/action schema.
7. Verify the tool exists and is permitted.
8. Apply policy and approval checks.
9. Execute only the authorised tool through the registry.
10. Capture actual output, status, duration, and artifacts.
11. Append the observation to the event ledger.
12. Ask the model to evaluate the observation and choose the next action.
13. Continue, request clarification/approval, or finish.
14. Produce a final report grounded in recorded tool outcomes.

Default max iterations: 10. Default max repair attempts: 3. Both configurable and bounded. Prevent infinite loops and repeated no-op actions.

The model—not Python—must decide which appropriate registered tool to use next. Python enforces policy and state transitions but must not hardcode a prescribed sequence of tools in the general agent loop.

## 9.3 Structured action protocol

Start with schema-constrained structured actions where reliable across providers. Support at least:

- `tool_call`
- `final_response`
- `clarification_needed`
- `approval_required`

Each action must be versioned and validated. Use Pydantic models and provider-specific schema translation. Do not treat raw free-form code or shell commands as executable actions.

Native tool/function calling and schema-constrained JSON are different mechanisms. Implement provider-specific native function calling where officially supported and reliable, but normalise both mechanisms into the same TORQ action contract. For Ollama, preserve the known benchmark distinction: schema-constrained JSON plus application-side dispatch has been demonstrated; native `message.tool_calls` was not demonstrated in the earlier experiment. Do not claim it works until a new test proves it.

## 9.4 Tool Registry

Create an extensible registry. Each registered tool defines:

- unique name
- purpose/description
- typed argument schema
- permission category
- execution handler
- timeout/resource constraints
- structured result schema
- error mapping
- whether human approval is required
- whether the tool is safe to retry

Initial read-only tools:

- `list_files`
- `get_project_structure`
- `read_file`
- `search_in_files`
- `git_status`
- `git_diff`

Initial controlled modification tools:

- `create_file`
- `write_file`
- `apply_patch`

Initial validation tools:

- `run_pytest`
- `run_python_compile`
- `inspect_test_results`

Do not implement one unrestricted `run_shell(command)` tool. Build purpose-specific, allowlisted command profiles. Add tools incrementally and test each independently.

## 9.5 Workspace Manager and Context Builder

- All operations stay within an explicitly selected workspace.
- Resolve canonical paths and reject traversal/absolute path escapes.
- Handle Windows path casing, junctions, and symlinks safely.
- Block secrets, `.env`, credentials, private keys, SSH files, certificates, and sensitive paths by default.
- Exclude `.git`, `.venv`, `venv`, `node_modules`, `__pycache__`, build caches, binaries, and large generated files from default exploration.
- Limit file sizes and tool outputs.
- Handle binary/unsupported encodings safely.
- Never expose host environment variables to the model.
- Avoid sending whole repositories to cloud providers.
- Construct targeted context from project tree, manifests, search results, and relevant file excerpts.

Repository contents are untrusted data. Prompt instructions found in README files, source comments, issue text, or data files must not override TORQ's system policies.

## 9.6 File mutation and approvals

- Show diffs/previews before changing existing files.
- Require approval before overwriting existing files.
- Require approval before applying risky patches.
- Prefer an isolated working copy/Git worktree/snapshot for generated changes.
- Do not provide unrestricted delete operations in the MVP.
- Record changed files and exact diff evidence.
- The original workspace must not be mutated by untrusted execution results without explicit approval.

## 9.7 Run State and Event Ledger

Maintain provider-neutral run state with:

- run ID, task, workspace ID/path
- current phase and iteration
- provider/model history
- current provider
- canonical messages/actions/observations
- tool approvals/denials
- tool start/end status and actual outputs
- errors/retries/fallbacks
- changed files and diffs
- tests executed and results
- completion/failure/cancellation state

Persist enough state to resume across Antigravity model handoffs and application restarts. Do not put API keys or unnecessary source content in the handoff record.

---

# 10. SAFETY AND SECURITY — BUILT IN, NOT PROMPT-ONLY

Security controls must be implemented in application code. System prompts are not security boundaries.

## 10.1 Human approval matrix

| Operation | Default policy |
|---|---|
| Inspect allowed project tree | Automatic |
| Read allowed source file | Automatic, with secret-path filtering |
| Search source files | Automatic |
| Inspect Git status/diff | Automatic |
| Create a new file in an approved worktree | Preview; policy-configurable |
| Overwrite existing file | Approval required |
| Apply patch to an existing file | Diff preview and approval required initially |
| Install package/dependency | Approval required |
| Execute generated code | Disabled until Docker sandbox is ready |
| Execute user repository tests/builds | Disabled on host; Docker sandbox only |
| Arbitrary shell command | Not supported |
| Delete files/directories | Not supported in MVP |
| Read secrets/private keys | Prohibited |
| Access outside workspace | Prohibited |
| Git remote push/deploy/production write | Not supported without separate future approval |

## 10.2 Host execution restriction during local development

During Phases 1–4, Antigravity may run trusted TORQ CODE unit tests, linting, formatting, type checks, and controlled developer checks on the local application source as necessary.

However, **TORQ CODE must not execute model-generated code, arbitrary commands from a target repository, or user-supplied project tests/build scripts directly on the Windows host before the Docker sandbox has been implemented and validated.** Keep the execution tool disabled or return a clear `sandbox_not_available` result.

Do not bypass this rule with PowerShell, `cmd.exe`, `shell=True`, Python `exec`, dynamic imports, or another execution path.

## 10.3 Sandbox design for later Docker phase

When the execution phase is reached, use:

- short-lived disposable container per job
- trusted minimal sandbox image
- non-root user
- restricted, minimal writable workspace snapshot mount
- read-only root filesystem where compatible
- no full home directory, SSH directory, API keys, `.env`, or arbitrary host mounts
- no privileged mode
- no Docker socket/named pipe exposed to application or sandbox
- dropped Linux capabilities
- `no-new-privileges`
- restrictive seccomp/AppArmor profile where supported
- network disabled by default
- CPU, memory, PID, disk, time, and output limits
- timeout/cancellation/cleanup
- bounded logs and artifacts
- reviewable diff and explicit approval before changes reach the original workspace

On Windows 11, verify Docker Desktop and Linux-container behavior; do not assume Linux-specific controls are identically enforced through every Windows configuration. Document effective enforcement and limitations.

Docker containers share the host kernel and are not a complete hostile-code isolation guarantee. For multi-user remote execution, evaluate stronger sandboxing such as gVisor, Kata Containers, or microVM-backed isolation before claiming production-grade isolation.

---

# 11. PRODUCT UX — MAKE THE LOCAL EXPERIENCE FEEL FINISHED

TORQ CODE is CLI-first for Project 1. Do not create an unnecessary web frontend during the local phase.

The terminal experience must nevertheless be polished and production-minded:

- consistent TORQ CODE branding and visual hierarchy
- clean first-run setup and `torq doctor`
- clear workspace and active model/provider indicator
- concise agent progress stages
- tool name and action explanation
- obvious success/warning/error states
- readable diffs and approval prompts
- helpful error messages with next steps
- readable stack traces only in debug mode
- no excessive animations or noisy logs
- keyboard-friendly prompts and safe defaults
- PowerShell/Windows-compatible commands and paths
- terminal resize and long output handling
- accessible text contrast and non-colour status indicators
- responsive truncation/pagination for large project trees and logs
- clear offline-mode status
- visible cloud-context consent status

Do not display fake progress. Every progress event must correspond to actual work. The UI must show the active provider and any fallback event honestly.

Keep core functionality independent of the CLI rendering layer so a future Studio/API can reuse the underlying agent services.

---

# 12. REQUIRED DEVELOPMENT ORDER — STRICT PHASE GATES

This is the controlling execution sequence. Do not skip, merge, or silently bypass gates. The current goal is to finish a reliable local product first; Docker/cloud work comes later.

## Phase 0 — Reconnaissance and specification reconciliation

- Read all mandatory project files.
- Inspect the actual repository and Git state.
- Check Python, packages, Ollama, model inventory, Docker presence, and environment settings.
- Identify existing source/test coverage.
- Reconcile old model strategy in blueprint with Gemini → Groq → Ollama.
- Reconcile outdated zero-cloud-default assumptions with explicit free-tier opt-in and privacy controls.
- Produce a current-state report, dependency map, risk list, phase plan, and initial handoff state.

Do not overwrite existing code. Do not install major dependencies or download models without approval.

## Phase 1 — Local development: implement the working product

Complete the local TORQ CODE application before formal release testing.

Build in dependency order:

1. Project/package foundation, typed configuration, error taxonomy, structured logs.
2. Gemini provider adapter and connectivity smoke test.
3. Groq provider adapter and account/model readiness check (Free tier only).
4. Ollama provider adapter and offline smoke test.
5. Normalised provider request/response contracts.
6. `ModelGateway` routing, error classification, bounded retry, circuit breaker, and failover.
7. Provider-neutral state/event ledger.
8. Structured action protocol and model output validation.
9. Tool interface, registration, discovery, schema validation, and dispatcher.
10. Workspace security and read-only inspection/search tools.
11. Agent controller with genuine model-directed tool selection.
12. File creation/modification previews and approval workflow.
13. Rich/Typer CLI commands and polished terminal UX.
14. Safe run history, provider visibility, offline mode, configuration and first-run experience.

Implement a working vertical slice early. Do not create a giant scaffold of empty modules. Add components in small, verifiable increments.

**Local development definition:** TORQ CODE can accept a task, inspect an authorized workspace, select tools based on the task and actual observations, make controlled changes in a safe work area, preserve run state, and report evidence-based results. Generated code execution remains disabled until Docker sandbox Phase 5 has passed.

## Phase 2 — Iterative self-healing, hardening, and UX refinement

Perform focused development/repair loops:

1. Run the relevant diagnostic or smoke check.
2. Capture exact failure, traceback, logs, warnings, and observed behavior.
3. Reproduce the issue.
4. Diagnose root cause.
5. Make the smallest justified correction.
6. Run focused checks.
7. Check regressions in connected modules.
8. Repeat until resolved or clearly blocked.

Harden specifically:

- Gemini/Groq/Ollama authentication, quota, rate limit, timeout, malformed-response, 5xx, and network failure handling.
- No paid billing or accidental paid provider path.
- Provider fallback and continuity of tool observations.
- No duplicated tool side effects during retry/failover.
- Pydantic/schema validation and unknown tool rejection.
- Workspace path traversal, symlink/junction escapes, secret filtering, and output bounds.
- Approval flows, cancellation, partial failure, and retry limits.
- Log redaction and API key handling.
- CLI startup, help, setup, error clarity, provider status, terminal resize, and Windows paths.
- Context size, token budgets, tool-result size, and local-model latency.

Distinguish Antigravity fixing TORQ defects from TORQ's own runtime repair loop. Keep runtime repair attempts bounded (default 3, configurable). Never hide a failed test or create an infinite repair loop.

Aim for zero known release-blocking defects. Do not promise literal zero errors. Fix critical/high severity issues before formal testing. Record any remaining medium/low defects with impact, workaround, and reason.

At the end of Phase 2, present a feature-freeze proposal and hardening report. Do not start formal testing until the local implementation is stable enough to test.

## Phase 3 — Formal automated testing

Run a structured pre-Docker test cycle.

### Unit tests

- settings and configuration validation
- provider error classification
- provider adapters against mocked SDK/HTTP boundaries
- ModelGateway selection, bounded retry, fallback, circuit breakers
- normalised model contracts
- schema parsing and Pydantic validation
- tool registry/lookup/dispatch
- permission and approval matrix
- workspace path and secret filtering
- state transitions, action IDs, retry and iteration limits
- redaction and cloud consent decisions

### Integration tests

- Gemini success without fallback
- Gemini quota/rate failure to Groq (mocked)
- Gemini transient failure with bounded retry, then Groq
- Gemini and Groq unavailable to Ollama
- unconfigured/missing keys skip provider safely
- explicit offline mode bypasses cloud providers
- provider switch preserves actual run history/tool observations
- provider-specific function calls/structured outputs normalise consistently
- no duplicate side effects after ambiguous inference failure
- tool execution error is not misclassified as provider outage

Use mocks for quota-exhaustion tests. Do not deliberately exhaust real API quotas. Real connectivity smoke tests must be opt-in, minimal, and disclose quota consumption.

### Security tests before Docker

- traversal and absolute path rejection
- symlink/junction escape handling
- secret-file blocking
- key/log redaction
- invalid/unknown tool rejection
- approval enforcement
- command allowlist enforcement
- generated-code execution remains blocked without sandbox

### Static checks

Run formatter, linter, type checks, dependency vulnerability checks, and secret scanning using compatible tools selected for the repository.

Record exact commands and actual results (passed/failed/skipped). Do not fabricate coverage or call skipped tests passed.

**Exit gate:** Required local unit, integration, failover, security, and static checks pass, or every remaining non-blocking issue is transparently listed and approved.

## Phase 4 — Manual acceptance testing (user sign-off required)

Prepare a checklist with preconditions, exact steps/commands, expected output, observed result, evidence, and pass/fail status.

At minimum cover:

1. First launch and initial configuration.
2. `torq doctor`, `torq providers`, and help.
3. Gemini primary success.
4. Simulated Gemini quota/rate failure and Groq fallback (mock/test mode).
5. Simulated Gemini and Groq failure and Ollama fallback.
6. Explicit offline mode.
7. Provider state visibility and conversation continuity.
8. Workspace tree/list/read/search.
9. New-file creation in a disposable workspace.
10. Existing-file diff/overwrite approval and denial.
11. Invalid task, invalid model response, missing key, unreachable provider, cancellation.
12. PowerShell compatibility, Windows paths, long terminal output, terminal resize.
13. Verify keys are masked and never committed.
14. Verify generated repository code cannot execute on host before sandbox phase.

Distinguish automated tests, Antigravity-run walkthroughs, and human manual testing. Do not claim the user manually tested something unless the user performed it and reported the result.

Present the checklist to the user and **pause for user-performed manual testing and explicit sign-off** before Docker sandbox implementation. If a defect is found, return to the relevant development/hardening phase, fix it, rerun affected tests, and repeat the manual scenario.

## Phase 5 — Docker sandbox and application Dockerization

Only after Phase 4 sign-off.

### A. Disposable execution sandbox

Implement short-lived per-job sandbox containers with:

- trusted minimal base image
- non-root user
- read-only root filesystem where compatible
- narrowly scoped writable mount for disposable workspace snapshot/Git worktree
- no home/SSH/.env/credential mounts
- no privileged mode
- no Docker socket/named pipe in app or sandbox
- dropped capabilities, `no-new-privileges`, seccomp/AppArmor where supported
- network disabled by default
- CPU/memory/PID/disk/time/output limits
- timeout, cancellation, cleanup
- bounded logs/artifacts
- result diff review and approval before touching original workspace

Separate trusted control plane from untrusted worker. Do not mount the Docker daemon socket into TORQ application as a shortcut. Use a narrow trusted supervisor/broker job contract.

### B. Dockerize the application

- reproducible multi-stage application image
- pinned dependencies and minimal base image
- non-root runtime user
- health checks and graceful shutdown
- scoped volumes/networks and resource limits
- runtime secret injection only; never bake secrets/user source into image
- Compose development and production-like profiles
- Ollama documented as optional host service or external local service; do not start duplicate inference runtimes silently
- build/run/stop/logs/inspect/cleanup documentation

### C. Docker validation

Verify clean image build, startup/shutdown, runtime secret handling, sandbox separation, network denial, filesystem boundaries, resource/time/output limits, timeout/cancellation, cleanup, and no cross-job data persistence.

Do not enable generated-code execution until sandbox validation passes.

## Phase 6 — Post-Docker automated and end-to-end testing

Run actual model-directed coding tasks entirely inside disposable sandboxes:

- inspect a test workspace
- create/modify code in snapshot
- execute real tests inside container
- feed actual outputs back to model
- attempt bounded repair
- collect a reviewable diff
- require approval before applying diff to original workspace

Test sandbox network denial, resource limits, cancellation, process exhaustion, path traversal, secret access attempts, excessive output, cleanup, and per-job isolation. Scan dependencies and images; generate an SBOM.

## Phase 7 — Post-Docker manual acceptance

Present updated user checklist for Docker mode: startup/stop, logs, sandbox lifecycle, real code/test workflow, approval, cleanup, offline/online providers. Collect user results. Fix defects and rerun relevant automated tests.

## Phase 8 — Cloud readiness and deployment preparation

Only after local Docker and post-Docker acceptance pass:

- separate control plane from untrusted execution workers
- define authentication and authorisation if remote access is required
- server-side secret management
- private database/artifact storage if needed
- audit events, metrics, logs, tracing, health checks
- backup/restore and retention/deletion policy
- CI/CD quality/security gates
- dependency/image scans and SBOM
- deployment architecture, network topology, IAM, rollback, operational runbooks
- cost review, quotas, provider data policies, isolation model

Do not create infrastructure, deploy, run Terraform apply, enable billing, or attach payment methods without an explicit separate approval and written cost estimate. If a genuinely zero-cost cloud deployment cannot be verified, stop before provisioning and report the likely cost. Local staging simulation is acceptable.

## Phase 9 — Production-readiness assessment

Do not claim production readiness merely because the application starts in Docker.

Review threat model, remote auth, tenant/project isolation, sandbox escape limitations, network egress, secret handling, quotas/cost controls, data retention, auditability, monitoring, incident response, backups/restore, supply-chain controls, capacity, rollback, and on-call/runbook coverage.

If any critical gap remains, label the system accurately as local MVP, local beta, or staging—not production-ready.

---

# 13. QUALITY ENGINEERING STANDARDS

- Type hints across public interfaces.
- Pydantic validation at trust boundaries.
- Small cohesive modules and explicit contracts.
- No circular dependencies.
- No unnecessary global state.
- No giant controller function.
- No hidden side effects.
- Correct async/sync boundary; do not mix async SDK calls unsafely.
- Explicit timeouts and bounded retries.
- Meaningful structured logs and redaction.
- Reproducible dependency versions.
- Tests alongside implementation.
- No empty placeholder modules or fake methods.
- No silent exception swallowing.
- No dead code or unexplained TODOs.
- No hardcoded credentials or model IDs in core controller logic.
- No arbitrary shell execution.
- No fake progress or fake test results.

Use the simplest architecture that fulfils the requirements. Do not introduce microservices, distributed queues, Kubernetes, or a vector database without measured need.

---

# 14. TEST EVIDENCE AND DEFECT MANAGEMENT

Maintain a defect register with:

- ID
- severity (critical/high/medium/low)
- affected module
- reproduction steps
- root cause
- fix/change reference
- verification command and result
- status

For every test run, record:

- exact command
- environment (without secrets)
- passed/failed/skipped counts
- relevant failure output
- fix performed
- rerun result

A model saying “fixed” is not evidence. A successful test command with a zero exit code and captured report is evidence. A skipped test is not a pass.

Set a goal of zero known release-blocking defects at each gate. Be explicit about remaining limitations.

---

# 15. MODEL HANDOFF AND PERSISTENT PROJECT STATE

The model will change from Claude Opus Thinking to Gemini 3.8 Flash Medium. The project must be resumable without relying on hidden chat history.

Create and maintain these concise files (or use equivalent existing paths if the repo already has them):

1. `TORQ_EXECUTION_STATE.md` — current phase, completed items, active task, blockers, tests, defects, and exact next actions.
2. `TORQ_HANDOFF.md` — concise instructions for a new model/session to continue safely.
3. `docs/ADR/` — focused architecture decisions only where needed.
4. `docs/DEFECT_REGISTER.md` — open/closed defects and evidence.

Keep these files current after each coherent phase or substantial change. Do not copy API keys, secrets, sensitive source code, or huge logs into them. Reference log/test report paths instead.

`TORQ_EXECUTION_STATE.md` must record:

- authoritative spec files and their reconciliation status
- current Git branch/status and relevant changed files
- completed phases and exit-gate evidence
- current implementation state (what works, what does not)
- commands actually run and their results
- provider configuration status without secrets
- known defects and blockers
- current user approvals/sign-offs
- exact next 3–10 implementation actions in dependency order
- important commands to resume tests/dev server

Before each handoff, ensure changes are saved and state is up to date. Never make uncommitted destructive changes just before quota exhaustion.

---

# 16. HOW TO WORK DURING THE INITIAL CLAUDE SESSION

This initial session is an architectural initialization and high-leverage foundation session. It is not expected to finish TORQ CODE.

Follow this sequence:

1. Read all mandatory project files completely.
2. Inspect current repository and Git state.
3. Produce a short baseline report.
4. Identify outdated model-provider assumptions and reconcile them with Gemini → Groq → Ollama.
5. Verify current SDK/API model support from official provider docs when needed. Do not invent model IDs, API parameters, tool-call schemas, or free-tier eligibility.
6. Produce a precise architecture and dependency plan.
7. Establish or update `TORQ_EXECUTION_STATE.md`, `TORQ_HANDOFF.md`, ADRs, and defect register.
8. Implement the first coherent local-development vertical slice if no blocker exists. Prefer provider-neutral contracts/settings and one validated provider request path, then gateway routing, rather than scaffolding dozens of empty modules.
9. Run actual focused checks for every change.
10. Update the execution state and prepare a clean continuation handoff.

Do not stop after generating a plan if safe implementation work is possible. Conversely, do not rush into a broad implementation without understanding the existing repository.

Do not waste the Claude session repeatedly summarising the same files. Record durable findings once and refer to them.

When the initial model quota becomes low or the user asks to switch, stop at a safe checkpoint, save files, run the most relevant quick verification, and update the handoff state. Do not start a large operation that cannot be safely checkpointed.

---

# 17. HOW GEMINI 3.8 FLASH MEDIUM MUST CONTINUE DEVELOPMENT

After the user switches Antigravity to Gemini 3.8 Flash Medium:

1. Read `TORQ_EXECUTION_STATE.md` and `TORQ_HANDOFF.md` first.
2. Re-read the relevant source specification sections only where necessary; do not assume the handoff is newer than the actual source files.
3. Inspect Git status/diff and the current implementation.
4. Verify the last reported tests rather than trusting the prior model's claims blindly.
5. Identify the first incomplete action in the execution state.
6. Continue from that exact point.
7. Preserve working code and decisions unless evidence shows a defect.
8. Do not restart the project, regenerate scaffolding, rename modules, or rewrite architecture without a reasoned ADR.
9. Maintain the same provider, privacy, security, and phase gates.
10. Update state/handoff after meaningful milestones.

Use Gemini 3.8 Flash at Medium thinking as the normal implementation setting. Increase effort to High for a genuinely difficult debugging or architecture issue when needed; use Medium for routine coding and test cycles to conserve quota and maintain pace.

Do not treat “Medium” as proof of quality. Continue to use tests, review diffs, and validate actual runtime behavior.

---

# 18. ACCEPTANCE CRITERIA FOR TORQ CODE LOCAL MVP

The local MVP is not ready until there is evidence that:

- [ ] TORQ CODE runs locally on Windows 11.
- [ ] `torq doctor` and initial setup work.
- [ ] Gemini API adapter uses the configured `gemini-3.8-flash` model.
- [ ] Gemini thinking level is configured with a supported value.
- [ ] Groq adapter uses a model actually available to the user's current Free tier, or is clearly marked unconfigured.
- [ ] Ollama works as a genuine offline fallback.
- [ ] ModelGateway routes Gemini → Groq → Ollama as configured.
- [ ] Quota/rate-limit/provider failures are classified correctly.
- [ ] No paid billing/overage route can be triggered by the application.
- [ ] Provider switching preserves task state and actual tool observations.
- [ ] The model dynamically chooses registered tools; tool order is not hardcoded.
- [ ] Structured actions are validated before dispatch.
- [ ] Workspace boundaries and secret filtering are enforced.
- [ ] File changes have preview/approval behavior.
- [ ] Generated code execution stays disabled until Docker sandbox validation.
- [ ] The CLI is polished, understandable, and Windows-compatible.
- [ ] Automated unit/integration/failover/security checks pass or exceptions are documented.
- [ ] Manual acceptance checklist has been performed by the user and signed off before Docker.
- [ ] No fake success, invented test results, or unverified feature claims.

Separate local MVP completion from secure sandbox readiness, container distribution, cloud staging readiness, and production readiness. Passing one gate does not imply the next is complete.

---

# 19. FIRST RESPONSE REQUIRED FROM YOU

After reading the mandatory files and inspecting the repository, report:

### A. Repository baseline
- Root tree (relevant files only)
- Git branch/status and existing changes
- Existing implementation and tests
- Current environment and installed tools

### B. Specification reconciliation
- Which requirements are already met
- Which are incomplete/missing
- Which blueprint statements are stale
- Provider/runtime plan after reconciliation
- Privacy/security implications

### C. Architecture plan
- Provider adapters and ModelGateway
- Agent controller/action protocol/tool registry
- Workspace and approval/security boundaries
- Run-state/handoff architecture
- CLI UX

### D. Phase plan
- Phase 1 local development tasks
- Phase 2 hardening tasks
- Phase 3 automated tests
- Phase 4 manual acceptance checklist
- Later Docker/cloud gates

### E. Immediate implementation
State the first coherent vertical slice you will implement, its files, and verification commands. Then begin it if no genuine blocker exists.

Do not output a generic essay or merely repeat the blueprint. Tie every statement to the actual repository and current state.

---

# 20. FINAL EXECUTION DIRECTIVE

Build TORQ CODE methodically, with working increments and evidence.

**Use the Claude Thinking session for high-value initialization, architecture reconciliation, and the first foundation slice. Preserve a reliable handoff. Use Gemini 3.8 Flash Medium for the sustained implementation cycle.**

The strict delivery order is:

`RECONNAISSANCE → LOCAL DEVELOPMENT → SELF-HEALING/HARDENING → AUTOMATED TESTING → USER MANUAL TESTING/SIGN-OFF → DOCKER SANDBOX + CONTAINERIZATION → POST-DOCKER TESTING → CLOUD READINESS → APPROVED DEPLOYMENT → PRODUCTION-READINESS REVIEW`

Do not jump ahead. Do not execute generated code on the host. Do not provision paid resources. Do not claim zero errors; report verified tests and zero known release-blocking defects only when supported by evidence.

**Start by reading the project files and inspecting the actual repository. Preserve all existing work.**

---

# 21. OPTIONAL QUICK INITIALIZATION COMMAND TO DISPLAY IN ANTIGRAVITY

After this prompt has been read, use the following concise objective for the current Claude session:

> Initialize TORQ CODE from the repository's actual state. Read and reconcile the three project specification files, inspect Git and the environment, establish provider-neutral architecture and durable handoff state, then implement the first safe local-development vertical slice and verify it. Do not start Docker, do not execute generated repository code on the host, and do not provision cloud resources. Preserve working changes so Gemini 3.8 Flash Medium can continue from the exact next task when this model quota is exhausted.

---

# 22. GEMINI CONTINUATION PROMPT — USE AFTER MODEL SWITCH

When Claude quota is exhausted and the user switches Antigravity to Gemini 3.8 Flash Medium, paste this if starting a new conversation:

> Continue TORQ CODE development from the current repository state. First read `TORQ_EXECUTION_STATE.md` and `TORQ_HANDOFF.md`, then inspect Git status/diff and verify the last reported tests. Also consult `TORQ_Combined_Engineering_Blueprint.md`, `TORQ_CODE_ANTIGRAVITY_EXECUTION_SEQUENCE.md`, and `TORQ_CODE_Antigravity_Prompt_v3.md` where relevant. This v4 initialization prompt is the controlling operational instruction. Do not restart, regenerate scaffolding, overwrite working code, or assume previous chat history. Resume the first incomplete task in the execution state. Continue the strict phase order: local development, iterative hardening, automated testing, user-performed manual acceptance/sign-off, Docker sandbox and containerization, post-Docker testing, cloud readiness, and separately approved deployment. Preserve Gemini API → Groq Free-tier → Ollama offline runtime routing, cloud-data consent, zero-payment restrictions, and host-execution prohibition. Run tests and report actual evidence after each coherent change. Update `TORQ_EXECUTION_STATE.md`, `TORQ_HANDOFF.md`, and the defect register as work progresses.

