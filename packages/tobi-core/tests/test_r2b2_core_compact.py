"""Tests for R2-Batch 2 CompactContextEngine fixes (R2-P1-3, R2-P1-4)."""

from __future__ import annotations

import pytest
from tobi_core.compact.engine import CompactContextEngine, _estimate_tokens
from tobi_core.cost import CloudApiCostModel, PricingResolver
from tobi_core.types import CompactConfig, CompactionPlan, TurnMeta


def _make_cost_model(model: str = "claude-sonnet-4-6") -> CloudApiCostModel:
    resolver = PricingResolver(
        user_overrides={
            model: {
                "p_cached": 0.30,
                "p_uncached": 3.00,
                "p_cache_write": 3.75,
                "p_output": 15.00,
            }
        }
    )
    return CloudApiCostModel(model=model, resolver=resolver)


def test_estimate_tokens_ascii_and_cjk() -> None:
    # ASCII preserves exact len // 4 behavior.
    assert _estimate_tokens("") == 0
    assert _estimate_tokens("abcd" * 25) == 25
    assert _estimate_tokens("hello world!") == 3

    # CJK / non-ASCII is counted ~1 token per character rather than // 4.
    cjk = "中" * 1000
    assert _estimate_tokens(cjk) == 1000

    # Mixed ASCII + CJK combines both cleanly.
    mixed = ("a" * 400) + ("文" * 200)
    assert _estimate_tokens(mixed) == 100 + 200


def test_decide_uses_observed_prompt_tokens_and_overhead() -> None:
    # 200k budget, trigger = 144k, target_low = 110k -> min_reclaim = 34k.
    cfg = CompactConfig(
        context_budget=200_000,
        compact_trigger_ratio=0.72,
        compact_target_low_ratio=0.55,
        keep_recent_turns=1,
        max_segment_steps=2,
    )
    eng = CompactContextEngine(config=cfg)
    # Append 2 older segments + 1 recent segment with modest ASCII content (~40k tokens)
    # so _active_tokens() alone (~40k) is well below the 144k trigger.
    for step in (1, 2, 3):
        eng.append_turn(
            {"messages": [{"role": "user", "content": "x" * 160_000}]},
            TurnMeta(step=step, raw_chars=160_000, tool_name="read_file", ok=True),
        )

    # Without observed/overhead, active tokens (~120k) < 144k -> HOLD.
    assert eng.decide().action == "HOLD"

    # With observed_prompt_tokens=150_000 >= 144k -> COMPACT.
    plan_obs = eng.decide(observed_prompt_tokens=150_000)
    assert plan_obs.action == "COMPACT"
    assert plan_obs.segments == ["seg_01"]

    # With overhead_tokens=30_000 -> 120k + 30k = 150k >= 144k -> COMPACT.
    plan_ovh = eng.decide(overhead_tokens=30_000)
    assert plan_ovh.action == "COMPACT"
    assert plan_ovh.segments == ["seg_01"]


def test_cjk_conversation_triggers_compaction_without_hysteresis_false_hold() -> None:
    cfg = CompactConfig(
        context_budget=200_000,
        compact_trigger_ratio=0.72,
        compact_target_low_ratio=0.55,
        keep_recent_turns=1,
        max_segment_steps=1,
    )
    eng = CompactContextEngine(config=cfg)
    # Two CJK steps of 80k Chinese chars each (~160k tokens total, but len // 4 would only be 40k).
    cjk_chunk = "汉" * 80_000
    eng.append_turn(
        {"messages": [{"role": "user", "content": cjk_chunk}]},
        TurnMeta(step=1, raw_chars=len(cjk_chunk), tool_name="read_file", ok=True),
    )
    eng.append_turn(
        {"messages": [{"role": "user", "content": cjk_chunk}]},
        TurnMeta(step=2, raw_chars=len(cjk_chunk), tool_name="read_file", ok=True),
    )

    assert eng._active_tokens() == 160_000
    plan = eng.decide()
    assert plan.action == "COMPACT"
    assert plan.segments == ["seg_01"]


def test_commit_fold_bills_cost_model_and_returns_fold_result() -> None:
    cm = _make_cost_model()

    def fake_summarize(messages, max_tokens, timeout_s):
        return (
            "Concise summary of step 1.",
            {
                "prompt_tokens": 100_000,
                "cached_tokens": 80_000,
                "uncached_tokens": 10_000,
                "cache_write_tokens": 10_000,
                "completion_tokens": 1_000,
            },
        )

    cfg = CompactConfig(context_budget=100, compact_trigger_ratio=0.5, keep_recent_turns=0)
    eng = CompactContextEngine(config=cfg, cost_model=cm, summarize_fn=fake_summarize)
    eng.append_turn(
        {"messages": [{"role": "user", "content": "x" * 400}]},
        TurnMeta(step=1, raw_chars=400, tool_name="read_file", ok=True),
    )

    plan = CompactionPlan(action="COMPACT", segments=["seg_01"], reason="manual_compact")
    result = eng.commit_fold(plan)
    assert result is not None
    assert result["folded_segments"] == ["seg_01"]
    assert result["horizon_step"] == 1
    assert result["prompt_tokens"] == 100_000
    assert result["cached_tokens"] == 80_000
    assert result["uncached_tokens"] == 10_000
    assert result["cache_write_tokens"] == 10_000
    assert result["completion_tokens"] == 1_000

    # Expected cost: (80k*0.30 + 10k*3.00 + 10k*3.75 + 1k*15.00) / 1M
    # = (24000 + 30000 + 37500 + 15000) / 1e6 = 0.1065
    expected_cost = 0.1065
    # Expected savings: 80k * (3.00 - 0.30) / 1M = 0.2160
    expected_saved = 0.2160

    assert result["cost_usd"] == pytest.approx(expected_cost)
    assert result["cache_saved_usd"] == pytest.approx(expected_saved)
    assert eng.compaction_totals["cost_usd"] == pytest.approx(expected_cost)
    assert eng.compaction_totals["cache_saved_usd"] == pytest.approx(expected_saved)
    assert eng.compaction_totals["uncached_tokens"] == 10_000
    assert eng.compaction_totals["cache_write_tokens"] == 10_000
    assert cm.session_cost_usd == pytest.approx(expected_cost)
    assert cm.cache_saved_usd == pytest.approx(expected_saved)
    assert cm.last_llm_call_ts is not None


def test_commit_fold_estimated_ratio_reports_null_cost() -> None:
    cm = CloudApiCostModel(model="unknown-local-model-xyz")
    assert cm.pricing_source == "estimated_ratio"

    def fake_summarize(messages, max_tokens, timeout_s):
        return (
            "Summary",
            {"prompt_tokens": 50_000, "cached_tokens": 40_000, "completion_tokens": 500},
        )

    eng = CompactContextEngine(cost_model=cm, summarize_fn=fake_summarize)
    eng.append_turn(
        {"messages": [{"role": "user", "content": "hello"}]},
        TurnMeta(step=1, raw_chars=20, ok=True),
    )
    result = eng.commit_fold(CompactionPlan(action="COMPACT", segments=["seg_01"]))
    assert result is not None
    assert result["cost_usd"] is None
    assert result["cache_saved_usd"] is None
    assert result["uncached_tokens"] == 10_000
    assert eng.compaction_totals["cost_usd"] == 0.0
    assert eng.compaction_totals["cache_saved_usd"] == 0.0
