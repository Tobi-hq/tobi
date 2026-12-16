"""Cross-platform runtime diagnostics (``doctor.check``).

Checks Python ``>= 3.11``, ``git``, Windows shells (Git Bash / pwsh >= 7.3),
``ripgrep``, active credential backend, and honest OS/container sandbox
isolation availability. Returns remediation hints.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .providers.store import credential_backend_status
from .sandbox import subproc
from .sandbox.shell_resolver import resolve_shell, shell_available


def _which(cmd: str) -> str | None:
    return shutil.which(cmd)


def _git_version() -> str | None:
    exe = _which("git")
    if not exe:
        return None
    try:
        out = subproc.run_sync([exe, "--version"], timeout=8, text=True)
        return (out.stdout or "").strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _rg_version() -> str | None:
    exe = _which("rg")
    if not exe:
        return None
    try:
        out = subproc.run_sync([exe, "--version"], timeout=8, text=True)
        return (out.stdout or "").splitlines()[0] if out.stdout else None
    except (OSError, subprocess.SubprocessError):
        return None


def _docker_status() -> tuple[bool, bool, str | None]:
    """Probe Docker CLI & daemon availability.

    Returns ``(cli_installed, daemon_ready, detail)``.
    """
    exe = _which("docker")
    if not exe:
        return False, False, None
    try:
        out = subproc.run_sync(
            [exe, "info", "--format", "{{.ServerVersion}}"],
            timeout=4.0,
            text=True,
        )
        if out.returncode == 0:
            ver = (out.stdout or "").strip()
            return True, True, f"v{ver}" if ver else "daemon ready"
        return True, False, "daemon not running"
    except (OSError, subprocess.SubprocessError):
        return True, False, "daemon unreachable"


def _win_native_sandbox_helper() -> str | None:
    env_path = (os.environ.get("TOBI_WIN_SANDBOX_HELPER") or "").strip()
    if env_path and Path(env_path).is_file():
        return env_path
    return _which("tobi-win-sandbox")


def _check(name: str, ok: bool, detail: str, hint: str | None = None) -> dict[str, Any]:
    return {"name": name, "ok": ok, "detail": detail, "hint": hint}


def run_doctor(python_exe: str | None = None, *, platform: str | None = None) -> dict[str, Any]:
    """Run cross-platform runtime health checks and return a structured report."""
    platform = platform or sys.platform
    checks: list[dict[str, Any]] = []

    # Python version
    ver = sys.version_info
    py_ok = ver >= (3, 11)
    checks.append(
        _check(
            "python",
            py_ok,
            f"{ver.major}.{ver.minor}.{ver.micro}",
            None
            if py_ok
            else (
                "Install Python >= 3.11 (winget install Python.Python.3.12)"
                if platform == "win32"
                else "Install Python >= 3.11"
            ),
        )
    )

    # git
    gv = _git_version()
    checks.append(
        _check(
            "git",
            bool(gv),
            gv or "not found",
            None
            if gv
            else ("Install git (winget install Git.Git)" if platform == "win32" else "Install git"),
        )
    )

    # shells
    shell = resolve_shell(platform=platform)
    shell_ok = shell is not None
    if platform == "win32":
        avail = shell_available()
        shell_detail = (
            f"resolved: {shell.kind} ({shell.executable})"
            if shell
            else "no Git Bash / pwsh>=7.3 / WSL2 found"
        )
        hint = (
            None
            if shell_ok
            else "Install Git Bash or PowerShell 7.3+ (winget install Microsoft.PowerShell)"
        )
        checks.append(_check("shell", shell_ok, shell_detail, hint))
        checks.append(
            _check(
                "git_bash_available",
                avail["git_bash"],
                "available" if avail["git_bash"] else "absent",
            )
        )
        checks.append(
            _check(
                "pwsh_available",
                avail["pwsh"],
                "available (>=7.3)" if avail["pwsh"] else "absent or <7.3",
            )
        )
    else:
        shell_detail = (
            f"resolved: {shell.kind} ({shell.executable})" if shell else "no POSIX shell found"
        )
        hint = None if shell_ok else "Install bash"
        checks.append(_check("shell", shell_ok, shell_detail, hint))

    # ripgrep (optional)
    rg = _rg_version()
    checks.append(
        _check(
            "ripgrep",
            bool(rg),
            rg or "not found (optional — pure-Python grep fallback enabled)",
        )
    )

    # credential backend
    cred_status = credential_backend_status()
    cred_backend = str(cred_status.get("backend") or "file_0600")
    cred_encrypted = bool(cred_status.get("encrypted_at_rest", False))
    if cred_encrypted:
        cred_detail = f"{cred_backend} (OS-backed encrypted storage)"
        cred_hint = None
    else:
        cred_detail = f"{cred_backend} (0600 file fallback; no OS keyring daemon active)"
        cred_hint = (
            "Enable an OS keyring (Windows DPAPI, macOS Keychain, or Linux secret-tool/D-Bus) "
            "for encrypted-at-rest credentials"
        )
    checks.append(_check("credential_backend", True, cred_detail, cred_hint))

    # sandbox availability (strictly honest about OS filesystem confinement)
    docker_installed, docker_ready, docker_detail = _docker_status()
    sb_hint: str | None = None
    if platform == "win32":
        win_helper = _win_native_sandbox_helper()
        if docker_ready:
            sb_ok = True
            sb_detail = (
                f"Docker container isolation ({docker_detail}); local-os provides Win32 Job Object "
                "process-tree cleanup only (no native OS filesystem confinement)"
            )
        elif win_helper:
            sb_ok = True
            sb_detail = (
                f"Windows native sandbox helper ({win_helper}) + Win32 Job Object "
                "process-tree cleanup"
            )
        else:
            sb_ok = False
            docker_note = f"Docker {docker_detail}" if docker_installed else "Docker not installed"
            sb_detail = (
                "Win32 Job Object process-tree cleanup + command-level policy only "
                f"(no OS filesystem confinement; {docker_note})"
            )
            sb_hint = "Install or start Docker Desktop to enable container filesystem isolation on Windows"
    elif platform == "darwin":
        has_sandbox_exec = bool(_which("sandbox-exec"))
        if has_sandbox_exec:
            sb_ok = True
            sb_detail = (
                f"sandbox-exec (OS filesystem confinement) + Docker ({docker_detail})"
                if docker_ready
                else "sandbox-exec (OS filesystem confinement)"
            )
        elif docker_ready:
            sb_ok = True
            sb_detail = f"Docker container isolation ({docker_detail}); sandbox-exec missing"
        else:
            sb_ok = False
            sb_detail = (
                "sandbox-exec missing (command-level policy only; no OS filesystem confinement)"
            )
            sb_hint = "Ensure macOS sandbox-exec or Docker is available for filesystem confinement"
    else:
        has_bwrap = bool(_which("bwrap"))
        if has_bwrap:
            sb_ok = True
            sb_detail = (
                f"bwrap (OS filesystem & network confinement) + Docker ({docker_detail})"
                if docker_ready
                else "bwrap (OS filesystem & network confinement)"
            )
        elif docker_ready:
            sb_ok = True
            sb_detail = f"Docker container isolation ({docker_detail}); bwrap missing"
            sb_hint = "Install bubblewrap (bwrap) for lightweight local OS filesystem confinement"
        else:
            sb_ok = False
            sb_detail = "bwrap missing (command-level policy only; no OS filesystem confinement)"
            sb_hint = "Install bubblewrap (bwrap) or Docker for OS filesystem confinement"
    checks.append(_check("sandbox", sb_ok, sb_detail, sb_hint))

    ok = all(c["ok"] for c in checks if c["name"] in {"python", "git", "shell"})
    return {
        "ok": ok,
        "platform": platform,
        "python_executable": python_exe or sys.executable,
        "credential_backend": cred_status,
        "checks": checks,
        "remediation": [c["hint"] for c in checks if c.get("hint") and not c["ok"]],
    }


__all__ = ["run_doctor"]
