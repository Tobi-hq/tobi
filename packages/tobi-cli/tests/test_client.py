"""Tests for the JSON-RPC client over the in-process transport."""

from __future__ import annotations

import pytest
from tobi_cli.client import (
    THREAD_NOT_FOUND,
    RpcClient,
    RpcError,
    make_transport,
)


async def _client(fake_kernel) -> RpcClient:
    c = RpcClient(make_transport("inprocess", kernel=fake_kernel))
    await c.start()
    return c


async def test_call_returns_result(fake_kernel) -> None:
    client = await _client(fake_kernel)
    try:
        result = await client.call("thread.create", {"workspace_root": "/ws"})
        assert result["thread_id"] == "thr_001"
    finally:
        await client.close()


async def test_unknown_method_raises_rpc_error(fake_kernel) -> None:
    client = await _client(fake_kernel)
    try:
        with pytest.raises(RpcError) as excinfo:
            await client.call("does.not.exist", {})
        assert excinfo.value.code == -32601
    finally:
        await client.close()


async def test_thread_not_found_error(fake_kernel) -> None:
    client = await _client(fake_kernel)
    try:
        with pytest.raises(RpcError) as excinfo:
            await client.call("thread.attach", {"thread_id": "thr_missing"})
        assert excinfo.value.code == THREAD_NOT_FOUND
    finally:
        await client.close()


async def test_events_streamed_from_turn(fake_kernel) -> None:
    client = await _client(fake_kernel)
    try:
        thread = await client.call("thread.create", {"workspace_root": "/ws"})
        tid = thread["thread_id"]
        await client.attach(tid)  # subscribe to live events
        await client.call("turn.start", {"thread_id": tid, "prompt": "hi"})
        seen = []
        while True:
            env = await client.next_event(timeout=2)
            seen.append(env["params"]["event"])
            if env["params"]["event"] == "turn.completed":
                break
        assert "item.started" in seen
        assert "item.completed" in seen
        assert "turn.completed" in seen
    finally:
        await client.close()


async def test_attach_since_seq_replays(fake_kernel) -> None:
    client = await _client(fake_kernel)
    try:
        thread = await client.call("thread.create", {"workspace_root": "/ws"})
        tid = thread["thread_id"]
        await client.call("turn.start", {"thread_id": tid, "prompt": "hi"})
        # Attach from seq 0 should replay persisted events.
        snapshot = await client.attach(tid, since_seq=0)
        assert snapshot["thread_id"] == tid
        assert snapshot["replay_events"]
    finally:
        await client.close()
