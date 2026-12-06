"""Strict argv-only CommandPolicy blocking shell injection and unsafe host binaries."""

from __future__ import annotations

import re
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

from torq_code.ui.session_store import scrub_secrets
from torq_studio.errors import CommandPolicyError, WorkspaceSecurityError

if TYPE_CHECKING:
    from torq_studio.development.contracts import StructuredCommandRequest
    from torq_studio.development.path_guard import PathGuard

_SHELL_METACHARS = (";", "&&", "||", "|", ">", "<", "`", "$(", "\n", "\r", "\x00")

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
    max_timeout_seconds: int = Field(default=120, ge=1, le=300)
    max_arguments: int = Field(default=24, ge=1, le=64)
    allow_package_installs: bool = False
    allow_git_mutations: bool = False
    allow_network: bool = False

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

        if request.timeout_seconds > self.max_timeout_seconds:
            raise CommandPolicyError(
                f"Command timeout {request.timeout_seconds}s exceeds policy limit "
                f"{self.max_timeout_seconds}s.",
                executable=exe_raw,
                safe_detail="timeout exceeds policy",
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

        sanitized_args: list[str] = []
        for arg in request.arguments:
            self._validate_single_arg(arg, exe_raw, path_guard)
            sanitized_args.append(arg)

        self._validate_executable_semantics(exe, sanitized_args, exe_raw)
        return exe, sanitized_args, rel_cwd

    @staticmethod
    def _validate_single_arg(arg: str, exe_raw: str, path_guard: PathGuard) -> None:
        if any(meta in arg for meta in _SHELL_METACHARS):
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
            if any(a in {"-c", "-i"} or a.startswith("-c") for a in args):
                raise CommandPolicyError(
                    "Inline 'python -c' / interactive flags are forbidden.",
                    executable=exe_raw,
                    safe_detail="python -c blocked",
                )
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


__all__ = ["CommandPolicy"]
