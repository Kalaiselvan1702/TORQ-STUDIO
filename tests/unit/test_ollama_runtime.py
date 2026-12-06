"""Unit tests for OllamaRuntimeManager and background auto-startup."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from torq_code.config import Settings
from torq_code.providers.ollama_runtime import OllamaRuntimeManager
from torq_code.providers.ollama_provider import OllamaProvider


class TestOllamaRuntimeManager:
    """Test suite for Ollama process discovery, health checking, and background launch."""

    def test_singleton_pattern(self):
        """Ensure get_instance returns the same singleton."""
        mgr1 = OllamaRuntimeManager.get_instance()
        mgr2 = OllamaRuntimeManager.get_instance()
        assert mgr1 is mgr2

    def test_find_ollama_executable(self):
        """Test executable discovery via shutil.which and fallback directories."""
        mgr = OllamaRuntimeManager()
        exe = mgr.find_ollama_executable()
        # On this system, Ollama is installed
        if exe:
            assert "ollama" in exe.lower()

    def test_is_model_installed_exact_and_fuzzy(self):
        """Test model tag resolution logic."""
        mgr = OllamaRuntimeManager()
        models = [
            {"name": "Qwen2.5-Coder:7B"},
            {"name": "deepseek-r1:7B"},
            {"name": "phi4-mini:latest"},
        ]

        # Exact case-insensitive match
        assert mgr.is_model_installed_in_list("qwen2.5-coder:7b", models) is True
        assert mgr.is_model_installed_in_list("Qwen2.5-Coder:7B", models) is True
        assert mgr.is_model_installed_in_list("qwen2.5-coder", models) is True
        assert mgr.is_model_installed_in_list("deepseek-r1", models) is True
        assert mgr.is_model_installed_in_list("llama3:8b", models) is False

    @pytest.mark.asyncio
    async def test_ensure_running_already_reachable(self):
        """When Ollama is already reachable, ensure_running should return True immediately."""
        mgr = OllamaRuntimeManager()
        with patch.object(mgr, "is_server_reachable", new_callable=AsyncMock) as mock_reach:
            mock_reach.return_value = True
            with patch.object(mgr, "start_background_process") as mock_start:
                ok, msg = await mgr.ensure_running(timeout=1.0)
                assert ok is True
                assert "already running" in msg
                mock_start.assert_not_called()

    @pytest.mark.asyncio
    async def test_ensure_running_spawns_process_when_unreachable(self):
        """When unreachable, ensure_running should start background process and wait for ready."""
        mgr = OllamaRuntimeManager()
        # 1st call unreachable, 2nd call reachable
        reach_results = [False, False, True]

        async def fake_reachable(timeout=None):
            return reach_results.pop(0) if reach_results else True

        with patch.object(mgr, "is_server_reachable", side_effect=fake_reachable):
            with patch.object(mgr, "find_ollama_executable", return_value="C:\\path\\to\\ollama.exe"):
                with patch.object(mgr, "start_background_process", return_value=(True, "Started")) as mock_start:
                    ok, msg = await mgr.ensure_running(timeout=2.0)
                    assert ok is True
                    assert "operational" in msg
                    mock_start.assert_called_once()

    @pytest.mark.asyncio
    async def test_ensure_running_fails_when_no_executable(self):
        """When unreachable and no executable exists, should return False gracefully."""
        mgr = OllamaRuntimeManager()
        with patch.object(mgr, "is_server_reachable", new_callable=AsyncMock, return_value=False):
            with patch.object(mgr, "find_ollama_executable", return_value=None):
                ok, msg = await mgr.ensure_running(timeout=1.0)
                assert ok is False
                assert "not installed" in msg


class TestOllamaProviderModelResolution:
    """Test suite for OllamaProvider model name resolution."""

    @pytest.mark.asyncio
    async def test_resolve_actual_model_name_case_insensitive(self):
        """Ensure lowercase config resolves to exact installed tag (e.g. Qwen2.5-Coder:7B)."""
        settings = Settings(ollama_model="qwen2.5-coder:7b")
        provider = OllamaProvider(settings)

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "models": [
                {"name": "Qwen2.5-Coder:7B"},
                {"name": "deepseek-r1:7B"},
            ]
        }

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_resp

        resolved = await provider._resolve_actual_model_name(mock_client)
        assert resolved == "Qwen2.5-Coder:7B"
