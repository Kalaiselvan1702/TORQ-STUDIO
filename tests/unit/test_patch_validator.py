"""Unit tests for PatchValidator rules: hashes, diffs, duplicates, secrets, and limits."""

from __future__ import annotations

from typing import TYPE_CHECKING

from torq_studio.development.contracts import (
    FileOperation,
    ProposedFileChange,
    compute_sha256_text,
)
from torq_studio.development.patch_validator import PatchValidator
from torq_studio.development.path_guard import PathGuard
from torq_studio.development.workspace_policy import WorkspacePolicy

if TYPE_CHECKING:
    from pathlib import Path


def test_patch_validator_validates_create_and_unified_diff_update(tmp_path: Path) -> None:
    """Valid CREATE and unified_diff UPDATE pass with matching SHA-256 digests."""
    ws = tmp_path / "ws"
    ws.mkdir()
    orig = "def greet():\n    return 'hi'\n"
    (ws / "mod.py").write_text(orig, encoding="utf-8", newline="\n")
    orig_hash = compute_sha256_text(orig)

    policy = WorkspacePolicy(authorized_project_root=ws)
    validator = PatchValidator(policy, PathGuard(policy))

    diff = (
        "--- a/mod.py\n+++ b/mod.py\n@@ -1,2 +1,2 @@\n"
        " def greet():\n-    return 'hi'\n+    return 'hello'\n"
    )
    changes = [
        ProposedFileChange(
            relative_path="mod.py",
            operation=FileOperation.UPDATE,
            expected_original_sha256=orig_hash,
            unified_diff=diff,
            reason="Fix greeting",
            related_task_id="TASK-001",
            related_requirement_ids=["FR-001"],
        ),
        ProposedFileChange(
            relative_path="new_mod.py",
            operation=FileOperation.CREATE,
            new_content="VALUE = 42\n",
            reason="Add constant module",
            related_task_id="TASK-001",
            related_requirement_ids=["FR-001"],
        ),
    ]
    res = validator.validate(
        changes, expected_task_id="TASK-001", allowed_requirement_ids={"FR-001"}
    )
    assert res.valid is True
    assert len(res.resolved_changes) == 2
    assert res.resolved_changes[0].new_text == "def greet():\n    return 'hello'\n"


def test_patch_validator_rejects_hash_mismatch_duplicates_secrets_deletes_and_limits(
    tmp_path: Path,
) -> None:
    """Validator blocks stale hashes, duplicates, secrets, deletes, scope, and size limits."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "existing.py").write_text("X = 1\n", encoding="utf-8")
    existing_hash = compute_sha256_text("X = 1\n")

    policy = WorkspacePolicy(
        authorized_project_root=ws,
        max_file_size_bytes=1024,
        max_changed_files=2,
        allowed_task_target_files=("existing.py", "ok.py"),
    )
    validator = PatchValidator(policy, PathGuard(policy))

    # Wrong original hash
    r_hash = validator.validate(
        [
            ProposedFileChange(
                relative_path="existing.py",
                operation=FileOperation.UPDATE,
                expected_original_sha256="0" * 64,
                new_content="X = 2\n",
                reason="Stale edit",
                related_task_id="TASK-001",
                related_requirement_ids=["FR-001"],
            )
        ],
        expected_task_id="TASK-001",
    )
    assert not r_hash.valid and any("hash" in e.lower() for e in r_hash.errors)

    # Duplicate conflicting paths
    r_dup = validator.validate(
        [
            ProposedFileChange(
                relative_path="ok.py",
                operation=FileOperation.CREATE,
                new_content="A = 1\n",
                reason="Create 1",
                related_task_id="TASK-001",
                related_requirement_ids=["FR-001"],
            ),
            ProposedFileChange(
                relative_path="./ok.py",
                operation=FileOperation.CREATE,
                new_content="A = 2\n",
                reason="Create 2",
                related_task_id="TASK-001",
                related_requirement_ids=["FR-001"],
            ),
        ],
        expected_task_id="TASK-001",
    )
    assert not r_dup.valid and any("Duplicate" in e for e in r_dup.errors)

    # Unauthorized DELETE
    r_del = validator.validate(
        [
            ProposedFileChange(
                relative_path="existing.py",
                operation=FileOperation.DELETE,
                expected_original_sha256=existing_hash,
                reason="Delete",
                related_task_id="TASK-001",
                related_requirement_ids=["FR-001"],
            )
        ],
        expected_task_id="TASK-001",
    )
    assert not r_del.valid and r_del.security_violation is True

    # Embedded secret key in content
    r_sec = validator.validate(
        [
            ProposedFileChange(
                relative_path="ok.py",
                operation=FileOperation.CREATE,
                new_content="KEY = 'gsk_1234567890abcdefghijklmnop'\n",
                reason="Leak secret",
                related_task_id="TASK-001",
                related_requirement_ids=["FR-001"],
            )
        ],
        expected_task_id="TASK-001",
    )
    assert not r_sec.valid and r_sec.security_violation is True

    # Out-of-scope file and size limit
    r_scope = validator.validate(
        [
            ProposedFileChange(
                relative_path="unplanned.py",
                operation=FileOperation.CREATE,
                new_content="Z = 1\n",
                reason="Out of scope",
                related_task_id="TASK-001",
                related_requirement_ids=["FR-001"],
            )
        ],
        expected_task_id="TASK-001",
    )
    assert not r_scope.valid and any("target_files scope" in e for e in r_scope.errors)

    r_size = validator.validate(
        [
            ProposedFileChange(
                relative_path="ok.py",
                operation=FileOperation.CREATE,
                new_content="x" * 2048,
                reason="Too large",
                related_task_id="TASK-001",
                related_requirement_ids=["FR-001"],
            )
        ],
        expected_task_id="TASK-001",
    )
    assert not r_size.valid and any("max_file_size_bytes" in e for e in r_size.errors)
