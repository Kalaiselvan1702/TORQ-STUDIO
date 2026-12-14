"""Phase 2 Autonomous Self-Healing, Failure Intelligence & Workflow Recovery."""

from torq_studio.recovery.engine import (
    RecoveryBudgetConfig,
    RecoveryEligibilityCheck,
    RecoveryExecutionResult,
    RecoveryPlan,
    SelfHealingRecoveryEngine,
)
from torq_studio.recovery.taxonomy import (
    FailureDomain,
    FailureErrorCode,
    FailureSeverity,
    RecoveryActionType,
    StructuredFailureRecord,
    classify_failure,
    sanitize_diagnostic_text,
)

__all__ = [
    "FailureDomain",
    "FailureErrorCode",
    "FailureSeverity",
    "RecoveryActionType",
    "RecoveryBudgetConfig",
    "RecoveryEligibilityCheck",
    "RecoveryExecutionResult",
    "RecoveryPlan",
    "SelfHealingRecoveryEngine",
    "StructuredFailureRecord",
    "classify_failure",
    "sanitize_diagnostic_text",
]
