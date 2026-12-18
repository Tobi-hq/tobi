"""Unit tests for R2-Batch 1 kernel approval, policy wiring, subagent inheritance, and LLM approver fixes.

Covers:
- R2-P0-2 + R2-P2-8: DockerSandboxSession wired into ToolRegistry; thread.configure calls
  sandbox_session.set_policy() atomically and clears allow_thread_tools on tightening.
- R2-P1-7: Eliminate approval/sandbox split-brain (hard-blocked shell/apply_patch/memory
  short-circuit directly with exit_code=126 without prompting or mutating allow_thread_tools).
- R2-P1-8: Scoped allow_thread for shell (never bypasses always-ask, Layer-1 invariants,
  high-risk commands, outside-workspace escapes, or [permissions].ask; cleared on tightening).
- R2-P1-9: Subagent inherits parent sandbox_backend + sandbox_session; resuming child
  propagates tightened parent sandbox_policy / approval_policy down to child.
- R2-P2-7: [permissions].deny enforces blocked_in_sandbox=True even under danger-full-access.
- R2-P2-9: memory(action="write"|"delete") gated under plan_mode, read-only, and on-request.
- R2-P2-11: is_hard_disallowed_for_llm_allow rejects assessment.has_structural_invariant.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tobi_harness.errors import SANDBOX_SWITCH_FORBIDDEN, RpcError
from tobi_harness.kernel import ServerKernel
from tobi_harness.kernel.approval_rules import PermissionsConfig, classify_command_risk
from tobi_harness.kernel.llm_approver import (
    evaluate_llm_approval,
    is_hard_disallowed_for_llm_allow,
)
from tobi_harness.sandbox.docker_backend import DockerSandboxSession

# ---------------------------------------------------------------------------
# R2-P0-2 + R2-P2-8: Docker sandbox wiring & thread.configure policy sync
# ---------------------------------------------------------------------------


async def test_docker_sandbox_session_wired_into_tool_registry(
    kernel: ServerKernel, workspace: Path
) -> None:
    docker_sess = DockerSandboxSession(
        thread_id="thr_dkr_1",
        workspace_root=str(workspace),
        policy="workspace-write",
        backend_id="docker",
    )
    st = kernel._new_thread_state(
        thread_id="thr_dkr_1",
        workspace_root=str(workspace),
        title="docker test",
        model="gpt-5",
        provider_protocol="openai-responses",
        profile_name="frontier-cloud",
        billing_mode="pay_as_you_go",
        sandbox_policy="workspace-write",
        approval_policy="never",
        frozen_toolset_digest="",
        static_prefix="sys",
        sandbox_backend="docker",
        sandbox_session=docker_sess,
    )
    assert st.sandbox_backend == "docker"
    assert st.sandbox_session is docker_sess
    assert st.registry.sandbox is docker_sess

    # Verify shell tool executes via DockerSandboxSession.run rather than host SandboxLauncher
    captured: list[str] = []

    async def fake_run(argv: Any, **kwargs: Any) -> dict[str, Any]:
        captured.append(str(kwargs.get("command") or argv))
        return {
            "exit_code": 0,
            "stdout": "ran-in-docker",
            "stderr": "",
            "timed_out": False,
            "blocked": False,
            "policy": docker_sess.policy,
        }

    docker_sess.run = fake_run  # type: ignore[method-assign]
    res = await st.registry.dispatch("shell", {"command": "echo hi"}, thread=st, turn="t1")
    assert res.ok is True
    assert "ran-in-docker" in res.output
    assert captured == ["echo hi"]


async def test_thread_configure_calls_set_policy_and_clears_allow_thread_on_tighten(
    kernel: ServerKernel, workspace: Path
) -> None:
    created = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "sandbox_policy": "workspace-write",
            "approval_policy": "on-request",
        },
    )
    tid = created["thread_id"]
    st = kernel._require_thread(tid)

    # Swap in a DockerSandboxSession with tracked set_policy calls
    docker_sess = DockerSandboxSession(
        thread_id=tid,
        workspace_root=str(workspace),
        policy="workspace-write",
        backend_id="docker",
    )
    calls: list[str] = []
    orig_set_policy = getattr(docker_sess, "set_policy", None)

    def tracked_set_policy(new_pol: str) -> None:
        calls.append(new_pol)
        if callable(orig_set_policy):
            orig_set_policy(new_pol)
        else:
            docker_sess.policy = new_pol
            docker_sess._fs_helper.policy = new_pol

    docker_sess.set_policy = tracked_set_policy  # type: ignore[attr-defined]
    st.sandbox_backend = "docker"
    st.sandbox_session = docker_sess
    st.allow_thread_tools.add("shell:npm install")
    st.allow_thread_tools.add("memory")

    # Tightening sandbox_policy (workspace-write -> read-only) syncs session and clears allowances
    await kernel.handle_rpc(
        "thread.configure",
        {"thread_id": tid, "sandbox_policy": "read-only"},
    )
    assert calls == ["read-only"]
    assert st.sandbox_policy == "read-only"
    assert st.sandbox.policy == "read-only"
    assert docker_sess._fs_helper.policy == "read-only"
    assert st.allow_thread_tools == set()

    # Relaxing sandbox_policy (read-only -> workspace-write) keeps existing allowances
    st.allow_thread_tools.add("shell:pytest")
    await kernel.handle_rpc(
        "thread.configure",
        {"thread_id": tid, "sandbox_policy": "workspace-write"},
    )
    assert calls == ["read-only", "workspace-write"]
    assert "shell:pytest" in st.allow_thread_tools

    # Tightening approval_policy (on-request -> always-ask) clears allow_thread_tools
    await kernel.handle_rpc(
        "thread.configure",
        {"thread_id": tid, "approval_policy": "always-ask"},
    )
    assert st.approval_policy == "always-ask"
    assert st.allow_thread_tools == set()


async def test_thread_configure_atomic_when_set_policy_rejects(
    kernel: ServerKernel, workspace: Path
) -> None:
    created = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "sandbox_policy": "workspace-write",
            "approval_policy": "on-request",
        },
    )
    tid = created["thread_id"]
    st = kernel._require_thread(tid)

    class _RejectingSession:
        policy = "workspace-write"
        fs_mode = "proxied"

        def set_policy(self, new_policy: str) -> None:
            raise RpcError(SANDBOX_SWITCH_FORBIDDEN, "remote backend cannot switch policy")

    st.sandbox_session = _RejectingSession()
    with pytest.raises(RpcError) as exc_info:
        await kernel.handle_rpc(
            "thread.configure",
            {"thread_id": tid, "sandbox_policy": "read-only"},
        )
    assert exc_info.value.code == SANDBOX_SWITCH_FORBIDDEN
    # State must remain unchanged on rejection
    assert st.sandbox_policy == "workspace-write"
    assert st.sandbox.policy == "workspace-write"


# ---------------------------------------------------------------------------
# R2-P1-7: Eliminate approval/sandbox split-brain
# ---------------------------------------------------------------------------


async def test_hard_blocked_shell_never_prompts_or_mutates_allow_thread(
    kernel: ServerKernel, workspace: Path
) -> None:
    (workspace / "hello.txt").write_text("hello\n", encoding="utf-8")
    created = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "sandbox_policy": "read-only",
            "approval_policy": "on-request",
        },
    )
    tid = created["thread_id"]
    st = kernel._require_thread(tid)

    prompted = False

    async def fail_if_prompted(*_a: Any, **_kw: Any) -> str:
        nonlocal prompted
        prompted = True
        return "allow_thread"

    kernel._request_approval = fail_if_prompted  # type: ignore[method-assign]

    res = await kernel._execute_tool(st, "turn_1", "shell", {"command": "rm hello.txt"})
    assert prompted is False
    assert res.ok is False
    assert res.exit_code == 126
    assert "Sandbox Blocked" in res.output
    assert "shell" not in st.allow_thread_tools
    assert (workspace / "hello.txt").exists()

    # Also short-circuit apply_patch and memory(write) in read-only without prompting
    res_patch = await kernel._execute_tool(
        st, "turn_1", "apply_patch", {"patch": "*** Begin Patch\n*** End Patch"}
    )
    assert prompted is False
    assert res_patch.ok is False
    assert res_patch.exit_code == 126
    assert "Sandbox Blocked" in res_patch.output

    res_mem = await kernel._execute_tool(
        st,
        "turn_1",
        "memory",
        {"action": "write", "scope": "project", "name": "MEMORY.md", "content": "x"},
    )
    assert prompted is False
    assert res_mem.ok is False
    assert res_mem.exit_code == 126
    assert "Sandbox Blocked" in res_mem.output


# ---------------------------------------------------------------------------
# R2-P1-8: Scoped allow_thread for shell
# ---------------------------------------------------------------------------


async def test_allow_thread_shell_scoped_to_safe_prefix(
    kernel: ServerKernel, workspace: Path
) -> None:
    (workspace / ".tobi").mkdir(exist_ok=True)
    (workspace / ".tobi" / "config.toml").write_text(
        '[permissions]\nask = ["git push"]\n',
        encoding="utf-8",
    )
    created = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "sandbox_policy": "workspace-write",
            "approval_policy": "on-request",
        },
    )
    tid = created["thread_id"]
    st = kernel._require_thread(tid)

    # Approve `npm install lodash` with allow_thread
    kernel._record_thread_allow(st, "shell", {"command": "npm install lodash"})
    assert "shell" not in st.allow_thread_tools
    assert "shell:npm install" in st.allow_thread_tools

    # Matching prefix does not require approval
    need_match, _ = kernel._needs_approval(st, "shell", {"command": "npm install axios"})
    assert need_match is False

    # Unrelated command still requires approval
    need_other, _ = kernel._needs_approval(st, "shell", {"command": "curl https://example.com"})
    assert need_other is True

    # Destructive / high-risk commands still require approval
    need_rm, _ = kernel._needs_approval(st, "shell", {"command": "rm -rf build"})
    assert need_rm is True

    # Layer-1 structural invariants still require approval even with matching prefix
    need_compound, _ = kernel._needs_approval(
        st, "shell", {"command": "npm install axios && rm -rf /"}
    )
    assert need_compound is True

    need_eval, _ = kernel._needs_approval(st, "shell", {"command": 'python -c "import os"'})
    assert need_eval is True

    # Outside-workspace escape still requires approval
    need_escape, _ = kernel._needs_approval(st, "shell", {"command": "cat ../../etc/passwd"})
    assert need_escape is True

    # [permissions].ask override still requires approval
    need_ask, _ = kernel._needs_approval(st, "shell", {"command": "git push origin main"})
    assert need_ask is True

    # High-risk / inline-eval allow_thread never records any thread-level allowance
    st.allow_thread_tools.clear()
    kernel._record_thread_allow(st, "shell", {"command": "rm -rf build"})
    kernel._record_thread_allow(st, "shell", {"command": 'python -c "print(1)"'})
    assert st.allow_thread_tools == set()


async def test_allow_thread_never_bypasses_always_ask(
    kernel: ServerKernel, workspace: Path
) -> None:
    created = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "sandbox_policy": "workspace-write",
            "approval_policy": "always-ask",
        },
    )
    tid = created["thread_id"]
    st = kernel._require_thread(tid)

    kernel._record_thread_allow(st, "shell", {"command": "pytest -q"})
    kernel._record_thread_allow(st, "read_file", {"path": "hello.txt"})
    assert st.allow_thread_tools == set()

    # Even if an entry existed in allow_thread_tools, always-ask still requires approval
    st.allow_thread_tools.add("shell:pytest")
    st.allow_thread_tools.add("read_file")
    need_sh, _ = kernel._needs_approval(st, "shell", {"command": "pytest -q"})
    need_rf, _ = kernel._needs_approval(st, "read_file", {"path": "hello.txt"})
    assert need_sh is True
    assert need_rf is True


# ---------------------------------------------------------------------------
# R2-P1-9: Subagent sandbox inheritance & tightened policy propagation
# ---------------------------------------------------------------------------


async def test_subagent_inherits_docker_sandbox_and_propagates_tightened_policy(
    kernel: ServerKernel, workspace: Path
) -> None:
    created = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "sandbox_policy": "workspace-write",
            "approval_policy": "never",
        },
    )
    parent_tid = created["thread_id"]
    parent_st = kernel._require_thread(parent_tid)

    docker_sess = DockerSandboxSession(
        thread_id=parent_tid,
        workspace_root=str(workspace),
        policy="workspace-write",
        backend_id="docker",
    )
    parent_st.sandbox_backend = "docker"
    parent_st.sandbox_session = docker_sess

    async def fake_runner(**kw: Any) -> dict[str, Any]:
        return {"assistant_text": "ok", "tool_calls": [], "usage": {}}

    kernel.agent_runner = fake_runner

    spawn_res = await kernel.subagent_manager.spawn(
        parent_st,
        goal="inspect repo",
        profile="default",
        background=False,
    )
    assert spawn_res["ok"] is True
    run_id = spawn_res["run"]["run_id"]
    child_tid = spawn_res["run"]["child_thread_id"]
    child_st = kernel._require_thread(child_tid)

    # Child inherited parent's docker backend & session into its ToolRegistry
    assert child_st.sandbox_backend == "docker"
    assert child_st.sandbox_session is docker_sess
    assert child_st.registry.sandbox is docker_sess

    # Now tighten parent's policies (workspace-write -> read-only, never -> always-ask)
    child_st.allow_thread_tools.add("shell:pytest")
    await kernel.handle_rpc(
        "thread.configure",
        {
            "thread_id": parent_tid,
            "sandbox_policy": "read-only",
            "approval_policy": "always-ask",
        },
    )

    # Resume child via send_message -> tightened policies must propagate to child
    msg_res = await kernel.subagent_manager.send_message(
        run_id,
        "follow-up check",
        background=False,
    )
    assert msg_res["ok"] is True
    assert child_st.sandbox_policy == "read-only"
    assert child_st.sandbox.policy == "read-only"
    assert child_st.approval_policy == "always-ask"
    assert child_st.allow_thread_tools == set()


# ---------------------------------------------------------------------------
# R2-P2-7: [permissions].deny enforced under danger-full-access
# ---------------------------------------------------------------------------


async def test_permissions_deny_enforced_under_danger_full_access(
    kernel: ServerKernel, workspace: Path
) -> None:
    perms = PermissionsConfig(deny=("curl *",))
    assessment = classify_command_risk(
        "curl https://evil.example.com",
        policy="danger-full-access",
        workspace_root=str(workspace),
        permissions_config=perms,
    )
    assert assessment.permission_override == "deny"
    assert assessment.blocked_in_sandbox is True
    assert assessment.level == "blocked"

    # End-to-end through _execute_tool under Full Access (danger-full-access + never)
    (workspace / ".tobi").mkdir(exist_ok=True)
    (workspace / ".tobi" / "config.toml").write_text(
        '[permissions]\ndeny = ["curl *"]\n',
        encoding="utf-8",
    )
    created = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "sandbox_policy": "danger-full-access",
            "approval_policy": "never",
        },
    )
    st = kernel._require_thread(created["thread_id"])
    res = await kernel._execute_tool(
        st, "turn_1", "shell", {"command": "curl https://evil.example.com"}
    )
    assert res.ok is False
    assert res.exit_code == 126
    assert "[permissions].deny" in res.error


# ---------------------------------------------------------------------------
# R2-P2-9: memory(action="write"|"delete") gated in plan_mode, read-only, on-request
# ---------------------------------------------------------------------------


async def test_memory_mutations_gated_consistently(kernel: ServerKernel, workspace: Path) -> None:
    # Plan mode blocks write/delete, allows read/list/search
    assert kernel._plan_mode_allows_tool("memory", {"action": "write"})[0] is False
    assert kernel._plan_mode_allows_tool("memory", {"action": "delete"})[0] is False
    assert kernel._plan_mode_allows_tool("memory", {"action": "read"})[0] is True
    assert kernel._plan_mode_allows_tool("memory", {"action": "list"})[0] is True
    assert kernel._plan_mode_allows_tool("memory", {"action": "search"})[0] is True

    # Under on-request + workspace-write, write/delete require approval; read does not
    created = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "sandbox_policy": "workspace-write",
            "approval_policy": "on-request",
        },
    )
    st = kernel._require_thread(created["thread_id"])
    assert kernel._needs_approval(st, "memory", {"action": "write"})[0] is True
    assert kernel._needs_approval(st, "memory", {"action": "delete"})[0] is True
    assert kernel._needs_approval(st, "memory", {"action": "read"})[0] is False


# ---------------------------------------------------------------------------
# R2-P2-11: LLM approver rejects Layer-1 structural invariants
# ---------------------------------------------------------------------------


async def test_llm_approver_hard_disallows_structural_invariants(
    kernel: ServerKernel, workspace: Path
) -> None:
    created = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "sandbox_policy": "workspace-write",
            "approval_policy": "on-request",
        },
    )
    st = kernel._require_thread(created["thread_id"])

    for cmd in (
        "python -c \"import os; os.system('id')\"",
        'node -e "process.exit(0)"',
        "echo $(whoami)",
        "pytest && rm -rf /",
        "ls; whoami",
        "echo hi | sh",
        "sudo ls",
    ):
        assert is_hard_disallowed_for_llm_allow(st, "shell", {"command": cmd}) is True, cmd

    async def always_allow(*_a: Any) -> str:
        return '{"decision": "allow", "summary": "looks fine", "risk_reason": ""}'

    verdict = await evaluate_llm_approval(
        st,
        name="shell",
        args={"command": 'python -c "print(1)"'},
        reason="inline eval",
        command_preview='python -c "print(1)"',
        approver_override=always_allow,
    )
    assert verdict is not None
    assert verdict.decision == "ask"
    assert verdict.hard_capped is True
