"""Ollama background runtime management for TORQ CODE.

Detects, monitors, and automatically starts Ollama service in the background
without blocking startup or opening intrusive command windows.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

import httpx

from torq_code.execution.process import popen_safe, run_command_safe

logger = logging.getLogger(__name__)

DEFAULT_OLLAMA_URL = "http://localhost:11434"
DEFAULT_STARTUP_TIMEOUT = 10.0


class OllamaRuntimeManager:
    """Manages local Ollama background server lifecycle."""

    _instance: Optional["OllamaRuntimeManager"] = None
    _instance_lock: threading.Lock = threading.Lock()

    def __init__(
        self,
        base_url: str = DEFAULT_OLLAMA_URL,
        startup_timeout: float = DEFAULT_STARTUP_TIMEOUT,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.startup_timeout = startup_timeout
        self.started_by_torq = False
        self._process: Optional[subprocess.Popen] = None
        self._lock = asyncio.Lock()
        self._loop_locks: dict[int, asyncio.Lock] = {}
        self._spawn_lock = threading.Lock()
        self._sync_ensure_lock = threading.Lock()
        self._startup_cooldown_until: float = 0.0
        self.last_startup_error: Optional[str] = None

    def _get_async_lock(self) -> asyncio.Lock:
        """Return an asyncio.Lock bound to the currently active event loop."""
        try:
            loop = asyncio.get_running_loop()
            loop_id = id(loop)
            lock = self._loop_locks.get(loop_id)
            if lock is None:
                lock = asyncio.Lock()
                self._loop_locks[loop_id] = lock
            return lock
        except RuntimeError:
            return self._lock

    @classmethod
    def get_instance(cls, base_url: str = DEFAULT_OLLAMA_URL) -> "OllamaRuntimeManager":
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = cls(base_url=base_url)
            return cls._instance

    def stop_background_process(self) -> None:
        """Terminate the background Ollama process if it was started by TORQ."""
        if self._process and self.started_by_torq:
            try:
                logger.info("Stopping Ollama background process PID %s...", self._process.pid)
                self._process.terminate()
                try:
                    self._process.wait(timeout=3.0)
                except Exception:
                    self._process.kill()
            except Exception as e:
                logger.warning("Error stopping Ollama background process: %s", e)
            finally:
                self._process = None
                self.started_by_torq = False

    @staticmethod
    def find_ollama_executable() -> Optional[str]:
        """Locate the Ollama executable on PATH or standard OS installation locations."""
        # 1. Check system PATH
        on_path = shutil.which("ollama")
        if on_path and Path(on_path).is_file():
            return on_path

        # 2. Check standard Windows locations
        if sys.platform == "win32":
            candidates = [
                Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
                Path(os.environ.get("PROGRAMFILES", "")) / "Ollama" / "ollama.exe",
                Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Ollama" / "ollama.exe",
                Path.home() / "AppData" / "Local" / "Programs" / "Ollama" / "ollama.exe",
            ]
            for candidate in candidates:
                try:
                    if candidate.exists() and candidate.is_file():
                        return str(candidate)
                except Exception:
                    continue

        # 3. Check standard Linux/macOS locations
        else:
            candidates = [
                Path("/usr/local/bin/ollama"),
                Path("/usr/bin/ollama"),
                Path.home() / ".local" / "bin" / "ollama",
                Path("/opt/homebrew/bin/ollama"),
            ]
            for candidate in candidates:
                try:
                    if candidate.exists() and candidate.is_file():
                        return str(candidate)
                except Exception:
                    continue

        return None

    def is_installed(self) -> bool:
        """Check if Ollama executable exists on the machine."""
        return self.find_ollama_executable() is not None

    def is_server_reachable_sync(self, timeout: float = 1.5) -> bool:
        """Synchronously check if Ollama API responds 200 OK."""
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.get(f"{self.base_url}/api/tags")
                return resp.status_code == 200
        except Exception:
            return False

    async def is_server_reachable(self, timeout: float = 1.0) -> bool:
        """Asynchronously check if Ollama API responds 200 OK."""
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                return resp.status_code == 200
        except Exception:
            return False

    async def get_installed_models(self) -> list[str]:
        """Retrieve list of locally installed Ollama models."""
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                if resp.status_code == 200:
                    models = resp.json().get("models", [])
                    return [m.get("name", "") for m in models if m.get("name")]
        except Exception:
            pass
        return []

    def is_model_installed_in_list(self, model_name: str, installed: list[Any]) -> bool:
        """Check if model name matches in installed models list."""
        target = model_name.lower().strip()
        target_base = target.split(":")[0]
        for item in installed:
            name = item.get("name", "") if isinstance(item, dict) else str(item)
            m_lower = name.lower()
            if m_lower == target or m_lower.startswith(target_base):
                return True
        return False

    async def is_model_installed(self, model_name: str, installed: list[Any] | None = None) -> bool:
        """Check if a specific model (e.g. qwen2.5-coder:7b) is installed (case-insensitive)."""
        if installed is None:
            installed = await self.get_installed_models()
        return self.is_model_installed_in_list(model_name, installed)

    def start_background_process(self) -> tuple[bool, str]:
        """Spawn `ollama serve` as an invisible background process without duplicating live instances."""
        with self._spawn_lock:
            if self._process:
                if self._process.poll() is None:
                    return True, f"Reusing active Ollama process PID {self._process.pid}."
                # Clear exited handle before spawning cleanly
                self._process = None

            if self.is_server_reachable_sync(timeout=1.5):
                return True, "Reusing existing reachable Ollama service."

            now = time.monotonic()
            if now < self._startup_cooldown_until:
                err = self.last_startup_error or "Ollama startup cooling down after recent failure."
                return False, err

            exe = self.find_ollama_executable()
            if not exe:
                err = "Ollama executable not found on system PATH or default installation directory."
                self.last_startup_error = err
                return False, err

            try:
                logger.info("Spawning background Ollama service: %s serve", exe)
                self._process = popen_safe(
                    [exe, "serve"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    detached=True,
                )
                self.started_by_torq = True
                self.last_startup_error = None
                self._startup_cooldown_until = 0.0
                return True, f"Started Ollama process PID {self._process.pid}."
            except Exception as e:
                err = f"Failed to launch Ollama process: {e}"
                self.last_startup_error = err
                self._startup_cooldown_until = time.monotonic() + 15.0
                logger.error(err)
                return False, err

    def ensure_running_sync(self, timeout: Optional[float] = None) -> tuple[bool, str]:
        """Synchronous version for CLI startup to ensure Ollama is running."""
        timeout = timeout or self.startup_timeout

        if self.is_server_reachable_sync(timeout=1.5):
            return True, "Ollama service is already running and reachable."

        with self._sync_ensure_lock:
            if self.is_server_reachable_sync(timeout=1.5):
                return True, "Ollama service is already running and reachable."

            exe = self.find_ollama_executable()
            if not exe:
                err = "Ollama is not installed or executable cannot be located."
                self.last_startup_error = err
                return False, err

            started, msg = self.start_background_process()
            if not started:
                return False, msg

            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if self._process and self._process.poll() is not None:
                    code = self._process.returncode
                    self._process = None
                    self._startup_cooldown_until = time.monotonic() + 15.0
                    err = f"Ollama process exited prematurely with code {code}."
                    self.last_startup_error = err
                    return False, err

                if self.is_server_reachable_sync(timeout=1.0):
                    logger.info("Ollama background service became reachable.")
                    return True, "Ollama started successfully and is operational."

                time.sleep(0.3)

            self._startup_cooldown_until = time.monotonic() + 15.0
            err = f"Ollama started but timed out waiting for {self.base_url} to become reachable within {timeout}s."
            self.last_startup_error = err
            return False, err

    async def ensure_running(self, timeout: Optional[float] = None) -> tuple[bool, str]:
        """Asynchronous version to ensure Ollama service is reachable, spawning in background if needed."""
        timeout = timeout or self.startup_timeout

        # 1. Quick reachability check (single probe >= 1.5s avoids false negatives under load)
        if await self.is_server_reachable(timeout=1.5):
            return True, "Ollama service is already running and reachable."

        async with self._get_async_lock():
            # Re-check inside lock
            if await self.is_server_reachable(timeout=1.5):
                return True, "Ollama service is already running and reachable."

            # 2. Check if executable exists
            exe = self.find_ollama_executable()
            if not exe:
                err = "Ollama is not installed or executable cannot be located."
                self.last_startup_error = err
                return False, err

            # 3. Start background process (safe against duplicate spawns)
            started, msg = self.start_background_process()
            if not started:
                return False, msg

            # 4. Wait for server to become healthy within timeout
            loop = asyncio.get_running_loop()
            start_time = loop.time()
            deadline = start_time + timeout

            while loop.time() < deadline:
                if self._process and self._process.poll() is not None:
                    code = self._process.returncode
                    self._process = None
                    self._startup_cooldown_until = time.monotonic() + 15.0
                    err = f"Ollama process exited prematurely with code {code}."
                    self.last_startup_error = err
                    return False, err

                if await self.is_server_reachable(timeout=1.0):
                    logger.info("Ollama background service became reachable in %.2fs", loop.time() - start_time)
                    return True, "Ollama started successfully and is operational."

                await asyncio.sleep(0.3)

            self._startup_cooldown_until = time.monotonic() + 15.0
            err = f"Ollama started but timed out waiting for {self.base_url} to become reachable within {timeout}s."
            self.last_startup_error = err
            return False, err
