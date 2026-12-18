"""``tobi-app-server`` router: wires a ``ServerKernel`` to JSON-RPC transports
and manages per-connection event subscriptions.

Kept thin: all method semantics live in ``ServerKernel`` /
``RpcMethodsMixin``. The router only converts envelopes, tracks subscriptions,
and forwards ``thread.event`` notifications to attached clients.
"""

from __future__ import annotations

import asyncio
import inspect
from typing import Any

from ..errors import INVALID_PARAMS, UNAUTHORIZED, RpcError
from ..kernel import ServerKernel
from ..transport import jsonrpc
from ..transport.stdio import StdioTransport


class Router:
    """Per-client connection router over a shared ``ServerKernel``."""

    REGISTERED_METHODS: frozenset[str] = frozenset(
        {
            "thread.attach",
            "thread.detach",
            "trace.export",
        }
    )

    def __init__(self, kernel: ServerKernel, *, authenticated: bool = False) -> None:
        self.kernel = kernel
        self.authenticated = authenticated
        self._subs: dict[str, Any] = {}
        self._global_unsub: Any = None
        self._send: Any = None
        self._out_queue: asyncio.Queue[dict[str, Any] | None] | None = None
        self._writer_task: asyncio.Task[Any] | None = None
        self._closed: bool = False

    def bind_send(self, send: Any) -> None:
        self._send = send
        if self._global_unsub is None and hasattr(self.kernel, "subscribe_global"):
            self._global_unsub = self.kernel.subscribe_global(self._on_global_event)

    async def _notify(self, envelope: dict[str, Any]) -> None:
        if self._send is None:
            return
        msg = jsonrpc.notification(
            "thread.event",
            {
                "thread_id": envelope["thread_id"],
                "seq_id": envelope["seq_id"],
                "replay": envelope.get("replay", False),
                "timestamp": envelope["timestamp"],
                "event": envelope["event"],
                "payload": envelope["payload"],
            },
        )
        await self._send(msg)

    async def handle(self, env: dict[str, Any]) -> dict[str, Any] | None:
        method = env.get("method", "")
        params = env.get("params") or {}
        req_id = env.get("id")

        if not self.authenticated:
            if method == "session.authenticate":
                return jsonrpc.success(req_id, {"authenticated": True})
            return jsonrpc.error(req_id, UNAUTHORIZED, "Unauthorized")

        try:
            # Special: attach installs a live subscription before returning replay.
            if method == "thread.attach":
                return await self._handle_attach(req_id, params)
            if method == "thread.detach":
                return await self._handle_detach(req_id, params)
            if method == "trace.export":
                return await self._handle_trace_export(req_id, params)

            result = await self.kernel.handle_rpc(method, params)
        except RpcError as exc:
            return jsonrpc.error(req_id, exc.code, exc.message, exc.data)
        except Exception as exc:  # noqa: BLE001
            from ..errors import INTERNAL_ERROR

            return jsonrpc.error(req_id, INTERNAL_ERROR, f"{type(exc).__name__}: {exc}")
        return jsonrpc.success(req_id, result)

    async def _handle_attach(self, req_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        thread_id = params.get("thread_id")
        if not isinstance(thread_id, str) or not thread_id.strip():
            raise RpcError(INVALID_PARAMS, "thread_id is required")
        snapshot = await self.kernel.handle_rpc("thread.attach", params)
        # Install subscription (Kernel.subscribe) so live events stream.
        if thread_id not in self._subs:
            self._subs[thread_id] = self.kernel.subscribe(thread_id, self._on_event)
        return jsonrpc.success(req_id, snapshot)

    async def _handle_detach(self, req_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        thread_id = params.get("thread_id")
        unsub = self._subs.pop(thread_id, None)
        if unsub:
            unsub()
        return jsonrpc.success(req_id, {"detached": True, "thread_id": thread_id})

    async def _handle_trace_export(self, req_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        try:
            result = await self.kernel.handle_rpc("trace.export", params)
        except RpcError as exc:
            return jsonrpc.error(req_id, exc.code, exc.message, exc.data)
        except Exception as exc:  # noqa: BLE001
            from ..errors import INTERNAL_ERROR

            return jsonrpc.error(req_id, INTERNAL_ERROR, f"{type(exc).__name__}: {exc}")
        return jsonrpc.success(req_id, result)

    def close(self) -> None:
        """Unsubscribe all live thread subscriptions held by this router."""
        self._closed = True
        if self._global_unsub is not None:
            try:
                self._global_unsub()
            except Exception:  # noqa: BLE001
                pass
            self._global_unsub = None
        for unsub in list(self._subs.values()):
            try:
                unsub()
            except Exception:  # noqa: BLE001
                pass
        self._subs.clear()
        if self._writer_task is not None and not self._writer_task.done():
            if self._out_queue is not None and not self._out_queue.empty():
                self._out_queue.put_nowait(None)
            else:
                self._writer_task.cancel()

    async def _writer_loop(self) -> None:
        q = self._out_queue
        if q is None:
            return
        while True:
            msg = await q.get()
            if msg is None:
                break
            send = self._send
            if send is None:
                continue
            try:
                res = send(msg)
                if inspect.isawaitable(res):
                    await res
            except Exception:  # noqa: BLE001
                pass

    def _enqueue(self, msg: dict[str, Any]) -> None:
        if self._closed or self._send is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._out_queue is None:
            self._out_queue = asyncio.Queue()
        if self._writer_task is None or self._writer_task.done():
            self._writer_task = loop.create_task(self._writer_loop())
        self._out_queue.put_nowait(msg)

    def _on_event(self, envelope: dict[str, Any]) -> None:
        if self._closed or self._send is None:
            return
        msg = jsonrpc.notification(
            "thread.event",
            {
                "thread_id": envelope["thread_id"],
                "seq_id": envelope["seq_id"],
                "replay": envelope.get("replay", False),
                "timestamp": envelope["timestamp"],
                "event": envelope["event"],
                "payload": envelope["payload"],
            },
        )
        self._enqueue(msg)

    def _on_global_event(self, method: str, params: dict[str, Any]) -> None:
        if self._closed or self._send is None or not self.authenticated:
            return
        self._enqueue(jsonrpc.notification(method, params))


async def serve_stdio(kernel: ServerKernel, *, authenticated: bool = True) -> None:
    """Serve a kernel over stdio JSONL until EOF (headless / ACP / CI)."""
    router = Router(kernel, authenticated=authenticated)
    transport = StdioTransport(handler=router.handle)
    # Router._notify builds a complete JSON-RPC notification dict and passes
    # that single envelope to self._send(msg) -> transport.send(msg).
    router.bind_send(transport.send)
    try:
        await transport.serve()
    finally:
        router.close()


__all__ = ["Router", "serve_stdio"]
