"""Tests for Tobi Intelligent UI (`render_widget`, `ui.intelligent_ui`, and `intelligent-ui` skill)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tobi_harness.kernel import ServerKernel
from tobi_harness.runtime.lazy_context import discover_skills
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def _make_kernel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ServerKernel, Path]:
    home = tmp_path / "home"
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("TOBI_HOME", str(home))
    k = ServerKernel(
        store=SessionStore(home / "sessions.sqlite"),
        archive=ArchiveStore(home / "sessions"),
        workspace_root=str(ws),
    )
    return k, ws


def test_builtin_intelligent_ui_skill_discovered(tmp_path: Path) -> None:
    skills = discover_skills(str(tmp_path))
    names = {s["label"] for s in skills}
    assert "intelligent-ui" in names


async def test_intelligent_ui_setting_modes_and_frozen_toolset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, ws = _make_kernel(tmp_path, monkeypatch)

    # 1. Default / Auto includes render_widget
    tc_auto = await k.handle_rpc("thread.create", {"workspace_root": str(ws)})
    st_auto = k._require_thread(tc_auto["thread_id"])
    assert "render_widget" in st_auto.registry.names()

    # 2. On request keeps render_widget registered with on-request description
    cfg_on_req = await k.handle_rpc(
        "config.set", {"key": "ui.intelligent_ui", "value": "On request", "scope": "user"}
    )
    assert cfg_on_req["requires_new_thread"] is True
    tc_req = await k.handle_rpc("thread.create", {"workspace_root": str(ws)})
    st_req = k._require_thread(tc_req["thread_id"])
    assert "render_widget" in st_req.registry.names()
    spec_req = next(s for s in st_req.registry.schema() if s["name"] == "render_widget")
    assert "ONLY when the user explicitly requests" in spec_req["description"]

    # 3. Off omits render_widget from newly created thread's frozen toolset, leaving active threads frozen
    await k.handle_rpc("config.set", {"key": "ui.intelligent_ui", "value": "Off", "scope": "user"})
    assert "render_widget" in st_auto.registry.names()
    tc_off = await k.handle_rpc("thread.create", {"workspace_root": str(ws)})
    st_off = k._require_thread(tc_off["thread_id"])
    assert "render_widget" not in st_off.registry.names()


async def test_render_widget_emits_persisted_item_and_validates_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, ws = _make_kernel(tmp_path, monkeypatch)
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(ws), "plan_mode": True})
    tid = tc["thread_id"]
    st = k._require_thread(tid)

    events: list[dict] = []
    unsub = k.subscribe(tid, events.append)

    res = await k._execute_tool(
        st,
        "turn_w1",
        "render_widget",
        {
            "title": "Bill Splitter",
            "html": "<div>Hello</div><script>window.tobi.sendPrompt('ok');</script>",
            "summary": "Interactive split-bill widget",
            "height": 2000,
        },
    )
    unsub()

    assert res.ok is True
    out = json.loads(res.output)
    assert out["rendered"] is True
    assert out["title"] == "Bill Splitter"
    assert "html" not in out  # never echo HTML back into context tokens

    widget_evs = [
        e for e in events if e["event"] == "item.completed" and e["payload"].get("kind") == "widget"
    ]
    assert len(widget_evs) == 1
    widget_obj = widget_evs[0]["payload"]["widget"]
    assert widget_obj["widget_id"] == out["widget_id"]
    assert widget_obj["height"] == 900  # clamped cleanly
    assert widget_obj["summary"] == "Interactive split-bill widget"

    # Persisted event replays cleanly on thread.attach(since_seq=0)
    attach = await k.handle_rpc("thread.attach", {"thread_id": tid, "since_seq": 0})
    replayed = [
        e
        for e in attach["replay_events"]
        if e["event"] == "item.completed" and e["payload"].get("kind") == "widget"
    ]
    assert len(replayed) == 1

    # Warn on external URLs
    res_ext = await k._execute_tool(
        st,
        "turn_w1",
        "render_widget",
        {
            "title": "External",
            "html": '<script src="https://cdn.example.com/lib.js"></script>',
        },
    )
    assert res_ext.ok is True
    assert "warning" in json.loads(res_ext.output)

    # Reject empty/oversized HTML
    res_empty = await k._execute_tool(
        st, "turn_w1", "render_widget", {"title": "Empty", "html": "   "}
    )
    assert res_empty.ok is False

    res_big = await k._execute_tool(
        st, "turn_w1", "render_widget", {"title": "Huge", "html": "x" * (260 * 1024)}
    )
    assert res_big.ok is False
