"""Software Implementation Workflow template and composition helpers for Phase 5."""

from __future__ import annotations

import json
import uuid
from typing import TYPE_CHECKING, Any

from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools.registry import create_default_registry
from torq_studio.agents.contracts import EngineeringPlan
from torq_studio.config import StudioSettings
from torq_studio.development.contracts import (
    DEVELOPER_AGENT_ID,
    DeveloperExecutionReport,
    DeveloperTaskInput,
    DevelopmentExecutionSummary,
    StructuredCommandRequest,
)
from torq_studio.development.execution_manager import DeveloperExecutionManager
from torq_studio.errors import WorkflowError
from torq_studio.orchestration.models import (
    ApprovalStatus,
    StageDefinition,
    WorkflowDefinition,
    WorkflowRun,
    WorkItem,
    WorkItemStatus,
)
from torq_studio.runtime.events import StudioEventEmitter
from torq_studio.runtime.executor import AgentExecutor
from torq_studio.runtime.registry import AgentRegistry

if TYPE_CHECKING:
    from torq_code.tools.registry import ToolRegistry
    from torq_studio.development.command_policy import CommandPolicy
    from torq_studio.orchestration.orchestrator import FactoryOrchestrator
    from torq_studio.runtime.budget import ExecutionBudget
    from torq_studio.runtime.contracts import ModelPreference

SOFTWARE_IMPLEMENTATION_WORKFLOW_ID = "software_implementation_v1"
SOFTWARE_IMPLEMENTATION_WORKFLOW_NAME = "Software Implementation Workflow"
STAGE_SOFTWARE_IMPLEMENTATION = "software_implementation"


def build_software_implementation_workflow_definition() -> WorkflowDefinition:
    """Return the sequential Phase 5 Software Implementation Workflow definition."""
    return WorkflowDefinition(
        workflow_definition_id=SOFTWARE_IMPLEMENTATION_WORKFLOW_ID,
        name=SOFTWARE_IMPLEMENTATION_WORKFLOW_NAME,
        description=(
            "Sequentially executes approved EngineeringPlan work items via Developer Agent "
            "inside PathGuard/Docker isolation and produces Phase 6 review handoff artefacts."
        ),
        version="1.0.0",
        stages=[
            StageDefinition(
                stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
                name="Software Implementation",
                description=(
                    "Implement approved EngineeringPlan tasks sequentially with sandboxed "
                    "verification, task snapshots, and bounded self-correction."
                ),
                sequence=1,
                assigned_agent_id=DEVELOPER_AGENT_ID,
                depends_on=[],
                requires_approval=False,
            )
        ],
    )


def build_development_work_items(
    *,
    project_id: str,
    workspace_root: str,
    engineering_plan: EngineeringPlan,
    engineering_plan_artifact_id: str,
    engineering_plan_version: int,
    stage_id: str = STAGE_SOFTWARE_IMPLEMENTATION,
    workflow_id: str = "placeholder",
    validation_commands_by_task: dict[str, list[StructuredCommandRequest]] | None = None,
    target_files_by_task: dict[str, list[str]] | None = None,
    context_artifact_ids: list[str] | None = None,
    task_ids: list[str] | None = None,
) -> list[WorkItem]:
    """Convert approved ``EngineeringPlan`` tasks into ordered ``WorkItem`` records."""
    selected = set(task_ids) if task_ids else None
    task_to_wi = {
        task.task_id: f"wi-{task.task_id.lower()}-{uuid.uuid4().hex[:6]}"
        for task in engineering_plan.tasks
    }
    cmd_map = validation_commands_by_task or {}
    targets_map = target_files_by_task or {}

    work_items: list[WorkItem] = []
    for order_idx, task_id in enumerate(engineering_plan.implementation_sequence):
        if selected is not None and task_id not in selected:
            continue
        task = next(t for t in engineering_plan.tasks if t.task_id == task_id)
        wi_id = task_to_wi[task_id]
        wi_deps = [
            task_to_wi[dep]
            for dep in task.dependencies
            if dep in task_to_wi and (selected is None or dep in selected)
        ]
        target_files = list(targets_map.get(task_id, []))
        val_cmds = [c.model_dump(mode="json") for c in cmd_map.get(task_id, [])]

        task_input = DeveloperTaskInput(
            project_id=project_id,
            workflow_id=workflow_id,
            stage_id=stage_id,
            work_item_id=wi_id,
            execution_id="pending",
            engineering_plan_artifact_id=engineering_plan_artifact_id,
            engineering_plan_version=engineering_plan_version,
            task_id=task.task_id,
            task_description=task.description,
            technical_instructions=task.technical_instructions,
            acceptance_criteria=list(task.acceptance_criteria),
            dependencies=list(task.dependencies),
            related_requirement_ids=list(task.related_requirement_ids),
            related_component_ids=list(task.related_component_ids),
            expected_inputs=list(task.expected_inputs),
            expected_outputs=list(task.expected_outputs),
            target_files=target_files,
            allowed_workspace_roots=[workspace_root],
            validation_commands=[StructuredCommandRequest.model_validate(c) for c in val_cmds],
            context_artifact_ids=list(context_artifact_ids or [engineering_plan_artifact_id]),
        )
        work_items.append(
            WorkItem(
                work_item_id=wi_id,
                workflow_id=workflow_id,
                stage_id=stage_id,
                title=f"{task.task_id}: {task.title}",
                description=task.description,
                assigned_agent_id=DEVELOPER_AGENT_ID,
                dependencies=wi_deps,
                target_files=target_files,
                acceptance_criteria=list(task.acceptance_criteria),
                priority=max(-100, min(100, 100 - order_idx)),
                input_payload=task_input.model_dump(mode="json"),
                artifact_type="developer_execution_report",
            )
        )
    return work_items


def create_development_workflow(
    orchestrator: FactoryOrchestrator,
    *,
    project_id: str,
    engineering_plan_artifact_id: str,
    engineering_plan_version: int,
    validation_commands_by_task: dict[str, list[StructuredCommandRequest]] | None = None,
    target_files_by_task: dict[str, list[str]] | None = None,
    context_artifact_ids: list[str] | None = None,
    workflow_id: str | None = None,
    actor_id: str = "user",
) -> WorkflowRun:
    """Create and persist a sequential ``Software Implementation Workflow`` from a plan."""
    project = orchestrator.get_project(project_id)
    if project is None:
        raise WorkflowError(f"Project '{project_id}' not found.")

    plan_env = orchestrator.artifact_store.get_artifact(
        engineering_plan_artifact_id,
        version=engineering_plan_version,
        verify_integrity=True,
    )
    if plan_env is None:
        raise WorkflowError(
            f"EngineeringPlan '{engineering_plan_artifact_id}' v{engineering_plan_version} "
            "not found."
        )
    latest = orchestrator.artifact_store.get_artifact(engineering_plan_artifact_id)
    if latest is not None and latest.version != plan_env.version:
        raise WorkflowError(
            f"Stale EngineeringPlan v{plan_env.version}; latest is v{latest.version}."
        )
    if plan_env.approval_status != ApprovalStatus.APPROVED.value:
        raise WorkflowError(
            f"EngineeringPlan '{plan_env.artifact_id}@v{plan_env.version}' must be approved "
            f"before development (current status='{plan_env.approval_status}')."
        )

    plan = EngineeringPlan.model_validate(json.loads(plan_env.content))
    if not plan.readiness_report.ready_for_developer_execution:
        raise WorkflowError(
            "EngineeringPlan is not ready for Developer Agent execution "
            "(ready_for_developer_execution=False)."
        )

    definition = build_software_implementation_workflow_definition()
    work_items = build_development_work_items(
        project_id=project.project_id,
        workspace_root=project.workspace_root,
        engineering_plan=plan,
        engineering_plan_artifact_id=plan_env.artifact_id,
        engineering_plan_version=plan_env.version,
        stage_id=STAGE_SOFTWARE_IMPLEMENTATION,
        workflow_id=workflow_id or "placeholder",
        validation_commands_by_task=validation_commands_by_task,
        target_files_by_task=target_files_by_task,
        context_artifact_ids=context_artifact_ids,
    )

    run = orchestrator.create_workflow(
        project_id=project.project_id,
        definition=definition,
        work_items=work_items,
        workflow_id=workflow_id,
        actor_id=actor_id,
        metadata={
            "workflow_template": "software_implementation",
            "engineering_plan_artifact_id": plan_env.artifact_id,
            "engineering_plan_version": plan_env.version,
            "awaiting_phase_6_review_and_qa": False,
            "ready_for_phase_6_review": False,
        },
    )
    # Backfill resolved workflow_id into stored work_item input_payloads cleanly
    for wi in orchestrator.get_work_items(run.workflow_id):
        wi.input_payload["workflow_id"] = run.workflow_id
        orchestrator.store.save_work_item(wi)
    return orchestrator.get_workflow(run.workflow_id) or run


def build_development_execution_summary(
    orchestrator: FactoryOrchestrator,
    workflow_id: str,
) -> DevelopmentExecutionSummary:
    """Construct the Phase 6 Code Review & QA handoff summary from persisted artifacts."""
    run = orchestrator.get_workflow(workflow_id)
    if run is None:
        raise WorkflowError(f"Workflow '{workflow_id}' not found.")

    plan_id = str(run.metadata.get("engineering_plan_artifact_id", "unknown"))
    plan_ver = int(run.metadata.get("engineering_plan_version", 1))

    items = orchestrator.get_work_items(workflow_id)
    completed: list[str] = []
    failed: list[str] = []
    blocked: list[str] = []
    for wi in items:
        tid = str(wi.input_payload.get("task_id", wi.work_item_id))
        if wi.status == WorkItemStatus.SUCCEEDED:
            completed.append(tid)
        elif wi.status == WorkItemStatus.FAILED:
            failed.append(tid)
        elif wi.status == WorkItemStatus.BLOCKED:
            blocked.append(tid)
        else:
            blocked.append(tid)

    changed_files: set[str] = set()
    created_files: set[str] = set()
    validation_outcomes: dict[str, str] = {}
    unresolved: list[str] = []
    limitations: list[str] = []

    reports = orchestrator.artifact_store.list_artifacts(
        workflow_id=workflow_id,
        artifact_type="developer_execution_report",
        latest_only=True,
    )
    for rpt_env in reports:
        rpt = DeveloperExecutionReport.model_validate(json.loads(rpt_env.content))
        changed_files.update(rpt.changed_files)
        created_files.update(rpt.created_files)
        validation_outcomes[rpt.task_id] = rpt.status.value
        unresolved.extend(rpt.failure_details)
        limitations.extend(rpt.known_limitations)

    all_done = len(failed) == 0 and len(blocked) == 0 and len(completed) == len(items)
    handoff: Any = (
        "awaiting_phase_6_review_and_qa"
        if all_done
        else ("failed" if failed else "blocked_requires_attention")
    )

    return DevelopmentExecutionSummary(
        project_id=run.project_id,
        workflow_id=workflow_id,
        engineering_plan_artifact_id=plan_id,
        engineering_plan_version=plan_ver,
        completed_tasks=completed,
        failed_tasks=failed,
        blocked_tasks=blocked,
        changed_files=sorted(changed_files),
        created_files=sorted(created_files),
        validation_outcomes=validation_outcomes,
        unresolved_issues=unresolved,
        deferred_work=[],
        known_limitations=sorted(set(limitations)),
        handoff_status=handoff,
        ready_for_phase_6_review=all_done,
    )


def register_developer_agent(
    *,
    settings: StudioSettings | None = None,
    gateway: ModelGateway | None = None,
    tool_registry: ToolRegistry | None = None,
    executor: AgentExecutor | None = None,
    registry: AgentRegistry | None = None,
    emitter: StudioEventEmitter | None = None,
    model_preferences: ModelPreference | None = None,
    execution_budget: ExecutionBudget | None = None,
    command_policy: CommandPolicy | None = None,
    enabled: bool = True,
) -> AgentRegistry:
    """Explicitly register the Phase 5 ``DeveloperAgent`` into an ``AgentRegistry``."""
    from torq_studio.agents.developer import DeveloperAgent, build_developer_agent_definition

    resolved_settings = settings or StudioSettings()
    resolved_tools = tool_registry or create_default_registry()
    resolved_emitter = emitter or StudioEventEmitter()
    if executor is None:
        resolved_gateway = gateway or ModelGateway(resolved_settings)
        resolved_executor = AgentExecutor(
            resolved_settings,
            resolved_gateway,
            resolved_tools,
            emitter=resolved_emitter,
        )
    else:
        resolved_executor = executor

    target = registry or AgentRegistry(tool_registry=resolved_tools)
    defn = build_developer_agent_definition(
        enabled=enabled,
        model_preferences=model_preferences,
        execution_budget=execution_budget,
        command_policy=command_policy,
    )
    target.register_agent(
        DeveloperAgent(
            resolved_executor,
            resolved_settings,
            definition=defn,
            emitter=resolved_emitter,
            command_policy=command_policy,
        )
    )
    return target


def compose_development_factory(
    *,
    settings: StudioSettings | None = None,
    gateway: ModelGateway | None = None,
    tool_registry: ToolRegistry | None = None,
    command_policy: CommandPolicy | None = None,
    sandbox_runner_factory: Any | None = None,
    max_correction_cycles: int | None = None,
    include_phase4_specialists: bool = True,
    enabled: bool = True,
) -> FactoryOrchestrator:
    """Compose a complete ``FactoryOrchestrator`` ready for Phase 4 + Phase 5 execution."""
    from torq_studio.agents.registration import register_phase4_specialists
    from torq_studio.orchestration.approval_manager import ApprovalManager
    from torq_studio.orchestration.events import WorkflowEventBus
    from torq_studio.orchestration.orchestrator import FactoryOrchestrator
    from torq_studio.orchestration.recovery import RecoveryManager
    from torq_studio.orchestration.scheduler import AgentScheduler
    from torq_studio.orchestration.workflow_engine import WorkflowEngine
    from torq_studio.persistence.artifact_store import ArtifactStore
    from torq_studio.persistence.factory_store import FactoryStore

    resolved_settings = settings or StudioSettings()
    resolved_tools = tool_registry or create_default_registry()
    resolved_gateway = gateway or ModelGateway(resolved_settings)
    emitter = StudioEventEmitter()
    executor = AgentExecutor(resolved_settings, resolved_gateway, resolved_tools, emitter=emitter)

    registry = AgentRegistry(tool_registry=resolved_tools)
    if include_phase4_specialists:
        register_phase4_specialists(
            settings=resolved_settings,
            gateway=resolved_gateway,
            tool_registry=resolved_tools,
            executor=executor,
            registry=registry,
            emitter=emitter,
        )
    register_developer_agent(
        settings=resolved_settings,
        gateway=resolved_gateway,
        tool_registry=resolved_tools,
        executor=executor,
        registry=registry,
        emitter=emitter,
        command_policy=command_policy,
        enabled=enabled,
    )

    store = FactoryStore(settings=resolved_settings)
    artifact_store = ArtifactStore(store, settings=resolved_settings)
    event_bus = WorkflowEventBus(store)
    approvals = ApprovalManager(store, artifact_store, event_bus)
    scheduler = AgentScheduler(registry, store, event_bus, resolved_settings)
    dev_mgr = DeveloperExecutionManager(
        settings=resolved_settings,
        registry=registry,
        store=store,
        artifact_store=artifact_store,
        event_bus=event_bus,
        command_policy=command_policy,
        sandbox_runner_factory=sandbox_runner_factory,
        max_correction_cycles=max_correction_cycles,
    )
    engine = WorkflowEngine(
        store,
        artifact_store,
        approvals,
        scheduler,
        event_bus,
        developer_manager=dev_mgr,
    )
    recovery = RecoveryManager(store, approvals, event_bus)
    return FactoryOrchestrator(
        settings=resolved_settings,
        store=store,
        artifact_store=artifact_store,
        registry=registry,
        event_bus=event_bus,
        approval_manager=approvals,
        scheduler=scheduler,
        workflow_engine=engine,
        recovery_manager=recovery,
    )


__all__ = [
    "SOFTWARE_IMPLEMENTATION_WORKFLOW_ID",
    "SOFTWARE_IMPLEMENTATION_WORKFLOW_NAME",
    "STAGE_SOFTWARE_IMPLEMENTATION",
    "build_development_execution_summary",
    "build_development_work_items",
    "build_software_implementation_workflow_definition",
    "compose_development_factory",
    "create_development_workflow",
    "register_developer_agent",
]
