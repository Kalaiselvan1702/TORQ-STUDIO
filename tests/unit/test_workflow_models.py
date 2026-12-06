"""Unit tests for Phase 3 workflow domain models and validation rules."""

from __future__ import annotations

from datetime import UTC
from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError

from torq_studio.orchestration.models import (
    ApprovalRequest,
    ApprovalStatus,
    Project,
    StageDefinition,
    WorkflowDefinition,
    WorkflowEvent,
    WorkflowRun,
    WorkflowStage,
    WorkflowStatus,
    WorkItem,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_project_validates_workspace_and_repository_containment(tmp_path: Path) -> None:
    """Repository path must stay inside workspace_root; secrets are scrubbed from metadata."""
    ws = tmp_path / "repo"
    sub = ws / "subdir"
    sub.mkdir(parents=True)

    proj = Project(
        name="Demo Project",
        workspace_root=str(ws),
        repository_path=str(sub),
        metadata={"token": "AIzaSecretToken123456789012345"},
    )
    assert proj.workspace_root == str(ws.resolve())
    assert proj.repository_path == str(sub.resolve())
    assert proj.created_at.tzinfo == UTC
    assert "AIzaSecretToken123456789012345" not in str(proj.metadata)

    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(ValidationError):
        Project(name="Escape", workspace_root=str(ws), repository_path=str(outside))

    with pytest.raises(ValidationError):
        Project(name="   ", workspace_root=str(ws))


def test_workflow_definition_and_models_validation() -> None:
    """WorkflowDefinition rejects duplicate or unknown stage dependencies."""
    wf_def = WorkflowDefinition(
        name="Simple Pipeline",
        stages=[
            StageDefinition(stage_id="s1", name="Stage 1", sequence=1),
            StageDefinition(
                stage_id="s2",
                name="Stage 2",
                sequence=2,
                depends_on=["s1"],
                requires_approval=True,
            ),
        ],
    )
    assert len(wf_def.stages) == 2

    with pytest.raises(ValidationError):
        WorkflowDefinition(
            name="Dup Stage",
            stages=[
                StageDefinition(stage_id="s1", name="A", sequence=1),
                StageDefinition(stage_id="s1", name="B", sequence=2),
            ],
        )

    with pytest.raises(ValidationError):
        WorkflowDefinition(
            name="Bad Dep",
            stages=[
                StageDefinition(stage_id="s1", name="A", sequence=1, depends_on=["missing"])
            ],
        )

    run = WorkflowRun(project_id="proj-1", workflow_definition_id=wf_def.workflow_definition_id)
    assert run.status == WorkflowStatus.CREATED
    assert run.version == 1

    stage = WorkflowStage(stage_id="s1", workflow_id=run.workflow_id, name="Stage 1", sequence=1)
    assert stage.created_at.tzinfo == UTC

    item = WorkItem(
        workflow_id=run.workflow_id,
        stage_id="s1",
        title="Task 1",
        assigned_agent_id="agent_a",
    )
    assert item.priority == 0

    apr = ApprovalRequest(workflow_id=run.workflow_id, stage_id="s1", artifact_version=1)
    assert apr.status == ApprovalStatus.PENDING

    evt = WorkflowEvent(
        workflow_id=run.workflow_id,
        event_type="workflow.created",
        actor_type="user",
        actor_id="alice",
        safe_metadata={"secret": "gsk_1234567890abcdefghijklmnop"},
    )
    assert "gsk_1234567890abcdefghijklmnop" not in str(evt.safe_metadata)
