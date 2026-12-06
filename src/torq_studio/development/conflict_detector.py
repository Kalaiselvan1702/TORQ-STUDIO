"""Deterministic conservative ConflictDetector for parallel task batches."""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime  # noqa: TC003
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

from torq_code.workspace import is_secret_path
from torq_studio.concurrency.contracts import utc_now
from torq_studio.development.contracts import CodeChangeSet, FileOperation, compute_sha256_text
from torq_studio.development.file_ownership import (
    FileOwnershipClaim,
    normalize_claim_path,
    paths_overlap,
)
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.errors import WorkspaceSecurityError
from torq_studio.orchestration.events import EVENT_INTEGRATION_CONFLICT_DETECTED, WorkflowEventBus

if TYPE_CHECKING:
    from torq_studio.development.worktree_manager import ManagedWorktree
    from torq_studio.persistence.factory_store import FactoryStore

_SHARED_CONFIG_FILENAMES = frozenset(
    {
        "pyproject.toml",
        "setup.py",
        "setup.cfg",
        "requirements.txt",
        "package.json",
        "pytest.ini",
        ".gitignore",
        "makefile",
    }
)


class ConflictFinding(BaseModel):
    """Single deterministic conflict detected prior to or during integration."""

    model_config = ConfigDict(extra="forbid")

    conflict_type: str
    severity: str = "HIGH"
    affected_paths: list[str] = Field(default_factory=list)
    involved_work_item_ids: list[str] = Field(default_factory=list)
    involved_execution_ids: list[str] = Field(default_factory=list)
    details: str
    auto_retry_eligible: bool = False


class ConflictReport(BaseModel):
    """Structured persisted conflict summary blocking unsafe merges."""

    model_config = ConfigDict(extra="forbid")

    conflict_id: str = Field(default_factory=lambda: f"conf-{uuid.uuid4().hex[:10]}")
    batch_id: str | None = None
    workflow_id: str
    project_id: str
    stage_id: str
    has_conflicts: bool
    findings: list[ConflictFinding] = Field(default_factory=list)
    affected_paths: list[str] = Field(default_factory=list)
    requires_human_intervention: bool = True
    resolution_status: str = "blocked_pending_decision"
    created_at: datetime = Field(default_factory=utc_now)


@dataclass
class TaskChangesetBundle:
    """Normalized inputs describing a single completed parallel task ready for integration."""

    work_item_id: str
    task_id: str
    execution_id: str
    baseline_commit: str
    engineering_plan_version: int
    changeset: CodeChangeSet | None
    worktree: ManagedWorktree | None = None
    claim: FileOwnershipClaim | None = None
    actual_modified_paths: list[str] = field(default_factory=list)
    operations_by_path: dict[str, FileOperation] = field(default_factory=dict)


def _norm_key(p: str) -> str:
    return p.lower() if os.name == "nt" else p


class ConflictDetector:
    """Applies strict conservative rules before any parallel branches may integrate."""

    def __init__(
        self,
        *,
        store: FactoryStore,
        event_bus: WorkflowEventBus,
    ) -> None:
        self.store = store
        self.events = event_bus

    def inspect_batch(
        self,
        *,
        batch_id: str,
        workflow_id: str,
        project_id: str,
        stage_id: str,
        expected_baseline_commit: str,
        expected_plan_version: int | None,
        integration_root: str | Path,
        bundles: list[TaskChangesetBundle],
        persist: bool = True,
    ) -> ConflictReport:
        """Deterministically detect all write overlaps, scope escapes, and baseline mismatches."""
        findings: list[ConflictFinding] = []
        int_path_root = integration_root
        guard = PathGuard(
            WorkspacePolicy(
                authorized_project_root=Path(int_path_root),
                allow_self_studio_workspace=False,
            )
        )

        # Map canonical key -> list[(bundle, canonical_path, op)]
        writers_by_key: dict[str, list[tuple[TaskChangesetBundle, str, FileOperation | None]]] = {}
        shared_config_writers: dict[str, list[TaskChangesetBundle]] = {}

        for bundle in bundles:
            if bundle.baseline_commit != expected_baseline_commit:
                findings.append(
                    ConflictFinding(
                        conflict_type="stale_baseline_commit",
                        affected_paths=list(bundle.actual_modified_paths),
                        involved_work_item_ids=[bundle.work_item_id],
                        involved_execution_ids=[bundle.execution_id],
                        details=(
                            f"Task '{bundle.task_id}' ran on baseline '{bundle.baseline_commit}', "
                            f"expected '{expected_baseline_commit}'."
                        ),
                        auto_retry_eligible=True,
                    )
                )

            if (
                expected_plan_version is not None
                and bundle.engineering_plan_version != expected_plan_version
            ):
                findings.append(
                    ConflictFinding(
                        conflict_type="plan_version_mismatch",
                        involved_work_item_ids=[bundle.work_item_id],
                        involved_execution_ids=[bundle.execution_id],
                        details=(
                            f"Task '{bundle.task_id}' used plan "
                            f"v{bundle.engineering_plan_version} "
                            f"(expected v{expected_plan_version})."
                        ),
                    )
                )

            touched = list(bundle.actual_modified_paths)
            if bundle.changeset is not None:
                for ch in bundle.changeset.changes:
                    if ch.relative_path not in touched:
                        touched.append(ch.relative_path)
                    # Check expected_original_sha256 against current integration baseline
                    if ch.expected_original_sha256 is not None:
                        target_file = guard.root / ch.relative_path
                        if not target_file.is_file():
                            findings.append(
                                ConflictFinding(
                                    conflict_type="stale_original_hash",
                                    affected_paths=[ch.relative_path],
                                    involved_work_item_ids=[bundle.work_item_id],
                                    involved_execution_ids=[bundle.execution_id],
                                    details=(
                                        f"Expected baseline file '{ch.relative_path}' missing in "
                                        "integration baseline."
                                    ),
                                    auto_retry_eligible=True,
                                )
                            )
                        else:
                            actual_hash = compute_sha256_text(
                                target_file.read_text(encoding="utf-8", errors="replace")
                            )
                            if actual_hash != ch.expected_original_sha256:
                                findings.append(
                                    ConflictFinding(
                                        conflict_type="stale_original_hash",
                                        affected_paths=[ch.relative_path],
                                        involved_work_item_ids=[bundle.work_item_id],
                                        involved_execution_ids=[bundle.execution_id],
                                        details=(
                                            f"Hash changed for '{ch.relative_path}' after start."
                                        ),
                                        auto_retry_eligible=True,
                                    )
                                )

            claim_pairs: list[tuple[str, bool]] = []
            if bundle.claim is not None:
                claim_pairs = [
                    normalize_claim_path(p, guard) for p in bundle.claim.relative_paths
                ]

            for raw_path in touched:
                try:
                    canon, is_dir = normalize_claim_path(raw_path, guard)
                except WorkspaceSecurityError as exc:
                    findings.append(
                        ConflictFinding(
                            conflict_type="protected_or_forbidden_path",
                            severity="CRITICAL",
                            affected_paths=[raw_path],
                            involved_work_item_ids=[bundle.work_item_id],
                            involved_execution_ids=[bundle.execution_id],
                            details=f"Protected/invalid path touched: {raw_path} ({exc})",
                        )
                    )
                    continue

                if is_secret_path(guard.root / canon):
                    findings.append(
                        ConflictFinding(
                            conflict_type="protected_path_modified",
                            severity="CRITICAL",
                            affected_paths=[canon],
                            involved_work_item_ids=[bundle.work_item_id],
                            involved_execution_ids=[bundle.execution_id],
                            details=f"Secret/protected path '{canon}' modified.",
                        )
                    )
                    continue

                if claim_pairs and not any(
                    paths_overlap(canon, is_dir, cp, cdir) for cp, cdir in claim_pairs
                ):
                    findings.append(
                        ConflictFinding(
                            conflict_type="outside_claimed_scope",
                            severity="CRITICAL",
                            affected_paths=[canon],
                            involved_work_item_ids=[bundle.work_item_id],
                            involved_execution_ids=[bundle.execution_id],
                            details=(
                                f"Task '{bundle.task_id}' modified '{canon}' outside its claimed "
                                f"ownership {bundle.claim.relative_paths if bundle.claim else []}."
                            ),
                        )
                    )

                key = _norm_key(canon)
                op = bundle.operations_by_path.get(raw_path) or bundle.operations_by_path.get(canon)
                writers_by_key.setdefault(key, []).append((bundle, canon, op))

                fname_lower = canon.rsplit("/", 1)[-1].lower()
                if fname_lower in _SHARED_CONFIG_FILENAMES:
                    shared_config_writers.setdefault(key, []).append(bundle)

        # Conservative rule: >=2 distinct tasks modifying the same path ALWAYS conflict
        for entries in writers_by_key.values():
            distinct_wis = {b.work_item_id for b, _, _ in entries}
            if len(distinct_wis) > 1:
                canonical_path = entries[0][1]
                ops = [op.value for _, _, op in entries if op is not None]
                ctype = (
                    "shared_config_conflict"
                    if canonical_path.rsplit("/", 1)[-1].lower() in _SHARED_CONFIG_FILENAMES
                    else "same_file_write_overlap"
                )
                findings.append(
                    ConflictFinding(
                        conflict_type=ctype,
                        severity="HIGH",
                        affected_paths=[canonical_path],
                        involved_work_item_ids=sorted(distinct_wis),
                        involved_execution_ids=sorted({b.execution_id for b, _, _ in entries}),
                        details=(
                            f"Multiple parallel tasks modified '{canonical_path}' (ops={ops}). "
                            "Conservative policy forbids auto-merging overlapping file writes."
                        ),
                    )
                )

        # Check directory/child conflicts across distinct bundles
        all_items: list[tuple[TaskChangesetBundle, str, bool]] = []
        for entries in writers_by_key.values():
            for b, p, _ in entries:
                all_items.append((b, p, p == "." or p.endswith("/")))
        for idx, (b1, p1, d1) in enumerate(all_items):
            for b2, p2, d2 in all_items[idx + 1 :]:
                if b1.work_item_id == b2.work_item_id:
                    continue
                if _norm_key(p1) != _norm_key(p2) and paths_overlap(p1, d1, p2, d2):
                    findings.append(
                        ConflictFinding(
                            conflict_type="directory_scope_overlap",
                            affected_paths=sorted({p1, p2}),
                            involved_work_item_ids=sorted({b1.work_item_id, b2.work_item_id}),
                            involved_execution_ids=sorted({b1.execution_id, b2.execution_id}),
                            details=f"Directory/child path overlap between '{p1}' and '{p2}'.",
                        )
                    )

        affected = sorted({p for f in findings for p in f.affected_paths})
        report = ConflictReport(
            batch_id=batch_id,
            workflow_id=workflow_id,
            project_id=project_id,
            stage_id=stage_id,
            has_conflicts=len(findings) > 0,
            findings=findings,
            affected_paths=affected,
            requires_human_intervention=len(findings) > 0
            and any(not f.auto_retry_eligible for f in findings),
            resolution_status="blocked_conflict" if findings else "clean",
        )

        if report.has_conflicts and persist:
            all_wis = sorted({wid for f in findings for wid in f.involved_work_item_ids})
            all_execs = sorted({eid for f in findings for eid in f.involved_execution_ids})
            self.store.save_conflict_report(
                conflict_id=report.conflict_id,
                batch_id=batch_id,
                workflow_id=workflow_id,
                project_id=project_id,
                stage_id=stage_id,
                conflict_type=findings[0].conflict_type,
                severity=findings[0].severity,
                affected_paths=affected,
                involved_work_item_ids=all_wis,
                involved_execution_ids=all_execs,
                details="; ".join(f.details for f in findings)[:1500],
                requires_human_intervention=report.requires_human_intervention,
                resolution_status=report.resolution_status,
                payload=report.model_dump(mode="json"),
                created_at=report.created_at,
            )
            self.events.emit(
                workflow_id=workflow_id,
                project_id=project_id,
                stage_id=stage_id,
                event_type=EVENT_INTEGRATION_CONFLICT_DETECTED,
                actor_type="conflict_detector",
                actor_id="conflict_detector",
                safe_metadata={
                    "conflict_id": report.conflict_id,
                    "batch_id": batch_id,
                    "conflict_types": [f.conflict_type for f in findings],
                    "affected_paths": affected,
                },
                message=f"Conflict(s) detected in batch '{batch_id}': {affected}",
            )

        return report


__all__ = [
    "ConflictDetector",
    "ConflictFinding",
    "ConflictReport",
    "TaskChangesetBundle",
]
