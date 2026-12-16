"""End-to-end tests for Tobi Automations, Triggers, Delivery Sinks, Signed Webhooks,
Global WS Notifications, OS Daemon RPCs, and CLI subcommands.

Compatible with both ``pytest`` and ``python -m unittest``.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import shutil
import socket
import sys
import types
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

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

from tobi_cli import _runtime as cli_runtime  # noqa: E402
from tobi_cli.cli import build_parser  # noqa: E402
from tobi_cli.commands import COMMAND_EXECUTE, is_known, parse_command  # noqa: E402

from tobi_harness import errors, paths  # noqa: E402
from tobi_harness.app_server import __main__ as app_main  # noqa: E402
from tobi_harness.app_server.router import Router  # noqa: E402
from tobi_harness.errors import RpcError  # noqa: E402
from tobi_harness.kernel import ServerKernel  # noqa: E402
from tobi_harness.sandbox.subproc import run_sync  # noqa: E402
from tobi_harness.stores.archive_store import ArchiveStore  # noqa: E402
from tobi_harness.stores.session_store import SessionStore  # noqa: E402
from tobi_harness.transport import jsonrpc, websocket  # noqa: E402
from tobi_harness.transport.http_ws import HttpWsServer  # noqa: E402

_CASE_COUNTER = 0


def _new_temp_dir(label: str) -> Path:
    global _CASE_COUNTER
    _CASE_COUNTER += 1
    root = _REPO_ROOT / ".pytest_work" / f"auto_e2e_{os.getpid()}_{_CASE_COUNTER}_{label}"
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _git(cwd: Path, *args: str) -> str:
    res = run_sync(["git", "-C", str(cwd), *args], cwd=str(cwd), timeout=30)
    if res.returncode != 0:
        raise RuntimeError(f"git {args} failed: {res.stderr}")
    return res.stdout.strip()


def _init_git_repo(repo_dir: Path) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / "README.md").write_text("# Demo Repo\n", encoding="utf-8")
    (repo_dir / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo_dir, "init", "-b", "main")
    _git(repo_dir, "config", "user.email", "test@tobi.example")
    _git(repo_dir, "config", "user.name", "Tobi Test")
    _git(repo_dir, "add", "-A")
    _git(repo_dir, "commit", "-m", "initial commit")
    return _git(repo_dir, "rev-parse", "HEAD")


def _write_trigger_sink_plugin(plug_dir: Path, delivery_log: Path) -> None:
    (plug_dir / "auto_hook").mkdir(parents=True, exist_ok=True)
    (plug_dir / "tobi-plugin.toml").write_text(
        """[plugin]
id = "acme/auto-hook"
name = "Acme Automation Hook"
version = "1.0.0"
description = "Trigger & sink demo plugin"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.backend]
entry = "auto_hook.plugin:app"
tools = ["fire_trigger"]

[[capabilities.triggers]]
event_type = "sentry_error"
title = "Sentry Error"

[[capabilities.sinks]]
sink_id = "notify_team"
title = "Notify Team"
config_schema = { type = "object", properties = { channel = { type = "string" } } }

[permissions]
fs_read = true
fs_write = true
network_hosts = []
spawn_subprocesses = false
sandbox_exec = false
rpc_read_thread = false
rpc_write_thread = false
kernel_in_process = false
""",
        encoding="utf-8",
    )
    (plug_dir / "auto_hook" / "__init__.py").write_text("", encoding="utf-8")
    log_literal = json.dumps(str(delivery_log))
    (plug_dir / "auto_hook" / "plugin.py").write_text(
        f"""from __future__ import annotations

import json
from pathlib import Path
from tobi_plugin_sdk import PluginApp, RunDeliveryPayload, SinkContext, SinkResult, ToolResult

app = PluginApp()
DELIVERY_LOG = Path({log_literal})


@app.tool(
    name="fire_trigger",
    description="Emit a sentry_error trigger to the host.",
    input_schema={{"type": "object", "properties": {{"issue": {{"type": "string"}}}}}},
)
async def fire_trigger(ctx, args: dict) -> ToolResult:
    await ctx.host.emit_trigger(
        "sentry_error",
        {{"issue": args.get("issue", "BOOM-1"), "env": "prod"}},
        dedup_key=f"sentry:{{args.get('issue', 'BOOM-1')}}",
    )
    return ToolResult(ok=True, output="emitted")


@app.trigger("sentry_error", title="Sentry Error")
def sentry_trigger():
    return {{"description": "Fires on Sentry issues"}}


@app.sink("notify_team", title="Notify Team")
async def notify_team(ctx: SinkContext, payload: RunDeliveryPayload) -> SinkResult:
    DELIVERY_LOG.parent.mkdir(parents=True, exist_ok=True)
    record = {{
        "run_id": payload.run_id,
        "automation_id": payload.automation_id,
        "status": payload.status,
        "summary": payload.summary,
        "channel": (ctx.config or {{}}).get("channel", "#general"),
    }}
    with DELIVERY_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\\n")
    return SinkResult(ok=True, external_id="msg-42", message="Delivered to team")
""",
        encoding="utf-8",
    )


def _http_post_raw(
    url: str, body: bytes, headers: dict[str, str] | None = None
) -> tuple[int, dict[str, Any]]:
    req = urllib.request.Request(url, data=body, method="POST")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return int(exc.code), json.loads(exc.read().decode("utf-8"))


class _WsClient:
    """Minimal RFC-6455 client for testing global WebSocket notifications."""

    def __init__(self, host: str, port: int, token: str) -> None:
        self.sock = socket.create_connection((host, port), timeout=5)
        self.rfile = self.sock.makefile("rb")
        self.wfile = self.sock.makefile("wb")
        key = "dGhlIHNhbXBsZSBub25jZQ=="
        req = (
            f"GET /ws HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n"
            f"Authorization: Bearer {token}\r\n\r\n"
        )
        self.wfile.write(req.encode("ascii"))
        self.wfile.flush()
        # Read HTTP 101 response headers
        while True:
            line = self.rfile.readline()
            if not line or line in (b"\r\n", b"\n"):
                break

    def send_rpc(self, method: str, params: dict[str, Any] | None = None, req_id: int = 1) -> None:
        env = jsonrpc.request(method, params or {}, id=req_id)
        self.wfile.write(websocket.build_frame(jsonrpc.dumps(env).encode("utf-8")))
        self.wfile.flush()

    def recv_json(self, timeout: float = 5.0) -> dict[str, Any]:
        self.sock.settimeout(timeout)
        txt = websocket.read_message(self.rfile)
        if txt is None:
            raise EOFError("WebSocket closed")
        return json.loads(txt)

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class TestAutomationsRpcE2E(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = _new_temp_dir(self._testMethodName)
        self._old_home = os.environ.get("TOBI_HOME")
        self._tobi_home = self._tmp / "tobi_home"
        self._tobi_home.mkdir(parents=True, exist_ok=True)
        os.environ["TOBI_HOME"] = str(self._tobi_home)

        self._ws = self._tmp / "workspace"
        self._ws.mkdir(parents=True, exist_ok=True)
        self._store = SessionStore(self._tmp / "sessions.db")
        self._archive = ArchiveStore(self._tobi_home / "sessions")

    async def asyncTearDown(self) -> None:
        if hasattr(self, "_kernel") and self._kernel is not None:
            await self._kernel.aclose()
        if hasattr(self, "_store") and self._store is not None:
            self._store.close()
        if self._old_home is None:
            os.environ.pop("TOBI_HOME", None)
        else:
            os.environ["TOBI_HOME"] = self._old_home
        shutil.rmtree(self._tmp, ignore_errors=True)

    async def test_automation_crud_templates_trust_and_slash_command(self) -> None:
        self._kernel = ServerKernel(
            store=self._store,
            archive=self._archive,
            workspace_root=str(self._ws),
        )

        # 1. Templates & CRUD
        tpls = await self._kernel.handle_rpc("automation.template.list", {})
        self.assertGreaterEqual(len(tpls["templates"]), 1)
        tpl_id = tpls["templates"][0]["template_id"]

        created = await self._kernel.handle_rpc(
            "automation.create",
            {
                "workspace_root": str(self._ws),
                "template_id": tpl_id,
                "name": "My Nightly Check",
            },
        )
        auto = created["automation"]
        aid = auto["id"]
        self.assertEqual(auto["definition"]["name"], "My Nightly Check")

        listed = await self._kernel.handle_rpc("automation.list", {"workspace_root": str(self._ws)})
        self.assertTrue(any(a["id"] == aid for a in listed["automations"]))

        fetched = await self._kernel.handle_rpc(
            "automation.get", {"automation_id": aid, "workspace_root": str(self._ws)}
        )
        self.assertEqual(fetched["automation"]["id"], aid)

        updated = await self._kernel.handle_rpc(
            "automation.update", {"automation_id": aid, "name": "Renamed Nightly"}
        )
        self.assertEqual(updated["automation"]["definition"]["name"], "Renamed Nightly")

        disabled = await self._kernel.handle_rpc("automation.disable", {"automation_id": aid})
        self.assertFalse(disabled["automation"]["enabled"])

        enabled = await self._kernel.handle_rpc("automation.enable", {"automation_id": aid})
        self.assertTrue(enabled["automation"]["enabled"])

        # 2. Repo-shared .tobi/automations/*.toml trust pinning (-32016)
        repo_auto_dir = self._ws / ".tobi" / "automations"
        repo_auto_dir.mkdir(parents=True, exist_ok=True)
        toml_path = repo_auto_dir / "repo-check.toml"
        toml_bytes = b"""id = "repo-check"
name = "Repo Check"
prompt = "Summarize recent changes."

[trigger]
kind = "manual"

[execution]
sandbox_policy = "read-only"
approval_policy = "never"
worktree_isolation = "none"
"""
        toml_path.write_bytes(toml_bytes)
        actual_sha = hashlib.sha256(toml_bytes).hexdigest()

        repo_info = await self._kernel.handle_rpc(
            "automation.get", {"automation_id": "repo-check", "workspace_root": str(self._ws)}
        )
        self.assertEqual(repo_info["automation"]["source"], "repo")
        self.assertEqual(repo_info["automation"]["trust_state"], "untrusted")

        with self.assertRaises(RpcError) as ctx:
            await self._kernel.handle_rpc(
                "automation.run.trigger",
                {"automation_id": "repo-check", "workspace_root": str(self._ws)},
            )
        self.assertEqual(ctx.exception.code, errors.AUTOMATION_UNTRUSTED)

        with self.assertRaises(RpcError) as bad_sha:
            await self._kernel.handle_rpc(
                "automation.trust",
                {
                    "automation_id": "repo-check",
                    "workspace_root": str(self._ws),
                    "sha256": "0" * 64,
                },
            )
        self.assertEqual(bad_sha.exception.code, errors.AUTOMATION_UNTRUSTED)

        trusted = await self._kernel.handle_rpc(
            "automation.trust",
            {
                "automation_id": "repo-check",
                "workspace_root": str(self._ws),
                "sha256": actual_sha,
            },
        )
        self.assertEqual(trusted["automation"]["trust_state"], "trusted")

        # Mutate repo TOML -> trust becomes stale and blocks execution
        toml_path.write_text(toml_bytes.decode("utf-8") + "\n# modified\n", encoding="utf-8")
        stale_info = await self._kernel.handle_rpc(
            "automation.get", {"automation_id": "repo-check", "workspace_root": str(self._ws)}
        )
        self.assertEqual(stale_info["automation"]["trust_state"], "stale")
        with self.assertRaises(RpcError) as stale_err:
            await self._kernel.handle_rpc(
                "automation.run.trigger",
                {"automation_id": "repo-check", "workspace_root": str(self._ws)},
            )
        self.assertEqual(stale_err.exception.code, errors.AUTOMATION_UNTRUSTED)

        # 3. Slash command surface (/automations & /auto)
        cmds = await self._kernel.handle_rpc("command.list", {})
        cmd_names = {c["name"] for c in cmds["commands"]}
        self.assertIn("automations", cmd_names)

        parsed = parse_command("/auto list")
        self.assertTrue(is_known(parsed.name))
        self.assertIn(parsed.name, COMMAND_EXECUTE)

        cmd_res = await self._kernel.handle_rpc(
            "command.execute",
            {"command": "auto", "args": "list", "workspace_root": str(self._ws)},
        )
        self.assertEqual(cmd_res["kind"], "message")
        self.assertIn("Renamed Nightly", cmd_res["output"])

        deleted = await self._kernel.handle_rpc("automation.delete", {"automation_id": aid})
        self.assertTrue(deleted["deleted"])

    async def test_worktree_isolation_review_inbox_apply_and_discard(self) -> None:
        _init_git_repo(self._ws)

        async def _edit_runner(**kwargs: Any) -> dict[str, Any]:
            st = kwargs["thread"]
            target = Path(st.workspace_root) / "app.py"
            target.write_text("VALUE = 2\n", encoding="utf-8")
            (Path(st.workspace_root) / "notes.txt").write_text("from worktree\n", encoding="utf-8")
            return {
                "assistant_text": "Updated app.py and added notes.txt.",
                "tool_calls": [],
                "usage": {"prompt_tokens": 100, "completion_tokens": 25},
            }

        self._kernel = ServerKernel(
            store=self._store,
            archive=self._archive,
            agent_runner=_edit_runner,
            workspace_root=str(self._ws),
        )
        events: list[tuple[str, dict[str, Any]]] = []
        self._kernel.subscribe_global(lambda name, payload: events.append((name, payload)))

        created = await self._kernel.handle_rpc(
            "automation.create",
            {
                "workspace_root": str(self._ws),
                "id": "wt-auto",
                "name": "Worktree Patch",
                "prompt": "Update app.py",
                "trigger": {"kind": "manual"},
                "execution": {
                    "sandbox_policy": "workspace-write",
                    "approval_policy": "never",
                    "worktree_isolation": "required",
                },
            },
        )
        self.assertEqual(created["automation"]["id"], "wt-auto")

        # Run 1 -> lands in needs_review; main workspace stays untouched
        trig1 = await self._kernel.handle_rpc(
            "automation.run.trigger",
            {"automation_id": "wt-auto", "workspace_root": str(self._ws), "wait": True},
        )
        run1 = trig1["run"]
        self.assertEqual(run1["status"], "needs_review")
        self.assertIn("app.py", run1["diff_files"])
        self.assertIn("notes.txt", run1["diff_files"])
        self.assertEqual((self._ws / "app.py").read_text(encoding="utf-8"), "VALUE = 1\n")
        self.assertFalse((self._ws / "notes.txt").exists())

        event_names = [e[0] for e in events]
        self.assertIn("automation.updated", event_names)
        self.assertIn("automation.run.started", event_names)
        self.assertIn("automation.run.completed", event_names)

        # Apply Run 1 to main workspace
        applied = await self._kernel.handle_rpc(
            "automation.run.apply", {"run_id": run1["run_id"], "mode": "patch"}
        )
        self.assertTrue(applied["applied"])
        self.assertEqual(applied["run"]["status"], "applied")
        self.assertEqual((self._ws / "app.py").read_text(encoding="utf-8"), "VALUE = 2\n")
        self.assertTrue((self._ws / "notes.txt").exists())

        # Reset main workspace working tree back to HEAD, run 2, and discard
        _git(self._ws, "checkout", "--", "app.py")
        if (self._ws / "notes.txt").exists():
            (self._ws / "notes.txt").unlink()

        trig2 = await self._kernel.handle_rpc(
            "automation.run.trigger",
            {"automation_id": "wt-auto", "workspace_root": str(self._ws), "wait": True},
        )
        run2 = trig2["run"]
        self.assertEqual(run2["status"], "needs_review")
        discarded = await self._kernel.handle_rpc(
            "automation.run.discard", {"run_id": run2["run_id"]}
        )
        self.assertTrue(discarded["discarded"])
        self.assertEqual(discarded["run"]["status"], "discarded")
        self.assertEqual((self._ws / "app.py").read_text(encoding="utf-8"), "VALUE = 1\n")
        self.assertFalse((self._ws / "notes.txt").exists())

    async def test_guardrails_budget_and_honest_estimated_ratio(self) -> None:
        async def _heavy_runner(**kwargs: Any) -> dict[str, Any]:
            return {
                "assistant_text": "Consumed lots of tokens.",
                "tool_calls": [],
                "usage": {"prompt_tokens": 800, "completion_tokens": 400},
            }

        self._kernel = ServerKernel(
            store=self._store,
            archive=self._archive,
            agent_runner=_heavy_runner,
            workspace_root=str(self._ws),
        )
        await self._kernel.handle_rpc(
            "automation.create",
            {
                "workspace_root": str(self._ws),
                "id": "budget-auto",
                "name": "Budget Test",
                "prompt": "Run",
                "trigger": {"kind": "manual"},
                "execution": {
                    "model": "unknown-local-model-xyz",
                    "sandbox_policy": "read-only",
                    "approval_policy": "never",
                    "worktree_isolation": "none",
                },
                "guardrails": {
                    "max_tokens_per_run": 500,
                    "max_cost_usd_per_day": 0.01,
                },
            },
        )
        res = await self._kernel.handle_rpc(
            "automation.run.trigger",
            {"automation_id": "budget-auto", "workspace_root": str(self._ws), "wait": True},
        )
        run = res["run"]
        self.assertEqual(run["status"], "budget_exceeded")
        self.assertEqual(run["total_tokens"], 1200)
        # Honest telemetry invariant: unknown pricing uses estimated_ratio with NULL USD
        self.assertEqual(run["pricing_source"], "estimated_ratio")
        self.assertIsNone(run["cost_usd"])

    async def test_plugin_trigger_and_delivery_sink_end_to_end(self) -> None:
        plug_dir = self._tmp / "hook_plugin"
        delivery_log = self._tmp / "sink_deliveries.jsonl"
        _write_trigger_sink_plugin(plug_dir, delivery_log)

        async def _sink_runner(**kwargs: Any) -> dict[str, Any]:
            return {
                "assistant_text": "Triaged sentry issue.",
                "tool_calls": [],
                "usage": {"prompt_tokens": 40, "completion_tokens": 10},
            }

        self._kernel = ServerKernel(
            store=self._store,
            archive=self._archive,
            agent_runner=_sink_runner,
            workspace_root=str(self._ws),
        )
        installed = await self._kernel.handle_rpc(
            "plugin.install",
            {"local_path": str(plug_dir), "accepted_permissions": True},
        )
        self.assertEqual(installed["plugin_id"], "acme/auto-hook")

        trigs = await self._kernel.handle_rpc("automation.triggers.list", {})
        self.assertTrue(
            any(
                t["plugin_id"] == "acme/auto-hook" and t.get("event_type") == "sentry_error"
                for t in trigs["triggers"]
            )
        )
        sinks = await self._kernel.handle_rpc("automation.sinks.list", {})
        self.assertTrue(
            any(
                s["plugin_id"] == "acme/auto-hook" and s.get("sink_id") == "notify_team"
                for s in sinks["sinks"]
            )
        )

        await self._kernel.handle_rpc(
            "automation.create",
            {
                "workspace_root": str(self._ws),
                "id": "sentry-auto",
                "name": "Sentry Auto",
                "prompt": "Triage issue",
                "trigger": {"kind": "plugin_event", "event_type": "sentry_error"},
                "execution": {
                    "sandbox_policy": "read-only",
                    "approval_policy": "never",
                    "worktree_isolation": "none",
                },
                "delivery": {
                    "sinks": [
                        {
                            "plugin_id": "acme/auto-hook",
                            "sink_id": "notify_team",
                            "config": {"channel": "#incidents"},
                        }
                    ]
                },
            },
        )

        # Invoke plugin tool -> ctx.host.emit_trigger("sentry_error", ...) -> AutomationEngine -> sink
        thr = await self._kernel.handle_rpc("thread.create", {"workspace_root": str(self._ws)})
        st = self._kernel._require_thread(thr["thread_id"])
        tool_res = await st.registry.dispatch(
            "fire_trigger",
            {"issue": "ERR-99"},
            thread=st,
            turn="turn_trig_1",
        )
        self.assertTrue(tool_res.ok)

        # Wait briefly for async automation task + sink delivery to complete
        deadline = asyncio.get_running_loop().time() + 10.0
        delivered_lines: list[str] = []
        while asyncio.get_running_loop().time() < deadline:
            if delivery_log.exists():
                lines = [
                    ln for ln in delivery_log.read_text(encoding="utf-8").splitlines() if ln.strip()
                ]
                if lines:
                    delivered_lines = lines
                    break
            await asyncio.sleep(0.05)

        self.assertGreaterEqual(len(delivered_lines), 1)
        payload = json.loads(delivered_lines[0])
        self.assertEqual(payload["automation_id"], "sentry-auto")
        self.assertEqual(payload["status"], "clean")
        self.assertEqual(payload["channel"], "#incidents")
        self.assertIn("Triaged sentry issue.", payload["summary"])

    async def test_signed_webhook_http_endpoint_and_ws_global_broadcast(self) -> None:
        self._kernel = ServerKernel(
            store=self._store,
            archive=self._archive,
            workspace_root=str(self._ws),
        )
        router = Router(self._kernel, authenticated=True)
        server = HttpWsServer(
            router.handle,
            host="127.0.0.1",
            port=0,
            ws_session_factory=lambda: Router(self._kernel, authenticated=True),
            kernel=self._kernel,
        )
        port = server.start()
        ws_client = _WsClient("127.0.0.1", port, server.token)
        try:
            old_secret = os.environ.get("TOBI_E2E_WEBHOOK_SECRET")
            os.environ["TOBI_E2E_WEBHOOK_SECRET"] = "super-secret-key"

            # Create webhook automation via WS (confirming global automation.updated arrives)
            ws_client.send_rpc(
                "automation.create",
                {
                    "workspace_root": str(self._ws),
                    "id": "gh-hook",
                    "name": "GitHub Hook",
                    "prompt": "Handle PR event",
                    "trigger": {
                        "kind": "webhook",
                        "secret_ref": "TOBI_E2E_WEBHOOK_SECRET",
                        "hmac_header": "X-Tobi-Signature-256",
                    },
                    "execution": {
                        "sandbox_policy": "read-only",
                        "approval_policy": "never",
                        "worktree_isolation": "none",
                    },
                },
                req_id=10,
            )

            seen_methods: set[str] = set()
            for _ in range(5):
                msg = await asyncio.to_thread(ws_client.recv_json, 5.0)
                if "method" in msg:
                    seen_methods.add(msg["method"])
                if msg.get("id") == 10:
                    break
            if "automation.updated" not in seen_methods:
                extra = await asyncio.to_thread(ws_client.recv_json, 2.0)
                if "method" in extra:
                    seen_methods.add(extra["method"])
            self.assertIn("automation.updated", seen_methods)

            hook_url = f"http://127.0.0.1:{port}/automations/webhook/gh-hook"
            raw_body = b'{"action":"opened","pr":7}'

            # Missing signature -> 401
            code1, _ = await asyncio.to_thread(_http_post_raw, hook_url, raw_body, {})
            self.assertEqual(code1, 401)

            # Invalid signature -> 401
            code2, _ = await asyncio.to_thread(
                _http_post_raw,
                hook_url,
                raw_body,
                {"X-Tobi-Signature-256": "sha256=" + ("f" * 64)},
            )
            self.assertEqual(code2, 401)

            # Valid HMAC-SHA256 signature -> 202 + run triggered + WS broadcast
            sig = hmac.new(b"super-secret-key", raw_body, hashlib.sha256).hexdigest()
            code3, body3 = await asyncio.to_thread(
                _http_post_raw,
                hook_url,
                raw_body,
                {"X-Tobi-Signature-256": f"sha256={sig}"},
            )
            self.assertEqual(code3, 202)
            self.assertTrue(body3.get("accepted"))
            self.assertTrue(body3.get("run_id"))

            # Verify automation.run.started / automation.run.completed arrive on WS
            for _ in range(6):
                try:
                    msg = await asyncio.to_thread(ws_client.recv_json, 3.0)
                except (TimeoutError, OSError):
                    break
                if "method" in msg:
                    seen_methods.add(msg["method"])
                if {"automation.run.started", "automation.run.completed"} <= seen_methods:
                    break
            self.assertIn("automation.run.started", seen_methods)
            self.assertIn("automation.run.completed", seen_methods)
        finally:
            if old_secret is None:
                os.environ.pop("TOBI_E2E_WEBHOOK_SECRET", None)
            else:
                os.environ["TOBI_E2E_WEBHOOK_SECRET"] = old_secret
            ws_client.close()
            server.stop()

    async def test_daemon_rpcs_and_cli_subcommands(self) -> None:
        self._kernel = ServerKernel(
            store=self._store,
            archive=self._archive,
            workspace_root=str(self._ws),
        )
        # Mock OS runner on DaemonManager so we do not touch Windows Task Scheduler
        cmds_ran: list[list[str]] = []

        def _fake_runner(cmd: list[str], timeout: int = 15) -> Any:
            cmds_ran.append(list(cmd))
            return types.SimpleNamespace(returncode=0, stdout="ok", stderr="")

        self._kernel.daemon._runner = _fake_runner
        self._kernel.daemon._explicit_home = self._tobi_home

        inst = await self._kernel.handle_rpc("daemon.install", {"auto_start": False})
        self.assertTrue(inst["installed"])
        started = await self._kernel.handle_rpc("daemon.start", {})
        self.assertTrue(started["started"])
        status = await self._kernel.handle_rpc("daemon.status", {})
        self.assertIn("service_name", status)
        stopped = await self._kernel.handle_rpc("daemon.stop", {})
        self.assertTrue(stopped["stopped"])
        uninst = await self._kernel.handle_rpc("daemon.uninstall", {})
        self.assertTrue(uninst["uninstalled"])
        self.assertGreaterEqual(len(cmds_ran), 4)

        # CLI parsing for serve --daemon, automation, automations, and daemon
        parser = build_parser()
        a_serve = parser.parse_args(["serve", "--daemon", "--port", "9001"])
        self.assertTrue(a_serve.daemon)
        self.assertEqual(a_serve.port, 9001)

        a_auto = parser.parse_args(
            ["automation", "apply", "run_123", "--policy", "cherry_pick", "--json"]
        )
        self.assertEqual(a_auto.command, "automation")
        self.assertEqual(a_auto.action, "apply")
        self.assertEqual(a_auto.rest, ["run_123"])
        self.assertEqual(a_auto.policy, "cherry_pick")

        a_autos = parser.parse_args(["automations", "list", "--workspace", str(self._ws)])
        self.assertEqual(a_autos.command, "automations")
        self.assertEqual(a_autos.action, "list")

        a_daemon = parser.parse_args(["daemon", "install", "--no-auto-start"])
        self.assertEqual(a_daemon.command, "daemon")
        self.assertEqual(a_daemon.action, "install")
        self.assertFalse(a_daemon.auto_start)

        # Verify serve(..., daemon=True) starts scheduler & writes 0600 server.json
        serve_task = asyncio.create_task(
            app_main.serve(
                host="127.0.0.1",
                port=0,
                workspace_root=str(self._ws),
                kernel=self._kernel,
                daemon=True,
            )
        )
        try:
            info_path = paths.server_info_path()
            for _ in range(40):
                if info_path.exists():
                    break
                await asyncio.sleep(0.05)
            self.assertTrue(info_path.exists())
            self.assertIsNotNone(self._kernel.automations._scheduler_task)
        finally:
            serve_task.cancel()
            try:
                await serve_task
            except asyncio.CancelledError:
                pass
        # Verify CLI _cmd_serve passes daemon flag cleanly
        called: dict[str, Any] = {}

        async def _fake_serve(*, host: str, port: int, daemon: bool = False) -> None:
            called.update({"host": host, "port": port, "daemon": daemon})

        orig_serve = app_main.serve
        app_main.serve = _fake_serve  # type: ignore[assignment]
        try:
            rc = await cli_runtime._cmd_serve(a_serve)
            self.assertEqual(rc, 0)
            self.assertEqual(called, {"host": "127.0.0.1", "port": 9001, "daemon": True})
        finally:
            app_main.serve = orig_serve  # type: ignore[assignment]


if __name__ == "__main__":
    unittest.main()
