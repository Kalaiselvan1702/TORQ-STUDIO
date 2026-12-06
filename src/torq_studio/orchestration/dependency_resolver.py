"""Deterministic DAG dependency validation, topological ordering, and failure propagation."""

from __future__ import annotations

import heapq
from typing import TYPE_CHECKING

from torq_studio.errors import DependencyResolutionError
from torq_studio.orchestration.models import StageStatus, WorkflowStage, WorkItem, WorkItemStatus

if TYPE_CHECKING:
    from collections.abc import Sequence


class TaskDependencyResolver:
    """Deterministic Kahn's-algorithm DAG resolver for work items and stages."""

    @staticmethod
    def validate_and_order(items: Sequence[WorkItem]) -> list[WorkItem]:
        """Validate DAG invariants and return deterministic topological execution order."""
        by_id: dict[str, WorkItem] = {}
        index_map: dict[str, int] = {}

        for idx, item in enumerate(items):
            if item.work_item_id in by_id:
                raise DependencyResolutionError(
                    f"Duplicate work_item_id '{item.work_item_id}' in DAG.",
                    workflow_id=item.workflow_id,
                    stage=item.stage_id,
                    safe_detail="duplicate work_item_id",
                )
            by_id[item.work_item_id] = item
            index_map[item.work_item_id] = idx

        in_degree: dict[str, int] = dict.fromkeys(by_id, 0)
        dependents: dict[str, list[str]] = {wid: [] for wid in by_id}

        for item in items:
            seen_deps: set[str] = set()
            for dep_id in item.dependencies:
                if dep_id == item.work_item_id:
                    raise DependencyResolutionError(
                        f"WorkItem '{item.work_item_id}' cannot depend on itself.",
                        workflow_id=item.workflow_id,
                        stage=item.stage_id,
                        safe_detail="self dependency detected",
                    )
                if dep_id not in by_id:
                    raise DependencyResolutionError(
                        f"WorkItem '{item.work_item_id}' references unknown dependency '{dep_id}'.",
                        workflow_id=item.workflow_id,
                        stage=item.stage_id,
                        safe_detail="unknown dependency",
                    )
                if dep_id not in seen_deps:
                    seen_deps.add(dep_id)
                    dependents[dep_id].append(item.work_item_id)
                    in_degree[item.work_item_id] += 1

        # Deterministic heap keyed by (-priority, registration_index, work_item_id)
        heap: list[tuple[int, int, str]] = [
            (-by_id[wid].priority, index_map[wid], wid)
            for wid, deg in in_degree.items()
            if deg == 0
        ]
        heapq.heapify(heap)

        ordered: list[WorkItem] = []
        while heap:
            _, _, wid = heapq.heappop(heap)
            ordered.append(by_id[wid])
            for dep_wid in dependents[wid]:
                in_degree[dep_wid] -= 1
                if in_degree[dep_wid] == 0:
                    heapq.heappush(heap, (-by_id[dep_wid].priority, index_map[dep_wid], dep_wid))

        if len(ordered) != len(by_id):
            cyclic = sorted(wid for wid, deg in in_degree.items() if deg > 0)
            wf_id = items[0].workflow_id if items else None
            raise DependencyResolutionError(
                f"Circular dependency detected among work items: {', '.join(cyclic)}.",
                workflow_id=wf_id,
                safe_detail="circular dependency detected",
            )

        return ordered

    @classmethod
    def get_ready_items(cls, items: Sequence[WorkItem]) -> list[WorkItem]:
        """Return pending/ready items whose dependencies succeeded in deterministic order."""
        ordered = cls.validate_and_order(items)
        status_map = {item.work_item_id: item.status for item in ordered}
        ready: list[WorkItem] = []
        for item in ordered:
            if item.status not in {WorkItemStatus.PENDING, WorkItemStatus.READY}:
                continue
            if all(status_map[dep] == WorkItemStatus.SUCCEEDED for dep in item.dependencies):
                ready.append(item)
        return ready

    @classmethod
    def get_blocked_items(cls, items: Sequence[WorkItem]) -> list[WorkItem]:
        """Return items blocked because any dependency is failed, blocked, or cancelled."""
        ordered = cls.validate_and_order(items)
        status_map = {item.work_item_id: item.status for item in ordered}
        blocked_deps = {
            WorkItemStatus.FAILED,
            WorkItemStatus.BLOCKED,
            WorkItemStatus.CANCELLED,
        }
        blocked: list[WorkItem] = []
        for item in ordered:
            if item.status in {
                WorkItemStatus.SUCCEEDED,
                WorkItemStatus.FAILED,
                WorkItemStatus.CANCELLED,
            }:
                continue
            if any(status_map[dep] in blocked_deps for dep in item.dependencies):
                blocked.append(item)
        return blocked

    @classmethod
    def propagate_failures(cls, items: Sequence[WorkItem]) -> list[WorkItem]:
        """Deterministically mark downstream dependents of failed/blocked items as BLOCKED."""
        ordered = cls.validate_and_order(items)
        status_map = {item.work_item_id: item.status for item in ordered}
        blocking_states = {
            WorkItemStatus.FAILED,
            WorkItemStatus.BLOCKED,
            WorkItemStatus.CANCELLED,
        }
        newly_blocked: list[WorkItem] = []
        for item in ordered:
            if item.status in {
                WorkItemStatus.PENDING,
                WorkItemStatus.READY,
            } and any(status_map[dep] in blocking_states for dep in item.dependencies):
                item.status = WorkItemStatus.BLOCKED
                status_map[item.work_item_id] = WorkItemStatus.BLOCKED
                newly_blocked.append(item)
        return newly_blocked

    @staticmethod
    def validate_and_order_stages(stages: Sequence[WorkflowStage]) -> list[WorkflowStage]:
        """Validate stage DAG invariants and return deterministic topological stage order."""
        by_id: dict[str, WorkflowStage] = {}
        for st in stages:
            if st.stage_id in by_id:
                raise DependencyResolutionError(
                    f"Duplicate stage_id '{st.stage_id}' in workflow.",
                    workflow_id=st.workflow_id,
                    safe_detail="duplicate stage_id",
                )
            by_id[st.stage_id] = st

        in_degree: dict[str, int] = dict.fromkeys(by_id, 0)
        dependents: dict[str, list[str]] = {sid: [] for sid in by_id}

        for st in stages:
            seen_deps: set[str] = set()
            for dep_id in st.depends_on:
                if dep_id == st.stage_id:
                    raise DependencyResolutionError(
                        f"Stage '{st.stage_id}' cannot depend on itself.",
                        workflow_id=st.workflow_id,
                        stage=st.stage_id,
                        safe_detail="self stage dependency",
                    )
                if dep_id not in by_id:
                    raise DependencyResolutionError(
                        f"Stage '{st.stage_id}' references unknown dependency '{dep_id}'.",
                        workflow_id=st.workflow_id,
                        stage=st.stage_id,
                        safe_detail="unknown stage dependency",
                    )
                if dep_id not in seen_deps:
                    seen_deps.add(dep_id)
                    dependents[dep_id].append(st.stage_id)
                    in_degree[st.stage_id] += 1

        heap: list[tuple[int, str]] = [
            (by_id[sid].sequence, sid) for sid, deg in in_degree.items() if deg == 0
        ]
        heapq.heapify(heap)

        ordered: list[WorkflowStage] = []
        while heap:
            _, sid = heapq.heappop(heap)
            ordered.append(by_id[sid])
            for dep_sid in dependents[sid]:
                in_degree[dep_sid] -= 1
                if in_degree[dep_sid] == 0:
                    heapq.heappush(heap, (by_id[dep_sid].sequence, dep_sid))

        if len(ordered) != len(by_id):
            cyclic = sorted(sid for sid, deg in in_degree.items() if deg > 0)
            wf_id = stages[0].workflow_id if stages else None
            raise DependencyResolutionError(
                f"Circular dependency detected among stages: {', '.join(cyclic)}.",
                workflow_id=wf_id,
                safe_detail="circular stage dependency",
            )
        return ordered

    @classmethod
    def get_ready_stages(cls, stages: Sequence[WorkflowStage]) -> list[WorkflowStage]:
        """Return stages eligible to run next in deterministic sequence order."""
        ordered = cls.validate_and_order_stages(stages)
        status_map = {st.stage_id: st.status for st in ordered}
        return [
            st
            for st in ordered
            if st.status in {StageStatus.PENDING, StageStatus.READY}
            and all(status_map[dep] == StageStatus.SUCCEEDED for dep in st.depends_on)
        ]


__all__ = ["TaskDependencyResolver"]
