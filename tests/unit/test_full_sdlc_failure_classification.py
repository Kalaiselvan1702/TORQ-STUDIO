"""Unit tests for deterministic Phase 7 SDLC failure classification."""

from __future__ import annotations

from torq_code.errors import ProviderError, SandboxNotAvailableError
from torq_studio.errors import (
    AgentExecutionError,
    ApprovalRequiredError,
    ArtifactValidationError,
    CommandPolicyError,
    QualityPolicyError,
    WorkflowError,
    WorkspaceSecurityError,
)
from torq_studio.runtime.budget import BudgetExhaustedError, ExecutionTimeoutError
from torq_studio.runtime.permissions import ToolAuthorizationError
from torq_studio.workflows.contracts import FailureCategory
from torq_studio.workflows.failure_classifier import FailureClassifier


def test_environment_and_agent_and_workflow_failures_never_invoke_llm_debugger() -> None:
    clf = FailureClassifier()

    env_err = clf.classify(
        SandboxNotAvailableError("Docker daemon unreachable"),
        stage_id="qa_testing",
        docker_available=False,
    )
    assert env_err.category == FailureCategory.ENVIRONMENT_FAILURE
    assert env_err.should_invoke_llm_debugger is False
    assert env_err.requires_human_attention is True

    prov_err = clf.classify(ProviderError("upstream provider HTTP 503"), stage_id="code_review")
    assert prov_err.category == FailureCategory.AGENT_FAILURE
    assert prov_err.subcategory == "provider_unavailable"
    assert prov_err.should_invoke_llm_debugger is False

    timeout_err = clf.classify(ExecutionTimeoutError("agent timed out"), stage_id="documentation")
    assert timeout_err.category == FailureCategory.AGENT_FAILURE
    assert timeout_err.subcategory == "execution_timeout"
    assert timeout_err.should_invoke_llm_debugger is False

    perm_err = clf.classify(ToolAuthorizationError("tool denied"), stage_id="implementation")
    assert perm_err.category == FailureCategory.AGENT_FAILURE
    assert perm_err.recoverable is False

    budget_err = clf.classify(
        BudgetExhaustedError("max turns exhausted"), stage_id="implementation"
    )
    assert budget_err.category == FailureCategory.AGENT_FAILURE
    assert budget_err.subcategory == "budget_exhausted"

    agent_err = clf.classify(AgentExecutionError("generic crash"), stage_id="code_review")
    assert agent_err.category == FailureCategory.AGENT_FAILURE

    wf_err = clf.classify(
        ApprovalRequiredError("approval rejected"), stage_id="requirements_analysis"
    )
    assert wf_err.category == FailureCategory.WORKFLOW_FAILURE
    assert wf_err.should_invoke_llm_debugger is False

    art_err = clf.classify(
        ArtifactValidationError("hash mismatch"), stage_id="engineering_planning"
    )
    assert art_err.category == FailureCategory.WORKFLOW_FAILURE
    assert art_err.should_invoke_llm_debugger is False

    gen_wf_err = clf.classify(WorkflowError("missing gate"), stage_id="implementation")
    assert gen_wf_err.category == FailureCategory.WORKFLOW_FAILURE


def test_development_and_quality_failures_classify_distinctly() -> None:
    clf = FailureClassifier()

    sec_err = clf.classify(
        WorkspaceSecurityError("outside task's authorized paths"),
        stage_id="implementation",
    )
    assert sec_err.category == FailureCategory.DEVELOPMENT_FAILURE
    assert sec_err.should_invoke_llm_debugger is False

    cmd_err = clf.classify(
        CommandPolicyError("disallowed executable"),
        stage_id="implementation",
    )
    assert cmd_err.category == FailureCategory.DEVELOPMENT_FAILURE

    qa_err = clf.classify(
        QualityPolicyError("QA pytest assertionerror on test_divide_zero"),
        stage_id="qa_testing",
    )
    assert qa_err.category == FailureCategory.QUALITY_FAILURE
    assert qa_err.should_invoke_llm_debugger is True
