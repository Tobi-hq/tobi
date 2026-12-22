"""Integration tests for the Scale API ``sandbox.*`` RPC handlers (ENVIRONMENT.md §5)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from tobi_harness.errors import (
    INVALID_PARAMS,
    METHOD_NOT_FOUND,
    SANDBOX_BACKEND_NOT_FOUND,
    SANDBOX_CAPABILITY_UNSUPPORTED,
    SANDBOX_ENV_BUILD_FAILED,
    SANDBOX_ENV_UNTRUSTED,
    SANDBOX_RUNTIME_UNAVAILABLE,
    RpcError,
)

ENV_YAML = """\
id: test-env
base: python:3.12-slim
deps_dir: ${TOBI_PERSISTENT_ROOT}/tobi-deps
lockfiles:
  - uv.lock
setup:
  - name: install
    run: echo install
artifacts:
  - dist
vars:
  VIRTUAL_ENV: ${TOBI_DEPS_DIR}/.venv
  PATH: ${TOBI_DEPS_DIR}/.venv/bin:/usr/bin
secrets:
  build: [NPM_TOKEN]
  runtime: [OPENAI_API_KEY]
network:
  ports: [3000]
gc:
  keep_previous_bases: 1
"""


class FakeTrustStore:
    def __init__(self) -> None:
        self.records: dict[str, dict[str, Any]] = {}
        self.builds: list[dict[str, Any]] = []

    def get_trust(self, workspace_root: str) -> dict[str, Any] | None:
        return self.records.get(workspace_root)

    def trust_env(self, workspace_root: str, sha256: str) -> dict[str, Any]:
        rec = {
            "workspace_root": workspace_root,
            "trusted_sha256": sha256,
            "env_hash": "",
            "built_env_hash": "",
            "trusted_at": "2026-01-01T00:00:00Z",
        }
        self.records[workspace_root] = rec
        return rec

    def record_build(
        self,
        workspace_root: str,
        env_hash: str,
        *,
        image_ref: str | None = None,
        runtime: str | None = None,
    ) -> None:
        rec = self.records.setdefault(workspace_root, {})
        rec["built_env_hash"] = env_hash
        rec["image_ref"] = image_ref
        rec["runtime"] = runtime
        self.builds.append(
            {"workspace_root": workspace_root, "env_hash": env_hash, "image_ref": image_ref}
        )


class FakeSession:
    def __init__(self, backend_id: str, thread_id: str, workspace_root: str) -> None:
        self.session_id = f"{backend_id}:{thread_id}"
        self.backend_id = backend_id
        self.thread_id = thread_id
        self.workspace_root = workspace_root
        self.fs_mode = "proxied"
        self.policy = "workspace-write"
        self.saved: list[tuple[str, bool]] = []

    async def snapshot_save(self, name: str, *, include_tier2: bool = True) -> dict[str, Any]:
        self.saved.append((name, include_tier2))
        return {
            "snapshot_id": f"snap-{name}",
            "name": name,
            "env_hash": "abc123def456",
            "includes_tier2": include_tier2,
            "created_at": "2026-01-01T00:00:00Z",
        }

    async def artifact_export(
        self, *, paths: list[str] | None = None, destination: str = "host"
    ) -> dict[str, Any]:
        return {
            "destination": destination,
            "files": [{"path": p, "size_bytes": 4} for p in (paths or ["dist/app.js"])],
            "total_bytes": 4 * len(paths or ["dist/app.js"]),
            "relay_id": "relay-1" if destination == "relay" else None,
        }

    async def artifact_import(
        self, relay_id: str, *, paths: list[str] | None = None
    ) -> dict[str, Any]:
        return {
            "relay_id": relay_id,
            "paths": paths or ["dist/app.js"],
            "files_imported": len(paths or ["dist/app.js"]),
            "bytes_imported": 4,
        }


class FakeBackend:
    def __init__(
        self,
        backend_id: str = "fake-oci",
        *,
        env_build: bool = True,
        snapshots: bool = True,
        fork: bool = True,
        artifact_relay: bool = True,
        build_result: dict[str, Any] | None = None,
        build_error: Exception | None = None,
    ) -> None:
        self.backend_id = backend_id
        self.build_result = build_result
        self.build_error = build_error
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.info = SimpleNamespace(
            backend_id=backend_id,
            plugin_id=None,
            configured=True,
            supported_policies=["workspace-write"],
            supports_network_isolation=False,
            supports_ro_git=False,
            supports_native_checkpoint=False,
            supports_suspend_resume=False,
            supports_port_forward=False,
            supports_file_sync=False,
            supports_pty=False,
            supports_targets=False,
            supports_env_build=env_build,
            supports_snapshots=snapshots,
            supports_fork=fork,
            supports_artifact_relay=artifact_relay,
            persistent_root="/srv/data",
        )

    async def create_session(
        self, thread_id: str, workspace_root: str, policy: Any, config: Any = None
    ) -> FakeSession:
        return FakeSession(self.backend_id, thread_id, workspace_root)

    async def detect_runtime(self) -> dict[str, Any]:
        return {"available": True, "engine": "docker", "version": "27.0"}

    async def env_base_status(self, workspace_root: str, env_hash: str) -> dict[str, Any]:
        return {"up_to_date": True, "image_ref": f"tobi-env/ws:{env_hash}"}

    async def env_gc_candidates(self, workspace_root: str) -> list[str]:
        return ["tobi-env/ws:oldhash"]

    async def env_build(
        self,
        workspace_root: str,
        env_hash: str,
        contract: dict[str, Any],
        *,
        config: Any = None,
        force: bool = False,
        on_log: Any = None,
    ) -> dict[str, Any]:
        self.calls.append(("env_build", (workspace_root, env_hash), {"force": force}))
        if self.build_error is not None:
            raise self.build_error
        if on_log is not None:
            on_log("step 1/2: base image")
            on_log("step 2/2: setup done")
        if self.build_result is not None:
            return dict(self.build_result)
        return {
            "ok": True,
            "image_ref": f"tobi-env/ws:{env_hash}",
            "logs": "step 1/2: base image\nstep 2/2: setup done",
            "runtime": "docker",
        }

    async def env_gc(
        self,
        workspace_root: str | None,
        env_hash: str | None,
        *,
        config: Any = None,
        prune_orphans: bool = True,
    ) -> dict[str, Any]:
        self.calls.append(("env_gc", (workspace_root, env_hash), {"prune_orphans": prune_orphans}))
        return {
            "removed_images": ["tobi-env/ws:oldhash"],
            "removed_containers": ["ctr-1"],
            "removed_volumes": [],
            "skipped": [],
        }

    async def snapshot_list(
        self, workspace_root: str | None, *, config: Any = None
    ) -> dict[str, Any]:
        return {"snapshots": [{"snapshot_id": "snap-1", "name": "base"}]}

    async def snapshot_save(
        self,
        thread_id: str,
        workspace_root: str,
        name: str,
        *,
        include_tier2: bool = True,
        config: Any = None,
    ) -> dict[str, Any]:
        return {"snapshot_id": f"snap-{name}", "name": name, "includes_tier2": include_tier2}

    async def snapshot_delete(self, snapshot_id: str, *, config: Any = None) -> dict[str, Any]:
        return {"deleted": True, "snapshot_id": snapshot_id}

    async def fork(
        self,
        *,
        source_thread_id: str | None = None,
        snapshot_id: str | None = None,
        count: int = 1,
        workspace_mode: str = "worktree",
        relay_artifacts: bool = False,
        workspace_root: str = "",
        config: Any = None,
    ) -> dict[str, Any]:
        return {
            "instances": [
                {"instance_id": f"inst-{i}", "workspace_mode": workspace_mode} for i in range(count)
            ],
            "relay_id": "relay-1" if relay_artifacts else None,
        }

    async def artifact_export(
        self,
        thread_id: str,
        workspace_root: str,
        *,
        paths: list[str] | None = None,
        destination: str = "host",
        config: Any = None,
    ) -> dict[str, Any]:
        return {
            "destination": destination,
            "files": [{"path": p, "size_bytes": 10} for p in (paths or ["dist/app.js"])],
            "relay_id": "relay-1" if destination == "relay" else None,
        }

    async def artifact_import(
        self,
        thread_id: str,
        workspace_root: str,
        relay_id: str,
        *,
        paths: list[str] | None = None,
        config: Any = None,
    ) -> dict[str, Any]:
        return {
            "relay_id": relay_id,
            "paths": paths or ["dist/app.js"],
            "files_imported": 1,
            "bytes_imported": 10,
        }

    async def packages_list(self, workspace_root: str, *, config: Any = None) -> dict[str, Any]:
        return {"managers": [{"manager": "uv", "packages": [{"name": "pytest", "version": "8.0"}]}]}

    async def packages_mutate(
        self,
        workspace_root: str,
        manager: str,
        action: str,
        packages: list[str],
        *,
        dev: bool = False,
        config: Any = None,
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "changed": [f"{action}:{p}" for p in packages],
            "lockfiles": ["uv.lock"],
            "logs": "uv ok",
        }


def _write_env(workspace: Any, content: str = ENV_YAML) -> None:
    tobi = workspace / ".tobi"
    tobi.mkdir(parents=True, exist_ok=True)
    (tobi / "env.yaml").write_text(content, encoding="utf-8")
    (workspace / "uv.lock").write_text("version = 1\n", encoding="utf-8")


def _attach_fake_backend(kernel: Any, backend: FakeBackend | None = None) -> FakeBackend:
    b = backend or FakeBackend()
    kernel.sandbox_registry.register(b)
    return b


async def _make_fake_thread(kernel: Any, workspace: Any, backend_id: str = "fake-oci") -> str:
    r = await kernel.handle_rpc("thread.create", {"workspace_root": str(workspace)})
    tid = r["thread_id"]
    st = kernel._require_thread(tid)
    st.sandbox_backend = backend_id
    st.sandbox_session = FakeSession(backend_id, tid, str(workspace))
    return tid


async def test_env_status_reports_contract_and_capabilities(kernel, workspace):
    _write_env(workspace)
    store = FakeTrustStore()
    kernel.env_trust_store = store
    _attach_fake_backend(kernel)

    res = await kernel.handle_rpc(
        "sandbox.env.status",
        {"workspace_root": str(workspace), "backend_id": "fake-oci"},
    )
    assert res["present"] is True
    assert res["trusted"] is False
    assert res["trust_state"] == "untrusted"
    assert len(res["sha256"]) == 64
    assert res["env_hash"] and len(res["env_hash"]) == 12
    assert res["base_image"] == "python:3.12-slim"
    assert res["ports"] == [3000]
    assert res["keep_previous_bases"] == 1
    assert res["full_vars"]["VIRTUAL_ENV"] == "/srv/data/tobi-deps/.venv"
    assert res["secret_keys"] == {
        "build": ["NPM_TOKEN"],
        "runtime": ["OPENAI_API_KEY"],
    }
    assert res["capabilities"] == {
        "env_build": True,
        "snapshots": True,
        "fork": True,
        "artifact_relay": True,
        "persistent_root": "/srv/data",
    }
    assert res["runtime"]["engine"] == "docker"
    assert res["gc_candidates"] == ["tobi-env/ws:oldhash"]
    assert res["stale"] is True


async def test_env_trust_flow_and_change_detection(kernel, workspace):
    _write_env(workspace)
    store = FakeTrustStore()
    kernel.env_trust_store = store
    _attach_fake_backend(kernel)

    status = await kernel.handle_rpc(
        "sandbox.env.status",
        {"workspace_root": str(workspace), "backend_id": "fake-oci"},
    )
    sha = status["sha256"]

    with pytest.raises(RpcError) as exc:
        await kernel.handle_rpc(
            "sandbox.env.trust",
            {"workspace_root": str(workspace), "sha256": "0" * 64},
        )
    assert exc.value.code == INVALID_PARAMS

    trusted = await kernel.handle_rpc(
        "sandbox.env.trust",
        {"workspace_root": str(workspace), "sha256": sha},
    )
    assert trusted["trusted"] is True
    assert trusted["trusted_at"]

    status = await kernel.handle_rpc(
        "sandbox.env.status",
        {"workspace_root": str(workspace), "backend_id": "fake-oci"},
    )
    assert status["trusted"] is True
    assert status["trust_state"] == "trusted"
    assert status["changed"] is False

    _write_env(workspace, ENV_YAML.replace("python:3.12-slim", "python:3.13-slim"))
    status = await kernel.handle_rpc(
        "sandbox.env.status",
        {"workspace_root": str(workspace), "backend_id": "fake-oci"},
    )
    assert status["trusted"] is False
    assert status["changed"] is True
    assert status["trust_state"] == "stale"

    with pytest.raises(RpcError) as exc:
        await kernel.handle_rpc(
            "sandbox.env.build",
            {"workspace_root": str(workspace), "backend_id": "fake-oci"},
        )
    assert exc.value.code == SANDBOX_ENV_UNTRUSTED


async def test_env_build_streams_logs_records_build_and_gcs(kernel, workspace):
    _write_env(workspace)
    store = FakeTrustStore()
    kernel.env_trust_store = store
    _attach_fake_backend(kernel)
    events: list[tuple[str, dict[str, Any]]] = []
    kernel.subscribe_global(lambda ev, payload: events.append((ev, payload)))

    status = await kernel.handle_rpc(
        "sandbox.env.status",
        {"workspace_root": str(workspace), "backend_id": "fake-oci"},
    )
    await kernel.handle_rpc(
        "sandbox.env.trust",
        {"workspace_root": str(workspace), "sha256": status["sha256"]},
    )
    res = await kernel.handle_rpc(
        "sandbox.env.build",
        {"workspace_root": str(workspace), "backend_id": "fake-oci", "force": True},
    )
    assert res["ok"] is True
    assert res["env_hash"] == status["env_hash"]
    assert res["image_ref"] == f"tobi-env/ws:{status['env_hash']}"
    assert res["gc_removed"] == ["tobi-env/ws:oldhash"]
    assert "step 2/2" in res["logs"]
    assert store.builds and store.builds[-1]["env_hash"] == status["env_hash"]

    names = [n for n, _ in events]
    assert "sandbox.env.build.started" in names
    assert names.count("sandbox.env.build.log") == 2
    assert "sandbox.env.build.finished" in names
    log_payloads = [p for n, p in events if n == "sandbox.env.build.log"]
    assert [p["seq"] for p in log_payloads] == [1, 2]
    assert log_payloads[0]["line"] == "step 1/2: base image"


async def test_env_build_failure_maps_to_build_failed_with_logs(kernel, workspace):
    _write_env(workspace)
    kernel.env_trust_store = FakeTrustStore()
    _attach_fake_backend(
        kernel,
        FakeBackend(build_result={"ok": False, "error": "apt failed", "logs": "E: broken"}),
    )
    status = await kernel.handle_rpc(
        "sandbox.env.status",
        {"workspace_root": str(workspace), "backend_id": "fake-oci"},
    )
    await kernel.handle_rpc(
        "sandbox.env.trust",
        {"workspace_root": str(workspace), "sha256": status["sha256"]},
    )
    with pytest.raises(RpcError) as exc:
        await kernel.handle_rpc(
            "sandbox.env.build",
            {"workspace_root": str(workspace), "backend_id": "fake-oci"},
        )
    assert exc.value.code == SANDBOX_ENV_BUILD_FAILED
    assert exc.value.data["logs"] == "E: broken"
    assert exc.value.data["env_hash"] == status["env_hash"]


async def test_env_build_runtime_unavailable_and_capability_unsupported(kernel, workspace):
    _write_env(workspace)
    kernel.env_trust_store = FakeTrustStore()
    _attach_fake_backend(
        kernel,
        FakeBackend(
            build_error=RpcError(SANDBOX_RUNTIME_UNAVAILABLE, "no container runtime"),
        ),
    )
    status = await kernel.handle_rpc(
        "sandbox.env.status",
        {"workspace_root": str(workspace), "backend_id": "fake-oci"},
    )
    await kernel.handle_rpc(
        "sandbox.env.trust",
        {"workspace_root": str(workspace), "sha256": status["sha256"]},
    )
    with pytest.raises(RpcError) as exc:
        await kernel.handle_rpc(
            "sandbox.env.build",
            {"workspace_root": str(workspace), "backend_id": "fake-oci"},
        )
    assert exc.value.code == SANDBOX_RUNTIME_UNAVAILABLE

    kernel.sandbox_registry.register(
        FakeBackend("no-scale", env_build=False, snapshots=False, fork=False, artifact_relay=False)
    )
    with pytest.raises(RpcError) as exc:
        await kernel.handle_rpc(
            "sandbox.env.build",
            {"workspace_root": str(workspace), "backend_id": "no-scale"},
        )
    assert exc.value.code == SANDBOX_CAPABILITY_UNSUPPORTED
    assert exc.value.data == {"backend_id": "no-scale", "capability": "env_build"}


async def test_env_gc_normalizes_and_emits(kernel, workspace):
    _write_env(workspace)
    _attach_fake_backend(kernel)
    events: list[tuple[str, dict[str, Any]]] = []
    kernel.subscribe_global(lambda ev, payload: events.append((ev, payload)))
    res = await kernel.handle_rpc(
        "sandbox.env.gc",
        {
            "workspace_root": str(workspace),
            "backend_id": "fake-oci",
            "prune_orphans": True,
        },
    )
    assert res["removed_images"] == ["tobi-env/ws:oldhash"]
    assert res["removed_containers"] == ["ctr-1"]
    assert any(n == "sandbox.env.gc.finished" for n, _ in events)


async def test_snapshot_list_save_delete(kernel, workspace):
    _attach_fake_backend(kernel)
    _attach_fake_backend(kernel, FakeBackend("no-snap", snapshots=False))
    listed = await kernel.handle_rpc(
        "sandbox.snapshot.list", {"backend_id": "fake-oci", "workspace_root": str(workspace)}
    )
    assert listed["snapshots"] == [{"snapshot_id": "snap-1", "name": "base"}]

    tid = await _make_fake_thread(kernel, workspace)
    saved = await kernel.handle_rpc(
        "sandbox.snapshot.save",
        {"thread_id": tid, "name": "before-refactor", "include_tier2": False},
    )
    assert saved["snapshot_id"] == "snap-before-refactor"
    assert saved["includes_tier2"] is False
    assert saved["backend_id"] == "fake-oci"

    deleted = await kernel.handle_rpc(
        "sandbox.snapshot.delete",
        {"backend_id": "fake-oci", "snapshot_id": "snap-before-refactor"},
    )
    assert deleted == {
        "backend_id": "fake-oci",
        "snapshot_id": "snap-before-refactor",
        "deleted": True,
    }

    with pytest.raises(RpcError) as exc:
        await kernel.handle_rpc("sandbox.snapshot.list", {"backend_id": "no-snap"})
    assert exc.value.code == SANDBOX_CAPABILITY_UNSUPPORTED


async def test_fork_validates_and_returns_instances(kernel, workspace):
    _attach_fake_backend(kernel)
    with pytest.raises(RpcError) as exc:
        await kernel.handle_rpc("sandbox.fork", {"backend_id": "fake-oci"})
    assert exc.value.code == INVALID_PARAMS

    with pytest.raises(RpcError) as exc:
        await kernel.handle_rpc(
            "sandbox.fork",
            {"backend_id": "fake-oci", "snapshot_id": "snap-1", "count": 0},
        )
    assert exc.value.code == INVALID_PARAMS

    res = await kernel.handle_rpc(
        "sandbox.fork",
        {
            "backend_id": "fake-oci",
            "snapshot_id": "snap-1",
            "count": 2,
            "workspace_mode": "readonly",
            "relay_artifacts": True,
        },
    )
    assert res["backend_id"] == "fake-oci"
    assert res["count"] == 2
    assert res["workspace_mode"] == "readonly"
    assert len(res["instances"]) == 2
    assert res["relay_id"] == "relay-1"


async def test_artifact_export_import_and_path_guard(kernel, workspace):
    _attach_fake_backend(kernel)
    tid = await _make_fake_thread(kernel, workspace)
    exported = await kernel.handle_rpc(
        "sandbox.artifact.export",
        {"thread_id": tid, "paths": ["dist/app.js"], "destination": "relay"},
    )
    assert exported["destination"] == "relay"
    assert exported["relay_id"] == "relay-1"
    assert exported["total_bytes"] == 4

    imported = await kernel.handle_rpc(
        "sandbox.artifact.import",
        {"thread_id": tid, "relay_id": "relay-1", "paths": ["dist/app.js"]},
    )
    assert imported["files_imported"] == 1
    assert imported["bytes_imported"] == 4

    with pytest.raises(RpcError) as exc:
        await kernel.handle_rpc(
            "sandbox.artifact.export",
            {"thread_id": tid, "paths": ["../secret"]},
        )
    assert exc.value.code == INVALID_PARAMS

    with pytest.raises(RpcError) as exc:
        await kernel.handle_rpc(
            "sandbox.artifact.export",
            {"thread_id": tid, "destination": "cloud"},
        )
    assert exc.value.code == INVALID_PARAMS


async def test_packages_list_and_mutate_with_rebuild(kernel, workspace):
    _write_env(workspace)
    kernel.env_trust_store = FakeTrustStore()
    _attach_fake_backend(kernel)
    listed = await kernel.handle_rpc(
        "sandbox.env.packages.list",
        {"workspace_root": str(workspace), "backend_id": "fake-oci"},
    )
    assert listed["managers"][0]["manager"] == "uv"

    status = await kernel.handle_rpc(
        "sandbox.env.status",
        {"workspace_root": str(workspace), "backend_id": "fake-oci"},
    )
    await kernel.handle_rpc(
        "sandbox.env.trust",
        {"workspace_root": str(workspace), "sha256": status["sha256"]},
    )
    res = await kernel.handle_rpc(
        "sandbox.env.packages.mutate",
        {
            "workspace_root": str(workspace),
            "backend_id": "fake-oci",
            "manager": "uv",
            "action": "add",
            "packages": ["rich"],
            "dev": True,
            "rebuild_base": True,
        },
    )
    assert res["ok"] is True
    assert res["changed"] == ["add:rich"]
    assert res["build"]["env_hash"] == status["env_hash"]

    with pytest.raises(RpcError) as exc:
        await kernel.handle_rpc(
            "sandbox.env.packages.mutate",
            {
                "workspace_root": str(workspace),
                "backend_id": "fake-oci",
                "manager": "uv",
                "action": "delete",
                "packages": ["rich"],
            },
        )
    assert exc.value.code == INVALID_PARAMS


async def test_unknown_backend_and_thread_errors(kernel, workspace):
    with pytest.raises(RpcError) as exc:
        await kernel.handle_rpc("sandbox.snapshot.list", {"backend_id": "missing-backend"})
    assert exc.value.code == SANDBOX_BACKEND_NOT_FOUND

    with pytest.raises(RpcError):
        await kernel.handle_rpc("sandbox.snapshot.save", {"thread_id": "thr_missing", "name": "x"})


async def test_all_twelve_rpc_routes_registered(kernel):
    methods = [
        "sandbox.env.status",
        "sandbox.env.trust",
        "sandbox.env.build",
        "sandbox.env.gc",
        "sandbox.snapshot.list",
        "sandbox.snapshot.save",
        "sandbox.snapshot.delete",
        "sandbox.fork",
        "sandbox.artifact.export",
        "sandbox.artifact.import",
        "sandbox.env.packages.list",
        "sandbox.env.packages.mutate",
    ]
    from tobi_harness.app_server.methods.sandbox_env import SandboxEnvMethodsMixin

    for method in methods:
        handler_name = f"_rpc_{method.replace('.', '_')}"
        handler = getattr(kernel, handler_name, None)
        assert callable(handler), f"missing RPC route: {method}"
        assert getattr(handler, "__qualname__", "").startswith("SandboxEnvMethodsMixin.")
    assert SandboxEnvMethodsMixin in type(kernel).__mro__
    assert len(methods) == 12
    with pytest.raises(RpcError) as exc:
        await kernel.handle_rpc("sandbox.env.missing", {})
    assert exc.value.code == METHOD_NOT_FOUND
