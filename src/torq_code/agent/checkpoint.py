"""Durable Run Checkpoint Manager for Pause and Resumable Execution.

Persists complete execution context, working memory, task checklists,
conversation messages, and snapshot manifests atomically to disk.
Enables natural-language resumption ('continue', 'resume') without losing progress.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from pydantic import BaseModel, Field

from torq_code.agent.checklist import ExecutionPlanTracker
from torq_code.agent.memory import ExecutionMode, WorkingMemory
from torq_code.agent.state import RunPhase, RunState
from torq_code.workspace import validate_safe_identifier

logger = logging.getLogger(__name__)

# Natural language phrases that signify resume intent
RESUME_PATTERNS = [
    r"^\s*continue\s*$",
    r"^\s*resume\s*$",
    r"^\s*carry\s+on\s*$",
    r"^\s*continue\s+from\s+where\s+you\s+stopped\s*$",
    r"^\s*proceed\s+with\s+(?:the\s+)?remaining\s+(?:steps|tasks)\s*$",
    r"^\s*continue\s+(?:the\s+)?(?:implementation|task|run|work)\s*$",
    r"^\s*resume\s+(?:the\s+)?(?:execution|task|run|work)\s*$",
    r"^\s*go\s+on\s*$",
    r"^\s*keep\s+going\s*$",
    r"^\s*resume\s+task\s*$",
    r"^\s*continue\s+please\s*$",
    r"^\s*proceed\s*$",
]


def is_resume_intent(text: str) -> bool:
    """Detect whether user input is an explicit instruction to resume a paused task."""
    cleaned = text.strip().lower()
    for pat in RESUME_PATTERNS:
        if re.search(pat, cleaned):
            return True
    return False


class RunCheckpoint(BaseModel):
    """Atomically persistent execution snapshot."""

    checkpoint_id: str
    run_id: str
    task_id: Optional[str] = None
    session_id: str
    workspace_root: str
    original_task: str
    mode: ExecutionMode = ExecutionMode.AGENT
    phase: RunPhase = RunPhase.PAUSED
    iteration: int = 0
    max_iterations: int = 15
    repair_attempts: int = 0
    requested_provider: Optional[str] = None
    requested_model: Optional[str] = None
    active_provider: Optional[str] = None
    active_model: Optional[str] = None
    fallback_used: bool = False
    fallback_reason: Optional[str] = None
    working_memory: Optional[dict[str, Any]] = None
    checklist: list[dict[str, Any]] = Field(default_factory=list)
    changed_files: list[dict[str, Any]] = Field(default_factory=list)
    messages: list[dict[str, Any]] = Field(default_factory=list)
    events: list[dict[str, Any]] = Field(default_factory=list)
    snapshot_id: str
    checkpoint_timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class RunCheckpointManager:
    """Manager for storing and retrieving checkpoints in .torq/checkpoints/."""

    @staticmethod
    def get_checkpoint_dir(workspace_root: str) -> Path:
        """Get canonical directory path for checkpoints."""
        ws = Path(workspace_root).resolve()
        cp_dir = ws / ".torq" / "checkpoints"
        cp_dir.mkdir(parents=True, exist_ok=True)
        return cp_dir

    @classmethod
    def save_checkpoint(
        cls,
        workspace_root: str,
        state: RunState,
        session_id: str,
        checklist_tracker: Optional[ExecutionPlanTracker] = None,
        snapshot_id: Optional[str] = None,
    ) -> RunCheckpoint:
        """Persist a complete execution checkpoint atomically to disk."""
        cp_dir = cls.get_checkpoint_dir(workspace_root)
        run_id = validate_safe_identifier(state.run_id, "run_id")
        clean_session_id = validate_safe_identifier(session_id, "session_id")
        target_file = cp_dir / f"{run_id}.json"
        temp_file = cp_dir / f"{run_id}.tmp"

        tasks_dump = [t.model_dump(mode="json") for t in checklist_tracker.tasks] if checklist_tracker else []
        wm_dump = state.working_memory.model_dump(mode="json") if state.working_memory else None
        cf_dump = [f.model_dump(mode="json") for f in state.changed_files]
        msgs_dump = [m.model_dump(mode="json") for m in state.messages]
        events_dump = [ev.model_dump(mode="json") for ev in state.events[-100:]]

        checkpoint = RunCheckpoint(
            checkpoint_id=f"chk_{run_id}_{state.iteration}",
            run_id=run_id,
            task_id=getattr(state, "task_id", None),
            session_id=clean_session_id,
            workspace_root=str(Path(workspace_root).resolve()),
            original_task=state.task,
            mode=state.mode,
            phase=RunPhase.PAUSED,
            iteration=state.iteration,
            max_iterations=state.max_iterations,
            repair_attempts=int(getattr(state, "repair_attempts", 0)),
            requested_provider=getattr(state, "requested_provider", None),
            requested_model=getattr(state, "requested_model", None),
            active_provider=state.active_provider,
            active_model=state.active_model,
            fallback_used=bool(getattr(state, "fallback_used", False)),
            fallback_reason=getattr(state, "fallback_reason", None),
            working_memory=wm_dump,
            checklist=tasks_dump,
            changed_files=cf_dump,
            messages=msgs_dump,
            events=events_dump,
            snapshot_id=validate_safe_identifier(snapshot_id or run_id, "snapshot_id"),
        )

        # Atomic write with secret redaction
        from torq_code.ui.session_store import scrub_secrets

        safe_payload = scrub_secrets(checkpoint.model_dump(mode="json"))
        temp_file.write_text(json.dumps(safe_payload, indent=2), encoding="utf-8")
        temp_file.replace(target_file)

        # Maintain session link to latest paused checkpoint atomically
        latest_file = cp_dir / f"latest_{clean_session_id}.json"
        latest_tmp = cp_dir / f"latest_{clean_session_id}.tmp"
        latest_tmp.write_text(
            json.dumps({"run_id": run_id, "updated_at": datetime.now(timezone.utc).isoformat()}),
            encoding="utf-8",
        )
        latest_tmp.replace(latest_file)

        logger.info("Saved durable checkpoint for run %s at %s", run_id, target_file)
        return checkpoint

    @classmethod
    def get_checkpoint(cls, workspace_root: str, run_id: str) -> Optional[RunCheckpoint]:
        """Retrieve a specific checkpoint by run_id."""
        clean_run_id = validate_safe_identifier(run_id, "run_id")
        cp_dir = cls.get_checkpoint_dir(workspace_root)
        cp_file = cp_dir / f"{clean_run_id}.json"
        if not cp_file.exists():
            return None
        try:
            data = json.loads(cp_file.read_text(encoding="utf-8"))
            return RunCheckpoint.model_validate(data)
        except Exception:
            return None

    @classmethod
    def get_latest_paused_checkpoint(cls, workspace_root: str, session_id: str = "session-1") -> Optional[RunCheckpoint]:
        """Locate the most recent paused checkpoint for the given session."""
        clean_session_id = validate_safe_identifier(session_id, "session_id")
        cp_dir = cls.get_checkpoint_dir(workspace_root)
        latest_file = cp_dir / f"latest_{clean_session_id}.json"

        target_run_id = None
        if latest_file.exists():
            try:
                data = json.loads(latest_file.read_text(encoding="utf-8"))
                raw_rid = data.get("run_id")
                if raw_rid:
                    target_run_id = validate_safe_identifier(str(raw_rid), "run_id")
            except Exception:
                pass

        if target_run_id:
            cp_file = cp_dir / f"{target_run_id}.json"
            if cp_file.exists():
                try:
                    cp_data = json.loads(cp_file.read_text(encoding="utf-8"))
                    cp = RunCheckpoint.model_validate(cp_data)
                    if cp.phase == RunPhase.PAUSED:
                        return cp
                except Exception as e:
                    logger.warning("Error loading checkpoint %s: %s", cp_file, e)

        # Fallback: scan all checkpoint files
        for f in sorted(cp_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            if f.name.startswith("latest_"):
                continue
            try:
                cp_data = json.loads(f.read_text(encoding="utf-8"))
                cp = RunCheckpoint.model_validate(cp_data)
                if cp.session_id == session_id and cp.phase == RunPhase.PAUSED:
                    return cp
            except Exception:
                continue

        return None

    @classmethod
    def load_checkpoint(cls, workspace_root: str, session_id: str = "session-1") -> Optional[RunCheckpoint]:
        """Convenience alias for get_latest_paused_checkpoint."""
        return cls.get_latest_paused_checkpoint(workspace_root, session_id)

    @classmethod
    def delete_checkpoint(cls, workspace_root: str, run_id: str, session_id: str = "session-1") -> None:
        """Remove checkpoint after final completion or discard."""
        clean_run_id = validate_safe_identifier(run_id, "run_id")
        clean_session_id = validate_safe_identifier(session_id, "session_id")
        cp_dir = cls.get_checkpoint_dir(workspace_root)
        cp_file = cp_dir / f"{clean_run_id}.json"
        if cp_file.exists():
            try:
                cp_file.unlink()
            except Exception:
                pass
        latest_file = cp_dir / f"latest_{clean_session_id}.json"
        if latest_file.exists():
            try:
                data = json.loads(latest_file.read_text(encoding="utf-8"))
                if data.get("run_id") == clean_run_id:
                    latest_file.unlink()
            except Exception:
                pass
