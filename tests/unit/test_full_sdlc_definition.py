"""Unit tests for canonical full_sdlc_v1 definition and stage specifications."""

from __future__ import annotations

from torq_studio.orchestration.dependency_resolver import TaskDependencyResolver
from torq_studio.orchestration.models import WorkflowStage
from torq_studio.workflows.contracts import (
    FULL_SDLC_CONTRACT_VERSION,
    FULL_SDLC_WORKFLOW_ID,
    FULL_SDLC_WORKFLOW_NAME,
    STAGE_CODE_REVIEW,
    STAGE_CONDITIONAL_DEBUGGING,
    STAGE_DOCUMENTATION,
    STAGE_DOCUMENTATION_APPROVAL,
    STAGE_ENGINEERING_PLANNING,
    STAGE_FINAL_DELIVERY,
    STAGE_IMPLEMENTATION,
    STAGE_QA_TESTING,
    STAGE_RE_REVIEW_RETEST,
    STAGE_REMEDIATION,
    STAGE_REQUIREMENTS_ANALYSIS,
    STAGE_SOLUTION_ARCHITECTURE,
    build_full_sdlc_workflow_definition,
)


def test_full_sdlc_definition_canonical_shape_and_sequential_contract() -> None:
    sdlc = build_full_sdlc_workflow_definition()
    assert sdlc.workflow_definition_id == FULL_SDLC_WORKFLOW_ID == "full_sdlc_v1"
    assert sdlc.name == FULL_SDLC_WORKFLOW_NAME
    assert sdlc.version == FULL_SDLC_CONTRACT_VERSION
    assert sdlc.max_concurrency == 1

    stage_ids = [s.stage_id for s in sdlc.stages]
    assert stage_ids == [
        STAGE_REQUIREMENTS_ANALYSIS,
        STAGE_SOLUTION_ARCHITECTURE,
        STAGE_ENGINEERING_PLANNING,
        STAGE_IMPLEMENTATION,
        STAGE_CODE_REVIEW,
        STAGE_QA_TESTING,
        STAGE_CONDITIONAL_DEBUGGING,
        STAGE_REMEDIATION,
        STAGE_RE_REVIEW_RETEST,
        STAGE_DOCUMENTATION,
        STAGE_DOCUMENTATION_APPROVAL,
        STAGE_FINAL_DELIVERY,
    ]
    assert [s.sequence for s in sdlc.stages] == list(range(1, 13))


def test_full_sdlc_definition_approval_gates_and_conditional_flags() -> None:
    sdlc = build_full_sdlc_workflow_definition()
    by_id = {s.stage_id: s for s in sdlc.stages}

    for gated in (
        STAGE_REQUIREMENTS_ANALYSIS,
        STAGE_SOLUTION_ARCHITECTURE,
        STAGE_ENGINEERING_PLANNING,
        STAGE_DOCUMENTATION_APPROVAL,
    ):
        assert by_id[gated].requires_human_approval is True

    for cond in (STAGE_CONDITIONAL_DEBUGGING, STAGE_REMEDIATION, STAGE_RE_REVIEW_RETEST):
        assert by_id[cond].conditional is True

    wf_def = sdlc.to_workflow_definition()
    stages = [
        WorkflowStage(
            stage_id=sd.stage_id,
            workflow_id="wf-dag-check",
            name=sd.name,
            description=sd.description,
            sequence=sd.sequence,
            assigned_agent_id=sd.assigned_agent_id,
            depends_on=list(sd.depends_on),
            requires_approval=sd.requires_approval,
        )
        for sd in wf_def.stages
    ]
    ordered = TaskDependencyResolver.validate_and_order_stages(stages)
    assert [s.stage_id for s in ordered] == [s.stage_id for s in wf_def.stages]
