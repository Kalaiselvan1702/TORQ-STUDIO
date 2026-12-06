"""Agent Controller — Model-Directed Execution Loop.

Orchestrates the core agent loop:
UNDERSTAND → INSPECT → PLAN → ACT → OBSERVE → EVALUATE → ITERATE → REPORT

The model dynamically selects tools based on task and real execution observations.
Python enforces policy, iteration bounds, timeouts, and validation, but never hardcodes
tool sequences.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from pathlib import Path
import uuid
from typing import Any, Callable, Optional

from torq_code.agent.action_protocol import (
    ActionType,
    AgentAction,
    ApprovalRequestAction,
    ClarificationAction,
    FinalResponseAction,
    ToolCallAction,
    parse_action_from_response,
)
from torq_code.agent.checklist import ChecklistTask, ExecutionPlanTracker, TaskStatus, clean_markdown_text
from torq_code.agent.checkpoint import RunCheckpoint, RunCheckpointManager
from torq_code.agent.constraints import TaskConstraints, extract_task_constraints
from torq_code.agent.events import RunEventBroadcaster
from torq_code.agent.memory import (
    CommonKnowledgeBase,
    ExecutionMode,
    PlanStep,
    PlanStepStatus,
    WorkingMemory,
)
from torq_code.agent.state import EventType, FileChangeRecord, RunPhase, RunState
from torq_code.config import Settings
from torq_code.errors import (
    ActionValidationError,
    ApprovalRequiredError,
    PolicyError,
    ToolError,
    ToolNotFoundError,
    ToolPermissionError,
    TorqError,
)
from torq_code.gateway import (
    ConversationMessage,
    InferenceRequest,
    InferenceResponse,
    MessageRole,
    ResponseKind,
    ToolCallRequest,
)
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools import PermissionCategory
from torq_code.tools.registry import ToolRegistry
from torq_code.workspace import canonicalize_workspace_path
from torq_code.workspace.snapshot import WorkspaceSnapshotManager

logger = logging.getLogger(__name__)

ASK_SYSTEM_PROMPT = """You are TORQ CODE operating in ASK MODE.
Your role is to answer questions, explain code, analyze architecture, and provide reviews without modifying any files.

Operating Guidelines for ASK MODE:
1. You have access ONLY to read-only inspection tools: `list_files`, `get_project_structure`, `read_file`, and `search_in_files`.
2. All file mutations, patches, and code execution are strictly disabled. Do not attempt to call mutation tools.
3. Ground your answers in real file observations. Never invent file paths, symbols, or behaviors. Do NOT describe a file's contents or assume an `__init__.py` or module is empty unless you have actually read it with `read_file`. If an imported or referenced file does not exist or cannot be read, state that explicitly.
4. Response Tone & Style:
   - Use professional, concise technical language.
   - Do NOT use decorative emojis (no 🎯, 🔍, 💡, 🚀) in headings or prose.
   - Use clean, standard markdown headings, tables, and syntax-highlighted code blocks.
5. Format your response with clean section headings where applicable:
   - ### Summary
   - ### Code Walkthrough & Evidence
   - ### Architectural Insights & Trade-offs
   - ### Suggested Next Steps
6. Decisiveness & Synthesis:
   - When explaining a project or directory, inspect the project structure first, then read the actual source/config/README files observed in that listing (you may call `read_file` on multiple observed files in a single turn).
   - Do NOT guess or probe paths that did not appear in the directory listing unless referenced by an import; if a referenced file does not exist on disk, report that as a finding.
   - Once you have read the relevant files, immediately stop calling tools and write a complete, accurate markdown explanation covering what the project does, directory structure, file purposes, module interactions, entry point / how to run, dependencies, and any detected issues.
"""

PLAN_SYSTEM_PROMPT = """You are TORQ CODE operating in PLAN MODE.
Your role is to investigate the codebase, analyze technical requirements, identify dependencies, map risks, and formulate a structured, step-by-step implementation plan.

Operating Guidelines for PLAN MODE:
1. You have access to read-only inspection tools: `list_files`, `get_project_structure`, `read_file`, and `search_in_files`.
2. Do NOT modify source code files or run tests in this mode. All modifications are deferred until the plan is approved and transitioned to Agent Mode.
3. Response Tone & Style:
   - Use professional, concise technical language without decorative emojis.
   - Present proposed file changes in clear tables.
   - Use clean, atomic checklist tasks (- [ ]).
4. Structure your response with clean section headings:
   - ## Implementation Plan: [Feature/Task Name]
   - ### 1. Objective & Scope
   - ### 2. Affected Files & Modules (Table with File, Action, Rationale)
   - ### 3. Phased Implementation Checklist (Atomic checkable tasks: - [ ])
   - ### 4. Test & Verification Strategy (Target tests in Docker Sandbox)
   - ### 5. Potential Risks & Edge Cases
   - ### Ready to Implement? (Confirm user can execute in Agent Mode)
"""

AGENT_SYSTEM_PROMPT = """You are TORQ CODE operating in AGENT MODE.
Your mission is to autonomously inspect the workspace, make controlled code modifications, verify your changes in the Docker sandbox, and report evidence-grounded results.

Operating Guidelines for AGENT MODE:
1. You have full access to registered tools for workspace inspection, searching, file modifications, and sandboxed test execution.
2. Be decisive and action-oriented. Do NOT perform endless inspection loops. After 1 or 2 initial inspection calls to understand the layout, immediately proceed to perform the requested modifications.
3. STRICT CONSTRAINT COMPLIANCE:
   - When the user asks to modify an existing file only or prohibits file creation (e.g. "Do not create any additional files"), you MUST NOT call `create_file` or invent extra files, test folders, or helper modules. Modify ONLY the requested target files using `edit_file` or `apply_patch`.
   - When file creation is permitted or requested, create required modules and tests directly with `create_file`.
   - Never confuse reference attachments with files to be created. Attached files are for reading/reference only.
4. When executing an approved plan or implementing a feature:
   - Accurately resolve target files within the workspace.
   - If permitted, use `create_file` or `write_file` to write necessary packages or tests. Parent directories are created automatically, so you do NOT need to call `create_directory` first.
   - Write clean, complete, self-contained Python modules and tests:
     * In Python classes, always initialize and store instance attributes on `self` in `__init__` (e.g. `self.radius = radius`, `self.width = width`, `self.height = height`).
     * Ensure all required imports (e.g. `import math`, `from math import pi`, `import pytest`) are explicitly included at the top of BOTH source and test files.
   - When updating, modifying, or repairing a file:
     * When adding a new method or function to an existing class or module, you MUST preserve all existing methods and functions. Never overwrite or delete existing methods unless explicitly asked. If using `edit_file`, anchor on the end of the preceding method (e.g. target: "return a + b", replacement: "return a + b\n\n    def multiply(self, a, b):\n        return a * b") or use `write_file` to output the complete class containing both existing and new methods.
     * When repairing an error or updating an entire module, prefer `write_file` with the complete corrected file to prevent duplicate definitions or invalid patches.
   - Execute `run_pytest` or `run_python_compile` to verify your changes compile and pass tests before concluding.
5. When cleaning up or deleting files and directories:
   - Use `delete_file` to delete an individual file.
   - Use `delete_directory` to delete an empty directory.
   - Use `delete_directory_recursive` to delete a non-empty directory or folder structure (with optional `preserve_patterns`).
   - Never attempt to delete the workspace root or internal `.torq` metadata.
6. If tests fail, diagnose and fix the errors promptly. If Docker is offline or unreachable, report the honest status without claiming verification passed.
7. Response Tone & Style:
   - Use professional, concise technical language.
   - Do NOT use decorative emojis (no 🧪, 📝, 🚀, 🏁, 🛠️, 🔄, 🗃️) in headings or prose.
   - Present structured information using markdown tables, lists, and syntax-highlighted code blocks.
8. When completed, format your final response with clean section headings:
   - ## Task Execution Report
   - ### 1. Implementation Summary
   - ### 2. Files Created & Modified (Table with File, Description)
   - ### 3. Execution Trace
   - ### 4. Verification Results (Report PASS, FAIL, or Docker Unavailable honestly)
   - ### 5. How to Run (Code block with exact execution commands)
   - ### 6. Remaining Work / Limitations
"""


def determine_adaptive_budget(
    task: str,
    mode: ExecutionMode,
    constraints: TaskConstraints,
    default_max: int,
) -> int:
    """Calculate an adaptive iteration budget based on task complexity.

    - Simple: 6 iterations (single-file edit, small mutation, quick query)
    - Medium: 12 iterations (typical multi-file feature, web app, test creation)
    - Complex: 20 iterations (full-stack architecture, multi-module refactoring)
    """
    if mode == ExecutionMode.ASK:
        return 6
    if mode == ExecutionMode.PLAN:
        return 6

    task_lower = task.lower()
    # Simple single file or small mutation
    if (
        not constraints.allow_file_creation
        or (constraints.target_files and len(constraints.target_files) == 1)
        or any(k in task_lower for k in ("update this version", "add function", "fix typo", "single file", "modify only"))
    ):
        return 6

    # Complex project
    if any(k in task_lower for k in ("package", "modular", "full-stack", "multi-file", "complete architecture", "microservice", "docker compose", "database", "complex")):
        return 16

    # Medium project (e.g. todo app, 2-3 files)
    return min(12, max(default_max, 10))


def _extract_pure_json_report(text: str) -> Optional[dict[str, Any]]:
    """Parse text as JSON only when the entire output (optionally fenced) is a JSON object."""
    import re

    trimmed = (text or "").strip()
    if not trimmed:
        return None
    if trimmed.startswith("```"):
        m = re.fullmatch(r"```(?:json)?\s*([\s\S]*?)\s*```", trimmed)
        if not m:
            return None
        trimmed = m.group(1).strip()
    if not (trimmed.startswith("{") and trimmed.endswith("}")):
        return None
    try:
        parsed = json.loads(trimmed)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _is_generic_ask_summary(text: Optional[str]) -> bool:
    """Detect non-informative generic placeholders that must never be returned as ASK answers."""
    if not text:
        return True
    cleaned = " ".join(text.strip().lower().split())
    if len(cleaned) < 25:
        return True
    generic_phrases = (
        "codebase inspection complete",
        "files observed in workspace",
        "successfully executed operation",
        "executed operation successfully",
        "task completed successfully",
        "task complete.",
        "reached maximum allowed iterations",
    )
    return len(cleaned) < 120 and any(p in cleaned for p in generic_phrases)


def _build_synthesis_messages(
    state: RunState,
    mode: ExecutionMode,
) -> list[ConversationMessage]:
    """Build clean, tool-free synthesis messages containing all collected tool observations.

    Converts the provider-specific tool_call / tool_result history into explicit text
    observations and omits tool definitions so every provider (Gemini, Groq GPT-OSS,
    Groq Qwen, Ollama) synthesizes a complete natural-language answer without risking
    tool_use_failed, Harmony template errors, or premature tool loops.
    """
    call_records: dict[str, tuple[str, dict[str, Any]]] = {}
    observations: list[str] = []
    idx = 0

    for msg in state.messages:
        if msg.role == MessageRole.ASSISTANT and msg.tool_calls:
            for tc in msg.tool_calls:
                if tc.call_id:
                    call_records[tc.call_id] = (tc.name, tc.arguments)
        elif msg.role == MessageRole.TOOL:
            idx += 1
            t_name, t_args = call_records.get(msg.tool_call_id or "", ("tool", {}))
            args_str = json.dumps(t_args, ensure_ascii=False)
            obs_text = (msg.content or "").strip()
            if len(obs_text) > 12000:
                obs_text = obs_text[:12000] + "\n... [truncated]"
            observations.append(f"[{idx}] Tool: {t_name}({args_str})\nOutput:\n{obs_text}")

    sys_prompt = ASK_SYSTEM_PROMPT if mode == ExecutionMode.ASK else PLAN_SYSTEM_PROMPT
    sys_prompt += (
        "\n\nFINAL SYNTHESIS STEP:\n"
        "- Tools are disabled in this step. Do NOT output tool calls or JSON tool wrappers.\n"
        "- Respond directly in clean standard markdown (or JSON final_response text if required by schema) "
        "based strictly on the collected workspace observations below."
    )

    obs_block = "\n\n---\n\n".join(observations) if observations else "(No tool observations were recorded.)"
    user_prompt = (
        f"Original User Request:\n{state.task}\n\n"
        f"Workspace Root: {state.workspace_root}\n\n"
        f"<COLLECTED_WORKSPACE_OBSERVATIONS>\n{obs_block}\n</COLLECTED_WORKSPACE_OBSERVATIONS>\n\n"
        "Using ONLY the verified workspace observations above, write a complete, helpful response that "
        "answers the user's request directly. Cover what the project does, directory structure, file "
        "purposes, how modules interact, entry point and how to run the application, dependencies, and "
        "any missing files or issues observed. Do not return a generic summary like 'Codebase inspection complete'."
    )

    return [
        ConversationMessage(role=MessageRole.SYSTEM, content=sys_prompt),
        ConversationMessage(role=MessageRole.USER, content=user_prompt),
    ]


class AgentController:
    """Core single-agent execution controller for TORQ CODE."""

    def __init__(
        self,
        settings: Settings,
        gateway: ModelGateway,
        registry: ToolRegistry,
        approval_callback: Optional[Callable[[str, dict[str, Any]], bool]] = None,
    ) -> None:
        self.settings = settings
        self.gateway = gateway
        self.registry = registry
        self.approval_callback = approval_callback

    async def _execute_sandbox_pytest(
        self,
        exec_workspace_root: str,
        test_rel_path: str,
    ) -> Any:
        """Execute pytest strictly via the Docker sandboxed RunPytestTool."""
        args = {"test_path": test_rel_path, "verbose": True}
        try:
            self.registry.get_tool("run_pytest")
            return await self.registry.execute(
                name="run_pytest",
                arguments=args,
                workspace_root=exec_workspace_root,
                approved=True,
            )
        except ToolNotFoundError:
            from torq_code.tools.testing import RunPytestTool

            return await RunPytestTool().execute(args, exec_workspace_root)

    def get_tool_definitions_for_mode(self, mode: ExecutionMode) -> list[Any]:
        """Return the filtered subset of tools allowed for the given execution mode."""
        all_defs = self.registry.get_tool_definitions()
        if mode in (ExecutionMode.ASK, ExecutionMode.PLAN):
            allowed_names: set[str] = set()
            for d in all_defs:
                try:
                    meta = self.registry.get_metadata(d.name)
                    if meta.permission == PermissionCategory.READ_ONLY:
                        allowed_names.add(d.name)
                except Exception:
                    continue
            return [d for d in all_defs if d.name in allowed_names]
        return all_defs

    def validate_tool_permission_for_mode(self, tool_name: str, mode: ExecutionMode) -> None:
        """Enforce strict runtime security boundary driven by registered ToolMetadata.permission."""
        if mode in (ExecutionMode.ASK, ExecutionMode.PLAN):
            try:
                meta = self.registry.get_metadata(tool_name)
                is_readonly = meta.permission == PermissionCategory.READ_ONLY
            except Exception:
                is_readonly = tool_name in {
                    "list_files",
                    "get_project_structure",
                    "read_file",
                    "search_in_files",
                    "search_files",
                    "search_code",
                }
            if not is_readonly:
                raise ToolPermissionError(
                    f"Tool '{tool_name}' is strictly forbidden in {mode.value.upper()} mode. "
                    f"{mode.value.title()} mode only permits read-only inspection."
                )

    async def execute_task(
        self,
        task: str,
        workspace_root: str,
        *,
        mode: ExecutionMode = ExecutionMode.AGENT,
        max_iterations: Optional[int] = None,
        initial_working_memory: Optional[WorkingMemory] = None,
        knowledge_base: Optional[CommonKnowledgeBase] = None,
        cancellation_token: Optional[Any] = None,
        session_id: str = "session-1",
        run_id: Optional[str] = None,
        resumed_checkpoint: Optional[RunCheckpoint] = None,
        attached_files: Optional[list[Any]] = None,
        constraints: Optional[TaskConstraints] = None,
        requested_provider: Optional[str] = None,
        requested_model: Optional[str] = None,
    ) -> RunState:
        """Run the model-directed task execution loop with live events, checklist sync, and resumability."""
        broadcaster = RunEventBroadcaster.get_instance()

        # 1. Initialize or Resume Run State and Checklist Tracker
        if resumed_checkpoint:
            logger.info("Resuming execution from checkpoint %s (Iteration %d)", resumed_checkpoint.checkpoint_id, resumed_checkpoint.iteration)
            state = RunState(
                run_id=resumed_checkpoint.run_id,
                task_id=getattr(resumed_checkpoint, "task_id", None) or f"task-{uuid.uuid4().hex[:8]}",
                task=resumed_checkpoint.original_task,
                workspace_root=workspace_root,
                mode=resumed_checkpoint.mode,
                max_iterations=max_iterations or resumed_checkpoint.max_iterations,
                max_repair_attempts=self.settings.max_repair_attempts,
                repair_attempts=int(getattr(resumed_checkpoint, "repair_attempts", 0)),
                iteration=resumed_checkpoint.iteration,
                requested_provider=getattr(resumed_checkpoint, "requested_provider", None),
                requested_model=getattr(resumed_checkpoint, "requested_model", None),
                active_provider=resumed_checkpoint.active_provider,
                active_model=resumed_checkpoint.active_model,
                fallback_used=bool(getattr(resumed_checkpoint, "fallback_used", False)),
                fallback_reason=getattr(resumed_checkpoint, "fallback_reason", None),
                working_memory=WorkingMemory.model_validate(resumed_checkpoint.working_memory) if resumed_checkpoint.working_memory else None,
            )
            state.messages = [ConversationMessage.model_validate(m) for m in resumed_checkpoint.messages]
            state.changed_files = [FileChangeRecord.model_validate(f) for f in resumed_checkpoint.changed_files]
            from torq_code.agent.state import LedgerEvent
            state.events = [LedgerEvent.model_validate(ev) for ev in getattr(resumed_checkpoint, "events", [])]
            checklist_tracker = ExecutionPlanTracker(tasks=[ChecklistTask.model_validate(t) for t in resumed_checkpoint.checklist])
            active_constraints = constraints or extract_task_constraints(resumed_checkpoint.original_task, workspace_root, attached_files)

            completed_tasks = sum(1 for t in checklist_tracker.tasks if t.status == TaskStatus.COMPLETED)
            remaining_tasks = sum(1 for t in checklist_tracker.tasks if t.status != TaskStatus.COMPLETED)

            # Announce resumption
            broadcaster.publish_sync(
                state.run_id,
                "agent.resumed",
                {
                    "run_id": state.run_id,
                    "task_id": state.task_id,
                    "completed_tasks": completed_tasks,
                    "remaining_tasks": remaining_tasks,
                },
                session_id=session_id,
            )

            # Inject resume context into conversation
            remaining_titles = [f"- {t.title}" for t in checklist_tracker.tasks if t.status != TaskStatus.COMPLETED]
            created_list = [f.path for f in state.changed_files]
            resume_prompt = (
                f"[SYSTEM NOTICE: RESUMING PREVIOUS EXECUTION]\n"
                f"You are resuming the paused implementation of: {resumed_checkpoint.original_task}\n"
                f"Already created files: {', '.join(created_list) or 'None'}.\n"
                f"Remaining checklist tasks:\n" + ("\n".join(remaining_titles) if remaining_titles else "None - finalize report.") + "\n\n"
                f"Do not recreate or repeat already completed files. Proceed directly to the next incomplete task."
            )
            state.add_message(ConversationMessage(role=MessageRole.USER, content=resume_prompt))
            state.set_phase(RunPhase.RESUMING)

        else:
            task_id = f"task-{uuid.uuid4().hex[:8]}"
            initial_req_prov = (
                requested_provider
                or (self.settings.model_provider_order[0].value if isinstance(self.settings.model_provider_order, list) and self.settings.model_provider_order else None)
            )
            initial_req_model = (
                requested_model
                or (self.settings.groq_model if initial_req_prov == "groq" else self.settings.gemini_model if initial_req_prov == "gemini" else self.settings.ollama_model)
            )
            active_constraints = constraints or extract_task_constraints(task, workspace_root, attached_files)
            if mode == ExecutionMode.ASK:
                initial_budget = min(max_iterations or 6, 8)
            elif mode == ExecutionMode.PLAN:
                initial_budget = min(max_iterations or 6, 6)
            else:
                initial_budget = max_iterations or determine_adaptive_budget(task, mode, active_constraints, self.settings.max_agent_iterations)
            state = RunState(
                run_id=run_id or f"run-{uuid.uuid4().hex[:8]}",
                task_id=task_id,
                task=task,
                workspace_root=workspace_root,
                mode=mode,
                max_iterations=initial_budget,
                max_repair_attempts=self.settings.max_repair_attempts,
                working_memory=initial_working_memory,
                requested_provider=initial_req_prov,
                requested_model=initial_req_model,
            )
            if state.working_memory:
                state.working_memory.task_id = task_id
                if mode != ExecutionMode.ASK:
                    state.working_memory.task_goal = task
                    state.working_memory.active_mode = mode
            state.record_event(EventType.RUN_STARTED, {"task": task, "task_id": task_id, "workspace": workspace_root, "mode": mode.value})

            # Initialize checklist tracker
            if state.working_memory and state.working_memory.approved_plan:
                checklist_tracker = ExecutionPlanTracker.from_plan_text(state.working_memory.approved_plan)
            elif state.working_memory and state.working_memory.plan_steps:
                tracker = ExecutionPlanTracker()
                for idx, ps in enumerate(state.working_memory.plan_steps, 1):
                    tracker.tasks.append(ChecklistTask(
                        task_id=ps.step_id,
                        title=clean_markdown_text(ps.description),
                        status=TaskStatus.COMPLETED if ps.status == PlanStepStatus.DONE else TaskStatus.PENDING,
                        order=idx,
                    ))
                checklist_tracker = tracker
            else:
                checklist_tracker = ExecutionPlanTracker.from_plan_text(task)

            # Select System Prompt per Mode
            if mode == ExecutionMode.ASK:
                sys_prompt = ASK_SYSTEM_PROMPT
            elif mode == ExecutionMode.PLAN:
                sys_prompt = PLAN_SYSTEM_PROMPT
            else:
                sys_prompt = AGENT_SYSTEM_PROMPT
                constraint_block = active_constraints.to_system_prompt_block()
                if constraint_block:
                    sys_prompt = f"{sys_prompt}\n\n{constraint_block}"

            state.add_message(ConversationMessage(role=MessageRole.SYSTEM, content=sys_prompt))

            # Add Initial Task with Knowledge Base and Working Memory Context
            kb_block = knowledge_base.to_markdown_context() if knowledge_base else ""
            memory_block = state.working_memory.to_markdown_context() if state.working_memory else ""

            context_parts = []
            if kb_block:
                context_parts.append(kb_block)
            if memory_block:
                context_parts.append(memory_block)
            joined_context = "\n\n".join(context_parts)
            if joined_context:
                joined_context = f"\n\n{joined_context}"

            initial_content = (
                f"Task: {task}\n"
                f"Execution Mode: {mode.value.upper()}\n"
                f"Workspace root: {workspace_root}"
                f"{joined_context}\n\n"
                f"Please inspect the workspace and address the request according to {mode.value.upper()} mode guidelines."
            )
            state.add_message(ConversationMessage(
                role=MessageRole.USER,
                content=initial_content,
            ))
            state.set_phase(RunPhase.INSPECTING)

        # 2. Setup Execution Workspace (Isolated Snapshot for AGENT Mode)
        if mode == ExecutionMode.AGENT:
            snapshot_dir = WorkspaceSnapshotManager.create_snapshot(state.run_id, workspace_root)
            exec_workspace_root = str(snapshot_dir)
            broadcaster.publish_sync(
                state.run_id,
                "workspace.snapshot_updated",
                {"run_id": state.run_id, "snapshot_dir": exec_workspace_root},
                session_id=session_id,
            )
        else:
            exec_workspace_root = workspace_root

        # Broadcast initial run start and checklist state
        broadcaster.publish_sync(
            state.run_id,
            "agent.started",
            {"run_id": state.run_id, "task_id": state.task_id, "mode": mode.value, "task": task},
            stage="INITIALIZING",
            message="Initializing execution context...",
            session_id=session_id,
        )
        broadcaster.publish_sync(
            state.run_id,
            "task.created",
            {
                "run_id": state.run_id,
                "task_id": state.task_id,
                "mode": mode.value,
                "task": task,
                "constraints": active_constraints.model_dump(mode="json"),
            },
            session_id=session_id,
        )
        broadcaster.publish_sync(
            state.run_id,
            "checklist.created",
            {"tasks": [t.model_dump(mode="json") for t in checklist_tracker.tasks]},
            session_id=session_id,
        )
        broadcaster.publish_sync(
            state.run_id,
            "checklist.updated",
            {"tasks": [t.model_dump(mode="json") for t in checklist_tracker.tasks]},
            session_id=session_id,
        )

        def _handle_interruption(reason: str = "user_action") -> RunState:
            """Handle pause or explicit cancellation safely."""
            action_type = getattr(cancellation_token, "action_type", None) if cancellation_token else None
            if action_type == "pause":
                logger.info("Task execution paused by user.")
                state.set_phase(RunPhase.PAUSED)
                completed_count = sum(1 for t in checklist_tracker.tasks if t.status == TaskStatus.COMPLETED)
                remaining_count = sum(1 for t in checklist_tracker.tasks if t.status != TaskStatus.COMPLETED)
                state.final_report = (
                    "TORQ STUDIO    Paused by you\n\n"
                    "Execution has been paused. Your completed work, checklist\n"
                    "and unapproved changes have been saved.\n\n"
                    'Type "continue" to resume from the last checkpoint.'
                )
                state.record_event(EventType.RUN_PAUSED, {"reason": "user_paused", "iteration": state.iteration})
                RunCheckpointManager.save_checkpoint(
                    workspace_root=workspace_root,
                    state=state,
                    session_id=session_id,
                    checklist_tracker=checklist_tracker,
                    snapshot_id=state.run_id,
                )
                broadcaster.publish_sync(
                    state.run_id,
                    "agent.paused",
                    {
                        "run_id": state.run_id,
                        "iteration": state.iteration,
                        "completed_tasks": completed_count,
                        "remaining_tasks": remaining_count,
                    },
                    session_id=session_id,
                )
                return state
            else:
                logger.info("Task execution explicitly cancelled and discarded.")
                state.set_phase(RunPhase.CANCELLED)
                state.final_report = "Execution stopped by you."
                state.record_event(EventType.RUN_CANCELLED, {"reason": "user_cancelled_discard"})
                WorkspaceSnapshotManager.discard_snapshot(state.run_id, workspace_root)
                RunCheckpointManager.delete_checkpoint(workspace_root, state.run_id, session_id)
                broadcaster.publish_sync(state.run_id, "agent.cancelled", {"run_id": state.run_id}, session_id=session_id)
                broadcaster.publish_sync(state.run_id, "workspace.changes_discarded", {"run_id": state.run_id}, session_id=session_id)
                return state

        # 3. Main Execution Loop
        tool_call_history: list[tuple[str, str]] = []
        ask_read_nudge_sent = False
        last_mutation_version = 0
        verified_at_mutation_version = -1
        prev_repair_sig: Optional[str] = None
        prev_repair_mutation_version = -1
        verification_blocked_reason: Optional[str] = None
        while state.iteration < state.max_iterations:
            if cancellation_token and cancellation_token.is_set():
                return _handle_interruption("cancelled_before_iteration")

            state.iteration += 1
            logger.info("Agent iteration %d/%d (Mode: %s)", state.iteration, state.max_iterations, mode.value)

            # Build inference request with mode-restricted tool definitions
            tools_for_mode = self.get_tool_definitions_for_mode(mode)
            effective_provider = state.active_provider if state.fallback_used else getattr(state, "requested_provider", None)
            effective_model = state.active_model if state.fallback_used else getattr(state, "requested_model", None)

            broadcaster.publish_sync(
                state.run_id,
                "agent.thinking",
                {"iteration": state.iteration, "max_iterations": state.max_iterations, "provider": effective_provider, "model": effective_model},
                stage="SYNTHESIS" if mode == ExecutionMode.ASK and state.iteration > 1 else "INFERENCE",
                message="Synthesizing response from codebase context..." if mode == ExecutionMode.ASK and state.iteration > 1 else (
                    f"Connecting to {effective_model or 'model'}..." if state.iteration == 1 else "Analyzing observations and evaluating next steps..."
                ),
                session_id=session_id,
            )

            has_code_ctx = any(m.role == MessageRole.TOOL for m in state.messages) or bool(attached_files)
            explicit_code_consent = (
                self.settings.allow_cloud_code_context
                if "allow_cloud_code_context" in self.settings.model_fields_set
                else None
            )
            request = InferenceRequest(
                messages=state.messages,
                tools=tools_for_mode,
                temperature=0.2,
                thinking_level=self.settings.gemini_thinking_level.value,
                model=effective_model,
                provider=effective_provider,
                provider_order=[p.value for p in self.settings.model_provider_order],
                allow_cloud_inference=self.settings.allow_cloud_inference,
                allow_cloud_code_context=explicit_code_consent,
                contains_code_context=has_code_ctx,
                run_id=state.run_id,
            )

            state.record_event(EventType.MODEL_REQUEST, {"iteration": state.iteration})

            # Call ModelGateway
            try:
                response = await self.gateway.complete(request)
            except asyncio.CancelledError:
                logger.info("Inference cancelled by asyncio.")
                return _handle_interruption("asyncio_cancelled")
            except Exception as e:
                logger.error("Inference failed: %s", e)
                state.error = str(e)
                state.set_phase(RunPhase.FAILED)
                state.record_event(EventType.RUN_FAILED, {"error": str(e)})
                broadcaster.publish_sync(state.run_id, "agent.failed", {"error": str(e)}, session_id=session_id)
                return state

            if cancellation_token and cancellation_token.is_set():
                return _handle_interruption("cancelled_after_inference")

            state.active_provider = response.provider
            state.active_model = response.model
            if response.fallback_used or getattr(state, "fallback_used", False):
                # Retain original state.requested_provider and state.requested_model
                state.fallback_used = True
                state.fallback_reason = response.fallback_reason or getattr(state, "fallback_reason", None)
            else:
                state.fallback_used = False
                state.fallback_reason = None

            state.record_event(EventType.MODEL_RESPONSE, {
                "provider": response.provider,
                "model": response.model,
                "requested_provider": state.requested_provider,
                "requested_model": state.requested_model,
                "fallback_used": state.fallback_used,
                "fallback_reason": state.fallback_reason,
                "kind": response.kind.value,
            })

            # Parse Action
            try:
                action = parse_action_from_response(
                    response_kind=response.kind.value,
                    text=response.text,
                    tool_calls=response.tool_calls,
                )
            except ActionValidationError as e:
                logger.warning("Action validation error: %s", e)
                state.add_message(ConversationMessage(
                    role=MessageRole.USER,
                    content=f"Action validation error: {e}. Please provide a valid tool call or final response.",
                ))
                continue

            # Process Action
            if isinstance(action, FinalResponseAction):
                # Guard against raw tool call JSON leaking as final report
                from torq_code.agent.action_protocol import _extract_json_action, KNOWN_TOOL_NAMES
                raw_action_dict = _extract_json_action(action.summary)
                if raw_action_dict:
                    raw_act = str(raw_action_dict.get("action", "")).strip()
                    raw_tool = raw_action_dict.get("tool_name") or raw_action_dict.get("tool") or raw_action_dict.get("name")
                    if raw_act == "tool_call" or (raw_tool and raw_tool in KNOWN_TOOL_NAMES) or raw_act in KNOWN_TOOL_NAMES or "tool_arguments" in raw_action_dict:
                        t_name = raw_tool or raw_act
                        t_args = raw_action_dict.get("tool_arguments") or raw_action_dict.get("arguments") or raw_action_dict.get("args")
                        if t_args is None or not isinstance(t_args, dict):
                            t_args = {k: v for k, v in raw_action_dict.items() if k not in {"action", "tool_name", "tool", "name", "call_id", "rationale"}}
                        
                        target_modified = any(
                            any(
                                canonicalize_workspace_path(exec_workspace_root, tf) == canonicalize_workspace_path(exec_workspace_root, cf.path)
                                or Path(canonicalize_workspace_path(exec_workspace_root, tf)).name == Path(canonicalize_workspace_path(exec_workspace_root, cf.path)).name
                                for tf in active_constraints.target_files
                            )
                            for cf in state.changed_files
                        ) if (active_constraints.require_target_modification and active_constraints.target_files) else bool(state.changed_files)

                        if not target_modified:
                            logger.info("Intercepted raw tool call JSON inside FinalResponseAction; converting to ToolCallAction")
                            action = ToolCallAction(
                                call_id=raw_action_dict.get("call_id"),
                                tool_name=t_name,
                                tool_arguments=t_args,
                                rationale=raw_action_dict.get("rationale"),
                            )
                        else:
                            logger.info("Intercepted raw tool call JSON after modification complete; synthesizing report")
                            files_str = ", ".join(f"`{f.path}`" for f in state.changed_files)
                            action = FinalResponseAction(
                                summary=(
                                    f"### Task Completed\n\n"
                                    f"Successfully updated {files_str} with the requested changes.\n\n"
                                    f"**Modified Files:**\n"
                                    + "\n".join(f"- `{f.path}` ({f.change_type})" for f in state.changed_files)
                                ),
                                details=None,
                            )

            if isinstance(action, FinalResponseAction):
                # Verify that target files were actually created or modified if target files or modification were specified
                if mode == ExecutionMode.AGENT and active_constraints.require_target_modification:
                    target_modified = False
                    if active_constraints.target_files:
                        target_modified = any(
                            any(
                                canonicalize_workspace_path(exec_workspace_root, tf) == canonicalize_workspace_path(exec_workspace_root, cf.path)
                                or Path(canonicalize_workspace_path(exec_workspace_root, tf)).name == Path(canonicalize_workspace_path(exec_workspace_root, cf.path)).name
                                for tf in active_constraints.target_files
                            )
                            for cf in state.changed_files
                        )
                    else:
                        target_modified = bool(state.changed_files)

                    if not target_modified and state.iteration < state.max_iterations:
                        logger.warning("Agent attempted to finalize before creating/modifying target file %s", active_constraints.target_files or "(any file)")
                        action_verb = "edit_file or apply_patch" if not active_constraints.allow_file_creation else "create_file or write_file"
                        targets_desc = f": {', '.join(active_constraints.target_files)}" if active_constraints.target_files else ""
                        state.add_message(ConversationMessage(
                            role=MessageRole.USER,
                            content=(
                                f"You have not yet created or modified the required file(s){targets_desc}. "
                                f"Please use {action_verb} to implement the requested files before finalizing your response."
                            ),
                        ))
                        continue

                # Automated closed-loop verification: strictly via DockerSandboxManager (ADR-002)
                if (
                    mode == ExecutionMode.AGENT
                    and verified_at_mutation_version < last_mutation_version
                    and verification_blocked_reason is None
                    and (state.repair_attempts < state.max_repair_attempts)
                    and (state.iteration < state.max_iterations)
                ):
                    snap_root_resolved = Path(exec_workspace_root).resolve()
                    raw_test_files: list[Path] = [
                        snap_root_resolved / f.path for f in state.changed_files
                        if f.path.endswith(".py") and ("test" in Path(f.path).name.lower() or "tests/" in f.path.replace("\\", "/"))
                    ]
                    if not raw_test_files:
                        raw_test_files = [
                            p for p in snap_root_resolved.rglob("test_*.py")
                            if ".torq" not in p.parts
                        ]

                    failed_verification = False
                    seen_rel_tests: list[str] = []
                    for tf in raw_test_files:
                        if tf.exists():
                            try:
                                rel_tf = tf.resolve().relative_to(snap_root_resolved).as_posix()
                            except ValueError:
                                continue
                            if rel_tf not in seen_rel_tests:
                                seen_rel_tests.append(rel_tf)

                    if seen_rel_tests:
                        all_tests_passed = True
                        for rel_tf in seen_rel_tests:
                            broadcaster.publish_sync(
                                state.run_id,
                                "agent.tool_started",
                                {"tool": "run_pytest", "arguments": {"test_path": rel_tf, "verbose": True}},
                                stage="SANDBOX EXECUTION",
                                message=f"Running {Path(rel_tf).name} in Docker Sandbox...",
                                session_id=session_id,
                            )
                            tool_res = await self._execute_sandbox_pytest(exec_workspace_root, rel_tf)
                            err_text = (tool_res.error or "").strip()
                            out_text = (tool_res.output or "").strip()
                            combined_output = f"{out_text}\n{err_text}".strip()

                            if (
                                "Sandbox Not Available" in err_text
                                or "Docker daemon is not running" in err_text
                                or "Docker daemon is not running" in out_text
                            ):
                                all_tests_passed = False
                                verification_blocked_reason = err_text or "Docker sandbox is unavailable; host execution is prohibited."
                                if state.working_memory:
                                    state.working_memory.record_verification(
                                        "run_pytest",
                                        False,
                                        f"BLOCKED: {verification_blocked_reason}",
                                    )
                                broadcaster.publish_sync(
                                    state.run_id,
                                    "sandbox.blocked",
                                    {"tool": "run_pytest", "test_path": rel_tf, "reason": verification_blocked_reason},
                                    stage="VERIFICATION BLOCKED",
                                    message="Docker sandbox unavailable; test verification blocked.",
                                    session_id=session_id,
                                )
                                logger.warning("Sandbox test verification blocked (no host fallback): %s", verification_blocked_reason)
                                break

                            if not tool_res.success:
                                all_tests_passed = False
                                norm_err = " ".join(combined_output.split())
                                err_sig = f"{rel_tf}:{hashlib.sha256(norm_err.encode('utf-8', errors='replace')).hexdigest()[:12]}"

                                if err_sig == prev_repair_sig and last_mutation_version == prev_repair_mutation_version:
                                    logger.warning(
                                        "Stopping repair loop for %s: identical failure repeated with no workspace edits.",
                                        rel_tf,
                                    )
                                    if state.working_memory:
                                        state.working_memory.record_verification("run_pytest", False, f"Stalled failure in {rel_tf}")
                                    broadcaster.publish_sync(
                                        state.run_id,
                                        "sandbox.failed",
                                        {"tool": "run_pytest", "test_path": rel_tf, "error": err_text, "stalled": True},
                                        session_id=session_id,
                                    )
                                    verification_blocked_reason = f"Verification failed repeatedly with no code progress in `{rel_tf}`: {err_text}"
                                    break

                                prev_repair_sig = err_sig
                                prev_repair_mutation_version = last_mutation_version
                                state.repair_attempts += 1
                                failed_verification = True
                                if state.working_memory:
                                    state.working_memory.record_verification("run_pytest", False, err_text or out_text[:120])
                                broadcaster.publish_sync(
                                    state.run_id,
                                    "sandbox.failed",
                                    {"tool": "run_pytest", "test_path": rel_tf, "error": err_text},
                                    session_id=session_id,
                                )
                                if state.max_iterations - state.iteration < 3:
                                    state.max_iterations += 3
                                    logger.info("Adaptive budget extension: +3 iterations for sandbox test repair (new budget %d)", state.max_iterations)
                                logger.warning(
                                    "Sandboxed test verification failed for %s. Triggering repair attempt %d/%d",
                                    rel_tf, state.repair_attempts, state.max_repair_attempts
                                )
                                state.add_message(ConversationMessage(
                                    role=MessageRole.USER,
                                    content=(
                                        f"AUTOMATED DOCKER SANDBOX VERIFICATION FAILED:\n"
                                        f"Running `run_pytest` on `{rel_tf}` inside the isolated sandbox failed ({err_text}):\n\n"
                                        f"```\n{combined_output[-2000:]}\n```\n\n"
                                        f"Analyze the real traceback above and repair `{rel_tf}` or the affected module inside the workspace snapshot using `edit_file` or `write_file`, then verify again with `run_pytest`."
                                    ),
                                ))
                                break
                            else:
                                if state.working_memory:
                                    state.working_memory.record_verification("run_pytest", True, out_text[:120] or f"Passed {rel_tf}")
                                broadcaster.publish_sync(
                                    state.run_id,
                                    "sandbox.test_completed",
                                    {"tool": "run_pytest", "test_path": rel_tf, "passed": True},
                                    session_id=session_id,
                                )

                        if all_tests_passed and verification_blocked_reason is None:
                            verified_at_mutation_version = last_mutation_version

                    if failed_verification:
                        continue

                if mode == ExecutionMode.ASK and not ask_read_nudge_sent and state.iteration < state.max_iterations:
                    called_tools = {t[0] for t in tool_call_history}
                    has_listing = bool(called_tools & {"get_project_structure", "list_files"})
                    has_file_read = bool(called_tools & {"read_file", "search_in_files", "search_code"})
                    last_tool_obs = next((m.content or "" for m in reversed(state.messages) if m.role == MessageRole.TOOL), "")
                    if has_listing and not has_file_read and last_tool_obs and not last_tool_obs.startswith("("):
                        ask_read_nudge_sent = True
                        logger.info("ASK mode attempted to answer after directory listing without reading files; requesting file inspection.")
                        state.add_message(ConversationMessage(
                            role=MessageRole.USER,
                            content=(
                                "You have only listed the directory structure so far and have not read any source or README files yet. "
                                "Call `read_file` on the key files observed in the listing before writing your explanation."
                            ),
                        ))
                        continue

                final_summary = action.summary
                raw_json = _extract_pure_json_report(final_summary)
                if raw_json:
                    extracted_text = (
                        raw_json.get("text")
                        or raw_json.get("summary")
                        or raw_json.get("explanation")
                        or raw_json.get("content")
                        or raw_json.get("response")
                        or raw_json.get("message")
                    )
                    if extracted_text and isinstance(extracted_text, str) and len(extracted_text.strip()) > 10:
                        final_summary = extracted_text.strip()
                    elif state.changed_files:
                        files_str = ", ".join(f"`{f.path}`" for f in state.changed_files)
                        final_summary = (
                            f"### Task Completed\n\n"
                            f"Successfully updated {files_str} with the requested operations and verified changes in the workspace snapshot.\n\n"
                            f"**Modified Files:**\n"
                            + "\n".join(f"- `{f.path}` ({f.change_type})" for f in state.changed_files)
                        )
                    else:
                        tool_act = raw_json.get("tool_name") or raw_json.get("tool") or raw_json.get("action") or "operation"
                        if tool_act not in ("respond", "operation", "final_response"):
                            final_summary = f"Executed `{tool_act}` successfully. Task completed."
                        else:
                            final_summary = "Task completed successfully."

                if mode == ExecutionMode.ASK and _is_generic_ask_summary(final_summary) and any(
                    m.role == MessageRole.TOOL for m in state.messages
                ):
                    logger.info("ASK mode returned non-informative summary after tool calls; invoking final synthesis.")
                    final_summary = await self._synthesize_observations(
                        state=state,
                        mode=mode,
                        broadcaster=broadcaster,
                        session_id=session_id,
                    )

                if verification_blocked_reason and mode == ExecutionMode.AGENT:
                    final_summary = (
                        f"{final_summary}\n\n"
                        f"### Verification Status (Blocked)\n"
                        f"{verification_blocked_reason}"
                    )

                state.set_phase(RunPhase.COMPLETED)
                state.final_report = final_summary
                state.record_event(EventType.RUN_COMPLETED, {"summary": final_summary})

                # In Plan Mode, extract checklist items, persist plan artifact under .torq/plans/, and hold as proposed until explicit user approval
                if mode == ExecutionMode.PLAN:
                    plan_markdown = final_summary or action.summary
                    parsed_tracker = ExecutionPlanTracker.from_plan_text(plan_markdown)
                    if state.working_memory:
                        state.working_memory.proposed_plan = plan_markdown
                        state.working_memory.plan_approved = False
                        state.working_memory.approved_plan = None
                        state.working_memory.plan_steps = [
                            PlanStep(step_id=t.task_id, description=t.title) for t in parsed_tracker.tasks
                        ]
                    checklist_tracker = parsed_tracker
                    try:
                        from torq_code.ui.session_store import scrub_secrets

                        plans_dir = Path(workspace_root).resolve() / ".torq" / "plans"
                        plans_dir.mkdir(parents=True, exist_ok=True)
                        plan_file = plans_dir / f"{state.run_id}.md"
                        plan_tmp = plans_dir / f"{state.run_id}.tmp"
                        plan_tmp.write_text(str(scrub_secrets(plan_markdown)), encoding="utf-8")
                        plan_tmp.replace(plan_file)
                        broadcaster.publish_sync(
                            state.run_id,
                            "plan.saved",
                            {"run_id": state.run_id, "plan_path": f".torq/plans/{state.run_id}.md"},
                            session_id=session_id,
                        )
                    except Exception as e:
                        logger.warning("Failed to persist Plan Mode artifact: %s", e)
                elif mode == ExecutionMode.AGENT and checklist_tracker:
                    checklist_tracker.reconcile_at_completion(state.changed_files, state.working_memory)
                    if state.working_memory:
                        state.working_memory.plan_steps = [
                            PlanStep(
                                step_id=t.task_id,
                                description=t.title,
                                status=PlanStepStatus.DONE if t.status == TaskStatus.COMPLETED else (
                                    PlanStepStatus.FAILED if t.status == TaskStatus.FAILED else PlanStepStatus.IN_PROGRESS
                                ),
                            )
                            for t in checklist_tracker.tasks
                        ]
                    broadcaster.publish_sync(
                        state.run_id,
                        "checklist.updated",
                        {"tasks": [t.model_dump(mode="json") for t in checklist_tracker.tasks]},
                        session_id=session_id,
                    )

                # Clean up paused checkpoint on clean completion
                RunCheckpointManager.delete_checkpoint(workspace_root, state.run_id, session_id)

                broadcaster.publish_sync(
                    state.run_id,
                    "agent.completed",
                    {
                        "run_id": state.run_id,
                        "task_id": state.task_id,
                        "final_report": final_summary,
                        "changed_files": [f.model_dump(mode="json") for f in state.changed_files],
                    },
                    stage="COMPLETED",
                    message="Task completed successfully.",
                    session_id=session_id,
                )
                broadcaster.publish_sync(
                    state.run_id,
                    "task.completed",
                    {
                        "run_id": state.run_id,
                        "task_id": state.task_id,
                        "final_report": action.summary,
                        "changed_files": [f.model_dump(mode="json") for f in state.changed_files],
                    },
                    session_id=session_id,
                )
                return state

            elif isinstance(action, ClarificationAction):
                state.set_phase(RunPhase.AWAITING_APPROVAL)
                state.final_report = f"Clarification requested: {action.question}"
                broadcaster.publish_sync(
                    state.run_id,
                    "agent.clarification",
                    {"run_id": state.run_id, "question": action.question},
                    stage="AWAITING_CLARIFICATION",
                    message=action.question,
                    session_id=session_id,
                )
                return state

            elif isinstance(action, ApprovalRequestAction):
                state.set_phase(RunPhase.AWAITING_APPROVAL)
                state.record_event(EventType.APPROVAL_REQUESTED, {
                    "operation": action.operation,
                    "target": action.target,
                    "reason": action.reason,
                })
                is_approved = False
                if self.approval_callback:
                    is_approved = self.approval_callback(action.operation, {"target": action.target})

                state.record_event(EventType.APPROVAL_RESOLVED, {"approved": is_approved})
                if not is_approved:
                    state.add_message(ConversationMessage(
                        role=MessageRole.USER,
                        content=f"Operation '{action.operation}' on '{action.target}' was denied by user policy.",
                    ))
                    continue
                state.add_message(ConversationMessage(
                    role=MessageRole.USER,
                    content=f"Operation '{action.operation}' on '{action.target}' was approved. Proceed cleanly.",
                ))
                continue

            elif isinstance(action, ToolCallAction):
                if cancellation_token and cancellation_token.is_set():
                    return _handle_interruption("cancelled_before_tool")

                if response.tool_calls and len(response.tool_calls) > 0:
                    pending_calls = [
                        ToolCallRequest(
                            call_id=tc.call_id or f"call_{state.iteration}_{idx}",
                            name=tc.name,
                            arguments=tc.arguments or {},
                            thought_signature=tc.thought_signature,
                        )
                        for idx, tc in enumerate(response.tool_calls)
                    ]
                else:
                    pending_calls = [
                        ToolCallRequest(
                            call_id=action.call_id or f"call_{state.iteration}",
                            name=action.tool_name,
                            arguments=action.tool_arguments or {},
                        )
                    ]

                executed_pairs: list[tuple[ToolCallRequest, str]] = []
                loop_warning_msg: Optional[str] = None
                already_mutated_msg: Optional[str] = None

                for tc in pending_calls:
                    if cancellation_token and cancellation_token.is_set():
                        return _handle_interruption("cancelled_before_tool")

                    tc_name = tc.name
                    tc_args = tc.arguments
                    tc_id = tc.call_id

                    # Loop and cyclic execution detection (identical repeats + alternating A->B->A->B cycles)
                    sig = (tc_name, json.dumps(tc_args, sort_keys=True, default=str))
                    is_alternating_cycle = (
                        len(tool_call_history) >= 3
                        and tool_call_history[-2] == sig
                        and tool_call_history[-1] == tool_call_history[-3]
                        and tool_call_history[-1] != sig
                    )
                    is_four_identical = (
                        len(tool_call_history) >= 3
                        and tool_call_history[-1] == sig
                        and tool_call_history[-2] == sig
                        and tool_call_history[-3] == sig
                    )
                    if is_four_identical or is_alternating_cycle:
                        tool_call_history.append(sig)
                        logger.warning("Cyclic execution loop detected on %s. Terminating iteration.", tc_name)
                        state.set_phase(RunPhase.FAILED)
                        state.error = f"Cyclic tool execution loop detected: '{tc_name}' repeated without progress."
                        state.final_report = f"### Task Execution Halted\n\nDetected cyclic tool execution loop with `{tc_name}`. Aborting to prevent infinite loop."
                        state.record_event(EventType.RUN_FAILED, {"error": state.error})
                        broadcaster.publish_sync(
                            state.run_id,
                            "agent.failed",
                            {"run_id": state.run_id, "error": state.error},
                            stage="FAILED",
                            message="Cyclic execution loop halted.",
                            session_id=session_id,
                        )
                        return state
                    if tool_call_history and tool_call_history[-1] == sig and len(pending_calls) == 1:
                        target_path = tc_args.get("path", "")
                        canon_tp = canonicalize_workspace_path(exec_workspace_root, target_path) if target_path else ""
                        target_already_changed = bool(canon_tp) and any(
                            canon_tp == canonicalize_workspace_path(exec_workspace_root, cf.path)
                            for cf in state.changed_files
                        )
                        if tc_name in {"write_file", "create_file", "edit_file"} and target_path and target_already_changed:
                            logger.warning("Consecutive identical mutation tool call: %s on %s (already modified)", tc_name, target_path)
                            tool_call_history.append(sig)
                            already_mutated_msg = (
                                f"The file '{target_path}' has already been successfully updated with this content. "
                                "Do NOT call mutation tools again on this file with the same content. "
                                "Proceed immediately to the next required file or conclude."
                            )
                            break
                    if len(tool_call_history) >= 2 and tool_call_history[-1] == sig and tool_call_history[-2] == sig:
                        logger.warning("Repeated identical tool call warning: %s", tc_name)
                        loop_warning_msg = (
                            f"Loop Warning: You have called '{tc_name}' 3 times with identical arguments. "
                            "The output is unchanged. Please inspect the prior tool observation, adjust your arguments, or finalize the report."
                        )
                    tool_call_history.append(sig)

                    state.set_phase(RunPhase.ACTING)
                    state.record_event(EventType.TOOL_CALLED, {
                        "tool": tc_name,
                        "arguments": tc_args,
                    })

                    # Validate tool permission for active execution mode (Mode Guard)
                    try:
                        self.validate_tool_permission_for_mode(tc_name, mode)
                    except ToolPermissionError as e:
                        logger.warning("Mode policy denied tool execution: %s", e)
                        executed_pairs.append((tc, f"Permission Denied: {e}"))
                        continue

                    # Validate tool call against explicit Task Constraints
                    valid, constraint_err = active_constraints.validate_tool_call(tc_name, tc_args, exec_workspace_root)
                    if not valid:
                        logger.warning("Task constraint violation: %s", constraint_err)
                        broadcaster.publish_sync(
                            state.run_id,
                            "tool.failed",
                            {"tool": tc_name, "error": constraint_err},
                            session_id=session_id,
                        )
                        executed_pairs.append((tc, f"{constraint_err}. Please adhere strictly to user task constraints."))
                        continue

                    # Notify checklist tracker of tool start
                    active_task = checklist_tracker.on_tool_started(tc_name, tc_args)

                    # Determine dynamic human-readable status for tool execution
                    args = tc_args or {}
                    target = args.get("path") or args.get("file_path") or args.get("query") or args.get("test_path") or args.get("directory") or ""
                    base_name = target.replace("\\", "/").split("/")[-1] if target else ""

                    if tc_name == "read_file":
                        stage_name = "WORKSPACE INSPECTION"
                        msg_text = f"Reading {base_name or 'source file'}..."
                    elif tc_name in ("list_files", "get_project_structure"):
                        stage_name = "WORKSPACE INSPECTION"
                        msg_text = f"Listing files in {base_name}..." if base_name and base_name != "." else "Scanning workspace files..."
                    elif tc_name in ("search_in_files", "search_files", "search_code"):
                        stage_name = "WORKSPACE INSPECTION"
                        msg_text = f"Searching codebase for '{target}'..." if target else "Searching codebase..."
                    elif tc_name == "create_file":
                        stage_name = "FILE CREATION"
                        msg_text = f"Creating {base_name or 'file'}..."
                    elif tc_name in ("edit_file", "apply_patch"):
                        stage_name = "FILE MODIFICATION"
                        msg_text = f"Modifying {base_name or 'file'}..."
                    elif tc_name == "run_pytest":
                        stage_name = "SANDBOX EXECUTION"
                        msg_text = f"Running test suite on {base_name}..." if base_name else "Running test suite in Docker Sandbox..."
                    elif tc_name == "run_python_compile":
                        stage_name = "VERIFICATION"
                        msg_text = f"Compiling {base_name}..." if base_name else "Validating Python syntax..."
                    else:
                        stage_name = "TOOL EXECUTION"
                        msg_text = f"Executing {tc_name}..."

                    broadcaster.publish_sync(
                        state.run_id,
                        "agent.tool_started",
                        {
                            "tool": tc_name,
                            "arguments": tc_args,
                            "active_task": active_task.model_dump(mode="json") if active_task else None,
                        },
                        stage=stage_name,
                        message=msg_text,
                        session_id=session_id,
                    )
                    broadcaster.publish_sync(
                        state.run_id,
                        "tool.started",
                        {"tool": tc_name, "arguments": tc_args},
                        stage=stage_name,
                        message=msg_text,
                        session_id=session_id,
                    )
                    if active_task:
                        broadcaster.publish_sync(
                            state.run_id,
                            "checklist.item.started",
                            {"task": active_task.model_dump(mode="json")},
                            session_id=session_id,
                        )

                    # Check if approval is required
                    approved = False
                    if self.registry.requires_approval(tc_name):
                        state.set_phase(RunPhase.AWAITING_APPROVAL)
                        if self.approval_callback:
                            approved = self.approval_callback(tc_name, tc_args)
                        if not approved:
                            obs = f"Execution of tool '{tc_name}' was NOT approved by human supervisor."
                            executed_pairs.append((tc, obs))
                            continue

                    # Execute Tool on exec_workspace_root (isolated snapshot for AGENT mode)
                    observation = ""
                    tool_succeeded = False
                    try:
                        tool_result = await self.registry.execute(
                            name=tc_name,
                            arguments=tc_args,
                            workspace_root=exec_workspace_root,
                            approved=approved,
                            timeout_override=float(self.settings.tool_timeout_seconds),
                            max_result_bytes_override=int(self.settings.max_tool_result_bytes),
                        )
                        tool_succeeded = bool(tool_result.success)
                        if tool_result.success:
                            observation = tool_result.output
                        else:
                            details = f"\n{tool_result.output}" if tool_result.output else ""
                            observation = f"Error: {tool_result.error}{details}"

                        if tc_name in {
                            "create_file",
                            "write_file",
                            "edit_file",
                            "apply_patch",
                            "rename_file",
                            "delete_file",
                            "delete_directory",
                            "delete_directory_recursive",
                        } and tool_result.success:
                            last_mutation_version += 1
                        elif tc_name == "run_pytest":
                            if tool_result.success:
                                verified_at_mutation_version = last_mutation_version
                                verification_blocked_reason = None
                            elif (
                                "Sandbox Not Available" in (tool_result.error or "")
                                or "Docker daemon is not running" in (tool_result.error or "")
                            ):
                                verification_blocked_reason = tool_result.error

                        # Record file modifications and emit real-time filesystem events
                        if tool_result.artifacts:
                            is_delete = tc_name in {"delete_file", "delete_directory", "delete_directory_recursive"}
                            is_create = tc_name in {"create_file", "create_directory"}
                            event_type_name = "file.deleted" if is_delete else ("file.created" if is_create else "file.updated")
                            change_type_name = "deleted" if is_delete else ("new" if is_create else "modified")

                            for artifact in tool_result.artifacts:
                                state.record_file_change(artifact, tc_name)
                                broadcaster.publish_sync(
                                    state.run_id,
                                    event_type_name,
                                    {
                                        "path": artifact,
                                        "change_type": change_type_name,
                                        "snapshot_id": state.run_id,
                                        "status": "completed",
                                    },
                                    session_id=session_id,
                                )
                                broadcaster.publish_sync(
                                    state.run_id,
                                    "workspace.snapshot_updated",
                                    {"path": artifact, "snapshot_id": state.run_id},
                                    session_id=session_id,
                                )

                        # Dynamic Working Memory synchronization
                        if state.working_memory:
                            if tc_name in {"read_file", "list_files", "search_in_files"} and tool_result.success:
                                target_wm = tc_args.get("path") or tc_args.get("directory") or tc_args.get("query") or ""
                                if target_wm:
                                    state.working_memory.add_fact(f"Inspected workspace: {tc_name} on '{target_wm}'")
                            elif tc_name in {"run_pytest", "run_python_compile"}:
                                if tool_result.success:
                                    summary_msg = ""
                                    for line in reversed((tool_result.output or "").splitlines()):
                                        if "passed" in line or "Syntax check passed" in line:
                                            summary_msg = line.strip(" =")
                                            break
                                    if not summary_msg:
                                        summary_msg = (tool_result.output or "Passed")[:120].strip()
                                else:
                                    summary_msg = ""
                                    for line in reversed((tool_result.output or "").splitlines()):
                                        if "failed" in line or "error" in line.lower():
                                            summary_msg = line.strip(" =")
                                            break
                                    if not summary_msg:
                                        summary_msg = (tool_result.error or tool_result.output or "Failed")[:120].strip()

                                state.working_memory.record_verification(tc_name, tool_result.success, summary_msg)
                                broadcaster.publish_sync(
                                    state.run_id,
                                    "sandbox.test_completed" if tool_result.success else "sandbox.failed",
                                    {"tool": tc_name, "passed": tool_result.success, "summary": summary_msg},
                                    session_id=session_id,
                                )

                        # Update Checklist State with verified results
                        updated_tasks = checklist_tracker.on_tool_completed(
                            tool_name=tc_name,
                            arguments=tc_args,
                            success=tool_result.success,
                            output_summary=observation,
                            changed_files=tool_result.artifacts or [],
                        )
                        if updated_tasks:
                            if state.working_memory:
                                state.working_memory.plan_steps = [
                                    PlanStep(
                                        step_id=t.task_id,
                                        description=t.title,
                                        status=PlanStepStatus.DONE if t.status == TaskStatus.COMPLETED else (
                                            PlanStepStatus.FAILED if t.status == TaskStatus.FAILED else PlanStepStatus.IN_PROGRESS
                                        ),
                                    )
                                    for t in checklist_tracker.tasks
                                ]
                            for ut in updated_tasks:
                                ev = "checklist.item.completed" if ut.status == TaskStatus.COMPLETED else (
                                    "checklist.item.failed" if ut.status == TaskStatus.FAILED else "checklist.item.updated"
                                )
                                broadcaster.publish_sync(
                                    state.run_id,
                                    ev,
                                    {"task": ut.model_dump(mode="json")},
                                    session_id=session_id,
                                )
                            broadcaster.publish_sync(
                                state.run_id,
                                "checklist.updated",
                                {"tasks": [t.model_dump(mode="json") for t in checklist_tracker.tasks]},
                                session_id=session_id,
                            )

                        broadcaster.publish_sync(
                            state.run_id,
                            "agent.tool_completed",
                            {
                                "tool": tc_name,
                                "success": tool_result.success,
                                "artifacts": tool_result.artifacts,
                            },
                            stage=stage_name,
                            message=f"Completed {tc_name}",
                            session_id=session_id,
                        )
                        broadcaster.publish_sync(
                            state.run_id,
                            "tool.completed" if tool_result.success else "tool.failed",
                            {
                                "tool": tc_name,
                                "success": tool_result.success,
                                "artifacts": tool_result.artifacts,
                                "error": tool_result.error if not tool_result.success else None,
                            },
                            stage=stage_name,
                            message=f"Completed {tc_name}" if tool_result.success else f"Failed {tc_name}",
                            session_id=session_id,
                        )

                    except asyncio.CancelledError:
                        logger.info("Tool execution cancelled by asyncio.")
                        return _handle_interruption("asyncio_cancelled_in_tool")
                    except ToolError as e:
                        observation = f"Tool Error: {e}"
                        broadcaster.publish_sync(
                            state.run_id,
                            "tool.failed",
                            {"tool": tc_name, "error": str(e)},
                            session_id=session_id,
                        )
                    except Exception as e:
                        observation = f"Unexpected execution error: {type(e).__name__}: {e}"
                        broadcaster.publish_sync(
                            state.run_id,
                            "tool.failed",
                            {"tool": tc_name, "error": f"{type(e).__name__}: {e}"},
                            session_id=session_id,
                        )

                    if cancellation_token and cancellation_token.is_set():
                        return _handle_interruption("cancelled_after_tool")

                    state.set_phase(RunPhase.OBSERVING)
                    state.record_event(EventType.TOOL_RESULT, {
                        "tool": tc_name,
                        "success": tool_succeeded,
                        "output_preview": observation[:200],
                    })
                    executed_pairs.append((tc, observation))

                if already_mutated_msg:
                    state.add_message(ConversationMessage(
                        role=MessageRole.USER,
                        content=already_mutated_msg,
                    ))
                    continue

                if executed_pairs:
                    state.add_message(ConversationMessage(
                        role=MessageRole.ASSISTANT,
                        tool_calls=[tc for tc, _ in executed_pairs],
                    ))
                    for tc, obs in executed_pairs:
                        state.add_message(ConversationMessage(
                            role=MessageRole.TOOL,
                            tool_call_id=tc.call_id,
                            content=obs,
                        ))

                if loop_warning_msg:
                    state.add_message(ConversationMessage(
                        role=MessageRole.USER,
                        content=loop_warning_msg,
                    ))

                # Check if bounded iteration budget extension is justified
                if state.iteration >= state.max_iterations:
                    has_incomplete = checklist_tracker and any(t.status != TaskStatus.COMPLETED for t in checklist_tracker.tasks)
                    if state.changed_files and has_incomplete and state.max_iterations < 24:
                        state.max_iterations += 2
                        logger.info("Adaptive budget extension: +2 iterations (new budget %d)", state.max_iterations)
                        broadcaster.publish_sync(
                            state.run_id,
                            "agent.budget_extended",
                            {"iteration": state.iteration, "max_iterations": state.max_iterations},
                            session_id=session_id,
                        )

        # Iteration limit reached — in ASK or PLAN mode, synthesize observations into a comprehensive response
        if mode in (ExecutionMode.ASK, ExecutionMode.PLAN):
            logger.info("Synthesizing final %s response from accumulated workspace observations...", mode.value)
            state.final_report = await self._synthesize_observations(
                state=state,
                mode=mode,
                broadcaster=broadcaster,
                session_id=session_id,
            )
            if mode == ExecutionMode.PLAN:
                parsed_tracker = ExecutionPlanTracker.from_plan_text(state.final_report)
                if state.working_memory:
                    state.working_memory.proposed_plan = state.final_report
                    state.working_memory.plan_approved = False
                    state.working_memory.approved_plan = None
                    state.working_memory.plan_steps = [
                        PlanStep(step_id=t.task_id, description=t.title) for t in parsed_tracker.tasks
                    ]
                try:
                    from torq_code.ui.session_store import scrub_secrets

                    plans_dir = Path(workspace_root).resolve() / ".torq" / "plans"
                    plans_dir.mkdir(parents=True, exist_ok=True)
                    plan_file = plans_dir / f"{state.run_id}.md"
                    plan_tmp = plans_dir / f"{state.run_id}.tmp"
                    plan_tmp.write_text(str(scrub_secrets(state.final_report)), encoding="utf-8")
                    plan_tmp.replace(plan_file)
                    broadcaster.publish_sync(
                        state.run_id,
                        "plan.saved",
                        {"run_id": state.run_id, "plan_path": f".torq/plans/{state.run_id}.md"},
                        session_id=session_id,
                    )
                except Exception as e:
                    logger.warning("Failed to persist synthesized Plan Mode artifact: %s", e)
            state.set_phase(RunPhase.COMPLETED)
        elif state.changed_files:
            state.set_phase(RunPhase.COMPLETED)
            files_str = ", ".join(f"`{f.path}`" for f in state.changed_files)
            state.final_report = (
                f"### Task Completed\n\n"
                f"Applied requested modifications to {files_str} across {state.iteration} iterations.\n\n"
                f"**Modified Files:**\n"
                + "\n".join(f"- `{f.path}` ({f.change_type})" for f in state.changed_files)
            )
        elif active_constraints.require_target_modification:
            state.set_phase(RunPhase.FAILED)
            state.error = f"Iteration limit ({state.max_iterations}) reached without creating or modifying target files."
            state.final_report = (
                f"### Task Incomplete\n\n"
                f"Reached maximum allowed iterations ({state.max_iterations}) before modifying required target files."
            )
            state.record_event(EventType.RUN_FAILED, {"reason": "iteration_limit_no_changes"})
            broadcaster.publish_sync(
                state.run_id,
                "agent.failed",
                {"run_id": state.run_id, "error": state.error},
                stage="FAILED",
                message=state.error,
                session_id=session_id,
            )
            return state
        else:
            state.set_phase(RunPhase.COMPLETED)
            state.final_report = f"Reached maximum allowed iterations ({state.max_iterations})."

        state.record_event(EventType.RUN_COMPLETED, {"reason": "iteration_limit"})
        broadcaster.publish_sync(
            state.run_id,
            "agent.completed",
            {
                "run_id": state.run_id,
                "final_report": state.final_report,
                "changed_files": [f.model_dump(mode="json") for f in state.changed_files],
            },
            stage="COMPLETED",
            message="Task completed successfully.",
            session_id=session_id,
        )
        return state

    async def _synthesize_observations(
        self,
        *,
        state: RunState,
        mode: ExecutionMode,
        broadcaster: RunEventBroadcaster,
        session_id: str,
    ) -> str:
        """Invoke final model synthesis over all collected tool observations without tool definitions."""
        broadcaster.publish_sync(
            state.run_id,
            "agent.thinking",
            {"iteration": state.iteration, "max_iterations": state.max_iterations},
            stage="SYNTHESIS",
            message="Synthesizing final explanation from codebase observations...",
            session_id=session_id,
        )

        synth_messages = _build_synthesis_messages(state, mode)
        effective_provider = state.active_provider if state.fallback_used else getattr(state, "requested_provider", None)
        effective_model = state.active_model if state.fallback_used else getattr(state, "requested_model", None)

        synth_request = InferenceRequest(
            messages=synth_messages,
            tools=None,
            temperature=0.2,
            thinking_level=self.settings.gemini_thinking_level.value,
            model=effective_model,
            provider=effective_provider,
            provider_order=[p.value for p in self.settings.model_provider_order],
            allow_cloud_inference=self.settings.allow_cloud_inference,
            run_id=state.run_id,
        )

        try:
            synth_response = await self.gateway.complete(synth_request)
            state.active_provider = synth_response.provider
            state.active_model = synth_response.model
            if synth_response.fallback_used or getattr(state, "fallback_used", False):
                state.fallback_used = True
                state.fallback_reason = synth_response.fallback_reason or getattr(state, "fallback_reason", None)
            state.record_event(EventType.MODEL_RESPONSE, {
                "provider": synth_response.provider,
                "model": synth_response.model,
                "requested_provider": state.requested_provider,
                "requested_model": state.requested_model,
                "fallback_used": state.fallback_used,
                "fallback_reason": state.fallback_reason,
                "kind": synth_response.kind.value,
                "synthesis": True,
            })

            raw_text = (synth_response.text or "").strip()
            pure_json = _extract_pure_json_report(raw_text)
            if pure_json:
                extracted = (
                    pure_json.get("text")
                    or pure_json.get("summary")
                    or pure_json.get("explanation")
                    or pure_json.get("content")
                    or pure_json.get("response")
                    or pure_json.get("message")
                )
                if isinstance(extracted, str) and extracted.strip():
                    raw_text = extracted.strip()

            if raw_text and not _is_generic_ask_summary(raw_text):
                return raw_text

            # Retry once with a direct prompt nudge if model returned empty/generic text
            retry_messages = list(synth_messages)
            retry_messages.append(ConversationMessage(
                role=MessageRole.USER,
                content=(
                    "Your previous synthesis was empty or too brief. Please write a detailed, structured "
                    "markdown explanation directly addressing the user's question using the observations above."
                ),
            ))
            retry_response = await self.gateway.complete(InferenceRequest(
                messages=retry_messages,
                tools=None,
                temperature=0.2,
                thinking_level=self.settings.gemini_thinking_level.value,
                model=state.active_model,
                provider=state.active_provider,
                provider_order=[p.value for p in self.settings.model_provider_order],
                allow_cloud_inference=self.settings.allow_cloud_inference,
                run_id=state.run_id,
            ))
            retry_text = (retry_response.text or "").strip()
            retry_json = _extract_pure_json_report(retry_text)
            if retry_json:
                extracted = (
                    retry_json.get("text")
                    or retry_json.get("summary")
                    or retry_json.get("explanation")
                    or retry_json.get("content")
                )
                if isinstance(extracted, str) and extracted.strip():
                    retry_text = extracted.strip()
            if retry_text and not _is_generic_ask_summary(retry_text):
                return retry_text

            raise RuntimeError("Model returned empty synthesis response.")
        except Exception as e:
            logger.error("Final synthesis call failed: %s", e)
            state.error = f"Final synthesis failed: {e}"
            raise
