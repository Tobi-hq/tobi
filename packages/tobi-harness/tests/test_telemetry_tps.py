"""Tests for output_tps, generation_ms, and ttft_ms telemetry metrics."""

from __future__ import annotations

import asyncio

from tobi_core.types import TokenUsage

from tobi_harness.providers import ProviderRequest, ProviderResponse
from tobi_harness.runtime.agent_loop import AgentLoop


class _StreamNoReasoningTransport:
    async def complete(self, req: ProviderRequest) -> ProviderResponse:
        raise NotImplementedError

    def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
        raise NotImplementedError

    async def complete_stream(self, req: ProviderRequest, on_delta=None) -> ProviderResponse:
        await asyncio.sleep(0.03)
        if on_delta is not None:
            on_delta("hello ")
        await asyncio.sleep(0.08)
        if on_delta is not None:
            on_delta("world")
        return ProviderResponse(
            text="hello world",
            prompt_tokens=100,
            completion_tokens=40,
        )


class _StreamWithReasoningTransport:
    async def complete(self, req: ProviderRequest) -> ProviderResponse:
        raise NotImplementedError

    def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
        raise NotImplementedError

    async def complete_stream(self, req: ProviderRequest, on_delta=None) -> ProviderResponse:
        # Simulate long reasoning phase followed by quick visible text flush
        await asyncio.sleep(0.12)
        if on_delta is not None:
            on_delta("answer")
        await asyncio.sleep(0.01)
        return ProviderResponse(
            text="answer",
            reasoning_content="step 1, step 2, step 3",
            prompt_tokens=100,
            completion_tokens=50,
        )


async def test_agent_loop_stream_emits_ttft_and_decode_tps(kernel, workspace):
    res = await kernel.handle_rpc("thread.create", {"workspace_root": str(workspace)})
    tid = res["thread_id"]
    st = kernel._require_thread(tid)

    seen: list[dict] = []
    unsub = kernel.subscribe(tid, seen.append)
    loop = AgentLoop(kernel=kernel, transport=_StreamNoReasoningTransport(), model="test-model")
    await loop.run_turn(st, "turn_tps_1", "hi", 1)
    unsub()

    tels = [
        e["payload"]["telemetry"]
        for e in seen
        if e["event"] == "item.completed" and e["payload"].get("kind") == "telemetry"
    ]
    assert len(tels) == 1
    tel = tels[0]
    assert tel["ttft_ms"] is not None and tel["ttft_ms"] >= 15
    assert tel["generation_ms"] is not None and tel["generation_ms"] >= 50
    assert tel["output_tps"] is not None
    # 40 tokens / ~0.08s decode -> ~500 tok/s (not inflated by TTFT or tiny slice)
    assert 100.0 <= tel["output_tps"] <= 1200.0


async def test_agent_loop_reasoning_uses_total_duration_for_tps(kernel, workspace):
    res = await kernel.handle_rpc("thread.create", {"workspace_root": str(workspace)})
    tid = res["thread_id"]
    st = kernel._require_thread(tid)

    seen: list[dict] = []
    unsub = kernel.subscribe(tid, seen.append)
    loop = AgentLoop(
        kernel=kernel, transport=_StreamWithReasoningTransport(), model="test-reasoner"
    )
    await loop.run_turn(st, "turn_tps_2", "think", 1)
    unsub()

    tels = [
        e["payload"]["telemetry"]
        for e in seen
        if e["event"] == "item.completed" and e["payload"].get("kind") == "telemetry"
    ]
    assert len(tels) == 1
    tel = tels[0]
    assert tel["generation_ms"] >= 100
    # Total duration ~0.13s for 50 tokens -> ~385 tok/s, never 5000+ tok/s spike
    assert tel["output_tps"] is not None and tel["output_tps"] < 600.0


async def test_apply_items_and_readonly_telemetry_preserve_tps(kernel, workspace):
    res = await kernel.handle_rpc("thread.create", {"workspace_root": str(workspace)})
    tid = res["thread_id"]
    st = kernel._require_thread(tid)

    async def runner(**kw):
        await asyncio.sleep(0.06)
        return {
            "assistant_text": "ok",
            "tool_calls": [],
            "usage": {"prompt_tokens": 20, "completion_tokens": 12},
        }

    kernel.agent_runner = runner
    await kernel.handle_rpc("turn.start", {"thread_id": tid, "prompt": "hi"})
    for _ in range(50):
        await asyncio.sleep(0.02)
        snap = await kernel.handle_rpc("thread.attach", {"thread_id": tid, "since_seq": 0})
        if not snap["active_turn_id"]:
            break

    tels = [
        e["payload"]["telemetry"]
        for e in snap["replay_events"]
        if e["event"] == "item.completed" and e["payload"].get("kind") == "telemetry"
    ]
    assert tels
    last_tel = tels[-1]
    assert last_tel["output_tps"] is not None and last_tel["output_tps"] > 0
    assert last_tel["generation_ms"] is not None and last_tel["generation_ms"] >= 40
    assert last_tel["ttft_ms"] is None

    # Read-only snapshot preserves last TPS/latency metrics without overwriting
    ro = kernel._build_telemetry(st, TokenUsage(), record_llm_call=False)
    assert ro["output_tps"] == last_tel["output_tps"]
    assert ro["generation_ms"] == last_tel["generation_ms"]
