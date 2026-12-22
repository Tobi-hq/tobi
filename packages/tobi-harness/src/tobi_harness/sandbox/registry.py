"""Registry resolving Sandbox backends and enforcing 3-tier capability checks."""

from __future__ import annotations

from typing import Any

from tobi_core.seams import SandboxBackend as SandboxBackendProto
from tobi_core.seams import SandboxSession as SandboxSessionProto
from tobi_core.types import (
    SandboxBackendInfo,
    SandboxCapabilities,
    SandboxPolicy,
)

from .. import errors as _errors
from ..errors import RpcError
from .docker_backend import DockerSandboxBackend
from .local_session import LocalOsSandboxBackend
from .proxied_session import ProxiedSandboxBackend

PLUGIN_PERMISSION_DENIED = getattr(_errors, "PLUGIN_PERMISSION_DENIED", -32012)
PLUGIN_HOST_UNAVAILABLE = getattr(_errors, "PLUGIN_HOST_UNAVAILABLE", -32013)
SANDBOX_BACKEND_NOT_FOUND = getattr(_errors, "SANDBOX_BACKEND_NOT_FOUND", -32014)


class SandboxBackendRegistry:
    """Registry of built-in and plugin-provided ``SandboxBackend`` instances."""

    def __init__(
        self,
        *,
        register_builtin: bool = True,
        docker_config: dict[str, Any] | None = None,
    ) -> None:
        self._backends: dict[str, SandboxBackendProto] = {}
        if register_builtin:
            self.register(LocalOsSandboxBackend())
            dkr_kwargs = dict(docker_config or {})
            self.register(DockerSandboxBackend(**dkr_kwargs))
            self._register_oci_backend()

    def _register_oci_backend(self) -> None:
        """Register the built-in ``sandbox-oci`` backend."""
        from .oci_backend import create_oci_backend

        self.register(create_oci_backend())

    def register(self, backend: SandboxBackendProto) -> None:
        """Register or replace a ``SandboxBackend`` keyed by ``backend.backend_id``."""
        self._backends[backend.backend_id] = backend

    def unregister(self, backend_id: str) -> bool:
        """Remove a backend by id; returns ``True`` if an entry existed."""
        return self._backends.pop(backend_id, None) is not None

    def unregister_plugin(self, plugin_id: str) -> int:
        """Unregister all sandbox backends contributed by ``plugin_id``."""
        to_remove = [
            bid
            for bid, b in self._backends.items()
            if getattr(b.info, "plugin_id", None) == plugin_id
        ]
        for bid in to_remove:
            self._backends.pop(bid, None)
        return len(to_remove)

    def sync_from_supervisor(
        self,
        supervisor: Any,
        *,
        configured_map: dict[str, bool] | None = None,
    ) -> list[SandboxBackendInfo]:
        """Synchronize plugin-provided ``ProxiedSandboxBackend`` entries from ``PluginHostSupervisor``."""
        # Remove existing plugin-provided backends before re-registering current active ones.
        for bid in [k for k, b in self._backends.items() if getattr(b.info, "plugin_id", None)]:
            self._backends.pop(bid, None)

        registered: list[SandboxBackendInfo] = []
        for desc in supervisor.list_sandbox_backends():
            d = dict(desc)
            plugin_id = str(d.get("plugin_id") or "")
            backend_id = str(d.get("backend_id") or "")
            if not backend_id:
                continue
            caps = SandboxCapabilities.model_validate(d)
            is_configured = bool(configured_map.get(plugin_id, True)) if configured_map else True
            info = SandboxBackendInfo(
                backend_id=backend_id,
                name=str(d.get("name") or backend_id),
                description=str(d.get("description") or ""),
                kind=d.get("kind", "remote_cloud"),
                fs_mode=d.get("fs_mode", "proxied"),
                plugin_id=plugin_id or None,
                supported_policies=list(caps.supported_policies),
                supports_network_isolation=caps.supports_network_isolation,
                supports_ro_git=caps.supports_ro_git,
                supports_native_checkpoint=caps.supports_native_checkpoint,
                supports_suspend_resume=caps.supports_suspend_resume,
                supports_port_forward=caps.supports_port_forward,
                supports_file_sync=bool(
                    caps.supports_file_sync or d.get("fs_mode", "proxied") == "proxied"
                ),
                supports_pty=caps.supports_pty,
                supports_targets=caps.supports_targets,
                supports_env_build=caps.supports_env_build,
                supports_snapshots=caps.supports_snapshots,
                supports_fork=caps.supports_fork,
                supports_artifact_relay=caps.supports_artifact_relay,
                persistent_root=caps.persistent_root,
                configured=is_configured,
                capabilities=caps,
            )
            self.register(ProxiedSandboxBackend(supervisor=supervisor, info=info))
            registered.append(info)
        return registered

    def get(self, backend_id: str) -> SandboxBackendProto:
        """Return the registered backend for ``backend_id`` or raise ``SANDBOX_BACKEND_NOT_FOUND``."""
        backend = self._backends.get(backend_id)
        if backend is None:
            raise RpcError(
                SANDBOX_BACKEND_NOT_FOUND,
                f"Sandbox backend not found: {backend_id!r}",
                {"backend_id": backend_id},
            )
        return backend

    def list_backends(self) -> list[SandboxBackendInfo]:
        """Return descriptors for all currently registered sandbox backends in registration order."""
        return [b.info for b in self._backends.values()]

    def validate_policy(
        self,
        backend_id: str,
        policy: SandboxPolicy,
        *,
        require_network_isolation: bool = False,
        require_ro_git: bool = False,
        allow_degraded: bool = False,
    ) -> SandboxBackendProto:
        """Enforce 3-tier ``SandboxPolicy`` honesty checks (docs/PLUGINS.md §5.3)."""
        backend = self.get(backend_id)
        info = backend.info
        if not info.configured:
            raise RpcError(
                SANDBOX_BACKEND_NOT_FOUND,
                f"Sandbox backend {backend_id!r} is missing required configuration or secrets",
                {"backend_id": backend_id},
            )
        if policy not in info.supported_policies:
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                f"Sandbox backend {backend_id!r} does not support policy {policy!r} "
                f"(supported: {info.supported_policies})",
                {
                    "backend_id": backend_id,
                    "policy": policy,
                    "supported_policies": list(info.supported_policies),
                },
            )
        if require_network_isolation and not info.supports_network_isolation and not allow_degraded:
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                f"Sandbox backend {backend_id!r} does not support network isolation",
                {"backend_id": backend_id, "missing_capability": "supports_network_isolation"},
            )
        if require_ro_git and not info.supports_ro_git and not allow_degraded:
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                f"Sandbox backend {backend_id!r} does not support read-only .git protection",
                {"backend_id": backend_id, "missing_capability": "supports_ro_git"},
            )
        return backend

    async def create_session(
        self,
        backend_id: str,
        thread_id: str,
        workspace_root: str,
        policy: SandboxPolicy = "workspace-write",
        *,
        config: dict[str, Any] | None = None,
        require_network_isolation: bool = False,
        require_ro_git: bool = False,
        allow_degraded: bool = False,
    ) -> SandboxSessionProto:
        """Validate policy honesty constraints and instantiate a thread-bound ``SandboxSession``."""
        backend = self.validate_policy(
            backend_id,
            policy,
            require_network_isolation=require_network_isolation,
            require_ro_git=require_ro_git,
            allow_degraded=allow_degraded,
        )
        return await backend.create_session(thread_id, workspace_root, policy, config=config)
