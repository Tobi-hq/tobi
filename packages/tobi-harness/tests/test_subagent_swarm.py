"""Tests for first-class child-thread subagents and Swarm Message Board."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from tobi_harness.kernel import ServerKernel
from tobi_harness.providers.types import (
    ProviderConfig,
    ProviderRequest,
    ProviderResponse,
    ToolCallRequest,
)
from tobi_harness.runtime.swarm import extract_mentions
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


class _FakeStreamingTransport:
    """Deterministic streaming transport exercising real AgentLoop on child threads."""

    def __init__(self) -> None:
        self.calls: list[ProviderRequest] = []
        self.step = 0

    async def complete_stream(
        self,
        req: ProviderRequest,
        on_delta: Any = None,
        on_reasoning_delta: Any = None,
    ) -> ProviderResponse:
        self.calls.append(req)
        self.step += 1
        if self.step == 1:
            if on_reasoning_delta:
                on_reasoning_delta("Checking workspace files first.")
            return ProviderResponse(
                text="",
                reasoning_content="Checking workspace files first.",
                tool_calls=[
                    ToolCallRequest(
                        id="tc_read_1",
                        name="read_file",
                        arguments={"path": "alpha.txt"},
                    )
                ],
                prompt_tokens=100,
                cached_tokens=40,
                uncached_tokens=60,
                completion_tokens=20,
            )
        if self.step == 2:
            if on_delta:
                on_delta("Alpha says: ")
                on_delta("hello-from-alpha")
            return ProviderResponse(
                text="Alpha says: hello-from-alpha",
                tool_calls=[
                    ToolCallRequest(
                        id="tc_board_1",
                        name="board_post",
                        arguments={"text": "@coordinator [done] read alpha.txt"},
                    )
                ],
                prompt_tokens=150,
                cached_tokens=80,
                uncached_tokens=70,
                completion_tokens=30,
            )
        reply = f"Follow-up turn #{self.step}: acknowledged"
        if on_delta:
            on_delta(reply)
        return ProviderResponse(
            text=reply,
            tool_calls=[],
            prompt_tokens=180,
            cached_tokens=100,
            uncached_tokens=80,
            completion_tokens=15,
        )

    async def complete(self, req: ProviderRequest) -> ProviderResponse:
        return await self.complete_stream(req)

    def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
        return ProviderResponse(text="summary", prompt_tokens=10, completion_tokens=5)


class SubagentAndSwarmTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.workspace = root / "ws"
        self.workspace.mkdir(parents=True, exist_ok=True)
        (self.workspace / "alpha.txt").write_text("hello-from-alpha\n", encoding="utf-8")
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

    def test_extract_mentions_ignores_emails(self) -> None:
        mentions = extract_mentions("Email a@b.com then ping @Scout, @worker-2, @all, and @scout")
        self.assertEqual(mentions, ["scout", "worker-2", "all"])

    async def test_first_class_child_thread_streaming_and_rehydration(self) -> None:
        fake_transport = _FakeStreamingTransport()
        fake_cfg = ProviderConfig(
            protocol="openai_chat",
            model="gpt-4o-mini",
            api_key="sk-test",
            api_base="https://example.invalid/v1",
        )

        thr = await self.kernel.handle_rpc(
            "thread.create",
            {
                "workspace_root": str(self.workspace),
                "sandbox_policy": "workspace-write",
                "approval_policy": "never",
            },
        )
        parent_tid = thr["thread_id"]
        parent_st = self.kernel.threads[parent_tid]
        parent_digest = parent_st.frozen_toolset_digest
        parent_prefix = parent_st.static_prefix

        parent_events: list[dict[str, Any]] = []
        self.kernel.subscribe(parent_tid, lambda ev: parent_events.append(ev))

        with (
            patch(
                "tobi_harness.providers.resolve_provider_config",
                return_value=fake_cfg,
            ),
            patch(
                "tobi_harness.providers.make_transport",
                return_value=fake_transport,
            ),
        ):
            spawn_res = await parent_st.registry.dispatch(
                "subagent",
                {
                    "action": "spawn",
                    "goal": "Read alpha.txt and report",
                    "profile": "explore",
                    "role": "Repo Scout",
                    "name": "scout",
                    "background": False,
                },
                thread=parent_st,
            )
            self.assertTrue(spawn_res.ok, spawn_res.error)
            payload = json.loads(spawn_res.output)
            run = payload["run"]
            child_tid = run["child_thread_id"]

            self.assertEqual(run["name"], "scout")
            self.assertEqual(run["status"], "completed")
            self.assertGreaterEqual(run["tool_calls_count"], 2)
            self.assertIn(child_tid, self.kernel.threads)

            # Parent frozen toolset and static prefix never mutate.
            self.assertEqual(parent_st.frozen_toolset_digest, parent_digest)
            self.assertEqual(parent_st.static_prefix, parent_prefix)

            # thread.list excludes child threads by default.
            listed_threads = await self.kernel.handle_rpc("thread.list", {})
            listed_ids = {t["thread_id"] for t in listed_threads["threads"]}
            self.assertIn(parent_tid, listed_ids)
            self.assertNotIn(child_tid, listed_ids)

            # Attaching to child_tid replays full turn + streaming deltas + tool calls + telemetry.
            attached = await self.kernel.handle_rpc(
                "thread.attach", {"thread_id": child_tid, "since_seq": 0}
            )
            self.assertEqual(attached["parent_thread_id"], parent_tid)
            self.assertEqual(attached["subagent_meta"]["name"], "scout")
            replay_evs = attached["replay_events"]
            ev_names = [e["event"] for e in replay_evs]
            self.assertIn("turn.started", ev_names)
            self.assertIn("item.delta", ev_names)
            self.assertIn("turn.completed", ev_names)
            self.assertTrue(
                any(
                    e["event"] == "item.delta"
                    and ((e["payload"].get("delta") or {}).get("reasoning"))
                    for e in replay_evs
                )
            )
            self.assertTrue(
                any(
                    e["event"] == "item.completed"
                    and e["payload"].get("kind") == "tool_call"
                    and e["payload"].get("tool_name") == "read_file"
                    for e in replay_evs
                )
            )
            self.assertTrue(
                any(
                    e["event"] == "item.completed" and e["payload"].get("kind") == "telemetry"
                    for e in replay_evs
                )
            )

            # Parent received subagent.updated and swarm.message events.
            p_ev_names = {e["event"] for e in parent_events}
            self.assertIn("subagent.updated", p_ev_names)
            self.assertIn("swarm.message", p_ev_names)

            # Multi-turn follow-up via subagent.send continues the same child thread.
            send_res = await self.kernel.handle_rpc(
                "subagent.send",
                {
                    "run_id": run["run_id"],
                    "message": "Now summarize your findings",
                    "background": False,
                },
            )
            self.assertTrue(send_res["ok"])
            self.assertEqual(send_res["run"]["turns_count"], 2)
            self.assertIn("Follow-up turn #4", send_res["run"]["result_text"])

            # Direct turn.start on child_tid also works & keeps run turns_count in sync.
            direct = await self.kernel.handle_rpc(
                "turn.start",
                {"thread_id": child_tid, "prompt": "One more check"},
            )
            self.assertEqual(direct["status"], "running")
            for _ in range(40):
                cur_run = self.kernel.subagent_manager.get_run(run["run_id"])
                if cur_run and cur_run.status != "running":
                    break
                await asyncio.sleep(0.02)
            cur_run = self.kernel.subagent_manager.get_run(run["run_id"])
            self.assertIsNotNone(cur_run)
            assert cur_run is not None
            self.assertEqual(cur_run.status, "completed")
            self.assertEqual(cur_run.turns_count, 3)

        # Simulate server restart: clear in-memory threads & runs, then rehydrate from SQLite.
        self.kernel.threads.clear()
        self.kernel.subagent_manager._runs.clear()

        runs_after_reload = await self.kernel.handle_rpc("subagent.list", {"thread_id": parent_tid})
        self.assertEqual(len(runs_after_reload["runs"]), 1)
        self.assertEqual(runs_after_reload["runs"][0]["child_thread_id"], child_tid)

        reattached = await self.kernel.handle_rpc(
            "thread.attach", {"thread_id": child_tid, "since_seq": 0}
        )
        self.assertEqual(reattached["parent_thread_id"], parent_tid)
        self.assertEqual(reattached["subagent_meta"]["run_id"], run["run_id"])
        rehydrated_child = self.kernel.threads[child_tid]
        self.assertNotIn("subagent", rehydrated_child.registry.names())
        self.assertIn("board_post", rehydrated_child.registry.names())

    async def test_swarm_board_mentions_wakeup_and_no_self_wake(self) -> None:
        prompts_seen: list[tuple[str, str]] = []

        async def _fake_runner(**kwargs: object) -> dict[str, object]:
            st = kwargs["thread"]
            prompt = str(kwargs["prompt"])
            prompts_seen.append((st.thread_id, prompt))  # type: ignore[attr-defined]
            return {"assistant_text": f"Handled: {prompt}", "tool_calls": [], "usage": {}}

        self.kernel.agent_runner = _fake_runner

        thr = await self.kernel.handle_rpc(
            "thread.create",
            {
                "workspace_root": str(self.workspace),
                "sandbox_policy": "workspace-write",
                "approval_policy": "never",
            },
        )
        parent_tid = thr["thread_id"]
        parent_st = self.kernel.threads[parent_tid]

        res_a = json.loads(
            (
                await parent_st.registry.dispatch(
                    "subagent",
                    {
                        "action": "spawn",
                        "goal": "Initial task A",
                        "name": "worker-a",
                        "background": False,
                    },
                    thread=parent_st,
                )
            ).output
        )
        res_b = json.loads(
            (
                await parent_st.registry.dispatch(
                    "subagent",
                    {
                        "action": "spawn",
                        "goal": "Initial task B",
                        "name": "worker-b",
                        "background": False,
                    },
                    thread=parent_st,
                )
            ).output
        )
        run_a = res_a["run"]
        run_b = res_b["run"]

        # worker-a posts @worker-b and @worker-a: only worker-b should wake (never self-wake!).
        self.kernel.swarm_board.post(
            parent_tid,
            sender="worker-a",
            text="Please check @worker-b (and ignore @worker-a self mention)",
            sender_thread_id=run_a["child_thread_id"],
        )
        for _ in range(40):
            rb = self.kernel.subagent_manager.get_run(run_b["run_id"])
            if rb and rb.turns_count >= 2 and rb.status == "completed":
                break
            await asyncio.sleep(0.02)

        rb = self.kernel.subagent_manager.get_run(run_b["run_id"])
        ra = self.kernel.subagent_manager.get_run(run_a["run_id"])
        assert rb is not None and ra is not None
        self.assertEqual(rb.turns_count, 2)
        self.assertEqual(ra.turns_count, 1)

        # User posts @all via swarm.post RPC -> wakes both worker-a and worker-b.
        posted = await self.kernel.handle_rpc(
            "swarm.post",
            {"thread_id": parent_tid, "text": "@all final sync check"},
        )
        self.assertEqual(posted["message"]["mentions"], ["all"])
        for _ in range(40):
            ra = self.kernel.subagent_manager.get_run(run_a["run_id"])
            rb = self.kernel.subagent_manager.get_run(run_b["run_id"])
            if (
                ra
                and rb
                and ra.turns_count >= 2
                and rb.turns_count >= 3
                and ra.status == "completed"
                and rb.status == "completed"
            ):
                break
            await asyncio.sleep(0.02)

        assert ra is not None and rb is not None
        self.assertEqual(ra.turns_count, 2)
        self.assertEqual(rb.turns_count, 3)

        status = await self.kernel.handle_rpc("swarm.status", {"thread_id": parent_tid})
        self.assertEqual(len(status["members"]), 2)
        self.assertGreaterEqual(len(status["messages"]), 4)

    async def test_child_approval_bubbling_count_sync(self) -> None:
        async def _approval_runner(**kwargs: object) -> dict[str, object]:
            st = kwargs["thread"]
            turn_id = str(kwargs["turn_id"])
            res = await self.kernel._execute_tool(
                st,  # type: ignore[arg-type]
                turn_id,
                "shell",
                {"command": "curl https://example.com"},
            )
            return {"assistant_text": f"after approval: ok={res.ok}", "tool_calls": []}

        self.kernel.agent_runner = _approval_runner
        thr = await self.kernel.handle_rpc(
            "thread.create",
            {
                "workspace_root": str(self.workspace),
                "sandbox_policy": "workspace-write",
                "approval_policy": "on-request",
            },
        )
        parent_tid = thr["thread_id"]
        parent_st = self.kernel.threads[parent_tid]

        spawn_out = await parent_st.registry.dispatch(
            "subagent",
            {
                "action": "spawn",
                "goal": "Run gated network command",
                "profile": "default",
                "name": "net-worker",
                "background": True,
            },
            thread=parent_st,
        )
        run = json.loads(spawn_out.output)["run"]
        child_tid = run["child_thread_id"]

        approvals: list[dict[str, Any]] = []
        for _ in range(50):
            approvals = self.store.list_pending_approvals(child_tid)
            if approvals:
                break
            await asyncio.sleep(0.02)
        self.assertEqual(len(approvals), 1)
        cur_run = self.kernel.subagent_manager.get_run(run["run_id"])
        assert cur_run is not None
        self.assertEqual(cur_run.pending_approvals_count, 1)

        await self.kernel.handle_rpc(
            "approval.resolve",
            {
                "thread_id": child_tid,
                "approval_id": approvals[0]["approval_id"],
                "decision": "deny",
            },
        )
        waited = await self.kernel.subagent_manager.wait_run(run["run_id"], timeout_s=5.0)
        self.assertEqual(waited["run"]["status"], "completed")
        self.assertEqual(waited["run"]["pending_approvals_count"], 0)
        self.assertIn("ok=False", waited["run"]["result_text"])

    async def test_mention_code_span_and_roster_filtering(self) -> None:
        self.assertEqual(
            extract_mentions("Ignore `@alpha` and ```\n@all\n``` but ping @beta"),
            ["beta"],
        )
        thr = await self.kernel.handle_rpc(
            "thread.create",
            {"workspace_root": str(self.workspace), "sandbox_policy": "workspace-write"},
        )
        parent_tid = thr["thread_id"]
        parent_st = self.kernel.threads[parent_tid]
        spawned = await parent_st.registry.dispatch(
            "subagent",
            {
                "action": "spawn",
                "goal": "Quick explore",
                "profile": "explore",
                "name": "worker-a",
                "background": False,
            },
            thread=parent_st,
        )
        run_id = json.loads(spawned.output)["run"]["run_id"]
        msg = self.kernel.swarm_board.post(
            parent_tid,
            sender="worker-a",
            text="Ignoring `@worker-a`, talking to @ghost and @all and @coordinator",
            auto_wake=False,
        )
        self.assertEqual(msg["mentions"], ["all", "coordinator"])
        # Worker send clears stale result_text immediately while running.
        st_run = self.kernel.subagent_manager.get_run(run_id)
        assert st_run is not None
        self.assertTrue(bool(st_run.result_text))

    def test_approval_rules_managed_worktree_and_clean_reason(self) -> None:
        from tobi_harness.kernel.approval_rules import classify_command_risk
        from tobi_harness.paths import tobi_home

        wt_dir = tobi_home() / "worktrees" / "subagent_test123"
        cmd = f'git worktree remove "{wt_dir}"'
        assessment = classify_command_risk(
            cmd,
            policy="workspace-write",
            workspace_root=str(self.workspace),
        )
        self.assertNotEqual(assessment.category, "outside_workspace")

        outside_cfg = tobi_home() / "config.toml"
        escaped_assessment = classify_command_risk(
            f'cat "{outside_cfg}"',
            policy="workspace-write",
            workspace_root=str(self.workspace),
        )
        self.assertEqual(escaped_assessment.category, "outside_workspace")
        self.assertNotIn("\\\\", escaped_assessment.reason)

    async def test_background_subagent_reactively_wakes_idle_parent(self) -> None:
        thr = await self.kernel.handle_rpc(
            "thread.create",
            {"workspace_root": str(self.workspace), "sandbox_policy": "workspace-write"},
        )
        parent_tid = thr["thread_id"]
        wakeup_done = asyncio.Event()
        wakeup_prompts: list[str] = []
        spawn_payloads: list[dict[str, Any]] = []

        async def runner(
            *, thread: Any, turn_id: str, prompt: str, **kwargs: Any
        ) -> dict[str, Any]:
            if thread.subagent_run_id:
                await asyncio.sleep(0.15)
                return {"assistant_text": "CHILD_DONE_MARKER", "tool_calls": [], "usage": {}}
            if "<subagent_notifications>" in prompt:
                wakeup_prompts.append(prompt)
                wakeup_done.set()
                return {"assistant_text": "Synthesized result.", "tool_calls": [], "usage": {}}
            res = await thread.registry.dispatch(
                "subagent",
                {
                    "action": "spawn",
                    "goal": "Write a 3-line joke",
                    "name": "Flash",
                    "background": True,
                },
                thread=thread,
                turn=turn_id,
            )
            spawn_payloads.append(json.loads(res.output))
            return {"assistant_text": "Delegated to @Flash.", "tool_calls": [], "usage": {}}

        self.kernel.agent_runner = runner
        await self.kernel.handle_rpc(
            "turn.start", {"thread_id": parent_tid, "prompt": "Test async subagent"}
        )
        await asyncio.wait_for(wakeup_done.wait(), timeout=3.0)

        self.assertEqual(len(spawn_payloads), 1)
        self.assertTrue(spawn_payloads[0]["backgrounded"])
        self.assertEqual(len(wakeup_prompts), 1)
        self.assertIn("@flash", wakeup_prompts[0].lower())
        self.assertIn("CHILD_DONE_MARKER", wakeup_prompts[0])
        self.assertIn("status: `completed`", wakeup_prompts[0])

    async def test_foreground_wait_timeout_keeps_subagent_running_and_wakes_parent(self) -> None:
        thr = await self.kernel.handle_rpc(
            "thread.create",
            {"workspace_root": str(self.workspace), "sandbox_policy": "workspace-write"},
        )
        parent_tid = thr["thread_id"]
        wakeup_done = asyncio.Event()
        wakeup_prompts: list[str] = []
        spawn_payloads: list[dict[str, Any]] = []

        async def runner(
            *, thread: Any, turn_id: str, prompt: str, **kwargs: Any
        ) -> dict[str, Any]:
            if thread.subagent_run_id:
                await asyncio.sleep(0.35)
                return {"assistant_text": "SLOW_CHILD_FINISHED", "tool_calls": [], "usage": {}}
            if "<subagent_notifications>" in prompt:
                wakeup_prompts.append(prompt)
                wakeup_done.set()
                return {"assistant_text": "Got slow result.", "tool_calls": [], "usage": {}}
            res = await thread.registry.dispatch(
                "subagent",
                {
                    "action": "spawn",
                    "goal": "Slow task",
                    "name": "SlowWorker",
                    "background": False,
                    "timeout_s": 0.12,
                },
                thread=thread,
                turn=turn_id,
            )
            spawn_payloads.append(json.loads(res.output))
            return {"assistant_text": "Continuing without blocking.", "tool_calls": [], "usage": {}}

        self.kernel.agent_runner = runner
        await self.kernel.handle_rpc(
            "turn.start", {"thread_id": parent_tid, "prompt": "Test non-destructive wait"}
        )
        await asyncio.wait_for(wakeup_done.wait(), timeout=3.0)

        self.assertEqual(len(spawn_payloads), 1)
        self.assertTrue(spawn_payloads[0]["ok"])
        self.assertTrue(spawn_payloads[0]["timed_out"])
        self.assertTrue(spawn_payloads[0]["backgrounded"])
        run_id = spawn_payloads[0]["run"]["run_id"]
        final_run = self.kernel.subagent_manager.get_run(run_id)
        assert final_run is not None
        self.assertEqual(final_run.status, "completed")
        self.assertIn("SLOW_CHILD_FINISHED", wakeup_prompts[0])
        # Reactive subagent wakeup turns must tag turn.started with source="subagent_wakeup"
        # so the UI renders a system event banner instead of a user chat bubble.
        turn_started_events = [
            e for e in self.store.events_since(parent_tid, 0) if e.get("event") == "turn.started"
        ]
        self.assertGreaterEqual(len(turn_started_events), 2)
        self.assertIsNone(turn_started_events[0]["payload"].get("source"))
        self.assertEqual(turn_started_events[1]["payload"].get("source"), "subagent_wakeup")

    async def test_shell_schema_accepts_description(self) -> None:
        thr = await self.kernel.handle_rpc(
            "thread.create",
            {"workspace_root": str(self.workspace), "sandbox_policy": "workspace-write"},
        )
        st = self.kernel.threads[thr["thread_id"]]
        shell_spec = st.registry._tools.get("shell")
        self.assertIsNotNone(shell_spec)
        assert shell_spec is not None
        props = shell_spec.input_schema.get("properties", {})
        self.assertIn("description", props)
        res = await st.registry.dispatch(
            "shell",
            {"command": "echo ok", "description": "print ok marker"},
            thread=st,
        )
        self.assertTrue(res.ok, res.error)
        self.assertIn("ok", res.output)

    async def test_execution_timeout_reports_consistent_timed_out_true(self) -> None:
        tobi_dir = self.workspace / ".tobi"
        tobi_dir.mkdir(exist_ok=True)
        (tobi_dir / "config.toml").write_text(
            "[agent.subagents]\ntimeout_s = 1.0\n", encoding="utf-8"
        )
        thr = await self.kernel.handle_rpc(
            "thread.create",
            {"workspace_root": str(self.workspace), "sandbox_policy": "workspace-write"},
        )
        parent_st = self.kernel.threads[thr["thread_id"]]

        async def slow_runner(*, thread: Any, **kwargs: Any) -> dict[str, Any]:
            if thread.subagent_run_id:
                await asyncio.sleep(1.5)
            return {"assistant_text": "late", "tool_calls": [], "usage": {}}

        self.kernel.agent_runner = slow_runner
        spawned = await self.kernel.subagent_manager.spawn(
            parent_st,
            goal="Too slow",
            name="TimeoutWorker",
            background=True,
        )
        run_id = spawned["run"]["run_id"]
        waited = await self.kernel.subagent_manager.wait_run(run_id, timeout_s=5.0)
        self.assertFalse(waited["ok"])
        self.assertFalse(waited["backgrounded"])
        self.assertTrue(waited["timed_out"])
        self.assertFalse(waited["wait_timed_out"])
        self.assertTrue(waited["execution_timed_out"])
        self.assertTrue(waited["run"]["timed_out"])
        self.assertEqual(waited["run"]["status"], "failed")
        self.assertIn("timed out", waited["run"]["error"])


if __name__ == "__main__":
    unittest.main()
