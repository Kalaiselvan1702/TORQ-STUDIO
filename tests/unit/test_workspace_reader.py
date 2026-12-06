"""Unit tests for WorkspaceReader safe inspection, encoding, binary, and secret checks."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from torq_studio.development.workspace_policy import WorkspacePolicy
from torq_studio.development.workspace_reader import WorkspaceReader
from torq_studio.errors import WorkspaceSecurityError

if TYPE_CHECKING:
    from pathlib import Path


def test_workspace_reader_lists_reads_ranges_and_scrubs_secrets(tmp_path: Path) -> None:
    """Reader inspects structure, reads bounded ranges, and scrubs accidental secret tokens."""
    ws = tmp_path / "repo"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "app.py").write_text(
        "line1\nline2\nKEY = 'gsk_1234567890abcdefghijklmnop'\nline4\n",
        encoding="utf-8",
    )
    (ws / ".env").write_text("SECRET=should_not_appear\n", encoding="utf-8")
    (ws / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")

    reader = WorkspaceReader(WorkspacePolicy(authorized_project_root=ws))
    assert reader.list_directories() == ["src"]
    files = reader.list_files()
    assert "src/app.py" in files
    assert ".env" not in files

    partial = reader.read_file("src/app.py", start_line=2, end_line=3)
    assert partial.start_line == 2
    assert partial.end_line == 3
    assert "gsk_1234567890" not in partial.content
    assert "line1" not in partial.content

    manifests = reader.read_project_manifests()
    assert "pyproject.toml" in manifests


def test_workspace_reader_rejects_binary_invalid_utf8_oversized_and_outside_files(
    tmp_path: Path,
) -> None:
    """Binary null bytes, bad encodings, oversized files, and traversal fail closed."""
    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / "bad_bin.py").write_bytes(b"\x00\x01\x02python\x00")
    (ws / "bad_enc.py").write_bytes(b"\xff\xfeinvalid")
    (ws / "big.txt").write_text("a" * 3000, encoding="utf-8")

    reader = WorkspaceReader(
        WorkspacePolicy(authorized_project_root=ws, max_file_size_bytes=2048)
    )
    with pytest.raises(WorkspaceSecurityError, match="binary"):
        reader.read_file("bad_bin.py")
    with pytest.raises(WorkspaceSecurityError, match="UTF-8"):
        reader.read_file("bad_enc.py")
    with pytest.raises(WorkspaceSecurityError, match="size limit"):
        reader.read_file("big.txt")
    with pytest.raises(WorkspaceSecurityError):
        reader.read_file("../outside.txt")
    with pytest.raises(WorkspaceSecurityError):
        reader.read_file(".env")
