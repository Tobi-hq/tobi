"""Tobi Python microkernel (``packages/tobi-harness``).

Exposes ``tobi-app-server``: a JSON-RPC 2.0 microkernel over ``stdio`` and
``HTTP + WebSocket`` transports, a reversible ``PluginScope`` / hook waterfall,
pure-Python core tools, SQLite ``SessionStore`` + file ``ArchiveStore``, a
cross-platform sandbox & shell resolver, and the shared kernel that both the
native protocol and a thin ACP adapter build on.
"""

from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["__version__"]
