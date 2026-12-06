# TORQ CODE — Antigravity Development Execution Sequence

**Purpose:** This is the execution-order directive for the ongoing TORQ CODE implementation. Use it together with `TORQ_Combined_Engineering_Blueprint.md` and `TORQ_CODE_Antigravity_Prompt_v3.md`.

**Core instruction:** Build and stabilise the complete local-development experience first. Then perform the formal automated test cycle, then supervised manual acceptance testing, then Docker sandboxing and application containerisation, followed by post-container validation and cloud/production readiness. Do not jump directly to Docker or cloud deployment.

---

## 0. Read the project specifications and inspect current work

Before changing anything:

1. Read the complete `TORQ_Combined_Engineering_Blueprint.md`.
2. Read the complete `TORQ_CODE_Antigravity_Prompt_v3.md`.
3. Read this execution sequence.
4. Inspect the existing repository, current branch, `git status`, source code, configuration, tests, logs, and installed dependencies.
5. Identify which features are already implemented, partially implemented, missing, or broken. Do not assume the repository is still an empty scaffold.
6. Preserve existing user work. Never overwrite real secrets or existing configuration.
7. Verify provider SDKs, API model identifiers, and API request formats against the currently installed SDKs and official provider documentation. Do not assume a model ID is valid merely because it appears in an earlier prompt. Report incompatible or unavailable model IDs before wiring them into production configuration.
8. Keep the approved model priority: **Gemini → Groq → Ollama**. Keep all credentials in local environment configuration; never print or commit them. Respect free-tier limits and never enable billing or silently move to a paid tier.

Produce a concise baseline report with: current implementation status, working commands, failing commands, known defects, provider status (configured/not configured only), and the next concrete tasks. Then continue with Phase 1.

## 1. Phase 1 — Complete local development first

**Goal:** Deliver a coherent, usable TORQ CODE application that runs on the developer workstation. Do not package the application in Docker, provision cloud infrastructure, or deploy anything in this phase.

Local development means the application runs locally while Gemini and Groq are accessed over their configured HTTPS APIs and Ollama remains the offline fallback. Do not mislabel this as fully offline operation.

Implement and integrate the Project 1 functionality required by the master blueprint and v3 prompt:

- Shared `ModelGateway` and separate Gemini, Groq, and Ollama provider adapters.
- Provider-neutral message, tool-call, response, error, and run-state contracts.
- Quota/rate-limit classification, bounded retries, retry-after handling, circuit breakers, provider switching, and visible provider status.
- Provider-neutral conversation/event history so a switch does not lose the user's task, prior tool calls, actual tool results, approvals, or run state.
- Model-directed agent controller and bounded execution loop.
- Structured action validation and a real extensible tool registry.
- Workspace discovery, project-tree generation, targeted context building, safe file reading/searching, and controlled file modifications.
- Human approval for overwrites and other risky changes.
- Secret redaction, cloud-context consent, offline mode, masked configuration display, and safe logs.
- Reliable CLI commands and clear installation/configuration workflow.
- A sandbox abstraction and typed job contract so execution can later be moved behind a Docker-backed sandbox without rewriting the agent controller.

### Execution safety during local development

Until the Docker sandbox backend has been implemented and validated, **do not execute arbitrary model-generated code or tests directly on the host machine**. Implement and test the sandbox interface using safe fixtures, mocks, and deterministic unit tests. The real code-execution/test-and-repair capability must remain disabled or clearly marked unavailable until a restricted sandbox is operational.

Safe read-only workspace tools and carefully scoped file changes in a designated test workspace may be exercised locally. Do not grant the model unrestricted shell access. Do not use `shell=True` for model-controlled commands. Do not access files outside the configured workspace.

### Local UX and product polish

The current TORQ CODE Project 1 scope is terminal-first. Deliver an excellent, professional CLI experience in accordance with the specification; do not invent a React/web frontend unless the blueprint explicitly requires one or a separate architecture decision is approved.

The CLI should feel like a coherent developer product, not a raw debug script:

- Consistent TORQ CODE visual identity and restrained terminal styling.
- Clear command names, help text, examples, and onboarding.
- Visible active provider/model and every provider failover event.
- Clear run status, phase, iteration count, tool activity, and elapsed time.
- Readable progress indicators that do not corrupt terminal output.
- Clear approval prompts that show the exact action and affected path.
- Actionable errors explaining what failed and what the user can do next.
- Consistent success, warning, and failure presentation.
- Good behaviour in PowerShell and Windows Terminal, including long paths and Unicode fallback.
- Keyboard-friendly interaction, safe cancellation, and no requirement for colour to understand status.
- No noisy stack traces for expected user errors; retain safe diagnostic details in logs.
- No decorative animations that slow down model execution or obscure important events.

Prioritise usability, consistency, accessibility, and predictable behaviour over visual gimmicks. Do not claim a GUI exists when the product is currently CLI-based.

### Local-development completion criteria

Do not leave a collection of disconnected modules. The actual local application must start and its implemented workflows must be connected end-to-end, subject to the execution restriction above.

At the end of this phase, provide:

1. Implemented feature inventory.
2. Commands that run successfully.
3. Provider configuration and failover status (without exposing keys).
4. Screenshots or terminal captures of the real CLI where useful.
5. Known limitations, especially the not-yet-enabled generated-code execution path.
6. Changed files and Git diff summary.

Proceed to Phase 2 only when the local application can be launched and the core safe workflows are integrated.

## 2. Phase 2 — Iterative self-healing, hardening, and UX refinement

**Goal:** Stabilise the local product before the formal testing phase.

Work in short engineering loops:

1. Inspect logs, tracebacks, warnings, and observed behaviour.
2. Reproduce the issue.
3. Identify the root cause rather than applying speculative changes.
4. Make the smallest appropriate correction.
5. Run a focused smoke check or deterministic development check.
6. Inspect for regressions in related components.
7. Repeat until the issue is resolved or clearly documented as blocked.

Perform dedicated hardening passes for:

- Provider timeout, quota exhaustion, rate limits, malformed responses, connection loss, missing credentials, and provider recovery.
- No duplicate tool side effects during retries or provider switches.
- Run-state continuity and provider-neutral conversation history.
- Structured action parsing and invalid/unknown tool handling.
- Tool argument validation and permission enforcement.
- Windows path handling, traversal attempts, symlinks/junctions, blocked secret files, oversized files, and workspace boundary enforcement.
- Safe diffs, overwrite approvals, cancellation, timeouts, and partial failures.
- Log redaction and prevention of API-key leakage in errors, console output, screenshots, and Git.
- CLI startup, first-run setup, help, errors, approval flows, provider status, offline mode, and terminal readability.
- Context size/output limits and model/provider response edge cases.

### Self-healing behaviour

Distinguish two things:

1. **Development self-healing:** Antigravity diagnoses and fixes defects in TORQ CODE using evidence, then rechecks the affected behaviour.
2. **TORQ CODE's agent repair loop:** The product may diagnose a failed task and propose a bounded correction based on actual tool observations. It must not invent test results or silently modify the user's original files.

Use bounded retries/repair attempts (default maximum: 3 repair attempts per task, configurable). Require approvals for risky modifications. Stop and report when the issue cannot be safely fixed. Never create an infinite retry loop or hide a failure by suppressing an exception.

### Quality target

The objective is **zero known release-blocking defects**, not an unsupported promise that software can contain absolutely no errors. Classify defects by severity. Resolve all critical/high-severity defects before formal testing. Medium/low issues must be fixed or recorded with impact, workaround, and explicit rationale. No silent warnings, fake successes, swallowed exceptions, or untracked TODOs.

At the end, provide a hardening report and a feature-freeze proposal. Do not begin Docker packaging yet.

## 3. Phase 3 — Formal automated testing

Begin the full formal test cycle only after Phases 1 and 2 are complete and the feature set is stable.

Create or complete the test plan from the master blueprint. Execute and record actual results for:

### Unit tests

- Settings and configuration validation.
- Provider error classification.
- ModelGateway routing and circuit-breaker logic.
- Normalised provider request/response contracts.
- Structured action parsing and Pydantic validation.
- Tool registration, lookup, and dispatch.
- Workspace path and permission logic.
- Redaction and consent decisions.
- Run-state transitions and iteration/repair limits.

### Integration tests

- Each provider adapter through mocked SDK/HTTP boundaries.
- Gemini success without calling fallback providers.
- Gemini quota/rate exhaustion → Groq.
- Gemini transient failure → bounded retry → Groq.
- Gemini and Groq unavailable → Ollama.
- Missing cloud credentials → next configured provider.
- Explicit offline mode → Ollama only.
- Provider switch preserves task and actual tool observations.
- Invalid schema and safety refusal do not trigger inappropriate failover.
- Tool execution failures are not misclassified as provider failures.

Use mocked providers and deterministic fixtures for repeatable tests. Do not burn real API quotas to test quota exhaustion. Real-provider connectivity checks must be opt-in, minimal, and clearly disclose that they consume quota.

### Security tests before Docker

- Path traversal and absolute path rejection.
- Symlink/junction escape handling.
- Secret-file exclusion and log redaction.
- Tool argument validation and unknown-tool rejection.
- Approval enforcement.
- No arbitrary command execution.
- No host code execution through the not-yet-enabled sandbox interface.

### Static quality checks

Use the chosen project tools for formatting, linting, type checking, dependency checks, and secret scanning. Do not add tools solely for decoration; use compatible, reproducible configurations.

### Test evidence

For every test run, record:

- Command executed.
- Environment/configuration relevant to the result (without secrets).
- Number passed, failed, skipped, and xfailed.
- Failure output and root cause.
- Fix commit/change reference where applicable.
- Whether the test was rerun after the fix.

Do not mark skipped tests as passed. Do not fabricate coverage numbers. Do not mark the full suite green while a required suite is failing.

**Exit gate:** Required pre-Docker unit, integration, security, and static checks pass, or any remaining non-blocking exception is clearly explained and approved.

## 4. Phase 4 — Manual testing and user acceptance

After automated tests pass, prepare a human-readable manual test checklist and run the safe local scenarios that can be observed from the workstation.

The checklist must include:

1. Fresh startup and first-time setup.
2. `torq doctor` and provider status.
3. Gemini primary-provider request.
4. Simulated Gemini quota/rate failure and Groq fallback (use mocks/test mode; do not deliberately exhaust a real quota).
5. Simulated Gemini and Groq failure and Ollama fallback.
6. Explicit offline mode with network providers bypassed.
7. Provider switch visibility and preservation of conversation/task state.
8. Workspace inspection, project tree, file read, and search.
9. New-file creation in a disposable test workspace.
10. Existing-file diff/overwrite approval and approval denial.
11. Invalid task, malformed model output, missing key, unreachable provider, and cancellation behaviour.
12. CLI help, long paths, PowerShell compatibility, terminal resize, and readable error presentation.
13. Secret masking and confirmation that keys are not printed or written to Git.

For each scenario, supply preconditions, exact steps/commands, expected result, actual result, evidence location, and pass/fail status.

**Manual-testing honesty:** Antigravity may execute repeatable scripted acceptance scenarios, but it must not claim that a human manually tested the product unless the user actually performed the steps and reported the result. Clearly separate automated acceptance, agent-executed walkthrough, and user-performed manual testing.

Present the checklist to the user and pause for the user's manual-test results/sign-off before beginning Docker packaging. If a defect is reported, return to the relevant development/hardening phase, fix it, rerun impacted automated tests, and repeat the affected manual case.

## 5. Phase 5 — Docker sandbox implementation and Dockerization

Only after the manual acceptance gate, proceed to Docker. Preserve the security requirement from v3: generated or repository-provided code must never execute directly on the host. The absence of Docker during Phases 1–4 means that this execution capability remains disabled; it does not justify unsafe host execution.

Treat the following as separate but related deliverables:

### A. Disposable execution sandbox — required for code execution

Implement the Docker-backed `SandboxManager` and sandbox worker:

- One short-lived sandbox per job/run, created from a trusted, minimal image.
- Run as a non-root user.
- Read-only container root filesystem where compatible.
- Minimal, explicitly scoped writable mount for a disposable workspace snapshot/Git worktree.
- Never mount the full home directory, SSH directory, cloud credentials, `.env`, or arbitrary host paths.
- Never pass Docker socket/named pipe or privileged daemon access into the app or sandbox.
- Drop Linux capabilities; enable `no-new-privileges`; apply a restrictive seccomp profile where supported.
- Network disabled by default. If dependency installation is later required, use an explicit approved, controlled egress policy rather than unrestricted networking.
- CPU, memory, PID, disk, execution-time, and output limits.
- Timeout, cancellation, process termination, and guaranteed cleanup.
- Collect only bounded logs, test reports, and approved artifacts.
- Apply results to the original workspace only through a reviewable diff and explicit approval.

Docker containers share the host kernel and are not a complete guarantee against hostile-code escape. Document the threat boundary accurately. Evaluate stronger isolation (for example, gVisor/Kata/microVM-backed execution) before any multi-tenant hostile-code service is called production-grade.

### B. Dockerize the TORQ CODE application

- Multi-stage Dockerfile(s) with pinned dependencies and minimal base images.
- Non-root application user.
- Health checks and graceful shutdown.
- Explicit networks, resource limits, and narrowly scoped volumes.
- Runtime secret injection only; never bake `.env`, API keys, user code, or credentials into images.
- Separate trusted control application from untrusted sandbox worker.
- Do not mount the Docker socket into the application container as a shortcut; use a separately secured host-side supervisor/broker with a narrow job contract.
- Docker Compose for reproducible local integration, with clear development and production-like profiles.
- Keep Ollama as an optional host service or documented external local service; do not silently start duplicate model runtimes.
- Document build, start, stop, inspect, logs, cleanup, and reset commands.

### C. Container validation

Build from a clean state and validate:

- Reproducible image build.
- Healthy app startup and shutdown.
- Runtime secret handling.
- Provider connectivity from the trusted app only.
- Sandbox creation and per-job separation.
- Network denial by default.
- Filesystem mount boundaries.
- CPU/memory/PID/time/output restrictions.
- Timeout, cancellation, and cleanup.
- No persistence of untrusted job files between runs.

**Exit gate:** Real generated-code/test execution is enabled only after the sandbox tests pass and the trust boundary has been reviewed. The original workspace must remain untouched until an approved diff is applied.

## 6. Phase 6 — Post-Docker automated and end-to-end testing

After Dockerization, run a second test cycle. This is mandatory; pre-Docker test success does not prove the sandbox works.

- E2E coding task with actual model-directed tool selection.
- Create/modify files only in a disposable snapshot.
- Run actual tests inside the Docker sandbox.
- Feed real test output back to the model.
- Perform bounded model-directed repair attempts.
- Verify passing tests and collect an accurate diff.
- Require approval before applying the diff to the original workspace.
- Verify sandbox timeout, cancellation, network denial, resource limits, cleanup, and isolation between sequential jobs.
- Run abuse-oriented tests for traversal, unexpected mounts, secrets, excessive output, fork/process exhaustion, and attempted network access.
- Run dependency and image vulnerability scanning and generate an SBOM.

Run the manual acceptance checklist again for the Dockerized mode, including starting/stopping the app and observing sandbox job lifecycle. Record all evidence.

## 7. Phase 7 — Cloud readiness and deployment preparation

Only after the local Docker mode and post-Docker tests pass:

- Separate control plane from execution workers.
- Define authenticated API and authorisation boundaries if remote access is required.
- Keep provider API keys server-side in an appropriate secret manager.
- Keep databases and artifact storage private.
- Add audit events, health checks, metrics, logs, tracing, backup/restore and retention/deletion policies.
- Define CI/CD checks: lint/type checks, unit/integration/security/failover/sandbox tests, secret scanning, dependency scan, image scan, SBOM, and approval-gated release.
- Provide staging manifests/infrastructure-as-code and a rollback plan.
- Document network topology, IAM/service identities, quotas, data handling, and multi-user isolation if applicable.

Do not create cloud resources, run `terraform apply`, deploy, enable billing, or attach payment methods without explicit user approval and a written cost/resource review. If zero-cost operation cannot be verified, stop before provisioning and label the deployment as potentially billable. A local staging simulation is acceptable before real cloud deployment.

## 8. Phase 8 — Production-readiness review

Do not label TORQ CODE production-ready merely because it runs in Docker.

Complete a final review of:

- Threat model and security assumptions.
- Authentication/authorisation for remote access.
- Workspace and user/project isolation.
- Sandbox isolation and escape-risk limitations.
- Network egress and secret handling.
- Provider quota/cost controls.
- Data retention and deletion.
- Auditability and incident response.
- Backups and restore verification.
- Dependency, image, and software-supply-chain controls.
- Monitoring, alerting, capacity limits, and rollback.
- Operational runbook and known limitations.

If any critical issue remains, classify the system as development, local beta, or staging—not production-ready.

---

## 9. Required status reporting at every phase gate

At the end of each phase, produce a concise engineering report containing:

- Phase and gate name.
- Work completed.
- Files/modules changed.
- Commands actually executed.
- Test or validation results with counts.
- Current known defects grouped by severity.
- Security limitations and risk status.
- UX improvements completed.
- Provider/failover status without secrets.
- What is blocked and why.
- Whether the exit criteria are met.
- The next phase that is permitted to start.

Maintain a defect register and update it when issues are found or fixed. Do not hide errors, skip failed tests, downgrade severity without explanation, or mark a phase complete based on generated code alone.

## 10. Strict execution order — do not skip gates

1. Read specifications and inspect existing implementation.
2. **Local development** — complete and integrate TORQ CODE locally.
3. **Self-healing and hardening** — root-cause/fix/refine the local application and UX.
4. **Formal automated testing** — unit, integration, failover, security, and static checks for the pre-Docker scope.
5. **Manual testing** — present the checklist, collect the user's results and sign-off.
6. **Docker sandbox + application Dockerization** — implement the isolated execution boundary and reproducible container packaging.
7. **Post-Docker automated/E2E/security testing** — prove real execution and repair in the sandbox.
8. **Post-Docker manual acceptance** — verify the containerized experience.
9. **Cloud readiness and CI/CD** — prepare, but do not provision paid resources without approval.
10. **Production-readiness review** — approve only when all relevant security and operational evidence exists.

Do not jump from local development straight to deployment. Do not perform Docker packaging before the manual acceptance gate. Do not enable generated-code execution on the host while waiting for Docker. Do not claim the project has “no errors”; report verified results and zero known release-blocking defects when that is actually true.

**Begin now:** inspect the current repository and report the actual implementation state. Then continue with Phase 1 — local development — without rewriting completed work or starting Docker/cloud work prematurely.
