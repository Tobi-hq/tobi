"""Tests for orphaned running turn/subagent recovery across server restarts."""

from __future__ import annotations

import asyncio
import subprocess
import sys

from tobi_harness.kernel import ServerKernel
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def _seed_thread(store: SessionStore, workspace: str, tid: str = "thr_orphan_01") -> None:
    store.create_thread(
        {
            "thread_id": tid,
            "workspace_root": workspace,
            "title": "Orphan recovery test",
            "model": "claude-sonnet-4-5",
            "provider_protocol": "anthropic_messages",
            "profile": "frontier-cloud",
            "billing_mode": "pay_as_you_go",
            "sandbox_policy": "workspace-write",
            "approval_policy": "on-request",
            "frozen_toolset_digest": "0" * 64,
            "static_prefix": "",
        }
    )


def test_startup_reconciles_legacy_orphan_turn_approval_and_subagent(tmp_path):
    db_path = tmp_path / "state.sqlite"
    store = SessionStore(db_path)
    _seed_thread(store, str(tmp_path), "thr_legacy")

    store.append_event("thr_legacy", "thread.created", {"thread_id": "thr_legacy"})
    store.create_turn(
        {
            "turn_id": "turn_legacy",
            "thread_id": "thr_legacy",
            "status": "running",
            "prompt": "hangs across restart",
            "seq_start": 2,
            "owner_pid": None,
        }
    )
    store.create_approval(
        {
            "approval_id": "ap_legacy",
            "thread_id": "thr_legacy",
            "turn_id": "turn_legacy",
            "step": 2,
            "tool_name": "shell",
            "reason": "test",
            "command_preview": "echo hi",
            "affected_paths": [],
        }
    )
    store.upsert_subagent_run(
        {
            "run_id": "sub_legacy",
            "parent_thread_id": "thr_legacy",
            "child_thread_id": "thr_legacy:sub_legacy",
            "name": "worker",
            "role": "worker",
            "profile": "explore",
            "goal": "work",
            "status": "running",
            "owner_pid": None,
        }
    )

    kernel = ServerKernel(
        store=store,
        archive=ArchiveStore(tmp_path / "sessions"),
        workspace_root=str(tmp_path),
    )

    thread_row = store.get_thread("thr_legacy")
    assert thread_row is not None
    assert thread_row["active_turn_id"] is None

    turn_row = store.get_turn("turn_legacy")
    assert turn_row is not None
    assert turn_row["status"] == "cancelled"

    events = store.events_since("thr_legacy", 0)
    cancelled_events = [e for e in events if e["event"] == "turn.cancelled"]
    assert len(cancelled_events) == 1
    assert cancelled_events[0]["payload"]["turn_id"] == "turn_legacy"
    assert cancelled_events[0]["payload"]["reason"] == "server_restarted"

    ap_row = store.get_approval("ap_legacy")
    assert ap_row is not None
    assert ap_row["status"] == "resolved"
    assert ap_row["decision"] == "cancelled"

    sub_row = store.get_subagent_run("sub_legacy")
    assert sub_row is not None
    assert sub_row["status"] == "cancelled"
    assert kernel.store is store


def test_startup_reconciles_dead_pid_but_keeps_live_foreign_pid(tmp_path):
    db_path = tmp_path / "state.sqlite"
    store = SessionStore(db_path)
    _seed_thread(store, str(tmp_path), "thr_dead")
    _seed_thread(store, str(tmp_path), "thr_live")

    store.create_turn(
        {
            "turn_id": "turn_dead",
            "thread_id": "thr_dead",
            "status": "running",
            "prompt": "dead pid turn",
            "owner_pid": 999_999_99,
        }
    )

    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(15)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=cflags,
    )
    try:
        store.create_turn(
            {
                "turn_id": "turn_live",
                "thread_id": "thr_live",
                "status": "running",
                "prompt": "live foreign process turn",
                "owner_pid": proc.pid,
            }
        )

        ServerKernel(
            store=store,
            archive=ArchiveStore(tmp_path / "sessions"),
            workspace_root=str(tmp_path),
        )

        dead_turn = store.get_turn("turn_dead")
        assert dead_turn is not None
        assert dead_turn["status"] == "cancelled"
        assert store.get_thread("thr_dead")["active_turn_id"] is None  # type: ignore[index]

        live_turn = store.get_turn("turn_live")
        assert live_turn is not None
        assert live_turn["status"] == "running"
        assert store.get_thread("thr_live")["active_turn_id"] == "turn_live"  # type: ignore[index]
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


async def test_kernel_aclose_finalizes_active_turn(tmp_path):
    store = SessionStore(tmp_path / "state.sqlite")
    archive = ArchiveStore(tmp_path / "sessions")
    started = asyncio.Event()

    async def slow_runner(**kwargs):
        started.set()
        await asyncio.sleep(30)
        return {"assistant_text": "never"}

    kernel = ServerKernel(
        store=store,
        archive=archive,
        agent_runner=slow_runner,
        workspace_root=str(tmp_path),
    )
    created = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(tmp_path), "bare": True, "approval_policy": "never"},
    )
    tid = created["thread_id"]
    turn_res = await kernel.handle_rpc("turn.start", {"thread_id": tid, "prompt": "long task"})
    turn_id = turn_res["turn_id"]
    await asyncio.wait_for(started.wait(), timeout=3.0)

    await kernel.aclose()

    st = kernel._require_thread(tid)
    assert st.active_turn_id is None
    assert store.get_thread(tid)["active_turn_id"] is None  # type: ignore[index]
    tr = store.get_turn(turn_id)
    assert tr is not None
    assert tr["status"] == "cancelled"
    events = store.events_since(tid, 0)
    cancelled = [e for e in events if e["event"] == "turn.cancelled"]
    assert len(cancelled) == 1
    assert cancelled[0]["payload"]["turn_id"] == turn_id
    assert cancelled[0]["payload"]["reason"] == "server_restarted"
