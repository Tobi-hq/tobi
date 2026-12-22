"""Supervisor for the isolated ``tobi-plugin-host`` worker subprocess."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import os
import sys
import weakref
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

from .. import __version__
from .. import errors as _errors
from ..errors import INTERNAL_ERROR, RpcError
from ..sandbox.process_tree import kill_process_tree
from ..sandbox.subproc import spawn_async
from .host_process import (
    HostSandboxProxyMixin,
    PluginLoadSpec,
    _discover_repo_sdk_src,
    _WindowsJobObject,
)
from .secrets import scrub_host_env

PLUGIN_NOT_FOUND = getattr(_errors, "PLUGIN_NOT_FOUND", -32009)
PLUGIN_API_INCOMPATIBLE = getattr(_errors, "PLUGIN_API_INCOMPATIBLE", -32010)
PLUGIN_PERMISSION_DENIED = getattr(_errors, "PLUGIN_PERMISSION_DENIED", -32012)
PLUGIN_HOST_UNAVAILABLE = getattr(_errors, "PLUGIN_HOST_UNAVAILABLE", -32013)


class PluginHostSupervisor(HostSandboxProxyMixin):
    """Manages the ``tobi-plugin-host`` subprocess and Plugin Wire Protocol v1 RPCs."""

    def __init__(
        self,
        *,
        python_executable: str | Path | None = None,
        extra_python_paths: Sequence[str | Path] | None = None,
        heartbeat_interval_s: float = 15.0,
        request_timeout_s: float = 30.0,
        drain_timeout_s: float = 3.0,
        max_restart_attempts: int = 5,
        base_backoff_s: float = 0.2,
        max_backoff_s: float = 5.0,
        on_stream_chunk: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
        on_ui_updated: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
        on_log: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
        on_thread_read: Callable[[str, str], Awaitable[dict[str, Any]] | dict[str, Any]]
        | None = None,
        on_trigger_event: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
        on_sandbox_sync_updated: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
        on_sandbox_pty_output: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
        on_sandbox_pty_exit: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
        on_crash: Callable[[int | None], Awaitable[None] | None] | None = None,
    ) -> None:
        self._python_executable = (
            Path(python_executable) if python_executable else Path(sys.executable)
        )
        self._extra_python_paths = [Path(p) for p in (extra_python_paths or ())]
        self.heartbeat_interval_s = heartbeat_interval_s
        self.request_timeout_s = request_timeout_s
        self.drain_timeout_s = drain_timeout_s
        self.max_restart_attempts = max_restart_attempts
        self.base_backoff_s = base_backoff_s
        self.max_backoff_s = max_backoff_s

        self.on_stream_chunk = on_stream_chunk
        self.on_ui_updated = on_ui_updated
        self.on_log = on_log
        self.on_thread_read = on_thread_read
        self.on_trigger_event = on_trigger_event
        self.on_sandbox_sync_updated = on_sandbox_sync_updated
        self.on_sandbox_pty_output = on_sandbox_pty_output
        self.on_sandbox_pty_exit = on_sandbox_pty_exit
        self.on_crash = on_crash
        self._progress_listeners: dict[tuple[str, str], list[Callable[[str], Any]]] = {}
        self._proc: asyncio.subprocess.Process | None = None
        self._job: _WindowsJobObject | None = None
        self._read_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._heartbeat_task: asyncio.Task[None] | None = None
        self._restart_task: asyncio.Task[None] | None = None
        self._write_lock = asyncio.Lock()
        self._lifecycle_lock = asyncio.Lock()
        self._reload_lock = asyncio.Lock()
        self._id_gen = itertools.count(1)
        self._pending: dict[Any, asyncio.Future[Any]] = {}
        self._in_flight: int = 0
        self._drained = asyncio.Event()
        self._drained.set()

        self._stopping = False
        self._initialized = False
        self._generation = 0
        self._restart_count = 0
        self._consecutive_crashes = 0
        self._init_info: dict[str, Any] = {}
        self._loaded_specs: dict[str, PluginLoadSpec] = {}
        self._loaded_meta: dict[str, dict[str, Any]] = {}
        self._rpc_owner: dict[str, str] = {}
        self._backend_owner: dict[str, str] = {}
        self._provider_owner: dict[str, str] = {}
        self._protocol_owner: dict[str, str] = {}
        self._event_subscribers: dict[str, set[str]] = {}
        self._provider_stream_listeners: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self._sandbox_sessions: weakref.WeakSet[Any] = weakref.WeakSet()
        self._stderr_tail: list[str] = []

    def add_progress_listener(
        self,
        *,
        request_id: str,
        plugin_id: str = "",
        callback: Callable[[str], Any],
    ) -> Callable[[], None]:
        """Subscribe to worker progress logs for one build request/plugin pair."""
        req_id = str(request_id or "")
        if not req_id:
            return lambda: None
        key = (str(plugin_id or ""), req_id)
        listeners = self._progress_listeners.setdefault(key, [])
        listeners.append(callback)

        def _remove() -> None:
            with contextlib.suppress(ValueError):
                listeners.remove(callback)
            if not listeners:
                self._progress_listeners.pop(key, None)

        return _remove

    def register_sandbox_session(self, session: Any) -> None:
        """Track an active ``ProxiedSandboxSession`` for invalidation on host restart."""
        self._sandbox_sessions.add(session)

    def unregister_sandbox_session(self, session: Any) -> None:
        """Stop tracking a ``ProxiedSandboxSession`` (e.g. after destroy)."""
        self._sandbox_sessions.discard(session)

    async def _invalidate_sandbox_sessions(self, reason: str) -> None:
        sessions = list(self._sandbox_sessions)
        self._sandbox_sessions.clear()
        for session in sessions:
            invalidate = getattr(session, "invalidate", None)
            if callable(invalidate):
                with contextlib.suppress(Exception):
                    res = invalidate(reason=reason)
                    if asyncio.iscoroutine(res):
                        await res

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None and self._initialized

    def set_python_executable(self, path: str | Path) -> None:
        self._python_executable = Path(path)

    def _build_worker_argv(self) -> list[str]:
        exe = self._python_executable
        stem = exe.stem.lower()
        if stem == "tobi-plugin-host":
            return [str(exe)]
        if stem in ("tobi-app-server", "tobi") or (
            getattr(sys, "frozen", False)
            and exe.resolve(strict=False) == Path(sys.executable).resolve(strict=False)
        ):
            return [str(exe), "--plugin-host"]
        return [str(exe), "-m", "tobi_plugin_sdk.runner"]

    def _build_worker_env(self) -> dict[str, str]:
        env = scrub_host_env()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        py_paths: list[str] = [str(p) for p in self._extra_python_paths]
        repo_sdk = _discover_repo_sdk_src()
        if repo_sdk is not None and str(repo_sdk) not in py_paths:
            py_paths.append(str(repo_sdk))
        existing_pp = env.get("PYTHONPATH", "")
        if existing_pp:
            py_paths.append(existing_pp)
        if py_paths:
            env["PYTHONPATH"] = os.pathsep.join(py_paths)
        return env

    async def start(self) -> dict[str, Any]:
        """Start ``tobi-plugin-host`` and complete ``host.initialize`` handshake."""
        async with self._lifecycle_lock:
            if self.is_running:
                return dict(self._init_info)
            return await self._spawn_and_handshake()

    async def _spawn_and_handshake(self) -> dict[str, Any]:
        self._stopping = False
        self._initialized = False
        self._generation += 1

        env = self._build_worker_env()
        argv = self._build_worker_argv()
        proc = await spawn_async(argv, env=env, stdin=asyncio.subprocess.PIPE)
        self._proc = proc
        if sys.platform == "win32" and proc.pid:
            job = _WindowsJobObject()
            job.assign_pid(proc.pid)
            self._job = job

        self._read_task = asyncio.create_task(self._read_loop(proc))
        self._stderr_task = asyncio.create_task(self._stderr_loop(proc))

        try:
            init = await self._raw_call(
                "host.initialize",
                {
                    "plugin_api": "1",
                    "server_version": __version__,
                    "capabilities": [
                        "stream.chunk",
                        "ui.updated",
                        "log.emit",
                        "host.thread.read",
                        "sandbox.sync.updated",
                        "sandbox.pty.output",
                        "sandbox.pty.exit",
                        "provider.v1",
                    ],
                },
                timeout=self.request_timeout_s,
                require_initialized=False,
            )
        except Exception as exc:
            await self._terminate_proc()
            tail = " | ".join(line for line in self._stderr_tail[-3:] if line.strip())
            detail = f"{exc} ({tail})" if tail else str(exc)
            raise RpcError(
                PLUGIN_HOST_UNAVAILABLE,
                f"tobi-plugin-host failed handshake: {detail}",
            ) from None

        if not isinstance(init, dict) or init.get("plugin_api") != "1":
            await self._terminate_proc()
            raise RpcError(
                PLUGIN_API_INCOMPATIBLE,
                f"Incompatible plugin host protocol: {init!r}",
            )
        self._init_info = init
        self._initialized = True
        self._consecutive_crashes = 0

        if self.heartbeat_interval_s > 0:
            self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

        return dict(init)

    async def stop(self) -> None:
        """Gracefully shut down ``tobi-plugin-host`` and clean up its process tree."""
        self._stopping = True
        if self._restart_task is not None and not self._restart_task.done():
            self._restart_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._restart_task
        self._restart_task = None

        if self._heartbeat_task is not None:
            self._heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._heartbeat_task
            self._heartbeat_task = None

        if self._proc is not None and self._proc.returncode is None and self._initialized:
            with contextlib.suppress(Exception):
                await self._raw_call(
                    "host.shutdown",
                    {},
                    timeout=min(2.0, self.drain_timeout_s),
                    require_initialized=False,
                )

        await self._invalidate_sandbox_sessions("tobi-plugin-host stopped")
        await self._terminate_proc()
        self._initialized = False
        self._clear_loaded_state()

    def _clear_loaded_state(self) -> None:
        self._loaded_specs.clear()
        self._loaded_meta.clear()
        self._rpc_owner.clear()
        self._backend_owner.clear()
        self._provider_owner.clear()
        self._protocol_owner.clear()
        self._event_subscribers.clear()

    def has_event_subscribers(self, event: str) -> bool:
        """Return True if at least one loaded plugin subscribes to ``event`` or ``'*'``."""
        if not self.is_running:
            return False
        return bool(self._event_subscribers.get(event) or self._event_subscribers.get("*"))

    async def dispatch_event(self, event: str, payload: dict[str, Any]) -> None:
        """Broadcast a sanitized read-only lifecycle event as a non-blocking notification."""
        if not self.has_event_subscribers(event):
            return
        with contextlib.suppress(Exception):
            await self._send_json(
                {
                    "jsonrpc": "2.0",
                    "method": "event.dispatch",
                    "params": {
                        "event": event,
                        "payload": dict(payload),
                    },
                }
            )
        self._provider_stream_listeners.clear()

    async def _terminate_proc(self) -> None:
        proc = self._proc
        self._proc = None
        cur = asyncio.current_task()
        for task in (self._read_task, self._stderr_task):
            if task is not None and task is not cur and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._read_task = None
        self._stderr_task = None

        if proc is not None:
            if proc.stdin is not None and not proc.stdin.is_closing():
                with contextlib.suppress(Exception):
                    proc.stdin.close()
            if proc.returncode is None:
                try:
                    await asyncio.wait_for(proc.wait(), timeout=1.0)
                except TimeoutError:
                    if proc.pid:
                        kill_process_tree(proc.pid)
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(proc.wait(), timeout=2.0)

        if self._job is not None:
            self._job.close()
            self._job = None

        self._fail_pending(RpcError(PLUGIN_HOST_UNAVAILABLE, "tobi-plugin-host stopped"))

    def _fail_pending(self, exc: Exception) -> None:
        for req_id, fut in list(self._pending.items()):
            if not fut.done():
                fut.set_exception(exc)
            self._pending.pop(req_id, None)

    async def _send_json(self, payload: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.returncode is not None:
            raise RpcError(PLUGIN_HOST_UNAVAILABLE, "tobi-plugin-host is not running")
        line = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        async with self._write_lock:
            proc.stdin.write(line.encode("utf-8"))
            await proc.stdin.drain()

    async def _read_loop(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        try:
            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    env = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(env, dict):
                    continue

                if "method" not in env and "id" in env:
                    fut = self._pending.get(env["id"])
                    if fut is not None and not fut.done():
                        if "error" in env and env["error"] is not None:
                            err = env["error"]
                            fut.set_exception(
                                RpcError(
                                    int(err.get("code", INTERNAL_ERROR)),
                                    str(err.get("message", "Plugin host error")),
                                    err.get("data"),
                                )
                            )
                        else:
                            fut.set_result(env.get("result"))
                    continue

                if "method" in env:
                    asyncio.create_task(self._handle_reverse_message(env))
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            pass

        # Unexpected EOF -> handle crash recovery if we are not stopping.
        if not self._stopping and self._proc is proc:
            rc = proc.returncode
            if rc is None:
                with contextlib.suppress(Exception):
                    rc = await asyncio.wait_for(proc.wait(), timeout=0.5)
            self._initialized = False
            await self._invalidate_sandbox_sessions(
                f"tobi-plugin-host exited unexpectedly (code={rc})"
            )
            self._fail_pending(
                RpcError(
                    PLUGIN_HOST_UNAVAILABLE,
                    f"tobi-plugin-host exited unexpectedly (code={rc})",
                    {"returncode": rc, "stderr_tail": list(self._stderr_tail[-10:])},
                )
            )
            if self.on_crash is not None:
                with contextlib.suppress(Exception):
                    res = self.on_crash(rc)
                    if asyncio.iscoroutine(res):
                        await res
            if self._restart_task is None or self._restart_task.done():
                self._restart_task = asyncio.create_task(self._recover_from_crash())

    async def _stderr_loop(self, proc: asyncio.subprocess.Process) -> None:
        if proc.stderr is None:
            return
        try:
            while True:
                raw = await proc.stderr.readline()
                if not raw:
                    break
                text = raw.decode("utf-8", errors="replace").rstrip()
                if text:
                    self._stderr_tail.append(text)
                    if len(self._stderr_tail) > 50:
                        self._stderr_tail = self._stderr_tail[-50:]
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            pass

    async def _heartbeat_loop(self) -> None:
        try:
            while not self._stopping:
                await asyncio.sleep(self.heartbeat_interval_s)
                if self._stopping or not self.is_running:
                    continue
                try:
                    await self.ping()
                except Exception:  # noqa: BLE001
                    pass
        except asyncio.CancelledError:
            pass

    async def _recover_from_crash(self) -> None:
        while not self._stopping and self._consecutive_crashes < self.max_restart_attempts:
            delay = min(
                self.max_backoff_s,
                self.base_backoff_s * (2**self._consecutive_crashes),
            )
            self._consecutive_crashes += 1
            await asyncio.sleep(delay)
            if self._stopping:
                return
            try:
                async with self._lifecycle_lock:
                    if self._stopping:
                        return
                    await self._terminate_proc()
                    self._restart_count += 1
                    await self._spawn_and_handshake()
                    await self._invalidate_sandbox_sessions("tobi-plugin-host restarted")
                    for spec in list(self._loaded_specs.values()):
                        await self._load_plugin_raw(spec)
                return
            except Exception:  # noqa: BLE001
                continue

    async def _handle_reverse_message(self, env: dict[str, Any]) -> None:
        method = env.get("method", "")
        params = env.get("params") or {}
        req_id = env.get("id")

        if req_id is None:
            if method == "stream.chunk" and params.get("stream_kind") == "provider_llm":
                req_key = str(params.get("request_id") or "")
                listener = self._provider_stream_listeners.get(req_key)
                if listener is not None:
                    with contextlib.suppress(Exception):
                        res = listener(params)
                        if asyncio.iscoroutine(res):
                            await res
                    return
            if method == "stream.chunk" and params.get("stream") == "progress":
                req_key = str(params.get("request_id") or "")
                plugin_id = str(params.get("plugin_id") or "")
                if req_key and plugin_id:
                    key = (plugin_id, req_key)
                    for listener in list(self._progress_listeners.get(key, ())):
                        with contextlib.suppress(Exception):
                            res = listener(str(params.get("chunk") or ""))
                            if asyncio.iscoroutine(res):
                                await res
            cb = {
                "stream.chunk": self.on_stream_chunk,
                "ui.updated": self.on_ui_updated,
                "log.emit": self.on_log,
                "automation.trigger_event": self.on_trigger_event,
                "sandbox.sync.updated": self.on_sandbox_sync_updated,
                "sandbox.pty.output": self.on_sandbox_pty_output,
                "sandbox.pty.exit": self.on_sandbox_pty_exit,
            }.get(method)
            if cb is not None:
                with contextlib.suppress(Exception):
                    res = cb(params)
                    if asyncio.iscoroutine(res):
                        await res
            return

        # Reverse request expecting a response (e.g. host.thread.read)
        if method == "host.thread.read":
            plugin_id = str(params.get("plugin_id", ""))
            thread_id = str(params.get("thread_id", ""))
            spec = self._loaded_specs.get(plugin_id)
            if spec is None or not spec.permissions.get("rpc_read_thread"):
                await self._send_json(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {
                            "code": PLUGIN_PERMISSION_DENIED,
                            "message": f"Plugin {plugin_id!r} lacks rpc_read_thread permission",
                        },
                    }
                )
                return
            if self.on_thread_read is None:
                await self._send_json(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"thread_id": thread_id, "available": False},
                    }
                )
                return
            try:
                res = self.on_thread_read(plugin_id, thread_id)
                if asyncio.iscoroutine(res):
                    res = await res
                await self._send_json({"jsonrpc": "2.0", "id": req_id, "result": res})
            except RpcError as exc:
                await self._send_json({"jsonrpc": "2.0", "id": req_id, "error": exc.to_dict()})
            except Exception as exc:  # noqa: BLE001
                await self._send_json(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": INTERNAL_ERROR, "message": str(exc)},
                    }
                )
            return

        await self._send_json(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unknown reverse method: {method!r}"},
            }
        )

    async def _raw_call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
        require_initialized: bool = True,
    ) -> Any:
        if require_initialized and not self.is_running:
            raise RpcError(PLUGIN_HOST_UNAVAILABLE, "tobi-plugin-host is not running")
        req_id = next(self._id_gen)
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()
        self._pending[req_id] = fut
        self._in_flight += 1
        self._drained.clear()
        try:
            await self._send_json(
                {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
            )
            return await asyncio.wait_for(fut, timeout=timeout or self.request_timeout_s)
        except TimeoutError:
            raise RpcError(
                PLUGIN_HOST_UNAVAILABLE,
                f"Plugin host call {method!r} timed out",
            ) from None
        finally:
            self._pending.pop(req_id, None)
            self._in_flight = max(0, self._in_flight - 1)
            if self._in_flight == 0:
                self._drained.set()

    async def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> Any:
        if not self.is_running:
            await self.start()
        return await self._raw_call(method, params, timeout=timeout, require_initialized=True)

    # -- Plugin & Host Lifecycle --------------------------------------------

    async def ping(self) -> dict[str, Any]:
        return await self._raw_call("host.ping", {}, timeout=5.0, require_initialized=True)

    async def _load_plugin_raw(self, spec: PluginLoadSpec) -> dict[str, Any]:
        from ..providers.store import PROVIDER_PRESETS

        builtin_protocols = frozenset(
            {"openai_responses", "openai_chat", "anthropic_messages", "gemini"}
        )
        res = await self._raw_call("host.load_plugin", spec.to_rpc_params())
        for prov in res.get("providers", []):
            pid_key = str(prov.get("provider_id") or "").strip().lower()
            if not pid_key:
                continue
            if pid_key in PROVIDER_PRESETS:
                await self._raw_call("host.unload_plugin", {"plugin_id": spec.plugin_id})
                raise RpcError(
                    -32602,
                    f"Plugin {spec.plugin_id!r} cannot override built-in provider {pid_key!r}",
                )
            existing_owner = self._provider_owner.get(pid_key)
            if existing_owner and existing_owner != spec.plugin_id:
                await self._raw_call("host.unload_plugin", {"plugin_id": spec.plugin_id})
                raise RpcError(
                    -32602,
                    f"Provider {pid_key!r} is already registered by plugin {existing_owner!r}",
                )
        for proto in res.get("protocols", []):
            proto_key = str(proto.get("protocol_id") or "").strip().lower()
            if not proto_key:
                continue
            if proto_key in builtin_protocols:
                await self._raw_call("host.unload_plugin", {"plugin_id": spec.plugin_id})
                raise RpcError(
                    -32602,
                    f"Plugin {spec.plugin_id!r} cannot override built-in protocol {proto_key!r}",
                )
            existing_owner = self._protocol_owner.get(proto_key)
            if existing_owner and existing_owner != spec.plugin_id:
                await self._raw_call("host.unload_plugin", {"plugin_id": spec.plugin_id})
                raise RpcError(
                    -32602,
                    f"Protocol {proto_key!r} is already registered by plugin {existing_owner!r}",
                )

        self._loaded_specs[spec.plugin_id] = spec
        self._loaded_meta[spec.plugin_id] = dict(res)
        for rpc in res.get("rpcs", []):
            full = rpc.get("full_method") or rpc.get("method")
            if full:
                self._rpc_owner[str(full)] = spec.plugin_id
        for sb in res.get("sandbox_backends", []):
            bid = sb.get("backend_id")
            if bid:
                self._backend_owner[str(bid)] = spec.plugin_id
        for prov in res.get("providers", []):
            pid_key = str(prov.get("provider_id") or "").strip().lower()
            if pid_key:
                self._provider_owner[pid_key] = spec.plugin_id
        for proto in res.get("protocols", []):
            proto_key = str(proto.get("protocol_id") or "").strip().lower()
            if proto_key:
                self._protocol_owner[proto_key] = spec.plugin_id
        for ev_name in res.get("event_subscriptions", []):
            ev_key = str(ev_name or "").strip()
            if ev_key:
                self._event_subscribers.setdefault(ev_key, set()).add(spec.plugin_id)
        return res

    async def load_plugin(self, spec: PluginLoadSpec | dict[str, Any]) -> dict[str, Any]:
        if isinstance(spec, dict):
            spec = PluginLoadSpec(**spec)
        if not self.is_running:
            await self.start()
        return await self._load_plugin_raw(spec)

    async def unload_plugin(self, plugin_id: str) -> dict[str, Any]:
        self._loaded_specs.pop(plugin_id, None)
        self._loaded_meta.pop(plugin_id, None)
        for k in [k for k, v in self._rpc_owner.items() if v == plugin_id]:
            self._rpc_owner.pop(k, None)
        for k in [k for k, v in self._backend_owner.items() if v == plugin_id]:
            self._backend_owner.pop(k, None)
        for k in [k for k, v in self._provider_owner.items() if v == plugin_id]:
            self._provider_owner.pop(k, None)
        for k in [k for k, v in self._protocol_owner.items() if v == plugin_id]:
            self._protocol_owner.pop(k, None)
        for ev_key in list(self._event_subscribers.keys()):
            self._event_subscribers[ev_key].discard(plugin_id)
            if not self._event_subscribers[ev_key]:
                self._event_subscribers.pop(ev_key, None)
        if not self.is_running:
            return {"plugin_id": plugin_id, "unloaded": True}
        return await self._raw_call("host.unload_plugin", {"plugin_id": plugin_id})

    async def configure_plugin(self, plugin_id: str, settings: dict[str, Any]) -> dict[str, Any]:
        if plugin_id in self._loaded_specs:
            self._loaded_specs[plugin_id].settings = dict(settings)
        if not self.is_running:
            return {"plugin_id": plugin_id, "configured": True}
        return await self._raw_call(
            "host.configure", {"plugin_id": plugin_id, "settings": settings}
        )

    async def reload(self, plugins: Sequence[PluginLoadSpec] | None = None) -> dict[str, Any]:
        """Clean drain + terminate + restart ``tobi-plugin-host`` with fresh state."""
        async with self._reload_lock:
            # Wait briefly for in-flight RPCs to drain before cycling the worker.
            if self._in_flight > 0:
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._drained.wait(), timeout=self.drain_timeout_s)

            specs = list(plugins) if plugins is not None else list(self._loaded_specs.values())
            await self.stop()
            self._clear_loaded_state()

            await self.start()
            loaded: list[dict[str, Any]] = []
            errors: list[dict[str, str]] = []
            for spec in specs:
                try:
                    loaded.append(await self._load_plugin_raw(spec))
                except Exception as exc:  # noqa: BLE001
                    errors.append({"plugin_id": spec.plugin_id, "error": str(exc)})
            return {
                "generation": self._generation,
                "loaded": loaded,
                "errors": errors,
                "requires_new_thread": True,
            }

    # -- Metadata inspection ------------------------------------------------

    def list_tools(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for pid, meta in self._loaded_meta.items():
            for tool in meta.get("tools", []):
                out.append({"plugin_id": pid, **tool})
        return out

    def list_commands(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for pid, meta in self._loaded_meta.items():
            for cmd in meta.get("commands", []):
                out.append({"plugin_id": pid, **cmd})
        return out

    def list_views(self, slot: str | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for pid, meta in self._loaded_meta.items():
            for view in meta.get("views", []):
                if slot is None or view.get("slot") == slot:
                    out.append({"plugin_id": pid, **view})
        return out

    def list_sandbox_backends(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for pid, meta in self._loaded_meta.items():
            for sb in meta.get("sandbox_backends", []):
                out.append({"plugin_id": pid, **sb})
        return out

    def list_triggers(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for pid, meta in self._loaded_meta.items():
            for trig in meta.get("triggers", []):
                out.append({"plugin_id": pid, **trig})
        return out

    def list_sinks(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for pid, meta in self._loaded_meta.items():
            for sink in meta.get("sinks", []):
                out.append({"plugin_id": pid, **sink})
        return out

    def list_mention_providers(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for pid, meta in self._loaded_meta.items():
            for mention in meta.get("mentions", []):
                out.append({"plugin_id": pid, **mention})
        return out

    def list_providers(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for pid, meta in self._loaded_meta.items():
            spec = self._loaded_specs.get(pid)
            p_meta = (spec.manifest.get("plugin") or {}) if spec else {}
            p_name = str(p_meta.get("name") or pid)
            for prov in meta.get("providers", []):
                out.append(
                    {
                        "plugin_id": pid,
                        "plugin_name": p_name,
                        **prov,
                    }
                )
        return out

    def list_custom_protocols(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for pid, meta in self._loaded_meta.items():
            spec = self._loaded_specs.get(pid)
            p_meta = (spec.manifest.get("plugin") or {}) if spec else {}
            p_name = str(p_meta.get("name") or pid)
            for proto in meta.get("protocols", []):
                out.append(
                    {
                        "plugin_id": pid,
                        "plugin_name": p_name,
                        **proto,
                    }
                )
        return out

    def get_provider_meta(self, provider_id: str) -> dict[str, Any] | None:
        target = (provider_id or "").strip().lower()
        for item in self.list_providers():
            if str(item.get("provider_id") or "").strip().lower() == target:
                return item
        return None

    def get_protocol_meta(self, protocol_id: str) -> dict[str, Any] | None:
        target = (protocol_id or "").strip().lower()
        if not target:
            return None
        for item in self.list_custom_protocols():
            if str(item.get("protocol_id") or "").strip().lower() == target:
                return item
        # Also allow custom_transport provider registered without register_wire_format if protocol_id matches
        for item in self.list_providers():
            if (
                str(item.get("mode") or "") == "custom_transport"
                and str(item.get("protocol_id") or "").strip().lower() == target
            ):
                return item
        return None

    def resolve_rpc_plugin(self, method: str) -> str | None:
        return self._rpc_owner.get(method)

    def health(self) -> dict[str, Any]:
        return {
            "running": self.is_running,
            "pid": self._proc.pid if self._proc is not None else None,
            "generation": self._generation,
            "restart_count": self._restart_count,
            "plugin_count": len(self._loaded_meta),
            "in_flight": self._in_flight,
        }

    # -- Backend / UI dispatch ----------------------------------------------

    async def invoke_tool(
        self,
        plugin_id: str,
        tool_name: str,
        args: dict[str, Any] | None = None,
        *,
        thread_id: str = "",
        turn_id: str = "",
        call_id: str = "",
        workspace_root: str = "",
    ) -> dict[str, Any]:
        return await self.call(
            "tool.invoke",
            {
                "plugin_id": plugin_id,
                "tool_name": tool_name,
                "args": dict(args or {}),
                "thread_id": thread_id,
                "turn_id": turn_id,
                "call_id": call_id,
                "workspace_root": workspace_root,
            },
        )

    async def invoke_command(
        self,
        plugin_id: str,
        command: str,
        args: str = "",
        *,
        parsed_args: dict[str, Any] | None = None,
        thread_id: str = "",
        workspace_root: str = "",
    ) -> dict[str, Any]:
        return await self.call(
            "command.invoke",
            {
                "plugin_id": plugin_id,
                "command": command,
                "args": args,
                "parsed_args": dict(parsed_args or {}),
                "thread_id": thread_id,
                "workspace_root": workspace_root,
            },
        )

    async def invoke_rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        plugin_id: str | None = None,
        thread_id: str = "",
    ) -> Any:
        pid = plugin_id or self._rpc_owner.get(method) or ""
        if not pid:
            raise RpcError(PLUGIN_NOT_FOUND, f"No plugin handles RPC {method!r}")
        return await self.call(
            "rpc.invoke",
            {
                "plugin_id": pid,
                "method": method,
                "params": dict(params or {}),
                "thread_id": thread_id,
            },
        )

    async def invoke_sink(
        self,
        plugin_id: str,
        sink_id: str,
        payload: dict[str, Any] | Any,
        *,
        config: dict[str, Any] | None = None,
        thread_id: str = "",
        workspace_root: str = "",
    ) -> dict[str, Any]:
        payload_dict = (
            payload.model_dump() if hasattr(payload, "model_dump") else dict(payload or {})
        )
        return await self.call(
            "sink.deliver",
            {
                "plugin_id": plugin_id,
                "sink_id": sink_id,
                "payload": payload_dict,
                "config": dict(config or {}),
                "thread_id": thread_id,
                "workspace_root": workspace_root,
            },
        )

    async def search_mentions(
        self,
        plugin_id: str,
        prefix: str,
        query: str = "",
        *,
        limit: int = 20,
        thread_id: str = "",
        workspace_root: str = "",
    ) -> list[dict[str, Any]]:
        res = await self.call(
            "mention.search",
            {
                "plugin_id": plugin_id,
                "prefix": prefix,
                "query": query,
                "limit": limit,
                "thread_id": thread_id,
                "workspace_root": workspace_root,
            },
        )
        return list(res.get("items", [])) if isinstance(res, dict) else []

    async def resolve_mention(
        self,
        plugin_id: str,
        prefix: str,
        item_id: str,
        *,
        thread_id: str = "",
        workspace_root: str = "",
    ) -> dict[str, Any]:
        return await self.call(
            "mention.resolve",
            {
                "plugin_id": plugin_id,
                "prefix": prefix,
                "item_id": item_id,
                "thread_id": thread_id,
                "workspace_root": workspace_root,
            },
        )

    async def render_ui(
        self,
        plugin_id: str,
        view_id: str,
        *,
        thread_id: str | None = None,
        workspace_root: str = "",
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "ui.render",
            {
                "plugin_id": plugin_id,
                "view_id": view_id,
                "thread_id": thread_id,
                "workspace_root": workspace_root,
                "params": dict(params or {}),
            },
        )

    async def ui_action(
        self,
        plugin_id: str,
        view_id: str,
        action_id: str,
        *,
        values: dict[str, Any] | None = None,
        thread_id: str | None = None,
        workspace_root: str = "",
    ) -> dict[str, Any]:
        return await self.call(
            "ui.action",
            {
                "plugin_id": plugin_id,
                "view_id": view_id,
                "action_id": action_id,
                "values": dict(values or {}),
                "thread_id": thread_id,
                "workspace_root": workspace_root,
            },
        )

    async def sandbox_backend_targets(
        self,
        backend_id: str,
        *,
        workspace_root: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"backend_id": backend_id}
        if workspace_root:
            params["workspace_root"] = workspace_root
        res = await self.call("sandbox.backend.targets", params)
        return dict(res) if isinstance(res, dict) else {"backend_id": backend_id, "targets": []}


__all__ = [
    "PLUGIN_API_INCOMPATIBLE",
    "PLUGIN_HOST_UNAVAILABLE",
    "PLUGIN_NOT_FOUND",
    "PLUGIN_PERMISSION_DENIED",
    "PluginHostSupervisor",
    "PluginLoadSpec",
    "_WindowsJobObject",
    "_discover_repo_sdk_src",
]
