"""Deterministic MergeCoordinator integrating verified task worktrees & applying safely."""

from __future__ import annotations

import hashlib
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from torq_code.workspace import is_excluded_dir, is_secret_path, is_symlink_or_junction
from torq_studio.concurrency.contracts import utc_now
from torq_studio.development.change_manager import ChangeManager
from torq_studio.development.command_policy import CommandPolicy
from torq_studio.development.conflict_detector import (
    ConflictDetector,
    ConflictFinding,
    ConflictReport,
    TaskChangesetBundle,
)
from torq_studio.development.contracts import (
    CommandExecutionResult,
    FileOperation,
    ProposedFileChange,
    StructuredCommandRequest,
    compute_sha256_text,
)
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.sandbox_runner import SandboxRunner
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.errors import MergeConflictError
from torq_studio.orchestration.events import (
    EVENT_INTEGRATION_BATCH_COMPLETED,
    EVENT_INTEGRATION_BATCH_FAILED,
    EVENT_INTEGRATION_CONFLICT_DETECTED,
    EVENT_INTEGRATION_STARTED,
    EVENT_INTEGRATION_TASK_MERGED,
    EVENT_INTEGRATION_WORKSPACE_APPLIED,
    WorkflowEventBus,
)

if TYPE_CHECKING:
    from torq_studio.development.worktree_manager import ManagedWorktree, WorktreeManager
    from torq_studio.persistence.factory_store import FactoryStore


@dataclass
class BatchIntegrationOutcome:
    """Result of deterministic batch merge and isolated integration validation."""

    batch_id: str
    succeeded: bool
    integrated_commit: str | None = None
    merged_work_item_ids: list[str] = field(default_factory=list)
    conflict_report: ConflictReport | None = None
    validation_results: list[CommandExecutionResult] = field(default_factory=list)
    error_message: str | None = None
    duration_ms: float = 0.0


@dataclass
class WorkspaceApplicationOutcome:
    """Result of applying the finalized integrated baseline to the real user workspace."""

    applied: bool
    changed_files: list[str] = field(default_factory=list)
    created_files: list[str] = field(default_factory=list)
    snapshot_id: str | None = None
    error_message: str | None = None


def _hash_file_bytes(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot_workspace_text_hashes(root: Path) -> dict[str, str]:
    """Capture SHA-256 text digests of all non-excluded workspace files cleanly."""
    hashes: dict[str, str] = {}
    root_res = root.resolve()
    for cur_root_str, dirs, files in os.walk(root_res, followlinks=False):
        cur_root = Path(cur_root_str)
        dirs[:] = [
            d
            for d in dirs
            if not is_excluded_dir(d)
            and not d.startswith(".git")
            and not d.startswith(".torq")
            and not is_symlink_or_junction(cur_root / d)
        ]
        for fname in files:
            fpath = cur_root / fname
            if is_symlink_or_junction(fpath) or is_secret_path(fpath):
                continue
            rel = str(fpath.relative_to(root_res)).replace("\\", "/")
            hashes[rel] = compute_sha256_text(fpath.read_text(encoding="utf-8", errors="replace"))
    return hashes


class MergeCoordinator:
    """Only component allowed to merge isolated task branches into the integration tree."""

    def __init__(
        self,
        *,
        store: FactoryStore,
        event_bus: WorkflowEventBus,
        worktree_manager: WorktreeManager,
        conflict_detector: ConflictDetector,
        command_policy: CommandPolicy | None = None,
        sandbox_runner_factory: Any | None = None,
        allow_studio_repo_root: bool = False,
    ) -> None:
        self.store = store
        self.events = event_bus
        self.worktrees = worktree_manager
        self.conflict_detector = conflict_detector
        self.command_policy = command_policy or CommandPolicy()
        self._sandbox_runner_factory = sandbox_runner_factory
        self.allow_studio_repo_root = allow_studio_repo_root

    def commit_task_worktree(
        self, worktree: ManagedWorktree, *, task_id: str
    ) -> tuple[str, list[str]]:
        """Commit validated task edits strictly inside the isolated managed branch."""
        wf_root = self.worktrees._managed_wf_root(
            worktree.project_id, worktree.workflow_id, create=False
        )
        hooks_dir = wf_root / ".hooks_empty"
        st = self.worktrees._run_git(
            ["status", "--porcelain"], cwd=worktree.worktree_path, hooks_dir=hooks_dir
        )
        if st.returncode != 0:
            raise MergeConflictError(
                f"Failed to inspect status in task worktree '{worktree.worktree_id}': {st.stderr}"
            )
        changed_paths: list[str] = []
        for line in st.stdout.splitlines():
            if len(line) >= 4:
                raw = line[3:].strip().strip('"').replace("\\", "/")
                if " -> " in raw:
                    raw = raw.split(" -> ", 1)[1].strip()
                if not raw.startswith(".torq"):
                    changed_paths.append(raw)

        if not changed_paths:
            head = self.worktrees.get_worktree_head(
                worktree.worktree_path,
                project_id=worktree.project_id,
                workflow_id=worktree.workflow_id,
            )
            return (head or worktree.baseline_commit), []

        # Exclude .torq snapshots from managed git staging
        add_res = self.worktrees._run_git(
            ["add", "--", *changed_paths], cwd=worktree.worktree_path, hooks_dir=hooks_dir
        )
        if add_res.returncode != 0:
            raise MergeConflictError(f"Failed staging isolated task edits: {add_res.stderr}")
        commit_res = self.worktrees._run_git(
            [
                "-c",
                "user.name=TORQ STUDIO",
                "-c",
                "user.email=torq-studio@local.invalid",
                "commit",
                "--no-verify",
                "-m",
                f"torq-task {task_id} ({worktree.execution_id})",
            ],
            cwd=worktree.worktree_path,
            hooks_dir=hooks_dir,
        )
        if commit_res.returncode != 0:
            raise MergeConflictError(
                f"Failed committing task branch '{worktree.branch_name}': {commit_res.stderr}"
            )
        head = self.worktrees.get_worktree_head(
            worktree.worktree_path,
            project_id=worktree.project_id,
            workflow_id=worktree.workflow_id,
        )
        return (head or worktree.baseline_commit), sorted(set(changed_paths))

    async def integrate_batch(
        self,
        *,
        batch_id: str,
        workflow_id: str,
        project_id: str,
        stage_id: str,
        integration_worktree: ManagedWorktree,
        expected_baseline_commit: str,
        expected_plan_version: int | None,
        bundles: list[TaskChangesetBundle],
        validation_commands: list[StructuredCommandRequest] | None = None,
    ) -> BatchIntegrationOutcome:
        """Deterministically inspect, merge, and sandbox-validate a wave of task branches."""
        t0 = time.monotonic()
        self.events.emit(
            workflow_id=workflow_id,
            project_id=project_id,
            stage_id=stage_id,
            event_type=EVENT_INTEGRATION_STARTED,
            actor_type="merge_coordinator",
            actor_id="merge_coordinator",
            safe_metadata={"batch_id": batch_id, "task_count": len(bundles)},
        )

        # 1. Stage/commit any uncommitted validated task edits in isolated task branches
        prepared: list[TaskChangesetBundle] = []
        for b in bundles:
            if b.worktree is not None and not b.actual_modified_paths:
                _, changed = self.commit_task_worktree(b.worktree, task_id=b.task_id)
                b.actual_modified_paths = changed
            elif b.worktree is not None:
                self.commit_task_worktree(b.worktree, task_id=b.task_id)
            prepared.append(b)

        # 2. Conservative pre-merge conflict check
        report = self.conflict_detector.inspect_batch(
            batch_id=batch_id,
            workflow_id=workflow_id,
            project_id=project_id,
            stage_id=stage_id,
            expected_baseline_commit=expected_baseline_commit,
            expected_plan_version=expected_plan_version,
            integration_root=integration_worktree.worktree_path,
            bundles=prepared,
            persist=True,
        )
        if report.has_conflicts:
            for b in prepared:
                if b.worktree is not None:
                    self.worktrees.mark_preserved_for_recovery(b.worktree)
            self.events.emit(
                workflow_id=workflow_id,
                project_id=project_id,
                stage_id=stage_id,
                event_type=EVENT_INTEGRATION_BATCH_FAILED,
                actor_type="merge_coordinator",
                actor_id="merge_coordinator",
                safe_metadata={
                    "batch_id": batch_id,
                    "conflict_id": report.conflict_id,
                    "affected_paths": report.affected_paths,
                },
            )
            return BatchIntegrationOutcome(
                batch_id=batch_id,
                succeeded=False,
                conflict_report=report,
                error_message="; ".join(f.details for f in report.findings),
                duration_ms=max(0.0, (time.monotonic() - t0) * 1000.0),
            )

        # 3. Deterministic sequential merges into managed integration worktree
        wf_root = self.worktrees._managed_wf_root(project_id, workflow_id, create=False)
        hooks_dir = wf_root / ".hooks_empty"
        merged_wis: list[str] = []
        for order_idx, b in enumerate(prepared):
            if b.worktree is None:
                continue
            merge_res = self.worktrees._run_git(
                [
                    "-c",
                    "user.name=TORQ STUDIO",
                    "-c",
                    "user.email=torq-studio@local.invalid",
                    "merge",
                    "--no-ff",
                    "--no-edit",
                    b.worktree.branch_name,
                ],
                cwd=integration_worktree.worktree_path,
                hooks_dir=hooks_dir,
            )
            if merge_res.returncode != 0:
                self.worktrees._run_git(
                    ["merge", "--abort"],
                    cwd=integration_worktree.worktree_path,
                    hooks_dir=hooks_dir,
                )
                for keep in prepared:
                    if keep.worktree is not None:
                        self.worktrees.mark_preserved_for_recovery(keep.worktree)
                git_conf = ConflictReport(
                    batch_id=batch_id,
                    workflow_id=workflow_id,
                    project_id=project_id,
                    stage_id=stage_id,
                    has_conflicts=True,
                    findings=[
                        ConflictFinding(
                            conflict_type="git_merge_conflict",
                            severity="CRITICAL",
                            affected_paths=list(b.actual_modified_paths),
                            involved_work_item_ids=[b.work_item_id],
                            involved_execution_ids=[b.execution_id],
                            details=(
                                f"Git merge conflict merging '{b.worktree.branch_name}': "
                                f"{merge_res.stderr.strip()}"
                            ),
                        )
                    ],
                    affected_paths=list(b.actual_modified_paths),
                )
                self.store.save_conflict_report(
                    conflict_id=git_conf.conflict_id,
                    batch_id=batch_id,
                    workflow_id=workflow_id,
                    project_id=project_id,
                    stage_id=stage_id,
                    conflict_type="git_merge_conflict",
                    severity="CRITICAL",
                    affected_paths=git_conf.affected_paths,
                    involved_work_item_ids=[b.work_item_id],
                    involved_execution_ids=[b.execution_id],
                    details=git_conf.findings[0].details,
                    requires_human_intervention=True,
                    resolution_status="blocked_conflict",
                    payload=git_conf.model_dump(mode="json"),
                    created_at=git_conf.created_at,
                )
                self.events.emit(
                    workflow_id=workflow_id,
                    project_id=project_id,
                    stage_id=stage_id,
                    event_type=EVENT_INTEGRATION_CONFLICT_DETECTED,
                    actor_type="merge_coordinator",
                    actor_id="merge_coordinator",
                    safe_metadata={"batch_id": batch_id, "conflict_id": git_conf.conflict_id},
                )
                return BatchIntegrationOutcome(
                    batch_id=batch_id,
                    succeeded=False,
                    conflict_report=git_conf,
                    error_message=git_conf.findings[0].details,
                    duration_ms=max(0.0, (time.monotonic() - t0) * 1000.0),
                )

            cur_head = self.worktrees.get_worktree_head(
                integration_worktree.worktree_path,
                project_id=project_id,
                workflow_id=workflow_id,
            )
            self.store.save_integration_record(
                integration_id=f"int-{uuid.uuid4().hex[:10]}",
                batch_id=batch_id,
                workflow_id=workflow_id,
                project_id=project_id,
                stage_id=stage_id,
                work_item_id=b.work_item_id,
                execution_id=b.execution_id,
                branch_name=b.worktree.branch_name,
                base_commit=expected_baseline_commit,
                merged_commit=cur_head,
                merge_order=order_idx,
                status="merged",
                changed_files=b.actual_modified_paths,
                validation_passed=True,
                created_at=utc_now(),
                completed_at=utc_now(),
            )
            merged_wis.append(b.work_item_id)
            self.events.emit(
                workflow_id=workflow_id,
                project_id=project_id,
                stage_id=stage_id,
                work_item_id=b.work_item_id,
                event_type=EVENT_INTEGRATION_TASK_MERGED,
                actor_type="merge_coordinator",
                actor_id="merge_coordinator",
                safe_metadata={
                    "batch_id": batch_id,
                    "branch_name": b.worktree.branch_name,
                    "merged_commit": cur_head,
                },
            )

        # 4. Run integrated validation inside isolated Docker sandbox on integration worktree
        val_results: list[CommandExecutionResult] = []
        if validation_commands:
            int_policy = WorkspacePolicy(
                authorized_project_root=integration_worktree.worktree_path,
                allow_self_studio_workspace=False,
            )
            int_guard = PathGuard(int_policy)
            runner = (
                self._sandbox_runner_factory(self.command_policy, int_guard)
                if self._sandbox_runner_factory is not None
                else SandboxRunner(self.command_policy, int_guard)
            )
            for cmd in validation_commands:
                cmd_res = await runner.execute_command(cmd)
                val_results.append(cmd_res)
                if cmd_res.exit_code != 0:
                    self.events.emit(
                        workflow_id=workflow_id,
                        project_id=project_id,
                        stage_id=stage_id,
                        event_type=EVENT_INTEGRATION_BATCH_FAILED,
                        actor_type="merge_coordinator",
                        actor_id="merge_coordinator",
                        safe_metadata={
                            "batch_id": batch_id,
                            "exit_code": cmd_res.exit_code,
                            "command": cmd.executable,
                        },
                    )
                    return BatchIntegrationOutcome(
                        batch_id=batch_id,
                        succeeded=False,
                        merged_work_item_ids=merged_wis,
                        validation_results=val_results,
                        error_message=(
                            f"Integrated validation failed "
                            f"({cmd.executable} exit={cmd_res.exit_code})."
                        ),
                        duration_ms=max(0.0, (time.monotonic() - t0) * 1000.0),
                    )

        final_head = self.worktrees.get_worktree_head(
            integration_worktree.worktree_path,
            project_id=project_id,
            workflow_id=workflow_id,
        )
        self.events.emit(
            workflow_id=workflow_id,
            project_id=project_id,
            stage_id=stage_id,
            event_type=EVENT_INTEGRATION_BATCH_COMPLETED,
            actor_type="merge_coordinator",
            actor_id="merge_coordinator",
            safe_metadata={
                "batch_id": batch_id,
                "merged_tasks": merged_wis,
                "integrated_commit": final_head,
            },
        )
        return BatchIntegrationOutcome(
            batch_id=batch_id,
            succeeded=True,
            integrated_commit=final_head,
            merged_work_item_ids=merged_wis,
            validation_results=val_results,
            duration_ms=max(0.0, (time.monotonic() - t0) * 1000.0),
        )

    def apply_integrated_to_project_workspace(
        self,
        *,
        project_id: str,
        workflow_id: str,
        stage_id: str,
        project_workspace_root: str | Path,
        integration_worktree: ManagedWorktree,
        initial_baseline_commit: str,
        initial_workspace_hashes: dict[str, str],
        engineering_plan_version: int,
        task_owners_by_path: dict[str, tuple[str, str, list[str]]],
    ) -> WorkspaceApplicationOutcome:
        """Atomically apply finalized integration diff to user workspace via Phase 5 ChangeManager.

        Protects unrelated or concurrent user edits cleanly before writing a single byte.
        """
        proj_root = Path(project_workspace_root).expanduser().resolve()
        wf_root = self.worktrees._managed_wf_root(project_id, workflow_id, create=False)
        hooks_dir = wf_root / ".hooks_empty"

        diff_res = self.worktrees._run_git(
            ["diff", "--name-status", initial_baseline_commit, "HEAD"],
            cwd=integration_worktree.worktree_path,
            hooks_dir=hooks_dir,
        )
        if diff_res.returncode != 0:
            raise MergeConflictError(
                f"Failed computing final diff against baseline: {diff_res.stderr}"
            )

        lines = [ln for ln in diff_res.stdout.splitlines() if ln.strip()]
        if not lines:
            return WorkspaceApplicationOutcome(applied=True)

        proposed_by_task: dict[str, list[ProposedFileChange]] = {}
        changed_files: list[str] = []
        created_files: list[str] = []

        for line in lines:
            parts = line.split("\t")
            status_code = parts[0].strip()
            rel_path = parts[-1].strip().replace("\\", "/")
            if rel_path.startswith(".torq"):
                continue
            target_file = proj_root / rel_path

            # Verify user workspace was not edited concurrently by user
            baseline_hash = initial_workspace_hashes.get(rel_path)
            if target_file.exists():
                current_user_hash = compute_sha256_text(
                    target_file.read_text(encoding="utf-8", errors="replace")
                )
                if baseline_hash is None:
                    raise MergeConflictError(
                        f"User created '{rel_path}' in project workspace after parallel start; "
                        "refusing overwrite.",
                        affected_paths=[rel_path],
                    )
                if current_user_hash != baseline_hash:
                    raise MergeConflictError(
                        f"User modified '{rel_path}' after parallel baseline; refusing overwrite.",
                        affected_paths=[rel_path],
                    )
            elif baseline_hash is not None:
                raise MergeConflictError(
                    f"User deleted '{rel_path}' in project workspace after parallel start.",
                    affected_paths=[rel_path],
                )

            task_id, wi_id, req_ids = task_owners_by_path.get(
                rel_path, ("INTEGRATED", "wi-integrated", ["FR-001"])
            )
            src_int_file = integration_worktree.worktree_path / rel_path
            if status_code.startswith("D"):
                proposed_by_task.setdefault(task_id, []).append(
                    ProposedFileChange(
                        relative_path=rel_path,
                        operation=FileOperation.DELETE,
                        expected_original_sha256=baseline_hash,
                        reason="Apply integrated deletion",
                        related_task_id=task_id,
                        related_requirement_ids=req_ids or ["FR-001"],
                    )
                )
                changed_files.append(rel_path)
                continue

            new_text = src_int_file.read_text(encoding="utf-8", errors="replace")
            if status_code.startswith("A") or not target_file.exists():
                op = FileOperation.CREATE
                orig_hash = None
                created_files.append(rel_path)
            else:
                op = FileOperation.UPDATE
                orig_hash = baseline_hash
                changed_files.append(rel_path)

            proposed_by_task.setdefault(task_id, []).append(
                ProposedFileChange(
                    relative_path=rel_path,
                    operation=op,
                    expected_original_sha256=orig_hash,
                    new_content=new_text,
                    content_sha256=compute_sha256_text(new_text),
                    reason=f"Apply integrated verified change from task '{task_id}'",
                    related_task_id=task_id,
                    related_requirement_ids=req_ids or ["FR-001"],
                )
            )

        all_target_paths = sorted({*changed_files, *created_files})
        allow_delete = any(
            ch.operation == FileOperation.DELETE
            for chs in proposed_by_task.values()
            for ch in chs
        )
        policy = WorkspacePolicy(
            authorized_project_root=proj_root,
            allowed_task_target_files=tuple(all_target_paths),
            allow_file_deletion=allow_delete,
            allow_self_studio_workspace=self.allow_studio_repo_root,
        )
        change_mgr = ChangeManager(policy)
        applied_snapshots: list[tuple[Any, dict[str, str | None]]] = []
        first_snapshot_id: str | None = None
        for task_id, changes in proposed_by_task.items():
            wi_id = task_owners_by_path.get(
                changes[0].relative_path, (task_id, "wi-integrated", [])
            )[1]
            outcome = change_mgr.apply_changes(
                project_id=project_id,
                workflow_id=workflow_id,
                work_item_id=wi_id,
                execution_id=f"apply-{uuid.uuid4().hex[:10]}",
                engineering_plan_version=engineering_plan_version,
                task_id=task_id,
                proposed_changes=changes,
            )
            if not outcome.applied:
                for rb_snap, rb_hashes in reversed(applied_snapshots):
                    if rb_snap is not None:
                        change_mgr.rollback(
                            rb_snap,
                            expected_post_hashes=rb_hashes,
                            actor_type="merge_coordinator",
                            actor_id="merge_coordinator",
                            reason="rollback_after_partial_batch_apply_failure",
                        )
                raise MergeConflictError(
                    f"Atomic final application via ChangeManager failed for '{task_id}': "
                    f"{outcome.errors}",
                    affected_paths=[c.relative_path for c in changes],
                )
            applied_snapshots.append((outcome.snapshot, outcome.post_hashes))
            if first_snapshot_id is None and outcome.snapshot is not None:
                first_snapshot_id = outcome.snapshot.snapshot_id

        self.events.emit(
            workflow_id=workflow_id,
            project_id=project_id,
            stage_id=stage_id,
            event_type=EVENT_INTEGRATION_WORKSPACE_APPLIED,
            actor_type="merge_coordinator",
            actor_id="merge_coordinator",
            safe_metadata={
                "created_files": created_files,
                "changed_files": changed_files,
                "snapshot_id": first_snapshot_id,
            },
        )
        return WorkspaceApplicationOutcome(
            applied=True,
            changed_files=changed_files,
            created_files=created_files,
            snapshot_id=first_snapshot_id,
        )


__all__ = [
    "BatchIntegrationOutcome",
    "MergeCoordinator",
    "WorkspaceApplicationOutcome",
    "snapshot_workspace_text_hashes",
]
