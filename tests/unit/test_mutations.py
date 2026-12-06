"""Unit tests for controlled file mutation tools."""

import pytest
from pathlib import Path

from torq_code.tools.mutations import (
    ApplyPatchTool,
    CreateFileTool,
    WriteFileTool,
    generate_unified_diff,
)


@pytest.mark.asyncio
async def test_create_file_success(tmp_path):
    tool = CreateFileTool()
    result = await tool.execute(
        {"path": "subdir/hello.txt", "content": "Hello World!"},
        workspace_root=str(tmp_path),
    )
    assert result.success
    created_file = tmp_path / "subdir" / "hello.txt"
    assert created_file.exists()
    assert created_file.read_text(encoding="utf-8") == "Hello World!"


@pytest.mark.asyncio
async def test_create_file_fails_if_exists(tmp_path):
    existing = tmp_path / "exists.txt"
    existing.write_text("Existing", encoding="utf-8")

    tool = CreateFileTool()
    result = await tool.execute(
        {"path": "exists.txt", "content": "New"},
        workspace_root=str(tmp_path),
    )
    assert not result.success
    assert "already exists" in result.error


@pytest.mark.asyncio
async def test_write_file_overwrites_with_diff(tmp_path):
    target = tmp_path / "doc.txt"
    target.write_text("Line 1\nLine 2\n", encoding="utf-8")

    tool = WriteFileTool()
    result = await tool.execute(
        {"path": "doc.txt", "content": "Line 1\nLine 2 Modified\nLine 3\n"},
        workspace_root=str(tmp_path),
    )
    assert result.success
    assert "Line 2 Modified" in target.read_text(encoding="utf-8")
    assert "Diff:" in result.output


@pytest.mark.asyncio
async def test_apply_patch_success(tmp_path):
    target = tmp_path / "code.py"
    target.write_text("def hello():\n    return 'old'\n", encoding="utf-8")

    tool = ApplyPatchTool()
    result = await tool.execute(
        {
            "path": "code.py",
            "target_content": "return 'old'",
            "replacement_content": "return 'new'",
        },
        workspace_root=str(tmp_path),
    )
    assert result.success
    assert "return 'new'" in target.read_text(encoding="utf-8")
    assert "Diff:" in result.output


@pytest.mark.asyncio
async def test_apply_patch_not_found(tmp_path):
    target = tmp_path / "code.py"
    target.write_text("print('hello')", encoding="utf-8")

    tool = ApplyPatchTool()
    result = await tool.execute(
        {
            "path": "code.py",
            "target_content": "nonexistent snippet",
            "replacement_content": "new",
        },
        workspace_root=str(tmp_path),
    )
    assert not result.success
    assert "target_content not found" in result.error


@pytest.mark.asyncio
async def test_apply_patch_multiple_matches_rejected(tmp_path):
    target = tmp_path / "code.py"
    target.write_text("foo = 1\nfoo = 1\n", encoding="utf-8")

    tool = ApplyPatchTool()
    result = await tool.execute(
        {
            "path": "code.py",
            "target_content": "foo = 1",
            "replacement_content": "foo = 2",
        },
        workspace_root=str(tmp_path),
    )
    assert not result.success
    assert "matched 2 times" in result.error


@pytest.mark.asyncio
async def test_apply_patch_trailing_newline_tolerance(tmp_path):
    target = tmp_path / "calc.py"
    # File without trailing newline
    target.write_text("def add(a, b):\n    return a + b", encoding="utf-8")

    tool = ApplyPatchTool()
    # Model target has trailing newline
    result = await tool.execute(
        {
            "path": "calc.py",
            "target_content": "def add(a, b):\n    return a + b\n",
            "replacement_content": "def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n",
        },
        workspace_root=str(tmp_path),
    )
    assert result.success
    assert "def sub" in target.read_text(encoding="utf-8")
