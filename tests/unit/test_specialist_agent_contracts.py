"""Unit tests for Phase 4 shared specialist contracts and schema metadata."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from torq_studio.agents import (
    ENGINEERING_PLANNER_ID,
    REQUIREMENTS_ANALYST_ID,
    SOLUTION_ARCHITECT_ID,
    SPECIALIST_CONTRACT_VERSION,
    ArtifactReference,
    RequirementsAnalysisInput,
    build_phase4_specialist_definitions,
    get_prompt_spec,
)


def test_specialist_definitions_have_stable_ids_and_versioned_schemas() -> None:
    """Every Phase 4 specialist exposes stable identity, prompt version, and JSON schemas."""
    defs = build_phase4_specialist_definitions()
    ids = [d.agent_id for d in defs]
    assert ids == [
        REQUIREMENTS_ANALYST_ID,
        SOLUTION_ARCHITECT_ID,
        ENGINEERING_PLANNER_ID,
    ]
    for defn in defs:
        assert defn.version == SPECIALIST_CONTRACT_VERSION
        assert defn.enabled is True
        assert defn.input_schema.get("type") == "object"
        assert defn.output_schema.get("type") == "object"
        prompt = get_prompt_spec(defn.agent_id)
        assert prompt.version == defn.version
        meta = defn.to_safe_metadata()
        assert "system_instructions" not in meta
        assert meta["permission_profile"]["read_only"] is True


def test_requirements_analysis_input_supports_minimal_and_scrubs_secrets() -> None:
    """Minimal briefs pass while blank titles fail and metadata secrets are scrubbed."""
    minimal = RequirementsAnalysisInput(
        project_name="Task Tracker",
        project_description="Simple local CLI task tracker.",
    )
    assert minimal.target_users == []
    assert minimal.problem_statement is None

    with pytest.raises(ValidationError):
        RequirementsAnalysisInput(project_name="   ", project_description="Valid desc")

    with pytest.raises(ValidationError):
        RequirementsAnalysisInput(project_name="App", project_description="  ")

    scrubbed = RequirementsAnalysisInput(
        project_name="App",
        project_description="Desc",
        project_metadata={"api_key": "gsk_1234567890abcdefghijklmnop"},
    )
    assert "gsk_1234567890" not in str(scrubbed.project_metadata)


def test_artifact_reference_enforces_positive_version_and_non_blank_fields() -> None:
    """ArtifactReference rejects stale/zero versions and empty status strings."""
    ref = ArtifactReference(
        artifact_id="art-req-1",
        version=1,
        artifact_type="requirements_specification",
        approval_status="approved",
    )
    assert ref.version == 1

    with pytest.raises(ValidationError):
        ArtifactReference(
            artifact_id="art-req-1",
            version=0,
            artifact_type="requirements_specification",
            approval_status="approved",
        )

    with pytest.raises(ValidationError):
        ArtifactReference(
            artifact_id="art-req-1",
            version=1,
            artifact_type="requirements_specification",
            approval_status="   ",
        )
