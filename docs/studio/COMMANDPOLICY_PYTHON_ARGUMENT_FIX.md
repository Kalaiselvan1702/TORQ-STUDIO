# TORQ STUDIO — CommandPolicy Python Argument Parsing & Developer Execution Fix

## 1. Incident Summary

- **Project:** Campus Study Planner — Clean Run (`proj-430cee1905`)
- **Workspace:** `E:\Aiver\TORQ-E2E-STUDY-PLANNER`
- **Workflow ID:** `wf-sdlc-c30fb46663`
- **Stage:** `implementation` (`Scheduled Sequential Development`)
- **Failed Work Item:** `wi-task-006-840443` (`TASK-006: Construct Semantic HTML5 and Responsive CSS Layout`, execution `exec-c2a3ca7a61b5`)
- **Preceding Completed Tasks Preserved:** `TASK-001` (`wi-task-001-76f8b4`, `succeeded`) and `TASK-003` (`wi-task-003-6f6eab`, `succeeded`), plus approved Stages 1–3 (`requirements_analysis`, `solution_architecture`, `engineering_planning`).

## 2. Root Cause Analysis

Inspection of `src/torq_studio/development/command_policy.py`, `src/torq_code/execution/sandbox.py`, and execution artifacts (`art-1236f9ab01`, `art-6ec3e3f5c7`) established three coupled defects:

1. **Unconditional Substring Scan on All Argv Entries (`CommandPolicy._validate_single_arg`):**
   - `CommandPolicy` previously checked every entry in `request.arguments` with a flat substring test:
     `any(meta in arg for meta in (";", "&&", "||", "|", ">", "<", "`", "$(", "\n", "\r", "\x00"))`.
   - When the Developer Agent emitted a valid read-only Python check:
     `import pathlib, sys; idx=pathlib.Path('static/index.html'); css=pathlib.Path('static/css/style.css'); print('index exists', idx.exists()); print('css exists', css.exists()); print('overdue in css', 'overdue' in css.read_text());`
     the Python semicolons separating statements inside a single OS `argv` element were misclassified as shell command chaining separators (`"Shell operator/chaining token forbidden in argument ..."`).
2. **Blanket Rejection of `python -c` Without AST Inspection:**
   - Even if `_validate_single_arg` had passed, `CommandPolicy._validate_executable_semantics` unconditionally blocked any `python` invocation with `-c` instead of distinguishing dangerous OS/shell primitives (`import os; os.system('id')`, `subprocess`, `eval`, `exec`, file writes) from safe read-only stdlib inspection checks.
   - Note that `DockerSandboxManager.build_docker_run_command` never passes arguments through `/bin/sh` or `cmd.exe` — it passes `[executable, *arguments]` directly via `asyncio.create_subprocess_exec` to `docker run ... <image> python -c <code>`.
3. **Premature Stage Termination on Non-Malicious Command Formatting Errors:**
   - `ValidationRunner` treated every `CommandPolicyError` other than timeout mismatch as `security_violation=True`, causing `DeveloperExecutionManager` to immediately roll back valid changesets (`snap_TASK-006_de9ee180` -> `rbk-f28beaa898`) and fail all of Stage 4 on attempt 0 instead of returning actionable formatting guidance to bounded self-correction.

## 3. Parser & Execution Contract Changes

1. **`src/torq_studio/development/command_policy.py`:**
   - Added `find_active_shell_operator` (character-level single/double quote and escape aware metacharacter detection) and `parse_shell_aware_args` (`shlex.split` tokenizer rejecting unmatched quotes).
   - Added deterministic AST security validation via `validate_safe_python_inline_code` for bounded `python -c <code>` argv payloads (`allow_inline_python: bool = True`):
     - Permits read-only inspection stdlib modules (`pathlib`, `sys`, `json`, `re`, `tomllib`, `ast`, `sqlite3`, `html`, `unittest`, `typing`, `collections`, `itertools`, `functools`, `math`, `datetime`, `difflib`, `hashlib`, `csv`) and read-only file reads (`Path.read_text`, `open(..., 'r')`).
     - Rejects unsafe/OS modules (`os`, `subprocess`, `shutil`, `socket`, `ctypes`, `importlib`, `builtins`, `urllib`, `requests`, `httpx`), dynamic code evaluation (`eval`, `exec`, `compile`, `__import__`), dunder attributes (`__*`), write/delete filesystem calls (`write_text`, `unlink`, `rmtree`, `open(..., 'w'/'a'/'x'/'+')`), secret patterns, traversal (`..`), and host absolute paths.
   - Added `recoverable_command_format` detection when `python` receives inline Python code omitting the `-c` flag so Developer Agent receives explicit argv correction instructions.
2. **`src/torq_studio/development/validation_runner.py` & `src/torq_studio/development/execution_manager.py`:**
   - Added `recoverable_policy_violation` classification for non-malicious formatting/syntax/module policy errors (`recoverable_command_format`, `recoverable_python_syntax`, `disallowed python module`, `ruff --fix blocked`, etc.) while keeping shell chaining, OS/shell executables, secrets, traversals, `pip`/`npm install`, and unsafe `python -c` calls strictly `security_violation=True`.
   - Fed recoverable formatting errors into the bounded correction loop prior to terminating the task.
3. **`src/torq_studio/agents/developer/prompts.py` & `src/torq_studio/agents/developer/agent.py`:**
   - Updated the Developer Agent system prompt and task guidance to document shell-free structured `argv` execution in Docker, read-only `python -c` constraints, script execution, and prohibited shell operators.

## 4. Security Controls Preserved

- No shell (`sh -c`, `bash -c`, `powershell`, `cmd.exe`) is ever permitted or invoked by `SandboxRunner` or `DockerSandboxManager`.
- Unquoted shell metacharacters (`;`, `&&`, `||`, `|`, `>`, `<`, `` ` ``, `$(`, `\n`, `\r`, `\x00`) remain blocked across all non-code CLI arguments (`pytest`, `ruff`, `mypy`, `npm`, `npx`, `git`, `python -m ...`).
- `python -c "import os; os.system('id')"` and any unsafe import/mutation remain fail-closed blocked (`CommandPolicyError` + `security_violation=True`).
- Docker `--network none`, `--read-only`, `--cap-drop ALL`, `--user 1000:1000`, `PathGuard`, `SnapshotManager` rollback, timeout caps (`120s` default / `300s` extended), and secret scrubbing remain enforced.

## 5. Files Modified

- `src/torq_studio/development/command_policy.py`
- `src/torq_studio/development/validation_runner.py`
- `src/torq_studio/development/execution_manager.py`
- `src/torq_studio/agents/developer/prompts.py`
- `src/torq_studio/agents/developer/agent.py`
- `tests/unit/test_command_policy_python_args.py` (20 new regression tests)
- `tests/integration/test_command_policy_docker_execution.py` (live Docker verification)

## 6. Verification Evidence

- **Mocked / Unit & Integration Suites:** Covered 20 new regression tests in `tests/unit/test_command_policy_python_args.py` alongside `tests/unit/test_command_policy.py`, `tests/unit/test_developer_execution_manager.py`, `tests/unit/test_developer_timeout_policy_remediation.py`, `tests/unit/test_sandbox_runner.py`, and `tests/integration/test_stage4_developer_remediation_suite.py`.
- **Live Docker Sandbox Execution (`tests/integration/test_command_policy_docker_execution.py` & `tests/integration/test_developer_workspace_isolation.py`):** Executed the exact `wf-sdlc-c30fb46663` Python inspection command (`['python', '-c', "import pathlib, sys; ..."]`) and workspace `.py` script inside real disposable `torq-sandbox:latest` containers (`exit_code=0`, stdout verified `"index exists True"`, `"css exists True"`, `"overdue in css True"`), while confirming shell injection payloads fail closed in `CommandPolicy` before container launch.

## 7. Safe Retry Procedure for `wf-sdlc-c30fb46663`

1. Stages 1–3 (`requirements_analysis`, `solution_architecture`, `engineering_planning`) and completed tasks `TASK-001` (`wi-task-001-76f8b4`) and `TASK-003` (`wi-task-003-6f6eab`) remain intact.
2. Failed `TASK-006` (`wi-task-006-840443`) already rolled back its partial workspace files cleanly via `rbk-f28beaa898` (`snap_TASK-006_de9ee180`), and `retry_count=0`, `manual_retry_count=0` are preserved.
3. Operator can inspect `GET /api/workflows/wf-sdlc-c30fb46663/stages/implementation/retry-preflight` (`automatic_retry_available=true`) and trigger bounded retry (`retry_failed_stage`) from the Workbench UI to resume Stage 4 from `TASK-006` cleanly without losing completed work.
