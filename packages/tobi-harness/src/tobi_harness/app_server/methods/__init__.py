"""RPC method implementations (PROTOCOL.md sections 6 & 7) for the kernel.

``RpcMethodsMixin`` is composed from domain-focused mixins and mixed into
``ServerKernel`` so every ``_rpc_*`` handler is exposed uniformly.
"""

from __future__ import annotations

from .automations import AutomationMethodsMixin
from .commands_core import CommandCoreMethodsMixin, _format_providers_summary
from .commands_ops import CommandOpsMethodsMixin
from .config_providers import ConfigProviderMethodsMixin, _redact
from .context import _BTW_ALLOWED_TOOLS, ContextMethodsMixin, _is_btw_tool_allowed
from .mention_resolve import MentionResolveMethodsMixin
from .mentions import MentionSearchMethodsMixin
from .plugins import PluginMethodsMixin
from .projects import ProjectWorktreeMethodsMixin
from .sandbox import SandboxMethodsMixin
from .sandbox_env import SandboxEnvMethodsMixin
from .storage import StorageMethodsMixin
from .themes import ThemeMethodsMixin
from .workspace import WorkspaceMethodsMixin


class RpcMethodsMixin(
    WorkspaceMethodsMixin,
    CommandCoreMethodsMixin,
    CommandOpsMethodsMixin,
    ContextMethodsMixin,
    ConfigProviderMethodsMixin,
    PluginMethodsMixin,
    ThemeMethodsMixin,
    SandboxMethodsMixin,
    SandboxEnvMethodsMixin,
    StorageMethodsMixin,
    ProjectWorktreeMethodsMixin,
    AutomationMethodsMixin,
    MentionSearchMethodsMixin,
    MentionResolveMethodsMixin,
):
    """Composite mixin exposing all ``_rpc_*`` handlers on :class:`ServerKernel`."""

    pass


__all__ = [
    "RpcMethodsMixin",
    "_BTW_ALLOWED_TOOLS",
    "_format_providers_summary",
    "_is_btw_tool_allowed",
    "_redact",
]
