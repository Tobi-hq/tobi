"""Tests for JSON-RPC envelopes and router dispatch (in-process)."""

from __future__ import annotations

from tobi_harness.app_server.router import Router
from tobi_harness.errors import THREAD_NOT_FOUND, UNAUTHORIZED
from tobi_harness.transport import jsonrpc
from tobi_harness.transport.websocket import OP_TEXT, accept_key, build_frame, read_message


def test_jsonrpc_request_roundtrip():
    env = jsonrpc.request("thread.list", {"limit": 1})
    assert env["jsonrpc"] == "2.0"
    assert env["method"] == "thread.list"
    assert "id" in env
    reparsed = jsonrpc.parse(jsonrpc.dumps(env))
    assert reparsed["method"] == "thread.list"


def test_jsonrpc_success_error():
    ok = jsonrpc.success(7, {"x": 1})
    assert ok["result"] == {"x": 1}
    err = jsonrpc.error(7, -32002, "nope")
    assert err["error"]["code"] == -32002


def test_ws_accept_key_rfc6455():
    # Known vector from RFC 6455 examples.
    assert accept_key("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="


def test_ws_frame_roundtrip():
    import io

    payload = b"hello websocket"
    frame = build_frame(payload, OP_TEXT)
    # Client frames must be masked; build a masked client frame manually.
    import struct

    mask = b"\x01\x02\x03\x04"
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    header = struct.pack("!BB", 0x81, 0x80 | len(payload))
    client_frame = header + mask + masked
    rfile = io.BytesIO(client_frame)
    msg = read_message(rfile)
    assert msg == "hello websocket"
    # server frame unmasked decodes
    assert frame[0] == 0x81


async def test_router_requires_auth(kernel, workspace):
    router = Router(kernel, authenticated=False)
    env = jsonrpc.request("thread.list", {}, id=1)
    resp = await router.handle(env)
    assert resp["error"]["code"] == UNAUTHORIZED


async def test_router_authenticate_then_rpc(kernel, workspace):
    router = Router(kernel, authenticated=False)
    auth = await router.handle(jsonrpc.request("session.authenticate", {"token": "x"}, id=0))
    assert auth["result"]["authenticated"] is True
    router.authenticated = True
    resp = await router.handle(
        jsonrpc.request("thread.create", {"workspace_root": str(workspace)}, id=2)
    )
    assert "thread_id" in resp["result"]


async def test_kernel_handle_envelope(kernel, workspace):
    env = jsonrpc.request("thread.create", {"workspace_root": str(workspace)}, id=5)
    resp = await kernel.handle_envelope(env)
    assert resp["id"] == 5
    assert "thread_id" in resp["result"]


async def test_kernel_handle_envelope_method_not_found(kernel):
    env = jsonrpc.request("nope.method", {}, id=9)
    resp = await kernel.handle_envelope(env)
    assert resp["error"]["code"] == -32601


async def test_router_attach_invalid_thread_id_returns_jsonrpc_error(kernel):
    router = Router(kernel, authenticated=True)
    resp = await router.handle(
        jsonrpc.request("thread.attach", {"thread_id": "thr_does_not_exist"}, id=11)
    )
    assert resp is not None
    assert resp["id"] == 11
    assert "error" in resp
    assert resp["error"]["code"] == THREAD_NOT_FOUND
    assert "thr_does_not_exist" not in router._subs


async def test_router_attach_missing_thread_id_returns_jsonrpc_error(kernel):
    router = Router(kernel, authenticated=True)
    resp = await router.handle(jsonrpc.request("thread.attach", {}, id=12))
    assert resp is not None
    assert resp["id"] == 12
    assert "error" in resp
    assert resp["error"]["code"] in (THREAD_NOT_FOUND, -32602)
    assert None not in router._subs
    assert len(router._subs) == 0
