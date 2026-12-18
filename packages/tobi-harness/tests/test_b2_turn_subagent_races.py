"""Concurrency and state-machine regression tests for P1-10, P1-13, P1-14, and P2-9."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

from tobi_harness.errors import TURN_ALREADY_RUNNING, RpcError
from tobi_harness.kernel import ServerKernel
from tobi_harness.runtime.subagents import SubagentRunState
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


class Batch2TurnSubagentRaceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.workspace = root / "ws"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.store = SessionStore(db_path=root / "sessions.db")
        self.archive = ArchiveStore(home=root / "archive")
        self.kernel = ServerKernel(
            store=self.store,
            archive=self.archive,
            workspace_root=str(self.workspace),
        )

    async def asyncTearDown(self) -> None:
        try:
            await self.kernel.aclose()
        finally:
            self.store.close()
            try:
                self._tmp.cleanup()
            except OSError:
                pass

    async def _create_thread(self) -> str:
        res = await self.kernel._rpc_thread_create({"workspace_root": str(self.workspace)})
        return str(res["thread_id"])

    # ------------------------------------------------------------------
    # P1-10: turn.start during turn.cancel async cleanup window
    # ------------------------------------------------------------------
    async def test_p1_10_turn_start_rejected_during_turn_cancel_cleanup(self) -> None:
        tid = await self._create_thread()
        st = self.kernel.threads[tid]

        turn1_started = asyncio.Event()
        turn2_started = asyncio.Event()
        cleanup_entered = asyncio.Event()
        cleanup_release = asyncio.Event()
        call_count = 0

        async def _runner(**kwargs: Any) -> dict[str, Any]:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                turn1_started.set()
                await asyncio.sleep(30)
                return {"assistant_text": "turn1"}
            turn2_started.set()
            return {"assistant_text": "turn2-ok"}

        self.kernel.agent_runner = _runner

        orig_cleanup = st.sandbox.cleanup

        async def _slow_cleanup() -> None:
            cleanup_entered.set()
            await cleanup_release.wait()
            await orig_cleanup()

        st.sandbox.cleanup = _slow_cleanup  # type: ignore[method-assign]

        t1 = await self.kernel._rpc_turn_start({"thread_id": tid, "prompt": "first"})
        await asyncio.wait_for(turn1_started.wait(), timeout=2.0)

        cancel_task = asyncio.create_task(
            self.kernel._rpc_turn_cancel({"thread_id": tid, "turn_id": t1["turn_id"]})
        )
        await asyncio.wait_for(cleanup_entered.wait(), timeout=2.0)

        # At this point _run_turn's finally has cleared st.active_turn_id = None,
        # while _rpc_turn_cancel is suspended in st.sandbox.cleanup().
        self.assertIsNone(st.active_turn_id)

        with self.assertRaises(RpcError) as ctx:
            await self.kernel._rpc_turn_start({"thread_id": tid, "prompt": "raced"})
        self.assertEqual(ctx.exception.code, TURN_ALREADY_RUNNING)

        # Release cancel cleanup and ensure cancel finishes cleanly.
        cleanup_release.set()
        cancel_res = await asyncio.wait_for(cancel_task, timeout=2.0)
        self.assertTrue(cancel_res["cancelled"])
        self.assertIsNone(st.active_turn_id)
        self.assertIsNone(st.active_task)

        # Now a new turn can start and complete normally without corruption.
        t2 = await self.kernel._rpc_turn_start({"thread_id": tid, "prompt": "second"})
        await asyncio.wait_for(turn2_started.wait(), timeout=2.0)
        if st.active_task is not None:
            await asyncio.wait_for(st.active_task, timeout=2.0)
        self.assertIsNone(st.active_turn_id)
        self.assertNotEqual(t1["turn_id"], t2["turn_id"])

    # ------------------------------------------------------------------
    # P2-9: No double on_child_turn_finished on direct child-thread cancel
    # ------------------------------------------------------------------
    async def test_p2_9_direct_child_turn_cancel_notifies_once(self) -> None:
        parent_tid = await self._create_thread()
        parent_st = self.kernel.threads[parent_tid]

        # Spawn a quick subagent that completes so we have a real child thread.
        async def _quick_runner(**kwargs: Any) -> dict[str, Any]:
            return {"assistant_text": "initial-done"}

        self.kernel.agent_runner = _quick_runner
        spawned = await self.kernel.subagent_manager.spawn(
            parent_st,
            goal="initial work",
            name="worker-a",
            background=False,
        )
        child_tid = spawned["child_thread_id"]
        run_id = spawned["run"]["run_id"]

        # Now run a direct user turn on the child thread and cancel it via turn.cancel.
        direct_started = asyncio.Event()

        async def _blocking_runner(**kwargs: Any) -> dict[str, Any]:
            direct_started.set()
            await asyncio.sleep(30)
            return {"assistant_text": "never"}

        self.kernel.agent_runner = _blocking_runner
        finished_calls: list[tuple[str, str]] = []
        orig_on_finished = self.kernel.subagent_manager.on_child_turn_finished

        def _spy_on_finished(
            child_st: Any, turn_id: str, *, status: str, error: str | None = None
        ) -> None:
            finished_calls.append((turn_id, status))
            orig_on_finished(child_st, turn_id, status=status, error=error)

        self.kernel.subagent_manager.on_child_turn_finished = _spy_on_finished  # type: ignore[method-assign]

        t_res = await self.kernel._rpc_turn_start({"thread_id": child_tid, "prompt": "direct"})
        await asyncio.wait_for(direct_started.wait(), timeout=2.0)
        await self.kernel._rpc_turn_cancel({"thread_id": child_tid, "turn_id": t_res["turn_id"]})

        self.assertEqual(len(finished_calls), 1)
        self.assertEqual(finished_calls[0][1], "cancelled")
        run = self.kernel.subagent_manager.get_run(run_id)
        self.assertIsNotNone(run)
        assert run is not None
        self.assertEqual(run.status, "cancelled")

    # ------------------------------------------------------------------
    # P1-13a: Direct turn.cancel on child thread stops run._task
    # ------------------------------------------------------------------
    async def test_p1_13_direct_turn_cancel_stops_subagent_task(self) -> None:
        parent_tid = await self._create_thread()
        parent_st = self.kernel.threads[parent_tid]

        sub_started = asyncio.Event()
        sub_cancelled = asyncio.Event()
        sub_completed = asyncio.Event()

        async def _slow_subagent_runner(**kwargs: Any) -> dict[str, Any]:
            sub_started.set()
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                sub_cancelled.set()
                raise
            sub_completed.set()
            return {"assistant_text": "should-never-complete"}

        self.kernel.agent_runner = _slow_subagent_runner
        spawned = await self.kernel.subagent_manager.spawn(
            parent_st,
            goal="long background task",
            name="bg-worker",
            background=True,
        )
        child_tid = spawned["child_thread_id"]
        run_id = spawned["run"]["run_id"]
        run = self.kernel.subagent_manager.get_run(run_id)
        assert run is not None
        child_st = self.kernel.threads[child_tid]

        await asyncio.wait_for(sub_started.wait(), timeout=2.0)
        # run._task must be wired to child_st.active_task.
        self.assertIsNotNone(run._task)
        self.assertIs(child_st.active_task, run._task)

        # Call turn.cancel directly on the child thread.
        res = await self.kernel._rpc_turn_cancel({"thread_id": child_tid})
        self.assertTrue(res["cancelled"])

        await asyncio.wait_for(sub_cancelled.wait(), timeout=2.0)
        self.assertFalse(sub_completed.is_set())
        self.assertEqual(run.status, "cancelled")
        self.assertTrue(run.done_event.is_set())
        self.assertIsNone(child_st.active_turn_id)
        self.assertIsNone(child_st.active_task)
        self.assertIsNone(run._task)

    # ------------------------------------------------------------------
    # P1-13b: Subagent timeout cleans up approvals, sandbox_session, tasks, grandchildren
    # ------------------------------------------------------------------
    async def test_p1_13_subagent_timeout_cleans_up_approvals_and_resources(self) -> None:
        parent_tid = await self._create_thread()
        parent_st = self.kernel.threads[parent_tid]

        approval_registered = asyncio.Event()
        decision_future_holder: list[asyncio.Future[str]] = []

        async def _stalled_with_approval(**kwargs: Any) -> dict[str, Any]:
            child_st = kwargs["thread"]
            turn_id = kwargs["turn_id"]
            # Persist a pending approval in SQLite and register an in-memory decision future.
            self.store.create_approval(
                {
                    "approval_id": "apr_sub_timeout_1",
                    "thread_id": child_st.thread_id,
                    "turn_id": turn_id,
                    "item_id": "itm_1",
                    "tool_name": "shell",
                    "args": {"command": "echo hi"},
                    "status": "pending",
                }
            )
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[str] = loop.create_future()
            child_st.pending_decisions["apr_sub_timeout_1"] = fut
            decision_future_holder.append(fut)
            approval_registered.set()
            await fut
            return {"assistant_text": "unreachable"}

        self.kernel.agent_runner = _stalled_with_approval

        # Patch config defaults so exec_timeout_s honors our short timeout (0.5s).
        with patch(
            "tobi_harness.runtime.subagents._resolve_subagent_config",
            return_value={
                "max_steps": 4,
                "timeout_s": 0.5,
                "max_tokens": None,
                "temperature": 0.2,
            },
        ):
            spawned = await self.kernel.subagent_manager.spawn(
                parent_st,
                goal="wait on approval forever",
                name="timeout-worker",
                background=True,
                timeout_s=0.5,
            )
            child_tid = spawned["child_thread_id"]
            run_id = spawned["run"]["run_id"]
            run = self.kernel.subagent_manager.get_run(run_id)
            assert run is not None
            child_st = self.kernel.threads[child_tid]

            await asyncio.wait_for(approval_registered.wait(), timeout=2.0)

            # Attach a mock sandbox_session, spy on task_manager.cleanup_thread, and
            # register a fake running grandchild subagent owned by child_tid.
            fake_sandbox_session = AsyncMock()
            child_st.sandbox_session = fake_sandbox_session

            task_cleanup_calls: list[str] = []
            orig_task_cleanup = self.kernel.task_manager.cleanup_thread

            async def _spy_task_cleanup(thread_id: str, *, include_daemons: bool = False) -> int:
                task_cleanup_calls.append(thread_id)
                return await orig_task_cleanup(thread_id, include_daemons=include_daemons)

            self.kernel.task_manager.cleanup_thread = _spy_task_cleanup  # type: ignore[method-assign]

            grandchild_run = SubagentRunState(
                run_id="sub_grandchild_1",
                thread_id=child_tid,
                profile="explore",
                role="grandchild",
                name="grandchild",
                goal="nested work",
                child_thread_id=f"{child_tid}:sub_grandchild_1",
                status="running",
            )
            self.kernel.subagent_manager._runs[grandchild_run.run_id] = grandchild_run

            # Wait for the subagent to time out.
            await asyncio.wait_for(run.done_event.wait(), timeout=3.0)

        self.assertEqual(run.status, "failed")
        self.assertTrue(run.timed_out)
        # SQLite pending approvals must be cancelled and refreshed to 0.
        self.assertEqual(self.store.list_pending_approvals(child_tid), [])
        self.assertEqual(run.pending_approvals_count, 0)
        # In-memory decision future must be cancelled and cleared.
        self.assertEqual(len(decision_future_holder), 1)
        self.assertTrue(decision_future_holder[0].cancelled())
        self.assertEqual(child_st.pending_decisions, {})
        # sandbox_session, task_manager, and grandchild subagent must all be cleaned up.
        fake_sandbox_session.cleanup.assert_awaited_once()
        self.assertIn(child_tid, task_cleanup_calls)
        self.assertEqual(grandchild_run.status, "cancelled")

    # ------------------------------------------------------------------
    # P1-14: Swarm board wakeup ignores cancelled subagents & deleted worktrees
    # ------------------------------------------------------------------
    async def test_p1_14_board_wakeup_skips_cancelled_and_deleted_worktree_subagents(self) -> None:
        parent_tid = await self._create_thread()
        parent_st = self.kernel.threads[parent_tid]

        woken_threads: list[str] = []

        async def _tracking_runner(**kwargs: Any) -> dict[str, Any]:
            woken_threads.append(kwargs["thread"].thread_id)
            return {"assistant_text": "ok"}

        self.kernel.agent_runner = _tracking_runner

        # 1. Spawn worker-alive (completes normally, eligible for wakeup).
        alive_res = await self.kernel.subagent_manager.spawn(
            parent_st,
            goal="alive worker",
            name="alive",
            background=False,
        )
        alive_tid = alive_res["child_thread_id"]
        alive_run_id = alive_res["run"]["run_id"]

        # 2. Spawn worker-cancelled and cancel it.
        cancel_gate = asyncio.Event()

        async def _blocking_for_cancel(**kwargs: Any) -> dict[str, Any]:
            cancel_gate.set()
            await asyncio.sleep(30)
            return {"assistant_text": "never"}

        self.kernel.agent_runner = _blocking_for_cancel
        cancelled_res = await self.kernel.subagent_manager.spawn(
            parent_st,
            goal="to be cancelled",
            name="ghost",
            background=True,
        )
        cancelled_run_id = cancelled_res["run"]["run_id"]
        cancelled_tid = cancelled_res["child_thread_id"]
        await asyncio.wait_for(cancel_gate.wait(), timeout=2.0)
        await self.kernel.subagent_manager.cancel_run(cancelled_run_id)
        cancelled_run = self.kernel.subagent_manager.get_run(cancelled_run_id)
        assert cancelled_run is not None
        self.assertEqual(cancelled_run.status, "cancelled")

        # 3. Spawn worker-stale-wt with a worktree path that no longer exists on disk.
        self.kernel.agent_runner = _tracking_runner
        stale_res = await self.kernel.subagent_manager.spawn(
            parent_st,
            goal="stale worktree worker",
            name="stalewt",
            background=False,
        )
        stale_run_id = stale_res["run"]["run_id"]
        stale_run = self.kernel.subagent_manager.get_run(stale_run_id)
        assert stale_run is not None
        stale_run.workspace_mode = "worktree"
        stale_run.worktree_path = str(self.workspace / "deleted_worktree_dir")

        woken_threads.clear()

        # Direct @ghost mention must NOT revive the cancelled subagent.
        woken_direct = await self.kernel.subagent_manager.deliver_board_wakeup(
            parent_tid,
            {"seq": 1, "sender": "coordinator", "text": "@ghost please resume"},
            ["ghost"],
        )
        self.assertEqual(woken_direct, [])
        self.assertEqual(cancelled_run.status, "cancelled")

        # @all broadcast must wake only @alive, skipping @ghost (cancelled) and @stalewt (deleted worktree).
        woken_all = await self.kernel.subagent_manager.deliver_board_wakeup(
            parent_tid,
            {"seq": 2, "sender": "coordinator", "text": "@all sync up"},
            ["all"],
        )
        self.assertEqual(woken_all, [alive_run_id])
        alive_run = self.kernel.subagent_manager.get_run(alive_run_id)
        assert alive_run is not None
        await asyncio.wait_for(alive_run.done_event.wait(), timeout=2.0)
        self.assertEqual(woken_threads, [alive_tid])
        self.assertNotIn(cancelled_tid, woken_threads)
        self.assertEqual(cancelled_run.status, "cancelled")

    # ------------------------------------------------------------------
    # Cross-worker sentinel guard (#38 item 1): turn.cancel during rollback/reload
    # ------------------------------------------------------------------
    async def test_turn_cancel_rejects_internal_lifecycle_sentinels(self) -> None:
        tid = await self._create_thread()
        st = self.kernel.threads[tid]

        cleanup_spy = AsyncMock()
        st.sandbox.cleanup = cleanup_spy  # type: ignore[method-assign]

        emitted: list[str] = []
        self.kernel.subscribe(tid, lambda env: emitted.append(str(env.get("event") or "")))

        for sentinel in ("__rollback__:turn_1", "__reload__:thr_1"):
            st.active_turn_id = sentinel
            with self.assertRaises(RpcError) as ctx:
                await self.kernel._rpc_turn_cancel({"thread_id": tid})
            self.assertEqual(ctx.exception.code, TURN_ALREADY_RUNNING)
            self.assertEqual(st.active_turn_id, sentinel)

        cleanup_spy.assert_not_awaited()
        self.assertNotIn("turn.cancelled", emitted)
        st.active_turn_id = None
