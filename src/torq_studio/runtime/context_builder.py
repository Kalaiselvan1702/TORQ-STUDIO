"""Bounded, provenance-tracked context construction for TORQ STUDIO agents."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING

from torq_code.ui.session_store import scrub_secrets
from torq_code.workspace import is_secret_path
from torq_studio.runtime.contracts import (
    AgentContext,
    AgentContextItem,
    AgentDefinition,
    AgentInvocation,
)
from torq_studio.runtime.schema_utils import compact_json_schema, summarize_output_contract

if TYPE_CHECKING:
    from torq_studio.runtime.budget import ExecutionBudget

_CODE_SOURCE_TYPES = frozenset(
    {"workspace_file", "code_diff", "repository_context", "source_code", "test_output"}
)


def _is_prohibited_secret_source(source_ref: str) -> bool:
    """Detect whether a context source reference points to a sensitive/secret file."""
    cleaned = source_ref.strip().replace("\\", "/")
    if not cleaned:
        return False
    candidate = Path(cleaned)
    if is_secret_path(candidate):
        return True
    parts_lower = [p.lower() for p in candidate.parts]
    return any(p.startswith(".env") or p in {".ssh", ".gnupg", ".aws"} for p in parts_lower)


class AgentContextBuilder:
    """Constructs bounded, deduplicated, secret-filtered ``AgentContext`` objects."""

    def build(
        self,
        definition: AgentDefinition,
        invocation: AgentInvocation,
        budget: ExecutionBudget,
    ) -> AgentContext:
        """Build bounded context from invocation payload and explicit context items."""
        scrubbed_payload = scrub_secrets(invocation.input_payload)
        payload_json = json.dumps(scrubbed_payload, sort_keys=True, default=str)
        remaining_chars = max(0, budget.max_context_chars - len(payload_json))

        included_items: list[AgentContextItem] = []
        filtered_secrets: list[str] = []
        seen_digests: set[str] = set()
        total_chars = len(payload_json)
        truncated_items = 0
        contains_code = False

        for item in invocation.context_items:
            if _is_prohibited_secret_source(item.source_ref) or _is_prohibited_secret_source(
                item.title
            ):
                filtered_secrets.append(item.source_ref)
                continue

            scrubbed_content = str(scrub_secrets(item.content))
            digest = hashlib.sha256(
                f"{item.source_type}:{scrubbed_content}".encode("utf-8", errors="replace")
            ).hexdigest()
            if digest in seen_digests:
                continue
            seen_digests.add(digest)

            if remaining_chars <= 0:
                truncated_items += 1
                continue

            item_content = scrubbed_content
            if len(item_content) > remaining_chars:
                marker = "\n... [context truncated]"
                slice_len = max(0, remaining_chars - len(marker))
                if slice_len <= 0:
                    truncated_items += 1
                    continue
                item_content = item_content[:slice_len] + marker
                truncated_items += 1

            sanitized_item = AgentContextItem(
                item_id=item.item_id,
                source_type=item.source_type,
                source_ref=item.source_ref,
                title=item.title,
                content=item_content,
                contains_code=item.contains_code or (item.source_type in _CODE_SOURCE_TYPES),
                metadata={k: str(scrub_secrets(v)) for k, v in item.metadata.items()},
            )
            included_items.append(sanitized_item)
            total_chars += len(item_content)
            remaining_chars = max(0, budget.max_context_chars - total_chars)
            if sanitized_item.contains_code:
                contains_code = True

        return AgentContext(
            execution_id=invocation.execution_id,
            agent_id=definition.agent_id,
            system_instructions=definition.system_instructions,
            input_payload=scrubbed_payload if isinstance(scrubbed_payload, dict) else {},
            items=included_items,
            total_chars=total_chars,
            truncated_items=truncated_items,
            filtered_secret_sources=filtered_secrets,
            contains_code_context=contains_code,
        )

    @staticmethod
    def render_user_prompt(context: AgentContext, definition: AgentDefinition) -> str:
        """Render bounded user prompt with provenance tags and output schema contract."""
        lines: list[str] = [
            f"### AGENT ROLE: {definition.role} (id={definition.agent_id}, v{definition.version})",
            "### INPUT PAYLOAD",
            "```json",
            json.dumps(context.input_payload, indent=2, default=str),
            "```",
        ]

        if context.items:
            lines.append("### CONTEXT ITEMS (PROVENANCE-TRACKED)")
            for item in context.items:
                lines.append(
                    f"#### [{item.source_type}] {item.title} (source: {item.source_ref})"
                )
                lines.append(item.content)

        compact_schema = compact_json_schema(definition.output_schema)
        checklist = summarize_output_contract(definition.output_schema, max_paths=80)
        lines.extend(
            [
                "### REQUIRED OUTPUT JSON SCHEMA",
                "Return ONLY a single valid JSON object matching this exact schema "
                "(include every mandatory top-level and nested field; do NOT add unknown fields "
                "or invent placeholders like 'Sample Project' or 'N/A'):",
            ]
        )
        if checklist:
            lines.append(checklist)
        lines.extend(
            [
                "```json",
                json.dumps(compact_schema, separators=(",", ":")),
                "```",
            ]
        )
        return "\n".join(lines)


__all__ = ["AgentContextBuilder"]
