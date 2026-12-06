"""TORQ STUDIO typed configuration and validated storage path foundation.

Extends ``torq_code.config.Settings`` so all provider credentials, cloud
consent safeguards, and runtime bounds are inherited without weakening privacy
defaults. Introduces Studio-specific workflow, budget, and path settings while
deferring SQLite schema creation to Phase 3.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath, PureWindowsPath

from pydantic import Field, field_validator, model_validator

from torq_code.config import ProviderName, Settings, ThinkingLevel
from torq_code.errors import PathTraversalError
from torq_code.workspace import is_symlink_or_junction, validate_safe_identifier


def default_studio_data_dir() -> Path:
    """Return the canonical global TORQ data directory (``~/.torq``)."""
    return (Path.home() / ".torq").resolve()


class StudioSettings(Settings):
    """Typed runtime settings for TORQ STUDIO."""

    # ── Global Studio Persistence Paths (Schema deferred to Phase 3) ───
    studio_data_dir: Path = Field(default_factory=default_studio_data_dir)
    studio_db_path: Path | None = Field(default=None)
    studio_log_dir: Path | None = Field(default=None)
    workspace_projects_file: Path | None = Field(default=None)

    # ── Workspace Artifact Export Layout ───────────────────────────────
    artifact_storage_relpath: str = Field(default=".torq/artifacts")

    # ── Factory Workflow & Agent Execution Bounds ──────────────────────
    max_workflow_steps: int = Field(default=50, ge=1, le=500)
    max_workflow_retries: int = Field(default=3, ge=0, le=20)
    agent_execution_timeout_seconds: int = Field(default=300, ge=10, le=3600)
    studio_max_agent_iterations: int = Field(default=15, ge=1, le=100)
    # Phase 8 Controlled Multi-Agent Parallelism bounds (hard dev ceiling = 4)
    concurrency_enabled: bool = Field(default=True)
    max_concurrent_developers: int = Field(default=2, ge=1, le=4)
    max_concurrent_agents: int = Field(default=2, ge=1, le=8)
    max_concurrent_per_workflow: int = Field(default=2, ge=1, le=4)
    max_concurrent_per_project: int = Field(default=2, ge=1, le=4)
    max_concurrent_model_requests: int = Field(default=2, ge=1, le=8)
    max_concurrent_sandboxes: int = Field(default=2, ge=1, le=4)
    enable_workflow_recovery: bool = Field(default=True)
    studio_log_level: str = Field(default="INFO")

    @model_validator(mode="after")
    def validate_concurrency_relationships(self) -> StudioSettings:
        """Enforce global concurrency caps override narrower limits."""
        if self.max_concurrent_per_workflow > self.max_concurrent_agents:
            raise ValueError(
                "max_concurrent_per_workflow cannot exceed max_concurrent_agents."
            )
        if self.max_concurrent_per_project > self.max_concurrent_agents:
            raise ValueError(
                "max_concurrent_per_project cannot exceed max_concurrent_agents."
            )
        if self.max_concurrent_developers > self.max_concurrent_agents:
            raise ValueError(
                "max_concurrent_developers cannot exceed max_concurrent_agents."
            )
        return self

    @field_validator("artifact_storage_relpath")
    @classmethod
    def validate_artifact_relpath(cls, value: str) -> str:
        """Ensure workspace artifact path stays a clean relative subpath."""
        raw_norm = value.strip().replace("\\", "/")
        if (
            not raw_norm
            or "\x00" in raw_norm
            or ":" in raw_norm
            or raw_norm.startswith("/")
            or PurePosixPath(raw_norm).is_absolute()
            or PureWindowsPath(value.strip()).is_absolute()
        ):
            raise ValueError("artifact_storage_relpath must be a safe relative path.")
        cleaned = raw_norm.strip("/")
        parts = cleaned.split("/")
        if not cleaned or any(part in ("", ".", "..") for part in parts):
            raise ValueError("artifact_storage_relpath cannot contain traversal segments.")
        return cleaned

    @field_validator("studio_log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        """Normalize and validate log level names."""
        normalized = value.strip().upper()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if normalized not in allowed:
            raise ValueError(f"studio_log_level must be one of {sorted(allowed)}")
        return normalized

    def resolve_studio_data_dir(self, *, create: bool = False) -> Path:
        """Resolve global Studio data root (``~/.torq``)."""
        root = self.studio_data_dir.expanduser().resolve()
        if create:
            root.mkdir(parents=True, exist_ok=True)
        return root

    def resolve_studio_db_path(self, *, create_parent: bool = False) -> Path:
        """Resolve the dedicated Studio SQLite database path (``~/.torq/studio.db``).

        Kept separate from inherited ``~/.torq/sessions.db``. Does not create
        tables or initialize a database file during Phase 1.
        """
        data_root = self.resolve_studio_data_dir(create=create_parent)
        if self.studio_db_path is None:
            candidate = (data_root / "studio.db").resolve()
        else:
            raw = self.studio_db_path.expanduser()
            candidate = raw.resolve() if raw.is_absolute() else (data_root / raw).resolve()
            if not raw.is_absolute():
                candidate.relative_to(data_root)

        if create_parent:
            candidate.parent.mkdir(parents=True, exist_ok=True)
        return candidate

    def resolve_studio_log_dir(self, *, create: bool = False) -> Path:
        """Resolve Studio log directory (default ``~/.torq/logs``)."""
        data_root = self.resolve_studio_data_dir(create=create)
        if self.studio_log_dir is None:
            log_dir = (data_root / "logs").resolve()
        else:
            raw = self.studio_log_dir.expanduser()
            log_dir = raw.resolve() if raw.is_absolute() else (data_root / raw).resolve()
            if not raw.is_absolute():
                log_dir.relative_to(data_root)

        if create:
            log_dir.mkdir(parents=True, exist_ok=True)
        return log_dir

    def resolve_studio_worktrees_dir(self, *, create: bool = False) -> Path:
        """Resolve isolated Git mirror/worktree root (``~/.torq/worktrees``)."""
        data_root = self.resolve_studio_data_dir(create=create)
        wt_dir = (data_root / "worktrees").resolve()
        wt_dir.relative_to(data_root)
        if create:
            wt_dir.mkdir(parents=True, exist_ok=True)
        return wt_dir

    def resolve_projects_file(self, *, create_parent: bool = False) -> Path:
        """Resolve workspace project registry file path."""
        data_root = self.resolve_studio_data_dir(create=create_parent)
        if self.workspace_projects_file is None:
            projects_path = (data_root / "projects.json").resolve()
        else:
            raw = self.workspace_projects_file.expanduser()
            projects_path = raw.resolve() if raw.is_absolute() else (data_root / raw).resolve()
            if not raw.is_absolute():
                projects_path.relative_to(data_root)

        if create_parent:
            projects_path.parent.mkdir(parents=True, exist_ok=True)
        return projects_path

    def resolve_workspace_artifacts_dir(
        self,
        workspace_root: str | Path,
        workflow_id: str | None = None,
        *,
        create: bool = False,
    ) -> Path:
        """Resolve ``<workspace>/.torq/artifacts[/<workflow_id>]`` strictly inside workspace."""
        ws_root = Path(workspace_root).expanduser().resolve()
        if not ws_root.exists() or not ws_root.is_dir():
            raise PathTraversalError(f"Workspace root does not exist: {ws_root}")
        if is_symlink_or_junction(ws_root):
            raise PathTraversalError(f"Workspace root cannot be a symlink or junction: {ws_root}")

        artifacts_base = (ws_root / self.artifact_storage_relpath).resolve()
        try:
            artifacts_base.relative_to(ws_root)
        except ValueError as exc:
            raise PathTraversalError(
                f"Artifact directory escapes workspace root: {artifacts_base}"
            ) from exc

        target = artifacts_base
        if workflow_id is not None:
            safe_wf_id = validate_safe_identifier(workflow_id, "workflow_id")
            target = (artifacts_base / safe_wf_id).resolve()
            try:
                target.relative_to(artifacts_base)
            except ValueError as exc:
                raise PathTraversalError(
                    f"Workflow artifact directory escapes artifact root: {target}"
                ) from exc

        if create:
            target.mkdir(parents=True, exist_ok=True)
        return target

    def get_safe_studio_display(self) -> dict[str, object]:
        """Return safe display dictionary with all secrets masked."""
        display = self.get_safe_display()
        display.update(
            {
                "studio_data_dir": str(self.resolve_studio_data_dir()),
                "studio_db_path": str(self.resolve_studio_db_path()),
                "studio_log_dir": str(self.resolve_studio_log_dir()),
                "artifact_storage_relpath": self.artifact_storage_relpath,
                "max_workflow_steps": self.max_workflow_steps,
                "max_workflow_retries": self.max_workflow_retries,
                "agent_execution_timeout_seconds": self.agent_execution_timeout_seconds,
                "studio_max_agent_iterations": self.studio_max_agent_iterations,
                "concurrency_enabled": self.concurrency_enabled,
                "max_concurrent_developers": self.max_concurrent_developers,
                "max_concurrent_agents": self.max_concurrent_agents,
                "max_concurrent_per_workflow": self.max_concurrent_per_workflow,
                "max_concurrent_per_project": self.max_concurrent_per_project,
                "max_concurrent_model_requests": self.max_concurrent_model_requests,
                "max_concurrent_sandboxes": self.max_concurrent_sandboxes,
                "enable_workflow_recovery": self.enable_workflow_recovery,
                "studio_log_level": self.studio_log_level,
            }
        )
        return display


__all__ = [
    "ProviderName",
    "StudioSettings",
    "ThinkingLevel",
    "default_studio_data_dir",
]
