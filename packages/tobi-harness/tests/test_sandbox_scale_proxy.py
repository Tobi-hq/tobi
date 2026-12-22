"""Tests for Scale API capability projection and proxied sandbox call chain.

Covers docs/ENVIRONMENT.md §5: core capability bits, registry projection,
ProxiedSandboxBackend/ProxiedSandboxSession forwarding, legacy-plugin
degradation (-32033), and streamed env build logs.
"""

from __future__ import annotations

import asyncio
import importlib
import unittest
from collections.abc import Callable
from typing import Any

from tobi_core.types import SandboxBackendInfo, SandboxCapabilities

from tobi_harness.errors import METHOD_NOT_FOUND, RpcError
from tobi_harness.plugins.host import PluginHostSupervisor
from tobi_harness.plugins.host_process import HostSandboxProxyMixin
from tobi_harness.sandbox.proxied_session import (
    ProxiedSandboxBackend,
    ProxiedSandboxSession,
)
from tobi_harness.sandbox.registry import SandboxBackendRegistry

SANDBOX_CAPABILITY_UNSUPPORTED = -32033


class _FakeListSupervisor:
    def __init__(self, backends: list[dict[str, Any]]) -> None:
        self._backends = backends

    def list_sandbox_backends(self) -> list[dict[str, Any]]:
        return list(self._backends)


class _RecordingHost(HostSandboxProxyMixin):
    """Real HostSandboxProxyMixin backed by an in-memory ``call`` recorder."""

    def __init__(
        self, responses: dict[str, Any] | None = None, *, error: Exception | None = None
    ) -> None:
        self.responses = dict(responses or {})
        self.error = error
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.timeouts: list[float | None] = []

    async def call(
        self, method: str, params: dict[str, Any] | None = None, *, timeout: float | None = None
    ) -> Any:
        self.calls.append((method, dict(params or {})))
        self.timeouts.append(timeout)
        if self.error is not None:
            raise self.error
        return self.responses.get(method, {})


class _BareSupervisor:
    """Supervisor exposing only async ``call`` (no proxy mixin methods)."""

    def __init__(
        self, responses: dict[str, Any] | None = None, *, error: Exception | None = None
    ) -> None:
        self.responses = dict(responses or {})
        self.error = error
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        self.calls.append((method, dict(params or {})))
        if self.error is not None:
            raise self.error
        return self.responses.get(method, {})


class _StreamingSupervisor(_BareSupervisor):
    def __init__(self) -> None:
        super().__init__()
        self._listeners: dict[tuple[str, str], list[Callable[[str], Any]]] = {}

    def add_progress_listener(
        self,
        *,
        request_id: str,
        plugin_id: str = "",
        callback: Callable[[str], Any],
    ) -> Callable[[], None]:
        key = (plugin_id, request_id)
        self._listeners.setdefault(key, []).append(callback)

        def _remove() -> None:
            listeners = self._listeners.get(key, [])
            if callback in listeners:
                listeners.remove(callback)
            if not listeners:
                self._listeners.pop(key, None)

        return _remove

    def emit_progress(self, plugin_id: str, request_id: str, chunk: str) -> None:
        for cb in list(self._listeners.get((plugin_id, request_id), [])):
            cb(chunk)

    async def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        data = dict(params or {})
        self.calls.append((method, data))
        if method == "sandbox.env.build":
            # Stream progress while the build is in flight, keyed by request_id.
            request_id = str(data.get("request_id") or "")
            self.emit_progress("acme/scale", request_id, "step 1")
            self.emit_progress("acme/scale", request_id, "step 2")
            return {
                "ok": True,
                "image_ref": "img:abc123",
                "env_hash": data.get("env_hash"),
                "logs": "step 1\nstep 2",
            }
        return {}


def _info(backend_id: str = "acme-scale", **caps: Any) -> SandboxBackendInfo:
    capabilities = SandboxCapabilities(
        supported_policies=["workspace-write"],
        supports_env_build=caps.get("supports_env_build", True),
        supports_snapshots=caps.get("supports_snapshots", True),
        supports_fork=caps.get("supports_fork", True),
        supports_artifact_relay=caps.get("supports_artifact_relay", True),
        persistent_root=caps.get("persistent_root", "/srv/data"),
    )
    return SandboxBackendInfo(
        backend_id=backend_id,
        plugin_id="acme/scale",
        kind="remote_cloud",
        fs_mode="proxied",
        supported_policies=["workspace-write"],
        capabilities=capabilities,
    )


class TestCoreCapabilities(unittest.TestCase):
    def test_capability_defaults_are_backward_compatible(self) -> None:
        caps = SandboxCapabilities()
        self.assertFalse(caps.supports_env_build)
        self.assertFalse(caps.supports_snapshots)
        self.assertFalse(caps.supports_fork)
        self.assertFalse(caps.supports_artifact_relay)
        self.assertEqual(caps.persistent_root, "/data")

    def test_backend_info_carries_scale_fields(self) -> None:
        info = SandboxBackendInfo(
            backend_id="x",
            supports_env_build=True,
            supports_snapshots=True,
            supports_fork=True,
            supports_artifact_relay=True,
            persistent_root="/home/sbx",
        )
        self.assertTrue(info.supports_env_build)
        self.assertTrue(info.supports_snapshots)
        self.assertTrue(info.supports_fork)
        self.assertTrue(info.supports_artifact_relay)
        self.assertEqual(info.persistent_root, "/home/sbx")


class TestRegistryProjection(unittest.TestCase):
    def test_sync_projects_scale_fields_and_defaults_for_legacy(self) -> None:
        sup = _FakeListSupervisor(
            [
                {
                    "backend_id": "acme-scale",
                    "name": "Scale Cloud",
                    "supported_policies": ["workspace-write"],
                    "supports_env_build": True,
                    "supports_snapshots": True,
                    "supports_fork": True,
                    "supports_artifact_relay": True,
                    "persistent_root": "/home/sandbox",
                },
                {
                    "backend_id": "legacy-cloud",
                    "name": "Legacy Cloud",
                    "supported_policies": ["workspace-write"],
                },
            ]
        )
        registry = SandboxBackendRegistry(register_builtin=False)
        registry.sync_from_supervisor(sup)
        by_id = {b.backend_id: b for b in registry.list_backends()}

        modern = by_id["acme-scale"]
        self.assertTrue(modern.supports_env_build)
        self.assertTrue(modern.supports_snapshots)
        self.assertTrue(modern.supports_fork)
        self.assertTrue(modern.supports_artifact_relay)
        self.assertEqual(modern.persistent_root, "/home/sandbox")
        self.assertTrue(modern.capabilities.supports_env_build)
        self.assertEqual(modern.capabilities.persistent_root, "/home/sandbox")

        legacy = by_id["legacy-cloud"]
        self.assertFalse(legacy.supports_env_build)
        self.assertFalse(legacy.supports_snapshots)
        self.assertFalse(legacy.supports_fork)
        self.assertFalse(legacy.supports_artifact_relay)
        self.assertEqual(legacy.persistent_root, "/data")
        self.assertFalse(legacy.capabilities.supports_env_build)

        backend = registry.get("acme-scale")
        self.assertIsInstance(backend, ProxiedSandboxBackend)

    def test_builtin_oci_backend_registered_when_module_ready(self) -> None:
        try:
            oci_backend = importlib.import_module("tobi_harness.sandbox.oci_backend")
        except ModuleNotFoundError as exc:
            if exc.name == "tobi_harness.sandbox.oci_backend":
                self.skipTest("sandbox-oci module is not available yet")
            raise
        self.assertTrue(callable(getattr(oci_backend, "create_oci_backend", None)))
        registry = SandboxBackendRegistry(register_builtin=True)
        ids = [b.backend_id for b in registry.list_backends()]
        self.assertEqual(ids[0], "local-os")
        self.assertIn("docker", ids)
        self.assertIn("sandbox-oci", ids)
        info = registry.get("sandbox-oci").info
        self.assertEqual(info.backend_id, "sandbox-oci")
        self.assertIn("workspace-write", info.supported_policies)


class TestProxiedScaleChain(unittest.IsolatedAsyncioTestCase):
    async def test_backend_scale_methods_forward_and_normalize(self) -> None:
        sup = _RecordingHost(
            {
                "sandbox.env.build": {
                    "ok": True,
                    "image_ref": "img:h1",
                    "env_hash": "h1",
                    "logs": "line-a\nline-b",
                    "gc_removed": ["old:1"],
                    "runtime": "docker",
                },
                "sandbox.env.gc": {
                    "removed_images": ["old:1"],
                    "removed_containers": ["ctr-1"],
                    "removed_volumes": ["vol-1"],
                    "skipped": [],
                },
                "sandbox.snapshot.list": {"snapshots": [{"snapshot_id": "snap-1", "name": "one"}]},
                "sandbox.snapshot.save": {
                    "snapshot_id": "snap-new",
                    "name": "named",
                    "includes_tier2": False,
                },
                "sandbox.snapshot.delete": {"deleted": True},
                "sandbox.fork": {
                    "instances": [{"instance_id": "i1"}, {"instance_id": "i2"}],
                    "relay_id": "relay-fork",
                },
                "sandbox.artifact.export": {
                    "destination": "relay",
                    "files": [{"path": "dist/a.js", "size_bytes": 5}],
                    "relay_id": "relay-1",
                },
                "sandbox.artifact.import": {
                    "relay_id": "relay-1",
                    "paths": ["dist/a.js"],
                    "bytes_imported": 5,
                },
                "sandbox.packages.list": {"managers": [{"manager": "uv", "lockfile": "uv.lock"}]},
                "sandbox.packages.mutate": {
                    "ok": True,
                    "changed": ["httpx"],
                    "lockfiles": ["uv.lock"],
                    "logs": "installed",
                },
            }
        )
        backend = ProxiedSandboxBackend(supervisor=sup, info=_info())

        logs: list[str] = []
        build = await backend.env_build(
            "/ws", "h1", {"base": "python:3.12-slim"}, force=True, on_log=logs.append
        )
        self.assertTrue(build["ok"])
        self.assertEqual(build["image_ref"], "img:h1")
        self.assertEqual(build["logs"], "line-a\nline-b")
        self.assertEqual(logs, ["line-a", "line-b"])
        method, params = sup.calls[0]
        self.assertEqual(method, "sandbox.env.build")
        request_id = params.pop("request_id", "")
        self.assertIsInstance(request_id, str)
        self.assertTrue(request_id)
        self.assertEqual(
            params,
            {
                "backend_id": "acme-scale",
                "workspace_root": "/ws",
                "env_hash": "h1",
                "contract": {"base": "python:3.12-slim"},
                "config": {},
                "force": True,
            },
        )
        self.assertEqual(sup.timeouts[0], 3600.0)

        gc = await backend.env_gc("/ws", None, prune_orphans=False)
        self.assertEqual(gc["removed_images"], ["old:1"])
        self.assertEqual(gc["removed_containers"], ["ctr-1"])
        self.assertEqual(gc["removed_volumes"], ["vol-1"])
        self.assertFalse(sup.calls[-1][1]["prune_orphans"])

        listing = await backend.snapshot_list("/ws")
        self.assertEqual(listing["backend_id"], "acme-scale")
        self.assertEqual(listing["snapshots"][0]["snapshot_id"], "snap-1")

        saved = await backend.snapshot_save("t1", "/ws", "named", include_tier2=False)
        self.assertEqual(saved["snapshot_id"], "snap-new")
        self.assertFalse(saved["includes_tier2"])
        self.assertFalse(sup.calls[-1][1]["include_tier2"])

        self.assertTrue(await backend.snapshot_delete("snap-new"))

        fork = await backend.fork(
            snapshot_id="snap-new",
            count=2,
            workspace_mode="readonly",
            relay_artifacts=True,
            workspace_root="/ws",
        )
        self.assertEqual(fork["count"], 2)
        self.assertEqual(fork["workspace_mode"], "readonly")
        self.assertEqual([i["instance_id"] for i in fork["instances"]], ["i1", "i2"])
        self.assertEqual(fork["relay_id"], "relay-fork")

        exported = await backend.artifact_export("t1", "/ws", paths=["dist"], destination="relay")
        self.assertEqual(exported["destination"], "relay")
        self.assertEqual(exported["total_bytes"], 5)
        self.assertEqual(exported["relay_id"], "relay-1")

        imported = await backend.artifact_import("t1", "/ws", "relay-1", paths=["dist"])
        self.assertEqual(imported["files_imported"], 1)
        self.assertEqual(imported["bytes_imported"], 5)

        pkgs = await backend.packages_list("/ws")
        self.assertEqual(pkgs["managers"][0]["manager"], "uv")

        mutated = await backend.packages_mutate("/ws", "uv", "add", ["httpx"], dev=True)
        self.assertTrue(mutated["ok"])
        self.assertEqual(mutated["changed"], ["httpx"])
        self.assertEqual(mutated["lockfiles"], ["uv.lock"])
        self.assertEqual(mutated["logs"], "installed")
        self.assertTrue(sup.calls[-1][1]["dev"])

    async def test_bare_supervisor_fallback_uses_call(self) -> None:
        sup = _BareSupervisor({"sandbox.snapshot.list": {"snapshots": []}})
        backend = ProxiedSandboxBackend(supervisor=sup, info=_info())
        res = await backend.snapshot_list("/ws")
        self.assertEqual(res, {"backend_id": "acme-scale", "snapshots": []})
        method, params = sup.calls[0]
        self.assertEqual(method, "sandbox.snapshot.list")
        self.assertEqual(params["backend_id"], "acme-scale")

    async def test_session_scale_methods_forward_with_session_context(self) -> None:
        sup = _BareSupervisor(
            {
                "sandbox.snapshot.save": {
                    "snapshot_id": "snap-s",
                    "name": "snap",
                    "env_hash": "env-1",
                },
                "sandbox.artifact.export": {
                    "files": [{"path": "dist/a.js", "size_bytes": 3}],
                    "destination": "relay",
                    "relay_id": "relay-s",
                },
                "sandbox.artifact.import": {
                    "relay_id": "relay-s",
                    "paths": ["dist/a.js"],
                },
            }
        )
        info = _info()
        session = ProxiedSandboxSession(
            supervisor=sup,
            info=info,
            session_id="sbx-1",
            thread_id="thr-1",
            workspace_root="/ws",
            policy="workspace-write",
        )
        saved = await session.snapshot_save("snap", include_tier2=False)
        self.assertEqual(saved["snapshot_id"], "snap-s")
        self.assertEqual(saved["backend_id"], "acme-scale")
        method, params = sup.calls[0]
        self.assertEqual(method, "sandbox.snapshot.save")
        self.assertEqual(params["session_id"], "sbx-1")
        self.assertEqual(params["thread_id"], "thr-1")
        self.assertEqual(params["workspace_root"], "/ws")
        self.assertFalse(params["include_tier2"])

        exported = await session.artifact_export(paths=["dist"], destination="relay")
        self.assertEqual(exported["total_bytes"], 3)
        self.assertEqual(exported["relay_id"], "relay-s")
        method, params = sup.calls[-1]
        self.assertEqual(method, "sandbox.artifact.export")
        self.assertEqual(params["session_id"], "sbx-1")

        imported = await session.artifact_import("relay-s", paths=["dist"])
        self.assertEqual(imported["files_imported"], 1)
        self.assertEqual(imported["relay_id"], "relay-s")


class TestLegacyDegradation(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_capabilities_rejected_before_worker_call(self) -> None:
        sup = _RecordingHost()
        info = _info(
            supports_env_build=False,
            supports_snapshots=False,
            supports_fork=False,
            supports_artifact_relay=False,
        )
        backend = ProxiedSandboxBackend(supervisor=sup, info=info)
        cases = [
            ("supports_env_build", lambda: backend.env_build("/ws", "h", {})),
            ("supports_env_build", lambda: backend.env_gc("/ws")),
            ("supports_snapshots", lambda: backend.snapshot_list("/ws")),
            ("supports_snapshots", lambda: backend.snapshot_save("t", "/ws", "n")),
            ("supports_snapshots", lambda: backend.snapshot_delete("s")),
            ("supports_fork", lambda: backend.fork(snapshot_id="s")),
            ("supports_artifact_relay", lambda: backend.artifact_export("t", "/ws")),
            ("supports_artifact_relay", lambda: backend.artifact_import("t", "/ws", "r")),
            ("supports_env_build", lambda: backend.packages_list("/ws")),
            ("supports_env_build", lambda: backend.packages_mutate("/ws", "uv", "add", ["x"])),
        ]
        for capability, invoker in cases:
            with self.assertRaises(RpcError) as ctx:
                await invoker()
            self.assertEqual(ctx.exception.code, SANDBOX_CAPABILITY_UNSUPPORTED)
            data = ctx.exception.data or {}
            self.assertEqual(data.get("backend_id"), "acme-scale")
            self.assertEqual(data.get("capability"), capability)
            self.assertTrue(data.get("method"))
        self.assertEqual(sup.calls, [])

        session = ProxiedSandboxSession(
            supervisor=sup,
            info=info,
            session_id="sbx-legacy",
            thread_id="thr-legacy",
            workspace_root="/ws",
            policy="workspace-write",
        )
        for coro in (
            session.snapshot_save("n"),
            session.artifact_export(),
            session.artifact_import("relay"),
        ):
            with self.assertRaises(RpcError) as ctx:
                await coro
            self.assertEqual(ctx.exception.code, SANDBOX_CAPABILITY_UNSUPPORTED)
        self.assertEqual(sup.calls, [])

    async def test_old_worker_missing_method_maps_to_capability_unsupported(self) -> None:
        sup = _RecordingHost(
            error=RpcError(METHOD_NOT_FOUND, "Unknown host method: 'sandbox.env.build'")
        )
        backend = ProxiedSandboxBackend(supervisor=sup, info=_info())
        with self.assertRaises(RpcError) as ctx:
            await backend.env_build("/ws", "h", {})
        self.assertEqual(ctx.exception.code, SANDBOX_CAPABILITY_UNSUPPORTED)
        data = ctx.exception.data or {}
        self.assertEqual(data.get("capability"), "supports_env_build")
        self.assertEqual(data.get("method"), "env_build")
        self.assertEqual(sup.calls[0][0], "sandbox.env.build")

        session = ProxiedSandboxSession(
            supervisor=sup,
            info=_info(),
            session_id="sbx-1",
            thread_id="thr-1",
            workspace_root="/ws",
            policy="workspace-write",
        )
        with self.assertRaises(RpcError) as ctx2:
            await session.snapshot_save("n")
        self.assertEqual(ctx2.exception.code, SANDBOX_CAPABILITY_UNSUPPORTED)

    async def test_worker_business_error_is_not_masked(self) -> None:
        sup = _RecordingHost(error=RpcError(-32034, "runtime unavailable"))
        backend = ProxiedSandboxBackend(supervisor=sup, info=_info())
        with self.assertRaises(RpcError) as ctx:
            await backend.env_build("/ws", "h", {})
        self.assertEqual(ctx.exception.code, -32034)


class TestStreamingBuildLogs(unittest.IsolatedAsyncioTestCase):
    async def test_env_build_streams_progress_and_unregisters_listener(self) -> None:
        sup = _StreamingSupervisor()
        backend = ProxiedSandboxBackend(supervisor=sup, info=_info())
        seen: list[str] = []
        res = await backend.env_build("/ws", "abc123", {}, on_log=seen.append)
        self.assertTrue(res["ok"])
        self.assertEqual(seen, ["step 1", "step 2"])
        self.assertEqual(res["logs"], "step 1\nstep 2")
        self.assertEqual(sup._listeners, {})

    async def test_host_dispatches_progress_notification_by_request_and_plugin(self) -> None:
        host = PluginHostSupervisor()
        seen: list[str] = []
        remove = host.add_progress_listener(
            request_id="req-1", plugin_id="acme/scale", callback=seen.append
        )

        def _progress(**extra: str) -> dict[str, Any]:
            params = {
                "stream": "progress",
                "chunk": "building",
                "plugin_id": "acme/scale",
                "request_id": "req-1",
                "backend_id": "acme-scale",
                "env_hash": "h1",
            }
            params.update(extra)
            return {"jsonrpc": "2.0", "method": "stream.chunk", "params": params}

        await host._handle_reverse_message(_progress())
        self.assertEqual(seen, ["building"])
        # Wrong plugin id must not receive logs even with a matching request id.
        await host._handle_reverse_message(_progress(plugin_id="other/plugin", chunk="wrong"))
        self.assertEqual(seen, ["building"])
        # Old worker notifications without request_id must not broadcast.
        no_id = _progress(chunk="old-worker")
        del no_id["params"]["request_id"]
        await host._handle_reverse_message(no_id)
        self.assertEqual(seen, ["building"])
        remove()
        await host._handle_reverse_message(_progress(chunk="ignored"))
        self.assertEqual(seen, ["building"])

    async def test_old_worker_without_request_id_falls_back_to_result_logs(self) -> None:
        host = PluginHostSupervisor()

        async def fake_call(
            method: str, params: dict[str, Any] | None = None, *, timeout: Any = None
        ) -> Any:
            data = dict(params or {})
            await host._handle_reverse_message(
                {
                    "jsonrpc": "2.0",
                    "method": "stream.chunk",
                    "params": {
                        "stream": "progress",
                        "chunk": "legacy-ignored",
                        "plugin_id": "acme/scale",
                        "backend_id": "acme-scale",
                        "env_hash": data.get("env_hash"),
                    },
                }
            )
            return {"ok": True, "image_ref": "img:old", "logs": "legacy-1\nlegacy-2"}

        host.call = fake_call  # type: ignore[method-assign]
        backend = ProxiedSandboxBackend(supervisor=host, info=_info())
        seen: list[str] = []
        res = await backend.env_build("/ws", "h1", {}, on_log=seen.append)
        self.assertTrue(res["ok"])
        self.assertEqual(seen, ["legacy-1", "legacy-2"])
        self.assertEqual(host._progress_listeners, {})

    async def test_concurrent_same_hash_builds_are_isolated_by_request_id(self) -> None:
        host = PluginHostSupervisor()
        started = asyncio.Event()
        release = asyncio.Event()
        requests: list[dict[str, Any]] = []

        async def fake_call(
            method: str, params: dict[str, Any] | None = None, *, timeout: Any = None
        ) -> Any:
            data = dict(params or {})
            requests.append(data)
            if len(requests) >= 2:
                started.set()
            await release.wait()
            return {
                "ok": True,
                "image_ref": f"img:{data.get('env_hash')}",
                "logs": f"result-{data.get('workspace_root')}",
            }

        host.call = fake_call  # type: ignore[method-assign]
        backend = ProxiedSandboxBackend(supervisor=host, info=_info())
        logs_a: list[str] = []
        logs_b: list[str] = []
        task_a = asyncio.create_task(
            backend.env_build("/ws/a", "samehash", {}, on_log=logs_a.append)
        )
        task_b = asyncio.create_task(
            backend.env_build("/ws/b", "samehash", {}, on_log=logs_b.append)
        )
        await asyncio.wait_for(started.wait(), timeout=5)
        self.assertEqual(len(requests), 2)
        request_ids = {str(r.get("request_id") or "") for r in requests}
        self.assertEqual(len(request_ids), 2)
        self.assertNotIn("", request_ids)
        by_ws = {str(r["workspace_root"]): str(r["request_id"]) for r in requests}

        async def _progress(plugin_id: str, request_id: str, chunk: str) -> None:
            await host._handle_reverse_message(
                {
                    "jsonrpc": "2.0",
                    "method": "stream.chunk",
                    "params": {
                        "stream": "progress",
                        "chunk": chunk,
                        "plugin_id": plugin_id,
                        "request_id": request_id,
                        "backend_id": "acme-scale",
                        "env_hash": "samehash",
                    },
                }
            )

        # Cross-plugin source is dropped even with a valid request id.
        await _progress("other/plugin", by_ws["/ws/a"], "wrong-plugin")
        await _progress("acme/scale", by_ws["/ws/a"], "A-step")
        await _progress("acme/scale", by_ws["/ws/b"], "B-step")
        release.set()
        res_a, res_b = await asyncio.gather(task_a, task_b)
        self.assertEqual(logs_a, ["A-step"])
        self.assertEqual(logs_b, ["B-step"])
        self.assertEqual(res_a["image_ref"], "img:samehash")
        self.assertEqual(res_b["image_ref"], "img:samehash")
        self.assertEqual(res_a["logs"], "result-/ws/a")
        self.assertEqual(res_b["logs"], "result-/ws/b")
        self.assertEqual(host._progress_listeners, {})

        # Listeners are unregistered after completion.
        await _progress("acme/scale", by_ws["/ws/a"], "late")
        self.assertEqual(logs_a, ["A-step"])

    async def test_listener_removed_when_env_build_errors(self) -> None:
        host = PluginHostSupervisor()

        async def fake_call(
            method: str, params: dict[str, Any] | None = None, *, timeout: Any = None
        ) -> Any:
            raise RpcError(-32032, "build failed")

        host.call = fake_call  # type: ignore[method-assign]
        backend = ProxiedSandboxBackend(supervisor=host, info=_info())
        seen: list[str] = []
        with self.assertRaises(RpcError):
            await backend.env_build("/ws", "h1", {}, on_log=seen.append)
        self.assertEqual(seen, [])
        self.assertEqual(host._progress_listeners, {})


if __name__ == "__main__":
    unittest.main()
