"""Unit tests for Phase 6 shared quality contracts and schema invariants."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from torq_studio.agents.contracts import ArtifactReference, ConfidenceLevel, PriorityLevel
from torq_studio.development.contracts import CommandExecutionResult
from torq_studio.quality.contracts import (
    QUALITY_CONTRACT_VERSION,
    CodeReviewReport,
    DebuggingReport,
    DocumentationCategory,
    DocumentationDocument,
    DocumentationPackage,
    FindingCategory,
    FindingSeverity,
    FindingStatus,
    HypothesisVerificationStatus,
    ProposedRemediation,
    QATestCase,
    QATestExecutionReport,
    QATestPlan,
    QATestType,
    QAVerdict,
    ReviewFinding,
    ReviewVerdict,
    RootCauseCategory,
    RootCauseHypothesis,
    VerifiedRootCause,
)


def _ref(aid: str, atype: str) -> ArtifactReference:
    return ArtifactReference(
        artifact_id=aid,
        version=1,
        artifact_type=atype,
        producer_agent_id="tester",
        approval_status="approved",
    )


def test_review_finding_and_report_blocker_invariants() -> None:
    """Line bounds and unresolved CRITICAL/HIGH verdict restrictions are enforced."""
    with pytest.raises(ValidationError, match="affected_file"):
        ReviewFinding(
            severity=FindingSeverity.HIGH,
            category=FindingCategory.CORRECTNESS,
            title="Bug",
            description="Null pointer",
            affected_line_start=5,
            evidence="line 5 crashes",
            impact="crash",
            recommendation="guard none",
        )

    with pytest.raises(ValidationError, match="affected_line_end"):
        ReviewFinding(
            severity=FindingSeverity.LOW,
            category=FindingCategory.CODE_QUALITY,
            title="Order",
            description="line end before start",
            affected_file="app.py",
            affected_line_start=10,
            affected_line_end=4,
            evidence="def f()",
            impact="minor",
            recommendation="fix",
        )

    critical = ReviewFinding(
        severity=FindingSeverity.CRITICAL,
        category=FindingCategory.SECURITY,
        title="SQL injection",
        description="Unsanitized query string",
        affected_file="db.py",
        affected_line_start=12,
        affected_line_end=15,
        evidence="cursor.execute(f'SELECT {x}')",
        impact="DB compromise",
        recommendation="Use parameterized query",
        status=FindingStatus.OPEN,
    )

    with pytest.raises(ValidationError, match="APPROVED"):
        CodeReviewReport(
            contract_version=QUALITY_CONTRACT_VERSION,
            project_id="proj-1",
            workflow_id="wf-1",
            execution_id="rev-1",
            review_scope="Implementation check",
            engineering_plan_reference=_ref("plan-1", "engineering_plan"),
            requirements_reference=_ref("req-1", "requirements_specification"),
            architecture_reference=_ref("arch-1", "architecture_specification"),
            verdict=ReviewVerdict.APPROVED,
            findings=[critical],
            security_assessment="Critical vulnerability present",
            architecture_compliance="Needs fix",
        )

    resolved = critical.model_copy(update={"status": FindingStatus.RESOLVED})
    valid_rpt = CodeReviewReport(
        project_id="proj-1",
        workflow_id="wf-1",
        execution_id="rev-2",
        review_scope="Re-review",
        engineering_plan_reference=_ref("plan-1", "engineering_plan"),
        requirements_reference=_ref("req-1", "requirements_specification"),
        architecture_reference=_ref("arch-1", "architecture_specification"),
        verdict=ReviewVerdict.APPROVED,
        findings=[resolved],
        security_assessment="Verified parameterized",
        architecture_compliance="Compliant",
    )
    assert valid_rpt.contract_version == QUALITY_CONTRACT_VERSION


def test_qa_execution_report_honest_verdict_invariant() -> None:
    """QATestExecutionReport forbids PASSED verdict if commands failed, blocked, or missing."""
    now = datetime.now(UTC)
    failed_cmd = CommandExecutionResult(
        command_id="cmd-1",
        executable="pytest",
        sanitized_arguments=["-q"],
        exit_code=1,
        started_at=now,
        completed_at=now,
        duration_ms=10.0,
        stderr="AssertionError",
        related_task_id="TASK-001",
        validation_passed=False,
    )
    with pytest.raises(ValidationError, match="PASSED"):
        QATestExecutionReport(
            project_id="proj-1",
            workflow_id="wf-1",
            execution_id="qa-1",
            test_plan_id="qap-1",
            command_results=[failed_cmd],
            passed_count=0,
            failed_count=1,
            failures=["AssertionError"],
            verdict=QAVerdict.PASSED,
        )

    plan = QATestPlan(
        project_id="proj-1",
        workflow_id="wf-1",
        engineering_plan_reference=_ref("plan-1", "engineering_plan"),
        requirements_reference=_ref("req-1", "requirements_specification"),
        architecture_reference=_ref("arch-1", "architecture_specification"),
        test_cases=[
            QATestCase(
                test_case_id="TC-001",
                title="Add test",
                description="Verify addition",
                test_type=QATestType.UNIT,
                related_requirement_ids=["FR-001"],
                execution_method="pytest",
                expected_result="passes",
                priority=PriorityLevel.HIGH,
            )
        ],
    )
    assert plan.contract_version == QUALITY_CONTRACT_VERSION


def test_debugging_and_documentation_contracts() -> None:
    """Verified hypotheses require evidence; DocumentationPackage scrubs secrets."""
    with pytest.raises(ValidationError, match="supporting_evidence"):
        RootCauseHypothesis(
            category=RootCauseCategory.LOGIC_DEFECT,
            description="Off-by-one error",
            verification_status=HypothesisVerificationStatus.VERIFIED,
            supporting_evidence=[],
        )

    dbg = DebuggingReport(
        workflow_id="wf-1",
        project_id="proj-1",
        related_task_ids=["TASK-001"],
        symptoms=["test_add failed"],
        observed_evidence=["assert add(2, 3) == 6"],
        root_cause_hypotheses=[
            RootCauseHypothesis(
                category=RootCauseCategory.LOGIC_DEFECT,
                description="add returns a * b instead of a + b",
                supporting_evidence=["calc.py:2 return a * b"],
                confidence=ConfidenceLevel.HIGH,
                verification_status=HypothesisVerificationStatus.VERIFIED,
            )
        ],
        verified_root_causes=[
            VerifiedRootCause(
                category=RootCauseCategory.LOGIC_DEFECT,
                summary="Multiplication operator used in add()",
                evidence_references=["calc.py:2"],
                affected_files=["calc.py"],
            )
        ],
        proposed_remediation=ProposedRemediation(
            related_failed_task_ids=["TASK-001"],
            affected_files=["calc.py"],
            conceptual_changes="Replace * with + in add()",
            expected_result="pytest passes",
            related_requirement_ids=["FR-001"],
        ),
    )
    assert dbg.verified_root_causes[0].evidence_references == ["calc.py:2"]

    doc = DocumentationDocument(
        document_type=DocumentationCategory.README,
        title="Project README",
        content="# Project\n\nKey gsk_1234567890abcdefghijklmnop scrubbed.",
        source_references=["FR-001"],
        intended_audience="Developers",
    )
    assert "gsk_1234567890" not in doc.content
    pkg = DocumentationPackage(
        project_id="proj-1",
        workflow_id="wf-1",
        engineering_plan_reference=_ref("plan-1", "engineering_plan"),
        requirements_reference=_ref("req-1", "requirements_specification"),
        architecture_reference=_ref("arch-1", "architecture_specification"),
        documents=[doc],
    )
    assert pkg.contract_version == QUALITY_CONTRACT_VERSION
