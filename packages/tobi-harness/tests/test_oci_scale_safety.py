"""Safety tests for ``oci_scale`` SSH guards, relay ownership, snapshots, cleanup."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tobi_harness.sandbox import env as env_mod
from tobi_harness.sandbox import oci_build, oci_scale


class FakeExecutor:
    def __init__(self, runtime: Any = None) -> None:
        self.runtime = runtime or SimpleNamespace(mode="local", ssh_target=None)
        self.calls: list[list[str]] = []
        self.images: dict[str, dict[str, Any]] = {}
        self.volumes: dict[str, dict[str, Any]] = {}
        self.handler: Any = None
        self.run_rc = 0
        self.run_stdout = ""
        self.run_stderr = ""

    def run(
        self,
        args: list[str],
        *,
        timeout: float = 60.0,
        extra_env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> Any:
        del timeout, extra_env, cwd
        args = [str(a) for a in args]
        self.calls.append(args)
        if self.handler is not None:
            res = self.handler(self, args)
            if res is not None:
                return res
        cmd = args[0] if args else ""
        if cmd == "image":
            sub = args[1]
            if sub == "inspect":
                ref = args[-1]
                img = self.images.get(ref)
                if img is None:
                    return SimpleNamespace(returncode=1, stdout="", stderr="no image")
                payload = {"Id": f"sha256:{ref}", "Config": {"Labels": img.get("labels") or {}}}
                return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
            if sub == "ls":
                return SimpleNamespace(
                    returncode=0,
                    stdout="\n".join(self.images) + ("\n" if self.images else ""),
                    stderr="",
                )
            if sub == "tag":
                src, dst = args[2], args[3]
                if src not in self.images:
                    return SimpleNamespace(returncode=1, stdout="", stderr="no image")
                self.images[dst] = dict(self.images[src])
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            if sub == "rm":
                ref = args[-1]
                existed = self.images.pop(ref, None) is not None
                return SimpleNamespace(
                    returncode=0 if existed else 1, stdout=ref if existed else "", stderr=""
                )
        if cmd == "volume":
            sub = args[1]
            if sub == "create":
                labels: dict[str, str] = {}
                for i, tok in enumerate(args):
                    if tok == "--label" and i + 1 < len(args):
                        key, _, value = args[i + 1].partition("=")
                        labels[key] = value
                name = args[-1]
                self.volumes[name] = {"name": name, "labels": labels}
                return SimpleNamespace(returncode=0, stdout=name, stderr="")
            if sub == "inspect":
                name = args[-1]
                vol = self.volumes.get(name)
                if vol is None:
                    return SimpleNamespace(returncode=1, stdout="", stderr="no volume")
                return SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps({"Name": name, "Labels": vol["labels"]}),
                    stderr="",
                )
            if sub == "ls":
                names = [
                    n
                    for n, v in self.volumes.items()
                    if str(v["labels"].get("tobi.managed", "")).lower() == "true"
                ]
                return SimpleNamespace(
                    returncode=0,
                    stdout="\n".join(names) + ("\n" if names else ""),
                    stderr="",
                )
            if sub == "rm":
                name = args[-1]
                existed = self.volumes.pop(name, None) is not None
                return SimpleNamespace(
                    returncode=0 if existed else 1, stdout=name if existed else "", stderr=""
                )
        if cmd == "run":
            return SimpleNamespace(
                returncode=self.run_rc, stdout=self.run_stdout, stderr=self.run_stderr
            )
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def _contract(artifacts: list[str] | None = None, base: str = "ubuntu:24.04") -> env_mod.EnvConfig:
    return env_mod.EnvConfig(base=base, artifacts=artifacts or ["dist"])


def _runtime(mode: str = "local", ssh_target: Any = None) -> SimpleNamespace:
    return SimpleNamespace(available=True, mode=mode, ssh_target=ssh_target)


def _archive(tmp_path: Path, *filenames: str) -> Path:
    archive_dir = tmp_path / "archives"
    archive_dir.mkdir(parents=True, exist_ok=True)
    for filename in filenames:
        (archive_dir / filename).write_bytes(b"tar")
    return archive_dir


def _seed_tier2(ex: FakeExecutor, ws: Path, rel: str, *, scope_id: str | None = None) -> str:
    vol = oci_build.tier2_volume_name(ws, rel, scope_id=scope_id)
    ex.volumes[vol] = {
        "name": vol,
        "labels": {
            oci_build.MANAGED_LABEL: "true",
            oci_build.ROLE_LABEL: "tier2",
            oci_build.WORKSPACE_LABEL: oci_build.workspace_slug(ws),
            oci_build.TIER2_LABEL: rel,
        },
    }
    return vol


# -- SSH runtime guards -------------------------------------------------------


def test_ssh_runtime_guard_helpers_and_helper_run() -> None:
    ssh = _runtime("ssh", SimpleNamespace(url="ssh://host"))
    local = _runtime("local")
    assert oci_scale.is_remote_ssh_runtime(ssh) is True
    assert oci_scale.is_remote_ssh_runtime({"mode": "ssh"}) is True
    assert oci_scale.is_remote_ssh_runtime(local) is False
    assert oci_scale.is_remote_ssh_runtime(None) is False

    # Named volumes are not host bind mounts and stay allowed.
    oci_scale.validate_helper_mounts(ssh, [("tobi-tier2-vol", "/src", True)])
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.validate_helper_mounts(ssh, [("/host/path", "/src", True)])
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.validate_helper_mounts(ssh, [("C:\\work", "/src", True)])
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.require_host_bind_support(ssh, action="test op")
    oci_scale.require_host_bind_support(local, action="test op")

    ex = FakeExecutor(ssh)
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale._helper_run(
            ex,
            image="img:1",
            inner=["/bin/sh", "-c", "true"],
            name="tobi-helper-test",
            labels={},
            mounts=[("/host/archive", "/backup", False)],
        )
    assert ex.calls == []


def test_ssh_runtime_fails_scale_operations_before_executor_calls(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    contract = _contract(["dist"])
    store = oci_scale.SnapshotStore(tmp_path / "state")
    ssh = _runtime("ssh", SimpleNamespace(url="ssh://host"))
    ex = FakeExecutor(ssh)

    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.save_snapshot(
            ex,
            store,
            backend_id="oci",
            thread_id="t1",
            workspace_root=str(ws),
            name="snap",
            include_tier2=True,
            image="img:1",
            env_hash="abc123def456",
            contract=contract,
        )
    assert ex.calls == []

    archive_dir = _archive(tmp_path, "abc.tar")
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.restore_snapshot_archives(
            ex,
            archive_dir=archive_dir,
            archives={"dist": "abc.tar"},
            workspace_root=str(ws),
            scope_id="oci-1",
            image="img:1",
        )
    assert ex.calls == []

    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.copy_snapshot_archives_to_relay(
            ex,
            archive_dir=archive_dir,
            archives={"dist": "abc.tar"},
            workspace_root=str(ws),
            relay_volume="tobi-relay-x",
            image="img:1",
        )
    assert ex.calls == []

    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.export_artifacts(
            ex,
            thread_id="t1",
            workspace_root=str(ws),
            contract=contract,
            paths=["dist"],
            destination="host",
            image="img:1",
        )
    assert ex.calls == []

    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.prepare_fork_workspace(
            "readonly", str(ws), tmp_path / "forks", instance_id="oci-1", runtime=ssh
        )


def test_ssh_runtime_still_allows_named_volume_relay_export(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    contract = _contract(["dist"])
    ssh = _runtime("ssh", SimpleNamespace(url="ssh://host"))
    ex = FakeExecutor(ssh)
    _seed_tier2(ex, ws, "dist")
    ex.handler = lambda e, args: (
        SimpleNamespace(returncode=0, stdout="5\tdist/app.js\n", stderr="")
        if args and args[0] == "run"
        else None
    )
    out = oci_scale.export_artifacts(
        ex,
        thread_id="t1",
        workspace_root=str(ws),
        contract=contract,
        paths=["dist"],
        destination="relay",
        image="img:1",
    )
    assert out["destination"] == "relay"
    assert out["total_bytes"] == 5
    relay_id = out["relay_id"]
    assert oci_build.relay_volume_name(relay_id) in ex.volumes


# -- relay labels and workspace ownership ------------------------------------


def test_relay_labels_workspace_ownership_and_import_rejection(tmp_path: Path) -> None:
    ws_a = tmp_path / "ws-a"
    ws_b = tmp_path / "ws-b"
    ws_a.mkdir()
    ws_b.mkdir()
    ex = FakeExecutor()
    relay = oci_scale.ensure_relay_volume(ex, relay_id="relay-aaaa1111", workspace_root=str(ws_a))
    assert relay == oci_build.relay_volume_name("relay-aaaa1111")
    labels = ex.volumes[relay]["labels"]
    assert labels[oci_build.MANAGED_LABEL] == "true"
    assert labels[oci_build.ROLE_LABEL] == "relay"
    assert labels[oci_build.RELAY_LABEL] == "relay-aaaa1111"
    assert labels[oci_build.WORKSPACE_LABEL] == oci_build.workspace_slug(ws_a)

    # Same relay id/workspace is idempotent; another workspace is rejected.
    assert (
        oci_scale.ensure_relay_volume(ex, relay_id="relay-aaaa1111", workspace_root=str(ws_a))
        == relay
    )
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.ensure_relay_volume(ex, relay_id="relay-aaaa1111", workspace_root=str(ws_b))
    assert (
        oci_scale.verify_relay_volume(ex, relay_id="relay-aaaa1111", workspace_root=str(ws_a))
        == relay
    )
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.verify_relay_volume(ex, relay_id="relay-aaaa1111", workspace_root=str(ws_b))

    contract = _contract(["dist"])
    ex.calls.clear()
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.import_artifacts(
            ex,
            thread_id="t-b",
            workspace_root=str(ws_b),
            contract=contract,
            relay_id="relay-aaaa1111",
            paths=["dist"],
            image="img:1",
        )
    assert not any(call and call[0] == "run" for call in ex.calls)

    ex.handler = lambda e, args: (
        SimpleNamespace(returncode=0, stdout="5\t./app.js\n", stderr="")
        if args and args[0] == "run"
        else None
    )
    # Fork relays are tagged with the source owner workspace; caller passes it explicitly.
    imported = oci_scale.import_artifacts(
        ex,
        thread_id="t-b",
        workspace_root=str(ws_b),
        contract=contract,
        relay_id="relay-aaaa1111",
        paths=["dist"],
        image="img:1",
        relay_workspace_root=str(ws_a),
    )
    assert imported["files_imported"] == 1

    # Tampered role label is rejected even from the owning workspace.
    ex.volumes[relay]["labels"][oci_build.ROLE_LABEL] = "tier2"
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.verify_relay_volume(ex, relay_id="relay-aaaa1111", workspace_root=str(ws_a))


def test_ensure_relay_volume_rejects_existing_foreign_volume(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    ex = FakeExecutor()
    relay = oci_build.relay_volume_name("relay-bbbb2222")
    ex.volumes[relay] = {
        "name": relay,
        "labels": {
            oci_build.MANAGED_LABEL: "true",
            oci_build.ROLE_LABEL: "relay",
            oci_build.RELAY_LABEL: "relay-other",
            oci_build.WORKSPACE_LABEL: oci_build.workspace_slug(ws),
        },
    }
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.ensure_relay_volume(ex, relay_id="relay-bbbb2222", workspace_root=str(ws))


# -- snapshot metadata and restore validation --------------------------------


def test_snapshot_records_head_contract_and_validates_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / ".git").mkdir()
    monkeypatch.setattr(
        oci_scale,
        "run_sync",
        lambda argv, **kwargs: SimpleNamespace(
            returncode=0, stdout="ABCDEF0123456789\n" if "rev-parse" in argv else "", stderr=""
        ),
    )
    contract = _contract(["dist"])
    other = _contract(["build"])
    assert oci_scale.contract_digest(contract) == oci_scale.contract_digest(contract)
    assert oci_scale.contract_digest(contract) != oci_scale.contract_digest(other)
    assert oci_scale.contract_digest(None) is None

    store = oci_scale.SnapshotStore(tmp_path / "state")
    ex = FakeExecutor()
    ex.images["img:1"] = {"labels": {}}
    entry = oci_scale.save_snapshot(
        ex,
        store,
        backend_id="oci",
        thread_id="t1",
        workspace_root=str(ws),
        name="snap",
        include_tier2=False,
        image="img:1",
        env_hash="abc123def456",
        contract=contract,
    )
    assert entry["git_head"] == "abcdef0123456789"
    assert entry["contract_digest"] == oci_scale.contract_digest(contract)
    assert entry["artifacts"] == ["dist"]
    public = oci_scale.public_snapshot(entry)
    assert public["git_head"] == "abcdef0123456789"
    assert public["contract_digest"] == oci_scale.contract_digest(contract)
    assert public["artifacts"] == ["dist"]

    restored = oci_scale.validate_snapshot_restore(
        entry,
        contract=contract,
        env_hash="abc123def456",
        git_head="abcdef0123456789",
    )
    assert restored["git_head"] == "abcdef0123456789"
    assert restored["artifacts"] == ["dist"]

    # Changed/deleted/untrusted contract must not silently skip tier-2.
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.validate_snapshot_restore(entry, contract=other)
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.validate_snapshot_restore(entry, contract=None)
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.validate_snapshot_restore(entry, contract=contract, env_hash="ffffffffffff")
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.validate_snapshot_restore(entry, contract=contract, git_head="1111111111111111")

    # Recorded archives must exist and stay under recorded artifact roots.
    archive_dir = _archive(tmp_path, "abc.tar")
    entry["archives"] = {"dist": "abc.tar"}
    ok = oci_scale.validate_snapshot_restore(entry, contract=contract, archive_dir=archive_dir)
    assert ok["archives"] == {"dist": "abc.tar"}
    entry["archives"] = {"dist": "missing.tar"}
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.validate_snapshot_restore(entry, contract=contract, archive_dir=archive_dir)
    entry["archives"] = {"src": "abc.tar"}
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.validate_snapshot_restore(entry, contract=contract)


# -- temporary volume failure cleanup ----------------------------------------


def test_restore_failure_cleans_only_new_volumes(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    archive_dir = _archive(tmp_path, "a.tar", "b.tar")
    ex = FakeExecutor()
    ex.run_rc = 1
    preexisting = _seed_tier2(ex, ws, "build", scope_id="oci-i1")
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.restore_snapshot_archives(
            ex,
            archive_dir=archive_dir,
            archives={"dist": "a.tar", "build": "b.tar"},
            workspace_root=str(ws),
            scope_id="oci-i1",
            image="img:1",
        )
    created = oci_build.tier2_volume_name(ws, "dist", scope_id="oci-i1")
    assert created not in ex.volumes
    assert preexisting in ex.volumes


def test_missing_archive_fails_before_creating_volumes(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    archive_dir = tmp_path / "archives"
    archive_dir.mkdir()
    ex = FakeExecutor()
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.restore_snapshot_archives(
            ex,
            archive_dir=archive_dir,
            archives={"dist": "missing.tar"},
            workspace_root=str(ws),
            scope_id="oci-i1",
            image="img:1",
        )
    assert ex.calls == []
    assert ex.volumes == {}


def test_export_relay_failure_removes_new_relay_volume(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    ex = FakeExecutor()
    ex.run_rc = 1
    tier2 = _seed_tier2(ex, ws, "dist")
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.export_artifacts(
            ex,
            thread_id="t1",
            workspace_root=str(ws),
            contract=_contract(["dist"]),
            paths=["dist"],
            destination="relay",
            image="img:1",
        )
    relays = [
        name
        for name, vol in ex.volumes.items()
        if vol["labels"].get(oci_build.ROLE_LABEL) == "relay"
    ]
    assert relays == []
    assert tier2 in ex.volumes


def test_import_failure_cleans_new_volumes_only(tmp_path: Path) -> None:
    ws_src = tmp_path / "src"
    ws_dst = tmp_path / "dst"
    ws_src.mkdir()
    ws_dst.mkdir()
    ex = FakeExecutor()
    relay = oci_scale.ensure_relay_volume(ex, relay_id="relay-cccc3333", workspace_root=str(ws_src))
    assert relay in ex.volumes
    preexisting = _seed_tier2(ex, ws_dst, "build")
    ex.handler = lambda e, args: (
        SimpleNamespace(returncode=1, stdout="", stderr="copy failed")
        if args and args[0] == "run"
        else None
    )
    contract = _contract(["dist", "build"])
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.import_artifacts(
            ex,
            thread_id="t1",
            workspace_root=str(ws_dst),
            contract=contract,
            relay_id="relay-cccc3333",
            paths=["dist", "build"],
            image="img:1",
            relay_workspace_root=str(ws_src),
        )
    created = oci_build.tier2_volume_name(ws_dst, "dist")
    assert created not in ex.volumes
    assert preexisting in ex.volumes


def test_remove_volume_is_best_effort(tmp_path: Path) -> None:
    ex = FakeExecutor()
    ex.volumes["tobi-relay-test"] = {"name": "tobi-relay-test", "labels": {}}
    assert oci_scale.remove_volume(ex, "tobi-relay-test") is True
    assert oci_scale.remove_volume(ex, "tobi-relay-missing") is False
    assert oci_scale.remove_volume(ex, "") is False


def test_remove_relay_and_scope_cleanup_verify_labels(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    ex = FakeExecutor()
    relay = oci_scale.ensure_relay_volume(ex, relay_id="relay-dddd4444", workspace_root=str(ws))
    # Wrong workspace owner must not delete the relay.
    assert (
        oci_scale.remove_relay_volume(
            ex,
            relay_id="relay-dddd4444",
            workspace_root=str(tmp_path / "other"),
        )
        is False
    )
    assert relay in ex.volumes
    assert (
        oci_scale.remove_relay_volume(ex, relay_id="relay-dddd4444", workspace_root=str(ws)) is True
    )
    assert relay not in ex.volumes

    vol = _seed_tier2(ex, ws, "dist", scope_id="oci-scope")
    foreign = oci_build.tier2_volume_name(ws, "dist", scope_id="oci-other")
    ex.volumes[foreign] = {"name": foreign, "labels": {"tobi.managed": "true"}}
    removed = oci_scale.cleanup_tier2_scope_volumes(
        ex, workspace_root=str(ws), artifacts=["dist", "build"], scope_id="oci-scope"
    )
    assert removed == [vol]
    assert vol not in ex.volumes
    assert foreign in ex.volumes


# -- host export path safety --------------------------------------------------


def test_host_export_rejects_symlink_escape(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        os.symlink(outside, ws / "dist")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.validate_host_artifact_target(ws, "dist")
    ex = FakeExecutor()
    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.export_artifacts(
            ex,
            thread_id="t1",
            workspace_root=str(ws),
            contract=_contract(["dist"]),
            paths=["dist"],
            destination="host",
            image="img:1",
        )
    assert ex.calls == []


def test_walk_host_files_skips_escaping_symlinks(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "dist").mkdir(parents=True)
    (ws / "dist" / "app.js").write_text("hello", encoding="utf-8")
    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    try:
        os.symlink(outside, ws / "dist" / "leak.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    files, total = oci_scale._walk_host_files(ws, ["dist"])
    paths = [f["path"] for f in files]
    assert paths == ["dist/app.js"]
    assert total == 5


# -- fork base ref and cleanup safety ----------------------------------------


def test_prepare_fork_workspace_uses_snapshot_base_ref(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    (ws / ".git").mkdir(parents=True)
    calls: list[list[str]] = []

    def fake_run_sync(argv: list[str], **kwargs: Any) -> Any:
        del kwargs
        calls.append(list(argv))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(oci_scale, "run_sync", fake_run_sync)
    dest, readonly, created = oci_scale.prepare_fork_workspace(
        "worktree",
        str(ws),
        tmp_path / "forks",
        instance_id="oci-123456",
        base_ref="abcdef1234567890",
    )
    assert readonly is False
    assert created == dest
    assert any(
        call[-1] == "abcdef1234567890" and "worktree" in call and "add" in call for call in calls
    )

    calls.clear()
    dest2, _ro2, _created2 = oci_scale.prepare_fork_workspace(
        "git_clone",
        str(ws),
        tmp_path / "forks",
        instance_id="oci-abcdef",
        base_ref="abcdef1234567890",
    )
    assert any("clone" in call for call in calls)
    assert any(
        "checkout" in call and "--detach" in call and call[-1] == "abcdef1234567890"
        for call in calls
    )
    assert dest2

    with pytest.raises(oci_scale.OciScaleError):
        oci_scale.prepare_fork_workspace(
            "worktree",
            str(ws),
            tmp_path / "forks",
            instance_id="oci-123456",
            base_ref="../HEAD",
        )


def test_cleanup_fork_workspace_refuses_foreign_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "keep.txt").write_text("keep", encoding="utf-8")
    calls: list[list[str]] = []
    monkeypatch.setattr(
        oci_scale,
        "run_sync",
        lambda argv, **kwargs: (
            calls.append(list(argv)) or SimpleNamespace(returncode=0, stdout="", stderr="")
        ),
    )
    oci_scale.cleanup_fork_workspace("worktree", str(ws), str(victim))
    assert victim.exists()
    assert calls == []
    oci_scale.cleanup_fork_workspace("worktree", str(ws), str(ws))
    assert ws.exists()

    real = tmp_path / "worktree-oci-1"
    real.mkdir()
    (real / "file.txt").write_text("x", encoding="utf-8")
    oci_scale.cleanup_fork_workspace("worktree", str(ws), str(real))
    assert not real.exists()
    assert any("worktree" in call and "remove" in call for call in calls)
