"""``tobi-plugin-host`` worker runtime (``python -m tobi_plugin_sdk.runner``).

Runs inside the isolated plugin subprocess, speaks Plugin Wire Protocol v1
(newline-delimited JSON-RPC 2.0 over ``stdio``), loads Stable Tier plugins,
dispatches tools/commands/RPCs/sandboxes/Declarative UI asynchronously, and
supports reverse notifications (``stream.chunk``, ``ui.updated``, ``log.emit``)
and reverse requests (``host.thread.read``).
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import os
import sys
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .app import (
    PluginApp,
    coerce_command_result,
    coerce_mention_content,
    coerce_mention_items,
    coerce_sink_result,
    coerce_tool_result,
    coerce_ui_action_response,
    coerce_ui_tree,
    invoke_adapted,
)
from .host_client import HostClient
from .manifest import load_manifest_file
from .models import (
    PLUGIN_API_VERSION,
    SDK_VERSION,
    CommandContext,
    EventContext,
    MentionContext,
    RpcContext,
    RunDeliveryPayload,
    SinkContext,
    ToolContext,
    UiActionEvent,
    ViewContext,
)
from .protocol import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    PLUGIN_API_INCOMPATIBLE,
    PLUGIN_NOT_FOUND,
    SANDBOX_BACKEND_NOT_FOUND,
    CommandInvokeParams,
    ConfigurePluginParams,
    InitializeParams,
    InitializeResult,
    LoadPluginParams,
    MentionResolveParams,
    MentionSearchParams,
    ProtocolError,
    RpcInvokeParams,
    SinkDeliverParams,
    ToolInvokeParams,
    UiActionParams,
    UiRenderParams,
    UnloadPluginParams,
    dumps_envelope,
    make_error,
    make_notification,
    make_request,
    make_success,
    parse_envelope,
)
from .provider import ProviderPlugin
from .runner_provider import ProviderWorkerMixin
from .runner_sandbox import SandboxWorkerMixin, _ActiveSession
from .sandbox import SandboxBackend


@dataclass
class _LoadedPlugin:
    plugin_id: str
    plugin_dir: str
    app: PluginApp | None
    host: HostClient
    settings: dict[str, Any] = field(default_factory=dict)
    secrets: dict[str, str] = field(default_factory=dict)
    permissions: dict[str, Any] = field(default_factory=dict)
    rpc_prefix: str = ""
    sandbox_backends: dict[str, SandboxBackend] = field(default_factory=dict)
    provider_plugins: dict[str, ProviderPlugin] = field(default_factory=dict)
    protocol_plugins: dict[str, ProviderPlugin] = field(default_factory=dict)
    sys_paths_added: list[str] = field(default_factory=list)


def _import_entry(entry: str, plugin_dir: Path | None = None) -> Any:
    if ":" in entry:
        mod_name, attr_path = entry.split(":", 1)
    elif "." in entry:
        mod_name, attr_path = entry.rsplit(".", 1)
    else:
        raise ProtocolError(
            INVALID_PARAMS, f"Invalid entry point {entry!r}; expected 'module:attr'"
        )
    importlib.invalidate_caches()
    if plugin_dir is not None:
        existing = sys.modules.get(mod_name)
        existing_file = getattr(existing, "__file__", None) if existing is not None else None
        if existing_file:
            try:
                Path(existing_file).resolve().relative_to(plugin_dir.resolve())
            except ValueError:
                sys.modules.pop(mod_name, None)
    mod = importlib.import_module(mod_name)
    obj: Any = mod
    for part in attr_path.split("."):
        obj = getattr(obj, part)
    return obj


def _instantiate_backend(
    target: Any,
    *,
    backend_id: str,
    settings: dict[str, Any],
    secrets: dict[str, str],
    permissions: dict[str, Any],
    host: HostClient,
) -> SandboxBackend:
    if isinstance(target, SandboxBackend):
        inst = target
    elif isinstance(target, type) and issubclass(target, SandboxBackend):
        sig = inspect.signature(target.__init__)
        kwargs: dict[str, Any] = {}
        for k, v in (
            ("settings", settings),
            ("secrets", secrets),
            ("permissions", permissions),
            ("host", host),
        ):
            if k in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            ):
                kwargs[k] = v
        inst = target(**kwargs)
    elif callable(target):
        inst = target()
    else:
        raise ProtocolError(
            INVALID_PARAMS,
            f"Sandbox entry {target!r} is neither a SandboxBackend nor a factory",
        )
    if backend_id and not getattr(inst, "backend_id", ""):
        inst.backend_id = backend_id
    inst.settings = dict(settings)
    inst.secrets = dict(secrets)
    inst.permissions = dict(permissions)
    inst.host = host
    return inst


def _instantiate_provider_plugin(
    target: Any,
    *,
    provider_id: str = "",
    protocol_id: str = "",
    settings: dict[str, Any],
    secrets: dict[str, str],
    permissions: dict[str, Any],
    host: HostClient,
) -> ProviderPlugin:
    if isinstance(target, ProviderPlugin):
        inst = target
    elif isinstance(target, type) and issubclass(target, ProviderPlugin):
        sig = inspect.signature(target.__init__)
        kwargs: dict[str, Any] = {}
        for k, v in (
            ("settings", settings),
            ("secrets", secrets),
            ("permissions", permissions),
            ("host", host),
        ):
            if k in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            ):
                kwargs[k] = v
        inst = target(**kwargs)
    elif callable(target):
        inst = target()
    else:
        raise ProtocolError(
            INVALID_PARAMS,
            f"Provider entry {target!r} is neither a ProviderPlugin nor a factory",
        )
    if provider_id and not getattr(inst, "provider_id", ""):
        inst.provider_id = provider_id
    if protocol_id and not getattr(inst, "protocol_id", ""):
        inst.protocol_id = protocol_id
    inst.settings = dict(settings)
    inst.secrets = dict(secrets)
    inst.permissions = dict(permissions)
    inst.host = host
    return inst


class PluginHostWorker(SandboxWorkerMixin, ProviderWorkerMixin):
    """Single-process ``tobi-plugin-host`` stdio JSON-RPC 2.0 worker hosting Stable Tier plugins."""

    def __init__(self, *, write_fn: Any = None) -> None:
        self._write_fn = write_fn
        self._write_lock = asyncio.Lock()
        self._pending_reverse: dict[Any, asyncio.Future[Any]] = {}
        self._plugins: dict[str, _LoadedPlugin] = {}
        self._backends: dict[str, tuple[str, SandboxBackend]] = {}
        self._providers: dict[str, tuple[str, ProviderPlugin]] = {}
        self._custom_protocols: dict[str, tuple[str, ProviderPlugin]] = {}
        self._sessions: dict[str, _ActiveSession] = {}
        self._rpc_routes: dict[str, tuple[str, str]] = {}
        self._initialized = False
        self._shutdown_event = asyncio.Event()
        self._tasks: set[asyncio.Task[Any]] = set()

    async def _send_envelope(self, env: dict[str, Any]) -> None:
        line = dumps_envelope(env)
        async with self._write_lock:
            if self._write_fn is not None:
                res = self._write_fn(line)
                if inspect.isawaitable(res):
                    await res
            else:
                sys.stdout.write(line + "\n")
                sys.stdout.flush()

    async def send_notification(self, method: str, params: dict[str, Any]) -> None:
        """Send an asynchronous JSON-RPC 2.0 notification from worker to ``tobi-app-server``."""
        await self._send_envelope(make_notification(method, params))

    async def send_request(self, method: str, params: dict[str, Any]) -> Any:
        """Send a reverse JSON-RPC 2.0 request to ``tobi-app-server`` and await its response."""
        req = make_request(method, params)
        # Prefix reverse request IDs to avoid colliding with server-originated IDs.
        req_id = f"host-{req['id']}"
        req["id"] = req_id
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()
        self._pending_reverse[req_id] = fut
        try:
            await self._send_envelope(req)
            return await asyncio.wait_for(fut, timeout=30.0)
        finally:
            self._pending_reverse.pop(req_id, None)

    def _make_host_client(self, plugin_id: str, permissions: dict[str, Any]) -> HostClient:
        return HostClient(
            plugin_id,
            send_notification=self.send_notification,
            send_request=self.send_request,
            permissions=permissions,
        )

    def _resolve_plugin(self, plugin_id: str) -> _LoadedPlugin:
        loaded = self._plugins.get(plugin_id)
        if loaded is None:
            raise ProtocolError(PLUGIN_NOT_FOUND, f"Plugin not loaded: {plugin_id!r}")
        return loaded

    def _resolve_session(self, session_id: str) -> _ActiveSession:
        active = self._sessions.get(session_id)
        if active is None:
            raise ProtocolError(
                SANDBOX_BACKEND_NOT_FOUND, f"Unknown sandbox session: {session_id!r}"
            )
        return active

    # -- Request dispatch ----------------------------------------------------

    async def handle_message(self, env: dict[str, Any]) -> dict[str, Any] | None:
        # Handle reverse-RPC responses from server -> host.
        if "method" not in env and "id" in env:
            fut = self._pending_reverse.get(env["id"])
            if fut is not None and not fut.done():
                if "error" in env and env["error"] is not None:
                    err = env["error"]
                    fut.set_exception(
                        ProtocolError(
                            int(err.get("code", INTERNAL_ERROR)),
                            str(err.get("message", "Host error")),
                            err.get("data"),
                        )
                    )
                else:
                    fut.set_result(env.get("result"))
            return None

        method = env.get("method")
        if not isinstance(method, str) or not method:
            return make_error(env.get("id"), INVALID_REQUEST, "Missing JSON-RPC method")
        req_id = env.get("id")
        params = env.get("params") or {}
        if not isinstance(params, dict):
            return make_error(req_id, INVALID_PARAMS, "Params must be a JSON object")

        try:
            result = await self.dispatch(method, params)
            if req_id is None:
                return None
            return make_success(req_id, result)
        except ProtocolError as exc:
            if req_id is None:
                return None
            return make_error(req_id, exc.code, exc.message, exc.data)
        except NotImplementedError as exc:
            if req_id is None:
                return None
            return make_error(req_id, METHOD_NOT_FOUND, str(exc) or f"Not implemented: {method}")
        except PermissionError as exc:
            if req_id is None:
                return None
            from .protocol import PLUGIN_PERMISSION_DENIED

            return make_error(req_id, PLUGIN_PERMISSION_DENIED, str(exc))
        except KeyError as exc:
            if req_id is None:
                return None
            return make_error(req_id, METHOD_NOT_FOUND, f"Not found: {exc}")
        except Exception as exc:  # noqa: BLE001
            if req_id is None:
                return None
            return make_error(
                req_id,
                INTERNAL_ERROR,
                f"{type(exc).__name__}: {exc}",
                {"traceback": traceback.format_exc(limit=8)},
            )

    async def dispatch(self, method: str, params: dict[str, Any]) -> Any:
        handlers: dict[str, Any] = {
            "host.initialize": self._host_initialize,
            "host.ping": self._host_ping,
            "host.load_plugin": self._host_load_plugin,
            "host.unload_plugin": self._host_unload_plugin,
            "host.configure": self._host_configure,
            "host.shutdown": self._host_shutdown,
            "tool.invoke": self._tool_invoke,
            "command.invoke": self._command_invoke,
            "rpc.invoke": self._rpc_invoke,
            "sandbox.session.create": self._sandbox_session_create,
            "sandbox.session.status": self._sandbox_session_status,
            "sandbox.session.suspend": self._sandbox_session_suspend,
            "sandbox.session.resume": self._sandbox_session_resume,
            "sandbox.session.destroy": self._sandbox_session_destroy,
            "sandbox.exec.start": self._sandbox_exec_start,
            "sandbox.exec.cancel": self._sandbox_exec_cancel,
            "sandbox.fs.list": self._sandbox_fs_list,
            "sandbox.fs.stat": self._sandbox_fs_stat,
            "sandbox.fs.read": self._sandbox_fs_read,
            "sandbox.fs.write": self._sandbox_fs_write,
            "sandbox.fs.delete": self._sandbox_fs_delete,
            "sandbox.fs.apply_patch": self._sandbox_fs_apply_patch,
            "sandbox.fs.grep": self._sandbox_fs_grep,
            "sandbox.fs.glob": self._sandbox_fs_glob,
            "sandbox.git.status": self._sandbox_git_status,
            "sandbox.git.diff": self._sandbox_git_diff,
            "sandbox.checkpoint.create": self._sandbox_checkpoint_create,
            "sandbox.checkpoint.restore": self._sandbox_checkpoint_restore,
            "sandbox.port.forward": self._sandbox_port_forward,
            "sandbox.port.unforward": self._sandbox_port_unforward,
            "sandbox.port.list": self._sandbox_port_list,
            "sandbox.sync.start": self._sandbox_sync_start,
            "sandbox.sync.stop": self._sandbox_sync_stop,
            "sandbox.sync.now": self._sandbox_sync_now,
            "sandbox.sync.status": self._sandbox_sync_status,
            "sandbox.pty.open": self._sandbox_pty_open,
            "sandbox.pty.write": self._sandbox_pty_write,
            "sandbox.pty.resize": self._sandbox_pty_resize,
            "sandbox.pty.close": self._sandbox_pty_close,
            "sandbox.backend.targets": self._sandbox_backend_targets,
            "sandbox.env.build": self._sandbox_env_build,
            "sandbox.env.gc": self._sandbox_env_gc,
            "sandbox.snapshot.list": self._sandbox_snapshot_list,
            "sandbox.snapshot.save": self._sandbox_snapshot_save,
            "sandbox.snapshot.delete": self._sandbox_snapshot_delete,
            "sandbox.fork": self._sandbox_fork,
            "sandbox.artifact.export": self._sandbox_artifact_export,
            "sandbox.artifact.import": self._sandbox_artifact_import,
            "sandbox.packages.list": self._sandbox_packages_list,
            "sandbox.packages.mutate": self._sandbox_packages_mutate,
            "ui.render": self._ui_render,
            "ui.action": self._ui_action,
            "sink.deliver": self._sink_deliver,
            "mention.search": self._mention_search,
            "mention.resolve": self._mention_resolve,
            "event.dispatch": self._event_dispatch,
            "plugin.provider.auth_start": self._provider_auth_start,
            "plugin.provider.auth_complete": self._provider_auth_complete,
            "plugin.provider.auth_poll": self._provider_auth_poll,
            "plugin.provider.auth_refresh": self._provider_auth_refresh,
            "plugin.provider.auth_revoke": self._provider_auth_revoke,
            "plugin.provider.auth_status": self._provider_auth_status,
            "plugin.provider.resolve_request": self._provider_resolve_request,
            "plugin.provider.list_models": self._provider_list_models,
            "plugin.provider.get_quota": self._provider_get_quota,
            "plugin.provider.stream_complete": self._provider_stream_complete,
        }
        fn = handlers.get(method)
        if fn is None:
            raise ProtocolError(METHOD_NOT_FOUND, f"Unknown host method: {method!r}")
        return await fn(params)

    # -- Host lifecycle ------------------------------------------------------

    async def _host_initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        req = InitializeParams.model_validate(params)
        if req.plugin_api != PLUGIN_API_VERSION:
            raise ProtocolError(
                PLUGIN_API_INCOMPATIBLE,
                f"Unsupported plugin_api={req.plugin_api!r}; host supports {PLUGIN_API_VERSION!r}",
            )
        self._initialized = True
        return InitializeResult(
            plugin_api=PLUGIN_API_VERSION,
            sdk_version=SDK_VERSION,
            pid=os.getpid(),
            capabilities=[
                "backend",
                "sandbox",
                "declarative_ui",
                "reverse_stream",
                "reverse_thread_read",
                "provider.v1",
            ],
        ).model_dump()

    async def _host_ping(self, params: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": True,
            "pid": os.getpid(),
            "plugin_api": PLUGIN_API_VERSION,
            "loaded_plugins": sorted(self._plugins.keys()),
            "active_sessions": len(self._sessions),
        }

    async def _host_load_plugin(self, params: dict[str, Any]) -> dict[str, Any]:
        req = LoadPluginParams.model_validate(params)
        if req.plugin_id in self._plugins:
            await self._unload_plugin_internal(req.plugin_id)

        plugin_dir = Path(req.plugin_dir)
        added_paths: list[str] = []
        for candidate in (plugin_dir / "src", plugin_dir):
            if candidate.exists() and str(candidate) not in sys.path:
                sys.path.insert(0, str(candidate))
                added_paths.append(str(candidate))

        manifest_data = dict(req.manifest)
        if not manifest_data and (plugin_dir / "tobi-plugin.toml").is_file():
            manifest_obj = load_manifest_file(plugin_dir / "tobi-plugin.toml")
            manifest_data = manifest_obj.model_dump()

        backend_entry = req.entry
        sandbox_entry = req.sandbox_entry
        sandbox_backend_id = ""
        rpc_prefix = ""
        caps = manifest_data.get("capabilities") or {}
        if isinstance(caps, dict):
            be = caps.get("backend") or {}
            if not backend_entry and isinstance(be, dict):
                backend_entry = str(be.get("entry") or "")
            if isinstance(be, dict) and be.get("rpc_namespace"):
                rpc_prefix = str(be["rpc_namespace"])
            sb = caps.get("sandbox") or {}
            if not sandbox_entry and isinstance(sb, dict):
                sandbox_entry = str(sb.get("entry") or "")
            if isinstance(sb, dict) and sb.get("backend_id"):
                sandbox_backend_id = str(sb["backend_id"])

        if not rpc_prefix and "/" in req.plugin_id:
            pub, name = req.plugin_id.split("/", 1)
            rpc_prefix = f"ext.{pub}.{name}"

        host_client = self._make_host_client(req.plugin_id, req.permissions)

        app_obj: PluginApp | None = None
        sandbox_backends: dict[str, SandboxBackend] = {}

        if backend_entry:
            loaded_obj = _import_entry(backend_entry, plugin_dir)
            if isinstance(loaded_obj, PluginApp):
                app_obj = loaded_obj
                if not app_obj.plugin_id:
                    app_obj.plugin_id = req.plugin_id
                for hook in app_obj._startup_hooks:
                    res = (
                        hook(host_client)
                        if len(inspect.signature(hook).parameters) >= 1
                        else hook()
                    )
                    if inspect.isawaitable(res):
                        await res
                for bid, reg_sb in app_obj.sandbox_backends.items():
                    inst = _instantiate_backend(
                        reg_sb.target,
                        backend_id=bid,
                        settings=req.settings,
                        secrets=req.secrets,
                        permissions=req.permissions,
                        host=host_client,
                    )
                    sandbox_backends[bid] = inst
            elif isinstance(loaded_obj, SandboxBackend) or (
                isinstance(loaded_obj, type) and issubclass(loaded_obj, SandboxBackend)
            ):
                bid = sandbox_backend_id or getattr(loaded_obj, "backend_id", "") or req.plugin_id
                inst = _instantiate_backend(
                    loaded_obj,
                    backend_id=bid,
                    settings=req.settings,
                    secrets=req.secrets,
                    permissions=req.permissions,
                    host=host_client,
                )
                sandbox_backends[inst.backend_id or bid] = inst
            else:
                raise ProtocolError(
                    INVALID_PARAMS,
                    f"Backend entry {backend_entry!r} must resolve to PluginApp or SandboxBackend",
                )

        if sandbox_entry and sandbox_entry != backend_entry:
            sb_obj = _import_entry(sandbox_entry, plugin_dir)
            if isinstance(sb_obj, PluginApp):
                for bid, reg_sb in sb_obj.sandbox_backends.items():
                    inst = _instantiate_backend(
                        reg_sb.target,
                        backend_id=bid,
                        settings=req.settings,
                        secrets=req.secrets,
                        permissions=req.permissions,
                        host=host_client,
                    )
                    sandbox_backends[bid] = inst
                if app_obj is None:
                    app_obj = sb_obj
            else:
                bid = sandbox_backend_id or getattr(sb_obj, "backend_id", "") or req.plugin_id
                inst = _instantiate_backend(
                    sb_obj,
                    backend_id=bid,
                    settings=req.settings,
                    secrets=req.secrets,
                    permissions=req.permissions,
                    host=host_client,
                )
                sandbox_backends[inst.backend_id or bid] = inst

        provider_plugins: dict[str, ProviderPlugin] = {}
        protocol_plugins: dict[str, ProviderPlugin] = {}
        provider_descs: list[dict[str, Any]] = []
        protocol_descs: list[dict[str, Any]] = []
        loaded_entries: dict[str, ProviderPlugin] = {}
        raw_providers = caps.get("providers") or [] if isinstance(caps, dict) else []
        for pspec in raw_providers:
            if not isinstance(pspec, dict):
                continue
            p_entry = str(pspec.get("entry") or "").strip()
            p_id = str(pspec.get("provider_id") or "").strip().lower()
            proto_id = str(pspec.get("protocol_id") or "").strip().lower()
            p_mode = str(pspec.get("mode") or "native_adapter").strip() or "native_adapter"
            if not p_entry:
                continue
            inst = loaded_entries.get(p_entry)
            if inst is None:
                p_obj = _import_entry(p_entry, plugin_dir)
                inst = _instantiate_provider_plugin(
                    p_obj,
                    provider_id=p_id,
                    protocol_id=proto_id,
                    settings=req.settings,
                    secrets=req.secrets,
                    permissions=req.permissions,
                    host=host_client,
                )
                loaded_entries[p_entry] = inst
            if p_id:
                provider_plugins[p_id] = inst
                provider_descs.append(dict(pspec))
            if proto_id and (
                p_mode == "custom_transport" or bool(pspec.get("register_wire_format"))
            ):
                protocol_plugins[proto_id] = inst
                if bool(pspec.get("register_wire_format")):
                    protocol_descs.append(dict(pspec))

        loaded = _LoadedPlugin(
            plugin_id=req.plugin_id,
            plugin_dir=req.plugin_dir,
            app=app_obj,
            host=host_client,
            settings=dict(req.settings),
            secrets=dict(req.secrets),
            permissions=dict(req.permissions),
            rpc_prefix=rpc_prefix,
            sandbox_backends=sandbox_backends,
            provider_plugins=provider_plugins,
            protocol_plugins=protocol_plugins,
            sys_paths_added=added_paths,
        )
        self._plugins[req.plugin_id] = loaded

        for bid, backend in sandbox_backends.items():
            self._backends[bid] = (req.plugin_id, backend)
        for pid_key, p_inst in provider_plugins.items():
            self._providers[pid_key] = (req.plugin_id, p_inst)
        for proto_key, p_inst in protocol_plugins.items():
            self._custom_protocols[proto_key] = (req.plugin_id, p_inst)

        if app_obj is not None:
            for r_method in app_obj.rpcs:
                full = f"{rpc_prefix}.{r_method}" if rpc_prefix else r_method
                self._rpc_routes[full] = (req.plugin_id, r_method)

        described = (
            app_obj.describe(rpc_prefix=rpc_prefix)
            if app_obj
            else {
                "tools": [],
                "commands": [],
                "rpcs": [],
                "views": [],
                "sandbox_backends": [],
                "triggers": [],
                "sinks": [],
                "mentions": [],
                "event_subscriptions": [],
            }
        )
        # Merge manifest-declared triggers/sinks/mentions if not already registered via decorators.
        if isinstance(caps, dict):
            seen_triggers = {t.get("event_type") for t in described.get("triggers", [])}
            for trig in caps.get("triggers") or []:
                if (
                    isinstance(trig, dict)
                    and trig.get("event_type")
                    and trig["event_type"] not in seen_triggers
                ):
                    described.setdefault("triggers", []).append(dict(trig))
                    seen_triggers.add(trig["event_type"])
            seen_sinks = {s.get("sink_id") for s in described.get("sinks", [])}
            for sink in caps.get("sinks") or []:
                if (
                    isinstance(sink, dict)
                    and sink.get("sink_id")
                    and sink["sink_id"] not in seen_sinks
                ):
                    described.setdefault("sinks", []).append(dict(sink))
                    seen_sinks.add(sink["sink_id"])
            seen_mentions = {m.get("prefix") for m in described.get("mentions", [])}
            for mention in caps.get("mentions") or []:
                if isinstance(mention, dict):
                    mprefix = str(mention.get("prefix") or "").strip().lstrip("@").lower()
                    if mprefix and mprefix not in seen_mentions:
                        described.setdefault("mentions", []).append({**mention, "prefix": mprefix})
                        seen_mentions.add(mprefix)
        described["sandbox_backends"] = [
            b.capabilities().model_dump() for b in sandbox_backends.values()
        ]
        described["providers"] = provider_descs
        described["protocols"] = protocol_descs
        return {
            "plugin_id": req.plugin_id,
            "loaded": True,
            **described,
        }

    async def _unload_plugin_internal(self, plugin_id: str) -> None:
        loaded = self._plugins.pop(plugin_id, None)
        if loaded is None:
            return
        # Destroy active sessions owned by this plugin.
        for sid in [s_id for s_id, act in self._sessions.items() if act.plugin_id == plugin_id]:
            act = self._sessions.pop(sid, None)
            if act is not None:
                try:
                    await self._destroy_active_session(act.session)
                except Exception:  # noqa: BLE001
                    pass
        for bid in list(loaded.sandbox_backends.keys()):
            self._backends.pop(bid, None)
        for pid_key in list(loaded.provider_plugins.keys()):
            self._providers.pop(pid_key, None)
        for proto_key in list(loaded.protocol_plugins.keys()):
            self._custom_protocols.pop(proto_key, None)
        for full in [k for k, (pid, _) in self._rpc_routes.items() if pid == plugin_id]:
            self._rpc_routes.pop(full, None)
        if loaded.app is not None:
            for hook in loaded.app._shutdown_hooks:
                try:
                    res = (
                        hook(loaded.host)
                        if len(inspect.signature(hook).parameters) >= 1
                        else hook()
                    )
                    if inspect.isawaitable(res):
                        await res
                except Exception:  # noqa: BLE001
                    pass

    async def _host_unload_plugin(self, params: dict[str, Any]) -> dict[str, Any]:
        req = UnloadPluginParams.model_validate(params)
        await self._unload_plugin_internal(req.plugin_id)
        return {"plugin_id": req.plugin_id, "unloaded": True}

    async def _host_configure(self, params: dict[str, Any]) -> dict[str, Any]:
        req = ConfigurePluginParams.model_validate(params)
        loaded = self._resolve_plugin(req.plugin_id)
        loaded.settings = dict(req.settings)
        for backend in loaded.sandbox_backends.values():
            backend.settings = dict(req.settings)
        for p_inst in loaded.provider_plugins.values():
            p_inst.settings = dict(req.settings)
        for p_inst in loaded.protocol_plugins.values():
            p_inst.settings = dict(req.settings)
        return {"plugin_id": req.plugin_id, "configured": True}

    async def _host_shutdown(self, params: dict[str, Any]) -> dict[str, Any]:
        for pid in list(self._plugins.keys()):
            await self._unload_plugin_internal(pid)
        self._shutdown_event.set()
        return {"shutdown": True}

    # -- Backend dispatch ----------------------------------------------------

    async def _tool_invoke(self, params: dict[str, Any]) -> dict[str, Any]:
        req = ToolInvokeParams.model_validate(params)
        loaded = self._resolve_plugin(req.plugin_id)
        if loaded.app is None or req.tool_name not in loaded.app.tools:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                f"Tool {req.tool_name!r} not found in plugin {req.plugin_id!r}",
            )
        reg = loaded.app.tools[req.tool_name]
        ctx = ToolContext(
            plugin_id=req.plugin_id,
            tool_name=req.tool_name,
            thread_id=req.thread_id,
            turn_id=req.turn_id,
            call_id=req.call_id,
            workspace_root=req.workspace_root,
            settings=dict(loaded.settings),
            secrets=dict(loaded.secrets),
            permissions=dict(loaded.permissions),
            host=loaded.host,
        )
        raw = await invoke_adapted(reg.handler, ctx, req.args)
        return coerce_tool_result(raw).model_dump()

    async def _command_invoke(self, params: dict[str, Any]) -> dict[str, Any]:
        req = CommandInvokeParams.model_validate(params)
        loaded = self._resolve_plugin(req.plugin_id)
        if loaded.app is None:
            raise ProtocolError(METHOD_NOT_FOUND, f"Plugin {req.plugin_id!r} has no backend app")
        cmd_key = req.command.lstrip("/")
        cmd_name = loaded.app.command_aliases.get(cmd_key, cmd_key)
        if cmd_name not in loaded.app.commands:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                f"Command {req.command!r} not found in plugin {req.plugin_id!r}",
            )
        reg = loaded.app.commands[cmd_name]
        ctx = CommandContext(
            plugin_id=req.plugin_id,
            command=cmd_name,
            args=req.args,
            parsed_args=dict(req.parsed_args),
            thread_id=req.thread_id,
            workspace_root=req.workspace_root,
            settings=dict(loaded.settings),
            secrets=dict(loaded.secrets),
            permissions=dict(loaded.permissions),
            host=loaded.host,
        )
        arg_payload: Any = req.parsed_args if req.parsed_args and not req.args else req.args
        raw = await invoke_adapted(reg.handler, ctx, arg_payload)
        return coerce_command_result(raw).model_dump()

    async def _rpc_invoke(self, params: dict[str, Any]) -> Any:
        req = RpcInvokeParams.model_validate(params)
        plugin_id = req.plugin_id
        local_method = req.method
        if (
            not plugin_id
            or local_method
            not in (
                self._plugins.get(plugin_id)
                and self._plugins[plugin_id].app
                and self._plugins[plugin_id].app.rpcs
                or {}
            )
        ) and local_method in self._rpc_routes:
            plugin_id, local_method = self._rpc_routes[local_method]
        loaded = self._resolve_plugin(plugin_id)
        if loaded.app is None:
            raise ProtocolError(METHOD_NOT_FOUND, f"Plugin {plugin_id!r} has no backend app")
        if (
            local_method not in loaded.app.rpcs
            and loaded.rpc_prefix
            and local_method.startswith(loaded.rpc_prefix + ".")
        ):
            local_method = local_method[len(loaded.rpc_prefix) + 1 :]
        if local_method not in loaded.app.rpcs:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                f"RPC method {req.method!r} not found in plugin {plugin_id!r}",
            )
        reg = loaded.app.rpcs[local_method]
        ctx = RpcContext(
            plugin_id=plugin_id,
            method=local_method,
            thread_id=req.thread_id,
            settings=dict(loaded.settings),
            secrets=dict(loaded.secrets),
            permissions=dict(loaded.permissions),
            host=loaded.host,
        )
        res = await invoke_adapted(reg.handler, ctx, req.params)
        if hasattr(res, "model_dump"):
            return res.model_dump()
        return res

    # -- Declarative UI dispatch ---------------------------------------------

    async def _ui_render(self, params: dict[str, Any]) -> dict[str, Any]:
        req = UiRenderParams.model_validate(params)
        loaded = self._resolve_plugin(req.plugin_id)
        if loaded.app is None or req.view_id not in loaded.app.views:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                f"View {req.view_id!r} not found in plugin {req.plugin_id!r}",
            )
        reg = loaded.app.views[req.view_id]
        ctx = ViewContext(
            plugin_id=req.plugin_id,
            view_id=req.view_id,
            slot=reg.definition.slot,
            thread_id=req.thread_id,
            workspace_root=req.workspace_root,
            settings=dict(loaded.settings),
            secrets=dict(loaded.secrets),
            permissions=dict(loaded.permissions),
            host=loaded.host,
        )
        raw = await invoke_adapted(reg.render_handler, ctx, dict(req.params))
        tree = coerce_ui_tree(raw, view_id=req.view_id)
        return tree.model_dump()

    async def _ui_action(self, params: dict[str, Any]) -> dict[str, Any]:
        req = UiActionParams.model_validate(params)
        loaded = self._resolve_plugin(req.plugin_id)
        if loaded.app is None or req.view_id not in loaded.app.views:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                f"View {req.view_id!r} not found in plugin {req.plugin_id!r}",
            )
        reg = loaded.app.views[req.view_id]
        ctx = ViewContext(
            plugin_id=req.plugin_id,
            view_id=req.view_id,
            slot=reg.definition.slot,
            thread_id=req.thread_id,
            workspace_root=req.workspace_root,
            settings=dict(loaded.settings),
            secrets=dict(loaded.secrets),
            permissions=dict(loaded.permissions),
            host=loaded.host,
        )
        ev = UiActionEvent(
            plugin_id=req.plugin_id,
            view_id=req.view_id,
            action_id=req.action_id,
            values=dict(req.values),
            thread_id=req.thread_id,
        )
        if reg.action_handler is None:
            raw = await invoke_adapted(reg.render_handler, ctx, dict(req.params))
            tree = coerce_ui_tree(raw, view_id=req.view_id)
            return {"tree": tree.model_dump(), "effects": []}
        raw = await invoke_adapted(reg.action_handler, ctx, ev)
        resp = coerce_ui_action_response(raw, view_id=req.view_id)
        return resp.model_dump()

    # -- Automation sink dispatch -------------------------------------------

    async def _sink_deliver(self, params: dict[str, Any]) -> dict[str, Any]:
        req = SinkDeliverParams.model_validate(params)
        loaded = self._resolve_plugin(req.plugin_id)
        if loaded.app is None or req.sink_id not in loaded.app.sinks:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                f"Sink {req.sink_id!r} not found in plugin {req.plugin_id!r}",
            )
        reg = loaded.app.sinks[req.sink_id]
        payload_data = dict(req.payload)
        if req.config and not payload_data.get("config"):
            payload_data["config"] = dict(req.config)
        delivery = RunDeliveryPayload.model_validate(payload_data)
        merged_cfg = dict(delivery.config)
        if req.config:
            merged_cfg.update(req.config)
            delivery = delivery.model_copy(update={"config": merged_cfg})
        ctx = SinkContext(
            plugin_id=req.plugin_id,
            sink_id=req.sink_id,
            thread_id=req.thread_id,
            workspace_root=req.workspace_root,
            settings=dict(loaded.settings),
            secrets=dict(loaded.secrets),
            permissions=dict(loaded.permissions),
            host=loaded.host,
            config=merged_cfg,
        )
        arg_payload: Any = delivery
        sig = inspect.signature(reg.handler)
        sig_params = [
            p
            for p in sig.parameters.values()
            if p.kind
            in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        target_param = (
            sig_params[1] if len(sig_params) >= 2 else (sig_params[0] if sig_params else None)
        )
        if target_param is not None:
            ann_str = str(target_param.annotation)
            if target_param.annotation is dict or "dict[" in ann_str or "Mapping" in ann_str:
                arg_payload = delivery.model_dump()
        raw = await invoke_adapted(reg.handler, ctx, arg_payload)
        return coerce_sink_result(raw).model_dump()

    # -- Mention provider dispatch ------------------------------------------

    async def _mention_search(self, params: dict[str, Any]) -> dict[str, Any]:
        req = MentionSearchParams.model_validate(params)
        loaded = self._resolve_plugin(req.plugin_id)
        prefix = req.prefix.strip().lstrip("@").lower()
        if loaded.app is None or prefix not in loaded.app.mention_providers:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                f"Mention provider {req.prefix!r} not found in plugin {req.plugin_id!r}",
            )
        reg = loaded.app.mention_providers[prefix]
        ctx = MentionContext(
            plugin_id=req.plugin_id,
            prefix=prefix,
            thread_id=req.thread_id,
            workspace_root=req.workspace_root,
            settings=dict(loaded.settings),
            secrets=dict(loaded.secrets),
            permissions=dict(loaded.permissions),
            host=loaded.host,
        )
        raw = await invoke_adapted(reg.search_handler, ctx, req.query)
        items = coerce_mention_items(raw, prefix=prefix)
        if req.limit > 0:
            items = items[: req.limit]
        return {"items": [it.model_dump() for it in items]}

    async def _mention_resolve(self, params: dict[str, Any]) -> dict[str, Any]:
        req = MentionResolveParams.model_validate(params)
        loaded = self._resolve_plugin(req.plugin_id)
        prefix = req.prefix.strip().lstrip("@").lower()
        if loaded.app is None or prefix not in loaded.app.mention_providers:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                f"Mention provider {req.prefix!r} not found in plugin {req.plugin_id!r}",
            )
        reg = loaded.app.mention_providers[prefix]
        if reg.resolve_handler is None:
            raise ProtocolError(
                METHOD_NOT_FOUND,
                f"Mention provider {req.prefix!r} has no resolve handler",
            )
        ctx = MentionContext(
            plugin_id=req.plugin_id,
            prefix=prefix,
            thread_id=req.thread_id,
            workspace_root=req.workspace_root,
            settings=dict(loaded.settings),
            secrets=dict(loaded.secrets),
            permissions=dict(loaded.permissions),
            host=loaded.host,
        )
        raw = await invoke_adapted(reg.resolve_handler, ctx, req.item_id)
        content = coerce_mention_content(raw, item_id=req.item_id)
        return content.model_dump()

    async def _event_dispatch(self, params: dict[str, Any]) -> dict[str, Any]:
        event = str(params.get("event") or "").strip()
        if not event:
            return {"dispatched": 0}
        raw_payload = params.get("payload")
        payload = dict(raw_payload) if isinstance(raw_payload, dict) else {}
        target_plugins = params.get("plugin_ids")
        allowed_ids = (
            {str(pid) for pid in target_plugins if isinstance(pid, str)}
            if isinstance(target_plugins, list)
            else None
        )
        dispatched = 0
        for plugin_id, loaded in list(self._plugins.items()):
            if allowed_ids is not None and plugin_id not in allowed_ids:
                continue
            app = loaded.app
            if app is None:
                continue
            handlers = list(app.event_handlers.get(event, [])) + list(
                app.event_handlers.get("*", [])
            )
            if not handlers:
                continue
            ctx = EventContext(
                plugin_id=plugin_id,
                event=event,
                thread_id=str(payload.get("thread_id") or ""),
                turn_id=str(payload.get("turn_id") or ""),
                workspace_root=str(payload.get("workspace") or payload.get("workspace_root") or ""),
                settings=dict(loaded.settings),
                secrets=dict(loaded.secrets),
                permissions=dict(loaded.permissions),
                host=loaded.host,
            )
            for fn in handlers:
                try:
                    await invoke_adapted(fn, ctx, dict(payload))
                    dispatched += 1
                except Exception as exc:  # noqa: BLE001
                    await loaded.host.log(
                        f"on_event({event!r}) failed: {type(exc).__name__}: {exc}",
                        level="error",
                    )
        return {"dispatched": dispatched}

    # -- Stdio loop ----------------------------------------------------------

    async def _process_line(self, line: str) -> None:
        try:
            env = parse_envelope(line)
        except Exception as exc:  # noqa: BLE001
            await self._send_envelope(make_error(None, PARSE_ERROR, f"Invalid JSON-RPC: {exc}"))
            return
        resp = await self.handle_message(env)
        if resp is not None:
            await self._send_envelope(resp)

    async def serve_stdio(self) -> None:
        loop = asyncio.get_running_loop()
        while not self._shutdown_event.is_set():
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                break
            stripped = line.strip()
            if not stripped:
                continue
            task = asyncio.create_task(self._process_line(stripped))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)


def _configure_stdio_utf8() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass


def main() -> None:
    _configure_stdio_utf8()
    worker = PluginHostWorker()
    try:
        asyncio.run(worker.serve_stdio())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

__all__ = ["PluginHostWorker", "main"]
