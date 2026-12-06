"""Unit tests for ConflictDetector and MergeCoordinator with real Git worktrees."""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from torq_studio.config import StudioSettings
from torq_studio.development.conflict_detector import ConflictDetector, TaskChangesetBundle
from torq_studio.development.contracts import (
    CodeChangeSet,
    FileOperation,
    ProposedFileChange,
    compute_sha256_text,
)
from torq_studio.development.file_ownership import FileOwnershipManager
from torq_studio.development.merge_coordinator import (
    MergeCoordinator,
    snapshot_workspace_text_hashes,
)
from torq_studio.development.worktree_manager import WorktreeManager
from torq_studio.errors import MergeConflictError
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import (
    Project,
    StageDefinition,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStage,
    WorkItem,
)
from torq_studio.persistence.factory_store import FactoryStore

if TYPE_CHECKING:
    from pathlib import Path


def _run_git(cwd: Path, *args: str) -> str:
    exe = shutil.which("git")
    assert exe is not None
    proc = subprocess.run(  # noqa: S603
        [exe, *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_git(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "shared.py").write_text("A = 1\nB = 2\n", encoding="utf-8")
    _run_git(repo, "init")
    _run_git(repo, "config", "user.name", "T")
    _run_git(repo, "config", "user.email", "t@local.invalid")
    _run_git(repo, "add", ".")
    _run_git(repo, "commit", "-m", "base")
    return _run_git(repo, "rev-parse", "HEAD")


def _setup_merge_infra(tmp_path: Path, repo: Path):
    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=tmp_path / "studio_data",
        studio_db_path=tmp_path / "studio.db",
    )
    store = FactoryStore(settings=settings)
    bus = WorkflowEventBus(store)
    proj = store.save_project(Project(project_id="proj-m", name="M", workspace_root=str(repo)))
    wf_def = WorkflowDefinition(
        workflow_definition_id="def-m",
        name="M",
        description="M",
        stages=[StageDefinition(stage_id="implementation", name="Impl", sequence=1)],
    )
    store.save_workflow_definition(wf_def)
    run = WorkflowRun(
        workflow_id="wf-m", project_id=proj.project_id, workflow_definition_id="def-m"
    )
    store.create_workflow_bundle(
        run,
        [WorkflowStage(workflow_id="wf-m", stage_id="implementation", name="Impl", sequence=1)],
        [
            WorkItem(
                work_item_id="wi-1",
                workflow_id="wf-m",
                stage_id="implementation",
                title="T1",
                assigned_agent_id="developer_agent",
            ),
            WorkItem(
                work_item_id="wi-2",
                workflow_id="wf-m",
                stage_id="implementation",
                title="T2",
                assigned_agent_id="developer_agent",
            ),
        ],
        [],
    )
    wm = WorktreeManager(settings=settings, store=store, event_bus=bus)
    cd = ConflictDetector(store=store, event_bus=bus)
    mc = MergeCoordinator(store=store, event_bus=bus, worktree_manager=wm, conflict_detector=cd)
    return store, bus, proj, wm, cd, mc


@pytest.mark.asyncio
async def test_conservative_same_file_conflict_blocks_merge_even_without_git_hunk_overlap(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    head = _init_git(repo)
    store, _, proj, wm, _, mc = _setup_merge_infra(tmp_path, repo)

    mirror = wm.ensure_managed_mirror(
        project_id=proj.project_id, workflow_id="wf-m", source_workspace=repo, baseline_commit=head
    )
    int_wt = wm.create_or_get_integration_worktree(
        project_id=proj.project_id, workflow_id="wf-m", mirror_path=mirror, base_commit=head
    )
    wt1 = wm.create_task_worktree(
        project_id=proj.project_id,
        workflow_id="wf-m",
        work_item_id="wi-1",
        execution_id="e1",
        batch_id="b1",
        mirror_path=mirror,
        base_commit=head,
    )
    wt2 = wm.create_task_worktree(
        project_id=proj.project_id,
        workflow_id="wf-m",
        work_item_id="wi-2",
        execution_id="e2",
        batch_id="b1",
        mirror_path=mirror,
        base_commit=head,
    )
    # Disjoint lines of the SAME file still must trigger conservative conflict
    (wt1.worktree_path / "shared.py").write_text("A = 10\nB = 2\n", encoding="utf-8")
    (wt2.worktree_path / "shared.py").write_text("A = 1\nB = 20\n", encoding="utf-8")

    b1 = TaskChangesetBundle(
        work_item_id="wi-1",
        task_id="T1",
        execution_id="e1",
        baseline_commit=head,
        engineering_plan_version=1,
        changeset=None,
        worktree=wt1,
        actual_modified_paths=["shared.py"],
    )
    b2 = TaskChangesetBundle(
        work_item_id="wi-2",
        task_id="T2",
        execution_id="e2",
        baseline_commit=head,
        engineering_plan_version=1,
        changeset=None,
        worktree=wt2,
        actual_modified_paths=["shared.py"],
    )

    out = await mc.integrate_batch(
        batch_id="b1",
        workflow_id="wf-m",
        project_id=proj.project_id,
        stage_id="implementation",
        integration_worktree=int_wt,
        expected_baseline_commit=head,
        expected_plan_version=1,
        bundles=[b1, b2],
    )
    assert out.succeeded is False
    assert out.conflict_report is not None
    assert out.conflict_report.findings[0].conflict_type == "same_file_write_overlap"
    assert store.list_conflict_reports("wf-m")
    # Both worktrees preserved for inspection; user repo untouched
    assert (repo / "shared.py").read_text(encoding="utf-8") == "A = 1\nB = 2\n"


@pytest.mark.asyncio
async def test_disjoint_merge_and_user_edit_protection_before_apply(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    head = _init_git(repo)
    store, bus, proj, wm, _, mc = _setup_merge_infra(tmp_path, repo)
    fo = FileOwnershipManager(store=store, event_bus=bus)
    init_hashes = snapshot_workspace_text_hashes(repo)

    mirror = wm.ensure_managed_mirror(
        project_id=proj.project_id, workflow_id="wf-m", source_workspace=repo, baseline_commit=head
    )
    int_wt = wm.create_or_get_integration_worktree(
        project_id=proj.project_id, workflow_id="wf-m", mirror_path=mirror, base_commit=head
    )
    wt1 = wm.create_task_worktree(
        project_id=proj.project_id,
        workflow_id="wf-m",
        work_item_id="wi-1",
        execution_id="e1",
        batch_id="b1",
        mirror_path=mirror,
        base_commit=head,
    )
    wt2 = wm.create_task_worktree(
        project_id=proj.project_id,
        workflow_id="wf-m",
        work_item_id="wi-2",
        execution_id="e2",
        batch_id="b1",
        mirror_path=mirror,
        base_commit=head,
    )

    c1 = fo.acquire_claim(
        project_id=proj.project_id,
        workflow_id="wf-m",
        work_item_id="wi-1",
        execution_id="e1",
        worker_id="w1",
        workspace_root=repo,
        relative_paths=["a.py"],
        fencing_token=1,
    )
    c2 = fo.acquire_claim(
        project_id=proj.project_id,
        workflow_id="wf-m",
        work_item_id="wi-2",
        execution_id="e2",
        worker_id="w2",
        workspace_root=repo,
        relative_paths=["b.py"],
        fencing_token=1,
    )
    (wt1.worktree_path / "a.py").write_text("VAL_A = 1\n", encoding="utf-8")
    (wt2.worktree_path / "b.py").write_text("VAL_B = 2\n", encoding="utf-8")

    b1 = TaskChangesetBundle(
        work_item_id="wi-1",
        task_id="T1",
        execution_id="e1",
        baseline_commit=head,
        engineering_plan_version=1,
        changeset=CodeChangeSet(
            project_id=proj.project_id,
            workflow_id="wf-m",
            work_item_id="wi-1",
            execution_id="e1",
            engineering_plan_version=1,
            task_id="T1",
            changes=[
                ProposedFileChange(
                    relative_path="a.py",
                    operation=FileOperation.CREATE,
                    new_content="VAL_A = 1\n",
                    content_sha256=compute_sha256_text("VAL_A = 1\n"),
                    reason="A",
                    related_task_id="T1",
                    related_requirement_ids=["FR-001"],
                )
            ],
            total_files=1,
        ),
        worktree=wt1,
        claim=c1,
        actual_modified_paths=["a.py"],
    )
    b2 = TaskChangesetBundle(
        work_item_id="wi-2",
        task_id="T2",
        execution_id="e2",
        baseline_commit=head,
        engineering_plan_version=1,
        changeset=None,
        worktree=wt2,
        claim=c2,
        actual_modified_paths=["b.py"],
    )

    out = await mc.integrate_batch(
        batch_id="b1",
        workflow_id="wf-m",
        project_id=proj.project_id,
        stage_id="implementation",
        integration_worktree=int_wt,
        expected_baseline_commit=head,
        expected_plan_version=1,
        bundles=[b1, b2],
    )
    assert out.succeeded is True
    assert out.merged_work_item_ids == ["wi-1", "wi-2"]
    assert (int_wt.worktree_path / "a.py").exists()
    assert (int_wt.worktree_path / "b.py").exists()

    # Simulate user creating a conflicting file in real workspace mid-flight -> refused cleanly!
    (repo / "a.py").write_text("USER_EDITED = True\n", encoding="utf-8")
    with pytest.raises(MergeConflictError, match="refusing overwrite"):
        mc.apply_integrated_to_project_workspace(
            project_id=proj.project_id,
            workflow_id="wf-m",
            stage_id="implementation",
            project_workspace_root=repo,
            integration_worktree=int_wt,
            initial_baseline_commit=head,
            initial_workspace_hashes=init_hashes,
            engineering_plan_version=1,
            task_owners_by_path={
                "a.py": ("T1", "wi-1", ["FR-001"]),
                "b.py": ("T2", "wi-2", ["FR-001"]),
            },
        )
    assert (repo / "a.py").read_text(encoding="utf-8") == "USER_EDITED = True\n"
    (repo / "a.py").unlink()

    # Without user conflict, atomic apply writes both integrated files via ChangeManager
    applied = mc.apply_integrated_to_project_workspace(
        project_id=proj.project_id,
        workflow_id="wf-m",
        stage_id="implementation",
        project_workspace_root=repo,
        integration_worktree=int_wt,
        initial_baseline_commit=head,
        initial_workspace_hashes=init_hashes,
        engineering_plan_version=1,
        task_owners_by_path={
            "a.py": ("T1", "wi-1", ["FR-001"]),
            "b.py": ("T2", "wi-2", ["FR-001"]),
        },
    )
    assert applied.applied is True
    assert set(applied.created_files) == {"a.py", "b.py"}
    assert (repo / "a.py").exists() and (repo / "b.py").exists()
