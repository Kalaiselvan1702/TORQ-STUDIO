"""Dependency-aware parallel wave planner extending TaskDependencyResolver."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from torq_studio.concurrency.contracts import ClaimMode, ConcurrencyPolicy
from torq_studio.concurrency.policy import evaluate_parallel_eligibility
from torq_studio.development.file_ownership import normalize_claim_path, paths_overlap
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.errors import WorkspaceSecurityError
from torq_studio.orchestration.dependency_resolver import TaskDependencyResolver

if TYPE_CHECKING:
    from collections.abc import Sequence

    from torq_studio.development.worktree_manager import GitBaselineStatus
    from torq_studio.orchestration.models import WorkItem


@dataclass(frozen=True)
class ScheduledWave:
    """Deterministic batch of non-conflicting ready work items for a single execution wave."""

    wave_index: int
    items: list[WorkItem]
    parallel_mode: bool
    fallback_reasons: list[str] = field(default_factory=list)
    deferred_item_ids: list[str] = field(default_factory=list)


def extract_task_target_paths(item: WorkItem) -> list[str]:
    """Derive explicit writable paths from item.target_files or plan expected_outputs."""
    if item.target_files:
        return [str(p) for p in item.target_files if str(p).strip()]
    expected = item.input_payload.get("expected_outputs")
    if isinstance(expected, list):
        return [str(p) for p in expected if str(p).strip()]
    return []


class DependencyAwareParallelScheduler:
    """Partitions ready DAG nodes into deterministic non-overlapping parallel waves."""

    @staticmethod
    def select_next_wave(
        *,
        stage_items: Sequence[WorkItem],
        wave_index: int,
        policy: ConcurrencyPolicy,
        git_baseline: GitBaselineStatus | None,
        workspace_root: str | Path,
        allow_studio_repo_root: bool = False,
    ) -> ScheduledWave | None:
        """Select the next eligible execution batch using ``TaskDependencyResolver``."""
        ready = TaskDependencyResolver.get_ready_items(stage_items)
        if not ready:
            return None

        allowed, reasons = evaluate_parallel_eligibility(
            policy=policy,
            ready_items=ready,
            git_baseline=git_baseline,
            workspace_root=workspace_root,
        )
        if not allowed:
            return ScheduledWave(
                wave_index=wave_index,
                items=[ready[0]],
                parallel_mode=False,
                fallback_reasons=reasons,
                deferred_item_ids=[wi.work_item_id for wi in ready[1:]],
            )

        guard = PathGuard(
            WorkspacePolicy(
                authorized_project_root=Path(workspace_root),
                allow_self_studio_workspace=allow_studio_repo_root,
            )
        )
        max_width = min(
            policy.max_concurrent_developers,
            policy.max_concurrent_per_workflow,
            policy.max_concurrent_agents,
        )

        chosen: list[WorkItem] = []
        chosen_scopes: list[tuple[str, bool]] = []
        deferred: list[str] = []
        overlap_detected = False

        for candidate in ready:
            if len(chosen) >= max_width:
                deferred.append(candidate.work_item_id)
                continue

            raw_paths = extract_task_target_paths(candidate)
            if policy.require_file_ownership and not raw_paths:
                if not chosen:
                    return ScheduledWave(
                        wave_index=wave_index,
                        items=[candidate],
                        parallel_mode=False,
                        fallback_reasons=[f"unknown_target_scope:{candidate.work_item_id}"],
                        deferred_item_ids=[w.work_item_id for w in ready if w != candidate],
                    )
                deferred.append(candidate.work_item_id)
                continue

            normalized: list[tuple[str, bool]] = []
            invalid = False
            for raw in raw_paths:
                try:
                    normalized.append(normalize_claim_path(raw, guard))
                except WorkspaceSecurityError:
                    invalid = True
                    break
            if invalid:
                if not chosen:
                    return ScheduledWave(
                        wave_index=wave_index,
                        items=[candidate],
                        parallel_mode=False,
                        fallback_reasons=[f"invalid_target_scope:{candidate.work_item_id}"],
                        deferred_item_ids=[w.work_item_id for w in ready if w != candidate],
                    )
                deferred.append(candidate.work_item_id)
                continue

            has_overlap = any(
                paths_overlap(p, d, ep, ed)
                for p, d in normalized
                for ep, ed in chosen_scopes
            )
            if has_overlap:
                overlap_detected = True
                deferred.append(candidate.work_item_id)
                continue

            chosen.append(candidate)
            chosen_scopes.extend(normalized)

        if not chosen:
            chosen = [ready[0]]
            deferred = [wi.work_item_id for wi in ready[1:]]

        is_parallel = len(chosen) > 1
        final_reasons: list[str] = []
        if not is_parallel:
            if overlap_detected:
                final_reasons.append("overlapping_target_files_serialized")
            elif len(deferred) > 0:
                final_reasons.append("serialized_by_capacity_or_scope")

        return ScheduledWave(
            wave_index=wave_index,
            items=chosen,
            parallel_mode=is_parallel,
            fallback_reasons=final_reasons,
            deferred_item_ids=deferred,
        )


__all__ = [
    "ClaimMode",
    "DependencyAwareParallelScheduler",
    "ScheduledWave",
    "extract_task_target_paths",
]
