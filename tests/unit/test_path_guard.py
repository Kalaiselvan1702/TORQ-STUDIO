"""Unit tests for PathGuard fail-closed security enforcement across attack vectors."""

from __future__ import annotations

import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from torq_studio.development.path_guard import PathGuard
from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.errors import WorkspaceSecurityError

if TYPE_CHECKING:
    from pathlib import Path


def test_path_guard_allows_normal_relative_and_safe_config_paths(tmp_path: Path) -> None:
    """Normal project files and allowed .gitignore validate cleanly."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "src").mkdir()
    (ws / "src" / "main.py").write_text("print(1)\n", encoding="utf-8")

    guard = PathGuard(WorkspacePolicy(authorized_project_root=ws))
    rel, resolved = guard.validate_read("src/main.py")
    assert rel == "src/main.py"
    assert resolved == (ws / "src" / "main.py").resolve()

    rel_w, resolved_w = guard.validate_write("./src/helper.py")
    assert rel_w == "src/helper.py"
    assert resolved_w == (ws / "src" / "helper.py").resolve()

    rel_gi, _ = guard.validate_write(".gitignore")
    assert rel_gi == ".gitignore"


@pytest.mark.parametrize(
    "malicious",
    [
        "../outside.py",
        "src/../../outside.py",
        "/etc/passwd",
        "C:\\Windows\\System32\\drivers\\etc\\hosts",
        "E:relative_drive.py",
        "\\\\server\\share\\file.py",
        "//server/share/file.py",
        "src/app.py:ads_stream",
        "src/app\x00.py",
        "%2e%2e%2fsecret.py",
        "%252e%252e/secret.py",
        "~/.ssh/id_rsa",
        "CON",
        "src/NUL.py",
        "COM1.txt",
        "src/foo.py ",
        "src/foo.py.",
        ".env",
        ".env.production",
        "keys/server.pem",
        "secrets.json",
        ".git/config",
        ".torq/studio.db",
        ".hidden_tool/run.py",
        "bin/payload.exe",
    ],
)
def test_path_guard_blocks_all_traversal_device_ads_and_secret_vectors(
    tmp_path: Path, malicious: str
) -> None:
    """PathGuard rejects traversal, drives, UNC, ADS, reserved devices, secrets, and exts."""
    ws = tmp_path / "ws"
    ws.mkdir()
    guard = PathGuard(WorkspacePolicy(authorized_project_root=ws))

    with pytest.raises(WorkspaceSecurityError):
        guard.validate_write(malicious)


def test_path_guard_blocks_case_collision_and_writable_vs_readonly_roots(tmp_path: Path) -> None:
    """Case collisions and read-only root writes are rejected cleanly."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "README.md").write_text("# Docs\n", encoding="utf-8")
    (ws / "src").mkdir()
    (ws / "locked").mkdir()
    (ws / "locked" / "config.py").write_text("X = 1\n", encoding="utf-8")

    guard = PathGuard(
        WorkspacePolicy(
            authorized_project_root=ws,
            authorized_writable_roots=("src", "tests"),
            read_only_roots=("locked",),
        )
    )
    assert guard.validate_read("locked/config.py")[0] == "locked/config.py"
    with pytest.raises(WorkspaceSecurityError):
        guard.validate_write("locked/config.py")
    with pytest.raises(WorkspaceSecurityError):
        guard.validate_write("outside_src.py")

    guard2 = PathGuard(WorkspacePolicy(authorized_project_root=ws))
    with pytest.raises(WorkspaceSecurityError, match="Case collision"):
        guard2.validate_write("readme.md")


def test_path_guard_blocks_symlink_and_windows_junction_escapes(tmp_path: Path) -> None:
    """Symlinks and NTFS junctions targeting directories outside workspace are blocked."""
    ws = tmp_path / "ws"
    outside = tmp_path / "outside"
    ws.mkdir()
    outside.mkdir()
    (outside / "secret.py").write_text("SECRET = 1\n", encoding="utf-8")

    guard = PathGuard(WorkspacePolicy(authorized_project_root=ws))

    # Test symlink if OS permits creating symlinks without elevated privileges
    sym = ws / "sym_out"
    try:
        sym.symlink_to(outside, target_is_directory=True)
    except OSError:
        sym = None
    if sym is not None:
        with pytest.raises(WorkspaceSecurityError, match="symlink or NTFS junction"):
            guard.validate_read("sym_out/secret.py")

    # On Windows, NTFS directory junctions work without Administrator privileges
    cmd_bin = shutil.which("cmd")
    if sys.platform == "win32" and cmd_bin:
        junction = ws / "junc_out"
        proc = subprocess.run(  # noqa: S603
            [cmd_bin, "/c", "mklink", "/J", str(junction), str(outside)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and junction.exists():
            try:
                with pytest.raises(WorkspaceSecurityError, match="symlink or NTFS junction"):
                    guard.validate_read("junc_out/secret.py")
                with pytest.raises(WorkspaceSecurityError, match="symlink or NTFS junction"):
                    guard.validate_write("junc_out/new.py")
            finally:
                subprocess.run(  # noqa: S603
                    [cmd_bin, "/c", "rmdir", str(junction)],
                    capture_output=True,
                    check=False,
                )
