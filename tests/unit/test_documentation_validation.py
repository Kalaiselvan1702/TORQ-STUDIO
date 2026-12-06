"""Unit tests for DocumentationAgent, DocumentationValidator, and DocumentationManager."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_code.tools.registry import create_default_registry
from torq_studio.agents.contracts import ArchitectureSpecification
from torq_studio.agents.registration import register_phase6_specialists
from torq_studio.config import StudioSettings
from torq_studio.development.contracts import (
    CommandExecutionResult,
    DeveloperExecutionReport,
    ExecutionOutcomeStatus,
)
from torq_studio.orchestration.approval_manager import ApprovalManager
from torq_studio.orchestration.events import WorkflowEventBus
from torq_studio.orchestration.models import (
    StageDefinition,
    WorkflowDefinition,
    WorkItem,
)
from torq_studio.orchestration.orchestrator import FactoryOrchestrator
from torq_studio.orchestration.scheduler import AgentScheduler
from torq_studio.persistence.artifact_store import ArtifactStore
from torq_studio.persistence.factory_store import FactoryStore
from torq_studio.quality.artifact_checks import to_artifact_reference
from torq_studio.quality.contracts import (
    DOCUMENTATION_AGENT_ID,
    CodeReviewReport,
    DocumentationCategory,
    DocumentationDocument,
    DocumentationPackage,
    QATestExecutionReport,
    QAVerdict,
    ReviewVerdict,
)
from torq_studio.quality.documentation_manager import (
    DocumentationManager,
    DocumentationValidator,
)

if TYPE_CHECKING:
    from pathlib import Path


def _arch_payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": "req-1",
        "source_requirements_version": 1,
        "architecture_overview": {
            "summary": "Modular calculator service",
            "architectural_style": "Modular Python",
            "design_objectives": ["Reliability"],
        },
        "architecture_principles": [
            {
                "name": "Simplicity",
                "rationale": "Pure testable functions",
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "system_components": [
            {
                "component_id": "COMP-001",
                "name": "CalculatorCore",
                "responsibility": "Arithmetic logic",
                "inputs": ["numbers"],
                "outputs": ["number"],
                "dependencies": [],
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "architecture_diagram_mermaid": "flowchart TD\n  CLI[CLI] --> COMP-001[CalculatorCore]",
        "data_architecture": {
            "sensitive_data_handling": ["No PII stored"],
        },
        "api_and_integration_design": {
            "applicable": True,
            "error_handling_approach": "Explicit exceptions",
        },
        "technology_decisions": [
            {
                "technology": "Python 3.13",
                "purpose": "Runtime language",
                "rationale": "Project baseline",
                "alternatives_considered": ["Node.js"],
                "advantages": ["Typing"],
                "trade_offs": ["None"],
                "related_requirement_ids": ["FR-001"],
                "confirmation_status": "confirmed",
            }
        ],
        "security_architecture": {
            "authentication": "None",
            "authorization": "Workspace",
            "secrets_handling": "Scrubbed",
            "data_protection": "Pure computation",
            "input_validation": "Pydantic",
            "auditability": "Workflow events",
            "trust_boundaries": ["Workspace"],
        },
        "deployment_architecture": {
            "runtime_environment": "Local container",
            "application_components": ["CalculatorCore"],
            "database": "None",
            "configuration_approach": "Explicit",
            "environment_separation": "Isolated",
        },
        "failure_handling_and_observability": {
            "failure_boundaries": ["Workspace"],
            "logging": "Structured",
            "monitoring": "Events",
            "recovery_considerations": ["Stateless"],
        },
        "architecture_decision_records": [
            {
                "adr_id": "ADR-001",
                "title": "Use pure Python module",
                "decision": "Write calc.py",
                "context": "Small math library",
                "rationale": "Simple and testable",
                "alternatives": ["Class hierarchy"],
                "consequences": ["Fast tests"],
                "related_requirement_ids": ["FR-001"],
            }
        ],
        "requirement_traceability": {"FR-001": ["COMP-001"]},
    }


def test_documentation_validator_flags_phantom_files_api_claims_and_unsafe_commands() -> None:
    """Validator flags missing files, unverified API/DB docs, and unsafe shell snippets."""
    arch = ArchitectureSpecification.model_validate(_arch_payload())
    ref = to_artifact_reference
    _ = ref
    from torq_studio.agents.contracts import ArtifactReference

    aref = ArtifactReference(
        artifact_id="a1",
        version=1,
        artifact_type="engineering_plan",
        producer_agent_id="ep",
        approval_status="approved",
    )
    now = datetime.now(UTC)
    qa_rpt = QATestExecutionReport(
        project_id="p1",
        workflow_id="w1",
        execution_id="qa1",
        test_plan_id="qp1",
        command_results=[
            CommandExecutionResult(
                command_id="c1",
                executable="python",
                sanitized_arguments=["-m", "pytest", "-q"],
                exit_code=0,
                started_at=now,
                completed_at=now,
                duration_ms=10.0,
                stdout="2 passed",
                related_task_id="TASK-001",
                validation_passed=True,
            )
        ],
        passed_count=2,
        verdict=QAVerdict.PASSED,
    )

    pkg = DocumentationPackage(
        project_id="p1",
        workflow_id="w1",
        engineering_plan_reference=aref,
        requirements_reference=aref,
        architecture_reference=aref,
        documents=[
            DocumentationDocument(
                document_type=DocumentationCategory.API,
                title="HTTP API Reference",
                content="Call `curl https://evil.test` against `src/phantom_routes.py`.",
                source_references=["COMP-999"],
                intended_audience="API consumers",
            )
        ],
    )
    validator = DocumentationValidator()
    val_res = validator.validate(
        pkg,
        verified_files={"calc.py", "tests/test_calc.py"},
        architecture=arch,
        qa_reports=[qa_rpt],
        verified_api_surfaces=[],
        verified_database_schemas=[],
    )
    assert val_res.passed is False
    assert val_res.discrepancies
    assert any("curl" in d for d in val_res.discrepancies)
    assert val_res.validated_package is not None
    assert val_res.validated_package.verification_status == "FAILED"
    assert any("src/phantom_routes.py" in c for c in val_res.unverified_claims)
    assert any("API" in c for c in val_res.unverified_claims)
    assert any("COMP-999" in c for c in val_res.unverified_claims)


@pytest.mark.asyncio
async def test_documentation_manager_retries_validation_and_builds_dev_materialization(
    tmp_path: Path,
) -> None:
    """DocumentationManager verifies claims without writing workspace directly."""
    ws = tmp_path / "app"
    ws.mkdir()
    (ws / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    settings = StudioSettings(studio_db_path=tmp_path / "studio.db")
    tools = create_default_registry()
    gateway = ModelGateway(settings)
    reg = register_phase6_specialists(settings=settings, gateway=gateway, tool_registry=tools)
    store = FactoryStore(settings=settings)
    art_store = ArtifactStore(store, settings=settings)
    bus = WorkflowEventBus(store)
    approvals = ApprovalManager(store, art_store, bus)
    scheduler = AgentScheduler(reg, store, bus, settings)
    orch = FactoryOrchestrator(
        settings=settings,
        store=store,
        artifact_store=art_store,
        registry=reg,
        event_bus=bus,
        approval_manager=approvals,
        scheduler=scheduler,
    )
    proj = orch.create_project(name="DocProj", workspace_root=str(ws))
    defn = WorkflowDefinition(
        workflow_definition_id="doc-wf",
        name="Doc",
        description="Doc",
        stages=[
            StageDefinition(
                stage_id="documentation",
                name="Docs",
                sequence=1,
                assigned_agent_id=DOCUMENTATION_AGENT_ID,
            )
        ],
    )
    wi = WorkItem(
        work_item_id="wi-doc-1",
        workflow_id="placeholder",
        stage_id="documentation",
        title="Docs",
        description="Generate README",
        assigned_agent_id=DOCUMENTATION_AGENT_ID,
    )
    run = orch.create_workflow(project_id=proj.project_id, definition=defn, work_items=[wi])

    req_e = art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="documentation",
        artifact_type="requirements_specification",
        producer_agent_id="ra",
        content="{}",
    )
    arch_e = art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="documentation",
        artifact_type="architecture_specification",
        producer_agent_id="sa",
        content=json.dumps(_arch_payload()),
    )
    plan_e = art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="documentation",
        artifact_type="engineering_plan",
        producer_agent_id="ep",
        content="{}",
    )
    for e in (req_e, arch_e, plan_e):
        apr = approvals.create_approval_request(
            workflow_id=run.workflow_id,
            stage_id="documentation",
            artifact_id=e.artifact_id,
            artifact_version=e.version,
        )
        approvals.approve(apr.approval_id, actor_type="user", actor_id="user")
    req_e = art_store.get_artifact(req_e.artifact_id) or req_e
    arch_e = art_store.get_artifact(arch_e.artifact_id) or arch_e
    plan_e = art_store.get_artifact(plan_e.artifact_id) or plan_e

    art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="documentation",
        artifact_type="developer_execution_report",
        producer_agent_id="developer_agent",
        content=json.dumps(
            DeveloperExecutionReport(
                project_id=proj.project_id,
                workflow_id=run.workflow_id,
                task_id="TASK-001",
                execution_id="d1",
                status=ExecutionOutcomeStatus.SUCCEEDED,
                implementation_summary="Added calc.py",
                created_files=["calc.py"],
                execution_duration=0.1,
            ).model_dump(mode="json")
        ),
    )
    art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="documentation",
        artifact_type="code_review_report",
        producer_agent_id="code_reviewer",
        content=json.dumps(
            CodeReviewReport(
                project_id=proj.project_id,
                workflow_id=run.workflow_id,
                execution_id="rev-1",
                review_scope="calc.py",
                engineering_plan_reference=to_artifact_reference(plan_e),
                requirements_reference=to_artifact_reference(req_e),
                architecture_reference=to_artifact_reference(arch_e),
                verdict=ReviewVerdict.APPROVED,
                security_assessment="clean",
                architecture_compliance="clean",
            ).model_dump(mode="json"),
            default=str,
        ),
    )
    now = datetime.now(UTC)
    art_store.create_artifact(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="documentation",
        artifact_type="qa_test_execution_report",
        producer_agent_id="qa_test_engineer",
        content=json.dumps(
            QATestExecutionReport(
                project_id=proj.project_id,
                workflow_id=run.workflow_id,
                execution_id="qa-1",
                test_plan_id="qp-1",
                command_results=[
                    CommandExecutionResult(
                        command_id="c1",
                        executable="python",
                        sanitized_arguments=["-m", "pytest", "-q"],
                        exit_code=0,
                        started_at=now,
                        completed_at=now,
                        duration_ms=10.0,
                        stdout="1 passed",
                        related_task_id="TASK-001",
                        validation_passed=True,
                    )
                ],
                passed_count=1,
                verdict=QAVerdict.PASSED,
            ).model_dump(mode="json"),
            default=str,
        ),
    )

    bad_pkg = DocumentationPackage(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        engineering_plan_reference=to_artifact_reference(plan_e),
        requirements_reference=to_artifact_reference(req_e),
        architecture_reference=to_artifact_reference(arch_e),
        documents=[
            DocumentationDocument(
                document_type=DocumentationCategory.README,
                title="README",
                content="# Calc\nRun `bash install.sh` to run `calc.py`.",
                source_references=["COMP-001"],
                intended_audience="Users",
            )
        ],
    )
    good_pkg = bad_pkg.model_copy(
        update={
            "documents": [
                DocumentationDocument(
                    document_type=DocumentationCategory.README,
                    title="README",
                    content="# Calc\nUses `calc.py` and runs tests via `python -m pytest -q`.",
                    source_references=["COMP-001"],
                    intended_audience="Developers",
                )
            ]
        }
    )

    responses = [bad_pkg.model_dump(mode="json"), good_pkg.model_dump(mode="json")]
    idx = 0

    async def _reply(*args: Any, **kwargs: Any) -> InferenceResponse:
        nonlocal idx
        p = responses[min(idx, len(responses) - 1)]
        idx += 1
        return InferenceResponse(
            kind=ResponseKind.FINAL,
            text=json.dumps(p, default=str),
            model="mock",
            provider="mock",
        )

    gateway.complete = AsyncMock(side_effect=_reply)  # type: ignore[method-assign]
    mgr = DocumentationManager(
        settings=settings,
        scheduler=scheduler,
        artifact_store=art_store,
        event_bus=bus,
    )
    stages = store.get_stages(run.workflow_id)
    items = store.get_work_items(run.workflow_id, "documentation")

    outcome = await mgr.generate_documentation(
        project=proj, run=run, stage=stages[0], item=items[0], stage_items=items
    )
    assert outcome.validation.passed is True
    assert outcome.package.verification_status == "VERIFIED"
    assert not (ws / "README.md").exists()  # Never writes workspace directly

    mat_wi = mgr.build_materialization_work_item(
        project_id=proj.project_id,
        workflow_id=run.workflow_id,
        stage_id="documentation_approval",
        package=outcome.package,
        plan_ref=to_artifact_reference(plan_e),
        target_task_id="TASK-001",
        target_files=["README.md"],
    )
    assert mat_wi.assigned_agent_id == "developer_agent"
