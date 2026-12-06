"""Unit tests for FileOwnershipManager and real Git WorktreeManager isolation."""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from torq_studio.concurrency.contracts import ClaimMode, WorktreeStatus
from torq_studio.config import StudioSettings
from torq_studio.development.file_ownership import (
    FileOwnershipManager,
    normalize_claim_path,
    paths_overlap,
)
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.development.worktree_manager import WorktreeManager
from torq_studio.errors import OwnershipConflictError, WorkspaceSecurityError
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


def _git_init_repo(repo_dir: Path) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / "README.md").write_text("# Demo\n", encoding="utf-8")
    _run_git(repo_dir, "init")
    _run_git(repo_dir, "config", "user.name", "Test")
    _run_git(repo_dir, "config", "user.email", "t@local.invalid")
    _run_git(repo_dir, "add", ".")
    _run_git(repo_dir, "commit", "-m", "init")
    return _run_git(repo_dir, "rev-parse", "HEAD")


def test_file_ownership_normalization_directory_overlap_case_and_fencing(tmp_path: Path) -> None:
    ws = tmp_path / "proj"
    ws.mkdir()
    settings = StudioSettings(_env_file=None, studio_db_path=tmp_path / "studio.db")
    store = FactoryStore(settings=settings)
    bus = WorkflowEventBus(store)
    proj = store.save_project(Project(project_id="proj-fo", name="FO", workspace_root=str(ws)))
    wf_def = WorkflowDefinition(
        workflow_definition_id="def-fo",
        name="D",
        description="D",
        stages=[StageDefinition(stage_id="s1", name="S1", sequence=1)],
    )
    store.save_workflow_definition(wf_def)
    run = WorkflowRun(
        workflow_id="wf-fo", project_id=proj.project_id, workflow_definition_id="def-fo"
    )
    store.create_workflow_bundle(
        run,
        [WorkflowStage(workflow_id="wf-fo", stage_id="s1", name="S1", sequence=1)],
        [
            WorkItem(
                work_item_id="wi-1",
                workflow_id="wf-fo",
                stage_id="s1",
                title="T1",
                assigned_agent_id="developer_agent",
            ),
            WorkItem(
                work_item_id="wi-2",
                workflow_id="wf-fo",
                stage_id="s1",
                title="T2",
                assigned_agent_id="developer_agent",
            ),
        ],
        [],
    )

    guard = PathGuard(WorkspacePolicy(authorized_project_root=ws))
    assert normalize_claim_path("src/./mod.py", guard) == ("src/mod.py", False)
    assert paths_overlap("src/", True, "src/mod.py", False) is True
    assert paths_overlap("src/a.py", False, "src/b.py", False) is False
    if os.name == "nt":
        assert paths_overlap("Src/Mod.py", False, "src/mod.py", False) is True

    mgr = FileOwnershipManager(store=store, event_bus=bus)

    # Compatible READ claims allowed
    r1 = mgr.acquire_claim(
        project_id=proj.project_id,
        workflow_id="wf-fo",
        work_item_id="wi-1",
        execution_id="e1",
        worker_id="w1",
        workspace_root=ws,
        relative_paths=["src/spec.md"],
        fencing_token=1,
        claim_mode=ClaimMode.READ,
    )
    r2 = mgr.acquire_claim(
        project_id=proj.project_id,
        workflow_id="wf-fo",
        work_item_id="wi-2",
        execution_id="e2",
        worker_id="w2",
        workspace_root=ws,
        relative_paths=["src/spec.md"],
        fencing_token=1,
        claim_mode=ClaimMode.READ,
    )
    # WRITE conflicts with active READ
    with pytest.raises(OwnershipConflictError):
        mgr.acquire_claim(
            project_id=proj.project_id,
            workflow_id="wf-fo",
            work_item_id="wi-3",
            execution_id="e3",
            worker_id="w3",
            workspace_root=ws,
            relative_paths=["src/spec.md"],
            fencing_token=1,
            claim_mode=ClaimMode.WRITE,
        )
    mgr.release_claim(r1)
    mgr.release_claim(r2)

    # Parent dir write claim vs child file write conflict + out-of-scope rejection + fencing check
    c1 = mgr.acquire_claim(
        project_id=proj.project_id,
        workflow_id="wf-fo",
        work_item_id="wi-1",
        execution_id="e1",
        worker_id="w1",
        workspace_root=ws,
        relative_paths=["src/"],
        fencing_token=1,
        claim_mode=ClaimMode.WRITE,
    )
    with pytest.raises(OwnershipConflictError):
        mgr.acquire_claim(
            project_id=proj.project_id,
            workflow_id="wf-fo",
            work_item_id="wi-2",
            execution_id="e2",
            worker_id="w2",
            workspace_root=ws,
            relative_paths=["src/app.py"],
            fencing_token=1,
            claim_mode=ClaimMode.WRITE,
        )

    # Unauthorized write path outside claimed scope fails closed
    with pytest.raises(OwnershipConflictError, match="exceed claimed scope"):
        mgr.verify_claim_and_proposed_paths(
            claim=c1,
            expected_fencing_token=1,
            workspace_root=ws,
            proposed_paths=["tests/evil.py"],
        )

    # Stale fencing token fails closed
    with pytest.raises(OwnershipConflictError, match="Fencing token mismatch"):
        mgr.verify_claim_and_proposed_paths(
            claim=c1,
            expected_fencing_token=99,
            workspace_root=ws,
            proposed_paths=["src/app.py"],
        )


def test_real_git_worktree_isolation_dirty_fallback_and_safe_cleanup(tmp_path: Path) -> None:
    repo = tmp_path / "user_repo"
    head = _git_init_repo(repo)
    data_dir = tmp_path / "studio_data"
    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=data_dir,
        studio_db_path=tmp_path / "studio.db",
    )
    store = FactoryStore(settings=settings)
    bus = WorkflowEventBus(store)
    proj = store.save_project(Project(project_id="proj-wt", name="WT", workspace_root=str(repo)))
    wf_def = WorkflowDefinition(
        workflow_definition_id="def-wt",
        name="D",
        description="D",
        stages=[StageDefinition(stage_id="s1", name="S1", sequence=1)],
    )
    store.save_workflow_definition(wf_def)
    run = WorkflowRun(
        workflow_id="wf-wt", project_id=proj.project_id, workflow_definition_id="def-wt"
    )
    store.create_workflow_bundle(
        run,
        [WorkflowStage(workflow_id="wf-wt", stage_id="s1", name="S1", sequence=1)],
        [],
        [],
    )

    wm = WorktreeManager(settings=settings, store=store, event_bus=bus)
    non_git = tmp_path / "plain_dir"
    non_git.mkdir()
    assert wm.inspect_project_baseline(non_git).is_git_repo is False

    base = wm.inspect_project_baseline(repo)
    assert base.is_git_repo is True
    assert base.is_clean is True
    assert base.baseline_commit == head

    # Dirty working tree detected read-only without mutating user file
    (repo / "scratch.txt").write_text("user local edit\n", encoding="utf-8")
    dirty_base = wm.inspect_project_baseline(repo)
    assert dirty_base.is_git_repo is True
    assert dirty_base.is_clean is False
    assert (repo / "scratch.txt").exists()
    (repo / "scratch.txt").unlink()

    mirror = wm.ensure_managed_mirror(
        project_id=proj.project_id,
        workflow_id="wf-wt",
        source_workspace=repo,
        baseline_commit=head,
    )
    wt_a = wm.create_task_worktree(
        project_id=proj.project_id,
        workflow_id="wf-wt",
        work_item_id="wi-a",
        execution_id="exec-a",
        batch_id="batch-0",
        mirror_path=mirror,
        base_commit=head,
    )
    wt_b = wm.create_task_worktree(
        project_id=proj.project_id,
        workflow_id="wf-wt",
        work_item_id="wi-b",
        execution_id="exec-b",
        batch_id="batch-0",
        mirror_path=mirror,
        base_commit=head,
    )
    assert wt_a.worktree_path != wt_b.worktree_path
    assert wt_a.branch_name != wt_b.branch_name
    assert wm.verify_worktree_identity(wt_a) is True
    assert wm.verify_worktree_identity(wt_b) is True

    # Modifying file inside wt_a never alters user repo or wt_b
    (wt_a.worktree_path / "only_a.py").write_text("x = 1\n", encoding="utf-8")
    assert not (repo / "only_a.py").exists()
    assert not (wt_b.worktree_path / "only_a.py").exists()

    # Preserved recovery worktree cannot be deleted without force=True
    wm.mark_preserved_for_recovery(wt_a)
    assert wm.remove_worktree(wt_a, force=False) is False
    assert wt_a.worktree_path.exists()
    assert wm.remove_worktree(wt_b, force=False) is True
    assert not wt_b.worktree_path.exists()

    # Arbitrary path escape is refused by _assert_inside_managed_root
    with pytest.raises(WorkspaceSecurityError):
        wm._assert_inside_managed_root(repo, project_id=proj.project_id, workflow_id="wf-wt")
    recs = {r["worktree_id"]: r for r in store.list_worktree_records(workflow_id="wf-wt")}
    assert recs[wt_a.worktree_id]["status"] == WorktreeStatus.PRESERVED_FOR_RECOVERY.value
    assert recs[wt_b.worktree_id]["status"] == WorktreeStatus.CLEANED.value
