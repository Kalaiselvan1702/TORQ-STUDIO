"""Unit tests for ConcurrencyPolicy validation, clamping, fallback rules, and ResourceManager."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError

from torq_studio.concurrency.contracts import HARD_MAX_CONCURRENT_DEVELOPERS, ConcurrencyPolicy
from torq_studio.concurrency.policy import evaluate_parallel_eligibility, policy_from_settings
from torq_studio.concurrency.resource_manager import ResourceManager
from torq_studio.config import StudioSettings
from torq_studio.development.worktree_manager import GitBaselineStatus
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import WorkItem
from torq_studio.persistence.factory_store import FactoryStore

if TYPE_CHECKING:
    from pathlib import Path


def test_concurrency_policy_defaults_ceiling_and_invariant_validation() -> None:
    pol = ConcurrencyPolicy()
    assert pol.enabled is True
    assert pol.max_concurrent_developers == 2
    assert HARD_MAX_CONCURRENT_DEVELOPERS == 4
    assert pol.max_concurrent_agents == 2
    assert pol.max_concurrent_per_workflow == 2
    assert pol.max_concurrent_per_project == 2
    assert pol.max_concurrent_model_requests == 2

    with pytest.raises(ValidationError):
        ConcurrencyPolicy(max_concurrent_developers=5, max_concurrent_agents=6)

    with pytest.raises(ValidationError):
        ConcurrencyPolicy(max_concurrent_per_workflow=4, max_concurrent_agents=2)

    with pytest.raises(ValidationError):
        ConcurrencyPolicy(heartbeat_interval_seconds=60.0, lease_ttl_seconds=100.0)

    settings = StudioSettings(_env_file=None, max_concurrent_developers=2, max_concurrent_agents=2)
    req_higher = ConcurrencyPolicy(
        max_concurrent_agents=4,
        max_concurrent_developers=4,
        max_concurrent_per_workflow=4,
        max_concurrent_per_project=4,
    )
    clamped = policy_from_settings(settings, req_higher)
    assert clamped.max_concurrent_developers == 2
    assert clamped.max_concurrent_agents == 2
    assert clamped.max_concurrent_per_workflow == 2


def test_parallel_eligibility_triggers_sequential_fallback_when_unsafe(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    pol = ConcurrencyPolicy()
    items = [
        WorkItem(
            work_item_id="wi-1",
            workflow_id="wf-1",
            stage_id="implementation",
            title="A",
            assigned_agent_id="developer_agent",
            target_files=["a.py"],
        ),
        WorkItem(
            work_item_id="wi-2",
            workflow_id="wf-1",
            stage_id="implementation",
            title="B",
            assigned_agent_id="developer_agent",
            target_files=["b.py"],
        ),
    ]

    ok_dirty, r_dirty = evaluate_parallel_eligibility(
        policy=pol,
        ready_items=items,
        git_baseline=GitBaselineStatus(ws, True, False, "abc", "dirty"),
        workspace_root=ws,
    )
    assert not ok_dirty
    assert "dirty_user_working_tree" in r_dirty

    ok_nogit, r_nogit = evaluate_parallel_eligibility(
        policy=pol,
        ready_items=items,
        git_baseline=GitBaselineStatus(ws, False, False, None, "not_a_git_repository"),
        workspace_root=ws,
    )
    assert not ok_nogit
    assert any(r.startswith("non_git_workspace:") for r in r_nogit)

    ok_disabled, r_disabled = evaluate_parallel_eligibility(
        policy=ConcurrencyPolicy(enabled=False),
        ready_items=items,
        git_baseline=GitBaselineStatus(ws, True, True, "abc"),
        workspace_root=ws,
    )
    assert not ok_disabled
    assert "concurrency_disabled_by_policy" in r_disabled

    ok_clean, r_clean = evaluate_parallel_eligibility(
        policy=pol,
        ready_items=items,
        git_baseline=GitBaselineStatus(ws, True, True, "abc"),
        workspace_root=ws,
    )
    assert ok_clean
    assert r_clean == []


@pytest.mark.asyncio
async def test_resource_manager_bounds_concurrent_slots_and_provider_quotas(
    tmp_path: Path,
) -> None:
    settings = StudioSettings(_env_file=None, studio_db_path=tmp_path / "studio.db")
    store = FactoryStore(settings=settings)
    bus = WorkflowEventBus(store)
    proj = store.save_project(
        __import__("torq_studio.orchestration.models", fromlist=["Project"]).Project(
            project_id="proj-res", name="Res", workspace_root=str(tmp_path)
        )
    )
    from torq_studio.orchestration.models import (
        StageDefinition,
        WorkflowDefinition,
        WorkflowRun,
        WorkflowStage,
    )

    wf_def = WorkflowDefinition(
        workflow_definition_id="res-def",
        name="Res",
        description="Res",
        stages=[StageDefinition(stage_id="s1", name="S1", sequence=1)],
    )
    store.save_workflow_definition(wf_def)
    run = WorkflowRun(
        workflow_id="wf-res", project_id=proj.project_id, workflow_definition_id="res-def"
    )
    stage = WorkflowStage(workflow_id="wf-res", stage_id="s1", name="S1", sequence=1)
    wi1 = WorkItem(
        work_item_id="wi-1",
        workflow_id="wf-res",
        stage_id="s1",
        title="T1",
        assigned_agent_id="developer_agent",
    )
    wi2 = WorkItem(
        work_item_id="wi-2",
        workflow_id="wf-res",
        stage_id="s1",
        title="T2",
        assigned_agent_id="developer_agent",
    )
    wi3 = WorkItem(
        work_item_id="wi-3",
        workflow_id="wf-res",
        stage_id="s1",
        title="T3",
        assigned_agent_id="developer_agent",
    )
    store.create_workflow_bundle(run, [stage], [wi1, wi2, wi3], [])

    pol = ConcurrencyPolicy(
        max_concurrent_agents=2,
        max_concurrent_developers=2,
        max_concurrent_per_workflow=2,
        max_concurrent_per_project=2,
        provider_concurrency_limits={"ollama": 1, "groq": 2},
    )
    rm = ResourceManager(policy=pol, store=store, event_bus=bus)

    active_now = 0
    max_seen = 0

    async def worker(wi_id: str, idx: int) -> None:
        nonlocal active_now, max_seen
        async with rm.reserve_execution_slot(
            workflow_id="wf-res",
            project_id=proj.project_id,
            work_item_id=wi_id,
            execution_id=f"exec-{idx}",
            is_developer=True,
        ):
            active_now += 1
            max_seen = max(max_seen, active_now)
            await asyncio.sleep(0.03)
            active_now -= 1

    await asyncio.gather(worker("wi-1", 1), worker("wi-2", 2), worker("wi-3", 3))
    assert max_seen == 2
    assert rm.peak_developers == 2
    assert rm.active_agents == 0
    assert store.list_resource_reservations(status="active") == []

    # Provider semaphore strictly caps ollama at 1 even when global model slots > 1
    ollama_active = 0
    ollama_peak = 0

    async def ollama_call() -> None:
        nonlocal ollama_active, ollama_peak
        async with rm.reserve_model_slot("ollama"):
            ollama_active += 1
            ollama_peak = max(ollama_peak, ollama_active)
            await asyncio.sleep(0.02)
            ollama_active -= 1

    await asyncio.gather(ollama_call(), ollama_call())
    assert ollama_peak == 1
