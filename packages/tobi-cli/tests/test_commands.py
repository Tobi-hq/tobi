"""Tests for client-side slash-command dispatch (COMMANDS.md section 1)."""

from __future__ import annotations

import pytest
from tobi_cli import commands as C
from tobi_cli.client import RpcClient, make_transport


async def _make_client(fake_kernel):
    client = RpcClient(make_transport("inprocess", kernel=fake_kernel))
    await client.start()
    return client


def test_client_local_set_is_exact():
    assert C.CLIENT_LOCAL_COMMANDS == frozenset(
        {"/help", "/copy", "/theme", "/vim", "/exit", "/quit"}
    )


@pytest.mark.parametrize("name", ["/help", "/copy", "/theme", "/vim", "/exit", "/quit"])
def test_client_local_recognized(name: str) -> None:
    assert C.is_client_local(name)


@pytest.mark.parametrize("name", ["/plan", "/clear", "/context", "/model", "/doctor", "/worktree"])
def test_server_commands_not_client_local(name: str) -> None:
    assert not C.is_client_local(name)
    assert C.is_known(name)


def test_parse_command_args() -> None:
    parsed = C.parse_command("/btw what is the score?")
    assert parsed.name == "/btw"
    assert parsed.args == "what is the score?"


async def test_dispatch_help_merges_server_list(fake_kernel) -> None:
    client = await _make_client(fake_kernel)
    try:
        ctx = C.CommandContext(client=client, thread_id="thr_001")
        parsed = C.parse_command("/help")
        result = await C.dispatch(parsed, ctx)
        assert result.handled and result.local
        assert "client" in result.output and "server" in result.output
        names = {c["name"] for c in result.output["server"]}
        assert {"/plan", "/export"} <= names
    finally:
        await client.close()


async def test_dispatch_exit_requests_exit(fake_kernel) -> None:
    client = await _make_client(fake_kernel)
    try:
        ctx = C.CommandContext(client=client)
        result = await C.dispatch(C.parse_command("/exit"), ctx)
        assert result.exit_requested is True
        assert result.local is True
    finally:
        await client.close()


async def test_dispatch_server_command_execute(fake_kernel) -> None:
    client = await _make_client(fake_kernel)
    try:
        ctx = C.CommandContext(client=client, thread_id="thr_001")
        result = await C.dispatch(C.parse_command("/export out.txt"), ctx)
        assert result.handled and not result.local
        assert result.method == "command.execute"
        assert result.output == {"kind": "message", "output": "executed:export"}
        # The kernel received the execute with the stripped command name.
        executed = [p for m, p in fake_kernel.calls if m == "command.execute"]
        assert executed[-1]["command"] == "export"
    finally:
        await client.close()


async def test_dispatch_typed_rpc_context_inspect(fake_kernel) -> None:
    client = await _make_client(fake_kernel)
    try:
        ctx = C.CommandContext(client=client, thread_id="thr_001")
        result = await C.dispatch(C.parse_command("/context"), ctx)
        assert result.method == "context.inspect"
        assert any(m == "context.inspect" for m, _ in fake_kernel.calls)
    finally:
        await client.close()


async def test_dispatch_pin_segment(fake_kernel) -> None:
    client = await _make_client(fake_kernel)
    try:
        ctx = C.CommandContext(client=client, thread_id="thr_001")
        result = await C.dispatch(C.parse_command("/pin seg_02"), ctx)
        assert result.method == "context.pin"
        assert result.params["segment_id"] == "seg_02"
        assert result.params["pinned"] is True
        assert result.output["ok"] is True
    finally:
        await client.close()


async def test_unknown_command_not_handled(fake_kernel) -> None:
    client = await _make_client(fake_kernel)
    try:
        ctx = C.CommandContext(client=client)
        result = await C.dispatch(C.parse_command("/nonsense"), ctx)
        assert result.handled is False
    finally:
        await client.close()


async def test_resume_resolves_index_and_prefix(fake_kernel) -> None:
    client = await _make_client(fake_kernel)
    try:
        c1 = await client.call("thread.create", {"workspace_root": "."})
        c2 = await client.call("thread.create", {"workspace_root": "."})
        tid1, tid2 = c1["thread_id"], c2["thread_id"]
        ctx = C.CommandContext(client=client, thread_id=tid1, workspace_root=".")

        res_idx = await C.dispatch(C.parse_command("/resume 2"), ctx)
        assert res_idx.handled
        assert res_idx.method == "thread.attach"
        assert res_idx.params["thread_id"] == tid2

        res_pfx = await C.dispatch(C.parse_command(f"/resume {tid2[:8]}"), ctx)
        assert res_pfx.handled
        assert res_pfx.params["thread_id"] == tid2
    finally:
        await client.close()
