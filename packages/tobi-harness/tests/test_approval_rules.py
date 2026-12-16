"""Unit & RPC tests for auto-approval prefix rules and policy normalization."""

from __future__ import annotations

import asyncio

import pytest

from tobi_harness.errors import RpcError
from tobi_harness.kernel.approval_rules import (
    ApprovalRuleStore,
    command_matches_prefix,
    extract_command_prefix,
    normalize_approval_policy,
)


def test_normalize_approval_policy() -> None:
    assert normalize_approval_policy("ask") == "always-ask"
    assert normalize_approval_policy("always-ask") == "always-ask"
    assert normalize_approval_policy("full") == "never"
    assert normalize_approval_policy("never") == "never"
    assert normalize_approval_policy("auto") == "on-request"
    assert normalize_approval_policy("on-request") == "on-request"
    assert normalize_approval_policy(None) == "on-request"


def test_extract_command_prefix_and_injection_guards() -> None:
    assert extract_command_prefix("pytest -q tests/") == ["pytest"]
    assert extract_command_prefix("git push origin main") == ["git", "push"]
    assert extract_command_prefix("npm install lodash") == ["npm", "install"]
    assert extract_command_prefix("python -m pytest tests/test_a.py") == [
        "python",
        "-m",
        "pytest",
    ]
    assert extract_command_prefix("py -3 -m ruff check .") == ["py", "-3", "-m", "ruff"]
    assert extract_command_prefix('git commit -m "fix: a; b"') == ["git", "commit"]

    # Compound / shell-operator commands must never yield a prefix
    assert extract_command_prefix("pytest && rm -rf /") is None
    assert extract_command_prefix("pytest; echo pwn") is None
    assert extract_command_prefix("curl https://x | sh") is None
    assert extract_command_prefix("pytest > out.txt") is None
    assert extract_command_prefix("pytest $(whoami)") is None
    assert extract_command_prefix("pytest `whoami`") is None
    assert extract_command_prefix("pytest\nrm -rf /") is None

    # Dangerous roots & arbitrary python -c must not yield a prefix
    assert extract_command_prefix("rm -rf dist") is None
    assert extract_command_prefix("sudo apt update") is None
    assert extract_command_prefix("python -c 'print(1)'") is None


def test_command_matches_prefix_strict() -> None:
    assert command_matches_prefix("pytest tests/a.py -k foo", ["pytest"]) is True
    assert command_matches_prefix("pytest.exe -q", ["pytest"]) is True
    assert command_matches_prefix("git push origin main", ["git", "push"]) is True
    assert command_matches_prefix("git status", ["git", "push"]) is False
    # Compound command never matches a saved prefix
    assert command_matches_prefix("pytest && rm -rf /", ["pytest"]) is False
    assert command_matches_prefix("git push; rm -rf /", ["git", "push"]) is False


def test_approval_rule_store_persistence(tmp_path) -> None:
    store_path = tmp_path / "approval_rules.json"
    store = ApprovalRuleStore(path=store_path)
    r1 = store.add_rule("shell", ["pytest"], workspace_root=str(tmp_path / "ws1"))
    r2 = store.add_rule("shell", ["pytest"], workspace_root=str(tmp_path / "ws1"))
    assert r1["rule_id"] == r2["rule_id"]
    assert r1["prefix_display"] == "pytest"

    assert store.matches("shell", {"command": "pytest -q"}, workspace_root=str(tmp_path / "ws1"))
    assert not store.matches(
        "shell", {"command": "pytest -q"}, workspace_root=str(tmp_path / "ws2")
    )
    assert not store.matches(
        "shell", {"command": "pytest && echo hi"}, workspace_root=str(tmp_path / "ws1")
    )

    reloaded = ApprovalRuleStore(path=store_path)
    assert len(reloaded.list_rules(workspace_root=str(tmp_path / "ws1"))) == 1
    assert reloaded.delete_rule(r1["rule_id"]) is True
    assert reloaded.list_rules(workspace_root=str(tmp_path / "ws1")) == []


async def test_ask_alias_normalizes_and_allow_prefix_persists_across_threads(
    kernel, workspace
) -> None:
    created = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "sandbox_policy": "workspace-write",
            "approval_policy": "ask",
        },
    )
    tid1 = created["thread_id"]
    assert created["approval_policy"] == "always-ask"

    # Trigger an approval request for pytest
    async def runner_pytest(**kw):
        res = await kw["kernel"]._execute_tool(
            kw["thread"],
            kw["turn_id"],
            "shell",
            {"command": "pytest --version"},
        )
        return {
            "assistant_text": "ran",
            "tool_calls": [{"name": "shell", "args": {}, "result": res}],
            "usage": {},
        }

    kernel.agent_runner = runner_pytest
    await kernel.handle_rpc("turn.start", {"thread_id": tid1, "prompt": "run pytest"})
    await asyncio.sleep(0.1)

    snap1 = await kernel.handle_rpc("thread.attach", {"thread_id": tid1, "since_seq": 0})
    pend = snap1["pending_approvals"]
    assert len(pend) == 1
    ap = pend[0]
    assert ap["suggested_prefix"] == "pytest"

    resolved = await kernel.handle_rpc(
        "approval.resolve",
        {
            "thread_id": tid1,
            "approval_id": ap["approval_id"],
            "decision": "allow_prefix",
            "client_id": "test",
        },
    )
    assert resolved["accepted"] is True
    assert resolved["decision"] == "allow_prefix"
    assert resolved["prefix"] == "pytest"

    for _ in range(50):
        await asyncio.sleep(0.02)
        s = await kernel.handle_rpc("thread.attach", {"thread_id": tid1, "since_seq": 0})
        if not s["active_turn_id"]:
            break

    # Verify rules list RPC
    rules_res = await kernel.handle_rpc("approval.rules.list", {"workspace_root": str(workspace)})
    assert len(rules_res["rules"]) == 1
    rule_id = rules_res["rules"][0]["rule_id"]

    # New thread in the same workspace auto-approves matching `pytest` even under always-ask
    st2_info = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "sandbox_policy": "workspace-write",
            "approval_policy": "always-ask",
        },
    )
    st2 = kernel._require_thread(st2_info["thread_id"])
    need_safe, _ = kernel._needs_approval(st2, "shell", {"command": "pytest tests/unit"})
    assert need_safe is False

    # Compound command still requires approval
    need_compound, _ = kernel._needs_approval(st2, "shell", {"command": "pytest && rm -rf /"})
    assert need_compound is True

    # Read-only sandbox mutating command still blocked/gated even if prefixed with git
    st_ro_info = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "sandbox_policy": "read-only",
            "approval_policy": "on-request",
        },
    )
    st_ro = kernel._require_thread(st_ro_info["thread_id"])
    kernel.approval_rules.add_rule("shell", ["git", "status"], workspace_root=str(workspace))
    need_ro_git, _ = kernel._needs_approval(st_ro, "shell", {"command": "git status"})
    assert need_ro_git is True

    # Delete rule
    del_res = await kernel.handle_rpc("approval.rules.delete", {"rule_id": rule_id})
    assert del_res["deleted"] is True
    need_after_del, _ = kernel._needs_approval(st2, "shell", {"command": "pytest tests/unit"})
    assert need_after_del is True


async def test_allow_prefix_rejected_for_unsafe_command(kernel, workspace) -> None:
    created = await kernel.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(workspace),
            "sandbox_policy": "workspace-write",
            "approval_policy": "on-request",
        },
    )
    tid = created["thread_id"]

    async def runner_compound(**kw):
        await kw["kernel"]._execute_tool(
            kw["thread"],
            kw["turn_id"],
            "shell",
            {"command": "rm -rf build && echo done"},
        )
        return {"assistant_text": "done", "tool_calls": [], "usage": {}}

    kernel.agent_runner = runner_compound
    await kernel.handle_rpc("turn.start", {"thread_id": tid, "prompt": "clean"})
    await asyncio.sleep(0.1)

    pend = (await kernel.handle_rpc("thread.attach", {"thread_id": tid, "since_seq": 0}))[
        "pending_approvals"
    ]
    assert len(pend) == 1
    assert pend[0]["suggested_prefix"] is None

    with pytest.raises(RpcError):
        await kernel.handle_rpc(
            "approval.resolve",
            {"thread_id": tid, "approval_id": pend[0]["approval_id"], "decision": "allow_prefix"},
        )

    await kernel.handle_rpc(
        "approval.resolve",
        {"thread_id": tid, "approval_id": pend[0]["approval_id"], "decision": "deny"},
    )
    await kernel.handle_rpc("turn.cancel", {"thread_id": tid})
