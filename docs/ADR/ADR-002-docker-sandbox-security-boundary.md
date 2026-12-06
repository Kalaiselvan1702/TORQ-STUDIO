# ADR-002: Docker Sandbox Security Boundary & Zero-Host Execution

## Status
Accepted

## Context
TORQ CODE operates on arbitrary codebases and executes model-directed coding tasks. Large Language Models may propose tests, validation scripts, or code modifications that contain destructive commands (e.g. `rm -rf /`, infinite loops, memory bombs, socket exploits, credential theft). Executing any model-generated code or test directly on the host development machine is an unacceptable security and stability hazard.

## Decision
1. **Strict Prohibition of Host Execution:**
   - No model-generated code or repository tests shall ever run directly on the host operating system.
   - All code execution and test execution MUST run inside disposable, hardened Docker containers (`torq-sandbox:latest`).
2. **Hardened Sandbox Constraints:**
   - `--network none`: Container network access is disabled by default to prevent data exfiltration and credential leaks.
   - Non-root User: Execution runs under `sandboxuser` (UID 1000).
   - Dropped Capabilities & No New Privileges: Prevents privilege escalation.
   - Hard Resource Limits: Container is constrained to 512MB RAM, 1.5 CPUs, and 100 PIDs.
   - Timeouts: Subprocess and container execution times out strictly (default 30-90s).
3. **Workspace Isolation via Ephemeral Snapshots:**
   - A disposable snapshot directory is generated prior to container startup.
   - Only the snapshot is mounted to the container (`/workspace:rw`).
   - The original host repository files are never mounted directly with write access during validation.
   - File modifications inside the container are reviewed via unified diff before any mutation is proposed or committed to the host workspace.
   - If the Docker daemon is unreachable, validation tools fail-safe immediately with `SandboxNotAvailableError`.

## Consequences
- Guarantees host operating system protection against rogue or compromised model scripts.
- Prevents external data exfiltration and accidental network scans.
- Imposes requirement for Docker Desktop / Docker Engine to be installed when running sandboxed validation.
