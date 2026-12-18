"""Regression tests for Batch 3 lifecycle P2 bugs (P2-10, P2-11)."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from tobi_harness.kernel import ServerKernel
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


class Batch3LifecycleCleanupTests(unittest.IsolatedAsyncioTestCase):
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

    async def _create_thread(self, **extra: Any) -> str:
        params: dict[str, Any] = {
            "workspace_root": str(self.workspace),
            "sandbox_policy": "workspace-write",
            "approval_policy": "never",
            **extra,
        }
        res = await self.kernel.handle_rpc("thread.create", params)
        return str(res["thread_id"])

    # ------------------------------------------------------------------
    # P2-10a: _drain_subagent_notices re-queues notices on _launch_turn failure
    # ------------------------------------------------------------------
    async def test_p2_10_drain_subagent_notices_requeues_front_and_logs_on_launch_failure(
        self,
    ) -> None:
        tid = await self._create_thread()
        st = self.kernel.threads[tid]

        notice_1 = {
            "run_id": "sub_1",
            "name": "alpha",
            "role": "scout",
            "profile": "explore",
            "model": "gpt-4o-mini",
            "provider": "openai",
            "child_thread_id": f"{tid}:sub_1",
            "status": "completed",
            "elapsed_s": 0.4,
            "output": "alpha done",
            "error": None,
        }
        notice_2 = {
            "run_id": "sub_2",
            "name": "beta",
            "role": "worker",
            "profile": "default",
            "model": "gpt-4o-mini",
            "provider": "openai",
            "child_thread_id": f"{tid}:sub_2",
            "status": "failed",
            "elapsed_s": 0.8,
            "output": "",
            "error": "boom",
        }
        notice_3 = {
            "run_id": "sub_3",
            "name": "gamma",
            "role": "worker",
            "profile": "default",
            "model": "gpt-4o-mini",
            "provider": "openai",
            "child_thread_id": f"{tid}:sub_3",
            "status": "completed",
            "elapsed_s": 0.2,
            "output": "gamma done",
            "error": None,
        }
        st.pending_subagent_notices = [notice_1, notice_2]

        async def _failing_launch(*args: Any, **kwargs: Any) -> dict[str, Any]:
            # Simulate another notice arriving while _launch_turn was in flight.
            st.pending_subagent_notices.append(notice_3)
            raise RuntimeError("transient launch failure")

        with (
            patch.object(self.kernel, "_launch_turn", side_effect=_failing_launch),
            self.assertLogs("tobi_harness.kernel.turns", level="WARNING") as cm,
        ):
            await self.kernel._drain_subagent_notices(tid)

        self.assertTrue(
            any("Failed to launch subagent wakeup turn" in msg for msg in cm.output),
            cm.output,
        )
        # Original notices must be restored at the front, preserving FIFO order before notice_3.
        self.assertEqual(
            [n["run_id"] for n in st.pending_subagent_notices],
            ["sub_1", "sub_2", "sub_3"],
        )

        # Subsequent drain succeeds and delivers all three notices.
        launched: list[dict[str, Any]] = []

        async def _ok_launch(
            thread_st: Any,
            *,
            visible_prompt: str,
            llm_prompt: str | None = None,
            source: str | None = None,
            **kwargs: Any,
        ) -> dict[str, Any]:
            launched.append(
                {
                    "visible_prompt": visible_prompt,
                    "llm_prompt": llm_prompt or "",
                    "source": source,
                }
            )
            return {"turn_id": "turn_ok", "thread_id": thread_st.thread_id, "status": "running"}

        with patch.object(self.kernel, "_launch_turn", side_effect=_ok_launch):
            await self.kernel._drain_subagent_notices(tid)

        self.assertEqual(st.pending_subagent_notices, [])
        self.assertEqual(len(launched), 1)
        self.assertEqual(launched[0]["source"], "subagent_wakeup")
        for rid in ("sub_1", "sub_2", "sub_3"):
            self.assertIn(rid, launched[0]["llm_prompt"])

    # ------------------------------------------------------------------
    # P2-10b: send_message / board-woken worker wakes idle parent
    # ------------------------------------------------------------------
    async def test_p2_10_board_woken_worker_wakes_idle_parent(self) -> None:
        parent_tid = await self._create_thread()
        parent_st = self.kernel.threads[parent_tid]

        wakeup_prompts: list[str] = []
        second_wakeup = asyncio.Event()
        spawned_runs: dict[str, str] = {}

        async def _runner(
            *, thread: Any, turn_id: str, prompt: str, **kwargs: Any
        ) -> dict[str, Any]:
            if thread.subagent_run_id:
                if "[Swarm Board" in prompt:
                    return {"assistant_text": "BOARD_WAKEUP_RESULT_42", "tool_calls": []}
                return {"assistant_text": "initial child ok", "tool_calls": []}
            if "<subagent_notifications>" in prompt:
                wakeup_prompts.append(prompt)
                if "BOARD_WAKEUP_RESULT_42" in prompt:
                    second_wakeup.set()
                return {"assistant_text": "parent synthesized", "tool_calls": []}
            # Initial parent turn: spawn worker-b synchronously so parent then goes idle.
            res = await thread.registry.dispatch(
                "subagent",
                {
                    "action": "spawn",
                    "goal": "initial work",
                    "name": "worker-b",
                    "background": False,
                },
                thread=thread,
                turn=turn_id,
            )
            payload = json.loads(res.output)
            spawned_runs["worker-b"] = payload["run"]["run_id"]
            return {"assistant_text": "spawned worker-b and going idle", "tool_calls": []}

        self.kernel.agent_runner = _runner
        await self.kernel.handle_rpc(
            "turn.start", {"thread_id": parent_tid, "prompt": "Start swarm"}
        )
        # Wait for initial parent turn to finish so parent is idle.
        for _ in range(100):
            if parent_st.active_turn_id is None and "worker-b" in spawned_runs:
                break
            await asyncio.sleep(0.02)
        self.assertIsNone(parent_st.active_turn_id)
        self.assertGreaterEqual(parent_st.turn_index, 1)

        worker_b_id = spawned_runs["worker-b"]
        worker_b = self.kernel.subagent_manager.get_run(worker_b_id)
        assert worker_b is not None
        self.assertTrue(worker_b._auto_wake_parent)

        # Wake worker-b via the swarm board while parent is idle.
        woken = await self.kernel.subagent_manager.deliver_board_wakeup(
            parent_tid,
            {"seq": 1, "sender": "worker-a", "text": "@worker-b please report back"},
            ["worker-b"],
        )
        self.assertEqual(woken, [worker_b_id])
        self.assertTrue(worker_b._auto_wake_parent)

        # Parent must be woken reactively with worker-b's board-woken result.
        await asyncio.wait_for(second_wakeup.wait(), timeout=3.0)
        self.assertTrue(any("BOARD_WAKEUP_RESULT_42" in p for p in wakeup_prompts))

        # Also verify a rehydrated run (where _auto_wake_parent defaulted to False)
        # still wakes an idle parent with turn_index > 0 when resumed via send_message.
        worker_b._auto_wake_parent = False
        resumed_wakeup = asyncio.Event()

        async def _runner_resumed(
            *, thread: Any, turn_id: str, prompt: str, **kwargs: Any
        ) -> dict[str, Any]:
            if thread.subagent_run_id:
                return {"assistant_text": "RESUMED_RESULT_99", "tool_calls": []}
            if "<subagent_notifications>" in prompt and "RESUMED_RESULT_99" in prompt:
                wakeup_prompts.append(prompt)
                resumed_wakeup.set()
            return {"assistant_text": "ok", "tool_calls": []}

        self.kernel.agent_runner = _runner_resumed
        for _ in range(100):
            if parent_st.active_turn_id is None:
                break
            await asyncio.sleep(0.02)
        send_res = await self.kernel.subagent_manager.send_message(
            worker_b_id, "follow-up after restart", background=True
        )
        self.assertTrue(send_res["ok"])
        self.assertTrue(worker_b._auto_wake_parent)
        await asyncio.wait_for(resumed_wakeup.wait(), timeout=3.0)
        self.assertTrue(any("RESUMED_RESULT_99" in p for p in wakeup_prompts))

    # ------------------------------------------------------------------
    # P2-11a: thread.configure(plan_mode=False) resolves stale pending_plan_futures
    # ------------------------------------------------------------------
    async def test_p2_11_configure_plan_mode_false_resolves_pending_plan_future(self) -> None:
        tid = await self._create_thread(plan_mode=True)
        st = self.kernel.threads[tid]
        events: list[dict[str, Any]] = []
        self.kernel.subscribe(tid, lambda ev: events.append(ev))

        plan_task = asyncio.create_task(
            self.kernel._plan_exit(
                thread=st,
                thread_id=tid,
                turn_id="turn_plan_1",
                title="My Plan",
                plan="1. Step one",
            )
        )
        for _ in range(50):
            if st.pending_plan_futures:
                break
            await asyncio.sleep(0.01)
        self.assertEqual(len(st.pending_plan_futures), 1)
        approval_id = next(iter(st.pending_plan_futures))
        self.assertIsNotNone(st.pending_plan_approval)

        cfg_res = await self.kernel.handle_rpc(
            "thread.configure", {"thread_id": tid, "plan_mode": False}
        )
        self.assertFalse(cfg_res["plan_mode"])
        self.assertEqual(st.pending_plan_futures, {})
        self.assertIsNone(st.pending_plan_approval)

        plan_res = await asyncio.wait_for(plan_task, timeout=2.0)
        self.assertEqual(plan_res["decision"], "reject")
        self.assertFalse(plan_res["plan_mode"])
        self.assertFalse(st.plan_mode)

        resolved_evs = [
            e
            for e in events
            if e.get("event") == "plan.approval_resolved"
            and (e.get("payload") or {}).get("approval_id") == approval_id
        ]
        self.assertEqual(len(resolved_evs), 1)
        self.assertEqual(resolved_evs[0]["payload"]["decision"], "reject")

    # ------------------------------------------------------------------
    # P2-11b: thread.configure(goal_mode=True) resolves stale pending_plan_futures
    #         and preserves goal_mode=True, plan_mode=False
    # ------------------------------------------------------------------
    async def test_p2_11_configure_goal_mode_true_resolves_pending_plan_future(self) -> None:
        tid = await self._create_thread(plan_mode=True)
        st = self.kernel.threads[tid]
        events: list[dict[str, Any]] = []
        self.kernel.subscribe(tid, lambda ev: events.append(ev))

        plan_task = asyncio.create_task(
            self.kernel._plan_exit(
                thread=st,
                thread_id=tid,
                turn_id="turn_plan_2",
                title="My Plan",
                plan="1. Step one",
            )
        )
        for _ in range(50):
            if st.pending_plan_futures:
                break
            await asyncio.sleep(0.01)
        self.assertEqual(len(st.pending_plan_futures), 1)
        approval_id = next(iter(st.pending_plan_futures))

        cfg_res = await self.kernel.handle_rpc(
            "thread.configure", {"thread_id": tid, "goal_mode": True}
        )
        self.assertFalse(cfg_res["plan_mode"])
        self.assertTrue(cfg_res["goal_mode"])
        self.assertEqual(st.pending_plan_futures, {})
        self.assertIsNone(st.pending_plan_approval)

        plan_res = await asyncio.wait_for(plan_task, timeout=2.0)
        self.assertEqual(plan_res["decision"], "reject")
        self.assertFalse(st.plan_mode)
        self.assertTrue(st.goal_mode)

        row = self.store.get_thread(tid)
        assert row is not None
        self.assertFalse(bool(row.get("plan_mode")))
        self.assertTrue(bool(row.get("goal_mode")))

        resolved_evs = [
            e
            for e in events
            if e.get("event") == "plan.approval_resolved"
            and (e.get("payload") or {}).get("approval_id") == approval_id
        ]
        self.assertEqual(len(resolved_evs), 1)
        self.assertEqual(resolved_evs[0]["payload"]["decision"], "reject")

    # ------------------------------------------------------------------
    # P2-11c: Revise decision enforces mutual exclusivity (plan_mode=True, goal_mode=False)
    # ------------------------------------------------------------------
    async def test_p2_11_plan_revise_clears_goal_mode_for_mutual_exclusivity(self) -> None:
        tid = await self._create_thread(plan_mode=True)
        st = self.kernel.threads[tid]
        events: list[dict[str, Any]] = []
        self.kernel.subscribe(tid, lambda ev: events.append(ev))

        plan_task = asyncio.create_task(
            self.kernel._plan_exit(
                thread=st,
                thread_id=tid,
                turn_id="turn_plan_3",
                title="My Plan",
                plan="1. Step one",
            )
        )
        for _ in range(50):
            if st.pending_plan_futures:
                break
            await asyncio.sleep(0.01)
        approval_id = next(iter(st.pending_plan_futures))

        # Simulate stale/desynced goal_mode=True before user clicks Revise.
        st.goal_mode = True
        self.store.update_thread(tid, goal_mode=True)

        resolve_res = await self.kernel.handle_rpc(
            "plan.resolve",
            {
                "thread_id": tid,
                "approval_id": approval_id,
                "decision": "revise",
                "feedback": "Please add rollback steps",
            },
        )
        self.assertTrue(resolve_res["accepted"])

        plan_res = await asyncio.wait_for(plan_task, timeout=2.0)
        self.assertEqual(plan_res["decision"], "revise")
        self.assertTrue(plan_res["plan_mode"])
        self.assertTrue(st.plan_mode)
        self.assertFalse(st.goal_mode)

        row = self.store.get_thread(tid)
        assert row is not None
        self.assertTrue(bool(row.get("plan_mode")))
        self.assertFalse(bool(row.get("goal_mode")))

        cfg_evs = [
            e
            for e in events
            if e.get("event") == "thread.configured"
            and (e.get("payload") or {}).get("settings") == {"plan_mode": True, "goal_mode": False}
        ]
        self.assertEqual(len(cfg_evs), 1)


if __name__ == "__main__":
    unittest.main()
