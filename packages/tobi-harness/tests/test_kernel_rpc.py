"""Integration tests driving ServerKernel.handle_rpc in-process (no sockets)."""

from __future__ import annotations

import asyncio

import pytest

from tobi_harness.errors import THREAD_NOT_FOUND, TURN_ALREADY_RUNNING, RpcError
from tobi_harness.kernel import ServerKernel


async def _create(kernel, ws, **kw):
    return await kernel.handle_rpc("thread.create", {"workspace_root": str(ws), **kw})


async def test_thread_create_returns_digest(kernel, workspace):
    r = await _create(kernel, workspace)
    assert r["thread_id"].startswith("thr_")
    assert len(r["frozen_toolset_digest"]) == 64
    # A thread.created event is persisted at creation.
    assert r["head_seq"] == 1


async def test_turn_produces_gapless_seq(kernel, workspace):
    r = await _create(kernel, workspace)
    tid = r["thread_id"]
    await kernel.handle_rpc("turn.start", {"thread_id": tid, "prompt": "hi"})
    # allow background turn to complete
    for _ in range(50):
        await asyncio.sleep(0.02)
        snap = await kernel.handle_rpc("thread.attach", {"thread_id": tid, "since_seq": 0})
        if not snap["active_turn_id"]:
            break
    seqs = [e["seq_id"] for e in snap["replay_events"]]
    assert seqs == list(range(1, len(seqs) + 1))
    kinds = {e["event"] for e in snap["replay_events"]}
    assert "item.completed" in kinds
    assert "turn.completed" in kinds


async def test_since_seq_replay_duplicate_free(kernel, workspace):
    r = await _create(kernel, workspace)
    tid = r["thread_id"]
    await kernel.handle_rpc("turn.start", {"thread_id": tid, "prompt": "hi"})
    for _ in range(50):
        await asyncio.sleep(0.02)
        snap = await kernel.handle_rpc("thread.attach", {"thread_id": tid, "since_seq": 0})
        if not snap["active_turn_id"]:
            break
    head = snap["head_seq"]
    # fresh attach from head returns nothing
    after = await kernel.handle_rpc("thread.attach", {"thread_id": tid, "since_seq": head})
    assert after["replay_events"] == []
    # replay from 2 returns 3..head
    mid = await kernel.handle_rpc("thread.attach", {"thread_id": tid, "since_seq": 2})
    assert [e["seq_id"] for e in mid["replay_events"]] == list(range(3, head + 1))


async def test_live_subscription_fires(kernel, workspace):
    r = await _create(kernel, workspace)
    tid = r["thread_id"]
    seen: list[dict] = []
    unsub = kernel.subscribe(tid, lambda e: seen.append(e))
    await kernel.handle_rpc("turn.start", {"thread_id": tid, "prompt": "hi"})
    for _ in range(50):
        await asyncio.sleep(0.02)
        if any(e["event"] == "turn.completed" for e in seen):
            break
    unsub()
    assert any(e["event"] == "turn.completed" for e in seen)
    # seq ids strictly increasing
    ids = [e["seq_id"] for e in seen]
    assert ids == sorted(ids)


async def test_unknown_thread_raises(kernel):
    with pytest.raises(RpcError) as ei:
        await kernel.handle_rpc("turn.start", {"thread_id": "thr_nope", "prompt": "x"})
    assert ei.value.code == THREAD_NOT_FOUND


async def test_concurrent_turn_rejected(kernel, workspace, monkeypatch):
    r = await _create(kernel, workspace)
    tid = r["thread_id"]

    # A slow agent_runner keeps the turn running.
    async def slow(**kw):
        await asyncio.sleep(0.5)
        return {"assistant_text": "done", "tool_calls": [], "usage": {}}

    kernel.agent_runner = slow
    await kernel.handle_rpc("turn.start", {"thread_id": tid, "prompt": "one"})
    with pytest.raises(RpcError) as ei:
        await kernel.handle_rpc("turn.start", {"thread_id": tid, "prompt": "two"})
    assert ei.value.code == TURN_ALREADY_RUNNING
    await kernel.handle_rpc("turn.cancel", {"thread_id": tid})


async def test_telemetry_honest_estimated_ratio(kernel, workspace):
    r = await _create(kernel, workspace, model="unlisted-model-xyz")
    tid = r["thread_id"]
    ins = await kernel.handle_rpc("context.inspect", {"thread_id": tid})
    tel = ins["telemetry"]
    assert tel["cost"]["pricing_source"] == "estimated_ratio"
    assert tel["cost"]["turn_cost_usd"] is None
    assert tel["cost"]["session_cost_usd"] is None
    assert tel["cost"]["cache_saved_usd"] is None


async def test_telemetry_bundled_has_usd(kernel, workspace):
    r = await _create(kernel, workspace, model="claude-sonnet-4-5")
    tid = r["thread_id"]
    ins = await kernel.handle_rpc("context.inspect", {"thread_id": tid})
    tel = ins["telemetry"]
    assert tel["cost"]["pricing_source"] == "bundled"


async def test_approval_first_writer_wins_via_rpc(kernel, workspace):
    r = await _create(
        kernel, workspace, approval_policy="always-ask", sandbox_policy="workspace-write"
    )
    tid = r["thread_id"]
    (workspace / "f.txt").write_text("x\n")

    async def runner(**kw):
        # Trigger a tool call requiring approval.
        res = await kw["registry"].dispatch("read_file", {"path": "f.txt"}, run_hooks=False)
        return {
            "assistant_text": "ok",
            "tool_calls": [
                {"name": "read_file", "args": {"path": "f.txt"}, "result": res.to_dict()}
            ],
            "usage": {},
        }

    # We need approval gating to happen; use the tool path through the agent runner.
    # Simpler: start a turn whose runner dispatches via kernel approval gate.
    async def runner2(**kw):
        res = await kw["kernel"]._execute_tool(
            kw["thread"], kw["turn_id"], "read_file", {"path": "f.txt"}
        )
        return {
            "assistant_text": "ok",
            "tool_calls": [
                {"name": "read_file", "args": {"path": "f.txt"}, "result": res.to_dict()}
            ],
            "usage": {},
        }

    kernel.agent_runner = runner2
    await kernel.handle_rpc("turn.start", {"thread_id": tid, "prompt": "read"})
    await asyncio.sleep(0.1)

    pend = (await kernel.handle_rpc("thread.attach", {"thread_id": tid, "since_seq": 0}))[
        "pending_approvals"
    ]
    assert len(pend) == 1
    apr = pend[0]["approval_id"]
    first = await kernel.handle_rpc(
        "approval.resolve",
        {"thread_id": tid, "approval_id": apr, "decision": "allow_once", "client_id": "a"},
    )
    assert first["accepted"] is True
    second = await kernel.handle_rpc(
        "approval.resolve",
        {"thread_id": tid, "approval_id": apr, "decision": "deny", "client_id": "b"},
    )
    assert second["accepted"] is False
    assert second["decision"] == "allow_once"
    for _ in range(50):
        await asyncio.sleep(0.02)
        snap = await kernel.handle_rpc("thread.attach", {"thread_id": tid, "since_seq": 0})
        if not snap["active_turn_id"]:
            break


async def test_approval_resolve_rejects_mismatched_thread_id(kernel, workspace):
    """Resolving an approval with the wrong thread_id must fail without consuming CAS or deadlocking."""
    from tobi_harness.errors import INVALID_PARAMS

    (workspace / "f.txt").write_text("hello", encoding="utf-8")
    r_a = await _create(
        kernel, workspace, approval_policy="always-ask", sandbox_policy="workspace-write"
    )
    tid_a = r_a["thread_id"]
    r_b = await _create(kernel, workspace)
    tid_b = r_b["thread_id"]

    async def runner(**kw):
        res = await kw["kernel"]._execute_tool(
            kw["thread"], kw["turn_id"], "read_file", {"path": "f.txt"}
        )
        return {
            "assistant_text": "ok",
            "tool_calls": [
                {"name": "read_file", "args": {"path": "f.txt"}, "result": res.to_dict()}
            ],
            "usage": {},
        }

    kernel.agent_runner = runner
    await kernel.handle_rpc("turn.start", {"thread_id": tid_a, "prompt": "read"})

    apr = None
    for _ in range(50):
        await asyncio.sleep(0.02)
        pend = (await kernel.handle_rpc("thread.attach", {"thread_id": tid_a, "since_seq": 0}))[
            "pending_approvals"
        ]
        if pend:
            apr = pend[0]["approval_id"]
            break
    assert apr is not None

    # Wrong thread_id must raise INVALID_PARAMS and leave the approval pending.
    with pytest.raises(RpcError) as ei:
        await kernel.handle_rpc(
            "approval.resolve",
            {"thread_id": tid_b, "approval_id": apr, "decision": "allow_once", "client_id": "a"},
        )
    assert ei.value.code == INVALID_PARAMS

    pend_after_wrong = (
        await kernel.handle_rpc("thread.attach", {"thread_id": tid_a, "since_seq": 0})
    )["pending_approvals"]
    assert len(pend_after_wrong) == 1
    assert pend_after_wrong[0]["approval_id"] == apr

    events_b = kernel.store.events_since(tid_b, 0)
    assert not any(e.get("event") == "approval.resolved" for e in events_b)

    # Correct thread_id still resolves cleanly and unblocks Thread A.
    ok = await kernel.handle_rpc(
        "approval.resolve",
        {"thread_id": tid_a, "approval_id": apr, "decision": "allow_once", "client_id": "a"},
    )
    assert ok["accepted"] is True

    finished = False
    for _ in range(50):
        await asyncio.sleep(0.02)
        snap = await kernel.handle_rpc("thread.attach", {"thread_id": tid_a, "since_seq": 0})
        if not snap["active_turn_id"]:
            finished = True
            break
    assert finished is True


async def test_thread_configure_rejects_midturn_sandbox(kernel, workspace):
    r = await _create(kernel, workspace)
    tid = r["thread_id"]

    async def slow(**kw):
        await asyncio.sleep(0.5)
        return {"assistant_text": "d", "tool_calls": [], "usage": {}}

    kernel.agent_runner = slow
    await kernel.handle_rpc("turn.start", {"thread_id": tid, "prompt": "x"})
    with pytest.raises(RpcError) as ei:
        await kernel.handle_rpc(
            "thread.configure", {"thread_id": tid, "sandbox_policy": "danger-full-access"}
        )
    assert ei.value.code == -32006
    await kernel.handle_rpc("turn.cancel", {"thread_id": tid})


async def test_thread_rename_and_fork(kernel, workspace):
    r = await _create(kernel, workspace, title="orig")
    tid = r["thread_id"]
    ren = await kernel.handle_rpc("thread.rename", {"thread_id": tid, "title": "newname"})
    assert ren["title"] == "newname"
    fork = await kernel.handle_rpc("thread.fork", {"thread_id": tid, "title": "forked"})
    assert fork["parent_thread_id"] == tid
    assert fork["thread_id"] != tid

    # Untitled thread auto-titles from its first non-empty user prompt
    r2 = await _create(kernel, workspace)
    tid2 = r2["thread_id"]
    await kernel.handle_rpc(
        "turn.start", {"thread_id": tid2, "prompt": "  Inspect   repo layout  "}
    )
    for _ in range(40):
        await __import__("asyncio").sleep(0.02)
        if not kernel._require_thread(tid2).active_turn_id:
            break
    listed = await kernel.handle_rpc("thread.list", {"workspace_root": str(workspace)})
    t2_row = next(t for t in listed["threads"] if t["thread_id"] == tid2)
    assert t2_row["title"] == "Inspect repo layout"

    # Legacy thread already stored with title=None derives title from its first turn in list_threads()
    kernel.store.create_thread(
        {
            "thread_id": "thr_legacy_untitled",
            "workspace_root": str(workspace),
            "title": None,
            "model": "claude-sonnet-4-5",
            "provider_protocol": "anthropic_messages",
            "profile": "frontier-cloud",
            "billing_mode": "pay_as_you_go",
            "sandbox_policy": "workspace-write",
            "approval_policy": "on-request",
            "frozen_toolset_digest": "d",
            "static_prefix": "",
        }
    )
    kernel.store.create_turn(
        {
            "turn_id": "turn_legacy_1",
            "thread_id": "thr_legacy_untitled",
            "prompt": "Explain Tobi architecture",
        }
    )
    listed2 = await kernel.handle_rpc("thread.list", {"workspace_root": str(workspace)})
    legacy_row = next(t for t in listed2["threads"] if t["thread_id"] == "thr_legacy_untitled")
    assert legacy_row["title"] == "Explain Tobi architecture"


async def test_thread_fork_copies_history_partial_and_worktree(kernel, workspace):
    import pytest

    from tobi_harness.errors import RpcError

    # 1. Untitled thread with 2 completed turns
    r = await _create(kernel, workspace)
    tid = r["thread_id"]
    for prompt in ("First turn question", "Second turn follow-up"):
        await kernel.handle_rpc("turn.start", {"thread_id": tid, "prompt": prompt})
        for _ in range(40):
            await __import__("asyncio").sleep(0.02)
            if not kernel._require_thread(tid).active_turn_id:
                break

    turns = kernel.store.list_turns(tid)
    assert len(turns) == 2

    # 2. Full fork preserves history, title, engine ledger, and turn_index
    full_fork = await kernel.handle_rpc("thread.fork", {"thread_id": tid})
    full_id = full_fork["thread_id"]
    assert full_fork["title"] == "First turn question (fork)"
    snap_full = await kernel.handle_rpc("thread.attach", {"thread_id": full_id, "since_seq": 0})
    assert snap_full["title"] == "First turn question (fork)"
    assert snap_full["active_turn_id"] is None
    replayed_prompts = [
        ev["payload"].get("prompt")
        for ev in snap_full["replay_events"]
        if ev["event"] == "turn.started"
    ]
    assert replayed_prompts == ["First turn question", "Second turn follow-up"]
    replayed_asst = [
        ev
        for ev in snap_full["replay_events"]
        if ev["event"] == "item.completed" and ev["payload"].get("kind") == "assistant_message"
    ]
    assert len(replayed_asst) == 2
    fork_st = kernel._require_thread(full_id)
    assert fork_st.turn_index >= 2
    assert len(fork_st.engine.render()) >= 2

    listed = await kernel.handle_rpc("thread.list", {"workspace_root": str(workspace)})
    list_row = next(t for t in listed["threads"] if t["thread_id"] == full_id)
    assert list_row["title"] == "First turn question (fork)"

    # 3. Partial fork from turn 1 cuts off turn 2
    part_fork = await kernel.handle_rpc(
        "thread.fork", {"thread_id": tid, "from_turn_id": turns[0]["turn_id"]}
    )
    snap_part = await kernel.handle_rpc(
        "thread.attach", {"thread_id": part_fork["thread_id"], "since_seq": 0}
    )
    part_prompts = [
        ev["payload"].get("prompt")
        for ev in snap_part["replay_events"]
        if ev["event"] == "turn.started"
    ]
    assert part_prompts == ["First turn question"]

    # 4. worktree=True on non-git workspace fails without orphan thread
    before_count = len(kernel.store.list_threads())
    with pytest.raises(RpcError):
        await kernel.handle_rpc("thread.fork", {"thread_id": tid, "worktree": True})
    assert len(kernel.store.list_threads()) == before_count


async def test_command_list_and_execute(kernel, workspace):
    r = await _create(kernel, workspace)
    tid = r["thread_id"]
    cl = await kernel.handle_rpc("command.list", {})
    names = {c["name"] for c in cl["commands"]}
    assert {"clear", "compact", "status", "cost", "doctor"} <= names
    st = await kernel.handle_rpc("command.execute", {"thread_id": tid, "command": "status"})
    assert st["kind"] == "message"
    assert "thread_id=" in st["output"]


async def test_context_pin(kernel, workspace):
    r = await _create(kernel, workspace)
    tid = r["thread_id"]
    await kernel.handle_rpc("turn.start", {"thread_id": tid, "prompt": "hi"})
    for _ in range(50):
        await asyncio.sleep(0.02)
        snap = await kernel.handle_rpc("thread.attach", {"thread_id": tid, "since_seq": 0})
        if not snap["active_turn_id"]:
            break
    ins = await kernel.handle_rpc("context.inspect", {"thread_id": tid})
    if ins["segments"]:
        sid = ins["segments"][0]["segment_id"]
        res = await kernel.handle_rpc(
            "context.pin", {"thread_id": tid, "segment_id": sid, "pinned": True}
        )
        assert res["pinned"] is True


async def test_fs_list_and_read(kernel, workspace):
    (workspace / "src").mkdir()
    (workspace / "src" / "a.txt").write_text("content here\n")
    r = await _create(kernel, workspace)
    tid = r["thread_id"]
    ll = await kernel.handle_rpc("fs.list", {"thread_id": tid, "path": "."})
    names = {e["name"] for e in ll["entries"]}
    assert "src" in names
    rd = await kernel.handle_rpc("fs.read", {"thread_id": tid, "path": "src/a.txt"})
    assert "content here" in rd["content"]
    assert rd["sha256"]


async def test_fs_read_traversal_rejected(kernel, workspace):
    r = await _create(kernel, workspace)
    tid = r["thread_id"]
    with pytest.raises(RpcError) as ei:
        await kernel.handle_rpc("fs.read", {"thread_id": tid, "path": "../../etc/passwd"})
    assert ei.value.code == -32004


async def test_logical_project_multi_root_and_context_budget(kernel, workspace, tmp_path):
    extra_dir = tmp_path / "shared_lib"
    extra_dir.mkdir()
    (extra_dir / "lib.py").write_text("VALUE = 42\n", encoding="utf-8")
    (extra_dir / "AGENTS.md").write_text(
        "# Shared Lib Rules\nFollow strict types.\n", encoding="utf-8"
    )
    skill_dir = extra_dir / ".tobi" / "skills" / "demo-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("# Demo Skill\nUseful instructions.\n", encoding="utf-8")

    # Legacy thread created in workspace before project existed
    legacy = await _create(kernel, workspace)
    legacy_tid = legacy["thread_id"]

    # Create logical project adopting legacy workspace, then add extra_dir (readonly)
    created = await kernel.handle_rpc(
        "project.create",
        {
            "name": "tobi",
            "folders": [
                {"path": str(workspace), "is_primary": True, "readonly": False},
                {"path": str(extra_dir), "is_primary": False, "readonly": True},
            ],
            "adopt_workspace_roots": [str(workspace)],
        },
    )
    proj = created["project"]
    pid = proj["project_id"]
    assert proj["name"] == "tobi"
    assert proj["primary_root"] == str(workspace.resolve())

    # Legacy thread is now bound to project_id
    threads_list = await kernel.handle_rpc("thread.list", {})
    legacy_item = next(t for t in threads_list["threads"] if t["thread_id"] == legacy_tid)
    assert legacy_item["project_id"] == pid

    # Create multi-root thread: can read extra_dir, cannot patch readonly extra_dir
    multi = await kernel.handle_rpc("thread.create", {"project_id": pid})
    multi_tid = multi["thread_id"]
    assert multi["project_id"] == pid
    assert str(extra_dir.resolve()) in multi["additional_roots"]

    rd = await kernel.handle_rpc(
        "fs.read", {"thread_id": multi_tid, "path": str(extra_dir / "lib.py")}
    )
    assert "VALUE = 42" in rd["content"]

    st = kernel._require_thread(multi_tid)
    assert "Shared Lib Rules" in st.static_prefix
    patch_res = await st.registry.dispatch(
        "apply_patch",
        {"path": str(extra_dir / "lib.py"), "patch": "VALUE = 99\n"},
        thread=st,
    )
    assert patch_res.ok is False
    assert "read-only" in (patch_res.error or "")

    # Change primary folder to extra_dir and rename project
    upd = await kernel.handle_rpc(
        "project.update",
        {
            "project_id": pid,
            "name": "tobi-renamed",
            "primary_path": str(extra_dir),
        },
    )
    assert upd["project"]["name"] == "tobi-renamed"
    assert upd["project"]["primary_root"] == str(extra_dir.resolve())

    # New thread uses new primary root and still stays under the same project_id
    new_thr = await kernel.handle_rpc("thread.create", {"project_id": pid})
    assert new_thr["workspace_root"] == str(extra_dir.resolve())
    assert new_thr["project_id"] == pid

    # Context budget reports rules + skills tokens accurately
    budget = await kernel.handle_rpc("project.context_budget", {"project_id": pid})
    assert budget["rules_tokens"] > 0
    assert any(
        "Shared Lib" in r["name"] or "extra" in r["name"] or "shared_lib" in r["name"]
        for r in budget["rules"]
    )
    assert budget["skills_tokens"] > 0
    assert any(s["name"] == "demo-skill" for s in budget["skills"])

    # Delete project grouping preserves existing threads on disk/SQLite
    del_res = await kernel.handle_rpc("project.delete", {"project_id": pid})
    assert del_res["deleted"] is True
    assert kernel.store.get_thread(legacy_tid)["project_id"] is None


def test_session_store_migrates_legacy_threads_before_project_index(tmp_path):
    import sqlite3

    from tobi_harness.stores.session_store import SessionStore

    db = tmp_path / "legacy.sqlite"
    conn = sqlite3.connect(db)
    conn.execute(
        """CREATE TABLE threads (
            thread_id TEXT PRIMARY KEY,
            workspace_root TEXT NOT NULL,
            title TEXT
        )"""
    )
    conn.execute(
        "INSERT INTO threads (thread_id, workspace_root, title) VALUES ('t1', '/ws', 'Old')"
    )
    conn.commit()
    conn.close()

    store = SessionStore(db)
    try:
        row = store.get_thread("t1")
        assert row is not None
        assert row["project_id"] is None
        assert row["additional_roots"] == []
    finally:
        store.close()


async def test_doctor_check(kernel):
    res = await kernel.handle_rpc("doctor.check", {})
    assert "checks" in res
    names = {c["name"] for c in res["checks"]}
    assert {"python", "git", "shell"} <= names


async def test_plugin_list_and_mcp(kernel):
    pl = await kernel.handle_rpc("plugin.list", {})
    assert "plugins" in pl
    ml = await kernel.handle_rpc("mcp.list", {})
    assert "servers" in ml


async def test_config_get_set(tobi_home, workspace):
    k = ServerKernel(workspace_root=str(workspace))
    await k.handle_rpc("thread.create", {"workspace_root": str(workspace)})
    s = await k.handle_rpc("config.set", {"key": "model", "value": "gpt-5", "scope": "user"})
    assert s["requires_new_thread"] is True
    g = await k.handle_rpc("config.get", {"key": "model", "scope": "user"})
    assert g["value"] == "gpt-5"


async def test_thread_reload_all_skips_running_and_reloads_idle(kernel, workspace):
    t1 = await _create(kernel, workspace, title="Idle 1")
    t2 = await _create(kernel, workspace, title="Idle 2")
    t3 = await _create(kernel, workspace, title="Busy 3")
    kernel.threads[t3["thread_id"]].active_turn_id = "turn_running_1"

    res = await kernel.handle_rpc(
        "thread.reload_all",
        {
            "thread_ids": [t1["thread_id"], t2["thread_id"], t3["thread_id"]],
            "reload_plugins": True,
        },
    )
    assert len(res["reloaded"]) == 2
    assert res["skipped_running_ids"] == [t3["thread_id"]]
    assert res["failed"] == []
    assert res["plugins_reloaded"] is False

    kernel.threads[t3["thread_id"]].active_turn_id = None
    res2 = await kernel.handle_rpc(
        "thread.reload_all",
        {"thread_ids": [t3["thread_id"]], "reload_plugins": True},
    )
    assert len(res2["reloaded"]) == 1
    assert res2["plugins_reloaded"] is True
