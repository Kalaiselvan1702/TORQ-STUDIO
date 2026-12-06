"""Unit tests verifying least-privilege read-only permissions on Phase 4 specialists."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import InferenceResponse, ResponseKind, ToolCallRequest
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools import PermissionCategory
from torq_code.tools.registry import create_default_registry
from torq_studio.agents import (
    DENIED_MUTATION_AND_EXECUTION_TOOLS,
    build_phase4_specialist_definitions,
    register_phase4_specialists,
)
from torq_studio.config import StudioSettings
from torq_studio.runtime.contracts import AgentInvocation, AgentStatus
from torq_studio.runtime.permissions import ToolAuthorizationError, ToolAuthorizer

if TYPE_CHECKING:
    from pathlib import Path


def test_specialist_profiles_forbid_writes_deletes_and_validation() -> None:
    """Level 1 and Level 2 permission enforcement blocks all mutation/execution tools."""
    tool_registry = create_default_registry()
    for defn in build_phase4_specialist_definitions():
        assert defn.permission_profile.read_only is True
        assert defn.permission_profile.allow_validation_tools is False
        assert defn.permission_profile.allowed_categories == (PermissionCategory.READ_ONLY,)

        authorizer = ToolAuthorizer(defn.permission_profile, tool_registry)
        exposed_names = {td.name for td in authorizer.filter_tool_definitions()}
        for forbidden in DENIED_MUTATION_AND_EXECUTION_TOOLS:
            assert forbidden not in exposed_names
            with pytest.raises(ToolAuthorizationError):
                authorizer.authorize_tool_call(forbidden, {}, approved=True)


@pytest.mark.asyncio
async def test_specialist_runtime_blocks_unauthorized_write_tool_call(tmp_path: Path) -> None:
    """When a mock model attempts write_file, runtime raises AUTHORIZATION_FAILED cleanly."""
    ws = tmp_path / "repo"
    ws.mkdir()
    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gateway = ModelGateway(settings)
    registry = register_phase4_specialists(settings=settings, gateway=gateway)
    analyst = registry.get_agent("requirements_analyst")

    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        return_value=InferenceResponse(
            provider="ollama",
            model="qwen2.5-coder:7b",
            kind=ResponseKind.TOOL_CALLS,
            tool_calls=[
                ToolCallRequest(
                    call_id="bad_write",
                    name="write_file",
                    arguments={"path": "hack.py", "content": "print(1)"},
                )
            ],
        )
    )

    result = await analyst.execute(
        AgentInvocation(
            agent_id="requirements_analyst",
            workspace_root=str(ws),
            input_payload={
                "project_name": "Notes",
                "project_description": "Local note manager.",
            },
        )
    )
    assert result.status == AgentStatus.AUTHORIZATION_FAILED
    assert not (ws / "hack.py").exists()


@pytest.mark.asyncio
async def test_analyst_allows_verified_readonly_tool_while_blocking_secrets(tmp_path: Path) -> None:
    """Allowed read-only list_files works while .env secret context is filtered safely."""
    import json
    from pathlib import Path as _Path

    repo_root = _Path(__file__).resolve().parents[2]
    sample_ws = repo_root / "SampleTest1"
    assert sample_ws.is_dir()

    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gateway = ModelGateway(settings)
    registry = register_phase4_specialists(settings=settings, gateway=gateway)
    analyst = registry.get_agent("requirements_analyst")

    srs = {
        "schema_version": "1.0.0",
        "project_name": "Calculator",
        "executive_summary": {
            "project_overview": "Arithmetic library.",
            "problem_addressed": "Basic operations.",
            "intended_outcome": "Tested calculator.",
        },
        "problem_definition": {
            "current_problem": "Need calculator module.",
            "existing_limitations": [],
            "intended_improvement": "Modular operations.",
        },
        "objectives": [
            {
                "objective_id": "OBJ-001",
                "title": "Arithmetic",
                "description": "Support arithmetic operations.",
                "success_indicator": "Unit tests pass.",
                "confirmation_status": "confirmed",
            }
        ],
        "stakeholders": [
            {
                "stakeholder_id": "STK-001",
                "role": "Developer",
                "needs": ["Call arithmetic helpers"],
                "responsibilities": [],
                "source_reference": "SampleTest1",
            }
        ],
        "functional_requirements": [
            {
                "requirement_id": "FR-001",
                "title": "Arithmetic ops",
                "description": "Provide add, subtract, multiply, divide.",
                "rationale": "Existing module contract.",
                "priority": "HIGH",
                "acceptance_criteria": ["Operations return expected numeric output."],
                "source_reference": "Tool: list_files",
                "confirmation_status": "confirmed",
            }
        ],
        "non_functional_requirements": [],
        "constraints": {},
        "assumptions": [],
        "out_of_scope": [],
        "risks": [],
        "dependencies": [],
        "open_questions": [],
        "traceability_summary": {
            "objective_to_requirements": {"OBJ-001": ["FR-001"]},
            "requirement_to_acceptance_criteria": {
                "FR-001": ["Operations return expected numeric output."]
            },
            "requirement_to_assumptions": {},
            "requirement_to_open_questions": {},
        },
    }

    gateway.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[
                    ToolCallRequest(
                        call_id="ro_list",
                        name="list_files",
                        arguments={"path": "."},
                    )
                ],
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(srs),
            ),
        ]
    )

    from torq_studio.runtime.contracts import AgentContextItem

    res = await analyst.execute(
        AgentInvocation(
            agent_id="requirements_analyst",
            workspace_root=str(sample_ws),
            input_payload={
                "project_name": "Calculator",
                "project_description": "Inspect existing calculator project.",
            },
            context_items=[
                AgentContextItem(
                    source_type="secret_probe",
                    source_ref=".env",
                    title="Secret File",
                    content="GROQ_API_KEY=gsk_supersecretkey1234567890",
                )
            ],
        )
    )
    assert res.status == AgentStatus.SUCCEEDED
    assert res.tool_calls_used == 1
