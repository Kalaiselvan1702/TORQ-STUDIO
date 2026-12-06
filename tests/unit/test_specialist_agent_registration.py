"""Unit tests for Phase 4 specialist agent registration and composition."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from torq_studio.agents import (
    ENGINEERING_PLANNER_ID,
    REQUIREMENTS_ANALYST_ID,
    SOLUTION_ARCHITECT_ID,
    compose_planning_factory,
    register_phase4_specialists,
)
from torq_studio.config import StudioSettings
from torq_studio.runtime.registry import AgentRegistryError

if TYPE_CHECKING:
    from pathlib import Path


def test_register_phase4_specialists_without_credentials(tmp_path: Path) -> None:
    """Registration succeeds safely without provider API keys or network calls."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    registry = register_phase4_specialists(settings=settings)

    defs = registry.list_definitions()
    assert [d.agent_id for d in defs] == [
        REQUIREMENTS_ANALYST_ID,
        SOLUTION_ARCHITECT_ID,
        ENGINEERING_PLANNER_ID,
    ]
    for aid in (REQUIREMENTS_ANALYST_ID, SOLUTION_ARCHITECT_ID, ENGINEERING_PLANNER_ID):
        assert registry.exists(aid)
        assert registry.is_enabled(aid)
        assert registry.get_agent(aid).definition.agent_id == aid

    safe_meta = registry.list_safe_metadata()
    assert len(safe_meta) == 3
    assert all("system_instructions" not in item for item in safe_meta)


def test_duplicate_registration_and_disable_behavior(tmp_path: Path) -> None:
    """Duplicate registration raises AgentRegistryError and disable/enable works cleanly."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    registry = register_phase4_specialists(
        settings=settings,
        enabled_states={SOLUTION_ARCHITECT_ID: False},
    )
    assert registry.is_enabled(REQUIREMENTS_ANALYST_ID) is True
    assert registry.is_enabled(SOLUTION_ARCHITECT_ID) is False

    with pytest.raises(AgentRegistryError):
        register_phase4_specialists(settings=settings, registry=registry)

    registry.enable(SOLUTION_ARCHITECT_ID)
    assert registry.is_enabled(SOLUTION_ARCHITECT_ID) is True


def test_compose_planning_factory_wires_orchestrator_and_specialists(tmp_path: Path) -> None:
    """compose_planning_factory returns FactoryOrchestrator with registered specialists."""
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    orchestrator = compose_planning_factory(settings=settings)
    registered_ids = [d.agent_id for d in orchestrator.registry.list_definitions()]
    assert registered_ids == [
        REQUIREMENTS_ANALYST_ID,
        SOLUTION_ARCHITECT_ID,
        ENGINEERING_PLANNER_ID,
    ]
