"""End-to-end HTTP/WS transport test using the pure-stdlib WebSocket codec.

No external ``websockets`` dependency: we speak RFC6455 frames ourselves over a
raw socket to prove the in-process server works.
"""

from __future__ import annotations

import json
import socket
import struct

from tobi_harness.app_server.router import Router
from tobi_harness.kernel import ServerKernel
from tobi_harness.transport.http_ws import HttpWsServer


def _recv_frame(sock) -> str | None:
    def recv_n(n):
        buf = b""
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                return None
            buf += chunk
        return buf

    hdr = recv_n(2)
    if hdr is None:
        return None
    b1 = hdr[1]
    length = b1 & 0x7F
    if length == 126:
        length = struct.unpack("!H", recv_n(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", recv_n(8))[0]
    payload = recv_n(length) if length else b""
    if payload is None:
        return None
    return payload.decode("utf-8", errors="replace")


def _send_text(sock, text: str) -> None:
    data = text.encode("utf-8")
    mask = b"\x11\x22\x33\x44"
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    length = len(data)
    if length < 126:
        header = struct.pack("!BB", 0x81, 0x80 | length)
    elif length < (1 << 16):
        header = struct.pack("!BBH", 0x81, 0x80 | 126, length)
    else:
        header = struct.pack("!BBQ", 0x81, 0x80 | 127, length)
    sock.sendall(header + mask + masked)


def _ws_connect(host, port, path, headers_extra=""):
    sock = socket.create_connection((host, port), timeout=5)
    key = "dGhlIHNhbXBsZSBub25jZQ=="
    req = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        f"{headers_extra}"
        "\r\n"
    )
    sock.sendall(req.encode("ascii"))
    # Read handshake headers until blank line.
    resp = b""
    while b"\r\n\r\n" not in resp:
        chunk = sock.recv(1)
        if not chunk:
            break
        resp += chunk
    return sock, resp.decode("latin-1")


def test_http_ws_health_and_rpc(tobi_home, workspace):
    kernel = ServerKernel(workspace_root=str(workspace))

    async def handler(env):
        return await kernel.handle_envelope(env)

    server = HttpWsServer(handler, port=0, token="test-token")
    port = server.start()
    try:
        # /health (no auth)
        import urllib.request

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as r:
            body = json.loads(r.read().decode())
        assert body["status"] == "ok"

        # /rpc requires auth
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/rpc",
            data=json.dumps(
                {"jsonrpc": "2.0", "id": 1, "method": "thread.list", "params": {}}
            ).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            urllib.request.urlopen(req, timeout=5)
            raise AssertionError("expected 401")
        except urllib.error.HTTPError as e:
            assert e.code == 401

        # /rpc with auth
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/rpc",
            data=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "thread.create",
                    "params": {"workspace_root": str(workspace)},
                }
            ).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer test-token"},
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            body = json.loads(r.read().decode())
        assert "thread_id" in body["result"]
    finally:
        server.stop()


def test_http_ws_websocket_auth_flow(tobi_home, workspace):
    kernel = ServerKernel(workspace_root=str(workspace))

    async def handler(env):
        return await kernel.handle_envelope(env)

    server = HttpWsServer(handler, port=0, token="tok-123")
    port = server.start()
    try:
        # Unauthenticated WS -> first RPC rejected with -32001.
        sock, resp = _ws_connect("127.0.0.1", port, "/ws")
        assert "101" in resp.splitlines()[0]
        _send_text(
            sock, json.dumps({"jsonrpc": "2.0", "id": 1, "method": "thread.list", "params": {}})
        )
        msg = _recv_frame(sock)
        env = json.loads(msg)
        assert env["error"]["code"] == -32001

        # Authenticate, then create
        _send_text(
            sock,
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "session.authenticate",
                    "params": {"token": "tok-123"},
                }
            ),
        )
        msg = _recv_frame(sock)
        env = json.loads(msg)
        assert env["result"]["authenticated"] is True

        _send_text(
            sock,
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "thread.create",
                    "params": {"workspace_root": str(workspace)},
                }
            ),
        )
        msg = _recv_frame(sock)
        env = json.loads(msg)
        assert "thread_id" in env.get("result", {}), f"unexpected: {env}"
        sock.close()
    finally:
        server.stop()


def _ws_auth(host: str, port: int, token: str):
    sock, resp = _ws_connect(host, port, "/ws")
    assert "101" in resp.splitlines()[0]
    _send_text(
        sock,
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "session.authenticate",
                "params": {"token": token},
            }
        ),
    )
    msg = _recv_frame(sock)
    assert msg is not None
    env = json.loads(msg)
    assert env["result"]["authenticated"] is True
    return sock


def _ws_call(sock, rid: int, method: str, params: dict) -> dict:
    _send_text(
        sock,
        json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}),
    )
    while True:
        raw = _recv_frame(sock)
        assert raw is not None, f"socket closed waiting for {method} response"
        env = json.loads(raw)
        if env.get("id") == rid:
            assert "result" in env, f"{method} failed: {env}"
            return env["result"]


def _recv_notification(sock, method: str, thread_id: str) -> dict:
    sock.settimeout(5.0)
    while True:
        raw = _recv_frame(sock)
        assert raw is not None, f"socket closed waiting for {method} ({thread_id})"
        env = json.loads(raw)
        if env.get("method") == method and (env.get("params") or {}).get("thread_id") == thread_id:
            return env["params"]


def test_http_ws_broadcasts_thread_created_across_clients(tobi_home, workspace):
    kernel = ServerKernel(workspace_root=str(workspace))
    router = Router(kernel, authenticated=True)

    async def handler(env):
        return await router.handle(env)

    server = HttpWsServer(
        handler,
        port=0,
        token="tok-sync",
        ws_session_factory=lambda: Router(kernel, authenticated=True),
        kernel=kernel,
    )
    port = server.start()
    gui_sock = None
    tui_sock = None
    try:
        gui_sock = _ws_auth("127.0.0.1", port, "tok-sync")
        tui_sock = _ws_auth("127.0.0.1", port, "tok-sync")

        # 1. thread.create from TUI must broadcast thread.created to GUI immediately.
        created = _ws_call(tui_sock, 10, "thread.create", {"workspace_root": str(workspace)})
        tid1 = created["thread_id"]
        note1 = _recv_notification(gui_sock, "thread.created", tid1)
        assert note1["workspace_root"] == created["workspace_root"]

        # 2. thread.fork from TUI must broadcast thread.created to GUI immediately.
        forked = _ws_call(tui_sock, 11, "thread.fork", {"thread_id": tid1, "mode": "clean"})
        tid2 = forked["thread_id"]
        note2 = _recv_notification(gui_sock, "thread.created", tid2)
        assert note2["parent_thread_id"] == tid1

        # 3. thread.reload from TUI must broadcast thread.created to GUI immediately.
        reloaded = _ws_call(
            tui_sock,
            12,
            "thread.reload",
            {
                "thread_id": tid1,
                "reload_plugins": False,
                "reload_static_prefix": False,
            },
        )
        tid3 = reloaded["thread_id"]
        note3 = _recv_notification(gui_sock, "thread.created", tid3)
        assert note3["parent_thread_id"] == tid1
    finally:
        if gui_sock is not None:
            gui_sock.close()
        if tui_sock is not None:
            tui_sock.close()
        server.stop()
