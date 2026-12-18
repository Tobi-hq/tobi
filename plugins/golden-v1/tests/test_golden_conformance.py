"""Golden v1 Conformance Test Suite (docs/PLUGINS.md §9).

Exercises all 4 frozen v1 reference plugins:
  1. ``golden-backend`` (tools, slash commands, ext.* RPC, settings, allowlisted secrets)
  2. ``golden-sandbox`` + ``golden-sandbox-minimal`` (proxied exec, fs, apply_patch/grep/glob + fallback, git, checkpoints, suspend/resume)
  3. ``golden-ui-declarative`` (PluginUiTree v1 render, ui.action, reactive ui.updated)
  4. ``golden-ui-webview`` (zero-build static ui_dist/ + postMessage Tobi UI Bridge v1 + ext.* RPC)

Plus ``tobi_plugin_sdk`` isolation and unknown-field forward compatibility checks.
Runs cleanly under both ``python -m unittest`` and ``pytest``.
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import json
import os
import shutil
import sys
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
GOLDEN_DIR = Path(__file__).resolve().parents[1]
SDK_SRC = ROOT / "packages" / "tobi-plugin-sdk" / "src"

for _p in (
    ROOT / "packages" / "tobi-core" / "src",
    ROOT / "packages" / "tobi-harness" / "src",
    SDK_SRC,
):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tobi_core.types import SandboxBackendInfo, SandboxCapabilities  # noqa: E402
from tobi_harness.errors import (  # noqa: E402
    INVALID_PARAMS,
    METHOD_NOT_FOUND,
    PLUGIN_PERMISSION_DENIED,
    SANDBOX_SWITCH_FORBIDDEN,
    RpcError,
)
from tobi_harness.kernel import ServerKernel  # noqa: E402
from tobi_harness.plugins.host import PluginHostSupervisor, PluginLoadSpec  # noqa: E402
from tobi_harness.plugins.manifest import (  # noqa: E402
    check_plugin_api_compatibility,
    load_manifest,
    validate_settings_values,
)
from tobi_harness.plugins.manifest import (  # noqa: E402
    normalize_slot_path as harness_normalize_slot_path,
)
from tobi_harness.plugins.slots import SlotRegistry  # noqa: E402
from tobi_harness.plugins.themes import (  # noqa: E402
    ALLOWED_THEME_TOKENS,
    validate_theme_tokens,
)
from tobi_harness.sandbox.session import (  # noqa: E402
    ProxiedSandboxBackend,
    SandboxBackendRegistry,
)
from tobi_harness.stores.archive_store import ArchiveStore  # noqa: E402
from tobi_harness.stores.session_store import SessionStore  # noqa: E402
from tobi_harness.transport.http_ws import HttpWsServer, build_plugin_ui_csp  # noqa: E402
from tobi_plugin_sdk import (  # noqa: E402
    CLOSED_UI_NODE_TYPES,
    PLUGIN_API_VERSION,
    ActivityEvent,
    CheckpointRef,
    ExecRequest,
    ExecResult,
    FsEntry,
    GitStatus,
    PluginManifest,
    PluginUiTree,
    RunDeliveryPayload,
    UiNode,
    normalize_slot_path,
)
from tobi_plugin_sdk.protocol import InitializeParams, LoadPluginParams  # noqa: E402

PLUGIN_DIRS = {
    "backend": GOLDEN_DIR / "golden-backend",
    "sandbox": GOLDEN_DIR / "golden-sandbox",
    "sandbox_minimal": GOLDEN_DIR / "golden-sandbox" / "minimal",
    "ui_declarative": GOLDEN_DIR / "golden-ui-declarative",
    "ui_webview": GOLDEN_DIR / "golden-ui-webview",
    "theme_kite_night": GOLDEN_DIR / "golden-theme-kite-night",
    "pet_tobi_kite": GOLDEN_DIR / "golden-pet-tobi-kite",
    "automation_hook": GOLDEN_DIR / "golden-automation-hook",
}


def _make_scratch_dir(prefix: str) -> Path:
    base = ROOT / ".pytest_work"
    os.makedirs(base, exist_ok=True)
    d = base / f"{prefix}_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    os.makedirs(d, exist_ok=True)
    return d


def _collect_ui_node_types(node: dict[str, Any]) -> set[str]:
    types = {str(node["type"])}
    for child in node.get("children") or []:
        types |= _collect_ui_node_types(child)
    return types


class TestSdkIsolationAndForwardCompat(unittest.TestCase):
    def test_sdk_has_zero_harness_or_core_imports(self) -> None:
        forbidden = {"tobi_harness", "tobi_core"}
        for py_file in SDK_SRC.rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name.split(".")[0], forbidden)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn(node.module.split(".")[0], forbidden)

    def test_unknown_field_forward_compatibility(self) -> None:
        manifest = PluginManifest.model_validate(
            {
                "plugin": {"id": "tobi-golden/future-check", "version": "1.0.0", "future_v2": 99},
                "permissions": {"rpc_read_thread": True, "future_perm": True},
                "future_section": {"nested": [1, 2, 3]},
            }
        )
        self.assertEqual(manifest.plugin_id, "tobi-golden/future-check")
        self.assertEqual(manifest.plugin.plugin_api, PLUGIN_API_VERSION)

        tree = PluginUiTree.model_validate(
            {
                "schema_version": "1",
                "view_id": "v1",
                "future_layout": "grid",
                "root": {"type": "text", "props": {"text": "ok"}, "future_attr": True},
            }
        )
        self.assertEqual(tree.root.type, "text")
        self.assertIsInstance(UiNode.model_validate({"type": "badge", "x_future": 1}), UiNode)
        self.assertEqual(
            ExecRequest.model_validate({"command": "echo hi", "x_future": 1}).command, "echo hi"
        )
        self.assertEqual(ExecResult.model_validate({"exit_code": 0, "x_future": 1}).exit_code, 0)
        self.assertEqual(
            FsEntry.model_validate({"name": "a.py", "path": "a.py", "x": 1}).name, "a.py"
        )
        self.assertEqual(GitStatus.model_validate({"branch": "main", "x": 1}).branch, "main")
        self.assertEqual(
            CheckpointRef.model_validate({"checkpoint_id": "cp1", "x": 1}).checkpoint_id, "cp1"
        )
        self.assertEqual(
            InitializeParams.model_validate({"plugin_api": "1", "x": 1}).plugin_api, "1"
        )
        self.assertEqual(
            LoadPluginParams.model_validate(
                {"plugin_id": "a/b", "plugin_dir": ".", "x": 1}
            ).plugin_id,
            "a/b",
        )

    def test_all_golden_manifests_valid_and_compatible(self) -> None:
        for key, pdir in PLUGIN_DIRS.items():
            manifest = load_manifest(pdir)
            check_plugin_api_compatibility(manifest)
            self.assertEqual(manifest.plugin.plugin_api, "1", msg=key)
            self.assertEqual(manifest.plugin.tier, "stable", msg=key)
            self.assertEqual(manifest.plugin.license, "Apache-2.0", msg=key)


class TestGoldenPluginsViaHostSupervisor(unittest.TestCase):
    def test_golden_backend_tools_commands_rpcs_settings_secrets(self) -> None:
        async def _run() -> None:
            chunks: list[dict[str, Any]] = []
            prev_openai = os.environ.get("OPENAI_API_KEY")
            os.environ["OPENAI_API_KEY"] = "sk-should-be-scrubbed"

            async def _on_chunk(p: dict[str, Any]) -> None:
                chunks.append(p)

            async def _on_thread_read(pid: str, tid: str) -> dict[str, Any]:
                return {"plugin_id": pid, "thread_id": tid, "title": "Golden Thread"}

            sup = PluginHostSupervisor(
                on_stream_chunk=_on_chunk,
                on_thread_read=_on_thread_read,
            )
            try:
                manifest = load_manifest(PLUGIN_DIRS["backend"])
                settings = validate_settings_values(manifest, {"greeting": "ahoy", "max_repeat": 2})
                secret_val = "golden-secret-xyz"
                spec = PluginLoadSpec.from_manifest(
                    manifest,
                    PLUGIN_DIRS["backend"],
                    settings=settings,
                    secrets={"GOLDEN_API_TOKEN": secret_val},
                )
                meta = await sup.load_plugin(spec)
                self.assertTrue(meta["loaded"])

                # @app.tool + settings + stream.chunk + clamping max_repeat=2
                echo_res = await sup.invoke_tool(
                    manifest.plugin_id,
                    "golden_echo",
                    {"message": "hi", "repeat": 5},
                    thread_id="thr_1",
                    call_id="call_1",
                )
                self.assertTrue(echo_res["ok"])
                self.assertEqual(echo_res["output"], "ahoy: hi hi")
                self.assertEqual(echo_res["data"]["repeat"], 2)
                self.assertTrue(any(c.get("call_id") == "call_1" for c in chunks))

                # Allowlisted secret injection + host env scrubbing
                sec_res = await sup.invoke_tool(manifest.plugin_id, "golden_secret_check", {})
                self.assertTrue(sec_res["data"]["configured"])
                self.assertEqual(sec_res["data"]["token_len"], len(secret_val))
                self.assertEqual(
                    sec_res["data"]["token_sha256_prefix"],
                    hashlib.sha256(secret_val.encode()).hexdigest()[:8],
                )
                self.assertTrue(sec_res["data"]["host_env_scrubbed"])

                # @app.command + alias
                cmd_res = await sup.invoke_command(
                    manifest.plugin_id, "gping", "world", thread_id="thr_1"
                )
                self.assertTrue(cmd_res["ok"])
                self.assertEqual(cmd_res["output"], "ahoy pong world")

                # @app.rpc + reverse host.thread.read
                rpc_status = await sup.invoke_rpc("ext.tobi-golden.golden-backend.status", {})
                self.assertEqual(rpc_status["greeting"], "ahoy")
                self.assertTrue(rpc_status["has_secret"])

                tinfo = await sup.invoke_rpc(
                    "ext.tobi-golden.golden-backend.thread_info", {"thread_id": "thr_1"}
                )
                self.assertEqual(tinfo["thread"]["title"], "Golden Thread")

                # Reconfigure settings live
                await sup.configure_plugin(
                    manifest.plugin_id, {"greeting": "hola", "max_repeat": 3}
                )
                rpc_status2 = await sup.invoke_rpc("ext.tobi-golden.golden-backend.status", {})
                self.assertEqual(rpc_status2["greeting"], "hola")

                # @app.mention_provider("golden") search + resolve
                providers = sup.list_mention_providers()
                self.assertTrue(
                    any(
                        p.get("plugin_id") == manifest.plugin_id
                        and p.get("prefix") == "golden"
                        and p.get("has_resolver") is True
                        for p in providers
                    )
                )
                found_items = await sup.search_mentions(manifest.plugin_id, "golden", "spec")
                self.assertEqual([i["id"] for i in found_items], ["golden:spec-v1"])
                resolved_cfg = await sup.resolve_mention(
                    manifest.plugin_id, "golden", "golden:greeting-config", thread_id="thr_1"
                )
                self.assertIn("greeting=hola, max_repeat=3", resolved_cfg["text"])
            finally:
                await sup.stop()
                if prev_openai is None:
                    os.environ.pop("OPENAI_API_KEY", None)
                else:
                    os.environ["OPENAI_API_KEY"] = prev_openai

        asyncio.run(_run())

    def test_golden_sandbox_full_and_minimal_fallback(self) -> None:
        async def _run() -> None:
            sup = PluginHostSupervisor()
            try:
                m_full = load_manifest(PLUGIN_DIRS["sandbox"])
                m_min = load_manifest(PLUGIN_DIRS["sandbox_minimal"])
                await sup.load_plugin(PluginLoadSpec.from_manifest(m_full, PLUGIN_DIRS["sandbox"]))
                await sup.load_plugin(
                    PluginLoadSpec.from_manifest(m_min, PLUGIN_DIRS["sandbox_minimal"])
                )

                sb_full = m_full.capabilities.sandbox
                sb_min = m_min.capabilities.sandbox
                assert sb_full is not None and sb_min is not None

                registry = SandboxBackendRegistry(register_builtin=False)
                registry.register(
                    ProxiedSandboxBackend(
                        supervisor=sup,
                        info=SandboxBackendInfo(
                            backend_id=sb_full.backend_id,
                            plugin_id=m_full.plugin_id,
                            kind=sb_full.kind,
                            fs_mode=sb_full.fs_mode,
                            supported_policies=list(sb_full.supported_policies),
                            supports_network_isolation=sb_full.supports_network_isolation,
                            supports_ro_git=sb_full.supports_ro_git,
                            supports_native_checkpoint=sb_full.supports_native_checkpoint,
                            supports_suspend_resume=sb_full.supports_suspend_resume,
                            capabilities=SandboxCapabilities(
                                supports_grep=True,
                                supports_glob=True,
                                supports_apply_patch=True,
                            ),
                        ),
                    )
                )
                registry.register(
                    ProxiedSandboxBackend(
                        supervisor=sup,
                        info=SandboxBackendInfo(
                            backend_id=sb_min.backend_id,
                            plugin_id=m_min.plugin_id,
                            kind=sb_min.kind,
                            fs_mode=sb_min.fs_mode,
                            supported_policies=list(sb_min.supported_policies),
                            supports_network_isolation=sb_min.supports_network_isolation,
                            supports_ro_git=sb_min.supports_ro_git,
                            supports_native_checkpoint=sb_min.supports_native_checkpoint,
                            supports_suspend_resume=sb_min.supports_suspend_resume,
                            capabilities=SandboxCapabilities(
                                supports_grep=False,
                                supports_glob=False,
                                supports_apply_patch=False,
                            ),
                        ),
                    )
                )

                # --- Full golden-sandbox ---
                sess = await registry.create_session(
                    "golden-sandbox", "thr_sbx", "/nonexistent-host-ws", policy="workspace-write"
                )
                ex = await sess.exec("echo proxied-ok")
                self.assertEqual(ex["exit_code"], 0)
                self.assertIn("proxied-ok", ex["stdout"])

                # Native checkpoint before edits
                ckpt = await sess.checkpoint_create("turn_1")
                self.assertTrue(ckpt.startswith("ckpt_turn_1_"))

                # fs_write + fs_read + fs_apply_patch + fs_grep + fs_glob
                await sess.fs_write("notes/todo.txt", "alpha\nbeta\n")
                rd = await sess.fs_read("notes/todo.txt")
                self.assertEqual(rd["content"], "alpha\nbeta\n")

                patch_res = await sess.fs_apply_patch(
                    "src/app.py",
                    "--- a/src/app.py\n+++ b/src/app.py\n@@ -1,2 +1,2 @@\n-    return f'hello {name}'\n+    return f'hi {name}'\n",
                )
                self.assertTrue(patch_res["ok"])
                self.assertIn("hi {name}", (await sess.fs_read("src/app.py"))["content"])

                grep_res = await sess.fs_grep("hi \\{name\\}", path="src")
                self.assertIn("src/app.py", grep_res["output"])

                glob_res = await sess.fs_glob("**/*.py")
                self.assertIn("src/app.py", glob_res["file_paths"])

                # git_status / git_diff inside sandbox
                gs = await sess.git_status()
                self.assertTrue(gs["git"])
                self.assertIn("src/app.py", gs["unstaged"])
                self.assertIn("notes/todo.txt", gs["untracked"])
                gd = await sess.git_diff(path="src/app.py")
                self.assertIn("+    return f'hi {name}'", gd["diff"])

                # Native checkpoint restore undoes writes + patches
                self.assertTrue(await sess.checkpoint_restore(ckpt))
                self.assertIn("hello {name}", (await sess.fs_read("src/app.py"))["content"])
                self.assertFalse((await sess.fs_stat("notes/todo.txt"))["exists"])

                # Suspend / resume
                sus = await sess.suspend()
                self.assertEqual(sus.state, "suspended")
                resumed = await sess.resume()
                self.assertEqual(resumed.state, "ready")
                await sess.destroy()

                # --- Minimal golden-sandbox-minimal fallback ---
                min_sess = await registry.create_session(
                    "golden-sandbox-minimal",
                    "thr_min",
                    "/nonexistent-host-ws",
                    policy="workspace-write",
                )
                # Direct host RPC confirms minimal variant omits fs_grep & fs_glob
                with self.assertRaises(RpcError) as ei:
                    await sup.sandbox_fs_grep(min_sess.session_id, "greet")
                self.assertEqual(ei.exception.code, METHOD_NOT_FOUND)
                self.assertTrue((ei.exception.data or {}).get("fallback_supported"))

                # ProxiedSandboxSession automatically falls back via fs_list + fs_read + fs_write
                min_grep = await min_sess.fs_grep("greet")
                self.assertTrue(min_grep["ok"])
                self.assertIn("src/app.py", min_grep["output"])

                min_glob = await min_sess.fs_glob("**/*.py")
                self.assertTrue(min_glob["ok"])
                self.assertIn("src/app.py", min_glob["file_paths"])

                min_patch = await min_sess.fs_apply_patch(
                    "src/app.py",
                    "--- a/src/app.py\n+++ b/src/app.py\n@@ -1,2 +1,2 @@\n-    return f'hello {name}'\n+    return f'fallback {name}'\n",
                )
                self.assertTrue(min_patch["ok"])
                self.assertIn("fallback {name}", (await min_sess.fs_read("src/app.py"))["content"])
                await min_sess.destroy()
            finally:
                await sup.stop()

        asyncio.run(_run())

    def test_golden_ui_declarative_render_action_and_reactive_update(self) -> None:
        async def _run() -> None:
            pushed: list[dict[str, Any]] = []

            async def _on_ui_updated(p: dict[str, Any]) -> None:
                pushed.append(p)

            sup = PluginHostSupervisor(on_ui_updated=_on_ui_updated)
            try:
                manifest = load_manifest(PLUGIN_DIRS["ui_declarative"])
                await sup.load_plugin(
                    PluginLoadSpec.from_manifest(manifest, PLUGIN_DIRS["ui_declarative"])
                )

                tree = await sup.render_ui(manifest.plugin_id, "counter-panel", thread_id="thr_ui")
                self.assertEqual(tree["schema_version"], "1")
                self.assertEqual(tree["state"]["count"], 0)
                self.assertLessEqual(_collect_ui_node_types(tree["root"]), CLOSED_UI_NODE_TYPES)

                resp1 = await sup.ui_action(
                    manifest.plugin_id,
                    "counter-panel",
                    "increment",
                    values={"label": "updated", "mode": "turbo"},
                    thread_id="thr_ui",
                )
                self.assertEqual(resp1["tree"]["state"]["count"], 2)
                self.assertEqual(resp1["tree"]["state"]["label"], "updated")
                self.assertEqual(resp1["effects"][0]["kind"], "toast")

                resp2 = await sup.ui_action(
                    manifest.plugin_id,
                    "counter-panel",
                    "push_update",
                    thread_id="thr_ui",
                )
                self.assertEqual(resp2["tree"]["state"]["count"], 3)
                await asyncio.sleep(0.05)
                self.assertTrue(any(p.get("view_id") == "counter-panel" for p in pushed))
            finally:
                await sup.stop()

        asyncio.run(_run())

    def test_golden_ui_webview_assets_and_rpc_bridge(self) -> None:
        async def _run() -> None:
            manifest = load_manifest(PLUGIN_DIRS["ui_webview"])
            wv_slots = manifest.capabilities.frontend.webview_slots  # type: ignore[union-attr]
            self.assertEqual(len(wv_slots), 1)
            slot = wv_slots[0]
            dist_dir = PLUGIN_DIRS["ui_webview"] / slot.assets_dir
            html = (dist_dir / slot.entry_html).read_text(encoding="utf-8")
            bridge_js = (dist_dir / "bridge.js").read_text(encoding="utf-8")

            # Zero Node build step & strict CSP (script-src 'self': no inline <script>)
            self.assertIn('src="bridge.js"', html)
            self.assertNotIn("<script>", html.lower())
            for envelope in (
                "tobi:ready",
                "tobi:theme",
                "tobi:context",
                "tobi:rpc",
                "tobi:rpc:response",
                "tobi:notify",
                "tobi:open_external",
            ):
                self.assertIn(envelope, bridge_js)

            sup = PluginHostSupervisor()
            try:
                await sup.load_plugin(
                    PluginLoadSpec.from_manifest(manifest, PLUGIN_DIRS["ui_webview"])
                )
                graph = await sup.invoke_rpc(
                    "ext.tobi-golden.golden-ui-webview.graph", {"thread_id": "thr_wv"}
                )
                self.assertEqual(graph["thread_id"], "thr_wv")
                self.assertGreaterEqual(len(graph["nodes"]), 3)
            finally:
                await sup.stop()

        asyncio.run(_run())


class TestGoldenPluginsViaServerKernel(unittest.IsolatedAsyncioTestCase):
    """End-to-end conformance exercising all 4 golden plugins through ServerKernel RPCs."""

    async def asyncSetUp(self) -> None:
        self._old_home = os.environ.get("TOBI_HOME")
        self.tmp = _make_scratch_dir("golden_kernel")
        self.home = self.tmp / "dot-tobi"
        self.ws = self.tmp / "workspace"
        self.home.mkdir(parents=True, exist_ok=True)
        self.ws.mkdir(parents=True, exist_ok=True)
        os.environ["TOBI_HOME"] = str(self.home)
        self.store = SessionStore(self.home / "state.sqlite")
        self.archive = ArchiveStore(self.home / "sessions")
        self.kernel = ServerKernel(
            store=self.store,
            archive=self.archive,
            workspace_root=str(self.ws),
        )

    async def asyncTearDown(self) -> None:
        await self.kernel.aclose()
        self.store.close()
        if self._old_home is None:
            os.environ.pop("TOBI_HOME", None)
        else:
            os.environ["TOBI_HOME"] = self._old_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_all_four_golden_plugins_end_to_end_via_server_kernel(self) -> None:
        # Thread created before plugin installation freezes its toolset.
        thr_before = await self.kernel.handle_rpc("thread.create", {"workspace_root": str(self.ws)})
        tid_before = thr_before["thread_id"]
        digest_before = thr_before["frozen_toolset_digest"]

        # Install all 4 golden plugins + minimal sandbox variant via ServerKernel.
        for pdir in PLUGIN_DIRS.values():
            inst = await self.kernel.handle_rpc(
                "plugin.install",
                {"local_path": str(pdir), "accepted_permissions": True},
            )
            self.assertTrue(inst["requires_new_thread"])

        # Pre-existing thread keeps its frozen digest and does not gain golden_echo.
        self.assertEqual(self.kernel.threads[tid_before].registry.digest_value, digest_before)
        self.assertNotIn("golden_echo", self.kernel.threads[tid_before].registry.names())

        # Configure golden-backend settings & allowlisted secret.
        await self.kernel.handle_rpc(
            "plugin.configure",
            {
                "plugin_id": "tobi-golden/golden-backend",
                "settings": {"greeting": "namaste", "max_repeat": 2},
            },
        )
        await self.kernel.handle_rpc(
            "plugin.secrets.set",
            {
                "plugin_id": "tobi-golden/golden-backend",
                "secrets": {"GOLDEN_API_TOKEN": "kernel-golden-secret"},
            },
        )
        sec_status = await self.kernel.handle_rpc(
            "plugin.secrets.status",
            {"plugin_id": "tobi-golden/golden-backend"},
        )
        self.assertTrue(sec_status["keys"][0]["configured"])
        self.assertNotIn("kernel-golden-secret", json.dumps(sec_status))

        # 1. Golden Backend via new thread + commands + ext.* RPCs
        thr_be = await self.kernel.handle_rpc("thread.create", {"workspace_root": str(self.ws)})
        tid_be = thr_be["thread_id"]
        self.assertNotEqual(thr_be["frozen_toolset_digest"], digest_before)

        st_be = self.kernel.threads[tid_be]
        self.assertIn("golden_echo", st_be.registry.names())
        self.assertIn("golden_secret_check", st_be.registry.names())

        echo_res = await st_be.registry.dispatch("golden_echo", {"message": "tobi", "repeat": 4})
        self.assertTrue(echo_res.ok)
        self.assertEqual(echo_res.output, "namaste: tobi tobi")

        sec_res = await st_be.registry.dispatch("golden_secret_check", {})
        self.assertTrue(sec_res.ok)
        self.assertEqual(sec_res.output, "configured")

        cmd_res = await self.kernel.handle_rpc(
            "command.execute",
            {"command": "golden-ping", "args": "rpc", "thread_id": tid_be},
        )
        self.assertEqual(cmd_res["output"], "namaste pong rpc")

        ext_st = await self.kernel.handle_rpc(
            "ext.tobi-golden.golden-backend.status",
            {"thread_id": tid_be},
        )
        self.assertEqual(ext_st["greeting"], "namaste")
        self.assertTrue(ext_st["has_secret"])

        ext_tinfo = await self.kernel.handle_rpc(
            "ext.tobi-golden.golden-backend.thread_info",
            {"thread_id": tid_be},
        )
        self.assertTrue(ext_tinfo["ok"])
        self.assertEqual(ext_tinfo["thread"]["thread_id"], tid_be)

        # 2. Golden Sandbox (full) + Golden Sandbox Minimal (fallback)
        backends = await self.kernel.handle_rpc("sandbox.backend.list", {})
        backend_ids = {b["backend_id"] for b in backends["backends"]}
        self.assertIn("golden-sandbox", backend_ids)
        self.assertIn("golden-sandbox-minimal", backend_ids)

        thr_sbx = await self.kernel.handle_rpc(
            "thread.create",
            {
                "workspace_root": str(self.ws),
                "sandbox_backend": "golden-sandbox",
                "sandbox_policy": "workspace-write",
                "approval_policy": "never",
            },
        )
        tid_sbx = thr_sbx["thread_id"]
        with self.assertRaises(RpcError) as sw_err:
            await self.kernel.handle_rpc(
                "thread.configure",
                {"thread_id": tid_sbx, "sandbox_backend": "local-os"},
            )
        self.assertEqual(sw_err.exception.code, SANDBOX_SWITCH_FORBIDDEN)

        fl = await self.kernel.handle_rpc("fs.list", {"thread_id": tid_sbx})
        self.assertIn("src/app.py", [e["rel_path"] for e in fl["entries"]])
        fr = await self.kernel.handle_rpc("fs.read", {"thread_id": tid_sbx, "path": "src/app.py"})
        self.assertIn("def greet", fr["content"])

        turn_info = await self.kernel.handle_rpc(
            "turn.start", {"thread_id": tid_sbx, "prompt": "checkpoint"}
        )
        turn_id = turn_info["turn_id"]
        for _ in range(50):
            await asyncio.sleep(0.02)
            snap = await self.kernel.handle_rpc("thread.attach", {"thread_id": tid_sbx})
            if not snap["active_turn_id"]:
                break

        st_sbx = self.kernel.threads[tid_sbx]
        ap = await st_sbx.registry.dispatch(
            "apply_patch",
            {
                "path": "src/app.py",
                "patch": "--- a/src/app.py\n+++ b/src/app.py\n@@ -1,2 +1,2 @@\n-    return f'hello {name}'\n+    return f'patched {name}'\n",
            },
        )
        self.assertTrue(ap.ok)
        gp = await st_sbx.registry.dispatch("grep", {"pattern": "patched", "path": "src"})
        self.assertTrue(gp.ok)
        self.assertIn("src/app.py", gp.output)
        gl = await st_sbx.registry.dispatch("glob", {"pattern": "**/*.py"})
        self.assertTrue(gl.ok)
        self.assertIn("src/app.py", gl.output)

        gs = await self.kernel.handle_rpc("git.status", {"thread_id": tid_sbx})
        self.assertTrue(gs["git"])
        self.assertIn("src/app.py", gs["unstaged"])
        gd = await self.kernel.handle_rpc("git.diff", {"thread_id": tid_sbx})
        self.assertIn("patched", gd["diff"])

        rb = await self.kernel.handle_rpc(
            "turn.rollback",
            {"thread_id": tid_sbx, "target_turn_id": turn_id, "restore_workspace": True},
        )
        self.assertTrue(rb["rolled_back"])
        fr_after = await self.kernel.handle_rpc(
            "fs.read", {"thread_id": tid_sbx, "path": "src/app.py"}
        )
        self.assertIn("hello {name}", fr_after["content"])

        s_sus = await self.kernel.handle_rpc("sandbox.session.suspend", {"thread_id": tid_sbx})
        self.assertEqual(s_sus["state"], "suspended")
        s_res = await self.kernel.handle_rpc("sandbox.session.resume", {"thread_id": tid_sbx})
        self.assertEqual(s_res["state"], "ready")

        # Minimal sandbox rejects unsupported policy (-32012) & falls back on grep/glob/apply_patch
        with self.assertRaises(RpcError) as pol_err:
            await self.kernel.handle_rpc(
                "thread.create",
                {
                    "workspace_root": str(self.ws),
                    "sandbox_backend": "golden-sandbox-minimal",
                    "sandbox_policy": "danger-full-access",
                },
            )
        self.assertEqual(pol_err.exception.code, PLUGIN_PERMISSION_DENIED)

        thr_min = await self.kernel.handle_rpc(
            "thread.create",
            {
                "workspace_root": str(self.ws),
                "sandbox_backend": "golden-sandbox-minimal",
                "sandbox_policy": "workspace-write",
                "approval_policy": "never",
            },
        )
        st_min = self.kernel.threads[thr_min["thread_id"]]
        min_gp = await st_min.registry.dispatch("grep", {"pattern": "greet"})
        self.assertTrue(min_gp.ok)
        self.assertIn("src/app.py", min_gp.output)
        min_gl = await st_min.registry.dispatch("glob", {"pattern": "**/*.py"})
        self.assertTrue(min_gl.ok)
        self.assertIn("src/app.py", min_gl.output)

        # 3. Golden Declarative UI via ServerKernel
        ui_list = await self.kernel.handle_rpc("plugin.ui.list", {"slot": "inspector_tab"})
        view_ids = {v["view_id"] for v in ui_list["views"]}
        self.assertTrue({"counter-panel", "topology-canvas"} <= view_ids)

        ui_tree = await self.kernel.handle_rpc(
            "plugin.ui.render",
            {
                "plugin_id": "tobi-golden/golden-ui-declarative",
                "view_id": "counter-panel",
                "thread_id": tid_be,
            },
        )
        self.assertEqual(ui_tree["schema_version"], "1")
        self.assertEqual(ui_tree["state"]["count"], 0)

        ui_events: list[dict[str, Any]] = []
        unsub = self.kernel.subscribe(tid_be, lambda ev: ui_events.append(ev))
        try:
            act_res = await self.kernel.handle_rpc(
                "plugin.ui.action",
                {
                    "plugin_id": "tobi-golden/golden-ui-declarative",
                    "view_id": "counter-panel",
                    "action_id": "push_update",
                    "thread_id": tid_be,
                },
            )
            self.assertEqual(act_res["tree"]["state"]["count"], 1)
            await asyncio.sleep(0.05)
            self.assertTrue(any(e["event"] == "plugin.ui.updated" for e in ui_events))
        finally:
            unsub()

        # 4. Golden WebView UI via ServerKernel + HttpWsServer (/plugin-ui/... + CSP)
        tok = await self.kernel.handle_rpc(
            "plugin.ui.token",
            {
                "plugin_id": "tobi-golden/golden-ui-webview",
                "view_id": "topology-canvas",
                "thread_id": tid_be,
            },
        )
        self.assertEqual(
            tok["url"],
            f"/plugin-ui/{tok['token']}/tobi-golden/golden-ui-webview/topology-canvas/index.html",
        )

        srv = HttpWsServer(
            self.kernel.handle_envelope,
            port=0,
            token="master-pairing-token",
            kernel=self.kernel,
        )
        port = srv.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{tok['url']}", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(
                    resp.headers.get("Content-Security-Policy"),
                    build_plugin_ui_csp(srv.origin),
                )
                self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertIn(b"Golden Topology WebView", resp.read())

            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/plugin-ui/tobi-golden/golden-ui-webview/topology-canvas/bridge.js?token={tok['token']}",
                timeout=5,
            ) as js_resp:
                self.assertEqual(js_resp.status, 200)
                self.assertIn(b"tobi:rpc", js_resp.read())

            with self.assertRaises(urllib.error.HTTPError) as master_err:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/plugin-ui/tobi-golden/golden-ui-webview/topology-canvas/index.html?token=master-pairing-token",
                    timeout=5,
                )
            self.assertEqual(master_err.exception.code, 401)
        finally:
            srv.stop()

        graph = await self.kernel.handle_rpc(
            "ext.tobi-golden.golden-ui-webview.graph",
            {"thread_id": tid_be},
        )
        self.assertEqual(graph["thread_id"], tid_be)
        self.assertGreaterEqual(len(graph["nodes"]), 3)

    async def test_golden_backend_mention_search_resolve_and_turn_attachments(self) -> None:
        captured_prompts: list[str] = []

        async def _capture_runner(**kwargs: Any) -> dict[str, Any]:
            captured_prompts.append(str(kwargs.get("prompt") or ""))
            return {"assistant_text": "attached ok", "tool_calls": [], "usage": {}}

        self.kernel.agent_runner = _capture_runner

        await self.kernel.handle_rpc(
            "plugin.install",
            {"local_path": str(PLUGIN_DIRS["backend"]), "accepted_permissions": True},
        )
        await self.kernel.handle_rpc(
            "plugin.configure",
            {
                "plugin_id": "tobi-golden/golden-backend",
                "settings": {"greeting": "bonjour", "max_repeat": 5},
            },
        )

        thr = await self.kernel.handle_rpc("thread.create", {"workspace_root": str(self.ws)})
        tid = thr["thread_id"]
        st = self.kernel.threads[tid]
        static_before = st.static_prefix
        digest_before = st.frozen_toolset_digest

        # 1. mention.search(scope="all") surfaces @golden: provider
        all_mentions = await self.kernel.handle_rpc(
            "mention.search", {"thread_id": tid, "scope": "all"}
        )
        self.assertTrue(
            any(
                p["plugin_id"] == "tobi-golden/golden-backend" and p["prefix"] == "golden"
                for p in all_mentions["providers"]
            )
        )

        # 2. Live prefix drill-down @golden:greeting
        prov_res = await self.kernel.handle_rpc(
            "mention.search",
            {"thread_id": tid, "query": "@golden:greeting"},
        )
        self.assertEqual(prov_res["scope"], "plugin_provider")
        self.assertEqual(prov_res["prefix"], "golden")
        self.assertEqual(len(prov_res["items"]), 1)
        item = prov_res["items"][0]
        self.assertEqual(item["kind"], "plugin_item")
        self.assertEqual(item["ref"], "golden:greeting-config")

        # 3. mention.resolve returns bounded content reflecting live settings
        resolved = await self.kernel.handle_rpc(
            "mention.resolve",
            {
                "kind": "plugin_item",
                "ref": item["ref"],
                "plugin_id": "tobi-golden/golden-backend",
                "prefix": "golden",
                "thread_id": tid,
            },
        )
        self.assertEqual(resolved["kind"], "plugin_item")
        self.assertIn("greeting=bonjour, max_repeat=5", resolved["content"])
        self.assertFalse(resolved["truncated"])

        # 4. turn.start with attachments auto-resolves and preserves static_prefix & frozen toolset
        events: list[dict[str, Any]] = []
        unsub = self.kernel.subscribe(tid, lambda ev: events.append(ev))
        try:
            turn_res = await self.kernel.handle_rpc(
                "turn.start",
                {
                    "thread_id": tid,
                    "prompt": "Check attached golden config.",
                    "attachments": [
                        {
                            "kind": "plugin_item",
                            "ref": "golden:greeting-config",
                            "plugin_id": "tobi-golden/golden-backend",
                            "prefix": "golden",
                        }
                    ],
                },
            )
            self.assertEqual(len(turn_res["attachments"]), 1)
            for _ in range(50):
                await asyncio.sleep(0.02)
                snap = await self.kernel.handle_rpc("thread.attach", {"thread_id": tid})
                if not snap["active_turn_id"]:
                    break
        finally:
            unsub()

        self.assertEqual(len(captured_prompts), 1)
        self.assertIn("Check attached golden config.", captured_prompts[0])
        self.assertIn("<attached_context>", captured_prompts[0])
        self.assertIn("greeting=bonjour, max_repeat=5", captured_prompts[0])

        started = [e for e in events if e["event"] == "turn.started"]
        self.assertEqual(started[0]["payload"]["prompt"], "Check attached golden config.")
        self.assertEqual(st.static_prefix, static_before)
        self.assertEqual(st.frozen_toolset_digest, digest_before)


class TestPhase2ThemeSlotsAndKitePet(unittest.IsolatedAsyncioTestCase):
    """Phase 2 conformance: Pure-data Themes, Hierarchical Slot Tree, and Tobi Kite pet."""

    async def asyncSetUp(self) -> None:
        self._old_home = os.environ.get("TOBI_HOME")
        self.tmp = _make_scratch_dir("golden_phase2")
        self.home = self.tmp / "dot-tobi"
        self.ws = self.tmp / "workspace"
        self.home.mkdir(parents=True, exist_ok=True)
        self.ws.mkdir(parents=True, exist_ok=True)
        os.environ["TOBI_HOME"] = str(self.home)
        self.store = SessionStore(self.home / "state.sqlite")
        self.archive = ArchiveStore(self.home / "sessions")
        self.kernel = ServerKernel(
            store=self.store,
            archive=self.archive,
            workspace_root=str(self.ws),
        )

    async def asyncTearDown(self) -> None:
        await self.kernel.aclose()
        self.store.close()
        if self._old_home is None:
            os.environ.pop("TOBI_HOME", None)
        else:
            os.environ["TOBI_HOME"] = self._old_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_slot_tree_normalization_modes_conflicts_and_core_protection(self) -> None:
        # Short alias -> canonical dotted slot normalization
        self.assertEqual(normalize_slot_path("composer_companion"), "conversation.composer.above")
        self.assertEqual(normalize_slot_path("side_panel"), "workbench.side_panel")
        self.assertEqual(normalize_slot_path("inspector_tab"), "inspector.tabs")
        self.assertEqual(normalize_slot_path("settings_section"), "settings.section")

        # Protected Core Slots rejected at both SDK & harness levels
        for core_slot in (
            "core.approval_modal",
            "core.permission_dialog",
            "core.secrets_input",
            "core.auth_prompt",
        ):
            with self.assertRaises(ValueError):
                normalize_slot_path(core_slot)
            with self.assertRaises(RpcError) as core_err:
                harness_normalize_slot_path(core_slot)
            self.assertEqual(core_err.exception.code, PLUGIN_PERMISSION_DENIED)

        # SlotRegistry composition modes: list ordering, keyed matching, single conflict, core.* block
        reg = SlotRegistry()
        with self.assertRaises(RpcError) as reg_core_err:
            reg.register_entry(
                plugin_id="acme/evil",
                view_id="hijack",
                slot="core.approval_modal",
            )
        self.assertEqual(reg_core_err.exception.code, PLUGIN_PERMISSION_DENIED)

        reg.register_entry(
            plugin_id="acme/a",
            view_id="v_b",
            slot="workbench.side_panel",
            slot_mode="list",
            order=200,
        )
        reg.register_entry(
            plugin_id="acme/b",
            view_id="v_a",
            slot="side_panel",
            slot_mode="list",
            order=10,
        )
        listed = reg.list_entries(slot="workbench.side_panel")
        self.assertEqual([e["view_id"] for e in listed["entries"]], ["v_a", "v_b"])

        # single conflict detection: first wins unless winner_overrides is set
        reg.register_entry(
            plugin_id="acme/first",
            view_id="banner_1",
            slot="conversation.header",
            slot_mode="single",
        )
        reg.register_entry(
            plugin_id="acme/second",
            view_id="banner_2",
            slot="conversation.header",
            slot_mode="single",
        )
        hdr = reg.list_entries(slot="conversation.header")
        self.assertEqual(len(hdr["entries"]), 1)
        self.assertEqual(hdr["entries"][0]["plugin_id"], "acme/first")
        self.assertEqual(len(hdr["conflicts"]), 1)

        reg.set_winner_overrides({"conversation.header": "acme/second:banner_2"})
        hdr_override = reg.list_entries(slot="conversation.header")
        self.assertEqual(hdr_override["entries"][0]["plugin_id"], "acme/second")

        # keyed collision & missing slot_key validation
        with self.assertRaises(RpcError) as missing_key:
            reg.register_entry(
                plugin_id="acme/tool",
                view_id="bad_tool",
                slot="conversation.tool_call",
                slot_mode="keyed",
                slot_key=None,
            )
        self.assertEqual(missing_key.exception.code, INVALID_PARAMS)

        # chain delegation flag handled=False on PluginUiTree
        chain_tree = PluginUiTree(
            view_id="delegate",
            handled=False,
            root=UiNode(type="text", props={"text": "delegate"}),
        )
        self.assertFalse(chain_tree.handled)

        # ActivityEvent sanitization & extra="ignore"
        act = ActivityEvent.model_validate(
            {
                "agent_state": "folding",
                "tool_kind": "read",
                "kv_hit_rate": 0.91,
                "ttl_expired": False,
                "secret_prompt": "must-be-ignored",
            }
        )
        self.assertEqual(act.agent_state, "folding")
        self.assertNotIn("secret_prompt", act.model_dump())

    async def test_theme_sanitization_and_kite_night_plugin(self) -> None:
        # Token allowlist & unsafe CSS sanitization
        self.assertIn("--primary", ALLOWED_THEME_TOKENS)
        with self.assertRaises(RpcError):
            validate_theme_tokens({"--unknown-token": "#fff"})
        for bad_css in ("url(https://evil.example/x)", "expression(alert(1))", "red; color: blue"):
            with self.assertRaises(RpcError):
                validate_theme_tokens({"--primary": bad_css})

        # Install pure-data theme plugin via ServerKernel
        inst = await self.kernel.handle_rpc(
            "plugin.install",
            {"local_path": str(PLUGIN_DIRS["theme_kite_night"]), "accepted_permissions": True},
        )
        self.assertEqual(inst["plugin_id"], "tobi-golden/golden-theme-kite-night")

        themes_res = await self.kernel.handle_rpc("theme.list", {"appearance": "dark"})
        ids = {t["id"] for t in themes_res["themes"]}
        self.assertIn("tobi-golden/golden-theme-kite-night:kite-night", ids)

        theme_detail = await self.kernel.handle_rpc(
            "theme.get", {"theme_id": "tobi-golden/golden-theme-kite-night:kite-night"}
        )
        self.assertEqual(theme_detail["appearance"], "dark")
        self.assertEqual(theme_detail["tokens"]["--primary"], "#f59e0b")
        self.assertIn("keyword", theme_detail["syntax"])
        self.assertIn("brightYellow", theme_detail["ansi"])

        # Plugin without theme_override=true cannot call theme.override as plugin
        with self.assertRaises(RpcError) as perm_err:
            await self.kernel.handle_rpc(
                "theme.override",
                {
                    "plugin_id": "tobi-golden/golden-theme-kite-night",
                    "tokens": {"--primary": "#ffffff"},
                },
            )
        self.assertEqual(perm_err.exception.code, PLUGIN_PERMISSION_DENIED)

        # User-initiated theme.override & theme.clear_override succeed
        ov = await self.kernel.handle_rpc("theme.override", {"tokens": {"--primary": "#fbbf24"}})
        self.assertEqual(ov["overrides"]["--primary"], "#fbbf24")
        clr = await self.kernel.handle_rpc("theme.clear_override", {})
        self.assertTrue(clr["cleared"])
        self.assertEqual(clr["overrides"], {})

    async def test_golden_pet_tobi_kite_slots_activity_and_keyed_tool_card(self) -> None:
        await self.kernel.handle_rpc(
            "plugin.install",
            {"local_path": str(PLUGIN_DIRS["pet_tobi_kite"]), "accepted_permissions": True},
        )

        # Check Hierarchical Slot Tree registration via plugin.ui.list
        ui_all = await self.kernel.handle_rpc("plugin.ui.list", {})
        by_view = {e["view_id"]: e for e in ui_all["entries"]}
        self.assertEqual(by_view["kite-runway"]["canonical_slot"], "conversation.composer.above")
        self.assertEqual(by_view["kite-runway"]["kind"], "webview")
        self.assertEqual(by_view["kite-controls"]["canonical_slot"], "workbench.side_panel")
        self.assertEqual(by_view["kite-controls"]["kind"], "declarative")
        self.assertEqual(
            by_view["golden-echo-tool-card"]["canonical_slot"], "conversation.tool_call"
        )
        self.assertEqual(by_view["golden-echo-tool-card"]["slot_mode"], "keyed")
        self.assertEqual(by_view["golden-echo-tool-card"]["slot_key"], "golden_echo")

        # Keyed lookup for conversation.tool_call
        keyed_res = await self.kernel.handle_rpc(
            "plugin.ui.list",
            {"slot": "conversation.tool_call", "slot_key": "golden_echo"},
        )
        self.assertEqual([e["view_id"] for e in keyed_res["entries"]], ["golden-echo-tool-card"])

        # Declarative side_panel + keyed tool card rendering & actions
        side_tree = await self.kernel.handle_rpc(
            "plugin.ui.render",
            {"plugin_id": "tobi-golden/golden-pet-tobi-kite", "view_id": "kite-controls"},
        )
        self.assertEqual(side_tree["schema_version"], "1")
        feed_act = await self.kernel.handle_rpc(
            "plugin.ui.action",
            {
                "plugin_id": "tobi-golden/golden-pet-tobi-kite",
                "view_id": "kite-controls",
                "action_id": "feed",
            },
        )
        self.assertEqual(feed_act["tree"]["state"]["mood"], "happy")
        self.assertGreaterEqual(feed_act["tree"]["state"]["treats_given"], 1)

        tool_card = await self.kernel.handle_rpc(
            "plugin.ui.render",
            {
                "plugin_id": "tobi-golden/golden-pet-tobi-kite",
                "view_id": "golden-echo-tool-card",
            },
        )
        self.assertTrue(tool_card["handled"])

        # Pet RPCs
        fed = await self.kernel.handle_rpc("ext.tobi-golden.golden-pet-tobi-kite.feed", {})
        self.assertTrue(fed["ok"])
        self.assertGreaterEqual(fed["treats_given"], 2)

        # WebView asset serving + CSP + sanitized tobi:activity check
        tok = await self.kernel.handle_rpc(
            "plugin.ui.token",
            {"plugin_id": "tobi-golden/golden-pet-tobi-kite", "view_id": "kite-runway"},
        )
        srv = HttpWsServer(
            self.kernel.handle_envelope,
            port=0,
            token="master-pairing-token",
            kernel=self.kernel,
        )
        port = srv.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{tok['url']}", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(
                    resp.headers.get("Content-Security-Policy"),
                    build_plugin_ui_csp(srv.origin),
                )
                html = resp.read().decode("utf-8")
                self.assertIn('src="kite.js"', html)
                self.assertNotIn("<script>", html.lower())

            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/plugin-ui/tobi-golden/golden-pet-tobi-kite/kite-runway/kite.js?token={tok['token']}",
                timeout=5,
            ) as js_resp:
                self.assertEqual(js_resp.status, 200)
                js_txt = js_resp.read().decode("utf-8")
                for marker in ("tobi:activity", "awaiting_approval", "folding", "ttl_expired"):
                    self.assertIn(marker, js_txt)
        finally:
            srv.stop()


class TestGoldenAutomationTriggerAndSinkConformance(unittest.IsolatedAsyncioTestCase):
    """End-to-end conformance for plugin [[capabilities.triggers]] and [[capabilities.sinks]]."""

    async def asyncSetUp(self) -> None:
        self._old_home = os.environ.get("TOBI_HOME")
        self.tmp = _make_scratch_dir("golden_auto_hook")
        self.home = self.tmp / "dot-tobi"
        self.ws = self.tmp / "workspace"
        self.home.mkdir(parents=True, exist_ok=True)
        self.ws.mkdir(parents=True, exist_ok=True)
        os.environ["TOBI_HOME"] = str(self.home)
        self.store = SessionStore(self.home / "state.sqlite")
        self.archive = ArchiveStore(self.home / "sessions")
        self.kernel = ServerKernel(
            store=self.store,
            archive=self.archive,
            workspace_root=str(self.ws),
        )

    async def asyncTearDown(self) -> None:
        await self.kernel.aclose()
        self.store.close()
        if self._old_home is None:
            os.environ.pop("TOBI_HOME", None)
        else:
            os.environ["TOBI_HOME"] = self._old_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_supervisor_trigger_and_sink_direct(self) -> None:
        received_triggers: list[dict[str, Any]] = []

        async def _on_trigger(ev: dict[str, Any]) -> None:
            received_triggers.append(ev)

        sup = PluginHostSupervisor(on_trigger_event=_on_trigger)
        try:
            manifest = load_manifest(PLUGIN_DIRS["automation_hook"])
            self.assertEqual(
                [t.event_type for t in manifest.capabilities.triggers],
                ["golden.ci_failed"],
            )
            self.assertEqual(
                [s.sink_id for s in manifest.capabilities.sinks],
                ["golden-notify"],
            )
            await sup.load_plugin(
                PluginLoadSpec.from_manifest(manifest, PLUGIN_DIRS["automation_hook"])
            )

            self.assertTrue(
                any(t.get("event_type") == "golden.ci_failed" for t in sup.list_triggers())
            )
            self.assertTrue(any(s.get("sink_id") == "golden-notify" for s in sup.list_sinks()))

            tool_res = await sup.invoke_tool(
                manifest.plugin_id,
                "golden_emit_ci_failed",
                {"branch": "release", "job": "lint", "exit_code": 2, "dedup_key": "ci-1"},
                workspace_root=str(self.ws),
            )
            self.assertTrue(tool_res["ok"])
            await asyncio.sleep(0.05)
            self.assertEqual(len(received_triggers), 1)
            self.assertEqual(received_triggers[0]["event_type"], "golden.ci_failed")
            self.assertEqual(received_triggers[0]["payload"]["job"], "lint")
            self.assertEqual(received_triggers[0]["dedup_key"], "ci-1")

            payload = RunDeliveryPayload(
                run_id="run_direct_1",
                automation_id="auto_direct",
                automation_name="Direct Check",
                thread_id="thr_direct",
                status="clean",
                summary="All checks triaged",
            )
            sink_res = await sup.invoke_sink(
                manifest.plugin_id,
                "golden-notify",
                payload.model_dump(),
                config={"channel": "#ops"},
            )
            self.assertTrue(sink_res["ok"])
            self.assertEqual(sink_res["data"]["channel"], "#ops")
            self.assertEqual(sink_res["data"]["run_id"], "run_direct_1")
        finally:
            await sup.stop()

    async def test_plugin_trigger_to_automation_engine_to_plugin_sink_via_kernel(self) -> None:
        await self.kernel.handle_rpc(
            "plugin.install",
            {"local_path": str(PLUGIN_DIRS["automation_hook"]), "accepted_permissions": True},
        )

        trigs = await self.kernel.handle_rpc("automation.triggers.list", {})
        self.assertTrue(
            any(
                t["plugin_id"] == "tobi-golden/golden-automation-hook"
                and t.get("event_type") == "golden.ci_failed"
                for t in trigs["triggers"]
            )
        )
        sinks = await self.kernel.handle_rpc("automation.sinks.list", {})
        self.assertTrue(
            any(
                s["plugin_id"] == "tobi-golden/golden-automation-hook"
                and s.get("sink_id") == "golden-notify"
                for s in sinks["sinks"]
            )
        )

        await self.kernel.handle_rpc(
            "automation.create",
            {
                "workspace_root": str(self.ws),
                "id": "golden-ci-triage",
                "name": "Golden CI Triage",
                "prompt": "Triage the golden.ci_failed event.",
                "trigger": {"kind": "plugin_event", "event_type": "golden.ci_failed"},
                "execution": {
                    "sandbox_policy": "read-only",
                    "approval_policy": "never",
                    "worktree_isolation": "none",
                },
                "delivery": {
                    "sinks": [
                        {
                            "plugin_id": "tobi-golden/golden-automation-hook",
                            "sink_id": "golden-notify",
                            "config": {"channel": "#ci-triage"},
                        }
                    ]
                },
            },
        )

        # Fire golden.ci_failed from the plugin tool inside a thread
        thr = await self.kernel.handle_rpc("thread.create", {"workspace_root": str(self.ws)})
        st = self.kernel.threads[thr["thread_id"]]
        emit_res = await st.registry.dispatch(
            "golden_emit_ci_failed",
            {"branch": "main", "job": "golden-ci", "exit_code": 1},
            thread=st,
            turn="turn_golden_trig",
        )
        self.assertTrue(emit_res.ok)

        # Poll for async AutomationEngine run completion + golden-notify sink delivery
        deadline = asyncio.get_running_loop().time() + 15.0
        deliveries: list[dict[str, Any]] = []
        while asyncio.get_running_loop().time() < deadline:
            res = await self.kernel.handle_rpc(
                "ext.tobi-golden.golden-automation-hook.deliveries", {}
            )
            if res.get("count", 0) >= 1:
                deliveries = list(res["deliveries"])
                break
            await asyncio.sleep(0.05)

        self.assertGreaterEqual(len(deliveries), 1)
        delivered = deliveries[0]
        self.assertEqual(delivered["sink_id"], "golden-notify")
        self.assertEqual(delivered["channel"], "#ci-triage")
        self.assertEqual(delivered["payload"]["automation_id"], "golden-ci-triage")
        self.assertEqual(delivered["payload"]["status"], "clean")

        runs = await self.kernel.handle_rpc(
            "automation.run.list", {"automation_id": "golden-ci-triage"}
        )
        self.assertGreaterEqual(len(runs["runs"]), 1)
        self.assertEqual(runs["runs"][0]["status"], "clean")


if __name__ == "__main__":
    unittest.main()
