"""Authoritative JSON-Schema utilities & contract introspection for TORQ STUDIO agents.

Provides a single Pydantic-backed source of truth for:
1. Token-efficient schema compaction (preserving every structural constraint,
   required list, enum, $ref, and $defs while stripping verbose titles/prose).
2. Recursive resolution of ``$ref`` / ``$defs`` and ``anyOf`` unions so nested
   required field paths (such as ``executive_summary.project_overview`` and
   ``architecture_overview.summary``) are checked and surfaced deterministically.
3. Authoritative 8-specialist contract matrix introspection.
"""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pydantic import BaseModel


def resolve_schema_node(
    node: dict[str, Any],
    root_schema: dict[str, Any],
    *,
    seen_refs: set[str] | None = None,
) -> dict[str, Any]:
    """Resolve JSON Schema ``$ref`` pointers against ``root_schema['$defs']``."""
    defs = root_schema.get("$defs") or root_schema.get("definitions") or {}
    if not isinstance(node, dict):
        return {}
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        visited = set(seen_refs or ())
        if ref in visited:
            return node
        visited.add(ref)
        target_name = ref.rsplit("/", 1)[-1]
        target = defs.get(target_name)
        if isinstance(target, dict):
            merged = dict(target)
            for k, v in node.items():
                if k != "$ref":
                    merged[k] = v
            return resolve_schema_node(merged, root_schema, seen_refs=visited)
    return node


def compact_json_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a compacted copy of ``schema`` retaining every validation constraint.

    Strips verbose ``title`` and multi-sentence ``description`` metadata while
    preserving ``type``, ``properties``, ``required``, ``additionalProperties``,
    ``items``, ``enum``, ``const``, ``anyOf``, ``$ref``, ``$defs``, ``minItems``,
    ``minLength``, ``minimum``, and ``maximum`` constraints.
    """

    def _compact(obj: Any, *, is_defs_entry: bool = False) -> Any:
        if isinstance(obj, list):
            return [_compact(item) for item in obj]
        if not isinstance(obj, dict):
            return obj

        out: dict[str, Any] = {}
        for key, val in obj.items():
            if key in {"title", "default", "examples"}:
                continue
            if key == "description" and isinstance(val, str):
                # Keep only very short enum/hint descriptions; strip multi-line docstrings
                if len(val) > 72 or is_defs_entry:
                    continue
            if key == "$defs" and isinstance(val, dict):
                out[key] = {
                    def_name: _compact(def_schema, is_defs_entry=True)
                    for def_name, def_schema in val.items()
                }
            elif key == "properties" and isinstance(val, dict):
                out[key] = {
                    prop_name: _compact(prop_schema, is_defs_entry=False)
                    for prop_name, prop_schema in val.items()
                }
            else:
                out[key] = _compact(val, is_defs_entry=False)
        return out

    compacted = _compact(copy.deepcopy(schema))
    return compacted if isinstance(compacted, dict) else dict(schema)


def extract_required_field_paths(
    schema: dict[str, Any],
    *,
    max_depth: int = 3,
    include_optional_containers: bool = False,
) -> list[str]:
    """Return dotted paths for mandatory top-level & nested object/array fields."""
    paths: list[str] = []

    def _walk(
        raw_node: dict[str, Any],
        prefix: str,
        depth: int,
        seen_defs: set[str],
    ) -> None:
        ref = raw_node.get("$ref")
        next_seen = set(seen_defs)
        if isinstance(ref, str):
            if ref in next_seen:
                return
            next_seen.add(ref)
        resolved = resolve_schema_node(raw_node, schema, seen_refs=seen_defs)

        # Unwrap non-null branch of anyOf (e.g. SubModel | None)
        any_of = resolved.get("anyOf")
        if isinstance(any_of, list) and "properties" not in resolved:
            non_null = [
                sub
                for sub in any_of
                if isinstance(sub, dict) and sub.get("type") != "null"
            ]
            if len(non_null) == 1:
                resolved = resolve_schema_node(non_null[0], schema, seen_refs=next_seen)

        if depth > max_depth:
            return

        props = resolved.get("properties")
        if not isinstance(props, dict):
            if resolved.get("type") == "array" and isinstance(resolved.get("items"), dict):
                item_prefix = f"{prefix}[]" if prefix else "[]"
                _walk(resolved["items"], item_prefix, depth + 1, next_seen)
            return

        req_set = set(resolved.get("required") or [])
        for field_name, prop_raw in props.items():
            if not isinstance(prop_raw, dict):
                continue
            is_req = field_name in req_set
            full_path = f"{prefix}.{field_name}" if prefix else field_name
            if is_req:
                paths.append(full_path)
            if is_req or include_optional_containers:
                prop_res = resolve_schema_node(prop_raw, schema, seen_refs=next_seen)
                prop_type = prop_res.get("type")
                if prop_type == "object" or "properties" in prop_res or "anyOf" in prop_res:
                    _walk(prop_raw, full_path, depth + 1, next_seen)
                elif prop_type == "array" and isinstance(prop_res.get("items"), dict):
                    _walk(prop_res["items"], f"{full_path}[]", depth + 1, next_seen)

    _walk(schema, "", 1, set())
    return paths


def summarize_output_contract(
    schema: dict[str, Any],
    *,
    max_paths: int = 80,
) -> str:
    """Build a concise human/model-readable checklist of mandatory schema fields."""
    req_paths = extract_required_field_paths(schema, max_depth=3)
    if not req_paths:
        return ""
    lines = ["Mandatory Schema Fields (top-level and nested):"]
    for p in req_paths[:max_paths]:
        lines.append(f"- {p}")
    if len(req_paths) > max_paths:
        lines.append(f"... (+{len(req_paths) - max_paths} deeper nested fields in schema)")
    return "\n".join(lines)


def build_agent_contract_matrix() -> list[dict[str, Any]]:
    """Build the authoritative contract matrix across all 8 specialists from Pydantic models."""
    from torq_studio.agents.contracts import (
        ENGINEERING_PLANNER_ID,
        REQUIREMENTS_ANALYST_ID,
        SOLUTION_ARCHITECT_ID,
        ArchitectureDesignInput,
        ArchitectureSpecification,
        EngineeringPlan,
        EngineeringPlanningInput,
        RequirementsAnalysisInput,
        RequirementsSpecification,
    )
    from torq_studio.development.contracts import (
        DEVELOPER_AGENT_ID,
        DeveloperChangeProposal,
        DeveloperTaskInput,
    )
    from torq_studio.quality.contracts import (
        CODE_REVIEWER_ID,
        DEBUGGER_AGENT_ID,
        DOCUMENTATION_AGENT_ID,
        QA_ENGINEER_ID,
        CodeReviewInput,
        CodeReviewReport,
        DebuggingInput,
        DebuggingReport,
        DocumentationInput,
        DocumentationPackage,
        QATestInput,
        QATestProposal,
    )

    pairs: list[tuple[str, type[BaseModel], type[BaseModel], str]] = [
        (
            REQUIREMENTS_ANALYST_ID,
            RequirementsAnalysisInput,
            RequirementsSpecification,
            "Stable IDs OBJ/STK/FR/NFR/ASM/RISK/DEP/OQ-###; full traceability_summary; "
            "no fabricated numeric NFR targets absent from brief.",
        ),
        (
            SOLUTION_ARCHITECT_ID,
            ArchitectureDesignInput,
            ArchitectureSpecification,
            "Echo source_requirements_artifact_id/version; acyclic COMP-### DAG; raw Mermaid "
            "flowchart containing every COMP-###; complete requirement_traceability.",
        ),
        (
            ENGINEERING_PLANNER_ID,
            EngineeringPlanningInput,
            EngineeringPlan,
            "Echo upstream artifact IDs/versions; acyclic TASK-###/EPIC-###/MS-### DAG; exact "
            "dependency_graph & topological implementation_sequence; honest readiness_report.",
        ),
        (
            DEVELOPER_AGENT_ID,
            DeveloperTaskInput,
            DeveloperChangeProposal,
            "Match input task_id; supply expected_original_sha256 for UPDATE/DELETE; "
            "allowlisted argv StructuredCommandRequests only.",
        ),
        (
            CODE_REVIEWER_ID,
            CodeReviewInput,
            CodeReviewReport,
            "Match project/workflow/plan refs; never VERDICT=APPROVED with OPEN CRITICAL/HIGH "
            "findings; cite only verified files/line ranges.",
        ),
        (
            QA_ENGINEER_ID,
            QATestInput,
            QATestProposal,
            "Match project/workflow/requirements refs; design traceable QATestCases; propose "
            "allowlisted validation commands only.",
        ),
        (
            DEBUGGER_AGENT_ID,
            DebuggingInput,
            DebuggingReport,
            "Match project/workflow; non-empty observed_evidence; VERIFIED/CONFIRMED hypotheses "
            "require supporting_evidence; conceptual proposed_remediation.",
        ),
        (
            DOCUMENTATION_AGENT_ID,
            DocumentationInput,
            DocumentationPackage,
            "Match project/workflow; ground docs in verified files/commands; API/DATABASE docs "
            "COMPLETE only when verified evidence exists.",
        ),
    ]
    matrix: list[dict[str, Any]] = []
    for agent_id, in_cls, out_cls, invariants in pairs:
        out_schema = out_cls.model_json_schema()
        req_paths = extract_required_field_paths(out_schema, max_depth=3)
        matrix.append(
            {
                "agent_id": agent_id,
                "input_model": in_cls.__name__,
                "output_model": out_cls.__name__,
                "top_level_required": list(out_schema.get("required") or []),
                "nested_required_paths": req_paths,
                "domain_invariants": invariants,
            }
        )
    return matrix


__all__ = [
    "build_agent_contract_matrix",
    "compact_json_schema",
    "extract_required_field_paths",
    "resolve_schema_node",
    "summarize_output_contract",
]
