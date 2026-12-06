"""Unit tests for workspace security."""

import os
import pytest
from pathlib import Path
from unittest.mock import patch

from torq_code.workspace import (
    resolve_safe_path,
    is_secret_path,
    is_excluded_dir,
    is_binary_file,
    get_workspace_tree,
    validate_workspace_access,
)
from torq_code.errors import PathTraversalError, SecretAccessError


class TestPathSafety:
    """Test path traversal and boundary enforcement."""

    def test_valid_relative_path(self, tmp_path):
        """Normal relative paths should resolve within workspace."""
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "test.py").touch()
        result = resolve_safe_path(str(tmp_path), "src/test.py")
        assert result == (tmp_path / "src" / "test.py").resolve()

    def test_traversal_blocked(self, tmp_path):
        """Paths with .. that escape workspace must be blocked."""
        with pytest.raises(PathTraversalError):
            resolve_safe_path(str(tmp_path), "../../etc/passwd")

    def test_deep_traversal_blocked(self, tmp_path):
        """Deep traversal attempts must be blocked."""
        with pytest.raises(PathTraversalError):
            resolve_safe_path(str(tmp_path), "foo/bar/../../../..")

    def test_absolute_path_outside_workspace(self, tmp_path):
        """Absolute paths outside workspace must be blocked."""
        with pytest.raises(PathTraversalError):
            resolve_safe_path(str(tmp_path), "C:\\Windows\\System32\\config")

    def test_dot_path_resolves_to_workspace(self, tmp_path):
        """'.' should resolve to the workspace root."""
        result = resolve_safe_path(str(tmp_path), ".")
        assert result == tmp_path.resolve()


class TestSecretFiltering:
    """Test secret/credential file detection."""

    def test_env_file_is_secret(self):
        assert is_secret_path(Path(".env"))
        assert is_secret_path(Path("config/.env"))
        assert is_secret_path(Path(".env.local"))
        assert is_secret_path(Path(".env.production"))

    def test_private_key_is_secret(self):
        assert is_secret_path(Path("server.key"))
        assert is_secret_path(Path("cert.pem"))
        assert is_secret_path(Path("keystore.p12"))

    def test_ssh_directory_is_secret(self):
        assert is_secret_path(Path(".ssh/id_rsa"))
        assert is_secret_path(Path(".ssh/known_hosts"))

    def test_source_files_not_secret(self):
        """Normal source files should not be flagged."""
        assert not is_secret_path(Path("src/main.py"))
        assert not is_secret_path(Path("README.md"))
        assert not is_secret_path(Path("pyproject.toml"))

    def test_validate_access_blocks_secrets(self, tmp_path):
        """Full validation chain blocks secret files."""
        env_file = tmp_path / ".env"
        env_file.write_text("SECRET=value")
        with pytest.raises(SecretAccessError):
            validate_workspace_access(str(tmp_path), ".env")


class TestExcludedDirectories:
    """Test directory exclusion."""

    def test_git_excluded(self):
        assert is_excluded_dir(".git")

    def test_venv_excluded(self):
        assert is_excluded_dir(".venv")
        assert is_excluded_dir("venv")

    def test_node_modules_excluded(self):
        assert is_excluded_dir("node_modules")

    def test_pycache_excluded(self):
        assert is_excluded_dir("__pycache__")

    def test_src_not_excluded(self):
        assert not is_excluded_dir("src")
        assert not is_excluded_dir("tests")


class TestBinaryDetection:
    """Test binary file detection."""

    def test_exe_is_binary(self):
        assert is_binary_file(Path("app.exe"))

    def test_image_is_binary(self):
        assert is_binary_file(Path("logo.png"))
        assert is_binary_file(Path("photo.jpg"))

    def test_python_not_binary(self):
        assert not is_binary_file(Path("script.py"))

    def test_markdown_not_binary(self):
        assert not is_binary_file(Path("README.md"))


class TestWorkspaceTree:
    """Test workspace tree generation."""

    def test_simple_tree(self, tmp_path):
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "main.py").write_text("print('hello')")
        (tmp_path / "README.md").write_text("# Test")

        tree = get_workspace_tree(str(tmp_path))
        assert any("src/" in entry for entry in tree)
        assert any("README.md" in entry for entry in tree)

    def test_excludes_git_dir(self, tmp_path):
        (tmp_path / ".git").mkdir()
        (tmp_path / ".git" / "config").write_text("[core]")
        (tmp_path / "src.py").write_text("")

        tree = get_workspace_tree(str(tmp_path))
        assert not any(".git" in entry for entry in tree)

    def test_excludes_secret_files(self, tmp_path):
        (tmp_path / ".env").write_text("SECRET=x")
        (tmp_path / "app.py").write_text("")

        tree = get_workspace_tree(str(tmp_path))
        assert not any(".env" in entry for entry in tree)

    def test_max_entries_limit(self, tmp_path):
        for i in range(300):
            (tmp_path / f"file_{i}.txt").write_text(f"content {i}")

        tree = get_workspace_tree(str(tmp_path), max_entries=10)
        assert len(tree) <= 11  # 10 + truncation message
