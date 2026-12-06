"""Workspace authorization policy governing Developer Agent file boundaries."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from torq_code.workspace import is_symlink_or_junction

DEFAULT_PERMITTED_EXTENSIONS: tuple[str, ...] = (
    ".py",
    ".pyi",
    ".txt",
    ".md",
    ".rst",
    ".json",
    ".toml",
    ".yaml",
    ".yml",
    ".ini",
    ".cfg",
    ".js",
    ".ts",
    ".jsx",
    ".tsx",
    ".html",
    ".css",
    ".sql",
)

DEFAULT_PERMITTED_EXACT_FILENAMES: tuple[str, ...] = (
    "Makefile",
    "Dockerfile",
    "LICENSE",
    "README",
    ".gitignore",
    ".gitkeep",
    "pytest.ini",
)

DEFAULT_FORBIDDEN_PATTERNS: tuple[str, ...] = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*.crt",
    "*.cer",
    ".ssh/*",
    ".aws/*",
    ".azure/*",
    ".gcloud/*",
    ".gnupg/*",
    ".kube/*",
    ".git/*",
    ".torq/*",
    ".venv/*",
    "docker.sock",
    "*secret*",
    "*credentials*",
    "id_rsa*",
    "id_ed25519*",
    "id_ecdsa*",
    "id_dsa*",
)


def _discover_torq_roots() -> tuple[Path | None, Path]:
    """Identify TORQ CODE (always forbidden) and TORQ STUDIO's own checkout root."""
    studio_repo = Path(__file__).resolve().parents[3]
    env_override = os.environ.get("TORQ_CODE_PROTECTED_ROOT")
    if env_override:
        torq_code_root: Path | None = Path(env_override).expanduser().resolve()
    else:
        sibling = studio_repo.parent / "TORQ CODE"
        torq_code_root = sibling.resolve() if sibling.exists() else None
    return torq_code_root, studio_repo.resolve()


class WorkspacePolicy(BaseModel):
    """Conservative, validated policy bounding all Developer Agent workspace access."""

    model_config = ConfigDict(frozen=True)

    authorized_project_root: Path
    authorized_writable_roots: tuple[str, ...] = (".",)
    read_only_roots: tuple[str, ...] = ()
    forbidden_path_patterns: tuple[str, ...] = DEFAULT_FORBIDDEN_PATTERNS
    forbidden_external_roots: tuple[Path, ...] = ()
    max_file_size_bytes: int = Field(default=262_144, ge=1024, le=5_242_880)
    max_total_patch_bytes: int = Field(default=1_048_576, ge=1024, le=10_485_760)
    max_changed_files: int = Field(default=20, ge=1, le=100)
    permitted_extensions: tuple[str, ...] = DEFAULT_PERMITTED_EXTENSIONS
    permitted_exact_filenames: tuple[str, ...] = DEFAULT_PERMITTED_EXACT_FILENAMES
    allow_file_creation: bool = True
    allow_file_deletion: bool = False
    allow_file_rename: bool = False
    allow_symlinks: bool = False
    allow_hidden_files: bool = False
    allowed_hidden_files: tuple[str, ...] = (".gitignore", ".gitkeep")
    require_snapshot_before_write: bool = True
    rollback_on_failure: bool = True
    allow_self_studio_workspace: bool = False
    allowed_task_target_files: tuple[str, ...] = ()

    @field_validator("authorized_project_root", mode="before")
    @classmethod
    def resolve_root(cls, value: Any) -> Path:
        raw = str(value).strip()
        if not raw or "\x00" in raw:
            raise ValueError("authorized_project_root cannot be blank or contain null bytes.")
        return Path(raw).expanduser().resolve()

    @model_validator(mode="after")
    def validate_root_safety(self) -> WorkspacePolicy:
        root = self.authorized_project_root
        if not root.exists() or not root.is_dir():
            raise ValueError(f"authorized_project_root does not exist as a directory: {root}")
        if not self.allow_symlinks and is_symlink_or_junction(root):
            raise ValueError(f"authorized_project_root cannot be a symlink or junction: {root}")

        torq_code_root, studio_repo_root = _discover_torq_roots()
        if torq_code_root is not None and (
            root == torq_code_root or _is_relative_to(root, torq_code_root)
        ):
            raise ValueError(
                f"Access to original TORQ CODE repo '{torq_code_root}' is strictly prohibited."
            )

        if (
            not self.allow_self_studio_workspace
            and (root == studio_repo_root or _is_relative_to(root, studio_repo_root))
        ):
            # Permit isolated test fixtures inside SampleTest1/2 or explicit opt-in only
            sample_roots = (
                (studio_repo_root / "SampleTest1").resolve(),
                (studio_repo_root / "SampleTest2").resolve(),
            )
            if not any(root == sr or _is_relative_to(root, sr) for sr in sample_roots):
                raise ValueError(
                    "TORQ STUDIO's own development repository cannot be targeted as a project "
                    "workspace unless allow_self_studio_workspace=True is explicitly configured."
                )
        return self

    def effective_blocked_external_roots(self) -> tuple[Path, ...]:
        """Return all external directories explicitly blocked from traversal or inspection."""
        roots: list[Path] = list(self.forbidden_external_roots)
        torq_code_root, studio_repo_root = _discover_torq_roots()
        if torq_code_root is not None:
            roots.append(torq_code_root)
        if not self.allow_self_studio_workspace and not _is_relative_to(
            self.authorized_project_root, studio_repo_root
        ):
            roots.append(studio_repo_root)
        for sensitive in (".ssh", ".aws", ".azure", ".gcloud", ".gnupg", ".kube"):
            roots.append((Path.home() / sensitive).resolve())
        return tuple(dict.fromkeys(r.resolve() for r in roots))


def _is_relative_to(path: Path, ancestor: Path) -> bool:
    try:
        path.resolve().relative_to(ancestor.resolve())
        return True
    except ValueError:
        return False


__all__ = [
    "DEFAULT_FORBIDDEN_PATTERNS",
    "DEFAULT_PERMITTED_EXACT_FILENAMES",
    "DEFAULT_PERMITTED_EXTENSIONS",
    "WorkspacePolicy",
]
