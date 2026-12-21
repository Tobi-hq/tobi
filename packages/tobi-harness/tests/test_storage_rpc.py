"""Tests for ``storage.inspect`` and ``storage.clean`` RPC handlers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import tobi_harness.kernel  # noqa: F401 - initialize kernel before methods submodules
from tobi_harness.app_server.methods.storage import StorageMethodsMixin
from tobi_harness.errors import RpcError


class _FakeStore:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def list_threads(self, *, include_archived: bool = False) -> list[dict[str, Any]]:
        if include_archived:
            return list(self._rows)
        return [r for r in self._rows if not r.get("archived")]


class _FakeKernel(StorageMethodsMixin):
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.store = _FakeStore(rows)
        self.threads: dict[str, Any] = {}


@pytest.mark.asyncio
async def test_storage_inspect_and_safe_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path))

    # Active thread (steps + attachment)
    act_steps = tmp_path / "sessions" / "thr_active" / "steps"
    act_steps.mkdir(parents=True)
    (act_steps / "step_1.txt").write_bytes(b"a" * 2048)
    act_att = tmp_path / "sessions" / "thr_active" / "attachments"
    act_att.mkdir(parents=True)
    (act_att / "shot.png").write_bytes(b"p" * 4096)

    # Archived thread
    arch_dir = tmp_path / "sessions" / "thr_archived" / "steps"
    arch_dir.mkdir(parents=True)
    (arch_dir / "step_1.txt").write_bytes(b"r" * 3072)

    # Orphan thread (not in DB)
    orphan_dir = tmp_path / "sessions" / "thr_orphan"
    orphan_dir.mkdir(parents=True)
    (orphan_dir / "leftover.txt").write_bytes(b"o" * 1024)

    # Caches & logs + protected server.json
    (tmp_path / "pricing_cache.json").write_bytes(b"{}" * 500)
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)
    (run_dir / "daemon.log").write_bytes(b"log\n" * 400)
    (run_dir / "server.json").write_text('{"pid":1}', encoding="utf-8")

    # Protected config, themes, plugins
    (tmp_path / "config.toml").write_text("[ui]\ntheme='dark'\n", encoding="utf-8")
    (tmp_path / "themes").mkdir()
    (tmp_path / "themes" / "custom.json").write_bytes(b"t" * 512)
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "registry.json").write_bytes(b"x" * 256)

    kernel = _FakeKernel(
        [
            {"thread_id": "thr_active", "archived": False},
            {"thread_id": "thr_archived", "archived": True},
        ]
    )

    snap = await kernel._rpc_storage_inspect({})
    cats = {c["id"]: c for c in snap["categories"]}
    assert cats["orphan_sessions"]["bytes"] == 1024
    assert cats["archived_sessions"]["bytes"] == 3072
    assert cats["active_step_archives"]["bytes"] == 2048
    assert cats["active_attachments"]["bytes"] == 4096
    assert cats["caches_logs"]["bytes"] == 1000 + 1600
    assert cats["themes_assets"]["bytes"] == 512
    assert cats["plugins"]["bytes"] == 256
    assert snap["safe_reclaimable_bytes"] == 1024 + 2600

    # Clean safe caches & orphans
    res = await kernel._rpc_storage_clean({"targets": ["orphan_sessions", "caches_logs"]})
    assert res["ok"] is True
    assert res["freed_bytes"] == 1024 + 2600
    assert not orphan_dir.exists()
    assert not (tmp_path / "pricing_cache.json").exists()
    assert not (run_dir / "daemon.log").exists()

    # Protected files & active data remain untouched
    assert (run_dir / "server.json").exists()
    assert (tmp_path / "config.toml").exists()
    assert (tmp_path / "themes" / "custom.json").exists()
    assert (tmp_path / "plugins" / "registry.json").exists()
    assert (act_att / "shot.png").exists()

    # Reject unknown targets
    with pytest.raises(RpcError):
        await kernel._rpc_storage_clean({"targets": ["themes_assets"]})
