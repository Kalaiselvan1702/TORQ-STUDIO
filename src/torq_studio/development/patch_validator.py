"""Deterministic validation of ProposedFileChange batches prior to workspace application."""

from __future__ import annotations

import ast
import hashlib
import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from torq_studio.development.contracts import FileOperation, ProposedFileChange
from torq_studio.errors import WorkspaceSecurityError

if TYPE_CHECKING:
    from torq_studio.development.path_guard import PathGuard
    from torq_studio.development.workspace_policy import WorkspacePolicy

_EMBEDDED_SECRET_LITERALS = (
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"gsk_[0-9A-Za-z]{20,}"),
    re.compile(r"sk-ant-[0-9A-Za-z\-_]{16,}"),
    re.compile(r"sk-[0-9A-Za-z]{20,}"),
    re.compile(r"(?:ghp|gho|ghu|ghs)_[0-9A-Za-z]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
)

_HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

_MULTILINE_SYNTAX_SUFFIXES = frozenset({
    ".py",
    ".toml",
    ".sql",
    ".json",
    ".yaml",
    ".yml",
    ".html",
    ".css",
    ".js",
    ".ts",
})


def validate_file_content_integrity(rel_path: str, text: str) -> str | None:
    """Validate multiline formatting (no literal escaped \\n dumps) and parser syntax."""
    suffix = Path(rel_path).suffix.lower()
    if suffix in _MULTILINE_SYNTAX_SUFFIXES:
        # Catch double-escaped LLM dumps such as '[project]\\nname = ...' on a single line.
        if "\n" not in text and len(re.findall(r"(?<!\\)\\n", text)) >= 2:
            return (
                f"Content integrity error in '{rel_path}': found literal '\\\\n' escape sequences "
                "without actual newlines; write actual UTF-8 line breaks."
            )

    if suffix == ".toml":
        try:
            tomllib.loads(text)
        except Exception as exc:
            return f"TOML syntax error in '{rel_path}': {exc}"
    elif suffix == ".json":
        try:
            json.loads(text)
        except Exception as exc:
            return f"JSON syntax error in '{rel_path}': {exc}"
    elif suffix == ".py" and text.strip():
        try:
            ast.parse(text, filename=rel_path)
        except SyntaxError as exc:
            return (
                f"Python syntax error in '{rel_path}' at line {exc.lineno}, "
                f"col {exc.offset}: {exc.msg}"
            )
    return None


def apply_unified_diff_text(original_text: str, unified_diff: str) -> str:
    """Apply a unified diff deterministically onto ``original_text`` or raise ValueError."""
    diff_lines = unified_diff.splitlines()
    if not any(line.startswith("@@ ") for line in diff_lines):
        raise ValueError("Unified diff contains no valid @@ hunk headers.")

    orig_lines = original_text.splitlines()
    ends_with_nl = original_text.endswith("\n")
    result_lines: list[str] = []
    orig_cursor = 0
    idx = 0

    while idx < len(diff_lines):
        line = diff_lines[idx]
        if line.startswith(("--- ", "+++ ")):
            idx += 1
            continue
        match = _HUNK_HEADER_RE.match(line)
        if not match:
            idx += 1
            continue

        orig_start = max(0, int(match.group(1)) - 1)
        if orig_start < orig_cursor or orig_start > len(orig_lines):
            raise ValueError(
                f"Unified diff hunk start line {match.group(1)} is out of bounds."
            )
        result_lines.extend(orig_lines[orig_cursor:orig_start])
        orig_cursor = orig_start
        idx += 1

        while idx < len(diff_lines) and not diff_lines[idx].startswith("@@ "):
            hline = diff_lines[idx]
            if hline.startswith("\\"):
                idx += 1
                continue
            if not hline:
                raise ValueError("Malformed unified diff hunk line.")
            prefix, payload = hline[0], hline[1:]
            if prefix == " ":
                if orig_cursor >= len(orig_lines) or orig_lines[orig_cursor] != payload:
                    raise ValueError(
                        f"Unified diff context mismatch near line {orig_cursor + 1}."
                    )
                result_lines.append(payload)
                orig_cursor += 1
            elif prefix == "-":
                if orig_cursor >= len(orig_lines) or orig_lines[orig_cursor] != payload:
                    raise ValueError(
                        f"Unified diff removal mismatch near line {orig_cursor + 1}."
                    )
                orig_cursor += 1
            elif prefix == "+":
                result_lines.append(payload)
            else:
                raise ValueError(f"Unsupported unified diff line prefix {prefix!r}.")
            idx += 1

    result_lines.extend(orig_lines[orig_cursor:])
    joined = "\n".join(result_lines)
    if ends_with_nl or unified_diff.endswith("\n"):
        joined += "\n"
    return joined


@dataclass(frozen=True)
class ResolvedFileChange:
    """Validated file mutation ready for atomic staging and application."""

    canonical_rel_path: str
    operation: FileOperation
    previous_sha256: str | None
    new_text: str | None
    new_sha256: str | None
    reason: str
    related_task_id: str
    related_requirement_ids: tuple[str, ...]
    new_rel_path: str | None = None


@dataclass
class PatchValidationResult:
    """Outcome of validating an entire proposed changeset."""

    valid: bool
    errors: list[str] = field(default_factory=list)
    security_violation: bool = False
    resolved_changes: list[ResolvedFileChange] = field(default_factory=list)
    total_patch_bytes: int = 0


class PatchValidator:
    """Validates structure, permissions, hashes, sizes, and scope of changesets."""

    def __init__(self, policy: WorkspacePolicy, guard: PathGuard) -> None:
        self.policy = policy
        self.guard = guard

    def validate(
        self,
        changes: list[ProposedFileChange],
        *,
        expected_task_id: str,
        allowed_requirement_ids: set[str] | None = None,
    ) -> PatchValidationResult:
        """Validate every change atomically before any disk modification occurs."""
        errors: list[str] = []
        security_violation = False
        resolved: list[ResolvedFileChange] = []
        seen_paths: dict[str, FileOperation] = {}
        total_bytes = 0

        if len(changes) > self.policy.max_changed_files:
            errors.append(
                f"Changeset modifies {len(changes)} files, exceeding policy limit of "
                f"{self.policy.max_changed_files}."
            )

        for change in changes:
            if change.related_task_id != expected_task_id:
                errors.append(
                    f"Change '{change.relative_path}' targets task '{change.related_task_id}', "
                    f"expected '{expected_task_id}'."
                )
            if allowed_requirement_ids:
                unknown_reqs = [
                    rid
                    for rid in change.related_requirement_ids
                    if rid not in allowed_requirement_ids
                ]
                if unknown_reqs:
                    errors.append(
                        f"Change '{change.relative_path}' references out-of-scope requirement(s): "
                        f"{', '.join(unknown_reqs)}."
                    )

            if change.operation == FileOperation.CREATE and not self.policy.allow_file_creation:
                errors.append(f"CREATE disabled by policy for '{change.relative_path}'.")
                security_violation = True
            elif change.operation == FileOperation.DELETE and not self.policy.allow_file_deletion:
                errors.append(f"DELETE disabled by policy for '{change.relative_path}'.")
                security_violation = True
            elif change.operation == FileOperation.RENAME and not self.policy.allow_file_rename:
                errors.append(f"RENAME disabled by policy for '{change.relative_path}'.")
                security_violation = True

            try:
                rel, target_path = self.guard.validate_write(change.relative_path)
            except WorkspaceSecurityError as exc:
                errors.append(str(exc))
                security_violation = True
                continue

            norm_key = rel.lower()
            if norm_key in seen_paths:
                errors.append(
                    f"Duplicate or conflicting operations for path '{rel}' "
                    f"({seen_paths[norm_key].value} vs {change.operation.value})."
                )
                continue
            seen_paths[norm_key] = change.operation

            if self.policy.allowed_task_target_files:
                allowed_set = {
                    p.replace("\\", "/").strip("/").lower()
                    for p in self.policy.allowed_task_target_files
                }
                if norm_key not in allowed_set:
                    errors.append(
                        f"Target '{rel}' is outside task's authorized target_files scope."
                    )
                    continue

            prev_hash: str | None = None
            final_text: str | None = None
            new_hash: str | None = None

            if change.operation == FileOperation.CREATE:
                if target_path.exists():
                    errors.append(
                        f"CREATE rejected for '{rel}': file already exists on disk."
                    )
                    continue
                if change.new_content is None:
                    errors.append(f"CREATE on '{rel}' requires new_content.")
                    continue
                final_text = change.new_content

            elif change.operation == FileOperation.UPDATE:
                if not target_path.is_file():
                    errors.append(f"UPDATE rejected for '{rel}': target file does not exist.")
                    continue
                raw_disk = target_path.read_bytes()
                prev_hash = hashlib.sha256(raw_disk).hexdigest()
                if prev_hash != (change.expected_original_sha256 or "").lower():
                    errors.append(
                        f"Concurrent modification conflict on '{rel}': disk hash '{prev_hash}' "
                        f"!= expected '{change.expected_original_sha256}'."
                    )
                    continue
                try:
                    orig_text = raw_disk.decode("utf-8")
                except UnicodeDecodeError as exc:
                    errors.append(f"Existing file '{rel}' is not valid UTF-8: {exc}")
                    continue

                if change.unified_diff is not None:
                    try:
                        final_text = apply_unified_diff_text(orig_text, change.unified_diff)
                    except ValueError as exc:
                        errors.append(f"Invalid patch on '{rel}': {exc}")
                        continue
                else:
                    final_text = change.new_content

            elif change.operation == FileOperation.DELETE:
                if not target_path.is_file():
                    errors.append(f"DELETE rejected for '{rel}': file does not exist.")
                    continue
                raw_disk = target_path.read_bytes()
                prev_hash = hashlib.sha256(raw_disk).hexdigest()
                if prev_hash != (change.expected_original_sha256 or "").lower():
                    errors.append(
                        f"DELETE conflict on '{rel}': disk hash mismatch."
                    )
                    continue

            if final_text is not None:
                encoded = final_text.encode("utf-8")
                if len(encoded) > self.policy.max_file_size_bytes:
                    errors.append(
                        f"File '{rel}' size ({len(encoded)} bytes) exceeds max_file_size_bytes "
                        f"({self.policy.max_file_size_bytes})."
                    )
                    continue
                total_bytes += len(encoded)
                if b"\x00" in encoded:
                    errors.append(f"Proposed content for '{rel}' contains null bytes.")
                    security_violation = True
                    continue
                for pat in _EMBEDDED_SECRET_LITERALS:
                    if pat.search(final_text):
                        errors.append(
                            f"Proposed content for '{rel}' appears to contain an embedded secret."
                        )
                        security_violation = True
                        break
                content_err = validate_file_content_integrity(rel, final_text)
                if content_err is not None:
                    errors.append(content_err)
                    continue
                new_hash = hashlib.sha256(encoded).hexdigest()

            resolved.append(
                ResolvedFileChange(
                    canonical_rel_path=rel,
                    operation=change.operation,
                    previous_sha256=prev_hash,
                    new_text=final_text,
                    new_sha256=new_hash,
                    reason=change.reason,
                    related_task_id=change.related_task_id,
                    related_requirement_ids=tuple(change.related_requirement_ids),
                )
            )

        if total_bytes > self.policy.max_total_patch_bytes:
            errors.append(
                f"Cumulative patch size ({total_bytes} bytes) exceeds max_total_patch_bytes "
                f"({self.policy.max_total_patch_bytes})."
            )

        return PatchValidationResult(
            valid=len(errors) == 0,
            errors=errors,
            security_violation=security_violation,
            resolved_changes=resolved if len(errors) == 0 else [],
            total_patch_bytes=total_bytes,
        )


__all__ = [
    "PatchValidationResult",
    "PatchValidator",
    "ResolvedFileChange",
    "apply_unified_diff_text",
    "validate_file_content_integrity",
]
