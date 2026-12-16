"""Tests for cross-client real-time WebSocket mirroring and shared server discovery."""

from __future__ import annotations

import asyncio
import os

from textual.widgets import Markdown
from tobi_cli._shared_server import probe_shared_server
from tobi_cli.client import RpcClient, WebSocketTransport
from tobi_cli.tui_app import TobiTuiApp
from tobi_cli.tui_pickers import ApprovalPanel
from tobi_harness.app_server.router import Router
from tobi_harness.kernel import ServerKernel
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore
from tobi_harness.transport.http_ws import (
    HttpWsServer,
    remove_server_info_if_owned,
    write_server_info,
)


def _start_ws_server(tmp_path) -> tuple[ServerKernel, HttpWsServer, str, str]:
    kernel = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "sessions"),
        workspace_root=str(tmp_path),
    )
    fallback_router = Router(kernel, authenticated=True)
    server = HttpWsServer(
        fallback_router.handle,
        host="127.0.0.1",
        port=0,
        ws_session_factory=lambda: Router(kernel, authenticated=True),
        kernel=kernel,
    )
    port = server.start()
    return kernel, server, f"ws://127.0.0.1:{port}/ws", server.token


async def test_stdlib_ws_clients_mirror_turns_approvals_and_global_events(
    tmp_path, monkeypatch
) -> None:
    for var in ("TOBI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    kernel, server, ws_url, token = _start_ws_server(tmp_path)
    c1 = RpcClient(WebSocketTransport(ws_url, token=token))
    c2 = RpcClient(WebSocketTransport(ws_url, token=token))
    await c1.start()
    await c2.start()
    try:
        created = await c1.call("thread.create", {"workspace_root": str(tmp_path), "bare": True})
        tid = created["thread_id"]

        # Client 2 sees global thread.created notification from Client 1.
        global_ev = await asyncio.wait_for(c2.next_event(), timeout=3.0)
        assert global_ev["method"] == "thread.created"
        assert global_ev["params"]["thread_id"] == tid

        await c1.attach(tid)
        await c2.attach(tid)

        # Client 1 starts a turn -> Client 2 receives turn.started + assistant item + turn.completed live.
        await c1.call("turn.start", {"thread_id": tid, "prompt": "Hello cross-client"})

        seen_events: list[str] = []
        seen_prompt = None
        seen_reply = None
        deadline = asyncio.get_running_loop().time() + 5.0
        while asyncio.get_running_loop().time() < deadline:
            env = await asyncio.wait_for(c2.next_event(), timeout=3.0)
            if env.get("method") != "thread.event":
                continue
            p = env["params"]
            if p.get("thread_id") != tid:
                continue
            ev_name = p["event"]
            seen_events.append(ev_name)
            payload = p.get("payload") or {}
            if ev_name == "turn.started":
                seen_prompt = payload.get("prompt")
            elif ev_name == "item.completed" and payload.get("kind") == "assistant_message":
                seen_reply = payload.get("text")
            elif ev_name == "turn.completed":
                break

        assert "turn.started" in seen_events
        assert "turn.completed" in seen_events
        assert seen_prompt == "Hello cross-client"
        assert seen_reply is not None and "Hello cross-client" in seen_reply

        # Cross-client approval resolution: Client 2 resolves, Client 1 receives approval.resolved.
        approval_waiter = asyncio.wrap_future(
            asyncio.run_coroutine_threadsafe(
                kernel._request_approval(
                    kernel._require_thread(tid),
                    "turn_ap",
                    "shell",
                    {"command": "echo hi"},
                    "shell command requires approval",
                ),
                server._loop,
            )
        )
        c1_ap = None
        c2_ap = None
        deadline = asyncio.get_running_loop().time() + 5.0
        while c1_ap is None and asyncio.get_running_loop().time() < deadline:
            e1 = await asyncio.wait_for(c1.next_event(), timeout=3.0)
            if e1.get("method") == "thread.event" and e1["params"]["event"] == "approval.requested":
                c1_ap = e1["params"]["payload"]["approval"]["approval_id"]
        while c2_ap is None and asyncio.get_running_loop().time() < deadline:
            e2 = await asyncio.wait_for(c2.next_event(), timeout=3.0)
            if e2.get("method") == "thread.event" and e2["params"]["event"] == "approval.requested":
                c2_ap = e2["params"]["payload"]["approval"]["approval_id"]
        assert c1_ap and c1_ap == c2_ap

        await c2.call(
            "approval.resolve",
            {"thread_id": tid, "approval_id": c2_ap, "decision": "allow_once"},
        )
        decision = await asyncio.wait_for(approval_waiter, timeout=3.0)
        assert decision == "allow_once"

        resolved_seen = False
        deadline = asyncio.get_running_loop().time() + 5.0
        while not resolved_seen and asyncio.get_running_loop().time() < deadline:
            e1 = await asyncio.wait_for(c1.next_event(), timeout=3.0)
            if e1.get("method") == "thread.event" and e1["params"]["event"] == "approval.resolved":
                assert e1["params"]["payload"]["approval_id"] == c1_ap
                resolved_seen = True
        assert resolved_seen
    finally:
        await c1.close()
        await c2.close()
        server.stop()


async def test_tui_app_renders_passive_remote_turn_and_dismisses_approval(
    tmp_path, monkeypatch
) -> None:
    for var in ("TOBI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    kernel, server, ws_url, token = _start_ws_server(tmp_path)
    tui_client = RpcClient(WebSocketTransport(ws_url, token=token))
    desktop_client = RpcClient(WebSocketTransport(ws_url, token=token))
    await tui_client.start()
    await desktop_client.start()
    try:
        created = await desktop_client.call(
            "thread.create", {"workspace_root": str(tmp_path), "bare": True}
        )
        tid = created["thread_id"]
        snap = await tui_client.attach(tid)
        await desktop_client.attach(tid)

        app = TobiTuiApp(tui_client, thread_id=tid, workspace_root=str(tmp_path), snapshot=snap)
        async with app.run_test(size=(100, 28)) as pilot:
            await pilot.pause()

            # Remote turn triggered from Desktop appears live in TUI transcript!
            await desktop_client.call("turn.start", {"thread_id": tid, "prompt": "From Desktop"})
            for _ in range(40):
                await pilot.pause()
                await asyncio.sleep(0.02)
                if len(list(app.query("Markdown.assistant-md"))) >= 1 and not app._working_active:
                    break

            user_msgs = [str(w.render()) for w in app.query(".user-msg")]
            assert any("From Desktop" in m for m in user_msgs)
            mds = list(app.query("Markdown.assistant-md"))
            assert len(mds) == 1
            assert isinstance(mds[0], Markdown)
            assert "From Desktop" in str(mds[0].source)
            assert app._working_active is False

            # Approval requested opens panel in TUI; resolving from Desktop auto-dismisses it!
            ap_fut = asyncio.wrap_future(
                asyncio.run_coroutine_threadsafe(
                    kernel._request_approval(
                        kernel._require_thread(tid),
                        "turn_ap2",
                        "shell",
                        {"command": "git status"},
                        "confirm",
                    ),
                    server._loop,
                )
            )
            slot = app.query_one("#picker-slot")
            for _ in range(30):
                await pilot.pause()
                await asyncio.sleep(0.01)
                if str(slot.styles.display) == "block":
                    break
            assert str(slot.styles.display) == "block"
            assert isinstance(slot.children[0], ApprovalPanel)
            ap_id = app._pending_approval_id
            assert ap_id

            await desktop_client.call(
                "approval.resolve",
                {"thread_id": tid, "approval_id": ap_id, "decision": "allow_once"},
            )
            await asyncio.wait_for(ap_fut, timeout=3.0)
            for _ in range(30):
                await pilot.pause()
                await asyncio.sleep(0.01)
                if str(slot.styles.display) == "none":
                    break
            assert str(slot.styles.display) == "none"
            assert app._pending_approval_id is None
    finally:
        await tui_client.close()
        await desktop_client.close()
        server.stop()


def test_shared_server_discovery_and_owned_cleanup(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path))
    kernel, server, _ws_url, token = _start_ws_server(tmp_path)
    try:
        info_path = write_server_info("127.0.0.1", server.port, token, "0.1.0")
        assert os.path.isfile(info_path)

        probed = probe_shared_server(timeout=1.0)
        assert probed is not None
        assert probed["port"] == server.port
        assert probed["token"] == token
        assert probed["ws_url"] == f"ws://127.0.0.1:{server.port}/ws"

        # Foreign PID must NOT unlink server.json
        remove_server_info_if_owned(os.getpid() + 999999)
        assert os.path.isfile(info_path)

        # Owning PID unlinks cleanly
        remove_server_info_if_owned(os.getpid())
        assert not os.path.isfile(info_path)
    finally:
        server.stop()


def test_write_server_info_permission_error_fallback(tmp_path, monkeypatch) -> None:
    import json

    monkeypatch.setenv("TOBI_HOME", str(tmp_path))

    def _always_denied(_src, _dst):
        raise PermissionError("simulated Windows share-delete lock")

    monkeypatch.setattr(os, "replace", _always_denied)
    info_path = write_server_info("127.0.0.1", 9123, "tok_fallback", "0.1.0")
    assert os.path.isfile(info_path)
    tmp_leftovers = [p for p in (tmp_path / "run").iterdir() if ".tmp." in p.name]
    assert tmp_leftovers == []
    parsed = json.loads((tmp_path / "run" / "server.json").read_text(encoding="utf-8"))
    assert parsed["port"] == 9123
    assert parsed["token"] == "tok_fallback"


def test_session_store_cross_process_seq_collision_recovers(tmp_path) -> None:
    db = tmp_path / "shared.sqlite"
    s1 = SessionStore(db)
    s2 = SessionStore(db)
    try:
        s1.create_thread(
            {
                "thread_id": "thr_race",
                "workspace_root": str(tmp_path),
                "model": "m",
                "provider_protocol": "openai_chat",
                "profile": "frontier-cloud",
                "billing_mode": "pay_as_you_go",
                "sandbox_policy": "workspace-write",
                "approval_policy": "on-request",
                "frozen_toolset_digest": "d",
                "static_prefix": "p",
            }
        )
        seq1 = s1.append_event("thr_race", "turn.started", {"prompt": "one"})
        assert seq1 == 1
        # Store 2 appends seq 2, making s1._head_seq_cache["thr_race"] stale (still 1).
        seq2 = s2.append_event("thr_race", "turn.started", {"prompt": "two"})
        assert seq2 == 2
        # Store 1 recovers from UNIQUE constraint collision and advances past store 2.
        seq3 = s1.append_event("thr_race", "turn.cancelled", {"turn_id": "t2"})
        assert seq3 == 3
        batch = s2.append_events_batch(
            "thr_race",
            [("item.completed", {"kind": "assistant_message", "text": "hi"}, None)],
        )
        assert batch == [4]
    finally:
        s1.close()
        s2.close()


async def test_tui_app_at_mention_conversation_attaches_on_turn_start(
    tmp_path, monkeypatch
) -> None:
    from textual.widgets import Input, OptionList
    from tobi_cli.client import make_transport

    for var in ("TOBI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    kernel = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "sessions"),
        workspace_root=str(ws),
    )
    prior = await kernel.handle_rpc(
        "thread.create", {"workspace_root": str(ws), "title": "Auth Design Talk", "bare": True}
    )
    prior_tid = prior["thread_id"]
    cur = await kernel.handle_rpc(
        "thread.create", {"workspace_root": str(ws), "title": "Current Work", "bare": True}
    )
    cur_tid = cur["thread_id"]

    recorded_attachments: list[list[dict]] = []
    orig_turn_start = kernel._rpc_turn_start

    async def _wrapped_turn_start(params):
        recorded_attachments.append(list(params.get("attachments") or []))
        return await orig_turn_start(params)

    kernel._rpc_turn_start = _wrapped_turn_start  # type: ignore[method-assign]

    client = RpcClient(make_transport("inprocess", kernel=kernel))
    await client.start()
    try:
        snap = await client.attach(cur_tid)
        app = TobiTuiApp(client, thread_id=cur_tid, workspace_root=str(ws), snapshot=snap)
        async with app.run_test(size=(100, 28)) as pilot:
            await pilot.pause()
            comp = app.query_one("#composer", Input)
            menu = app.query_one("#cmd-completions", OptionList)
            comp.value = "@Auth"
            for _ in range(15):
                await pilot.pause()
                await asyncio.sleep(0.01)
                if str(menu.styles.display) == "block" and menu.option_count >= 1:
                    break
            assert str(menu.styles.display) == "block"
            assert any(
                "Auth Design Talk" in str(menu.get_option_at_index(i).prompt)
                for i in range(menu.option_count)
            )

            await pilot.press("tab")
            await pilot.pause()
            assert any(
                a.get("kind") == "conversation" and a.get("ref") == prior_tid
                for a in app._pending_attachments
            )

            comp.value = f"{comp.value} please review"
            await pilot.press("enter")
            for _ in range(30):
                await pilot.pause()
                await asyncio.sleep(0.01)
                if recorded_attachments:
                    break
            assert len(recorded_attachments) == 1
            assert recorded_attachments[0][0]["kind"] == "conversation"
            assert recorded_attachments[0][0]["ref"] == prior_tid
    finally:
        await client.close()
        kernel.store.close()


async def test_tui_app_error_event_stops_working_bar(tmp_path) -> None:
    from tobi_cli.client import make_transport

    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    kernel = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "sessions"),
        workspace_root=str(ws),
    )
    thr = await kernel.handle_rpc("thread.create", {"workspace_root": str(ws), "bare": True})
    tid = thr["thread_id"]
    client = RpcClient(make_transport("inprocess", kernel=kernel))
    await client.start()
    try:
        snap = await client.attach(tid)
        app = TobiTuiApp(client, thread_id=tid, workspace_root=str(ws), snapshot=snap)
        async with app.run_test(size=(90, 24)) as pilot:
            await pilot.pause()
            app._start_working_bar()
            turn_done = asyncio.get_running_loop().create_future()
            app._local_turn_done = turn_done
            assert app._working_active is True

            await app._apply_live_envelope(
                {
                    "method": "thread.event",
                    "params": {
                        "thread_id": tid,
                        "seq_id": 99,
                        "event": "error",
                        "payload": {
                            "turn_id": "turn_err_1",
                            "kind": "error",
                            "status": "completed",
                            "error": {"type": "URLError", "message": "connection refused"},
                        },
                    },
                }
            )
            assert app._working_active is False
            assert turn_done.done()
    finally:
        await client.close()
        kernel.store.close()
