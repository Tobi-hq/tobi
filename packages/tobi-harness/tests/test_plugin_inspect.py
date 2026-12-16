"""Tests for read-only ``plugin.inspect`` RPC and Installed list payloads."""

from __future__ import annotations

from pathlib import Path

import pytest

from tobi_harness.errors import RpcError
from tobi_harness.kernel import ServerKernel
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


async def test_plugin_inspect_rpc_read_only_and_validation(tmp_path: Path, monkeypatch) -> None:
    tobi_home = tmp_path / "tobi_home"
    monkeypatch.setenv("TOBI_HOME", str(tobi_home))
    ws = tmp_path / "ws"
    ws.mkdir()

    golden_dir = Path(__file__).resolve().parents[3] / "plugins" / "golden-v1" / "golden-backend"
    assert (golden_dir / "tobi-plugin.toml").is_file()

    k = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "sessions"),
        workspace_root=str(ws),
    )
    try:
        res = await k.handle_rpc("plugin.inspect", {"local_path": str(golden_dir)})
        assert res["id"] == "tobi-golden/golden-backend"
        assert res["name"] == "Golden Backend v1"
        assert res["version"] == "1.0.0"
        assert res["tier"] == "stable"
        assert res["trust_tier"] == "local"
        assert res["permissions"]["rpc_read_thread"] is True
        assert "golden_echo" in res["tools"]
        assert "golden-ping" in res["commands"]
        assert "GOLDEN_API_TOKEN" in res["secrets"]
        assert "installed" in res["install_target_path"]

        # Read-only: must not create registry.json or copy files into ~/.tobi/plugins/installed
        assert not (tobi_home / "plugins" / "registry.json").exists()
        assert not (tobi_home / "plugins" / "installed").exists()

        with pytest.raises(RpcError):
            await k.handle_rpc("plugin.inspect", {"local_path": str(tmp_path / "missing")})

        with pytest.raises(RpcError):
            await k.handle_rpc("plugin.inspect", {"local_path": str(ws)})
    finally:
        await k.aclose()
        k.store.close()


def test_marketplace_http_first_sync_and_github_tarball_install(
    tmp_path: Path, monkeypatch
) -> None:
    import hashlib
    import io
    import json
    import tarfile
    import urllib.request

    import tobi_harness.plugins.marketplace as mp_mod
    import tobi_harness.plugins.marketplace_sources as ms_mod

    assert ms_mod._raw_index_url("https://github.com/tobi-hq/marketplace.git", "main") == (
        "https://raw.githubusercontent.com/tobi-hq/marketplace/main/index.json"
    )
    assert ms_mod._raw_index_url("https://gitlab.com/org/plugins.git", "dev") == (
        "https://gitlab.com/org/plugins/-/raw/dev/index.json"
    )
    assert ms_mod._raw_index_url("https://example.com/custom/index.json", "main") == (
        "https://example.com/custom/index.json"
    )
    assert ms_mod._raw_index_url("/local/path/repo", "main") is None
    assert ms_mod._raw_index_url("git@github.com:org/repo.git", "main") is None

    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))

    manifest_bytes = (
        b"[plugin]\n"
        b'id = "tobi-official/demo-http"\n'
        b'name = "Demo HTTP Plugin"\n'
        b'version = "0.1.0"\n'
        b'tier = "stable"\n'
        b'plugin_api = "1"\n'
        b'dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]\n'
        b"\n"
        b"[capabilities.backend]\n"
        b'entry = "demo_http:app"\n'
        b"tools = []\n"
    )
    man_sha = hashlib.sha256(manifest_bytes).hexdigest()
    pinned_commit = "a" * 40

    # Build in-memory GitHub-style tarball (<repo>-<sha>/plugins/demo/tobi-plugin.toml)
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w:gz") as tf:
        ti = tarfile.TarInfo("marketplace-" + pinned_commit + "/plugins/demo/tobi-plugin.toml")
        ti.size = len(manifest_bytes)
        tf.addfile(ti, io.BytesIO(manifest_bytes))
        mod_bytes = b"# ok\n"
        ti2 = tarfile.TarInfo("marketplace-" + pinned_commit + "/plugins/demo/src/demo_http.py")
        ti2.size = len(mod_bytes)
        tf.addfile(ti2, io.BytesIO(mod_bytes))
    tar_raw = tar_buf.getvalue()

    index_payload = {
        "schema_version": "1",
        "source_name": "Tobi Official Marketplace",
        "updated_at": "2026-12-16T00:00:00Z",
        "plugins": [
            {
                "id": "tobi-official/demo-http",
                "name": "Demo HTTP Plugin",
                "publisher": "tobi-official",
                "summary": "Demo",
                "license": "Apache-2.0",
                "trust_tier": "official",
                "capabilities": ["backend"],
                "latest": "0.1.0",
                "versions": {
                    "0.1.0": {
                        "plugin_api": "1",
                        "tier": "stable",
                        "source": {
                            "kind": "git",
                            "url": "https://github.com/tobi-hq/marketplace.git",
                            "commit": pinned_commit,
                            "subdir": "plugins/demo",
                        },
                        "sha256_manifest": man_sha,
                        "permissions": {},
                    }
                },
            }
        ],
    }

    class _Resp:
        def __init__(self, data: bytes) -> None:
            self._data = data

        def read(self) -> bytes:
            return self._data

        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *args: object) -> bool:
            return False

    seen_urls: list[str] = []

    def _fake_urlopen(req: urllib.request.Request, timeout: float = 30.0) -> _Resp:
        del timeout
        seen_urls.append(req.full_url)
        if req.full_url == "https://raw.githubusercontent.com/tobi-hq/marketplace/main/index.json":
            return _Resp(json.dumps(index_payload).encode("utf-8"))
        if (
            req.full_url
            == f"https://codeload.github.com/tobi-hq/marketplace/tar.gz/{pinned_commit}"
        ):
            return _Resp(tar_raw)
        raise AssertionError(f"Unexpected URL: {req.full_url}")

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)

    def _fail_git(*args, **kwargs):
        raise AssertionError(f"git subprocess should not run for HTTP fast-path: {args}")

    monkeypatch.setattr(ms_mod, "run_sync", _fail_git)
    monkeypatch.setattr(mp_mod, "run_sync", _fail_git)

    mgr = mp_mod.MarketplaceManager()
    sync_out = mgr.sync()
    assert sync_out["synced"][0]["plugin_count"] == 1
    inst_out = mgr.install(plugin_id="tobi-official/demo-http", accepted_permissions=True)
    assert inst_out["plugin_id"] == "tobi-official/demo-http"
    assert Path(inst_out["install_path"], "tobi-plugin.toml").is_file()
    assert len(seen_urls) == 2


async def test_thread_reload_returns_archived_parent_id(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    ws = tmp_path / "ws"
    ws.mkdir()

    k = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "sessions"),
        workspace_root=str(ws),
    )
    try:
        t1 = await k.handle_rpc("thread.create", {"workspace_root": str(ws), "bare": True})
        tid1 = t1["thread_id"]
        rel1 = await k.handle_rpc("thread.reload", {"thread_id": tid1, "reload_plugins": False})
        assert rel1["archived_parent_thread_id"] == tid1
        rel2 = await k.handle_rpc(
            "thread.reload",
            {"thread_id": rel1["thread_id"], "reload_plugins": False, "archive_parent": False},
        )
        assert rel2["archived_parent_thread_id"] is None
    finally:
        await k.aclose()
        k.store.close()


def test_frozen_plugin_host_worker_argv_and_main_dispatch(monkeypatch) -> None:
    import sys
    from pathlib import Path

    from tobi_harness.app_server import __main__ as app_main
    from tobi_harness.plugins.env_manager import PluginEnvManager, RpcError
    from tobi_harness.plugins.host import PluginHostSupervisor

    # 1. Normal Python interpreter keeps `-m tobi_plugin_sdk.runner`
    sup = PluginHostSupervisor(python_executable="/usr/bin/python3")
    assert sup._build_worker_argv() == [
        str(Path("/usr/bin/python3")),
        "-m",
        "tobi_plugin_sdk.runner",
    ]

    # 2. Bundled `tobi-app-server` / `tobi` dispatches via `--plugin-host`
    sup.set_python_executable("C:/Program Files/Tobi/backend/tobi-app-server.exe")
    assert sup._build_worker_argv() == [
        str(Path("C:/Program Files/Tobi/backend/tobi-app-server.exe")),
        "--plugin-host",
    ]

    # 3. Dedicated `tobi-plugin-host` executable needs no extra flag
    sup.set_python_executable("/opt/tobi/tobi-plugin-host")
    assert sup._build_worker_argv() == [str(Path("/opt/tobi/tobi-plugin-host"))]

    # 4. Frozen sys.executable dispatches via `--plugin-host` regardless of binary stem
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(
        sys, "executable", "/Applications/Tobi Desktop.app/Contents/MacOS/custom-bin"
    )
    sup.set_python_executable(sys.executable)
    assert sup._build_worker_argv() == [
        str(Path("/Applications/Tobi Desktop.app/Contents/MacOS/custom-bin")),
        "--plugin-host",
    ]

    # 5. `app_server.__main__.main(["--plugin-host"])` hands off to `tobi_plugin_sdk.runner.main`
    called: list[bool] = []
    monkeypatch.setattr("tobi_plugin_sdk.runner.main", lambda: called.append(True))
    assert app_main.main(["--plugin-host"]) == 0
    assert called == [True]

    # 6. `PluginEnvManager.ensure_env()` under frozen binary never runs `tobi-app-server -m venv`
    import shutil
    from types import SimpleNamespace

    invoked: list[list[str]] = []
    monkeypatch.setattr(
        shutil, "which", lambda name: "/usr/bin/python3" if name == "python3" else None
    )
    mgr = PluginEnvManager(
        Path("/tmp/tobi-test-plugin-env"),
        runner=lambda cmd, timeout=120: invoked.append(list(cmd)) or SimpleNamespace(returncode=0),
    )
    mgr.ensure_env()
    assert invoked == [["/usr/bin/python3", "-m", "venv", str(Path("/tmp/tobi-test-plugin-env"))]]

    monkeypatch.setattr(shutil, "which", lambda _name: None)
    try:
        mgr.ensure_env()
    except RpcError as exc:
        assert "requires `uv` or Python 3.11+ on PATH" in str(exc)
    else:  # pragma: no cover
        raise AssertionError(
            "Expected RpcError when uv and Python are unavailable under frozen build"
        )
