"""Unit tests for Phase 5 Developer contracts and integrity invariants."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from torq_studio.development.contracts import (
    CodeChangeSet,
    DeveloperChangeProposal,
    DeveloperExecutionReport,
    DeveloperTaskInput,
    DevelopmentExecutionSummary,
    ExecutionOutcomeStatus,
    FileOperation,
    ProposedFileChange,
    StructuredCommandRequest,
    compute_sha256_text,
)


def test_proposed_file_change_hash_and_payload_invariants() -> None:
    """Valid CREATE/UPDATE succeed while missing hash or content hash mismatch fail."""
    content = "def add(a: int, b: int) -> int:\n    return a + b\n"
    sha = compute_sha256_text(content)
    create_ok = ProposedFileChange(
        relative_path="src/calc.py",
        operation=FileOperation.CREATE,
        new_content=content,
        content_sha256=sha,
        reason="Add calculator module",
        related_task_id="TASK-001",
        related_requirement_ids=["FR-001"],
    )
    assert create_ok.content_sha256 == sha

    with pytest.raises(ValidationError, match="content_sha256 mismatch"):
        ProposedFileChange(
            relative_path="src/calc.py",
            operation=FileOperation.CREATE,
            new_content=content,
            content_sha256="deadbeef",
            reason="Bad hash",
            related_task_id="TASK-001",
            related_requirement_ids=["FR-001"],
        )

    with pytest.raises(ValidationError, match="expected_original_sha256"):
        ProposedFileChange(
            relative_path="src/calc.py",
            operation=FileOperation.UPDATE,
            new_content=content,
            reason="Missing original hash",
            related_task_id="TASK-001",
            related_requirement_ids=["FR-001"],
        )


def test_changeset_and_proposal_validation_invariants() -> None:
    """CodeChangeSet enforces total_files and DeveloperChangeProposal checks task alignment."""
    change = ProposedFileChange(
        relative_path="app.py",
        operation=FileOperation.CREATE,
        new_content="print('ok')\n",
        reason="Create app",
        related_task_id="TASK-001",
        related_requirement_ids=["FR-001"],
    )
    cs = CodeChangeSet(
        project_id="proj-1",
        workflow_id="wf-1",
        work_item_id="wi-1",
        execution_id="exec-1",
        engineering_plan_version=1,
        task_id="TASK-001",
        changes=[change],
        total_files=1,
    )
    assert cs.total_files == 1

    with pytest.raises(ValidationError, match="total_files"):
        CodeChangeSet(
            project_id="proj-1",
            workflow_id="wf-1",
            work_item_id="wi-1",
            execution_id="exec-1",
            engineering_plan_version=1,
            task_id="TASK-001",
            changes=[change],
            total_files=2,
        )

    with pytest.raises(ValidationError, match="expected 'TASK-001'"):
        DeveloperChangeProposal(
            task_id="TASK-001",
            implementation_summary="Wrong task target",
            proposed_changes=[change.model_copy(update={"related_task_id": "TASK-999"})],
        )

    no_op = DeveloperChangeProposal(
        task_id="TASK-001",
        implementation_summary="Verified already implemented",
        no_changes_needed=True,
        no_changes_reason="Function already present and tests already pass.",
        requested_validation_commands=[
            StructuredCommandRequest(
                executable="pytest",
                arguments=["-v"],
                purpose="Confirm existing tests pass",
                related_task_id="TASK-001",
            )
        ],
    )
    assert no_op.no_changes_needed is True


def test_task_input_execution_report_and_summary_contracts() -> None:
    """DeveloperTaskInput, ExecutionReport, and Phase 6 Summary serialize cleanly."""
    task_in = DeveloperTaskInput(
        project_id="proj-1",
        workflow_id="wf-1",
        stage_id="software_implementation",
        work_item_id="wi-1",
        execution_id="exec-1",
        engineering_plan_artifact_id="art-plan",
        engineering_plan_version=1,
        task_id="TASK-001",
        task_description="Create core module",
        technical_instructions="Write clean Python",
        acceptance_criteria=["Tests pass"],
        related_requirement_ids=["FR-001"],
        related_component_ids=["COMP-001"],
        expected_outputs=["app.py"],
        allowed_workspace_roots=["E:/projects/ws"],
    )
    assert task_in.task_id == "TASK-001"

    report = DeveloperExecutionReport(
        project_id="proj-1",
        workflow_id="wf-1",
        task_id="TASK-001",
        execution_id="exec-1",
        status=ExecutionOutcomeStatus.SUCCEEDED,
        implementation_summary="Done",
        created_files=["app.py"],
        changed_files=["app.py"],
        execution_duration=0.42,
    )
    assert report.status == ExecutionOutcomeStatus.SUCCEEDED

    summary = DevelopmentExecutionSummary(
        project_id="proj-1",
        workflow_id="wf-1",
        engineering_plan_artifact_id="art-plan",
        engineering_plan_version=1,
        completed_tasks=["TASK-001"],
        changed_files=["app.py"],
        created_files=["app.py"],
        handoff_status="awaiting_phase_6_review_and_qa",
        ready_for_phase_6_review=True,
    )
    assert summary.ready_for_phase_6_review is True
