"""Docker Health and Runtime Manager for TORQ CODE Sandbox.

Provides proactive detection, health checks, context management, image verification,
and graceful background startup for Docker Desktop on Windows.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Optional

from torq_code.execution.process import popen_safe, run_async_command_safe, run_command_safe

logger = logging.getLogger(__name__)

DEFAULT_SANDBOX_IMAGE = "torq-sandbox:latest"
_ALLOWED_NON_ROOT_USERS = {"sandboxuser", "1000", "1000:1000"}


class DockerHealthManager:
    """Manages Docker engine availability, context health, and sandbox images."""

    _instance: Optional["DockerHealthManager"] = None

    def __init__(self, sandbox_image: str = DEFAULT_SANDBOX_IMAGE) -> None:
        self.sandbox_image = sandbox_image
        self._last_status: Optional[dict[str, Any]] = None
        self._last_check_time: float = 0.0
        self._cache_duration_sec: float = 5.0
        self._last_context_check_time: float = 0.0
        self._is_starting: bool = False
        self._lock = asyncio.Lock()

    @classmethod
    def get_instance(cls, sandbox_image: str = DEFAULT_SANDBOX_IMAGE) -> "DockerHealthManager":
        if cls._instance is None:
            cls._instance = cls(sandbox_image=sandbox_image)
        return cls._instance

    @staticmethod
    def find_docker_executable() -> Optional[str]:
        """Locate the docker CLI executable on system PATH or known paths."""
        on_path = shutil.which("docker")
        if on_path and Path(on_path).is_file():
            return on_path

        if sys.platform == "win32":
            candidates = [
                Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "DockerDesktop" / "resources" / "bin" / "docker.exe",
                Path(os.environ.get("ProgramFiles", "C:\\Program Files")) / "Docker" / "Docker" / "resources" / "bin" / "docker.exe",
                Path(os.environ.get("ProgramW6432", "C:\\Program Files")) / "Docker" / "Docker" / "resources" / "bin" / "docker.exe",
            ]
            for c in candidates:
                if c.is_file():
                    return str(c)
        return None

    @staticmethod
    def find_docker_desktop_executable() -> Optional[str]:
        """Locate the Docker Desktop application executable on Windows."""
        if sys.platform != "win32":
            return None

        candidates = [
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "DockerDesktop" / "Docker Desktop.exe",
            Path(os.environ.get("ProgramFiles", "C:\\Program Files")) / "Docker" / "Docker" / "Docker Desktop.exe",
            Path(os.environ.get("ProgramW6432", "C:\\Program Files")) / "Docker" / "Docker" / "Docker Desktop.exe",
        ]
        for c in candidates:
            if c.is_file():
                return str(c)
        return None

    def is_engine_reachable_sync(self) -> bool:
        """Synchronous check if Docker Engine is responding via Docker Python SDK."""
        try:
            import docker
            client = docker.from_env(timeout=2)
            return bool(client.ping())
        except Exception:
            return False

    def ensure_default_context_sync(self) -> bool:
        """Ensure active Docker context points to a working engine on Windows.

        If desktop-linux is pointing to an inactive pipe, switches to default context.
        Caches context health for 60 seconds to avoid redundant process spawning.
        """
        now = time.monotonic()
        if self._last_context_check_time and (now - self._last_context_check_time < 60.0):
            return True

        docker_bin = self.find_docker_executable() or "docker"
        try:
            # Check current context
            res = run_command_safe([docker_bin, "context", "show"], timeout=3.0)
            current_context = res.stdout.strip()

            # Test if docker info works on current context
            info_res = run_command_safe([docker_bin, "info"], timeout=4.0)
            if info_res.returncode == 0:
                self._last_context_check_time = now
                return True

            # If current context failed, test if default context works
            if current_context != "default":
                default_res = run_command_safe([docker_bin, "--context", "default", "info"], timeout=4.0)
                if default_res.returncode == 0:
                    run_command_safe([docker_bin, "context", "use", "default"], timeout=3.0)
                    logger.info("Auto-switched Docker CLI context to 'default'")
                    self._last_context_check_time = now
                    return True
        except Exception as e:
            logger.debug("Failed context check: %s", e)
        return False

    @staticmethod
    def _find_sandbox_dockerfile() -> Optional[Path]:
        """Locate packaged or verified-source sandbox.Dockerfile without trusting CWD."""
        packaged_df = Path(__file__).resolve().with_name("sandbox.Dockerfile")
        if packaged_df.is_file():
            return packaged_df

        try:
            from importlib import resources

            res_file = resources.files("torq_code.execution").joinpath("sandbox.Dockerfile")
            if res_file.is_file():
                return Path(str(res_file))
        except Exception:
            pass

        # Only check source tree's docker/ if running directly out of a verified source checkout
        pkg_root = Path(__file__).resolve().parents[3]
        if (pkg_root / "pyproject.toml").is_file() and (pkg_root / "src" / "torq_code").is_dir():
            source_df = pkg_root / "docker" / "sandbox.Dockerfile"
            if source_df.is_file():
                return source_df
        return None

    @staticmethod
    def validate_image_security(image_attrs: dict[str, Any]) -> tuple[bool, str]:
        """Verify that a Docker sandbox image configures an unprivileged non-root user."""
        config = image_attrs.get("Config") or {}
        user = str(config.get("User") or "").strip()
        if not user or user in ("0", "root", "0:0") or user.startswith("root:"):
            return False, f"Sandbox image configures insecure root/default user ({user or '<empty>'})."
        return True, f"Validated non-root user '{user}'"

    def ensure_sandbox_image_sync(self, auto_build: bool = True) -> dict[str, Any]:
        """Validate target sandbox image or build it from docker/sandbox.Dockerfile. Never falls back to root."""
        try:
            import docker

            client = docker.from_env(timeout=5)
        except Exception as e:
            return {"valid": False, "image": self.sandbox_image, "reason": f"Docker client unavailable: {e}"}

        def _inspect_target() -> Optional[dict[str, Any]]:
            try:
                img = client.images.get(self.sandbox_image)
                return img.attrs or {}
            except Exception:
                return None

        attrs = _inspect_target()
        if attrs is None and auto_build:
            dockerfile = self._find_sandbox_dockerfile()
            if dockerfile is not None:
                docker_bin = self.find_docker_executable() or "docker"
                logger.info("Building approved sandbox image '%s' from %s", self.sandbox_image, dockerfile)
                res = run_command_safe(
                    [docker_bin, "build", "-f", str(dockerfile), "-t", self.sandbox_image, str(dockerfile.parent)],
                    timeout=180.0,
                )
                if res.returncode == 0:
                    attrs = _inspect_target()
                else:
                    return {
                        "valid": False,
                        "image": self.sandbox_image,
                        "reason": f"Failed to build '{self.sandbox_image}': {(res.stderr or res.stdout).strip()}",
                    }

        if attrs is None:
            return {
                "valid": False,
                "image": self.sandbox_image,
                "reason": f"Approved sandbox image '{self.sandbox_image}' not found (fail-closed; no root fallback).",
            }

        is_valid, reason = self.validate_image_security(attrs)
        return {"valid": is_valid, "image": self.sandbox_image, "reason": reason}

    async def ensure_sandbox_image(self, auto_build: bool = True) -> dict[str, Any]:
        """Async wrapper around ensure_sandbox_image_sync."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, lambda: self.ensure_sandbox_image_sync(auto_build=auto_build))

    async def check_health(self, force_refresh: bool = False) -> dict[str, Any]:
        """Perform comprehensive health check of Docker environment."""
        now = time.monotonic()
        if not force_refresh and self._last_status and (now - self._last_check_time < self._cache_duration_sec):
            return self._last_status

        docker_exe = self.find_docker_executable()
        desktop_exe = self.find_docker_desktop_executable()

        if not docker_exe and not desktop_exe:
            status = {
                "status": "not_installed",
                "available": False,
                "installed": False,
                "running": False,
                "engine_version": None,
                "image": self.sandbox_image,
                "image_available": False,
                "message": "Docker is not installed on this system.",
                "instruction": "Install Docker Desktop from https://www.docker.com/products/docker-desktop",
            }
            self._last_status = status
            self._last_check_time = now
            return status

        # Check if engine is reachable
        loop = asyncio.get_running_loop()
        engine_running = await loop.run_in_executor(None, self.is_engine_reachable_sync)

        # Context health check
        if engine_running:
            await loop.run_in_executor(None, self.ensure_default_context_sync)

        if not engine_running:
            status = {
                "status": "starting" if self._is_starting else "not_running",
                "available": False,
                "installed": True,
                "running": False,
                "engine_version": None,
                "image": self.sandbox_image,
                "image_available": False,
                "desktop_installed": bool(desktop_exe),
                "message": "Docker Desktop is starting..." if self._is_starting else "Docker Desktop is stopped.",
                "instruction": "Start Docker Desktop to enable isolated sandbox testing.",
            }
            self._last_status = status
            self._last_check_time = now
            return status

        # Engine is running, query version & validate approved non-root sandbox image (fail closed: no root fallback)
        engine_version: Optional[str] = None
        image_exists = False
        image_valid = False
        validation_reason = f"Sandbox image '{self.sandbox_image}' not found."
        try:
            import docker
            client = docker.from_env(timeout=3)
            ver_info = client.version()
            engine_version = ver_info.get("Version")

            try:
                img = client.images.get(self.sandbox_image)
                image_exists = True
                image_valid, validation_reason = self.validate_image_security(img.attrs or {})
            except Exception:
                image_exists = False
        except Exception:
            engine_version = "available"

        sandbox_ready = image_exists and image_valid
        status = {
            "status": "ready" if sandbox_ready else ("image_insecure" if image_exists else "image_missing"),
            "available": sandbox_ready,
            "installed": True,
            "running": True,
            "engine_version": engine_version,
            "image": self.sandbox_image,
            "image_available": sandbox_ready,
            "message": (
                "Docker Sandbox operational"
                if sandbox_ready
                else validation_reason
            ),
            "instruction": (
                "Sandbox ready for pytest and python compilation"
                if sandbox_ready
                else "Build hardened non-root image via 'docker build -f docker/sandbox.Dockerfile -t torq-sandbox:latest docker/'."
            ),
        }

        self._last_status = status
        self._last_check_time = now
        return status

    async def try_start_docker_desktop(self, wait_seconds: float = 40.0) -> bool:
        """Attempt safe, non-blocking startup of Docker Desktop if installed but stopped."""
        desktop_exe = self.find_docker_desktop_executable()
        if not desktop_exe or not Path(desktop_exe).is_file():
            logger.warning("Docker Desktop executable not found for auto-start.")
            return False

        if self.is_engine_reachable_sync():
            return True

        async with self._lock:
            if self._is_starting:
                return False
            self._is_starting = True

        try:
            logger.info("Attempting background startup of Docker Desktop: %s", desktop_exe)
            popen_safe([desktop_exe], detached=True, gui=True)

            # Poll for engine readiness
            start_t = time.monotonic()
            loop = asyncio.get_running_loop()
            while time.monotonic() - start_t < wait_seconds:
                await asyncio.sleep(2.5)
                reachable = await loop.run_in_executor(None, self.is_engine_reachable_sync)
                if reachable:
                    await loop.run_in_executor(None, self.ensure_default_context_sync)
                    logger.info("Docker Desktop started successfully and is ready.")
                    return True

            logger.warning("Docker Desktop did not become ready within %s seconds.", wait_seconds)
            return False
        except Exception as e:
            logger.error("Failed to start Docker Desktop: %s", e)
            return False
        finally:
            self._is_starting = False
            await self.check_health(force_refresh=True)

    async def run_harmless_verification_job(self) -> tuple[bool, str]:
        """Execute a quick, non-destructive probe inside the sandbox container."""
        health = await self.check_health(force_refresh=True)
        if not health.get("available"):
            return False, health.get("message", "Sandbox not available")

        image = health.get("image", self.sandbox_image)
        docker_bin = self.find_docker_executable() or "docker"
        cmd = [
            docker_bin, "run", "--rm",
            "--label", "torq.sandbox=true",
            "--read-only",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--user", "1000:1000",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=32m",
            "--network", "none",
            "--memory", "128m",
            "--memory-swap", "128m",
            "--cpus=0.5",
            "--pids-limit=32",
            image,
            "python", "-c", "import sys; print(f'Python {sys.version.split()[0]} ready')"
        ]

        try:
            rc, stdout, stderr = await run_async_command_safe(*cmd, timeout=15.0)
            if rc == 0:
                return True, stdout
            return False, stderr
        except Exception as e:
            return False, str(e)

    async def cleanup_orphan_containers(self) -> int:
        """Remove leftover torq.sandbox=true containers without disturbing user containers."""
        docker_bin = self.find_docker_executable()
        if not docker_bin or not self.is_engine_reachable_sync():
            return 0
        try:
            rc, out, _ = await run_async_command_safe(
                docker_bin, "ps", "-aq", "--filter", "label=torq.sandbox=true", timeout=5.0
            )
            if rc != 0 or not out.strip():
                return 0
            cids = [cid.strip() for cid in out.splitlines() if cid.strip()]
            if not cids:
                return 0
            await run_async_command_safe(docker_bin, "rm", "-f", *cids, timeout=10.0)
            return len(cids)
        except Exception:
            return 0
