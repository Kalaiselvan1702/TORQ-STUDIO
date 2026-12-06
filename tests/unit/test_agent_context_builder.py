"""Unit tests for AgentContextBuilder size bounds, deduplication, secrets, and provenance."""

from __future__ import annotations

from torq_studio.runtime.budget import ExecutionBudget
from torq_studio.runtime.context_builder import AgentContextBuilder
from torq_studio.runtime.contracts import (
    AgentContextItem,
    AgentDefinition,
    AgentInvocation,
)


def _sample_definition() -> AgentDefinition:
    return AgentDefinition(
        agent_id="ctx_agent",
        name="Context Agent",
        description="Context builder test.",
        role="analyst",
        system_instructions="Inspect context carefully.",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
    )


def test_context_builder_filters_secrets_deduplicates_and_preserves_provenance() -> None:
    """Secret paths and inline secrets are filtered; duplicate items are removed."""
    builder = AgentContextBuilder()
    defn = _sample_definition()
    budget = ExecutionBudget(max_context_chars=2000)

    inv = AgentInvocation(
        agent_id="ctx_agent",
        input_payload={"goal": "Inspect repo", "note": "token=AIzaSecretToken123456789012345"},
        context_items=[
            AgentContextItem(
                source_type="secret_probe",
                source_ref=".env.production",
                title="Env Secrets",
                content="GEMINI_API_KEY=secret",
            ),
            AgentContextItem(
                source_type="secret_probe",
                source_ref="certs/server.pem",
                title="Private Key",
                content="PRIVATE",
            ),
            AgentContextItem(
                source_type="workspace_file",
                source_ref="src/app.py",
                title="Main App",
                content="def main():\n    return 'ok'",
            ),
            AgentContextItem(
                source_type="workspace_file",
                source_ref="src/app_copy.py",
                title="Duplicate App",
                content="def main():\n    return 'ok'",
            ),
        ],
    )

    ctx = builder.build(defn, inv, budget)
    assert ctx.filtered_secret_sources == [".env.production", "certs/server.pem"]
    assert "AIzaSecretToken123456789012345" not in str(ctx.input_payload)
    assert len(ctx.items) == 1
    assert ctx.items[0].source_ref == "src/app.py"
    assert ctx.items[0].source_type == "workspace_file"
    assert ctx.contains_code_context is True

    prompt = builder.render_user_prompt(ctx, defn)
    assert "[workspace_file] Main App (source: src/app.py)" in prompt


def test_context_builder_enforces_max_context_chars() -> None:
    """Context items exceeding max_context_chars are truncated or dropped safely."""
    builder = AgentContextBuilder()
    defn = _sample_definition()
    budget = ExecutionBudget(max_context_chars=256)

    inv = AgentInvocation(
        agent_id="ctx_agent",
        input_payload={"goal": "short"},
        context_items=[
            AgentContextItem(
                source_type="brief",
                source_ref="brief.md",
                title="Large Brief",
                content="A" * 500,
            ),
            AgentContextItem(
                source_type="brief",
                source_ref="extra.md",
                title="Extra Brief",
                content="B" * 200,
            ),
        ],
    )

    ctx = builder.build(defn, inv, budget)
    assert ctx.total_chars <= budget.max_context_chars
    assert ctx.truncated_items >= 1
