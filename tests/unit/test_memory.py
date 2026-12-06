"""Unit tests for Execution Modes and Working Memory subsystem."""

from __future__ import annotations

import json
from pathlib import Path

from torq_code.agent.memory import (
    ExecutionMode,
    MutationEntry,
    PlanStep,
    PlanStepStatus,
    VerificationEntry,
    WorkingMemory,
)
from torq_code.agent.state import RunPhase, RunState


def test_execution_modes() -> None:
    """Verify execution mode enum values."""
    assert ExecutionMode.ASK == "ask"
    assert ExecutionMode.PLAN == "plan"
    assert ExecutionMode.AGENT == "agent"


def test_plan_step_status() -> None:
    """Verify plan step status enum values."""
    assert PlanStepStatus.PENDING == "pending"
    assert PlanStepStatus.IN_PROGRESS == "in_progress"
    assert PlanStepStatus.DONE == "done"
    assert PlanStepStatus.FAILED == "failed"


def test_working_memory_facts() -> None:
    """Verify adding facts to working memory with deduplication."""
    wm = WorkingMemory(task_goal="Explore codebase", active_mode=ExecutionMode.ASK)
    wm.add_fact("Uses Python 3.11+ and Pydantic v2")
    wm.add_fact("Uses Python 3.11+ and Pydantic v2")  # duplicate
    wm.add_fact("   ")  # empty

    assert len(wm.workspace_facts) == 1
    assert wm.workspace_facts[0] == "Uses Python 3.11+ and Pydantic v2"


def test_working_memory_plan_steps() -> None:
    """Verify creating and updating plan steps."""
    wm = WorkingMemory(task_goal="Add feature", active_mode=ExecutionMode.PLAN)

    step1 = wm.add_plan_step("Inspect target module", acceptance_criteria="All exports identified")
    step2 = wm.add_plan_step("Apply patch with new function")

    assert len(wm.plan_steps) == 2
    assert step1.status == PlanStepStatus.PENDING
    assert step1.acceptance_criteria == "All exports identified"

    # Update status
    updated = wm.update_step_status(step1.step_id, PlanStepStatus.DONE, notes="Found 3 functions")
    assert updated is True
    assert step1.status == PlanStepStatus.DONE
    assert step1.notes == "Found 3 functions"

    # Non-existent step
    assert wm.update_step_status("non-existent", PlanStepStatus.DONE) is False


def test_working_memory_mutations_and_verifications() -> None:
    """Verify tracking mutations and test verification entries."""
    wm = WorkingMemory(task_goal="Fix bug", active_mode=ExecutionMode.AGENT)

    m = wm.record_mutation("src/app.py", "patch", "Added null check (+4 lines)")
    assert isinstance(m, MutationEntry)
    assert len(wm.mutations) == 1
    assert wm.mutations[0].path == "src/app.py"

    v = wm.record_verification("run_pytest", True, "12 passed in 1.2s")
    assert isinstance(v, VerificationEntry)
    assert len(wm.verifications) == 1
    assert wm.verifications[0].passed is True


def test_working_memory_decisions() -> None:
    """Verify recording decisions."""
    wm = WorkingMemory(task_goal="Refactor", active_mode=ExecutionMode.AGENT)
    wm.add_decision("Selected dataclasses instead of pydantic for zero dependency")
    wm.add_decision("Selected dataclasses instead of pydantic for zero dependency")  # duplicate

    assert len(wm.decisions) == 1


def test_working_memory_to_markdown_context() -> None:
    """Verify formatting compact markdown context block."""
    wm = WorkingMemory(task_goal="Implement calculator divide", active_mode=ExecutionMode.AGENT)
    wm.add_fact("Found calculator.py with add, sub, mul")
    s1 = wm.add_plan_step("Add divide function")
    s2 = wm.add_plan_step("Verify tests pass")
    wm.update_step_status(s1.step_id, PlanStepStatus.DONE)
    wm.record_mutation("calculator.py", "patch", "Added divide function")
    wm.record_verification("run_pytest", True, "2 passed")
    wm.add_decision("Raise ValueError on division by zero")

    md = wm.to_markdown_context()

    assert "<WORKING_MEMORY>" in md
    assert "</WORKING_MEMORY>" in md
    assert "**Active Mode:** AGENT" in md
    assert "**Goal:** Implement calculator divide" in md
    assert "Found calculator.py with add, sub, mul" in md
    assert "[x] Add divide function" in md
    assert "[ ] Verify tests pass" in md
    assert "`calculator.py` (patch): Added divide function" in md
    assert "run_pytest [PASS]: 2 passed" in md
    assert "Raise ValueError on division by zero" in md


def test_working_memory_to_failover_context() -> None:
    """Verify failover context injection string."""
    wm = WorkingMemory(task_goal="Implement feature", active_mode=ExecutionMode.AGENT)
    wm.add_fact("Target file is src/app.py")

    failover_msg = wm.to_failover_context(from_provider="gemini-3.8-flash", to_provider="groq")

    assert "[SYSTEM NOTICE: MODEL CASCADE FAILOVER]" in failover_msg
    assert "failed over from gemini-3.8-flash to groq" in failover_msg
    assert "<WORKING_MEMORY>" in failover_msg
    assert "Target file is src/app.py" in failover_msg


def test_run_state_working_memory_integration(tmp_path: Path) -> None:
    """Verify RunState initializes and persists working memory."""
    state = RunState(
        task="Create user authentication module",
        workspace_root=str(tmp_path),
        mode=ExecutionMode.PLAN,
    )

    # Automatically initialized
    assert state.working_memory is not None
    assert state.working_memory.task_goal == "Create user authentication module"
    assert state.working_memory.active_mode == ExecutionMode.PLAN

    # File change synchronization
    state.record_file_change("src/auth.py", "create", diff="+ def login(): pass\n")
    assert len(state.changed_files) == 1
    assert len(state.working_memory.mutations) == 1
    assert state.working_memory.mutations[0].path == "src/auth.py"

    # Persist and reload
    state_file = state.save_to_disk(str(tmp_path))
    assert state_file.exists()

    loaded = RunState.load_from_disk(state_file)
    assert loaded.mode == ExecutionMode.PLAN
    assert loaded.working_memory is not None
    assert loaded.working_memory.task_goal == "Create user authentication module"
    assert len(loaded.working_memory.mutations) == 1
    assert loaded.working_memory.mutations[0].path == "src/auth.py"
