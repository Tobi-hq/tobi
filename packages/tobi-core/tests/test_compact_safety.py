"""Safety & invariant tests for CompactContextEngine and ModelCapabilityProfile."""

from __future__ import annotations

import threading
import time

from tobi_core import (
    CompactConfig,
    CompactContextEngine,
    CompactionPlan,
    TurnMeta,
    get_profile,
)


def _assert_no_orphaned_tools(messages: list[dict]) -> None:
    """Every ``role == 'tool'`` message must belong to the immediately preceding assistant tool group."""
    active_ids: set[str] | None = None
    for idx, msg in enumerate(messages):
        role = msg.get("role")
        if role == "assistant":
            tcs = msg.get("tool_calls") or []
            blocks = [
                b
                for b in (msg.get("content_blocks") or [])
                if isinstance(b, dict) and b.get("type") == "tool_use"
            ]
            if tcs or blocks:
                ids: set[str] = set()
                for tc in tcs:
                    if isinstance(tc, dict) and tc.get("id"):
                        ids.add(str(tc["id"]))
                for blk in blocks:
                    if blk.get("id"):
                        ids.add(str(blk["id"]))
                active_ids = ids
            else:
                active_ids = None
        elif role == "tool":
            assert active_ids is not None, f"Orphaned tool message at index {idx}: {messages}"
            tc_id = msg.get("tool_call_id")
            if active_ids and tc_id:
                assert tc_id in active_ids, (
                    f"Tool message {tc_id!r} at index {idx} does not match preceding assistant "
                    f"tool_calls {active_ids!r}"
                )
        else:
            active_ids = None


def test_resegment_keeps_multi_tool_continuations_in_same_segment():
    """Multi-tool steps (even when tool 2 errors or max_segment_steps=1) stay grouped."""
    cfg = CompactConfig(max_segment_steps=1, keep_recent_turns=0)
    eng = CompactContextEngine(config=cfg)
    eng.append_turn(
        {
            "messages": [
                {"role": "user", "content": "read two files"},
                {
                    "role": "assistant",
                    "content": "reading both",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": "{}"},
                        },
                        {
                            "id": "c2",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": "{}"},
                        },
                    ],
                },
                {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": "ok"},
            ]
        },
        TurnMeta(step=1, tool_name="read_file", ok=True, has_error=False, raw_chars=100),
    )
    eng.append_turn(
        {
            "messages": [
                {"role": "tool", "tool_call_id": "c2", "name": "read_file", "content": "not found"},
            ]
        },
        TurnMeta(step=2, tool_name="read_file", ok=False, has_error=True, raw_chars=100),
    )
    eng.append_turn(
        {
            "messages": [
                {"role": "user", "content": "try another file"},
                {"role": "assistant", "content": "sure"},
            ]
        },
        TurnMeta(step=3, tool_name=None, ok=True, raw_chars=50),
    )

    segs = eng.segments()
    assert len(segs) == 2
    assert segs[0].start_step == 1 and segs[0].end_step == 2
    assert segs[1].start_step == 3 and segs[1].end_step == 3

    eng.commit_fold(CompactionPlan(action="COMPACT", segments=[segs[0].id]))
    rendered = eng.render()
    _assert_no_orphaned_tools(rendered)
    assert rendered[0].get("_compacted_of") == segs[0].id
    assert len(rendered) == 3  # compacted seg_01 + user + assistant


def test_render_absorbs_orphaned_tool_results_after_compacted_block():
    """Even if a folded segment cuts before a trailing tool result, render() never emits an orphan."""
    eng = CompactContextEngine(config=CompactConfig(max_segment_steps=1))
    eng.append_turn(
        {
            "messages": [
                {"role": "user", "content": "start"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": "{}"},
                        },
                        {
                            "id": "c2",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": "{}"},
                        },
                    ],
                },
                {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": "res1"},
            ]
        },
        TurnMeta(step=1, tool_name="read_file", ok=True, raw_chars=100),
    )
    # Fold seg_01 BEFORE step 2 arrives, forcing step 2 into seg_02 while its assistant is in seg_01.
    seg1 = eng.segments()[0]
    eng.commit_fold(CompactionPlan(action="COMPACT", segments=[seg1.id]))
    horizon_before = eng.horizon_step

    eng.append_turn(
        {
            "messages": [
                {"role": "tool", "tool_call_id": "c2", "name": "read_file", "content": "late res2"},
                {"role": "user", "content": "next question"},
            ]
        },
        TurnMeta(step=2, tool_name="read_file", ok=True, raw_chars=100),
    )

    rendered = eng.render()
    _assert_no_orphaned_tools(rendered)
    assert all(m.get("role") != "tool" for m in rendered)
    assert rendered[0].get("_compacted_of") == seg1.id
    assert rendered[1]["role"] == "user"
    assert rendered[1]["content"] == "next question"
    # Canonical ledger remains untouched and horizon_step stayed monotonic.
    assert len(eng.ledger) == 5
    assert eng.horizon_step >= horizon_before


def test_render_keeps_tool_results_attached_when_assistant_is_unfolded():
    """If an assistant is unfolded (pinned) and a subsequent segment is folded, keep its tools paired."""
    eng = CompactContextEngine(config=CompactConfig(max_segment_steps=2))
    eng.append_turn(
        {
            "messages": [
                {"role": "user", "content": "run"},
                {
                    "role": "assistant",
                    "content": "calling",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "grep", "arguments": "{}"},
                        },
                        {
                            "id": "c2",
                            "type": "function",
                            "function": {"name": "glob", "arguments": "{}"},
                        },
                    ],
                },
                {"role": "tool", "tool_call_id": "c1", "name": "grep", "content": "hit1"},
            ]
        },
        TurnMeta(step=1, tool_name="grep", ok=True, raw_chars=80),
    )
    # Step 2 mixes tool(c2) and a follow-up user message so it starts a new segment under max_segment_steps=1.
    eng.config.max_segment_steps = 1
    eng.append_turn(
        {
            "messages": [
                {"role": "tool", "tool_call_id": "c2", "name": "glob", "content": "hit2"},
                {"role": "user", "content": "follow-up work"},
            ]
        },
        TurnMeta(step=2, tool_name="glob", ok=True, raw_chars=80),
    )
    segs = eng.segments()
    assert len(segs) == 2
    eng.set_pinned(segs[0].id, True)
    eng.commit_fold(CompactionPlan(action="COMPACT", segments=[segs[1].id]))

    rendered = eng.render()
    _assert_no_orphaned_tools(rendered)
    # Both tool results c1 and c2 remain paired with the unfolded assistant.
    tool_ids = [m.get("tool_call_id") for m in rendered if m.get("role") == "tool"]
    assert tool_ids == ["c1", "c2"]
    # And the non-tool portion of seg_02 still compacted cleanly afterwards.
    assert rendered[-1].get("_compacted_of") == segs[1].id


def test_compacted_block_strips_anthropic_content_blocks_and_tool_metadata():
    """Compacting an assistant message with Anthropic tool_use content_blocks must strip them."""
    eng = CompactContextEngine(config=CompactConfig(max_segment_steps=2))
    eng.append_turn(
        {
            "messages": [
                {
                    "role": "assistant",
                    "content": "thinking...",
                    "reasoning_content": "secret thought",
                    "content_blocks": [
                        {"type": "thinking", "thinking": "secret thought", "signature": "sig1"},
                        {
                            "type": "tool_use",
                            "id": "tu_1",
                            "name": "read_file",
                            "input": {"path": "a.py"},
                        },
                    ],
                    "tool_calls": [
                        {
                            "id": "tu_1",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": "{}"},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "tu_1", "name": "read_file", "content": "code"},
            ]
        },
        TurnMeta(step=1, tool_name="read_file", ok=True, raw_chars=120),
    )
    seg = eng.segments()[0]
    eng.commit_fold(CompactionPlan(action="COMPACT", segments=[seg.id]))
    rendered = eng.render()
    _assert_no_orphaned_tools(rendered)
    assert len(rendered) == 1
    msg = rendered[0]
    assert msg["role"] == "user"
    assert "content_blocks" not in msg
    assert "tool_calls" not in msg
    assert "tool_call_id" not in msg
    assert "reasoning_content" not in msg
    assert msg["content"].startswith("[Compacted:")


def test_rendered_horizon_index_exact_with_multi_tool_and_pinned_segments():
    """rendered_horizon_index() returns actual rendered list index, not horizon_step - 1."""
    cfg = CompactConfig(max_segment_steps=2, keep_recent_turns=1)
    eng = CompactContextEngine(config=cfg)
    assert eng.rendered_horizon_index() is None

    # seg_01: steps 1-2 with multiple messages per step
    eng.append_turn(
        {
            "messages": [
                {"role": "user", "content": "step 1"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": "{}"},
                        },
                        {
                            "id": "c2",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": "{}"},
                        },
                    ],
                },
                {"role": "tool", "tool_call_id": "c1", "content": "a"},
            ]
        },
        TurnMeta(step=1, tool_name="read_file", ok=True, raw_chars=100),
    )
    eng.append_turn(
        {"messages": [{"role": "tool", "tool_call_id": "c2", "content": "b"}]},
        TurnMeta(step=2, tool_name="read_file", ok=True, raw_chars=100),
    )
    # seg_02: steps 3-4 (will be pinned)
    eng.append_turn(
        {
            "messages": [
                {"role": "user", "content": "pin1"},
                {"role": "assistant", "content": "pin1-a"},
            ]
        },
        TurnMeta(step=3, tool_name=None, ok=True, raw_chars=100),
    )
    eng.append_turn(
        {"messages": [{"role": "user", "content": "pin2"}]},
        TurnMeta(step=4, tool_name=None, ok=True, raw_chars=100),
    )
    # seg_03: steps 5-6 (will be folded)
    eng.append_turn(
        {"messages": [{"role": "user", "content": "fold5"}]},
        TurnMeta(step=5, tool_name=None, ok=True, raw_chars=100),
    )
    eng.append_turn(
        {"messages": [{"role": "user", "content": "fold6"}]},
        TurnMeta(step=6, tool_name=None, ok=True, raw_chars=100),
    )
    # seg_04: step 7 (recent unfolded)
    eng.append_turn(
        {"messages": [{"role": "user", "content": "recent7"}]},
        TurnMeta(step=7, tool_name=None, ok=True, raw_chars=100),
    )

    assert eng.rendered_horizon_index() is None

    # Fold seg_01 only -> horizon_step becomes 2, but compacted block is at rendered[0]!
    eng.commit_fold(CompactionPlan(action="COMPACT", segments=["seg_01"]))
    assert eng.horizon_step == 2
    rendered1 = eng.render()
    idx1 = eng.rendered_horizon_index()
    assert idx1 == 0
    assert rendered1[idx1]["_compacted_of"] == "seg_01"

    # Pin seg_02 (3 messages at indices 1, 2, 3) and fold seg_03 -> compacted seg_03 is at index 4!
    eng.set_pinned("seg_02", True)
    eng.commit_fold(CompactionPlan(action="COMPACT", segments=["seg_03"]))
    assert eng.horizon_step == 6
    rendered2 = eng.render()
    idx2 = eng.rendered_horizon_index()
    assert idx2 == 4
    assert rendered2[idx2]["_compacted_of"] == "seg_03"
    assert rendered2[idx2 + 1]["content"] == "recent7"


def test_rendered_horizon_index_rehydrated_without_folded_segments():
    """Restoring _horizon_step during rehydration still yields a valid in-bounds rendered index."""
    eng = CompactContextEngine()
    eng.append_turn(
        {"messages": [{"role": "user", "content": "u1"}, {"role": "assistant", "content": "a1"}]},
        TurnMeta(step=1, raw_chars=20),
    )
    eng.append_turn(
        {"messages": [{"role": "user", "content": "u2"}]},
        TurnMeta(step=2, raw_chars=20),
    )
    eng._horizon_step = 1
    assert eng.rendered_horizon_index() == 1  # last message of step 1 is index 1


def test_commit_fold_thread_safe_while_summarize_blocks():
    """Concurrent render()/segments() calls succeed while summarize_fn runs in a worker thread."""
    started = threading.Event()
    release = threading.Event()

    def slow_summarize(messages, max_tokens, timeout_s):
        started.set()
        release.wait(timeout=2.0)
        return "Threaded summary", {"prompt_tokens": 10, "cached_tokens": 8, "completion_tokens": 4}

    eng = CompactContextEngine(
        config=CompactConfig(max_segment_steps=1, keep_recent_turns=0),
        summarize_fn=slow_summarize,
    )
    eng.append_turn(
        {"messages": [{"role": "user", "content": "m1"}]}, TurnMeta(step=1, raw_chars=50)
    )
    eng.append_turn(
        {"messages": [{"role": "user", "content": "m2"}]}, TurnMeta(step=2, raw_chars=50)
    )

    worker = threading.Thread(
        target=lambda: eng.commit_fold(CompactionPlan(action="COMPACT", segments=["seg_01"]))
    )
    worker.start()
    assert started.wait(timeout=2.0)

    # Main thread must be able to read render() and segments() without deadlocking!
    t0 = time.perf_counter()
    snap_msgs = eng.render()
    snap_segs = eng.segments()
    assert (time.perf_counter() - t0) < 0.5
    assert len(snap_msgs) == 2
    assert len(snap_segs) == 2

    release.set()
    worker.join(timeout=2.0)
    assert not worker.is_alive()
    assert eng.horizon_step == 1
    assert eng.rendered_horizon_index() == 0


def test_profiles_clean_and_sensible_defaults():
    for name in ("frontier-cloud", "midtier-fast", "local-vllm"):
        prof = get_profile(name)
        assert prof.context_window >= 32_768
        assert 0.0 < prof.compact_trigger_ratio <= 1.0
    mid = get_profile("midtier-fast")
    assert not hasattr(mid, "dedup_repeated_reads")


def test_render_synthesizes_missing_tool_results_after_hard_crash_without_mutating_ledger():
    """Simulated hard crash leaving unmatched assistant.tool_calls is repaired in render() only."""
    eng = CompactContextEngine()
    eng.append_turn(
        {
            "messages": [
                {"role": "user", "content": "inspect files"},
                {
                    "role": "assistant",
                    "content": "running tools",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": "{}"},
                        },
                        {
                            "id": "c2",
                            "type": "function",
                            "function": {"name": "apply_patch", "arguments": "{}"},
                        },
                        {
                            "id": "c3",
                            "type": "function",
                            "function": {"name": "shell", "arguments": "{}"},
                        },
                    ],
                },
                {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": "ok"},
            ]
        },
        TurnMeta(step=1, tool_name="read_file", ok=True, raw_chars=60),
    )
    # Process crashed before c2 and c3 recorded results; user sends a new turn after restart.
    eng.append_turn(
        {"messages": [{"role": "user", "content": "please continue"}]},
        TurnMeta(step=2, tool_name=None, ok=True, raw_chars=20),
    )
    ledger_snapshot = [dict(m) for m in eng.ledger]

    rendered = eng.render()
    _assert_no_orphaned_tools(rendered)
    # Canonical ledger MUST remain completely unmutated.
    assert eng.ledger == ledger_snapshot
    assert len(eng.ledger) == 4

    # Rendered view injects synthetic tool messages for c2 and c3 before the next user message.
    assert len(rendered) == 6
    assert [m.get("role") for m in rendered] == [
        "user",
        "assistant",
        "tool",
        "tool",
        "tool",
        "user",
    ]
    assert [m.get("tool_call_id") for m in rendered[2:5]] == ["c1", "c2", "c3"]
    assert rendered[3]["name"] == "apply_patch"
    assert rendered[3]["content"] == "[Interrupted before tool result was recorded]"
    assert rendered[4]["name"] == "shell"
    assert rendered[4]["content"] == "[Interrupted before tool result was recorded]"
    assert rendered[5]["content"] == "please continue"


def test_render_synthesizes_tail_crash_and_dedups_anthropic_content_blocks():
    """Tail assistant with both tool_calls & Anthropic tool_use blocks gets exactly one synthetic tool."""
    eng = CompactContextEngine()
    eng.append_turn(
        {
            "messages": [
                {"role": "user", "content": "check"},
                {
                    "role": "assistant",
                    "content": "checking",
                    "content_blocks": [
                        {
                            "type": "tool_use",
                            "id": "tu_1",
                            "name": "grep",
                            "input": {"pattern": "foo"},
                        }
                    ],
                    "tool_calls": [
                        {
                            "id": "tu_1",
                            "type": "function",
                            "function": {"name": "grep", "arguments": '{"pattern": "foo"}'},
                        }
                    ],
                },
            ]
        },
        TurnMeta(step=1, tool_name="grep", ok=False, has_error=True, raw_chars=40),
    )

    rendered = eng.render()
    _assert_no_orphaned_tools(rendered)
    assert len(eng.ledger) == 2
    assert len(rendered) == 3
    assert rendered[2] == {
        "role": "tool",
        "tool_call_id": "tu_1",
        "name": "grep",
        "content": "[Interrupted before tool result was recorded]",
    }
