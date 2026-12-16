"""Two-level Sandbox Architecture barrel: ``SandboxBackend``, ``SandboxSession``, and
``SandboxBackendRegistry`` (docs/PLUGINS.md section 5).
"""

from __future__ import annotations

from .local_session import (
    PLUGIN_HOST_UNAVAILABLE,
    PLUGIN_PERMISSION_DENIED,
    SANDBOX_BACKEND_NOT_FOUND,
    LocalOsSandboxBackend,
    LocalOsSandboxSession,
    _glob_match,
    _uid,
)
from .proxied_session import (
    ProxiedSandboxBackend,
    ProxiedSandboxSession,
    _is_method_unsupported,
)
from .registry import SandboxBackendRegistry

__all__ = [
    "PLUGIN_HOST_UNAVAILABLE",
    "PLUGIN_PERMISSION_DENIED",
    "SANDBOX_BACKEND_NOT_FOUND",
    "LocalOsSandboxBackend",
    "LocalOsSandboxSession",
    "ProxiedSandboxBackend",
    "ProxiedSandboxSession",
    "SandboxBackendRegistry",
    "_glob_match",
    "_is_method_unsupported",
    "_uid",
]
