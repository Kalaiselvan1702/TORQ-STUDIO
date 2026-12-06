"""Unit tests for DeveloperAgent BaseAgent execution, repair, and provenance."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import InferenceResponse, ResponseKind, ToolCallRequest
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.config import StudioSettings
from torq_studio.development.contracts import DEVELOPER_AGENT_ID
from torq_studio.development.workflow import register_developer_agent
from torq_studio.runtime.contracts import AgentInvocation, AgentStatus, ValidationStatus

if TYPE_CHECKING:
    from pathlib import Path


def _dev_task_payload(ws: Path) -> dict[str, Any]:
    return {
        "project_id": "proj-1",
        "workflow_id": "wf-1",
        "stage_id": "software_implementation",
        "work_item_id": "wi-1",
        "execution_id": "exec-1",
        "engineering_plan_artifact_id": "art-plan",
        "engineering_plan_version": 1,
        "task_id": "TASK-001",
        "task_description": "Implement multiply helper",
        "technical_instructions": "Add multiply() inside math_ops.py",
        "acceptance_criteria": ["multiply(3, 4) == 12"],
        "related_requirement_ids": ["FR-001"],
        "related_component_ids": ["COMP-001"],
        "expected_outputs": ["math_ops.py"],
        "target_files": ["math_ops.py"],
        "allowed_workspace_roots": [str(ws)],
    }


@pytest.mark.asyncio
async def test_developer_agent_reads_workspace_proposes_changeset_and_repairs_bad_output(
    tmp_path: Path,
) -> None:
    """DeveloperAgent inspects files via read-only tools, repairs task mismatch, and succeeds."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "README.md").write_text("# Sample Project\n", encoding="utf-8")

    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path)
    gw = ModelGateway(settings)
    reg = register_developer_agent(settings=settings, gateway=gw)
    agent = reg.get_agent(DEVELOPER_AGENT_ID)

    wrong_task_proposal = {
        "schema_version": "1.0.0",
        "task_id": "TASK-999",
        "implementation_summary": "Wrong task ID",
        "no_changes_needed": False,
        "proposed_changes": [
            {
                "relative_path": "math_ops.py",
                "operation": "CREATE",
                "new_content": "def multiply(a, b):\n    return a * b\n",
                "reason": "Implement multiply",
                "related_task_id": "TASK-999",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "requested_validation_commands": [],
        "acceptance_criteria_notes": {},
        "known_limitations": [],
        "requires_human_attention": False,
    }
    valid_proposal = {
        **wrong_task_proposal,
        "task_id": "TASK-001",
        "implementation_summary": "Implemented math_ops.multiply with test command.",
        "proposed_changes": [
            {
                **wrong_task_proposal["proposed_changes"][0],
                "related_task_id": "TASK-001",
            }
        ],
        "requested_validation_commands": [
            {
                "executable": "pytest",
                "arguments": ["-v"],
                "working_directory": ".",
                "timeout_seconds": 30,
                "purpose": "Run tests",
                "related_task_id": "TASK-001",
            }
        ],
    }

    gw.complete = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.TOOL_CALLS,
                tool_calls=[
                    ToolCallRequest(
                        call_id="ro_read",
                        name="read_file",
                        arguments={"path": "README.md"},
                    )
                ],
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(wrong_task_proposal),
            ),
            InferenceResponse(
                provider="ollama",
                model="qwen2.5-coder:7b",
                kind=ResponseKind.FINAL,
                text=json.dumps(valid_proposal),
            ),
        ]
    )

    res = await agent.execute(
        AgentInvocation(
            agent_id=DEVELOPER_AGENT_ID,
            workspace_root=str(ws),
            input_payload=_dev_task_payload(ws),
        )
    )
    assert res.status == AgentStatus.SUCCEEDED
    assert res.validation_status == ValidationStatus.REPAIRED
    assert res.tool_calls_used == 1
    assert res.iterations_used == 3
    assert res.actual_provider == "ollama"
    assert res.actual_model == "qwen2.5-coder:7b"
    assert not (ws / "math_ops.py").exists()  # Model itself never writes directly to disk
