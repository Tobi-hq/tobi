"""Tests for interactive ``ask_user_question`` tool, ``question.resolve`` RPC, and headless fallbacks."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from tobi_harness.kernel import ServerKernel
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def _make_kernel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ServerKernel, Path]:
    home = tmp_path / "home"
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("TOBI_HOME", str(home))
    k = ServerKernel(
        store=SessionStore(home / "sessions.sqlite"),
        archive=ArchiveStore(home / "sessions"),
        workspace_root=str(ws),
    )
    return k, ws


async def test_ask_user_question_interactive_resolution_and_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, ws = _make_kernel(tmp_path, monkeypatch)
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(ws), "plan_mode": True})
    tid = tc["thread_id"]
    st = k._require_thread(tid)

    events: list[dict] = []
    unsub = k.subscribe(tid, events.append)

    ask_task = asyncio.create_task(
        k._execute_tool(
            st,
            "turn_q1",
            "ask_user_question",
            {
                "title": "Architecture choices",
                "questions": [
                    {
                        "id": "mode",
                        "header": "Workflow",
                        "question": "How should we proceed?",
                        "options": [
                            {
                                "label": "Key decision check (Recommended)",
                                "description": "Fast & aligned",
                            },
                            {"label": "Full autonomy", "description": "Minimize prompts"},
                        ],
                        "multi_select": False,
                    },
                    {
                        "id": "areas",
                        "header": "Focus",
                        "question": "Which areas need extra checks?",
                        "options": [
                            {"label": "Backend"},
                            {"label": "Desktop UI"},
                        ],
                        "multi_select": True,
                        "allow_other": True,
                    },
                ],
            },
        )
    )

    for _ in range(50):
        await asyncio.sleep(0.01)
        if st.pending_question is not None:
            break

    assert st.pending_question is not None
    qid = st.pending_question["question_id"]
    assert len(st.pending_question["questions"]) == 2

    # Reconnecting clients receive pending_question in thread.attach snapshot
    snap = await k.handle_rpc("thread.attach", {"thread_id": tid})
    assert snap["pending_question"]["question_id"] == qid

    # First writer resolves
    res1 = await k.handle_rpc(
        "question.resolve",
        {
            "thread_id": tid,
            "question_id": qid,
            "client_id": "desktop-1",
            "answers": [
                {"id": "mode", "selected": ["Key decision check (Recommended)"]},
                {"id": "areas", "selected": ["Backend"], "other_text": "Windows PowerShell rules"},
            ],
        },
    )
    assert res1["accepted"] is True

    # Duplicate/racing writer gets accepted=False (first-writer-wins)
    res2 = await k.handle_rpc(
        "question.resolve",
        {"thread_id": tid, "question_id": qid, "cancelled": True, "client_id": "cli-2"},
    )
    assert res2["accepted"] is False

    tool_out = await ask_task
    unsub()

    assert tool_out.ok is True
    parsed = json.loads(tool_out.output)
    assert parsed["cancelled"] is False
    assert parsed["summary"]["mode"] == "Key decision check (Recommended)"
    assert "Windows PowerShell rules" in str(parsed["summary"]["areas"])
    assert st.pending_question is None
    ev_names = [e["event"] for e in events]
    assert "question.requested" in ev_names
    assert "question.resolved" in ev_names


async def test_ask_user_question_cancel_and_turn_cancel_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, ws = _make_kernel(tmp_path, monkeypatch)
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(ws)})
    tid = tc["thread_id"]
    st = k._require_thread(tid)

    # User skips prompt
    t1 = asyncio.create_task(
        k._execute_tool(
            st,
            "turn_c1",
            "ask_user_question",
            {"questions": [{"question": "Pick a cache TTL?", "options": [{"label": "5m"}]}]},
        )
    )
    for _ in range(50):
        await asyncio.sleep(0.01)
        if st.pending_question is not None:
            break
    qid = st.pending_question["question_id"]
    await k.handle_rpc(
        "question.resolve", {"thread_id": tid, "question_id": qid, "cancelled": True}
    )
    out1 = await t1
    assert out1.ok is False
    assert json.loads(out1.output)["cancelled"] is True

    # turn.cancel cleans up pending_question and cancels suspended future
    t2 = asyncio.create_task(
        k._execute_tool(
            st,
            "turn_c2",
            "ask_user_question",
            {"questions": [{"question": "Need confirmation?"}]},
        )
    )
    for _ in range(50):
        await asyncio.sleep(0.01)
        if st.pending_question is not None:
            break
    assert st.pending_question is not None
    await k.handle_rpc("turn.cancel", {"thread_id": tid, "turn_id": "turn_c2"})
    assert st.pending_question is None
    assert st.pending_question_futures == {}
    with pytest.raises(asyncio.CancelledError):
        await t2


async def test_ask_user_question_non_interactive_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, ws = _make_kernel(tmp_path, monkeypatch)
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(ws), "non_interactive": True})
    st = k._require_thread(tc["thread_id"])
    res = await k._execute_tool(
        st,
        "turn_ni",
        "ask_user_question",
        {"questions": [{"question": "Deploy target?"}]},
    )
    assert res.ok is False
    payload = json.loads(res.output)
    assert payload["reason"] == "non_interactive_session"
    assert st.pending_question is None


async def test_ask_user_question_works_on_forked_thread_with_parent_thread_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, ws = _make_kernel(tmp_path, monkeypatch)
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(ws)})
    parent_tid = tc["thread_id"]
    fork_res = await k.handle_rpc("thread.fork", {"thread_id": parent_tid})
    fork_tid = fork_res["thread_id"]
    fork_st = k._require_thread(fork_tid)
    assert fork_st.parent_thread_id == parent_tid
    assert fork_st.subagent_run_id is None

    events: list[dict] = []
    unsub = k.subscribe(fork_tid, events.append)
    ask_task = asyncio.create_task(
        k._execute_tool(
            fork_st,
            "turn_fork_q1",
            "ask_user_question",
            {
                "questions": [
                    {
                        "id": "choice",
                        "question": "Which option on fork?",
                        "options": [{"label": "Option A"}, {"label": "Option B"}],
                    }
                ]
            },
        )
    )
    for _ in range(50):
        await asyncio.sleep(0.01)
        if fork_st.pending_question is not None:
            break
    assert fork_st.pending_question is not None
    qid = fork_st.pending_question["question_id"]

    resolved = await k.handle_rpc(
        "question.resolve",
        {
            "thread_id": fork_tid,
            "question_id": qid,
            "client_id": "desktop-fork",
            "answers": [{"id": "choice", "selected": ["Option B"]}],
        },
    )
    assert resolved["accepted"] is True
    out = await ask_task
    unsub()

    assert out.ok is True
    parsed = json.loads(out.output)
    assert parsed["cancelled"] is False
    assert parsed["summary"]["choice"] == "Option B"
    assert any(e["event"] == "question.requested" for e in events)

    # Reloaded threads also retain plan_handler and allow interactive prompting.
    reload_res = await k.handle_rpc("thread.reload", {"thread_id": parent_tid})
    reload_tid = reload_res["thread_id"]
    reload_st = k._require_thread(reload_tid)
    assert reload_st.parent_thread_id == parent_tid
    assert reload_st.registry.plan_handler is k
    assert fork_st.registry.plan_handler is k


async def test_ask_user_question_blocked_on_subagent_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, ws = _make_kernel(tmp_path, monkeypatch)
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(ws)})
    st = k._require_thread(tc["thread_id"])
    st.parent_thread_id = "thr_parent"
    st.subagent_run_id = "sub_test_1"

    res = await k._execute_tool(
        st,
        "turn_sub_q1",
        "ask_user_question",
        {"questions": [{"question": "Should subagent ask?"}]},
    )
    assert res.ok is False
    payload = json.loads(res.output)
    assert payload["reason"] == "non_interactive_session"
    assert st.pending_question is None


async def test_exit_plan_mode_interactive_on_forked_thread_and_auto_approved_for_subagent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, ws = _make_kernel(tmp_path, monkeypatch)
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(ws), "plan_mode": True})
    parent_tid = tc["thread_id"]
    fork_res = await k.handle_rpc("thread.fork", {"thread_id": parent_tid})
    fork_tid = fork_res["thread_id"]
    fork_st = k._require_thread(fork_tid)
    assert fork_st.plan_mode is True
    assert fork_st.parent_thread_id == parent_tid
    assert fork_st.subagent_run_id is None

    events: list[dict] = []
    unsub = k.subscribe(fork_tid, events.append)
    exit_task = asyncio.create_task(
        k._execute_tool(
            fork_st,
            "turn_fork_p1",
            "exit_plan_mode",
            {"title": "Fork Plan", "plan": "- Step 1"},
        )
    )
    for _ in range(50):
        await asyncio.sleep(0.01)
        if fork_st.pending_plan_approval is not None:
            break
    assert fork_st.pending_plan_approval is not None
    aid = fork_st.pending_plan_approval["approval_id"]
    assert any(e["event"] == "plan.approval_requested" for e in events)

    await k.handle_rpc(
        "plan.resolve",
        {"thread_id": fork_tid, "approval_id": aid, "decision": "approve"},
    )
    out = await exit_task
    unsub()
    assert out.ok is True
    assert fork_st.plan_mode is False

    # Subagent thread still auto-approves immediately without emitting plan.approval_requested.
    sub_tc = await k.handle_rpc("thread.create", {"workspace_root": str(ws), "plan_mode": True})
    sub_tid = sub_tc["thread_id"]
    sub_st = k._require_thread(sub_tid)
    sub_st.parent_thread_id = parent_tid
    sub_st.subagent_run_id = "sub_plan_1"

    sub_events: list[dict] = []
    sub_unsub = k.subscribe(sub_tid, sub_events.append)
    sub_out = await k._execute_tool(
        sub_st,
        "turn_sub_p1",
        "exit_plan_mode",
        {"title": "Subagent Plan", "plan": "- Step 1"},
    )
    sub_unsub()
    assert sub_out.ok is True
    assert sub_st.plan_mode is False
    assert sub_st.pending_plan_approval is None
    assert not any(e["event"] == "plan.approval_requested" for e in sub_events)
