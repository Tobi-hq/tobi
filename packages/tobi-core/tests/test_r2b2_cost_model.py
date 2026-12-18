"""Unit tests for R2-Batch 2 CloudApiCostModel fixes (R2-P2-2, R2-P2-3)."""

from __future__ import annotations

import pytest
from tobi_core.cost import CloudApiCostModel, PricingResolver
from tobi_core.types import TokenUsage


def test_subscription_and_self_hosted_return_none_usd():
    usage = TokenUsage(
        prompt_tokens=100_000,
        cached_tokens=80_000,
        uncached_tokens=20_000,
        completion_tokens=1_000,
    )
    for mode in ("subscription", "self_hosted"):
        cm = CloudApiCostModel(model="claude-sonnet-4-5", billing_mode=mode)
        assert cm.pricing_source == "bundled"
        assert cm.turn_cost(usage) is None
        assert cm.savings(usage) is None
        assert cm.session_cost_usd == 0.0
        assert cm.cache_saved_usd == 0.0


def test_dynamic_billing_mode_switch_suppresses_usd():
    usage = TokenUsage(
        prompt_tokens=100_000,
        cached_tokens=80_000,
        uncached_tokens=20_000,
        completion_tokens=1_000,
    )
    cm = CloudApiCostModel(model="claude-sonnet-4-5", billing_mode="pay_as_you_go")
    assert cm.turn_cost(usage) is not None
    cm.billing_mode = "subscription"
    assert cm.turn_cost(usage) is None
    assert cm.savings(usage) is None


def test_long_context_cliff_triggers_on_prompt_tokens_only():
    cm = CloudApiCostModel(model="claude-sonnet-4-5")
    # 195k prompt + 10k completion = 205k total, but prompt_tokens <= 200k => 1.0x
    below_prompt_cliff = TokenUsage(
        prompt_tokens=195_000,
        cached_tokens=195_000,
        uncached_tokens=0,
        completion_tokens=10_000,
    )
    cost_below = cm.turn_cost(below_prompt_cliff)
    expected_below = (195_000 * 0.30 + 10_000 * 15.00) / 1_000_000.0
    assert cost_below == pytest.approx(expected_below)

    saved_below = cm.savings(below_prompt_cliff)
    expected_saved_below = 195_000 * (3.00 - 0.30) / 1_000_000.0
    assert saved_below == pytest.approx(expected_saved_below)

    # 205k prompt > 200k => 2.0x multiplier applies to both turn_cost() and savings()
    above_prompt_cliff = TokenUsage(
        prompt_tokens=205_000,
        cached_tokens=200_000,
        uncached_tokens=5_000,
        completion_tokens=1_000,
    )
    cost_above = cm.turn_cost(above_prompt_cliff)
    expected_above = 2.0 * (200_000 * 0.30 + 5_000 * 3.00 + 1_000 * 15.00) / 1_000_000.0
    assert cost_above == pytest.approx(expected_above)

    saved_above = cm.savings(above_prompt_cliff)
    expected_saved_above = 2.0 * 200_000 * (3.00 - 0.30) / 1_000_000.0
    assert saved_above == pytest.approx(expected_saved_above)


def test_savings_clamps_negative_rate_diff_to_zero():
    resolver = PricingResolver(
        user_overrides={
            "weird-model": {
                "p_cached": 5.0,
                "p_uncached": 3.0,
                "p_cache_write": 3.0,
                "p_output": 10.0,
            }
        }
    )
    cm = CloudApiCostModel(resolver=resolver, model="weird-model")
    usage = TokenUsage(prompt_tokens=10_000, cached_tokens=10_000, uncached_tokens=0)
    assert cm.savings(usage) == 0.0
    assert cm.cache_saved_usd == 0.0
