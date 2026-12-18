"""Targeted unit tests for Batch 3 tobi-core fixes (P2-12, P3-6)."""

from __future__ import annotations

from tobi_core.compact.engine import CompactContextEngine
from tobi_core.cost import CloudApiCostModel
from tobi_core.types import TokenUsage, TurnMeta


def test_p2_12_cost_model_explicit_unknown_model_returns_none() -> None:
    """P2-12: Explicit model resolving to estimated_ratio must return None, not fake USD."""
    cm = CloudApiCostModel(model="claude-sonnet-4-5")
    assert cm.pricing_source == "bundled"
    usage = TokenUsage(
        prompt_tokens=10_000,
        cached_tokens=5_000,
        uncached_tokens=5_000,
        completion_tokens=1_000,
    )

    assert cm.turn_cost(usage, model="totally-unknown-model-xyz") is None
    assert cm.savings(usage, model="totally-unknown-model-xyz") is None
    assert cm.session_cost_usd == 0.0
    assert cm.cache_saved_usd == 0.0

    # Active model still computes normally.
    cost = cm.turn_cost(usage)
    saved = cm.savings(usage)
    assert cost is not None and cost > 0
    assert saved is not None and saved > 0


def test_p2_12_cost_model_explicit_known_model_on_unknown_default() -> None:
    """P2-12: Explicit bundled model works even when active thread model is estimated_ratio."""
    cm = CloudApiCostModel(model="totally-unknown-model-xyz")
    assert cm.pricing_source == "estimated_ratio"
    usage = TokenUsage(
        prompt_tokens=10_000,
        cached_tokens=5_000,
        uncached_tokens=5_000,
        completion_tokens=1_000,
    )

    assert cm.turn_cost(usage) is None
    assert cm.savings(usage) is None
    cost = cm.turn_cost(usage, model="claude-sonnet-4-5")
    saved = cm.savings(usage, model="claude-sonnet-4-5")
    assert cost is not None and cost > 0
    assert saved is not None and saved > 0


def test_p3_6_compact_engine_duplicate_step_no_double_counting() -> None:
    """P3-6: Calling append_turn twice with the same meta.step must not double-count indices."""
    engine = CompactContextEngine()
    engine.append_turn(
        {"messages": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]},
        TurnMeta(step=1, raw_chars=10),
    )
    engine.append_turn(
        {"messages": [{"role": "user", "content": "c"}]},
        TurnMeta(step=1, raw_chars=10),
    )
    engine.append_turn(
        {"messages": [{"role": "user", "content": "d"}, {"role": "assistant", "content": "e"}]},
        TurnMeta(step=2, raw_chars=10),
    )

    step_index = engine._build_step_index()
    assert len(engine.ledger) == 5
    assert step_index == {0: 1, 1: 1, 2: 1, 3: 2, 4: 2}
    rendered = engine.render()
    assert [m["content"] for m in rendered] == ["a", "b", "c", "d", "e"]
