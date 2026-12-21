"""Tests for the model-callable ``automation`` tool and its safety guardrails."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tobi_harness.kernel import ServerKernel
from tobi_harness.stores import ArchiveStore, SessionStore


def _make_kernel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ServerKernel, Path]:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    ws = tmp_path / "ws"
    ws.mkdir()
    kernel = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "sessions"),
        workspace_root=str(ws),
    )
    return kernel, ws


@pytest.mark.asyncio
async def test_automation_tool_crud_and_guardrails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel, ws = _make_kernel(tmp_path, monkeypatch)
    created = await kernel._rpc_thread_create({"workspace_root": str(ws)})
    tid = created["thread_id"]
    st = kernel.threads[tid]

    # Tool is registered on the frozen registry with concurrency check for read-only actions
    assert "automation" in st.registry._tools
    assert st.registry.is_concurrency_safe("automation", {"action": "list"}) is True
    assert st.registry.is_concurrency_safe("automation", {"action": "create"}) is False

    # Create a scheduled automation
    res_create = await kernel._tool_automation_manage(
        thread=st,
        thread_id=tid,
        turn_id="t1",
        action="create",
        name="Morning Summary",
        prompt="Summarize yesterday's commits.",
        cron="0 9 * * *",
    )
    assert res_create["ok"] is True
    aid = str(res_create["automation"]["id"])
    assert aid

    # List & get
    res_list = await kernel._tool_automation_manage(
        thread=st, thread_id=tid, turn_id="t1", action="list"
    )
    assert res_list["ok"] is True
    assert res_list["count"] == 1
    assert res_list["automations"][0]["name"] == "Morning Summary"

    # Disable & update
    res_dis = await kernel._tool_automation_manage(
        thread=st, thread_id=tid, turn_id="t1", action="disable", automation_id=aid
    )
    assert res_dis["ok"] is True
    assert res_dis["automation"]["enabled"] is False

    res_upd = await kernel._tool_automation_manage(
        thread=st,
        thread_id=tid,
        turn_id="t1",
        action="update",
        automation_id=aid,
        name="Weekday Summary",
    )
    assert res_upd["ok"] is True
    upd_auto = res_upd["automation"]
    upd_name = upd_auto.get("name") or (upd_auto.get("definition") or {}).get("name")
    assert upd_name == "Weekday Summary"

    # Trust is strictly forbidden for models
    res_trust = await kernel._tool_automation_manage(
        thread=st, thread_id=tid, turn_id="t1", action="trust", automation_id=aid
    )
    assert res_trust["ok"] is False
    assert "SHA-256" in res_trust["error"]

    # Subagents & background automation runs cannot mutate automations
    fake_sub: Any = SimpleNamespace(
        thread_id=tid,
        workspace_root=str(ws),
        subagent_run_id="sub_1",
        run_id=None,
        plan_mode=False,
    )
    res_sub = await kernel._tool_automation_manage(
        thread=fake_sub,
        thread_id=tid,
        turn_id="t2",
        action="delete",
        automation_id=aid,
    )
    assert res_sub["ok"] is False
    assert "not allowed" in res_sub["error"]

    # Plan Mode blocks mutating actions
    st.plan_mode = True
    res_plan = await kernel._tool_automation_manage(
        thread=st, thread_id=tid, turn_id="t2", action="delete", automation_id=aid
    )
    assert res_plan["ok"] is False
    st.plan_mode = False

    # Approval check gates mutating actions under on-request, allows read-only
    needs_read, _ = kernel._needs_approval(st, "automation", {"action": "list"})
    needs_mut, reason = kernel._needs_approval(st, "automation", {"action": "create"})
    assert needs_read is False
    assert needs_mut is True
    assert "automation" in reason

    # Delete cleans up cleanly
    res_del = await kernel._tool_automation_manage(
        thread=st, thread_id=tid, turn_id="t3", action="delete", automation_id=aid
    )
    assert res_del["ok"] is True
