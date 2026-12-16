"""Unit and protocol tests for ``tobi-plugin-sdk``."""

from __future__ import annotations

import ast
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

SDK_SRC = Path(__file__).resolve().parents[1] / "src"
if str(SDK_SRC) not in sys.path:
    sys.path.insert(0, str(SDK_SRC))

from tobi_plugin_sdk import (  # noqa: E402
    CLOSED_UI_NODE_TYPES,
    PLUGIN_API_VERSION,
    ActivityEvent,
    CheckpointRef,
    ExecRequest,
    FsEntry,
    GitStatus,
    MentionContent,
    MentionContext,
    MentionItem,
    PluginApp,
    PluginManifest,
    PluginUiTree,
    RunDeliveryPayload,
    SandboxCapabilities,
    SinkContext,
    SinkResult,
    ToolContext,
    ToolResult,
    UiActionEvent,
    UiActionResponse,
    UiNode,
    ViewContext,
    button,
    card,
    key_value,
    load_manifest_file,
    normalize_slot_path,
    stack,
    text,
)
from tobi_plugin_sdk.protocol import (  # noqa: E402
    METHOD_NOT_FOUND,
    PLUGIN_PERMISSION_DENIED,
    InitializeParams,
    LoadPluginParams,
)
from tobi_plugin_sdk.runner import PluginHostWorker  # noqa: E402


class TestSdkIsolationAndModels(unittest.TestCase):
    def test_zero_harness_or_core_imports_in_sdk_source(self) -> None:
        forbidden = {"tobi_harness", "tobi_core"}
        for py_file in SDK_SRC.rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertNotIn(top, forbidden, f"Forbidden import in {py_file}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    self.assertNotIn(top, forbidden, f"Forbidden from-import in {py_file}")

    def test_extra_ignore_forward_compatibility(self) -> None:
        m = PluginManifest.model_validate(
            {
                "plugin": {"id": "acme/demo", "version": "1.0.0", "future_field": 123},
                "permissions": {"fs_read": True, "future_perm": True},
                "future_top_level": {"nested": "ignored"},
            }
        )
        self.assertEqual(m.plugin_id, "acme/demo")
        self.assertEqual(m.plugin.plugin_api, PLUGIN_API_VERSION)

        res = ToolResult.model_validate({"ok": True, "output": "hi", "v2_telemetry": 42})
        self.assertTrue(res.ok)
        self.assertEqual(res.output, "hi")

        exec_req = ExecRequest.model_validate({"command": "echo ok", "future_flag": True})
        self.assertEqual(exec_req.command, "echo ok")

        caps = SandboxCapabilities.model_validate({"backend_id": "demo", "future_cap": True})
        self.assertEqual(caps.backend_id, "demo")

        init = InitializeParams.model_validate({"plugin_api": "1", "unknown_v2": "abc"})
        self.assertEqual(init.plugin_api, "1")

        lp = LoadPluginParams.model_validate(
            {"plugin_id": "a/b", "plugin_dir": ".", "extra_param": [1, 2]}
        )
        self.assertEqual(lp.plugin_id, "a/b")

        entry = FsEntry.model_validate({"name": "a.py", "path": "a.py", "inode": 99})
        self.assertEqual(entry.name, "a.py")

        gs = GitStatus.model_validate({"branch": "main", "ahead": 3})
        self.assertEqual(gs.branch, "main")

        cp = CheckpointRef.model_validate({"checkpoint_id": "cp1", "size_bytes": 100})
        self.assertEqual(cp.checkpoint_id, "cp1")

    def test_closed_ui_primitives_reject_unknown_types(self) -> None:
        self.assertEqual(len(CLOSED_UI_NODE_TYPES), 19)
        tree = PluginUiTree(
            view_id="status",
            root=stack(
                card(
                    key_value({"status": "ready"}),
                    text("hello"),
                    button("refresh", "Refresh"),
                    title="Demo",
                )
            ),
        )
        self.assertEqual(tree.schema_version, "1")
        with self.assertRaises(ValidationError):
            UiNode.model_validate({"type": "custom_html_tag", "props": {}})

    def test_load_manifest_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "tobi-plugin.toml"
            p.write_text(
                """
[plugin]
id = "acme/sample"
name = "Sample"
version = "0.1.0"
plugin_api = "1"

[permissions]
rpc_read_thread = true
""",
                encoding="utf-8",
            )
            m = load_manifest_file(td)
            self.assertEqual(m.plugin_id, "acme/sample")
            self.assertTrue(m.permissions.rpc_read_thread)

    def test_phase2_themes_expanded_slots_and_activity_event(self) -> None:
        m = PluginManifest.model_validate(
            {
                "plugin": {"id": "acme/studio", "version": "1.0.0", "plugin_api": "1"},
                "capabilities": {
                    "themes": [
                        {
                            "id": "kite-night",
                            "name": "Kite Night",
                            "appearance": "dark",
                            "file": "themes/kite-night.json",
                            "description": "Warm dark palette",
                        }
                    ],
                    "frontend": {
                        "declarative_views": [
                            {
                                "id": "activity-rail",
                                "slot": "side_panel",
                                "title": "Activity",
                                "default_pinned": True,
                            },
                            {
                                "id": "studio-settings",
                                "slot": "settings_section",
                                "title": "Appearance Studio",
                                "settings_group": "appearance",
                            },
                        ],
                        "webview_slots": [
                            {
                                "id": "kite-pet",
                                "slot": "composer_companion",
                                "title": "Kite",
                                "assets_dir": "ui_dist",
                            },
                            {
                                "id": "kite-float",
                                "slot": "floating_widget",
                                "title": "Kite Float",
                                "assets_dir": "ui_dist",
                            },
                            {
                                "id": "kite-win",
                                "slot": "companion_window",
                                "title": "Kite Window",
                                "assets_dir": "ui_dist",
                            },
                        ],
                    },
                },
                "permissions": {"theme_override": True},
            }
        )
        self.assertEqual(len(m.capabilities.themes), 1)
        self.assertEqual(m.capabilities.themes[0].appearance, "dark")
        self.assertTrue(m.permissions.theme_override)
        assert m.capabilities.frontend is not None
        self.assertTrue(m.capabilities.frontend.declarative_views[0].default_pinned)
        self.assertEqual(m.capabilities.frontend.declarative_views[1].settings_group, "appearance")

        ev = ActivityEvent.model_validate(
            {
                "agent_state": "running_tool",
                "tool_kind": "edit",
                "kv_hit_rate": 0.87,
                "ttl_expired": False,
                "extra_ignored": "ok",
            }
        )
        self.assertEqual(ev.agent_state, "running_tool")
        self.assertEqual(ev.tool_kind, "edit")

        app = PluginApp("acme/studio")

        @app.view(
            "studio-panel",
            slot="side_panel",
            default_pinned=True,
            settings_group="appearance",
        )
        def render_studio(ctx: ViewContext) -> PluginUiTree:
            return PluginUiTree(root=stack(text("studio")))

        desc = app.describe()
        self.assertEqual(desc["views"][0]["slot"], "side_panel")
        self.assertTrue(desc["views"][0]["default_pinned"])

    def test_hierarchical_slot_tree_normalization_modes_and_core_protection(self) -> None:
        self.assertEqual(normalize_slot_path("side_panel"), "workbench.side_panel")
        self.assertEqual(normalize_slot_path("inspector_tab"), "inspector.tabs")
        self.assertEqual(normalize_slot_path("conversation.tool_call"), "conversation.tool_call")
        self.assertEqual(
            normalize_slot_path("ext.acme.kite.custom_dock"),
            "ext.acme.kite.custom_dock",
        )

        for core_slot in (
            "core.approval_modal",
            "core.permission_dialog",
            "core.secrets_input",
            "core.auth_prompt",
        ):
            with self.assertRaises(ValueError):
                normalize_slot_path(core_slot)

        with self.assertRaises(ValidationError):
            PluginManifest.model_validate(
                {
                    "plugin": {"id": "acme/bad", "version": "1.0.0"},
                    "capabilities": {
                        "frontend": {
                            "declarative_views": [{"id": "hijack", "slot": "core.approval_modal"}]
                        }
                    },
                }
            )

        app = PluginApp("acme/slot-demo")
        with self.assertRaises(ValueError):

            @app.view("bad", slot="core.permission_dialog")
            def bad_view(ctx: ViewContext) -> PluginUiTree:
                return PluginUiTree(root=stack(text("nope")))

        @app.view(
            "echo-card",
            slot="conversation.tool_call",
            slot_mode="keyed",
            slot_key="golden_echo",
            order=10,
        )
        def render_echo_card(ctx: ViewContext) -> PluginUiTree:
            return PluginUiTree(root=stack(text("echo")), handled=False)

        desc = app.describe()
        self.assertEqual(desc["views"][0]["slot_mode"], "keyed")
        self.assertEqual(desc["views"][0]["slot_key"], "golden_echo")
        self.assertEqual(desc["views"][0]["order"], 10)
        tree = render_echo_card(ViewContext())
        self.assertFalse(tree.handled)


class TestSdkAppAndWorker(unittest.IsolatedAsyncioTestCase):
    async def test_plugin_app_decorators_direct(self) -> None:
        app = PluginApp("acme/direct")

        @app.tool("ping", "Ping tool")
        async def ping_tool(ctx: ToolContext, args: dict) -> ToolResult:
            return ToolResult(ok=True, output=f"pong:{args.get('msg', '')}")

        @app.command("hello", "Say hello", aliases=["hi"])
        async def hello_cmd(ctx, args: str) -> str:
            return f"hello {args}"

        @app.rpc("echo")
        async def echo_rpc(ctx, params: dict) -> dict:
            return {"echo": params.get("value")}

        @app.view("panel", slot="inspector_tab")
        def render_panel(ctx: ViewContext) -> PluginUiTree:
            return PluginUiTree(root=stack(text("initial")))

        @render_panel.on_action
        async def on_panel_action(ctx: ViewContext, action: UiActionEvent) -> PluginUiTree:
            return PluginUiTree(root=stack(text(f"clicked:{action.action_id}")))

        @app.trigger("ci.failed", title="CI Failed", payload_schema={"type": "object"})
        async def on_ci_poll() -> None:
            return None

        @app.sink("webhook_notify", title="Webhook Notify")
        async def deliver_webhook(ctx: SinkContext, payload: RunDeliveryPayload) -> SinkResult:
            return SinkResult(
                ok=True,
                message=f"sent:{payload.automation_id}:{payload.status}:{ctx.config.get('channel')}",
            )

        @app.mention_provider("issues", title="Issues")
        async def search_issues(ctx: MentionContext, query: str) -> list[MentionItem]:
            return [
                MentionItem(
                    id="ISS-1",
                    label=f"Issue 1 ({query})",
                    description="Sample issue",
                    extra_v2="ignored",
                )
            ]

        @search_issues.on_resolve
        async def resolve_issue(ctx: MentionContext, item_id: str) -> MentionContent:
            return MentionContent(
                id=item_id,
                label=f"Issue {item_id}",
                text=f"Resolved body for {item_id}",
                extra_v2="ignored",
            )

        @app.mention_provider("prs", title="PRs")
        class PrMentionProvider:
            async def search(self, ctx: MentionContext, query: str) -> list[dict]:
                return [{"id": "PR-2", "label": f"PR 2 {query}"}]

            async def resolve(self, ctx: MentionContext, item_id: str) -> dict:
                return {"id": item_id, "label": "PR 2", "text": "PR diff summary"}

        tres = await app.call_tool("ping", {"msg": "x"})
        self.assertEqual(tres.output, "pong:x")

        cres = await app.call_command("hi", "world")
        self.assertEqual(cres.output, "hello world")

        rres = await app.call_rpc("echo", {"value": 42})
        self.assertEqual(rres, {"echo": 42})

        tree = await app.render_view("panel")
        self.assertEqual(tree.root.children[0].props["text"], "initial")

        act = await app.handle_view_action("panel", {"action_id": "go"})
        self.assertIsInstance(act, UiActionResponse)
        assert act.tree is not None
        self.assertEqual(act.tree.root.children[0].props["text"], "clicked:go")

        sres = await app.deliver_sink(
            "webhook_notify",
            RunDeliveryPayload(
                run_id="r1",
                automation_id="a1",
                status="needs_review",
                extra_v2="ignored",
            ),
            config={"channel": "#alerts"},
        )
        self.assertTrue(sres.ok)
        self.assertEqual(sres.message, "sent:a1:needs_review:#alerts")
        desc = app.describe()
        self.assertEqual(desc["triggers"][0]["event_type"], "ci.failed")
        self.assertEqual(desc["sinks"][0]["sink_id"], "webhook_notify")
        self.assertEqual(len(desc["mentions"]), 2)
        self.assertTrue(desc["mentions"][0]["has_resolver"])

        m_items = await app.search_mentions("issues", "bug")
        self.assertEqual(m_items[0].id, "ISS-1")
        self.assertEqual(m_items[0].prefix, "issues")
        m_content = await app.resolve_mention("issues", "ISS-1")
        self.assertEqual(m_content.text, "Resolved body for ISS-1")

        pr_items = await app.search_mentions("prs", "fix")
        self.assertEqual(pr_items[0].id, "PR-2")
        pr_content = await app.resolve_mention("prs", "PR-2")
        self.assertEqual(pr_content.text, "PR diff summary")

    async def test_worker_protocol_lifecycle_and_reverse_rpcs(self) -> None:
        sent_lines: list[dict] = []
        import json

        async def capture(line: str) -> None:
            sent_lines.append(json.loads(line))

        worker = PluginHostWorker(write_fn=capture)

        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "demo_mod.py"
            pkg.write_text(
                """
from tobi_plugin_sdk import (
    CheckpointRef,
    ExecRequest,
    ExecResult,
    FsEntry,
    FsStat,
    GitDiff,
    GitStatus,
    MentionContent,
    MentionContext,
    MentionItem,
    PluginApp,
    PluginUiTree,
    SandboxBackend,
    SandboxSession,
    SessionCreateRequest,
    ToolContext,
    ToolResult,
    UiActionEvent,
    stack,
    text,
)

app = PluginApp("acme/worker-test")

@app.tool("greet", "Greet user")
async def greet(ctx: ToolContext, args: dict) -> ToolResult:
    await ctx.host.emit_stream_chunk("working...", call_id=ctx.call_id)
    await ctx.host.log("greeted", level="info", who=args.get("who", "world"))
    await ctx.host.emit_trigger("demo.triggered", {"who": args.get("who", "world")}, dedup_key="dk-1")
    thread_meta = await ctx.host.read_thread(ctx.thread_id)
    return ToolResult(ok=True, output=f"hi {args.get('who', 'world')}:{thread_meta.get('title')}")

@app.trigger("demo.triggered", title="Demo Trigger")
def demo_trigger_decl() -> None:
    return None

@app.sink("demo-sink", title="Demo Sink")
async def demo_sink(ctx, payload) -> dict:
    return {"ok": True, "message": f"delivered:{payload.run_id}:{payload.status}:{ctx.config.get('tag')}"}

@app.mention_provider("demo", title="Demo Items")
async def search_demo_mentions(ctx, query: str) -> list[dict]:
    return [{"id": "d-1", "label": f"Demo {query}"}]

@search_demo_mentions.on_resolve
async def resolve_demo_mention(ctx, item_id: str) -> dict:
    return {"id": item_id, "label": f"Demo {item_id}", "text": f"content:{item_id}"}

@app.command("stat", "Status")
async def stat_cmd(ctx, args: str) -> str:
    return f"secret={ctx.get_secret('API_KEY')} setting={ctx.get_setting('mode')}"

@app.rpc("info")
async def info_rpc(ctx, params: dict) -> dict:
    return {"plugin": ctx.plugin_id, "q": params.get("q")}

@app.view("v1", slot="inspector_tab")
class V1:
    async def render(self, ctx) -> PluginUiTree:
        return PluginUiTree(root=stack(text("v1-ready")))

    async def on_action(self, ctx, action: UiActionEvent) -> PluginUiTree:
        t = PluginUiTree(root=stack(text(f"act:{action.action_id}")))
        await ctx.host.notify_ui_updated("v1", t, thread_id=ctx.thread_id)
        return t

class MinimalSession(SandboxSession):
    def __init__(self, session_id: str) -> None:
        self.session_id = session_id

    async def exec(self, req: ExecRequest) -> ExecResult:
        return ExecResult(exit_code=0, stdout=f"ran:{req.command}")

    async def fs_list(self, path: str = ".") -> list[FsEntry]:
        return [FsEntry(name="a.txt", path="a.txt")]

    async def fs_stat(self, path: str) -> FsStat:
        return FsStat(path=path, exists=True, size=5)

    async def fs_read(self, path: str, *, binary: bool = False) -> bytes | str:
        return b"hello" if binary else "hello"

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

@app.sandbox_backend("minimal-sb")
class MinimalBackend(SandboxBackend):
    kind = "remote_cloud"
    fs_mode = "proxied"

    async def create_session(self, req: SessionCreateRequest) -> SandboxSession:
        return MinimalSession(f"sess-{req.thread_id}")
""",
                encoding="utf-8",
            )

            init_resp = await worker.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "host.initialize",
                    "params": {"plugin_api": "1"},
                }
            )
            self.assertEqual(init_resp["result"]["plugin_api"], "1")

            load_resp = await worker.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "host.load_plugin",
                    "params": {
                        "plugin_id": "acme/worker-test",
                        "plugin_dir": td,
                        "entry": "demo_mod:app",
                        "settings": {"mode": "fast"},
                        "secrets": {"API_KEY": "s3cr3t"},
                        "permissions": {"rpc_read_thread": True},
                    },
                }
            )
            self.assertIn("result", load_resp, f"Unexpected load_resp: {load_resp}")
            self.assertTrue(load_resp["result"]["loaded"])
            self.assertEqual(load_resp["result"]["tools"][0]["name"], "greet")

            # Run tool.invoke concurrently and respond to reverse host.thread.read
            tool_task = asyncio.create_task(
                worker.handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tool.invoke",
                        "params": {
                            "plugin_id": "acme/worker-test",
                            "tool_name": "greet",
                            "args": {"who": "tobi"},
                            "thread_id": "t1",
                            "call_id": "c1",
                        },
                    }
                )
            )
            while not any(m.get("method") == "host.thread.read" for m in sent_lines):
                await asyncio.sleep(0.01)
            rev_req = next(m for m in sent_lines if m.get("method") == "host.thread.read")
            await worker.handle_message(
                {"jsonrpc": "2.0", "id": rev_req["id"], "result": {"title": "DemoThread"}}
            )
            tool_resp = await tool_task
            self.assertEqual(tool_resp["result"]["output"], "hi tobi:DemoThread")
            self.assertTrue(any(m.get("method") == "stream.chunk" for m in sent_lines))
            self.assertTrue(any(m.get("method") == "log.emit" for m in sent_lines))
            trig_msgs = [m for m in sent_lines if m.get("method") == "automation.trigger_event"]
            self.assertEqual(len(trig_msgs), 1)
            self.assertEqual(trig_msgs[0]["params"]["event_type"], "demo.triggered")
            self.assertEqual(trig_msgs[0]["params"]["dedup_key"], "dk-1")

            sink_resp = await worker.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 99,
                    "method": "sink.deliver",
                    "params": {
                        "plugin_id": "acme/worker-test",
                        "sink_id": "demo-sink",
                        "payload": {"run_id": "run-1", "status": "clean"},
                        "config": {"tag": "nightly"},
                    },
                }
            )
            self.assertEqual(sink_resp["result"]["message"], "delivered:run-1:clean:nightly")

            m_search = await worker.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 100,
                    "method": "mention.search",
                    "params": {"plugin_id": "acme/worker-test", "prefix": "demo", "query": "foo"},
                }
            )
            self.assertEqual(m_search["result"]["items"][0]["id"], "d-1")
            self.assertEqual(m_search["result"]["items"][0]["prefix"], "demo")

            m_resolve = await worker.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 101,
                    "method": "mention.resolve",
                    "params": {"plugin_id": "acme/worker-test", "prefix": "demo", "item_id": "d-1"},
                }
            )
            self.assertEqual(m_resolve["result"]["text"], "content:d-1")

            cmd_resp = await worker.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "command.invoke",
                    "params": {"plugin_id": "acme/worker-test", "command": "stat"},
                }
            )
            self.assertEqual(cmd_resp["result"]["output"], "secret=s3cr3t setting=fast")

            rpc_resp = await worker.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "rpc.invoke",
                    "params": {"method": "ext.acme.worker-test.info", "params": {"q": 7}},
                }
            )
            self.assertEqual(rpc_resp["result"], {"plugin": "acme/worker-test", "q": 7})

            ui_resp = await worker.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "ui.action",
                    "params": {
                        "plugin_id": "acme/worker-test",
                        "view_id": "v1",
                        "action_id": "btn",
                        "thread_id": "t1",
                    },
                }
            )
            self.assertEqual(
                ui_resp["result"]["tree"]["root"]["children"][0]["props"]["text"], "act:btn"
            )
            self.assertTrue(any(m.get("method") == "ui.updated" for m in sent_lines))

            # Sandbox lifecycle + omitted grep fallback signal
            sb_create = await worker.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "sandbox.session.create",
                    "params": {"backend_id": "minimal-sb", "thread_id": "t1"},
                }
            )
            self.assertEqual(sb_create["result"]["session_id"], "sess-t1")
            self.assertFalse(sb_create["result"]["supports_grep"])
            self.assertFalse(sb_create["result"]["supports_glob"])
            self.assertFalse(sb_create["result"]["supports_apply_patch"])

            grep_resp = await worker.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 8,
                    "method": "sandbox.fs.grep",
                    "params": {"session_id": "sess-t1", "pattern": "foo"},
                }
            )
            self.assertEqual(grep_resp["error"]["code"], METHOD_NOT_FOUND)
            self.assertTrue(grep_resp["error"]["data"]["fallback_supported"])

            exec_resp = await worker.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 9,
                    "method": "sandbox.exec.start",
                    "params": {"session_id": "sess-t1", "command": "ls"},
                }
            )
            self.assertEqual(exec_resp["result"]["stdout"], "ran:ls")

            # Permission check for rpc_read_thread=False
            await worker.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "host.load_plugin",
                    "params": {
                        "plugin_id": "acme/no-perm",
                        "plugin_dir": td,
                        "entry": "demo_mod:app",
                        "permissions": {"rpc_read_thread": False},
                    },
                }
            )
            denied_resp = await worker.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "tool.invoke",
                    "params": {
                        "plugin_id": "acme/no-perm",
                        "tool_name": "greet",
                        "thread_id": "t1",
                    },
                }
            )
            self.assertEqual(denied_resp["error"]["code"], PLUGIN_PERMISSION_DENIED)

            await worker.handle_message({"jsonrpc": "2.0", "id": 12, "method": "host.shutdown"})


if __name__ == "__main__":
    unittest.main()
