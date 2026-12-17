"""Tests for safe, deterministic parallel tool execution in AgentLoop & ToolRegistry."""

from __future__ import annotations

import asyncio
import threading
import time

from tobi_harness.kernel import ServerKernel
from tobi_harness.providers import ProviderRequest, ProviderResponse, ToolCallRequest
from tobi_harness.runtime.agent_loop import AgentLoop
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore
from tobi_harness.tools.core import ToolResult
from tobi_harness.tools.registry import ToolRegistry, ToolSpec


class _ScriptedTransport:
    def __init__(self, responses: list[ProviderResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[ProviderRequest] = []

    def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
        return ProviderResponse(text="ok")

    async def complete(self, req: ProviderRequest) -> ProviderResponse:
        self.calls.append(req)
        if self._responses:
            return self._responses.pop(0)
        return ProviderResponse(text="done", prompt_tokens=10, completion_tokens=5)


def _make_kernel(tmp_path, extra_tools: list[ToolSpec] | None = None) -> ServerKernel:
    return ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "sessions"),
        extra_tools=extra_tools or [],
        workspace_root=str(tmp_path),
    )


def test_tool_registry_concurrency_classification(tmp_path):
    reg = ToolRegistry(tmp_path, marketplace=object())

    assert reg.is_concurrency_safe("read_file", {"path": "a.py"}) is True
    assert reg.is_concurrency_safe("grep", {"pattern": "foo"}) is True
    assert reg.is_concurrency_safe("glob", {"pattern": "*.py"}) is True
    assert reg.is_concurrency_safe("archive", {"step_ids": [1]}) is True
    assert reg.is_concurrency_safe("read_conversation", {"thread_id": "thr_1"}) is True
    assert reg.is_concurrency_safe("search_marketplace", {"queries": ["pdf"]}) is True

    assert reg.is_concurrency_safe("apply_patch", {"path": "a.py", "patch": ""}) is False
    assert reg.is_concurrency_safe("shell", {"command": "ls"}) is False
    assert reg.is_concurrency_safe("ask_user_question", {"questions": []}) is False
    assert reg.is_concurrency_safe("render_widget", {"title": "w", "html": "<div/>"}) is False

    assert reg.is_concurrency_safe("memory", {"action": "list"}) is True
    assert reg.is_concurrency_safe("memory", {"action": "read", "name": "x"}) is True
    assert reg.is_concurrency_safe("memory", {"action": "write", "name": "x"}) is False
    assert reg.is_concurrency_safe("memory", {"action": "delete", "name": "x"}) is False

    assert reg.is_concurrency_safe("task", {"action": "list"}) is True
    assert reg.is_concurrency_safe("task", {"action": "status", "task_id": "t1"}) is True
    assert reg.is_concurrency_safe("task", {"action": "logs", "task_id": "t1"}) is True
    assert reg.is_concurrency_safe("task", {"action": "kill", "task_id": "t1"}) is False
    assert reg.is_concurrency_safe("task", {"action": "send_input", "task_id": "t1"}) is False

    assert reg.is_concurrency_safe("subagent", {"action": "spawn", "goal": "g"}) is True
    assert reg.is_concurrency_safe("subagent", {"action": "models"}) is True
    assert reg.is_concurrency_safe("subagent", {"action": "list"}) is True
    assert reg.is_concurrency_safe("subagent", {"action": "status"}) is True
    assert reg.is_concurrency_safe("subagent", {"action": "board_read"}) is True
    assert reg.is_concurrency_safe("subagent", {"action": "cancel"}) is False
    assert reg.is_concurrency_safe("subagent", {"action": "cleanup"}) is False


async def test_async_read_tools_run_concurrently_and_preserve_order(tmp_path):
    entered = 0
    both_entered = asyncio.Event()

    async def _probe_async(slot: int, delay: float) -> ToolResult:
        nonlocal entered
        entered += 1
        if entered == 2:
            both_entered.set()
        # Impossible to proceed if executed sequentially.
        await asyncio.wait_for(both_entered.wait(), timeout=2.0)
        await asyncio.sleep(delay)
        return ToolResult(ok=True, output=f"result-{slot}", tool_name="probe_async")

    spec = ToolSpec(
        name="probe_async",
        description="Parallel async probe",
        input_schema={
            "type": "object",
            "properties": {"slot": {"type": "integer"}, "delay": {"type": "number"}},
            "required": ["slot", "delay"],
            "additionalProperties": False,
        },
        handler=_probe_async,
        concurrency_safe=True,
    )
    kernel = _make_kernel(tmp_path, extra_tools=[spec])
    created = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(tmp_path), "bare": True, "approval_policy": "never"},
    )
    tid = created["thread_id"]
    st = kernel._require_thread(tid)

    transport = _ScriptedTransport(
        [
            ProviderResponse(
                text="Checking both...",
                tool_calls=[
                    ToolCallRequest(
                        id="call_slow_0",
                        name="probe_async",
                        arguments={"slot": 0, "delay": 0.08},
                    ),
                    ToolCallRequest(
                        id="call_fast_1",
                        name="probe_async",
                        arguments={"slot": 1, "delay": 0.0},
                    ),
                ],
            ),
            ProviderResponse(text="All done."),
        ]
    )
    loop = AgentLoop(kernel=kernel, transport=transport, model=st.model)
    await loop.run_turn(st, "turn_p1", "run both", 1)

    events = kernel.store.events_since(tid, 0)
    started_idx = [i for i, e in enumerate(events) if e["event"] == "item.started"]
    completed_tc_idx = [
        i
        for i, e in enumerate(events)
        if e["event"] == "item.completed" and e["payload"].get("kind") == "tool_call"
    ]
    assert len(started_idx) >= 2
    assert len(completed_tc_idx) == 2
    # Both tool_call item.started events happen before the second tool completes (actually before either).
    tc_started_idx = [
        i
        for i, e in enumerate(events)
        if e["event"] == "item.started" and e["payload"].get("kind") == "tool_call"
    ]
    assert max(tc_started_idx) < min(completed_tc_idx)

    # Canonical rendered ledger preserves original tool_call_id order (call_slow_0 then call_fast_1).
    rendered = st.engine.render()
    tool_msgs = [m for m in rendered if m.get("role") == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["call_slow_0", "call_fast_1"]
    assert "result-0" in tool_msgs[0]["content"]
    assert "result-1" in tool_msgs[1]["content"]


async def test_sync_read_tools_offload_to_threads_concurrently(tmp_path):
    barrier = threading.Barrier(2, timeout=2.5)

    def _probe_sync(tag: str) -> ToolResult:
        # Blocks until a second OS thread reaches the barrier simultaneously.
        barrier.wait()
        return ToolResult(ok=True, output=f"sync-{tag}", tool_name="probe_sync")

    spec = ToolSpec(
        name="probe_sync",
        description="Parallel sync probe",
        input_schema={
            "type": "object",
            "properties": {"tag": {"type": "string"}},
            "required": ["tag"],
            "additionalProperties": False,
        },
        handler=_probe_sync,
        concurrency_safe=True,
    )
    kernel = _make_kernel(tmp_path, extra_tools=[spec])
    created = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(tmp_path), "bare": True, "approval_policy": "never"},
    )
    tid = created["thread_id"]
    st = kernel._require_thread(tid)

    transport = _ScriptedTransport(
        [
            ProviderResponse(
                text="",
                tool_calls=[
                    ToolCallRequest(id="c0", name="probe_sync", arguments={"tag": "A"}),
                    ToolCallRequest(id="c1", name="probe_sync", arguments={"tag": "B"}),
                ],
            ),
            ProviderResponse(text="Sync barrier cleared."),
        ]
    )
    loop = AgentLoop(kernel=kernel, transport=transport, model=st.model)
    await loop.run_turn(st, "turn_sync", "sync concurrent", 1)

    tool_msgs = [m for m in st.engine.render() if m.get("role") == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["c0", "c1"]
    assert "sync-A" in tool_msgs[0]["content"]
    assert "sync-B" in tool_msgs[1]["content"]


async def test_parallel_read_waves_respect_serial_mutation_barriers(tmp_path):
    timeline: list[tuple[str, str]] = []
    active = 0
    max_read_wave_1 = 0
    max_read_wave_2 = 0
    wave1_barrier = asyncio.Barrier(2)
    wave2_barrier = asyncio.Barrier(2)

    async def _read_tool(wave: int, name: str) -> ToolResult:
        nonlocal active, max_read_wave_1, max_read_wave_2
        active += 1
        timeline.append(("start", name))
        if wave == 1:
            max_read_wave_1 = max(max_read_wave_1, active)
            await asyncio.wait_for(wave1_barrier.wait(), timeout=2.0)
        else:
            max_read_wave_2 = max(max_read_wave_2, active)
            await asyncio.wait_for(wave2_barrier.wait(), timeout=2.0)
        await asyncio.sleep(0.01)
        timeline.append(("end", name))
        active -= 1
        return ToolResult(ok=True, output=f"read:{name}", tool_name="r_tool")

    async def _mutate_tool(name: str) -> ToolResult:
        nonlocal active
        assert active == 0, "mutating tool must run alone after prior wave completes"
        active += 1
        timeline.append(("start", name))
        await asyncio.sleep(0.02)
        timeline.append(("end", name))
        active -= 1
        return ToolResult(ok=True, output=f"mutate:{name}", tool_name="m_tool", is_edit=True)

    r_spec = ToolSpec(
        name="r_tool",
        description="Read tool",
        input_schema={
            "type": "object",
            "properties": {"wave": {"type": "integer"}, "name": {"type": "string"}},
            "required": ["wave", "name"],
            "additionalProperties": False,
        },
        handler=_read_tool,
        concurrency_safe=True,
    )
    m_spec = ToolSpec(
        name="m_tool",
        description="Mutate tool",
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
            "additionalProperties": False,
        },
        handler=_mutate_tool,
        concurrency_safe=False,
    )
    kernel = _make_kernel(tmp_path, extra_tools=[r_spec, m_spec])
    created = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(tmp_path), "bare": True, "approval_policy": "never"},
    )
    st = kernel._require_thread(created["thread_id"])

    transport = _ScriptedTransport(
        [
            ProviderResponse(
                text="",
                tool_calls=[
                    ToolCallRequest(id="c0", name="r_tool", arguments={"wave": 1, "name": "r1"}),
                    ToolCallRequest(id="c1", name="r_tool", arguments={"wave": 1, "name": "r2"}),
                    ToolCallRequest(id="c2", name="m_tool", arguments={"name": "m1"}),
                    ToolCallRequest(id="c3", name="r_tool", arguments={"wave": 2, "name": "r3"}),
                    ToolCallRequest(id="c4", name="r_tool", arguments={"wave": 2, "name": "r4"}),
                ],
            ),
            ProviderResponse(text="Finished waves."),
        ]
    )
    loop = AgentLoop(kernel=kernel, transport=transport, model=st.model)
    await loop.run_turn(st, "turn_waves", "wave barrier test", 1)

    assert max_read_wave_1 == 2
    assert max_read_wave_2 == 2
    m_start = timeline.index(("start", "m1"))
    m_end = timeline.index(("end", "m1"))
    assert timeline.index(("end", "r1")) < m_start
    assert timeline.index(("end", "r2")) < m_start
    assert timeline.index(("start", "r3")) > m_end
    assert timeline.index(("start", "r4")) > m_end
    assert [m["tool_call_id"] for m in st.engine.render() if m.get("role") == "tool"] == [
        "c0",
        "c1",
        "c2",
        "c3",
        "c4",
    ]


async def test_approval_gated_calls_are_forced_serial(tmp_path):
    in_flight = 0
    max_concurrent = 0

    async def _probe(n: int) -> ToolResult:
        nonlocal in_flight, max_concurrent
        in_flight += 1
        max_concurrent = max(max_concurrent, in_flight)
        await asyncio.sleep(0.02)
        in_flight -= 1
        return ToolResult(ok=True, output=f"ok-{n}", tool_name="safe_probe")

    spec = ToolSpec(
        name="safe_probe",
        description="Safe probe",
        input_schema={
            "type": "object",
            "properties": {"n": {"type": "integer"}},
            "required": ["n"],
            "additionalProperties": False,
        },
        handler=_probe,
        concurrency_safe=True,
    )
    kernel = _make_kernel(tmp_path, extra_tools=[spec])
    created = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(tmp_path), "bare": True, "approval_policy": "always-ask"},
    )
    tid = created["thread_id"]
    st = kernel._require_thread(tid)

    approvals_seen: list[str] = []

    async def _auto_approve() -> None:
        while True:
            pending = kernel.store.list_pending_approvals(tid)
            for ap in pending:
                approvals_seen.append(ap["approval_id"])
                await kernel.handle_rpc(
                    "approval.resolve",
                    {
                        "thread_id": tid,
                        "approval_id": ap["approval_id"],
                        "decision": "allow_once",
                    },
                )
            await asyncio.sleep(0.01)

    approver = asyncio.create_task(_auto_approve())
    try:
        transport = _ScriptedTransport(
            [
                ProviderResponse(
                    text="",
                    tool_calls=[
                        ToolCallRequest(id="a0", name="safe_probe", arguments={"n": 1}),
                        ToolCallRequest(id="a1", name="safe_probe", arguments={"n": 2}),
                    ],
                ),
                ProviderResponse(text="Approved serially."),
            ]
        )
        loop = AgentLoop(kernel=kernel, transport=transport, model=st.model)
        await asyncio.wait_for(loop.run_turn(st, "turn_ap", "serial approval", 1), timeout=3.0)
    finally:
        approver.cancel()
        try:
            await approver
        except asyncio.CancelledError:
            pass

    assert max_concurrent == 1
    assert len(approvals_seen) == 2


async def test_mid_wave_cancellation_completes_ui_and_keeps_ledger_matched(tmp_path):
    both_started = asyncio.Event()
    started_count = 0

    async def _slow_safe(slot: int) -> ToolResult:
        nonlocal started_count
        started_count += 1
        if started_count == 2:
            both_started.set()
        await asyncio.sleep(10)
        return ToolResult(ok=True, output=f"done-{slot}", tool_name="slow_safe")

    spec = ToolSpec(
        name="slow_safe",
        description="Slow parallel tool",
        input_schema={
            "type": "object",
            "properties": {"slot": {"type": "integer"}},
            "required": ["slot"],
            "additionalProperties": False,
        },
        handler=_slow_safe,
        concurrency_safe=True,
    )
    kernel = _make_kernel(tmp_path, extra_tools=[spec])
    created = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(tmp_path), "bare": True, "approval_policy": "never"},
    )
    tid = created["thread_id"]
    st = kernel._require_thread(tid)

    transport = _ScriptedTransport(
        [
            ProviderResponse(
                text="Running parallel slow tools",
                tool_calls=[
                    ToolCallRequest(id="k0", name="slow_safe", arguments={"slot": 0}),
                    ToolCallRequest(id="k1", name="slow_safe", arguments={"slot": 1}),
                ],
            )
        ]
    )
    loop = AgentLoop(kernel=kernel, transport=transport, model=st.model)
    task = asyncio.create_task(loop.run_turn(st, "turn_cancel_wave", "run and cancel", 1))
    await asyncio.wait_for(both_started.wait(), timeout=2.0)
    await asyncio.sleep(0.01)

    task.cancel()
    cancelled = False
    try:
        await task
    except asyncio.CancelledError:
        cancelled = True
    assert cancelled is True

    # Both in-flight tool_call items must receive terminal item.completed(status='cancelled').
    events = kernel.store.events_since(tid, 0)
    started_ids = {
        e["payload"]["item_id"]
        for e in events
        if e["event"] == "item.started" and e["payload"].get("kind") == "tool_call"
    }
    completed_cancelled_ids = {
        e["payload"]["item_id"]
        for e in events
        if e["event"] == "item.completed"
        and e["payload"].get("kind") == "tool_call"
        and e["payload"].get("status") == "cancelled"
    }
    assert len(started_ids) == 2
    assert started_ids == completed_cancelled_ids

    # Canonical ledger must contain matched synthetic cancelled tool results for both k0 & k1.
    tool_msgs = [m for m in st.engine.render() if m.get("role") == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["k0", "k1"]
    assert all("[Cancelled before execution]" in m["content"] for m in tool_msgs)
    assert time.monotonic() > 0
