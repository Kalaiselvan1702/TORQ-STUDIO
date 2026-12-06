"""Structured, Backend-Owned Execution Checklist and Task State Machine.

Maintains live state of planned tasks, maps tool results to verification criteria,
and drives real-time updates for Working Memory and the frontend UI.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field


class TaskStatus(str, Enum):
    """Lifecycle statuses for an execution task."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    BLOCKED = "blocked"
    FAILED = "failed"


def clean_markdown_text(text: str) -> str:
    """Strip raw markdown markers (**bold**, `code`, [x], leading numbering/bullets) for clean UI rendering."""
    # Remove leading numbering like 1., 2), or checkboxes like [ ], [x], - [ ]
    cleaned = re.sub(r"^\s*\d+[\.\)]\s*", "", text)
    cleaned = re.sub(r"^\s*[-*]?\s*\[\s*[xX]?\s*\]\s*", "", cleaned)
    # Remove bold/italic asterisks and underscores
    cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"\*([^*]+)\*", r"\1", cleaned)
    cleaned = re.sub(r"__([^_]+)__", r"\1", cleaned)
    # Normalize backticks for readable titles
    cleaned = cleaned.replace("`", "")
    return cleaned.strip()


class ChecklistTask(BaseModel):
    """A discrete, verifiable unit of work within the execution plan."""

    task_id: str = Field(default_factory=lambda: f"task_{uuid.uuid4().hex[:6]}")
    title: str
    description: str = ""
    order: int = 0
    status: TaskStatus = TaskStatus.PENDING
    dependencies: list[str] = Field(default_factory=list)
    target_files: list[str] = Field(default_factory=list)
    created_files: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    failure_reason: Optional[str] = None

    def start(self) -> None:
        """Mark task as actively executing."""
        if self.status != TaskStatus.COMPLETED:
            self.status = TaskStatus.IN_PROGRESS
            if not self.started_at:
                self.started_at = datetime.now(timezone.utc)

    def complete(self, evidence_item: str) -> None:
        """Mark task as verified and completed."""
        self.status = TaskStatus.COMPLETED
        self.completed_at = datetime.now(timezone.utc)
        if evidence_item and evidence_item not in self.evidence:
            self.evidence.append(evidence_item)

    def fail(self, reason: str) -> None:
        """Mark task as failed."""
        self.status = TaskStatus.FAILED
        self.failure_reason = reason


class ExecutionPlanTracker(BaseModel):
    """Engine responsible for tracking, evaluating, and synchronizing tasks with tool operations."""

    tasks: list[ChecklistTask] = Field(default_factory=list)

    @classmethod
    def from_plan_text(cls, plan_text: str) -> ExecutionPlanTracker:
        """Parse structured plan text into clean, typed ChecklistTask items."""
        tracker = cls()
        lines = plan_text.splitlines()
        order = 1

        # Look for numbered items or checkbox items
        # e.g. "1. Create package skeleton - add calculator/__init__.py"
        # e.g. "- [ ] Implement operations - write operations.py"
        pattern = re.compile(r"^(?:[-*]\s*\[\s*[xX]?\s*\]|\d+[\.\)]|\s*[-*])\s+(.+)$")

        for line in lines:
            line_str = line.strip()
            if not line_str or line_str.startswith("#"):
                continue

            match = pattern.match(line_str)
            if match:
                raw_item = match.group(1).strip()
                # Skip headings or non-task list lines
                if len(raw_item) < 3 or raw_item.endswith(":") or raw_item.startswith("http"):
                    continue

                # Separate title and description (support **Bold Title** rest of text or separator)
                bold_match = re.match(r"^\*\*([^*]+)\*\*\s*(?:[-—:]\s*)?(.*)$", raw_item)
                if bold_match:
                    clean_title = clean_markdown_text(bold_match.group(1))
                    clean_desc = clean_markdown_text(bold_match.group(2))
                else:
                    parts = re.split(r"\s+[-—:]\s+", raw_item, maxsplit=1)
                    clean_title = clean_markdown_text(parts[0])
                    clean_desc = clean_markdown_text(parts[1]) if len(parts) > 1 else ""

                # Extract potential file targets mentioned in the line
                file_targets = re.findall(r"[\w\-\.\/]+\.(?:py|md|txt|json|toml|cfg|yaml|yml|sh)", raw_item)
                clean_targets = [f.strip("`'\",") for f in file_targets if not f.startswith("http")]

                # Only add if not duplicate title
                if not any(t.title.lower() == clean_title.lower() for t in tracker.tasks):
                    task = ChecklistTask(
                        task_id=f"task_{order:02d}",
                        title=clean_title,
                        description=clean_desc,
                        order=order,
                        status=TaskStatus.PENDING,
                        target_files=clean_targets,
                    )
                    tracker.tasks.append(task)
                    order += 1
                    if len(tracker.tasks) >= 50:
                        break

        # Fallback if no checklist items were found
        if not tracker.tasks:
            default_tasks = [
                ChecklistTask(task_id="task_01", title="Inspect project structure", description="Analyze existing files and setup", order=1),
                ChecklistTask(task_id="task_02", title="Implement source modules", description="Create or modify required files", order=2),
                ChecklistTask(task_id="task_03", title="Write tests and verify", description="Run verification checks in sandbox", order=3),
            ]
            tracker.tasks = default_tasks

        return tracker

    def on_tool_started(self, tool_name: str, arguments: dict[str, Any]) -> Optional[ChecklistTask]:
        """Match tool invocation to a pending task and transition to IN_PROGRESS."""
        target_path = arguments.get("path") or arguments.get("directory") or ""
        matched_task: Optional[ChecklistTask] = None

        for task in self.tasks:
            if task.status == TaskStatus.PENDING:
                # Direct file match
                if target_path and any(target_path.endswith(tf) or tf.endswith(target_path) for tf in task.target_files):
                    task.start()
                    return task
                # Test execution match
                if tool_name in {"run_pytest", "run_python_compile"} and (
                    "test" in task.title.lower() or "verify" in task.title.lower()
                ):
                    task.start()
                    return task
                if not matched_task:
                    matched_task = task

        # If no specific target matched, transition the first pending task
        if matched_task:
            matched_task.start()
            return matched_task
        return None

    def on_tool_completed(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        success: bool,
        output_summary: str,
        changed_files: Optional[list[str]] = None,
    ) -> list[ChecklistTask]:
        """Evaluate task completion criteria against tool results."""
        updated: list[ChecklistTask] = []
        target_path = arguments.get("path") or ""
        cf_list = changed_files or []

        for task in self.tasks:
            if task.status == TaskStatus.COMPLETED:
                continue

            # 1. File creation / mutation criteria
            if tool_name in {"create_file", "write_file", "apply_patch"} and success:
                # Check if this tool touched files belonging to the task
                is_target = any(
                    target_path.endswith(tf) or tf.endswith(target_path) for tf in task.target_files
                ) or any(
                    any(cf.endswith(tf) or tf.endswith(cf) for tf in task.target_files)
                    for cf in cf_list
                )
                # Or if task title mentions the file or operation
                if not is_target and target_path:
                    base_name = target_path.split("/")[-1].split(".")[0]
                    if len(base_name) > 3 and base_name.lower() in task.title.lower():
                        is_target = True

                if is_target or (task.status == TaskStatus.IN_PROGRESS and not task.target_files):
                    for cf in (changed_files or [target_path]):
                        if cf and cf not in task.created_files:
                            task.created_files.append(cf)
                    task.complete(f"{tool_name} successfully applied on '{target_path or changed_files}'")
                    updated.append(task)
                    continue

            # 2. Testing / verification criteria
            if tool_name in {"run_pytest", "run_python_compile"} and success:
                if "test" in task.title.lower() or "verify" in task.title.lower() or "analysis" in task.title.lower():
                    task.complete(f"Sandbox test passed: {output_summary[:100]}")
                    updated.append(task)
                    continue

            # 3. Failure tracking
            if not success and task.status == TaskStatus.IN_PROGRESS:
                if any(target_path.endswith(tf) for tf in task.target_files) or "test" in task.title.lower():
                    task.fail(output_summary[:140])
                    updated.append(task)

        return updated

    def reconcile_at_completion(
        self,
        changed_files: list[Any],
        working_memory: Optional[Any] = None,
    ) -> list[ChecklistTask]:
        """Reconcile all task statuses against verified file creations and sandbox executions."""
        created_paths = set()
        for f in changed_files:
            path_val = f.path if hasattr(f, "path") else (f.get("path") if isinstance(f, dict) else str(f))
            created_paths.add(path_val.replace("\\", "/"))

        # Check sandbox verification records
        sandbox_verifications = getattr(working_memory, "verifications", []) if working_memory else []
        tests_passed = any(getattr(v, "passed", False) for v in sandbox_verifications)
        tests_failed = any(not getattr(v, "passed", False) for v in sandbox_verifications)

        updated: list[ChecklistTask] = []
        for task in self.tasks:
            if task.status == TaskStatus.COMPLETED:
                continue

            t_lower = task.title.lower()

            # 1. Direct file matches
            matching_files = [
                cp for cp in created_paths
                if any(cp.endswith(tf) or tf.endswith(cp) for tf in task.target_files)
                or (task.title and len(cp.split("/")[-1].split(".")[0]) > 3 and cp.split("/")[-1].split(".")[0].lower() in t_lower)
            ]

            # 2. Heuristic keywords match to created files
            if not matching_files:
                if ("init" in t_lower or "skeleton" in t_lower) and any("__init__.py" in cp for cp in created_paths):
                    matching_files.append("__init__.py")
                elif ("readme" in t_lower or "document" in t_lower) and any("README.md" in cp for cp in created_paths):
                    matching_files.append("README.md")
                elif ("cli" in t_lower or "command" in t_lower or "argparse" in t_lower) and any("cli.py" in cp or "__main__.py" in cp for cp in created_paths):
                    matching_files.append("cli.py")
                elif ("test" in t_lower or "test_operations" in t_lower) and not ("run" in t_lower or "pytest" in t_lower or "sandbox" in t_lower) and any("test" in cp for cp in created_paths):
                    matching_files.append("tests")
                elif ("operation" in t_lower or "math" in t_lower or "arithmetic" in t_lower or "add" in t_lower or "function" in t_lower) and any("operations.py" in cp or "core.py" in cp for cp in created_paths):
                    matching_files.append("operations.py")

            if matching_files:
                task.complete(f"Files verified on disk: {', '.join(matching_files)}")
                updated.append(task)
            elif "pytest" in t_lower or "sandbox" in t_lower or "run test" in t_lower or "test suite" in t_lower:
                if tests_passed:
                    task.complete("Sandbox verification passed")
                    updated.append(task)
                elif tests_failed or sandbox_verifications:
                    task.fail("Sandbox verification failed or Docker was unreachable")
                    updated.append(task)

        return updated

    def to_markdown_summary(self) -> str:
        """Render clean checklist summary for display or prompt injection."""
        lines = []
        for t in self.tasks:
            if t.status == TaskStatus.COMPLETED:
                icon = "[x]"
            elif t.status == TaskStatus.IN_PROGRESS:
                icon = "[-]"
            elif t.status == TaskStatus.FAILED:
                icon = "[!]"
            else:
                icon = "[ ]"
            lines.append(f"{icon} {t.title}")
        return "\n".join(lines)
