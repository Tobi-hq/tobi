"""``tobi-app-server``: router, RPC methods, and CLI bootstrap.

Submodules are imported lazily by callers to avoid a circular import between
``tobi_harness.kernel`` (which imports ``methods``) and ``router`` (which imports
``kernel``).
"""

from __future__ import annotations

__all__ = ["Router", "serve_stdio", "serve", "RpcMethodsMixin", "core_commands"]


def __getattr__(name: str):  # pragma: no cover - thin lazy re-export
    if name in ("Router", "serve_stdio"):
        from . import router

        return getattr(router, name)
    if name == "serve":
        from .__main__ import serve

        return serve
    if name == "RpcMethodsMixin":
        from .methods import RpcMethodsMixin

        return RpcMethodsMixin
    if name == "core_commands":
        from .commands import core_commands

        return core_commands
    raise AttributeError(name)
