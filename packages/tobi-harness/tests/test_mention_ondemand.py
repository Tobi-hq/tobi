"""Tests for Antigravity-style Smart Push/Pull @mentions and read_conversation tool."""

from __future__ import annotations

import asyncio

from tobi_core.types import TurnMeta

from tobi_harness.kernel import ServerKernel
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def _make_kernel(tmp_path) -> ServerKernel:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    return ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "sessions"),
        workspace_root=str(ws),
    )


async def test_conversation_mention_returns_pointer_and_read_conversation_pulls(tmp_path) -> None:
    kernel = _make_kernel(tmp_path)
    try:
        # Build a multi-turn prior conversation + Compacted segment summary + archived step.
        prior = await kernel.handle_rpc(
            "thread.create",
            {"workspace_root": str(tmp_path / "ws"), "title": "OAuth Debugging", "bare": True},
        )
        p_tid = prior["thread_id"]
        kernel._emit(
            p_tid,
            "turn.started",
            {"turn_id": "t1", "prompt": "Why does token refresh return 401?"},
        )
        kernel._emit(
            p_tid,
            "item.completed",
            {
                "turn_id": "t1",
                "item_id": "tc1",
                "kind": "tool_call",
                "status": "completed",
                "tool_name": "grep",
                "arguments": {"pattern": "refresh_token"},
                "result": {"ok": True, "output": "Found refresh_token bug in auth/jwt_refresh.py"},
            },
        )
        kernel._emit(
            p_tid,
            "item.completed",
            {
                "turn_id": "t1",
                "item_id": "asst1",
                "kind": "assistant_message",
                "status": "completed",
                "text": "The SECRET_NEEDLE_MARKER root cause is clock skew in verify_exp(). "
                + ("x" * 2000),
            },
        )
        kernel._emit(
            p_tid,
            "item.completed",
            {
                "turn_id": "t1",
                "item_id": "fold1",
                "kind": "folded_segment",
                "status": "completed",
                "segment": {
                    "id": "seg_1",
                    "goal": "Auth",
                    "summary": "Decided on OAuth2 PKCE + skew",
                },
            },
        )
        kernel._emit(p_tid, "turn.completed", {"turn_id": "t1"})
        kernel.archive.archive_step(
            p_tid,
            TurnMeta(
                step=3,
                commands=["pytest tests/test_auth.py"],
                returncodes=[1],
                tool_name="shell",
                ok=False,
            ),
            "ARCHIVE_FAILURE_TOKEN: AssertionError line 42",
        )

        # 1. mention.resolve(kind="conversation") returns lightweight pointer, NOT raw 2000-char body.
        res = await kernel.handle_rpc("mention.resolve", {"kind": "conversation", "ref": p_tid})
        assert res["metadata"]["resolution_mode"] == "pointer"
        assert res["metadata"]["turns"] == 1
        assert res["metadata"]["archived_steps"] == [3]
        assert "OAuth2 PKCE" in res["content"]
        assert "Turn 1" in res["content"]
        assert "read_conversation" in res["content"]
        assert "SECRET_NEEDLE_MARKER" not in res["content"]

        # 2. Current thread registry exposes read_conversation & paginated archive.
        cur = await kernel.handle_rpc(
            "thread.create",
            {"workspace_root": str(tmp_path / "ws"), "title": "Active Thread", "bare": True},
        )
        cur_tid = cur["thread_id"]
        reg = kernel.threads[cur_tid].registry

        r_outline = await reg.dispatch(
            "read_conversation", {"thread_id": p_tid, "action": "outline"}
        )
        assert r_outline.ok is True
        assert "Turn 1: Why does token refresh return 401?" in r_outline.output
        assert "OAuth2 PKCE" in r_outline.output

        r_search = await reg.dispatch(
            "read_conversation",
            {"thread_id": p_tid, "action": "search", "query": "SECRET_NEEDLE_MARKER"},
        )
        assert r_search.ok is True
        assert "[Turn 1 assistant#1]" in r_search.output
        assert "SECRET_NEEDLE_MARKER" in r_search.output

        r_search_arch = await reg.dispatch(
            "read_conversation",
            {"thread_id": p_tid, "action": "search", "query": "ARCHIVE_FAILURE_TOKEN"},
        )
        assert r_search_arch.ok is True
        assert "[Archive step_3]" in r_search_arch.output

        r_read_turn = await reg.dispatch(
            "read_conversation",
            {
                "thread_id": p_tid,
                "action": "read",
                "start_turn": 1,
                "end_turn": 1,
                "max_chars": 600,
            },
        )
        assert r_read_turn.ok is True
        assert "SECRET_NEEDLE_MARKER" in r_read_turn.output
        assert "pass offset=" in r_read_turn.output

        r_read_step = await reg.dispatch(
            "read_conversation",
            {"thread_id": p_tid, "action": "read", "step_ids": [3]},
        )
        assert r_read_step.ok is True
        assert "ARCHIVE_FAILURE_TOKEN" in r_read_step.output
    finally:
        kernel.store.close()


async def test_file_dir_skill_rule_and_attachment_modes(tmp_path) -> None:
    kernel = _make_kernel(tmp_path)
    ws = tmp_path / "ws"
    (ws / "small.py").write_text("print('tiny')\n", encoding="utf-8")
    (ws / "large.py").write_text(
        "\n".join(f"line_{i} = {i}" for i in range(600)) + "\n", encoding="utf-8"
    )
    sub = ws / "pkg"
    sub.mkdir()
    for i in range(40):
        (sub / f"mod_{i:02d}.py").write_text(f"x = {i}\n", encoding="utf-8")
    (ws / ".tobi" / "rules").mkdir(parents=True, exist_ok=True)
    (ws / ".tobi" / "rules" / "r1.md").write_text("# Strict Rule\n", encoding="utf-8")
    sk_dir = ws / ".tobi" / "skills" / "big-skill"
    sk_dir.mkdir(parents=True, exist_ok=True)
    (sk_dir / "SKILL.md").write_text(
        "---\nname: big-skill\ndescription: Large guide.\n---\n" + ("word " * 2500),
        encoding="utf-8",
    )
    (sk_dir / "reference.md").write_text("# Ref\n", encoding="utf-8")

    try:
        cur = await kernel.handle_rpc("thread.create", {"workspace_root": str(ws), "bare": True})
        tid = cur["thread_id"]
        st = kernel.threads[tid]
        static_before = st.static_prefix
        digest_before = st.frozen_toolset_digest

        # Small file -> inline
        r_small = await kernel.handle_rpc(
            "mention.resolve", {"kind": "file", "ref": "small.py", "thread_id": tid}
        )
        assert r_small["metadata"]["resolution_mode"] == "inline"
        assert "print('tiny')" in r_small["content"]

        # Large file -> pointer card (unless inline=True)
        r_large = await kernel.handle_rpc(
            "mention.resolve", {"kind": "file", "ref": "large.py", "thread_id": tid}
        )
        assert r_large["metadata"]["resolution_mode"] == "pointer"
        assert r_large["metadata"]["total_lines"] == 600
        assert "read_file(" in r_large["content"]
        assert "line_500" not in r_large["content"]

        r_forced = await kernel.handle_rpc(
            "mention.resolve",
            {"kind": "file", "ref": "large.py", "thread_id": tid, "inline": True},
        )
        assert r_forced["metadata"]["resolution_mode"] == "inline"
        assert "line_100" in r_forced["content"]

        # Directory -> pointer card capped at 30 entries
        r_dir = await kernel.handle_rpc(
            "mention.resolve", {"kind": "file", "ref": "pkg", "thread_id": tid}
        )
        assert r_dir["metadata"]["resolution_mode"] == "pointer"
        assert r_dir["metadata"]["entries"] == 40
        assert "glob(" in r_dir["content"]

        # Large skill -> pointer with directory & sibling hint
        r_sk = await kernel.handle_rpc(
            "mention.resolve", {"kind": "skill", "ref": "big-skill", "thread_id": tid}
        )
        assert r_sk["metadata"]["resolution_mode"] == "pointer"
        assert "reference.md" in r_sk["content"]
        assert "Directory:" in r_sk["content"]

        # Rule -> inline
        r_rule = await kernel.handle_rpc(
            "mention.resolve", {"kind": "rule", "ref": ".tobi/rules/r1.md", "thread_id": tid}
        )
        assert r_rule["metadata"]["resolution_mode"] == "inline"
        assert "Strict Rule" in r_rule["content"]

        # turn.start keeps KV prefix & frozen toolset untouched while attaching mode="pointer"/"inline"
        captured: list[str] = []

        async def _capture(**kwargs):
            captured.append(str(kwargs.get("prompt") or ""))
            return {"assistant_text": "ok", "tool_calls": [], "usage": {}}

        kernel.agent_runner = _capture
        await kernel.handle_rpc(
            "turn.start",
            {
                "thread_id": tid,
                "prompt": "Check both",
                "attachments": [
                    {"kind": "file", "ref": "small.py"},
                    {"kind": "file", "ref": "large.py"},
                ],
            },
        )
        if st.active_task is not None:
            await asyncio.wait_for(st.active_task, timeout=3.0)
        assert len(captured) == 1
        assert 'mode="inline"' in captured[0]
        assert 'mode="pointer"' in captured[0]
        assert st.static_prefix == static_before
        assert st.frozen_toolset_digest == digest_before
    finally:
        kernel.store.close()
