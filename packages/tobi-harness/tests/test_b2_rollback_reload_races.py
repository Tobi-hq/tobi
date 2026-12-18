"""Concurrency and state-machine regression tests for P1-11 (turn.rollback) and P1-12 (thread.reload)."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tobi_core.types import CompactionPlan, TurnMeta

from tobi_harness.errors import (
    CHECKPOINT_NOT_FOUND,
    INVALID_PARAMS,
    TURN_ALREADY_RUNNING,
    RpcError,
)
from tobi_harness.kernel import ServerKernel
from tobi_harness.plugins.host import PluginHostSupervisor
from tobi_harness.plugins.manager import PluginManager
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def _init_git_repo(repo: Path, initial_text: str = "v0\n") -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=str(repo),
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Tobi Test"],
        cwd=str(repo),
        check=True,
        capture_output=True,
    )
    (repo / "app.txt").write_text(initial_text, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-qm", "init"],
        cwd=str(repo),
        check=True,
        capture_output=True,
    )


async def _wait_idle(kernel: ServerKernel, thread_id: str) -> None:
    for _ in range(150):
        await asyncio.sleep(0.01)
        if kernel._require_thread(thread_id).active_turn_id is None:
            return
    raise AssertionError(f"thread {thread_id} did not become idle in time")


async def _noop_runner(**_kw: Any) -> dict[str, Any]:
    return {
        "assistant_text": "ok",
        "tool_calls": [],
        "usage": {"prompt_tokens": 5, "completion_tokens": 5},
    }


async def test_turn_rollback_rejects_cross_thread_turn_id(tmp_path: Path) -> None:
    ws_a = tmp_path / "repo_a"
    ws_b = tmp_path / "repo_b"
    _init_git_repo(ws_a, "repo-a-v0\n")
    _init_git_repo(ws_b, "repo-b-v0\n")

    k = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "archive"),
        workspace_root=str(ws_a),
        agent_runner=_noop_runner,
    )
    try:
        tid_a = (await k.handle_rpc("thread.create", {"workspace_root": str(ws_a), "bare": True}))[
            "thread_id"
        ]
        tid_b = (await k.handle_rpc("thread.create", {"workspace_root": str(ws_b), "bare": True}))[
            "thread_id"
        ]

        turn_a = await k.handle_rpc("turn.start", {"thread_id": tid_a, "prompt": "turn on A"})
        await _wait_idle(k, tid_a)

        (ws_b / "app.txt").write_text("repo-b-modified\n", encoding="utf-8")

        with pytest.raises(RpcError) as exc_prev:
            await k.handle_rpc(
                "turn.rollback_preview",
                {"thread_id": tid_b, "target_turn_id": turn_a["turn_id"]},
            )
        assert exc_prev.value.code == INVALID_PARAMS

        with pytest.raises(RpcError) as exc_rb:
            await k.handle_rpc(
                "turn.rollback",
                {
                    "thread_id": tid_b,
                    "target_turn_id": turn_a["turn_id"],
                    "restore_workspace": True,
                },
            )
        assert exc_rb.value.code == INVALID_PARAMS
        # Workspace B must be completely untouched.
        assert (ws_b / "app.txt").read_text(encoding="utf-8") == "repo-b-modified\n"
    finally:
        k.store.close()


async def test_turn_rollback_blocks_concurrent_turn_start_and_serializes_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "repo"
    _init_git_repo(ws, "v0\n")

    k = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "archive"),
        workspace_root=str(ws),
        agent_runner=_noop_runner,
    )
    try:
        tid = (await k.handle_rpc("thread.create", {"workspace_root": str(ws), "bare": True}))[
            "thread_id"
        ]
        t1 = await k.handle_rpc("turn.start", {"thread_id": tid, "prompt": "turn 1"})
        await _wait_idle(k, tid)

        entered_restore = asyncio.Event()
        release_restore = asyncio.Event()
        loop = asyncio.get_running_loop()

        def _slow_restore(root: str, ref: str, **kwargs: Any) -> None:
            loop.call_soon_threadsafe(entered_restore.set)
            # Block the worker thread until the test releases it.
            fut = asyncio.run_coroutine_threadsafe(release_restore.wait(), loop)
            fut.result(timeout=5.0)

        import tobi_harness.sandbox.local_session as local_session_mod

        monkeypatch.setattr(local_session_mod, "restore_git_checkpoint", _slow_restore)

        rb_task1 = asyncio.create_task(
            k.handle_rpc(
                "turn.rollback",
                {
                    "thread_id": tid,
                    "target_turn_id": t1["turn_id"],
                    "restore_workspace": True,
                },
            )
        )
        await asyncio.wait_for(entered_restore.wait(), timeout=2.0)

        # Concurrent turn.start during restore_git_checkpoint must be rejected.
        with pytest.raises(RpcError) as exc_start:
            await k.handle_rpc("turn.start", {"thread_id": tid, "prompt": "racing turn"})
        assert exc_start.value.code == TURN_ALREADY_RUNNING

        # Concurrent second rollback on the same turn waits on lock, then sees already rolled back.
        rb_task2 = asyncio.create_task(
            k.handle_rpc(
                "turn.rollback",
                {
                    "thread_id": tid,
                    "target_turn_id": t1["turn_id"],
                    "restore_workspace": False,
                },
            )
        )
        await asyncio.sleep(0.02)
        assert not rb_task2.done()

        release_restore.set()
        res1 = await rb_task1
        assert res1["rolled_back"] is True

        with pytest.raises(RpcError) as exc_rb2:
            await rb_task2
        assert exc_rb2.value.code == CHECKPOINT_NOT_FOUND

        # After rollback finishes, thread is idle and accepts a new turn cleanly.
        assert k._require_thread(tid).active_turn_id is None
        t_after = await k.handle_rpc("turn.start", {"thread_id": tid, "prompt": "post rollback"})
        await _wait_idle(k, tid)
        assert t_after["turn_id"] != t1["turn_id"]
    finally:
        k.store.close()


async def test_turn_rollback_preserves_monotonic_steps_horizon_and_cancels_plan_futures(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "repo"
    _init_git_repo(ws, "v0\n")

    archive = ArchiveStore(tmp_path / "archive")
    k = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=archive,
        workspace_root=str(ws),
        agent_runner=_noop_runner,
    )
    try:
        tid = (await k.handle_rpc("thread.create", {"workspace_root": str(ws), "bare": True}))[
            "thread_id"
        ]
        st = k._require_thread(tid)

        await k.handle_rpc("turn.start", {"thread_id": tid, "prompt": "turn 1 keep"})
        await _wait_idle(k, tid)
        t2 = await k.handle_rpc("turn.start", {"thread_id": tid, "prompt": "turn 2 drop"})
        await _wait_idle(k, tid)
        await k.handle_rpc("turn.start", {"thread_id": tid, "prompt": "turn 3 drop"})
        await _wait_idle(k, tid)

        # Simulate archived step outputs for steps 1..3 and a folded prefix at horizon_step=1.
        for step_num in (1, 2, 3):
            archive.archive_step(
                tid,
                TurnMeta(step=step_num, raw_chars=10, ok=True),
                f"original-step-{step_num}",
            )
        segs = st.engine.segments()
        assert segs
        st.engine.commit_fold(
            CompactionPlan(action="COMPACT", segments=[segs[0].id], reason="test")
        )
        horizon_before = st.engine.horizon_step
        assert horizon_before >= 1
        turn_index_before = st.turn_index
        assert turn_index_before >= 3

        # Register pending plan and question futures to verify both get cancelled.
        loop = asyncio.get_running_loop()
        plan_fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        question_fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        st.pending_plan_futures["plan_apr_1"] = plan_fut
        st.pending_plan_approval = {"approval_id": "plan_apr_1"}
        st.pending_question_futures["q_1"] = question_fut
        st.pending_question = {"question_id": "q_1"}

        rb = await k.handle_rpc(
            "turn.rollback",
            {"thread_id": tid, "target_turn_id": t2["turn_id"], "restore_workspace": False},
        )
        assert rb["rolled_back"] is True

        # 1. Both pending_plan_futures and pending_question_futures cancelled & cleared.
        assert plan_fut.cancelled()
        assert question_fut.cancelled()
        assert not st.pending_plan_futures
        assert not st.pending_question_futures
        assert st.pending_plan_approval is None
        assert st.pending_question is None

        # 2. Monotonic horizon_step (never rewound below horizon_before) and monotonic turn_index.
        assert st.engine.horizon_step >= horizon_before
        thread_row = k.store.get_thread(tid)
        assert thread_row is not None
        assert int(thread_row["horizon_step"]) >= horizon_before
        assert st.turn_index >= turn_index_before

        # 3. Subsequent turn advances past high-water mark so step_2.txt is NEVER overwritten.
        await k.handle_rpc("turn.start", {"thread_id": tid, "prompt": "turn 4 fresh"})
        await _wait_idle(k, tid)
        assert st.turn_index > turn_index_before
        step2_rec = archive.get_steps(tid, [2])[0]
        assert step2_rec["content"] == "original-step-2"

        # 4. thread.fork and thread.reload MUST NOT resurrect rolled-back turns (turn 2, turn 3).
        fork_res = await k.handle_rpc("thread.fork", {"thread_id": tid})
        fork_st = k._require_thread(fork_res["thread_id"])
        fork_turns = k.store.list_turns(fork_res["thread_id"])
        fork_prompts = [t["prompt"] for t in fork_turns]
        assert "turn 1 keep" in fork_prompts
        assert "turn 4 fresh" in fork_prompts
        assert "turn 2 drop" not in fork_prompts
        assert "turn 3 drop" not in fork_prompts
        fork_rendered = json.dumps(fork_st.engine.render(), ensure_ascii=False)
        assert "turn 2 drop" not in fork_rendered
        assert "turn 3 drop" not in fork_rendered

        reload_res = await k.handle_rpc(
            "thread.reload", {"thread_id": tid, "reload_plugins": False}
        )
        reload_st = k._require_thread(reload_res["thread_id"])
        reload_turns = k.store.list_turns(reload_res["thread_id"])
        reload_prompts = [t["prompt"] for t in reload_turns]
        assert "turn 1 keep" in reload_prompts
        assert "turn 4 fresh" in reload_prompts
        assert "turn 2 drop" not in reload_prompts
        assert "turn 3 drop" not in reload_prompts
        reload_rendered = json.dumps(reload_st.engine.render(), ensure_ascii=False)
        assert "turn 2 drop" not in reload_rendered
        assert "turn 3 drop" not in reload_rendered
    finally:
        k.store.close()


async def test_thread_reload_rejects_when_any_other_thread_has_active_turn(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()

    k = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "archive"),
        workspace_root=str(ws),
        agent_runner=_noop_runner,
    )
    try:
        tid_a = (await k.handle_rpc("thread.create", {"workspace_root": str(ws), "bare": True}))[
            "thread_id"
        ]
        tid_b = (await k.handle_rpc("thread.create", {"workspace_root": str(ws), "bare": True}))[
            "thread_id"
        ]

        # Thread B has an active turn; Thread A is idle.
        st_b = k._require_thread(tid_b)
        st_b.active_turn_id = "turn_live_on_b"

        with pytest.raises(RpcError) as exc_info:
            await k.handle_rpc("thread.reload", {"thread_id": tid_a, "reload_plugins": True})
        assert exc_info.value.code == TURN_ALREADY_RUNNING
        assert tid_b in (exc_info.value.data or {}).get("active_threads", [])

        # Clear Thread B's active turn -> reload succeeds.
        st_b.active_turn_id = None
        res = await k.handle_rpc("thread.reload", {"thread_id": tid_a, "reload_plugins": False})
        assert res["parent_thread_id"] == tid_a
    finally:
        k.store.close()


async def test_thread_reload_serializes_concurrent_reloads_and_blocks_turn_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()

    k = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "archive"),
        workspace_root=str(ws),
        agent_runner=_noop_runner,
    )
    try:
        tid_a = (await k.handle_rpc("thread.create", {"workspace_root": str(ws), "bare": True}))[
            "thread_id"
        ]
        tid_b = (await k.handle_rpc("thread.create", {"workspace_root": str(ws), "bare": True}))[
            "thread_id"
        ]

        entered_reload = asyncio.Event()
        release_reload = asyncio.Event()
        in_flight = 0
        max_concurrent = 0
        call_count = 0

        async def _slow_reload_all(*, extra_dir: Any = None) -> dict[str, Any]:
            nonlocal in_flight, max_concurrent, call_count
            call_count += 1
            in_flight += 1
            max_concurrent = max(max_concurrent, in_flight)
            entered_reload.set()
            try:
                await release_reload.wait()
                return {
                    "plugins": [],
                    "count": 0,
                    "errors": [],
                    "generation": call_count,
                    "requires_new_thread": True,
                }
            finally:
                in_flight -= 1

        async def _noop_sync(*, force_reload: bool = False) -> dict[str, Any]:
            return {
                "generation": 1,
                "loaded": [],
                "errors": [],
                "requires_new_thread": True,
            }

        monkeypatch.setattr(k.plugin_manager, "reload_all", _slow_reload_all)
        monkeypatch.setattr(k, "_sync_stable_plugins", _noop_sync)

        r1 = asyncio.create_task(
            k.handle_rpc("thread.reload", {"thread_id": tid_a, "reload_plugins": True})
        )
        await asyncio.wait_for(entered_reload.wait(), timeout=2.0)

        # While reload_plugins is in progress, turn.start on BOTH parent (tid_a) and
        # sibling (tid_b) MUST be rejected with TURN_ALREADY_RUNNING.
        with pytest.raises(RpcError) as exc_parent:
            await k.handle_rpc("turn.start", {"thread_id": tid_a, "prompt": "race parent"})
        assert exc_parent.value.code == TURN_ALREADY_RUNNING

        with pytest.raises(RpcError) as exc_sibling:
            await k.handle_rpc("turn.start", {"thread_id": tid_b, "prompt": "race sibling"})
        assert exc_sibling.value.code == TURN_ALREADY_RUNNING

        # Concurrent second thread.reload must wait on the reload lock rather than overlapping.
        r2 = asyncio.create_task(
            k.handle_rpc("thread.reload", {"thread_id": tid_b, "reload_plugins": True})
        )
        await asyncio.sleep(0.02)
        assert not r2.done()
        assert max_concurrent == 1

        release_reload.set()
        res1, res2 = await asyncio.gather(r1, r2)
        assert res1["parent_thread_id"] == tid_a
        assert res2["parent_thread_id"] == tid_b
        assert max_concurrent == 1
        assert call_count == 2

        # Guards are released cleanly after reload finishes.
        assert k._require_thread(tid_a).active_turn_id is None
        assert k._require_thread(tid_b).active_turn_id is None
    finally:
        k.store.close()


async def test_plugin_manager_and_host_reload_serialize_concurrent_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. PluginManager.reload_all serialization
    pm = PluginManager()
    pm_in_flight = 0
    pm_max = 0
    pm_entered = asyncio.Event()
    pm_release = asyncio.Event()

    async def _slow_aclose() -> None:
        nonlocal pm_in_flight, pm_max
        pm_in_flight += 1
        pm_max = max(pm_max, pm_in_flight)
        pm_entered.set()
        try:
            await pm_release.wait()
        finally:
            pm_in_flight -= 1

    monkeypatch.setattr(pm, "aclose_all", _slow_aclose)
    monkeypatch.setattr(pm, "_discover_entry_points", lambda *, reload_modules: ([], []))
    monkeypatch.setattr(pm, "_discover_file_plugins", lambda d: [])

    t1 = asyncio.create_task(pm.reload_all())
    await asyncio.wait_for(pm_entered.wait(), timeout=2.0)
    t2 = asyncio.create_task(pm.reload_all())
    await asyncio.sleep(0.02)
    assert pm_max == 1
    pm_release.set()
    r1, r2 = await asyncio.gather(t1, t2)
    assert pm_max == 1
    assert {r1["generation"], r2["generation"]} == {1, 2}

    # 2. PluginHostSupervisor.reload serialization
    host = PluginHostSupervisor()
    host_in_flight = 0
    host_max = 0
    host_entered = asyncio.Event()
    host_release = asyncio.Event()

    async def _slow_stop() -> None:
        nonlocal host_in_flight, host_max
        host_in_flight += 1
        host_max = max(host_max, host_in_flight)
        host_entered.set()
        try:
            await host_release.wait()
        finally:
            host_in_flight -= 1

    async def _fake_start() -> dict[str, Any]:
        host._generation += 1
        return {"plugin_api": "1"}

    monkeypatch.setattr(host, "stop", _slow_stop)
    monkeypatch.setattr(host, "start", _fake_start)

    h1 = asyncio.create_task(host.reload([]))
    await asyncio.wait_for(host_entered.wait(), timeout=2.0)
    h2 = asyncio.create_task(host.reload([]))
    await asyncio.sleep(0.02)
    assert host_max == 1
    host_release.set()
    hr1, hr2 = await asyncio.gather(h1, h2)
    assert host_max == 1
    assert {hr1["generation"], hr2["generation"]} == {1, 2}


async def test_rollback_and_reload_reject_during_in_flight_turn_cancel_cleanup(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "repo"
    _init_git_repo(ws, "v0\n")

    k = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "archive"),
        workspace_root=str(ws),
        agent_runner=_noop_runner,
    )
    try:
        tid_a = (await k.handle_rpc("thread.create", {"workspace_root": str(ws), "bare": True}))[
            "thread_id"
        ]
        tid_b = (await k.handle_rpc("thread.create", {"workspace_root": str(ws), "bare": True}))[
            "thread_id"
        ]
        t1 = await k.handle_rpc("turn.start", {"thread_id": tid_a, "prompt": "turn 1"})
        await _wait_idle(k, tid_a)

        # Simulate _rpc_turn_cancel mid-cleanup on tid_a (active_turn_id is None,
        # but _is_thread_cancelling(tid_a) is True).
        k._enter_thread_cancel(tid_a)
        try:
            assert k._require_thread(tid_a).active_turn_id is None
            assert k._is_thread_cancelling(tid_a) is True

            # 1. turn.rollback on tid_a must reject with TURN_ALREADY_RUNNING.
            with pytest.raises(RpcError) as exc_rb:
                await k.handle_rpc(
                    "turn.rollback",
                    {
                        "thread_id": tid_a,
                        "target_turn_id": t1["turn_id"],
                        "restore_workspace": False,
                    },
                )
            assert exc_rb.value.code == TURN_ALREADY_RUNNING

            # 2. thread.reload on tid_a itself must reject with TURN_ALREADY_RUNNING.
            with pytest.raises(RpcError) as exc_rel_self:
                await k.handle_rpc("thread.reload", {"thread_id": tid_a, "reload_plugins": False})
            assert exc_rel_self.value.code == TURN_ALREADY_RUNNING

            # 3. thread.reload(reload_plugins=True) on sibling tid_b must reject because tid_a is cancelling.
            with pytest.raises(RpcError) as exc_rel_sib:
                await k.handle_rpc("thread.reload", {"thread_id": tid_b, "reload_plugins": True})
            assert exc_rel_sib.value.code == TURN_ALREADY_RUNNING
            assert tid_a in (exc_rel_sib.value.data or {}).get("active_threads", [])
        finally:
            k._exit_thread_cancel(tid_a)

        # Once cancel cleanup completes, reload and rollback succeed.
        rb = await k.handle_rpc(
            "turn.rollback",
            {"thread_id": tid_a, "target_turn_id": t1["turn_id"], "restore_workspace": False},
        )
        assert rb["rolled_back"] is True
    finally:
        k.store.close()
