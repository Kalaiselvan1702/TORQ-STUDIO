"""Task Constraints Engine for TORQ CODE.

Extracts, maintains, and enforces explicit user constraints throughout
the entire agent loop:
- Primary objective
- Target workspace
- Explicit target files
- Permitted operations
- Prohibited operations
- File creation restrictions
- File deletion restrictions
- Reference attachments (isolated from workspace mutations)
- Expected final workspace state
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Optional
from pydantic import BaseModel, Field

from torq_code.workspace import canonicalize_workspace_path


def _paths_match(candidate: str, reference: str) -> bool:
    """Compare normalized workspace-relative paths with Windows case-insensitivity.

    Basename matching is permitted only when the constraint reference itself
    did not specify a subdirectory separator.
    """
    c_slash = candidate.replace("\\", "/").strip("/")
    r_slash = reference.replace("\\", "/").strip("/")
    if not c_slash or not r_slash:
        return False
    c_norm = os.path.normcase(c_slash)
    r_norm = os.path.normcase(r_slash)
    if c_norm == r_norm:
        return True
    if "/" not in r_slash and Path(c_slash).name.lower() == Path(r_slash).name.lower():
        return True
    return False


class TaskConstraints(BaseModel):
    """Immutable constraints governing an individual agent task execution."""

    objective: str
    target_workspace: str
    target_files: list[str] = Field(default_factory=list)
    require_target_modification: bool = False
    allow_file_creation: bool = True
    allow_file_deletion: bool = True
    explicit_deletions: list[str] = Field(default_factory=list)
    protected_deletions: list[str] = Field(default_factory=list)
    permitted_operations: list[str] = Field(default_factory=list)
    prohibited_operations: list[str] = Field(default_factory=list)
    reference_attachments: list[str] = Field(default_factory=list)
    expected_final_state: str = ""

    def to_system_prompt_block(self) -> str:
        """Render explicit markdown constraints for system prompt injection."""
        lines = [
            "### ACTIVE TASK CONSTRAINTS (MANDATORY & ENFORCED)",
            f"- Primary Objective: {self.objective}",
            f"- Target Workspace: {self.target_workspace}",
        ]

        if self.target_files:
            lines.append(f"- Explicit Target Files: {', '.join(self.target_files)}")
            lines.append("  You MUST focus modifications strictly on these files. Do NOT touch unrelated files.")

        if not self.allow_file_creation:
            if self.target_files:
                lines.append(
                    f"- File Creation: Restricted strictly to the target files ({', '.join(self.target_files)}). "
                    "You must NOT create any additional files, helper scripts, test files, or folders. "
                    "If a target file does not exist yet, initialize it using `create_file`. If it exists, update it using `edit_file`."
                )
            else:
                lines.append(
                    "- File Creation: STRICTLY PROHIBITED. You must NOT call `create_file` or create any new files, "
                    "packages, test directories, or documentation. Use `edit_file` or `apply_patch` on existing files only."
                )
        else:
            lines.append("- File Creation: Permitted only where strictly necessary for task completion.")

        if self.explicit_deletions:
            lines.append(f"- Explicit Deletions Requested: {', '.join(self.explicit_deletions)}")
        if self.protected_deletions:
            lines.append(f"- Protected From Deletion: {', '.join(self.protected_deletions)} (NEVER DELETE)")
        elif not self.allow_file_deletion:
            lines.append("- File Deletion: PROHIBITED. Do not delete files or directories.")

        if self.reference_attachments:
            lines.append(f"- Reference Attachments Provided: {', '.join(self.reference_attachments)}")
            lines.append(
                "  IMPORTANT: Reference attachments are context materials for reading ONLY. "
                "Do NOT attempt to recreate, write, or copy reference attachments into the workspace as new files."
            )

        if self.expected_final_state:
            lines.append(f"- Expected Final State: {self.expected_final_state}")

        return "\n".join(lines)

    def validate_tool_call(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        workspace_root: str,
    ) -> tuple[bool, str]:
        """Validate whether a candidate tool call complies with active task constraints."""
        target_path_raw = arguments.get("path") or arguments.get("source_path") or ""
        canonical_target = canonicalize_workspace_path(workspace_root, target_path_raw) if target_path_raw else ""

        # 1. Enforce file creation prohibition
        if tool_name in ("create_file", "create_directory"):
            if not self.allow_file_creation:
                # Permit create_file only if the canonical relative path matches an explicit target_file exactly
                canon_cmp = canonical_target.replace("\\", "/").lstrip("./").lower()
                is_target_file = (
                    tool_name == "create_file"
                    and any(canon_cmp == tf.replace("\\", "/").lstrip("./").lower() for tf in self.target_files)
                )
                if not is_target_file:
                    return (
                        False,
                        f"CONSTRAINT VIOLATION: File creation is strictly prohibited for this task by user constraints "
                        f"('Do not create any additional files'). You must only modify existing target files: {self.target_files}"
                    )

        # 2. Enforce target file exclusivity when creation is prohibited
        if tool_name in ("create_file", "write_file", "edit_file", "apply_patch"):
            if not self.allow_file_creation and self.target_files and canonical_target:
                is_allowed = any(_paths_match(canonical_target, tf) for tf in self.target_files)
                if not is_allowed:
                    return (
                        False,
                        f"CONSTRAINT VIOLATION: Modifying or creating '{canonical_target}' is prohibited. "
                        f"User instructions restricted modifications strictly to: {self.target_files}"
                    )

        # 3. Enforce deletion constraints
        if tool_name in ("delete_file", "delete_directory", "delete_directory_recursive"):
            # Check protected files/directories first
            if self.protected_deletions and canonical_target:
                c_norm = os.path.normcase(canonical_target.replace("\\", "/").strip("/"))
                for pd in self.protected_deletions:
                    pd_norm = os.path.normcase(pd.replace("\\", "/").strip("/"))
                    if _paths_match(canonical_target, pd) or c_norm.startswith(f"{pd_norm}/"):
                        return (
                            False,
                            f"CONSTRAINT VIOLATION: Deleting '{canonical_target}' is strictly prohibited. "
                            f"Protected paths: {self.protected_deletions}"
                        )

            # If explicit deletions were requested, allow those targets and any contents within them
            if self.explicit_deletions:
                c_norm = os.path.normcase(canonical_target.replace("\\", "/").strip("/"))
                is_explicit = any(
                    _paths_match(canonical_target, ed)
                    or c_norm.startswith(f"{os.path.normcase(ed.replace(chr(92), '/').strip('/'))}/")
                    for ed in self.explicit_deletions
                )
                if not is_explicit and not self.allow_file_deletion:
                    return (
                        False,
                        f"CONSTRAINT VIOLATION: Deleting '{canonical_target}' is not permitted. "
                        f"Only explicit deletions requested: {self.explicit_deletions}"
                    )
            elif not self.allow_file_deletion:
                return (
                    False,
                    "CONSTRAINT VIOLATION: File or directory deletion is prohibited by task constraints."
                )

        # 4. Enforce reference attachment protection (do not recreate attachments as new files)
        if tool_name == "create_file" and self.reference_attachments and canonical_target:
            if any(_paths_match(canonical_target, ra) for ra in self.reference_attachments):
                return (
                    False,
                    f"CONSTRAINT VIOLATION: '{canonical_target}' is a reference attachment provided for context only. "
                    "Do not recreate attached reference files in the workspace."
                )

        return (True, "")


def extract_task_constraints(
    task: str,
    workspace_root: str,
    attached_files: Optional[list[Any]] = None,
) -> TaskConstraints:
    """Analyze user prompt and execution context to extract binding constraints."""
    task_lower = task.lower()
    
    # 1. Detection of file creation restrictions
    no_create_patterns = [
        r"(?:do\s+not|don't|no)\s+(?:create|add|make|introduce)\s+(?:any\s+)?(?:new\s+|additional\s+)?(?:files|code|modules|packages|tests)",
        r"without\s+creating\s+(?:any\s+)?(?:new\s+|additional\s+)?(?:files|modules|code)",
        r"(?:only\s+modify|only\s+edit|modify\s+only|edit\s+only)\b",
        r"modify\s+(?:the\s+)?existing\b",
        r"edit\s+(?:the\s+)?existing\b",
        r"do\s+not\s+create\b",
        r"no\s+additional\s+files\b",
    ]
    allow_creation = not any(re.search(pat, task_lower) for pat in no_create_patterns)

    # 2. Detection of deletion requests, explicit deletion targets, and protected paths
    explicit_deletions: list[str] = []
    protected_deletions: list[str] = []
    allow_deletion = True

    # Split into sentences or clauses to separate positive deletion targets from negative prohibitions
    clauses = [c.strip() for c in re.split(r'\.\s+|\n|;\s+', task) if c.strip()]
    for clause in clauses:
        clause_lower = clause.lower()
        if re.search(r"(?:do\s+not|don't|without|never)\s+(?:delete|remove|deleting|removing)", clause_lower):
            # This clause specifies items protected from deletion
            m = re.search(r"(?:do\s+not|don't|without|never)\s+(?:delete|remove|deleting|removing)\s+(.*)", clause, flags=re.IGNORECASE)
            if m:
                tokens = re.findall(r"([a-zA-Z0-9_\-\./\\]+\.[a-zA-Z0-9_]+|[a-zA-Z0-9_\-\./\\]+)", m.group(1))
                for tok in tokens:
                    clean = tok.strip(".,;:\"' ")
                    if clean and clean.lower() not in ("any", "files", "directories", "folders", "and", "or", "the", "file", "directory"):
                        canon = canonicalize_workspace_path(workspace_root, clean)
                        if canon and canon not in protected_deletions:
                            protected_deletions.append(canon)
            if "delete any" in clause_lower or "without deleting" in clause_lower:
                allow_deletion = False
        else:
            # Positive deletion clause: extract deletion targets
            m = re.search(r"(?:delete|deleting|remove|removing)\s+(?:the\s+)?(.*)", clause, flags=re.IGNORECASE)
            if m:
                tokens = re.findall(r"([a-zA-Z0-9_\-\./\\]+)", m.group(1))
                for tok in tokens:
                    clean = tok.strip(".,;:\"' ")
                    if clean and clean.lower() not in (
                        "directories", "files", "folders", "and", "or", "the",
                        "directory", "file", "using", "delete_directory_recursive",
                        "delete_directory", "delete_file"
                    ):
                        canon = canonicalize_workspace_path(workspace_root, clean)
                        if canon and canon not in explicit_deletions and canon not in protected_deletions:
                            explicit_deletions.append(canon)

    if not explicit_deletions and any(re.search(pat, task_lower) for pat in [r"(?:do\s+not|don't|no)\s+(?:delete|remove)\b", r"without\s+deleting\b"]):
        allow_deletion = False

    # 3. Detection of explicit target files mentioned in the prompt (excluding negatively-protected files)
    protected_modifications: set[str] = set()
    for clause in clauses:
        neg_mod = re.search(
            r"(?:do\s+not|don't|never|without)\s+(?:modify|edit|change|touch|alter|modifying|editing|changing|touching)\s+(.*)",
            clause,
            flags=re.IGNORECASE,
        )
        if neg_mod:
            for tok in re.findall(r"([a-zA-Z0-9_\-\./\\]+\.[a-zA-Z0-9_]+)", neg_mod.group(1)):
                canon = canonicalize_workspace_path(workspace_root, tok.strip(".,;:\"'()"))
                if canon:
                    protected_modifications.add(canon.lower())

    target_files: list[str] = []

    # Scan for filenames with extensions or path separators (filtering numbers like 3.11 and Latin abbreviations)
    candidate_tokens = re.findall(r"([a-zA-Z0-9_\-\.\/\\]+\.[a-zA-Z0-9_]+)", task)
    _non_file_tokens = {"e.g", "i.e", "etc", "v0.1", "v0.2", "v1.0"}
    for tok in candidate_tokens:
        clean_tok = tok.strip(".,;:\"'()")
        if (
            len(clean_tok) > 2
            and not clean_tok.startswith("http")
            and not clean_tok.endswith(".com")
            and not re.fullmatch(r"v?\d+(?:\.\d+)+", clean_tok.lower())
            and clean_tok.lower() not in _non_file_tokens
        ):
            canonical = canonicalize_workspace_path(workspace_root, clean_tok)
            if (
                canonical
                and canonical not in target_files
                and canonical not in explicit_deletions
                and canonical.lower() not in protected_modifications
            ):
                target_files.append(canonical)

    # If the user specifically said "modify X only" or "edit X", prioritize X
    specific_match = re.search(r"(?:modify|edit|update)\s+(?:the\s+)?(?:existing\s+)?([a-zA-Z0-9_\-\.\/\\]+\.[a-zA-Z0-9_]+)", task, flags=re.IGNORECASE)
    if specific_match:
        spec_path = canonicalize_workspace_path(workspace_root, specific_match.group(1).strip(".,;:\"'"))
        if spec_path and spec_path not in target_files:
            target_files.insert(0, spec_path)

    # If the user says "update this version of calculator" without extension
    version_match = re.search(r"(?:update|modify|edit)\s+(?:this\s+version\s+of\s+|this\s+)([a-zA-Z0-9_\-]+)", task, flags=re.IGNORECASE)
    if version_match:
        stem = version_match.group(1).strip()
        if not stem.endswith((".py", ".json", ".md", ".txt", ".toml", ".js", ".html")):
            candidate = f"{stem}.py"
            cand_canon = canonicalize_workspace_path(workspace_root, candidate)
            if cand_canon not in target_files:
                target_files.append(cand_canon)

    # 4. Extraction of reference attachments
    reference_attachments: list[str] = []
    if attached_files:
        for att in attached_files:
            att_path = getattr(att, "path", None) or (att.get("path") if isinstance(att, dict) else str(att))
            att_name = getattr(att, "name", None) or (att.get("name") if isinstance(att, dict) else Path(str(att)).name)
            target_cand = att_path or att_name
            if target_cand:
                canon_target = canonicalize_workspace_path(workspace_root, target_cand)
                reference_attachments.append(canon_target)
                # If prompt mentions updating/modifying the file or version, prioritize it as a target file
                if any(kw in task_lower for kw in ("update", "modify", "edit", "change", "refactor", "add")):
                    if canon_target not in target_files:
                        target_files.append(canon_target)

    # 5. Determine if modification or creation is required
    modification_keywords = (
        "create", "build", "generate", "make", "construct",
        "update", "modify", "edit", "change", "refactor", "fix",
        "implement", "add", "write", "overwrite", "patch", "enhance",
        "extend", "improve"
    )
    is_modification_task = any(re.search(rf"\b{kw}\b", task_lower) for kw in modification_keywords)
    require_modification = is_modification_task and bool(target_files)

    # 6. Summary of expected final state
    expected_state = ""
    if not allow_creation and target_files:
        expected_state = f"Only {', '.join(target_files)} modified. Zero additional files created."
    elif explicit_deletions:
        expected_state = f"Files deleted: {', '.join(explicit_deletions)}."

    return TaskConstraints(
        objective=task.strip(),
        target_workspace=workspace_root,
        target_files=target_files,
        require_target_modification=require_modification,
        allow_file_creation=allow_creation,
        allow_file_deletion=allow_deletion,
        explicit_deletions=explicit_deletions,
        protected_deletions=protected_deletions,
        reference_attachments=reference_attachments,
        expected_final_state=expected_state,
    )
