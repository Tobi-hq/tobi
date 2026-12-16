"""End-to-end tests for ALL server-side slash commands and MCP CRUD RPCs.

Verifies zero placeholder ``acknowledged`` responses across every command in
``core_commands()``, real MCP config persistence with secret redaction, UI
navigation hints (``ui_action``), and KV-prefix / Frozen Toolset invariants.

Compatible with both ``pytest`` and ``python -m unittest``.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import unittest
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
for _rel in (
    "packages/tobi-core/src",
    "packages/tobi-harness/src",
    "packages/tobi-cli/src",
    "packages/tobi-plugin-sdk/src",
):
    _p = str((_REPO_ROOT / _rel).resolve())
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tobi_core.types import ContextSegment, TurnMeta  # noqa: E402

from tobi_harness import errors  # noqa: E402
from tobi_harness.app_server.commands import core_commands  # noqa: E402
from tobi_harness.kernel import ServerKernel  # noqa: E402
from tobi_harness.sandbox.subproc import run_sync  # noqa: E402
from tobi_harness.stores.archive_store import ArchiveStore  # noqa: E402
from tobi_harness.stores.session_store import SessionStore  # noqa: E402

_CASE_COUNTER = 0


def _new_temp_dir(label: str) -> Path:
    global _CASE_COUNTER
    _CASE_COUNTER += 1
    root = _REPO_ROOT / ".pytest_work" / f"cmd_e2e_{os.getpid()}_{_CASE_COUNTER}_{label}"
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _git(cwd: Path, *args: str) -> str:
    res = run_sync(["git", "-C", str(cwd), *args], cwd=str(cwd), timeout=30)
    if res.returncode != 0:
        raise RuntimeError(f"git {args} failed: {res.stderr}")
    return res.stdout.strip()


def _init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo_dir, "init", "-b", "main")
    _git(repo_dir, "config", "user.email", "test@tobi.example")
    _git(repo_dir, "config", "user.name", "Tobi Test")
    _git(repo_dir, "add", "-A")
    _git(repo_dir, "commit", "-m", "initial")


class TestCommandsAndMcpE2E(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = _new_temp_dir(self._testMethodName)
        self._old_home = os.environ.get("TOBI_HOME")
        self._home = self._tmp / "tobi_home"
        self._home.mkdir(parents=True, exist_ok=True)
        os.environ["TOBI_HOME"] = str(self._home)

        self._ws = self._tmp / "ws"
        _init_git_repo(self._ws)
        self._store = SessionStore(self._tmp / "sessions.db")
        self._archive = ArchiveStore(self._home / "sessions")
        self._kernel = ServerKernel(
            store=self._store,
            archive=self._archive,
            workspace_root=str(self._ws),
        )

    async def asyncTearDown(self) -> None:
        await self._kernel.aclose()
        self._store.close()
        if self._old_home is None:
            os.environ.pop("TOBI_HOME", None)
        else:
            os.environ["TOBI_HOME"] = self._old_home
        shutil.rmtree(self._tmp, ignore_errors=True)

    async def test_every_core_command_has_real_handler_and_never_acknowledged(self) -> None:
        listed = await self._kernel.handle_rpc("command.list", {})
        core_names = [c["name"] for c in core_commands()]
        listed_names = {c["name"] for c in listed["commands"]}
        for cname in core_names:
            self.assertIn(cname, listed_names)
            attr = f"_cmd_{cname.replace('-', '_')}"
            self.assertTrue(
                hasattr(self._kernel, attr),
                f"Missing real handler {attr} for core command /{cname}",
            )

        thr = await self._kernel.handle_rpc(
            "thread.create", {"workspace_root": str(self._ws), "title": "Core Cmds"}
        )
        tid = thr["thread_id"]
        st = self._kernel.threads[tid]
        st.engine._segments.append(
            ContextSegment(
                id="seg_1",
                start_step=1,
                end_step=1,
                summary="Initial context summary",
                status="active",
                folded=False,
            )
        )
        self._archive.archive_step(
            tid, TurnMeta(step=1, commands=["echo hi"], returncodes=[0], tool_name="shell"), "hi\n"
        )

        # Invoke every core command with no args and ensure none return placeholder "acknowledged"
        for cname in core_names:
            res = await self._kernel.handle_rpc(
                "command.execute",
                {"command": cname, "args": "", "thread_id": tid, "workspace_root": str(self._ws)},
            )
            out = str(res.get("output") or "")
            self.assertNotEqual(
                out.strip().lower(),
                f"/{cname}: acknowledged",
                f"/{cname} returned placeholder acknowledged: {res}",
            )
            # /clear switches thread, keep tid synced if needed
            if res.get("action") == "switch_thread" and res.get("thread_id"):
                tid = str(res["thread_id"])
                st = self._kernel.threads[tid]
                st.engine._segments.append(
                    ContextSegment(
                        id="seg_1",
                        start_step=1,
                        end_step=1,
                        summary="Initial context summary",
                        status="active",
                        folded=False,
                    )
                )
                self._archive.archive_step(
                    tid,
                    TurnMeta(step=1, commands=["echo hi"], returncodes=[0], tool_name="shell"),
                    "hi\n",
                )

    async def test_mcp_crud_redaction_and_frozen_toolset_invariant(self) -> None:
        thr = await self._kernel.handle_rpc("thread.create", {"workspace_root": str(self._ws)})
        tid = thr["thread_id"]
        st = self._kernel.threads[tid]
        digest_before = st.frozen_toolset_digest

        # Invalid name rejected
        with self.assertRaises(errors.RpcError) as bad_name:
            await self._kernel.handle_rpc(
                "mcp.add",
                {"name": "bad name!", "transport": "stdio", "command": "npx"},
            )
        self.assertEqual(bad_name.exception.code, errors.INVALID_PARAMS)

        # Add stdio MCP server with secret env -> env_keys exposed, raw secret NEVER exposed
        added = await self._kernel.handle_rpc(
            "mcp.add",
            {
                "name": "github",
                "transport": "stdio",
                "command": "npx",
                "args": ["-y", "@modelcontextprotocol/server-github"],
                "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_super_secret_123"},
                "scope": "user",
                "workspace_root": str(self._ws),
            },
        )
        self.assertTrue(added["requires_new_thread"])
        self.assertEqual(added["apply_hint"], "/reload --apply")
        gh = next(s for s in added["servers"] if s["name"] == "github")
        self.assertEqual(gh["transport"], "stdio")
        self.assertEqual(gh["env_keys"], ["GITHUB_PERSONAL_ACCESS_TOKEN"])
        self.assertEqual(gh["status"], "configured")
        self.assertNotIn("ghp_super_secret_123", json.dumps(added))

        # Active thread toolset remains strictly frozen!
        self.assertEqual(st.frozen_toolset_digest, digest_before)

        # Toggle disable -> enable
        toggled_off = await self._kernel.handle_rpc(
            "mcp.toggle", {"name": "github", "enabled": False, "workspace_root": str(self._ws)}
        )
        self.assertFalse(toggled_off["enabled"])
        self.assertTrue(toggled_off["requires_new_thread"])
        gh_off = next(s for s in toggled_off["servers"] if s["name"] == "github")
        self.assertEqual(gh_off["status"], "disabled")

        # Slash /mcp add/list/remove
        await self._kernel.handle_rpc(
            "command.execute",
            {
                "command": "mcp",
                "args": "add remote-api https://mcp.example.com/sse",
                "thread_id": tid,
            },
        )
        listed = await self._kernel.handle_rpc("mcp.list", {"thread_id": tid})
        names = {s["name"] for s in listed["servers"]}
        self.assertEqual(names, {"github", "remote-api"})
        self.assertEqual(st.frozen_toolset_digest, digest_before)

        removed = await self._kernel.handle_rpc(
            "mcp.remove", {"name": "remote-api", "workspace_root": str(self._ws)}
        )
        self.assertTrue(removed["removed"])
        self.assertEqual({s["name"] for s in removed["servers"]}, {"github"})

    async def test_session_model_memory_worktree_and_inspection_commands(self) -> None:
        (self._ws / "AGENTS.md").write_text("# Root Rule\n", encoding="utf-8")
        (self._ws / ".tobi" / "skills" / "audit").mkdir(parents=True, exist_ok=True)
        (self._ws / ".tobi" / "skills" / "audit" / "SKILL.md").write_text(
            "---\nname: audit\ndescription: Audit repo safely.\n---\nCheck things.\n",
            encoding="utf-8",
        )

        thr = await self._kernel.handle_rpc(
            "thread.create",
            {
                "workspace_root": str(self._ws),
                "title": "Alpha Session",
                "model": "unknown-local-model",
            },
        )
        tid = thr["thread_id"]
        st = self._kernel.threads[tid]
        prefix_before = st.static_prefix
        digest_before = st.frozen_toolset_digest

        # Run a turn so checkpoint exists for /rewind
        await self._kernel.handle_rpc("turn.start", {"thread_id": tid, "prompt": "Check repo"})
        if st.active_task is not None:
            await st.active_task
        (self._ws / "app.py").write_text("VALUE = 999\n", encoding="utf-8")

        # /diff -> open_inspector review
        diff_res = await self._kernel.handle_rpc(
            "command.execute", {"command": "diff", "args": "", "thread_id": tid}
        )
        self.assertEqual(diff_res["ui_action"], {"type": "open_inspector", "tab": "review"})
        self.assertIn("unstaged", diff_res["output"])

        # /rewind -> restores app.py from pre-turn checkpoint
        rew = await self._kernel.handle_rpc(
            "command.execute", {"command": "rewind", "args": "", "thread_id": tid}
        )
        self.assertTrue(rew["rolled_back"])
        self.assertEqual(rew["ui_action"], {"type": "refresh_workspace"})
        self.assertEqual((self._ws / "app.py").read_text(encoding="utf-8"), "VALUE = 1\n")

        # /rename & /resume
        ren = await self._kernel.handle_rpc(
            "command.execute", {"command": "rename", "args": "Renamed Alpha", "thread_id": tid}
        )
        self.assertEqual(ren["title"], "Renamed Alpha")
        self.assertEqual(ren["ui_action"], {"type": "refresh_threads"})

        res_match = await self._kernel.handle_rpc(
            "command.execute", {"command": "resume", "args": "Renamed Alpha"}
        )
        self.assertEqual(res_match["action"], "switch_thread")
        self.assertEqual(res_match["thread_id"], tid)

        res_list = await self._kernel.handle_rpc(
            "command.execute", {"command": "resume", "args": ""}
        )
        self.assertEqual(res_list["ui_action"], {"type": "open_palette", "scope": "threads"})

        # /plan, /fast, /effort, /permissions, /model, /sandbox
        p_on = await self._kernel.handle_rpc(
            "command.execute", {"command": "plan", "args": "on", "thread_id": tid}
        )
        self.assertTrue(p_on["plan_mode"])
        self.assertEqual(p_on["ui_action"], {"type": "refresh_thread"})

        p_task = await self._kernel.handle_rpc(
            "command.execute", {"command": "plan", "args": "Refactor parser", "thread_id": tid}
        )
        self.assertEqual(p_task["kind"], "prompt")
        self.assertIn("Refactor parser", p_task["prompt"])

        f_on = await self._kernel.handle_rpc(
            "command.execute", {"command": "fast", "args": "on", "thread_id": tid}
        )
        self.assertEqual(f_on["profile"], "midtier-fast")
        f_off = await self._kernel.handle_rpc(
            "command.execute", {"command": "fast", "args": "off", "thread_id": tid}
        )
        self.assertEqual(f_off["profile"], "frontier-cloud")

        eff = await self._kernel.handle_rpc(
            "command.execute", {"command": "effort", "args": "high", "thread_id": tid}
        )
        self.assertEqual(eff["reasoning_effort"], "high")

        perm = await self._kernel.handle_rpc(
            "command.execute", {"command": "permissions", "args": "ask", "thread_id": tid}
        )
        self.assertEqual(perm["approval_policy"], "always-ask")

        m_modal = await self._kernel.handle_rpc(
            "command.execute", {"command": "model", "args": "", "thread_id": tid}
        )
        self.assertEqual(m_modal["ui_action"], {"type": "open_settings", "category": "models"})

        sbx = await self._kernel.handle_rpc(
            "command.execute", {"command": "sandbox", "args": "", "thread_id": tid}
        )
        self.assertIn("local-os", sbx["output"])

        # /cost honest estimated_ratio + open_telemetry; /export concise output + export_json
        cost_res = await self._kernel.handle_rpc(
            "command.execute", {"command": "cost", "args": "", "thread_id": tid}
        )
        self.assertEqual(cost_res["ui_action"], {"type": "open_telemetry"})
        self.assertIn("estimated_ratio", cost_res["output"])
        self.assertNotIn("$", cost_res["output"])

        exp = await self._kernel.handle_rpc(
            "command.execute", {"command": "export", "args": "", "thread_id": tid}
        )
        self.assertIn("Exported thread", exp["output"])
        self.assertIn("events", json.loads(exp["export_json"]))

        # /memory add writes to disk ONLY -> static_prefix & frozen_toolset_digest untouched!
        mem_add = await self._kernel.handle_rpc(
            "command.execute",
            {"command": "memory", "args": "add Always use pytest.", "thread_id": tid},
        )
        self.assertTrue(mem_add["requires_new_thread"])
        self.assertEqual(mem_add["apply_hint"], "/reload --apply")
        self.assertEqual(st.static_prefix, prefix_before)
        self.assertEqual(st.frozen_toolset_digest, digest_before)
        self.assertIn(
            "Always use pytest.", (self._home / "memory" / "MEMORY.md").read_text("utf-8")
        )

        # /config set/get
        await self._kernel.handle_rpc(
            "command.execute", {"command": "config", "args": "fast_default true", "thread_id": tid}
        )
        got = await self._kernel.handle_rpc(
            "command.execute", {"command": "config", "args": "fast_default", "thread_id": tid}
        )
        self.assertIn("true", got["output"].lower())

        # /fork summary & clean, /clear
        fk_clean = await self._kernel.handle_rpc(
            "command.execute", {"command": "fork", "args": "clean Clean Branch", "thread_id": tid}
        )
        self.assertEqual(fk_clean["action"], "switch_thread")
        self.assertEqual(fk_clean["copied_turns"], 0)
        self.assertEqual(fk_clean["title"], "Clean Branch")

        fk_sum = await self._kernel.handle_rpc(
            "command.execute", {"command": "fork", "args": "summary", "thread_id": tid}
        )
        self.assertEqual(fk_sum["mode"], "summary")
        self.assertGreaterEqual(len(self._kernel.threads[fk_sum["thread_id"]].engine.segments()), 1)

        clr = await self._kernel.handle_rpc(
            "command.execute", {"command": "clear", "args": "", "thread_id": tid}
        )
        self.assertEqual(clr["action"], "switch_thread")
        self.assertNotEqual(clr["thread_id"], tid)

        # /skills, /agents, /doctor, /remote-control, /hooks, /pin, /unpin, /archive, /worktree
        sk = await self._kernel.handle_rpc(
            "command.execute", {"command": "skills", "args": "", "thread_id": tid}
        )
        self.assertIn("audit", sk["output"])

        ag = await self._kernel.handle_rpc(
            "command.execute", {"command": "agents", "args": "", "thread_id": tid}
        )
        self.assertIn("explore", ag["output"])

        doc = await self._kernel.handle_rpc(
            "command.execute", {"command": "doctor", "args": "", "thread_id": tid}
        )
        self.assertIn("Doctor check", doc["output"])

        rc = await self._kernel.handle_rpc(
            "command.execute", {"command": "rc", "args": "", "thread_id": tid}
        )
        self.assertEqual(rc["ui_action"], {"type": "open_remote_modal"})

        hk = await self._kernel.handle_rpc(
            "command.execute", {"command": "hooks", "args": "", "thread_id": tid}
        )
        self.assertIn("Registered middleware hooks", hk["output"])

        st.engine._segments.append(
            ContextSegment(
                id="seg_pin",
                start_step=1,
                end_step=1,
                summary="Pin me",
                status="active",
                folded=False,
            )
        )
        pinned = await self._kernel.handle_rpc(
            "command.execute", {"command": "pin", "args": "seg_pin", "thread_id": tid}
        )
        self.assertTrue(pinned["pinned"])
        unpinned = await self._kernel.handle_rpc(
            "command.execute", {"command": "unpin", "args": "seg_pin", "thread_id": tid}
        )
        self.assertFalse(unpinned["pinned"])

        self._archive.archive_step(
            tid,
            TurnMeta(step=2, commands=["pytest"], returncodes=[0], tool_name="shell"),
            "2 passed",
        )
        arch = await self._kernel.handle_rpc(
            "command.execute", {"command": "archive", "args": "step_2", "thread_id": tid}
        )
        self.assertIn("2 passed", arch["output"])

        wt_c = await self._kernel.handle_rpc(
            "command.execute", {"command": "worktree", "args": "create wt-cmd", "thread_id": tid}
        )
        self.assertEqual(wt_c["worktree_id"], "wt-cmd")
        wt_r = await self._kernel.handle_rpc(
            "command.execute",
            {"command": "worktree", "args": "remove wt-cmd --force", "thread_id": tid},
        )
        self.assertTrue(wt_r["removed"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
