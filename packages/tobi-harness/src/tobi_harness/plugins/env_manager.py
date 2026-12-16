"""Single shared plugin environment manager (``~/.tobi/plugin-env/``).

Implements:
  * Zero-dependency fast path: plugins requiring only ``tobi-plugin-sdk`` (or
    nothing) load directly with zero ``uv``/``pip`` overhead.
  * Dry-run conflict guard: plugins declaring third-party PEP 508 dependencies
    run ``uv pip install --dry-run`` (or ``pip install --dry-run``) constrained
    by all active plugins and ``tobi-plugin-sdk`` before mutating the shared env.
"""

from __future__ import annotations

import re
import shutil
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import errors as _errors
from .. import paths as _paths
from ..errors import RpcError
from ..sandbox.subproc import run_sync

PLUGIN_DEPENDENCY_CONFLICT = getattr(_errors, "PLUGIN_DEPENDENCY_CONFLICT", -32011)

_REQ_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def _default_plugin_env_dir() -> Path:
    fn = getattr(_paths, "plugin_env_dir", None)
    if callable(fn):
        return fn()
    return _paths.tobi_home() / "plugin-env"


def _normalize_pkg_name(req: str) -> str:
    m = _REQ_NAME_RE.match(req)
    if not m:
        return ""
    return re.sub(r"[-_.]+", "-", m.group(1)).lower()


def is_zero_dep(dependencies: Sequence[str]) -> bool:
    """Return True if ``dependencies`` requires no third-party packages."""
    for raw in dependencies:
        cleaned = raw.strip()
        if not cleaned or cleaned.startswith("#"):
            continue
        pkg = _normalize_pkg_name(cleaned)
        if pkg != "tobi-plugin-sdk":
            return False
    return True


def _extract_exact_pins(reqs: Sequence[str]) -> dict[str, set[str]]:
    pins: dict[str, set[str]] = {}
    for raw in reqs:
        pkg = _normalize_pkg_name(raw)
        if not pkg:
            continue
        for m in re.finditer(r"==\s*([^\s,;]+)", raw):
            pins.setdefault(pkg, set()).add(m.group(1).strip())
    return pins


@dataclass
class EnvInstallResult:
    """Outcome of installing or verifying plugin dependencies in ``plugin-env``."""

    fast_path: bool
    installed: list[str] = field(default_factory=list)
    python: str = ""
    dry_run: bool = False
    command: list[str] = field(default_factory=list)


class PluginEnvManager:
    """Manages the single shared ``~/.tobi/plugin-env/`` virtual environment."""

    def __init__(
        self,
        env_dir: Path | None = None,
        *,
        sdk_constraint: str = "tobi-plugin-sdk>=1.0,<2.0",
        runner: Callable[..., Any] | None = None,
    ) -> None:
        self._explicit_env_dir = env_dir
        self.sdk_constraint = sdk_constraint
        self._runner = runner or run_sync

    @property
    def env_dir(self) -> Path:
        """Return the resolved path to the shared plugin virtual environment."""
        return (
            self._explicit_env_dir
            if self._explicit_env_dir is not None
            else _default_plugin_env_dir()
        )

    def python_executable(self) -> Path:
        """Return the venv Python binary if initialized, otherwise ``sys.executable``."""
        win_py = self.env_dir / "Scripts" / "python.exe"
        if win_py.is_file():
            return win_py
        posix_py = self.env_dir / "bin" / "python"
        if posix_py.is_file():
            return posix_py
        return Path(sys.executable)

    def _venv_python_target(self) -> Path:
        if sys.platform == "win32":
            return self.env_dir / "Scripts" / "python.exe"
        return self.env_dir / "bin" / "python"

    def ensure_env(self) -> Path:
        """Create the shared ``plugin-env`` venv if missing and return its Python path."""
        py = self._venv_python_target()
        if py.is_file():
            return py
        self.env_dir.parent.mkdir(parents=True, exist_ok=True)
        uv = shutil.which("uv")
        if uv:
            res = self._runner([uv, "venv", str(self.env_dir)], timeout=120)
        elif getattr(sys, "frozen", False):
            sys_py = shutil.which("python3") or shutil.which("python")
            if not sys_py:
                raise RpcError(
                    PLUGIN_DEPENDENCY_CONFLICT,
                    "Installing plugins with third-party Python dependencies requires "
                    "`uv` or Python 3.11+ on PATH.",
                )
            res = self._runner([sys_py, "-m", "venv", str(self.env_dir)], timeout=120)
        else:
            res = self._runner([sys.executable, "-m", "venv", str(self.env_dir)], timeout=120)
        if getattr(res, "returncode", 1) != 0:
            raise RpcError(
                PLUGIN_DEPENDENCY_CONFLICT,
                f"Failed to create shared plugin environment at {self.env_dir}: "
                f"{(getattr(res, 'stderr', '') or getattr(res, 'stdout', '')).strip()}",
            )
        return py

    def _detect_local_pin_conflicts(
        self,
        plugin_id: str,
        dependencies: Sequence[str],
        active_constraints: dict[str, list[str]],
    ) -> list[dict[str, Any]]:
        conflicts: list[dict[str, Any]] = []
        new_pins = _extract_exact_pins(dependencies)
        for existing_pid, existing_reqs in active_constraints.items():
            if existing_pid == plugin_id:
                continue
            existing_pins = _extract_exact_pins(existing_reqs)
            for pkg, new_vers in new_pins.items():
                old_vers = existing_pins.get(pkg)
                if old_vers and new_vers != old_vers:
                    conflicts.append(
                        {
                            "package": pkg,
                            "requested_by": plugin_id,
                            "requested_versions": sorted(new_vers),
                            "conflicting_plugin": existing_pid,
                            "existing_versions": sorted(old_vers),
                        }
                    )
        return conflicts

    def _build_install_cmd(self, env_py: Path, reqs: list[str], *, dry_run: bool) -> list[str]:
        uv = shutil.which("uv")
        if uv:
            cmd = [uv, "pip", "install", "--python", str(env_py)]
            if dry_run:
                cmd.append("--dry-run")
            cmd.extend(reqs)
            return cmd
        cmd = [str(env_py), "-m", "pip", "install"]
        if dry_run:
            cmd.append("--dry-run")
        cmd.extend(reqs)
        return cmd

    def check_and_install(
        self,
        plugin_id: str,
        dependencies: Sequence[str],
        *,
        active_constraints: dict[str, list[str]] | None = None,
        dry_run_only: bool = False,
    ) -> EnvInstallResult:
        """Resolve and install third-party plugin dependencies into ``~/.tobi/plugin-env/``.

        Pure-Python zero-dependency plugins bypass ``uv``/``pip`` entirely.
        """
        cleaned = [d.strip() for d in dependencies if d and d.strip()]
        if is_zero_dep(cleaned):
            return EnvInstallResult(
                fast_path=True,
                installed=[],
                python=str(self.python_executable()),
                dry_run=dry_run_only,
            )

        constraints = dict(active_constraints or {})
        local_conflicts = self._detect_local_pin_conflicts(plugin_id, cleaned, constraints)
        if local_conflicts:
            summary = "; ".join(
                f"{c['package']} ({c['requested_versions']} vs {c['conflicting_plugin']} {c['existing_versions']})"
                for c in local_conflicts
            )
            raise RpcError(
                PLUGIN_DEPENDENCY_CONFLICT,
                f"Dependency conflict for plugin {plugin_id!r}: {summary}",
                {"plugin_id": plugin_id, "conflicts": local_conflicts},
            )

        # Combine third-party requirements from all enabled plugins + the new one,
        # excluding tobi-plugin-sdk (handled separately / provided by Tobi).
        combined: list[str] = []
        for pid, reqs in constraints.items():
            if pid == plugin_id:
                continue
            for r in reqs:
                if _normalize_pkg_name(r) != "tobi-plugin-sdk":
                    combined.append(r)
        third_party = [r for r in cleaned if _normalize_pkg_name(r) != "tobi-plugin-sdk"]
        combined.extend(third_party)

        env_py = self.ensure_env()
        dry_cmd = self._build_install_cmd(env_py, combined, dry_run=True)
        dry_res = self._runner(dry_cmd, timeout=180)
        if getattr(dry_res, "returncode", 1) != 0:
            err_text = (getattr(dry_res, "stderr", "") or getattr(dry_res, "stdout", "")).strip()
            raise RpcError(
                PLUGIN_DEPENDENCY_CONFLICT,
                f"Dependency resolution conflict for plugin {plugin_id!r} in {self.env_dir}: {err_text}",
                {
                    "plugin_id": plugin_id,
                    "dependencies": cleaned,
                    "active_plugins": sorted(constraints.keys()),
                    "stderr": err_text,
                },
            )

        if dry_run_only:
            return EnvInstallResult(
                fast_path=False,
                installed=third_party,
                python=str(env_py),
                dry_run=True,
                command=dry_cmd,
            )

        install_cmd = self._build_install_cmd(env_py, combined, dry_run=False)
        inst_res = self._runner(install_cmd, timeout=300)
        if getattr(inst_res, "returncode", 1) != 0:
            err_text = (getattr(inst_res, "stderr", "") or getattr(inst_res, "stdout", "")).strip()
            raise RpcError(
                PLUGIN_DEPENDENCY_CONFLICT,
                f"Failed to install dependencies for plugin {plugin_id!r}: {err_text}",
                {
                    "plugin_id": plugin_id,
                    "dependencies": cleaned,
                    "stderr": err_text,
                },
            )

        return EnvInstallResult(
            fast_path=False,
            installed=third_party,
            python=str(env_py),
            dry_run=False,
            command=install_cmd,
        )


__all__ = [
    "is_zero_dep",
    "EnvInstallResult",
    "PluginEnvManager",
]
