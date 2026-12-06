"""Unit tests for ApprovalManager authorization, versioning, and idempotency."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from torq_studio.config import StudioSettings
from torq_studio.errors import (
    ApprovalRequiredError,
    ArtifactValidationError,
    WorkflowTransitionError,
)
from torq_studio.orchestration.approval_manager import ApprovalManager
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import (
    ApprovalStatus,
    Project,
    StageDefinition,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
)
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore

if TYPE_CHECKING:
    from pathlib import Path


def _setup_managers(tmp_path: Path) -> tuple[FactoryStore, ArtifactStore, ApprovalManager, str]:
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    store = FactoryStore(settings=settings)
    art_store = ArtifactStore(store, settings=settings)
    bus = WorkflowEventBus(store)
    mgr = ApprovalManager(store, art_store, bus)

    ws = tmp_path / "repo"
    ws.mkdir()
    proj = store.save_project(Project(project_id="proj-1", name="P1", workspace_root=str(ws)))
    wf_def = store.save_workflow_definition(
        WorkflowDefinition(
            workflow_definition_id="def-1",
            name="Def",
            stages=[StageDefinition(stage_id="s1", name="S1", sequence=1, requires_approval=True)],
        )
    )
    run = WorkflowRun(
        workflow_id="wf-1",
        project_id=proj.project_id,
        workflow_definition_id=wf_def.workflow_definition_id,
    )
    stage = WorkflowStage(
        stage_id="s1",
        workflow_id="wf-1",
        name="S1",
        sequence=1,
        requires_approval=True,
    )
    store.create_workflow_bundle(run, [stage], [])
    env = art_store.create_artifact(
        project_id="proj-1",
        workflow_id="wf-1",
        stage_id="s1",
        artifact_type="spec",
        producer_agent_id="agent_a",
        content='{"v": 1}',
    )
    return store, art_store, mgr, env.artifact_id


def test_approval_approve_reject_changes_and_idempotency(tmp_path: Path) -> None:
    """Approve, reject, request_changes, and idempotency work and update artifacts."""
    store, art_store, mgr, art_id = _setup_managers(tmp_path)

    apr1 = mgr.create_approval_request(workflow_id="wf-1", stage_id="s1", artifact_id=art_id)
    assert len(mgr.get_pending_approvals("wf-1")) == 1

    # Unauthorized agent actor rejected
    with pytest.raises(ApprovalRequiredError):
        mgr.approve(apr1.approval_id, actor_type="agent", actor_id="agent_a")

    resolved = mgr.approve(
        apr1.approval_id,
        actor_type="user",
        actor_id="kalai",
        feedback="Looks good",
    )
    assert resolved.status == ApprovalStatus.APPROVED
    assert art_store.get_artifact(art_id, version=1).approval_status == "approved"  # type: ignore[union-attr]

    # Repeated identical approval is idempotent
    again = mgr.approve(apr1.approval_id, actor_type="user", actor_id="kalai")
    assert again.status == ApprovalStatus.APPROVED

    # Conflicting decision raises WorkflowTransitionError
    with pytest.raises(WorkflowTransitionError):
        mgr.reject(apr1.approval_id, actor_type="user", actor_id="kalai")

    # Request changes and reject flows
    apr2 = mgr.create_approval_request(workflow_id="wf-1", stage_id="s1", artifact_id=art_id)
    chg = mgr.request_changes(
        apr2.approval_id,
        actor_type="user",
        actor_id="kalai",
        feedback="Add security section",
    )
    assert chg.status == ApprovalStatus.CHANGES_REQUESTED

    apr3 = mgr.create_approval_request(workflow_id="wf-1", stage_id="s1", artifact_id=art_id)
    rej = mgr.reject(
        apr3.approval_id,
        actor_type="user",
        actor_id="kalai",
        feedback="Out of scope",
    )
    assert rej.status == ApprovalStatus.REJECTED
    assert len(store.get_workflow_events("wf-1")) >= 4


def test_stale_artifact_version_approval_is_blocked(tmp_path: Path) -> None:
    """Approval bound to v1 cannot be approved once a v2 revision supersedes it."""
    _, art_store, mgr, art_id = _setup_managers(tmp_path)
    apr = mgr.create_approval_request(workflow_id="wf-1", stage_id="s1", artifact_id=art_id)

    # Create newer artifact revision v2
    art_store.create_revision(
        art_id,
        producer_agent_id="agent_a",
        content='{"v": 2}',
    )

    with pytest.raises(ArtifactValidationError):
        mgr.approve(apr.approval_id, actor_type="user", actor_id="kalai")
