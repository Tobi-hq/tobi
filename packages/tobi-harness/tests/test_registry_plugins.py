"""Tests for ToolRegistry frozen digest and plugin/hook lifecycle."""

from __future__ import annotations

import pytest

from tobi_harness.errors import TOOLSET_FROZEN, RpcError
from tobi_harness.plugins.scope import PluginContext, PluginScope
from tobi_harness.tools import ToolSpec, build_registry


def test_registry_digest_stable(workspace):
    reg1 = build_registry(workspace)
    reg2 = build_registry(workspace)
    assert reg1.digest() == reg2.digest()
    assert len(reg1.digest()) == 64


def test_registry_digest_changes_with_tools(workspace):
    reg1 = build_registry(
        workspace,
        extra_tools=[ToolSpec("extra", "x", {"type": "object", "properties": {}}, lambda: "x")],
    )
    reg2 = build_registry(workspace)
    assert reg1.digest() != reg2.digest()


def test_registry_freeze_blocks_registration(workspace):
    reg = build_registry(workspace, freeze=True)
    assert reg.frozen
    with pytest.raises(RpcError) as ei:
        reg.register(ToolSpec("late", "x", {}, lambda: None))
    assert ei.value.code == TOOLSET_FROZEN


def test_registry_schema_has_core_tools(workspace):
    reg = build_registry(workspace)
    names = {t["name"] for t in reg.schema()}
    assert {"read_file", "apply_patch", "grep", "glob", "archive"} <= names


async def test_registry_dispatch_read(workspace):
    (workspace / "f.txt").write_text("hello world\n")
    reg = build_registry(workspace)
    res = await reg.dispatch("read_file", {"path": "f.txt"})
    assert res.ok
    assert "hello world" in res.output


async def test_registry_dispatch_unknown(workspace):
    reg = build_registry(workspace)
    res = await reg.dispatch("nope", {})
    assert not res.ok
    assert res.exit_code == 127


async def test_plugin_scope_lifo_teardown(workspace):
    scope = PluginScope(plugin_name="test")
    ctx = PluginContext(plugin_name="test", scope=scope)
    order: list[str] = []

    def h1(*a):
        return None

    def c1():
        order.append("c1")

    def c2():
        order.append("c2")

    ctx.register_hook("tools/pre-execute", h1)
    ctx.on_close(c1)
    ctx.on_close(c2)
    assert len(scope.hooks["tools/pre-execute"]) == 1
    await scope.aclose()
    # LIFO: c2 registered last -> runs first.
    assert order == ["c2", "c1"]
    assert scope.closed
    # Hook actually removed from scope.
    assert not scope.hooks.get("tools/pre-execute")


async def test_plugin_scope_double_close_safe(workspace):
    scope = PluginScope(plugin_name="t")
    await scope.aclose()
    await scope.aclose()
    assert scope.closed


async def test_hook_waterfall_rewrites_args(workspace):
    reg = build_registry(workspace)
    (workspace / "f.txt").write_text("orig\n")

    def mw(args, thread, turn, name):
        if name == "read_file":
            return {**args, "path": "f.txt"}
        return args

    reg.hook.register("tools/pre-execute", mw)
    res = await reg.dispatch("read_file", {"path": "nonexistent"})
    assert res.ok
    assert "orig" in res.output


async def test_plugin_reload_lifo_and_frozen_thread(workspace, tmp_path, monkeypatch):
    from tobi_harness.kernel import ServerKernel
    from tobi_harness.stores.archive_store import ArchiveStore
    from tobi_harness.stores.session_store import SessionStore

    tobi_home = tmp_path / "tobi_home"
    plug_dir = tobi_home / "plugins"
    plug_dir.mkdir(parents=True)
    monkeypatch.setenv("TOBI_HOME", str(tobi_home))

    teardown_log = tmp_path / "teardowns.txt"
    plug_file = plug_dir / "demo_hook.py"
    plug_file.write_text(
        f"""
async def apply(ctx):
    def mw(req):
        req = dict(req)
        req["tag"] = "v1"
        return req
    ctx.register_hook("llm/before-request", mw)
    ctx.on_close(lambda: open({str(teardown_log)!r}, "a", encoding="utf-8").write("closed_v1\\n"))
""",
        encoding="utf-8",
    )

    store = SessionStore(workspace / "state.sqlite")
    try:
        k = ServerKernel(
            store=store,
            archive=ArchiveStore(workspace / "sessions"),
            workspace_root=str(workspace),
        )
        r1 = await k.handle_rpc("plugin.reload", {})
        assert r1["count"] == 1
        assert r1["requires_new_thread"] is True
        assert not r1["errors"]

        out1 = await k.hook_registry.run("llm/before-request", {})
        assert out1["tag"] == "v1"

        thr = await k.handle_rpc("thread.create", {"workspace_root": str(workspace), "bare": True})
        orig_digest = thr["frozen_toolset_digest"]

        # Edit plugin on disk and hot-reload
        plug_file.write_text(
            """
async def apply(ctx):
    def mw(req):
        req = dict(req)
        req["tag"] = "v2"
        return req
    ctx.register_hook("llm/before-request", mw)
""",
            encoding="utf-8",
        )
        r2 = await k.handle_rpc("plugin.reload", {})
        assert r2["count"] == 1
        assert not r2["errors"]
        assert "closed_v1" in teardown_log.read_text(encoding="utf-8")

        wf = k.hook_registry.get("llm/before-request")
        assert len(wf.middlewares) == 1
        out2 = await k.hook_registry.run("llm/before-request", {})
        assert out2["tag"] == "v2"

        # Existing thread keeps its frozen toolset digest unchanged
        snap = await k.handle_rpc("thread.attach", {"thread_id": thr["thread_id"]})
        assert snap["frozen_toolset_digest"] == orig_digest
    finally:
        store.close()
