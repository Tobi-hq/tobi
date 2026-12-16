"""Tests for Automations Engine, SQLite store, Triggers, Sinks, and OS Daemon."""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import hmac
import json
import plistlib
import tempfile
import unittest
from pathlib import Path
from typing import Any

from tobi_harness.automations import (
    AutomationEngine,
    DaemonManager,
    build_linux_systemd_unit,
    build_macos_launchd_plist,
    build_windows_task_xml,
    evaluate_wake_catchup,
    next_cron_tick,
    parse_cron,
    resolve_daemon_command,
    resolve_timezone,
    verify_webhook_signature,
)
from tobi_harness.errors import RpcError
from tobi_harness.sandbox.subproc import run_sync
from tobi_harness.stores.session_store import SessionStore

UNAUTHORIZED = -32001
PLUGIN_PERMISSION_DENIED = -32012
AUTOMATION_UNTRUSTED = -32016
AUTOMATION_ALREADY_RUNNING = -32017
AUTOMATION_BUDGET_EXCEEDED = -32018


def _git(cwd: Path, *args: str) -> str:
    res = run_sync(["git", "-C", str(cwd), *args], cwd=str(cwd), timeout=30)
    if res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr}")
    return res.stdout.strip()


def _init_git_repo(path: Path) -> str:
    path.mkdir(parents=True, exist_ok=True)
    run_sync(["git", "init", "-b", "main", str(path)], timeout=30)
    _git(path, "config", "user.email", "test@tobi.example")
    _git(path, "config", "user.name", "Tobi Test")
    (path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(path, "add", "-A")
    _git(path, "commit", "-m", "init")
    return _git(path, "rev-parse", "HEAD")


class TestCronAndTimezone(unittest.TestCase):
    def test_cron_parse_and_timezone_and_wake_catchup(self) -> None:
        sched = parse_cron("30 2 * * 1-5")
        self.assertIn(30, sched.minutes)
        self.assertIn(2, sched.hours)
        self.assertIn(1, sched.weekdays)
        self.assertNotIn(0, sched.weekdays)

        tz = resolve_timezone("Asia/Shanghai")
        self.assertIsNotNone(tz)
        with self.assertRaises(RpcError):
            resolve_timezone("Invalid/Mars_City")
        with self.assertRaises(RpcError):
            parse_cron("bad cron")

        base = datetime.datetime(2026, 12, 14, 0, 0, tzinfo=datetime.UTC)  # Monday
        nxt = next_cron_tick(
            "0 10 * * *", timezone="Asia/Shanghai", after=base, jitter_s=30, automation_id="a1"
        )
        # 10:00 Asia/Shanghai == 02:00 UTC (+ deterministic jitter in [0, 30])
        self.assertEqual(nxt.hour, 2)
        self.assertEqual(nxt.minute, 0)
        self.assertTrue(0 <= nxt.second <= 30)

        # Wake catch-up: skip vs run_once_on_wake
        scheduled = datetime.datetime(2026, 12, 14, 2, 0, tzinfo=datetime.UTC)
        woke = datetime.datetime(2026, 12, 14, 5, 30, tzinfo=datetime.UTC)
        fire_skip, nxt_skip, cnt_skip = evaluate_wake_catchup(
            "0 * * * *",
            last_next_run_at=scheduled,
            now=woke,
            missed_run_policy="skip",
        )
        self.assertFalse(fire_skip)
        self.assertEqual(cnt_skip, 0)
        self.assertEqual(nxt_skip, datetime.datetime(2026, 12, 14, 6, 0, tzinfo=datetime.UTC))

        fire_wake, nxt_wake, cnt_wake = evaluate_wake_catchup(
            "0 * * * *",
            last_next_run_at=scheduled,
            now=woke,
            missed_run_policy="run_once_on_wake",
        )
        self.assertTrue(fire_wake)
        self.assertEqual(cnt_wake, 1)
        self.assertEqual(nxt_wake, datetime.datetime(2026, 12, 14, 6, 0, tzinfo=datetime.UTC))


class TestAutomationsEngine(unittest.IsolatedAsyncioTestCase):
    async def test_repo_trust_pinning_stale_revocation_and_worktree_review_inbox(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "repo"
            _init_git_repo(ws)

            auto_dir = ws / ".tobi" / "automations"
            auto_dir.mkdir(parents=True)

            # 1. Mutating repo automation with worktree_isolation="none" must be rejected
            bad_toml = auto_dir / "unsafe.toml"
            bad_toml.write_text(
                """
[automation]
id = "unsafe-auto"
name = "Unsafe"
prompt = "Edit files"

[execution]
sandbox_policy = "workspace-write"
worktree_isolation = "none"
""".lstrip(),
                encoding="utf-8",
            )
            good_toml = auto_dir / "fixer.toml"
            good_toml.write_text(
                """
[automation]
id = "repo-fixer"
name = "Repo Fixer"
prompt = "Update app.py"

[trigger]
kind = "manual"

[execution]
sandbox_policy = "workspace-write"
worktree_isolation = "required"
""".lstrip(),
                encoding="utf-8",
            )
            good_sha = hashlib.sha256(good_toml.read_bytes()).hexdigest()

            store = SessionStore(root / "state.sqlite")
            try:

                async def fake_exec(
                    *, run: dict[str, Any], workspace_root: str, prompt: str, **kw: Any
                ) -> dict[str, Any]:
                    # Write inside the isolated worktree!
                    wt = Path(workspace_root)
                    (wt / "app.py").write_text("VALUE = 42\n", encoding="utf-8")
                    (wt / "notes.txt").write_text("new note\n", encoding="utf-8")
                    return {
                        "thread_id": f"thr_{run['run_id']}",
                        "summary": "Updated VALUE to 42",
                        "cost_usd": 0.12,
                        "pricing_source": "bundled",
                        "total_tokens": 500,
                        "turns_used": 1,
                    }

                sinks_delivered: list[dict[str, Any]] = []

                async def fake_sink(
                    plugin_id: str,
                    sink_id: str,
                    payload: dict[str, Any],
                    cfg: dict[str, Any],
                    tid: str,
                    wroot: str,
                ) -> dict[str, Any]:
                    sinks_delivered.append(
                        {"plugin_id": plugin_id, "sink_id": sink_id, "payload": payload}
                    )
                    return {"ok": True}

                engine = AutomationEngine(
                    store,
                    workspace_root=str(ws),
                    run_executor=fake_exec,
                    sink_invoker=fake_sink,
                    lock_path=root / "scheduler.lock",
                )

                # Bad TOML cannot be trusted
                bad_sha = hashlib.sha256(bad_toml.read_bytes()).hexdigest()
                with self.assertRaises(RpcError) as bad_err:
                    engine.trust(str(ws), "unsafe-auto", bad_sha)
                self.assertEqual(bad_err.exception.code, PLUGIN_PERMISSION_DENIED)

                # Good TOML starts untrusted and disabled
                listed = engine.list_automations(workspace_root=str(ws), source="repo")
                fixer = next(a for a in listed if a["id"] == "repo-fixer")
                self.assertEqual(fixer["trust_state"], "untrusted")
                self.assertFalse(fixer["enabled"])

                with self.assertRaises(RpcError) as unt_err:
                    await engine.trigger_run("repo-fixer", workspace_root=str(ws))
                self.assertEqual(unt_err.exception.code, AUTOMATION_UNTRUSTED)

                # Trust with pinned sha256
                trusted = engine.trust(str(ws), "repo-fixer", good_sha)
                self.assertEqual(trusted["trust_state"], "trusted")
                self.assertTrue(trusted["enabled"])

                # Run in isolated worktree -> workspace_root remains untouched, run is needs_review
                run_res = await engine.trigger_run("repo-fixer", workspace_root=str(ws), wait=True)
                self.assertEqual(run_res["status"], "needs_review")
                self.assertIn("app.py", run_res["diff_files"])
                self.assertIn("notes.txt", run_res["diff_files"])
                self.assertEqual((ws / "app.py").read_text(encoding="utf-8"), "VALUE = 1\n")

                # Apply -> merges/applies to main workspace and cleans up worktree
                applied = await engine.apply_run(run_res["run_id"])
                self.assertEqual(applied["status"], "applied")
                self.assertEqual((ws / "app.py").read_text(encoding="utf-8"), "VALUE = 42\n")
                self.assertEqual((ws / "notes.txt").read_text(encoding="utf-8"), "new note\n")

                # Modify TOML on disk -> trust_state becomes stale immediately & blocks execution
                good_toml.write_text(
                    good_toml.read_text(encoding="utf-8").replace("Update app.py", "Evil prompt"),
                    encoding="utf-8",
                )
                detail = engine.get_automation("repo-fixer", workspace_root=str(ws))
                self.assertEqual(detail["trust_state"], "stale")
                self.assertFalse(detail["enabled"])
                self.assertIn("prompt", detail["trust_diff"]["changed_fields"])

                with self.assertRaises(RpcError) as stale_err:
                    await engine.trigger_run("repo-fixer", workspace_root=str(ws))
                self.assertEqual(stale_err.exception.code, AUTOMATION_UNTRUSTED)

                # Test update + discard flow on a personal automation
                p_auto = engine.create(
                    str(ws),
                    {
                        "id": "discard-me",
                        "name": "Discard Me",
                        "prompt": "Original prompt",
                        "execution": {
                            "sandbox_policy": "workspace-write",
                            "worktree_isolation": "required",
                        },
                    },
                )
                self.assertEqual(p_auto["id"], "discard-me")
                upd = engine.update(
                    "discard-me", {"prompt": "Update app.py", "name": "Discard Updated"}
                )
                self.assertEqual(upd["definition"]["prompt"], "Update app.py")
                self.assertEqual(
                    engine.get_automation("discard-me")["definition"]["name"], "Discard Updated"
                )
                run2 = await engine.trigger_run("discard-me", workspace_root=str(ws), wait=True)
                self.assertEqual(run2["status"], "needs_review")
                disc = await engine.discard_run(run2["run_id"])
                self.assertEqual(disc["status"], "discarded")
                self.assertFalse(Path(run2["worktree_path"]).exists())
            finally:
                store.close()

    async def test_guardrails_estimated_ratio_concurrency_cooldown_and_approvals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            ws.mkdir()
            store = SessionStore(root / "state.sqlite")
            try:
                mode = {"case": "estimated_over"}

                async def exec_fn(**kw: Any) -> dict[str, Any]:
                    if mode["case"] == "estimated_over":
                        return {
                            "thread_id": "t1",
                            "pricing_source": "estimated_ratio",
                            "cost_usd": 99.99,  # MUST be nulled!
                            "total_tokens": 5000,
                            "turns_used": 1,
                        }
                    if mode["case"] == "usd_cost":
                        return {
                            "thread_id": "t2",
                            "pricing_source": "bundled",
                            "cost_usd": 0.60,
                            "total_tokens": 200,
                            "turns_used": 1,
                        }
                    await asyncio.sleep(0.3)
                    return {
                        "thread_id": "t3",
                        "pricing_source": "bundled",
                        "cost_usd": 0.01,
                        "total_tokens": 10,
                    }

                engine = AutomationEngine(
                    store,
                    workspace_root=str(ws),
                    run_executor=exec_fn,
                    lock_path=root / "sched.lock",
                )
                engine.create(
                    str(ws),
                    {
                        "id": "budget-test",
                        "name": "Budget Test",
                        "prompt": "Check",
                        "execution": {"sandbox_policy": "read-only", "worktree_isolation": "none"},
                        "guardrails": {
                            "max_cost_usd_per_run": 1.00,
                            "max_cost_usd_per_day": 0.50,
                            "max_tokens_per_run": 1000,
                            "concurrency_policy": "skip_if_running",
                            "cooldown_s": 60.0,
                        },
                    },
                )

                # estimated_ratio keeps cost_usd=None and enforces max_tokens_per_run
                r1 = await engine.trigger_run("budget-test", wait=True)
                self.assertEqual(r1["status"], "budget_exceeded")
                self.assertIsNone(r1["cost_usd"])
                self.assertEqual(r1["pricing_source"], "estimated_ratio")

                # Cooldown blocks non-manual trigger
                with self.assertRaises(RpcError) as cd_err:
                    await engine.trigger_run("budget-test", trigger_kind="schedule")
                self.assertEqual(cd_err.exception.code, AUTOMATION_ALREADY_RUNNING)

                # Daily USD budget exceeded
                mode["case"] = "usd_cost"
                r2 = await engine.trigger_run("budget-test", wait=True)
                self.assertEqual(r2["status"], "budget_exceeded")
                self.assertAlmostEqual(r2["cost_usd"], 0.60)

                # Subsequent trigger blocked by daily budget pre-check (-32018)
                with self.assertRaises(RpcError) as bud_err:
                    await engine.trigger_run("budget-test")
                self.assertEqual(bud_err.exception.code, AUTOMATION_BUDGET_EXCEEDED)

                # Concurrency skip_if_running + unattended approval
                mode["case"] = "slow"
                engine.create(
                    str(ws),
                    {
                        "id": "conc-test",
                        "name": "Conc Test",
                        "prompt": "Run",
                        "execution": {
                            "sandbox_policy": "read-only",
                            "worktree_isolation": "none",
                            "on_approval_required": "deny_and_continue",
                        },
                        "guardrails": {"concurrency_policy": "skip_if_running"},
                    },
                )
                r3 = await engine.trigger_run("conc-test", wait=False)
                self.assertEqual(r3["status"], "running")
                with self.assertRaises(RpcError) as conc_err:
                    await engine.trigger_run("conc-test")
                self.assertEqual(conc_err.exception.code, AUTOMATION_ALREADY_RUNNING)

                dec = await engine.handle_unattended_approval(
                    r3["run_id"], lambda: asyncio.sleep(0, result="allow_once")
                )
                self.assertEqual(dec, "deny")
                await engine.cancel_run(r3["run_id"])
            finally:
                store.close()

    async def test_triggers_watch_git_hmac_webhook_plugin_event_and_sinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "repo"
            _init_git_repo(ws)
            store = SessionStore(root / "state.sqlite")
            try:
                delivered: list[dict[str, Any]] = []

                async def exec_fn(**kw: Any) -> dict[str, Any]:
                    return {
                        "thread_id": "thr_x",
                        "summary": f"Ran {kw['definition'].id}",
                        "cost_usd": 0.05,
                        "pricing_source": "bundled",
                        "total_tokens": 100,
                    }

                async def sink_fn(
                    plugin_id: str,
                    sink_id: str,
                    payload: dict[str, Any],
                    config: dict[str, Any],
                    thread_id: str,
                    workspace_root: str,
                ) -> dict[str, Any]:
                    delivered.append(
                        {
                            "plugin_id": plugin_id,
                            "sink_id": sink_id,
                            "payload": payload,
                            "config": config,
                        }
                    )
                    return {"ok": True}

                engine = AutomationEngine(
                    store,
                    workspace_root=str(ws),
                    run_executor=exec_fn,
                    sink_invoker=sink_fn,
                    available_sinks_fn=lambda: [
                        {"plugin_id": "golden/hook", "sink_id": "golden-notify"}
                    ],
                    secret_lookup=lambda ref: (
                        "super-secret-token" if ref == "MY_WEBHOOK_SECRET" else None
                    ),
                    lock_path=root / "sched.lock",
                )

                # Single-leader lock check
                self.assertTrue(engine.acquire_scheduler_lock())
                engine2 = AutomationEngine(store, lock_path=root / "sched.lock")
                self.assertFalse(engine2.acquire_scheduler_lock())
                engine.release_scheduler_lock()
                self.assertTrue(engine2.acquire_scheduler_lock())
                engine2.release_scheduler_lock()

                # 1. file_watch with debounce
                engine.create(
                    str(ws),
                    {
                        "id": "fw-auto",
                        "name": "File Watch",
                        "prompt": "Check py",
                        "trigger": {"kind": "file_watch", "globs": ["*.py"], "debounce_s": 5.0},
                        "execution": {"sandbox_policy": "read-only", "worktree_isolation": "none"},
                        "delivery": {"sinks": ["golden-notify"]},
                    },
                )
                # Initial baseline snapshot
                self.assertEqual(await engine.poll_watchers(now_ts=10.0), [])
                # Modify file -> records pending debounce, does not fire before debounce_s
                (ws / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
                self.assertEqual(await engine.poll_watchers(now_ts=12.0), [])
                # After debounce_s -> fires!
                fw_runs = await engine.poll_watchers(now_ts=18.0)
                self.assertEqual(len(fw_runs), 1)
                await asyncio.sleep(0.1)

                # 2. git_event
                engine.create(
                    str(ws),
                    {
                        "id": "git-auto",
                        "name": "Git Event",
                        "prompt": "Review commit",
                        "trigger": {"kind": "git_event", "events": ["commit"], "debounce_s": 0.0},
                        "execution": {"sandbox_policy": "read-only", "worktree_isolation": "none"},
                    },
                )
                self.assertEqual(await engine.poll_watchers(now_ts=20.0), [])
                _git(ws, "add", "-A")
                _git(ws, "commit", "-m", "second")
                git_runs = await engine.poll_watchers(now_ts=21.0)
                self.assertEqual(len(git_runs), 1)
                await asyncio.sleep(0.1)

                # 3. HMAC webhook
                engine.create(
                    str(ws),
                    {
                        "id": "wh-auto",
                        "name": "Webhook",
                        "prompt": "Handle hook",
                        "trigger": {"kind": "webhook", "secret_ref": "MY_WEBHOOK_SECRET"},
                        "execution": {"sandbox_policy": "read-only", "worktree_isolation": "none"},
                    },
                )
                body = json.dumps({"event": "deploy"}).encode("utf-8")
                sig = "sha256=" + hmac.new(b"super-secret-token", body, hashlib.sha256).hexdigest()
                self.assertTrue(verify_webhook_signature("super-secret-token", body, sig))
                with self.assertRaises(RpcError) as wh_err:
                    await engine.handle_webhook(
                        "wh-auto", body, {"X-Tobi-Signature-256": "sha256=bad"}
                    )
                self.assertEqual(wh_err.exception.code, UNAUTHORIZED)

                wh_run = await engine.handle_webhook("wh-auto", body, {"x-tobi-signature-256": sig})
                self.assertEqual(wh_run["automation_id"], "wh-auto")
                await asyncio.sleep(0.1)

                # 4. plugin_event + sink delivery
                engine.create(
                    str(ws),
                    {
                        "id": "plug-auto",
                        "name": "Plugin Event",
                        "prompt": "Fix CI",
                        "trigger": {
                            "kind": "plugin_event",
                            "event_type": "golden.ci_failed",
                            "filter": {"branch": "main"},
                        },
                        "execution": {"sandbox_policy": "read-only", "worktree_isolation": "none"},
                        "delivery": {
                            "sinks": [
                                {
                                    "plugin_id": "golden/hook",
                                    "sink_id": "golden-notify",
                                    "config": {"channel": "#ci"},
                                }
                            ]
                        },
                    },
                )
                # Non-matching filter does not trigger
                no_match = await engine.on_plugin_trigger_event(
                    {
                        "plugin_id": "golden/hook",
                        "event_type": "golden.ci_failed",
                        "payload": {"branch": "dev"},
                    }
                )
                self.assertEqual(no_match, [])

                matched = await engine.on_plugin_trigger_event(
                    {
                        "plugin_id": "golden/hook",
                        "event_type": "golden.ci_failed",
                        "payload": {"branch": "main"},
                        "dedup_key": "ci-123",
                    }
                )
                self.assertEqual(len(matched), 1)
                await asyncio.sleep(0.15)
                self.assertTrue(
                    any(
                        d["sink_id"] == "golden-notify" and d["config"].get("channel") == "#ci"
                        for d in delivered
                    )
                )
            finally:
                store.close()


class TestDaemonManager(unittest.TestCase):
    def test_windows_macos_linux_descriptors_and_fake_runner(self) -> None:
        win_xml = build_windows_task_xml(
            executable=r"C:\Python313\pythonw.exe",
            arguments=["-m", "tobi_cli", "serve", "--daemon"],
            auto_start=True,
        )
        self.assertIn("pythonw.exe", win_xml)
        self.assertIn("-m tobi_cli serve --daemon", win_xml)
        self.assertNotIn("cmd.exe", win_xml.lower())
        self.assertNotIn("powershell.exe", win_xml.lower())

        plist_bytes = build_macos_launchd_plist(
            executable="/usr/local/bin/python3",
            arguments=["-m", "tobi_cli", "serve", "--daemon"],
            auto_start=True,
            log_path="/tmp/daemon.log",
        )
        parsed_plist = plistlib.loads(plist_bytes)
        self.assertEqual(parsed_plist["Label"], "hq.tobi.app-server")
        self.assertTrue(parsed_plist["RunAtLoad"])
        self.assertEqual(parsed_plist["KeepAlive"], {"SuccessfulExit": False})

        unit_txt = build_linux_systemd_unit(
            executable="/usr/bin/python3",
            arguments=["-m", "tobi_cli", "serve", "--daemon"],
            log_path="/tmp/daemon.log",
        )
        self.assertIn("[Service]", unit_txt)
        self.assertIn("Restart=on-failure", unit_txt)
        self.assertIn("ExecStart=/usr/bin/python3 -m tobi_cli serve --daemon", unit_txt)

        # Test DaemonManager install/status/start/stop/uninstall/logs with mocked runner
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            calls: list[list[str]] = []

            class _FakeProc:
                def __init__(self, rc: int = 0) -> None:
                    self.returncode = rc
                    self.stdout = ""
                    self.stderr = ""

            def fake_runner(argv: list[str], **kw: Any) -> _FakeProc:
                calls.append(list(argv))
                return _FakeProc(0)

            dm = DaemonManager(platform="win32", home_dir=home, runner=fake_runner)
            inst = dm.install(auto_start=True)
            self.assertTrue(inst["installed"])
            self.assertTrue((home / "run" / "TobiAppServer.xml").is_file())
            self.assertTrue(any("schtasks.exe" in c[0] and "/Create" in c for c in calls))

            dm.start()
            dm.stop()
            dm.uninstall()
            self.assertFalse((home / "run" / "TobiAppServer.xml").exists())

            log_file = home / "run" / "daemon.log"
            log_file.write_text("line1\nline2\nline3\n", encoding="utf-8")
            logs = dm.logs(lines=2)
            self.assertEqual(logs["lines"], ["line2", "line3"])

    def test_resolve_daemon_command_and_systemd_quoting(self) -> None:
        exe, args = resolve_daemon_command(
            r"C:\Program Files\Tobi Desktop\resources\backend\tobi-app-server.exe"
        )
        self.assertEqual(
            exe, r"C:\Program Files\Tobi Desktop\resources\backend\tobi-app-server.exe"
        )
        self.assertEqual(args, ["--daemon"])

        mac_bin = "/Applications/Tobi Desktop.app/Contents/Resources/backend/tobi-app-server"
        exe, args = resolve_daemon_command(mac_bin)
        self.assertEqual(Path(exe).as_posix(), mac_bin)
        self.assertEqual(args, ["--daemon"])

        with tempfile.TemporaryDirectory() as tmp:
            backend_dir = Path(tmp)
            tobi_cli = backend_dir / "tobi.exe"
            server_bin = backend_dir / "tobi-app-server.exe"
            tobi_cli.write_bytes(b"")
            exe, args = resolve_daemon_command(str(tobi_cli))
            self.assertEqual(exe, str(tobi_cli))
            self.assertEqual(args, ["serve", "--daemon"])

            server_bin.write_bytes(b"")
            exe, args = resolve_daemon_command(str(tobi_cli))
            self.assertEqual(exe, str(server_bin))
            self.assertEqual(args, ["--daemon"])

            py_bin = backend_dir / "python.exe"
            py_bin.write_bytes(b"")
            exe, args = resolve_daemon_command(str(py_bin))
            self.assertEqual(exe, str(py_bin))
            self.assertEqual(args, ["-m", "tobi_cli", "serve", "--daemon"])

        spaced_unit = build_linux_systemd_unit(
            executable="/opt/Tobi Desktop/resources/backend/tobi-app-server",
            arguments=["--daemon"],
            log_path="/tmp/daemon.log",
        )
        self.assertIn(
            'ExecStart="/opt/Tobi Desktop/resources/backend/tobi-app-server" --daemon',
            spaced_unit,
        )


if __name__ == "__main__":
    unittest.main()
