"""Locate the on-disk ``tobi_plugin_sdk`` source tree across source and frozen installs."""

from __future__ import annotations

import contextlib
import importlib.util
import sys
from pathlib import Path
from typing import Any


def locate_plugin_sdk_src() -> Path | None:
    """Return the parent ``src`` directory containing ``tobi_plugin_sdk/``, if available on disk."""
    # 1. PyInstaller frozen bundle extracts raw SDK sources into _MEIPASS/tobi_plugin_sdk_src.
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidate = Path(meipass) / "tobi_plugin_sdk_src"
            if (candidate / "tobi_plugin_sdk" / "__init__.py").is_file():
                return candidate.resolve()

    # 2. Installed / editable distribution on sys.path.
    with contextlib.suppress(Exception):
        spec = importlib.util.find_spec("tobi_plugin_sdk")
        if spec is not None and spec.origin and spec.origin not in ("frozen", "built-in"):
            pkg_dir = Path(spec.origin).resolve().parent
            if (pkg_dir / "__init__.py").is_file():
                return pkg_dir.parent

    # 3. Monorepo source fallback: packages/tobi-harness/src/tobi_harness/plugins/sdk_locate.py
    with contextlib.suppress(IndexError):
        mono = Path(__file__).resolve().parents[4] / "tobi-plugin-sdk" / "src"
        if (mono / "tobi_plugin_sdk" / "__init__.py").is_file():
            return mono.resolve()

    return None


def plugin_sdk_info() -> dict[str, Any]:
    """Return structured paths and file listing for the local ``tobi_plugin_sdk`` package."""
    root = locate_plugin_sdk_src()
    if root is None:
        raise FileNotFoundError(
            "Unable to locate on-disk tobi_plugin_sdk sources; install tobi-plugin-sdk or run from a source checkout."
        )
    pkg_dir = root / "tobi_plugin_sdk"
    sdk_version = "1.0.0"
    with contextlib.suppress(Exception):
        from tobi_plugin_sdk.models import SDK_VERSION

        sdk_version = str(SDK_VERSION)
    return {
        "pythonpath": str(root),
        "package_dir": str(pkg_dir),
        "version": sdk_version,
        "files": sorted(p.name for p in pkg_dir.glob("*.py")),
    }


__all__ = ["locate_plugin_sdk_src", "plugin_sdk_info"]
