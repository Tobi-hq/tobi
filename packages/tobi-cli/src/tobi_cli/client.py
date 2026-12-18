"""Thin JSON-RPC 2.0 client used by the ``tobi`` CLI.

Three transport flavours are supported, all speaking the exact same
``tobi-app-server`` JSON-RPC 2.0 wire protocol documented in
``docs/PROTOCOL.md``:

1. :class:`InProcessTransport` — drives a ``tobi-harness`` kernel object
   *in-process* (used by tests and by ``tobi --stdio-rpc`` embedded mode). This
   reuses the shared harness kernel's ``handle_rpc`` coroutine; the CLI never
   reimplements the agent loop.
2. :class:`StdioTransport` — spawns ``tobi-app-server`` and exchanges one UTF-8
   JSON object per LF-terminated line (JSONL) over the child's stdin/stdout.
3. :class:`WebSocketTransport` — talks to a running ``tobi-app-server`` bound to
   ``127.0.0.1`` over ``HTTP + WebSocket`` with a Bearer pairing token.

The :class:`RpcClient` layers request/response correlation, notifications,
server-to-client reverse requests, and ``thread.attach`` ``since_seq`` replay on
top of a transport.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import itertools
import json
import os
import signal
import ssl
import struct
import subprocess
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Protocol
from urllib.parse import urlsplit

# ---------------------------------------------------------------------------
# Standard error codes (PROTOCOL.md section 8)
# ---------------------------------------------------------------------------

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
UNAUTHORIZED = -32001
THREAD_NOT_FOUND = -32002
TURN_ALREADY_RUNNING = -32003
PATH_OUTSIDE_WORKSPACE = -32004
TOOLSET_FROZEN = -32005
SANDBOX_SWITCH_FORBIDDEN = -32006
CHECKPOINT_NOT_FOUND = -32007
ARCHIVE_STEP_MISSING = -32008


class RpcError(Exception):
    """A structured JSON-RPC error returned by ``tobi-app-server``."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.data = data


# ---------------------------------------------------------------------------
# Transport protocol
# ---------------------------------------------------------------------------


class Transport(Protocol):
    """Minimal async transport abstraction over a JSON-RPC 2.0 message stream."""

    async def start(self) -> None: ...

    async def send(self, message: dict[str, Any]) -> None:
        """Send one JSON-RPC message (request, response, or notification)."""
        ...

    async def receive(self) -> dict[str, Any] | None:
        """Receive one message, or ``None`` on clean end-of-stream."""
        ...

    async def close(self) -> None: ...

    @property
    def supports_reverse_requests(self) -> bool: ...


# ---------------------------------------------------------------------------
# In-process transport (reuses the harness kernel)
# ---------------------------------------------------------------------------


class InProcessTransport:
    """Drive a ``tobi-harness`` kernel object in-process.

    ``kernel`` must expose an async ``handle_rpc(method, params) -> dict``
    coroutine (optionally ``handle_rpc(envelope)``). Server-to-client
    notifications produced while handling a request are returned under an
    ``_notifications`` key or emitted through a subscriber callback; the
    :class:`RpcClient` replays that queue as real notifications.

    Reverse requests (``approval.requested`` etc.) are surfaced to the client
    through ``on_notification`` so ``approval.resolve`` can be issued back.
    """

    supports_reverse_requests = True

    def __init__(self, kernel: Any) -> None:
        self._kernel = kernel
        self._inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._started = False
        self._subscriptions: dict[str, Any] = {}

    async def start(self) -> None:
        self._started = True
        # Event delivery is per-thread via ``thread.attach`` / :meth:`subscribe`;
        # there is no global kernel subscription. ``RpcClient.attach`` calls
        # :meth:`subscribe` for the target thread.
        # If the kernel offers a generic subscribe hook taking a callback only,
        # wire it up best-effort.
        subscribe = getattr(self._kernel, "subscribe", None)
        if callable(subscribe):
            try:
                result = subscribe(self._enqueue)
            except TypeError:
                # Real harness signature is subscribe(thread_id, callback); we
                # subscribe per-thread in :meth:`subscribe` instead.
                result = None
            if inspect.isawaitable(result):
                await result

    def _enqueue(self, envelope: dict[str, Any]) -> None:
        """Callback the kernel invokes for each live thread event.

        The harness (and fake kernel) pass a full ``thread.event`` JSON-RPC
        notification envelope; pass it through unchanged. Also tolerate a bare
        params dict by wrapping it.
        """
        if isinstance(envelope, dict) and envelope.get("method") == "thread.event":
            self._inbox.put_nowait(envelope)
        else:
            self._inbox.put_nowait({"jsonrpc": "2.0", "method": "thread.event", "params": envelope})

    def subscribe(self, thread_id: str) -> None:
        """Subscribe to live events for ``thread_id`` (idempotent)."""
        if thread_id in self._subscriptions:
            return
        subscribe = getattr(self._kernel, "subscribe", None)
        if callable(subscribe):
            try:
                unsub = subscribe(thread_id, self._enqueue)
                self._subscriptions[thread_id] = unsub
            except TypeError:
                pass

    async def send(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        if method is None:  # a response to a server reverse-request: ignore
            return
        params = message.get("params") or {}
        rid = message.get("id")
        try:
            raw = await self._invoke_kernel(method, params)
            result = self._extract_result(raw)
            reply = {"jsonrpc": "2.0", "id": rid, "result": result}
            for note in self._extract_notifications(raw):
                await self._inbox.put(note)
        except RpcError as exc:
            reply = {
                "jsonrpc": "2.0",
                "id": rid,
                "error": {"code": exc.code, "message": exc.message, "data": exc.data},
            }
        except Exception as exc:  # noqa: BLE001 - normalize to RPC error
            reply = {
                "jsonrpc": "2.0",
                "id": rid,
                "error": {"code": INTERNAL_ERROR, "message": str(exc)},
            }
        await self._inbox.put(reply)

    async def _invoke_kernel(self, method: str, params: dict[str, Any]) -> Any:
        handler = getattr(self._kernel, "handle_rpc", None)
        if handler is None:
            raise RpcError(METHOD_NOT_FOUND, f"kernel has no handle_rpc: {method}")
        try:
            result = handler(method, params)
        except TypeError:
            # Fall back to single-envelope signature.
            result = handler({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        if inspect.isawaitable(result):
            result = await result
        return result

    @staticmethod
    def _extract_result(raw: Any) -> Any:
        if isinstance(raw, dict) and ("result" in raw or "error" in raw):
            if "error" in raw and raw["error"]:
                err = raw["error"]
                raise RpcError(
                    err.get("code", INTERNAL_ERROR), err.get("message", ""), err.get("data")
                )
            return raw.get("result")
        return raw

    @staticmethod
    def _extract_notifications(raw: Any) -> list[dict[str, Any]]:
        if isinstance(raw, dict):
            notes = raw.get("_notifications")
            if isinstance(notes, list):
                return [n for n in notes if isinstance(n, dict)]
        return []

    async def receive(self) -> dict[str, Any] | None:
        return await self._inbox.get()

    async def close(self) -> None:
        self._started = False
        for unsub in list(self._subscriptions.values()):
            if callable(unsub):
                try:
                    unsub()
                except Exception:  # noqa: BLE001
                    pass
        self._subscriptions.clear()


# ---------------------------------------------------------------------------
# stdio JSONL transport (spawns tobi-app-server)
# ---------------------------------------------------------------------------


def _win_creationflags(*, new_group: bool = True) -> int:
    """Return Windows subprocess creation flags (0 on non-Windows)."""
    if sys.platform != "win32":
        return 0
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    if new_group:
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    return flags


def _terminate_process_tree(proc: asyncio.subprocess.Process) -> None:
    """Best-effort termination of ``proc`` and all of its descendants."""
    if proc.returncode is not None:
        return
    pid = getattr(proc, "pid", None)
    if pid is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        return

    try:
        import psutil  # type: ignore[import-untyped]
    except ImportError:
        psutil = None  # type: ignore[assignment]

    if psutil is not None:
        try:
            parent = psutil.Process(pid)
            children = parent.children(recursive=True)
            targets = [*children, parent]
            for p in targets:
                try:
                    p.terminate()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            _, alive = psutil.wait_procs(targets, timeout=1.0)
            for p in alive:
                try:
                    p.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            return
        except psutil.NoSuchProcess:
            return
        except Exception:  # noqa: BLE001 - fall back to OS-native teardown
            pass

    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_win_creationflags(new_group=False),
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        return

    try:
        os.killpg(os.getpgid(pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass


class StdioTransport:
    """Newline-delimited JSON-RPC over a child ``tobi-app-server`` process."""

    supports_reverse_requests = True

    def __init__(
        self,
        argv: list[str] | None = None,
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self._argv = argv or [os.environ.get("TOBI_APP_SERVER", "tobi-app-server")]
        self._cwd = cwd
        self._env = env
        self._proc: asyncio.subprocess.Process | None = None
        self._write_lock = asyncio.Lock()

    async def start(self) -> None:
        full_env = dict(os.environ)
        if self._env:
            full_env.update(self._env)
        kwargs: dict[str, Any] = {
            "stdin": asyncio.subprocess.PIPE,
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.DEVNULL,
            "cwd": self._cwd,
            "env": full_env,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = _win_creationflags(new_group=True)
        else:
            kwargs["start_new_session"] = True
        self._proc = await asyncio.create_subprocess_exec(*self._argv, **kwargs)

    async def send(self, message: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise RuntimeError("stdio transport not started")
        data = (json.dumps(message, separators=(",", ":"), ensure_ascii=False) + "\n").encode()
        async with self._write_lock:
            self._proc.stdin.write(data)
            await self._proc.stdin.drain()

    async def receive(self) -> dict[str, Any] | None:
        if self._proc is None or self._proc.stdout is None:
            return None
        line = await self._proc.stdout.readline()
        if not line:
            return None
        line = line.strip()
        if not line:
            return await self.receive()
        return json.loads(line)

    async def close(self) -> None:
        proc = self._proc
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            if proc.returncode is None:
                try:
                    await asyncio.wait_for(proc.wait(), timeout=5)
                except ProcessLookupError:
                    return
                except TimeoutError:
                    await asyncio.to_thread(_terminate_process_tree, proc)
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=5)
                    except (TimeoutError, ProcessLookupError):
                        pass
        finally:
            self._proc = None


# ---------------------------------------------------------------------------
# WebSocket / HTTP transport
# ---------------------------------------------------------------------------


class WebSocketTransport:
    """Pure-stdlib RFC 6455 HTTP+WebSocket transport to ``tobi-app-server``.

    Speaks RFC 6455 directly over ``asyncio.open_connection`` with zero
    third-party dependencies.
    """

    supports_reverse_requests = True

    _OP_CONT = 0x0
    _OP_TEXT = 0x1
    _OP_BINARY = 0x2
    _OP_CLOSE = 0x8
    _OP_PING = 0x9
    _OP_PONG = 0xA

    def __init__(self, url: str, token: str | None = None) -> None:
        self._url = url
        self._token = token
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._write_lock = asyncio.Lock()
        self._closed = False

    async def start(self) -> None:
        raw_url = self._url.strip()
        if raw_url.startswith("http://"):
            raw_url = "ws://" + raw_url[len("http://") :]
        elif raw_url.startswith("https://"):
            raw_url = "wss://" + raw_url[len("https://") :]
        parsed = urlsplit(raw_url)
        if parsed.scheme not in ("ws", "wss") or not parsed.hostname:
            raise RuntimeError(f"invalid WebSocket URL: {self._url!r}")
        use_tls = parsed.scheme == "wss"
        host = parsed.hostname
        port = parsed.port or (443 if use_tls else 80)
        path = parsed.path or "/ws"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        ssl_ctx = ssl.create_default_context() if use_tls else None
        self._reader, self._writer = await asyncio.open_connection(host, port, ssl=ssl_ctx)
        self._closed = False

        key = base64.b64encode(os.urandom(16)).decode("ascii")
        host_hdr = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
        lines = [
            f"GET {path} HTTP/1.1",
            f"Host: {host_hdr}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
        ]
        if self._token:
            lines.append(f"Authorization: Bearer {self._token}")
        req = ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")
        self._writer.write(req)
        await self._writer.drain()

        raw_hdrs = await self._reader.readuntil(b"\r\n\r\n")
        status_line = raw_hdrs.split(b"\r\n", 1)[0].decode("ascii", errors="replace")
        if " 101 " not in status_line:
            await self.close()
            raise RuntimeError(f"WebSocket handshake failed: {status_line}")

    @staticmethod
    def _build_masked_frame(payload: bytes, opcode: int) -> bytes:
        b0 = 0x80 | (opcode & 0x0F)
        length = len(payload)
        if length < 126:
            header = struct.pack("!BB", b0, 0x80 | length)
        elif length < (1 << 16):
            header = struct.pack("!BBH", b0, 0x80 | 126, length)
        else:
            header = struct.pack("!BBQ", b0, 0x80 | 127, length)
        mask = os.urandom(4)
        if length:
            full_mask = (mask * ((length >> 2) + 1))[:length]
            masked = (
                int.from_bytes(payload, "little") ^ int.from_bytes(full_mask, "little")
            ).to_bytes(length, "little")
        else:
            masked = b""
        return header + mask + masked

    async def _write_frame(self, payload: bytes, opcode: int) -> None:
        if self._writer is None or self._closed:
            raise RuntimeError("websocket transport not started")
        frame = self._build_masked_frame(payload, opcode)
        async with self._write_lock:
            if self._writer is None or self._closed:
                raise RuntimeError("websocket transport closed")
            self._writer.write(frame)
            await self._writer.drain()

    async def send(self, message: dict[str, Any]) -> None:
        data = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        await self._write_frame(data, self._OP_TEXT)

    async def _read_frame(self) -> tuple[int, bytes, bool]:
        if self._reader is None:
            raise EOFError("stream closed")
        hdr = await self._reader.readexactly(2)
        b0, b1 = hdr[0], hdr[1]
        fin = bool(b0 & 0x80)
        opcode = b0 & 0x0F
        masked = bool(b1 & 0x80)
        length = b1 & 0x7F
        if length == 126:
            length = struct.unpack("!H", await self._reader.readexactly(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", await self._reader.readexactly(8))[0]
        mask = await self._reader.readexactly(4) if masked else None
        payload = await self._reader.readexactly(length) if length else b""
        if mask and payload:
            full_mask = (mask * ((length >> 2) + 1))[:length]
            payload = (
                int.from_bytes(payload, "little") ^ int.from_bytes(full_mask, "little")
            ).to_bytes(length, "little")
        return opcode, payload, fin

    async def receive(self) -> dict[str, Any] | None:
        if self._reader is None or self._closed:
            return None
        parts: list[bytes] = []
        try:
            while True:
                opcode, payload, fin = await self._read_frame()
                if opcode == self._OP_CLOSE:
                    return None
                if opcode == self._OP_PING:
                    try:
                        await self._write_frame(payload, self._OP_PONG)
                    except Exception:  # noqa: BLE001
                        pass
                    continue
                if opcode == self._OP_PONG:
                    continue
                if opcode in (self._OP_TEXT, self._OP_BINARY, self._OP_CONT):
                    parts.append(payload)
                else:
                    continue
                if fin:
                    raw = b"".join(parts).decode("utf-8", errors="replace")
                    return json.loads(raw)
        except (asyncio.IncompleteReadError, EOFError, OSError, ValueError):
            return None

    async def close(self) -> None:
        if self._closed:
            return
        writer = self._writer
        if writer is not None:
            try:
                async with self._write_lock:
                    if not self._closed:
                        writer.write(self._build_masked_frame(b"", self._OP_CLOSE))
                        await writer.drain()
            except Exception:  # noqa: BLE001
                pass
        self._closed = True
        self._reader = None
        self._writer = None
        if writer is not None:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------
# RpcClient
# ---------------------------------------------------------------------------

NotificationHandler = Callable[[dict[str, Any]], Any]
ReverseRequestHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


class RpcClient:
    """Correlated JSON-RPC 2.0 client over any :class:`Transport`."""

    def __init__(
        self,
        transport: Transport,
        *,
        notification_handler: NotificationHandler | None = None,
        reverse_request_handler: ReverseRequestHandler | None = None,
    ) -> None:
        self._transport = transport
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._notification_handler = notification_handler
        self._reverse_request_handler = reverse_request_handler
        self._reader: asyncio.Task[None] | None = None
        self._closed = False
        self._event_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    async def __aenter__(self) -> RpcClient:
        await self.start()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    async def start(self) -> None:
        await self._transport.start()
        self._reader = asyncio.create_task(self._read_loop())

    async def _read_loop(self) -> None:
        while not self._closed:
            try:
                msg = await self._transport.receive()
            except asyncio.CancelledError:
                break
            except Exception:  # noqa: BLE001
                break
            if msg is None:
                break
            # A response to one of our requests?
            if "id" in msg and ("result" in msg or "error" in msg) and "method" not in msg:
                fut = self._pending.pop(msg["id"], None)
                if fut is not None and not fut.done():
                    if msg.get("error"):
                        err = msg["error"]
                        fut.set_exception(
                            RpcError(
                                err.get("code", INTERNAL_ERROR),
                                err.get("message", ""),
                                err.get("data"),
                            )
                        )
                    else:
                        fut.set_result(msg.get("result"))
                continue
            # A server-to-client request (has id + method): needs a reply.
            if "id" in msg and "method" in msg:
                await self._handle_reverse_request(msg)
                continue
            # A notification.
            self._event_queue.put_nowait(msg)
            if self._notification_handler is not None:
                res = self._notification_handler(msg)
                if inspect.isawaitable(res):
                    await res

    async def _handle_reverse_request(self, msg: dict[str, Any]) -> None:
        result: Any = None
        error: dict[str, Any] | None = None
        if self._reverse_request_handler is not None:
            try:
                result = await self._reverse_request_handler(msg)
            except RpcError as exc:
                error = {"code": exc.code, "message": exc.message, "data": exc.data}
            except Exception as exc:  # noqa: BLE001
                error = {"code": INTERNAL_ERROR, "message": str(exc)}
        reply: dict[str, Any] = {"jsonrpc": "2.0", "id": msg["id"]}
        if error:
            reply["error"] = error
        else:
            reply["result"] = result
        await self._transport.send(reply)

    async def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        if self._closed:
            raise RuntimeError("RpcClient is closed")
        rid = next(self._ids)
        fut: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        await self._transport.send(
            {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}
        )
        return await fut

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        await self._transport.send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def events(self) -> AsyncIterator[dict[str, Any]]:
        """Async-iterate raw notification envelopes as they arrive."""

        async def _gen() -> AsyncIterator[dict[str, Any]]:
            while True:
                yield await self._event_queue.get()

        return _gen()

    async def next_event(self, timeout: float | None = None) -> dict[str, Any]:
        if timeout is None:
            return await self._event_queue.get()
        return await asyncio.wait_for(self._event_queue.get(), timeout=timeout)

    # -- convenience wrappers over the native protocol ---------------------

    async def attach(
        self,
        thread_id: str,
        since_seq: int | None = None,
        *,
        on_event: NotificationHandler | None = None,
    ) -> dict[str, Any]:
        """Attach and drain ``since_seq`` replay into ``on_event``.

        Returns the ``thread.attach`` snapshot; live events continue to arrive
        via the client's notification handler / :meth:`events`.
        """
        params: dict[str, Any] = {"thread_id": thread_id}
        if since_seq is not None:
            params["since_seq"] = since_seq
        snapshot = await self.call("thread.attach", params)
        # Register for live events on this thread (in-process harness transport).
        sub = getattr(self._transport, "subscribe", None)
        if callable(sub):
            try:
                sub(thread_id)
            except Exception:  # noqa: BLE001 - stdio/ws transports have no such API
                pass
        replayed = snapshot.get("replay_events") if isinstance(snapshot, dict) else None
        if replayed and on_event is not None:
            for envelope in replayed:
                res = on_event(envelope)
                if inspect.isawaitable(res):
                    await res
        return snapshot

    async def close(self) -> None:
        self._closed = True
        if self._reader is not None:
            self._reader.cancel()
            try:
                await self._reader
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._reader = None
        await self._transport.close()
        for fut in self._pending.values():
            if not fut.done():
                fut.cancel()
        self._pending.clear()


# ---------------------------------------------------------------------------
# Transport factory: prefer harness-provided transports when importable
# ---------------------------------------------------------------------------


def make_transport(
    mode: str = "inprocess",
    *,
    kernel: Any = None,
    argv: list[str] | None = None,
    url: str | None = None,
    token: str | None = None,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
) -> Transport:
    """Construct a transport for ``mode`` (``inprocess`` | ``stdio`` | ``ws``).

    When ``mode == "stdio"`` we first try to reuse the harness's own transport
    classes (``tobi_harness.transport``) so framing/error handling stays
    authoritative; if the harness is not importable we use our own
    :class:`StdioTransport`.
    """
    if mode == "inprocess":
        if kernel is None:
            raise ValueError("inprocess transport requires a kernel object")
        return InProcessTransport(kernel)

    if mode == "stdio":
        harness_transport = _try_harness_stdio_transport(argv, cwd, env)
        if harness_transport is not None:
            return harness_transport
        return StdioTransport(argv, cwd=cwd, env=env)

    if mode == "ws":
        if not url:
            raise ValueError("ws transport requires a url")
        harness_transport = _try_harness_ws_transport(url, token)
        if harness_transport is not None:
            return harness_transport
        return WebSocketTransport(url, token)

    raise ValueError(f"unknown transport mode: {mode}")


def _try_harness_stdio_transport(
    argv: list[str] | None, cwd: str | None, env: dict[str, str] | None
) -> Transport | None:
    try:  # pragma: no cover - depends on harness being installed
        from tobi_harness import transport as harness_transport  # type: ignore
    except Exception:  # noqa: BLE001
        return None
    factory = getattr(harness_transport, "stdio_client_transport", None)
    if callable(factory):
        return factory(argv=argv, cwd=cwd, env=env)
    return None


def _try_harness_ws_transport(url: str, token: str | None) -> Transport | None:
    try:  # pragma: no cover - depends on harness being installed
        from tobi_harness import transport as harness_transport  # type: ignore
    except Exception:  # noqa: BLE001
        return None
    factory = getattr(harness_transport, "ws_client_transport", None)
    if callable(factory):
        return factory(url, token=token)
    return None
