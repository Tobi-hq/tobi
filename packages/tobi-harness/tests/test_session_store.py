"""Tests for SessionStore: gapless seq_id, since_seq replay, PendingApproval CAS."""

from __future__ import annotations

from tobi_harness.stores.session_store import SessionStore


def _mk_store(tmp_path):
    return SessionStore(tmp_path / "state.sqlite")


def _mk_thread(store, tid="thr_1"):
    store.create_thread({"thread_id": tid, "workspace_root": "/tmp/ws", "title": "t"})
    return tid


def test_seq_gapless(tmp_path):
    store = _mk_store(tmp_path)
    tid = _mk_thread(store)
    seqs = [store.append_event(tid, "e", {"n": i}) for i in range(5)]
    assert seqs == [1, 2, 3, 4, 5]
    assert store.head_seq(tid) == 5


def test_events_since_replay(tmp_path):
    store = _mk_store(tmp_path)
    tid = _mk_thread(store)
    for i in range(6):
        store.append_event(tid, "e", {"n": i})
    ev = store.events_since(tid, 2)
    assert [e["seq_id"] for e in ev] == [3, 4, 5, 6]
    # duplicate-free
    assert len({e["seq_id"] for e in ev}) == len(ev)


def test_events_since_zero_gives_all(tmp_path):
    store = _mk_store(tmp_path)
    tid = _mk_thread(store)
    for i in range(3):
        store.append_event(tid, "e", {"n": i})
    assert len(store.events_since(tid, 0)) == 3


def test_next_seq_preview_does_not_consume(tmp_path):
    store = _mk_store(tmp_path)
    tid = _mk_thread(store)
    assert store.next_seq(tid) == 1
    store.append_event(tid, "e", {})
    assert store.next_seq(tid) == 2
    assert store.head_seq(tid) == 1


def test_pending_approval_first_writer_wins(tmp_path):
    store = _mk_store(tmp_path)
    tid = _mk_thread(store)
    store.create_approval(
        {"approval_id": "apr_1", "thread_id": tid, "turn_id": "turn_1", "tool_name": "shell"}
    )
    first = store.resolve_approval("apr_1", "allow_once", "client-a")
    assert first["accepted"] is True
    assert first["decision"] == "allow_once"

    second = store.resolve_approval("apr_1", "deny", "client-b")
    assert second["accepted"] is False
    assert second["already_resolved"] is True
    assert second["decision"] == "allow_once"


def test_list_pending_approvals(tmp_path):
    store = _mk_store(tmp_path)
    tid = _mk_thread(store)
    store.create_approval({"approval_id": "apr_1", "thread_id": tid})
    store.create_approval({"approval_id": "apr_2", "thread_id": tid})
    assert len(store.list_pending_approvals(tid)) == 2
    store.resolve_approval("apr_1", "deny")
    assert len(store.list_pending_approvals(tid)) == 1


def test_thread_persistence(tmp_path):
    store = _mk_store(tmp_path)
    tid = _mk_thread(store, "thr_x")
    store.update_thread(tid, horizon_step=7, title="renamed")
    row = store.get_thread(tid)
    assert row["horizon_step"] == 7
    assert row["title"] == "renamed"
    listed = store.list_threads()
    assert any(t["thread_id"] == "thr_x" for t in listed)
