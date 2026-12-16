"""Pure-Python core tools and the frozen per-thread ``ToolRegistry``."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .core import (
        ToolResult,
        apply_patch,
        archive_tool,
        glob,
        grep,
        read_file,
        resolve_within,
    )
    from .registry import ToolRegistry, ToolSpec, build_registry, canonical_json

_CORE_EXPORTS = frozenset(
    {
        "ToolResult",
        "apply_patch",
        "archive_tool",
        "glob",
        "grep",
        "read_file",
        "resolve_within",
    }
)
_REGISTRY_EXPORTS = frozenset(
    {
        "ToolRegistry",
        "ToolSpec",
        "build_registry",
        "canonical_json",
    }
)

__all__ = [
    "ToolResult",
    "apply_patch",
    "archive_tool",
    "glob",
    "grep",
    "read_file",
    "resolve_within",
    "ToolRegistry",
    "ToolSpec",
    "build_registry",
    "canonical_json",
]


def __getattr__(name: str) -> Any:
    if name in _CORE_EXPORTS:
        mod = import_module(".core", __name__)
        val = getattr(mod, name)
        globals()[name] = val
        return val
    if name in _REGISTRY_EXPORTS:
        mod = import_module(".registry", __name__)
        val = getattr(mod, name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
