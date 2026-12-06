"""Docker Sandbox Manager for isolated, disposable execution.

Enforces least-privilege constraints:
- Non-root user (UID 1000)
- Read-only root filesystem
- Network disabled by default (--network none)
- Dropped Linux capabilities (ALL) and no-new-privileges
- CPU, memory, PID, and timeout limits
- Scoped writable mount for disposable workspace snapshot only
- Guaranteed cleanup of containers and temporary snapshots
- Zero Docker socket exposure to sandbox or application
"""

from __future__ import annotations

import asyncio
import difflib
import logging
import os
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from torq_code.errors import SandboxNotAvailableError
from torq_code.execution.contracts import (
    SandboxJobRequest,
    SandboxResult,
    SandboxStatus,
)
from torq_code.execution.process import get_async_subprocess_kwargs
from torq_code.workspace import (
    is_binary_file,
    is_excluded_dir,
    is_secret_path,
    is_symlink_or_junction,
)

logger = logging.getLogger(__name__)

DEFAULT_SANDBOX_IMAGE = "torq-sandbox:latest"
MAX_SANDBOX_OUTPUT_BYTES = 262_144  # 256 KB per stream


class DockerSandboxManager:
    """Manager for creating and monitoring disposable Docker sandboxes."""

    def __init__(self, sandbox_image: str = DEFAULT_SANDBOX_IMAGE) -> None:
        self.sandbox_image = sandbox_image

    async def is_docker_available(self) -> bool:
        """Check if Docker daemon is running and an approved non-root sandbox image is ready."""
        try:
            from torq_code.execution.docker_manager import DockerHealthManager

            health_mgr = DockerHealthManager.get_instance(self.sandbox_image)
            health = await health_mgr.check_health()
            if health.get("running") and health.get("status") == "image_missing":
                ensured = await health_mgr.ensure_sandbox_image(auto_build=True)
                if ensured.get("valid"):
                    health = await health_mgr.check_health(force_refresh=True)
            return bool(health.get("available"))
        except Exception:
            return False

    def build_docker_run_command(
        self,
        *,
        docker_bin: str,
        container_name: str,
        image: str,
        snapshot_dir: Path,
        request: SandboxJobRequest,
    ) -> list[str]:
        """Build hardened, least-privilege `docker run` CLI arguments."""
        docker_cmd: list[str] = [
            docker_bin, "run",
            "--rm",
            "--name", container_name,
            "--label", "torq.sandbox=true",
            "--read-only",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--user", "1000:1000",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777",
            "--network", "none" if request.network_disabled else "bridge",
            "--memory", request.memory_limit,
            "--memory-swap", request.memory_limit,
            f"--cpus={request.cpus_limit}",
            f"--pids-limit={request.pids_limit}",
            "-v", f"{snapshot_dir}:/workspace:rw",
            "-w", "/workspace",
        ]

        env_vars = dict(request.environment_variables)
        env_vars.setdefault("PYTHONPATH", "/workspace")
        env_vars.setdefault("TMPDIR", "/tmp")
        env_vars.setdefault("HOME", "/tmp")

        for k, v in env_vars.items():
            docker_cmd.extend(["-e", f"{k}={v}"])

        docker_cmd.append(image)
        docker_cmd.extend(request.command)
        return docker_cmd

    @staticmethod
    async def _force_remove_container(docker_bin: str, container_name: str) -> None:
        """Forcefully kill and remove a named container so timed-out/cancelled jobs never orphan."""
        try:
            async_kwargs = get_async_subprocess_kwargs()
            rm_proc = await asyncio.create_subprocess_exec(
                docker_bin, "rm", "-f", container_name,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **async_kwargs,
            )
            await asyncio.wait_for(rm_proc.communicate(), timeout=5.0)
        except Exception as e:
            logger.debug("Container cleanup for %s finished/ignored: %s", container_name, e)

    @staticmethod
    def _truncate_stream(raw: bytes, max_bytes: int = MAX_SANDBOX_OUTPUT_BYTES) -> tuple[str, bool]:
        """Decode container output stream while capping memory/context growth."""
        truncated = len(raw) > max_bytes
        if truncated:
            raw = raw[:max_bytes]
        text = raw.decode("utf-8", errors="replace")
        if truncated:
            text += "\n... [output truncated]"
        return text, truncated

    def create_workspace_snapshot(self, workspace_root: str) -> Path:
        """Create an ephemeral snapshot of the workspace, excluding secrets, binaries, and symlinks."""
        src_root = Path(workspace_root).resolve()
        temp_dir = Path(tempfile.mkdtemp(prefix="torq_sandbox_"))

        for root, dirs, files in os.walk(src_root, followlinks=False):
            # Prune excluded directories and symlinks/junctions
            dirs[:] = [
                d for d in dirs
                if not is_excluded_dir(d) and not is_symlink_or_junction(Path(root) / d)
            ]

            rel_root = Path(root).relative_to(src_root)
            dest_dir = temp_dir / rel_root
            dest_dir.mkdir(parents=True, exist_ok=True)

            for f in files:
                file_path = Path(root) / f
                # Skip symlinks/junctions, secrets, and raw binaries
                if is_symlink_or_junction(file_path) or is_secret_path(file_path) or is_binary_file(file_path):
                    continue
                shutil.copy2(file_path, dest_dir / f)

        return temp_dir

    def calculate_snapshot_diff(self, original_root: Path, snapshot_root: Path) -> str:
        """Calculate unified diff between the original workspace and the modified snapshot."""
        diff_lines: list[str] = []
        snap_base = snapshot_root.resolve()
        orig_base = original_root.resolve()
        max_diff_bytes = 256 * 1024

        for root, dirs, files in os.walk(snapshot_root, followlinks=False):
            dirs[:] = [
                d for d in dirs
                if not is_excluded_dir(d) and not is_symlink_or_junction(Path(root) / d)
            ]
            rel_root = Path(root).relative_to(snapshot_root)
            for f in files:
                snap_file = Path(root) / f
                if is_symlink_or_junction(snap_file) or is_secret_path(snap_file) or is_binary_file(snap_file):
                    continue
                try:
                    snap_resolved = snap_file.resolve()
                    snap_resolved.relative_to(snap_base)
                    if snap_file.stat().st_size > max_diff_bytes:
                        continue
                except (ValueError, OSError):
                    continue

                orig_file = original_root / rel_root / f
                rel_path = str(rel_root / f).replace("\\", "/")

                if not orig_file.exists():
                    # Brand new file created in sandbox
                    new_text = snap_file.read_text(encoding="utf-8", errors="replace")
                    diff_lines.append(f"--- /dev/null\n+++ b/{rel_path}\n@@ -0,0 +1 @@\n+{new_text}")
                else:
                    if is_symlink_or_junction(orig_file) or is_secret_path(orig_file) or is_binary_file(orig_file):
                        continue
                    try:
                        orig_file.resolve().relative_to(orig_base)
                        if orig_file.stat().st_size > max_diff_bytes:
                            continue
                    except (ValueError, OSError):
                        continue
                    orig_text = orig_file.read_text(encoding="utf-8", errors="replace")
                    snap_text = snap_file.read_text(encoding="utf-8", errors="replace")
                    if orig_text != snap_text:
                        u_diff = difflib.unified_diff(
                            orig_text.splitlines(keepends=True),
                            snap_text.splitlines(keepends=True),
                            fromfile=f"a/{rel_path}",
                            tofile=f"b/{rel_path}",
                        )
                        diff_lines.extend(u_diff)

        return "".join(diff_lines)

    async def execute_job(self, request: SandboxJobRequest) -> SandboxResult:
        """Execute a command inside an ephemeral disposable Docker container.

        Enforces all security bounds:
        - Network denial (--network none)
        - Memory and CPU limits
        - Non-root user
        - Disposable snapshot cleanup
        """
        if not await self.is_docker_available():
            raise SandboxNotAvailableError(
                "Docker daemon is not running or unreachable. "
                "Ensure Docker Desktop is running before executing sandboxed code."
            )

        from torq_code.execution.docker_manager import DockerHealthManager
        health_mgr = DockerHealthManager.get_instance(self.sandbox_image)
        health = await health_mgr.check_health()
        docker_bin = DockerHealthManager.find_docker_executable() or "docker"

        if not health.get("available"):
            if health.get("running"):
                ensured = await health_mgr.ensure_sandbox_image(auto_build=True)
                if not ensured.get("valid"):
                    raise SandboxNotAvailableError(
                        str(ensured.get("reason") or f"Sandbox image '{self.sandbox_image}' failed validation.")
                    )
                effective_image = str(ensured.get("image") or self.sandbox_image)
            else:
                raise SandboxNotAvailableError(
                    str(health.get("message") or f"Sandbox image '{self.sandbox_image}' is not available.")
                )
        else:
            effective_image = str(health.get("image") or self.sandbox_image)

        orig_root = Path(request.workspace_root).resolve()
        snapshot_dir = self.create_workspace_snapshot(str(orig_root))
        container_name = f"torq-sbx-{uuid.uuid4().hex[:12]}"
        container_started = False

        start_time = time.monotonic()
        try:
            docker_cmd = self.build_docker_run_command(
                docker_bin=docker_bin,
                container_name=container_name,
                image=effective_image,
                snapshot_dir=snapshot_dir,
                request=request,
            )

            logger.info("Spawning hardened sandbox container %s (%s)", container_name, effective_image)

            async_kwargs = get_async_subprocess_kwargs()
            proc = await asyncio.create_subprocess_exec(
                *docker_cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **async_kwargs,
            )
            container_started = True

            try:
                stdout_data, stderr_data = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=float(request.timeout_seconds),
                )
                timed_out = False
            except asyncio.TimeoutError:
                timed_out = True
                try:
                    proc.kill()
                except Exception:
                    pass
                await self._force_remove_container(docker_bin, container_name)
                try:
                    partial_out, partial_err = await asyncio.wait_for(proc.communicate(), timeout=2.0)
                except Exception:
                    partial_out, partial_err = b"", b""
                stdout_data = partial_out
                stderr_data = partial_err or b"Execution timed out and container was forcefully terminated."
            except asyncio.CancelledError:
                try:
                    proc.kill()
                except Exception:
                    pass
                await self._force_remove_container(docker_bin, container_name)
                raise

            duration_ms = (time.monotonic() - start_time) * 1000
            stdout_str, out_trunc = self._truncate_stream(stdout_data)
            stderr_str, err_trunc = self._truncate_stream(stderr_data)

            exit_code = 124 if timed_out else proc.returncode
            oom_killed = (not timed_out) and exit_code == 137

            if timed_out:
                status = SandboxStatus.TIMEOUT
            elif oom_killed:
                status = SandboxStatus.OOM_KILLED
            elif exit_code == 0:
                status = SandboxStatus.SUCCESS
            else:
                status = SandboxStatus.FAILED

            diff = self.calculate_snapshot_diff(orig_root, snapshot_dir)

            return SandboxResult(
                status=status,
                exit_code=exit_code,
                stdout=stdout_str,
                stderr=stderr_str,
                duration_ms=duration_ms,
                timed_out=timed_out,
                oom_killed=oom_killed,
                truncated=out_trunc or err_trunc,
                diff=diff if diff else None,
            )

        finally:
            if container_started:
                try:
                    await asyncio.shield(self._force_remove_container(docker_bin, container_name))
                except Exception:
                    pass
            try:
                shutil.rmtree(snapshot_dir, ignore_errors=True)
            except Exception as e:
                logger.warning("Failed to clean up sandbox snapshot %s: %s", snapshot_dir, e)
