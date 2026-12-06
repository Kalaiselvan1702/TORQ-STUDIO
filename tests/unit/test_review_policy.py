"""Unit tests for deterministic ReviewPolicyEvaluator rules."""

from __future__ import annotations

from torq_studio.agents.contracts import ArtifactReference
from torq_studio.quality.contracts import (
    CodeReviewReport,
    FindingCategory,
    FindingSeverity,
    FindingStatus,
    ReviewFinding,
    ReviewVerdict,
    WorkspaceFileEvidence,
)
from torq_studio.quality.review_policy import ReviewPolicyConfig, ReviewPolicyEvaluator


def _ref(aid: str, atype: str) -> ArtifactReference:
    return ArtifactReference(
        artifact_id=aid,
        version=1,
        artifact_type=atype,
        producer_agent_id="tester",
        approval_status="approved",
    )


def _base_report(
    *,
    verdict: ReviewVerdict = ReviewVerdict.APPROVED,
    findings: list[ReviewFinding] | None = None,
) -> CodeReviewReport:
    return CodeReviewReport(
        project_id="proj-1",
        workflow_id="wf-1",
        execution_id="rev-1",
        review_scope="Core module",
        engineering_plan_reference=_ref("plan-1", "engineering_plan"),
        requirements_reference=_ref("req-1", "requirements_specification"),
        architecture_reference=_ref("arch-1", "architecture_specification"),
        verdict=verdict,
        findings=findings or [],
        files_reviewed=["calc.py"],
        checks_performed=["Correctness", "Security"],
        security_assessment="Checked input boundaries.",
        architecture_compliance="Compliant.",
    )


def test_review_policy_blocks_open_medium_and_invalid_citations() -> None:
    """Open MEDIUM blocks by default; bad file/line citations become INCONCLUSIVE."""
    evaluator = ReviewPolicyEvaluator()
    medium_finding = ReviewFinding(
        severity=FindingSeverity.MEDIUM,
        category=FindingCategory.ERROR_HANDLING,
        title="Missing ValueError on zero divisor",
        description="divide checks zero inconsistently",
        affected_file="calc.py",
        affected_line_start=1,
        affected_line_end=3,
        evidence="def divide(a, b): return a / b",
        impact="ZeroDivisionError leaked",
        recommendation="Raise ValueError",
    )
    ev = {
        "calc.py": WorkspaceFileEvidence(
            relative_path="calc.py",
            sha256="abc",
            total_lines=5,
            excerpt="def divide(a, b):\n    return a / b\n",
        )
    }

    # Even if LLM output APPROVED with an OPEN MEDIUM finding, deterministic policy requires changes
    dec_med = evaluator.evaluate(_base_report(findings=[medium_finding]), file_evidence=ev)
    assert dec_med.allows_progression is False
    assert dec_med.requires_remediation is True
    assert dec_med.effective_verdict == ReviewVerdict.CHANGES_REQUIRED

    # Configurable override allowing tracked medium exceptions
    permissive = ReviewPolicyEvaluator(
        ReviewPolicyConfig(require_resolution_or_exception_for_medium=False)
    )
    dec_perm = permissive.evaluate(_base_report(findings=[medium_finding]), file_evidence=ev)
    assert dec_perm.allows_progression is True

    # Hallucinated line range exceeds file bounds -> INCONCLUSIVE and blocked
    bad_line = ReviewFinding(
        severity=FindingSeverity.LOW,
        category=FindingCategory.CODE_QUALITY,
        title="Hallucinated line",
        description="Line 99 issue",
        affected_file="calc.py",
        affected_line_start=99,
        affected_line_end=105,
        evidence="ghost line",
        impact="low",
        recommendation="ignore",
    )
    dec_bad = evaluator.evaluate(_base_report(findings=[bad_line]), file_evidence=ev)
    assert dec_bad.allows_progression is False
    assert dec_bad.effective_verdict == ReviewVerdict.INCONCLUSIVE
    assert dec_bad.citation_violations


def test_review_policy_handles_resolved_findings_and_inconclusive() -> None:
    """Resolved findings allow APPROVED; INCONCLUSIVE blocks progression by default."""
    evaluator = ReviewPolicyEvaluator()
    resolved_high = ReviewFinding(
        severity=FindingSeverity.HIGH,
        category=FindingCategory.CORRECTNESS,
        title="Fixed bug",
        description="Already fixed",
        affected_file="calc.py",
        affected_line_start=1,
        affected_line_end=2,
        evidence="return a + b",
        impact="none",
        recommendation="none",
        status=FindingStatus.RESOLVED,
    )
    ev = {
        "calc.py": WorkspaceFileEvidence(
            relative_path="calc.py", sha256="abc", total_lines=5, excerpt="def add(a, b):..."
        )
    }
    ok = evaluator.evaluate(_base_report(findings=[resolved_high]), file_evidence=ev)
    assert ok.allows_progression is True
    assert ok.effective_verdict == ReviewVerdict.APPROVED

    inc = evaluator.evaluate(_base_report(verdict=ReviewVerdict.INCONCLUSIVE), file_evidence=ev)
    assert inc.allows_progression is False
    assert inc.requires_human_attention is True
