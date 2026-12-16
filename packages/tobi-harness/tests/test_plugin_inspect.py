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
