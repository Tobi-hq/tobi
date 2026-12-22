"""Session-lifecycle regression tests for ``sandbox-oci``.

Covers SSH host-bind rejection, read-only host-write guards, session
unregister/reconnect pinning, fork resource/relay-lease cleanup, and
snapshot HEAD/contract protection.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tobi_harness.errors import RpcError
from tobi_harness.sandbox import env as env_mod
from tobi_harness.sandbox import oci_build, oci_lifecycle, oci_runtime, oci_scale
from tobi_harness.sandbox.oci_backend import OciSandboxBackend, OciSandboxSession

ENV_YAML = """\
id: tobi-dev
base: python:3.12-slim
lockfiles:
  - uv.lock
setup:
  - name: venv
    run: uv venv ${TOBI_DEPS_DIR}/.venv
artifacts:
  - dist
  - build
vars:
  PATH: ${TOBI_DEPS_DIR}/.venv/bin:/usr/bin:/bin
secrets:
  build: [NPM_TOKEN]
  runtime: [OPENAI_API_KEY]
network:
  ports: [3000]
gc:
  keep_previous_bases: 1
"""


class FakeExecutor:
    """Small stateful OCI CLI fake for lifecycle tests."""

    def __init__(self, runtime: oci_runtime.OciRuntime) -> None:
        self.runtime = runtime
        self.calls: list[list[str]] = []
        self.images: dict[str, dict[str, Any]] = {}
        self.volumes: dict[str, dict[str, Any]] = {}
        self.containers: dict[str, dict[str, Any]] = {}

    def run(
        self,
        args: list[str],
        *,
        timeout: float = 60.0,
        **_: Any,
    ) -> Any:
        argv = [str(a) for a in args]
        self.calls.append(argv)
        cmd = argv[0] if argv else ""
        if cmd == "image":
            sub = argv[1]
            if sub == "inspect":
                ref = argv[-1]
                img = self.images.get(ref)
                if img is None:
                    return SimpleNamespace(returncode=1, stdout="", stderr="missing")
                payload = {
                    "Id": f"sha256-{ref}",
                    "Created": img.get("created", ""),
                    "Config": {"Labels": img.get("labels") or {}},
                }
                return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
            if sub == "tag":
                src, dst = argv[2], argv[3]
                if src not in self.images:
                    return SimpleNamespace(returncode=1, stdout="", stderr="missing")
                self.images[dst] = {
                    "labels": dict(self.images[src].get("labels") or {}),
                    "created": "2026-01-01T00:00:00Z",
                }
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            if sub == "rm":
                ref = argv[-1]
                if ref in self.images:
                    del self.images[ref]
                    return SimpleNamespace(returncode=0, stdout=ref, stderr="")
                return SimpleNamespace(returncode=1, stdout="", stderr="missing")
            if sub == "ls":
                refs = [
                    ref
                    for ref, img in self.images.items()
                    if str((img.get("labels") or {}).get("tobi.managed", "")).lower() == "true"
                ]
                return SimpleNamespace(returncode=0, stdout="\n".join(refs), stderr="")
        if cmd == "volume":
            sub = argv[1]
            if sub == "create":
                labels: dict[str, str] = {}
                for i, tok in enumerate(argv):
                    if tok == "--label" and i + 1 < len(argv):
                        key, _, value = argv[i + 1].partition("=")
                        labels[key] = value
                name = argv[-1]
                self.volumes[name] = {"name": name, "labels": labels}
                return SimpleNamespace(returncode=0, stdout=name, stderr="")
            if sub == "inspect":
                name = argv[-1]
                vol = self.volumes.get(name)
                if vol is None:
                    return SimpleNamespace(returncode=1, stdout="", stderr="missing")
                return SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps({"Name": name, "Labels": dict(vol.get("labels") or {})}),
                    stderr="",
                )
            if sub == "ls":
                names = [
                    name
                    for name, vol in self.volumes.items()
                    if str((vol.get("labels") or {}).get("tobi.managed", "")).lower() == "true"
                ]
                return SimpleNamespace(returncode=0, stdout="\n".join(names), stderr="")
            if sub == "rm":
                name = argv[-1]
                if name in self.volumes:
                    del self.volumes[name]
                    return SimpleNamespace(returncode=0, stdout=name, stderr="")
                return SimpleNamespace(returncode=1, stdout="", stderr="missing")
        if cmd == "ps":
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if cmd == "rm":
            target = argv[-1]
            removed = False
            for cid, container in list(self.containers.items()):
                if cid == target or container.get("name") == target:
                    del self.containers[cid]
                    removed = True
            return SimpleNamespace(
                returncode=0 if removed else 1,
                stdout=target if removed else "",
                stderr="",
            )
        if cmd == "run":
            name = ""
            labels: dict[str, str] = {}
            for i, tok in enumerate(argv):
                if tok == "--name" and i + 1 < len(argv):
                    name = argv[i + 1]
                if tok == "--label" and i + 1 < len(argv):
                    key, _, value = argv[i + 1].partition("=")
                    labels[key] = value
            if name:
                self.containers.setdefault(name, {"name": name, "labels": dict(labels)})
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def _runtime(
    *,
    mode: str = "local",
    available: bool = True,
    ssh_target: oci_runtime.SshTarget | None = None,
    docker_host: str | None = None,
) -> oci_runtime.OciRuntime:
    return oci_runtime.OciRuntime(
        available=available,
        engine="docker" if available else None,
        version="24.0.7" if available else "",
        binary="/usr/bin/docker" if available else None,
        platform="darwin",
        mode=mode,
        ssh_target=ssh_target,
        docker_host=docker_host,
        daemon_available=available,
        reason="" if available else "no usable runtime",
    )


def _make_workspace(
    tmp_path: Path, *, name: str = "project", trusted: bool = True
) -> tuple[Path, env_mod.EnvTrustStore, str, str]:
    ws = tmp_path / name
    ws.mkdir(parents=True, exist_ok=True)
    (ws / ".tobi").mkdir(exist_ok=True)
    (ws / ".tobi" / "env.yaml").write_text(ENV_YAML, encoding="utf-8")
    (ws / "uv.lock").write_text("demo", encoding="utf-8")
    store = env_mod.EnvTrustStore(tmp_path / f"{name}.sqlite")
    loaded = env_mod.load_env_config(ws)
    assert loaded is not None
    cfg, _raw, file_sha = loaded
    if trusted:
        store.trust_env(ws, file_sha)
    env_hash = env_mod.compute_env_hash(cfg, ws)
    return ws, store, env_hash, file_sha


def _backend(
    tmp_path: Path,
    store: env_mod.EnvTrustStore,
    *,
    runtime: oci_runtime.OciRuntime | None = None,
    state_dir: Path | None = None,
    executor: FakeExecutor | None = None,
) -> tuple[OciSandboxBackend, FakeExecutor]:
    rt = runtime or _runtime()
    ex = executor or FakeExecutor(rt)
    be = OciSandboxBackend(
        runtime=rt,
        executor=ex,
        state_dir=state_dir or (tmp_path / "oci-state"),
        env_trust_store=store,
    )
    return be, ex


def test_ssh_runtime_rejects_host_bind_before_executor(tmp_path: Path) -> None:
    import asyncio

    ws, store, env_hash, _sha = _make_workspace(tmp_path)
    target = oci_runtime.SshTarget("dev", "host", None, "ssh://dev@host")
    rt = _runtime(
        mode="ssh",
        ssh_target=target,
        docker_host="ssh://dev@host",
    )
    be, ex = _backend(tmp_path, store, runtime=rt)

    async def run_all() -> None:
        for coro in (
            be.create_session("t1", str(ws), "workspace-write"),
            be.fork(
                source_thread_id="t1",
                workspace_mode="readonly",
            ),
            be.snapshot_save("t1", str(ws), "s", include_tier2=False),
            be.artifact_export("t1", str(ws), paths=["dist"], destination="host"),
        ):
            with pytest.raises(RpcError) as exc:
                await coro
            assert exc.value.code == -32034

    asyncio.run(run_all())
    with pytest.raises(RpcError) as exc_env:
        asyncio.run(be.env_build(str(ws), env_hash, {}))
    assert exc_env.value.code == -32034
    with pytest.raises(RpcError) as exc_pkg:
        asyncio.run(be.packages_mutate(str(ws), "npm", "add", ["left-pad"]))
    assert exc_pkg.value.code == -32034
    assert ex.calls == []

    session = OciSandboxSession(
        thread_id="ssh-session",
        workspace_root=str(ws),
        policy="workspace-write",
        runtime=rt,
        executor=ex,
    )
    with pytest.raises(RpcError) as exc_build:
        session.build_run_argv("echo hi", container_name="tobi-ssh")
    assert exc_build.value.code == -32034
    with pytest.raises(RpcError) as exc_exec:
        asyncio.run(session.exec("echo hi"))
    assert exc_exec.value.code == -32034
    assert ex.calls == []


def test_readonly_blocks_host_writes_and_fork_cannot_escalate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    ws, store, _env_hash, _sha = _make_workspace(tmp_path)
    (ws / "dist").mkdir()
    (ws / "dist" / "app.js").write_text("keep", encoding="utf-8")
    be, ex = _backend(tmp_path, store)
    session = asyncio.run(be.create_session("ro-source", str(ws), "workspace-write"))
    session.set_policy("read-only")
    # create_session legitimately resolved the tier-3 base image above; the
    # assertions below verify that blocked operations never touch the CLI.
    ex.calls.clear()

    with pytest.raises(RpcError) as exc_write:
        asyncio.run(session.fs_write("pwned.txt", "x"))
    assert exc_write.value.code == -32012
    assert not (ws / "pwned.txt").exists()
    with pytest.raises(RpcError) as exc_export:
        asyncio.run(session.artifact_export(paths=["dist"], destination="host"))
    assert exc_export.value.code == -32012
    assert (ws / "dist" / "app.js").read_text(encoding="utf-8") == "keep"
    with pytest.raises(RpcError) as exc_restore:
        asyncio.run(session.checkpoint_restore("deadbeef"))
    assert exc_restore.value.code == -32012
    with pytest.raises(RpcError) as exc_ckpt:
        asyncio.run(session.checkpoint_create("turn_1"))
    assert exc_ckpt.value.code == -32012
    assert ex.calls == []

    allowed_substitution, _ = session.command_allowed("echo $(touch pwned)")
    assert allowed_substitution is False
    allowed_redirect, _ = session.command_allowed("echo hi > pwned.txt")
    assert allowed_redirect is False

    ro_fork = OciSandboxSession(
        thread_id="fork-ro",
        workspace_root=str(ws),
        policy="workspace-write",
        runtime=_runtime(),
        executor=ex,
        backend=be,
        readonly=True,
    )
    assert ro_fork.policy == "read-only"
    ro_fork.set_policy("workspace-write")
    assert ro_fork.policy == "read-only"
    assert ro_fork._effective_readonly() is True
    assert ro_fork._fs_helper.policy == "read-only"
    with pytest.raises(RpcError) as exc_fork_write:
        asyncio.run(ro_fork.fs_write("dist/app.js", "overwrite"))
    assert exc_fork_write.value.code == -32012
    with pytest.raises(RpcError):
        asyncio.run(ro_fork.artifact_export(paths=["dist"], destination="host"))
    ro_fork._fs_helper.policy = "workspace-write"
    with pytest.raises(RpcError):
        asyncio.run(ro_fork.fs_write("dist/app.js", "overwrite"))
    assert (ws / "dist" / "app.js").read_text(encoding="utf-8") == "keep"

    def fake_prepare(
        mode: str,
        source_root: str,
        dest_root: Path,
        *,
        instance_id: str,
        **kwargs: Any,
    ) -> tuple[str, bool, str | None]:
        dest = Path(dest_root) / "worktrees" / f"{mode}-{instance_id}"
        dest.mkdir(parents=True, exist_ok=True)
        return str(dest), False, str(dest)

    monkeypatch.setattr(oci_scale, "prepare_fork_workspace", fake_prepare)
    forked = asyncio.run(
        be.fork(
            source_thread_id="ro-source",
            workspace_mode="worktree",
            count=1,
        )
    )
    child = be._sessions[forked["instances"][0]["session_id"]]
    assert child.readonly is True
    assert child.policy == "read-only"
    with pytest.raises(RpcError):
        asyncio.run(child.fs_write("dist/app.js", "overwrite"))


def test_destroy_unregisters_and_reconnect_config_is_pinned(
    tmp_path: Path,
) -> None:
    import asyncio

    ws, store, env_hash, file_sha = _make_workspace(tmp_path)
    state_dir = tmp_path / "oci-state"
    be, _ex = _backend(tmp_path, store, state_dir=state_dir)
    session = asyncio.run(be.create_session("pin-thread", str(ws), "workspace-write"))
    session_id = session.session_id
    assert be._sessions[session_id] is session
    assert be._thread_sessions["pin-thread"] == session_id
    assert env_hash in be._active_env_hashes(str(ws))

    asyncio.run(session.destroy())
    assert session_id not in be._sessions
    assert "pin-thread" not in be._thread_sessions
    assert env_hash not in be._active_env_hashes(str(ws))

    # Matching reconnect succeeds.
    again = asyncio.run(be.create_session("pin-thread", str(ws), "workspace-write"))
    assert again.env_hash == env_hash
    asyncio.run(again.destroy())

    # Simulated server restart with modified/untrusted env.yaml must fail loudly.
    (ws / ".tobi" / "env.yaml").write_text(
        ENV_YAML.replace("python:3.12-slim", "python:3.11-slim"),
        encoding="utf-8",
    )
    be2, ex2 = _backend(tmp_path, store, state_dir=state_dir)
    with pytest.raises(RpcError) as exc:
        asyncio.run(be2.create_session("pin-thread", str(ws), "workspace-write"))
    assert exc.value.code == -32031
    assert be2._sessions == {}
    assert ex2.calls == []

    # Retrusting a different contract still refuses to silently switch config.
    loaded = env_mod.load_env_config(ws)
    assert loaded is not None
    store.trust_env(ws, loaded[2])
    be3, _ex3 = _backend(tmp_path, store, state_dir=state_dir)
    with pytest.raises(RpcError) as exc3:
        asyncio.run(be3.create_session("pin-thread", str(ws), "workspace-write"))
    assert exc3.value.code == -32031
    assert be3._sessions == {}
    assert loaded[2] != file_sha


def test_fork_cleanup_relay_leases_and_export_protection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    ws, store, _env_hash, _sha = _make_workspace(tmp_path)
    (ws / "user.txt").write_text("keep me", encoding="utf-8")
    be, ex = _backend(tmp_path, store)
    asyncio.run(be.create_session("src", str(ws), "workspace-write"))

    def fake_prepare(
        mode: str,
        source_root: str,
        dest_root: Path,
        *,
        instance_id: str,
        **kwargs: Any,
    ) -> tuple[str, bool, str | None]:
        dest = Path(dest_root) / "worktrees" / f"{mode}-{instance_id}"
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "temp.txt").write_text("temp", encoding="utf-8")
        return str(dest), False, str(dest)

    monkeypatch.setattr(oci_scale, "prepare_fork_workspace", fake_prepare)

    def failing_copy(executor: Any, **kwargs: Any) -> None:
        dst_ws = kwargs["dst_ws"]
        scope = kwargs["dst_scope"]
        rel = "dist"
        vol = oci_build.tier2_volume_name(dst_ws, rel, scope_id=scope)
        ex.volumes[vol] = {
            "name": vol,
            "labels": {
                "tobi.managed": "true",
                "tobi.role": "tier2",
                "tobi.workspace_id": oci_build.workspace_slug(dst_ws),
                "tobi.tier2": rel,
            },
        }
        raise oci_scale.OciScaleError("injected tier-2 failure")

    be._copy_tier2_scope_sync = failing_copy  # type: ignore[method-assign]
    with pytest.raises(RpcError):
        asyncio.run(
            be.fork(
                source_thread_id="src",
                workspace_mode="worktree",
                count=1,
                relay_artifacts=True,
            )
        )
    assert be._fork_instances == {}
    assert be._relay_leases == {}
    assert be._relays == set()
    assert all(not n.startswith("tobi-relay-") for n in ex.volumes)
    assert all(
        "tier2" not in name or name == oci_build.tier2_volume_name(ws, "dist")
        for name in ex.volumes
    )
    fork_root = be._state_root() / "forks"
    assert not any(fork_root.rglob("worktree-*")) if fork_root.exists() else True
    assert (ws / "user.txt").read_text(encoding="utf-8") == "keep me"

    def successful_copy(executor: Any, **kwargs: Any) -> None:
        dst_ws = kwargs["dst_ws"]
        scope = kwargs["dst_scope"]
        rel = "dist"
        vol = oci_build.tier2_volume_name(dst_ws, rel, scope_id=scope)
        ex.volumes[vol] = {
            "name": vol,
            "labels": {
                "tobi.managed": "true",
                "tobi.role": "tier2",
                "tobi.workspace_id": oci_build.workspace_slug(dst_ws),
                "tobi.tier2": rel,
            },
        }

    be._copy_tier2_scope_sync = successful_copy  # type: ignore[method-assign]
    out = asyncio.run(
        be.fork(
            source_thread_id="src",
            workspace_mode="worktree",
            count=1,
            relay_artifacts=True,
        )
    )
    inst = out["instances"][0]
    relay_id = out["relay_id"]
    relay_vol = oci_build.relay_volume_name(relay_id)
    scope_vol = oci_build.tier2_volume_name(
        inst["workspace_root"], "dist", scope_id=inst["instance_id"]
    )
    assert Path(inst["workspace_root"]).is_dir()
    assert relay_vol in ex.volumes
    assert scope_vol in ex.volumes
    assert be._fork_instances[inst["instance_id"]]["session_id"] == inst["session_id"]

    asyncio.run(be.destroy_fork_instance(inst["instance_id"]))
    assert inst["session_id"] not in be._sessions
    assert not Path(inst["workspace_root"]).exists()
    assert scope_vol not in ex.volumes
    assert relay_vol not in ex.volumes
    assert be._relay_leases == {}
    assert (ws / "user.txt").read_text(encoding="utf-8") == "keep me"

    # Exported relay stays protected from GC until import completes.
    exported = asyncio.run(be.artifact_export("src", str(ws), paths=["dist"], destination="relay"))
    export_relay_id = exported["relay_id"]
    export_relay_vol = oci_build.relay_volume_name(export_relay_id)
    assert export_relay_id in be._relays
    assert export_relay_vol in be._active_volumes()
    gc1 = asyncio.run(be.env_gc(str(ws), None, prune_orphans=True))
    assert export_relay_vol in ex.volumes
    assert export_relay_vol not in gc1["removed_volumes"]

    other_ws = tmp_path / "other"
    other_ws.mkdir()
    with pytest.raises(RpcError) as exc_cross:
        asyncio.run(
            be.artifact_import(
                "other-thread",
                str(other_ws),
                export_relay_id,
                paths=["dist"],
            )
        )
    assert exc_cross.value.code == -32012

    imported = asyncio.run(be.artifact_import("src", str(ws), export_relay_id, paths=["dist"]))
    assert imported["relay_id"] == export_relay_id
    assert export_relay_id not in be._relay_leases
    asyncio.run(be.env_gc(str(ws), None, prune_orphans=True))
    assert export_relay_vol not in ex.volumes
    assert (ws / "user.txt").read_text(encoding="utf-8") == "keep me"

    # Cleanup helper refuses to delete user-owned paths outside the fork root.
    user_dir = tmp_path / "user-data"
    user_dir.mkdir()
    (user_dir / "precious.txt").write_text("x", encoding="utf-8")
    assert not oci_lifecycle.safe_cleanup_fork_path(
        "worktree", str(ws), str(user_dir), be._state_root() / "forks"
    )
    assert (user_dir / "precious.txt").exists()


def test_snapshot_head_contract_and_in_use_protection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    ws, store, _env_hash, _sha = _make_workspace(tmp_path)
    be, ex = _backend(tmp_path, store)
    asyncio.run(be.create_session("snap-thread", str(ws), "workspace-write"))
    source_session = be._session_for_thread("snap-thread")
    assert source_session is not None
    ex.images.setdefault(source_session.image, {"labels": {}, "created": "2026-01-01T00:00:00Z"})
    head_state = {"head": "a" * 40}
    monkeypatch.setattr(oci_scale, "resolve_git_head", lambda _ws: head_state["head"])
    saved = asyncio.run(be.snapshot_save("snap-thread", str(ws), "before", include_tier2=False))
    snap_id = saved["snapshot_id"]
    assert saved["git_head"] == "a" * 40
    assert saved["artifacts"] == ["dist", "build"]
    assert saved["image_ref"] in ex.images

    # Save-time metadata mismatch is rejected loudly.
    calls = {"n": 0}

    def drifting_head(_ws: str) -> str:
        calls["n"] += 1
        return "a" * 40 if calls["n"] == 1 else "b" * 40

    monkeypatch.setattr(oci_scale, "resolve_git_head", drifting_head)
    with pytest.raises(RpcError):
        asyncio.run(be.snapshot_save("snap-thread", str(ws), "drift", include_tier2=False))

    base_kwargs: dict[str, Any] = {}

    def fake_prepare(
        mode: str,
        source_root: str,
        dest_root: Path,
        *,
        instance_id: str,
        base_ref: str | None = None,
        runtime: Any = None,
        **kwargs: Any,
    ) -> tuple[str, bool, str | None]:
        base_kwargs["base_ref"] = base_ref
        dest = Path(dest_root) / "worktrees" / f"{mode}-{instance_id}"
        dest.mkdir(parents=True, exist_ok=True)
        return str(dest), False, str(dest)

    monkeypatch.setattr(oci_scale, "prepare_fork_workspace", fake_prepare)
    head_state["head"] = "b" * 40
    forked = asyncio.run(be.fork(snapshot_id=snap_id, workspace_mode="worktree"))
    assert base_kwargs["base_ref"] == "a" * 40
    assert len(forked["instances"]) == 1
    fork_iid = forked["instances"][0]["instance_id"]
    fork_sid = forked["instances"][0]["session_id"]

    # Delete is deferred while a live fork still references the snapshot image.
    assert saved["image_ref"] in ex.images
    assert asyncio.run(be.snapshot_delete(snap_id)) is True
    assert snap_id in be._pending_snapshot_deletes
    assert saved["image_ref"] in ex.images
    assert snap_id not in [
        s["snapshot_id"] for s in asyncio.run(be.snapshot_list(str(ws)))["snapshots"]
    ]
    asyncio.run(be.destroy_fork_instance(fork_iid))
    assert saved["image_ref"] not in ex.images
    assert snap_id not in be._pending_snapshot_deletes
    assert fork_sid not in be._sessions

    # Contract mismatch (even after re-trusting) refuses snapshot fork.
    head_state["head"] = "c" * 40
    saved2 = asyncio.run(
        be.snapshot_save("snap-thread", str(ws), "contract-check", include_tier2=False)
    )
    (ws / ".tobi" / "env.yaml").write_text(
        ENV_YAML.replace("python:3.12-slim", "python:3.13-slim"),
        encoding="utf-8",
    )
    loaded = env_mod.load_env_config(ws)
    assert loaded is not None
    store.trust_env(ws, loaded[2])
    base_kwargs.clear()
    with pytest.raises(RpcError):
        asyncio.run(
            be.fork(
                snapshot_id=saved2["snapshot_id"],
                workspace_mode="worktree",
            )
        )
    assert base_kwargs == {}
    assert saved2["image_ref"] in ex.images


def test_snapshot_readonly_fork_requires_matching_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    ws, store, _env_hash, _sha = _make_workspace(tmp_path)
    be, ex = _backend(tmp_path, store)
    asyncio.run(be.create_session("ro-snap", str(ws), "workspace-write"))
    source_session = be._session_for_thread("ro-snap")
    assert source_session is not None
    ex.images.setdefault(source_session.image, {"labels": {}, "created": "2026-01-01T00:00:00Z"})
    head_state = {"head": "d" * 40}
    monkeypatch.setattr(oci_scale, "resolve_git_head", lambda _ws: head_state["head"])
    saved = asyncio.run(be.snapshot_save("ro-snap", str(ws), "ro", include_tier2=False))
    head_state["head"] = "e" * 40
    with pytest.raises(RpcError):
        asyncio.run(
            be.fork(
                snapshot_id=saved["snapshot_id"],
                workspace_mode="readonly",
            )
        )
    assert be._fork_instances == {}
