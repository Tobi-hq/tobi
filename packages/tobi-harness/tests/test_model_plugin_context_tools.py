"""Tests for model-driven ``plugin`` and ``context`` tools + zero-knowledge secret prompts."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from tobi_harness.kernel import ServerKernel
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def _write_demo_secret_plugin(plugin_dir: Path) -> None:
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "tobi-plugin.toml").write_text(
        """
[plugin]
id = "demo/secret-tool"
name = "Demo Secret Tool"
version = "0.1.0"
plugin_api = "1"
tier = "stable"
description = "Demo plugin declaring an API key secret."

[secrets.DEMO_API_KEY]
title = "Demo API Key"
description = "Secret key for demo service."
required = true
""".strip()
        + "\n",
        encoding="utf-8",
    )


def _make_kernel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workspace: Path | None = None
) -> ServerKernel:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    ws = workspace or (tmp_path / "ws")
    ws.mkdir(parents=True, exist_ok=True)
    return ServerKernel(
        store=SessionStore(tmp_path / "sessions.db"),
        archive=ArchiveStore(tmp_path / "archive"),
        workspace_root=str(ws),
    )


@pytest.mark.asyncio
async def test_plugin_and_context_tools_registered_by_default_and_configurable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    kernel = _make_kernel(tmp_path, monkeypatch, ws)
    try:
        res = await kernel.handle_rpc("thread.create", {"workspace_root": str(ws)})
        st = kernel.threads[res["thread_id"]]
        tool_names = {t["name"] for t in st.registry.schema()}
        assert "plugin" in tool_names
        assert "context" in tool_names

        # Disable via project .tobi/config.toml -> hidden on new threads
        tobi_dir = ws / ".tobi"
        tobi_dir.mkdir(exist_ok=True)
        (tobi_dir / "config.toml").write_text(
            "[tools]\nallow_plugin_management = false\nallow_context_management = false\n",
            encoding="utf-8",
        )
        res2 = await kernel.handle_rpc("thread.create", {"workspace_root": str(ws)})
        st2 = kernel.threads[res2["thread_id"]]
        tool_names2 = {t["name"] for t in st2.registry.schema()}
        assert "plugin" not in tool_names2
        assert "context" not in tool_names2
    finally:
        await kernel.shutdown()


@pytest.mark.asyncio
async def test_plugin_and_context_approval_and_plan_mode_rules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel = _make_kernel(tmp_path, monkeypatch)
    try:
        res = await kernel.handle_rpc(
            "thread.create",
            {"workspace_root": kernel.default_workspace, "approval_policy": "on-request"},
        )
        st = kernel.threads[res["thread_id"]]

        # Read-only & zero-knowledge form actions do not need extra approval under on-request
        for act in ("list", "inspect", "secrets_status", "request_secrets"):
            needs, _ = kernel._needs_approval(st, "plugin", {"action": act})
            assert needs is False, f"expected no approval for plugin({act})"

        # Mutating actions require approval under on-request
        for act in (
            "install",
            "uninstall",
            "enable",
            "disable",
            "configure",
            "reload",
            "reload_thread",
        ):
            needs, _ = kernel._needs_approval(st, "plugin", {"action": act})
            assert needs is True, f"expected approval for plugin({act})"

        # Reversible context actions do not need approval under on-request
        for act in ("inspect", "pin", "unpin", "compact"):
            needs, _ = kernel._needs_approval(st, "context", {"action": act})
            assert needs is False

        # Full Access (approval_policy="never") skips approval
        st.approval_policy = "never"
        needs, _ = kernel._needs_approval(st, "plugin", {"action": "install", "source": "x"})
        assert needs is False
        needs, _ = kernel._needs_approval(st, "plugin", {"action": "reload_thread"})
        assert needs is False

        # Plan Mode allows read-only plugin/context actions and blocks mutating plugin actions
        assert kernel._plan_mode_allows_tool("plugin", {"action": "list"})[0] is True
        assert kernel._plan_mode_allows_tool("plugin", {"action": "secrets_status"})[0] is True
        assert kernel._plan_mode_allows_tool("plugin", {"action": "install"})[0] is False
        assert kernel._plan_mode_allows_tool("plugin", {"action": "reload_thread"})[0] is False
        assert kernel._plan_mode_allows_tool("context", {"action": "compact"})[0] is True
    finally:
        await kernel.shutdown()


@pytest.mark.asyncio
async def test_zero_knowledge_secret_prompt_never_leaks_plaintext(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel = _make_kernel(tmp_path, monkeypatch)
    emitted: list[dict[str, Any]] = []
    try:
        plugin_src = tmp_path / "demo_plugin"
        _write_demo_secret_plugin(plugin_src)
        res = await kernel.handle_rpc("thread.create", {"workspace_root": kernel.default_workspace})
        tid = res["thread_id"]
        st = kernel.threads[tid]
        kernel.subscribe(tid, lambda env: emitted.append(env))

        install_res = await kernel._tool_plugin_manage(
            thread=st,
            thread_id=tid,
            turn_id="trn_0",
            action="install",
            source=str(plugin_src),
        )
        assert install_res["ok"] is True
        assert install_res["plugin_id"] == "demo/secret-tool"
        assert install_res["requires_thread_reload"] is True

        # Reject undeclared secret keys
        bad = await kernel._tool_plugin_manage(
            thread=st,
            thread_id=tid,
            turn_id="trn_1",
            action="request_secrets",
            plugin_id="demo/secret-tool",
            keys=["UNDECLARED_KEY"],
        )
        assert bad["ok"] is False
        assert "Undeclared" in bad["error"]

        # Valid zero-knowledge flow
        secret_plaintext = "sk-live-top-secret-987654321"

        async def _resolve_when_prompted() -> None:
            for _ in range(50):
                if st.pending_secret_prompt is not None:
                    break
                await asyncio.sleep(0.01)
            assert st.pending_secret_prompt is not None
            prompt_id = st.pending_secret_prompt["prompt_id"]
            resolve_res = await kernel.handle_rpc(
                "plugin.secret_prompt.resolve",
                {
                    "thread_id": tid,
                    "prompt_id": prompt_id,
                    "secrets": {
                        "DEMO_API_KEY": secret_plaintext,
                        "EXTRA_IGNORED": "should-not-be-stored",
                    },
                    "reload_plugin": False,
                },
            )
            assert resolve_res["accepted"] is True
            assert resolve_res["configured_keys"] == ["DEMO_API_KEY"]
            assert resolve_res["missing_required_keys"] == []

        tool_task = asyncio.create_task(
            kernel._tool_plugin_manage(
                thread=st,
                thread_id=tid,
                turn_id="trn_1",
                action="request_secrets",
                plugin_id="demo/secret-tool",
                reason="Need API key to run demo service",
            )
        )
        resolver_task = asyncio.create_task(_resolve_when_prompted())
        tool_out, _ = await asyncio.gather(tool_task, resolver_task)

        assert tool_out["ok"] is True
        assert tool_out["status"] == "submitted"
        assert tool_out["configured_keys"] == ["DEMO_API_KEY"]
        assert tool_out["missing_required_keys"] == []

        # Plaintext MUST NOT appear in tool output or any emitted event
        assert secret_plaintext not in json.dumps(tool_out)
        assert secret_plaintext not in json.dumps(emitted)

        # SecretStore MUST hold the real plaintext for the plugin host
        stored = kernel.secret_store.get_allowlisted_secrets("demo/secret-tool", ["DEMO_API_KEY"])
        assert stored == {"DEMO_API_KEY": secret_plaintext}
        assert "EXTRA_IGNORED" not in kernel.secret_store.get_allowlisted_secrets(
            "demo/secret-tool", ["EXTRA_IGNORED"]
        )
    finally:
        await kernel.shutdown()


@pytest.mark.asyncio
async def test_context_tool_inspect_pin_and_compact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel = _make_kernel(tmp_path, monkeypatch)
    try:
        res = await kernel.handle_rpc("thread.create", {"workspace_root": kernel.default_workspace})
        tid = res["thread_id"]
        st = kernel.threads[tid]

        inspect_out = await kernel._tool_context_manage(
            thread=st,
            thread_id=tid,
            turn_id="trn_1",
            action="inspect",
        )
        assert inspect_out["ok"] is True
        assert inspect_out["thread_id"] == tid
        assert inspect_out["context_budget"] > 0

        compact_out = await kernel._tool_context_manage(
            thread=st,
            thread_id=tid,
            turn_id="trn_1",
            action="compact",
            instructions="Keep architecture decisions",
        )
        assert compact_out["ok"] is True
        assert "horizon_step" in compact_out
    finally:
        await kernel.shutdown()


@pytest.mark.asyncio
async def test_plugin_reload_thread_schedules_and_executes_deferred_reload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel = _make_kernel(tmp_path, monkeypatch)
    global_events: list[tuple[str, dict[str, Any]]] = []
    kernel.subscribe_global(lambda ev, payload: global_events.append((ev, payload)))
    try:
        res = await kernel.handle_rpc("thread.create", {"workspace_root": kernel.default_workspace})
        tid = res["thread_id"]
        st = kernel.threads[tid]

        out = await kernel._tool_plugin_manage(
            thread=st,
            thread_id=tid,
            turn_id="trn_1",
            action="reload_thread",
            reload_plugins=False,
            reason="Activate newly installed plugin",
        )
        assert out["ok"] is True
        assert out["scheduled"] is True
        assert st.pending_thread_reload is not None

        req = st.pending_thread_reload
        st.pending_thread_reload = None
        await kernel._execute_deferred_thread_reload(tid, req)

        reloaded = [payload for ev, payload in global_events if ev == "thread.reloaded"]
        assert len(reloaded) == 1
        assert reloaded[0]["old_thread_id"] == tid
        assert reloaded[0]["new_thread_id"] != tid
    finally:
        await kernel.shutdown()
