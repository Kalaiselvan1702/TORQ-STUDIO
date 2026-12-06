"""Shared upstream artifact validation and bounded workspace evidence helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from torq_studio.agents.contracts import ArtifactReference
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.development.workspace_reader import WorkspaceReader
from torq_studio.errors import ArtifactValidationError, WorkflowError, WorkspaceSecurityError
from torq_studio.orchestration.models import ApprovalStatus
from torq_studio.quality.contracts import WorkspaceFileEvidence

if TYPE_CHECKING:
    from torq_studio.persistence.artifact_store import ArtifactEnvelope, ArtifactStore


def build_workspace_reader(
    workspace_root: str | Path,
    *,
    allow_studio_repo_root: bool = False,
) -> tuple[WorkspacePolicy, PathGuard, WorkspaceReader]:
    """Construct a fail-closed ``WorkspacePolicy``, ``PathGuard``, and ``WorkspaceReader``."""
    policy = WorkspacePolicy(
        authorized_project_root=Path(workspace_root),
        allow_self_studio_workspace=allow_studio_repo_root,
    )
    guard = PathGuard(policy)
    reader = WorkspaceReader(policy, path_guard=guard)
    return policy, guard, reader


def require_fresh_artifact(
    artifact_store: ArtifactStore,
    ref: ArtifactReference,
    *,
    expected_type: str | None = None,
    require_approved: bool = False,
    allow_historical_version: bool = False,
) -> ArtifactEnvelope:
    """Validate an ``ArtifactReference`` against persisted immutable artifact state."""
    latest = artifact_store.get_artifact(ref.artifact_id)
    if latest is None:
        raise ArtifactValidationError(
            f"Referenced artifact '{ref.artifact_id}' does not exist.",
            artifact_type=expected_type or ref.artifact_type,
            safe_detail="missing referenced artifact",
        )
    if expected_type is not None and latest.artifact_type != expected_type:
        raise ArtifactValidationError(
            f"Artifact '{ref.artifact_id}' has type '{latest.artifact_type}', "
            f"expected '{expected_type}'.",
            artifact_type=latest.artifact_type,
            safe_detail="mismatched artifact type",
        )
    if not allow_historical_version and latest.version != ref.version:
        raise ArtifactValidationError(
            f"Stale reference to '{ref.artifact_id}@v{ref.version}'; latest is v{latest.version}.",
            artifact_type=latest.artifact_type,
            safe_detail="stale artifact version",
        )
    env = artifact_store.get_artifact(ref.artifact_id, version=ref.version)
    if env is None:
        raise ArtifactValidationError(
            f"Version v{ref.version} of artifact '{ref.artifact_id}' was not found.",
            artifact_type=latest.artifact_type,
            safe_detail="missing artifact version",
        )
    if ref.content_hash and ref.content_hash != env.content_hash:
        raise ArtifactValidationError(
            f"Content hash mismatch for '{ref.artifact_id}@v{ref.version}'.",
            artifact_type=env.artifact_type,
            safe_detail="artifact hash mismatch",
        )
    if require_approved and env.approval_status != ApprovalStatus.APPROVED.value:
        raise WorkflowError(
            f"Upstream artifact '{env.artifact_id}@v{env.version}' ({env.artifact_type}) "
            f"has approval_status='{env.approval_status}', expected 'approved'.",
            workflow_id=env.workflow_id,
            stage=env.stage_id,
            safe_detail="unapproved upstream artifact",
        )
    return env


def to_artifact_reference(env: ArtifactEnvelope) -> ArtifactReference:
    """Convert an ``ArtifactEnvelope`` into a compact ``ArtifactReference``."""
    return ArtifactReference(
        artifact_id=env.artifact_id,
        version=env.version,
        artifact_type=env.artifact_type,
        producer_agent_id=env.producer_agent_id,
        content_hash=env.content_hash,
        approval_status=env.approval_status,
    )


def load_json_payload(env: ArtifactEnvelope) -> dict[str, Any]:
    """Decode JSON artifact content safely or raise ``ArtifactValidationError``."""
    try:
        parsed = json.loads(env.content)
    except json.JSONDecodeError as exc:
        raise ArtifactValidationError(
            f"Artifact '{env.artifact_id}@v{env.version}' contains invalid JSON: {exc}",
            artifact_type=env.artifact_type,
        ) from exc
    if not isinstance(parsed, dict):
        raise ArtifactValidationError(
            f"Artifact '{env.artifact_id}@v{env.version}' JSON root must be an object.",
            artifact_type=env.artifact_type,
        )
    return parsed


def collect_workspace_file_evidence(
    reader: WorkspaceReader,
    relative_paths: list[str],
    *,
    max_files: int = 20,
    max_lines_per_file: int = 220,
) -> dict[str, WorkspaceFileEvidence]:
    """Read bounded text excerpts and SHA-256 hashes for requested workspace paths."""
    evidence: dict[str, WorkspaceFileEvidence] = {}
    for raw_path in relative_paths:
        if len(evidence) >= max_files:
            break
        cleaned = raw_path.strip()
        if not cleaned or cleaned in evidence:
            continue
        try:
            read_res = reader.read_file(cleaned, start_line=1, end_line=max_lines_per_file)
            evidence[read_res.relative_path] = WorkspaceFileEvidence(
                relative_path=read_res.relative_path,
                sha256=read_res.sha256,
                total_lines=read_res.total_lines,
                excerpt=read_res.content[:6000],
            )
        except (WorkspaceSecurityError, ValueError):
            continue
    return evidence


__all__ = [
    "build_workspace_reader",
    "collect_workspace_file_evidence",
    "load_json_payload",
    "require_fresh_artifact",
    "to_artifact_reference",
]
