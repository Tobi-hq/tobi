"""Tests for background shell tasks (`shell(background=...)`, `task`, `task.*`)
and in-thread async background subagents (`subagent`, `subagent.*`).
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

from tobi_harness.kernel import ServerKernel
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


class BackgroundTasksAndSubagentsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.workspace = root / "ws"
        self.workspace.mkdir(parents=True, exist_ok=True)
        (self.workspace / "notes.txt").write_text("hello background tasks\n", encoding="utf-8")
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

    async def test_shell_background_logs_stdin_kill_and_wait_ms(self) -> None:
        thr = await self.kernel.handle_rpc(
            "thread.create",
            {
                "workspace_root": str(self.workspace),
                "sandbox_policy": "workspace-write",
                "approval_policy": "never",
            },
        )
        tid = thr["thread_id"]
        st = self.kernel.threads[tid]

        # Toolset freezes with `task` and `subagent` built-in core tools.
        self.assertIn("task", st.registry.names())
        self.assertIn("subagent", st.registry.names())
        digest_before = st.frozen_toolset_digest

        # 1. wait_ms finishes fast command synchronously (no background detach).
        shell_kind = getattr(getattr(st.sandbox, "shell", None), "kind", "posix")
        py_exe = Path(sys.executable).as_posix()
        py_cmd = f"& '{py_exe}'" if shell_kind == "pwsh" else f'"{py_exe}"'
        (self.workspace / "_fast.py").write_text("print('fast_ok')\n", encoding="utf-8")
        (self.workspace / "_echo.py").write_text(
            "import sys\nprint('READY', flush=True)\n"
            "line = sys.stdin.readline().strip()\nprint('ECHO:' + line, flush=True)\n",
            encoding="utf-8",
        )
        (self.workspace / "_sleep.py").write_text(
            "import time\ntime.sleep(60)\n",
            encoding="utf-8",
        )

        fast_res = await st.registry.dispatch(
            "shell",
            {"command": f"{py_cmd} _fast.py", "wait_ms": 8000},
            thread=st,
            turn="turn_1",
        )
        self.assertTrue(fast_res.ok, f"{fast_res.error} | {fast_res.output}")
        self.assertIn("fast_ok", fast_res.output)
        self.assertEqual(self.kernel.task_manager.list_tasks(tid, include_finished=False), [])

        # 2. Interactive background shell: reads line from stdin, prints ack, exits cleanly.
        interactive_cmd = f"{py_cmd} -u _echo.py"
        bg_res = await st.registry.dispatch(
            "shell",
            {"command": interactive_cmd, "background": True, "label": "echo-worker"},
            thread=st,
            turn="turn_1",
        )
        self.assertTrue(bg_res.ok, f"{bg_res.error} | {bg_res.output}")
        self.assertIn("Started background task tsk_", bg_res.output)

        listed = await self.kernel.handle_rpc(
            "task.list", {"thread_id": tid, "include_finished": False}
        )
        self.assertEqual(len(listed["tasks"]), 1)
        task_id = listed["tasks"][0]["task_id"]

        # Wait briefly until READY line is buffered.
        for _ in range(40):
            logs = await self.kernel.handle_rpc("task.logs", {"task_id": task_id, "tail_lines": 50})
            if "READY" in logs["output"]:
                break
            await asyncio.sleep(0.05)

        send_res = await self.kernel.handle_rpc(
            "task.send_input", {"task_id": task_id, "input": "ping123"}
        )
        self.assertTrue(send_res["ok"])

        wait_tool = await st.registry.dispatch(
            "task", {"action": "wait", "task_id": task_id, "timeout_s": 5.0}, thread=st
        )
        self.assertTrue(wait_tool.ok)
        wait_payload = json.loads(wait_tool.output)
        self.assertEqual(wait_payload["task"]["status"], "completed")
        self.assertIn("ECHO:ping123", wait_payload["logs"]["output"])

        # 3. Daemon persists across turn.cancel; non-daemon is cleaned up on turn.cancel.
        d_cmd = f"{py_cmd} _sleep.py daemon"
        n_cmd = f"{py_cmd} _sleep.py normal"
        d_res = await st.registry.dispatch(
            "shell", {"command": d_cmd, "background": True, "is_daemon": True}, thread=st
        )
        self.assertTrue(d_res.ok)
        n_res = await st.registry.dispatch(
            "shell", {"command": n_cmd, "background": True, "is_daemon": False}, thread=st
        )
        self.assertTrue(n_res.ok)

        await self.kernel.handle_rpc("turn.cancel", {"thread_id": tid})
        after_cancel = (await self.kernel.handle_rpc("task.list", {"thread_id": tid}))["tasks"]
        by_cmd = {t["command"]: t for t in after_cancel}
        self.assertEqual(by_cmd[n_cmd]["status"], "killed")
        self.assertEqual(by_cmd[d_cmd]["status"], "running")

        # Manual kill via task.kill stops the daemon cleanly.
        killed = await self.kernel.handle_rpc("task.kill", {"task_id": by_cmd[d_cmd]["task_id"]})
        self.assertTrue(killed["killed"])
        self.assertEqual(killed["task"]["status"], "killed")

        # 4. /tasks command returns structured tasks list without placeholder.
        cmd_res = await self.kernel.handle_rpc(
            "command.execute", {"thread_id": tid, "command": "tasks"}
        )
        self.assertNotIn("acknowledged", cmd_res["output"].lower())
        self.assertGreaterEqual(len(cmd_res["tasks"]), 3)
        self.assertEqual(cmd_res["ui_action"], {"type": "open_inspector", "tab": "tasks"})
        self.assertEqual(st.frozen_toolset_digest, digest_before)

    async def test_readonly_sandbox_blocks_mutating_background_shell(self) -> None:
        thr = await self.kernel.handle_rpc(
            "thread.create",
            {
                "workspace_root": str(self.workspace),
                "sandbox_policy": "read-only",
                "approval_policy": "never",
            },
        )
        tid = thr["thread_id"]
        st = self.kernel.threads[tid]
        res = await st.registry.dispatch(
            "shell", {"command": "rm -rf temp_file", "background": True}, thread=st
        )
        self.assertFalse(res.ok)
        self.assertIn("read-only sandbox blocks", res.error or "")

    async def test_async_subagent_spawn_wait_cancel_and_security_invariants(self) -> None:
        observed_child_tools: list[list[str]] = []

        async def _fake_runner(**kwargs: object) -> dict[str, object]:
            reg = kwargs["registry"]
            prompt = str(kwargs["prompt"])
            names = list(reg.names())  # type: ignore[attr-defined]
            observed_child_tools.append(names)
            if "SLOW" in prompt:
                await asyncio.sleep(30)
            return {
                "assistant_text": f"Subagent analyzed: {prompt}",
                "tool_calls": [
                    {"name": "read_file", "args": {"path": "notes.txt"}},
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }

        self.kernel.agent_runner = _fake_runner

        # 1. Parent with read-only sandbox restricts child subagent even if profile="edit".
        ro_thr = await self.kernel.handle_rpc(
            "thread.create",
            {
                "workspace_root": str(self.workspace),
                "sandbox_policy": "read-only",
                "approval_policy": "never",
            },
        )
        ro_tid = ro_thr["thread_id"]
        ro_st = self.kernel.threads[ro_tid]
        parent_digest = ro_st.frozen_toolset_digest
        parent_prefix = ro_st.static_prefix

        spawn_out = await ro_st.registry.dispatch(
            "subagent",
            {
                "action": "spawn",
                "goal": "Read notes.txt safely",
                "profile": "edit",
                "role": "Auditing Subagent",
                "background": True,
            },
            thread=ro_st,
        )
        self.assertTrue(spawn_out.ok)
        spawn_json = json.loads(spawn_out.output)
        run_id = spawn_json["run"]["run_id"]
        self.assertNotIn("apply_patch", spawn_json["run"]["allowed_tools"])
        self.assertNotIn("subagent", spawn_json["run"]["allowed_tools"])

        waited = await ro_st.registry.dispatch(
            "subagent", {"action": "wait", "run_id": run_id, "timeout_s": 5.0}, thread=ro_st
        )
        self.assertTrue(waited.ok)
        waited_json = json.loads(waited.output)
        self.assertEqual(waited_json["run"]["status"], "completed")
        self.assertIn("hello background tasks", waited_json["run"]["result_text"])

        # Child never received subagent or mutating tools.
        self.assertTrue(observed_child_tools)
        self.assertNotIn("subagent", observed_child_tools[0])
        self.assertNotIn("apply_patch", observed_child_tools[0])

        # Parent frozen toolset and static_prefix stayed untouched.
        self.assertEqual(ro_st.frozen_toolset_digest, parent_digest)
        self.assertEqual(ro_st.static_prefix, parent_prefix)

        # 2. Spawn slow subagent and cancel it via subagent.cancel RPC.
        slow_out = await ro_st.registry.dispatch(
            "subagent",
            {"action": "spawn", "goal": "SLOW task", "profile": "explore", "background": True},
            thread=ro_st,
        )
        slow_id = json.loads(slow_out.output)["run"]["run_id"]
        listed = await self.kernel.handle_rpc("subagent.list", {"thread_id": ro_tid})
        self.assertEqual(len(listed["runs"]), 2)

        cancelled = await self.kernel.handle_rpc("subagent.cancel", {"run_id": slow_id})
        self.assertTrue(cancelled["cancelled"])
        self.assertEqual(cancelled["run"]["status"], "cancelled")

        # 3. /agents includes live runs + ui_action for Inspector tasks tab.
        agents_cmd = await self.kernel.handle_rpc(
            "command.execute", {"thread_id": ro_tid, "command": "agents"}
        )
        self.assertGreaterEqual(len(agents_cmd["runs"]), 2)
        self.assertEqual(agents_cmd["ui_action"], {"type": "open_inspector", "tab": "tasks"})


if __name__ == "__main__":
    unittest.main()
