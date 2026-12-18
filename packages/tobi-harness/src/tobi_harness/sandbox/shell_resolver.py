"""Cross-platform shell resolution.

Windows priority (AGENTS.md §6):
  1. explicit user preference
  2. Git Bash (``bash.exe`` from Git for Windows)
  3. PowerShell Core ``pwsh`` >= 7.3 (``-NoProfile -NonInteractive``, UTF-8)
  4. WSL2 (``wsl.exe``)

Hard blacklist: ``powershell.exe`` (Windows PowerShell 5.1) and ``cmd.exe`` are
never selected as agent execution shells.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .subproc import run_sync

BLACKLIST = {"powershell.exe", "cmd.exe", "powershell", "cmd"}

_GIT_BASH_CANDIDATES = [
    r"C:\Program Files\Git\bin\bash.exe",
    r"C:\Program Files\Git\usr\bin\bash.exe",
    r"C:\Program Files (x86)\Git\bin\bash.exe",
]


@dataclass
class ShellSpec:
    """Resolved execution shell descriptor with argv wrapping rules."""

    kind: str  # "git-bash" | "pwsh" | "wsl" | "posix"
    executable: str
    argv_prefix: list[str]

    def wrap(self, command: str) -> list[str]:
        """Wrap a shell command string into an executable argv list."""
        if self.kind == "git-bash":
            return [self.executable, "-lc", command]
        if self.kind == "pwsh":
            # Force UTF-8 output for deterministic parsing.
            prefix = "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
            return [self.executable, *self.argv_prefix, prefix + command]
        if self.kind == "wsl":
            return [self.executable, "bash", "-lc", command]
        return [self.executable, "-c", command]


def _basename_lower(path_str: str) -> str:
    """Extract lowercase executable basename across both POSIX and Windows separators."""
    return path_str.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()


def is_blacklisted(executable: str) -> bool:
    """Return True if ``executable`` names a forbidden legacy Windows shell."""
    return _basename_lower(executable) in BLACKLIST


def _pwsh_version(exe: str) -> tuple[int, ...] | None:
    try:
        out = run_sync(
            [
                exe,
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "$PSVersionTable.PSVersion.ToString()",
            ],
            timeout=8,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    raw = (out.stdout or "").strip().splitlines()
    if not raw:
        return None
    try:
        parts = raw[-1].strip().split(".")
        return tuple(int(x) for x in parts if x.isdigit())
    except ValueError:
        return None


def _find_git_bash() -> str | None:
    for cand in _GIT_BASH_CANDIDATES:
        if Path(cand).exists() and not is_blacklisted(cand):
            return cand
    found = shutil.which("bash")
    if found and not is_blacklisted(found) and "system32" not in found.lower():
        return found
    return None


def _find_pwsh() -> str | None:
    for name in ("pwsh", "pwsh.exe"):
        found = shutil.which(name)
        if found and not is_blacklisted(found):
            ver = _pwsh_version(found)
            if ver and ver >= (7, 3):
                return found
    return None


def _find_wsl() -> str | None:
    found = shutil.which("wsl") or shutil.which("wsl.exe")
    if found and not is_blacklisted(found):
        return found
    return None


_SHELL_CACHE: dict[tuple[Any, ...], ShellSpec | None] = {}


def clear_shell_cache() -> None:
    """Clear the cached ``resolve_shell()`` results (for tests or PATH updates)."""
    _SHELL_CACHE.clear()


def _resolve_shell_uncached(user_pref: str | None, platform_eff: str) -> ShellSpec | None:
    if platform_eff != "win32":
        if user_pref and not is_blacklisted(user_pref):
            return ShellSpec("posix", user_pref, [])
        sh = shutil.which("bash") or shutil.which("sh") or "/bin/sh"
        return ShellSpec("posix", sh, [])

    # Windows: explicit user preference first (if not blacklisted & exists).
    if user_pref and not is_blacklisted(user_pref):
        ex = user_pref if Path(user_pref).exists() else shutil.which(user_pref)
        if ex:
            name = _basename_lower(ex)
            if "bash" in name:
                kind = "git-bash"
            elif name.startswith("wsl"):
                kind = "wsl"
            else:
                kind = "pwsh"
            prefix = ["-NoProfile", "-NonInteractive", "-Command"] if kind == "pwsh" else []
            return ShellSpec(kind, ex, prefix)

    gb = _find_git_bash()
    if gb:
        return ShellSpec("git-bash", gb, [])

    pwsh = _find_pwsh()
    if pwsh:
        return ShellSpec("pwsh", pwsh, ["-NoProfile", "-NonInteractive", "-Command"])

    wsl = _find_wsl()
    if wsl:
        return ShellSpec("wsl", wsl, [])

    return None


def resolve_shell(
    *,
    user_pref: str | None = None,
    platform: str | None = None,
) -> ShellSpec | None:
    """Resolve the agent execution shell per the platform priority order."""
    platform_eff = platform or globals().get("platform") or sys.platform
    # Include function identities in the cache key so monkeypatched tests bypass stale entries.
    key = (
        user_pref,
        platform_eff,
        os.environ.get("PATH", ""),
        id(shutil.which),
        id(subprocess.run),
        id(run_sync),
        id(Path.exists),
        id(os.path.exists),
        id(_find_git_bash),
        id(_find_pwsh),
        id(_find_wsl),
    )
    if key in _SHELL_CACHE:
        cached = _SHELL_CACHE[key]
        if cached is None:
            if not user_pref:
                return None
        else:
            return ShellSpec(cached.kind, cached.executable, list(cached.argv_prefix))

    spec = _resolve_shell_uncached(user_pref, platform_eff)
    # Avoid caching negative user_pref misses in case a caller creates the binary dynamically.
    if spec is not None or not user_pref:
        _SHELL_CACHE[key] = spec
    if spec is None:
        return None
    return ShellSpec(spec.kind, spec.executable, list(spec.argv_prefix))


def shell_available() -> dict[str, bool]:
    """Probe which supported Windows/cross-platform shells are currently installed."""
    return {
        "git_bash": bool(_find_git_bash()),
        "pwsh": bool(_find_pwsh()),
        "wsl": bool(_find_wsl()),
    }


__all__ = [
    "BLACKLIST",
    "ShellSpec",
    "clear_shell_cache",
    "resolve_shell",
    "is_blacklisted",
    "shell_available",
    "os",
]
