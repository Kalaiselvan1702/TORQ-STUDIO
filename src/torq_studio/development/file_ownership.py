"""Persistent platform-aware FileOwnershipManager preventing concurrent write races."""

from __future__ import annotations

import os
import posixpath
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

from torq_studio.concurrency.contracts import ClaimMode, ClaimStatus, utc_now
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.errors import OwnershipConflictError, WorkspaceSecurityError
from torq_studio.orchestration.events import (
    EVENT_WORKSPACE_CLAIM_ACQUIRED,
    EVENT_WORKSPACE_CLAIM_CONFLICT,
    EVENT_WORKSPACE_CLAIM_EXPIRED,
    EVENT_WORKSPACE_CLAIM_RELEASED,
    WorkflowEventBus,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from torq_studio.persistence.factory_store import FactoryStore


class FileOwnershipClaim(BaseModel):
    """Persisted workspace file ownership claim bound to lease fencing generation."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str = Field(default_factory=lambda: f"claim-{uuid.uuid4().hex[:12]}")
    project_id: str
    workflow_id: str
    work_item_id: str
    execution_id: str
    worker_id: str
    relative_paths: list[str] = Field(min_length=1)
    claim_mode: ClaimMode = ClaimMode.WRITE
    acquired_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime
    fencing_token: int = Field(ge=1)
    status: ClaimStatus = ClaimStatus.ACTIVE


def normalize_claim_path(raw_path: str, guard: PathGuard) -> tuple[str, bool]:
    """Validate and canonicalize a workspace-relative path or directory prefix.

    Returns ``(canonical_rel_posix, is_directory_scope)``.
    """
    stripped = raw_path.strip()
    is_dir = stripped in {".", "./"} or stripped.endswith("/") or stripped.endswith("\\")
    trimmed = stripped.rstrip("/\\") if len(stripped) > 1 and is_dir else stripped
    if trimmed in {"", "."}:
        # Valid root directory scope checked via allow_root
        canon = guard._to_canonical_relative(".", allow_root=True)
        return canon, True
    canon = guard._to_canonical_relative(trimmed, allow_root=False)
    canon_norm = posixpath.normpath(canon).replace("\\", "/")
    if canon_norm in {"", "."}:
        return ".", True
    return canon_norm, is_dir


def _case_key(path_str: str) -> str:
    return path_str.lower() if os.name == "nt" else path_str


def paths_overlap(path_a: str, dir_a: bool, path_b: str, dir_b: bool) -> bool:
    """Return True if two canonical relative paths or directory scopes overlap."""
    ka = _case_key(path_a.rstrip("/"))
    kb = _case_key(path_b.rstrip("/"))
    if ka == "." or kb == ".":
        return True
    if ka == kb:
        return True
    parts_a = [p for p in ka.split("/") if p]
    parts_b = [p for p in kb.split("/") if p]
    if len(parts_a) < len(parts_b) and parts_b[: len(parts_a)] == parts_a:
        return True
    if len(parts_b) < len(parts_a) and parts_a[: len(parts_b)] == parts_b:
        return True
    if dir_a and parts_b[: len(parts_a)] == parts_a:
        return True
    return bool(dir_b and parts_a[: len(parts_b)] == parts_b)


class FileOwnershipManager:
    """Thread-safe, SQLite-backed workspace path lock & scope enforcement coordinator."""

    def __init__(
        self,
        *,
        store: FactoryStore,
        event_bus: WorkflowEventBus,
        default_ttl_seconds: float = 120.0,
    ) -> None:
        self.store = store
        self.events = event_bus
        self.default_ttl_seconds = max(5.0, float(default_ttl_seconds))
        self._lock = threading.RLock()

    @staticmethod
    def _build_guard(
        workspace_root: str | Path, *, allow_studio_repo_root: bool = False
    ) -> PathGuard:
        policy = WorkspacePolicy(
            authorized_project_root=Path(workspace_root),
            allow_self_studio_workspace=allow_studio_repo_root,
        )
        return PathGuard(policy)

    @staticmethod
    def _claims_conflict(
        req_mode: ClaimMode,
        req_paths: list[tuple[str, bool]],
        existing_mode: ClaimMode,
        existing_paths: list[tuple[str, bool]],
    ) -> list[str]:
        if req_mode == ClaimMode.READ and existing_mode == ClaimMode.READ:
            return []
        conflicts: list[str] = []
        for rp, rdir in req_paths:
            for ep, edir in existing_paths:
                if paths_overlap(rp, rdir, ep, edir):
                    conflicts.append(rp)
                    break
        return sorted(set(conflicts))

    def expire_stale_claims(self, *, now: datetime | None = None) -> list[dict[str, Any]]:
        """Expire active claims past their expiry timestamp."""
        cutoff = (now or utc_now()).isoformat()
        with self._lock:
            active = self.store.list_workspace_claims(status=ClaimStatus.ACTIVE.value)
            expired: list[dict[str, Any]] = []
            for row in active:
                if str(row["expires_at"]) <= cutoff:
                    self.store.update_workspace_claim_status(
                        str(row["claim_id"]), ClaimStatus.EXPIRED.value
                    )
                    expired.append(row)
                    self.events.emit(
                        workflow_id=str(row["workflow_id"]),
                        project_id=str(row["project_id"]),
                        work_item_id=str(row["work_item_id"]),
                        event_type=EVENT_WORKSPACE_CLAIM_EXPIRED,
                        actor_type="ownership_manager",
                        actor_id="file_ownership_manager",
                        safe_metadata={"claim_id": row["claim_id"]},
                    )
            return expired

    def acquire_claim(
        self,
        *,
        project_id: str,
        workflow_id: str,
        work_item_id: str,
        execution_id: str,
        worker_id: str,
        workspace_root: str | Path,
        relative_paths: Sequence[str],
        fencing_token: int,
        claim_mode: ClaimMode = ClaimMode.WRITE,
        ttl_seconds: float | None = None,
        allow_studio_repo_root: bool = False,
        stage_id: str | None = None,
    ) -> FileOwnershipClaim:
        """Normalize and atomically acquire non-conflicting ownership claims."""
        if not relative_paths:
            raise OwnershipConflictError(
                f"WorkItem '{work_item_id}' has unknown/empty target scope for concurrent claim.",
                workflow_id=workflow_id,
                work_item_id=work_item_id,
                safe_detail="empty_claim_scope",
            )

        guard = self._build_guard(workspace_root, allow_studio_repo_root=allow_studio_repo_root)
        normalized_pairs: list[tuple[str, bool]] = []
        seen_keys: set[str] = set()
        for raw in relative_paths:
            try:
                canon, is_dir = normalize_claim_path(raw, guard)
            except WorkspaceSecurityError as exc:
                raise OwnershipConflictError(
                    f"Forbidden path '{raw}' cannot be claimed: {exc}",
                    conflicting_paths=[raw],
                    workflow_id=workflow_id,
                    work_item_id=work_item_id,
                    safe_detail="forbidden_claim_path",
                ) from exc
            key = _case_key(canon)
            if key not in seen_keys:
                seen_keys.add(key)
                normalized_pairs.append((canon, is_dir))

        # Deterministic ordering prevents acquisition deadlocks across multi-path requests
        normalized_pairs.sort(key=lambda pair: _case_key(pair[0]))
        ordered_paths = [p for p, _ in normalized_pairs]

        now = utc_now()
        ttl = ttl_seconds if ttl_seconds is not None else self.default_ttl_seconds
        expires_at = now + timedelta(seconds=ttl)

        with self._lock:
            self.expire_stale_claims(now=now)
            active_claims = self.store.list_workspace_claims(
                project_id=project_id,
                status=ClaimStatus.ACTIVE.value,
            )
            for row in active_claims:
                if (
                    str(row["work_item_id"]) == work_item_id
                    and str(row["execution_id"]) == execution_id
                ):
                    continue
                ex_mode = ClaimMode(str(row["claim_mode"]))
                ex_pairs = [
                    (
                        str(p).rstrip("/") if str(p) not in {".", "./"} else ".",
                        str(p) in {".", "./"} or str(p).endswith("/"),
                    )
                    for p in row["relative_paths"]
                ]
                conflicting = self._claims_conflict(claim_mode, normalized_pairs, ex_mode, ex_pairs)
                if conflicting:
                    self.events.emit(
                        workflow_id=workflow_id,
                        project_id=project_id,
                        stage_id=stage_id,
                        work_item_id=work_item_id,
                        event_type=EVENT_WORKSPACE_CLAIM_CONFLICT,
                        actor_type="ownership_manager",
                        actor_id="file_ownership_manager",
                        safe_metadata={
                            "conflicting_paths": conflicting,
                            "held_by_work_item": row["work_item_id"],
                            "held_by_execution": row["execution_id"],
                        },
                        message=f"Ownership conflict for '{work_item_id}': {conflicting}",
                    )
                    raise OwnershipConflictError(
                        f"File ownership conflict on {conflicting} "
                        f"(held by '{row['work_item_id']}').",
                        conflicting_paths=conflicting,
                        workflow_id=workflow_id,
                        work_item_id=work_item_id,
                        safe_detail="ownership_conflict",
                    )

            claim = FileOwnershipClaim(
                project_id=project_id,
                workflow_id=workflow_id,
                work_item_id=work_item_id,
                execution_id=execution_id,
                worker_id=worker_id,
                relative_paths=ordered_paths,
                claim_mode=claim_mode,
                acquired_at=now,
                expires_at=expires_at,
                fencing_token=fencing_token,
                status=ClaimStatus.ACTIVE,
            )
            self.store.save_workspace_claim(
                claim_id=claim.claim_id,
                project_id=claim.project_id,
                workflow_id=claim.workflow_id,
                work_item_id=claim.work_item_id,
                execution_id=claim.execution_id,
                worker_id=claim.worker_id,
                relative_paths=claim.relative_paths,
                claim_mode=claim.claim_mode.value,
                acquired_at=claim.acquired_at,
                expires_at=claim.expires_at,
                fencing_token=claim.fencing_token,
                status=claim.status.value,
            )
            self.events.emit(
                workflow_id=workflow_id,
                project_id=project_id,
                stage_id=stage_id,
                work_item_id=work_item_id,
                event_type=EVENT_WORKSPACE_CLAIM_ACQUIRED,
                actor_type="ownership_manager",
                actor_id="file_ownership_manager",
                safe_metadata={
                    "claim_id": claim.claim_id,
                    "paths": claim.relative_paths,
                    "mode": claim.claim_mode.value,
                    "fencing_token": claim.fencing_token,
                },
            )
            return claim

    def renew_claim(
        self,
        claim: FileOwnershipClaim,
        *,
        expected_fencing_token: int,
        ttl_seconds: float | None = None,
    ) -> FileOwnershipClaim:
        """Extend claim expiry iff active and fencing token matches."""
        with self._lock:
            rows = self.store.list_workspace_claims(
                project_id=claim.project_id,
                workflow_id=claim.workflow_id,
                status=ClaimStatus.ACTIVE.value,
            )
            match = next((r for r in rows if r["claim_id"] == claim.claim_id), None)
            if match is None or int(match["fencing_token"]) != expected_fencing_token:
                raise OwnershipConflictError(
                    f"Claim '{claim.claim_id}' cannot be renewed (stale/inactive).",
                    workflow_id=claim.workflow_id,
                    work_item_id=claim.work_item_id,
                    safe_detail="stale_claim_renewal",
                )
            now = utc_now()
            ttl = ttl_seconds if ttl_seconds is not None else self.default_ttl_seconds
            new_exp = now + timedelta(seconds=ttl)
            self.store.update_workspace_claim_status(
                claim.claim_id, ClaimStatus.ACTIVE.value, expires_at=new_exp
            )
            return claim.model_copy(update={"expires_at": new_exp})

    def verify_claim_and_proposed_paths(
        self,
        *,
        claim: FileOwnershipClaim,
        expected_fencing_token: int,
        workspace_root: str | Path,
        proposed_paths: Sequence[str],
        allow_studio_repo_root: bool = False,
    ) -> None:
        """Fail closed if fencing token is stale or any proposed path escapes claim scope."""
        with self._lock:
            rows = self.store.list_workspace_claims(
                project_id=claim.project_id,
                workflow_id=claim.workflow_id,
                status=ClaimStatus.ACTIVE.value,
            )
            match = next((r for r in rows if r["claim_id"] == claim.claim_id), None)
            if match is None:
                raise OwnershipConflictError(
                    f"Ownership claim '{claim.claim_id}' is no longer active.",
                    workflow_id=claim.workflow_id,
                    work_item_id=claim.work_item_id,
                    safe_detail="inactive_ownership_claim",
                )
            if int(match["fencing_token"]) != expected_fencing_token:
                raise OwnershipConflictError(
                    f"Fencing token mismatch for claim '{claim.claim_id}'.",
                    workflow_id=claim.workflow_id,
                    work_item_id=claim.work_item_id,
                    safe_detail="stale_claim_fencing",
                )

            guard = self._build_guard(workspace_root, allow_studio_repo_root=allow_studio_repo_root)
            claim_pairs = [
                (
                    str(p).rstrip("/") if str(p) not in {".", "./"} else ".",
                    str(p) in {".", "./"} or str(p).endswith("/"),
                )
                for p in claim.relative_paths
            ]
            unauthorized: list[str] = []
            for raw in proposed_paths:
                try:
                    canon, is_dir = normalize_claim_path(raw, guard)
                except WorkspaceSecurityError:
                    unauthorized.append(raw)
                    continue
                if not any(paths_overlap(canon, is_dir, cp, cdir) for cp, cdir in claim_pairs):
                    unauthorized.append(canon)
            if unauthorized:
                raise OwnershipConflictError(
                    f"Proposed write path(s) {unauthorized} exceed claimed scope "
                    f"{claim.relative_paths}.",
                    conflicting_paths=unauthorized,
                    workflow_id=claim.workflow_id,
                    work_item_id=claim.work_item_id,
                    safe_detail="scope_extension_requires_policy",
                )

    def release_claim(self, claim: FileOwnershipClaim, *, stage_id: str | None = None) -> bool:
        """Release an active ownership claim cleanly."""
        with self._lock:
            ok = self.store.update_workspace_claim_status(
                claim.claim_id, ClaimStatus.RELEASED.value
            )
            if ok:
                self.events.emit(
                    workflow_id=claim.workflow_id,
                    project_id=claim.project_id,
                    stage_id=stage_id,
                    work_item_id=claim.work_item_id,
                    event_type=EVENT_WORKSPACE_CLAIM_RELEASED,
                    actor_type="ownership_manager",
                    actor_id="file_ownership_manager",
                    safe_metadata={"claim_id": claim.claim_id, "paths": claim.relative_paths},
                )
            return ok

    def inspect_active_claims(
        self, *, project_id: str | None = None, workflow_id: str | None = None
    ) -> list[dict[str, Any]]:
        """List non-expired active claims for diagnostics and telemetry."""
        self.expire_stale_claims()
        return self.store.list_workspace_claims(
            project_id=project_id,
            workflow_id=workflow_id,
            status=ClaimStatus.ACTIVE.value,
        )


__all__ = [
    "FileOwnershipClaim",
    "FileOwnershipManager",
    "normalize_claim_path",
    "paths_overlap",
]
