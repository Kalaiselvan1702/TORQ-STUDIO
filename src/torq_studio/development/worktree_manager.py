"""Managed Git mirror and isolated per-task / integration worktree controller."""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from torq_code.workspace import is_symlink_or_junction, validate_safe_identifier
from torq_studio.concurrency.contracts import WorktreeStatus, utc_now
from torq_studio.errors import WorkspaceSecurityError
from torq_studio.orchestration.events import (
    EVENT_WORKTREE_CLEANUP_FAILED,
    EVENT_WORKTREE_CREATED,
    EVENT_WORKTREE_PRESERVED,
    EVENT_WORKTREE_REMOVED,
    EVENT_WORKTREE_VERIFIED,
    WorkflowEventBus,
)

if TYPE_CHECKING:
    from torq_studio.config import StudioSettings
    from torq_studio.persistence.factory_store import FactoryStore


@dataclass(frozen=True)
class GitBaselineStatus:
    """Read-only inspection result of the target user workspace repository."""

    workspace_root: Path
    is_git_repo: bool
    is_clean: bool
    baseline_commit: str | None
    reason: str | None = None


@dataclass
class ManagedWorktree:
    """Validated isolated worktree allocated for a single task or integration wave."""

    worktree_id: str
    project_id: str
    workflow_id: str
    work_item_id: str | None
    execution_id: str | None
    batch_id: str | None
    branch_name: str
    worktree_path: Path
    repo_mirror_path: Path
    baseline_commit: str
    status: WorktreeStatus = WorktreeStatus.ACTIVE


class WorktreeManager:
    """Manages local Git mirrors and isolated worktrees strictly inside ~/.torq/worktrees."""

    def __init__(
        self,
        *,
        settings: StudioSettings,
        store: FactoryStore,
        event_bus: WorkflowEventBus,
    ) -> None:
        self.settings = settings
        self.store = store
        self.events = event_bus

    def _safe_git_env(self, empty_hooks_dir: Path) -> dict[str, str]:
        """Minimal sanitized environment blocking prompts, hooks, and inherited config."""
        empty_hooks_dir.mkdir(parents=True, exist_ok=True)
        env: dict[str, str] = {}
        for key in (
            "PATH",
            "PATHEXT",
            "SYSTEMROOT",
            "COMSPEC",
            "WINDIR",
            "TEMP",
            "TMP",
            "HOME",
        ):
            val = os.environ.get(key)
            if val:
                env[key] = val
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_ASKPASS"] = ""
        env["GIT_CONFIG_GLOBAL"] = str(empty_hooks_dir / "gitconfig.empty")
        if not (empty_hooks_dir / "gitconfig.empty").exists():
            (empty_hooks_dir / "gitconfig.empty").write_text("", encoding="utf-8")
        return env

    def _run_git(
        self,
        args: list[str],
        *,
        cwd: Path,
        hooks_dir: Path,
        timeout: float = 30.0,
    ) -> subprocess.CompletedProcess[str]:
        """Execute fixed Git argument list with shell=False and inherited hooks disabled."""
        cmd = [
            "git",
            "-c",
            f"core.hooksPath={hooks_dir}",
            "-c",
            "core.symlinks=false",
            "-c",
            "submodule.recurse=false",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.fsmonitor=false",
            *args,
        ]
        return subprocess.run(  # noqa: S603
            cmd,
            cwd=str(cwd),
            env=self._safe_git_env(hooks_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )

    def _managed_wf_root(self, project_id: str, workflow_id: str, *, create: bool = False) -> Path:
        base = self.settings.resolve_studio_worktrees_dir(create=create)
        safe_proj = validate_safe_identifier(project_id, "project_id")
        safe_wf = validate_safe_identifier(workflow_id, "workflow_id")
        wf_root = (base / safe_proj / safe_wf).resolve()
        wf_root.relative_to(base)
        if is_symlink_or_junction(wf_root):
            raise WorkspaceSecurityError(
                f"Managed worktree root cannot be symlink/junction: {wf_root}",
                safe_detail="managed_root_symlink",
            )
        if create:
            wf_root.mkdir(parents=True, exist_ok=True)
        return wf_root

    def _assert_inside_managed_root(
        self, target: Path, *, project_id: str, workflow_id: str
    ) -> Path:
        wf_root = self._managed_wf_root(project_id, workflow_id, create=False)
        resolved = target.resolve()
        if resolved == wf_root:
            raise WorkspaceSecurityError(
                "Target worktree path must be a nested subdirectory, not managed root itself.",
                safe_detail="unsafe_worktree_target",
            )
        try:
            resolved.relative_to(wf_root)
        except ValueError as exc:
            raise WorkspaceSecurityError(
                f"Path '{resolved}' escapes managed worktree root '{wf_root}'.",
                safe_detail="worktree_root_escape",
            ) from exc
        if is_symlink_or_junction(resolved):
            raise WorkspaceSecurityError(
                f"Worktree path cannot be symlink or junction: {resolved}",
                safe_detail="worktree_symlink",
            )
        return resolved

    def inspect_project_baseline(self, workspace_root: str | Path) -> GitBaselineStatus:
        """Read-only Git baseline check; never modifies, stashes, or commits in user repo."""
        ws = Path(workspace_root).expanduser().resolve()
        if not ws.is_dir():
            return GitBaselineStatus(ws, False, False, None, "workspace_missing")
        hooks_tmp = self.settings.resolve_studio_worktrees_dir(create=True) / ".empty_hooks"
        inside = self._run_git(["rev-parse", "--is-inside-work-tree"], cwd=ws, hooks_dir=hooks_tmp)
        if inside.returncode != 0 or inside.stdout.strip().lower() != "true":
            return GitBaselineStatus(ws, False, False, None, "not_a_git_repository")
        head = self._run_git(["rev-parse", "HEAD"], cwd=ws, hooks_dir=hooks_tmp)
        if head.returncode != 0 or not head.stdout.strip():
            return GitBaselineStatus(ws, True, False, None, "missing_head_commit")
        status = self._run_git(["status", "--porcelain"], cwd=ws, hooks_dir=hooks_tmp)
        if status.returncode != 0:
            return GitBaselineStatus(ws, True, False, head.stdout.strip(), "git_status_failed")
        is_clean = status.stdout.strip() == ""
        return GitBaselineStatus(
            workspace_root=ws,
            is_git_repo=True,
            is_clean=is_clean,
            baseline_commit=head.stdout.strip(),
            reason=None if is_clean else "dirty_user_working_tree",
        )

    def ensure_managed_mirror(
        self,
        *,
        project_id: str,
        workflow_id: str,
        source_workspace: str | Path,
        baseline_commit: str,
    ) -> Path:
        """Create local bare mirror inside managed worktrees dir without mutating user repo."""
        wf_root = self._managed_wf_root(project_id, workflow_id, create=True)
        hooks_dir = wf_root / ".hooks_empty"
        mirror_dir = wf_root / "mirror.git"
        if mirror_dir.exists():
            return mirror_dir
        src = Path(source_workspace).expanduser().resolve()
        res = self._run_git(
            ["clone", "--bare", "--no-hardlinks", str(src), str(mirror_dir)],
            cwd=wf_root,
            hooks_dir=hooks_dir,
        )
        if res.returncode != 0:
            raise WorkspaceSecurityError(
                f"Failed to create isolated managed mirror: {res.stderr.strip()}",
                safe_detail="managed_mirror_failed",
            )
        # Ensure mirror does not keep external push URLs
        self._run_git(
            ["remote", "remove", "origin"],
            cwd=mirror_dir,
            hooks_dir=hooks_dir,
        )
        verify = self._run_git(
            ["rev-parse", "--verify", f"{baseline_commit}^{{commit}}"],
            cwd=mirror_dir,
            hooks_dir=hooks_dir,
        )
        if verify.returncode != 0:
            raise WorkspaceSecurityError(
                f"Baseline commit '{baseline_commit}' missing in managed mirror.",
                safe_detail="baseline_commit_missing",
            )
        return mirror_dir

    def create_task_worktree(
        self,
        *,
        project_id: str,
        workflow_id: str,
        work_item_id: str,
        execution_id: str,
        batch_id: str | None,
        mirror_path: Path,
        base_commit: str,
    ) -> ManagedWorktree:
        """Allocate an isolated worktree + unique branch for a single task execution."""
        wf_root = self._managed_wf_root(project_id, workflow_id, create=True)
        hooks_dir = wf_root / ".hooks_empty"
        safe_wi = validate_safe_identifier(work_item_id, "work_item_id")
        safe_exec = validate_safe_identifier(execution_id, "execution_id")
        wt_id = f"wt-{uuid.uuid4().hex[:10]}"
        branch_name = f"torq/task/{safe_wi}/{safe_exec}"
        wt_path = (wf_root / "tasks" / f"{safe_wi}_{safe_exec}").resolve()
        wt_path.parent.mkdir(parents=True, exist_ok=True)
        self._assert_inside_managed_root(wt_path, project_id=project_id, workflow_id=workflow_id)

        res = self._run_git(
            ["worktree", "add", "-b", branch_name, str(wt_path), base_commit],
            cwd=mirror_path,
            hooks_dir=hooks_dir,
        )
        if res.returncode != 0:
            raise WorkspaceSecurityError(
                f"Failed creating task worktree: {res.stderr.strip()}",
                safe_detail="worktree_create_failed",
            )

        wt = ManagedWorktree(
            worktree_id=wt_id,
            project_id=project_id,
            workflow_id=workflow_id,
            work_item_id=work_item_id,
            execution_id=execution_id,
            batch_id=batch_id,
            branch_name=branch_name,
            worktree_path=wt_path,
            repo_mirror_path=mirror_path,
            baseline_commit=base_commit,
        )
        self.store.save_worktree_record(
            worktree_id=wt.worktree_id,
            project_id=project_id,
            workflow_id=workflow_id,
            work_item_id=work_item_id,
            execution_id=execution_id,
            batch_id=batch_id,
            branch_name=branch_name,
            worktree_path=str(wt_path),
            repo_mirror_path=str(mirror_path),
            baseline_commit=base_commit,
            head_commit=base_commit,
            status=WorktreeStatus.ACTIVE.value,
            created_at=utc_now(),
        )
        self.events.emit(
            workflow_id=workflow_id,
            project_id=project_id,
            work_item_id=work_item_id,
            event_type=EVENT_WORKTREE_CREATED,
            actor_type="worktree_manager",
            actor_id="worktree_manager",
            safe_metadata={
                "worktree_id": wt.worktree_id,
                "execution_id": execution_id,
                "branch_name": branch_name,
                "baseline_commit": base_commit,
            },
        )
        return wt

    def create_or_get_integration_worktree(
        self,
        *,
        project_id: str,
        workflow_id: str,
        mirror_path: Path,
        base_commit: str,
    ) -> ManagedWorktree:
        """Create or verify the single managed integration worktree for ``workflow_id``."""
        wf_root = self._managed_wf_root(project_id, workflow_id, create=True)
        hooks_dir = wf_root / ".hooks_empty"
        int_path = (wf_root / "integration").resolve()
        branch_name = f"torq/integration/{validate_safe_identifier(workflow_id, 'workflow_id')}"
        if int_path.is_dir():
            head = self.get_worktree_head(int_path, project_id=project_id, workflow_id=workflow_id)
            return ManagedWorktree(
                worktree_id=f"wt-int-{workflow_id}",
                project_id=project_id,
                workflow_id=workflow_id,
                work_item_id=None,
                execution_id=None,
                batch_id=None,
                branch_name=branch_name,
                worktree_path=int_path,
                repo_mirror_path=mirror_path,
                baseline_commit=head or base_commit,
            )

        self._assert_inside_managed_root(int_path, project_id=project_id, workflow_id=workflow_id)
        res = self._run_git(
            ["worktree", "add", "-b", branch_name, str(int_path), base_commit],
            cwd=mirror_path,
            hooks_dir=hooks_dir,
        )
        if res.returncode != 0:
            raise WorkspaceSecurityError(
                f"Failed creating integration worktree: {res.stderr.strip()}",
                safe_detail="integration_worktree_failed",
            )
        wt = ManagedWorktree(
            worktree_id=f"wt-int-{workflow_id}",
            project_id=project_id,
            workflow_id=workflow_id,
            work_item_id=None,
            execution_id=None,
            batch_id=None,
            branch_name=branch_name,
            worktree_path=int_path,
            repo_mirror_path=mirror_path,
            baseline_commit=base_commit,
        )
        self.store.save_worktree_record(
            worktree_id=wt.worktree_id,
            project_id=project_id,
            workflow_id=workflow_id,
            work_item_id=None,
            execution_id=None,
            batch_id=None,
            branch_name=branch_name,
            worktree_path=str(int_path),
            repo_mirror_path=str(mirror_path),
            baseline_commit=base_commit,
            head_commit=base_commit,
            status=WorktreeStatus.ACTIVE.value,
            created_at=utc_now(),
        )
        return wt

    def verify_worktree_identity(self, worktree: ManagedWorktree) -> bool:
        """Verify worktree directory exists inside managed root and is free of symlinks."""
        try:
            self._assert_inside_managed_root(
                worktree.worktree_path,
                project_id=worktree.project_id,
                workflow_id=worktree.workflow_id,
            )
        except WorkspaceSecurityError:
            return False
        if not worktree.worktree_path.is_dir():
            return False
        self.events.emit(
            workflow_id=worktree.workflow_id,
            project_id=worktree.project_id,
            work_item_id=worktree.work_item_id,
            event_type=EVENT_WORKTREE_VERIFIED,
            actor_type="worktree_manager",
            actor_id="worktree_manager",
            safe_metadata={"worktree_id": worktree.worktree_id},
        )
        return True

    def get_worktree_head(
        self, wt_path: Path, *, project_id: str, workflow_id: str
    ) -> str | None:
        """Return HEAD commit hash of an isolated managed worktree."""
        wf_root = self._managed_wf_root(project_id, workflow_id, create=False)
        res = self._run_git(
            ["rev-parse", "HEAD"],
            cwd=wt_path,
            hooks_dir=wf_root / ".hooks_empty",
        )
        return res.stdout.strip() if res.returncode == 0 else None

    def mark_preserved_for_recovery(self, worktree: ManagedWorktree) -> None:
        """Preserve a worktree explicitly during failure/crash/conflict so evidence is not lost."""
        head = self.get_worktree_head(
            worktree.worktree_path,
            project_id=worktree.project_id,
            workflow_id=worktree.workflow_id,
        )
        self.store.save_worktree_record(
            worktree_id=worktree.worktree_id,
            project_id=worktree.project_id,
            workflow_id=worktree.workflow_id,
            work_item_id=worktree.work_item_id,
            execution_id=worktree.execution_id,
            batch_id=worktree.batch_id,
            branch_name=worktree.branch_name,
            worktree_path=str(worktree.worktree_path),
            repo_mirror_path=str(worktree.repo_mirror_path),
            baseline_commit=worktree.baseline_commit,
            head_commit=head,
            status=WorktreeStatus.PRESERVED_FOR_RECOVERY.value,
            created_at=utc_now(),
        )
        self.events.emit(
            workflow_id=worktree.workflow_id,
            project_id=worktree.project_id,
            work_item_id=worktree.work_item_id,
            event_type=EVENT_WORKTREE_PRESERVED,
            actor_type="worktree_manager",
            actor_id="worktree_manager",
            safe_metadata={"worktree_id": worktree.worktree_id},
        )

    def remove_worktree(self, worktree: ManagedWorktree, *, force: bool = False) -> bool:
        """Safely remove a completed managed worktree strictly within managed root."""
        records = self.store.list_worktree_records(workflow_id=worktree.workflow_id)
        rec = next((r for r in records if r["worktree_id"] == worktree.worktree_id), None)
        if rec and rec["status"] == WorktreeStatus.PRESERVED_FOR_RECOVERY.value and not force:
            return False

        try:
            self._assert_inside_managed_root(
                worktree.worktree_path,
                project_id=worktree.project_id,
                workflow_id=worktree.workflow_id,
            )
            wf_root = self._managed_wf_root(worktree.project_id, worktree.workflow_id, create=False)
            hooks_dir = wf_root / ".hooks_empty"
            self._run_git(
                ["worktree", "remove", "--force", str(worktree.worktree_path)],
                cwd=worktree.repo_mirror_path,
                hooks_dir=hooks_dir,
            )
            if worktree.worktree_path.exists():
                shutil.rmtree(worktree.worktree_path, ignore_errors=False)
        except Exception as exc:
            self.events.emit(
                workflow_id=worktree.workflow_id,
                project_id=worktree.project_id,
                work_item_id=worktree.work_item_id,
                event_type=EVENT_WORKTREE_CLEANUP_FAILED,
                actor_type="worktree_manager",
                actor_id="worktree_manager",
                safe_metadata={"worktree_id": worktree.worktree_id, "error": str(exc)},
            )
            return False

        self.store.save_worktree_record(
            worktree_id=worktree.worktree_id,
            project_id=worktree.project_id,
            workflow_id=worktree.workflow_id,
            work_item_id=worktree.work_item_id,
            execution_id=worktree.execution_id,
            batch_id=worktree.batch_id,
            branch_name=worktree.branch_name,
            worktree_path=str(worktree.worktree_path),
            repo_mirror_path=str(worktree.repo_mirror_path),
            baseline_commit=worktree.baseline_commit,
            head_commit=None,
            status=WorktreeStatus.CLEANED.value,
            created_at=utc_now(),
            cleaned_at=utc_now(),
        )
        self.events.emit(
            workflow_id=worktree.workflow_id,
            project_id=worktree.project_id,
            work_item_id=worktree.work_item_id,
            event_type=EVENT_WORKTREE_REMOVED,
            actor_type="worktree_manager",
            actor_id="worktree_manager",
            safe_metadata={"worktree_id": worktree.worktree_id},
        )
        return True


__all__ = ["GitBaselineStatus", "ManagedWorktree", "WorktreeManager"]
