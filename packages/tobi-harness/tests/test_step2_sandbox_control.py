"""Regression tests for Step 2: global sandbox overview, sandbox_manage tool, skill, and tobifs."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tobi_harness.kernel import ServerKernel
from tobi_harness.runtime import subagents as subagents_mod
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def test_sandbox_global_list_and_model_sandbox_manage(tmp_path: Path) -> None:
    """Verify sandbox.global.list RPC and model-callable sandbox_manage guardrails."""
    env_dir = tmp_path / ".tobi"
    env_dir.mkdir()
    (env_dir / "env.yaml").write_text(
        "id: demo-env\nbase: python:3.12-slim\nlockfiles: []\n",
        encoding="utf-8",
    )

    async def _run() -> None:
        kernel = ServerKernel(
            store=SessionStore(tmp_path / "state.sqlite"),
            archive=ArchiveStore(tmp_path / "sessions"),
        )
        try:
            created = await kernel.handle_rpc("thread.create", {"workspace_root": str(tmp_path)})
            tid = created.get("thread_id") or created["thread"]["thread_id"]
            st = kernel._require_thread(tid)

            # 1. sandbox.global.list reports the active thread & discovered env.yaml
            overview = await kernel.handle_rpc("sandbox.global.list", {"include_snapshots": False})
            assert any(s["thread_id"] == tid for s in overview["sessions"])
            assert any(
                Path(e["workspace_root"]).resolve() == tmp_path.resolve()
                for e in overview["environments"]
            )

            # 2. sandbox_manage tool is registered in the thread's ToolRegistry
            assert "sandbox_manage" in st.registry.names()

            # 3. Read-only status succeeds
            status_out = await kernel._tool_sandbox_manage(
                thread=st, thread_id=tid, turn_id="t1", action="status"
            )
            assert status_out["ok"] is True
            assert status_out["backend_id"] == "local-os"

            # 4. Mutating actions blocked under read-only policy and inside subagents
            st.sandbox_policy = "read-only"
            ro_out = await kernel._tool_sandbox_manage(
                thread=st, thread_id=tid, turn_id="t1", action="fork", count=2
            )
            assert ro_out["ok"] is False
            assert "read-only" in ro_out["error"]

            st.sandbox_policy = "workspace-write"
            st.subagent_run_id = "sub_123"
            sub_out = await kernel._tool_sandbox_manage(
                thread=st, thread_id=tid, turn_id="t1", action="snapshot_save", name="x"
            )
            assert sub_out["ok"] is False
            assert "subagent" in sub_out["error"]
        finally:
            await kernel.aclose()

    asyncio.run(_run())


def test_sandbox_scaling_builtin_skill_exists() -> None:
    skill_path = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "tobi_harness"
        / "builtin_skills"
        / "sandbox-scaling"
        / "SKILL.md"
    )
    assert skill_path.is_file()
    content = skill_path.read_text(encoding="utf-8")
    assert "sandbox_manage" in content
    assert "destroy_fork" in content


def test_tobifs_clone_and_merge_integration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify optional tobifs CLI clone & 3-way merge integration."""
    fake_bin = tmp_path / "tobifs"
    fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("TOBIFS_BIN", str(fake_bin))

    calls: list[list[str]] = []

    def _fake_run_sync(argv: list[str], **kwargs: Any) -> Any:
        calls.append(list(argv))
        if argv[1] == "clone":
            Path(argv[4]).mkdir(parents=True, exist_ok=True)
            return SimpleNamespace(returncode=0, stdout='{"cloned": 2, "copied": 0}', stderr="")
        if argv[1] == "merge":
            if "conflict" in argv[3]:
                return SimpleNamespace(
                    returncode=2,
                    stdout=json.dumps({"error": "line conflict", "conflicts": ["a.py"]}),
                    stderr="",
                )
            return SimpleNamespace(returncode=0, stdout='{"merged": 1}', stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subagents_mod, "run_sync", _fake_run_sync)
    ws_path, mode, wt = subagents_mod._create_child_worktree(str(tmp_path), "run_abc")
    assert mode == "tobifs"
    assert wt == ws_path
    assert any(c[1] == "clone" and "--json" in c for c in calls)

    ok_merge = subagents_mod.merge_child_tobifs(ws_path, str(tmp_path))
    assert ok_merge["ok"] is True
    assert ok_merge["conflict"] is False

    conflict_merge = subagents_mod.merge_child_tobifs(str(tmp_path / "conflict"), str(tmp_path))
    assert conflict_merge["ok"] is False
    assert conflict_merge["conflict"] is True
