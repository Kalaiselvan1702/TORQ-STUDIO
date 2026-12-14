"""Structured JSON and Pydantic output validation with bounded repair feedback."""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError

from torq_code.ui.session_store import scrub_secrets
from torq_studio.runtime.contracts import ValidationResult, ValidationStatus
from torq_studio.runtime.schema_utils import (
    compact_json_schema,
    resolve_schema_node,
    summarize_output_contract,
)

_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)


def _extract_balanced_json_objects(text: str) -> list[str]:
    """Scan string for top-level balanced JSON ``{...}`` substrings respecting string escapes."""
    objects: list[str] = []
    depth = 0
    start_idx: int | None = None
    in_string = False
    escaped = False

    for idx, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if in_string:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
            continue
        if ch == "{":
            if depth == 0:
                start_idx = idx
            depth += 1
        elif ch == "}" and depth > 0:
            depth -= 1
            if depth == 0 and start_idx is not None:
                objects.append(text[start_idx : idx + 1])
                start_idx = None
    return objects


def _unwrap_response_envelope(
    parsed: dict[str, Any],
    expected_keys: set[str] | None = None,
) -> dict[str, Any] | None:
    """Unwrap accidental ``final_response`` / ``response`` wrapper dicts into inner JSON."""
    if expected_keys and any(k in parsed for k in expected_keys):
        return parsed

    # Ollama/action-protocol wrapper: {"action": "final_response", "text": "{...}" | {...}}
    action = str(parsed.get("action", "")).strip()
    if action == "final_response" and "text" in parsed:
        inner = parsed.get("text")
        if isinstance(inner, dict):
            return inner
        if isinstance(inner, str) and inner.strip():
            inner_parsed, err = extract_json_payload(inner, expected_keys=expected_keys)
            if err is None and isinstance(inner_parsed, dict):
                return inner_parsed

    # Single-key wrapper like {"output": {...}} / {"data": {...}} / {"result": {...}}
    for wrapper_key in ("output", "result", "response", "data"):
        if set(parsed.keys()) == {wrapper_key}:
            inner = parsed.get(wrapper_key)
            if isinstance(inner, dict):
                return inner
            if isinstance(inner, str) and inner.strip():
                inner_parsed, err = extract_json_payload(inner, expected_keys=expected_keys)
                if err is None and isinstance(inner_parsed, dict):
                    return inner_parsed
    return parsed


def extract_json_payload(
    raw_text: str,
    *,
    expected_keys: set[str] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Extract a single JSON object from raw model text, fenced blocks, or wrappers."""
    trimmed = raw_text.strip()
    if not trimmed:
        return None, "Model output was empty; expected a JSON object."

    candidates: list[str] = []
    for match in _FENCED_JSON_RE.finditer(trimmed):
        candidates.append(match.group(1).strip())
    candidates.append(trimmed)
    for obj_slice in _extract_balanced_json_objects(trimmed):
        candidates.append(obj_slice.strip())

    brace_start = trimmed.find("{")
    brace_end = trimmed.rfind("}")
    if brace_start != -1 and brace_end > brace_start:
        candidates.append(trimmed[brace_start : brace_end + 1].strip())

    seen: set[str] = set()
    non_dict_type: str | None = None
    for cand in candidates:
        if not cand or cand in seen:
            continue
        seen.add(cand)
        try:
            parsed = json.loads(cand)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            unwrapped = _unwrap_response_envelope(parsed, expected_keys=expected_keys)
            if unwrapped is not None:
                return unwrapped, None
            return parsed, None
        non_dict_type = type(parsed).__name__

    if non_dict_type is not None:
        return None, f"Expected a JSON object, got {non_dict_type}."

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
    root_schema: dict[str, Any] | None = None,
) -> list[str]:
    """Validate Python data recursively against JSON Schema with ``$ref``/``$defs`` & ``anyOf``."""
    root = root_schema or schema
    resolved = resolve_schema_node(schema, root)

    any_of = resolved.get("anyOf")
    if isinstance(any_of, list) and any_of and "type" not in resolved and "properties" not in resolved:
        branch_errors: list[list[str]] = []
        for branch in any_of:
            if not isinstance(branch, dict):
                continue
            errs = _validate_against_json_schema(
                data,
                branch,
                path=path,
                reject_unknown_fields=reject_unknown_fields,
                root_schema=root,
            )
            if not errs:
                return []
            branch_errors.append(errs)
        # Prefer reporting non-null branch mismatch when data is not None
        if data is not None:
            non_null_errs = [
                errs
                for branch, errs in zip(any_of, branch_errors, strict=False)
                if isinstance(branch, dict) and branch.get("type") != "null"
            ]
            if non_null_errs:
                return non_null_errs[0]
        return branch_errors[0] if branch_errors else [f"{path}: failed schema union check."]

    errors: list[str] = []
    expected_type = resolved.get("type")
    if expected_type is not None and not _matches_json_type(data, expected_type):
        errors.append(f"{path}: expected {expected_type}, got {type(data).__name__}.")
        return errors

    if isinstance(data, dict):
        properties = resolved.get("properties") or {}
        required = list(resolved.get("required") or [])
        for req in required:
            if req not in data or data[req] is None:
                errors.append(f"{path}.{req}: missing required field.")

        additional = resolved.get("additionalProperties")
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
                        root_schema=root,
                    )
                )

    elif isinstance(data, list):
        item_schema = resolved.get("items")
        if isinstance(item_schema, dict):
            for idx, elem in enumerate(data):
                errors.extend(
                    _validate_against_json_schema(
                        elem,
                        item_schema,
                        path=f"{path}[{idx}]",
                        reject_unknown_fields=reject_unknown_fields,
                        root_schema=root,
                    )
                )

    enum_values = resolved.get("enum")
    if isinstance(enum_values, list) and data not in enum_values:
        errors.append(f"{path}: value {data!r} must be one of {enum_values}.")

    return errors


class StructuredOutputValidator:
    """Validates raw agent text against JSON Schema and Pydantic output models."""

    def __init__(self, *, reject_unknown_fields: bool = True) -> None:
        self.reject_unknown_fields = reject_unknown_fields

    def validate(
        self,
        raw_output: str | dict[str, Any] | None,
        output_schema: dict[str, Any],
        *,
        pydantic_model: type[BaseModel] | None = None,
        repaired: bool = False,
    ) -> ValidationResult:
        """Parse and validate model output, generating bounded repair feedback on error."""
        if isinstance(raw_output, dict):
            raw_output = json.dumps(raw_output)
        if raw_output is None or not str(raw_output).strip():
            errors = ["Model returned empty output; expected valid structured JSON."]
            return ValidationResult(
                status=ValidationStatus.INVALID,
                valid=False,
                errors=errors,
                repair_attempted=repaired,
                repair_feedback=self._build_repair_feedback(
                    errors, output_schema, raw_output=raw_output
                ),
            )

        expected_keys = set((output_schema.get("properties") or {}).keys()) or None
        parsed, parse_error = extract_json_payload(raw_output, expected_keys=expected_keys)
        if parse_error or parsed is None:
            errors = [parse_error or "Invalid JSON output."]
            return ValidationResult(
                status=ValidationStatus.INVALID,
                valid=False,
                errors=errors,
                repair_attempted=repaired,
                repair_feedback=self._build_repair_feedback(
                    errors, output_schema, raw_output=raw_output
                ),
            )

        validation_errors: list[str] = []
        validated_dict = parsed
        if pydantic_model is not None:
            try:
                model_obj = pydantic_model.model_validate(parsed)
                validated_dict = model_obj.model_dump(mode="json")
            except PydanticValidationError as exc:
                for err in exc.errors():
                    loc = ".".join(str(part) for part in err.get("loc", ()))
                    validation_errors.append(
                        f"{loc or '$'}: {err.get('msg', 'validation error')}."
                    )
        if not validation_errors:
            validation_errors = _validate_against_json_schema(
                parsed,
                output_schema,
                reject_unknown_fields=self.reject_unknown_fields,
            )

        if validation_errors:
            return ValidationResult(
                status=ValidationStatus.INVALID,
                valid=False,
                errors=validation_errors,
                repair_attempted=repaired,
                repair_feedback=self._build_repair_feedback(
                    validation_errors, output_schema, raw_output=raw_output
                ),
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
    def _build_repair_feedback(
        errors: list[str],
        output_schema: dict[str, Any],
        *,
        raw_output: str | None = None,
    ) -> str:
        """Create targeted, token-bounded repair instructions naming every invalid field."""
        cap = 25
        shown = errors[:cap]
        error_lines = "\n".join(f"- {err}" for err in shown)
        if len(errors) > cap:
            error_lines += f"\n- ... (+{len(errors) - cap} additional schema/domain errors)"

        contract_checklist = summarize_output_contract(output_schema, max_paths=60)
        compact_schema_str = json.dumps(compact_json_schema(output_schema), separators=(",", ":"))
        prev_section = ""
        if raw_output and raw_output.strip():
            safe_prev = str(scrub_secrets(raw_output.strip()))[:1800]
            prev_section = f"\nPrevious response excerpt (fix ONLY the reported fields while keeping valid project data intact):\n{safe_prev}\n"

        return (
            "Your previous output failed structured JSON validation with these exact errors:\n"
            f"{error_lines}\n"
            f"{prev_section}\n"
            f"{contract_checklist}\n\n"
            "Instructions:\n"
            "1. Keep accurate project facts and upstream IDs intact; NEVER substitute generic "
            "placeholders such as 'Sample Project' or 'N/A'.\n"
            "2. Fix every listed missing field, wrong type, enum, regex ID, and disallowed extra field.\n"
            "3. Respond ONLY with a single valid JSON object matching this schema:\n"
            f"```json\n{compact_schema_str}\n```"
        )


__all__ = [
    "StructuredOutputValidator",
    "extract_json_payload",
]
