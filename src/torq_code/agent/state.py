"""Run State and Event Ledger for TORQ CODE.

Maintains a provider-neutral audit record of all agent interactions,
decisions, tool calls, observations, file mutations, and provider switches.
Enables session resumption, post-run analysis, and handoffs.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from torq_code.agent.memory import ExecutionMode, WorkingMemory
from torq_code.gateway import (
    ConversationMessage,
    InferenceResponse,
    MessageRole,
    ToolCallRequest,
    ToolResult,
)

logger = logging.getLogger(__name__)


class RunPhase(str, Enum):
    """Current phase of the agent run."""

    INITIALIZING = "initializing"
    INSPECTING = "inspecting"
    PLANNING = "planning"
    ACTING = "acting"
    OBSERVING = "observing"
    EVALUATING = "evaluating"
    AWAITING_APPROVAL = "awaiting_approval"
    PAUSED = "paused"
    RESUMING = "resuming"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class EventType(str, Enum):
    """Types of events recorded in the event ledger."""

    RUN_STARTED = "run_started"
    PHASE_CHANGED = "phase_changed"
    MODEL_REQUEST = "model_request"
    MODEL_RESPONSE = "model_response"
    PROVIDER_SWITCH = "provider_switch"
    TOOL_CALLED = "tool_called"
    TOOL_RESULT = "tool_result"
    APPROVAL_REQUESTED = "approval_requested"
    APPROVAL_RESOLVED = "approval_resolved"
    FILE_CHANGED = "file_changed"
    REPAIR_ATTEMPTED = "repair_attempted"
    RUN_PAUSED = "run_paused"
    RUN_RESUMED = "run_resumed"
    RUN_COMPLETED = "run_completed"
    RUN_FAILED = "run_failed"
    RUN_CANCELLED = "run_cancelled"


class LedgerEvent(BaseModel):
    """An immutable event entry in the run ledger."""

    event_id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    event_type: EventType
    iteration: int
    data: dict[str, Any] = Field(default_factory=dict)


class FileChangeRecord(BaseModel):
    """Record of a file created or modified during the run."""

    path: str
    change_type: str  # "create", "overwrite", "patch"
    diff: Optional[str] = None
    backup_path: Optional[str] = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class RunState(BaseModel):
    """Provider-neutral state of an agent execution run."""

    run_id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])
    task: str
    workspace_root: str
    mode: ExecutionMode = ExecutionMode.AGENT
    phase: RunPhase = RunPhase.INITIALIZING
    iteration: int = 0
    max_iterations: int = 10
    repair_attempts: int = 0
    max_repair_attempts: int = 3
    active_provider: Optional[str] = None
    active_model: Optional[str] = None
    requested_provider: Optional[str] = None
    requested_model: Optional[str] = None
    fallback_used: bool = False
    fallback_reason: Optional[str] = None
    task_id: Optional[str] = None
    working_memory: Optional[WorkingMemory] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    # Conversation history (provider-neutral)
    messages: list[ConversationMessage] = Field(default_factory=list)

    # Detailed audit trail
    events: list[LedgerEvent] = Field(default_factory=list)

    # Tracked side effects
    changed_files: list[FileChangeRecord] = Field(default_factory=list)

    # Final outcome
    final_report: Optional[str] = None
    error: Optional[str] = None

    def model_post_init(self, __context: Any) -> None:
        super().model_post_init(__context)
        if self.working_memory is None:
            self.working_memory = WorkingMemory(
                task_goal=self.task,
                active_mode=self.mode,
            )

    def record_event(self, event_type: EventType, data: Optional[dict[str, Any]] = None) -> LedgerEvent:
        """Append an event to the ledger and update timestamp."""
        event = LedgerEvent(
            event_type=event_type,
            iteration=self.iteration,
            data=data or {},
        )
        self.events.append(event)
        self.updated_at = datetime.now(timezone.utc)
        return event

    def set_phase(self, phase: RunPhase) -> None:
        """Update phase and record event."""
        if self.phase != phase:
            prev = self.phase
            self.phase = phase
            self.record_event(EventType.PHASE_CHANGED, {"from": prev.value, "to": phase.value})

    def add_message(self, message: ConversationMessage) -> None:
        """Add a canonical message to the conversation ledger."""
        self.messages.append(message)
        self.updated_at = datetime.now(timezone.utc)

    def record_file_change(self, path: str, change_type: str, diff: Optional[str] = None) -> None:
        """Track a modified or created file."""
        record = FileChangeRecord(path=path, change_type=change_type, diff=diff)
        self.changed_files.append(record)
        self.record_event(EventType.FILE_CHANGED, {"path": path, "change_type": change_type})
        if self.working_memory:
            labels = {
                "create_file": "File created",
                "create_directory": "Directory created",
                "edit_file": "File modified",
                "write_file": "File updated",
                "apply_patch": "Patch applied",
                "rename_file": "File renamed",
                "modify": "File modified",
                "delete": "File deleted",
                "delete_file": "File deleted",
                "delete_directory": "Directory deleted",
                "delete_directory_recursive": "Directory deleted (recursive)",
                "new": "File created",
            }
            summary = labels.get(change_type, f"File {change_type}")
            if diff:
                line_count = len(diff.splitlines())
                summary += f" ({line_count} diff lines)"
            self.working_memory.record_mutation(path, change_type, summary)

    def save_to_disk(self, storage_dir: Optional[str] = None) -> Path:
        """Persist state to a JSON file atomically for audits and session recovery."""
        from torq_code.workspace import validate_safe_identifier

        safe_run_id = validate_safe_identifier(self.run_id, "run_id")
        if storage_dir is None:
            storage_dir = str(Path(self.workspace_root).resolve() / ".torq" / "runs")
        base_dir = Path(storage_dir).resolve()
        target_dir = (base_dir / safe_run_id).resolve()
        target_dir.relative_to(base_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        file_path = target_dir / "state.json"
        temp_path = target_dir / "state.tmp"

        # Safe atomic serialization with secret redaction
        from torq_code.ui.session_store import scrub_secrets

        data = scrub_secrets(self.model_dump(mode="json"))
        temp_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        temp_path.replace(file_path)
        return file_path

    @classmethod
    def load_from_disk(cls, state_file: Path) -> "RunState":
        """Load state from a persisted JSON file."""
        content = state_file.read_text(encoding="utf-8")
        data = json.loads(content)
        return cls.model_validate(data)
