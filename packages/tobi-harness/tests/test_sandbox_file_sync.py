"""Tests for native Sandbox Plugin file sync hooks and Tobi Core fallback sync engine."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

from tobi_harness.kernel import ServerKernel
from tobi_harness.plugins.host import PluginHostSupervisor
from tobi_harness.sandbox.proxied_session import ProxiedSandboxBackend
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _write_sandbox_sync_plugin(plug_dir: Path, *, native_sync: bool) -> None:
    mod_dir = plug_dir / "sync_demo"
    mod_dir.mkdir(parents=True, exist_ok=True)
    sync_methods = (
        """
    async def sync_start(self, req: FileSyncRequest) -> FileSyncStatus:
        self._sync = FileSyncStatus(
            sync_id="native_sync_1",
            session_id=self.session_id,
            backend_id=self.backend_id,
            engine="native",
            state="watching" if req.watch else "idle",
            direction=req.direction,
            watch=req.watch,
            local_path=req.local_path,
            remote_path=req.remote_path,
            files_uploaded=2,
            files_downloaded=1,
        )
        if self.host is not None:
            await self.host.notify_sandbox_sync_updated(
                self._sync, session_id=self.session_id
            )
        return self._sync

    async def sync_now(self, sync_id: str | None = None, *, direction=None) -> FileSyncStatus:
        self._sync.files_uploaded += 1
        self._sync.direction = direction or self._sync.direction
        if self.host is not None:
            await self.host.notify_sandbox_sync_updated(
                self._sync, session_id=self.session_id
            )
        return self._sync

    async def sync_stop(self, sync_id: str | None = None) -> bool:
        self._sync.watch = False
        self._sync.state = "stopped"
        return True

    async def sync_status(self) -> FileSyncStatus:
        return self._sync
"""
        if native_sync
        else ""
    )

    (plug_dir / "tobi-plugin.toml").write_text(
        f"""[plugin]
id = "acme/sync-demo"
name = "Sync Demo Sandbox"
version = "1.0.0"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.sandbox]
entry = "sync_demo.plugin:DemoSandboxBackend"
backend_id = "demo-sync-sbx"
kind = "remote_cloud"
fs_mode = "proxied"
supports_file_sync = {str(native_sync).lower()}
""",
        encoding="utf-8",
    )
    (mod_dir / "__init__.py").write_text("", encoding="utf-8")
    (mod_dir / "plugin.py").write_text(
        f"""from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
from tobi_plugin_sdk import (
    ExecRequest,
    ExecResult,
    FileSyncStatus,
    FsEntry,
    FsStat,
    SandboxBackend,
    SandboxSession,
    SandboxSessionInfo,
    SessionCreateRequest,
)
{"from tobi_plugin_sdk import FileSyncRequest" if native_sync else ""}


class DemoSession(SandboxSession):
    def __init__(self, session_id: str, remote_root: Path) -> None:
        self.session_id = session_id
        self.remote_root = remote_root
        self._sync = FileSyncStatus(session_id=session_id, backend_id="demo-sync-sbx", engine="native")

    def _resolve(self, rel: str) -> Path:
        clean = str(rel or ".").strip().lstrip("./")
        p = (self.remote_root / clean).resolve() if clean and clean != "." else self.remote_root
        if p != self.remote_root and not p.is_relative_to(self.remote_root):
            raise ValueError("escape")
        return p

    async def status(self) -> SandboxSessionInfo:
        caps = self.detected_fs_capabilities()
        return SandboxSessionInfo(
            session_id=self.session_id,
            backend_id=self.backend_id,
            state="ready",
            fs_mode="proxied",
            **caps,
        )

    async def exec(self, req: ExecRequest) -> ExecResult:
        return ExecResult(exit_code=0, stdout="ok")

    async def fs_list(self, path: str = ".") -> list[FsEntry]:
        target = self._resolve(path)
        if not target.is_dir():
            return []
        base_rel = "" if target == self.remote_root else target.relative_to(self.remote_root).as_posix()
        out: list[FsEntry] = []
        for child in sorted(target.iterdir(), key=lambda c: c.name):
            st = child.stat()
            rel = child.name if not base_rel else f"{{base_rel}}/{{child.name}}"
            out.append(
                FsEntry(
                    name=child.name,
                    path=rel,
                    is_dir=child.is_dir(),
                    is_file=child.is_file(),
                    size=int(st.st_size) if child.is_file() else 0,
                    mtime=float(st.st_mtime),
                )
            )
        return out

    async def fs_stat(self, path: str) -> FsStat:
        target = self._resolve(path)
        if not target.exists():
            return FsStat(path=path, exists=False, is_dir=False, is_file=False)
        st = target.stat()
        return FsStat(
            path=path,
            exists=True,
            is_dir=target.is_dir(),
            is_file=target.is_file(),
            size=int(st.st_size) if target.is_file() else 0,
            mtime=float(st.st_mtime),
        )

    async def fs_read(self, path: str, *, binary: bool = False) -> bytes | str:
        target = self._resolve(path)
        return target.read_bytes() if binary else target.read_text("utf-8")

    async def fs_write(self, path: str, content: bytes | str) -> None:
        target = self._resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, (bytes, bytearray)):
            target.write_bytes(bytes(content))
        else:
            target.write_text(str(content), encoding="utf-8")

    async def fs_delete(self, path: str) -> bool:
        target = self._resolve(path)
        if not target.exists():
            return False
        target.unlink()
        return True
{sync_methods}


class DemoSandboxBackend(SandboxBackend):
    backend_id = "demo-sync-sbx"
    kind = "remote_cloud"
    fs_mode = "proxied"
    supports_file_sync = {str(native_sync)}

    async def create_session(self, req: SessionCreateRequest) -> SandboxSession:
        raw_remote = (req.config or {{}}).get("remote_dir") or os.environ.get("DEMO_REMOTE_DIR", "")
        remote_dir = Path(raw_remote).resolve()
        remote_dir.mkdir(parents=True, exist_ok=True)
        return DemoSession(f"sbx_{{req.thread_id}}", remote_dir)
""",
        encoding="utf-8",
    )


async def _start_kernel_with_plugin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    native_sync: bool,
) -> tuple[ServerKernel, Path, Path]:
    home = tmp_path / "home"
    ws = tmp_path / "ws"
    remote_dir = tmp_path / "remote"
    plug_dir = tmp_path / "plug"
    home.mkdir(parents=True, exist_ok=True)
    ws.mkdir(parents=True, exist_ok=True)
    remote_dir.mkdir(parents=True, exist_ok=True)
    _write_sandbox_sync_plugin(plug_dir, native_sync=native_sync)

    monkeypatch.setenv("TOBI_HOME", str(home))

    k = ServerKernel(
        store=SessionStore(home / "sessions.sqlite"),
        archive=ArchiveStore(home / "sessions"),
        workspace_root=str(ws),
    )
    k.plugin_host.shutdown_if_empty = False  # type: ignore[attr-defined]
    await k.plugin_host.stop()
    k.plugin_host = PluginHostSupervisor(
        extra_python_paths=[
            _REPO_ROOT / "packages" / "tobi-plugin-sdk" / "src",
            _REPO_ROOT / "packages" / "tobi-core" / "src",
        ],
        on_stream_chunk=k._on_plugin_stream_chunk,
        on_ui_updated=k._on_plugin_ui_updated,
        on_log=k._on_plugin_log,
        on_thread_read=k._on_plugin_thread_read,
        on_crash=k._on_plugin_host_crash,
        on_trigger_event=k._on_plugin_trigger_event,
        on_sandbox_sync_updated=k._on_sandbox_sync_updated,
    )
    await k.plugin_host.start()
    from tobi_harness.plugins.host_process import PluginLoadSpec
    from tobi_harness.plugins.manifest import load_manifest

    manifest = load_manifest(plug_dir)
    spec = PluginLoadSpec.from_manifest(manifest, plug_dir)
    await k.plugin_host.load_plugin(spec)
    k.sandbox_registry.sync_from_supervisor(k.plugin_host)
    return k, ws, remote_dir


async def test_native_plugin_file_sync_and_notifications(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert sys.executable
    k, ws, remote_dir = await _start_kernel_with_plugin(tmp_path, monkeypatch, native_sync=True)
    try:
        created = await k.handle_rpc(
            "thread.create",
            {
                "workspace_root": str(ws),
                "sandbox_backend": "demo-sync-sbx",
                "sandbox_config": {"remote_dir": str(remote_dir)},
            },
        )
        tid = created["thread_id"]
        events: list[dict[str, Any]] = []
        unsub = k.subscribe(tid, events.append)

        sb_status = await k.handle_rpc("sandbox.session.status", {"thread_id": tid})
        assert sb_status["supports_file_sync"] is True

        started = await k.handle_rpc(
            "sandbox.sync.start",
            {"thread_id": tid, "direction": "bidirectional", "watch": True},
        )
        assert started["engine"] == "native"
        assert started["state"] == "watching"
        assert started["files_uploaded"] == 2
        assert started["files_downloaded"] == 1

        now = await k.handle_rpc("sandbox.sync.now", {"thread_id": tid})
        assert now["files_uploaded"] == 3

        cur = await k.handle_rpc("sandbox.sync.status", {"thread_id": tid})
        assert cur["files_uploaded"] == 3

        # Let reverse notifications flush from host reader task.
        await asyncio.sleep(0.05)
        sync_events = [e for e in events if e.get("event") == "sandbox.sync.updated"]
        assert len(sync_events) >= 1

        stopped = await k.handle_rpc("sandbox.sync.stop", {"thread_id": tid})
        assert stopped["stopped"] is True
        unsub()
    finally:
        await k.aclose()


async def test_core_fallback_realtime_file_sync_bidirectional_and_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, ws, remote_dir = await _start_kernel_with_plugin(tmp_path, monkeypatch, native_sync=False)
    try:
        (ws / "local.txt").write_text("hello from laptop", encoding="utf-8")
        (ws / ".git").mkdir()
        (ws / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (ws / "node_modules" / "pkg").mkdir(parents=True)
        (ws / "node_modules" / "pkg" / "index.js").write_text(
            "module.exports={};", encoding="utf-8"
        )
        (remote_dir / "nested").mkdir(parents=True, exist_ok=True)
        (remote_dir / "nested" / "remote.txt").write_text("hello from cloud", encoding="utf-8")

        created = await k.handle_rpc(
            "thread.create",
            {
                "workspace_root": str(ws),
                "sandbox_backend": "demo-sync-sbx",
                "sandbox_config": {"remote_dir": str(remote_dir)},
            },
        )
        tid = created["thread_id"]
        st = k._require_thread(tid)
        events: list[dict[str, Any]] = []
        unsub = k.subscribe(tid, events.append)

        sb_status = await k.handle_rpc("sandbox.session.status", {"thread_id": tid})
        assert sb_status["supports_file_sync"] is True

        started = await k.handle_rpc(
            "sandbox.sync.start",
            {
                "thread_id": tid,
                "direction": "bidirectional",
                "watch": True,
                "delete": True,
                "interval_ms": 120,
            },
        )
        assert started["engine"] == "core_fallback"
        assert started["state"] == "watching"
        assert (remote_dir / "local.txt").read_text("utf-8") == "hello from laptop"
        assert (ws / "nested" / "remote.txt").read_text("utf-8") == "hello from cloud"
        assert not (remote_dir / ".git").exists()
        assert not (remote_dir / "node_modules").exists()

        # Live watch picks up local edit -> uploaded automatically.
        await asyncio.sleep(0.05)
        (ws / "local.txt").write_text("updated locally v2", encoding="utf-8")
        for _ in range(25):
            await asyncio.sleep(0.08)
            if (remote_dir / "local.txt").read_text("utf-8") == "updated locally v2":
                break
        assert (remote_dir / "local.txt").read_text("utf-8") == "updated locally v2"

        # Live watch picks up remote edit -> downloaded automatically.
        (remote_dir / "nested" / "remote.txt").write_text("updated remotely v2", encoding="utf-8")
        for _ in range(25):
            await asyncio.sleep(0.08)
            if (ws / "nested" / "remote.txt").read_text("utf-8") == "updated remotely v2":
                break
        assert (ws / "nested" / "remote.txt").read_text("utf-8") == "updated remotely v2"

        # Deletion propagation when delete=True.
        (remote_dir / "nested" / "remote.txt").unlink()
        for _ in range(25):
            await asyncio.sleep(0.08)
            if not (ws / "nested" / "remote.txt").exists():
                break
        assert not (ws / "nested" / "remote.txt").exists()

        status_now = await k.handle_rpc("sandbox.sync.status", {"thread_id": tid})
        assert status_now["files_uploaded"] >= 2
        assert status_now["files_downloaded"] >= 2
        assert status_now["files_deleted"] >= 1
        assert any(e.get("event") == "sandbox.sync.updated" for e in events)

        stopped = await k.handle_rpc("sandbox.sync.stop", {"thread_id": tid})
        assert stopped["stopped"] is True
        after_stop = await k.handle_rpc("sandbox.sync.status", {"thread_id": tid})
        assert after_stop["state"] == "stopped"
        assert isinstance(st.sandbox_session._sync_engine._watch_task, type(None))

        unsub()
    finally:
        await k.aclose()


def test_proxied_backend_info_advertises_file_sync() -> None:
    from tobi_core.types import SandboxBackendInfo

    b = ProxiedSandboxBackend(
        supervisor=object(),
        info=SandboxBackendInfo(
            backend_id="cloud-x",
            fs_mode="proxied",
            supports_file_sync=True,
        ),
    )
    assert b.info.supports_file_sync is True


def test_default_sync_ignores_match_dot_directories_and_files() -> None:
    from tobi_harness.sandbox.file_sync import DEFAULT_SYNC_IGNORES, _should_ignore

    patterns = list(DEFAULT_SYNC_IGNORES)
    assert _should_ignore(".git", patterns) is True
    assert _should_ignore(".git/HEAD", patterns) is True
    assert _should_ignore(".git/objects/ab/1234", patterns) is True
    assert _should_ignore("nested/.git/config", patterns) is True
    assert _should_ignore(".venv", patterns) is True
    assert _should_ignore(".venv/bin/python", patterns) is True
    assert _should_ignore(".DS_Store", patterns) is True
    assert _should_ignore("sub/.DS_Store", patterns) is True
    assert _should_ignore("node_modules/pkg/index.js", patterns) is True
    # Must NOT accidentally strip leading '.' and ignore non-dot paths named 'git' or 'venv'.
    assert _should_ignore("src/git.py", patterns) is False
    assert _should_ignore("git/helper.py", patterns) is False
    assert _should_ignore("README.md", patterns) is False
