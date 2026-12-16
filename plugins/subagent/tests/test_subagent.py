"""Tests for the Subagent native plugin.

Uses a minimal fake ``PluginContext`` mirroring the documented
``tobi_harness.plugins.scope.PluginContext`` API, so the plugin is validated
independently of the harness package.
"""

from __future__ import annotations

import asyncio

import pytest
from tobi_plugin_subagent import (
    SubagentPlugin,
    SubagentProfile,
    SubagentRegistry,
    apply,
)


class FakeContext:
    def __init__(self) -> None:
        self.goal_signal_providers = []
        self.tool_providers = []
        self.hooks: dict[str, list] = {}
        self.close_callbacks = []

    def register_goal_signal_provider(self, provider):
        self.goal_signal_providers.append(provider)

    def register_tool_provider(self, provider):
        self.tool_providers.append(provider)

    def register_hook(self, event, middleware):
        self.hooks.setdefault(event, []).append(middleware)

    def on_close(self, cb):
        self.close_callbacks.append(cb)


def test_apply_registers_seams():
    ctx = FakeContext()
    plugin = asyncio.run(apply(ctx))
    assert ctx.goal_signal_providers == [plugin.provider]
    assert ctx.tool_providers == [plugin.tools]
    assert "tools/post-execute" in ctx.hooks
    assert ctx.close_callbacks == [plugin.close]


def test_default_profiles_present():
    reg = SubagentRegistry()
    assert "default" in reg.names()
    assert "explore" in reg.names()
    assert "edit" in reg.names()
    explore = reg.get("explore")
    assert "apply_patch" not in explore.allowed_tools


def test_begin_run_emits_boundary_and_status():
    plugin = SubagentPlugin()
    run = plugin.begin_run("r1", profile="explore", goal="find callers", parent_step=5)
    assert run.status == "running"
    sig = plugin.provider.signals()
    types = [s["type"] for s in sig]
    assert types == ["goal_boundary", "status"]
    assert sig[0]["event"] == "subagent_begin"
    assert sig[1]["status"] == "active"
    # drained
    assert plugin.provider.signals() == []


def test_end_run_maps_segment_status():
    plugin = SubagentPlugin()
    plugin.begin_run("r1", profile="edit", goal="fix bug")
    plugin.provider.signals()
    run = plugin.end_run("r1", status="done", raw_tokens=5000, summary="fixed", end_step=9)
    assert run.status == "done"
    seg = run.to_segment_dict()
    assert seg["status"] == "done"
    assert seg["id"] == "subagent:r1"
    sig = plugin.provider.signals()
    assert sig[0]["event"] == "subagent_end"
    status_sig = next(s for s in sig if s["type"] == "status")
    assert status_sig["segment"]["status"] == "done"


def test_abandoned_status_maps_correctly():
    plugin = SubagentPlugin()
    plugin.begin_run("r1")
    run = plugin.end_run("r1", status="abandoned")
    assert run.to_segment_dict()["status"] == "abandoned"


def test_unknown_profile_rejected():
    plugin = SubagentPlugin()
    with pytest.raises(KeyError):
        plugin.begin_run("r1", profile="does-not-exist")


def test_tool_dispatch_roundtrip():
    plugin = SubagentPlugin()
    out = plugin.tools.dispatch(
        "subagent.begin", {"run_id": "x", "profile": "explore", "goal": "g"}
    )
    assert out["ok"] and out["run"]["run_id"] == "x"
    profiles = plugin.tools.dispatch("subagent.profiles", {})
    assert any(p["name"] == "explore" for p in profiles["profiles"])
    end = plugin.tools.dispatch(
        "subagent.end", {"run_id": "x", "status": "done", "raw_tokens": 3000}
    )
    assert end["run"]["status"] == "done"


def test_register_custom_profile():
    reg = SubagentRegistry()
    reg.register(SubagentProfile(name="custom", description="x", allowed_tools=["read_file"]))
    assert reg.get("custom").allowed_tools == ["read_file"]
    reg.unregister("custom")
    assert "custom" not in reg.names()


def test_post_execute_hook_tracks_run_steps():
    plugin = SubagentPlugin()
    plugin.begin_run("r1")

    from tobi_plugin_subagent import _make_post_execute_hook

    hook = _make_post_execute_hook(plugin)

    async def run():
        await hook(None, {"step": 3}, "read_file", {})
        await hook(None, {"step": 4}, "grep", {})

    asyncio.run(run())
    run_obj = plugin.runs["r1"]
    assert run_obj.start_step == 3
    assert run_obj.end_step == 4


def test_close_sets_flag():
    plugin = SubagentPlugin()
    plugin.close()
    assert plugin.closed is True
