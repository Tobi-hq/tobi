"""tobi-cli: ``tobi`` command-line client (TUI, headless, serve, attach, acp, doctor).

This package is a *thin* JSON-RPC 2.0 client over ``tobi-harness``. It never
reimplements the agent loop, tool runtime, or context compaction engine; it only drives the
shared microkernel through the native ``tobi-app-server`` protocol (or, for
``tobi acp``, a thin ACP adapter over that same kernel).
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
