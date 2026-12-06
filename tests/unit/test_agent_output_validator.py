"""Unit tests for StructuredOutputValidator parsing, field checks, and repair feedback."""

from __future__ import annotations

from pydantic import BaseModel

from torq_studio.runtime.contracts import ValidationStatus
from torq_studio.runtime.validator import StructuredOutputValidator


class _ReportModel(BaseModel):
    title: str
    count: int
    items: list[str]


def test_validator_accepts_pure_and_fenced_valid_json() -> None:
    """Valid pure or markdown-fenced JSON passes validation."""
    validator = StructuredOutputValidator()
    schema = _ReportModel.model_json_schema()

    res1 = validator.validate(
        '{"title": "Spec", "count": 2, "items": ["a", "b"]}',
        schema,
        pydantic_model=_ReportModel,
    )
    assert res1.valid is True
    assert res1.status == ValidationStatus.VALID
    assert res1.parsed_data == {"title": "Spec", "count": 2, "items": ["a", "b"]}

    res2 = validator.validate(
        'Here is the result:\n```json\n{"title": "Repaired", "count": 1, "items": ["x"]}\n```',
        schema,
        pydantic_model=_ReportModel,
        repaired=True,
    )
    assert res2.valid is True
    assert res2.status == ValidationStatus.REPAIRED


def test_validator_rejects_malformed_missing_wrong_type_and_unknown_fields() -> None:
    """Malformed JSON, missing required fields, type mismatches, and unknown fields fail."""
    validator = StructuredOutputValidator(reject_unknown_fields=True)
    schema = _ReportModel.model_json_schema()

    bad_json = validator.validate("{not json", schema)
    assert bad_json.valid is False
    assert bad_json.status == ValidationStatus.INVALID
    assert bad_json.repair_feedback is not None

    missing = validator.validate('{"title": "Only title"}', schema)
    assert missing.valid is False
    assert any("missing required field" in e for e in missing.errors)

    wrong_type = validator.validate(
        '{"title": "Spec", "count": "two", "items": ["a"]}',
        schema,
    )
    assert wrong_type.valid is False
    assert any("expected integer" in e for e in wrong_type.errors)

    unknown = validator.validate(
        '{"title": "Spec", "count": 2, "items": ["a"], "extra_field": 123}',
        schema,
    )
    assert unknown.valid is False
    assert any("unknown field" in e for e in unknown.errors)
