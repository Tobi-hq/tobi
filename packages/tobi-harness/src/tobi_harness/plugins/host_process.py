"""Plugin load specs, Windows Job Object process cleanup, and sandbox RPC proxies."""

from __future__ import annotations

import base64
import ctypes
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import errors as _errors

PLUGIN_NOT_FOUND = getattr(_errors, "PLUGIN_NOT_FOUND", -32009)
PLUGIN_API_INCOMPATIBLE = getattr(_errors, "PLUGIN_API_INCOMPATIBLE", -32010)
PLUGIN_PERMISSION_DENIED = getattr(_errors, "PLUGIN_PERMISSION_DENIED", -32012)
PLUGIN_HOST_UNAVAILABLE = getattr(_errors, "PLUGIN_HOST_UNAVAILABLE", -32013)


@dataclass
class PluginLoadSpec:
    """Self-contained specification passed to ``PluginHostSupervisor.load_plugin``."""

    plugin_id: str
    plugin_dir: str
    entry: str = ""
    sandbox_entry: str = ""
    settings: dict[str, Any] = field(default_factory=dict)
    secrets: dict[str, str] = field(default_factory=dict)
    permissions: dict[str, Any] = field(default_factory=dict)
    manifest: dict[str, Any] = field(default_factory=dict)

    def to_rpc_params(self) -> dict[str, Any]:
        """Serialize this load spec into ``plugin.load`` JSON-RPC parameters."""
        return {
            "plugin_id": self.plugin_id,
            "plugin_dir": self.plugin_dir,
            "entry": self.entry,
            "sandbox_entry": self.sandbox_entry,
            "settings": dict(self.settings),
            "secrets": dict(self.secrets),
            "permissions": dict(self.permissions),
            "manifest": dict(self.manifest),
        }

    @classmethod
    def from_manifest(
        cls,
        manifest: Any,
        plugin_dir: str | Path,
        *,
        settings: dict[str, Any] | None = None,
        secrets: dict[str, str] | None = None,
    ) -> PluginLoadSpec:
        """Build a ``PluginLoadSpec`` from a validated ``PluginManifest`` and allowlisted secrets."""
        caps = getattr(manifest, "capabilities", None)
        be = getattr(caps, "backend", None) if caps else None
        sb = getattr(caps, "sandbox", None) if caps else None
        perms = getattr(manifest, "permissions", None)
        perms_dict = perms.model_dump() if hasattr(perms, "model_dump") else dict(perms or {})
        manifest_dict = manifest.model_dump() if hasattr(manifest, "model_dump") else dict(manifest)
        return cls(
            plugin_id=manifest.plugin_id,
            plugin_dir=str(plugin_dir),
            entry=getattr(be, "entry", "") or "",
            sandbox_entry=getattr(sb, "entry", "") or "",
            settings=dict(settings or {}),
            secrets=dict(secrets or {}),
            permissions=perms_dict,
            manifest=manifest_dict,
        )


def _load_kernel32() -> Any:
    """Load kernel32 with explicit 64-bit-safe HANDLE argtypes/restype."""
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.CreateJobObjectW.restype = wintypes.HANDLE

    k32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    k32.SetInformationJobObject.restype = wintypes.BOOL

    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE

    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.AssignProcessToJobObject.restype = wintypes.BOOL

    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    return k32


class _WindowsJobObject:
    """Best-effort Windows Job Object ensuring child process tree teardown."""

    def __init__(self) -> None:
        self._handle: int | None = None
        self._k32: Any = None
        if sys.platform != "win32":
            return
        try:
            k32 = _load_kernel32()
            job = k32.CreateJobObjectW(None, None)
            if not job:
                return

            class _IO_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("ReadOperationCount", ctypes.c_uint64),
                    ("WriteOperationCount", ctypes.c_uint64),
                    ("OtherOperationCount", ctypes.c_uint64),
                    ("ReadTransferCount", ctypes.c_uint64),
                    ("WriteTransferCount", ctypes.c_uint64),
                    ("OtherTransferCount", ctypes.c_uint64),
                ]

            class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", ctypes.c_uint32),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", ctypes.c_uint32),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", ctypes.c_uint32),
                    ("SchedulingClass", ctypes.c_uint32),
                ]

            class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
                    ("IoInfo", _IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = k32.SetInformationJobObject(
                job,
                9,  # JobObjectExtendedLimitInformation
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if not ok:
                k32.CloseHandle(job)
                return
            self._k32 = k32
            self._handle = int(job)
        except Exception:  # noqa: BLE001
            self._handle = None
            self._k32 = None

    def assign_pid(self, pid: int) -> bool:
        if sys.platform != "win32" or not self._handle or pid <= 0:
            return False
        try:
            k32 = self._k32 or _load_kernel32()
            proc_handle = k32.OpenProcess(0x1F0FFF, False, int(pid))
            if not proc_handle:
                return False
            try:
                return bool(k32.AssignProcessToJobObject(self._handle, proc_handle))
            finally:
                k32.CloseHandle(proc_handle)
        except Exception:  # noqa: BLE001
            return False

    def close(self) -> None:
        if sys.platform != "win32" or not self._handle:
            return
        try:
            k32 = self._k32 or _load_kernel32()
            k32.CloseHandle(self._handle)
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._handle = None
            self._k32 = None


def _discover_repo_sdk_src() -> Path | None:
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "packages" / "tobi-plugin-sdk" / "src"
        if candidate.is_dir():
            return candidate
    return None


class HostSandboxProxyMixin:
    """JSON-RPC proxy methods forwarding ``sandbox.*`` calls to ``tobi-plugin-host``."""

    async def sandbox_session_create(
        self,
        backend_id: str,
        *,
        thread_id: str,
        workspace_root: str = "",
        policy: str = "workspace-write",
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "sandbox.session.create",
            {
                "backend_id": backend_id,
                "thread_id": thread_id,
                "workspace_root": workspace_root,
                "policy": policy,
                "config": dict(config or {}),
            },
        )

    async def sandbox_session_status(self, session_id: str) -> dict[str, Any]:
        return await self.call("sandbox.session.status", {"session_id": session_id})

    async def sandbox_session_suspend(self, session_id: str) -> dict[str, Any]:
        return await self.call("sandbox.session.suspend", {"session_id": session_id})

    async def sandbox_session_resume(self, session_id: str) -> dict[str, Any]:
        return await self.call("sandbox.session.resume", {"session_id": session_id})

    async def sandbox_session_destroy(self, session_id: str) -> dict[str, Any]:
        return await self.call("sandbox.session.destroy", {"session_id": session_id})

    async def sandbox_exec_start(self, session_id: str, req: dict[str, Any]) -> dict[str, Any]:
        return await self.call("sandbox.exec.start", {"session_id": session_id, **req})

    async def sandbox_exec_cancel(self, session_id: str, exec_id: str) -> dict[str, Any]:
        return await self.call(
            "sandbox.exec.cancel", {"session_id": session_id, "exec_id": exec_id}
        )

    async def sandbox_fs_list(self, session_id: str, path: str = ".") -> list[dict[str, Any]]:
        res = await self.call("sandbox.fs.list", {"session_id": session_id, "path": path})
        return list(res.get("entries", []))

    async def sandbox_fs_stat(self, session_id: str, path: str) -> dict[str, Any]:
        return await self.call("sandbox.fs.stat", {"session_id": session_id, "path": path})

    async def sandbox_fs_read(
        self, session_id: str, path: str, *, binary: bool = False
    ) -> bytes | str:
        res = await self.call(
            "sandbox.fs.read", {"session_id": session_id, "path": path, "binary": binary}
        )
        content = str(res.get("content", ""))
        if res.get("encoding") == "base64":
            raw = base64.b64decode(content.encode("ascii"))
            return raw if binary else raw.decode("utf-8", errors="replace")
        return content.encode("utf-8") if binary else content

    async def sandbox_fs_write(
        self, session_id: str, path: str, content: str | bytes, *, binary: bool = False
    ) -> dict[str, Any]:
        is_bin = binary or isinstance(content, (bytes, bytearray))
        payload = (
            base64.b64encode(bytes(content)).decode("ascii")
            if isinstance(content, (bytes, bytearray))
            else (base64.b64encode(content.encode("utf-8")).decode("ascii") if binary else content)
        )
        return await self.call(
            "sandbox.fs.write",
            {"session_id": session_id, "path": path, "content": payload, "binary": is_bin},
        )

    async def sandbox_fs_delete(self, session_id: str, path: str) -> bool:
        res = await self.call("sandbox.fs.delete", {"session_id": session_id, "path": path})
        return bool(res.get("deleted", False))

    async def sandbox_fs_apply_patch(self, session_id: str, patch: str) -> dict[str, Any]:
        return await self.call("sandbox.fs.apply_patch", {"session_id": session_id, "patch": patch})

    async def sandbox_fs_grep(
        self,
        session_id: str,
        pattern: str,
        path: str = ".",
        *,
        regex: bool = True,
        max_matches: int = 500,
    ) -> list[dict[str, Any]]:
        res = await self.call(
            "sandbox.fs.grep",
            {
                "session_id": session_id,
                "pattern": pattern,
                "path": path,
                "regex": regex,
                "max_matches": max_matches,
            },
        )
        return list(res.get("matches", []))

    async def sandbox_fs_glob(self, session_id: str, pattern: str, path: str = ".") -> list[str]:
        res = await self.call(
            "sandbox.fs.glob", {"session_id": session_id, "pattern": pattern, "path": path}
        )
        return list(res.get("paths", []))

    async def sandbox_git_status(self, session_id: str) -> dict[str, Any]:
        return await self.call("sandbox.git.status", {"session_id": session_id})

    async def sandbox_git_diff(
        self,
        session_id: str,
        *,
        staged: bool = False,
        path: str | None = None,
        base: str | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "sandbox.git.diff",
            {"session_id": session_id, "staged": staged, "path": path, "base": base},
        )

    async def sandbox_checkpoint_create(self, session_id: str, turn_id: str) -> dict[str, Any]:
        return await self.call(
            "sandbox.checkpoint.create", {"session_id": session_id, "turn_id": turn_id}
        )

    async def sandbox_checkpoint_restore(self, session_id: str, checkpoint_id: str) -> bool:
        res = await self.call(
            "sandbox.checkpoint.restore",
            {"session_id": session_id, "checkpoint_id": checkpoint_id},
        )
        return bool(res.get("restored", False))

    async def sandbox_port_forward(
        self,
        session_id: str,
        *,
        remote_port: int,
        local_port: int | None = None,
        protocol: str = "http",
        label: str = "",
        public_preview: bool = False,
    ) -> dict[str, Any]:
        return await self.call(
            "sandbox.port.forward",
            {
                "session_id": session_id,
                "remote_port": remote_port,
                "local_port": local_port,
                "protocol": protocol,
                "label": label,
                "public_preview": public_preview,
            },
        )

    async def sandbox_port_unforward(self, session_id: str, forward_id: str) -> bool:
        res = await self.call(
            "sandbox.port.unforward",
            {"session_id": session_id, "forward_id": forward_id},
        )
        return bool(res.get("unforwarded", False))

    async def sandbox_port_list(self, session_id: str) -> list[dict[str, Any]]:
        res = await self.call("sandbox.port.list", {"session_id": session_id})
        return list(res.get("ports", []))

    async def sandbox_sync_start(
        self,
        session_id: str,
        *,
        local_path: str = "",
        remote_path: str = ".",
        direction: str = "bidirectional",
        watch: bool = True,
        ignore: list[str] | None = None,
        delete: bool = False,
        interval_ms: int = 1000,
        conflict: str = "newer",
    ) -> dict[str, Any]:
        return await self.call(
            "sandbox.sync.start",
            {
                "session_id": session_id,
                "local_path": local_path,
                "remote_path": remote_path,
                "direction": direction,
                "watch": bool(watch),
                "ignore": list(ignore) if ignore is not None else [],
                "delete": bool(delete),
                "interval_ms": int(interval_ms),
                "conflict": conflict,
            },
        )

    async def sandbox_sync_stop(self, session_id: str, *, sync_id: str | None = None) -> bool:
        res = await self.call(
            "sandbox.sync.stop",
            {"session_id": session_id, "sync_id": sync_id},
        )
        return bool(res.get("stopped", False))

    async def sandbox_sync_now(
        self,
        session_id: str,
        *,
        sync_id: str | None = None,
        direction: str | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "sandbox.sync.now",
            {"session_id": session_id, "sync_id": sync_id, "direction": direction},
        )

    async def sandbox_sync_status(self, session_id: str) -> dict[str, Any]:
        return await self.call("sandbox.sync.status", {"session_id": session_id})

    # -- Scale API proxies (docs/ENVIRONMENT.md §5) -------------------------

    async def sandbox_env_build(
        self,
        backend_id: str,
        workspace_root: str,
        env_hash: str,
        contract: dict[str, Any] | None = None,
        *,
        config: dict[str, Any] | None = None,
        force: bool = False,
        request_id: str = "",
    ) -> dict[str, Any]:
        return await self.call(
            "sandbox.env.build",
            {
                "backend_id": backend_id,
                "workspace_root": workspace_root,
                "env_hash": env_hash,
                "contract": dict(contract or {}),
                "config": dict(config or {}),
                "force": bool(force),
                "request_id": request_id,
            },
            timeout=3600.0,
        )

    async def sandbox_env_gc(
        self,
        backend_id: str,
        *,
        workspace_root: str | None = None,
        env_hash: str | None = None,
        config: dict[str, Any] | None = None,
        prune_orphans: bool = True,
    ) -> dict[str, Any]:
        return await self.call(
            "sandbox.env.gc",
            {
                "backend_id": backend_id,
                "workspace_root": workspace_root,
                "env_hash": env_hash,
                "config": dict(config or {}),
                "prune_orphans": bool(prune_orphans),
            },
        )

    async def sandbox_snapshot_list(
        self,
        backend_id: str,
        workspace_root: str | None = None,
        *,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "sandbox.snapshot.list",
            {
                "backend_id": backend_id,
                "workspace_root": workspace_root,
                "config": dict(config or {}),
            },
        )

    async def sandbox_snapshot_save(
        self,
        backend_id: str = "",
        *,
        session_id: str | None = None,
        thread_id: str = "",
        workspace_root: str = "",
        name: str = "",
        include_tier2: bool = True,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "backend_id": backend_id,
            "session_id": session_id,
            "thread_id": thread_id,
            "workspace_root": workspace_root,
            "name": name,
            "include_tier2": bool(include_tier2),
            "config": dict(config or {}),
        }
        return await self.call("sandbox.snapshot.save", payload)

    async def sandbox_snapshot_delete(
        self,
        backend_id: str = "",
        snapshot_id: str = "",
        *,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "sandbox.snapshot.delete",
            {
                "backend_id": backend_id,
                "snapshot_id": snapshot_id,
                "config": dict(config or {}),
            },
        )

    async def sandbox_fork(
        self,
        backend_id: str,
        *,
        source_thread_id: str | None = None,
        snapshot_id: str | None = None,
        count: int = 1,
        workspace_mode: str = "worktree",
        relay_artifacts: bool = False,
        workspace_root: str = "",
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "sandbox.fork",
            {
                "backend_id": backend_id,
                "source_thread_id": source_thread_id,
                "snapshot_id": snapshot_id,
                "count": int(count),
                "workspace_mode": workspace_mode,
                "relay_artifacts": bool(relay_artifacts),
                "workspace_root": workspace_root,
                "config": dict(config or {}),
            },
        )

    async def sandbox_artifact_export(
        self,
        backend_id: str = "",
        *,
        session_id: str | None = None,
        thread_id: str = "",
        workspace_root: str = "",
        paths: list[str] | None = None,
        destination: str = "host",
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "sandbox.artifact.export",
            {
                "backend_id": backend_id,
                "session_id": session_id,
                "thread_id": thread_id,
                "workspace_root": workspace_root,
                "paths": list(paths) if paths is not None else None,
                "destination": destination,
                "config": dict(config or {}),
            },
        )

    async def sandbox_artifact_import(
        self,
        backend_id: str = "",
        *,
        session_id: str | None = None,
        thread_id: str = "",
        workspace_root: str = "",
        relay_id: str = "",
        paths: list[str] | None = None,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "sandbox.artifact.import",
            {
                "backend_id": backend_id,
                "session_id": session_id,
                "thread_id": thread_id,
                "workspace_root": workspace_root,
                "relay_id": relay_id,
                "paths": list(paths) if paths is not None else None,
                "config": dict(config or {}),
            },
        )

    async def sandbox_packages_list(
        self,
        backend_id: str,
        workspace_root: str,
        *,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "sandbox.packages.list",
            {
                "backend_id": backend_id,
                "workspace_root": workspace_root,
                "config": dict(config or {}),
            },
        )

    async def sandbox_packages_mutate(
        self,
        backend_id: str,
        workspace_root: str,
        manager: str,
        action: str,
        packages: list[str] | None = None,
        *,
        dev: bool = False,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "sandbox.packages.mutate",
            {
                "backend_id": backend_id,
                "workspace_root": workspace_root,
                "manager": manager,
                "action": action,
                "packages": list(packages or []),
                "dev": bool(dev),
                "config": dict(config or {}),
            },
        )

    # -- Provider Plugin v1 proxies -----------------------------------------

    async def provider_auth_start(
        self,
        provider_id: str,
        *,
        mode: str = "oauth_pkce",
        callback_url: str | None = None,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "plugin.provider.auth_start",
            {
                "provider_id": provider_id,
                "mode": mode,
                "callback_url": callback_url,
                "settings": settings,
            },
        )

    async def provider_auth_complete(
        self,
        provider_id: str,
        *,
        mode: str = "oauth_pkce",
        code: str | None = None,
        state: str | None = None,
        redirect_url: str | None = None,
        callback_url: str | None = None,
        flow_state: dict[str, Any] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "plugin.provider.auth_complete",
            {
                "provider_id": provider_id,
                "mode": mode,
                "code": code,
                "state": state,
                "redirect_url": redirect_url,
                "callback_url": callback_url,
                "flow_state": dict(flow_state or {}),
                "settings": settings,
            },
        )

    async def provider_auth_poll(
        self,
        provider_id: str,
        *,
        flow_state: dict[str, Any] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "plugin.provider.auth_poll",
            {
                "provider_id": provider_id,
                "flow_state": dict(flow_state or {}),
                "settings": settings,
            },
        )

    async def provider_auth_refresh(
        self,
        provider_id: str,
        tokens: dict[str, Any],
        *,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "plugin.provider.auth_refresh",
            {
                "provider_id": provider_id,
                "tokens": dict(tokens),
                "settings": settings,
            },
        )

    async def provider_auth_revoke(
        self,
        provider_id: str,
        tokens: dict[str, Any] | None = None,
        *,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "plugin.provider.auth_revoke",
            {
                "provider_id": provider_id,
                "tokens": dict(tokens) if tokens else None,
                "settings": settings,
            },
        )

    async def provider_auth_status(
        self,
        provider_id: str,
        *,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "plugin.provider.auth_status",
            {"provider_id": provider_id, "settings": settings},
        )

    async def provider_resolve_request(
        self,
        provider_id: str,
        *,
        model: str,
        tokens: dict[str, Any] | None = None,
        settings: dict[str, Any] | None = None,
        thread_id: str = "",
        cache_key: str | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "plugin.provider.resolve_request",
            {
                "provider_id": provider_id,
                "model": model,
                "tokens": dict(tokens) if tokens else None,
                "settings": settings,
                "thread_id": thread_id,
                "cache_key": cache_key,
            },
        )

    async def provider_list_models(
        self,
        *,
        provider_id: str = "",
        protocol_id: str = "",
        tokens: dict[str, Any] | None = None,
        api_base: str = "",
        api_key: str = "",
        settings: dict[str, Any] | None = None,
        timeout: float | None = 20.0,
    ) -> list[dict[str, Any]]:
        res = await self.call(
            "plugin.provider.list_models",
            {
                "provider_id": provider_id,
                "protocol_id": protocol_id,
                "tokens": dict(tokens) if tokens else None,
                "api_base": api_base,
                "api_key": api_key,
                "settings": settings,
            },
            timeout=timeout,
        )
        return list(res.get("models", [])) if isinstance(res, dict) else []

    async def provider_get_quota(
        self,
        provider_id: str,
        *,
        tokens: dict[str, Any] | None = None,
        settings: dict[str, Any] | None = None,
        response_headers: dict[str, str] | None = None,
        timeout: float | None = 15.0,
    ) -> dict[str, Any]:
        return await self.call(
            "plugin.provider.get_quota",
            {
                "provider_id": provider_id,
                "tokens": dict(tokens) if tokens else None,
                "settings": settings,
                "response_headers": dict(response_headers or {}),
            },
            timeout=timeout,
        )

    async def provider_stream_complete(
        self,
        request_payload: dict[str, Any],
        *,
        on_chunk: Any = None,
        timeout: float | None = 180.0,
    ) -> dict[str, Any]:
        request_id = str(request_payload.get("request_id") or "")
        listeners = getattr(self, "_provider_stream_listeners", None)
        if request_id and on_chunk is not None and isinstance(listeners, dict):
            listeners[request_id] = on_chunk
        try:
            return await self.call(
                "plugin.provider.stream_complete",
                request_payload,
                timeout=timeout,
            )
        finally:
            if request_id and isinstance(listeners, dict):
                listeners.pop(request_id, None)
