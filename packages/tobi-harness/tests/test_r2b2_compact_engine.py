"""Tests for R2-Batch 2 AgentLoop compaction trigger, billing, KV-cache, and last_usage fixes.

Covers R2-P1-3, R2-P1-4, R2-P2-1, and R2-P2-6.
"""

from __future__ import annotations

from typing import Any

import pytest
from tobi_core.compact.engine import CompactContextEngine
from tobi_core.cost import CloudApiCostModel, PricingResolver
from tobi_core.types import CompactConfig, TokenUsage, TurnMeta

from tobi_harness.kernel import ServerKernel
from tobi_harness.providers.anthropic import build_anthropic_payload
from tobi_harness.providers.types import ProviderRequest, ProviderResponse, ToolCallRequest
from tobi_harness.runtime.agent_loop import AgentLoop
from tobi_harness.runtime.agent_loop_helpers import make_summarize_fn
from tobi_harness.stores import ArchiveStore, SessionStore


def _make_cost_model(model: str = "claude-sonnet-4-6") -> CloudApiCostModel:
    return CloudApiCostModel(
        model=model,
        resolver=PricingResolver(
            user_overrides={
                model: {
                    "p_cached": 0.30,
                    "p_uncached": 3.00,
                    "p_cache_write": 3.75,
                    "p_output": 15.00,
                }
            }
        ),
    )


class _RecordingSyncTransport:
    def __init__(self, resp: ProviderResponse) -> None:
        self.resp = resp
        self.requests: list[ProviderRequest] = []

    def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
        self.requests.append(req)
        return self.resp


# ---------------------------------------------------------------------------
# R2-P2-1 & R2-P1-4: make_summarize_fn horizon_msg_idx, effort, temperature, usage
# ---------------------------------------------------------------------------


def test_make_summarize_fn_preserves_horizon_effort_and_returns_full_usage() -> None:
    resp = ProviderResponse(
        text="Compacted summary.",
        prompt_tokens=90_000,
        cached_tokens=70_000,
        uncached_tokens=5_000,
        cache_write_tokens=15_000,
        completion_tokens=400,
    )
    transport = _RecordingSyncTransport(resp)
    summarize_fn = make_summarize_fn(
        transport=transport,
        model="claude-sonnet-4-6",
        system_prompt="You are Tobi.",
        tools=[{"name": "read_file", "description": "Read", "input_schema": {"type": "object"}}],
        cache_key="thr_1",
        effort="high",
    )

    messages = [
        {"role": "user", "content": "[Compacted: seg_01] prior summary", "_compacted_of": "seg_01"},
        {"role": "user", "content": "recent question"},
        {"role": "assistant", "content": "recent answer"},
        {"role": "user", "content": "Summarize steps 2-3"},
    ]
    text, meta = summarize_fn(messages, 1536, 240.0)
    assert text == "Compacted summary."
    assert meta == {
        "prompt_tokens": 90_000,
        "cached_tokens": 70_000,
        "uncached_tokens": 5_000,
        "cache_write_tokens": 15_000,
        "completion_tokens": 400,
    }

    assert len(transport.requests) == 1
    req = transport.requests[0]
    assert req.horizon_msg_idx == 0
    assert req.effort == "high"
    assert req.temperature != 0.0
    assert req.disable_tools is True

    # Verify Anthropic wire payload matches normal turn KV-cache structure:
    # thinking enabled, no temperature override, and horizon cache_control breakpoint present.
    payload = build_anthropic_payload(req)
    assert payload["thinking"] == {"type": "enabled", "budget_tokens": 16384}
    assert "temperature" not in payload
    assert payload["messages"][0]["content"][-1]["cache_control"] == {"type": "ephemeral"}


def test_make_summarize_fn_without_effort_uses_zero_temperature_and_infers_horizon() -> None:
    resp = ProviderResponse(
        text="Summary",
        prompt_tokens=1000,
        cached_tokens=800,
        uncached_tokens=200,
        cache_write_tokens=0,
        completion_tokens=50,
    )
    transport = _RecordingSyncTransport(resp)
    summarize_fn = make_summarize_fn(
        transport=transport,
        model="claude-sonnet-4-6",
        system_prompt="System",
        tools=[],
        cache_key="thr_2",
    )
    messages = [
        {"role": "user", "content": "msg 0"},
        {"role": "user", "content": "[Compacted: seg_01] summary", "_compacted_of": "seg_01"},
        {"role": "user", "content": "Summarize"},
    ]
    summarize_fn(messages, 1536, 240.0)
    req = transport.requests[0]
    assert req.horizon_msg_idx == 1
    assert req.effort is None
    assert req.temperature == 0.0


# ---------------------------------------------------------------------------
# R2-P1-3, R2-P1-4, R2-P2-6: AgentLoop end-to-end auto-compaction
# ---------------------------------------------------------------------------


class _FakeAutomations:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def check_run_guardrails(
        self,
        run_id: str,
        *,
        cost_usd: float | None,
        pricing_source: str,
        total_tokens: int,
        turns_used: int,
    ) -> tuple[str | None, str | None]:
        self.calls.append(
            {
                "run_id": run_id,
                "cost_usd": cost_usd,
                "pricing_source": pricing_source,
                "total_tokens": total_tokens,
                "turns_used": turns_used,
            }
        )
        if total_tokens >= 200_000:
            return ("failed", "token_budget_exceeded")
        return (None, None)


class _ScriptedTransport:
    def __init__(self, responses: list[ProviderResponse]) -> None:
        self._responses = list(responses)
        self.requests: list[ProviderRequest] = []

    async def complete(self, req: ProviderRequest) -> ProviderResponse:
        self.requests.append(req)
        return self._responses.pop(0)


@pytest.mark.anyio
async def test_agent_loop_auto_compacts_on_observed_prompt_tokens_bills_and_preserves_last_usage(
    tmp_path,
) -> None:
    store = SessionStore(tmp_path / "s.sqlite")
    archive = ArchiveStore(tmp_path / "sess")
    automations = _FakeAutomations()
    kernel = ServerKernel(store=store, archive=archive)
    kernel.automations = automations
    tc = await kernel.handle_rpc("thread.create", {"workspace_root": str(tmp_path), "bare": True})
    tid = tc["thread_id"]
    st = kernel._require_thread(tid)

    # Wire deterministic cost model, automation run_id, and reasoning effort.
    cm = _make_cost_model("claude-sonnet-4-6")
    st.cost_model = cm
    st.run_id = "run_auto_1"
    st.reasoning_effort = "medium"

    sum_transport = _RecordingSyncTransport(
        ProviderResponse(
            text="Compacted older work cleanly.",
            prompt_tokens=150_000,
            cached_tokens=120_000,
            uncached_tokens=20_000,
            cache_write_tokens=10_000,
            completion_tokens=1_000,
        )
    )
    summarize_fn = make_summarize_fn(
        transport=sum_transport,
        model="claude-sonnet-4-6",
        system_prompt=st.static_prefix,
        tools=st.registry.schema(),
        cache_key=tid,
    )
    # 200k budget, trigger=144k, keep_recent_turns=1, max_segment_steps=1
    cfg = CompactConfig(
        context_budget=200_000,
        compact_trigger_ratio=0.72,
        compact_target_low_ratio=0.55,
        keep_recent_turns=1,
        max_segment_steps=1,
    )
    st.engine = CompactContextEngine(config=cfg, cost_model=cm, summarize_fn=summarize_fn)
    # Seed step 1 with 40k tokens (well below 144k trigger on its own).
    st.engine.append_turn(
        {"messages": [{"role": "user", "content": "a" * 160_000}]},
        TurnMeta(step=1, raw_chars=160_000, tool_name="read_file", ok=True),
    )

    # Turn 2 reports observed prompt_tokens=150_000 from provider (e.g. static prefix + tools + CJK).
    main_resp = ProviderResponse(
        text="Done analyzing.",
        prompt_tokens=150_000,
        cached_tokens=100_000,
        uncached_tokens=50_000,
        cache_write_tokens=0,
        completion_tokens=500,
    )
    loop = AgentLoop(kernel=kernel, transport=_ScriptedTransport([main_resp]))
    await loop.run_turn(st, "turn_2", "Finish analysis", base_step=2)

    # 1. R2-P1-3: Auto-compaction triggered via observed_prompt_tokens (150k >= 144k).
    assert st.engine.horizon_step == 1
    assert st.engine.compaction_totals["compaction_calls"] == 1
    assert st.engine.compaction_totals["prompt_tokens"] == 150_000
    assert st.engine.compaction_totals["uncached_tokens"] == 20_000
    assert st.engine.compaction_totals["cache_write_tokens"] == 10_000

    # 2. R2-P2-1: summarize_fn inherited thread's reasoning_effort="medium" and did not force temp=0.0.
    assert len(sum_transport.requests) == 1
    assert sum_transport.requests[0].effort == "medium"
    assert sum_transport.requests[0].temperature != 0.0

    # 3. R2-P1-4: Compaction cost + main turn cost both billed (and NOT double-counted!).
    # Compaction cost: (120k*0.30 + 20k*3.00 + 10k*3.75 + 1k*15.00)/1M = 0.1485
    # Main turn cost:  (100k*0.30 + 50k*3.00 + 0 + 0.5k*15.00)/1M = 0.1875
    assert st.engine.compaction_totals["cost_usd"] == pytest.approx(0.1485)
    assert cm.session_cost_usd == pytest.approx(0.1485 + 0.1875)
    # Automation total tokens includes BOTH compaction (151k) and main turn (150.5k) = 301.5k.
    assert st.automation_total_tokens == 151_000 + 150_500
    assert st.automation_guardrail_status == "failed"
    assert st.automation_guardrail_reason == "token_budget_exceeded"

    # 4. R2-P2-6: st.last_usage was NOT zeroed out after auto-compaction!
    assert st.last_usage.prompt_tokens == 150_000
    assert st.last_usage.cached_tokens == 100_000
    assert st.last_usage.completion_tokens == 500
    # Read-only /cost telemetry snapshot preserves the turn's token & KV stats.
    tel = kernel._build_telemetry(st, TokenUsage())
    assert tel["prompt_tokens"] == 150_000
    assert tel["cached_tokens"] == 100_000
    assert tel["output_tokens"] == 500
    assert tel["kv_hit_rate"] == pytest.approx(100_000 / 150_000, abs=1e-4)


@pytest.mark.anyio
async def test_agent_loop_tool_turn_auto_compaction_preserves_last_usage_and_bills_when_engine_has_no_cost_model(
    tmp_path,
) -> None:
    (tmp_path / "hello.txt").write_text("hello world\n", encoding="utf-8")
    store = SessionStore(tmp_path / "s.sqlite")
    archive = ArchiveStore(tmp_path / "sess")
    kernel = ServerKernel(store=store, archive=archive)
    tc = await kernel.handle_rpc("thread.create", {"workspace_root": str(tmp_path), "bare": True})
    tid = tc["thread_id"]
    st = kernel._require_thread(tid)

    cm = _make_cost_model("claude-sonnet-4-6")
    st.cost_model = cm

    sum_transport = _RecordingSyncTransport(
        ProviderResponse(
            text="Tool turn summary.",
            prompt_tokens=100_000,
            cached_tokens=80_000,
            uncached_tokens=20_000,
            cache_write_tokens=0,
            completion_tokens=500,
        )
    )
    summarize_fn = make_summarize_fn(
        transport=sum_transport,
        model="claude-sonnet-4-6",
        system_prompt=st.static_prefix,
        tools=st.registry.schema(),
        cache_key=tid,
    )
    cfg = CompactConfig(
        context_budget=200_000,
        compact_trigger_ratio=0.72,
        compact_target_low_ratio=0.55,
        keep_recent_turns=1,
        max_segment_steps=1,
    )
    # Deliberately omit cost_model on engine to verify AgentLoop fallback billing.
    st.engine = CompactContextEngine(config=cfg, cost_model=None, summarize_fn=summarize_fn)
    st.engine.append_turn(
        {"messages": [{"role": "user", "content": "a" * 160_000}]},
        TurnMeta(step=1, raw_chars=160_000, tool_name="read_file", ok=True),
    )

    tool_resp = ProviderResponse(
        text="Reading file",
        tool_calls=[ToolCallRequest(id="tc_1", name="read_file", arguments={"path": "hello.txt"})],
        prompt_tokens=150_000,
        cached_tokens=120_000,
        uncached_tokens=30_000,
        cache_write_tokens=0,
        completion_tokens=200,
    )
    final_resp = ProviderResponse(
        text="File says hello world.",
        prompt_tokens=40_000,
        cached_tokens=30_000,
        uncached_tokens=10_000,
        cache_write_tokens=0,
        completion_tokens=100,
    )
    loop = AgentLoop(kernel=kernel, transport=_ScriptedTransport([tool_resp, final_resp]))
    await loop.run_turn(st, "turn_2", "Read hello.txt", base_step=2)

    assert st.engine.horizon_step >= 1
    assert st.engine.compaction_totals["compaction_calls"] == 1
    assert st.last_usage.prompt_tokens == 40_000
    assert st.last_usage.cached_tokens == 30_000

    # Compaction cost: (80k*0.30 + 20k*3.00 + 0.5k*15.00)/1M = 0.0915
    # Tool turn cost:  (120k*0.30 + 30k*3.00 + 0.2k*15.00)/1M = 0.1290
    # Final turn cost: (30k*0.30 + 10k*3.00 + 0.1k*15.00)/1M = 0.0405
    assert cm.session_cost_usd == pytest.approx(0.0915 + 0.1290 + 0.0405)
