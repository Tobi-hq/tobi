"""Regression tests for R2-P0-4: repo automation ``granted_sandbox_policy`` trust cap."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

from tobi_harness.automations.engine import AutomationEngine
from tobi_harness.automations.models import AutomationDefinition, ExecutionSpec
from tobi_harness.automations.repo_loader import (
    min_restrictive_sandbox_policy,
    scan_repo_automations,
)
from tobi_harness.errors import INVALID_PARAMS, RpcError
from tobi_harness.kernel import ServerKernel
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def _write_repo_toml(ws: Path, filename: str, content: str) -> tuple[Path, str]:
    auto_dir = ws / ".tobi" / "automations"
    auto_dir.mkdir(parents=True, exist_ok=True)
    raw = content.encode("utf-8")
    p = auto_dir / filename
    p.write_bytes(raw)
    return p, hashlib.sha256(raw).hexdigest()


def test_min_restrictive_sandbox_policy_ordering() -> None:
    assert min_restrictive_sandbox_policy("danger-full-access", "read-only") == "read-only"
    assert min_restrictive_sandbox_policy("workspace-write", "read-only") == "read-only"
    assert min_restrictive_sandbox_policy("danger-full-access", "workspace-write") == (
        "workspace-write"
    )
    # Never escalate above what the TOML itself requested.
    assert min_restrictive_sandbox_policy("read-only", "danger-full-access") == "read-only"
    assert min_restrictive_sandbox_policy("workspace-write", "danger-full-access") == (
        "workspace-write"
    )
    # None/empty granted leaves requested unchanged.
    assert min_restrictive_sandbox_policy("workspace-write", None) == "workspace-write"
    # Unknown policies fail closed to read-only.
    assert min_restrictive_sandbox_policy("danger-full-access", "unknown-policy") == "read-only"


def test_scan_and_trust_enforce_granted_sandbox_policy_cap(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    store = SessionStore(tmp_path / "sessions.db")
    try:
        engine = AutomationEngine(store, workspace_root=str(ws))
        _, sha = _write_repo_toml(
            ws,
            "risky.toml",
            """id = "risky-auto"
name = "Risky Auto"
prompt = "Inspect repo"

[trigger]
kind = "manual"

[execution]
sandbox_policy = "danger-full-access"
approval_policy = "never"
worktree_isolation = "required"
""",
        )

        # Invalid granted_sandbox_policy is rejected.
        with pytest.raises(RpcError) as bad_ctx:
            engine.trust(
                str(ws),
                "risky-auto",
                sha,
                granted_sandbox_policy="not-a-policy",
            )
        assert bad_ctx.value.code == INVALID_PARAMS

        # Trust with downgraded cap "read-only".
        trusted = engine.trust(
            str(ws),
            "risky-auto",
            sha,
            granted_sandbox_policy="read-only",
        )
        assert trusted["trust_state"] == "trusted"
        assert trusted["definition"]["execution"]["sandbox_policy"] == "read-only"

        # scan_repo_automations and _resolve_trigger_target both surface the capped policy.
        scanned = scan_repo_automations(str(ws), store)
        assert len(scanned) == 1
        assert scanned[0].definition.execution.sandbox_policy == "read-only"

        rec, defn = engine._resolve_trigger_target("risky-auto", str(ws))
        assert rec["definition"]["execution"]["sandbox_policy"] == "read-only"
        assert defn.execution.sandbox_policy == "read-only"

        # Re-trusting with "workspace-write" caps danger-full-access -> workspace-write.
        trusted_ww = engine.trust(
            str(ws),
            "risky-auto",
            sha,
            granted_sandbox_policy="workspace-write",
        )
        assert trusted_ww["definition"]["execution"]["sandbox_policy"] == "workspace-write"
    finally:
        store.close()


def test_trust_never_escalates_read_only_toml(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    store = SessionStore(tmp_path / "sessions.db")
    try:
        engine = AutomationEngine(store, workspace_root=str(ws))
        _, sha = _write_repo_toml(
            ws,
            "ro.toml",
            """id = "ro-auto"
name = "Read Only Auto"
prompt = "Audit"

[trigger]
kind = "manual"

[execution]
sandbox_policy = "read-only"
approval_policy = "never"
worktree_isolation = "none"
""",
        )
        trusted = engine.trust(
            str(ws),
            "ro-auto",
            sha,
            granted_sandbox_policy="danger-full-access",
        )
        assert trusted["definition"]["execution"]["sandbox_policy"] == "read-only"
        trust_row = store.get_automation_trust(str(ws.resolve()), automation_id="ro-auto")
        assert trust_row is not None
        assert trust_row["granted_policy"] == "read-only"
    finally:
        store.close()


async def test_runtime_executor_enforces_granted_sandbox_policy_cap(tmp_path: Path) -> None:
    """End-to-end and direct executor test verifying thread never exceeds granted_policy."""
    ws = tmp_path / "repo"
    ws.mkdir()
    store = SessionStore(tmp_path / "sessions.db")
    archive = ArchiveStore(tmp_path / "sessions")

    observed_policies: list[str] = []

    async def _recording_runner(**kwargs: Any) -> dict[str, Any]:
        st = kwargs["thread"]
        observed_policies.append(st.sandbox_policy)
        return {
            "assistant_text": "done",
            "tool_calls": [],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }

    kernel = ServerKernel(
        store=store,
        archive=archive,
        agent_runner=_recording_runner,
        workspace_root=str(ws),
    )
    try:
        _, sha = _write_repo_toml(
            ws,
            "full-access.toml",
            """id = "full-access-auto"
name = "Full Access Auto"
prompt = "Run check"

[trigger]
kind = "manual"

[execution]
sandbox_policy = "danger-full-access"
approval_policy = "never"
worktree_isolation = "required"
""",
        )
        await kernel.handle_rpc(
            "automation.trust",
            {
                "workspace_root": str(ws),
                "automation_id": "full-access-auto",
                "sha256": sha,
                "granted_sandbox_policy": "read-only",
            },
        )

        # 1. Trigger via RPC: thread must run with sandbox_policy="read-only".
        trig = await kernel.handle_rpc(
            "automation.run.trigger",
            {
                "automation_id": "full-access-auto",
                "workspace_root": str(ws),
                "wait": True,
            },
        )
        assert trig["run"]["status"] == "clean"
        assert observed_policies == ["read-only"]

        # 2. Defense-in-depth: even if _automation_run_executor is invoked directly with an
        #    uncapped definition and a worktree exec_workspace path, it still enforces the cap.
        worktree_dir = tmp_path / "wt_exec"
        worktree_dir.mkdir()
        run_row = store.create_automation_run(
            {
                "run_id": "run_direct_cap_check",
                "automation_id": "full-access-auto",
                "workspace_root": str(ws.resolve()),
                "trigger_kind": "manual",
                "status": "running",
            }
        )
        uncapped_defn = AutomationDefinition(
            id="full-access-auto",
            name="Full Access Auto",
            prompt="Direct call",
            execution=ExecutionSpec(
                sandbox_policy="danger-full-access",
                approval_policy="never",
                worktree_isolation="required",
            ),
        )
        await kernel._automation_run_executor(
            run=run_row,
            definition=uncapped_defn,
            workspace_root=str(worktree_dir),
            prompt="Direct call",
        )
        assert observed_policies == ["read-only", "read-only"]
    finally:
        await kernel.aclose()
        store.close()
