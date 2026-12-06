"""Unit tests for TaskDependencyResolver DAG ordering, cycle detection, and blocking."""

from __future__ import annotations

import pytest

from torq_studio.errors import DependencyResolutionError
from torq_studio.orchestration.dependency_resolver import TaskDependencyResolver
from torq_studio.orchestration.models import WorkItem, WorkItemStatus


def _item(
    wid: str,
    *,
    deps: list[str] | None = None,
    priority: int = 0,
    status: WorkItemStatus = WorkItemStatus.PENDING,
) -> WorkItem:
    return WorkItem(
        work_item_id=wid,
        workflow_id="wf-dag",
        stage_id="s1",
        title=f"Item {wid}",
        assigned_agent_id="agent_a",
        dependencies=deps or [],
        priority=priority,
        status=status,
    )


def test_dag_deterministic_topological_order_and_priority() -> None:
    """Independent items sort deterministically by priority then registration order."""
    items = [
        _item("wi-low", priority=1),
        _item("wi-child", deps=["wi-low", "wi-high"], priority=10),
        _item("wi-high", priority=5),
    ]
    ordered = TaskDependencyResolver.validate_and_order(items)
    assert [i.work_item_id for i in ordered] == ["wi-high", "wi-low", "wi-child"]

    ready = TaskDependencyResolver.get_ready_items(items)
    assert [i.work_item_id for i in ready] == ["wi-high", "wi-low"]


def test_dag_rejects_duplicate_missing_self_and_cyclic_dependencies() -> None:
    """Resolver raises DependencyResolutionError for invalid graphs."""
    with pytest.raises(DependencyResolutionError):
        TaskDependencyResolver.validate_and_order([_item("dup"), _item("dup")])

    with pytest.raises(DependencyResolutionError):
        TaskDependencyResolver.validate_and_order([_item("self", deps=["self"])])

    with pytest.raises(DependencyResolutionError):
        TaskDependencyResolver.validate_and_order([_item("orphan", deps=["missing"])])

    with pytest.raises(DependencyResolutionError):
        TaskDependencyResolver.validate_and_order(
            [
                _item("a", deps=["b"]),
                _item("b", deps=["c"]),
                _item("c", deps=["a"]),
            ]
        )


def test_dag_propagates_failure_to_downstream_dependents() -> None:
    """Failed upstream item blocks transitive dependents while leaving siblings ready."""
    items = [
        _item("root_fail", status=WorkItemStatus.FAILED),
        _item("child", deps=["root_fail"], status=WorkItemStatus.PENDING),
        _item("grandchild", deps=["child"], status=WorkItemStatus.PENDING),
        _item("sibling", status=WorkItemStatus.PENDING),
    ]
    newly_blocked = TaskDependencyResolver.propagate_failures(items)
    assert [i.work_item_id for i in newly_blocked] == ["child", "grandchild"]
    assert all(i.status == WorkItemStatus.BLOCKED for i in newly_blocked)

    blocked = TaskDependencyResolver.get_blocked_items(items)
    assert [i.work_item_id for i in blocked] == ["child", "grandchild"]
    ready = TaskDependencyResolver.get_ready_items(items)
    assert [i.work_item_id for i in ready] == ["sibling"]
