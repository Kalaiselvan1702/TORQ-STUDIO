"""Deterministic policy enforcement around CodeReviewReport outputs."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict

from torq_studio.quality.contracts import (
    QUALITY_CONTRACT_VERSION,
    CodeReviewReport,
    FindingSeverity,
    FindingStatus,
    ReviewVerdict,
)

if TYPE_CHECKING:
    from torq_studio.quality.contracts import WorkspaceFileEvidence


class ReviewPolicyConfig(BaseModel):
    """Versioned configurable rules governing review blocker severity enforcement."""

    model_config = ConfigDict(frozen=True)

    policy_version: str = QUALITY_CONTRACT_VERSION
    block_on_critical: bool = True
    block_on_high: bool = True
    require_resolution_or_exception_for_medium: bool = True
    allow_inconclusive_progression: bool = False
    require_verified_file_citations: bool = True


@dataclass
class ReviewPolicyDecision:
    """Deterministic policy verdict evaluated from a ``CodeReviewReport``."""

    effective_verdict: ReviewVerdict
    allows_progression: bool
    requires_remediation: bool
    requires_human_attention: bool
    blocking_reasons: list[str] = field(default_factory=list)
    citation_violations: list[str] = field(default_factory=list)
    medium_findings_requiring_tracking: list[str] = field(default_factory=list)


class ReviewPolicyEvaluator:
    """Evaluates LLM-produced ``CodeReviewReport`` against deterministic factory rules."""

    def __init__(self, config: ReviewPolicyConfig | None = None) -> None:
        self.config = config or ReviewPolicyConfig()

    def validate_citations(
        self,
        report: CodeReviewReport,
        file_evidence: dict[str, WorkspaceFileEvidence],
    ) -> list[str]:
        """Verify findings citing files/lines match real inspected workspace files."""
        violations: list[str] = []
        for finding in report.findings:
            if not finding.affected_file:
                continue
            ev = file_evidence.get(finding.affected_file)
            if ev is None:
                violations.append(
                    f"Finding '{finding.finding_id}' cites uninspected/unknown file "
                    f"'{finding.affected_file}'."
                )
                continue
            if finding.affected_line_start is not None:
                max_line = max(ev.total_lines, 1)
                if finding.affected_line_start > max_line or (
                    finding.affected_line_end is not None and finding.affected_line_end > max_line
                ):
                    violations.append(
                        f"Finding '{finding.finding_id}' cites line range "
                        f"{finding.affected_line_start}-{finding.affected_line_end} exceeding "
                        f"'{finding.affected_file}' ({ev.total_lines} lines)."
                    )
        return violations

    def evaluate(
        self,
        report: CodeReviewReport,
        *,
        file_evidence: dict[str, WorkspaceFileEvidence] | None = None,
    ) -> ReviewPolicyDecision:
        """Apply deterministic blocking rules without letting LLM verdicts override policy."""
        blocking_reasons: list[str] = []
        citation_violations: list[str] = []
        medium_tracking: list[str] = []

        if self.config.require_verified_file_citations and file_evidence is not None:
            citation_violations = self.validate_citations(report, file_evidence)

        open_critical = [
            f
            for f in report.findings
            if f.status == FindingStatus.OPEN and f.severity == FindingSeverity.CRITICAL
        ]
        open_high = [
            f
            for f in report.findings
            if f.status == FindingStatus.OPEN and f.severity == FindingSeverity.HIGH
        ]
        open_medium = [
            f
            for f in report.findings
            if f.status == FindingStatus.OPEN and f.severity == FindingSeverity.MEDIUM
        ]

        if self.config.block_on_critical and open_critical:
            blocking_reasons.append(
                f"{len(open_critical)} unresolved CRITICAL finding(s) block progression."
            )
        if self.config.block_on_high and open_high:
            blocking_reasons.append(
                f"{len(open_high)} unresolved HIGH finding(s) block progression."
            )
        if open_medium:
            medium_tracking = [f.finding_id for f in open_medium]
            if self.config.require_resolution_or_exception_for_medium:
                blocking_reasons.append(
                    f"{len(open_medium)} unresolved MEDIUM finding(s) require explicit "
                    "resolution or documented exception."
                )

        if citation_violations:
            blocking_reasons.extend(citation_violations)

        effective_verdict = report.verdict
        if open_critical or report.verdict == ReviewVerdict.REJECTED:
            effective_verdict = ReviewVerdict.REJECTED
        elif open_high or (open_medium and self.config.require_resolution_or_exception_for_medium):
            effective_verdict = ReviewVerdict.CHANGES_REQUIRED
        elif citation_violations or report.verdict == ReviewVerdict.INCONCLUSIVE:
            effective_verdict = ReviewVerdict.INCONCLUSIVE

        allows_progression = effective_verdict == ReviewVerdict.APPROVED or (
            effective_verdict == ReviewVerdict.INCONCLUSIVE
            and self.config.allow_inconclusive_progression
        )
        if blocking_reasons:
            allows_progression = False

        requires_remediation = effective_verdict == ReviewVerdict.CHANGES_REQUIRED
        requires_human_attention = effective_verdict in {
            ReviewVerdict.REJECTED,
            ReviewVerdict.INCONCLUSIVE,
        }

        return ReviewPolicyDecision(
            effective_verdict=effective_verdict,
            allows_progression=allows_progression,
            requires_remediation=requires_remediation,
            requires_human_attention=requires_human_attention,
            blocking_reasons=blocking_reasons,
            citation_violations=citation_violations,
            medium_findings_requiring_tracking=medium_tracking,
        )


__all__ = [
    "ReviewPolicyConfig",
    "ReviewPolicyDecision",
    "ReviewPolicyEvaluator",
]
