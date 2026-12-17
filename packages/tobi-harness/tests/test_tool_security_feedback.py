"""Tests ensuring tool security/sandbox/approval failures feed back cleanly to the model."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from tobi_harness.errors import INTERNAL_ERROR, PLUGIN_PERMISSION_DENIED, RpcError
from tobi_harness.providers import ProviderRequest, ProviderResponse, ToolCallRequest
from tobi_harness.runtime.agent_loop import AgentLoop
from tobi_harness.tools.registry import ToolRegistry, ToolSpec


async def test_dispatch_normalizes_rpc_errors_without_raising(workspace: Path) -> None:
    reg = ToolRegistry(workspace_root=str(workspace))

    def deny_tool() -> str:
        raise RpcError(PLUGIN_PERMISSION_DENIED, "plugin lacks net permission")

    def boom_tool() -> str:
        raise RpcError(INTERNAL_ERROR, "downstream timeout")

    reg.register(
        ToolSpec(
            name="deny_tool",
            description="Security-gated tool",
            input_schema={"type": "object"},
            handler=deny_tool,
        )
    )
    reg.register(
        ToolSpec(
            name="boom_tool",
            description="Failing RPC tool",
            input_schema={"type": "object"},
            handler=boom_tool,
        )
    )
    reg.register_deferred_tools(
        [
            ToolSpec(
                name="def_deny",
                description="Deferred security-gated tool",
                input_schema={"type": "object"},
                handler=deny_tool,
            )
        ]
    )
    reg.freeze()

    r_sec = await reg.dispatch("deny_tool", {})
    assert r_sec.ok is False
    assert r_sec.exit_code == 126
    assert r_sec.error == "plugin lacks net permission"
    assert "[Security / Permission Blocked]" in r_sec.output

    r_gen = await reg.dispatch("boom_tool", {})
    assert r_gen.ok is False
    assert r_gen.exit_code == 1
    assert r_gen.error == "downstream timeout"
    assert "[Tool Error]" in r_gen.output

    r_def = await reg.dispatch("call_deferred_tool", {"tool_name": "def_deny", "arguments": {}})
    assert r_def.ok is False
    assert r_def.exit_code == 126
    assert r_def.tool_name == "call_deferred_tool"
    assert r_def.error == "plugin lacks net permission"
    assert "[Security / Permission Blocked]" in r_def.output


async def test_shell_sandbox_block_and_os_denial_feedback(kernel, workspace: Path) -> None:
    created = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "sandbox_policy": "read-only",
            "approval_policy": "never",
            "bare": True,
        },
    )
    st = kernel._require_thread(created["thread_id"])

    fg_blocked = await st.registry.dispatch("shell", {"command": "rm -rf foo.txt"}, thread=st)
    assert fg_blocked.ok is False
    assert fg_blocked.exit_code == 126
    assert "read-only sandbox blocks" in (fg_blocked.error or "")
    assert "[Security / Sandbox Blocked]" in fg_blocked.output
    assert "sandbox_policy=read-only" in fg_blocked.output

    bg_blocked = await st.registry.dispatch(
        "shell", {"command": "rm -rf foo.txt", "background": True}, thread=st
    )
    assert bg_blocked.ok is False
    assert bg_blocked.exit_code == 126
    assert "read-only sandbox blocks" in (bg_blocked.error or "")
    assert "[Security / Sandbox Blocked]" in bg_blocked.output

    # Simulated OS-enforced sandbox denial during subprocess execution
    orig_sandbox = st.registry.sandbox

    class _FakeOsEnforcedSandbox:
        policy = "workspace-write"

        async def run(self, _command: str, *, timeout: float | None = None) -> dict[str, Any]:
            _ = timeout
            return {
                "exit_code": 1,
                "blocked": False,
                "stdout": "",
                "stderr": "sandbox-exec: Operation not permitted",
                "policy": "workspace-write",
                "sandbox_enforcement": {"enforced": True, "backend": "macos-seatbelt"},
            }

    st.registry.sandbox = _FakeOsEnforcedSandbox()
    try:
        os_denied = await st.registry.dispatch(
            "shell", {"command": "touch /etc/forbidden"}, thread=st
        )
    finally:
        st.registry.sandbox = orig_sandbox

    assert os_denied.ok is False
    assert os_denied.exit_code == 1
    assert "[Security / OS Sandbox Note]" in os_denied.output
    assert "macos-seatbelt" in os_denied.output


async def test_execute_tool_denial_feeds_clear_security_message(kernel, workspace: Path) -> None:
    created = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "sandbox_policy": "workspace-write",
            "approval_policy": "always-ask",
            "bare": True,
        },
    )
    tid = created["thread_id"]
    st = kernel._require_thread(tid)

    exec_task = asyncio.create_task(
        kernel._execute_tool(st, "trn_deny_1", "shell", {"command": "git status"})
    )
    for _ in range(50):
        await asyncio.sleep(0.01)
        pend = kernel.store.list_pending_approvals(tid)
        if pend:
            await kernel.handle_rpc(
                "approval.resolve",
                {
                    "thread_id": tid,
                    "approval_id": pend[0]["approval_id"],
                    "decision": "deny",
                },
            )
            break

    res = await exec_task
    assert res.ok is False
    assert res.exit_code == 126
    assert res.error == "denied by user"
    assert "[Security / Approval Denied]" in res.output


async def test_agent_loop_survives_security_rpc_error_and_informs_model(
    kernel, workspace: Path
) -> None:
    created = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    tid = created["thread_id"]
    st = kernel._require_thread(tid)
    events: list[dict[str, Any]] = []
    st.subscribers.append(events.append)

    def net_blocked() -> str:
        raise RpcError(PLUGIN_PERMISSION_DENIED, "plugin lacks net permission")

    reg = ToolRegistry(workspace_root=str(workspace))
    reg.register(
        ToolSpec(
            name="net_fetch",
            description="Fetch remote URL",
            input_schema={"type": "object"},
            handler=net_blocked,
        )
    )
    reg.freeze()
    st.registry = reg

    seen_requests: list[list[dict[str, Any]]] = []

    class _TwoStepTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            _ = req
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            seen_requests.append(list(req.messages))
            if len(seen_requests) == 1:
                return ProviderResponse(
                    text="Trying net_fetch.",
                    tool_calls=[ToolCallRequest(id="call_sec_1", name="net_fetch", arguments={})],
                    prompt_tokens=20,
                    completion_tokens=10,
                )
            return ProviderResponse(
                text="Cannot access network due to plugin permission restriction.",
                prompt_tokens=40,
                completion_tokens=12,
            )

    loop = AgentLoop(kernel=kernel, transport=_TwoStepTransport(), model="test-model")
    await loop.run_turn(st, "trn_sec_loop", "Fetch remote data", 1)

    assert len(seen_requests) == 2
    tool_msgs = [m for m in seen_requests[1] if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert "[Security / Permission Blocked]" in str(tool_msgs[0].get("content") or "")
    assert "plugin lacks net permission" in str(tool_msgs[0].get("content") or "")
    assert not any(ev.get("event") == "turn.failed" for ev in events)


async def test_agent_loop_normalizes_direct_execute_tool_rpc_error(
    kernel, workspace: Path, monkeypatch
) -> None:
    created = await kernel.handle_rpc(
        "thread.create",
        {"workspace_root": str(workspace), "bare": True, "approval_policy": "never"},
    )
    tid = created["thread_id"]
    st = kernel._require_thread(tid)

    async def direct_rpc_fail(state, turn_id, name, args):
        _ = (state, turn_id, name, args)
        raise RpcError(PLUGIN_PERMISSION_DENIED, "sandbox session denied")

    monkeypatch.setattr(kernel, "_execute_tool", direct_rpc_fail)

    seen_requests: list[list[dict[str, Any]]] = []

    class _RecoverTransport:
        def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
            _ = req
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            seen_requests.append(list(req.messages))
            if len(seen_requests) == 1:
                return ProviderResponse(
                    text="Trying shell.",
                    tool_calls=[
                        ToolCallRequest(id="call_dir_1", name="shell", arguments={"command": "ls"})
                    ],
                )
            return ProviderResponse(text="Recovered after security error feedback.")

    loop = AgentLoop(kernel=kernel, transport=_RecoverTransport(), model="test-model")
    await loop.run_turn(st, "trn_dir_sec", "List files", 1)

    assert len(seen_requests) == 2
    tool_msgs = [m for m in seen_requests[1] if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert "[Security / Permission Blocked]" in str(tool_msgs[0].get("content") or "")
    assert "sandbox session denied" in str(tool_msgs[0].get("content") or "")
