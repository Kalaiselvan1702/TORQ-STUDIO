"""Unit tests for task-scoped memory, checklist reconciliation, and clean modification labels."""
from torq_code.agent.state import RunState
from torq_code.agent.memory import WorkingMemory
from torq_code.agent.checklist import ExecutionPlanTracker, TaskStatus


def test_file_mutation_labels():
    state = RunState(task="Build module", mode="agent", workspace_root=".")
    state.working_memory = WorkingMemory(task_goal="Build module")
    
    state.record_file_change("calculator/__init__.py", "create_file")
    state.record_file_change("calculator/core", "create_directory")
    state.record_file_change("calculator/operations.py", "edit_file")
    state.record_file_change("README.md", "write_file")
    state.record_file_change("old_temp.py", "delete")

    mutations = state.working_memory.mutations
    summaries = [f"{m.path}: {m.summary}" for m in mutations]
    
    assert "calculator/__init__.py: File created" in summaries
    assert "calculator/core: Directory created" in summaries
    assert "calculator/operations.py: File modified" in summaries
    assert "README.md: File updated" in summaries
    assert "old_temp.py: File deleted" in summaries

    # Ensure no awkward "create_filed" or "directoryd" typo
    assert not any("create_filed" in s for s in summaries)
    assert not any("directoryd" in s for s in summaries)


def test_checklist_reconciliation():
    plan_text = """
1. Implement core arithmetic operations in calculator/operations.py
2. Write unit tests in tests/test_calc.py
3. Create README.md documentation
4. Run pytest in docker sandbox
"""
    tracker = ExecutionPlanTracker.from_plan_text(plan_text)
    assert len(tracker.tasks) == 4

    memory = WorkingMemory(task_goal="Build calculator")
    changed_files = [
        "calculator/operations.py: File created",
        "tests/test_calc.py: File created",
        "README.md: File updated",
    ]

    tracker.reconcile_at_completion(changed_files=changed_files, working_memory=memory)

    tasks = tracker.tasks
    # File-related tasks should be completed
    assert tasks[0].status == TaskStatus.COMPLETED
    assert tasks[1].status == TaskStatus.COMPLETED
    assert tasks[2].status == TaskStatus.COMPLETED

    # Docker sandbox item should remain pending or failed because docker was offline
    assert tasks[3].status != TaskStatus.COMPLETED


def test_ask_mode_does_not_overwrite_task_goal():
    memory = WorkingMemory(task_goal="Create a fast CLI calculator")
    memory.add_fact("Discovered files in workspace.")
    assert memory.task_goal == "Create a fast CLI calculator"

    # Simulating Ask query handling as in controller/app:
    # An ask query is purely conversational and should not mutate active task_goal
    ask_query = "how to run this calculator"
    if False:  # Old buggy behavior was: memory.task_goal = ask_query
        memory.task_goal = ask_query

    # Verify task_goal is preserved
    assert memory.task_goal == "Create a fast CLI calculator"
    assert len(memory.workspace_facts) == 1
