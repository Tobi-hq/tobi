"""ACP adapter tests: initialize handshake + one prompt roundtrip.

Drives :class:`tobi_cli.acp.AcpAdapter` against the in-process fake kernel using
an in-memory duplex channel that mirrors the real JSON-RPC stdio framing an ADE
(Zed/JetBrains/Neovim) would use — but without sharing a single stream between
the reader and the test (which would race).
"""

from __future__ import annotations

import asyncio
import json
import tempfile

import pytest
from tobi_cli.acp import (
    FS_READ,
    FS_WRITE,
    TERMINAL,
    AcpAdapter,
    HostCapabilities,
    _extract_prompt,
    _map_item_to_acp_update,
)


class DuplexChannel:
    """An in-memory bidirectional JSON-RPC channel for one test run.

    The adapter reads client->agent messages from ``inbox`` and writes
    agent->client messages to ``outbox``.
    """

    def __init__(self) -> None:
        self.inbox: asyncio.Queue[str] = asyncio.Queue()
        self.outbox: asyncio.Queue[dict] = asyncio.Queue()

    async def read(self) -> dict | None:
        line = await self.inbox.get()
        if line == "":  # sentinel EOF
            return None
        return json.loads(line)

    async def write(self, message: dict) -> None:
        await self.outbox.put(message)

    async def send(self, msg: dict) -> None:
        await self.inbox.put(json.dumps(msg))

    async def eof(self) -> None:
        await self.inbox.put("")

    async def recv(self, timeout: float = 2.0) -> dict:
        return await asyncio.wait_for(self.outbox.get(), timeout=timeout)

    async def recv_skip_notifications(self, want_id: int, timeout: float = 2.0) -> dict:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError(f"no response id={want_id}")
            msg = await asyncio.wait_for(self.outbox.get(), timeout=remaining)
            if msg.get("id") == want_id:
                return msg


def _bind_channel(adapter: AcpAdapter, chan: DuplexChannel) -> None:
    adapter._channel.read = chan.read  # type: ignore[method-assign]
    adapter._channel.write = chan.write  # type: ignore[method-assign]


def test_host_capabilities_none():
    caps = HostCapabilities.from_initialize({})
    assert not caps.fs_read_text_file
    assert not caps.terminal


def test_host_capabilities_full():
    caps = HostCapabilities.from_initialize(
        {
            "clientCapabilities": {
                "fs": {"readTextFile": True, "writeTextFile": True},
                "terminal": True,
            }
        }
    )
    assert caps.supports(FS_READ) and caps.supports(FS_WRITE) and caps.supports(TERMINAL)


def test_extract_prompt_blocks():
    assert _extract_prompt({"prompt": "hi"}) == "hi"
    assert _extract_prompt({"prompt": [{"type": "text", "text": "a"}, {"text": "b"}]}) == "a\nb"


def test_map_assistant_delta():
    upd = _map_item_to_acp_update(
        "item.delta",
        {"kind": "assistant_message", "status": "delta", "delta": {"text": "hello"}},
    )
    assert upd["sessionUpdate"] == "agent_message_chunk"
    assert upd["content"]["text"] == "hello"


def test_map_tool_call():
    upd = _map_item_to_acp_update(
        "item.completed",
        {
            "kind": "tool_call",
            "status": "completed",
            "tool_name": "read_file",
            "item_id": "itm_2",
            "result": "ok",
        },
    )
    assert upd["sessionUpdate"] == "tool_call"
    assert upd["status"] == "completed"


async def test_acp_initialize_and_prompt_roundtrip(fake_kernel):
    """Full ACP handshake + prompt against the in-process kernel."""
    chan = DuplexChannel()
    adapter = AcpAdapter(fake_kernel)
    _bind_channel(adapter, chan)
    run_task = asyncio.create_task(adapter.run())
    try:
        # 1. initialize handshake.
        await chan.send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": 1,
                    "clientCapabilities": {"fs": {"readTextFile": True}, "terminal": True},
                },
            }
        )
        init = await chan.recv_skip_notifications(1)
        assert init["result"]["agentInfo"]["name"] == "Tobi"
        assert init["result"]["hostDelegation"]["fs"]["read_text_file"] is True
        assert init["result"]["hostDelegation"]["terminal"] is True

        # 2. session/new -> thread.create (+ available_commands_update notice).
        await chan.send(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "session/new",
                "params": {"cwd": "/ws", "title": "t"},
            }
        )
        new = await chan.recv_skip_notifications(2)
        session_id = new["result"]["sessionId"]
        thread_id = new["result"]["threadId"]
        assert session_id and thread_id

        # 3. session/prompt -> turn.start.
        await chan.send(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "session/prompt",
                "params": {
                    "sessionId": session_id,
                    "prompt": [{"type": "text", "text": "hello acp"}],
                },
            }
        )
        prompt_resp = await chan.recv_skip_notifications(3)
        assert prompt_resp["result"]["turnId"]

        # 4. Collect translated session/update notifications; expect the echo.
        saw_agent_chunk = False
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 2.0
        while loop.time() < deadline and not saw_agent_chunk:
            try:
                note = await asyncio.wait_for(chan.outbox.get(), timeout=deadline - loop.time())
            except TimeoutError:
                break
            if note.get("method") != "session/update":
                continue
            update = note["params"]["update"]
            if update.get("sessionUpdate") == "agent_message_chunk" and "echo:hello acp" in str(
                update.get("content", {}).get("text")
            ):
                saw_agent_chunk = True
        assert saw_agent_chunk, "expected translated assistant message chunk"

        # 5. session/cancel roundtrip.
        await chan.send(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "session/cancel",
                "params": {"sessionId": session_id},
            }
        )
        cancel = await chan.recv_skip_notifications(4)
        assert cancel["result"]["ok"] is True
    finally:
        await chan.eof()
        run_task.cancel()
        try:
            await run_task
        except (asyncio.CancelledError, Exception):
            pass


async def test_acp_requires_initialize(fake_kernel):
    adapter = AcpAdapter(fake_kernel)
    with pytest.raises(RuntimeError):
        await adapter._on_session_new({"cwd": "/ws"})


async def test_acp_permission_bridge(fake_kernel):
    """approval.requested -> session/request_permission; resolve -> approval.resolve."""
    fake_kernel.emit_approval_on_turn = True
    chan = DuplexChannel()
    adapter = AcpAdapter(fake_kernel)
    _bind_channel(adapter, chan)
    run_task = asyncio.create_task(adapter.run())
    try:
        await chan.send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": 1, "clientCapabilities": {}},
            }
        )
        await chan.recv_skip_notifications(1)
        await chan.send(
            {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "/ws"}}
        )
        new = await chan.recv_skip_notifications(2)
        session_id = new["result"]["sessionId"]
        await chan.send(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "session/prompt",
                "params": {"sessionId": session_id, "prompt": "run"},
            }
        )
        saw_permission = False
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 2.0
        while loop.time() < deadline and not saw_permission:
            try:
                note = await asyncio.wait_for(chan.outbox.get(), timeout=deadline - loop.time())
            except TimeoutError:
                break
            if note.get("method") == "session/request_permission":
                saw_permission = True
        assert saw_permission, "expected session/request_permission notification"
        result = await adapter.resolve_permission("allow_once")
        assert result["accepted"] is True
    finally:
        await chan.eof()
        run_task.cancel()
        try:
            await run_task
        except (asyncio.CancelledError, Exception):
            pass


# ---------------------------------------------------------------------------
# Real-harness roundtrip (skipped when tobi-harness is unavailable)
# ---------------------------------------------------------------------------


class _MemoryArchive:
    """In-memory ArchiveStore stand-in so the roundtrip touches no disk.

    The DSH file sandbox denies the nested dirs/sqlite the real stores create in
    scratch locations, so we substitute an in-memory archive. The kernel logic
    under test (thread.create -> turn.start -> item events) is unchanged.
    """

    def __init__(self) -> None:
        self.steps: dict[str, dict[int, str]] = {}

    def archive_step(self, thread_id, meta, raw):
        self.steps.setdefault(thread_id, {})[meta.step] = raw
        return f"mem://{thread_id}/{meta.step}"

    def get_steps(self, thread_id, step_ids):
        store = self.steps.get(thread_id, {})
        return [{"step_id": s, "content": store.get(s, "")} for s in step_ids]

    def write_meta(self, thread_id, meta):
        return None

    def list_steps(self, thread_id):
        return sorted(self.steps.get(thread_id, {}))


def _make_real_kernel(workspace_root: str = "."):
    try:
        from tobi_harness.kernel import ServerKernel
        from tobi_harness.stores.session_store import SessionStore
    except Exception:  # noqa: BLE001
        return None
    # In-memory SessionStore + in-memory archive: no filesystem writes, so the
    # sandbox's nested-dir/sqlite restrictions never apply.
    try:
        store = SessionStore(":memory:")
    except Exception:  # noqa: BLE001
        return None
    return ServerKernel(store=store, archive=_MemoryArchive(), workspace_root=workspace_root)


async def test_acp_initialize_and_prompt_against_real_kernel():
    """ACP initialize + session/new + prompt roundtrip against real ServerKernel.

    Verifies the thin adapter truly drives the shared harness kernel (invariant
    #9) rather than a duplicate agent loop.
    """
    with tempfile.TemporaryDirectory(prefix="tobi-acp-test-") as tmp_ws:
        kernel = _make_real_kernel(workspace_root=tmp_ws)
        if kernel is None:
            pytest.skip("tobi-harness not importable")

        chan = DuplexChannel()
        adapter = AcpAdapter(kernel)
        _bind_channel(adapter, chan)
        run_task = asyncio.create_task(adapter.run())
        try:
            await chan.send(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": 1, "clientCapabilities": {}},
                }
            )
            init = await chan.recv_skip_notifications(1)
            assert init["result"]["agentInfo"]["name"] == "Tobi"

            await chan.send(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "session/new",
                    "params": {"cwd": tmp_ws},
                }
            )
            new = await chan.recv_skip_notifications(2)
            session_id = new["result"]["sessionId"]
            thread_id = new["result"]["threadId"]
            assert thread_id.startswith("thr_")

            await chan.send(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "session/prompt",
                    "params": {
                        "sessionId": session_id,
                        "prompt": [{"type": "text", "text": "hello kernel"}],
                    },
                }
            )
            prompt_resp = await chan.recv_skip_notifications(3)
            assert prompt_resp["result"]["turnId"].startswith("turn_")

            # The real kernel echoed the prompt; collect the translated agent chunk.
            saw_echo = False
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 3.0
            while loop.time() < deadline and not saw_echo:
                try:
                    note = await asyncio.wait_for(chan.outbox.get(), timeout=deadline - loop.time())
                except TimeoutError:
                    break
                if note.get("method") != "session/update":
                    continue
                update = note["params"]["update"]
                text = str(update.get("content", {}).get("text", ""))
                if update.get("sessionUpdate") == "agent_message_chunk" and "hello kernel" in text:
                    saw_echo = True
            assert saw_echo, "expected translated assistant message from real kernel"
        finally:
            await chan.eof()
            run_task.cancel()
            try:
                await run_task
            except (asyncio.CancelledError, Exception):
                pass
