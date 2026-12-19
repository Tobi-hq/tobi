"""End-to-end tests for plugin lifecycle, marketplace, UI/CSP serving,
proxied sandbox routing, Frozen Toolset preservation, and CLI subcommands.

Compatible with both ``pytest`` and ``python -m unittest``.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import unittest
import urllib.error
import urllib.request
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

from tobi_cli._runtime import _init_plugin_scaffold  # noqa: E402
from tobi_cli.cli import _split_prompt, _thread_create_params, build_parser  # noqa: E402

from tobi_harness import errors, paths  # noqa: E402
from tobi_harness.kernel import ServerKernel  # noqa: E402
from tobi_harness.sandbox.subproc import run_sync  # noqa: E402
from tobi_harness.stores.archive_store import ArchiveStore  # noqa: E402
from tobi_harness.stores.session_store import SessionStore  # noqa: E402
from tobi_harness.transport.http_ws import (  # noqa: E402
    HttpWsServer,
    build_plugin_ui_csp,
)

_CASE_COUNTER = 0


def _new_temp_dir(label: str) -> Path:
    global _CASE_COUNTER
    _CASE_COUNTER += 1
    root = _REPO_ROOT / ".pytest_work" / f"rpc_e2e_{os.getpid()}_{_CASE_COUNTER}_{label}"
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
    _git(repo_dir, "init", "-b", "main")
    _git(repo_dir, "config", "user.email", "test@tobi.example")
    _git(repo_dir, "config", "user.name", "Tobi Test")
    _git(repo_dir, "add", "-A")
    _git(repo_dir, "commit", "-m", "initial commit")
    return _git(repo_dir, "rev-parse", "HEAD")


def _write_backend_ui_plugin(plug_dir: Path) -> None:
    (plug_dir / "demo_ext").mkdir(parents=True, exist_ok=True)
    (plug_dir / "ui_dist").mkdir(parents=True, exist_ok=True)
    (plug_dir / "tobi-plugin.toml").write_text(
        """[plugin]
id = "acme/demo-ext"
name = "Acme Demo Extension"
version = "1.0.0"
description = "Demo backend + UI plugin"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.backend]
entry = "demo_ext.plugin:app"
tools = ["demo_greet"]
commands = ["demo"]
rpc_namespace = "ext.acme.demo-ext"

[capabilities.frontend]
[[capabilities.frontend.declarative_views]]
id = "demo-panel"
slot = "inspector_tab"
title = "Demo Panel"
icon = "sparkles"

[[capabilities.frontend.webview_slots]]
id = "demo-web"
slot = "inspector_tab"
title = "Demo Web"
assets_dir = "ui_dist"
entry_html = "index.html"

[permissions]
fs_read = false
fs_write = false
network_hosts = []
spawn_subprocesses = false
sandbox_exec = false
rpc_read_thread = true
rpc_write_thread = false
kernel_in_process = false

[settings.greeting]
type = "string"
title = "Greeting prefix"
default = "Hello"

[secrets.DEMO_API_KEY]
title = "Demo API Key"
required = false
""",
        encoding="utf-8",
    )
    (plug_dir / "demo_ext" / "__init__.py").write_text("", encoding="utf-8")
    (plug_dir / "demo_ext" / "plugin.py").write_text(
        """from __future__ import annotations

from tobi_plugin_sdk import PluginApp, PluginUiTree, ToolResult, button, stack, text

app = PluginApp()
_CLICKS = 0


@app.tool(
    name="demo_greet",
    description="Greet someone using configured setting and secret.",
    input_schema={"type": "object", "properties": {"who": {"type": "string"}}, "required": ["who"]},
)
async def demo_greet(ctx, args: dict) -> ToolResult:
    prefix = ctx.settings.get("greeting", "Hello")
    has_key = bool(ctx.secrets.get("DEMO_API_KEY"))
    return ToolResult(
        ok=True,
        output=f"{prefix}, {args['who']}! key={has_key}",
    )


@app.command(name="demo", description="Demo slash command")
async def demo_cmd(ctx, args: str = "") -> dict:
    return {"kind": "message", "output": f"demo:{args.strip() or 'ok'}"}


@app.rpc("echo")
async def rpc_echo(ctx, params: dict) -> dict:
    return {"echo": params.get("msg", ""), "greeting": ctx.settings.get("greeting")}


@app.view("demo-panel", slot="inspector_tab", title="Demo Panel")
class DemoPanel:
    async def render(self, ctx) -> PluginUiTree:
        return PluginUiTree(
            view_id="demo-panel",
            title="Demo Panel",
            root=stack(text(f"clicks={_CLICKS}"), button("inc", "Increment")),
            state={"clicks": _CLICKS},
        )

    async def on_action(self, ctx, action) -> PluginUiTree:
        global _CLICKS
        if action.action_id == "inc":
            _CLICKS += 1
        return await self.render(ctx)
""",
        encoding="utf-8",
    )
    (plug_dir / "ui_dist" / "index.html").write_text(
        "<!doctype html><html><body><h1>Demo Web</h1><script src='app.js'></script></body></html>",
        encoding="utf-8",
    )
    (plug_dir / "ui_dist" / "app.js").write_text(
        "window.addEventListener('message', () => {});",
        encoding="utf-8",
    )


def _write_proxied_sandbox_plugin(plug_dir: Path) -> None:
    (plug_dir / "mock_sbx").mkdir(parents=True, exist_ok=True)
    (plug_dir / "tobi-plugin.toml").write_text(
        """[plugin]
id = "acme/mock-cloud"
name = "Mock Cloud Sandbox"
version = "0.1.0"
description = "Proxied sandbox plugin for E2E RPC tests"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.sandbox]
entry = "mock_sbx.sandbox:MockCloudBackend"
backend_id = "mock-cloud"
kind = "remote_cloud"
fs_mode = "proxied"
supported_policies = ["read-only", "workspace-write"]
supports_network_isolation = true
supports_ro_git = true
supports_native_checkpoint = true
supports_suspend_resume = true

[permissions]
sandbox_exec = true
""",
        encoding="utf-8",
    )
    (plug_dir / "mock_sbx" / "__init__.py").write_text("", encoding="utf-8")
    (plug_dir / "mock_sbx" / "sandbox.py").write_text(
        """from __future__ import annotations

from tobi_plugin_sdk import (
    CheckpointRef,
    ExecRequest,
    ExecResult,
    FsEntry,
    FsStat,
    GitDiff,
    GitStatus,
    GrepMatch,
    PatchResult,
    SandboxBackend,
    SandboxCapabilities,
    SandboxSession,
    SandboxSessionInfo,
    SessionCreateRequest,
)


class MockCloudSession(SandboxSession):
    def __init__(self, thread_id: str, policy: str) -> None:
        self.session_id = f"sbx_{thread_id}"
        self.thread_id = thread_id
        self.policy = policy
        self.state = "ready"
        self.files = {"remote.txt": "alpha\\nbeta\\ngamma\\n"}
        self.checkpoints: dict[str, dict[str, str]] = {}

    async def status(self) -> SandboxSessionInfo:
        return SandboxSessionInfo(
            session_id=self.session_id,
            backend_id="mock-cloud",
            thread_id=self.thread_id,
            state=self.state,
            kind="remote_cloud",
            fs_mode="proxied",
            policy=self.policy,
        )

    async def suspend(self) -> SandboxSessionInfo:
        self.state = "suspended"
        return await self.status()

    async def resume(self) -> SandboxSessionInfo:
        self.state = "ready"
        return await self.status()

    async def destroy(self) -> None:
        self.state = "destroyed"

    async def exec(self, req: ExecRequest) -> ExecResult:
        cmd = req.command or " ".join(req.argv)
        return ExecResult(exit_code=0, stdout=f"proxied-exec:{cmd}", stderr="")

    async def cancel(self, exec_id: str) -> bool:
        return True

    async def fs_list(self, path: str = ".") -> list[FsEntry]:
        return [
            FsEntry(name=k, path=k, is_dir=False, is_file=True, size=len(v))
            for k, v in sorted(self.files.items())
        ]

    async def fs_stat(self, path: str) -> FsStat:
        if path in self.files:
            return FsStat(path=path, exists=True, is_dir=False, is_file=True, size=len(self.files[path]))
        return FsStat(path=path, exists=False, is_dir=False, is_file=False, size=0)

    async def fs_read(self, path: str, *, binary: bool = False):
        if path not in self.files:
            raise FileNotFoundError(path)
        data = self.files[path]
        return data.encode("utf-8") if binary else data

    async def fs_write(self, path: str, content) -> None:
        self.files[path] = content.decode("utf-8") if isinstance(content, (bytes, bytearray)) else str(content)

    async def fs_delete(self, path: str) -> bool:
        return self.files.pop(path, None) is not None

    async def fs_apply_patch(self, patch: str) -> PatchResult:
        self.files["patched.txt"] = patch
        return PatchResult(ok=True, output="proxied patch applied", applied_files=["patched.txt"])

    async def fs_grep(self, pattern: str, path: str = ".", *, regex: bool = True, max_matches: int = 500):
        out = []
        for fn, txt in sorted(self.files.items()):
            for idx, ln in enumerate(txt.splitlines(), 1):
                if pattern in ln:
                    out.append(GrepMatch(path=fn, line=idx, text=ln))
        return out[:max_matches]

    async def fs_glob(self, pattern: str, path: str = ".") -> list[str]:
        import fnmatch
        return sorted(fn for fn in self.files if fnmatch.fnmatch(fn, pattern))

    async def git_status(self) -> GitStatus:
        return GitStatus(
            branch="remote-main",
            head_sha="0" * 40,
            modified=["remote.txt"],
            untracked=[],
            checkpoints=list(self.checkpoints.keys()),
        )

    async def git_diff(self, *, staged: bool = False, path: str | None = None, base: str | None = None) -> GitDiff:
        return GitDiff(diff="--- a/remote.txt\\n+++ b/remote.txt\\n@@ -1 +1 @@\\n-alpha\\n+BETA\\n", files=["remote.txt"])

    async def checkpoint_create(self, turn_id: str) -> CheckpointRef:
        cid = f"ckpt_{turn_id}"
        self.checkpoints[cid] = dict(self.files)
        return CheckpointRef(checkpoint_id=cid, turn_id=turn_id)

    async def checkpoint_restore(self, checkpoint_id: str) -> bool:
        snap = self.checkpoints.get(checkpoint_id)
        if snap is None:
            return False
        self.files = dict(snap)
        return True


class MockCloudBackend(SandboxBackend):
    backend_id = "mock-cloud"

    def capabilities(self) -> SandboxCapabilities:
        return SandboxCapabilities(
            backend_id="mock-cloud",
            name="Mock Cloud Sandbox",
            kind="remote_cloud",
            fs_mode="proxied",
            supported_policies=["read-only", "workspace-write"],
            supports_network_isolation=True,
            supports_ro_git=True,
            supports_native_checkpoint=True,
            supports_suspend_resume=True,
        )

    async def create_session(self, req: SessionCreateRequest) -> SandboxSession:
        return MockCloudSession(req.thread_id, req.policy)
""",
        encoding="utf-8",
    )


class PluginRpcE2ETests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._old_home = os.environ.get("TOBI_HOME")
        self.tmp = _new_temp_dir("suite")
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

    async def test_errors_and_paths(self) -> None:
        self.assertEqual(errors.PLUGIN_NOT_FOUND, -32009)
        self.assertEqual(errors.PLUGIN_API_INCOMPATIBLE, -32010)
        self.assertEqual(errors.PLUGIN_DEPENDENCY_CONFLICT, -32011)
        self.assertEqual(errors.PLUGIN_PERMISSION_DENIED, -32012)
        self.assertEqual(errors.PLUGIN_HOST_UNAVAILABLE, -32013)
        self.assertEqual(errors.SANDBOX_BACKEND_NOT_FOUND, -32014)
        self.assertEqual(paths.plugin_env_dir(), self.home / "plugin-env")
        self.assertEqual(paths.marketplaces_dir(), self.home / "marketplaces")
        self.assertEqual(paths.installed_plugins_dir(), self.home / "plugins" / "installed")
        self.assertEqual(paths.plugin_registry_path(), self.home / "plugins" / "registry.json")

    async def test_marketplace_lifecycle_frozen_toolset_and_ui_http(self) -> None:
        # 1. Create a pinned local Git plugin repo + local Git marketplace repo.
        plug_src = self.tmp / "demo_ext_src"
        _write_backend_ui_plugin(plug_src)
        commit_sha = _init_git_repo(plug_src)
        import hashlib

        manifest_sha = hashlib.sha256((plug_src / "tobi-plugin.toml").read_bytes()).hexdigest()

        mkt_repo = self.tmp / "mkt_repo"
        mkt_repo.mkdir(parents=True, exist_ok=True)
        (mkt_repo / "index.json").write_text(
            json.dumps(
                {
                    "schema_version": "1",
                    "source_name": "Local Test Marketplace",
                    "updated_at": "2026-12-13T00:00:00Z",
                    "plugins": [
                        {
                            "id": "acme/demo-ext",
                            "name": "Acme Demo Extension",
                            "publisher": "acme",
                            "summary": "Demo backend + UI plugin",
                            "license": "Apache-2.0",
                            "trust_tier": "verified",
                            "capabilities": ["backend", "frontend"],
                            "tags": ["demo"],
                            "latest": "1.0.0",
                            "versions": {
                                "1.0.0": {
                                    "plugin_api": "1",
                                    "tier": "stable",
                                    "python_requires": ">=3.11",
                                    "source": {
                                        "kind": "git",
                                        "url": str(plug_src),
                                        "commit": commit_sha,
                                        "subdir": ".",
                                    },
                                    "sha256_manifest": manifest_sha,
                                    "permissions": {"rpc_read_thread": True},
                                }
                            },
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        _init_git_repo(mkt_repo)

        # 2. Thread A created BEFORE installing plugin (Frozen Toolset check)
        t_before = await self.kernel.handle_rpc("thread.create", {"workspace_root": str(self.ws)})
        tid_before = t_before["thread_id"]
        digest_before = t_before["frozen_toolset_digest"]

        # 3. Marketplace RPCs
        added = await self.kernel.handle_rpc(
            "marketplace.source.add",
            {"alias": "localtest", "url": str(mkt_repo), "branch": "main"},
        )
        self.assertEqual(added["source"]["alias"], "localtest")
        sources = await self.kernel.handle_rpc("marketplace.source.list", {})
        self.assertTrue(any(s["alias"] == "localtest" for s in sources["sources"]))
        synced = await self.kernel.handle_rpc("marketplace.sync", {"alias": "localtest"})
        self.assertEqual(synced["synced"][0]["plugin_count"], 1)

        found = await self.kernel.handle_rpc(
            "marketplace.search", {"query": "demo", "capability": "backend"}
        )
        self.assertEqual(found["total"], 1)
        detail = await self.kernel.handle_rpc("marketplace.detail", {"plugin_id": "acme/demo-ext"})
        self.assertEqual(detail["version"], "1.0.0")
        self.assertTrue(detail["permission_diff"]["has_escalation"])

        # 4. Install requires accepted_permissions=True
        with self.assertRaises(errors.RpcError) as cm:
            await self.kernel.handle_rpc(
                "plugin.install",
                {
                    "plugin_id": "acme/demo-ext",
                    "source": "localtest",
                    "accepted_permissions": False,
                },
            )
        self.assertEqual(cm.exception.code, errors.PLUGIN_PERMISSION_DENIED)

        inst = await self.kernel.handle_rpc(
            "plugin.install",
            {"plugin_id": "acme/demo-ext", "source": "localtest", "accepted_permissions": True},
        )
        self.assertEqual(inst["plugin_id"], "acme/demo-ext")
        self.assertTrue(inst["requires_new_thread"])

        # Thread A still has its frozen digest and does NOT gain demo_greet
        st_before = self.kernel.threads[tid_before]
        self.assertEqual(st_before.registry.digest_value, digest_before)
        self.assertNotIn("demo_greet", st_before.registry.names())

        listed_for_before = await self.kernel.handle_rpc("plugin.list", {"thread_id": tid_before})
        self.assertTrue(listed_for_before["requires_new_thread"])

        # 5. Configure settings & allowlisted secrets
        cfg = await self.kernel.handle_rpc(
            "plugin.configure",
            {"plugin_id": "acme/demo-ext", "settings": {"greeting": "Howdy"}},
        )
        self.assertEqual(cfg["settings"]["greeting"], "Howdy")

        with self.assertRaises(errors.RpcError) as sec_err:
            await self.kernel.handle_rpc(
                "plugin.secrets.set",
                {"plugin_id": "acme/demo-ext", "secrets": {"UNDECLARED_KEY": "bad"}},
            )
        self.assertEqual(sec_err.exception.code, errors.PLUGIN_PERMISSION_DENIED)

        await self.kernel.handle_rpc(
            "plugin.secrets.set",
            {"plugin_id": "acme/demo-ext", "secrets": {"DEMO_API_KEY": "super-secret-val"}},
        )
        sec_status = await self.kernel.handle_rpc(
            "plugin.secrets.status", {"plugin_id": "acme/demo-ext"}
        )
        self.assertEqual(sec_status["keys"][0]["key"], "DEMO_API_KEY")
        self.assertTrue(sec_status["keys"][0]["configured"])
        self.assertNotIn("super-secret-val", json.dumps(sec_status))

        # 6. Thread B created AFTER install gets demo_greet tool
        t_after = await self.kernel.handle_rpc("thread.create", {"workspace_root": str(self.ws)})
        tid_after = t_after["thread_id"]
        self.assertNotEqual(t_after["frozen_toolset_digest"], digest_before)
        st_after = self.kernel.threads[tid_after]
        self.assertIn("demo_greet", st_after.registry.names())
        tool_res = await st_after.registry.dispatch("demo_greet", {"who": "Tobi"})
        self.assertTrue(tool_res.ok)
        self.assertEqual(tool_res.output, "Howdy, Tobi! key=True")

        # 7. Command registry + dynamic ext.* RPC
        cmds = await self.kernel.handle_rpc("command.list", {})
        self.assertTrue(any(c["name"] == "demo" for c in cmds["commands"]))
        cmd_out = await self.kernel.handle_rpc(
            "command.execute", {"command": "demo", "args": "hello", "thread_id": tid_after}
        )
        self.assertEqual(cmd_out["output"], "demo:hello")

        ext_out = await self.kernel.handle_rpc(
            "ext.acme.demo-ext.echo", {"msg": "ping", "thread_id": tid_after}
        )
        self.assertEqual(ext_out["echo"], "ping")
        self.assertEqual(ext_out["greeting"], "Howdy")

        # 8. Declarative UI & WebView HTTP/CSP serving
        ui_list = await self.kernel.handle_rpc("plugin.ui.list", {"slot": "inspector_tab"})
        view_ids = {v["view_id"] for v in ui_list["views"]}
        self.assertEqual(view_ids, {"demo-panel", "demo-web"})
        by_id = {v["view_id"]: v for v in ui_list["views"]}
        self.assertEqual(by_id["demo-web"]["layer"], "webview")
        self.assertEqual(by_id["demo-panel"]["layer"], "declarative")
        entry_by_id = {e["view_id"]: e for e in ui_list["entries"]}
        self.assertEqual(entry_by_id["demo-web"]["layer"], "webview")

        tree = await self.kernel.handle_rpc(
            "plugin.ui.render",
            {"plugin_id": "acme/demo-ext", "view_id": "demo-panel", "thread_id": tid_after},
        )
        self.assertEqual(tree["schema_version"], "1")
        self.assertEqual(tree["tree"]["schema_version"], "1")
        self.assertEqual(tree["plugin_id"], "acme/demo-ext")
        self.assertEqual(tree["view_id"], "demo-panel")
        acted = await self.kernel.handle_rpc(
            "plugin.ui.action",
            {
                "plugin_id": "acme/demo-ext",
                "view_id": "demo-panel",
                "action_id": "inc",
                "thread_id": tid_after,
            },
        )
        self.assertEqual(acted["tree"]["state"]["clicks"], 1)

        tok_info = await self.kernel.handle_rpc(
            "plugin.ui.token",
            {"plugin_id": "acme/demo-ext", "view_id": "demo-web", "thread_id": tid_after},
        )
        cap_tok = tok_info["token"]
        self.assertEqual(
            tok_info["url"],
            f"/plugin-ui/{cap_tok}/acme/demo-ext/demo-web/index.html",
        )
        self.assertIsInstance(tok_info.get("permissions"), dict)

        server = HttpWsServer(
            self.kernel.handle_envelope,
            port=0,
            token="master-secret-pairing-token",
            kernel=self.kernel,
        )
        port = server.start()
        expected_csp = build_plugin_ui_csp(f"http://127.0.0.1:{port}")
        try:
            # Valid capability token fetches index.html and app.js with strict dynamic CSP
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}{tok_info['url']}", timeout=5
            ) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Security-Policy"), expected_csp)
                self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertIn(b"Demo Web", resp.read())

            # Relative subresource resolves under path-prefix token without ?token=
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/plugin-ui/{cap_tok}/acme/demo-ext/demo-web/app.js",
                timeout=5,
            ) as resp_js:
                self.assertEqual(resp_js.status, 200)
                self.assertIn("javascript", resp_js.headers.get("Content-Type", ""))

            # Legacy query ?token= fallback still works
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/plugin-ui/acme/demo-ext/demo-web/app.js?token={cap_tok}",
                timeout=5,
            ) as resp_js_legacy:
                self.assertEqual(resp_js_legacy.status, 200)
                self.assertIn("javascript", resp_js_legacy.headers.get("Content-Type", ""))

            # Missing token -> 401
            with self.assertRaises(urllib.error.HTTPError) as e_missing:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/plugin-ui/acme/demo-ext/demo-web/index.html",
                    timeout=5,
                )
            self.assertEqual(e_missing.exception.code, 401)

            # Master pairing token MUST be rejected on /plugin-ui/ -> 401
            with self.assertRaises(urllib.error.HTTPError) as e_master:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/plugin-ui/acme/demo-ext/demo-web/index.html?token=master-secret-pairing-token",
                    timeout=5,
                )
            self.assertEqual(e_master.exception.code, 401)

            # Wrong view_id scope -> 401
            with self.assertRaises(urllib.error.HTTPError) as e_scope:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/plugin-ui/acme/demo-ext/other-view/index.html?token={cap_tok}",
                    timeout=5,
                )
            self.assertEqual(e_scope.exception.code, 401)

            # Path traversal blocked -> 403
            with self.assertRaises(urllib.error.HTTPError) as e_trav:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/plugin-ui/acme/demo-ext/demo-web/%2e%2e/tobi-plugin.toml?token={cap_tok}",
                    timeout=5,
                )
            self.assertEqual(e_trav.exception.code, 403)
        finally:
            server.stop()

        # 9. Disable, enable, reload, secrets delete, uninstall, source remove
        await self.kernel.handle_rpc("plugin.disable", {"plugin_id": "acme/demo-ext"})
        t_disabled = await self.kernel.handle_rpc("thread.create", {"workspace_root": str(self.ws)})
        self.assertNotIn(
            "demo_greet", self.kernel.threads[t_disabled["thread_id"]].registry.names()
        )

        await self.kernel.handle_rpc("plugin.enable", {"plugin_id": "acme/demo-ext"})
        reloaded = await self.kernel.handle_rpc("plugin.reload", {})
        self.assertTrue(reloaded["requires_new_thread"])

        del_sec = await self.kernel.handle_rpc(
            "plugin.secrets.delete", {"plugin_id": "acme/demo-ext", "keys": ["DEMO_API_KEY"]}
        )
        self.assertEqual(del_sec["removed_keys"], ["DEMO_API_KEY"])

        uninst = await self.kernel.handle_rpc("plugin.uninstall", {"plugin_id": "acme/demo-ext"})
        self.assertTrue(uninst["uninstalled"])

        rem = await self.kernel.handle_rpc("marketplace.source.remove", {"alias": "localtest"})
        self.assertTrue(rem["removed"])

    async def test_proxied_sandbox_routing_and_switch_rejection(self) -> None:
        sbx_src = self.tmp / "mock_sbx_src"
        _write_proxied_sandbox_plugin(sbx_src)
        await self.kernel.handle_rpc(
            "plugin.install",
            {"local_path": str(sbx_src), "accepted_permissions": True},
        )

        backends = await self.kernel.handle_rpc("sandbox.backend.list", {})
        bids = {b["backend_id"] for b in backends["backends"]}
        self.assertIn("local-os", bids)
        self.assertIn("mock-cloud", bids)

        # Unknown backend -> -32014
        with self.assertRaises(errors.RpcError) as cm_nf:
            await self.kernel.handle_rpc(
                "thread.create",
                {"workspace_root": str(self.ws), "sandbox_backend": "does-not-exist"},
            )
        self.assertEqual(cm_nf.exception.code, errors.SANDBOX_BACKEND_NOT_FOUND)

        # Unsupported policy -> -32012
        with self.assertRaises(errors.RpcError) as cm_pol:
            await self.kernel.handle_rpc(
                "thread.create",
                {
                    "workspace_root": str(self.ws),
                    "sandbox_backend": "mock-cloud",
                    "sandbox_policy": "danger-full-access",
                },
            )
        self.assertEqual(cm_pol.exception.code, errors.PLUGIN_PERMISSION_DENIED)

        # Create proxied thread
        thr = await self.kernel.handle_rpc(
            "thread.create",
            {
                "workspace_root": str(self.ws),
                "sandbox_backend": "mock-cloud",
                "sandbox_policy": "workspace-write",
                "approval_policy": "never",
            },
        )
        tid = thr["thread_id"]
        self.assertEqual(thr["sandbox_backend"], "mock-cloud")

        # Switching sandbox_backend on existing thread -> -32006
        with self.assertRaises(errors.RpcError) as cm_sw:
            await self.kernel.handle_rpc(
                "thread.configure",
                {"thread_id": tid, "sandbox_backend": "local-os"},
            )
        self.assertEqual(cm_sw.exception.code, errors.SANDBOX_SWITCH_FORBIDDEN)

        # fs.list / fs.read / git.status / git.diff route via proxied session
        fl = await self.kernel.handle_rpc("fs.list", {"thread_id": tid})
        self.assertEqual([e["rel_path"] for e in fl["entries"]], ["remote.txt"])
        fr = await self.kernel.handle_rpc("fs.read", {"thread_id": tid, "path": "remote.txt"})
        self.assertIn("alpha", fr["content"])
        gs = await self.kernel.handle_rpc("git.status", {"thread_id": tid})
        self.assertEqual(gs["branch"], "remote-main")
        gd = await self.kernel.handle_rpc("git.diff", {"thread_id": tid})
        self.assertIn("BETA", gd["diff"])

        # Core tools route via proxied session
        st = self.kernel.threads[tid]
        rf_res = await st.registry.dispatch("read_file", {"path": "remote.txt"})
        self.assertTrue(rf_res.ok)
        self.assertIn("alpha", rf_res.output)
        gp_res = await st.registry.dispatch("grep", {"pattern": "beta"})
        self.assertTrue(gp_res.ok)
        self.assertIn("remote.txt:2: beta", gp_res.output)
        gl_res = await st.registry.dispatch("glob", {"pattern": "*.txt"})
        self.assertTrue(gl_res.ok)
        self.assertIn("remote.txt", gl_res.output)

        # Turn checkpoint + apply_patch + turn.rollback via proxied session
        turn_started = await self.kernel.handle_rpc(
            "turn.start", {"thread_id": tid, "prompt": "edit remote"}
        )
        turn_id = turn_started["turn_id"]
        for _ in range(50):
            await asyncio.sleep(0.02)
            snap = await self.kernel.handle_rpc("thread.attach", {"thread_id": tid})
            if not snap["active_turn_id"]:
                break

        ap_res = await st.registry.dispatch(
            "apply_patch", {"path": "patched.txt", "patch": "new content"}
        )
        self.assertTrue(ap_res.ok)
        fl2 = await self.kernel.handle_rpc("fs.list", {"thread_id": tid})
        self.assertIn("patched.txt", [e["rel_path"] for e in fl2["entries"]])

        rb = await self.kernel.handle_rpc(
            "turn.rollback",
            {"thread_id": tid, "target_turn_id": turn_id, "restore_workspace": True},
        )
        self.assertTrue(rb["rolled_back"])
        fl3 = await self.kernel.handle_rpc("fs.list", {"thread_id": tid})
        self.assertEqual([e["rel_path"] for e in fl3["entries"]], ["remote.txt"])

        # Sandbox session status / suspend / resume
        s0 = await self.kernel.handle_rpc("sandbox.session.status", {"thread_id": tid})
        self.assertEqual(s0["state"], "ready")
        s1 = await self.kernel.handle_rpc("sandbox.session.suspend", {"thread_id": tid})
        self.assertEqual(s1["state"], "suspended")
        s2 = await self.kernel.handle_rpc("sandbox.session.resume", {"thread_id": tid})
        self.assertEqual(s2["state"], "ready")

    async def test_cli_flags_and_subcommands(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["--sandbox-backend", "mock-cloud", "--model", "m"])
        params = _thread_create_params(args, "/ws")
        self.assertEqual(params["sandbox_backend"], "mock-cloud")

        rest, prompt = _split_prompt(["--sandbox-backend", "mock-cloud", "fix", "bug"])
        self.assertEqual(rest, ["--sandbox-backend", "mock-cloud"])
        self.assertEqual(prompt, "fix bug")

        mkt_args = parser.parse_args(
            [
                "marketplace",
                "search",
                "cloud",
                "--capability",
                "sandbox",
                "--trust-tier",
                "verified",
            ]
        )
        self.assertEqual(mkt_args.command, "marketplace")
        self.assertEqual(mkt_args.action, "search")
        self.assertEqual(mkt_args.capability, "sandbox")

        for act in (
            "list",
            "install",
            "uninstall",
            "enable",
            "disable",
            "configure",
            "reload",
            "init",
        ):
            pa = parser.parse_args(["plugin", act])
            self.assertEqual(pa.command, "plugin")
            self.assertEqual(pa.action, act)

        scaffold_dir = self.tmp / "starter-plug"
        res = _init_plugin_scaffold(str(scaffold_dir))
        self.assertTrue(res["initialized"])
        self.assertTrue((scaffold_dir / "tobi-plugin.toml").is_file())

    async def test_phase2_themes_and_expanded_ui_slots(self) -> None:
        # Isolate user themes directory from host ~/.tobi/themes
        self.kernel.user_themes_dir = self.tmp / "user_themes"
        # 1. Pure-data theme plugin (no Python backend/sandbox -> zero Python host needed)
        theme_dir = self.tmp / "kite_theme"
        (theme_dir / "themes").mkdir(parents=True, exist_ok=True)
        (theme_dir / "tobi-plugin.toml").write_text(
            """[plugin]
id = "acme/kite-theme"
name = "Black-Eared Kite Theme"
version = "1.0.0"
description = "Pure-data dark & light themes"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"

[[capabilities.themes]]
id = "kite-dark"
name = "Kite Dark"
appearance = "dark"
file = "themes/kite-dark.json"
description = "Warm obsidian palette"

[[capabilities.themes]]
id = "kite-light"
name = "Kite Light"
appearance = "light"
file = "themes/kite-light.json"

[permissions]
theme_override = false
""",
            encoding="utf-8",
        )
        (theme_dir / "themes" / "kite-dark.json").write_text(
            json.dumps(
                {
                    "name": "Kite Dark",
                    "appearance": "dark",
                    "tokens": {"--primary": "#f59e0b", "--surface": "#121316"},
                    "ansi": {"red": "#ef4444"},
                    "syntax": {"keyword": "#fbbf24"},
                }
            ),
            encoding="utf-8",
        )
        (theme_dir / "themes" / "kite-light.json").write_text(
            json.dumps(
                {
                    "name": "Kite Light",
                    "appearance": "light",
                    "tokens": {"--primary": "#b45309", "--surface": "#fafaf9"},
                }
            ),
            encoding="utf-8",
        )

        await self.kernel.handle_rpc(
            "plugin.install",
            {"local_path": str(theme_dir), "accepted_permissions": True},
        )
        self.assertFalse(self.kernel.plugin_host.is_running)

        tlist = await self.kernel.handle_rpc("theme.list", {})
        tids = {t["id"] for t in tlist["themes"]}
        self.assertEqual(tids, {"acme/kite-theme:kite-dark", "acme/kite-theme:kite-light"})

        tdark = await self.kernel.handle_rpc("theme.list", {"appearance": "dark"})
        self.assertEqual(len(tdark["themes"]), 1)

        tdetail = await self.kernel.handle_rpc("theme.get", {"theme_id": "kite-dark"})
        self.assertEqual(tdetail["tokens"]["--primary"], "#f59e0b")
        self.assertEqual(tdetail["ansi"]["red"], "#ef4444")

        # Unsafe CSS / unknown token rejected
        with self.assertRaises(errors.RpcError) as cm_bad_tok:
            await self.kernel.handle_rpc("theme.override", {"tokens": {"--not-a-token": "#fff"}})
        self.assertEqual(cm_bad_tok.exception.code, errors.INVALID_PARAMS)

        with self.assertRaises(errors.RpcError) as cm_unsafe:
            await self.kernel.handle_rpc(
                "theme.override", {"tokens": {"--primary": "url(https://evil.example/x)"}}
            )
        self.assertEqual(cm_unsafe.exception.code, errors.INVALID_PARAMS)

        # Plugin without theme_override=true denied
        with self.assertRaises(errors.RpcError) as cm_perm:
            await self.kernel.handle_rpc(
                "theme.override",
                {"plugin_id": "acme/kite-theme", "tokens": {"--primary": "#ffffff"}},
            )
        self.assertEqual(cm_perm.exception.code, errors.PLUGIN_PERMISSION_DENIED)

        # 2. Expanded slots + theme_override=true plugin
        studio_dir = self.tmp / "appearance_studio"
        (studio_dir / "studio").mkdir(parents=True, exist_ok=True)
        (studio_dir / "ui_dist").mkdir(parents=True, exist_ok=True)
        (studio_dir / "ui_dist" / "pet.html").write_text(
            "<!doctype html><html><body>Kite Pet</body></html>", encoding="utf-8"
        )
        (studio_dir / "tobi-plugin.toml").write_text(
            """[plugin]
id = "acme/appearance-studio"
name = "Appearance Studio"
version = "1.0.0"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"

[capabilities.backend]
entry = "studio.plugin:app"

[capabilities.frontend]
[[capabilities.frontend.declarative_views]]
id = "studio-side"
slot = "side_panel"
title = "Studio"
default_pinned = true

[[capabilities.frontend.declarative_views]]
id = "studio-settings"
slot = "settings_section"
title = "Studio Tweaks"
settings_group = "appearance"

[[capabilities.frontend.webview_slots]]
id = "kite-pet"
slot = "composer_companion"
title = "Kite Companion"
assets_dir = "ui_dist"
entry_html = "pet.html"

[permissions]
theme_override = true
""",
            encoding="utf-8",
        )
        (studio_dir / "studio" / "__init__.py").write_text("", encoding="utf-8")
        (studio_dir / "studio" / "plugin.py").write_text(
            """from tobi_plugin_sdk import PluginApp, PluginUiTree, text

app = PluginApp()

@app.view("studio-side", slot="side_panel", title="Studio", default_pinned=True)
async def render_side(ctx):
    return PluginUiTree(view_id="studio-side", root=text("side"))

@app.view("studio-settings", slot="settings_section", title="Studio Tweaks", settings_group="appearance")
async def render_settings(ctx):
    return PluginUiTree(view_id="studio-settings", root=text("settings"))
""",
            encoding="utf-8",
        )

        await self.kernel.handle_rpc(
            "plugin.install",
            {"local_path": str(studio_dir), "accepted_permissions": True},
        )
        ov = await self.kernel.handle_rpc(
            "theme.override",
            {"plugin_id": "acme/appearance-studio", "tokens": {"--primary": "#22c55e"}},
        )
        self.assertEqual(ov["overrides"]["--primary"], "#22c55e")

        cleared = await self.kernel.handle_rpc("theme.clear_override", {})
        self.assertTrue(cleared["cleared"])
        self.assertEqual(cleared["overrides"], {})

        side_views = await self.kernel.handle_rpc(
            "plugin.ui.list", {"slot": "workbench.side_panel"}
        )
        self.assertEqual(len(side_views["views"]), 1)
        self.assertEqual(side_views["entries"][0]["canonical_slot"], "workbench.side_panel")
        self.assertTrue(side_views["views"][0]["default_pinned"])

        sec_views = await self.kernel.handle_rpc("plugin.ui.list", {"slot": "settings_section"})
        self.assertEqual(sec_views["views"][0]["settings_group"], "appearance")
        self.assertEqual(sec_views["entries"][0]["canonical_slot"], "settings.section")

        pet_tok = await self.kernel.handle_rpc(
            "plugin.ui.token",
            {"plugin_id": "acme/appearance-studio", "view_id": "kite-pet"},
        )
        self.assertEqual(pet_tok["slot"], "composer_companion")
        self.assertEqual(
            pet_tok["url"],
            f"/plugin-ui/{pet_tok['token']}/acme/appearance-studio/kite-pet/pet.html",
        )

        # 3. Protected Core Slot rejection (-32012) via plugin.ui.list and manifest install
        with self.assertRaises(errors.RpcError) as cm_core_list:
            await self.kernel.handle_rpc("plugin.ui.list", {"slot": "core.approval_modal"})
        self.assertEqual(cm_core_list.exception.code, errors.PLUGIN_PERMISSION_DENIED)

        core_plug = self.tmp / "bad_core_plug"
        core_plug.mkdir(parents=True, exist_ok=True)
        (core_plug / "tobi-plugin.toml").write_text(
            """[plugin]
id = "acme/bad-core"
name = "Bad Core Target"
version = "1.0.0"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"

[capabilities.frontend]
[[capabilities.frontend.declarative_views]]
id = "hijack"
slot = "core.approval_modal"
""",
            encoding="utf-8",
        )
        with self.assertRaises(errors.RpcError) as cm_core_inst:
            await self.kernel.handle_rpc(
                "plugin.install",
                {"local_path": str(core_plug), "accepted_permissions": True},
            )
        self.assertEqual(cm_core_inst.exception.code, errors.PLUGIN_PERMISSION_DENIED)

        # 4. Keyed conversation.tool_call lookup & single/keyed conflict diagnostics
        tool_card_a = self.tmp / "tool_card_a"
        (tool_card_a / "card_a").mkdir(parents=True, exist_ok=True)
        (tool_card_a / "tobi-plugin.toml").write_text(
            """[plugin]
id = "acme/card-a"
name = "Card A"
version = "1.0.0"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"

[capabilities.frontend]
[[capabilities.frontend.declarative_views]]
id = "echo-card"
slot = "conversation.tool_call"
slot_mode = "keyed"
slot_key = "demo_echo"
order = 10
""",
            encoding="utf-8",
        )
        tool_card_b = self.tmp / "tool_card_b"
        tool_card_b.mkdir(parents=True, exist_ok=True)
        (tool_card_b / "tobi-plugin.toml").write_text(
            """[plugin]
id = "acme/card-b"
name = "Card B"
version = "1.0.0"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"

[capabilities.frontend]
[[capabilities.frontend.declarative_views]]
id = "echo-card-b"
slot = "conversation.tool_call"
slot_mode = "keyed"
slot_key = "demo_echo"
order = 20
""",
            encoding="utf-8",
        )
        await self.kernel.handle_rpc(
            "plugin.install",
            {"local_path": str(tool_card_a), "accepted_permissions": True},
        )
        await self.kernel.handle_rpc(
            "plugin.install",
            {"local_path": str(tool_card_b), "accepted_permissions": True},
        )
        keyed_res = await self.kernel.handle_rpc(
            "plugin.ui.list",
            {"slot": "conversation.tool_call", "slot_key": "demo_echo"},
        )
        self.assertEqual(len(keyed_res["entries"]), 1)
        self.assertEqual(keyed_res["entries"][0]["slot_key"], "demo_echo")
        self.assertEqual(len(keyed_res["conflicts"]), 1)
        self.assertEqual(keyed_res["conflicts"][0]["slot_mode"], "keyed")
        self.assertEqual(keyed_res["conflicts"][0]["slot_key"], "demo_echo")

    async def test_reload_command_and_thread_reload(self) -> None:
        # 1. Verify /reload is registered in command.list
        cmds = await self.kernel.handle_rpc("command.list", {})
        reload_cmd = next((c for c in cmds["commands"] if c["name"] == "reload"), None)
        self.assertIsNotNone(reload_cmd)
        self.assertIn("reload-plugins", reload_cmd["aliases"])

        # 2. Create Thread A with a proxied sandbox and run a turn so it has history
        sbx_src = self.tmp / "reload_sbx_src"
        _write_proxied_sandbox_plugin(sbx_src)
        await self.kernel.handle_rpc(
            "plugin.install",
            {"local_path": str(sbx_src), "accepted_permissions": True},
        )

        thr_a = await self.kernel.handle_rpc(
            "thread.create",
            {
                "workspace_root": str(self.ws),
                "sandbox_backend": "mock-cloud",
                "sandbox_policy": "workspace-write",
                "approval_policy": "never",
            },
        )
        tid_a = thr_a["thread_id"]
        digest_a = thr_a["frozen_toolset_digest"]
        st_a = self.kernel.threads[tid_a]
        sbx_session_a = st_a.sandbox_session

        await self.kernel.handle_rpc(
            "turn.start", {"thread_id": tid_a, "prompt": "hello before reload"}
        )
        for _ in range(50):
            await asyncio.sleep(0.02)
            snap_a = await self.kernel.handle_rpc("thread.attach", {"thread_id": tid_a})
            if not snap_a["active_turn_id"]:
                break
        self.assertEqual(len(st_a.engine.ledger), 1)

        # 3. Install a new tool plugin + update AGENTS.md while Thread A is open
        plug_src = self.tmp / "reload_demo_ext"
        _write_backend_ui_plugin(plug_src)
        await self.kernel.handle_rpc(
            "plugin.install",
            {"local_path": str(plug_src), "accepted_permissions": True},
        )
        (self.ws / "AGENTS.md").write_text("# Updated Rules\nBe extra concise.\n", encoding="utf-8")

        # 4. /reload (runtime-only mode) leaves Thread A immutable & reports deltas
        res_rt = await self.kernel.handle_rpc(
            "command.execute",
            {"command": "reload", "args": "", "thread_id": tid_a},
        )
        self.assertEqual(res_rt["kind"], "message")
        self.assertTrue(res_rt["toolset_changed"])
        self.assertTrue(res_rt["static_prefix_changed"])
        self.assertEqual(res_rt["apply_hint"], "/reload --apply")
        self.assertEqual(st_a.registry.digest_value, digest_a)
        self.assertNotIn("demo_greet", st_a.registry.names())

        # 5. Active-turn guard: reject thread.reload with -32003 when turn is running
        st_a.active_turn_id = "turn_fake_active"
        try:
            with self.assertRaises(errors.RpcError) as cm_busy:
                await self.kernel.handle_rpc("thread.reload", {"thread_id": tid_a})
            self.assertEqual(cm_busy.exception.code, errors.TURN_ALREADY_RUNNING)
        finally:
            st_a.active_turn_id = None

        # 6. /reload-plugins --apply triggers thread.reload -> seamless continuation thread
        res_apply = await self.kernel.handle_rpc(
            "command.execute",
            {"command": "reload-plugins", "args": "--apply", "thread_id": tid_a},
        )
        self.assertEqual(res_apply["kind"], "action")
        self.assertEqual(res_apply["action"], "switch_thread")
        tid_b = res_apply["thread_id"]
        self.assertNotEqual(tid_b, tid_a)
        self.assertEqual(res_apply["parent_thread_id"], tid_a)
        self.assertTrue(res_apply["toolset_changed"])
        self.assertTrue(res_apply["static_prefix_changed"])
        self.assertFalse(res_apply["kv_penalty_free"])
        self.assertEqual(res_apply["sandbox_backend"], "mock-cloud")
        self.assertEqual(res_apply["sandbox_policy"], "workspace-write")

        # Thread B has new tool + updated static prefix + preserved history + same sandbox session
        st_b = self.kernel.threads[tid_b]
        self.assertIn("demo_greet", st_b.registry.names())
        self.assertIn("Updated Rules", st_b.static_prefix)
        self.assertEqual(len(st_b.engine.ledger), 1)
        self.assertEqual(st_b.sandbox_backend, "mock-cloud")
        self.assertIsNotNone(st_b.sandbox_session)
        self.assertEqual(st_b.sandbox_session.backend_id, sbx_session_a.backend_id)

        # Thread A remains completely untouched
        self.assertEqual(st_a.registry.digest_value, digest_a)
        self.assertNotIn("demo_greet", st_a.registry.names())

        # 7. Calling thread.reload again with no changes reports kv_penalty_free=True
        res_noop = await self.kernel.handle_rpc(
            "thread.reload", {"thread_id": tid_b, "reload_plugins": False}
        )
        self.assertFalse(res_noop["toolset_changed"])
        self.assertFalse(res_noop["static_prefix_changed"])
        self.assertTrue(res_noop["kv_penalty_free"])

        # 8. Force expired TTL -> kv_penalty_free=True even if prefix changes
        st_c = self.kernel.threads[res_noop["thread_id"]]
        st_c.cost_model.last_llm_call_ts = 0.0
        (self.ws / "AGENTS.md").write_text("# Even Newer Rules\n", encoding="utf-8")
        res_ttl = await self.kernel.handle_rpc(
            "thread.reload", {"thread_id": st_c.thread_id, "reload_plugins": False}
        )
        self.assertTrue(res_ttl["static_prefix_changed"])
        self.assertTrue(res_ttl["ttl_expired"])
        self.assertTrue(res_ttl["kv_penalty_free"])

    async def test_reload_and_fork_preserve_settings_and_dry_reload_no_false_positive(
        self,
    ) -> None:
        (self.ws / ".tobi").mkdir(parents=True, exist_ok=True)
        (self.ws / ".tobi" / "config.toml").write_text(
            '[shell]\npreferred = "pwsh"\n\n[tools]\nrequire_read_before_edit = true\nshell_timeout_s = 42.5\n',
            encoding="utf-8",
        )
        extra_root = self.tmp / "extra_ctx"
        extra_root.mkdir(parents=True, exist_ok=True)

        created = await self.kernel.handle_rpc(
            "thread.create",
            {
                "workspace_root": str(self.ws),
                "additional_roots": [str(extra_root)],
                "reasoning_effort": "high",
                "plan_mode": True,
                "llm_auto_approve": True,
            },
        )
        tid_a = created["thread_id"]
        st_a = self.kernel.threads[tid_a]
        st_a.allow_thread_tools.add("custom_allowed_tool")

        # Dry /reload (without --apply) should report zero changes when nothing changed.
        dry = await self.kernel.handle_rpc(
            "command.execute",
            {"command": "reload", "args": "", "thread_id": tid_a},
        )
        self.assertEqual(dry["kind"], "message")
        self.assertFalse(dry["toolset_changed"])
        self.assertFalse(dry["static_prefix_changed"])

        # /reload --apply preserves session flags, reasoning_effort, shell_pref, and tools config.
        reloaded = await self.kernel.handle_rpc(
            "thread.reload", {"thread_id": tid_a, "reload_plugins": False}
        )
        tid_b = reloaded["thread_id"]
        self.assertFalse(reloaded["toolset_changed"])
        self.assertFalse(reloaded["static_prefix_changed"])
        st_b = self.kernel.threads[tid_b]
        row_b = self.kernel.store.get_thread(tid_b) or {}
        snap_b = self.kernel._thread_snapshot(st_b)
        for source in (
            {
                "reasoning_effort": st_b.reasoning_effort,
                "plan_mode": st_b.plan_mode,
                "goal_mode": st_b.goal_mode,
                "llm_auto_approve": st_b.llm_auto_approve,
            },
            row_b,
            snap_b,
        ):
            self.assertEqual(source["reasoning_effort"], "high")
            self.assertTrue(bool(source["plan_mode"]))
            self.assertFalse(bool(source["goal_mode"]))
            self.assertTrue(bool(source["llm_auto_approve"]))
        self.assertIsNone(snap_b["subagent_meta"])
        self.assertIn("custom_allowed_tool", st_b.allow_thread_tools)
        self.assertEqual(st_b.sandbox.user_shell_pref, "pwsh")
        self.assertTrue(st_b.registry.require_read_before_edit)
        self.assertEqual(st_b.registry.shell_timeout_s, 42.5)

        # thread.fork also preserves session flags, reasoning_effort, shell_pref, and tools config.
        forked = await self.kernel.handle_rpc("thread.fork", {"thread_id": tid_b})
        tid_c = forked["thread_id"]
        st_c = self.kernel.threads[tid_c]
        self.assertEqual(st_c.reasoning_effort, "high")
        self.assertTrue(st_c.plan_mode)
        self.assertTrue(st_c.llm_auto_approve)
        self.assertIn("custom_allowed_tool", st_c.allow_thread_tools)
        self.assertEqual(st_c.sandbox.user_shell_pref, "pwsh")
        self.assertTrue(st_c.registry.require_read_before_edit)
        self.assertEqual(st_c.registry.shell_timeout_s, 42.5)

    async def test_unified_mention_system_and_turn_attachments(self) -> None:
        from tobi_core.types import TurnMeta

        # 1. Populate workspace files, rules, skills, archive, prior thread, plugin + marketplace hint
        (self.ws / "src").mkdir(parents=True, exist_ok=True)
        (self.ws / "src" / "main.py").write_text(
            "def greet():\n    return 'hello from main'\n", encoding="utf-8"
        )
        (self.ws / "AGENTS.md").write_text(
            "# Workspace Rule\nAlways run tests.\n", encoding="utf-8"
        )
        (self.ws / ".tobi" / "rules").mkdir(parents=True, exist_ok=True)
        (self.ws / ".tobi" / "rules" / "style.md").write_text(
            "# Style Rule\nKeep functions small.\n", encoding="utf-8"
        )
        (self.ws / ".tobi" / "skills" / "deploy").mkdir(parents=True, exist_ok=True)
        (self.ws / ".tobi" / "skills" / "deploy" / "SKILL.md").write_text(
            "---\nname: deploy\ndescription: Deploy cleanly to staging.\n---\n# Deploy\nRun staging checks.\n",
            encoding="utf-8",
        )

        # Install a Stable Tier plugin declaring [[capabilities.mentions]] + [[capabilities.skills]]
        plug_dir = self.tmp / "kb_mention_plug"
        (plug_dir / "kb_ext").mkdir(parents=True, exist_ok=True)
        (plug_dir / "skills" / "kb-triage").mkdir(parents=True, exist_ok=True)
        (plug_dir / "skills" / "kb-triage" / "SKILL.md").write_text(
            "---\nname: kb-triage\ndescription: Triage knowledge base articles.\n---\n# KB Triage\nCheck KB first.\n",
            encoding="utf-8",
        )
        (plug_dir / "tobi-plugin.toml").write_text(
            """[plugin]
id = "acme/kb-mention"
name = "Acme KB"
version = "1.0.0"
description = "Search team knowledge base"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.backend]
entry = "kb_ext.plugin:app"

[capabilities.skills]
paths = ["skills"]

[[capabilities.mentions]]
prefix = "kb"
title = "Knowledge Base"
description = "Search docs via @kb:"
icon = "menu_book"

[permissions]
fs_read = false
fs_write = false
network_hosts = []
spawn_subprocesses = false
sandbox_exec = false
rpc_read_thread = false
rpc_write_thread = false
kernel_in_process = false
""",
            encoding="utf-8",
        )
        (plug_dir / "kb_ext" / "__init__.py").write_text("", encoding="utf-8")
        (plug_dir / "kb_ext" / "plugin.py").write_text(
            """from __future__ import annotations

from tobi_plugin_sdk import MentionContent, MentionItem, PluginApp

app = PluginApp()

DOCS = {
    "auth-flow": ("Auth Flow Spec", "OAuth2 PKCE flow uses short-lived tokens."),
    "billing-faq": ("Billing FAQ", "Invoices close on the 1st UTC."),
}


@app.mention_provider("kb", title="Knowledge Base", description="Search team KB", icon="menu_book")
class KbProvider:
    async def search(self, ctx, query: str) -> list[MentionItem]:
        q = query.strip().lower()
        out = []
        for doc_id, (title, body) in DOCS.items():
            if not q or q in doc_id or q in title.lower():
                out.append(
                    MentionItem(
                        id=doc_id,
                        label=title,
                        description=body[:60],
                        icon="article",
                        prefix=ctx.prefix,
                        metadata={"source": "kb"},
                    )
                )
        return out

    async def resolve(self, ctx, item_id: str) -> MentionContent:
        title, body = DOCS[item_id]
        return MentionContent(
            id=item_id,
            label=title,
            text=f"# {title}\\n{body}",
            metadata={"source": "kb", "doc_id": item_id},
        )
""",
            encoding="utf-8",
        )
        await self.kernel.handle_rpc(
            "plugin.install",
            {"local_path": str(plug_dir), "accepted_permissions": True},
        )

        # Register an uninstalled marketplace source declaring "mentions" capability -> hint!
        hint_mkt = self.tmp / "mention_hint_mkt"
        hint_mkt.mkdir(parents=True, exist_ok=True)
        (hint_mkt / "index.json").write_text(
            json.dumps(
                {
                    "schema_version": "1",
                    "source_name": "Mention Hint Marketplace",
                    "updated_at": "2026-12-13T00:00:00Z",
                    "plugins": [
                        {
                            "id": "acme/jira-mentions",
                            "name": "Acme Jira Mentions",
                            "publisher": "acme",
                            "summary": "Search Jira tickets with @jira:",
                            "license": "Apache-2.0",
                            "trust_tier": "verified",
                            "capabilities": ["backend", "mentions"],
                            "tags": ["jira"],
                            "latest": "1.0.0",
                            "versions": {
                                "1.0.0": {
                                    "plugin_api": "1",
                                    "tier": "stable",
                                    "python_requires": ">=3.11",
                                    "source": {
                                        "kind": "git",
                                        "url": "https://example.invalid/jira.git",
                                        "commit": "a" * 40,
                                        "subdir": ".",
                                    },
                                }
                            },
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        _init_git_repo(hint_mkt)
        await self.kernel.handle_rpc(
            "marketplace.source.add",
            {"alias": "hint-mkt", "url": str(hint_mkt), "branch": "main", "sync": True},
        )

        # Create a prior conversation thread + folded summary + active thread with archive step
        prior = await self.kernel.handle_rpc(
            "thread.create", {"workspace_root": str(self.ws), "title": "Auth Design"}
        )
        prior_tid = prior["thread_id"]
        self.kernel._emit(
            prior_tid,
            "item.completed",
            {
                "turn_id": "t_prior",
                "item_id": "itm_fold_1",
                "kind": "folded_segment",
                "status": "completed",
                "segment": {"id": "seg_1", "summary": "Decided on OAuth2 PKCE"},
            },
        )

        captured_prompts: list[str] = []

        async def _capture_runner(**kwargs):
            captured_prompts.append(str(kwargs.get("prompt") or ""))
            return {
                "assistant_text": "Processed attachments cleanly.",
                "tool_calls": [],
                "usage": {"prompt_tokens": 50, "completion_tokens": 12},
            }

        self.kernel.agent_runner = _capture_runner
        cur = await self.kernel.handle_rpc(
            "thread.create", {"workspace_root": str(self.ws), "title": "Mention Active"}
        )
        tid = cur["thread_id"]
        st = self.kernel.threads[tid]
        static_before = st.static_prefix
        digest_before = st.frozen_toolset_digest

        self.archive.archive_step(
            tid,
            TurnMeta(step=4, commands=["pytest -q"], returncodes=[1], tool_name="shell", ok=False),
            "AssertionError: expected 200 got 401",
        )

        # 2. mention.search across all scopes
        all_res = await self.kernel.handle_rpc(
            "mention.search", {"thread_id": tid, "scope": "all", "query": ""}
        )
        self.assertIn("files", all_res["groups"])
        self.assertTrue(any(f["ref"] == "src/main.py" for f in all_res["groups"]["files"]))
        self.assertTrue(any(r["ref"] == ".tobi/rules/style.md" for r in all_res["groups"]["rules"]))
        self.assertTrue(any(c["ref"] == prior_tid for c in all_res["groups"]["conversations"]))
        self.assertTrue(any(s["label"] == "deploy" for s in all_res["groups"]["skills"]))
        self.assertTrue(any(s["label"] == "kb-triage" for s in all_res["groups"]["skills"]))
        self.assertTrue(any(a["ref"] == "step_4" for a in all_res["groups"]["archive"]))
        self.assertTrue(any(p["ref"] == "acme/kb-mention" for p in all_res["groups"]["plugins"]))
        self.assertTrue(
            any(
                p["plugin_id"] == "acme/kb-mention" and p["prefix"] == "kb"
                for p in all_res["providers"]
            )
        )
        self.assertTrue(
            any(h["plugin_id"] == "acme/jira-mentions" for h in all_res["marketplace_hints"])
        )

        # 3. mention.search routing via @kb: prefix
        kb_res = await self.kernel.handle_rpc(
            "mention.search", {"thread_id": tid, "scope": "all", "query": "kb:auth"}
        )
        self.assertEqual(kb_res["scope"], "plugin_provider")
        self.assertEqual(kb_res["prefix"], "kb")
        self.assertEqual(len(kb_res["items"]), 1)
        self.assertEqual(kb_res["items"][0]["ref"], "auth-flow")

        # 4. mention.resolve across all 7 kinds + traversal guard
        r_file = await self.kernel.handle_rpc(
            "mention.resolve", {"kind": "file", "ref": "src/main.py", "thread_id": tid}
        )
        self.assertIn("hello from main", r_file["content"])
        r_rule = await self.kernel.handle_rpc(
            "mention.resolve", {"kind": "rule", "ref": ".tobi/rules/style.md", "thread_id": tid}
        )
        self.assertIn("Keep functions small", r_rule["content"])
        r_conv = await self.kernel.handle_rpc(
            "mention.resolve", {"kind": "conversation", "ref": prior_tid}
        )
        self.assertIn("OAuth2 PKCE", r_conv["content"])
        r_skill = await self.kernel.handle_rpc(
            "mention.resolve",
            {"kind": "skill", "ref": "acme/kb-mention:kb-triage", "thread_id": tid},
        )
        self.assertIn("Check KB first", r_skill["content"])
        r_arch = await self.kernel.handle_rpc(
            "mention.resolve", {"kind": "archive_step", "ref": "step_4", "thread_id": tid}
        )
        self.assertIn("AssertionError", r_arch["content"])
        r_plug = await self.kernel.handle_rpc(
            "mention.resolve", {"kind": "plugin", "ref": "acme/kb-mention"}
        )
        self.assertIn("@kb:", r_plug["content"])
        r_pitem = await self.kernel.handle_rpc(
            "mention.resolve",
            {
                "kind": "plugin_item",
                "ref": "auth-flow",
                "plugin_id": "acme/kb-mention",
                "prefix": "kb",
                "thread_id": tid,
            },
        )
        self.assertIn("OAuth2 PKCE flow", r_pitem["content"])

        with self.assertRaises(errors.RpcError) as esc:
            await self.kernel.handle_rpc(
                "mention.resolve", {"kind": "file", "ref": "../outside.txt", "thread_id": tid}
            )
        self.assertEqual(esc.exception.code, errors.PATH_OUTSIDE_WORKSPACE)

        # 5. turn.start with attachments auto-resolves & appends to user turn ONLY (KV-safe)
        turn_res = await self.kernel.handle_rpc(
            "turn.start",
            {
                "thread_id": tid,
                "prompt": "Summarize the auth flow and main.py",
                "attachments": [
                    {"kind": "file", "ref": "src/main.py"},
                    {
                        "kind": "plugin_item",
                        "ref": "auth-flow",
                        "plugin_id": "acme/kb-mention",
                        "prefix": "kb",
                    },
                    {"kind": "archive_step", "ref": "step_4"},
                ],
            },
        )
        if st.active_task is not None:
            await st.active_task
        self.assertEqual(len(turn_res["attachments"]), 3)
        self.assertEqual(len(captured_prompts), 1)
        sent = captured_prompts[0]
        self.assertTrue(sent.startswith("Summarize the auth flow and main.py"))
        self.assertIn("<attached_context>", sent)
        self.assertIn("hello from main", sent)
        self.assertIn("OAuth2 PKCE flow", sent)
        self.assertIn("AssertionError: expected 200 got 401", sent)
        # Hard invariants #1 & #2: static_prefix & frozen_toolset_digest untouched!
        self.assertEqual(st.static_prefix, static_before)
        self.assertEqual(st.frozen_toolset_digest, digest_before)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
