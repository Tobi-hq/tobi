"""Tests for the Plan Mode native plugin.

These use a minimal fake ``PluginContext`` that mirrors the documented
``tobi_harness.plugins.scope.PluginContext`` API surface
(register_goal_signal_provider / register_tool_provider / register_hook /
on_close) so the plugin is validated independently of the harness package.
"""

from __future__ import annotations

import asyncio

import pytest
from tobi_plugin_plan_mode import (
    PlanModePlugin,
    PlanState,
    apply,
)


class FakeContext:
    """Minimal in-memory stand-in for PluginContext."""

    def __init__(self) -> None:
        self.goal_signal_providers = []
        self.tool_providers = []
        self.hooks: dict[str, list] = {}
        self.close_callbacks = []
        self.closed = False

    def register_goal_signal_provider(self, provider):
        self.goal_signal_providers.append(provider)
        return lambda: None

    def register_tool_provider(self, provider):
        self.tool_providers.append(provider)
        return lambda: None

    def register_hook(self, event, middleware):
        self.hooks.setdefault(event, []).append(middleware)
        return lambda: None

    def on_close(self, cb):
        self.close_callbacks.append(cb)
        return lambda: None


def test_apply_registers_all_seams():
    ctx = FakeContext()
    plugin = asyncio.run(apply(ctx, goal="refactor auth"))
    assert ctx.goal_signal_providers == [plugin.provider]
    assert ctx.tool_providers == [plugin.tools]
    assert "tools/pre-execute" in ctx.hooks
    assert len(ctx.hooks["tools/pre-execute"]) == 1
    assert ctx.close_callbacks and ctx.close_callbacks[0] == plugin.close


def test_plan_set_emits_goal_boundary():
    plugin = PlanModePlugin()
    out = plugin.tools.dispatch("plan.set", {"goal": "ship feature", "steps": ["a", "b", "c"]})
    assert out["ok"] is True
    assert [s.title for s in plugin.state.steps] == ["a", "b", "c"]
    signals = plugin.provider.signals()
    assert signals and signals[0]["type"] == "goal_boundary"
    assert signals[0]["goal"] == "ship feature"
    # Signals are drained.
    assert plugin.provider.signals() == []


def test_step_transitions_emit_status_and_boundary():
    plugin = PlanModePlugin()
    plugin.tools.dispatch("plan.set", {"goal": "g", "steps": ["a", "b"]})
    plugin.provider.signals()  # drain the plan_defined boundary

    plugin.tools.dispatch("plan.step", {"index": 1, "status": "active", "steps": [1, 2]})
    sig = plugin.provider.signals()
    types = [s["type"] for s in sig]
    assert "goal_boundary" in types  # active step => new boundary
    status_sig = next(s for s in sig if s["type"] == "status")
    assert status_sig["index"] == 1 and status_sig["status"] == "active"

    plugin.tools.dispatch("plan.step", {"index": 1, "status": "done"})
    plugin.state.set_status(2, "abandoned")
    assert plugin.provider.signals()  # more status signals queued
    assert plugin.state.is_complete() is True


def test_only_one_active_step():
    state = PlanState(goal="g")
    for t in ("a", "b", "c"):
        state.add_step(t)
    state.set_status(1, "active")
    state.set_status(2, "active")
    assert [s.status for s in state.steps] == ["pending", "active", "pending"]


def test_pre_execute_hook_attaches_ledger_steps():
    plugin = PlanModePlugin()
    plugin.tools.dispatch("plan.set", {"goal": "g", "steps": ["edit", "test"]})
    plugin.tools.dispatch("plan.step", {"index": 1, "status": "active"})
    plugin.provider.signals()

    async def run_hook():
        from tobi_plugin_plan_mode import _make_pre_execute_hook

        h = _make_pre_execute_hook(plugin)
        # Non plan tool while step 1 active -> attach ledger step 7.
        res = await h(thread=None, turn={"step": 7}, tool_name="apply_patch", args={})
        assert res is None

    asyncio.run(run_hook())
    assert plugin.state.steps[0].steps == [7]


def test_status_tool_roundtrip():
    plugin = PlanModePlugin()
    plugin.tools.dispatch("plan.set", {"goal": "g", "steps": ["a"]})
    snap = plugin.tools.dispatch("plan.status", {})
    assert snap["ok"] and snap["plan"]["steps"][0]["title"] == "a"


def test_close_sets_flag():
    plugin = PlanModePlugin()
    assert plugin.closed is False
    plugin.close()
    assert plugin.closed is True


def test_status_out_of_range_raises():
    state = PlanState()
    state.add_step("only")
    with pytest.raises(IndexError):
        state.set_status(2, "done")
