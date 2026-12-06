"""Execution contracts for TORQ CODE sandboxed workers."""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field


class SandboxStatus(str, Enum):
    """Execution status returned from the sandbox."""

    SUCCESS = "success"
    FAILED = "failed"
    TIMEOUT = "timeout"
    OOM_KILLED = "oom_killed"
    ERROR = "error"


class SandboxJobRequest(BaseModel):
    """Specification of an execution job to be run in the sandbox."""

    command: list[str] = Field(..., description="Allowlisted command and arguments, e.g. ['pytest', '-v']")
    workspace_root: str = Field(..., description="Canonical path to workspace root")
    timeout_seconds: int = Field(default=60, ge=1, le=300)
    memory_limit: str = Field(default="512m", description="Docker memory limit, e.g. '512m'")
    cpus_limit: float = Field(default=1.5, ge=0.1, le=8.0)
    pids_limit: int = Field(default=100, ge=10, le=1000)
    network_disabled: bool = Field(default=True, description="Strict network isolation by default")
    environment_variables: dict[str, str] = Field(
        default_factory=dict,
        description="Scrubbed environment variables (host secrets never passed)",
    )


class SandboxResult(BaseModel):
    """Outcome of a sandboxed execution job."""

    status: SandboxStatus
    exit_code: Optional[int] = None
    stdout: str = ""
    stderr: str = ""
    duration_ms: float = 0.0
    timed_out: bool = False
    oom_killed: bool = False
    truncated: bool = False
    diff: Optional[str] = None
    artifacts_created: list[str] = Field(default_factory=list)
