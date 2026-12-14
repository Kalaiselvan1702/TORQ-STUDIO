"""Immutable, SHA-256 verified artifact persistence and safe workspace export."""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field, field_validator

from torq_code.ui.session_store import scrub_secrets
from torq_code.workspace import validate_safe_identifier
from torq_studio.config import StudioSettings
from torq_studio.errors import ArtifactValidationError
from torq_studio.orchestration.models import ApprovalStatus, utc_now
from torq_studio.persistence.factory_store import FactoryStore, _json_dumps_safe, _json_loads_safe

if TYPE_CHECKING:
    from pathlib import Path


def compute_content_hash(content: str) -> str:
    """Compute canonical SHA-256 hex digest of UTF-8 artifact content."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


class ArtifactEnvelope(BaseModel):
    """Immutable versioned envelope wrapping any workflow artifact payload."""

    artifact_id: str = Field(default_factory=lambda: f"art-{uuid.uuid4().hex[:10]}")
    project_id: str
    workflow_id: str
    stage_id: str
    artifact_type: str = Field(min_length=1)
    version: int = Field(default=1, ge=1)
    producer_agent_id: str = Field(min_length=1)
    created_at: datetime = Field(default_factory=utc_now)
    content_format: Literal["json", "markdown"] = "json"
    content: str
    content_hash: str
    validation_status: str = "valid"
    approval_status: str = ApprovalStatus.PENDING.value
    supersedes_artifact_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("artifact_id", "project_id", "workflow_id", "stage_id", "producer_agent_id")
    @classmethod
    def validate_ids(cls, value: str, info: Any) -> str:
        return validate_safe_identifier(value, info.field_name)


class ArtifactStore:
    """Persists immutable versioned artifacts in ``FactoryStore`` and exports safely."""

    def __init__(
        self,
        factory_store: FactoryStore,
        *,
        settings: StudioSettings | None = None,
    ) -> None:
        self._store = factory_store
        self._settings = settings or StudioSettings()

    def create_artifact(
        self,
        *,
        project_id: str,
        workflow_id: str,
        stage_id: str,
        artifact_type: str,
        producer_agent_id: str,
        content: str,
        content_format: Literal["json", "markdown"] = "json",
        validation_status: str = "valid",
        metadata: dict[str, Any] | None = None,
        artifact_id: str | None = None,
    ) -> ArtifactEnvelope:
        """Create initial version (v1) of a new immutable artifact."""
        safe_content = str(scrub_secrets(content))
        content_hash = compute_content_hash(safe_content)
        envelope = ArtifactEnvelope(
            artifact_id=artifact_id or f"art-{uuid.uuid4().hex[:10]}",
            project_id=project_id,
            workflow_id=workflow_id,
            stage_id=stage_id,
            artifact_type=artifact_type,
            version=1,
            producer_agent_id=producer_agent_id,
            content_format=content_format,
            content=safe_content,
            content_hash=content_hash,
            validation_status=validation_status,
            approval_status=ApprovalStatus.PENDING.value,
            supersedes_artifact_id=None,
            metadata=scrub_secrets(metadata or {}) if isinstance(metadata, dict) else {},
        )

        with self._store.transaction() as conn:
            conn.execute(
                """
                INSERT INTO artifacts (
                    artifact_id, project_id, workflow_id, stage_id, artifact_type,
                    latest_version, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    envelope.artifact_id,
                    envelope.project_id,
                    envelope.workflow_id,
                    envelope.stage_id,
                    envelope.artifact_type,
                    envelope.version,
                    envelope.created_at.isoformat(),
                    envelope.created_at.isoformat(),
                ),
            )
            self._insert_version_row(conn, envelope)
        return envelope

    def create_revision(
        self,
        artifact_id: str,
        *,
        producer_agent_id: str,
        content: str,
        content_format: Literal["json", "markdown"] | None = None,
        validation_status: str = "valid",
        metadata: dict[str, Any] | None = None,
        reject_duplicate_content: bool = True,
    ) -> ArtifactEnvelope:
        """Create an immutable new version (vN+1) without altering previous versions."""
        latest = self.get_artifact(artifact_id)
        if latest is None:
            raise ArtifactValidationError(
                f"Cannot create revision for unknown artifact '{artifact_id}'.",
                artifact_type="unknown",
                safe_detail="artifact not found",
            )

        safe_content = str(scrub_secrets(content))
        new_hash = compute_content_hash(safe_content)
        if reject_duplicate_content and new_hash == latest.content_hash:
            raise ArtifactValidationError(
                f"Revision for '{artifact_id}' has identical content to version {latest.version}.",
                artifact_type=latest.artifact_type,
                safe_detail="duplicate artifact content",
            )

        envelope = ArtifactEnvelope(
            artifact_id=latest.artifact_id,
            project_id=latest.project_id,
            workflow_id=latest.workflow_id,
            stage_id=latest.stage_id,
            artifact_type=latest.artifact_type,
            version=latest.version + 1,
            producer_agent_id=producer_agent_id,
            content_format=content_format or latest.content_format,
            content=safe_content,
            content_hash=new_hash,
            validation_status=validation_status,
            approval_status=ApprovalStatus.PENDING.value,
            supersedes_artifact_id=f"{latest.artifact_id}@v{latest.version}",
            metadata=scrub_secrets(metadata or {}) if isinstance(metadata, dict) else {},
        )

        with self._store.transaction() as conn:
            conn.execute(
                """
                UPDATE artifacts
                SET latest_version = ?, updated_at = ?
                WHERE artifact_id = ?
                """,
                (envelope.version, envelope.created_at.isoformat(), envelope.artifact_id),
            )
            self._insert_version_row(conn, envelope)
        return envelope

    @staticmethod
    def _insert_version_row(conn: Any, env: ArtifactEnvelope) -> None:
        conn.execute(
            """
            INSERT INTO artifact_versions (
                artifact_id, version, project_id, workflow_id, stage_id,
                artifact_type, producer_agent_id, created_at, content_format,
                content, content_hash, validation_status, approval_status,
                supersedes_artifact_id, metadata_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                env.artifact_id,
                env.version,
                env.project_id,
                env.workflow_id,
                env.stage_id,
                env.artifact_type,
                env.producer_agent_id,
                env.created_at.isoformat(),
                env.content_format,
                env.content,
                env.content_hash,
                env.validation_status,
                env.approval_status,
                env.supersedes_artifact_id,
                _json_dumps_safe(env.metadata),
            ),
        )

    def get_artifact(
        self,
        artifact_id: str,
        *,
        version: int | None = None,
        verify_integrity: bool = True,
    ) -> ArtifactEnvelope | None:
        """Retrieve an artifact version (defaults to latest) and verify SHA-256 hash."""
        with self._store.read_connection() as conn:
            if version is not None:
                row = conn.execute(
                    """
                    SELECT * FROM artifact_versions
                    WHERE artifact_id = ? AND version = ?
                    """,
                    (artifact_id, version),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT * FROM artifact_versions
                    WHERE artifact_id = ?
                    ORDER BY version DESC
                    LIMIT 1
                    """,
                    (artifact_id,),
                ).fetchone()
        if row is None:
            return None
        return self._row_to_envelope(row, verify_integrity=verify_integrity)

    def list_artifacts(
        self,
        *,
        project_id: str | None = None,
        workflow_id: str | None = None,
        stage_id: str | None = None,
        artifact_type: str | None = None,
        latest_only: bool = True,
        verify_integrity: bool = True,
    ) -> list[ArtifactEnvelope]:
        """List artifacts filtered by project, workflow, stage, or type."""
        clauses: list[str] = []
        params: list[Any] = []
        if project_id is not None:
            clauses.append("av.project_id = ?")
            params.append(project_id)
        if workflow_id is not None:
            clauses.append("av.workflow_id = ?")
            params.append(workflow_id)
        if stage_id is not None:
            clauses.append("av.stage_id = ?")
            params.append(stage_id)
        if artifact_type is not None:
            clauses.append("av.artifact_type = ?")
            params.append(artifact_type)

        join_clause = (
            "INNER JOIN artifacts a ON av.artifact_id = a.artifact_id "
            "AND av.version = a.latest_version"
            if latest_only
            else ""
        )
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT av.* FROM artifact_versions av {join_clause} "  # noqa: S608
            f"{where} ORDER BY av.created_at ASC, av.version ASC"
        )
        with self._store.read_connection() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [self._row_to_envelope(r, verify_integrity=verify_integrity) for r in rows]

    @staticmethod
    def _row_to_envelope(row: Any, *, verify_integrity: bool = True) -> ArtifactEnvelope:
        content = row["content"]
        stored_hash = row["content_hash"]
        if verify_integrity and compute_content_hash(content) != stored_hash:
            raise ArtifactValidationError(
                f"Integrity check failed for artifact '{row['artifact_id']}' v{row['version']}.",
                artifact_type=row["artifact_type"],
                safe_detail="artifact hash mismatch",
            )
        return ArtifactEnvelope(
            artifact_id=row["artifact_id"],
            project_id=row["project_id"],
            workflow_id=row["workflow_id"],
            stage_id=row["stage_id"],
            artifact_type=row["artifact_type"],
            version=int(row["version"]),
            producer_agent_id=row["producer_agent_id"],
            created_at=datetime.fromisoformat(row["created_at"]),
            content_format=row["content_format"],
            content=content,
            content_hash=stored_hash,
            validation_status=row["validation_status"],
            approval_status=row["approval_status"],
            supersedes_artifact_id=row["supersedes_artifact_id"],
            metadata=_json_loads_safe(row["metadata_json"], {}),
        )

    def update_lifecycle_status(
        self,
        artifact_id: str,
        *,
        version: int | None = None,
        approval_status: str | None = None,
        validation_status: str | None = None,
        lifecycle_state: str | None = None,
        metadata_updates: dict[str, Any] | None = None,
    ) -> ArtifactEnvelope | None:
        """Update non-content lifecycle state for an artifact version without mutating content/hash."""
        current = self.get_artifact(artifact_id, version=version, verify_integrity=False)
        if current is None:
            return None

        new_approval = approval_status if approval_status is not None else current.approval_status
        new_validation = (
            validation_status if validation_status is not None else current.validation_status
        )
        new_meta = dict(current.metadata)
        if metadata_updates:
            new_meta.update(metadata_updates)
        if lifecycle_state is not None:
            new_meta["lifecycle_state"] = str(lifecycle_state)
        new_meta.setdefault("lifecycle_updated_at", utc_now().isoformat())

        with self._store.transaction() as conn:
            conn.execute(
                """
                UPDATE artifact_versions
                SET approval_status = ?,
                    validation_status = ?,
                    metadata_json = ?
                WHERE artifact_id = ? AND version = ?
                """,
                (
                    new_approval,
                    new_validation,
                    _json_dumps_safe(new_meta),
                    current.artifact_id,
                    current.version,
                ),
            )
        return self.get_artifact(
            current.artifact_id,
            version=current.version,
            verify_integrity=False,
        )

    def export_to_workspace(
        self,
        artifact_id: str,
        workspace_root: str | Path,
        *,
        version: int | None = None,
    ) -> Path:
        """Export a verified artifact under ``<workspace>/.torq/artifacts/<workflow_id>/``."""
        env = self.get_artifact(artifact_id, version=version, verify_integrity=True)
        if env is None:
            raise ArtifactValidationError(
                f"Artifact '{artifact_id}' not found for export.",
                artifact_type="unknown",
                safe_detail="artifact not found",
            )

        target_dir = self._settings.resolve_workspace_artifacts_dir(
            workspace_root,
            workflow_id=env.workflow_id,
            create=True,
        )
        ext = "json" if env.content_format == "json" else "md"
        safe_type = validate_safe_identifier(env.artifact_type, "artifact_type")
        filename = f"{safe_type}_{env.artifact_id}_v{env.version}.{ext}"
        dest = (target_dir / filename).resolve()
        dest.relative_to(target_dir)

        tmp_file = (target_dir / f".{filename}.tmp").resolve()
        tmp_file.write_text(str(scrub_secrets(env.content)), encoding="utf-8")
        tmp_file.replace(dest)
        return dest


__all__ = [
    "ArtifactEnvelope",
    "ArtifactStore",
    "compute_content_hash",
]
