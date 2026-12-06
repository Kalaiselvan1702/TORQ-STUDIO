"""Regression tests for real defects discovered and fixed during Milestone 9 live execution."""

from __future__ import annotations

from pathlib import Path

import pytest

from torq_code.agent.constraints import extract_task_constraints
from torq_code.config import Settings
from torq_code.errors import ProviderQuotaError
from torq_code.providers.gemini_provider import GeminiProvider


def test_constraints_exclude_negative_mod_targets_and_block_nested_create_file(tmp_path: Path) -> None:
    """Negative clauses protect files from modification and block creating nested same-name files."""
    (tmp_path / "core.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "test_core.py").write_text("assert True\n", encoding="utf-8")
    (tmp_path / "notes.md").write_text("# Keep\n", encoding="utf-8")
    (tmp_path / "legacy.py").write_text("KEEP = True\n", encoding="utf-8")

    prompt = (
        "Modify existing file core.py only to add multiply, and update test_core.py to test multiply. "
        "Do not create any additional files and do not modify notes.md or legacy.py."
    )
    constraints = extract_task_constraints(prompt, str(tmp_path))

    assert constraints.allow_file_creation is False
    assert "core.py" in constraints.target_files
    assert "test_core.py" in constraints.target_files
    assert "notes.md" not in constraints.target_files
    assert "legacy.py" not in constraints.target_files

    assert constraints.validate_tool_call("edit_file", {"path": "core.py"}, str(tmp_path))[0] is True
    assert constraints.validate_tool_call("edit_file", {"path": "notes.md"}, str(tmp_path))[0] is False
    assert constraints.validate_tool_call("edit_file", {"path": "legacy.py"}, str(tmp_path))[0] is False
    assert constraints.validate_tool_call("create_file", {"path": "tests/test_core.py"}, str(tmp_path))[0] is False


def test_gemini_daily_quota_retry_delay_parsing() -> None:
    """Gemini daily 429 retry strings (e.g. '13h5m15s' / retryDelay '47115s') parse real long lockout seconds."""
    gp = GeminiProvider(Settings(gemini_api_key="test-key"))
    raw = (
        "429 RESOURCE_EXHAUSTED. Quota exceeded. Please retry in 13h5m15.8s. "
        "Details: {'retryDelay': '47115s'}"
    )
    with pytest.raises(ProviderQuotaError) as exc_info:
        gp._classify_and_raise(RuntimeError(raw), latency_ms=100.0)
    assert exc_info.value.retry_after_seconds is not None
    assert exc_info.value.retry_after_seconds > 15.0

    gp2 = GeminiProvider(Settings(gemini_api_key="test-key"))
    hms_only = RuntimeError("429 RESOURCE_EXHAUSTED. Please retry in 13h5m15.8s.")
    with pytest.raises(ProviderQuotaError) as exc_info2:
        gp2._classify_and_raise(hms_only, latency_ms=50.0)
    assert exc_info2.value.retry_after_seconds is not None
    assert exc_info2.value.retry_after_seconds > 47000.0
