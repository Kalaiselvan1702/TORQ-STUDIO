"""Isolated Docker sandbox adapter built on inherited DockerSandboxManager."""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import sys
import time
import uuid
from typing import TYPE_CHECKING, Any

from torq_code.errors import SandboxNotAvailableError
from torq_code.execution.contracts import SandboxJobRequest, SandboxStatus
from torq_code.execution.docker_manager import DockerHealthManager
from torq_code.execution.process import get_async_subprocess_kwargs
from torq_code.execution.sandbox import DEFAULT_SANDBOX_IMAGE, DockerSandboxManager
from torq_studio.development.contracts import (
    CommandExecutionResult,
    StructuredCommandRequest,
    utc_now,
)

if TYPE_CHECKING:
    from torq_studio.development.command_policy import CommandPolicy
    from torq_studio.development.path_guard import PathGuard

# Strict explicit container env allowlist — ZERO host os.environ values forwarded
_DEFAULT_SANDBOX_ENV: dict[str, str] = {
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONUNBUFFERED": "1",
    "CI": "true",
    "PYTHONPATH": "/workspace",
    "TMPDIR": "/tmp",  # noqa: S108
    "HOME": "/tmp",  # noqa: S108
}


class SandboxRunner:
    """Executes policy-validated commands exclusively inside disposable Docker containers."""

    def __init__(
        self,
        command_policy: CommandPolicy,
        path_guard: PathGuard,
        *,
        sandbox_manager: DockerSandboxManager | None = None,
        sandbox_image: str = DEFAULT_SANDBOX_IMAGE,
        memory_limit: str = "512m",
        cpus_limit: float = 1.0,
        pids_limit: int = 100,
    ) -> None:
        self.command_policy = command_policy
        self.path_guard = path_guard
        self.sandbox = sandbox_manager or DockerSandboxManager(sandbox_image=sandbox_image)
        self.memory_limit = memory_limit
        self.cpus_limit = cpus_limit
        self.pids_limit = pids_limit

    async def is_available(self) -> bool:
        """Check whether Docker daemon and validated non-root sandbox image are ready."""
        return await self.sandbox.is_docker_available()

    @staticmethod
    def safe_environment(extra_allowed: dict[str, str] | None = None) -> dict[str, str]:
        """Build a secret-free allowlisted environment map without host env leakage."""
        env = dict(_DEFAULT_SANDBOX_ENV)
        safe_extra_keys = {"PYTEST_ADDOPTS", "MYPY_CACHE_DIR", "RUFF_CACHE_DIR"}
        if extra_allowed:
            for k, v in extra_allowed.items():
                if k in safe_extra_keys and "\x00" not in v:
                    env[k] = v
        return env

    def probe_isolation_capabilities(self) -> dict[str, Any]:
        """Report enforced sandbox flags and honest platform isolation boundaries."""
        caps: dict[str, Any] = {
            "platform": sys.platform,
            "network_disabled": not self.command_policy.allow_network,
            "read_only_root_fs": True,
            "cap_drop_all": True,
            "no_new_privileges": True,
            "non_root_uid_gid": "1000:1000",
            "memory_limit": self.memory_limit,
            "cpus_limit": self.cpus_limit,
            "pids_limit": self.pids_limit,
            "docker_socket_mounted": False,
            "host_home_mounted": False,
            "host_env_forwarded": False,
            "limitations": [],
        }
        if sys.platform == "win32":
            caps["limitations"].append(
                "Docker Desktop Windows bind mounts expose snapshot copy via 9p/virtiofs; "
                "POSIX mode bits inside container are emulated over NTFS snapshot copy."
            )
        return caps

    def build_sandbox_job(
        self,
        executable: str,
        arguments: list[str],
        *,
        timeout_seconds: int,
    ) -> SandboxJobRequest:
        """Create an isolated ``SandboxJobRequest`` targeting ONLY the authorized workspace."""
        return SandboxJobRequest(
            command=[executable, *arguments],
            workspace_root=str(self.path_guard.root),
            timeout_seconds=timeout_seconds,
            memory_limit=self.memory_limit,
            cpus_limit=self.cpus_limit,
            pids_limit=self.pids_limit,
            network_disabled=not self.command_policy.allow_network,
            environment_variables=self.safe_environment(),
        )

    async def execute_command(
        self,
        request: StructuredCommandRequest,
    ) -> CommandExecutionResult:
        """Validate command through ``CommandPolicy`` and run inside Docker sandbox."""
        exe, args, rel_cwd = self.command_policy.validate_request(request, self.path_guard)
        started_at = utc_now()
        job = self.build_sandbox_job(exe, args, timeout_seconds=request.timeout_seconds)

        sandbox_id = f"sbx-{uuid.uuid4().hex[:10]}"
        if rel_cwd == ".":
            res = await self.sandbox.execute_job(job)
        else:
            res = await self._execute_in_subdir(job, rel_cwd, sandbox_id=sandbox_id)

        completed_at = utc_now()
        return CommandExecutionResult(
            command_id=request.command_id,
            executable=exe,
            sanitized_arguments=args,
            working_directory=rel_cwd,
            exit_code=res.exit_code,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=max(0.0, res.duration_ms),
            stdout=res.stdout,
            stderr=res.stderr,
            timed_out=res.timed_out,
            oom_killed=res.oom_killed,
            truncated=res.truncated,
            sandbox_id=sandbox_id,
            related_task_id=request.related_task_id,
            validation_passed=res.status == SandboxStatus.SUCCESS and res.exit_code == 0,
        )

    async def _execute_in_subdir(
        self,
        request: SandboxJobRequest,
        rel_cwd: str,
        *,
        sandbox_id: str,
    ) -> Any:
        """Reuse DockerSandboxManager primitives with explicit ``-w /workspace/<rel_cwd>``."""
        from torq_code.execution.contracts import SandboxResult

        if not await self.sandbox.is_docker_available():
            raise SandboxNotAvailableError(
                "Docker daemon is not running or unreachable. Host execution is blocked."
            )
        health_mgr = DockerHealthManager.get_instance(self.sandbox.sandbox_image)
        health = await health_mgr.check_health()
        docker_bin = DockerHealthManager.find_docker_executable() or "docker"
        effective_image = str(health.get("image") or self.sandbox.sandbox_image)

        snapshot_dir = self.sandbox.create_workspace_snapshot(request.workspace_root)
        container_name = f"torq-{sandbox_id}"
        started = False
        t0 = time.monotonic()
        try:
            cmd = self.sandbox.build_docker_run_command(
                docker_bin=docker_bin,
                container_name=container_name,
                image=effective_image,
                snapshot_dir=snapshot_dir,
                request=request,
            )
            # Replace '-w /workspace' with verified subdir '/workspace/<rel_cwd>'
            w_idx = cmd.index("-w")
            cmd[w_idx + 1] = f"/workspace/{rel_cwd}"

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **get_async_subprocess_kwargs(),
            )
            started = True
            try:
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=float(request.timeout_seconds),
                )
                timed_out = False
            except TimeoutError:
                timed_out = True
                proc.kill()
                await self.sandbox._force_remove_container(docker_bin, container_name)
                stdout_b, stderr_b = b"", b"Execution timed out in sandbox."
            except asyncio.CancelledError:
                with contextlib.suppress(Exception):
                    proc.kill()
                await self.sandbox._force_remove_container(docker_bin, container_name)
                raise

            duration_ms = (time.monotonic() - t0) * 1000.0
            stdout_s, out_t = self.sandbox._truncate_stream(stdout_b)
            stderr_s, err_t = self.sandbox._truncate_stream(stderr_b)
            exit_code = 124 if timed_out else proc.returncode
            oom_killed = (not timed_out) and exit_code == 137
            status = (
                SandboxStatus.TIMEOUT
                if timed_out
                else (
                    SandboxStatus.OOM_KILLED
                    if oom_killed
                    else (SandboxStatus.SUCCESS if exit_code == 0 else SandboxStatus.FAILED)
                )
            )
            return SandboxResult(
                status=status,
                exit_code=exit_code,
                stdout=stdout_s,
                stderr=stderr_s,
                duration_ms=duration_ms,
                timed_out=timed_out,
                oom_killed=oom_killed,
                truncated=out_t or err_t,
            )
        finally:
            if started:
                await asyncio.shield(
                    self.sandbox._force_remove_container(docker_bin, container_name)
                )
            shutil.rmtree(snapshot_dir, ignore_errors=True)


__all__ = ["SandboxRunner"]
