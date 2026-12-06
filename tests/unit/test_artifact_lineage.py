"""Unit tests for ArtifactLineageService integrity and version-chain checks."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from torq_studio.agents.contracts import RequirementsAnalysisInput
from torq_studio.config import StudioSettings
from torq_studio.orchestration.approval_manager import ApprovalManager
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore
from torq_studio.quality.artifact_checks import to_artifact_reference
from torq_studio.workflows.composition import WorkflowCompositionService
from torq_studio.workflows.contracts import FullSDLCProjectInput
from torq_studio.workflows.lineage import ArtifactLineageService

if TYPE_CHECKING:
    from pathlib import Path


def _setup(tmp_path: Path):
    settings = StudioSettings(studio_db_path=tmp_path / "studio.db")
    store = FactoryStore(settings=settings)
    artifact_store = ArtifactStore(store, settings=settings)
    event_bus = WorkflowEventBus(store)
    approvals = ApprovalManager(store, artifact_store, event_bus)
    comp = WorkflowCompositionService(
        store=store,
        artifact_store=artifact_store,
        approval_manager=approvals,
        event_bus=event_bus,
    )
    lineage = ArtifactLineageService(store, artifact_store, approvals)
    ws = tmp_path / "ws"
    ws.mkdir()
    run = comp.initialize_project_workflow(
        FullSDLCProjectInput(
            project_name="LineageApp",
            workspace_root=str(ws),
            brief=RequirementsAnalysisInput(
                project_name="LineageApp",
                project_description="Trace artifact versions cleanly.",
            ),
        )
    )
    return run, store, artifact_store, approvals, lineage


def test_lineage_tracks_versions_embedded_refs_and_approval_history(tmp_path: Path) -> None:
    run, _, artifact_store, approvals, lineage = _setup(tmp_path)

    req_v1 = artifact_store.create_artifact(
        project_id=run.project_id,
        workflow_id=run.workflow_id,
        stage_id="requirements_analysis",
        artifact_type="requirements_specification",
        producer_agent_id="requirements_analyst",
        content=json.dumps({"v": 1}),
    )
    apr1 = approvals.create_approval_request(
        workflow_id=run.workflow_id,
        stage_id="requirements_analysis",
        artifact_id=req_v1.artifact_id,
        artifact_version=1,
    )
    approvals.request_changes(
        apr1.approval_id, actor_type="user", actor_id="user", feedback="Add constraint"
    )

    req_v2 = artifact_store.create_revision(
        req_v1.artifact_id,
        producer_agent_id="requirements_analyst",
        content=json.dumps({"v": 2}),
    )
    apr2 = approvals.create_approval_request(
        workflow_id=run.workflow_id,
        stage_id="requirements_analysis",
        artifact_id=req_v2.artifact_id,
        artifact_version=2,
    )
    approvals.approve(apr2.approval_id, actor_type="user", actor_id="user")
    req_v2 = artifact_store.get_artifact(req_v1.artifact_id, version=2) or req_v2

    arch = artifact_store.create_artifact(
        project_id=run.project_id,
        workflow_id=run.workflow_id,
        stage_id="solution_architecture",
        artifact_type="architecture_specification",
        producer_agent_id="solution_architect",
        content=json.dumps(
            {"requirements_ref": to_artifact_reference(req_v2).model_dump(mode="json")}
        ),
    )

    report = lineage.build_workflow_lineage(run.workflow_id)
    assert report.lineage_valid is True
    assert report.lineage_issues == []
    assert any(a.artifact_type == "user_project_brief" for a in report.artifacts)
    assert any(a.artifact_id == req_v1.artifact_id and a.version == 2 for a in report.artifacts)
    arch_entry = next(a for a in report.artifacts if a.artifact_id == arch.artifact_id)
    assert arch_entry.input_artifact_refs[0].artifact_id == req_v1.artifact_id
    assert arch_entry.input_artifact_refs[0].version == 2
    history = lineage.summarize_approval_history(run.workflow_id)
    assert [h["status"] for h in history] == ["changes_requested", "approved"]


def test_lineage_flags_broken_reference_and_unapproved_superseding_revision(
    tmp_path: Path,
) -> None:
    run, _, artifact_store, approvals, lineage = _setup(tmp_path)

    req_v1 = artifact_store.create_artifact(
        project_id=run.project_id,
        workflow_id=run.workflow_id,
        stage_id="requirements_analysis",
        artifact_type="requirements_specification",
        producer_agent_id="requirements_analyst",
        content=json.dumps({"v": 1}),
    )
    apr = approvals.create_approval_request(
        workflow_id=run.workflow_id,
        stage_id="requirements_analysis",
        artifact_id=req_v1.artifact_id,
        artifact_version=1,
    )
    approvals.approve(apr.approval_id, actor_type="user", actor_id="user")

    # Later unapproved v2 created while v1 approval still points to v1
    artifact_store.create_revision(
        req_v1.artifact_id,
        producer_agent_id="requirements_analyst",
        content=json.dumps({"v": 2}),
    )
    artifact_store.create_artifact(
        project_id=run.project_id,
        workflow_id=run.workflow_id,
        stage_id="code_review",
        artifact_type="code_review_report",
        producer_agent_id="code_reviewer",
        content=json.dumps(
            {
                "requirements_reference": {
                    "artifact_id": "nonexistent-req",
                    "version": 1,
                    "artifact_type": "requirements_specification",
                    "producer_agent_id": "requirements_analyst",
                }
            }
        ),
    )

    report = lineage.build_workflow_lineage(run.workflow_id)
    assert report.lineage_valid is False
    assert any("superseded by unapproved v2" in msg for msg in report.lineage_issues)
    assert any(
        "references missing input 'nonexistent-req@v1'" in msg for msg in report.lineage_issues
    )
