"""Concurrency policy factory, clamping, and sequential-fallback eligibility rules."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from torq_studio.concurrency.contracts import ConcurrencyPolicy

if TYPE_CHECKING:
    from torq_studio.config import StudioSettings
    from torq_studio.development.worktree_manager import GitBaselineStatus
    from torq_studio.orchestration.models import WorkItem


def policy_from_settings(
    settings: StudioSettings,
    override: ConcurrencyPolicy | None = None,
) -> ConcurrencyPolicy:
    """Resolve effective ``ConcurrencyPolicy`` clamped cleanly to global ``StudioSettings``."""
    base = override or ConcurrencyPolicy(
        enabled=settings.concurrency_enabled,
        max_concurrent_agents=settings.max_concurrent_agents,
        max_concurrent_developers=settings.max_concurrent_developers,
        max_concurrent_per_workflow=settings.max_concurrent_per_workflow,
        max_concurrent_per_project=settings.max_concurrent_per_project,
        max_concurrent_model_requests=settings.max_concurrent_model_requests,
        max_concurrent_sandboxes=settings.max_concurrent_sandboxes,
    )
    return base.clamp_to_settings(settings)


def evaluate_parallel_eligibility(
    *,
    policy: ConcurrencyPolicy,
    ready_items: list[WorkItem],
    git_baseline: GitBaselineStatus | None,
    workspace_root: str | Path,
) -> tuple[bool, list[str]]:
    """Return ``(parallel_allowed, fallback_reasons)`` using conservative fail-closed rules."""
    reasons: list[str] = []
    if not policy.enabled:
        reasons.append("concurrency_disabled_by_policy")
    if policy.max_concurrent_developers <= 1 or policy.max_concurrent_per_workflow <= 1:
        reasons.append("effective_developer_concurrency_is_1")
    if len(ready_items) <= 1:
        reasons.append("fewer_than_two_ready_tasks")

    ws_path = Path(workspace_root).resolve()
    if policy.require_isolated_worktree:
        if git_baseline is None:
            reasons.append("git_baseline_unavailable")
        elif not git_baseline.is_git_repo:
            reasons.append(f"non_git_workspace:{ws_path.name}")
        elif not git_baseline.is_clean:
            reasons.append("dirty_user_working_tree")
        elif not git_baseline.baseline_commit:
            reasons.append("missing_baseline_commit")

    if policy.require_file_ownership:
        unknown_scope = [
            wi.work_item_id
            for wi in ready_items
            if not wi.target_files and not wi.input_payload.get("expected_outputs")
        ]
        if unknown_scope:
            reasons.append(f"unknown_target_scope:{','.join(sorted(unknown_scope))}")

    return len(reasons) == 0, reasons


__all__ = ["evaluate_parallel_eligibility", "policy_from_settings"]
