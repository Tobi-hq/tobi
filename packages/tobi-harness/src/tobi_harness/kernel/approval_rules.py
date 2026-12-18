"""Two-layer command risk classification, configurable `[permissions]` policy, and
auto-approval prefix rules.

Layer 1 — Hard Structural Invariants (small, non-bypassable in code):
  * Unquoted shell operators (``;``, ``|``, ``&``, ``>``, ``<``, backticks, ``$(...)``,
    newlines) NEVER auto-generate persistent ``allow_prefix`` rules and NEVER match
    ``[permissions].allow`` or saved prefix rules.
  * Privilege escalation roots (``sudo``, ``su``, ``doas``, ``runas``, ``pkexec``,
    ``gsudo``) NEVER auto-generate ``allow_prefix`` rules and CANNOT be bypassed by
    ``[permissions].allow``.
  * Inline interpreter code evaluation (``python -c``, ``node -e``, ``bash -c``,
    ``pwsh -c``, ``iex``, etc.) NEVER auto-generate ``allow_prefix`` rules and CANNOT
    be bypassed by ``[permissions].allow``.

Layer 2 — Configurable Command Risk Table & ``[permissions]`` Overrides:
  * Default structured rule table classifying destructive Git, destructive FS
    (POSIX + PowerShell/Windows), mutating FS/Git, network/package-manager tools,
    inline eval, output redirection, and outside-workspace escape attempts.
  * User/workspace ``config.toml`` ``[permissions]`` overrides (``allow``, ``ask``,
    ``deny``) loaded safely via ``providers.store.load_config(..., scope="effective")``.
  * Precedence: ``deny`` > ``ask`` > ``allow`` (and ``allow`` never bypasses
    ``read-only`` sandbox blocks or Layer-1 hard structural invariants).
"""

from __future__ import annotations

import fnmatch
import json
import os
import posixpath
import re
import sys
import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from tobi_core.types import ApprovalPolicy, SandboxPolicy

from ..paths import approval_rules_path, tobi_home

RiskLevel = Literal["safe", "mutating", "high_risk", "blocked"]
PermissionAction = Literal["allow", "ask", "deny"]

_RISK_ORDER: dict[RiskLevel, int] = {
    "safe": 0,
    "mutating": 1,
    "high_risk": 2,
    "blocked": 3,
}

# ---------------------------------------------------------------------------
# Layer 1: Hard structural invariants (non-bypassable)
# ---------------------------------------------------------------------------

PRIVILEGE_ESCALATION_ROOTS: frozenset[str] = frozenset(
    {
        "sudo",
        "su",
        "doas",
        "runas",
        "pkexec",
        "gsudo",
    }
)

_PYTHON_EXES: frozenset[str] = frozenset({"python", "python3", "py"})

_SCRIPT_EVAL_FLAGS: dict[str, frozenset[str]] = {
    "node": frozenset({"-e", "--eval", "-p", "--print"}),
    "nodejs": frozenset({"-e", "--eval", "-p", "--print"}),
    "deno": frozenset({"eval"}),
    "bun": frozenset({"-e", "--eval", "-p", "--print"}),
    "perl": frozenset({"-e", "-E"}),
    "ruby": frozenset({"-e"}),
    "php": frozenset({"-r"}),
}

_SHELL_EVAL_EXES: frozenset[str] = frozenset(
    {
        "sh",
        "bash",
        "zsh",
        "dash",
        "ksh",
        "fish",
        "pwsh",
        "powershell",
        "cmd",
    }
)

_SHELL_EVAL_FLAGS: frozenset[str] = frozenset(
    {
        "-c",
        "-lc",
        "-ic",
        "-command",
        "-encodedcommand",
        "-enc",
        "-ec",
        "/c",
        "/k",
    }
)

_DIRECT_EVAL_ROOTS: frozenset[str] = frozenset(
    {
        "eval",
        "exec",
        "iex",
        "invoke-expression",
    }
)

# Roots that must never produce persistent auto-approval prefixes.
_UNSAFE_PREFIX_ROOTS: frozenset[str] = frozenset(
    PRIVILEGE_ESCALATION_ROOTS
    | _SHELL_EVAL_EXES
    | _DIRECT_EVAL_ROOTS
    | {
        "rm",
        "dd",
        "mkfs",
        "shred",
        "truncate",
        "chmod",
        "chown",
        "shutdown",
        "reboot",
        "poweroff",
        "kill",
        "killall",
        "pkill",
        "del",
        "erase",
        "rmdir",
        "rd",
        "format",
        "diskpart",
        "remove-item",
        "move-item",
        "clear-content",
        "ri",
        "mi",
        "clc",
    }
)

_SUBCOMMAND_TOOLS: frozenset[str] = frozenset(
    {
        "git",
        "npm",
        "pnpm",
        "yarn",
        "pip",
        "pip3",
        "uv",
        "cargo",
        "docker",
        "kubectl",
        "gh",
        "poetry",
        "conda",
        "brew",
        "apt",
        "systemctl",
        "make",
        "cmake",
        "dotnet",
        "go",
        "rustup",
    }
)

# ---------------------------------------------------------------------------
# Layer 2: Configurable default command risk rule table
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CommandRiskRuleTable:
    """Default configurable rule sets driving ``classify_command_risk``."""

    destructive_fs_cmds: frozenset[str] = frozenset(
        {
            # POSIX
            "rm",
            "rmdir",
            "shred",
            "dd",
            "mkfs",
            "truncate",
            "unlink",
            "chmod",
            "chown",
            # Windows / PowerShell
            "remove-item",
            "clear-content",
            "move-item",
            "del",
            "erase",
            "rd",
            "ri",
            "mi",
            "clc",
            "format",
            "diskpart",
        }
    )
    mutating_fs_cmds: frozenset[str] = frozenset(
        {
            # POSIX
            "mv",
            "cp",
            "touch",
            "mkdir",
            "tee",
            "install",
            # Windows / PowerShell
            "set-content",
            "add-content",
            "out-file",
            "new-item",
            "copy-item",
            "rename-item",
            "ren",
            "md",
            "sc",
            "ac",
            "ni",
            "cpi",
            "rni",
        }
    )
    network_pkg_cmds: frozenset[str] = frozenset(
        {
            # Network tools (always gated under on-request and blocked in read-only)
            "curl",
            "wget",
            "invoke-webrequest",
            "invoke-restmethod",
            "iwr",
            "irm",
            "nc",
            "ncat",
            "netcat",
            "ssh",
            "scp",
            "sftp",
            "rsync",
            "ftp",
            "telnet",
            # Package tools whose invocations are unconditionally mutating/remote
            "npx",
            "apt",
            "apt-get",
            "brew",
            "yum",
            "dnf",
            "pacman",
            "choco",
            "winget",
            "scoop",
            "gem",
        }
    )
    pkg_manager_cmds: frozenset[str] = frozenset(
        {
            "npm",
            "pnpm",
            "yarn",
            "pip",
            "pip3",
            "uv",
            "cargo",
            "poetry",
            "conda",
        }
    )
    pkg_mutating_subcommands: frozenset[str] = frozenset(
        {
            "install",
            "i",
            "add",
            "remove",
            "rm",
            "uninstall",
            "un",
            "update",
            "up",
            "upgrade",
            "publish",
            "dlx",
            "exec",
            "ci",
            "sync",
            "lock",
            "link",
            "unlink",
            "init",
            "create",
            "new",
            "rebuild",
            "prune",
            "dedupe",
            "download",
            "wheel",
            "yank",
            "self",
            "tool",
        }
    )
    destructive_git_subcommands: frozenset[str] = frozenset(
        {
            "push",
            "filter-branch",
            "filter-repo",
        }
    )
    mutating_git_subcommands: frozenset[str] = frozenset(
        {
            "commit",
            "push",
            "pull",
            "merge",
            "rebase",
            "cherry-pick",
            "checkout",
            "switch",
            "reset",
            "restore",
            "clean",
            "add",
            "rm",
            "mv",
            "apply",
            "am",
            "stash",
            "tag",
            "config",
            "filter-branch",
            "filter-repo",
        }
    )


DEFAULT_COMMAND_RISK_RULES = CommandRiskRuleTable()

_GIT_OPTS_WITH_ARG: frozenset[str] = frozenset(
    {
        "-c",
        "-C",
        "--git-dir",
        "--work-tree",
        "--namespace",
        "--super-prefix",
        "--config-env",
    }
)

_URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_WIN_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]")
_POSIX_ABS_ROOTS: frozenset[str] = frozenset(
    {
        "etc",
        "tmp",
        "var",
        "usr",
        "home",
        "root",
        "opt",
        "bin",
        "sbin",
        "proc",
        "sys",
        "dev",
        "lib",
        "lib64",
        "boot",
        "mnt",
        "media",
        "srv",
        "run",
        "users",
        "private",
        "library",
        "system",
        "applications",
        "volumes",
    }
)


@dataclass(frozen=True)
class PermissionsConfig:
    """Configurable ``[permissions]`` policy lists from ``config.toml``."""

    allow: tuple[str, ...] = ()
    ask: tuple[str, ...] = ()
    deny: tuple[str, ...] = ()

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any] | None) -> PermissionsConfig:
        """Build a :class:`PermissionsConfig` from a raw ``[permissions]`` TOML mapping."""
        if not isinstance(raw, Mapping):
            return cls()

        def _clean(key: str) -> tuple[str, ...]:
            val = raw.get(key)
            if isinstance(val, str):
                s = val.strip()
                return (s,) if s else ()
            if not isinstance(val, (list, tuple)):
                return ()
            return tuple(str(item).strip() for item in val if str(item or "").strip())

        return cls(
            allow=_clean("allow"),
            ask=_clean("ask"),
            deny=_clean("deny"),
        )


def load_permissions_config(workspace_root: str | None = None) -> PermissionsConfig:
    """Load effective ``[permissions]`` overrides from user/workspace ``config.toml``.

    Gracefully returns an empty :class:`PermissionsConfig` when unset or unreadable.
    """
    try:
        from ..providers.store import load_config

        cfg = load_config(workspace_root=workspace_root, scope="effective")
    except Exception:  # noqa: BLE001
        return PermissionsConfig()
    if not isinstance(cfg, Mapping):
        return PermissionsConfig()
    perms = cfg.get("permissions")
    if not isinstance(perms, Mapping):
        return PermissionsConfig()
    return PermissionsConfig.from_mapping(perms)


@dataclass(frozen=True)
class CommandRiskAssessment:
    """Unified command risk classification shared by ``SandboxLauncher`` and ``turns.py``."""

    level: RiskLevel
    category: str
    reason: str
    requires_approval: bool
    blocked_in_sandbox: bool
    blocked_in_plan_mode: bool
    matched_rule: str | None = None
    permission_override: PermissionAction | None = None
    has_structural_invariant: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize the risk assessment into a JSON-compatible dictionary."""
        return {
            "level": self.level,
            "category": self.category,
            "reason": self.reason,
            "requires_approval": self.requires_approval,
            "blocked_in_sandbox": self.blocked_in_sandbox,
            "blocked_in_plan_mode": self.blocked_in_plan_mode,
            "matched_rule": self.matched_rule,
            "permission_override": self.permission_override,
            "has_structural_invariant": self.has_structural_invariant,
        }


# ---------------------------------------------------------------------------
# Basic parsing & normalization helpers
# ---------------------------------------------------------------------------


def _iso_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")[:-6] + "Z"


def normalize_approval_policy(raw: str | None) -> ApprovalPolicy:
    """Map UI aliases (ask/auto/full) onto canonical ApprovalPolicy literals."""
    low = (raw or "").strip().lower()
    if low in ("ask", "always-ask"):
        return "always-ask"
    if low in ("full", "never"):
        return "never"
    return "on-request"


def _normalize_exe_name(token: str) -> str:
    raw = token.strip().strip("\"'")
    if not raw:
        return ""
    base = Path(raw.replace("\\", "/")).name.lower()
    for ext in (".exe", ".cmd", ".bat"):
        if base.endswith(ext) and len(base) > len(ext):
            base = base[: -len(ext)]
            break
    return base


def _has_unquoted_shell_operator(command: str) -> bool:
    """Return True if ``command`` contains unquoted chaining, pipe, redirection, or subshell."""
    in_single = False
    in_double = False
    escaped = False
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if escaped:
            escaped = False
            i += 1
            continue
        if in_single:
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            elif ch == "`":
                return True
            elif ch == "$" and i + 1 < n and command[i + 1] == "(":
                return True
            i += 1
            continue
        if ch == "\\":
            escaped = True
            i += 1
            continue
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch in (";", "|", "&", ">", "<", "`", "\n", "\r"):
            return True
        if ch == "$" and i + 1 < n and command[i + 1] == "(":
            return True
        i += 1
    return False


def _has_unquoted_command_substitution(command: str) -> bool:
    """Return True if ``command`` contains unquoted (or double-quoted) ``$(...)`` or backticks."""
    in_single = False
    in_double = False
    escaped = False
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if escaped:
            escaped = False
            i += 1
            continue
        if in_single:
            if ch == "'":
                in_single = False
            i += 1
            continue
        if ch == "\\":
            escaped = True
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = not in_double
            i += 1
            continue
        if ch == "`":
            return True
        if ch == "$" and i + 1 < n and command[i + 1] == "(":
            return True
        i += 1
    return False


def _extract_pkg_subcommands(args: list[str]) -> list[str]:
    """Extract leading positional subcommands from a package-manager invocation."""
    subs: list[str] = []
    for tok in args:
        if tok == "--":
            break
        if tok.startswith("-"):
            continue
        subs.append(tok.lower())
        if len(subs) >= 2:
            break
    return subs


def _has_unquoted_output_redirection(command: str) -> tuple[bool, list[str]]:
    """Detect unquoted output redirections (``>``, ``>>``, ``>|``, ``1>``, ``2>``, ``&>``).

    Ignores pure fd-to-fd duplication like ``2>&1`` or ``1>&2``.
    Returns ``(has_redirection, target_paths)``.
    """
    in_single = False
    in_double = False
    escaped = False
    i = 0
    n = len(command)
    found = False
    targets: list[str] = []
    while i < n:
        ch = command[i]
        if escaped:
            escaped = False
            i += 1
            continue
        if in_single:
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "\\":
            escaped = True
            i += 1
            continue
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch == ">":
            j = i + 1
            if j < n and command[j] in (">", "|"):
                j += 1
            elif j < n and command[j] == "&":
                # Check pure fd duplication like 2>&1 (not &>file)
                k = j + 1
                while k < n and command[k].isdigit():
                    k += 1
                if k > j + 1 and (k == n or command[k].isspace() or command[k] in ";|&"):
                    i = k
                    continue
                j += 1
            found = True
            # Capture immediate target token if any
            while j < n and command[j].isspace():
                j += 1
            t_start = j
            while j < n and not command[j].isspace() and command[j] not in ";|&<>":
                j += 1
            if j > t_start:
                targets.append(command[t_start:j].strip("\"'"))
            i = j
            continue
        i += 1
    return found, targets


def _split_shell_segments(command: str) -> list[str]:
    """Split a shell command into segments on unquoted ``&&``, ``||``, ``;``, ``|``, ``&``, newlines.

    Preserves leading PowerShell call operator ``& <exe>`` at the beginning of a segment.
    """
    segments: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    i = 0
    n = len(command)

    def _flush() -> None:
        seg = "".join(buf).strip()
        if seg:
            segments.append(seg)
        buf.clear()

    while i < n:
        ch = command[i]
        if escaped:
            buf.append(ch)
            escaped = False
            i += 1
            continue
        if in_single:
            buf.append(ch)
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            buf.append(ch)
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "\\":
            buf.append(ch)
            escaped = True
            i += 1
            continue
        if ch == "'":
            buf.append(ch)
            in_single = True
            i += 1
            continue
        if ch == '"':
            buf.append(ch)
            in_double = True
            i += 1
            continue
        if ch in (";", "\n", "\r"):
            _flush()
            i += 1
            continue
        if ch == "|":
            _flush()
            i += 2 if (i + 1 < n and command[i + 1] == "|") else 1
            continue
        if ch == "&":
            if i + 1 < n and command[i + 1] == "&":
                _flush()
                i += 2
                continue
            if i + 1 < n and command[i + 1] == ">":
                buf.append(ch)
                i += 1
                continue
            # Preserve fd duplication `2>&1` or PowerShell call operator at start of segment.
            prev_ch = command[i - 1] if i > 0 else ""
            if prev_ch == ">" or not "".join(buf).strip():
                buf.append(ch)
                i += 1
                continue
            _flush()
            i += 1
            continue
        buf.append(ch)
        i += 1
    _flush()
    return segments


def _tokenize_command(command: str) -> list[str]:
    """Quote-aware shell tokenizer that preserves Windows path backslashes (e.g. ``..\\secret``)."""
    if not command or not command.strip():
        return []
    tokens: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    has_token = False
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if in_single:
            if ch == "'":
                in_single = False
            else:
                buf.append(ch)
            i += 1
            continue
        if in_double:
            if ch == "\\" and i + 1 < n and command[i + 1] in ('"', "\\", "$", "`"):
                buf.append(command[i + 1])
                i += 2
                continue
            if ch == '"':
                in_double = False
            else:
                buf.append(ch)
            i += 1
            continue
        if ch.isspace():
            if has_token:
                tokens.append("".join(buf))
                buf.clear()
                has_token = False
            i += 1
            continue
        if ch == "'":
            in_single = True
            has_token = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            has_token = True
            i += 1
            continue
        if ch == "\\" and i + 1 < n and (command[i + 1].isspace() or command[i + 1] in ('"', "'")):
            buf.append(command[i + 1])
            has_token = True
            i += 2
            continue
        buf.append(ch)
        has_token = True
        i += 1
    if has_token:
        tokens.append("".join(buf))
    return [t for t in tokens if t]


def _effective_segment_tokens(tokens: list[str]) -> list[str]:
    """Strip leading PowerShell call operator ``&`` or ``env`` VAR=VAL wrappers."""
    idx = 0
    if idx < len(tokens) and tokens[idx] == "&":
        idx += 1
    while idx < len(tokens):
        tok = tokens[idx]
        if tok == "env":
            idx += 1
            continue
        if "=" in tok and not tok.startswith("-") and not tok.startswith(("/", "\\")):
            lhs = tok.split("=", 1)[0]
            if (
                lhs
                and (lhs[0].isalpha() or lhs[0] == "_")
                and all(c.isalnum() or c == "_" for c in lhs)
            ):
                idx += 1
                continue
        break
    return tokens[idx:] if idx < len(tokens) else tokens


def _is_subcommand_token(tok: str) -> bool:
    if not tok or tok.startswith("-"):
        return False
    return not any(ch in tok for ch in ("/", "\\", ":", "=", "."))


def _is_inline_eval_segment(tokens: list[str]) -> tuple[bool, str]:
    """Layer-1 check: return ``(True, reason)`` if ``tokens`` invoke inline code eval."""
    eff = _effective_segment_tokens(tokens)
    if not eff:
        return False, ""
    exe = _normalize_exe_name(eff[0])
    args = eff[1:]
    low_args = [a.lower() for a in args]

    if exe in _DIRECT_EVAL_ROOTS:
        return True, f"inline code evaluation command {exe!r}"

    if exe in _PYTHON_EXES:
        for a in args:
            if a == "--" or a == "-m":
                break
            if not a.startswith("-"):
                break
            if a == "-c":
                return True, f"inline Python code evaluation (`{exe} -c`)"
            if not a.startswith("--") and "c" in a[1:]:
                return True, f"inline Python code evaluation (`{exe} {a}`)"
        return False, ""

    if exe in _SCRIPT_EVAL_FLAGS:
        flags = _SCRIPT_EVAL_FLAGS[exe]
        for a, la in zip(args, low_args, strict=False):
            if a == "--":
                break
            if a in flags or la in flags:
                return True, f"inline interpreter evaluation (`{exe} {a}`)"
            if not a.startswith("-"):
                break
        return False, ""

    if exe in _SHELL_EVAL_EXES:
        for a, la in zip(args, low_args, strict=False):
            if a == "--":
                break
            if la in _SHELL_EVAL_FLAGS or (
                a.startswith("-") and not a.startswith("--") and "c" in a[1:]
            ):
                return True, f"inline shell evaluation (`{exe} {a}`)"
            if not a.startswith("-") and not a.startswith("/"):
                break
        # Piped into a shell (e.g. `curl ... | sh` -> segment is bare `sh` / `bash`)
        if not args:
            return True, f"shell interpreter invocation (`{exe}`)"
        return False, ""

    return False, ""


def _extract_git_subcommand(tokens: list[str]) -> tuple[str | None, list[str]]:
    """Extract the git subcommand and remaining args, skipping git global flags."""
    idx = 1
    n = len(tokens)
    while idx < n:
        tok = tokens[idx]
        if tok == "--":
            idx += 1
            break
        if tok in _GIT_OPTS_WITH_ARG:
            idx += 2
            continue
        if any(tok.startswith(opt + "=") for opt in _GIT_OPTS_WITH_ARG):
            idx += 1
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        return tok.lower(), tokens[idx + 1 :]
    return None, []


def _is_managed_tobi_worktree_path(cand: Path) -> bool:
    """Return True only when ``cand`` resolves strictly inside ``~/.tobi/worktrees``."""
    try:
        wt_base = (tobi_home() / "worktrees").resolve()
        cand_res = cand.resolve()
    except OSError:
        return False
    if cand_res == wt_base:
        return False
    try:
        cand_res.relative_to(wt_base)
        return True
    except ValueError:
        return False


def _is_path_outside_workspace(token: str, workspace_root: str | None) -> bool:
    """Return True if ``token`` appears to escape ``workspace_root``."""
    raw = token.strip().strip("\"'")
    if not raw or raw in ("-", ".", "./", ".\\", "/dev/null"):
        return False
    if _URL_SCHEME_RE.match(raw):
        return False

    # Handle --flag=value syntax by checking the value part.
    if raw.startswith("-") and "=" in raw:
        raw = raw.split("=", 1)[1].strip("\"'")
        if not raw or _URL_SCHEME_RE.match(raw):
            return False
    elif raw.startswith("-"):
        return False

    low = raw.lower()
    if raw.startswith(("~/", "~\\")):
        try:
            if _is_managed_tobi_worktree_path(Path(raw).expanduser()):
                return False
        except (OSError, RuntimeError):
            pass

    # Home / sensitive user-dir references
    if (
        raw == "~"
        or raw.startswith("~/")
        or raw.startswith("~\\")
        or "$home" in low
        or "${home}" in low
        or "%userprofile%" in low
        or "%appdata%" in low
        or "%localappdata%" in low
        or "$env:userprofile" in low
        or "$env:home" in low
    ):
        return True

    norm_sep = raw.replace("\\", "/")
    parts = [p for p in norm_sep.split("/") if p]

    # Relative parent traversal (`..`)
    has_dotdot = ".." in parts
    if has_dotdot:
        if not workspace_root:
            return True
        if _is_posix_style_root(workspace_root) and sys.platform == "win32":
            ws_norm = posixpath.normpath(workspace_root.replace("\\", "/"))
            joined = posixpath.normpath(posixpath.join(ws_norm, norm_sep))
            return not (joined == ws_norm or joined.startswith(ws_norm.rstrip("/") + "/"))
        try:
            ws_res = Path(workspace_root).resolve()
            cand = (ws_res / norm_sep).resolve()
            cand.relative_to(ws_res)
            return False
        except (OSError, ValueError):
            return True

    # Windows absolute path or UNC share
    if _WIN_ABS_RE.match(raw) or raw.startswith("\\\\"):
        try:
            cand = Path(raw).resolve()
            if _is_managed_tobi_worktree_path(cand):
                return False
            if not workspace_root:
                return True
            ws_res = Path(workspace_root).resolve()
            cand.relative_to(ws_res)
            return False
        except (OSError, ValueError):
            return True

    # POSIX absolute path (avoid false positives on Windows single-flag `/F` or `/T`)
    if raw.startswith("/"):
        if not parts:
            return True
        first = parts[0].lower()
        is_posix_path = len(parts) >= 2 or first in _POSIX_ABS_ROOTS
        if not is_posix_path:
            return False
        if not (_is_posix_style_root(workspace_root or "") and sys.platform == "win32"):
            try:
                if _is_managed_tobi_worktree_path(Path(raw)):
                    return False
            except OSError:
                pass
        if not workspace_root:
            return True
        if _is_posix_style_root(workspace_root) and sys.platform == "win32":
            ws_norm = posixpath.normpath(workspace_root.replace("\\", "/"))
            cand_norm = posixpath.normpath(norm_sep)
            return not (cand_norm == ws_norm or cand_norm.startswith(ws_norm.rstrip("/") + "/"))
        try:
            ws_res = Path(workspace_root).resolve()
            cand = Path(raw).resolve()
            cand.relative_to(ws_res)
            return False
        except (OSError, ValueError):
            return True

    return False


def _is_posix_style_root(path_str: str) -> bool:
    return path_str.startswith("/") and not _WIN_ABS_RE.match(path_str)


def _detect_outside_workspace(
    tokens: list[str],
    redirection_targets: list[str],
    workspace_root: str | None,
) -> str | None:
    """Return the first offending path token escaping ``workspace_root``, or ``None``."""
    eff = _effective_segment_tokens(tokens)
    # Inspect arguments (skipping token 0, which is the executable binary itself).
    for tok in eff[1:]:
        if _is_path_outside_workspace(tok, workspace_root):
            return tok
    for tgt in redirection_targets:
        if _is_path_outside_workspace(tgt, workspace_root):
            return tgt
    return None


# ---------------------------------------------------------------------------
# Prefix extraction & matching (Layer 1 guarded)
# ---------------------------------------------------------------------------


def extract_command_prefix(command: str) -> list[str] | None:
    """Extract a conservative, single-command prefix token list for auto-approval.

    Returns ``None`` for compound commands, shell operators, privilege escalation,
    blacklisted destructive roots, or inline interpreter code-eval so prefix rules
    cannot become silent arbitrary execution bypasses.
    """
    raw = (command or "").strip()
    if not raw or _has_unquoted_shell_operator(raw):
        return None
    tokens = _tokenize_command(raw)
    if not tokens:
        return None
    exe = _normalize_exe_name(tokens[0])
    if not exe or exe in _UNSAFE_PREFIX_ROOTS:
        return None
    is_eval, _ = _is_inline_eval_segment(tokens)
    if is_eval:
        return None

    if exe in _PYTHON_EXES:
        idx = 1
        extra: list[str] = []
        if (
            exe == "py"
            and idx < len(tokens)
            and tokens[idx].startswith("-")
            and tokens[idx] != "-m"
        ):
            if tokens[idx].lstrip("-").replace(".", "", 1).isdigit():
                extra.append(tokens[idx])
                idx += 1
        if idx + 1 < len(tokens) and tokens[idx] == "-m" and _is_subcommand_token(tokens[idx + 1]):
            return [exe, *extra, "-m", tokens[idx + 1]]
        return None

    if exe in _SUBCOMMAND_TOOLS:
        if len(tokens) >= 2 and _is_subcommand_token(tokens[1]):
            return [exe, tokens[1].lower()]
        return [exe]

    return [exe]


def command_matches_prefix(command: str, prefix_tokens: list[str]) -> bool:
    """Return True iff ``command`` is a single command whose leading tokens match ``prefix_tokens``."""
    if not prefix_tokens:
        return False
    raw = (command or "").strip()
    if not raw or _has_unquoted_shell_operator(raw):
        return False
    tokens = _tokenize_command(raw)
    if len(tokens) < len(prefix_tokens):
        return False
    if _normalize_exe_name(tokens[0]) != _normalize_exe_name(prefix_tokens[0]):
        return False
    for idx in range(1, len(prefix_tokens)):
        if tokens[idx] != prefix_tokens[idx]:
            return False
    return True


def _segment_matches_pattern(segment: str, pattern: str) -> bool:
    """Match a single shell segment against a prefix or wildcard pattern."""
    pat = (pattern or "").strip()
    seg = (segment or "").strip()
    if not pat or not seg:
        return False
    seg_tokens = _effective_segment_tokens(_tokenize_command(seg))
    if not seg_tokens:
        return False
    norm_seg_tokens = [_normalize_exe_name(seg_tokens[0]), *seg_tokens[1:]]
    norm_seg_str = " ".join(norm_seg_tokens)
    low_seg_str = norm_seg_str.lower()

    has_glob = any(ch in pat for ch in ("*", "?", "["))
    if has_glob:
        low_pat = pat.lower()
        if fnmatch.fnmatchcase(low_seg_str, low_pat):
            return True
        if low_pat.endswith(" *") and fnmatch.fnmatchcase(low_seg_str, low_pat[:-2]):
            return True
        return False

    pat_tokens = _tokenize_command(pat)
    if not pat_tokens or len(norm_seg_tokens) < len(pat_tokens):
        return False
    if norm_seg_tokens[0] != _normalize_exe_name(pat_tokens[0]):
        return False
    for idx in range(1, len(pat_tokens)):
        if norm_seg_tokens[idx].lower() != pat_tokens[idx].lower():
            return False
    return True


def _match_permission_list(
    command: str,
    segments: list[str],
    patterns: tuple[str, ...],
    *,
    allow_mode: bool,
) -> str | None:
    """Return the first matching pattern from ``patterns``, or ``None``.

    In ``allow_mode=True``, hard structural invariants forbid matching commands with
    unquoted shell operators. In ``allow_mode=False`` (``deny`` / ``ask``), matches
    against the full command OR any individual segment so compound commands cannot
    smuggle denied/gated operations past policy rules.
    """
    if not patterns:
        return None
    if allow_mode:
        if _has_unquoted_shell_operator(command):
            return None
        for pat in patterns:
            if _segment_matches_pattern(command, pat):
                return pat
        return None

    for pat in patterns:
        if _segment_matches_pattern(command, pat):
            return pat
        for seg in segments:
            if _segment_matches_pattern(seg, pat):
                return pat
    return None


# ---------------------------------------------------------------------------
# Unified command risk classifier
# ---------------------------------------------------------------------------


def _is_readonly_http_fetch(exe: str, args: list[str]) -> bool:
    """Return True when a network fetch command is strictly read-only GET/HEAD to stdout."""
    if exe == "curl":
        write_or_mutate_flags = {
            "-o",
            "--output",
            "-O",
            "--remote-name",
            "--remote-name-all",
            "-D",
            "--dump-header",
            "-c",
            "--cookie-jar",
            "-K",
            "--config",
            "-d",
            "--data",
            "--data-raw",
            "--data-binary",
            "--data-urlencode",
            "--data-ascii",
            "--json",
            "-F",
            "--form",
            "--form-string",
            "-T",
            "--upload-file",
        }
        i = 0
        while i < len(args):
            tok = args[i]
            low = tok.lower()
            if tok in write_or_mutate_flags or low in write_or_mutate_flags:
                return False
            if low.startswith(
                (
                    "--output=",
                    "--dump-header=",
                    "--cookie-jar=",
                    "--config=",
                    "--data=",
                    "--data-raw=",
                    "--data-binary=",
                    "--data-urlencode=",
                    "--data-ascii=",
                    "--json=",
                    "--form=",
                    "--form-string=",
                    "--upload-file=",
                )
            ):
                return False
            if tok in ("-X", "--request"):
                method = args[i + 1].upper() if i + 1 < len(args) else ""
                if method not in ("GET", "HEAD"):
                    return False
                i += 2
                continue
            if low.startswith("--request="):
                method = tok.split("=", 1)[1].upper()
                if method not in ("GET", "HEAD"):
                    return False
            elif tok.startswith("-X") and len(tok) > 2:
                if tok[2:].upper() not in ("GET", "HEAD"):
                    return False
            elif tok.startswith("-") and not tok.startswith("--") and len(tok) > 2:
                if any(ch in ("o", "O", "d", "F", "T", "D", "c", "K") for ch in tok[1:]):
                    return False
            i += 1
        return True

    if exe == "wget":
        # `wget <url>` writes to disk by default; allow only explicit stdout (`-O -` / `-qO-`).
        to_stdout = False
        i = 0
        while i < len(args):
            tok = args[i]
            low = tok.lower()
            if low.startswith(("--post-data", "--post-file", "--body-data", "--body-file")):
                return False
            if low == "--method":
                method = args[i + 1].upper() if i + 1 < len(args) else ""
                if method not in ("GET", "HEAD"):
                    return False
                i += 2
                continue
            if low.startswith("--method="):
                if tok.split("=", 1)[1].upper() not in ("GET", "HEAD"):
                    return False
            if tok in ("-O", "--output-document"):
                target = args[i + 1] if i + 1 < len(args) else ""
                if target == "-":
                    to_stdout = True
                else:
                    return False
                i += 2
                continue
            if tok.startswith("--output-document="):
                if tok.split("=", 1)[1] == "-":
                    to_stdout = True
                else:
                    return False
            elif tok.startswith("-") and not tok.startswith("--") and "O" in tok[1:]:
                after_o = tok.split("O", 1)[1]
                if after_o == "-":
                    to_stdout = True
                elif after_o == "" and i + 1 < len(args) and args[i + 1] == "-":
                    to_stdout = True
                    i += 2
                    continue
                else:
                    return False
            i += 1
        return to_stdout

    if exe in ("invoke-webrequest", "invoke-restmethod", "iwr", "irm"):
        i = 0
        while i < len(args):
            low = args[i].lower()
            if low in ("-outfile", "-body", "-infile", "-form"):
                return False
            if low.startswith(("-outfile:", "-body:", "-infile:", "-form:")):
                return False
            if low == "-method":
                method = args[i + 1].upper() if i + 1 < len(args) else ""
                if method not in ("GET", "HEAD"):
                    return False
                i += 2
                continue
            if low.startswith("-method:"):
                if low.split(":", 1)[1].upper() not in ("GET", "HEAD"):
                    return False
            i += 1
        return True

    return False


def _classify_segment(
    segment: str,
    *,
    policy: SandboxPolicy,
    workspace_root: str | None,
    redirection_targets: list[str],
    rules: CommandRiskRuleTable,
) -> tuple[RiskLevel, str, str, bool, bool, bool, bool]:
    """Classify one command segment.

    Returns ``(level, category, reason, requires_approval, blocked_in_sandbox,
    blocked_in_plan_mode, has_structural_invariant)``.
    """
    tokens = _tokenize_command(segment)
    eff = _effective_segment_tokens(tokens)
    if not eff:
        return ("safe", "safe", "", False, False, False, False)

    exe = _normalize_exe_name(eff[0])
    args = eff[1:]
    low_args = [a.lower() for a in args]
    is_ro = policy == "read-only"
    is_full = policy == "danger-full-access"

    # 1. Layer-1 Hard Structural Invariant: privilege escalation
    if exe in PRIVILEGE_ESCALATION_ROOTS:
        blocked = not is_full
        reason = (
            f"read-only sandbox blocks privilege escalation {exe!r}"
            if is_ro
            else f"{exe} is not permitted under {policy} sandbox"
        )
        return (
            "blocked" if blocked else "high_risk",
            "privilege_escalation",
            reason,
            True,
            blocked,
            True,
            True,
        )

    # 2. Layer-1 Hard Structural Invariant: inline interpreter code evaluation
    is_eval, eval_reason = _is_inline_eval_segment(eff)
    if is_eval:
        if is_ro:
            return (
                "blocked",
                "inline_eval",
                f"read-only sandbox blocks {eval_reason}",
                True,
                True,
                True,
                True,
            )
        return (
            "high_risk",
            "inline_eval",
            f"{eval_reason} requires approval",
            True,
            False,
            True,
            True,
        )

    # 3. Outside-workspace escape check (checked across args + redirection targets)
    escaped_tok = _detect_outside_workspace(eff, redirection_targets, workspace_root)

    # 4. Destructive FS (POSIX + PowerShell/Windows)
    if exe in rules.destructive_fs_cmds:
        if is_ro:
            return (
                "blocked",
                "destructive_fs",
                f"read-only sandbox blocks mutating token {exe!r}",
                True,
                True,
                True,
                False,
            )
        return (
            "high_risk",
            "destructive_fs",
            f"destructive filesystem command {exe!r} requires approval",
            True,
            False,
            True,
            False,
        )

    # 5. Git classification (handles global flags like `git -C path ...`)
    if exe == "git":
        sub, sub_args = _extract_git_subcommand(eff)
        low_sub_args = [a.lower() for a in sub_args]
        is_destructive_git = False
        git_reason = ""
        if sub in rules.destructive_git_subcommands:
            is_destructive_git = True
            git_reason = f"destructive git command (`git {sub}`) requires approval"
        elif sub == "reset" and any(a in ("--hard", "--merge") for a in low_sub_args):
            is_destructive_git = True
            git_reason = "destructive git command (`git reset --hard`) requires approval"
        elif sub == "clean" and any(
            a == "--force" or (a.startswith("-") and not a.startswith("--") and "f" in a[1:])
            for a in sub_args
        ):
            is_destructive_git = True
            git_reason = "destructive git command (`git clean -f`) requires approval"
        elif sub == "branch" and (
            "-D" in sub_args or "--delete" in low_sub_args and "--force" in low_sub_args
        ):
            is_destructive_git = True
            git_reason = "destructive git command (`git branch -D`) requires approval"
        elif sub == "checkout" and "--" in sub_args:
            is_destructive_git = True
            git_reason = "destructive git command (`git checkout --`) requires approval"
        elif sub == "rebase":
            is_destructive_git = True
            git_reason = "destructive git command (`git rebase`) requires approval"

        if is_ro:
            # Under read-only sandbox, git is blocked (git can mutate .git/index.lock).
            return (
                "blocked",
                "destructive_git" if is_destructive_git else "mutating_git",
                "read-only sandbox blocks mutating token 'git'",
                True,
                True,
                bool(is_destructive_git or (sub in rules.mutating_git_subcommands)),
                False,
            )
        if is_destructive_git:
            return ("high_risk", "destructive_git", git_reason, True, False, True, False)
        if sub in rules.mutating_git_subcommands:
            if escaped_tok is not None:
                return (
                    "high_risk",
                    "outside_workspace",
                    f"command targets path outside workspace ({escaped_tok})",
                    True,
                    False,
                    True,
                    False,
                )
            return (
                "mutating",
                "mutating_git",
                f"mutating `git {sub}` subcommand",
                False,
                False,
                True,
                False,
            )
        if escaped_tok is not None:
            return (
                "high_risk",
                "outside_workspace",
                f"command targets path outside workspace ({escaped_tok})",
                True,
                False,
                False,
                False,
            )
        return ("safe", "safe", "", False, False, False, False)

    # 6. Network tools & subcommand-aware package managers
    if exe in rules.network_pkg_cmds:
        if is_ro:
            return (
                "blocked",
                "network_pkg",
                f"read-only sandbox blocks mutating token {exe!r}",
                True,
                True,
                True,
                False,
            )
        return (
            "high_risk",
            "network_pkg",
            f"network/package command {exe!r} requires approval",
            True,
            False,
            not _is_readonly_http_fetch(exe, args),
            False,
        )

    if exe in rules.pkg_manager_cmds:
        subs = _extract_pkg_subcommands(args)
        first_sub = subs[0] if subs else ""
        second_sub = subs[1] if len(subs) > 1 else ""
        # Handle nested package subcommands such as `uv pip install` / `uv pip sync`.
        effective_sub = (
            second_sub if (exe == "uv" and first_sub == "pip" and second_sub) else first_sub
        )
        is_pkg_mutating = effective_sub in rules.pkg_mutating_subcommands
        if is_pkg_mutating:
            label = (
                f"{exe} pip {second_sub}"
                if (exe == "uv" and first_sub == "pip")
                else f"{exe} {first_sub}"
            )
            if is_ro:
                return (
                    "blocked",
                    "network_pkg",
                    f"read-only sandbox blocks mutating package command `{label}`",
                    True,
                    True,
                    True,
                    False,
                )
            return (
                "high_risk",
                "network_pkg",
                f"network/package command `{label}` requires approval",
                True,
                False,
                True,
                False,
            )
        if escaped_tok is not None:
            return (
                "high_risk",
                "outside_workspace",
                f"command targets path outside workspace ({escaped_tok})",
                True,
                False,
                False,
                False,
            )
        return ("safe", "safe", "", False, False, False, False)

    # 7. `sed -i` / in-place edit
    if exe == "sed" and (
        "-i" in args or any(a.startswith("-i") for a in args) or "--in-place" in low_args
    ):
        if is_ro:
            return (
                "blocked",
                "mutating_fs",
                "read-only sandbox blocks mutating token 'sed'",
                True,
                True,
                True,
                False,
            )
        return (
            "mutating",
            "mutating_fs",
            "`sed -i` modifies files in place",
            False,
            False,
            True,
            False,
        )

    # 8. Mutating FS commands (mv, cp, touch, mkdir, tee, PowerShell Set-Content/Out-File/...)
    if exe in rules.mutating_fs_cmds:
        if is_ro:
            return (
                "blocked",
                "mutating_fs",
                f"read-only sandbox blocks mutating token {exe!r}",
                True,
                True,
                True,
                False,
            )
        if escaped_tok is not None:
            return (
                "high_risk",
                "outside_workspace",
                f"command targets path outside workspace ({escaped_tok})",
                True,
                False,
                True,
                False,
            )
        return ("mutating", "mutating_fs", f"mutating command {exe!r}", False, False, True, False)

    # 9. Outside-workspace escape on otherwise safe command (e.g., `cat ../../etc/passwd`)
    if escaped_tok is not None:
        return (
            "high_risk",
            "outside_workspace",
            f"command targets path outside workspace ({escaped_tok})",
            True,
            False,
            False,
            False,
        )

    return ("safe", "safe", "", False, False, False, False)


def classify_command_risk(
    command: str,
    *,
    policy: SandboxPolicy = "workspace-write",
    workspace_root: str | None = None,
    os_enforced: bool = False,
    permissions_config: PermissionsConfig | Mapping[str, Any] | None = None,
    rules: CommandRiskRuleTable = DEFAULT_COMMAND_RISK_RULES,
) -> CommandRiskAssessment:
    """Classify shell command risk with two-layer invariants + configurable ``[permissions]``.

    Shared single source of truth used by ``SandboxLauncher.command_allowed``,
    ``KernelTurnsMixin._needs_approval``, and ``KernelTurnsMixin._plan_mode_allows_tool``.
    """
    raw = (command or "").strip()
    if not raw:
        return CommandRiskAssessment(
            level="safe",
            category="safe",
            reason="",
            requires_approval=False,
            blocked_in_sandbox=False,
            blocked_in_plan_mode=False,
        )

    if permissions_config is None:
        perms = load_permissions_config(workspace_root)
    elif isinstance(permissions_config, PermissionsConfig):
        perms = permissions_config
    else:
        perms = PermissionsConfig.from_mapping(permissions_config)

    segments = _split_shell_segments(raw) or [raw]
    has_shell_op = _has_unquoted_shell_operator(raw)
    has_redir, redir_targets = _has_unquoted_output_redirection(raw)

    # Highest-precedence policy override: [permissions].deny
    denied_pat = _match_permission_list(raw, segments, perms.deny, allow_mode=False)
    if denied_pat is not None:
        return CommandRiskAssessment(
            level="blocked",
            category="policy_deny",
            reason=f"command denied by [permissions].deny rule {denied_pat!r}",
            requires_approval=True,
            blocked_in_sandbox=True,
            blocked_in_plan_mode=True,
            matched_rule=denied_pat,
            permission_override="deny",
            has_structural_invariant=has_shell_op,
        )

    # Evaluate every segment and take the highest-severity classification.
    best_level: RiskLevel = "safe"
    best_category = "safe"
    best_reason = ""
    any_requires_approval = False
    any_blocked_sandbox = False
    any_blocked_plan = False
    any_structural = has_shell_op

    for seg in segments:
        lvl, cat, rsn, req_ap, blk_sbx, blk_plan, struct_inv = _classify_segment(
            seg,
            policy=policy,
            workspace_root=workspace_root,
            redirection_targets=redir_targets,
            rules=rules,
        )
        any_requires_approval = any_requires_approval or req_ap
        any_blocked_sandbox = any_blocked_sandbox or blk_sbx
        any_blocked_plan = any_blocked_plan or blk_plan
        any_structural = any_structural or struct_inv
        if _RISK_ORDER[lvl] > _RISK_ORDER[best_level]:
            best_level = lvl
            best_category = cat
            best_reason = rsn
        elif _RISK_ORDER[lvl] == _RISK_ORDER[best_level] and not best_reason and rsn:
            best_category = cat
            best_reason = rsn

    # Output redirection check (`>`, `>>`, etc.)
    if has_redir:
        any_blocked_plan = True
        if policy == "read-only":
            any_blocked_sandbox = True
            any_requires_approval = True
            if _RISK_ORDER["blocked"] > _RISK_ORDER[best_level]:
                best_level = "blocked"
                best_category = "redirection"
                best_reason = "read-only sandbox blocks output redirection"
        elif _RISK_ORDER["mutating"] > _RISK_ORDER[best_level]:
            best_level = "mutating"
            best_category = "redirection"
            best_reason = "shell output redirection ('>'/'>>')"

    # Unquoted command substitution ($(...) or backticks) is a Layer-1 structural risk
    # and MUST be blocked under read-only so `echo $(touch pwned)` cannot bypass confinement.
    if _has_unquoted_command_substitution(raw):
        any_requires_approval = True
        any_blocked_plan = True
        any_structural = True
        if policy == "read-only":
            any_blocked_sandbox = True
            if _RISK_ORDER["blocked"] > _RISK_ORDER[best_level]:
                best_level = "blocked"
                best_category = "subshell"
                best_reason = "read-only sandbox blocks command substitution"
        elif _RISK_ORDER["high_risk"] > _RISK_ORDER[best_level]:
            best_level = "high_risk"
            best_category = "subshell"
            best_reason = "command substitution requires approval"

    # When OS filesystem confinement is NOT enforced under workspace-write,
    # outside-workspace escapes are explicitly flagged as high-risk / approval-gated.
    if not os_enforced and best_category == "outside_workspace":
        any_requires_approval = True

    # Under danger-full-access, never block in sandbox (except explicit deny handled above)
    if policy == "danger-full-access":
        any_blocked_sandbox = False

    # Second precedence: [permissions].ask (forces approval, overrides allow)
    ask_pat = _match_permission_list(raw, segments, perms.ask, allow_mode=False)
    if ask_pat is not None:
        eff_level: RiskLevel = (
            best_level if _RISK_ORDER[best_level] >= _RISK_ORDER["high_risk"] else "high_risk"
        )
        return CommandRiskAssessment(
            level=eff_level,
            category=best_category if best_category != "safe" else "policy_ask",
            reason=f"command requires approval by [permissions].ask rule {ask_pat!r}",
            requires_approval=True,
            blocked_in_sandbox=any_blocked_sandbox,
            blocked_in_plan_mode=any_blocked_plan,
            matched_rule=ask_pat,
            permission_override="ask",
            has_structural_invariant=any_structural,
        )

    # Third precedence: [permissions].allow
    # NEVER bypasses read-only sandbox blocks, Layer-1 hard structural invariants,
    # or outside-workspace escapes.
    if not any_blocked_sandbox and not any_structural and best_category != "outside_workspace":
        allow_pat = _match_permission_list(raw, segments, perms.allow, allow_mode=True)
        if allow_pat is not None:
            return CommandRiskAssessment(
                level="safe" if best_level == "safe" else "mutating",
                category=best_category if best_category != "safe" else "policy_allow",
                reason=best_reason,
                requires_approval=False,
                blocked_in_sandbox=False,
                blocked_in_plan_mode=any_blocked_plan,
                matched_rule=allow_pat,
                permission_override="allow",
                has_structural_invariant=False,
            )

    return CommandRiskAssessment(
        level=best_level,
        category=best_category,
        reason=best_reason,
        requires_approval=any_requires_approval,
        blocked_in_sandbox=any_blocked_sandbox,
        blocked_in_plan_mode=any_blocked_plan,
        matched_rule=None,
        permission_override=None,
        has_structural_invariant=any_structural,
    )


# ---------------------------------------------------------------------------
# Persistent per-workspace approval rule store
# ---------------------------------------------------------------------------


def _normalize_workspace_key(workspace_root: str | None) -> str | None:
    if not workspace_root:
        return None
    raw = str(workspace_root).strip()
    if not raw:
        return None
    try:
        resolved = str(Path(raw).resolve())
    except OSError:
        resolved = raw
    return os.path.normcase(resolved.rstrip("\\/"))


class ApprovalRuleStore:
    """Thread-safe persistent JSON store for saved command-prefix approval rules."""

    def __init__(self, path: Path | str | None = None) -> None:
        self._explicit_path = Path(path) if path is not None else None
        self._lock = threading.RLock()

    @property
    def path(self) -> Path:
        """Resolved filesystem path to the persisted approval-rules JSON file."""
        return self._explicit_path if self._explicit_path is not None else approval_rules_path()

    def _read_locked(self) -> list[dict[str, Any]]:
        p = self.path
        if not p.is_file():
            return []
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        raw_rules = data.get("rules") if isinstance(data, dict) else None
        if not isinstance(raw_rules, list):
            return []
        out: list[dict[str, Any]] = []
        for r in raw_rules:
            if not isinstance(r, dict):
                continue
            prefix = [str(tok) for tok in (r.get("prefix") or []) if str(tok)]
            if not prefix:
                continue
            out.append(
                {
                    "rule_id": str(r.get("rule_id") or f"apr_rule_{uuid.uuid4().hex[:12]}"),
                    "tool_name": str(r.get("tool_name") or "shell"),
                    "prefix": prefix,
                    "prefix_display": str(r.get("prefix_display") or " ".join(prefix)),
                    "workspace_root": r.get("workspace_root"),
                    "created_at": str(r.get("created_at") or _iso_now()),
                }
            )
        return out

    def _write_locked(self, rules: list[dict[str, Any]]) -> None:
        p = self.path
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "rules": rules}
        p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def list_rules(self, workspace_root: str | None = None) -> list[dict[str, Any]]:
        """Return saved approval rules, optionally filtered to ``workspace_root``."""
        with self._lock:
            rules = self._read_locked()
            if workspace_root is None:
                return rules
            ws_key = _normalize_workspace_key(workspace_root)
            return [
                r
                for r in rules
                if r.get("workspace_root") is None
                or _normalize_workspace_key(r.get("workspace_root")) == ws_key
            ]

    def add_rule(
        self,
        tool_name: str,
        prefix: list[str],
        *,
        workspace_root: str | None = None,
    ) -> dict[str, Any]:
        """Persist a deduplicated single-command prefix approval rule."""
        clean_tool = (tool_name or "shell").strip() or "shell"
        clean_prefix = [str(tok).strip() for tok in prefix if str(tok).strip()]
        if not clean_prefix:
            raise ValueError("prefix must not be empty")
        norm_ws = _normalize_workspace_key(workspace_root)
        stored_ws: str | None = None
        if workspace_root:
            try:
                stored_ws = str(Path(workspace_root).resolve())
            except OSError:
                stored_ws = str(workspace_root)
        with self._lock:
            rules = self._read_locked()
            for existing in rules:
                if (
                    existing.get("tool_name") == clean_tool
                    and existing.get("prefix") == clean_prefix
                    and _normalize_workspace_key(existing.get("workspace_root")) == norm_ws
                ):
                    return existing
            rule = {
                "rule_id": f"apr_rule_{uuid.uuid4().hex[:12]}",
                "tool_name": clean_tool,
                "prefix": clean_prefix,
                "prefix_display": " ".join(clean_prefix),
                "workspace_root": stored_ws,
                "created_at": _iso_now(),
            }
            rules.append(rule)
            self._write_locked(rules)
            return rule

    def delete_rule(self, rule_id: str) -> bool:
        """Delete a saved approval rule by ``rule_id``; return True if removed."""
        target = (rule_id or "").strip()
        if not target:
            return False
        with self._lock:
            rules = self._read_locked()
            kept = [r for r in rules if r.get("rule_id") != target]
            if len(kept) == len(rules):
                return False
            self._write_locked(kept)
            return True

    def clear_rules(self, workspace_root: str | None = None) -> int:
        """Clear saved rules (globally or for ``workspace_root``); return count removed."""
        with self._lock:
            rules = self._read_locked()
            if workspace_root is None:
                count = len(rules)
                if count:
                    self._write_locked([])
                return count
            ws_key = _normalize_workspace_key(workspace_root)
            kept = [r for r in rules if _normalize_workspace_key(r.get("workspace_root")) != ws_key]
            removed = len(rules) - len(kept)
            if removed:
                self._write_locked(kept)
            return removed

    def matches(
        self,
        tool_name: str,
        args: dict[str, Any] | None,
        *,
        workspace_root: str | None = None,
    ) -> bool:
        """Return True iff ``tool_name``/``args`` matches a saved rule without violating Layer-1 guards."""
        if (tool_name or "") != "shell":
            return False
        cmd = str((args or {}).get("command") or "")
        if not cmd.strip():
            return False
        # Layer-1 structural guard: never match inline eval or privilege escalation
        tokens = _tokenize_command(cmd)
        if not tokens:
            return False
        if _normalize_exe_name(tokens[0]) in PRIVILEGE_ESCALATION_ROOTS:
            return False
        is_eval, _ = _is_inline_eval_segment(tokens)
        if is_eval:
            return False
        for rule in self.list_rules(workspace_root=workspace_root):
            if rule.get("tool_name") != "shell":
                continue
            if command_matches_prefix(cmd, rule.get("prefix") or []):
                return True
        return False


__all__ = [
    "ApprovalRuleStore",
    "CommandRiskAssessment",
    "CommandRiskRuleTable",
    "DEFAULT_COMMAND_RISK_RULES",
    "PRIVILEGE_ESCALATION_ROOTS",
    "PermissionAction",
    "PermissionsConfig",
    "RiskLevel",
    "classify_command_risk",
    "command_matches_prefix",
    "extract_command_prefix",
    "load_permissions_config",
    "normalize_approval_policy",
]
