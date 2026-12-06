"""Unit tests for ArtifactStore immutable versioning, hashing, export, and scrubbing."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from torq_studio.config import StudioSettings
from torq_studio.errors import ArtifactValidationError
from torq_studio.orchestration.models import (
    Project,
    StageDefinition,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
)
from torq_studio.persistence.artifact_store import ArtifactStore, compute_content_hash
from torq_studio.persistence.factory_store import FactoryStore

if TYPE_CHECKING:
    from pathlib import Path


def _setup_artifact_store(tmp_path: Path) -> tuple[FactoryStore, ArtifactStore, Path]:
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    store = FactoryStore(settings=settings)
    art_store = ArtifactStore(store, settings=settings)

    ws = tmp_path / "workspace"
    ws.mkdir()
    proj = store.save_project(Project(project_id="proj-1", name="P1", workspace_root=str(ws)))
    wf_def = store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="def-1",
            name="Def",
            stages=[StageDefinition(stage_id="s1", name="S1", sequence=1)],
        )
    )
    run = WorkflowRun(
        workflow_id="wf-1",
        project_id=proj.project_id,
        workflow_definition_id=wf_def.workflow_definition_id,
    )
    stage = WorkflowStage(stage_id="s1", workflow_id="wf-1", name="S1", sequence=1)
    store.create_workflow_bundle(run, [stage], [])
    return store, art_store, ws


def test_artifact_versioning_integrity_and_secret_filtering(tmp_path: Path) -> None:
    """Artifacts are immutable, hashed, revised cleanly, and scrubbed of secrets."""
    store, art_store, ws = _setup_artifact_store(tmp_path)

    v1 = art_store.create_artifact(
        project_id="proj-1",
        workflow_id="wf-1",
        stage_id="s1",
        artifact_type="requirements_spec",
        producer_agent_id="agent_req",
        content='{"req": "one", "leak": "gsk_1234567890abcdefghijklmnop"}',
        content_format="json",
    )
    assert v1.version == 1
    assert "gsk_1234567890abcdefghijklmnop" not in v1.content
    assert v1.content_hash == compute_content_hash(v1.content)

    # Duplicate content revision rejected by default
    with pytest.raises(ArtifactValidationError):
        art_store.create_revision(
            v1.artifact_id,
            producer_agent_id="agent_req",
            content=v1.content,
        )

    v2 = art_store.create_revision(
        v1.artifact_id,
        producer_agent_id="agent_req",
        content="# Requirements v2\n- Updated goal",
        content_format="markdown",
    )
    assert v2.version == 2
    assert v2.supersedes_artifact_id == f"{v1.artifact_id}@v1"

    # Both v1 and v2 remain intact and retrievable
    fetched_v1 = art_store.get_artifact(v1.artifact_id, version=1)
    fetched_v2 = art_store.get_artifact(v1.artifact_id, version=2)
    assert fetched_v1 is not None and fetched_v1.version == 1
    assert fetched_v2 is not None and fetched_v2.version == 2

    # Export under <workspace>/.torq/artifacts/<workflow_id>/
    exported = art_store.export_to_workspace(v1.artifact_id, ws, version=2)
    assert exported.is_file()
    assert exported.parent == (ws / ".torq" / "artifacts" / "wf-1").resolve()
    assert "Requirements v2" in exported.read_text(encoding="utf-8")

    # Tampered DB content triggers integrity error
    with store.transaction() as conn:
        conn.execute(
            "UPDATE artifact_versions SET content = 'tampered' "
            "WHERE artifact_id = ? AND version = 1",
            (v1.artifact_id,),
        )
    with pytest.raises(ArtifactValidationError):
        art_store.get_artifact(v1.artifact_id, version=1, verify_integrity=True)
