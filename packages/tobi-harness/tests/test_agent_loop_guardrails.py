"""Guardrail & resilience tests for AgentLoop."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

import pytest
from tobi_core import CompactConfig, TurnMeta

from tobi_harness.providers import ProviderRequest, ProviderResponse, ToolCallRequest
from tobi_harness.runtime.agent_loop import AgentLoop


class _OverflowError(RuntimeError):
    def __init__(self, msg: str = "context length exceeded") -> None:
        super().__init__(msg)
        self.kind = "context_overflow"


@dataclass
class _MalformedToolCall:
    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    thought_signature: str | None = None
    raw_arguments: str | None = None
    parse_error: str | None = None


@dataclass
class _RichResponse:
    text: str = ""
    tool_calls: list[Any] = field(default_factory=list)
    reasoning_content: str | None = None
    content_blocks: list[dict[str, Any]] = field(default_factory=list)
    prompt_tokens: int = 50
    cached_tokens: int = 0
    uncached_tokens: int = 50
    cache_write_tokens: int = 0
    completion_tokens: int = 10
    stop_reason: str | None = None
    truncated: bool = False
    raw: dict[str, Any] = field(default_factory=dict)


async def test_compaction_runs_in_worker_thread_without_blocking_event_loop(kernel, workspace):
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(res["thread_id"])
    st.engine.config = CompactConfig(
        context_budget=100,
        compact_trigger_ratio=0.4,
        keep_recent_turns=0,
        max_segment_steps=1,
    )
    # Pre-seed an older segment so compaction will trigger on the turn.
    st.engine.append_turn(
        {"messages": [{"role": "user", "content": "x" * 300}]},
        TurnMeta(step=1, raw_chars=300, ok=True),
    )

    summarize_called = False

    def blocking_summarize(messages, max_tokens, timeout_s):
        nonlocal summarize_called
        summarize_called = True
        time.sleep(0.18)
        return "Non-blocking summary", {
            "prompt_tokens": 50,
            "cached_tokens": 40,
            "completion_tokens": 10,
        }

    st.engine.summarize_fn = blocking_summarize

    class _SimpleTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(
                text="done " + ("y" * 200), prompt_tokens=60, completion_tokens=20
            )

    ticks = 0
    stop_ticker = asyncio.Event()

    async def _ticker() -> None:
        nonlocal ticks
        while not stop_ticker.is_set():
            ticks += 1
            await asyncio.sleep(0.02)

    ticker_task = asyncio.create_task(_ticker())
    try:
        loop = AgentLoop(kernel=kernel, transport=_SimpleTransport(), model="test-model")
        await loop.run_turn(st, "turn_nonblock", "finish up", base_step=2)
    finally:
        stop_ticker.set()
        await ticker_task

    assert summarize_called is True
    # Event loop kept ticking freely during the 180ms blocking summarize_fn!
    assert ticks >= 4, f"Event loop was blocked during compaction (ticks={ticks})"
    assert st.engine.horizon_step >= 1


async def test_horizon_msg_idx_uses_exact_rendered_horizon_index(kernel, workspace):
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(res["thread_id"])
    st.engine.config = CompactConfig(max_segment_steps=4, keep_recent_turns=1)

    # Append 3 multi-tool steps into seg_01 so horizon_step == 3, while compacted block is at index 0.
    st.engine.append_turn(
        {
            "messages": [
                {"role": "user", "content": "q1"},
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
                {"role": "tool", "tool_call_id": "c1", "content": "r1"},
            ]
        },
        TurnMeta(step=1, tool_name="read_file", ok=True, raw_chars=100),
    )
    st.engine.append_turn(
        {"messages": [{"role": "tool", "tool_call_id": "c2", "content": "r2"}]},
        TurnMeta(step=2, tool_name="read_file", ok=True, raw_chars=100),
    )
    st.engine.append_turn(
        {"messages": [{"role": "user", "content": "q2"}, {"role": "assistant", "content": "a2"}]},
        TurnMeta(step=3, ok=True, raw_chars=100),
    )
    st.engine.compact()
    assert st.engine.horizon_step == 3
    assert st.engine.rendered_horizon_index() == 0

    seen_reqs: list[ProviderRequest] = []

    class _CaptureTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            seen_reqs.append(req)
            return ProviderResponse(text="ok", prompt_tokens=30, completion_tokens=5)

    loop = AgentLoop(kernel=kernel, transport=_CaptureTransport(), model="claude-sonnet-4-5")
    await loop.run_turn(st, "turn_horizon", "next step", base_step=4)

    assert len(seen_reqs) == 1
    assert seen_reqs[0].horizon_msg_idx == 0


async def test_malformed_tool_args_never_executes_tool_and_guides_retry(
    kernel, workspace, monkeypatch
):
    (workspace / "notes.txt").write_text("real content\n", encoding="utf-8")
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(res["thread_id"])

    executed_calls: list[tuple[str, dict]] = []
    orig_exec = kernel._execute_tool

    async def spy_exec(state, turn_id, name, args):
        executed_calls.append((name, dict(args)))
        return await orig_exec(state, turn_id, name, args)

    monkeypatch.setattr(kernel, "_execute_tool", spy_exec)

    reqs: list[ProviderRequest] = []

    class _RetryTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> Any:
            reqs.append(req)
            if len(reqs) == 1:
                return _RichResponse(
                    text="Let me read notes.txt",
                    tool_calls=[
                        _MalformedToolCall(
                            id="tc_bad",
                            name="read_file",
                            arguments={},
                            raw_arguments='{"path": "notes.txt',
                            parse_error="Unterminated string starting at: line 1 column 10",
                        )
                    ],
                )
            if len(reqs) == 2:
                tool_msgs = [m for m in req.messages if m.get("role") == "tool"]
                assert len(tool_msgs) == 1
                assert "Unterminated string" in tool_msgs[0]["content"]
                assert '{"path": "notes.txt' in tool_msgs[0]["content"]
                return ProviderResponse(
                    text="Retrying with valid JSON",
                    tool_calls=[
                        ToolCallRequest(
                            id="tc_ok", name="read_file", arguments={"path": "notes.txt"}
                        )
                    ],
                )
            return ProviderResponse(text="Got real content.")

    events: list[dict] = []
    kernel.subscribe(st.thread_id, events.append)
    loop = AgentLoop(kernel=kernel, transport=_RetryTransport(), model="test-model")
    await loop.run_turn(st, "turn_bad_args", "Read notes.txt", base_step=1)

    # First malformed call must NOT have executed; only the valid retry executed.
    assert executed_calls == [("read_file", {"path": "notes.txt"})]
    failed_items = [
        e["payload"]
        for e in events
        if e["event"] == "item.completed"
        and e["payload"].get("kind") == "tool_call"
        and e["payload"].get("status") == "failed"
    ]
    assert len(failed_items) == 1
    assert failed_items[0]["result"]["ok"] is False
    assert "Unterminated string" in failed_items[0]["result"]["error"]


async def test_truncated_malformed_tool_call_instructs_smaller_chunks(kernel, workspace):
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(res["thread_id"])
    reqs: list[ProviderRequest] = []

    class _TruncatedToolTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> Any:
            reqs.append(req)
            if len(reqs) == 1:
                return _RichResponse(
                    text="Applying big edit",
                    stop_reason="max_tokens",
                    truncated=True,
                    tool_calls=[
                        _MalformedToolCall(
                            id="tc_trunc",
                            name="apply_patch",
                            arguments={},
                            raw_arguments='{"path": "big.py", "patch": "+++ ...',
                            parse_error="Expecting ',' delimiter",
                        )
                    ],
                )
            return ProviderResponse(text="I will split the patch into smaller edits.")

    loop = AgentLoop(kernel=kernel, transport=_TruncatedToolTransport(), model="test-model")
    await loop.run_turn(st, "turn_trunc_tool", "Edit big.py", base_step=1)

    assert len(reqs) == 2
    tool_msgs = [m for m in reqs[1].messages if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert "max_tokens" in tool_msgs[0]["content"]
    assert "smaller" in tool_msgs[0]["content"].lower()


async def test_truncated_text_auto_continues_up_to_cap(kernel, workspace):
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(res["thread_id"])
    reqs: list[ProviderRequest] = []

    class _AlwaysTruncatedTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> Any:
            reqs.append(req)
            return _RichResponse(
                text=f"part {len(reqs)}",
                stop_reason="max_tokens",
                truncated=True,
            )

    events: list[dict] = []
    kernel.subscribe(st.thread_id, events.append)
    loop = AgentLoop(
        kernel=kernel,
        transport=_AlwaysTruncatedTransport(),
        model="test-model",
        max_steps=10,
        max_truncation_continuations=2,
    )
    await loop.run_turn(st, "turn_trunc_text", "Write a long doc", base_step=1)

    # 1 initial call + 2 automatic continuations = 3 calls total.
    assert len(reqs) == 3
    assert "Continue directly" in reqs[1].messages[-1]["content"]
    assert "Continue directly" in reqs[2].messages[-1]["content"]
    asst_items = [
        e["payload"]
        for e in events
        if e["event"] == "item.completed" and e["payload"].get("kind") == "assistant_message"
    ]
    # Final notice tells the user the output was truncated and they can reply 'continue'.
    assert any("continue" in item["text"].lower() and item.get("truncated") for item in asst_items)


async def test_context_overflow_triggers_emergency_compaction_and_retries(kernel, workspace):
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(res["thread_id"])
    st.engine.config = CompactConfig(max_segment_steps=1, keep_recent_turns=0)
    st.engine.append_turn(
        {"messages": [{"role": "user", "content": "old context " + ("a" * 400)}]},
        TurnMeta(step=1, raw_chars=420, ok=True),
    )
    st.engine.append_turn(
        {"messages": [{"role": "user", "content": "recent context"}]},
        TurnMeta(step=2, raw_chars=20, ok=True),
    )

    calls: list[ProviderRequest] = []

    class _OverflowOnceTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            calls.append(req)
            if len(calls) == 1:
                raise _OverflowError("prompt is too long")
            return ProviderResponse(text="Recovered after emergency compaction!")

    events: list[dict] = []
    kernel.subscribe(st.thread_id, events.append)
    loop = AgentLoop(kernel=kernel, transport=_OverflowOnceTransport(), model="test-model")
    await loop.run_turn(st, "turn_overflow", "continue", base_step=3)

    assert len(calls) == 2
    assert st.engine.horizon_step >= 1
    assert calls[1].horizon_msg_idx == st.engine.rendered_horizon_index()
    assert calls[1].horizon_msg_idx is not None
    assert calls[1].messages[calls[1].horizon_msg_idx].get("_compacted_of") is not None
    assert any(
        e["event"] == "item.completed" and e["payload"].get("kind") == "folded_segment"
        for e in events
    )
    assert any(
        e["event"] == "item.completed"
        and e["payload"].get("kind") == "assistant_message"
        and "Recovered" in e["payload"].get("text", "")
        for e in events
    )


async def test_context_overflow_respects_two_emergency_compactions_per_turn_cap(kernel, workspace):
    (workspace / "f.txt").write_text("ok\n", encoding="utf-8")
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(res["thread_id"])
    st.engine.config = CompactConfig(max_segment_steps=1, keep_recent_turns=1)
    st.engine.append_turn(
        {"messages": [{"role": "user", "content": "seg1 " + ("x" * 200)}]},
        TurnMeta(step=1, raw_chars=205, ok=True),
    )
    st.engine.append_turn(
        {"messages": [{"role": "user", "content": "seg2 " + ("y" * 200)}]},
        TurnMeta(step=2, raw_chars=205, ok=True),
    )

    call_n = 0

    class _ThreeOverflowsTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            nonlocal call_n
            call_n += 1
            # Overflow 1 (step 1) -> emergency compact #1 -> retry succeeds with tool call
            if call_n == 1:
                raise _OverflowError("overflow 1")
            if call_n == 2:
                return ProviderResponse(
                    text="step 1 ok",
                    tool_calls=[
                        ToolCallRequest(id="c1", name="read_file", arguments={"path": "f.txt"})
                    ],
                )
            # Overflow 2 (step 2) -> emergency compact #2 -> retry succeeds with tool call
            if call_n == 3:
                raise _OverflowError("overflow 2")
            if call_n == 4:
                return ProviderResponse(
                    text="step 2 ok",
                    tool_calls=[
                        ToolCallRequest(id="c2", name="read_file", arguments={"path": "f.txt"})
                    ],
                )
            # Overflow 3 (step 3) -> cap of 2 already hit -> must raise immediately!
            raise _OverflowError("overflow 3")

    loop = AgentLoop(kernel=kernel, transport=_ThreeOverflowsTransport(), model="test-model")
    with pytest.raises(_OverflowError, match="overflow 3"):
        await loop.run_turn(st, "turn_overflow_cap", "keep going", base_step=3)
    assert call_n == 5


async def test_context_overflow_surfaces_when_nothing_compactable_or_cap_hit(kernel, workspace):
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(res["thread_id"])

    class _AlwaysOverflowTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            raise _OverflowError("still too long")

    loop = AgentLoop(kernel=kernel, transport=_AlwaysOverflowTransport(), model="test-model")
    with pytest.raises(_OverflowError):
        await loop.run_turn(st, "turn_overflow_fail", "huge prompt", base_step=1)


async def test_repeat_failure_breaker_steers_at_3_and_breaks_at_5(kernel, workspace):
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(res["thread_id"])
    reqs: list[ProviderRequest] = []

    class _LoopingFailTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            reqs.append(req)
            return ProviderResponse(
                text=f"attempt {len(reqs)}",
                tool_calls=[
                    ToolCallRequest(
                        id=f"c_{len(reqs)}",
                        name="read_file",
                        arguments={"path": "does_not_exist.txt"},
                    )
                ],
            )

    events: list[dict] = []
    kernel.subscribe(st.thread_id, events.append)
    loop = AgentLoop(
        kernel=kernel, transport=_LoopingFailTransport(), model="test-model", max_steps=15
    )
    await loop.run_turn(st, "turn_loop_break", "Read missing file", base_step=1)

    # Must stop after 5 consecutive failures instead of burning all 15 steps.
    assert len(reqs) == 5
    # Attempt 4 (seeing attempt 3's tool result) must contain the Loop Guard steering note!
    tool_msgs_before_4 = [m for m in reqs[3].messages if m.get("role") == "tool"]
    assert any("[Loop Guard:" in m["content"] for m in tool_msgs_before_4)

    breaker_items = [
        e["payload"]
        for e in events
        if e["event"] == "item.completed"
        and e["payload"].get("kind") == "assistant_message"
        and e["payload"].get("loop_breaker") is True
    ]
    assert len(breaker_items) == 1
    assert "5 consecutive identical failures" in breaker_items[0]["text"]


async def test_repeat_failure_counter_resets_on_success(kernel, workspace):
    (workspace / "exists.txt").write_text("hello\n", encoding="utf-8")
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(res["thread_id"])
    step_n = 0

    class _ResetTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            nonlocal step_n
            step_n += 1
            if step_n in (1, 2, 4, 5):
                return ProviderResponse(
                    text="try missing",
                    tool_calls=[
                        ToolCallRequest(
                            id=f"c_{step_n}", name="read_file", arguments={"path": "missing.txt"}
                        )
                    ],
                )
            if step_n == 3:
                return ProviderResponse(
                    text="read real",
                    tool_calls=[
                        ToolCallRequest(
                            id=f"c_{step_n}", name="read_file", arguments={"path": "exists.txt"}
                        )
                    ],
                )
            return ProviderResponse(text="Finished cleanly.")

    loop = AgentLoop(kernel=kernel, transport=_ResetTransport(), model="test-model", max_steps=10)
    await loop.run_turn(st, "turn_reset", "Work", base_step=1)
    assert step_n == 6  # Breaker never falsely tripped because step 3 succeeded.


async def test_max_steps_performs_disable_tools_wrapup(kernel, workspace):
    (workspace / "a.txt").write_text("alpha\n", encoding="utf-8")
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(res["thread_id"])
    reqs: list[ProviderRequest] = []

    class _BusyTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            reqs.append(req)
            if req.disable_tools:
                return ProviderResponse(
                    text="Completed reading a.txt twice. Reply 'continue' for remaining edits.",
                    prompt_tokens=80,
                    completion_tokens=15,
                )
            return ProviderResponse(
                text=f"step {len(reqs)}",
                tool_calls=[
                    ToolCallRequest(
                        id=f"c_{len(reqs)}", name="read_file", arguments={"path": "a.txt"}
                    )
                ],
            )

    events: list[dict] = []
    kernel.subscribe(st.thread_id, events.append)
    loop = AgentLoop(kernel=kernel, transport=_BusyTransport(), model="test-model", max_steps=2)
    await loop.run_turn(st, "turn_max_steps", "Keep reading", base_step=1)

    # 2 tool steps + 1 wrap-up call with disable_tools=True.
    assert len(reqs) == 3
    assert reqs[0].disable_tools is False
    assert reqs[1].disable_tools is False
    assert reqs[2].disable_tools is True
    # Frozen toolset preserved on wrap-up for KV-prefix stability.
    assert reqs[2].tools == reqs[0].tools

    wrap_items = [
        e["payload"]
        for e in events
        if e["event"] == "item.completed"
        and e["payload"].get("kind") == "assistant_message"
        and e["payload"].get("max_steps_reached") is True
    ]
    assert len(wrap_items) == 1
    assert "continue" in wrap_items[0]["text"].lower()


async def test_max_steps_wrapup_fallback_on_provider_error(kernel, workspace):
    (workspace / "a.txt").write_text("alpha\n", encoding="utf-8")
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(res["thread_id"])

    class _FailWrapTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            if req.disable_tools:
                raise RuntimeError("wrap-up network hiccup")
            return ProviderResponse(
                text="step",
                tool_calls=[
                    ToolCallRequest(id="c1", name="read_file", arguments={"path": "a.txt"})
                ],
            )

    events: list[dict] = []
    kernel.subscribe(st.thread_id, events.append)
    loop = AgentLoop(kernel=kernel, transport=_FailWrapTransport(), model="test-model", max_steps=1)
    await loop.run_turn(st, "turn_wrap_fallback", "Go", base_step=1)

    wrap_items = [
        e["payload"]
        for e in events
        if e["event"] == "item.completed"
        and e["payload"].get("kind") == "assistant_message"
        and e["payload"].get("max_steps_reached") is True
    ]
    assert len(wrap_items) == 1
    assert "maximum step limit" in wrap_items[0]["text"].lower()


async def test_mid_batch_cancellation_appends_synthetic_cancelled_tools_and_next_turn_succeeds(
    kernel, workspace, monkeypatch
):
    (workspace / "a.txt").write_text("alpha\n", encoding="utf-8")
    (workspace / "b.txt").write_text("beta\n", encoding="utf-8")
    (workspace / "c.txt").write_text("gamma\n", encoding="utf-8")
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(res["thread_id"])

    orig_exec = kernel._execute_tool
    tool2_started = asyncio.Event()

    async def slow_on_second(state, turn_id, name, args):
        if args.get("path") == "b.txt":
            tool2_started.set()
            await asyncio.sleep(10.0)
        return await orig_exec(state, turn_id, name, args)

    monkeypatch.setattr(kernel, "_execute_tool", slow_on_second)

    reqs: list[ProviderRequest] = []

    class _ThreeToolsThenResumeTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            reqs.append(req)
            if len(reqs) == 1:
                return ProviderResponse(
                    text="Reading 3 files",
                    tool_calls=[
                        ToolCallRequest(id="c1", name="read_file", arguments={"path": "a.txt"}),
                        ToolCallRequest(id="c2", name="read_file", arguments={"path": "b.txt"}),
                        ToolCallRequest(id="c3", name="read_file", arguments={"path": "c.txt"}),
                    ],
                )
            return ProviderResponse(text="Resumed cleanly after cancellation.")

    events: list[dict] = []
    kernel.subscribe(st.thread_id, events.append)
    loop = AgentLoop(
        kernel=kernel,
        transport=_ThreeToolsThenResumeTransport(),
        model="test-model",
        max_parallel_tools=1,
    )
    task = asyncio.create_task(loop.run_turn(st, "turn_cancel_1", "Read 3 files", base_step=1))
    await asyncio.wait_for(tool2_started.wait(), timeout=2.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # Canonical ledger has assistant(tool_calls=[c1, c2, c3]) followed by all 3 tool results!
    tool_msgs = [m for m in st.engine.ledger if m.get("role") == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["c1", "c2", "c3"]
    assert "alpha" in tool_msgs[0]["content"]
    assert tool_msgs[1]["content"] == "[Cancelled before execution]"
    assert tool_msgs[2]["content"] == "[Cancelled before execution]"
    assert any(
        e["event"] == "item.completed"
        and e["payload"].get("kind") == "tool_call"
        and e["payload"].get("status") == "cancelled"
        for e in events
    )

    # Next turn on the same thread must see a completely valid paired message history and succeed!
    await loop.run_turn(st, "turn_cancel_2", "Continue now", base_step=st.turn_index + 1)
    assert len(reqs) == 2
    sent = reqs[1].messages
    assert [m.get("role") for m in sent] == ["user", "assistant", "tool", "tool", "tool", "user"]
    assert [m.get("tool_call_id") for m in sent[2:5]] == ["c1", "c2", "c3"]


async def test_first_tool_cancellation_and_exception_keep_ledger_paired(
    kernel, workspace, monkeypatch
):
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(res["thread_id"])

    async def boom_exec(state, turn_id, name, args):
        raise RuntimeError("tool backend crashed")

    monkeypatch.setattr(kernel, "_execute_tool", boom_exec)

    class _TwoToolsTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(
                text="Running 2 tools",
                tool_calls=[
                    ToolCallRequest(id="c1", name="read_file", arguments={"path": "a.txt"}),
                    ToolCallRequest(id="c2", name="read_file", arguments={"path": "b.txt"}),
                ],
            )

    loop = AgentLoop(kernel=kernel, transport=_TwoToolsTransport(), model="test-model")
    with pytest.raises(RuntimeError, match="tool backend crashed"):
        await loop.run_turn(st, "turn_crash", "Run tools", base_step=1)

    rendered = st.engine.render()
    assert [m.get("role") for m in rendered] == ["user", "assistant", "tool", "tool"]
    assert [m.get("tool_call_id") for m in rendered[2:4]] == ["c1", "c2"]
    assert all(m["content"] == "[Cancelled before execution]" for m in rendered[2:4])


def test_get_profile_supports_overrides_and_ignores_invalid():
    from tobi_core import get_profile

    fc = get_profile(
        "frontier-cloud",
        overrides={
            "context_window": 300_000,
            "compact_trigger_ratio": 0.8,
            "name": "should-not-override",
            "unknown_flag": True,
        },
    )
    assert fc.name == "frontier-cloud"
    assert fc.context_window == 300_000
    assert fc.compact_trigger_ratio == 0.8

    lv = get_profile(
        "local-vllm",
        overrides={"prefill": "<custom>", "context_window": 65_536, "compact_trigger_ratio": 1.5},
    )
    assert lv.prefill == "<custom>"
    assert lv.context_window == 65_536
    assert lv.compact_trigger_ratio == 0.60  # out-of-range ratio ignored


async def test_agent_loop_loads_config_toml_agent_overrides_and_explicit_precedence(
    kernel, workspace
):
    (workspace / "a.txt").write_text("alpha\n", encoding="utf-8")
    tobi_dir = workspace / ".tobi"
    tobi_dir.mkdir(exist_ok=True)
    (tobi_dir / "config.toml").write_text(
        "[agent]\n"
        "max_steps = 2\n"
        "max_tokens = 3333\n"
        "wrap_up_max_tokens = 777\n"
        "temperature = 0.65\n"
        "repeat_warn_threshold = 2\n"
        "repeat_break_threshold = 3\n"
        "max_truncation_continuations = 1\n"
        "max_emergency_compactions = 1\n",
        encoding="utf-8",
    )
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(res["thread_id"])

    reqs: list[ProviderRequest] = []

    class _CfgCaptureTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            reqs.append(req)
            if req.disable_tools:
                return ProviderResponse(text="Wrapped up.")
            return ProviderResponse(
                text="step",
                tool_calls=[
                    ToolCallRequest(
                        id=f"c{len(reqs)}", name="read_file", arguments={"path": "a.txt"}
                    )
                ],
            )

    loop = AgentLoop(kernel=kernel, transport=_CfgCaptureTransport(), model="test-model")
    await loop.run_turn(st, "turn_cfg_1", "Read", base_step=1)

    # 2 tool steps from config.toml [agent].max_steps + 1 wrap-up call
    assert len(reqs) == 3
    assert reqs[0].max_tokens == 3333
    assert reqs[0].temperature == 0.65
    assert reqs[2].disable_tools is True
    assert reqs[2].max_tokens == 777
    assert reqs[2].temperature == 0.65

    # Explicit __init__ arguments take precedence over config.toml
    explicit_reqs: list[ProviderRequest] = []

    class _OnceTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            explicit_reqs.append(req)
            return ProviderResponse(text="done")

    loop2 = AgentLoop(
        kernel=kernel,
        transport=_OnceTransport(),
        model="test-model",
        max_steps=5,
        max_tokens=1234,
        temperature=0.1,
    )
    await loop2.run_turn(st, "turn_cfg_2", "Finish", base_step=10)
    assert len(explicit_reqs) == 1
    assert explicit_reqs[0].max_tokens == 1234
    assert explicit_reqs[0].temperature == 0.1


async def test_agent_loop_respects_model_max_output_tokens_when_unset(kernel, workspace):
    tobi_dir = workspace / ".tobi"
    tobi_dir.mkdir(exist_ok=True)
    (tobi_dir / "config.toml").write_text(
        '[pricing."small-out-model"]\nmax_output_tokens = 2048\n',
        encoding="utf-8",
    )
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(res["thread_id"])
    reqs: list[ProviderRequest] = []

    class _CaptureTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            reqs.append(req)
            return ProviderResponse(text="ok")

    loop = AgentLoop(kernel=kernel, transport=_CaptureTransport(), model="small-out-model")
    await loop.run_turn(st, "turn_model_out", "Hello", base_step=1)
    assert len(reqs) == 1
    assert reqs[0].max_tokens == 2048


def test_resolve_agent_settings_max_output_tokens_policy(monkeypatch):
    from tobi_harness import providers as prov_mod
    from tobi_harness.runtime.agent_loop_helpers import resolve_agent_settings

    # 1. Explicit user override (65536) is honored directly.
    monkeypatch.setattr(
        prov_mod,
        "resolve_model_limits",
        lambda *a, **kw: {
            "max_output_tokens": 65536,
            "user_override_limits": {"max_output_tokens": 65536},
        },
    )
    assert resolve_agent_settings(None, model="custom-model")["max_tokens"] == 65536

    # 2. Provider-synced large limit (384000) is reused directly without hidden capping.
    monkeypatch.setattr(
        prov_mod,
        "resolve_model_limits",
        lambda *a, **kw: {
            "max_output_tokens": 384000,
            "user_override_limits": None,
        },
    )
    assert resolve_agent_settings(None, model="large-synced-model")["max_tokens"] == 384000

    # 3. Synced smaller limit (4096) passes through untouched.
    monkeypatch.setattr(
        prov_mod,
        "resolve_model_limits",
        lambda *a, **kw: {
            "max_output_tokens": 4096,
            "user_override_limits": None,
        },
    )
    assert resolve_agent_settings(None, model="small-synced-model")["max_tokens"] == 4096

    # 4. Unknown model (None) falls back to DEFAULT_MAX_TOKENS (16384).
    monkeypatch.setattr(
        prov_mod,
        "resolve_model_limits",
        lambda *a, **kw: {
            "max_output_tokens": None,
            "user_override_limits": None,
        },
    )
    assert resolve_agent_settings(None, model="unknown-model")["max_tokens"] == 16384


async def test_subagent_loads_config_toml_agent_subagents_overrides(kernel, workspace, monkeypatch):
    from tobi_harness import providers as prov_mod
    from tobi_harness.providers import ProviderConfig
    from tobi_harness.runtime.subagents import SubagentManager

    (workspace / "x.txt").write_text("hi\n", encoding="utf-8")
    tobi_dir = workspace / ".tobi"
    tobi_dir.mkdir(exist_ok=True)
    (tobi_dir / "config.toml").write_text(
        "[agent.subagents]\n"
        "max_steps = 2\n"
        "timeout_s = 25.0\n"
        "max_tokens = 1500\n"
        "temperature = 0.55\n",
        encoding="utf-8",
    )
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    parent = kernel._require_thread(res["thread_id"])
    reqs: list[ProviderRequest] = []

    class _SubTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            reqs.append(req)
            return ProviderResponse(
                text=f"sub step {len(reqs)}",
                tool_calls=[
                    ToolCallRequest(
                        id=f"s{len(reqs)}", name="read_file", arguments={"path": "x.txt"}
                    )
                ],
            )

    monkeypatch.setattr(
        prov_mod,
        "resolve_provider_config",
        lambda **kw: ProviderConfig(protocol="openai_chat", model="test-model", api_key="k"),
    )
    monkeypatch.setattr(prov_mod, "make_transport", lambda cfg: _SubTransport())

    mgr = SubagentManager(kernel=kernel)
    out = await mgr.spawn(parent, goal="Inspect x.txt", background=False)
    assert out["ok"] is True
    tool_reqs = [r for r in reqs if not r.disable_tools]
    assert len(tool_reqs) == 2
    assert reqs[0].max_tokens == 1500
    assert reqs[0].temperature == 0.55


async def test_context_btw_loads_config_toml_temperature_and_btw_max_steps(
    kernel, workspace, monkeypatch
):
    from tobi_harness import providers as prov_mod

    (workspace / "b.txt").write_text("beta\n", encoding="utf-8")
    tobi_dir = workspace / ".tobi"
    tobi_dir.mkdir(exist_ok=True)
    (tobi_dir / "config.toml").write_text(
        "[agent]\ntemperature = 0.75\nbtw_max_steps = 2\n",
        encoding="utf-8",
    )
    res = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    tid = res["thread_id"]
    reqs: list[ProviderRequest] = []

    class _BtwTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            reqs.append(req)
            return ProviderResponse(
                text=f"btw {len(reqs)}",
                tool_calls=[
                    ToolCallRequest(
                        id=f"b{len(reqs)}", name="read_file", arguments={"path": "b.txt"}
                    )
                ],
            )

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr(prov_mod, "make_transport", lambda cfg: _BtwTransport())

    out = await kernel.handle_rpc(
        "context.btw",
        {"thread_id": tid, "question": "check b.txt", "allow_tools": True, "max_steps": 10},
    )
    assert out["ephemeral"] is True
    # Clamped by [agent].btw_max_steps = 2 and uses [agent].temperature = 0.75
    assert len(reqs) == 2
    assert reqs[0].temperature == 0.75
