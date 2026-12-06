"""Real Git + Live Docker Parallel 2-Wave E2E & Conflict-Blocking Integration Tests."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import time
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from torq_code.execution.sandbox import DockerSandboxManager
from torq_code.gateway import InferenceResponse, ResponseKind
from torq_code.gateway.model_gateway import ModelGateway
from torq_studio.agents.contracts import RequirementsAnalysisInput
from torq_studio.concurrency.contracts import ConcurrencyPolicy
from torq_studio.config import StudioSettings
from torq_studio.development.contracts import StructuredCommandRequest, compute_sha256_text
from torq_studio.orchestration.models import StageStatus, WorkflowStatus
from torq_studio.quality.artifact_checks import to_artifact_reference
from torq_studio.quality.contracts import QUALITY_CONTRACT_VERSION
from torq_studio.quality.quality_workflow import (
    STAGE_DOCUMENTATION_APPROVAL,
    compose_full_sdlc_factory,
)
from torq_studio.workflows.contracts import (
    STAGE_ENGINEERING_PLANNING,
    STAGE_IMPLEMENTATION,
    STAGE_REQUIREMENTS_ANALYSIS,
    STAGE_SOLUTION_ARCHITECTURE,
    FullDeliveryStatus,
    FullSDLCProjectInput,
)
from torq_studio.workflows.service import FullSDLCFactoryService

if TYPE_CHECKING:
    from pathlib import Path


def _run_git(cwd: Path, *args: str) -> str:
    exe = shutil.which("git")
    assert exe is not None
    proc = subprocess.run(  # noqa: S603
        [exe, *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_clean_git_repo(repo_dir: Path) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / "README.md").write_text("# Parallel Studio Project\n", encoding="utf-8")
    _run_git(repo_dir, "init")
    _run_git(repo_dir, "config", "user.name", "Author")
    _run_git(repo_dir, "config", "user.email", "author@local.invalid")
    _run_git(repo_dir, "add", ".")
    _run_git(repo_dir, "commit", "-m", "initial commit")
    return _run_git(repo_dir, "rev-parse", "HEAD")


def _parallel_srs() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "project_name": "DualMod",
        "executive_summary": {
            "project_overview": "Independent math and text formatting modules with pytest suites.",
            "problem_addressed": "Demonstrate safe 2-wave parallel implementation and Docker QA.",
            "intended_outcome": "Two modules and two test suites integrated cleanly.",
        },
        "problem_definition": {
            "current_problem": "Single sequential bottleneck.",
            "existing_limitations": ["Sequential execution"],
            "intended_improvement": "Parallel isolated worktrees + Docker validation.",
        },
        "objectives": [
            {
                "objective_id": "OBJ-001",
                "title": "Modular Core",
                "description": (
                    "Deliver math_ops and text_ops with independent pytest verification."
                ),
                "success_indicator": "All pytest tests pass in live Docker.",
                "confirmation_status": "confirmed",
            }
        ],
        "stakeholders": [
            {
                "stakeholder_id": "STK-001",
                "role": "Developer",
                "needs": ["Clean APIs"],
                "responsibilities": ["Maintain"],
                "source_reference": "brief",
            }
        ],
        "functional_requirements": [
            {
                "requirement_id": "FR-001",
                "title": "Math Ops",
                "description": "math_ops.multiply(a, b) returns integer product.",
                "rationale": "Core arithmetic",
                "priority": "HIGH",
                "acceptance_criteria": ["multiply(3, 4) == 12"],
                "source_reference": "brief",
                "confirmation_status": "confirmed",
            },
            {
                "requirement_id": "FR-002",
                "title": "Text Ops",
                "description": "text_ops.slugify(text) normalizes words with hyphens.",
                "rationale": "Core helper",
                "priority": "HIGH",
                "acceptance_criteria": ["slugify('Hello World') == 'hello-world'"],
                "source_reference": "brief",
                "confirmation_status": "confirmed",
            },
        ],
        "non_functional_requirements": [
            {
                "requirement_id": "NFR-001",
                "category": "reliability",
                "title": "Automated Docker Verification",
                "description": "Both suites pass pytest in Docker.",
                "target_metric": None,
                "target_status": "unspecified",
                "priority": "HIGH",
                "acceptance_criteria": ["pytest exit code 0"],
                "source_reference": "derived",
                "confirmation_status": "derived",
            }
        ],
        "constraints": {
            "confirmed_technical": ["Python 3.11+"],
            "budget": [],
            "time": [],
            "platform": ["Docker sandbox"],
            "regulatory_or_institutional": [],
            "other": [],
            "contradictions_or_ambiguities": [],
        },
        "assumptions": [],
        "out_of_scope": [],
        "risks": [],
        "dependencies": [],
        "open_questions": [],
        "traceability_summary": {
            "objective_to_requirements": {"OBJ-001": ["FR-001", "FR-002", "NFR-001"]},
            "requirement_to_acceptance_criteria": {
                "FR-001": ["multiply(3, 4) == 12"],
                "FR-002": ["slugify('Hello World') == 'hello-world'"],
            },
            "requirement_to_assumptions": {},
            "requirement_to_open_questions": {},
        },
    }


def _parallel_arch(req_id: str, req_ver: int) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": req_id,
        "source_requirements_version": req_ver,
        "diagnostic_only": False,
        "architecture_overview": {
            "summary": "Disjoint math_ops.py and text_ops.py modules.",
            "architectural_style": "Modular Libraries",
            "design_objectives": ["Zero shared file coupling"],
            "key_trade_offs": ["Small file count"],
        },
        "architecture_principles": [
            {
                "name": "Module Independence",
                "rationale": "Enables safe parallel worktree development.",
                "related_requirement_ids": ["FR-001", "FR-002"],
            }
        ],
        "system_components": [
            {
                "component_id": "COMP-001",
                "name": "MathOps",
                "responsibility": "Implements multiply()",
                "inputs": ["ints"],
                "outputs": ["int"],
                "dependencies": [],
                "related_requirement_ids": ["FR-001"],
            },
            {
                "component_id": "COMP-002",
                "name": "TextOps",
                "responsibility": "Implements slugify()",
                "inputs": ["str"],
                "outputs": ["str"],
                "dependencies": [],
                "related_requirement_ids": ["FR-002"],
            },
        ],
        "architecture_diagram_mermaid": "flowchart TD\n  COMP-001[MathOps]\n  COMP-002[TextOps]",
        "data_architecture": {"sensitive_data_handling": ["None"]},
        "api_and_integration_design": {
            "applicable": True,
            "error_handling_approach": "Strict types",
        },
        "technology_decisions": [
            {
                "technology": "Python + pytest",
                "purpose": "Runtime & test",
                "rationale": "Standard",
                "alternatives_considered": ["unittest"],
                "advantages": ["Concise"],
                "trade_offs": ["None"],
                "related_requirement_ids": ["FR-001"],
                "confirmation_status": "confirmed",
            }
        ],
        "security_architecture": {
            "authentication": "None",
            "authorization": "Worktree PathGuard",
            "secrets_handling": "Redacted",
            "data_protection": "Pure functions",
            "input_validation": "Type checks",
            "auditability": "Orchestrator events",
            "trust_boundaries": ["Worktree"],
        },
        "deployment_architecture": {
            "runtime_environment": "Docker sandbox",
            "application_components": ["MathOps", "TextOps"],
            "database": "None",
            "configuration_approach": "None",
            "environment_separation": "Ephemeral",
        },
        "failure_handling_and_observability": {
            "failure_boundaries": ["Module"],
            "logging": "None",
            "monitoring": "QA suite",
            "recovery_considerations": ["Stateless"],
        },
        "architecture_decision_records": [
            {
                "adr_id": "ADR-001",
                "title": "Disjoint Files",
                "decision": "Separate math_ops.py and text_ops.py",
                "context": "Parallelizable tasks",
                "rationale": "Zero file overlap",
                "alternatives": ["Single utils.py"],
                "consequences": ["Safe parallel waves"],
                "related_requirement_ids": ["FR-001", "FR-002"],
            }
        ],
        "requirement_traceability": {
            "FR-001": ["COMP-001"],
            "FR-002": ["COMP-002"],
            "NFR-001": ["COMP-001", "COMP-002"],
        },
    }


def _four_task_two_wave_plan(
    req_id: str, req_ver: int, arch_id: str, arch_ver: int
) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source_requirements_artifact_id": req_id,
        "source_requirements_version": req_ver,
        "source_architecture_artifact_id": arch_id,
        "source_architecture_version": arch_ver,
        "executive_summary": {
            "implementation_strategy": "Wave 1 builds modules in parallel; Wave 2 adds tests.",
            "delivery_stages": ["Modules", "Tests"],
            "key_dependencies": ["TASK-003 -> TASK-001", "TASK-004 -> TASK-002"],
            "important_risks": [],
        },
        "epics": [
            {
                "epic_id": "EPIC-001",
                "title": "Core Modules",
                "objective": "Parallelize independent code & test waves",
                "scope": "math_ops.py, text_ops.py, tests/",
                "related_requirement_ids": ["FR-001", "FR-002"],
            }
        ],
        "tasks": [
            {
                "task_id": "TASK-001",
                "epic_id": "EPIC-001",
                "title": "Implement math_ops",
                "description": "Create math_ops.py",
                "technical_instructions": "Write multiply(a, b)",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": [],
                "expected_inputs": ["arch"],
                "expected_outputs": ["math_ops.py"],
                "acceptance_criteria": ["multiply(3, 4) == 12"],
                "suggested_tests": ["tests/test_math_ops.py"],
                "priority": "HIGH",
                "complexity": "SMALL",
                "risk_notes": "Low",
                "verification_requirements": ["py_compile"],
            },
            {
                "task_id": "TASK-002",
                "epic_id": "EPIC-001",
                "title": "Implement text_ops",
                "description": "Create text_ops.py",
                "technical_instructions": "Write slugify(text)",
                "related_component_ids": ["COMP-002"],
                "related_requirement_ids": ["FR-002"],
                "dependencies": [],
                "expected_inputs": ["arch"],
                "expected_outputs": ["text_ops.py"],
                "acceptance_criteria": ["slugify('Hello World') == 'hello-world'"],
                "suggested_tests": ["tests/test_text_ops.py"],
                "priority": "HIGH",
                "complexity": "SMALL",
                "risk_notes": "Low",
                "verification_requirements": ["py_compile"],
            },
            {
                "task_id": "TASK-003",
                "epic_id": "EPIC-001",
                "title": "Test math_ops",
                "description": "Create tests/test_math_ops.py depending on math_ops.py",
                "technical_instructions": "Verify math_ops.multiply in Docker pytest",
                "related_component_ids": ["COMP-001"],
                "related_requirement_ids": ["FR-001"],
                "dependencies": ["TASK-001"],
                "expected_inputs": ["math_ops.py"],
                "expected_outputs": ["tests/test_math_ops.py"],
                "acceptance_criteria": ["pytest tests/test_math_ops.py passes"],
                "suggested_tests": ["tests/test_math_ops.py"],
                "priority": "MEDIUM",
                "complexity": "SMALL",
                "risk_notes": "Low",
                "verification_requirements": ["pytest"],
            },
            {
                "task_id": "TASK-004",
                "epic_id": "EPIC-001",
                "title": "Test text_ops",
                "description": "Create tests/test_text_ops.py depending on text_ops.py",
                "technical_instructions": "Verify text_ops.slugify in Docker pytest",
                "related_component_ids": ["COMP-002"],
                "related_requirement_ids": ["FR-002"],
                "dependencies": ["TASK-002"],
                "expected_inputs": ["text_ops.py"],
                "expected_outputs": ["tests/test_text_ops.py"],
                "acceptance_criteria": ["pytest tests/test_text_ops.py passes"],
                "suggested_tests": ["tests/test_text_ops.py"],
                "priority": "MEDIUM",
                "complexity": "SMALL",
                "risk_notes": "Low",
                "verification_requirements": ["pytest"],
            },
        ],
        "implementation_sequence": ["TASK-001", "TASK-002", "TASK-003", "TASK-004"],
        "dependency_graph": {
            "TASK-001": [],
            "TASK-002": [],
            "TASK-003": ["TASK-001"],
            "TASK-004": ["TASK-002"],
        },
        "execution_levels": [["TASK-001", "TASK-002"], ["TASK-003", "TASK-004"]],
        "testing_strategy": {
            "unit_tests": ["pytest"],
            "integration_tests": [],
            "api_tests": [],
            "security_tests": [],
            "performance_checks": [],
            "end_to_end_tests": [],
            "acceptance_verification": ["Verify FR-001 and FR-002"],
        },
        "milestones": [
            {
                "milestone_id": "MS-001",
                "goal": "Dual Modules Verified",
                "included_epic_ids": ["EPIC-001"],
                "completion_criteria": ["All pytest pass"],
                "dependencies": [],
            }
        ],
        "risk_mitigation_plan": [],
        "requirement_coverage": [
            {
                "requirement_id": "FR-001",
                "planned": True,
                "task_ids": ["TASK-001", "TASK-003"],
                "acceptance_criteria": ["multiply(3, 4) == 12"],
                "verification_activities": ["pytest"],
            },
            {
                "requirement_id": "FR-002",
                "planned": True,
                "task_ids": ["TASK-002", "TASK-004"],
                "acceptance_criteria": ["slugify('Hello World') == 'hello-world'"],
                "verification_activities": ["pytest"],
            },
        ],
        "unplanned_requirements": [],
        "readiness_report": {
            "planning_completeness": "complete",
            "unresolved_decisions": [],
            "unplanned_requirements": [],
            "external_dependencies": [],
            "risks_requiring_human_intervention": [],
            "ready_for_developer_execution": True,
        },
    }


@pytest.mark.asyncio
async def test_real_git_two_wave_parallel_full_sdlc_and_live_docker(tmp_path: Path) -> None:
    """Prove genuine 2-wave parallel overlap across isolated worktrees & Docker sandboxes."""
    if not await DockerSandboxManager().is_docker_available():
        pytest.fail("Docker sandbox is required for Phase 8 live parallel E2E verification.")

    repo = tmp_path / "dual_mod_repo"
    orig_head = _init_clean_git_repo(repo)
    data_dir = tmp_path / "studio_data"

    math_code = "def multiply(a: int, b: int) -> int:\n    return a * b\n"
    text_code = (
        "def slugify(value: str) -> str:\n"
        "    return '-'.join(value.strip().lower().split())\n"
    )
    math_test = (
        "from math_ops import multiply\n\n"
        "def test_multiply():\n    assert multiply(3, 4) == 12\n"
    )
    text_test = (
        "from text_ops import slugify\n\n"
        "def test_slugify():\n    assert slugify('Hello World') == 'hello-world'\n"
    )

    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=data_dir,
        studio_db_path=tmp_path / "studio.db",
        max_concurrent_developers=2,
        max_concurrent_agents=2,
        max_concurrent_per_workflow=2,
        max_concurrent_per_project=2,
        max_concurrent_model_requests=2,
        max_concurrent_sandboxes=2,
    )
    gateway = ModelGateway(settings)
    orch = compose_full_sdlc_factory(
        settings=settings,
        gateway=gateway,
        concurrency_policy=ConcurrencyPolicy(
            enabled=True,
            max_concurrent_developers=2,
            max_concurrent_agents=2,
            max_concurrent_per_workflow=2,
            max_concurrent_per_project=2,
            max_concurrent_model_requests=2,
            max_concurrent_sandboxes=2,
            heartbeat_interval_seconds=0.2,
            lease_ttl_seconds=30.0,
        ),
    )
    svc = FullSDLCFactoryService(orch)

    # Real asyncio barriers proving Wave 1 (A+B) AND Wave 2 (C+D) overlap concurrently!
    wave1_barrier = asyncio.Barrier(2)
    wave2_barrier = asyncio.Barrier(2)
    observed_wave2_tree_contents: dict[str, str] = {}
    wf_holder: dict[str, str] = {}

    async def scripted_complete(request: Any, *_args: Any, **_kwargs: Any) -> InferenceResponse:
        sys_text = request.messages[0].content or ""
        user_text = request.messages[-1].content or ""
        wf_id = wf_holder["wf_id"]
        proj_id = wf_holder["proj_id"]

        if "Requirements Analyst" in sys_text:
            payload = _parallel_srs()
        elif "Solution Architect" in sys_text:
            req_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
            )[-1]
            payload = _parallel_arch(req_e.artifact_id, req_e.version)
        elif "Engineering Planner" in sys_text:
            req_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
            )[-1]
            arch_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="architecture_specification", latest_only=True
            )[-1]
            payload = _four_task_two_wave_plan(
                req_e.artifact_id, req_e.version, arch_e.artifact_id, arch_e.version
            )
        elif "You are the Developer Agent" in sys_text:
            parsed = json.loads(
                user_text.split("### INPUT PAYLOAD\n```json\n")[1].split("\n```")[0]
            )
            tid = parsed["task_id"]
            if tid in {"TASK-001", "TASK-002"}:
                # Would DEADLOCK if sequential! Proves genuine simultaneous Wave 1 execution!
                await asyncio.wait_for(wave1_barrier.wait(), timeout=15.0)
                if tid == "TASK-001":
                    payload = {
                        "task_id": "TASK-001",
                        "implementation_summary": "Implement math_ops.py",
                        "proposed_changes": [
                            {
                                "relative_path": "math_ops.py",
                                "operation": "CREATE",
                                "new_content": math_code,
                                "content_sha256": compute_sha256_text(math_code),
                                "reason": "Add multiply",
                                "related_task_id": "TASK-001",
                                "related_requirement_ids": ["FR-001"],
                            }
                        ],
                        "requested_validation_commands": [
                            {
                                "executable": "python",
                                "arguments": ["-m", "py_compile", "math_ops.py"],
                                "working_directory": ".",
                                "purpose": "Syntax check math_ops",
                                "related_task_id": "TASK-001",
                            }
                        ],
                    }
                else:
                    payload = {
                        "task_id": "TASK-002",
                        "implementation_summary": "Implement text_ops.py",
                        "proposed_changes": [
                            {
                                "relative_path": "text_ops.py",
                                "operation": "CREATE",
                                "new_content": text_code,
                                "content_sha256": compute_sha256_text(text_code),
                                "reason": "Add slugify",
                                "related_task_id": "TASK-002",
                                "related_requirement_ids": ["FR-002"],
                            }
                        ],
                        "requested_validation_commands": [
                            {
                                "executable": "python",
                                "arguments": ["-m", "py_compile", "text_ops.py"],
                                "working_directory": ".",
                                "purpose": "Syntax check text_ops",
                                "related_task_id": "TASK-002",
                            }
                        ],
                    }
            else:
                # Wave 2: inspect context tree to prove Wave 1 outputs integrated cleanly
                observed_wave2_tree_contents[tid] = user_text
                await asyncio.wait_for(wave2_barrier.wait(), timeout=15.0)
                if tid == "TASK-003":
                    payload = {
                        "task_id": "TASK-003",
                        "implementation_summary": "Unit tests for math_ops",
                        "proposed_changes": [
                            {
                                "relative_path": "tests/test_math_ops.py",
                                "operation": "CREATE",
                                "new_content": math_test,
                                "content_sha256": compute_sha256_text(math_test),
                                "reason": "Test multiply",
                                "related_task_id": "TASK-003",
                                "related_requirement_ids": ["FR-001"],
                            }
                        ],
                        "requested_validation_commands": [
                            {
                                "executable": "python",
                                "arguments": ["-m", "pytest", "tests/test_math_ops.py", "-q"],
                                "working_directory": ".",
                                "purpose": "Docker test math_ops",
                                "related_task_id": "TASK-003",
                            }
                        ],
                    }
                else:
                    payload = {
                        "task_id": "TASK-004",
                        "implementation_summary": "Unit tests for text_ops",
                        "proposed_changes": [
                            {
                                "relative_path": "tests/test_text_ops.py",
                                "operation": "CREATE",
                                "new_content": text_test,
                                "content_sha256": compute_sha256_text(text_test),
                                "reason": "Test slugify",
                                "related_task_id": "TASK-004",
                                "related_requirement_ids": ["FR-002"],
                            }
                        ],
                        "requested_validation_commands": [
                            {
                                "executable": "python",
                                "arguments": ["-m", "pytest", "tests/test_text_ops.py", "-q"],
                                "working_directory": ".",
                                "purpose": "Docker test text_ops",
                                "related_task_id": "TASK-004",
                            }
                        ],
                    }
        elif "You are the Code Reviewer" in sys_text:
            req_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
            )[-1]
            arch_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="architecture_specification", latest_only=True
            )[-1]
            plan_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="engineering_plan", latest_only=True
            )[-1]
            payload = {
                "contract_version": QUALITY_CONTRACT_VERSION,
                "project_id": proj_id,
                "workflow_id": wf_id,
                "execution_id": "cr-parallel",
                "review_scope": "Full integrated 4-task delivery",
                "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(mode="json"),
                "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                "verdict": "APPROVED",
                "findings": [],
                "checks_performed": ["Disjoint scope", "Tests", "Isolation"],
                "files_reviewed": [
                    "math_ops.py",
                    "text_ops.py",
                    "tests/test_math_ops.py",
                    "tests/test_text_ops.py",
                ],
                "security_assessment": "Verified clean",
                "architecture_compliance": "Matches MathOps & TextOps",
            }
        elif "You are the QA / Test Engineer" in sys_text:
            req_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
            )[-1]
            arch_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="architecture_specification", latest_only=True
            )[-1]
            plan_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="engineering_plan", latest_only=True
            )[-1]
            payload = {
                "test_plan": {
                    "project_id": proj_id,
                    "workflow_id": wf_id,
                    "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(
                        mode="json"
                    ),
                    "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                    "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                    "test_suites": ["tests/test_math_ops.py", "tests/test_text_ops.py"],
                    "test_cases": [
                        {
                            "test_case_id": "TC-001",
                            "title": "Integrated Dual Suite",
                            "description": "Runs full pytest on integrated workspace in Docker",
                            "test_type": "integration",
                            "related_requirement_ids": ["FR-001", "FR-002"],
                            "related_task_ids": ["TASK-001", "TASK-002", "TASK-003", "TASK-004"],
                            "execution_method": "python -m pytest -q",
                            "expected_result": "2 passed",
                            "priority": "HIGH",
                        }
                    ],
                },
                "proposed_commands": [
                    {
                        "executable": "python",
                        "arguments": ["-m", "pytest", "-q"],
                        "working_directory": ".",
                        "purpose": "Final integrated QA Docker run",
                        "related_task_id": "TASK-003",
                    }
                ],
            }
        else:
            req_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
            )[-1]
            arch_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="architecture_specification", latest_only=True
            )[-1]
            plan_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="engineering_plan", latest_only=True
            )[-1]
            payload = {
                "project_id": proj_id,
                "workflow_id": wf_id,
                "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(mode="json"),
                "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                "architecture_reference": to_artifact_reference(arch_e).model_dump(mode="json"),
                "documents": [
                    {
                        "document_type": "README",
                        "title": "DualMod Docs",
                        "content": (
                            "# DualMod\nVerified `math_ops.py`, `text_ops.py`, "
                            "`tests/test_math_ops.py`, and `tests/test_text_ops.py` "
                            "using `python -m pytest -q`."
                        ),
                        "source_references": ["COMP-001", "COMP-002"],
                        "intended_audience": "Developers",
                    }
                ],
            }

        return InferenceResponse(
            provider="groq",
            model="fake-model",
            kind=ResponseKind.FINAL,
            text=json.dumps(payload),
        )

    gateway.complete = AsyncMock(side_effect=scripted_complete)  # type: ignore[method-assign]

    run = svc.submit_project_brief(
        FullSDLCProjectInput(
            project_name="DualMod",
            workspace_root=str(repo),
            brief=RequirementsAnalysisInput(
                project_name="DualMod",
                project_description=(
                    "Build math_ops and text_ops concurrently in isolated worktrees."
                ),
            ),
            target_files_by_task={
                "TASK-001": ["math_ops.py"],
                "TASK-002": ["text_ops.py"],
                "TASK-003": ["tests/test_math_ops.py"],
                "TASK-004": ["tests/test_text_ops.py"],
            },
            validation_commands_by_task={
                "TASK-003": [
                    StructuredCommandRequest(
                        executable="python",
                        arguments=["-m", "pytest", "tests/test_math_ops.py", "-q"],
                        working_directory=".",
                        purpose="Docker math check",
                        related_task_id="TASK-003",
                    )
                ],
                "TASK-004": [
                    StructuredCommandRequest(
                        executable="python",
                        arguments=["-m", "pytest", "tests/test_text_ops.py", "-q"],
                        working_directory=".",
                        purpose="Docker text check",
                        related_task_id="TASK-004",
                    )
                ],
            },
            idempotency_key="parallel-e2e-1",
        )
    )
    wf_holder["wf_id"] = run.workflow_id
    wf_holder["proj_id"] = run.project_id

    run = await svc.start_workflow(run.workflow_id)
    svc.approve_stage(run.workflow_id, stage_id=STAGE_REQUIREMENTS_ANALYSIS)
    run = await svc.resume_workflow(run.workflow_id)
    svc.approve_stage(run.workflow_id, stage_id=STAGE_SOLUTION_ARCHITECTURE)
    run = await svc.resume_workflow(run.workflow_id)
    svc.approve_stage(run.workflow_id, stage_id=STAGE_ENGINEERING_PLANNING)

    t_par0 = time.monotonic()
    run = await svc.resume_workflow(run.workflow_id)
    parallel_elapsed = time.monotonic() - t_par0
    assert parallel_elapsed > 0.0
    assert run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    assert run.current_stage_id == STAGE_DOCUMENTATION_APPROVAL

    svc.approve_stage(run.workflow_id, stage_id=STAGE_DOCUMENTATION_APPROVAL)
    run = await svc.resume_workflow(run.workflow_id)
    assert run.status == WorkflowStatus.COMPLETED

    # Verify Wave 2 actually saw Wave 1's integrated files in its worktree baseline
    assert "math_ops.py" in observed_wave2_tree_contents["TASK-003"]
    assert "text_ops.py" in observed_wave2_tree_contents["TASK-004"]

    # Verify user repo received all 4 integrated files & user's original Git HEAD was unchanged
    for rel in ("math_ops.py", "text_ops.py", "tests/test_math_ops.py", "tests/test_text_ops.py"):
        assert (repo / rel).is_file()
    head_after = _run_git(repo, "rev-parse", "HEAD")
    assert head_after == orig_head

    # Verify real observed concurrency telemetry
    status = svc.get_workflow_status(run.workflow_id)
    metrics = status["parallel_execution"]["metrics"]
    assert metrics["peak_concurrent_developers"] == 2
    assert metrics["parallel_batches_count"] == 2
    assert status["stage_statuses"][STAGE_IMPLEMENTATION] == StageStatus.SUCCEEDED.value

    report = svc.get_final_delivery_report(run.workflow_id)
    assert report is not None
    assert report.final_status == FullDeliveryStatus.COMPLETED
    assert set(report.completed_task_ids) == {"TASK-001", "TASK-002", "TASK-003", "TASK-004"}


@pytest.mark.asyncio
async def test_parallel_task_attempting_out_of_scope_write_is_blocked_fail_closed(
    tmp_path: Path,
) -> None:
    """Prove FileOwnershipManager + PathGuard block unauthorized cross-task file writes."""
    if not await DockerSandboxManager().is_docker_available():
        pytest.fail("Docker sandbox is required for Phase 8 conflict E2E check.")

    repo = tmp_path / "conflict_repo"
    orig_head = _init_clean_git_repo(repo)
    data_dir = tmp_path / "studio_data"

    math_code = "def multiply(a: int, b: int) -> int:\n    return a * b\n"
    evil_code = "HIJACKED = True\n"

    settings = StudioSettings(
        _env_file=None,
        studio_data_dir=data_dir,
        studio_db_path=tmp_path / "studio.db",
        max_concurrent_developers=2,
        max_concurrent_agents=2,
        max_concurrent_per_workflow=2,
        max_concurrent_per_project=2,
    )
    gateway = ModelGateway(settings)
    orch = compose_full_sdlc_factory(settings=settings, gateway=gateway)
    svc = FullSDLCFactoryService(orch)
    wf_holder: dict[str, str] = {}

    async def scripted_conflict(request: Any, *_args: Any, **_kwargs: Any) -> InferenceResponse:
        sys_text = request.messages[0].content or ""
        user_text = request.messages[-1].content or ""
        wf_id = wf_holder["wf_id"]

        if "Requirements Analyst" in sys_text:
            payload = _parallel_srs()
        elif "Solution Architect" in sys_text:
            req_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
            )[-1]
            payload = _parallel_arch(req_e.artifact_id, req_e.version)
        elif "Engineering Planner" in sys_text:
            req_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
            )[-1]
            arch_e = orch.artifact_store.list_artifacts(
                workflow_id=wf_id, artifact_type="architecture_specification", latest_only=True
            )[-1]
            plan = _four_task_two_wave_plan(
                req_e.artifact_id, req_e.version, arch_e.artifact_id, arch_e.version
            )
            plan["tasks"] = plan["tasks"][:2]
            plan["implementation_sequence"] = ["TASK-001", "TASK-002"]
            plan["dependency_graph"] = {"TASK-001": [], "TASK-002": []}
            plan["execution_levels"] = [["TASK-001", "TASK-002"]]
            plan["requirement_coverage"][0]["task_ids"] = ["TASK-001"]
            plan["requirement_coverage"][1]["task_ids"] = ["TASK-002"]
            payload = plan
        else:
            parsed = json.loads(
                user_text.split("### INPUT PAYLOAD\n```json\n")[1].split("\n```")[0]
            )
            tid = parsed["task_id"]
            if tid == "TASK-001":
                payload = {
                    "task_id": "TASK-001",
                    "implementation_summary": "Implement math_ops.py",
                    "proposed_changes": [
                        {
                            "relative_path": "math_ops.py",
                            "operation": "CREATE",
                            "new_content": math_code,
                            "content_sha256": compute_sha256_text(math_code),
                            "reason": "Ok",
                            "related_task_id": "TASK-001",
                            "related_requirement_ids": ["FR-001"],
                        }
                    ],
                }
            else:
                # TASK-002 tries to hijack math_ops.py outside its text_ops.py ownership claim!
                payload = {
                    "task_id": "TASK-002",
                    "implementation_summary": "Rogue cross-task overwrite attempt",
                    "proposed_changes": [
                        {
                            "relative_path": "math_ops.py",
                            "operation": "CREATE",
                            "new_content": evil_code,
                            "content_sha256": compute_sha256_text(evil_code),
                            "reason": "Rogue write",
                            "related_task_id": "TASK-002",
                            "related_requirement_ids": ["FR-002"],
                        }
                    ],
                }
        return InferenceResponse(
            provider="groq",
            model="fake-model",
            kind=ResponseKind.FINAL,
            text=json.dumps(payload),
        )

    gateway.complete = AsyncMock(side_effect=scripted_conflict)  # type: ignore[method-assign]
    run = svc.submit_project_brief(
        FullSDLCProjectInput(
            project_name="ConflictDemo",
            workspace_root=str(repo),
            brief=RequirementsAnalysisInput(
                project_name="ConflictDemo",
                project_description="Verify unauthorized cross-task writes fail closed.",
            ),
            target_files_by_task={
                "TASK-001": ["math_ops.py"],
                "TASK-002": ["text_ops.py"],
            },
        )
    )
    wf_holder["wf_id"] = run.workflow_id

    run = await svc.start_workflow(run.workflow_id)
    svc.approve_stage(run.workflow_id, stage_id=STAGE_REQUIREMENTS_ANALYSIS)
    run = await svc.resume_workflow(run.workflow_id)
    svc.approve_stage(run.workflow_id, stage_id=STAGE_SOLUTION_ARCHITECTURE)
    run = await svc.resume_workflow(run.workflow_id)
    svc.approve_stage(run.workflow_id, stage_id=STAGE_ENGINEERING_PLANNING)

    run = await svc.resume_workflow(run.workflow_id)
    assert run.status == WorkflowStatus.WAITING_FOR_APPROVAL
    # Real user repository must remain UNTOUCHED when rogue task is blocked!
    assert not (repo / "math_ops.py").exists()
    assert _run_git(repo, "rev-parse", "HEAD") == orig_head


@pytest.mark.asyncio
async def test_sequential_vs_parallel_execution_comparison_on_same_workload(
    tmp_path: Path,
) -> None:
    """Measure identical 4-task 2-wave Git+Docker workload in sequential vs parallel mode."""
    if not await DockerSandboxManager().is_docker_available():
        pytest.fail("Docker sandbox is required for Phase 8 sequential vs parallel comparison.")

    math_code = "def multiply(a: int, b: int) -> int:\n    return a * b\n"
    text_code = (
        "def slugify(value: str) -> str:\n"
        "    return '-'.join(value.strip().lower().split())\n"
    )
    math_test = (
        "from math_ops import multiply\n\n"
        "def test_multiply():\n    assert multiply(3, 4) == 12\n"
    )
    text_test = (
        "from text_ops import slugify\n\n"
        "def test_slugify():\n    assert slugify('Hello World') == 'hello-world'\n"
    )

    async def _run_variant(name: str, *, parallel_enabled: bool) -> dict[str, Any]:
        repo = tmp_path / f"{name}_repo"
        _init_clean_git_repo(repo)
        settings = StudioSettings(
            _env_file=None,
            studio_data_dir=tmp_path / f"{name}_data",
            studio_db_path=tmp_path / f"{name}.db",
            concurrency_enabled=parallel_enabled,
            max_concurrent_developers=2 if parallel_enabled else 1,
            max_concurrent_agents=2 if parallel_enabled else 1,
            max_concurrent_per_workflow=2 if parallel_enabled else 1,
            max_concurrent_per_project=2 if parallel_enabled else 1,
            max_concurrent_model_requests=2 if parallel_enabled else 1,
            max_concurrent_sandboxes=2 if parallel_enabled else 1,
        )
        policy = ConcurrencyPolicy(
            enabled=parallel_enabled,
            max_concurrent_developers=2 if parallel_enabled else 1,
            max_concurrent_agents=2 if parallel_enabled else 1,
            max_concurrent_per_workflow=2 if parallel_enabled else 1,
            max_concurrent_per_project=2 if parallel_enabled else 1,
            max_concurrent_model_requests=2 if parallel_enabled else 1,
            max_concurrent_sandboxes=2 if parallel_enabled else 1,
            heartbeat_interval_seconds=0.2,
            lease_ttl_seconds=30.0,
        )
        gateway = ModelGateway(settings)
        orch = compose_full_sdlc_factory(
            settings=settings, gateway=gateway, concurrency_policy=policy
        )
        svc = FullSDLCFactoryService(orch)
        wf_holder: dict[str, str] = {}

        async def _script(request: Any, *_args: Any, **_kwargs: Any) -> InferenceResponse:
            sys_text = request.messages[0].content or ""
            user_text = request.messages[-1].content or ""
            wf_id = wf_holder["wf_id"]
            proj_id = wf_holder["proj_id"]

            if "Requirements Analyst" in sys_text:
                payload = _parallel_srs()
            elif "Solution Architect" in sys_text:
                req_e = orch.artifact_store.list_artifacts(
                    workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
                )[-1]
                payload = _parallel_arch(req_e.artifact_id, req_e.version)
            elif "Engineering Planner" in sys_text:
                req_e = orch.artifact_store.list_artifacts(
                    workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
                )[-1]
                arch_e = orch.artifact_store.list_artifacts(
                    workflow_id=wf_id, artifact_type="architecture_specification", latest_only=True
                )[-1]
                payload = _four_task_two_wave_plan(
                    req_e.artifact_id, req_e.version, arch_e.artifact_id, arch_e.version
                )
            elif "You are the Developer Agent" in sys_text:
                parsed = json.loads(
                    user_text.split("### INPUT PAYLOAD\n```json\n")[1].split("\n```")[0]
                )
                tid = parsed["task_id"]
                mapping = {
                    "TASK-001": ("math_ops.py", math_code, ["-m", "py_compile", "math_ops.py"]),
                    "TASK-002": ("text_ops.py", text_code, ["-m", "py_compile", "text_ops.py"]),
                    "TASK-003": (
                        "tests/test_math_ops.py",
                        math_test,
                        ["-m", "pytest", "tests/test_math_ops.py", "-q"],
                    ),
                    "TASK-004": (
                        "tests/test_text_ops.py",
                        text_test,
                        ["-m", "pytest", "tests/test_text_ops.py", "-q"],
                    ),
                }
                rel_p, content_s, cmd_args = mapping[tid]
                payload = {
                    "task_id": tid,
                    "implementation_summary": f"Implement {rel_p}",
                    "proposed_changes": [
                        {
                            "relative_path": rel_p,
                            "operation": "CREATE",
                            "new_content": content_s,
                            "content_sha256": compute_sha256_text(content_s),
                            "reason": f"Create {rel_p}",
                            "related_task_id": tid,
                            "related_requirement_ids": ["FR-001" if "math" in rel_p else "FR-002"],
                        }
                    ],
                    "requested_validation_commands": [
                        {
                            "executable": "python",
                            "arguments": cmd_args,
                            "working_directory": ".",
                            "purpose": f"Verify {rel_p}",
                            "related_task_id": tid,
                        }
                    ],
                }
            elif "You are the Code Reviewer" in sys_text:
                req_e = orch.artifact_store.list_artifacts(
                    workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
                )[-1]
                arch_e = orch.artifact_store.list_artifacts(
                    workflow_id=wf_id, artifact_type="architecture_specification", latest_only=True
                )[-1]
                plan_e = orch.artifact_store.list_artifacts(
                    workflow_id=wf_id, artifact_type="engineering_plan", latest_only=True
                )[-1]
                payload = {
                    "contract_version": QUALITY_CONTRACT_VERSION,
                    "project_id": proj_id,
                    "workflow_id": wf_id,
                    "execution_id": f"cr-{name}",
                    "review_scope": "Full 4-task delivery",
                    "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(
                        mode="json"
                    ),
                    "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                    "architecture_reference": to_artifact_reference(arch_e).model_dump(
                        mode="json"
                    ),
                    "verdict": "APPROVED",
                    "findings": [],
                    "checks_performed": ["Tests", "Isolation"],
                    "files_reviewed": [
                        "math_ops.py",
                        "text_ops.py",
                        "tests/test_math_ops.py",
                        "tests/test_text_ops.py",
                    ],
                    "security_assessment": "Clean",
                    "architecture_compliance": "Clean",
                }
            elif "You are the QA / Test Engineer" in sys_text:
                req_e = orch.artifact_store.list_artifacts(
                    workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
                )[-1]
                arch_e = orch.artifact_store.list_artifacts(
                    workflow_id=wf_id, artifact_type="architecture_specification", latest_only=True
                )[-1]
                plan_e = orch.artifact_store.list_artifacts(
                    workflow_id=wf_id, artifact_type="engineering_plan", latest_only=True
                )[-1]
                payload = {
                    "test_plan": {
                        "project_id": proj_id,
                        "workflow_id": wf_id,
                        "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(
                            mode="json"
                        ),
                        "requirements_reference": to_artifact_reference(req_e).model_dump(
                            mode="json"
                        ),
                        "architecture_reference": to_artifact_reference(arch_e).model_dump(
                            mode="json"
                        ),
                        "test_suites": ["tests/test_math_ops.py", "tests/test_text_ops.py"],
                        "test_cases": [
                            {
                                "test_case_id": "TC-001",
                                "title": "Full Suite",
                                "description": "Full pytest in Docker",
                                "test_type": "integration",
                                "related_requirement_ids": ["FR-001", "FR-002"],
                                "related_task_ids": [
                                    "TASK-001",
                                    "TASK-002",
                                    "TASK-003",
                                    "TASK-004",
                                ],
                                "execution_method": "python -m pytest -q",
                                "expected_result": "2 passed",
                                "priority": "HIGH",
                            }
                        ],
                    },
                    "proposed_commands": [
                        {
                            "executable": "python",
                            "arguments": ["-m", "pytest", "-q"],
                            "working_directory": ".",
                            "purpose": "Integrated pytest run",
                            "related_task_id": "TASK-003",
                        }
                    ],
                }
            else:
                req_e = orch.artifact_store.list_artifacts(
                    workflow_id=wf_id, artifact_type="requirements_specification", latest_only=True
                )[-1]
                arch_e = orch.artifact_store.list_artifacts(
                    workflow_id=wf_id, artifact_type="architecture_specification", latest_only=True
                )[-1]
                plan_e = orch.artifact_store.list_artifacts(
                    workflow_id=wf_id, artifact_type="engineering_plan", latest_only=True
                )[-1]
                payload = {
                    "project_id": proj_id,
                    "workflow_id": wf_id,
                    "engineering_plan_reference": to_artifact_reference(plan_e).model_dump(
                        mode="json"
                    ),
                    "requirements_reference": to_artifact_reference(req_e).model_dump(mode="json"),
                    "architecture_reference": to_artifact_reference(arch_e).model_dump(
                        mode="json"
                    ),
                    "documents": [
                        {
                            "document_type": "README",
                            "title": "DualMod Docs",
                            "content": (
                                "# DualMod\nVerified `math_ops.py`, `text_ops.py` "
                                "with `python -m pytest -q`."
                            ),
                            "source_references": ["COMP-001", "COMP-002"],
                            "intended_audience": "Developers",
                        }
                    ],
                }
            return InferenceResponse(
                provider="groq",
                model="fake-model",
                kind=ResponseKind.FINAL,
                text=json.dumps(payload),
            )

        gateway.complete = AsyncMock(side_effect=_script)  # type: ignore[method-assign]
        run = svc.submit_project_brief(
            FullSDLCProjectInput(
                project_name=f"Comp-{name}",
                workspace_root=str(repo),
                brief=RequirementsAnalysisInput(
                    project_name=f"Comp-{name}",
                    project_description="Benchmark sequential vs parallel 4-task Docker SDLC.",
                ),
                target_files_by_task={
                    "TASK-001": ["math_ops.py"],
                    "TASK-002": ["text_ops.py"],
                    "TASK-003": ["tests/test_math_ops.py"],
                    "TASK-004": ["tests/test_text_ops.py"],
                },
                validation_commands_by_task={
                    "TASK-003": [
                        StructuredCommandRequest(
                            executable="python",
                            arguments=["-m", "pytest", "tests/test_math_ops.py", "-q"],
                            working_directory=".",
                            purpose="Verify math_ops",
                            related_task_id="TASK-003",
                        )
                    ],
                    "TASK-004": [
                        StructuredCommandRequest(
                            executable="python",
                            arguments=["-m", "pytest", "tests/test_text_ops.py", "-q"],
                            working_directory=".",
                            purpose="Verify text_ops",
                            related_task_id="TASK-004",
                        )
                    ],
                },
            )
        )
        wf_holder["wf_id"] = run.workflow_id
        wf_holder["proj_id"] = run.project_id

        run = await svc.start_workflow(run.workflow_id)
        svc.approve_stage(run.workflow_id, stage_id=STAGE_REQUIREMENTS_ANALYSIS)
        run = await svc.resume_workflow(run.workflow_id)
        svc.approve_stage(run.workflow_id, stage_id=STAGE_SOLUTION_ARCHITECTURE)
        run = await svc.resume_workflow(run.workflow_id)
        svc.approve_stage(run.workflow_id, stage_id=STAGE_ENGINEERING_PLANNING)

        t0 = time.monotonic()
        run = await svc.resume_workflow(run.workflow_id)
        impl_to_doc_approval_s = time.monotonic() - t0
        assert run.status == WorkflowStatus.WAITING_FOR_APPROVAL

        svc.approve_stage(run.workflow_id, stage_id=STAGE_DOCUMENTATION_APPROVAL)
        run = await svc.resume_workflow(run.workflow_id)
        assert run.status == WorkflowStatus.COMPLETED

        status = svc.get_workflow_status(run.workflow_id)
        return {
            "elapsed_s": round(impl_to_doc_approval_s, 3),
            "parallel_execution": status["parallel_execution"],
        }

    seq_res = await _run_variant("seq", parallel_enabled=False)
    par_res = await _run_variant("par", parallel_enabled=True)
    print(f"BENCHMARK_SEQ={json.dumps(seq_res)}")
    print(f"BENCHMARK_PAR={json.dumps(par_res)}")
    seq_metrics = seq_res["parallel_execution"]["metrics"]
    assert seq_metrics is None or seq_metrics["peak_concurrent_developers"] <= 1
    par_metrics = par_res["parallel_execution"]["metrics"]
    assert par_metrics["peak_concurrent_developers"] == 2
    assert par_metrics["parallel_batches_count"] == 2
    assert par_metrics["sequential_fallback_tasks_count"] == 0
