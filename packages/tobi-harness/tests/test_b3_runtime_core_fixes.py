"""Targeted unit tests for Batch 3 tobi-harness runtime/core fixes."""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tobi_core.types import TurnMeta

from tobi_harness.automations.worktree_ops import AutomationWorktreeMixin
from tobi_harness.paths import safe_session_dirname
from tobi_harness.plugins.scope import PluginScope, apply_plugin
from tobi_harness.plugins.secrets import PluginSecretStore
from tobi_harness.sandbox.docker_backend import DockerSandboxSession, _redact_docker_argv
from tobi_harness.sandbox.launcher import SandboxLauncher
from tobi_harness.sandbox.shell_resolver import clear_shell_cache, resolve_shell
from tobi_harness.stores.archive_store import ArchiveStore

# -- P2-4: docker_backend.py -------------------------------------------------


def test_p2_4_redact_docker_argv_redacts_env_only() -> None:
    argv = [
        "docker",
        "run",
        "--rm",
        "-e",
        "API_KEY=super-secret-value",
        "--env",
        "OTHER=token=with=equals",
        "--env=INLINE=hidden",
        "python:3.12-slim",
        "python",
        "-e",
        "KEEP=this",
    ]
    redacted = _redact_docker_argv(argv, cmd_argc=3)
    assert redacted == [
        "docker",
        "run",
        "--rm",
        "-e",
        "API_KEY=<redacted>",
        "--env",
        "OTHER=<redacted>",
        "--env=INLINE=<redacted>",
        "python:3.12-slim",
        "python",
        "-e",
        "KEEP=this",
    ]


@pytest.mark.asyncio
async def test_p2_4_docker_exec_redacts_returned_argv_and_shields_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = DockerSandboxSession(
        thread_id="thr_1",
        workspace_root=str(tmp_path),
        docker_bin="docker",
    )
    spawned_argv: list[str] = []

    class _FakeProc:
        pid = 99999
        returncode = 0

        async def communicate(self) -> tuple[bytes, bytes]:
            return b"ok\n", b""

    async def _fake_spawn(argv: list[str], **_kwargs: Any) -> _FakeProc:
        spawned_argv.extend(argv)
        return _FakeProc()

    monkeypatch.setattr(
        "tobi_harness.sandbox.docker_backend._resolve_docker_binary", lambda _: "docker"
    )
    monkeypatch.setattr("tobi_harness.sandbox.docker_backend.spawn_async", _fake_spawn)

    res = await session.exec("echo hi", env={"SECRET_TOKEN": "s3cr3t"})
    assert "SECRET_TOKEN=s3cr3t" in spawned_argv
    assert "SECRET_TOKEN=s3cr3t" not in res["argv"]
    assert "SECRET_TOKEN=<redacted>" in res["argv"]

    # Verify CancelledError shields _force_remove_container against a second cancel.
    rm_started = asyncio.Event()
    rm_finished = asyncio.Event()
    killed_pids: list[int] = []

    class _HangingProc:
        pid = 42424
        returncode = None

        async def communicate(self) -> tuple[bytes, bytes]:
            await asyncio.sleep(60)
            return b"", b""

    async def _fake_spawn_hang(_argv: list[str], **_kwargs: Any) -> _HangingProc:
        return _HangingProc()

    async def _slow_rm(_cname: str, binary: str | None = None) -> bool:
        _ = binary
        rm_started.set()
        await asyncio.sleep(0.05)
        rm_finished.set()
        return True

    monkeypatch.setattr("tobi_harness.sandbox.docker_backend.spawn_async", _fake_spawn_hang)
    monkeypatch.setattr(session, "_force_remove_container", _slow_rm)
    monkeypatch.setattr(
        "tobi_harness.sandbox.docker_backend.kill_process_tree", lambda pid: killed_pids.append(pid)
    )

    task = asyncio.create_task(session.exec("sleep 60"))
    await asyncio.sleep(0.01)
    task.cancel()
    await rm_started.wait()
    # Second cancellation while cleanup is in-flight must not abort the shielded removal.
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(rm_finished.wait(), timeout=2.0)
    assert killed_pids == [42424]


# -- P2-13: shell_resolver.py ------------------------------------------------


@pytest.mark.parametrize(
    "pref,resolved",
    [("wsl", r"C:\Windows\System32\wsl.exe"), ("wsl.exe", r"C:\Windows\System32\wsl.exe")],
)
def test_p2_13_windows_explicit_wsl_user_pref(
    pref: str, resolved: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    clear_shell_cache()
    monkeypatch.setattr(
        "tobi_harness.sandbox.shell_resolver.shutil.which",
        lambda name: resolved if name == pref else None,
    )
    spec = resolve_shell(user_pref=pref, platform="win32")
    assert spec is not None
    assert spec.kind == "wsl"
    assert spec.argv_prefix == []
    assert spec.wrap("echo hi") == [resolved, "bash", "-lc", "echo hi"]
    clear_shell_cache()


# -- P2-14: archive_store.py -------------------------------------------------


def test_p2_14_archive_store_safe_dirname_and_atomic_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ArchiveStore(home=tmp_path)
    tid = "thread:with/bad*chars"
    dst_tid = "CON"

    meta = TurnMeta(step=1, tool_name="read_file", ok=True, raw_chars=5)
    store.archive_step(tid, meta, "hello")
    store.write_meta(tid, {"title": "safe"})

    assert store.read_meta(tid) == {"title": "safe"}
    copied = store.copy_steps(tid, dst_tid)
    assert copied == 1
    assert store.has_step(dst_tid, 1)

    # Atomic failure cleans up temp file and preserves existing content.
    def _boom(_src: Any, _dst: Any) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr("tobi_harness.stores.archive_store.os.replace", _boom)
    with pytest.raises(OSError, match="replace failed"):
        store.write_meta(tid, {"title": "corrupt"})

    session_p = tmp_path / "sessions" / safe_session_dirname(tid)
    assert not list(session_p.glob("*.tmp"))
    assert store.read_meta(tid) == {"title": "safe"}


# -- P2-15: launcher.py ------------------------------------------------------


@pytest.mark.asyncio
async def test_p2_15_launcher_terminates_proc_on_on_chunk_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    launcher = SandboxLauncher(workspace_root=str(tmp_path), policy="danger-full-access")
    terminated: list[int] = []

    class _FakeStream:
        def __init__(self) -> None:
            self._sent = False

        async def read(self, _n: int) -> bytes:
            if not self._sent:
                self._sent = True
                return b"chunk-1"
            await asyncio.sleep(60)
            return b""

    class _FakeProc:
        pid = 54321
        returncode = None
        stdout = _FakeStream()
        stderr = None

        async def wait(self) -> int:
            await asyncio.sleep(60)
            return 0

    async def _fake_spawn(*_args: Any, **_kwargs: Any) -> _FakeProc:
        return _FakeProc()

    monkeypatch.setattr("tobi_harness.sandbox.launcher.spawn_async", _fake_spawn)
    monkeypatch.setattr(
        launcher,
        "_terminate_proc",
        lambda proc, _job: terminated.append(proc.pid),
    )

    def _failing_callback(_stream: str, _chunk: str) -> None:
        raise RuntimeError("callback exploded")

    with pytest.raises(RuntimeError, match="callback exploded"):
        await launcher.run(["echo", "hi"], on_chunk=_failing_callback)

    assert terminated == [54321]
    assert launcher._procs == []


# -- P2-16: worktree_ops.py --------------------------------------------------


@pytest.mark.asyncio
async def test_p2_16_apply_run_works_when_workspace_git_is_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws_worktree"
    ws.mkdir()
    # In a Git worktree, `.git` is a regular file pointing to the gitdir, not a directory.
    (ws / ".git").write_text("gitdir: /some/repo/.git/worktrees/ws\n", encoding="utf-8")

    wt = tmp_path / "auto_wt"
    wt.mkdir()

    applied_patch_paths: list[str] = []

    def _fake_run_sync(argv: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        if argv[3:5] == ["diff", "HEAD"]:
            return subprocess.CompletedProcess(argv, 0, stdout="diff --git a/x b/x\n", stderr="")
        if argv[3:4] == ["apply"]:
            patch_path = argv[4]
            applied_patch_paths.append(patch_path)
            assert Path(patch_path).read_text(encoding="utf-8") == "diff --git a/x b/x\n"
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if argv[3:4] == ["ls-files"]:
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr("tobi_harness.automations.worktree_ops.run_sync", _fake_run_sync)

    class _DummyScheduler(AutomationWorktreeMixin):
        def __init__(self) -> None:
            self.default_workspace = str(ws)
            self._worktree_apply = None
            self._worktree_remove = None
            self.store = SimpleNamespace(
                get_automation_run=lambda _rid: {
                    "run_id": "run_1",
                    "status": "needs_review",
                    "workspace_root": str(ws),
                    "worktree_id": None,
                    "worktree_path": str(wt),
                },
                update_automation_run=lambda _rid, **kw: {"run_id": "run_1", **kw},
            )
            self._emit = lambda _ev, _payload: None

    sched = _DummyScheduler()
    updated = await sched.apply_run("run_1", cleanup_worktree=False)
    assert updated["status"] == "applied"
    assert len(applied_patch_paths) == 1
    assert not Path(applied_patch_paths[0]).exists()


# -- P3-3: secrets.py --------------------------------------------------------


def test_p3_3_plugin_secret_store_atomic_write_and_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds = tmp_path / "credentials.json"
    store = PluginSecretStore(creds)
    store.set_secrets("acme.demo", {"API_KEY": "val1"})
    assert store.get_allowlisted_secrets("acme.demo", ["API_KEY"]) == {"API_KEY": "val1"}
    if os.name == "posix":
        assert (creds.stat().st_mode & 0o777) == 0o600

    # Verify failed os.replace cleans up temp file and preserves prior file.
    def _boom(_src: Any, _dst: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("tobi_harness.plugins.secrets.os.replace", _boom)
    with pytest.raises(OSError, match="disk full"):
        store.set_secrets("acme.demo", {"API_KEY": "val2"})

    assert not list(tmp_path.glob("*.tmp"))
    assert store.get_allowlisted_secrets("acme.demo", ["API_KEY"]) == {"API_KEY": "val1"}


# -- P3-5: paths.py ----------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("", "default"),
        (".", "default"),
        ("..", "default"),
        ("...", "default"),
        ("  ..  ", "default"),
        ("CON", "_CON"),
        ("con", "_con"),
        ("PRN", "_PRN"),
        ("AUX", "_AUX"),
        ("NUL", "_NUL"),
        ("nul.txt", "_nul.txt"),
        ("COM1", "_COM1"),
        ("com9", "_com9"),
        ("LPT1", "_LPT1"),
        ("lpt9.log", "_lpt9.log"),
        ("thr_abc123", "thr_abc123"),
    ],
)
def test_p3_5_safe_session_dirname(raw: str, expected: str) -> None:
    assert safe_session_dirname(raw) == expected


# -- P3-7: scope.py ----------------------------------------------------------


@pytest.mark.asyncio
async def test_p3_7_apply_plugin_unwinds_scope_on_exception() -> None:
    order: list[str] = []

    class _FailingPlugin:
        async def apply(self, ctx: Any) -> None:
            ctx.on_close(lambda: order.append("first"))
            ctx.on_close(lambda: order.append("second"))
            ctx.register_hook("llm/before-request", lambda req: req)
            raise RuntimeError("boom during apply")

    scope = PluginScope(plugin_name="broken")
    with pytest.raises(RuntimeError, match="boom during apply"):
        await apply_plugin(_FailingPlugin(), scope)

    assert scope.closed is True
    assert order == ["second", "first"]
    assert scope.hooks == {}
