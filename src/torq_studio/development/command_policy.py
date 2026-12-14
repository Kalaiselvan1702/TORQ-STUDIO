"""Strict argv-only CommandPolicy blocking shell injection and unsafe host binaries."""

from __future__ import annotations

import ast
import re
import shlex
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

from torq_code.ui.session_store import scrub_secrets
from torq_studio.development.contracts import (
    DEFAULT_MAX_COMMAND_TIMEOUT_SECONDS,
    MAX_EXTENDED_COMMAND_TIMEOUT_SECONDS,
)
from torq_studio.errors import CommandPolicyError, WorkspaceSecurityError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from torq_studio.development.contracts import StructuredCommandRequest
    from torq_studio.development.path_guard import PathGuard

_SHELL_METACHARS = (";", "&&", "||", "|", ">", "<", "`", "$(", "\n", "\r", "\x00")
_SAFE_INLINE_PYTHON_MODULES = frozenset(
    {
        "ast",
        "collections",
        "csv",
        "datetime",
        "difflib",
        "functools",
        "hashlib",
        "html",
        "itertools",
        "json",
        "math",
        "pathlib",
        "re",
        "sqlite3",
        "sys",
        "tomllib",
        "typing",
        "unittest",
    }
)
_FORBIDDEN_PYTHON_CALLS = frozenset(
    {
        "__import__",
        "breakpoint",
        "compile",
        "delattr",
        "eval",
        "exec",
        "globals",
        "input",
        "locals",
        "setattr",
        "vars",
    }
)
_FORBIDDEN_PYTHON_ATTRS = frozenset(
    {
        "system",
        "popen",
        "spawn",
        "spawnl",
        "spawnlp",
        "spawnv",
        "spawnvp",
        "fork",
        "execv",
        "execl",
        "execve",
        "execlp",
        "run",
        "Popen",
        "call",
        "check_call",
        "check_output",
        "rmtree",
        "remove",
        "unlink",
        "rmdir",
        "mkdir",
        "chmod",
        "chown",
        "rename",
        "replace",
        "touch",
        "symlink_to",
        "hardlink_to",
        "write_text",
        "write_bytes",
        "write",
        "writelines",
    }
)
_HOST_ABS_SYSTEM_PREFIXES = (
    "/etc/",
    "/proc/",
    "/sys/",
    "/root/",
    "/var/",
    "/home/",
    "/usr/",
    "/bin/",
    "/sbin/",
    "/dev/",
)


def parse_shell_aware_args(command_line: str) -> list[str]:
    """Tokenize a shell-quoted string with quote/escape awareness (without invoking a shell)."""
    try:
        return shlex.split(command_line, posix=True)
    except ValueError as exc:
        raise CommandPolicyError(
            f"Malformed quoting in command arguments: {exc}",
            safe_detail="recoverable_command_format",
        ) from exc


def find_active_shell_operator(arg: str) -> str | None:
    """Detect forbidden shell metacharacters, distinguishing active vs non-active shell syntax.

    Note: Because validation commands execute as direct argv entries without a shell, ordinary
    flags and paths should never contain shell chaining, substitution, or redirection tokens.
    """
    if "\x00" in arg:
        return "\\x00"
    if "\n" in arg or "\r" in arg:
        return "newline"
    if "$(" in arg:
        return "$("

    in_single = False
    in_double = False
    escaped = False
    n = len(arg)
    i = 0
    while i < n:
        ch = arg[i]
        if escaped:
            escaped = False
            i += 1
            continue
        if ch == "\\" and not in_single:
            escaped = True
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            i += 1
            continue

        # Backticks outside single quotes or unquoted shell chaining / redirections
        if ch == "`" and not in_single:
            return "`"
        if not in_single and not in_double:
            if arg.startswith("&&", i):
                return "&&"
            if arg.startswith("||", i):
                return "||"
            if ch in (";", "|", ">", "<"):
                return ch
        elif ch in (";", "|", ">", "<") or arg.startswith("&&", i) or arg.startswith("||", i):
            # Even quoted shell-chaining tokens in plain non-code CLI args (e.g. "-q;whoami")
            return arg[i : i + 2] if arg.startswith(("&&", "||"), i) else ch
        i += 1
    return None


def _resolve_python_inline_arg_index(exe: str, args: Sequence[str]) -> int | None:
    """Return index of inline Python code argument following ``-c``, if present."""
    if exe != "python":
        return None
    for idx, tok in enumerate(args):
        if tok == "-c":
            return idx + 1 if idx + 1 < len(args) else -1
        if tok.startswith("-c") and len(tok) > 2:
            return idx
    return None


def validate_safe_python_inline_code(code: str, *, exe_raw: str = "python") -> None:
    """Validate bounded read-only inline ``python -c`` code strictly via Python AST."""
    if not code or not code.strip():
        raise CommandPolicyError(
            "Inline 'python -c' code cannot be empty.",
            executable=exe_raw,
            safe_detail="recoverable_command_format",
        )
    if len(code) > 4096:
        raise CommandPolicyError(
            f"Inline 'python -c' payload exceeds maximum 4096 characters ({len(code)}).",
            executable=exe_raw,
            safe_detail="recoverable_command_format",
        )
    if "\x00" in code:
        raise CommandPolicyError(
            "Null byte forbidden in inline 'python -c' code.",
            executable=exe_raw,
            safe_detail="shell metacharacter blocked",
        )
    for pat in _SECRET_ARG_PATTERNS:
        if pat.search(code):
            raise CommandPolicyError(
                f"Secret-like or protected path blocked in inline Python: '{scrub_secrets(code)}'.",
                executable=exe_raw,
                safe_detail="secret argument blocked",
            )

    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        raise CommandPolicyError(
            f"Invalid Python syntax in 'python -c': {exc.msg} (line {exc.lineno}). "
            "Pass a single valid Python snippet as one argument to '-c' or put checks in a pytest test.",
            executable=exe_raw,
            safe_detail="recoverable_python_syntax",
        ) from exc

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_mod = alias.name.split(".", 1)[0]
                if top_mod not in _SAFE_INLINE_PYTHON_MODULES:
                    raise CommandPolicyError(
                        f"Unsafe module import '{alias.name}' blocked inside 'python -c'. "
                        f"Allowed read-only inspection modules: {sorted(_SAFE_INLINE_PYTHON_MODULES)}.",
                        executable=exe_raw,
                        safe_detail="python_c_unsafe_code",
                    )
        elif isinstance(node, ast.ImportFrom):
            top_mod = (node.module or "").split(".", 1)[0]
            if not top_mod or top_mod not in _SAFE_INLINE_PYTHON_MODULES:
                raise CommandPolicyError(
                    f"Unsafe from-import '{node.module}' blocked inside 'python -c'.",
                    executable=exe_raw,
                    safe_detail="python_c_unsafe_code",
                )
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") or node.attr in _FORBIDDEN_PYTHON_ATTRS:
                raise CommandPolicyError(
                    f"Unsafe/mutating attribute '{node.attr}' blocked inside 'python -c'.",
                    executable=exe_raw,
                    safe_detail="python_c_unsafe_code",
                )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                fname = node.func.id
                if fname in _FORBIDDEN_PYTHON_CALLS:
                    raise CommandPolicyError(
                        f"Unsafe builtin call '{fname}()' blocked inside 'python -c'.",
                        executable=exe_raw,
                        safe_detail="python_c_unsafe_code",
                    )
                if fname == "open":
                    # Only permit read-only open(path) / open(path, 'r'/'rb'/'rt')
                    mode_node: ast.AST | None = None
                    if len(node.args) >= 2:
                        mode_node = node.args[1]
                    for kw in node.keywords:
                        if kw.arg == "mode":
                            mode_node = kw.value
                    if mode_node is not None:
                        if not (
                            isinstance(mode_node, ast.Constant)
                            and isinstance(mode_node.value, str)
                            and set(mode_node.value) <= {"r", "b", "t"}
                        ):
                            raise CommandPolicyError(
                                "Write or dynamic open() mode is forbidden inside 'python -c'.",
                                executable=exe_raw,
                                safe_detail="python_c_unsafe_code",
                            )
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            val = node.value
            val_norm = val.replace("\\", "/")
            if any(p == ".." for p in val_norm.split("/")):
                raise CommandPolicyError(
                    f"Parent traversal '..' is forbidden in inline Python string '{val}'.",
                    executable=exe_raw,
                    safe_detail="traversal argument blocked",
                )
            if (
                val_norm.startswith(_HOST_ABS_SYSTEM_PREFIXES)
                or val_norm.startswith("~/")
                or bool(PureWindowsPath(val).drive)
            ):
                raise CommandPolicyError(
                    f"Host/absolute path '{val}' forbidden in inline Python.",
                    executable=exe_raw,
                    safe_detail="absolute path argument blocked",
                )
            for pat in _SECRET_ARG_PATTERNS:
                if pat.search(val):
                    raise CommandPolicyError(
                        f"Protected path/secret pattern blocked in inline Python.",
                        executable=exe_raw,
                        safe_detail="secret argument blocked",
                    )

_DISALLOWED_EXECUTABLES = frozenset(
    {
        "curl",
        "wget",
        "powershell",
        "pwsh",
        "cmd",
        "cmd.exe",
        "bash",
        "sh",
        "zsh",
        "fish",
        "pip",
        "pip3",
        "pipx",
        "conda",
        "uv",
        "poetry",
        "docker",
        "podman",
        "kubectl",
        "az",
        "aws",
        "gcloud",
        "sudo",
        "su",
        "rm",
        "rmdir",
        "del",
        "erase",
        "format",
        "mkfs",
        "dd",
        "chmod",
        "chown",
        "ssh",
        "scp",
        "rsync",
        "nc",
        "ncat",
        "telnet",
        "ftp",
    }
)

_SECRET_ARG_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z\-_]{16,}"),
    re.compile(r"gsk_[0-9A-Za-z]{16,}"),
    re.compile(r"sk-ant-[0-9A-Za-z\-_]{12,}"),
    re.compile(r"sk-[0-9A-Za-z]{16,}"),
    re.compile(r"(?:ghp|gho|ghu|ghs)_[0-9A-Za-z]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"(?:^|[/\\])\.env(?:\.|$)"),
    re.compile(r"(?:^|[/\\])\.ssh(?:[/\\]|$)"),
)

_ALLOWED_PYTHON_MODULES = frozenset({"pytest", "unittest", "py_compile", "ruff", "mypy"})
_ALLOWED_NPM_SCRIPTS = frozenset({"test", "lint", "typecheck", "check"})
_ALLOWED_NPX_TOOLS = frozenset({"vitest", "jest", "eslint", "tsc"})
_ALLOWED_GIT_SUBCOMMANDS = frozenset({"status", "diff"})
_DISALLOWED_GIT_SUBCOMMANDS = frozenset(
    {
        "push",
        "commit",
        "pull",
        "fetch",
        "clone",
        "reset",
        "checkout",
        "clean",
        "remote",
        "config",
        "rebase",
        "merge",
    }
)


_EXTENDABLE_COMMAND_CATEGORIES = ("test", "build", "lint")


def classify_command_category(executable: str, arguments: Sequence[str] = ()) -> str:
    """Classify an allowlisted command into a bounded execution category."""
    exe = executable.strip().lower()
    args = [str(a).strip().lower() for a in arguments]
    if exe == "pytest":
        return "test"
    if exe in {"ruff", "mypy"}:
        return "lint"
    if exe == "git":
        return "vcs"
    if exe == "python":
        if "-m" in args:
            idx = args.index("-m")
            if idx + 1 < len(args):
                mod = args[idx + 1].split(".", 1)[0]
                if mod in {"pytest", "unittest"}:
                    return "test"
                if mod == "py_compile":
                    return "build"
                if mod in {"ruff", "mypy"}:
                    return "lint"
                if mod == "pip":
                    return "package_install"
        return "runtime"
    if exe in {"npm", "npx"}:
        if any(tok in {"test", "vitest", "jest"} for tok in args):
            return "test"
        if any(tok in {"typecheck", "lint", "eslint"} for tok in args):
            return "lint"
        if any(tok in {"build", "tsc"} for tok in args):
            return "build"
        if any(tok in {"install", "ci"} for tok in args):
            return "package_install"
        return "tool"
    if exe == "node":
        return "runtime"
    return "other"


class CommandPolicy(BaseModel):
    """Restrictive argv-only policy governing permitted sandbox validation commands."""

    model_config = ConfigDict(frozen=True)

    allowed_executables: tuple[str, ...] = (
        "python",
        "pytest",
        "ruff",
        "mypy",
        "node",
        "npm",
        "npx",
        "git",
    )
    max_timeout_seconds: int = Field(
        default=DEFAULT_MAX_COMMAND_TIMEOUT_SECONDS,
        ge=1,
        le=MAX_EXTENDED_COMMAND_TIMEOUT_SECONDS,
    )
    extended_timeout_seconds: int | None = Field(
        default=None,
        ge=DEFAULT_MAX_COMMAND_TIMEOUT_SECONDS,
        le=MAX_EXTENDED_COMMAND_TIMEOUT_SECONDS,
    )
    extended_timeout_categories: tuple[str, ...] = _EXTENDABLE_COMMAND_CATEGORIES
    max_arguments: int = Field(default=24, ge=1, le=64)
    allow_package_installs: bool = False
    allow_git_mutations: bool = False
    allow_network: bool = False
    allow_inline_python: bool = True

    def effective_max_timeout_for(
        self,
        executable: str,
        arguments: Sequence[str] = (),
    ) -> int:
        """Return authoritative permitted timeout (seconds) for this command & category."""
        base_limit = int(self.max_timeout_seconds)
        if self.extended_timeout_seconds is None:
            return base_limit
        category = classify_command_category(executable, arguments)
        if category in self.extended_timeout_categories:
            capped = min(
                int(self.extended_timeout_seconds),
                MAX_EXTENDED_COMMAND_TIMEOUT_SECONDS,
            )
            return max(base_limit, capped)
        return base_limit

    def policy_guidance_summary(self) -> dict[str, Any]:
        """Expose safe read-only policy limits for Developer Agent context & error recovery."""
        return {
            "max_timeout_seconds": int(self.max_timeout_seconds),
            "extended_timeout_seconds": (
                int(self.extended_timeout_seconds)
                if self.extended_timeout_seconds is not None
                else None
            ),
            "extended_timeout_categories": list(self.extended_timeout_categories),
            "allowed_executables": list(self.allowed_executables),
            "max_arguments": int(self.max_arguments),
            "allow_package_installs": bool(self.allow_package_installs),
            "allow_network": bool(self.allow_network),
        }

    def validate_request(
        self,
        request: StructuredCommandRequest,
        path_guard: PathGuard,
    ) -> tuple[str, list[str], str]:
        """Validate command executable, arguments, and working_directory cleanly.

        Returns ``(executable, sanitized_arguments, canonical_working_dir)``.
        Raises ``CommandPolicyError`` on any policy or injection violation.
        """
        exe_raw = request.executable.strip()
        if not exe_raw or "/" in exe_raw or "\\" in exe_raw:
            raise CommandPolicyError(
                f"Executable '{request.executable}' must be a plain allowlisted command name.",
                executable=exe_raw,
                safe_detail="invalid executable name",
            )
        if any(meta in exe_raw for meta in _SHELL_METACHARS):
            raise CommandPolicyError(
                f"Shell operators are forbidden in executable '{exe_raw}'.",
                executable=exe_raw,
                safe_detail="shell operator in executable",
            )

        exe = exe_raw.lower()
        allowed_lower = {e.lower() for e in self.allowed_executables}
        if exe in _DISALLOWED_EXECUTABLES or exe not in allowed_lower:
            raise CommandPolicyError(
                f"Executable '{exe_raw}' is not permitted by CommandPolicy.",
                executable=exe_raw,
                safe_detail="executable not allowlisted",
            )

        permitted_timeout = self.effective_max_timeout_for(exe, request.arguments)
        if request.timeout_seconds > permitted_timeout:
            category = classify_command_category(exe, request.arguments)
            raise CommandPolicyError(
                f"Command timeout {request.timeout_seconds}s exceeds policy limit "
                f"{permitted_timeout}s for '{exe_raw}' (category={category}). "
                f"Reduce timeout_seconds to <= {permitted_timeout}s or split long builds, "
                "installs, or test runs into smaller bounded commands.",
                executable=exe_raw,
                safe_detail="command_timeout_exceeds_policy",
            )

        if len(request.arguments) > self.max_arguments:
            raise CommandPolicyError(
                f"Too many arguments ({len(request.arguments)} > {self.max_arguments}).",
                executable=exe_raw,
                safe_detail="argument count exceeded",
            )

        # Validate relative working directory inside authorized workspace root
        try:
            rel_cwd, resolved_cwd = path_guard.validate_read(
                request.working_directory, allow_root=True
            )
        except WorkspaceSecurityError as exc:
            raise CommandPolicyError(
                f"Invalid working_directory '{request.working_directory}': {exc}",
                executable=exe_raw,
                safe_detail="invalid working_directory",
            ) from exc
        if not resolved_cwd.is_dir():
            raise CommandPolicyError(
                f"working_directory '{rel_cwd}' does not exist as a directory.",
                executable=exe_raw,
                safe_detail="working_directory not found",
            )

        inline_py_idx = _resolve_python_inline_arg_index(exe, request.arguments)
        sanitized_args: list[str] = []
        for idx, arg in enumerate(request.arguments):
            if inline_py_idx is not None and idx == inline_py_idx:
                code_payload = arg[2:] if arg.startswith("-c") and len(arg) > 2 else arg
                if not self.allow_inline_python:
                    raise CommandPolicyError(
                        "Inline 'python -c' execution is disabled by policy.",
                        executable=exe_raw,
                        safe_detail="python -c blocked",
                    )
                validate_safe_python_inline_code(code_payload, exe_raw=exe_raw)
                sanitized_args.append(arg)
                continue
            self._validate_single_arg(arg, exe_raw, path_guard, exe=exe, arg_index=idx)
            sanitized_args.append(arg)

        self._validate_executable_semantics(exe, sanitized_args, exe_raw)
        return exe, sanitized_args, rel_cwd

    @staticmethod
    def _validate_single_arg(
        arg: str,
        exe_raw: str,
        path_guard: PathGuard,
        *,
        exe: str = "",
        arg_index: int = 0,
    ) -> None:
        if exe == "python" and arg_index == 0 and (
            "import " in arg or (";" in arg and not any(tok in arg for tok in ("&&", "||", "$(", "`")))
        ):
            raise CommandPolicyError(
                "Python code statements require the '-c' flag as a separate argument "
                "(e.g. arguments=['-c', 'import pathlib; ...']) or use 'python -m py_compile' / 'pytest'.",
                executable=exe_raw,
                safe_detail="recoverable_command_format",
            )
        bad_tok = find_active_shell_operator(arg)
        if bad_tok is not None:
            raise CommandPolicyError(
                f"Shell operator/chaining token forbidden in argument '{arg}'.",
                executable=exe_raw,
                safe_detail="shell metacharacter blocked",
            )
        for pat in _SECRET_ARG_PATTERNS:
            if pat.search(arg):
                scrubbed = str(scrub_secrets(arg))
                raise CommandPolicyError(
                    f"Secret-like or protected argument blocked: '{scrubbed}'.",
                    executable=exe_raw,
                    safe_detail="secret argument blocked",
                )

        # Reject path traversal or host absolute paths
        norm = arg.replace("\\", "/")
        parts = [p for p in norm.split("/") if p]
        if ".." in parts:
            raise CommandPolicyError(
                f"Parent traversal '..' is forbidden in command argument '{arg}'.",
                executable=exe_raw,
                safe_detail="traversal argument blocked",
            )
        if not arg.startswith("-") and (
            norm.startswith("/")
            or arg.startswith("~")
            or bool(PureWindowsPath(arg).drive)
            or norm.startswith("//")
        ):
            raise CommandPolicyError(
                f"Host/absolute path forbidden in command argument '{arg}'.",
                executable=exe_raw,
                safe_detail="absolute path argument blocked",
            )

        # Ensure file/path-looking arguments don't reference blocked external workspace roots
        if "/" in norm and not arg.startswith("-"):
            candidate = (path_guard.root / norm).resolve()
            try:
                candidate.relative_to(path_guard.root)
            except ValueError as exc:
                raise CommandPolicyError(
                    f"Argument path '{arg}' escapes workspace root.",
                    executable=exe_raw,
                    safe_detail="argument escape blocked",
                ) from exc

    def _validate_executable_semantics(
        self,
        exe: str,
        args: list[str],
        exe_raw: str,
    ) -> None:
        if exe == "python":
            if any(a == "-i" for a in args):
                raise CommandPolicyError(
                    "Interactive flag '-i' is forbidden during sandbox validation.",
                    executable=exe_raw,
                    safe_detail="python -c blocked",
                )
            if "-c" in args:
                c_idx = args.index("-c")
                if c_idx + 1 >= len(args):
                    raise CommandPolicyError(
                        "'python -c' requires a Python code string argument.",
                        executable=exe_raw,
                        safe_detail="recoverable_command_format",
                    )
                if not self.allow_inline_python:
                    raise CommandPolicyError(
                        "Inline 'python -c' is disabled by policy.",
                        executable=exe_raw,
                        safe_detail="python -c blocked",
                    )
                validate_safe_python_inline_code(args[c_idx + 1], exe_raw=exe_raw)
            if any(a.startswith("-c") and len(a) > 2 for a in args):
                inline_tok = next(a for a in args if a.startswith("-c") and len(a) > 2)
                if not self.allow_inline_python:
                    raise CommandPolicyError(
                        "Inline 'python -c' is disabled by policy.",
                        executable=exe_raw,
                        safe_detail="python -c blocked",
                    )
                validate_safe_python_inline_code(inline_tok[2:], exe_raw=exe_raw)
            if "-m" in args:
                idx = args.index("-m")
                if idx + 1 >= len(args):
                    raise CommandPolicyError(
                        "'python -m' requires a module name.",
                        executable=exe_raw,
                        safe_detail="missing module",
                    )
                mod = args[idx + 1].split(".", 1)[0].lower()
                if mod == "pip" and not self.allow_package_installs:
                    raise CommandPolicyError(
                        "Package installation via 'python -m pip' is disabled by policy.",
                        executable=exe_raw,
                        safe_detail="pip disabled",
                    )
                if mod not in _ALLOWED_PYTHON_MODULES:
                    raise CommandPolicyError(
                        f"Python module '{args[idx + 1]}' is not in allowlist.",
                        executable=exe_raw,
                        safe_detail="disallowed python module",
                    )

        elif exe == "ruff":
            if any(a == "--fix" or a.startswith("--fix=") for a in args):
                raise CommandPolicyError(
                    "Mutating flag '--fix' is forbidden during sandbox validation.",
                    executable=exe_raw,
                    safe_detail="ruff --fix blocked",
                )
            if args and args[0].lower() not in {"check", "format"}:
                raise CommandPolicyError(
                    f"Unsupported ruff subcommand '{args[0]}'.",
                    executable=exe_raw,
                    safe_detail="ruff subcommand blocked",
                )

        elif exe == "node":
            if any(a in {"-e", "--eval", "-p", "--print", "-i"} for a in args):
                raise CommandPolicyError(
                    "Inline 'node -e/--eval' execution is forbidden.",
                    executable=exe_raw,
                    safe_detail="node eval blocked",
                )

        elif exe == "npm":
            if not args:
                raise CommandPolicyError(
                    "'npm' requires an explicit allowlisted subcommand (test/run).",
                    executable=exe_raw,
                    safe_detail="missing npm subcommand",
                )
            sub = args[0].lower()
            if sub in {"install", "i", "ci", "add", "update", "uninstall", "exec", "publish"}:
                raise CommandPolicyError(
                    f"'npm {sub}' is forbidden by default Phase 5 policy.",
                    executable=exe_raw,
                    safe_detail="npm install/exec blocked",
                )
            if sub == "test":
                return
            if sub == "run" and len(args) >= 2 and args[1].lower() in _ALLOWED_NPM_SCRIPTS:
                return
            raise CommandPolicyError(
                f"'npm {' '.join(args[:2])}' is not in allowlisted npm validation scripts.",
                executable=exe_raw,
                safe_detail="npm script blocked",
            )

        elif exe == "npx":
            non_flag = [a for a in args if not a.startswith("-")]
            if any(a in {"-y", "--yes"} for a in args):
                raise CommandPolicyError(
                    "'npx -y/--yes' remote package fetching is forbidden.",
                    executable=exe_raw,
                    safe_detail="npx auto-install blocked",
                )
            if not non_flag or Path(non_flag[0]).name.lower() not in _ALLOWED_NPX_TOOLS:
                raise CommandPolicyError(
                    "npx may execute only allowlisted local validation tools "
                    f"{sorted(_ALLOWED_NPX_TOOLS)}.",
                    executable=exe_raw,
                    safe_detail="npx tool blocked",
                )

        elif exe == "git":
            if not args:
                raise CommandPolicyError(
                    "'git' requires explicit read-only subcommand (status/diff).",
                    executable=exe_raw,
                    safe_detail="missing git subcommand",
                )
            sub = args[0].lower()
            if sub in _DISALLOWED_GIT_SUBCOMMANDS or sub not in _ALLOWED_GIT_SUBCOMMANDS:
                raise CommandPolicyError(
                    f"'git {args[0]}' is forbidden; only read-only status/diff are allowed.",
                    executable=exe_raw,
                    safe_detail="git mutation blocked",
                )


__all__ = [
    "CommandPolicy",
    "classify_command_category",
    "find_active_shell_operator",
    "parse_shell_aware_args",
    "validate_safe_python_inline_code",
]
