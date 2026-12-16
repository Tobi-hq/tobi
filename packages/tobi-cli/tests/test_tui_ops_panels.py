"""Headless Textual pilot tests for Tasks/Subagents, Plugins, and Automations panels."""

from __future__ import annotations

from typing import Any

from textual.widgets import Button, Input, OptionList, Static
from tobi_cli.client import RpcClient, make_transport
from tobi_cli.tui_app import (
    _TCSS,
    TobiTuiApp,
    _ImeSafeInput,
    format_disconnect_summary,
    reset_windows_input_mode,
)
from tobi_cli.tui_ops_panels import AutomationsPanel, PluginsPanel, TasksAgentsPanel


async def test_tui_app_reexports_backwards_compatible_symbols() -> None:
    assert "ops-panel" in _TCSS
    assert callable(format_disconnect_summary)
    assert callable(reset_windows_input_mode)
    assert issubclass(_ImeSafeInput, Input)


async def test_ops_tasks_agents_panel_and_live_badges(fake_kernel) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    tasks_store = [
        {
            "task_id": "tsk_1",
            "thread_id": "thr_x",
            "label": "dev server",
            "command": "python -m http.server",
            "status": "running",
            "pid": 12345,
            "is_daemon": True,
            "duration_s": 4.2,
            "tail_preview": "Serving HTTP on 0.0.0.0:8000",
        }
    ]
    runs_store = [
        {
            "run_id": "sub_1",
            "thread_id": "thr_x",
            "profile": "explore",
            "role": "Researcher",
            "goal": "Scan auth modules",
            "status": "running",
            "tool_calls_count": 3,
            "duration_s": 2.5,
            "result_text": "",
        }
    ]
    plugins_store = [
        {
            "plugin_id": "demo-plugin",
            "name": "Demo Plugin",
            "version": "1.2.0",
            "description": "Example stable plugin",
            "tier": "stable",
            "plugin_api": "1",
            "trust_tier": "community",
            "enabled": True,
            "loaded": True,
            "capabilities": ["tools"],
            "secrets_schema": {"API_TOKEN": {"required": False}},
            "requires_new_thread": False,
        }
    ]
    autos_store = [
        {
            "id": "auto_1",
            "name": "Nightly Lint",
            "source": "repo",
            "enabled": False,
            "trust_state": "untrusted",
            "sha256": "deadbeef12345678",
            "trigger": {"kind": "cron", "cron": "0 2 * * *"},
            "prompt": "Run ruff check",
        }
    ]
    auto_runs_store = [
        {
            "run_id": "arun_1",
            "automation_id": "auto_1",
            "automation_name": "Nightly Lint",
            "trigger_kind": "manual",
            "status": "needs_review",
            "worktree_branch": "tobi/auto/arun_1",
            "diff_add": 12,
            "diff_del": 3,
            "diff_files": ["foo.py"],
            "cost_usd": 0.1234,
            "pricing_source": "estimated_ratio",
            "summary": "Fixed lint warnings.",
        }
    ]

    orig_handle_rpc = fake_kernel.handle_rpc

    async def _mock_rpc(method: str, params: dict[str, Any]) -> dict[str, Any]:
        calls.append((method, dict(params)))
        if method == "task.list":
            include_fin = params.get("include_finished", True)
            out = (
                tasks_store if include_fin else [t for t in tasks_store if t["status"] == "running"]
            )
            return {"tasks": out}
        if method == "task.logs":
            return {"task_id": params["task_id"], "output": "LINE1\nLINE2"}
        if method == "task.send_input":
            return {"ok": True}
        if method == "task.kill":
            tasks_store[0]["status"] = "killed"
            return {"task": tasks_store[0]}
        if method == "subagent.list":
            include_fin = params.get("include_finished", True)
            out = runs_store if include_fin else [r for r in runs_store if r["status"] == "running"]
            return {"runs": out}
        if method == "subagent.cancel":
            runs_store[0]["status"] = "cancelled"
            return {"run": runs_store[0]}
        if method == "plugin.list":
            return {
                "plugins": plugins_store,
                "requires_new_thread": any(not p["enabled"] for p in plugins_store),
            }
        if method == "plugin.disable":
            plugins_store[0]["enabled"] = False
            return {"enabled": False}
        if method == "plugin.enable":
            plugins_store[0]["enabled"] = True
            return {"enabled": True}
        if method == "plugin.reload":
            return {"reloaded": True, "requires_new_thread": True}
        if method == "automation.list":
            return {"automations": autos_store}
        if method == "automation.enable":
            autos_store[0]["enabled"] = True
            return {"automation": autos_store[0]}
        if method == "automation.disable":
            autos_store[0]["enabled"] = False
            return {"automation": autos_store[0]}
        if method == "automation.trust":
            autos_store[0]["trust_state"] = "trusted"
            autos_store[0]["enabled"] = True
            return {"automation": autos_store[0]}
        if method == "automation.run.trigger":
            return {"run_id": "arun_2", "run": {"run_id": "arun_2"}}
        if method == "automation.run.list":
            st = params.get("status")
            out = [r for r in auto_runs_store if st is None or r["status"] == st]
            return {"runs": out}
        if method == "automation.run.apply":
            auto_runs_store[0]["status"] = "applied"
            return {"applied": True}
        if method == "automation.run.discard":
            auto_runs_store[0]["status"] = "discarded"
            return {"discarded": True}
        return await orig_handle_rpc(method, params)

    fake_kernel.handle_rpc = _mock_rpc

    client = RpcClient(make_transport("inprocess", kernel=fake_kernel))
    await client.start()
    try:
        created = await client.call("thread.create", {"workspace_root": "."})
        tid = created["thread_id"]
        snap = await client.attach(tid)

        app = TobiTuiApp(client, thread_id=tid, workspace_root=".", snapshot=snap)
        async with app.run_test(size=(120, 38)) as pilot:
            await pilot.pause()
            hdr = str(app.query_one("#header-bar", Static).render())
            assert "tasks:1" in hdr
            assert "agents:1" in hdr
            assert "review:1" in hdr

            # 1. Open /tasks -> verify TasksAgentsPanel, logs, stdin, kill, subagent cancel
            comp = app.query_one("#composer", Input)
            comp.value = "/tasks"
            await pilot.press("enter")
            await pilot.pause()

            panel = app.query_one(TasksAgentsPanel)
            assert panel is not None
            ol = panel.query_one("#ops-list", OptionList)
            assert ol.option_count == 1
            assert "LINE1" in str(panel.query_one("#ops-detail-body", Static).render())

            # Send stdin
            await pilot.press("i")
            await pilot.pause()
            stdin_inp = panel.query_one("#ops-stdin-input", Input)
            stdin_inp.value = "ping"
            await pilot.press("enter")
            await pilot.pause()
            assert any(m == "task.send_input" and p.get("input") == "ping\n" for m, p in calls)

            # Kill task
            await pilot.press("k")
            await pilot.pause()
            assert any(m == "task.kill" and p.get("task_id") == "tsk_1" for m, p in calls)

            # Switch to Subagents tab & cancel
            await pilot.press("2")
            await pilot.pause()
            await pilot.press("k")
            await pilot.pause()
            assert any(m == "subagent.cancel" and p.get("run_id") == "sub_1" for m, p in calls)
            await pilot.press("escape")
            await pilot.pause()

            # Live task.updated notification updates badge cleanly
            app._handle_live_notification(
                {
                    "method": "thread.event",
                    "params": {
                        "event": "task.updated",
                        "payload": {"task": {"task_id": "tsk_live", "status": "running"}},
                    },
                }
            )
            await pilot.pause()
            assert "tasks:1" in str(app.query_one("#header-bar", Static).render())

            # 2. Open /plugins -> toggle & reload
            comp.value = "/plugins"
            await pilot.press("enter")
            await pilot.pause()
            p_panel = app.query_one(PluginsPanel)
            assert p_panel is not None
            await pilot.press("space")
            await pilot.pause()
            assert any(
                m == "plugin.disable" and p.get("plugin_id") == "demo-plugin" for m, p in calls
            )
            assert "frozen" in str(p_panel.query_one("#ops-detail-body", Static).render()).lower()
            await pilot.press("R")
            await pilot.pause()
            assert any(m == "plugin.reload" for m, _ in calls)
            await pilot.press("escape")
            await pilot.pause()

            # 3. Open /automations -> trust, trigger, switch to Review Inbox, verify honest n/a & apply
            comp.value = "/automations"
            await pilot.press("enter")
            await pilot.pause()
            a_panel = app.query_one(AutomationsPanel)
            assert a_panel is not None
            await pilot.press("t")
            await pilot.pause()
            assert any(
                m == "automation.trust" and p.get("automation_id") == "auto_1" for m, p in calls
            )
            await pilot.press("x")
            await pilot.pause()
            assert any(
                m == "automation.run.trigger" and p.get("automation_id") == "auto_1"
                for m, p in calls
            )

            await pilot.press("2")
            await pilot.pause()
            inbox_detail = str(a_panel.query_one("#ops-detail-body", Static).render())
            # Honest cost reporting: pricing_source == "estimated_ratio" -> n/a (never $0.1234)
            assert "Cost: n/a" in inbox_detail
            assert "0.1234" not in inbox_detail

            a_panel.query_one("#ops-run-apply", Button).press()
            await pilot.pause()
            assert any(
                m == "automation.run.apply" and p.get("run_id") == "arun_1" for m, p in calls
            )
            await pilot.press("escape")
            await pilot.pause()
    finally:
        await client.close()
