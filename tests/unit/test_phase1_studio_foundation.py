"""Phase 1 foundation tests for TORQ STUDIO identity, config, errors, logging, CLI, and UI."""

from __future__ import annotations

import importlib.metadata
import logging
import os
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

if TYPE_CHECKING:
    from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from typer.testing import CliRunner

import torq_studio
from torq_code.errors import PathTraversalError, TorqError
from torq_code.gateway import ProviderHealth
from torq_code.ui.app import create_ui_app
from torq_studio.cli import app as studio_cli_app
from torq_studio.config import ProviderName, StudioSettings
from torq_studio.errors import (
    AgentExecutionError,
    ApprovalRequiredError,
    ArtifactValidationError,
    DependencyResolutionError,
    StudioError,
    WorkflowError,
    WorkflowTransitionError,
)
from torq_studio.logging import SecretRedactionFilter, configure_studio_logging, get_studio_logger


def test_package_import_and_distribution_metadata() -> None:
    """Verify torq_studio package exports and torq-studio distribution metadata."""
    assert torq_studio.__app_name__ == "TORQ STUDIO"
    assert torq_studio.__version__ == "0.1.0"
    assert torq_studio.__app_tagline__ == "Local-first Agentic Software Factory"

    meta = importlib.metadata.metadata("torq-studio")
    assert meta["Name"] == "torq-studio"
    assert meta["Version"] == "0.1.0"


def test_studio_settings_secure_defaults() -> None:
    """StudioSettings preserves local-only privacy defaults and Phase 8 concurrency defaults."""
    settings = StudioSettings(_env_file=None)
    assert settings.allow_cloud_inference is False
    assert settings.allow_cloud_code_context is False
    assert settings.allow_paid_providers is False
    assert settings.max_concurrent_developers == 2
    assert settings.max_concurrent_agents == 4
    assert settings.max_workflow_steps == 150
    assert settings.max_workflow_retries == 3
    assert settings.workflow_stage_timeout_seconds == 1800
    assert settings.agent_execution_timeout_seconds == 900
    assert settings.studio_max_agent_iterations == 30
    assert settings.max_tool_calls_per_execution == 40
    assert settings.max_command_executions_per_task == 20
    assert settings.model_request_timeout_seconds == 180
    assert settings.groq_request_timeout_seconds == 180
    assert settings.gemini_request_timeout_seconds == 180
    assert settings.ollama_request_timeout_seconds == 300
    assert settings.enable_workflow_recovery is True
    assert settings.artifact_storage_relpath == ".torq/artifacts"


def test_studio_settings_rejects_unsafe_concurrency_and_paths(tmp_path: Path) -> None:
    """Rejects concurrent developer > hard ceiling (4) and unsafe artifact/workspace paths."""
    with pytest.raises(ValidationError):
        StudioSettings(_env_file=None, max_concurrent_developers=5)

    with pytest.raises(ValidationError):
        StudioSettings(_env_file=None, artifact_storage_relpath="../outside")

    with pytest.raises(ValidationError):
        StudioSettings(_env_file=None, artifact_storage_relpath="/etc/artifacts")

    settings = StudioSettings(_env_file=None, studio_data_dir=tmp_path / "studio_data")
    db_path = settings.resolve_studio_db_path(create_parent=False)
    assert db_path.name == "studio.db"
    assert not db_path.exists()

    ws = tmp_path / "repo"
    ws.mkdir()
    art_dir = settings.resolve_workspace_artifacts_dir(ws, workflow_id="wf-001", create=True)
    assert art_dir.is_dir()
    assert art_dir == (ws / ".torq" / "artifacts" / "wf-001").resolve()

    with pytest.raises(PathTraversalError):
        settings.resolve_workspace_artifacts_dir(ws, workflow_id="../escape")


def test_studio_settings_env_parsing_and_secret_masking(tmp_path: Path) -> None:
    """Environment overrides load properly and never leak secrets in repr or safe display."""
    with patch.dict(
        os.environ,
        {
            "GEMINI_API_KEY": "AIzaSecretTestKey1234567890",
            "MAX_WORKFLOW_STEPS": "80",
            "STUDIO_LOG_LEVEL": "debug",
            "STUDIO_DATA_DIR": str(tmp_path / "torq_home"),
        },
    ):
        settings = StudioSettings(_env_file=None)
        assert settings.max_workflow_steps == 80
        assert settings.studio_log_level == "DEBUG"
        assert "AIzaSecretTestKey1234567890" not in repr(settings)
        display = settings.get_safe_studio_display()
        assert display["gemini_api_key"] == "***configured***"
        assert "AIzaSecretTestKey1234567890" not in str(display)
        assert display["studio_db_path"].endswith("studio.db")


def test_studio_exception_hierarchy() -> None:
    """Studio exceptions inherit from StudioError -> TorqError and carry structured context."""
    err = WorkflowTransitionError(
        "Illegal transition",
        workflow_id="wf-1",
        from_state="planning",
        to_state="delivered",
        safe_detail="transition blocked",
    )
    assert isinstance(err, WorkflowError)
    assert isinstance(err, StudioError)
    assert isinstance(err, TorqError)
    assert err.workflow_id == "wf-1"
    assert err.from_state == "planning"
    assert err.to_state == "delivered"

    for cls in (
        AgentExecutionError,
        ArtifactValidationError,
        ApprovalRequiredError,
        DependencyResolutionError,
    ):
        assert issubclass(cls, StudioError)
        assert issubclass(cls, TorqError)


def test_studio_logging_redacts_secrets_and_avoids_duplicate_handlers(tmp_path: Path) -> None:
    """configure_studio_logging is idempotent and scrubs secret patterns."""
    log_dir = tmp_path / "logs"
    logger = configure_studio_logging(level="INFO", log_dir=log_dir, enable_file_log=True)
    initial_count = len(logger.handlers)
    logger2 = configure_studio_logging(level="DEBUG", log_dir=log_dir, enable_file_log=True)
    assert logger is logger2
    assert len(logger2.handlers) == initial_count

    record = logging.LogRecord(
        name="torq_studio.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Using key gsk_1234567890abcdefghijklmno",
        args=(),
        exc_info=None,
    )
    filt = SecretRedactionFilter()
    assert filt.filter(record) is True
    assert "gsk_1234567890abcdefghijklmno" not in str(record.msg)
    assert "[REDACTED_SECRET]" in str(record.msg)

    child = get_studio_logger("runtime")
    assert child.name == "torq_studio.runtime"

    for h in list(logger.handlers):
        h.close()
        logger.removeHandler(h)


def test_studio_and_legacy_cli_entrypoints() -> None:
    """Both torq-studio and legacy torq CLIs report coherent commands and version."""
    from torq_code.cli import app as legacy_cli_app

    runner = CliRunner()

    res_help = runner.invoke(studio_cli_app, ["--help"])
    assert res_help.exit_code == 0
    assert "TORQ STUDIO" in res_help.output
    assert "doctor" in res_help.output

    res_ver = runner.invoke(studio_cli_app, ["--version"])
    assert res_ver.exit_code == 0
    assert "TORQ STUDIO v0.1.0" in res_ver.output

    res_doc = runner.invoke(studio_cli_app, ["doctor"])
    assert res_doc.exit_code == 0
    assert "TORQ STUDIO v0.1.0" in res_doc.output
    assert "studio.db" in res_doc.output

    res_cfg = runner.invoke(studio_cli_app, ["config"])
    assert res_cfg.exit_code == 0
    assert "TORQ STUDIO Configuration" in res_cfg.output

    res_legacy_help = runner.invoke(legacy_cli_app, ["--help"])
    assert res_legacy_help.exit_code == 0
    assert "TORQ STUDIO" in res_legacy_help.output

    res_legacy_ver = runner.invoke(legacy_cli_app, ["--version"])
    assert res_legacy_ver.exit_code == 0
    assert "TORQ STUDIO v0.1.0" in res_legacy_ver.output


def test_ui_branding_and_injected_settings_status(tmp_path: Path) -> None:
    """Dashboard HTML shows TORQ STUDIO branding and /api/status honors injected Settings."""
    ws = tmp_path / "StudioApp"
    ws.mkdir()
    settings = StudioSettings(
        _env_file=None,
        groq_api_key="gsk_injected_secret_token_value",
        model_provider_order=[ProviderName.GROQ, ProviderName.OLLAMA],
    )
    app = create_ui_app(
        workspace_root=str(ws),
        settings=settings,
        projects_file=tmp_path / "projects.json",
    )
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    html = client.get("/").text
    assert "<title>TORQ STUDIO — Agentic Software Factory</title>" in html
    assert "Welcome to TORQ STUDIO" in html

    with patch(
        "torq_code.providers.groq_provider.GroqProvider.health_check",
        new_callable=AsyncMock,
        return_value=ProviderHealth.HEALTHY,
    ):
        status_resp = client.get("/api/status", params={"probe": "true"})

    assert status_resp.status_code == 200
    assert "gsk_injected_secret_token_value" not in status_resp.text
    payload = status_resp.json()
    assert payload["provider_details"]["groq"]["configured"] is True
    assert payload["provider_details"]["groq"]["status"] == "healthy"
    assert payload["cloud_inference"] is False
    assert payload["cloud_code_context"] is False
