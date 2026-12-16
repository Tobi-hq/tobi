"""Tests for the tobi-core CompactContextEngine, CostModel, and profiles."""

from __future__ import annotations

from tobi_core import (
    CloudApiCostModel,
    CompactConfig,
    CompactContextEngine,
    CompactionPlan,
    ContextSegment,
    CostBreakdown,
    PricingResolver,
    TokenUsage,
    TurnMeta,
    get_profile,
    normalize_model_name,
)
from tobi_core.compact import format_compact_prompt


def _turn(step: int, files=None, ok=True, edit=False, tool="read_file", chars=400, cmds=None):
    return TurnMeta(
        step=step,
        tool_name=tool,
        ok=ok,
        is_edit=edit,
        file_paths=files or [],
        raw_chars=chars,
        commands=cmds or [],
        has_error=not ok,
    )


def test_engine_append_and_render_projection():
    eng = CompactContextEngine()
    eng.append_turn(
        {"messages": [{"role": "user", "content": "do a thing"}]},
        _turn(1, files=["a.py"]),
    )
    eng.append_turn(
        {"messages": [{"role": "assistant", "content": "done"}]},
        _turn(2, files=["a.py"], edit=True, tool="apply_patch"),
    )
    rendered = eng.render()
    assert len(rendered) == 2
    # Canonical ledger untouched.
    assert eng.ledger[0]["content"] == "do a thing"


def test_horizon_step_monotonic_forward_only():
    eng = CompactContextEngine()
    for step in range(1, 5):
        eng.append_turn({"messages": [{"role": "user", "content": f"m{step}"}]}, _turn(step))
    seg_id = eng.segments()[0].id
    eng.commit_fold(CompactionPlan(action="COMPACT", segments=[seg_id]))
    h1 = eng.horizon_step
    assert h1 >= 1
    # A second commit with an already-compacted segment must not decrease horizon.
    eng.commit_fold(CompactionPlan(action="COMPACT", segments=[seg_id]))
    assert eng.horizon_step >= h1


def test_compacted_segment_replaced_by_stable_summary_block():
    eng = CompactContextEngine()
    for step in range(1, 4):
        eng.append_turn({"messages": [{"role": "user", "content": f"message {step}"}]}, _turn(step))
    seg_id = eng.segments()[0].id
    eng.commit_fold(CompactionPlan(action="COMPACT", segments=[seg_id]))
    rendered = eng.render()
    compacted = [m for m in rendered if str(m.get("_compacted_of", "")).startswith("seg_")]
    assert len(compacted) == 1
    assert compacted[0]["content"].startswith("[Compacted:")
    # Canonical ledger remains untouched.
    assert len(eng.ledger) == 3


def test_decide_holds_below_trigger_and_compacts_over_budget():
    cfg = CompactConfig(context_budget=100_000, compact_trigger_ratio=0.9, keep_recent_turns=1)
    eng = CompactContextEngine(config=cfg)
    eng.append_turn({"messages": [{"role": "user", "content": "short"}]}, _turn(1, chars=40))
    plan_hold = eng.decide()
    assert plan_hold.action == "HOLD"
    assert plan_hold.reason == "below_threshold"

    cfg_small = CompactConfig(
        context_budget=200,
        compact_trigger_ratio=0.5,
        keep_recent_turns=1,
        max_segment_steps=2,
    )
    eng2 = CompactContextEngine(config=cfg_small)
    for step in range(1, 5):
        eng2.append_turn(
            {"messages": [{"role": "user", "content": "x" * 200}]},
            _turn(step, chars=200),
        )
    plan = eng2.decide()
    assert plan.action == "COMPACT"
    assert plan.segments == ["seg_01"]
    assert plan.reason == "budget_threshold"


def test_pinned_segment_excluded_from_compaction():
    cfg = CompactConfig(
        context_budget=200,
        compact_trigger_ratio=0.5,
        keep_recent_turns=1,
        max_segment_steps=2,
    )
    eng = CompactContextEngine(config=cfg)
    for step in range(1, 6):
        eng.append_turn(
            {"messages": [{"role": "user", "content": "x" * 200}]},
            _turn(step, chars=200),
        )
    first_seg = eng.segments()[0].id
    assert eng.set_pinned(first_seg, True) is True
    plan = eng.decide()
    assert first_seg not in plan.segments

    # Pin range works symmetrically.
    n = eng.set_pinned_range(1, 10, True)
    assert n == len(eng.segments())
    plan_none = eng.compact()
    assert plan_none.action == "HOLD"
    assert plan_none.reason == "no_eligible_segments"


def test_manual_compact_with_summarize_fn_and_instructions():
    calls: list[str] = []

    def fake_summarize(messages, max_tokens, timeout_s):
        calls.append(messages[-1]["content"])
        return "Focused summary preserving auth fix.", {
            "prompt_tokens": 300,
            "cached_tokens": 250,
            "completion_tokens": 20,
        }

    cfg = CompactConfig(max_segment_steps=2, keep_recent_turns=1)
    eng = CompactContextEngine(config=cfg, summarize_fn=fake_summarize)
    for step in range(1, 4):
        eng.append_turn(
            {"messages": [{"role": "user", "content": f"step {step} work"}]},
            _turn(step, files=[f"f{step}.py"]),
        )
    plan = eng.compact(instructions="Preserve failing test output")
    assert plan.action == "COMPACT"
    assert plan.reason == "manual_compact"
    assert len(calls) == 1
    assert "Preserve failing test output" in calls[0]
    assert eng.compaction_totals["compaction_calls"] == 1
    assert eng.compaction_totals["prompt_tokens"] == 300
    assert eng.compaction_totals["cached_tokens"] == 250
    rendered = eng.render()
    assert any("Focused summary preserving auth fix." in m["content"] for m in rendered)
    assert "Preserve failing test output" in format_compact_prompt(
        1, 2, "Preserve failing test output"
    )


def test_pricing_resolver_five_tier():
    r = PricingResolver(user_overrides={"my-model": {"p_uncached": 9.0}})
    rates, src = r.resolve("my-model")
    assert src == "user_override" and rates.p_uncached == 9.0
    rates, src = r.resolve("anthropic/claude-sonnet-4-5-20250929")
    assert src == "bundled"
    rates, src = r.resolve("totally-unknown-model-xyz")
    assert src == "estimated_ratio"


def test_normalize_model_name():
    assert normalize_model_name("anthropic/claude-sonnet-4-5-20250929") == "claude-sonnet-4-5"
    assert normalize_model_name("openai/gpt-5-latest") == "gpt-5"


def test_cost_model_estimated_ratio_returns_null_usd():
    cm = CloudApiCostModel(model="some-unknown-model")
    assert cm.pricing_source == "estimated_ratio"
    usage = TokenUsage(
        prompt_tokens=1000, cached_tokens=500, uncached_tokens=500, completion_tokens=100
    )
    assert cm.turn_cost(usage) is None
    assert cm.savings(usage) is None


def test_cost_model_computes_usd_and_cache_savings_for_known_model():
    cm = CloudApiCostModel(model="claude-sonnet-4-5")
    # Stay below the 200k long-context cliff so base rates apply.
    usage = TokenUsage(
        prompt_tokens=100_000, cached_tokens=80_000, uncached_tokens=20_000, completion_tokens=1_000
    )
    cost = cm.turn_cost(usage)
    assert cost is not None and cost > 0
    # cached 0.08M * 0.30 + uncached 0.02M * 3.00 + output 0.001M * 15
    expected = 0.08 * 0.30 + 0.02 * 3.00 + 0.001 * 15.00
    assert abs(cost - expected) < 1e-9
    saved = cm.savings(usage)
    assert saved is not None and abs(saved - 0.08 * (3.00 - 0.30)) < 1e-9


def test_cost_model_long_context_cliff_doubles_rates():
    cm = CloudApiCostModel(model="claude-sonnet-4-5")
    small = TokenUsage(prompt_tokens=100_000, cached_tokens=100_000, completion_tokens=0)
    big = TokenUsage(prompt_tokens=250_000, cached_tokens=250_000, completion_tokens=0)
    base = cm.turn_cost(small)
    doubled = cm.turn_cost(big)
    # 250k > 200k threshold => cached rate 0.30 * 2.0 = 0.60/MTok
    assert abs(doubled - (0.25 * 0.60)) < 1e-9
    assert base is not None


def test_profiles_annotate_and_trigger_ratio():
    fc = get_profile("frontier-cloud")
    assert fc.compact_trigger_ratio == 0.72
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]
    out = fc.annotate_request(msgs)
    assert isinstance(out[0]["content"], list)
    assert out[0]["content"][0]["cache_control"]["type"] == "ephemeral"
    lv = get_profile("local-vllm")
    assert lv.supports_prefill is True


def test_cost_breakdown_null_safe_and_context_segment_defaults():
    cb = CostBreakdown(pricing_source="estimated_ratio", billing_mode="pay_as_you_go")
    assert cb.turn_cost_usd is None
    assert cb.session_cost_usd is None
    assert cb.cache_saved_usd is None
    seg = ContextSegment(id="seg_01", start_step=1, end_step=2)
    assert seg.folded is False
    assert seg.pinned is False
