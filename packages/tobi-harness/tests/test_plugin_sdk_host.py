"""Tests for harness plugin manifest, secrets, env manager, and PluginHostSupervisor."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
for pkg_src in (
    ROOT / "packages" / "tobi-core" / "src",
    ROOT / "packages" / "tobi-harness" / "src",
    ROOT / "packages" / "tobi-plugin-sdk" / "src",
):
    if str(pkg_src) not in sys.path:
        sys.path.insert(0, str(pkg_src))

from tobi_harness.errors import INVALID_PARAMS, RpcError  # noqa: E402
from tobi_harness.plugins.env_manager import PluginEnvManager  # noqa: E402
from tobi_harness.plugins.host import PluginHostSupervisor, PluginLoadSpec  # noqa: E402
from tobi_harness.plugins.manifest import (  # noqa: E402
    PLUGIN_API_INCOMPATIBLE,
    check_plugin_api_compatibility,
    diff_permissions,
    load_manifest,
    parse_manifest,
    validate_settings_values,
)
from tobi_harness.plugins.secrets import (  # noqa: E402
    PLUGIN_PERMISSION_DENIED,
    PluginSecretStore,
    scrub_host_env,
)
from tobi_harness.plugins.slots import SlotRegistry, normalize_slot_path  # noqa: E402
from tobi_harness.plugins.themes import (  # noqa: E402
    ALLOWED_THEME_TOKENS,
    ThemeRegistry,
    validate_theme_tokens,
)


class TestPluginManifest(unittest.TestCase):
    def test_load_manifest_and_compat_and_settings(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            toml_path = Path(td) / "tobi-plugin.toml"
            toml_path.write_text(
                """
[plugin]
id = "acme/devbox"
name = "Acme DevBox"
version = "1.2.0"
tier = "stable"
plugin_api = "1"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.backend]
entry = "acme_devbox.plugin:app"

[permissions]
network_hosts = ["api.acme.example"]
rpc_read_thread = true

[settings.region]
type = "string"
default = "us-east-1"
enum = ["us-east-1", "eu-central-1"]

[settings.idle_minutes]
type = "integer"
default = 15
minimum = 1
maximum = 120
""",
                encoding="utf-8",
            )
            m = load_manifest(td)
            self.assertEqual(m.plugin_id, "acme/devbox")
            self.assertEqual(m.capability_names(), ["backend"])
            check_plugin_api_compatibility(m)

            validated = validate_settings_values(m, {"idle_minutes": 30})
            self.assertEqual(validated, {"region": "us-east-1", "idle_minutes": 30})

            with self.assertRaises(RpcError) as ei:
                validate_settings_values(m, {"region": "invalid-region"})
            self.assertEqual(ei.exception.code, INVALID_PARAMS)

            with self.assertRaises(RpcError) as ei2:
                validate_settings_values(m, {"idle_minutes": 999})
            self.assertEqual(ei2.exception.code, INVALID_PARAMS)

            bad = m.model_copy(update={"plugin": m.plugin.model_copy(update={"plugin_api": "2"})})
            with self.assertRaises(RpcError) as ei3:
                check_plugin_api_compatibility(bad)
            self.assertEqual(ei3.exception.code, PLUGIN_API_INCOMPATIBLE)

    def test_permission_diff(self) -> None:
        diff = diff_permissions(
            {"fs_read": True, "network_hosts": ["a.example"]},
            {"fs_read": True, "fs_write": True, "network_hosts": ["a.example", "b.example"]},
        )
        self.assertTrue(diff.has_escalation)
        self.assertEqual(diff.added, {"fs_write": True, "network_hosts": ["b.example"]})
        self.assertEqual(diff.unchanged, {"fs_read": True, "network_hosts": ["a.example"]})

        no_esc = diff_permissions(
            {"fs_read": True, "fs_write": True},
            {"fs_read": True, "fs_write": False},
        )
        self.assertFalse(no_esc.has_escalation)
        self.assertEqual(no_esc.removed, {"fs_write": True})


class TestThemesRegistry(unittest.TestCase):
    def test_validate_theme_tokens_and_reject_unsafe_css(self) -> None:
        self.assertIn("--primary", ALLOWED_THEME_TOKENS)
        self.assertIn("--radius-lg", ALLOWED_THEME_TOKENS)
        self.assertIn("--ui-font-scale", ALLOWED_THEME_TOKENS)

        cleaned = validate_theme_tokens(
            {"--primary": " #4f46e5 ", "--radius-md": "8px", "--ui-font-scale": "1.05"}
        )
        self.assertEqual(cleaned["--primary"], "#4f46e5")

        with self.assertRaises(RpcError) as ei:
            validate_theme_tokens({"--not-a-real-token": "#fff"})
        self.assertEqual(ei.exception.code, INVALID_PARAMS)

        for unsafe in (
            "url(https://evil.example/x.png)",
            "expression(alert(1))",
            "javascript:alert(1)",
            "#fff; background: red",
            "#fff } body { display: none",
            "@import url('evil.css')",
        ):
            with self.assertRaises(RpcError) as ei2:
                validate_theme_tokens({"--primary": unsafe})
            self.assertEqual(ei2.exception.code, INVALID_PARAMS)

    def test_theme_registry_load_list_get_and_override(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            plugin_dir = Path(td)
            (plugin_dir / "themes").mkdir()
            (plugin_dir / "themes" / "kite-dusk.json").write_text(
                json.dumps(
                    {
                        "name": "Kite Dusk",
                        "appearance": "dark",
                        "tokens": {
                            "--primary": "#f59e0b",
                            "--background": "#121113",
                            "--surface": "#18161a",
                        },
                        "ansi": {"red": "#f87171"},
                    }
                ),
                encoding="utf-8",
            )
            (plugin_dir / "tobi-plugin.toml").write_text(
                """
[plugin]
id = "acme/kite-theme"
name = "Kite Theme"
version = "1.0.0"
plugin_api = "1"

[[capabilities.themes]]
id = "kite-dusk"
name = "Kite Dusk"
appearance = "dark"
file = "themes/kite-dusk.json"
description = "Warm dusk palette"

[[capabilities.frontend.declarative_views]]
id = "theme-tweaker"
slot = "side_panel"
title = "Tweaker"
default_pinned = true

[permissions]
theme_override = true
""",
                encoding="utf-8",
            )
            manifest = load_manifest(plugin_dir)
            self.assertIn("themes", manifest.capability_names())
            self.assertTrue(manifest.permissions.theme_override)

            reg = ThemeRegistry()
            reg.register_plugin_themes(manifest, plugin_dir)
            listed = reg.list_themes()
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["id"], "acme/kite-theme:kite-dusk")

            detail = reg.get_theme("kite-dusk")
            self.assertEqual(detail["tokens"]["--primary"], "#f59e0b")
            self.assertEqual(detail["ansi"]["red"], "#f87171")

            with self.assertRaises(RpcError) as ei:
                reg.set_override(
                    {"--primary": "#000000"},
                    plugin_id="acme/untrusted",
                    has_permission=False,
                )
            self.assertEqual(ei.exception.code, PLUGIN_PERMISSION_DENIED)

            overrides = reg.set_override(
                {"--primary": "#fbbf24"},
                plugin_id="acme/kite-theme",
                has_permission=True,
            )
            self.assertEqual(overrides["--primary"], "#fbbf24")
            self.assertEqual(reg.get_overrides(), {"--primary": "#fbbf24"})


class TestSlotRegistry(unittest.TestCase):
    def test_slot_normalization_core_protection_and_conflicts(self) -> None:
        self.assertEqual(normalize_slot_path("composer_companion"), "conversation.composer.above")
        self.assertEqual(normalize_slot_path("status_hud"), "status_bar.right")

        with self.assertRaises(RpcError) as ei:
            parse_manifest(
                {
                    "plugin": {"id": "acme/bad", "version": "1.0.0"},
                    "capabilities": {
                        "frontend": {
                            "declarative_views": [{"id": "hijack", "slot": "core.approval_modal"}]
                        }
                    },
                }
            )
        self.assertEqual(ei.exception.code, PLUGIN_PERMISSION_DENIED)

        reg = SlotRegistry()
        with self.assertRaises(RpcError) as ei2:
            reg.register_entry(
                plugin_id="acme/bad",
                view_id="hijack",
                slot="core.secrets_input",
            )
        self.assertEqual(ei2.exception.code, PLUGIN_PERMISSION_DENIED)

        # Cross-plugin ext.* slot is rejected
        with self.assertRaises(RpcError) as ei3:
            reg.register_entry(
                plugin_id="acme/one",
                view_id="v",
                slot="ext.acme.other.panel",
            )
        self.assertEqual(ei3.exception.code, PLUGIN_PERMISSION_DENIED)

        # List ordering
        reg.register_entry(plugin_id="acme/b", view_id="v2", slot="side_panel", order=200)
        reg.register_entry(plugin_id="acme/a", view_id="v1", slot="workbench.side_panel", order=50)
        listed = reg.list_entries(slot="side_panel")
        self.assertEqual(len(listed["entries"]), 2)
        self.assertEqual(listed["entries"][0]["plugin_id"], "acme/a")
        self.assertEqual(listed["entries"][0]["canonical_slot"], "workbench.side_panel")

        # Keyed conflict detection + deterministic override
        reg.register_entry(
            plugin_id="acme/first",
            view_id="card1",
            slot="conversation.tool_call",
            slot_mode="keyed",
            slot_key="golden_echo",
        )
        reg.register_entry(
            plugin_id="acme/second",
            view_id="card2",
            slot="conversation.tool_call",
            slot_mode="keyed",
            slot_key="golden_echo",
        )
        keyed_res = reg.list_entries(slot="conversation.tool_call", slot_key="golden_echo")
        self.assertEqual(len(keyed_res["entries"]), 1)
        self.assertEqual(keyed_res["entries"][0]["plugin_id"], "acme/first")
        self.assertEqual(len(keyed_res["conflicts"]), 1)
        self.assertEqual(keyed_res["conflicts"][0]["suppressed"][0]["plugin_id"], "acme/second")

        reg.set_winner_overrides({"conversation.tool_call:golden_echo": "acme/second:card2"})
        overridden = reg.list_entries(slot="conversation.tool_call", slot_key="golden_echo")
        self.assertEqual(overridden["entries"][0]["plugin_id"], "acme/second")
        self.assertEqual(overridden["conflicts"][0]["winner"]["plugin_id"], "acme/second")


class TestSecretsAndScrubber(unittest.TestCase):
    def test_scrub_host_env(self) -> None:
        raw = {
            "PATH": "/usr/bin",
            "OPENAI_API_KEY": "sk-openai",
            "ANTHROPIC_API_KEY": "sk-ant",
            "GEMINI_API_KEY": "gem-123",
            "AWS_ACCESS_KEY_ID": "AKIA...",
            "AWS_SECRET_ACCESS_KEY": "secret",
            "GITHUB_TOKEN": "ghp_123",
            "CUSTOM_ALLOWLISTED": "keep",
        }
        cleaned = scrub_host_env(raw)
        self.assertIn("PATH", cleaned)
        self.assertIn("CUSTOM_ALLOWLISTED", cleaned)
        for blocked in (
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
            "GEMINI_API_KEY",
            "AWS_ACCESS_KEY_ID",
            "AWS_SECRET_ACCESS_KEY",
            "GITHUB_TOKEN",
        ):
            self.assertNotIn(blocked, cleaned)

    def test_secret_store_preserves_providers_and_is_write_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            creds = Path(td) / "credentials.json"
            creds.write_text(json.dumps({"providers": {"openai": "sk-user"}}), encoding="utf-8")
            store = PluginSecretStore(creds_path=creds)

            with self.assertRaises(RpcError) as ei:
                store.set_secrets(
                    "acme/devbox",
                    {"UNDECLARED": "val"},
                    declared_keys=["ACME_KEY"],
                )
            self.assertEqual(ei.exception.code, PLUGIN_PERMISSION_DENIED)

            updated = store.set_secrets(
                "acme/devbox",
                {"ACME_KEY": "top-secret"},
                declared_keys=["ACME_KEY"],
            )
            self.assertEqual(updated, ["ACME_KEY"])

            # Existing providers key is preserved.
            saved = json.loads(creds.read_text(encoding="utf-8"))
            self.assertEqual(saved["providers"]["openai"], "sk-user")
            self.assertEqual(saved["plugins"]["acme/devbox"]["ACME_KEY"], "top-secret")

            status = store.status(
                "acme/devbox",
                {"ACME_KEY": {"required": True, "title": "Acme Key"}},
            )
            self.assertNotIn("top-secret", json.dumps(status))
            self.assertEqual(
                status["keys"],
                [{"key": "ACME_KEY", "configured": True, "required": True, "title": "Acme Key"}],
            )

            allowlisted = store.get_allowlisted_secrets("acme/devbox", ["ACME_KEY"])
            self.assertEqual(allowlisted, {"ACME_KEY": "top-secret"})

            store.delete_secrets("acme/devbox", ["ACME_KEY"])
            self.assertEqual(store.get_allowlisted_secrets("acme/devbox", ["ACME_KEY"]), {})


class TestPluginEnvManager(unittest.TestCase):
    def test_zero_dep_fast_path_skips_subprocess(self) -> None:
        called: list[list[str]] = []

        def fake_runner(argv: list[str], **kwargs) -> SimpleNamespace:
            called.append(argv)
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as td:
            mgr = PluginEnvManager(env_dir=Path(td) / "plugin-env", runner=fake_runner)
            res = mgr.check_and_install("acme/pure", ["tobi-plugin-sdk>=1.0,<2.0"])
            self.assertTrue(res.fast_path)
            self.assertEqual(called, [])

    def test_conflict_guard_rejects_pin_and_resolver_conflicts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env_dir = Path(td) / "plugin-env"
            py_path = (
                env_dir / "Scripts" / "python.exe"
                if sys.platform == "win32"
                else env_dir / "bin" / "python"
            )
            py_path.parent.mkdir(parents=True, exist_ok=True)
            py_path.write_text("", encoding="utf-8")

            def failing_runner(argv: list[str], **kwargs) -> SimpleNamespace:
                return SimpleNamespace(
                    returncode=1,
                    stdout="",
                    stderr="Cannot install httpx==0.28.0 because these package versions have conflicting dependencies.",
                )

            mgr = PluginEnvManager(env_dir=env_dir, runner=failing_runner)

            # Local pin clash check
            with self.assertRaises(RpcError) as ei:
                mgr.check_and_install(
                    "acme/p2",
                    ["httpx==0.28.0"],
                    active_constraints={"acme/p1": ["httpx==0.27.0"]},
                )
            self.assertEqual(ei.exception.code, -32011)
            self.assertIn("httpx", str(ei.exception))

            # Dry-run pip/uv resolver failure check
            with self.assertRaises(RpcError) as ei2:
                mgr.check_and_install(
                    "acme/p2",
                    ["httpx>=0.28"],
                    active_constraints={"acme/p1": ["httpx<0.28"]},
                )
            self.assertEqual(ei2.exception.code, -32011)
            self.assertIn("conflicting dependencies", str(ei2.exception))

    def test_dry_run_then_install(self) -> None:
        cmds: list[list[str]] = []

        def ok_runner(argv: list[str], **kwargs) -> SimpleNamespace:
            cmds.append(argv)
            return SimpleNamespace(returncode=0, stdout="ok", stderr="")

        with tempfile.TemporaryDirectory() as td:
            env_dir = Path(td) / "plugin-env"
            py_path = (
                env_dir / "Scripts" / "python.exe"
                if sys.platform == "win32"
                else env_dir / "bin" / "python"
            )
            py_path.parent.mkdir(parents=True, exist_ok=True)
            py_path.write_text("", encoding="utf-8")

            mgr = PluginEnvManager(env_dir=env_dir, runner=ok_runner)
            res = mgr.check_and_install("acme/net", ["httpx>=0.27"])
            self.assertFalse(res.fast_path)
            self.assertEqual(len(cmds), 2)
            self.assertIn("--dry-run", cmds[0])
            self.assertNotIn("--dry-run", cmds[1])


class TestPluginHostSupervisor(unittest.IsolatedAsyncioTestCase):
    async def test_supervisor_real_subprocess_lifecycle_scrubbing_reload_and_crash_recovery(
        self,
    ) -> None:
        stream_chunks: list[dict] = []
        ui_updates: list[dict] = []
        logs: list[dict] = []
        triggers: list[dict] = []
        crashes: list[int | None] = []

        async def read_thread(plugin_id: str, thread_id: str) -> dict:
            return {"thread_id": thread_id, "title": "SuperThread", "requested_by": plugin_id}

        # Inject sensitive env var in parent to verify scrubbing in child process.
        old_openai = os.environ.get("OPENAI_API_KEY")
        os.environ["OPENAI_API_KEY"] = "sk-should-be-scrubbed"

        sup = PluginHostSupervisor(
            heartbeat_interval_s=0.0,
            base_backoff_s=0.05,
            max_backoff_s=0.2,
            on_stream_chunk=stream_chunks.append,
            on_ui_updated=ui_updates.append,
            on_log=logs.append,
            on_thread_read=read_thread,
            on_trigger_event=triggers.append,
            on_crash=crashes.append,
        )
        try:
            with tempfile.TemporaryDirectory() as td:
                plugin_dir = Path(td)
                (plugin_dir / "tobi-plugin.toml").write_text(
                    """
[plugin]
id = "acme/sup-test"
name = "Sup Test"
version = "1.0.0"
plugin_api = "1"

[capabilities.backend]
entry = "sup_plugin:app"

[capabilities.sandbox]
entry = "sup_plugin:SupBackend"
backend_id = "sup-sb"
kind = "remote_cloud"
fs_mode = "proxied"

[[capabilities.triggers]]
event_type = "sup.ping_event"
title = "Sup Ping Event"

[[capabilities.sinks]]
sink_id = "sup-sink"
title = "Sup Sink"

[[capabilities.mentions]]
prefix = "sup"
title = "Sup Mentions"
description = "Search sup items"

[permissions]
rpc_read_thread = true

[secrets.ACME_TOKEN]
title = "Acme Token"
required = true
""",
                    encoding="utf-8",
                )
                (plugin_dir / "sup_plugin.py").write_text(
                    """
import os
from tobi_plugin_sdk import (
    CheckpointRef,
    ExecRequest,
    ExecResult,
    FsEntry,
    FsStat,
    GitDiff,
    GitStatus,
    PluginApp,
    PluginUiTree,
    SandboxBackend,
    SandboxSession,
    SessionCreateRequest,
    ToolContext,
    ToolResult,
    stack,
    text,
)

app = PluginApp("acme/sup-test")

@app.tool("env_check", "Check scrubbed env and secrets")
async def env_check(ctx: ToolContext, args: dict) -> ToolResult:
    await ctx.host.emit_stream_chunk("chunk-1", call_id=ctx.call_id)
    await ctx.host.emit_trigger("sup.ping_event", {"ok": True}, dedup_key="sup-dk")
    meta = await ctx.host.read_thread(ctx.thread_id)
    return ToolResult(
        ok=True,
        output=f"openai={os.environ.get('OPENAI_API_KEY', 'SCRUBBED')};secret={ctx.get_secret('ACME_TOKEN')};thread={meta.get('title')}",
    )

@app.sink("sup-sink", title="Sup Sink")
async def sup_sink(ctx, payload) -> dict:
    return {"ok": True, "message": f"sink:{payload.run_id}:{ctx.config.get('dest')}"}

@app.mention_provider("sup", title="Sup Mentions")
async def sup_mention_search(ctx, query: str) -> list[dict]:
    return [{"id": "item-1", "label": f"Sup {query}", "description": "Match"}]

@sup_mention_search.on_resolve
async def sup_mention_resolve(ctx, item_id: str) -> dict:
    return {"id": item_id, "label": "Sup Item 1", "text": f"resolved:{item_id}"}

@app.rpc("ping")
async def rpc_ping(ctx, params: dict) -> dict:
    return {"ok": True, "val": params.get("v")}

@app.view("status", slot="inspector_tab")
class StatusView:
    async def render(self, ctx) -> PluginUiTree:
        return PluginUiTree(root=stack(text("sup-ui-ok")))

    async def on_action(self, ctx, action) -> PluginUiTree:
        tree = PluginUiTree(root=stack(text(f"updated:{action.action_id}")))
        await ctx.host.notify_ui_updated("status", tree)
        return tree

class SupSession(SandboxSession):
    def __init__(self, sid: str) -> None:
        self.session_id = sid

    async def exec(self, req: ExecRequest) -> ExecResult:
        return ExecResult(exit_code=0, stdout=f"exec:{req.command}")

    async def fs_list(self, path: str = ".") -> list[FsEntry]:
        return [FsEntry(name="f.txt", path="f.txt")]

    async def fs_stat(self, path: str) -> FsStat:
        return FsStat(path=path, exists=True)

    async def fs_read(self, path: str, *, binary: bool = False) -> bytes | str:
        return "contents"

    async def fs_write(self, path: str, content: bytes | str) -> None:
        return None

    async def fs_delete(self, path: str) -> bool:
        return True

    async def git_status(self) -> GitStatus:
        return GitStatus(branch="main", clean=True)

    async def git_diff(self, *, staged: bool = False, path: str | None = None, base: str | None = None) -> GitDiff:
        return GitDiff(diff="")

    async def checkpoint_create(self, turn_id: str) -> CheckpointRef:
        return CheckpointRef(checkpoint_id="cp-1", turn_id=turn_id, strategy="native")

    async def checkpoint_restore(self, checkpoint_id: str) -> bool:
        return True

class SupBackend(SandboxBackend):
    backend_id = "sup-sb"
    kind = "remote_cloud"
    fs_mode = "proxied"

    async def create_session(self, req: SessionCreateRequest) -> SandboxSession:
        return SupSession(f"s-{req.thread_id}")
""",
                    encoding="utf-8",
                )

                init = await sup.start()
                self.assertEqual(init["plugin_api"], "1")
                first_pid = sup.health()["pid"]

                manifest = load_manifest(plugin_dir)
                self.assertIn("triggers", manifest.capability_names())
                self.assertIn("sinks", manifest.capability_names())
                self.assertIn("mentions", manifest.capability_names())
                spec = PluginLoadSpec.from_manifest(
                    manifest,
                    plugin_dir,
                    secrets={"ACME_TOKEN": "tok-xyz"},
                )
                loaded = await sup.load_plugin(spec)
                self.assertTrue(loaded["loaded"])
                self.assertEqual(len(sup.list_tools()), 1)
                self.assertEqual(len(sup.list_views("inspector_tab")), 1)
                self.assertEqual(len(sup.list_sandbox_backends()), 1)
                self.assertEqual(len(sup.list_triggers()), 1)
                self.assertEqual(len(sup.list_sinks()), 1)
                self.assertEqual(len(sup.list_mention_providers()), 1)
                self.assertEqual(sup.list_mention_providers()[0]["prefix"], "sup")

                res = await sup.invoke_tool(
                    "acme/sup-test",
                    "env_check",
                    {},
                    thread_id="t-42",
                    call_id="c-1",
                )
                self.assertEqual(
                    res["output"],
                    "openai=SCRUBBED;secret=tok-xyz;thread=SuperThread",
                )
                self.assertTrue(any(c.get("chunk") == "chunk-1" for c in stream_chunks))
                await asyncio.sleep(0.05)
                self.assertTrue(any(t.get("event_type") == "sup.ping_event" for t in triggers))

                sink_res = await sup.invoke_sink(
                    "acme/sup-test",
                    "sup-sink",
                    {"run_id": "run-77", "status": "needs_review"},
                    config={"dest": "slack"},
                )
                self.assertTrue(sink_res["ok"])
                self.assertEqual(sink_res["message"], "sink:run-77:slack")

                m_items = await sup.search_mentions("acme/sup-test", "sup", "hello")
                self.assertEqual(len(m_items), 1)
                self.assertEqual(m_items[0]["id"], "item-1")
                m_resolved = await sup.resolve_mention("acme/sup-test", "sup", "item-1")
                self.assertEqual(m_resolved["text"], "resolved:item-1")

                rpc_res = await sup.invoke_rpc("ext.acme.sup-test.ping", {"v": 99})
                self.assertEqual(rpc_res, {"ok": True, "val": 99})

                act_res = await sup.ui_action("acme/sup-test", "status", "refresh")
                self.assertEqual(
                    act_res["tree"]["root"]["children"][0]["props"]["text"],
                    "updated:refresh",
                )
                await asyncio.sleep(0.05)
                self.assertTrue(len(ui_updates) >= 1)

                # Sandbox session + exec + fs + fallback error check
                sb_info = await sup.sandbox_session_create("sup-sb", thread_id="t-42")
                self.assertEqual(sb_info["session_id"], "s-t-42")
                exec_res = await sup.sandbox_exec_start("s-t-42", {"command": "pwd"})
                self.assertEqual(exec_res["stdout"], "exec:pwd")
                self.assertEqual(await sup.sandbox_fs_read("s-t-42", "f.txt"), "contents")

                # Clean reload spawns fresh process
                rel = await sup.reload()
                self.assertEqual(rel["generation"], 2)
                self.assertNotEqual(sup.health()["pid"], first_pid)
                self.assertTrue(sup.is_running)

                # Crash recovery: kill the child process and confirm supervisor restarts + reloads
                crashed_pid = sup.health()["pid"]
                assert sup._proc is not None
                sup._proc.kill()
                for _ in range(40):
                    await asyncio.sleep(0.05)
                    if sup.is_running and sup.health()["pid"] != crashed_pid:
                        break
                self.assertTrue(sup.is_running)
                self.assertNotEqual(sup.health()["pid"], crashed_pid)
                self.assertGreaterEqual(sup.health()["restart_count"], 1)
                self.assertGreaterEqual(len(crashes), 1)
                post_crash = await sup.invoke_rpc("ext.acme.sup-test.ping", {"v": 123})
                self.assertEqual(post_crash, {"ok": True, "val": 123})
        finally:
            await sup.stop()
            if old_openai is None:
                os.environ.pop("OPENAI_API_KEY", None)
            else:
                os.environ["OPENAI_API_KEY"] = old_openai


if __name__ == "__main__":
    unittest.main()
