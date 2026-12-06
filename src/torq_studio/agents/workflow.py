"""Initial Software Planning Workflow template and Phase 5 readiness helpers."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from torq_studio.agents.contracts import (
    ENGINEERING_PLANNER_ID,
    REQUIREMENTS_ANALYST_ID,
    SOLUTION_ARCHITECT_ID,
    RequirementsAnalysisInput,
)
from torq_studio.orchestration.models import (
    ApprovalStatus,
    StageDefinition,
    StageStatus,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStatus,
    WorkItem,
)

if TYPE_CHECKING:
    from torq_studio.orchestration.orchestrator import FactoryOrchestrator

INITIAL_PLANNING_WORKFLOW_ID = "initial_software_planning_v1"
INITIAL_PLANNING_WORKFLOW_NAME = "Initial Software Planning Workflow"

STAGE_REQUIREMENTS_ANALYSIS = "requirements_analysis"
STAGE_SOLUTION_ARCHITECTURE = "solution_architecture"
STAGE_ENGINEERING_PLANNING = "engineering_planning"

ARTIFACT_TYPE_REQUIREMENTS = "requirements_specification"
ARTIFACT_TYPE_ARCHITECTURE = "architecture_specification"
ARTIFACT_TYPE_ENGINEERING_PLAN = "engineering_plan"


def build_initial_planning_workflow_definition() -> WorkflowDefinition:
    """Return the canonical approval-gated 3-stage Phase 4 planning workflow definition."""
    return WorkflowDefinition(
        workflow_definition_id=INITIAL_PLANNING_WORKFLOW_ID,
        name=INITIAL_PLANNING_WORKFLOW_NAME,
        description=(
            "Sequentially transforms a user project brief into human-approved "
            "RequirementsSpecification, ArchitectureSpecification, and EngineeringPlan artifacts."
        ),
        version="1.0.0",
        stages=[
            StageDefinition(
                stage_id=STAGE_REQUIREMENTS_ANALYSIS,
                name="Requirements Analysis",
                description=(
                    "Analyze user project brief into a traceable RequirementsSpecification."
                ),
                sequence=1,
                assigned_agent_id=REQUIREMENTS_ANALYST_ID,
                depends_on=[],
                requires_approval=True,
            ),
            StageDefinition(
                stage_id=STAGE_SOLUTION_ARCHITECTURE,
                name="Solution Architecture",
                description=(
                    "Design a requirement-driven ArchitectureSpecification from approved "
                    "requirements."
                ),
                sequence=2,
                assigned_agent_id=SOLUTION_ARCHITECT_ID,
                depends_on=[STAGE_REQUIREMENTS_ANALYSIS],
                requires_approval=True,
            ),
            StageDefinition(
                stage_id=STAGE_ENGINEERING_PLANNING,
                name="Engineering Planning",
                description=(
                    "Decompose approved requirements and architecture into a validated "
                    "EngineeringPlan ready for Phase 5 development."
                ),
                sequence=3,
                assigned_agent_id=ENGINEERING_PLANNER_ID,
                depends_on=[STAGE_REQUIREMENTS_ANALYSIS, STAGE_SOLUTION_ARCHITECTURE],
                requires_approval=True,
            ),
        ],
    )


def create_initial_planning_workflow(
    orchestrator: FactoryOrchestrator,
    *,
    project_id: str,
    brief: RequirementsAnalysisInput,
    confirmed_technology_constraints: list[str] | None = None,
    architectural_preferences: list[str] | None = None,
    confirmed_development_constraints: list[str] | None = None,
    planning_preferences: list[str] | None = None,
    existing_workspace_context: str | None = None,
    workflow_id: str | None = None,
    actor_id: str = "user",
) -> WorkflowRun:
    """Create and persist an approval-gated ``Initial Software Planning Workflow`` run."""
    definition = build_initial_planning_workflow_definition()
    work_items = [
        WorkItem(
            workflow_id="placeholder",
            stage_id=STAGE_REQUIREMENTS_ANALYSIS,
            title="Requirements Analysis",
            description="Produce structured RequirementsSpecification from user project brief.",
            assigned_agent_id=REQUIREMENTS_ANALYST_ID,
            artifact_type=ARTIFACT_TYPE_REQUIREMENTS,
            input_payload=brief.model_dump(mode="json"),
        ),
        WorkItem(
            workflow_id="placeholder",
            stage_id=STAGE_SOLUTION_ARCHITECTURE,
            title="Solution Architecture",
            description=(
                "Produce ArchitectureSpecification from latest approved RequirementsSpecification."
            ),
            assigned_agent_id=SOLUTION_ARCHITECT_ID,
            artifact_type=ARTIFACT_TYPE_ARCHITECTURE,
            input_payload={
                "project_metadata": dict(brief.project_metadata),
                "existing_repository_context": (
                    existing_workspace_context or brief.existing_project_context
                ),
                "confirmed_technology_constraints": list(confirmed_technology_constraints or []),
                "architectural_preferences": list(architectural_preferences or []),
            },
        ),
        WorkItem(
            workflow_id="placeholder",
            stage_id=STAGE_ENGINEERING_PLANNING,
            title="Engineering Planning",
            description=(
                "Produce dependency-validated EngineeringPlan from approved Requirements and "
                "Architecture specifications."
            ),
            assigned_agent_id=ENGINEERING_PLANNER_ID,
            artifact_type=ARTIFACT_TYPE_ENGINEERING_PLAN,
            input_payload={
                "project_metadata": dict(brief.project_metadata),
                "existing_workspace_context": (
                    existing_workspace_context or brief.existing_project_context
                ),
                "confirmed_development_constraints": list(confirmed_development_constraints or []),
                "planning_preferences": list(planning_preferences or []),
            },
        ),
    ]
    return orchestrator.create_workflow(
        project_id=project_id,
        definition=definition,
        work_items=work_items,
        workflow_id=workflow_id,
        actor_id=actor_id,
        metadata={
            "workflow_template": "initial_software_planning",
            "brief_project_name": brief.project_name,
            "phase_5_ready": False,
        },
    )


def assess_phase5_readiness(
    orchestrator: FactoryOrchestrator,
    workflow_id: str,
) -> dict[str, Any]:
    """Evaluate persisted workflow, approvals, and plan readiness for Phase 5 handoff."""
    run = orchestrator.get_workflow(workflow_id)
    if run is None:
        return {
            "workflow_id": workflow_id,
            "exists": False,
            "phase_5_ready": False,
            "blocking_reasons": ["workflow not found"],
        }

    stages = {st.stage_id: st for st in orchestrator.get_stages(workflow_id)}
    pending = orchestrator.get_pending_approvals(workflow_id)
    artifacts = {
        env.artifact_type: env
        for env in orchestrator.get_artifacts(workflow_id=workflow_id, latest_only=True)
    }

    reasons: list[str] = []
    if run.status != WorkflowStatus.COMPLETED:
        reasons.append(f"workflow status is '{run.status.value}', not 'completed'")
    if pending:
        reasons.append(f"{len(pending)} approval gate(s) remain pending")

    for sid in (
        STAGE_REQUIREMENTS_ANALYSIS,
        STAGE_SOLUTION_ARCHITECTURE,
        STAGE_ENGINEERING_PLANNING,
    ):
        st = stages.get(sid)
        if st is None or st.status != StageStatus.SUCCEEDED:
            reasons.append(f"stage '{sid}' has not succeeded")

    for atype in (
        ARTIFACT_TYPE_REQUIREMENTS,
        ARTIFACT_TYPE_ARCHITECTURE,
        ARTIFACT_TYPE_ENGINEERING_PLAN,
    ):
        env = artifacts.get(atype)
        if env is None:
            reasons.append(f"missing artifact '{atype}'")
        elif env.approval_status != ApprovalStatus.APPROVED.value:
            reasons.append(f"artifact '{atype}' v{env.version} is '{env.approval_status}'")

    plan_ready = False
    plan_env = artifacts.get(ARTIFACT_TYPE_ENGINEERING_PLAN)
    if plan_env is not None:
        try:
            parsed = json.loads(plan_env.content)
            readiness = parsed.get("readiness_report") or {}
            plan_ready = bool(readiness.get("ready_for_developer_execution", False))
            if not plan_ready:
                reasons.append(
                    "engineering_plan.readiness_report.ready_for_developer_execution is False"
                )
        except (json.JSONDecodeError, TypeError, AttributeError):
            reasons.append("engineering_plan payload could not be parsed")

    return {
        "workflow_id": workflow_id,
        "exists": True,
        "workflow_status": run.status.value,
        "phase_5_ready": len(reasons) == 0 and plan_ready,
        "blocking_reasons": reasons,
        "artifacts": {
            atype: {
                "artifact_id": env.artifact_id,
                "version": env.version,
                "approval_status": env.approval_status,
                "producer_agent_id": env.producer_agent_id,
            }
            for atype, env in artifacts.items()
        },
    }


__all__ = [
    "ARTIFACT_TYPE_ARCHITECTURE",
    "ARTIFACT_TYPE_ENGINEERING_PLAN",
    "ARTIFACT_TYPE_REQUIREMENTS",
    "INITIAL_PLANNING_WORKFLOW_ID",
    "INITIAL_PLANNING_WORKFLOW_NAME",
    "STAGE_ENGINEERING_PLANNING",
    "STAGE_REQUIREMENTS_ANALYSIS",
    "STAGE_SOLUTION_ARCHITECTURE",
    "assess_phase5_readiness",
    "build_initial_planning_workflow_definition",
    "create_initial_planning_workflow",
]
