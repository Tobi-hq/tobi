"""Unit & integration tests for `/goal` (Goal Mode) persistence, mutual exclusion, and loop."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tobi_harness.providers import ProviderRequest, ProviderResponse, ToolCallRequest
from tobi_harness.runtime.agent_loop import DEFAULT_GOAL_MAX_STEPS, AgentLoop


async def test_goal_mode_persistence_mutual_exclusion_and_rehydration(
    kernel, workspace: Path
) -> None:
    created = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "bare": True,
            "approval_policy": "never",
            "goal_mode": True,
        },
    )
    tid = created["thread_id"]
    assert created["goal_mode"] is True
    assert created["plan_mode"] is False

    st = kernel._require_thread(tid)
    orig_prefix = st.static_prefix
    events: list[dict[str, Any]] = []
    st.subscribers.append(events.append)

    # Switching to plan_mode automatically clears goal_mode
    cfg_plan = await kernel.handle_rpc("thread.configure", {"thread_id": tid, "plan_mode": True})
    assert cfg_plan["plan_mode"] is True
    assert cfg_plan["goal_mode"] is False
    assert st.plan_mode is True
    assert st.goal_mode is False

    # Switching back to goal_mode automatically clears plan_mode without mutating static_prefix
    cfg_goal = await kernel.handle_rpc("thread.configure", {"thread_id": tid, "goal_mode": True})
    assert cfg_goal["goal_mode"] is True
    assert cfg_goal["plan_mode"] is False
    assert st.goal_mode is True
    assert st.plan_mode is False
    assert st.static_prefix == orig_prefix

    # Evict in-memory thread and rehydrate from SQLite to confirm persistence
    kernel.threads.pop(tid, None)
    attached = await kernel.handle_rpc("thread.attach", {"thread_id": tid, "since_seq": 0})
    assert attached["goal_mode"] is True
    assert attached["plan_mode"] is False


async def test_goal_slash_command_global_and_active_thread(kernel, workspace: Path) -> None:
    cmds = await kernel.handle_rpc("command.list", {})
    names = [c["name"] for c in cmds["commands"]]
    assert "goal" in names

    # Before any thread exists: /goal, /goal on, /goal status, /goal <task>
    res_toggle_new = await kernel.handle_rpc("command.execute", {"command": "goal"})
    assert res_toggle_new["kind"] == "message"
    assert res_toggle_new["goal_mode"] is True
    assert res_toggle_new["plan_mode"] is False

    res_status_new = await kernel.handle_rpc(
        "command.execute", {"command": "goal", "args": "status"}
    )
    assert "OFF" in res_status_new["output"]

    res_task_new = await kernel.handle_rpc(
        "command.execute", {"command": "goal", "args": "Fix all flaky tests"}
    )
    assert res_task_new["kind"] == "prompt"
    assert res_task_new["goal_mode"] is True
    assert res_task_new["plan_mode"] is False
    assert res_task_new["prompt"] == "Fix all flaky tests"

    # Active thread: toggle, explicit on/off, status, and /goal <task>
    thr = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    tid = thr["thread_id"]
    st = kernel._require_thread(tid)
    assert st.goal_mode is False

    res_on = await kernel.handle_rpc(
        "command.execute", {"thread_id": tid, "command": "goal", "args": "on"}
    )
    assert res_on["goal_mode"] is True
    assert res_on["plan_mode"] is False
    assert st.goal_mode is True

    res_stat = await kernel.handle_rpc(
        "command.execute", {"thread_id": tid, "command": "goal", "args": "status"}
    )
    assert "ON" in res_stat["output"]

    res_off = await kernel.handle_rpc(
        "command.execute", {"thread_id": tid, "command": "goal", "args": "off"}
    )
    assert res_off["goal_mode"] is False
    assert st.goal_mode is False

    # Running /goal <task> enables goal_mode on the thread and dispatches prompt
    res_run = await kernel.handle_rpc(
        "command.execute",
        {"thread_id": tid, "command": "goal", "args": "Refactor parser cleanly"},
    )
    assert res_run["kind"] == "prompt"
    assert res_run["goal_mode"] is True
    assert res_run["plan_mode"] is False
    assert st.goal_mode is True


async def test_turn_start_injects_goal_reminder_without_mutating_static_prefix(
    kernel, workspace: Path
) -> None:
    thr = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "bare": True,
            "approval_policy": "never",
            "goal_mode": True,
        },
    )
    tid = thr["thread_id"]
    st = kernel._require_thread(tid)
    orig_prefix = st.static_prefix

    seen: dict[str, Any] = {}

    async def fake_runner(**kw):
        seen["prompt"] = kw["prompt"]
        seen["prefix"] = kw["thread"].static_prefix
        return {"assistant_text": "Done.\n[GOAL_COMPLETE]", "tool_calls": [], "usage": {}}

    kernel.agent_runner = fake_runner
    await kernel.handle_rpc("turn.start", {"thread_id": tid, "prompt": "Ship the release script"})
    for _ in range(50):
        import asyncio

        await asyncio.sleep(0.01)
        if st.active_turn_id is None:
            break

    assert "Goal Mode is ACTIVE" in seen["prompt"]
    assert "[GOAL_COMPLETE]" in seen["prompt"]
    assert seen["prefix"] == orig_prefix


async def test_agent_loop_goal_continuation_and_completion_markers(kernel, workspace: Path) -> None:
    (workspace / "hello.txt").write_text("hi\n", encoding="utf-8")
    thr = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "bare": True,
            "approval_policy": "never",
            "goal_mode": True,
        },
    )
    tid = thr["thread_id"]
    st = kernel._require_thread(tid)

    # 1. Early stop without completion marker triggers goal_continuation.md until [GOAL_COMPLETE]
    seen_reqs: list[list[dict[str, Any]]] = []

    class _EarlyStopThenVerifyTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            _ = req
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            seen_reqs.append(list(req.messages))
            if len(seen_reqs) == 1:
                # Model stops prematurely with plain prose (no tool calls, no marker)
                return ProviderResponse(text="I started checking the files.")
            if len(seen_reqs) == 2:
                # After continuation nudge, model reads hello.txt then finishes with marker
                return ProviderResponse(
                    text="Verifying file.",
                    tool_calls=[
                        ToolCallRequest(
                            id="call_g1", name="read_file", arguments={"path": "hello.txt"}
                        )
                    ],
                )
            return ProviderResponse(text="All checks verified.\n[GOAL_COMPLETE]")

    loop = AgentLoop(kernel=kernel, transport=_EarlyStopThenVerifyTransport(), model="test-model")
    assert loop._resolve_settings(st)["goal_max_steps"] >= DEFAULT_GOAL_MAX_STEPS

    await loop.run_turn(st, "trn_goal_cont", "Check and verify hello.txt", 1)
    assert len(seen_reqs) == 3
    assert any(
        m.get("role") == "user" and "[Goal Mode Check]" in str(m.get("content") or "")
        for m in seen_reqs[1]
    )

    # 2. [GOAL_BLOCKED] stops immediately without extra continuation retries
    blocked_calls = 0

    class _BlockedTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            _ = req
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            nonlocal blocked_calls
            blocked_calls += 1
            return ProviderResponse(text="Missing API key.\n[GOAL_BLOCKED]")

    loop_blk = AgentLoop(kernel=kernel, transport=_BlockedTransport(), model="test-model")
    await loop_blk.run_turn(st, "trn_goal_blk", "Deploy", st.turn_index + 1)
    assert blocked_calls == 1

    # 3. Respects max_goal_continuations cap (never infinite-loops)
    capped_calls = 0

    class _NeverStopsTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            _ = req
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            nonlocal capped_calls
            capped_calls += 1
            return ProviderResponse(text="Still thinking without marker.")

    (workspace / ".tobi").mkdir(exist_ok=True)
    (workspace / ".tobi" / "config.toml").write_text(
        "[agent]\nmax_goal_continuations = 2\n", encoding="utf-8"
    )
    loop_cap = AgentLoop(kernel=kernel, transport=_NeverStopsTransport(), model="test-model")
    await loop_cap.run_turn(st, "trn_goal_cap", "Do work", st.turn_index + 1)
    # 1 initial response + 2 continuation nudges = 3 calls
    assert capped_calls == 3
