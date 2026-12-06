"""Working Memory and Execution Modes for TORQ CODE.

Maintains canonical, provider-neutral working memory across iterations
and seamless model cascade failovers (Gemini 3.8 Flash -> Groq -> Ollama).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class ExecutionMode(str, Enum):
    """Tri-modal execution state for TORQ CODE."""

    ASK = "ask"
    PLAN = "plan"
    AGENT = "agent"


class PlanStepStatus(str, Enum):
    """Execution status for an individual plan item."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    FAILED = "failed"


class PlanStep(BaseModel):
    """A single discrete milestone or step in the execution plan."""

    step_id: str = Field(default_factory=lambda: f"step-{str(uuid.uuid4())[:6]}")
    description: str
    status: PlanStepStatus = PlanStepStatus.PENDING
    acceptance_criteria: Optional[str] = None
    notes: Optional[str] = None


class MutationEntry(BaseModel):
    """Record of a file modification made by the agent."""

    path: str
    change_type: str  # "create", "patch", "overwrite"
    summary: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class VerificationEntry(BaseModel):
    """Record of a validation or test execution run inside the sandbox."""

    tool: str
    passed: bool
    summary: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class CommonKnowledgeBase(BaseModel):
    """Global, workspace-wide shared knowledge base across all chat sessions.
    
    Aggregates architectural insights, repository conventions, discovered facts,
    and notes discovered across any chat column or agent iteration.
    """

    project_name: str = "TORQ Workspace"
    global_facts: list[str] = Field(default_factory=list)
    architecture_notes: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    last_updated: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def add_global_fact(self, fact: str) -> None:
        """Add a persistent workspace fact."""
        clean = fact.strip()
        if clean and clean not in self.global_facts:
            self.global_facts.append(clean)
            self.last_updated = datetime.now(timezone.utc)

    def add_architecture_note(self, note: str) -> None:
        """Add a global architecture observation or guideline."""
        clean = note.strip()
        if clean and clean not in self.architecture_notes:
            self.architecture_notes.append(clean)
            self.last_updated = datetime.now(timezone.utc)

    def sync_with_memory(self, wm: WorkingMemory) -> None:
        """Harvest facts and decisions from a session working memory."""
        for fact in wm.workspace_facts:
            self.add_global_fact(fact)
        for dec in wm.decisions:
            self.add_architecture_note(dec)

    def to_markdown_context(self) -> str:
        """Render a compact knowledge base block for agent prompt injection."""
        if not self.global_facts and not self.architecture_notes:
            return ""
        lines = [
            "<COMMON_KNOWLEDGE_BASE>",
            f"- **Repository Context:** {self.project_name}",
        ]
        if self.global_facts:
            lines.append("- **Global Workspace Knowledge:**")
            for f in self.global_facts[-8:]:
                lines.append(f"  * {f}")
        if self.architecture_notes:
            lines.append("- **Architecture Notes & Guidelines:**")
            for n in self.architecture_notes[-5:]:
                lines.append(f"  * {n}")
        lines.append("</COMMON_KNOWLEDGE_BASE>")
        return "\n".join(lines)


class WorkingMemory(BaseModel):
    """Canonical, provider-neutral working memory for agent execution.

    Preserves critical task state, discovered workspace facts, implementation
    checklists, mutation records, and verification history across turns and
    mid-task model cascade switches.
    """

    task_id: Optional[str] = None
    task_goal: str
    active_mode: ExecutionMode = ExecutionMode.AGENT
    proposed_plan: Optional[str] = None
    plan_approved: bool = False
    approved_plan: Optional[str] = None
    workspace_facts: list[str] = Field(default_factory=list)
    plan_steps: list[PlanStep] = Field(default_factory=list)
    mutations: list[MutationEntry] = Field(default_factory=list)
    verifications: list[VerificationEntry] = Field(default_factory=list)
    decisions: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def add_fact(self, fact: str) -> None:
        """Add a discovered fact about the workspace if not already present."""
        clean = fact.strip()
        if clean and clean not in self.workspace_facts:
            self.workspace_facts.append(clean)

    def add_plan_step(self, description: str, acceptance_criteria: Optional[str] = None) -> PlanStep:
        """Append an actionable plan step to the working memory checklist."""
        step = PlanStep(
            description=description.strip(),
            acceptance_criteria=acceptance_criteria.strip() if acceptance_criteria else None,
        )
        self.plan_steps.append(step)
        return step

    def update_step_status(
        self,
        step_id: str,
        status: PlanStepStatus,
        notes: Optional[str] = None,
    ) -> bool:
        """Update the status of a plan step by ID."""
        for step in self.plan_steps:
            if step.step_id == step_id:
                step.status = status
                if notes:
                    step.notes = notes
                return True
        return False

    def record_mutation(self, path: str, change_type: str, summary: str) -> MutationEntry:
        """Record an applied file change."""
        entry = MutationEntry(
            path=path,
            change_type=change_type,
            summary=summary,
        )
        self.mutations.append(entry)
        return entry

    def record_verification(self, tool: str, passed: bool, summary: str) -> VerificationEntry:
        """Record a test or syntax check outcome."""
        entry = VerificationEntry(
            tool=tool,
            passed=passed,
            summary=summary,
        )
        self.verifications.append(entry)
        return entry

    def add_decision(self, decision: str) -> None:
        """Record an architectural or implementation choice made by the agent."""
        clean = decision.strip()
        if clean and clean not in self.decisions:
            self.decisions.append(clean)

    def to_markdown_context(self) -> str:
        """Render a compact, high-signal markdown block for model context injection."""
        lines = [
            "<WORKING_MEMORY>",
            f"- **Active Mode:** {self.active_mode.value.upper()}",
            f"- **Goal:** {self.task_goal}",
        ]

        if self.approved_plan and (self.plan_approved or self.approved_plan):
            lines.append("- **Approved Implementation Plan & Roadmap:**")
            plan_lines = [l for l in self.approved_plan.splitlines() if l.strip()]
            for pl in plan_lines[:20]:
                lines.append(f"  {pl}")

        if self.workspace_facts:
            lines.append("- **Discovered Workspace Facts:**")
            for fact in self.workspace_facts[-6:]:  # Keep recent high-signal facts
                lines.append(f"  * {fact}")

        if self.plan_steps:
            lines.append("- **Execution Plan & Checklist:**")
            for step in self.plan_steps:
                mark = "[x]" if step.status == PlanStepStatus.DONE else "[ ]"
                status_suffix = f" ({step.status.value})" if step.status != PlanStepStatus.DONE else ""
                lines.append(f"  * {mark} {step.description}{status_suffix}")

        if self.mutations:
            lines.append("- **Files Modified So Far:**")
            for m in self.mutations:
                lines.append(f"  * `{m.path}` ({m.change_type}): {m.summary}")

        if self.verifications:
            lines.append("- **Verification History:**")
            for v in self.verifications[-3:]:  # Keep most recent runs
                outcome = "PASS" if v.passed else "FAIL"
                lines.append(f"  * {v.tool} [{outcome}]: {v.summary}")

        if self.decisions:
            lines.append("- **Key Decisions:**")
            for d in self.decisions[-4:]:
                lines.append(f"  * {d}")

        lines.append("</WORKING_MEMORY>")
        return "\n".join(lines)

    def to_failover_context(
        self,
        from_provider: Optional[str] = None,
        to_provider: Optional[str] = None,
    ) -> str:
        """Generate specialized context message when switching providers mid-run."""
        from_name = from_provider or "previous provider"
        to_name = to_provider or "active provider"
        header = (
            f"[SYSTEM NOTICE: MODEL CASCADE FAILOVER]\n"
            f"Execution has seamlessly failed over from {from_name} to {to_name}.\n"
            f"Do not re-inspect files already analyzed. Resume from the current working memory state below:\n"
        )
        return header + self.to_markdown_context()
