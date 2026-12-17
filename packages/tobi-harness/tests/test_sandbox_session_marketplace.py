"""Tests for SandboxBackend/SandboxSession, SandboxBackendRegistry, and MarketplaceManager."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
import tempfile
import tomllib
import unittest
from pathlib import Path
from typing import Any

from tobi_core.seams import SandboxBackend, SandboxSession
from tobi_core.seams import SandboxLauncher as SandboxLauncherProto
from tobi_core.types import (
    PluginUiItem,
    PluginUiNode,
    PluginUiTree,
    SandboxBackendInfo,
    SandboxCapabilities,
    SandboxSessionStatus,
)

from tobi_harness.errors import METHOD_NOT_FOUND, RpcError
from tobi_harness.plugins.marketplace import MarketplaceManager, validate_index
from tobi_harness.sandbox.launcher import SandboxLauncher
from tobi_harness.sandbox.session import (
    LocalOsSandboxBackend,
    LocalOsSandboxSession,
    ProxiedSandboxBackend,
    ProxiedSandboxSession,
    SandboxBackendRegistry,
)
from tobi_harness.sandbox.subproc import run_sync

PLUGIN_NOT_FOUND = -32009
PLUGIN_PERMISSION_DENIED = -32012
SANDBOX_BACKEND_NOT_FOUND = -32014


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
    if not (path / "README.md").exists():
        (path / "README.md").write_text("init\n", encoding="utf-8")
    _git(path, "add", "-A")
    _git(path, "commit", "-m", "initial commit")
    return _git(path, "rev-parse", "HEAD")


class _MockProxiedSupervisor:
    """In-memory fake PluginHostSupervisor implementing sandbox_* methods."""

    def __init__(self, *, omit_batch_ops: bool = False, omit_native_ckpt: bool = False) -> None:
        self.omit_batch_ops = omit_batch_ops
        self.omit_native_ckpt = omit_native_ckpt
        self.files: dict[str, bytes] = {}
        self.state = "ready"
        self.calls: list[str] = []
        self.checkpoints: dict[str, dict[str, bytes]] = {}
        self.is_git = False

    def list_sandbox_backends(self) -> list[dict[str, Any]]:
        return [
            {
                "plugin_id": "acme/cloud-devbox",
                "backend_id": "acme-cloud-devbox",
                "kind": "remote_cloud",
                "fs_mode": "proxied",
                "supported_policies": ["read-only", "workspace-write"],
                "supports_network_isolation": True,
                "supports_ro_git": True,
                "supports_native_checkpoint": not self.omit_native_ckpt,
                "supports_suspend_resume": True,
                "supports_grep": not self.omit_batch_ops,
                "supports_glob": not self.omit_batch_ops,
                "supports_apply_patch": not self.omit_batch_ops,
            }
        ]

    async def sandbox_session_create(
        self,
        backend_id: str,
        *,
        thread_id: str,
        workspace_root: str = "",
        policy: str = "workspace-write",
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.calls.append("sandbox.session.create")
        return {
            "session_id": f"{backend_id}:{thread_id}",
            "backend_id": backend_id,
            "state": "ready",
            "fs_mode": "proxied",
            "workspace_handle": "ws_remote_123",
            "supports_grep": not self.omit_batch_ops,
            "supports_glob": not self.omit_batch_ops,
            "supports_apply_patch": not self.omit_batch_ops,
        }

    async def sandbox_session_status(self, session_id: str) -> dict[str, Any]:
        self.calls.append("sandbox.session.status")
        return {"session_id": session_id, "state": self.state, "health": {"cpu": 0.1}}

    async def sandbox_session_suspend(self, session_id: str) -> dict[str, Any]:
        self.calls.append("sandbox.session.suspend")
        self.state = "suspended"
        return {"session_id": session_id, "state": "suspended"}

    async def sandbox_session_resume(self, session_id: str) -> dict[str, Any]:
        self.calls.append("sandbox.session.resume")
        self.state = "ready"
        return {"session_id": session_id, "state": "ready"}

    async def sandbox_session_destroy(self, session_id: str) -> dict[str, Any]:
        self.calls.append("sandbox.session.destroy")
        self.state = "destroyed"
        return {"session_id": session_id, "destroyed": True}

    async def sandbox_exec_start(self, session_id: str, req: dict[str, Any]) -> dict[str, Any]:
        self.calls.append("sandbox.exec.start")
        cmd = req.get("command") or " ".join(req.get("argv") or [])
        if cmd.startswith("git "):
            return {
                "exit_code": 0,
                "stdout": "deadbeef" * 5,
                "stderr": "",
                "timed_out": False,
                "duration_s": 0.01,
            }
        return {
            "exit_code": 0,
            "stdout": f"ran:{cmd}",
            "stderr": "",
            "timed_out": False,
            "duration_s": 0.01,
        }

    async def sandbox_exec_cancel(self, session_id: str, exec_id: str) -> dict[str, Any]:
        self.calls.append("sandbox.exec.cancel")
        return {"cancelled": True}

    async def sandbox_fs_list(self, session_id: str, path: str = ".") -> list[dict[str, Any]]:
        self.calls.append("sandbox.fs.list")
        prefix = "" if path in (".", "") else path.strip("/") + "/"
        out = []
        for fp, data in sorted(self.files.items()):
            if prefix and not fp.startswith(prefix):
                continue
            out.append(
                {
                    "name": fp.rsplit("/", 1)[-1],
                    "path": fp,
                    "is_dir": False,
                    "is_file": True,
                    "size": len(data),
                    "mtime": 1.0,
                }
            )
        return out

    async def sandbox_fs_stat(self, session_id: str, path: str) -> dict[str, Any]:
        self.calls.append("sandbox.fs.stat")
        if path in self.files:
            return {
                "path": path,
                "exists": True,
                "is_dir": False,
                "is_file": True,
                "size": len(self.files[path]),
            }
        return {"path": path, "exists": False, "is_dir": False, "is_file": False, "size": 0}

    async def sandbox_fs_read(
        self, session_id: str, path: str, *, binary: bool = False
    ) -> bytes | str:
        self.calls.append("sandbox.fs.read")
        raw = self.files[path]
        return raw if binary else raw.decode("utf-8", errors="replace")

    async def sandbox_fs_write(
        self, session_id: str, path: str, content: str | bytes, *, binary: bool = False
    ) -> dict[str, Any]:
        self.calls.append("sandbox.fs.write")
        self.files[path] = (
            bytes(content) if isinstance(content, (bytes, bytearray)) else content.encode("utf-8")
        )
        return {"path": path, "written": True}

    async def sandbox_fs_delete(self, session_id: str, path: str) -> bool:
        self.calls.append("sandbox.fs.delete")
        return self.files.pop(path, None) is not None

    async def sandbox_fs_apply_patch(self, session_id: str, patch: str) -> dict[str, Any]:
        self.calls.append("sandbox.fs.apply_patch")
        if self.omit_batch_ops:
            raise RpcError(METHOD_NOT_FOUND, "fs_apply_patch not implemented by sandbox")
        return {"ok": True, "applied_files": ["src/app.py"], "output": "patched via single-RTT"}

    async def sandbox_fs_grep(
        self,
        session_id: str,
        pattern: str,
        path: str = ".",
        *,
        regex: bool = True,
        max_matches: int = 500,
    ) -> list[dict[str, Any]]:
        self.calls.append("sandbox.fs.grep")
        if self.omit_batch_ops:
            raise RpcError(METHOD_NOT_FOUND, "fs_grep not implemented by sandbox")
        return [{"path": "src/app.py", "line": 1, "text": f"matched {pattern}"}]

    async def sandbox_fs_glob(self, session_id: str, pattern: str, path: str = ".") -> list[str]:
        self.calls.append("sandbox.fs.glob")
        if self.omit_batch_ops:
            raise RpcError(METHOD_NOT_FOUND, "fs_glob not implemented by sandbox")
        return ["src/app.py"]

    async def sandbox_git_status(self, session_id: str) -> dict[str, Any]:
        self.calls.append("sandbox.git.status")
        return {
            "branch": "main",
            "clean": True,
            "staged": [],
            "modified": ["src/app.py"],
            "untracked": [],
        }

    async def sandbox_git_diff(
        self,
        session_id: str,
        *,
        staged: bool = False,
        path: str | None = None,
        base: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append("sandbox.git.diff")
        return {"diff": "+hello\n", "files": ["src/app.py"]}

    async def sandbox_checkpoint_create(self, session_id: str, turn_id: str) -> dict[str, Any]:
        self.calls.append("sandbox.checkpoint.create")
        if self.omit_native_ckpt:
            raise RpcError(METHOD_NOT_FOUND, "checkpoint_create not implemented")
        cid = f"native_ckpt_{turn_id}"
        self.checkpoints[cid] = dict(self.files)
        return {"checkpoint_id": cid, "turn_id": turn_id, "strategy": "native"}

    async def sandbox_checkpoint_restore(self, session_id: str, checkpoint_id: str) -> bool:
        self.calls.append("sandbox.checkpoint.restore")
        if self.omit_native_ckpt:
            raise RpcError(METHOD_NOT_FOUND, "checkpoint_restore not implemented")
        self.files = dict(self.checkpoints[checkpoint_id])
        return True


class TestCoreContracts(unittest.TestCase):
    def test_seams_and_types_backward_compat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            launcher = SandboxLauncher(workspace_root=tmp)
            self.assertIsInstance(launcher, SandboxLauncherProto)

            info = SandboxBackendInfo(
                backend_id="acme-cloud",
                kind="remote_cloud",
                fs_mode="proxied",
                supported_policies=["read-only", "workspace-write"],
                unknown_future_field="ignored",
            )
            self.assertEqual(info.backend_id, "acme-cloud")
            st = SandboxSessionStatus(session_id="s1", backend_id="acme-cloud", extra_v2=True)
            self.assertEqual(st.state, "ready")

            tree = PluginUiTree(
                plugin_id="acme/ui",
                view_id="status",
                root=PluginUiNode(
                    type="stack",
                    children=[PluginUiNode(type="badge", props={"label": "OK"})],
                ),
            )
            item = PluginUiItem(plugin_id="acme/ui", view_id="status", tree=tree)
            self.assertEqual(item.kind, "plugin_ui")
            self.assertEqual(item.tree.root.children[0].type, "badge")


class TestLocalOsAndProxiedSandbox(unittest.IsolatedAsyncioTestCase):
    async def test_local_os_session_fs_exec_and_git_checkpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _init_git_repo(ws)

            backend = LocalOsSandboxBackend()
            self.assertIsInstance(backend, SandboxBackend)
            sess = await backend.create_session("thr_1", str(ws), "workspace-write")
            self.assertIsInstance(sess, SandboxSession)
            self.assertIsInstance(sess, LocalOsSandboxSession)

            # Write, read, patch, grep, glob, stat, list
            wr = await sess.fs_write("src/hello.py", "def greet():\n    return 'hi'\n")
            self.assertTrue(wr["ok"])
            rd = await sess.fs_read("src/hello.py")
            self.assertIn("return 'hi'", rd["content"])
            st = await sess.fs_stat("src/hello.py")
            self.assertTrue(st["exists"])
            self.assertEqual(st["kind"], "file")

            patched = await sess.fs_apply_patch(
                "src/hello.py",
                "<<<<<<< SEARCH\n    return 'hi'\n=======\n    return 'hello'\n>>>>>>> REPLACE\n",
            )
            self.assertTrue(patched["ok"])
            gr = await sess.fs_grep("hello", path="src")
            self.assertIn("src/hello.py", gr["file_paths"])
            gl = await sess.fs_glob("*.py", path="src")
            self.assertEqual(gl["file_paths"], ["src/hello.py"])

            # Git status & checkpoints
            gst = await sess.git_status()
            self.assertTrue(gst["git"])
            self.assertTrue(any(p.startswith("src") for p in gst["untracked"]))
            ckpt = await sess.checkpoint_create("turn_1")
            self.assertTrue(ckpt.startswith("refs/tobi/checkpoints/thr_1/turn_1"))

            # Mutate & delete checkpointed file, then restore checkpoint
            await sess.fs_write("src/hello.py", "corrupted\n")
            ckpt2_target = ws / "README.md"
            ckpt2_target.unlink()
            restored = await sess.checkpoint_restore(ckpt)
            self.assertTrue(restored)
            self.assertIn("return 'hello'", (ws / "src/hello.py").read_text(encoding="utf-8"))
            self.assertTrue(ckpt2_target.exists())

            # Exec with streaming callback
            chunks: list[dict[str, Any]] = []
            exec_res = await sess.exec(
                ["python", "-c", "print('ok')"] if False else "echo ok",
                stream=True,
                on_chunk=chunks.append,
            )
            self.assertEqual(exec_res["exit_code"], 0)
            self.assertIn("ok", exec_res["stdout"])

            await sess.destroy()
            status = await sess.status()
            self.assertEqual(status.state, "destroyed")

    async def test_local_os_read_only_blocks_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            backend = LocalOsSandboxBackend()
            sess = await backend.create_session("thr_ro", tmp, "read-only")
            with self.assertRaises(RpcError) as ctx:
                await sess.fs_write("a.txt", "nope")
            self.assertEqual(ctx.exception.code, PLUGIN_PERMISSION_DENIED)

    async def test_proxied_sandbox_single_rtt_and_suspend_resume(self) -> None:
        sup = _MockProxiedSupervisor(omit_batch_ops=False, omit_native_ckpt=False)
        registry = SandboxBackendRegistry()
        registry.sync_from_supervisor(sup)

        backends = {b.backend_id: b for b in registry.list_backends()}
        self.assertIn("local-os", backends)
        self.assertIn("acme-cloud-devbox", backends)

        sess = await registry.create_session(
            "acme-cloud-devbox",
            "thr_p1",
            "/remote/ws",
            "workspace-write",
            require_network_isolation=True,
            require_ro_git=True,
        )
        self.assertIsInstance(sess, ProxiedSandboxSession)
        gr = await sess.fs_grep("needle")
        self.assertIn("matched needle", gr["output"])
        gl = await sess.fs_glob("*.py")
        self.assertEqual(gl["file_paths"], ["src/app.py"])
        pa = await sess.fs_apply_patch("src/app.py", "dummy")
        self.assertIn("single-RTT", pa["output"])

        sus = await sess.suspend()
        self.assertEqual(sus.state, "suspended")
        res = await sess.resume()
        self.assertEqual(res.state, "ready")

        gst = await sess.git_status()
        self.assertEqual(gst["unstaged"], ["src/app.py"])
        gdf = await sess.git_diff()
        self.assertIn("+hello", gdf["diff"])

        ckpt = await sess.checkpoint_create("turn_1")
        self.assertEqual(ckpt, "native_ckpt_turn_1")
        self.assertTrue(await sess.checkpoint_restore(ckpt))

    async def test_proxied_sandbox_automatic_graceful_fallback(self) -> None:
        sup = _MockProxiedSupervisor(omit_batch_ops=True, omit_native_ckpt=True)
        sup.files["src/mod.py"] = b"def foo():\n    return 1\n"
        sup.files["docs/readme.md"] = b"# Title\n"

        info = SandboxBackendInfo(
            backend_id="minimal-cloud",
            plugin_id="acme/minimal",
            kind="remote_cloud",
            fs_mode="proxied",
            supported_policies=["read-only", "workspace-write"],
            capabilities=SandboxCapabilities(
                supported_policies=["read-only", "workspace-write"],
                supports_apply_patch=True,  # Test runtime -32601 fallback even if initially True
                supports_grep=True,
                supports_glob=True,
            ),
        )
        backend = ProxiedSandboxBackend(supervisor=sup, info=info)
        sess = await backend.create_session("thr_fb", "/ws", "workspace-write")

        # Force -32601 on first call by flipping flags as if backend advertised them,
        # OR verify fallback when create_session reports False:
        sess._supports_grep = True
        sess._supports_glob = True
        sess._supports_apply_patch = True

        # 1. grep fallback via fs_list + fs_read
        gr = await sess.fs_grep("def foo", path="src")
        self.assertTrue(gr["ok"])
        self.assertEqual(gr["file_paths"], ["src/mod.py"])
        self.assertIn("src/mod.py:1: def foo():", gr["output"])
        self.assertFalse(sess._supports_grep)

        # Second grep should not even call sandbox.fs.grep again
        calls_before = sup.calls.count("sandbox.fs.grep")
        await sess.fs_grep("return", path="src")
        self.assertEqual(sup.calls.count("sandbox.fs.grep"), calls_before)

        # 2. glob fallback via fs_list
        gl = await sess.fs_glob("*.py", path=".")
        self.assertTrue(gl["ok"])
        self.assertEqual(gl["file_paths"], ["src/mod.py"])
        self.assertFalse(sess._supports_glob)

        # 3. apply_patch fallback via fs_stat + fs_read + fs_write
        pa = await sess.fs_apply_patch(
            "src/mod.py",
            "<<<<<<< SEARCH\n    return 1\n=======\n    return 42\n>>>>>>> REPLACE\n",
        )
        self.assertTrue(pa["ok"])
        self.assertIn(b"return 42", sup.files["src/mod.py"])
        self.assertFalse(sess._supports_apply_patch)

    async def test_registry_honesty_enforcement(self) -> None:
        registry = SandboxBackendRegistry()
        weak_info = SandboxBackendInfo(
            backend_id="unisolated-ssh",
            plugin_id="acme/ssh",
            kind="remote_cloud",
            fs_mode="proxied",
            supported_policies=["danger-full-access"],
            supports_network_isolation=False,
            supports_ro_git=False,
        )
        registry.register(
            ProxiedSandboxBackend(supervisor=_MockProxiedSupervisor(), info=weak_info)
        )

        # Unknown backend -> -32014
        with self.assertRaises(RpcError) as ctx1:
            registry.validate_policy("missing-backend", "workspace-write")
        self.assertEqual(ctx1.exception.code, SANDBOX_BACKEND_NOT_FOUND)

        # Unsupported policy -> -32012 (never fake isolation!)
        with self.assertRaises(RpcError) as ctx2:
            registry.validate_policy("unisolated-ssh", "read-only")
        self.assertEqual(ctx2.exception.code, PLUGIN_PERMISSION_DENIED)

        # Missing network isolation -> -32012 unless allow_degraded=True
        with self.assertRaises(RpcError) as ctx3:
            registry.validate_policy(
                "unisolated-ssh", "danger-full-access", require_network_isolation=True
            )
        self.assertEqual(ctx3.exception.code, PLUGIN_PERMISSION_DENIED)
        ok_backend = registry.validate_policy(
            "unisolated-ssh",
            "danger-full-access",
            require_network_isolation=True,
            allow_degraded=True,
        )
        self.assertEqual(ok_backend.backend_id, "unisolated-ssh")


class TestMarketplaceManager(unittest.TestCase):
    def _create_plugin_repo(
        self,
        repo_dir: Path,
        *,
        plugin_id: str = "acme/demo-tool",
        version: str = "1.0.0",
        permissions_toml: str = "fs_read = true\n",
    ) -> tuple[str, str]:
        repo_dir.mkdir(parents=True, exist_ok=True)
        run_sync(["git", "init", "-b", "main", str(repo_dir)], timeout=30)
        _git(repo_dir, "config", "user.email", "test@tobi.example")
        _git(repo_dir, "config", "user.name", "Tobi Test")

        manifest_text = f"""
[plugin]
id = "{plugin_id}"
name = "Acme Demo Tool"
version = "{version}"
description = "Demo plugin"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.backend]
entry = "demo_plug:app"
tools = ["demo_echo"]

[permissions]
{permissions_toml}

[settings.region]
type = "string"
title = "Region"
default = "us-east-1"
enum = ["us-east-1", "eu-central-1"]

[settings.retries]
type = "integer"
title = "Retries"
default = 2
minimum = 1
maximum = 5
""".lstrip()
        manifest_path = repo_dir / "tobi-plugin.toml"
        manifest_path.write_text(manifest_text, encoding="utf-8")
        (repo_dir / "demo_plug.py").write_text("app = None\n", encoding="utf-8")
        _git(repo_dir, "add", "-A")
        _git(repo_dir, "commit", "-m", f"release {version}")
        commit_sha = _git(repo_dir, "rev-parse", "HEAD")
        man_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        return commit_sha, man_sha

    def _create_marketplace_repo(self, mkt_dir: Path, index_data: dict[str, Any]) -> None:
        mkt_dir.mkdir(parents=True, exist_ok=True)
        run_sync(["git", "init", "-b", "main", str(mkt_dir)], timeout=30)
        _git(mkt_dir, "config", "user.email", "test@tobi.example")
        _git(mkt_dir, "config", "user.name", "Tobi Test")
        (mkt_dir / "index.json").write_text(json.dumps(index_data, indent=2), encoding="utf-8")
        _git(mkt_dir, "add", "-A")
        _git(mkt_dir, "commit", "-m", "update index")

    def test_pinning_validation_rejects_unpinned_branch_tips(self) -> None:
        bad_git_index = {
            "schema_version": "1",
            "plugins": [
                {
                    "id": "acme/unpinned",
                    "versions": {
                        "1.0.0": {
                            "source": {
                                "kind": "git",
                                "url": "https://github.com/acme/unpinned.git",
                                "ref": "main",
                            }
                        }
                    },
                }
            ],
        }
        with self.assertRaises(RpcError) as ctx1:
            validate_index(bad_git_index, alias="test")
        self.assertIn("Unpinned git source", str(ctx1.exception))

        bad_short_sha = {
            "schema_version": "1",
            "plugins": [
                {
                    "id": "acme/short",
                    "versions": {
                        "1.0.0": {
                            "source": {
                                "kind": "git",
                                "url": "https://github.com/acme/short.git",
                                "commit": "abc1234",
                            }
                        }
                    },
                }
            ],
        }
        with self.assertRaises(RpcError):
            validate_index(bad_short_sha, alias="test")

        bad_tarball = {
            "schema_version": "1",
            "plugins": [
                {
                    "id": "acme/tar",
                    "versions": {
                        "1.0.0": {
                            "source": {
                                "kind": "tarball",
                                "url": "https://example.com/pkg.tar.gz",
                            }
                        }
                    },
                }
            ],
        }
        with self.assertRaises(RpcError):
            validate_index(bad_tarball, alias="test")

    def test_offline_git_marketplace_lifecycle_and_permission_diff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "tobi_home"
            home.mkdir()
            # Pre-seed unrelated config to confirm TOML preservation.
            (home / "config.toml").write_text(
                'default_provider = "anthropic"\n\n[providers.anthropic]\nprotocol = "anthropic_messages"\n',
                encoding="utf-8",
            )

            plugin_repo = root / "plug_repo"
            c1, sha1 = self._create_plugin_repo(
                plugin_repo, version="1.0.0", permissions_toml="fs_read = true\n"
            )

            mkt_repo = root / "mkt_repo"
            index_v1 = {
                "schema_version": "1",
                "source_name": "Local Test Marketplace",
                "plugins": [
                    {
                        "id": "acme/demo-tool",
                        "name": "Acme Demo Tool",
                        "publisher": "acme",
                        "summary": "Demo plugin for search",
                        "license": "Apache-2.0",
                        "trust_tier": "verified",
                        "capabilities": ["backend"],
                        "tags": ["demo", "utility"],
                        "latest": "1.0.0",
                        "versions": {
                            "1.0.0": {
                                "plugin_api": "1",
                                "tier": "stable",
                                "source": {
                                    "kind": "git",
                                    "url": str(plugin_repo),
                                    "commit": c1,
                                    "subdir": ".",
                                },
                                "sha256_manifest": sha1,
                                "permissions": {"fs_read": True},
                            }
                        },
                    }
                ],
            }
            self._create_marketplace_repo(mkt_repo, index_v1)

            mgr = MarketplaceManager(home_dir=home)
            # Default official source present before any marketplace config
            self.assertEqual(mgr.source_list()["sources"][0]["alias"], "official")

            # Unpinned marketplace repo fails source_add cleanly
            bad_mkt = root / "bad_mkt"
            self._create_marketplace_repo(
                bad_mkt,
                {
                    "schema_version": "1",
                    "plugins": [
                        {
                            "id": "acme/bad",
                            "versions": {
                                "1.0.0": {
                                    "source": {
                                        "kind": "git",
                                        "url": str(plugin_repo),
                                        "ref": "main",
                                    }
                                }
                            },
                        }
                    ],
                },
            )
            with self.assertRaises(RpcError):
                mgr.source_add("bad", str(bad_mkt))
            self.assertFalse((home / "marketplaces" / "bad").exists())

            # Add valid custom marketplace source
            add_res = mgr.source_add("custom", str(mkt_repo))
            self.assertEqual(add_res["sync"]["synced"][0]["plugin_count"], 1)

            # Offline search & detail
            sr = mgr.search(
                query="demo", capability="backend", trust_tier="verified", source="custom"
            )
            self.assertEqual(sr["total"], 1)
            self.assertEqual(sr["plugins"][0]["id"], "acme/demo-tool")

            det = mgr.detail("acme/demo-tool", source="custom")
            self.assertEqual(det["version"], "1.0.0")
            self.assertTrue(det["permission_diff"]["has_escalation"])

            # Install rejected without accepted_permissions
            with self.assertRaises(RpcError) as perm_err:
                mgr.install(plugin_id="acme/demo-tool", source="custom", accepted_permissions=False)
            self.assertEqual(perm_err.exception.code, PLUGIN_PERMISSION_DENIED)

            # Install accepted
            inst = mgr.install(
                plugin_id="acme/demo-tool", source="custom", accepted_permissions=True
            )
            self.assertEqual(inst["version"], "1.0.0")
            self.assertEqual(inst["trust_tier"], "verified")
            self.assertTrue(inst["requires_new_thread"])
            self.assertTrue(Path(inst["install_path"], "tobi-plugin.toml").is_file())

            # Upgrade to 1.1.0 with escalated permissions
            c2, sha2 = self._create_plugin_repo(
                plugin_repo,
                version="1.1.0",
                permissions_toml='fs_read = true\nnetwork_hosts = ["api.acme.example"]\nsandbox_exec = true\n',
            )
            index_v1["plugins"][0]["latest"] = "1.1.0"
            index_v1["plugins"][0]["versions"]["1.1.0"] = {
                "plugin_api": "1",
                "tier": "stable",
                "source": {"kind": "git", "url": str(plugin_repo), "commit": c2, "subdir": "."},
                "sha256_manifest": sha2,
                "permissions": {
                    "fs_read": True,
                    "network_hosts": ["api.acme.example"],
                    "sandbox_exec": True,
                },
            }
            (mkt_repo / "index.json").write_text(json.dumps(index_v1, indent=2), encoding="utf-8")
            _git(mkt_repo, "add", "-A")
            _git(mkt_repo, "commit", "-m", "v1.1.0")
            mgr.sync(alias="custom")

            det2 = mgr.detail("acme/demo-tool", source="custom")
            self.assertTrue(det2["permission_diff"]["has_escalation"])
            self.assertEqual(
                det2["permission_diff"]["added"]["network_hosts"], ["api.acme.example"]
            )
            self.assertTrue(det2["permission_diff"]["added"]["sandbox_exec"])

            up = mgr.install(plugin_id="acme/demo-tool", source="custom", accepted_permissions=True)
            self.assertEqual(up["version"], "1.1.0")
            self.assertTrue(up["permission_diff"]["has_escalation"])

            # Configure settings validation & persistence
            with self.assertRaises(RpcError):
                mgr.configure("acme/demo-tool", {"retries": 99})
            cfg_res = mgr.configure("acme/demo-tool", {"region": "eu-central-1", "retries": 3})
            self.assertEqual(cfg_res["settings"]["region"], "eu-central-1")
            self.assertEqual(mgr.get_plugin_settings("acme/demo-tool")["retries"], 3)

            # Verify providers in config.toml were preserved
            parsed_cfg = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
            self.assertEqual(parsed_cfg["default_provider"], "anthropic")
            self.assertEqual(parsed_cfg["providers"]["anthropic"]["protocol"], "anthropic_messages")
            self.assertTrue(
                any(s["alias"] == "custom" for s in parsed_cfg["marketplace"]["sources"])
            )

            # Enable / disable / uninstall
            dis = mgr.disable("acme/demo-tool")
            self.assertFalse(dis["enabled"])
            en = mgr.enable("acme/demo-tool")
            self.assertTrue(en["enabled"])

            uninst = mgr.uninstall("acme/demo-tool")
            self.assertTrue(uninst["uninstalled"])
            self.assertEqual(mgr.list_installed(), [])
            with self.assertRaises(RpcError) as nf:
                mgr.uninstall("acme/demo-tool")
            self.assertEqual(nf.exception.code, PLUGIN_NOT_FOUND)

            # Remove source
            rem = mgr.source_remove("custom")
            self.assertTrue(rem["removed"])
            self.assertFalse((home / "marketplaces" / "custom").exists())

    def test_local_path_dev_url_and_tarball_sha256_installs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "tobi_home"
            mgr = MarketplaceManager(home_dir=home)

            # 1. Local path install -> tagged "local"
            local_dir = root / "local_plug"
            local_dir.mkdir()
            (local_dir / "tobi-plugin.toml").write_text(
                '[plugin]\nid = "dev/local-one"\nversion = "0.1.0"\nplugin_api = "1"\n[permissions]\nfs_read = true\n',
                encoding="utf-8",
            )
            res_local = mgr.install(local_path=str(local_dir), accepted_permissions=True)
            self.assertEqual(res_local["trust_tier"], "local")

            # 2. Dev URL install -> tagged "unverified"
            dev_repo = root / "dev_repo"
            self._create_plugin_repo(dev_repo, plugin_id="dev/url-one", version="0.2.0")
            res_url = mgr.install(url=str(dev_repo), accepted_permissions=True)
            self.assertEqual(res_url["trust_tier"], "unverified")

            # 3. Tarball marketplace install -> sha256 verified
            tar_path = root / "tar_pkg.tar.gz"
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tf:
                man = b'[plugin]\nid = "acme/tar-plug"\nversion = "1.0.0"\nplugin_api = "1"\n[permissions]\nfs_read = true\n'
                ti = tarfile.TarInfo("tobi-plugin.toml")
                ti.size = len(man)
                tf.addfile(ti, io.BytesIO(man))
            tar_bytes = buf.getvalue()
            tar_path.write_bytes(tar_bytes)
            tar_sha = hashlib.sha256(tar_bytes).hexdigest()

            mkt = root / "tar_mkt"
            self._create_marketplace_repo(
                mkt,
                {
                    "schema_version": "1",
                    "plugins": [
                        {
                            "id": "acme/tar-plug",
                            "trust_tier": "community",
                            "latest": "1.0.0",
                            "versions": {
                                "1.0.0": {
                                    "source": {
                                        "kind": "tarball",
                                        "url": tar_path.resolve().as_uri(),
                                        "sha256": tar_sha,
                                    }
                                }
                            },
                        }
                    ],
                },
            )
            mgr.source_add("tar", str(mkt))
            res_tar = mgr.install(
                plugin_id="acme/tar-plug", source="tar", accepted_permissions=True
            )
            self.assertEqual(res_tar["trust_tier"], "community")
            self.assertEqual(res_tar["version"], "1.0.0")

    def test_broken_git_subdir_does_not_reset_parent_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parent_repo = root / "parent_repo"
            parent_repo.mkdir()
            (parent_repo / "tracked.txt").write_text("committed\n", encoding="utf-8")
            _git(parent_repo, "init", "-b", "main")
            _git(parent_repo, "config", "user.email", "test@tobi.example")
            _git(parent_repo, "config", "user.name", "Tobi Test")
            _git(parent_repo, "add", "-A")
            _git(parent_repo, "commit", "-m", "parent init")
            parent_head_before = _git(parent_repo, "rev-parse", "HEAD")

            # Make dirty uncommitted edit in parent repo
            (parent_repo / "tracked.txt").write_text("UNCOMMITTED_WORK\n", encoding="utf-8")

            # Place TOBI_HOME *inside* parent_repo and corrupt dest/.git (no HEAD/objects)
            home = parent_repo / "nested_home"
            mkt_src = root / "mkt_src"
            self._create_marketplace_repo(
                mkt_src,
                {"schema_version": "1", "plugins": []},
            )
            mgr = MarketplaceManager(home_dir=home)
            mgr.source_add("custom", str(mkt_src), sync=False)
            broken_dest = home / "marketplaces" / "custom"
            (broken_dest / ".git").mkdir(parents=True, exist_ok=True)

            out = mgr.sync(alias="custom")
            self.assertEqual(out["synced"][0]["alias"], "custom")
            # Parent repo MUST remain untouched with its dirty edit intact
            self.assertEqual(_git(parent_repo, "rev-parse", "HEAD"), parent_head_before)
            self.assertEqual(
                (parent_repo / "tracked.txt").read_text(encoding="utf-8"),
                "UNCOMMITTED_WORK\n",
            )
            # And broken destination recovered via clean clone
            self.assertTrue((broken_dest / "index.json").is_file())


class _PortMockSupervisor(_MockProxiedSupervisor):
    def __init__(self) -> None:
        super().__init__()
        self.ports: dict[str, dict[str, Any]] = {}
        self.override_host: str | None = None
        self.override_preview: str | None = None

    def list_sandbox_backends(self) -> list[dict[str, Any]]:
        descs = super().list_sandbox_backends()
        descs[0]["supports_port_forward"] = True
        return descs

    async def sandbox_session_create(
        self,
        backend_id: str,
        *,
        thread_id: str,
        workspace_root: str = "",
        policy: str = "workspace-write",
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        res = await super().sandbox_session_create(
            backend_id,
            thread_id=thread_id,
            workspace_root=workspace_root,
            policy=policy,
            config=config,
        )
        res["supports_port_forward"] = True
        return res

    async def sandbox_port_forward(
        self,
        session_id: str,
        *,
        remote_port: int,
        local_port: int | None = None,
        protocol: str = "http",
        label: str = "",
        public_preview: bool = False,
    ) -> dict[str, Any]:
        self.calls.append("sandbox.port.forward")
        fid = f"pf_{remote_port}"
        lp = local_port or (20000 + remote_port)
        host = self.override_host or "127.0.0.1"
        entry: dict[str, Any] = {
            "forward_id": fid,
            "remote_port": remote_port,
            "local_host": host,
            "local_port": lp,
            "protocol": protocol,
            "label": label,
            "state": "active",
        }
        if self.override_preview is not None:
            entry["preview_url"] = self.override_preview
        elif public_preview:
            entry["preview_url"] = f"https://{remote_port}-demo.example.com"
        self.ports[fid] = entry
        return dict(entry)

    async def sandbox_port_unforward(self, session_id: str, forward_id: str) -> bool:
        self.calls.append("sandbox.port.unforward")
        return self.ports.pop(forward_id, None) is not None

    async def sandbox_port_list(self, session_id: str) -> list[dict[str, Any]]:
        self.calls.append("sandbox.port.list")
        return [dict(v) for v in self.ports.values()]


class PortForwardingTests(unittest.IsolatedAsyncioTestCase):
    async def test_port_forward_lifecycle_security_and_local_fallback(self) -> None:
        sup = _PortMockSupervisor()
        reg = SandboxBackendRegistry(register_builtin=True)
        reg.sync_from_supervisor(sup)
        backend = reg.get("acme-cloud-devbox")
        self.assertTrue(backend.info.supports_port_forward)

        session = await backend.create_session("thr_pf", "/workspace", "workspace-write")
        st = await session.status()
        self.assertTrue(st.supports_port_forward)

        info = await session.port_forward(
            remote_port=5173, local_port=15173, protocol="http", label="vite", public_preview=True
        )
        self.assertEqual(info["forward_id"], "pf_5173")
        self.assertEqual(info["local_url"], "http://127.0.0.1:15173")
        self.assertEqual(info["preview_url"], "https://5173-demo.example.com")
        self.assertEqual(len(await session.port_list()), 1)
        self.assertTrue(await session.port_unforward("pf_5173"))
        self.assertEqual(await session.port_list(), [])

        # Reject invalid port numbers
        for bad_port in (0, 70000):
            with self.assertRaises(RpcError) as pe:
                await session.port_forward(remote_port=bad_port)
            self.assertEqual(pe.exception.code, -32602)

        # Reject non-loopback binding
        sup.override_host = "0.0.0.0"
        with self.assertRaises(RpcError) as he:
            await session.port_forward(remote_port=3000)
        self.assertEqual(he.exception.code, PLUGIN_PERMISSION_DENIED)
        sup.override_host = None

        # Reject unsafe preview_url scheme
        sup.override_preview = "javascript:alert(1)"
        with self.assertRaises(RpcError) as ue:
            await session.port_forward(remote_port=3000)
        self.assertEqual(ue.exception.code, PLUGIN_PERMISSION_DENIED)

        # Built-in LocalOsSandboxSession cleanly reports empty port_list and rejects forward
        local_backend = reg.get("local-os")
        with tempfile.TemporaryDirectory() as ws:
            local_session = await local_backend.create_session("thr_loc", ws, "workspace-write")
            self.assertEqual(await local_session.port_list(), [])
            with self.assertRaises(RpcError) as le:
                await local_session.port_forward(remote_port=3000)
            self.assertEqual(le.exception.code, -32602)

    async def test_port_forward_supervisor_e2e_server_kernel_and_slash_command(self) -> None:
        from tobi_harness.kernel import ServerKernel
        from tobi_harness.plugins.host import PluginHostSupervisor, PluginLoadSpec
        from tobi_harness.plugins.manifest import load_manifest
        from tobi_harness.stores.archive_store import ArchiveStore
        from tobi_harness.stores.session_store import SessionStore

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "tobi_home"
            ws = root / "ws"
            ws.mkdir()
            plugin_dir = root / "pf_plugin"
            (plugin_dir / "pf_pkg").mkdir(parents=True)
            unfwd_log = root / "unforwarded.log"
            (plugin_dir / "tobi-plugin.toml").write_text(
                """
[plugin]
id = "acme/e2e-pf"
name = "E2E Port Forward Sandbox"
version = "0.1.0"
tier = "stable"
plugin_api = "1"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.sandbox]
entry = "pf_pkg.sandbox:E2EBackend"
backend_id = "e2e-pf"
kind = "remote_cloud"
fs_mode = "proxied"
supported_policies = ["workspace-write"]
supports_port_forward = true

[permissions]
sandbox_exec = true
fs_read = true
fs_write = true
""",
                encoding="utf-8",
            )
            (plugin_dir / "pf_pkg" / "__init__.py").write_text("", encoding="utf-8")
            (plugin_dir / "pf_pkg" / "sandbox.py").write_text(
                f"""
from pathlib import Path
from tobi_plugin_sdk import (
    CheckpointRef,
    ExecRequest,
    ExecResult,
    FsEntry,
    FsStat,
    GitDiff,
    GitStatus,
    PortForwardInfo,
    PortForwardRequest,
    SandboxBackend,
    SandboxSession,
    SandboxSessionInfo,
    SessionCreateRequest,
)

_LOG = Path({str(unfwd_log)!r})

class E2ESession(SandboxSession):
    def __init__(self, sid: str) -> None:
        self.session_id = sid
        self.fs_mode = "proxied"
        self.ports: dict[str, PortForwardInfo] = {{}}

    async def status(self) -> SandboxSessionInfo:
        return SandboxSessionInfo(
            session_id=self.session_id,
            backend_id="e2e-pf",
            state="ready",
            fs_mode="proxied",
            **self.detected_fs_capabilities(),
        )

    async def exec(self, req: ExecRequest) -> ExecResult:
        return ExecResult(exit_code=0, stdout="ok")

    async def fs_list(self, path: str = ".") -> list[FsEntry]:
        return []

    async def fs_stat(self, path: str) -> FsStat:
        return FsStat(path=path, exists=False)

    async def fs_read(self, path: str, *, binary: bool = False) -> str:
        return ""

    async def fs_write(self, path: str, content: bytes | str) -> None:
        return None

    async def fs_delete(self, path: str) -> bool:
        return False

    async def git_status(self) -> GitStatus:
        return GitStatus(branch="main", clean=True)

    async def git_diff(self, *, staged: bool = False, path: str | None = None, base: str | None = None) -> GitDiff:
        return GitDiff(diff="")

    async def checkpoint_create(self, turn_id: str) -> CheckpointRef:
        return CheckpointRef(checkpoint_id="cp1", turn_id=turn_id, strategy="native")

    async def checkpoint_restore(self, checkpoint_id: str) -> bool:
        return True

    async def port_forward(self, req: PortForwardRequest) -> PortForwardInfo:
        fid = f"pf_{{req.remote_port}}"
        lp = req.local_port or (30000 + req.remote_port)
        info = PortForwardInfo(
            forward_id=fid,
            remote_port=req.remote_port,
            local_host="127.0.0.1",
            local_port=lp,
            protocol=req.protocol,
            label=req.label,
            state="active",
        )
        self.ports[fid] = info
        return info

    async def port_unforward(self, forward_id: str) -> bool:
        removed = self.ports.pop(forward_id, None) is not None
        with _LOG.open("a", encoding="utf-8") as fh:
            fh.write(f"unforward:{{forward_id}}:{{removed}}\\n")
        return removed

    async def port_list(self) -> list[PortForwardInfo]:
        return list(self.ports.values())

class E2EBackend(SandboxBackend):
    backend_id = "e2e-pf"
    kind = "remote_cloud"
    fs_mode = "proxied"
    supported_policies = ["workspace-write"]
    supports_port_forward = True

    async def create_session(self, req: SessionCreateRequest) -> SandboxSession:
        return E2ESession(f"e2e-{{req.thread_id}}")
""",
                encoding="utf-8",
            )

            sup = PluginHostSupervisor(heartbeat_interval_s=0.0)
            store = SessionStore(home / "sessions.db")
            archive = ArchiveStore(home)
            kernel: ServerKernel | None = None
            try:
                await sup.start()
                manifest = load_manifest(plugin_dir)
                spec = PluginLoadSpec.from_manifest(manifest, plugin_dir)
                await sup.load_plugin(spec)

                kernel = ServerKernel(
                    store=store,
                    archive=archive,
                    workspace_root=str(ws),
                )
                kernel.sandbox_registry.sync_from_supervisor(sup)
                created = await kernel.handle_rpc(
                    "thread.create",
                    {
                        "workspace_root": str(ws),
                        "sandbox_backend": "e2e-pf",
                        "sandbox_policy": "workspace-write",
                    },
                )
                tid = created["thread_id"]

                status = await kernel.handle_rpc("sandbox.session.status", {"thread_id": tid})
                self.assertTrue(status["supports_port_forward"])

                fwd = await kernel.handle_rpc(
                    "sandbox.port.forward",
                    {"thread_id": tid, "remote_port": 5173, "local_port": 15173, "label": "web"},
                )
                self.assertEqual(fwd["local_url"], "http://127.0.0.1:15173")

                listed = await kernel.handle_rpc("sandbox.port.list", {"thread_id": tid})
                self.assertTrue(listed["supports_port_forward"])
                self.assertEqual(len(listed["ports"]), 1)

                # Exercise /ports slash command via command.execute
                cmd_add = await kernel.handle_rpc(
                    "command.execute",
                    {"command": "ports", "args": "forward 8080 18080", "thread_id": tid},
                )
                self.assertIn("http://127.0.0.1:18080", cmd_add["output"])
                cmd_ls = await kernel.handle_rpc(
                    "command.execute",
                    {"command": "ports", "args": "list", "thread_id": tid},
                )
                self.assertIn(":5173", cmd_ls["output"])
                self.assertIn(":8080", cmd_ls["output"])
                cmd_stop = await kernel.handle_rpc(
                    "command.execute",
                    {"command": "ports", "args": "stop 8080", "thread_id": tid},
                )
                self.assertTrue(cmd_stop["unforwarded"])

                # Destroy session with pf_5173 still open -> must auto-unforward cleanly
                st_obj = kernel._require_thread(tid)
                await st_obj.sandbox_session.destroy()
                log_text = unfwd_log.read_text(encoding="utf-8")
                self.assertIn("unforward:pf_5173:True", log_text)
            finally:
                await sup.stop()
                store.close()


if __name__ == "__main__":
    unittest.main()
