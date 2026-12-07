"""Structured JSON and Pydantic output validation with bounded repair feedback."""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError

from torq_studio.runtime.contracts import ValidationResult, ValidationStatus

_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)


def extract_json_payload(raw_text: str) -> tuple[dict[str, Any] | None, str | None]:
    """Extract a single JSON object from raw model text or fenced blocks."""
    trimmed = raw_text.strip()
    if not trimmed:
        return None, "Model output was empty; expected a JSON object."

    candidates: list[str] = [trimmed]
    for match in _FENCED_JSON_RE.finditer(trimmed):
        candidates.insert(0, match.group(1).strip())

    brace_start = trimmed.find("{")
    brace_end = trimmed.rfind("}")
    if brace_start != -1 and brace_end > brace_start:
        candidates.append(trimmed[brace_start : brace_end + 1].strip())

    seen: set[str] = set()
    for cand in candidates:
        if not cand or cand in seen:
            continue
        seen.add(cand)
        try:
            parsed = json.loads(cand)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed, None
        return None, f"Expected a JSON object, got {type(parsed).__name__}."

    if brace_start != -1 and brace_end <= brace_start:
        return (
            None,
            "Truncated JSON: model output opened a JSON object without a closing brace.",
        )
    if brace_start != -1:
        open_braces = trimmed.count("{")
        close_braces = trimmed.count("}")
        if open_braces > close_braces:
            return (
                None,
                "Truncated JSON: unbalanced braces suggest output was cut off mid-response.",
            )
    return None, "Malformed JSON: could not parse a valid JSON object from model output."


def _matches_json_type(value: Any, expected: str | list[str]) -> bool:
    if isinstance(expected, list):
        return any(_matches_json_type(value, t) for t in expected)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "null":
        return value is None
    return True


def _validate_against_json_schema(
    data: Any,
    schema: dict[str, Any],
    *,
    path: str = "$",
    reject_unknown_fields: bool = True,
) -> list[str]:
    """Validate Python data against a JSON Schema subset recursively."""
    errors: list[str] = []
    expected_type = schema.get("type")
    if expected_type is not None and not _matches_json_type(data, expected_type):
        errors.append(f"{path}: expected {expected_type}, got {type(data).__name__}.")
        return errors

    if isinstance(data, dict):
        properties = schema.get("properties") or {}
        required = list(schema.get("required") or [])
        for req in required:
            if req not in data or data[req] is None:
                errors.append(f"{path}.{req}: missing required field.")

        additional = schema.get("additionalProperties")
        forbid_extra = additional is False or (additional is None and reject_unknown_fields)
        if forbid_extra and properties:
            unknown = sorted(k for k in data if k not in properties)
            if unknown:
                errors.append(f"{path}: unknown field(s) not allowed: {', '.join(unknown)}.")

        for key, val in data.items():
            if key not in properties:
                continue
            prop_schema = properties[key]
            if isinstance(prop_schema, dict):
                errors.extend(
                    _validate_against_json_schema(
                        val,
                        prop_schema,
                        path=f"{path}.{key}",
                        reject_unknown_fields=reject_unknown_fields,
                    )
                )

    elif isinstance(data, list):
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, elem in enumerate(data):
                errors.extend(
                    _validate_against_json_schema(
                        elem,
                        item_schema,
                        path=f"{path}[{idx}]",
                        reject_unknown_fields=reject_unknown_fields,
                    )
                )

    enum_values = schema.get("enum")
    if isinstance(enum_values, list) and data not in enum_values:
        errors.append(f"{path}: value {data!r} must be one of {enum_values}.")

    return errors


class StructuredOutputValidator:
    """Validates raw agent text against JSON Schema or Pydantic output models."""

    def __init__(self, *, reject_unknown_fields: bool = True) -> None:
        self.reject_unknown_fields = reject_unknown_fields

    def validate(
        self,
        raw_output: str | None,
        output_schema: dict[str, Any],
        *,
        pydantic_model: type[BaseModel] | None = None,
        repaired: bool = False,
    ) -> ValidationResult:
        """Parse and validate model output, generating bounded repair feedback on error."""
        if raw_output is None or not raw_output.strip():
            errors = ["Model returned empty output; expected valid structured JSON."]
            return ValidationResult(
                status=ValidationStatus.INVALID,
                valid=False,
                errors=errors,
                repair_attempted=repaired,
                repair_feedback=self._build_repair_feedback(errors, output_schema),
            )

        parsed, parse_error = extract_json_payload(raw_output)
        if parse_error or parsed is None:
            errors = [parse_error or "Invalid JSON output."]
            return ValidationResult(
                status=ValidationStatus.INVALID,
                valid=False,
                errors=errors,
                repair_attempted=repaired,
                repair_feedback=self._build_repair_feedback(errors, output_schema),
            )

        schema_errors = _validate_against_json_schema(
            parsed,
            output_schema,
            reject_unknown_fields=self.reject_unknown_fields,
        )

        validated_dict = parsed
        if not schema_errors and pydantic_model is not None:
            try:
                model_obj = pydantic_model.model_validate(parsed)
                validated_dict = model_obj.model_dump(mode="json")
            except PydanticValidationError as exc:
                for err in exc.errors():
                    loc = ".".join(str(part) for part in err.get("loc", ()))
                    schema_errors.append(f"{loc or '$'}: {err.get('msg', 'validation error')}.")

        if schema_errors:
            return ValidationResult(
                status=ValidationStatus.INVALID,
                valid=False,
                errors=schema_errors,
                repair_attempted=repaired,
                repair_feedback=self._build_repair_feedback(schema_errors, output_schema),
            )

        return ValidationResult(
            status=ValidationStatus.REPAIRED if repaired else ValidationStatus.VALID,
            valid=True,
            parsed_data=validated_dict,
            errors=[],
            repair_attempted=repaired,
            repair_feedback=None,
        )

    @staticmethod
    def _build_repair_feedback(errors: list[str], output_schema: dict[str, Any]) -> str:
        """Create concise corrective prompt instructions for one bounded repair retry."""
        error_lines = "\n".join(f"- {err}" for err in errors[:10])
        return (
            "Your previous output failed structured JSON validation:\n"
            f"{error_lines}\n\n"
            "Respond ONLY with a single valid JSON object matching this exact schema "
            "(include all required fields and omit unknown fields):\n"
            f"```json\n{json.dumps(output_schema, indent=2)}\n```"
        )


__all__ = [
    "StructuredOutputValidator",
    "extract_json_payload",
]
