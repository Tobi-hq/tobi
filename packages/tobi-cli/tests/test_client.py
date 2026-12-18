"""Tests for the JSON-RPC client over in-process and stdio transports."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from tobi_cli.client import (
    THREAD_NOT_FOUND,
    RpcClient,
    RpcError,
    StdioTransport,
    _terminate_process_tree,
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


async def test_stdio_transport_start_sets_windows_creationflags(monkeypatch) -> None:
    captured: dict[str, object] = {}
    fake_proc = MagicMock()

    async def fake_create_subprocess_exec(*argv, **kwargs):
        captured["argv"] = argv
        captured["kwargs"] = kwargs
        return fake_proc

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    transport = StdioTransport(["tobi-app-server"])
    await transport.start()

    expected_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
    )
    assert captured["kwargs"]["creationflags"] == expected_flags
    assert "start_new_session" not in captured["kwargs"]


async def test_stdio_transport_start_sets_posix_new_session(monkeypatch) -> None:
    captured: dict[str, object] = {}
    fake_proc = MagicMock()

    async def fake_create_subprocess_exec(*argv, **kwargs):
        captured["argv"] = argv
        captured["kwargs"] = kwargs
        return fake_proc

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    transport = StdioTransport(["tobi-app-server"])
    await transport.start()

    assert captured["kwargs"]["start_new_session"] is True
    assert "creationflags" not in captured["kwargs"]


async def test_stdio_transport_close_handles_process_lookup_error_without_killing() -> None:
    transport = StdioTransport(["tobi-app-server"])
    proc = MagicMock()
    proc.returncode = None
    proc.stdin = MagicMock()
    proc.wait = AsyncMock(side_effect=ProcessLookupError)
    proc.kill = MagicMock(side_effect=AssertionError("kill should not be called"))
    transport._proc = proc

    await transport.close()

    assert transport._proc is None
    proc.stdin.close.assert_called_once()
    proc.kill.assert_not_called()


async def test_stdio_transport_close_timeout_terminates_tree_and_reaps(monkeypatch) -> None:
    transport = StdioTransport(["tobi-app-server"])
    proc = MagicMock()
    proc.pid = 42424
    proc.returncode = None
    proc.stdin = MagicMock()

    wait_calls = 0

    async def fake_wait():
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            raise TimeoutError
        proc.returncode = -9
        return -9

    proc.wait = fake_wait
    transport._proc = proc

    terminated: list[object] = []

    def fake_terminate_tree(p):
        terminated.append(p)

    monkeypatch.setattr("tobi_cli.client._terminate_process_tree", fake_terminate_tree)

    await transport.close()

    assert terminated == [proc]
    assert wait_calls == 2
    assert transport._proc is None


def test_terminate_process_tree_win32_taskkill_fallback(monkeypatch) -> None:
    proc = MagicMock()
    proc.pid = 99999
    proc.returncode = None
    proc.kill = MagicMock()

    monkeypatch.setattr(sys, "platform", "win32")
    with (
        patch.dict(sys.modules, {"psutil": None}),
        patch("tobi_cli.client.subprocess.run") as mock_run,
    ):
        _terminate_process_tree(proc)

    mock_run.assert_called_once()
    argv = mock_run.call_args.args[0]
    assert argv == ["taskkill", "/F", "/T", "/PID", "99999"]
    assert mock_run.call_args.kwargs["stdin"] == subprocess.DEVNULL
    proc.kill.assert_called_once()
