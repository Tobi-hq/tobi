"""Unit tests for R2-Batch 1 security policy & sandbox tool enforcement fixes."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from tobi_core.types import SandboxBackendInfo, SandboxCapabilities

from tobi_harness.errors import (
    INVALID_PARAMS,
    PATH_OUTSIDE_WORKSPACE,
    PLUGIN_PERMISSION_DENIED,
    SANDBOX_SWITCH_FORBIDDEN,
    RpcError,
)
from tobi_harness.runtime.tasks import BackgroundTaskManager
from tobi_harness.sandbox.docker_backend import DockerSandboxSession
from tobi_harness.sandbox.launcher import SandboxLauncher
from tobi_harness.sandbox.proxied_session import ProxiedSandboxSession
from tobi_harness.sandbox.pty_terminal import _build_pty_env
from tobi_harness.tools import fs_tools, search_tools
from tobi_harness.tools.registry import ToolRegistry


def _write_deny_config(ws: Path, patterns: list[str]) -> None:
    cfg_dir = ws / ".tobi"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    rendered = ", ".join(f'"{p}"' for p in patterns)
    (cfg_dir / "config.toml").write_text(
        f"[permissions]\ndeny = [{rendered}]\n",
        encoding="utf-8",
    )


def _make_proxied_session(
    ws: Path,
    *,
    policy: str = "workspace-write",
    supervisor: Any = None,
) -> ProxiedSandboxSession:
    info = SandboxBackendInfo(
        backend_id="cloud-mock",
        name="Cloud Mock",
        kind="remote_cloud",
        fs_mode="proxied",
        plugin_id="cloud-mock-plugin",
        capabilities=SandboxCapabilities(),
    )
    return ProxiedSandboxSession(
        supervisor=supervisor or MagicMock(),
        info=info,
        session_id="sbx_mock_1",
        thread_id="thr_1",
        workspace_root=str(ws),
        policy=policy,  # type: ignore[arg-type]
    )


# ---------------------------------------------------------------------------
# R2-P0-1: apply_patch read-only & plan_mode enforcement
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_apply_patch_blocked_in_read_only_sandbox(tmp_path: Path) -> None:
    target = tmp_path / "hello.txt"
    target.write_text("original\n", encoding="utf-8")
    sandbox = SandboxLauncher(workspace_root=str(tmp_path), policy="read-only")
    reg = ToolRegistry(tmp_path, sandbox=sandbox, require_read_before_edit=False)

    res = await reg.dispatch(
        "apply_patch",
        {"path": "hello.txt", "patch": "@@ -1 +1 @@\n-original\n+mutated\n"},
    )
    assert res.ok is False
    assert res.exit_code == 126
    assert "read-only" in (res.error or "").lower()
    assert target.read_text(encoding="utf-8") == "original\n"


@pytest.mark.asyncio
async def test_apply_patch_blocked_in_plan_mode(tmp_path: Path) -> None:
    target = tmp_path / "hello.txt"
    target.write_text("original\n", encoding="utf-8")
    sandbox = SandboxLauncher(workspace_root=str(tmp_path), policy="workspace-write")
    reg = ToolRegistry(tmp_path, sandbox=sandbox, require_read_before_edit=False)

    fake_thread = SimpleNamespace(plan_mode=True)
    res = await reg.dispatch(
        "apply_patch",
        {"path": "hello.txt", "patch": "@@ -1 +1 @@\n-original\n+mutated\n"},
        thread=fake_thread,
    )
    assert res.ok is False
    assert res.exit_code == 126
    assert "plan mode" in (res.error or "").lower()
    assert target.read_text(encoding="utf-8") == "original\n"


# ---------------------------------------------------------------------------
# R2-P0-2 + R2-P2-8: DockerSandboxSession & ProxiedSandboxSession set_policy
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_docker_sandbox_set_policy_syncs_fs_helper(tmp_path: Path) -> None:
    sess = DockerSandboxSession(
        thread_id="thr_dkr",
        workspace_root=str(tmp_path),
        policy="read-only",
    )
    assert sess.policy == "read-only"
    assert sess._fs_helper.policy == "read-only"

    with pytest.raises(RpcError) as exc_info:
        await sess.fs_write("out.txt", "blocked")
    assert exc_info.value.code == PLUGIN_PERMISSION_DENIED

    sess.set_policy("workspace-write")
    assert sess.policy == "workspace-write"
    assert sess._fs_helper.policy == "workspace-write"
    assert sess._fs_helper._launcher.policy == "workspace-write"

    await sess.fs_write("out.txt", "allowed")
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "allowed"

    # Property setter also syncs _fs_helper.
    sess.policy = "read-only"
    assert sess._fs_helper.policy == "read-only"


def test_proxied_sandbox_set_policy_rejects_live_switch(tmp_path: Path) -> None:
    sess = _make_proxied_session(tmp_path, policy="read-only")
    # No-op when unchanged.
    sess.set_policy("read-only")
    assert sess.policy == "read-only"

    with pytest.raises(RpcError) as exc_info:
        sess.set_policy("workspace-write")
    assert exc_info.value.code == SANDBOX_SWITCH_FORBIDDEN
    assert sess.policy == "read-only"

    with pytest.raises(RpcError) as exc_info2:
        sess.policy = "danger-full-access"
    assert exc_info2.value.code == SANDBOX_SWITCH_FORBIDDEN
    assert sess.policy == "read-only"


# ---------------------------------------------------------------------------
# R2-P0-3: BackgroundTaskManager isolation & task(action="send_input")
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_background_task_routes_isolated_sandboxes_natively(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Isolated container/remote sandboxes execute background tasks via sandbox.exec, never host spawn."""
    import asyncio

    import tobi_harness.runtime.tasks as tasks_mod

    host_spawned = {"called": False}

    async def _forbid_host_spawn(*args: Any, **kwargs: Any) -> Any:
        host_spawned["called"] = True
        raise AssertionError("host spawn_async must never be called for isolated sandboxes")

    monkeypatch.setattr(tasks_mod, "spawn_async", _forbid_host_spawn)
    mgr = BackgroundTaskManager()

    # 1. Proxied remote sandbox executes via sandbox.exec + supports cancel via sandbox.cancel.
    exec_calls: list[dict[str, Any]] = []
    cancel_calls: list[str | None] = []
    release_evt = asyncio.Event()

    class _FakeRemoteSandbox:
        kind = "remote_cloud"
        fs_mode = "proxied"
        backend_id = "instabox"
        policy = "workspace-write"
        workspace_root = "/data/workspace"

        def command_allowed(self, cmd: str) -> tuple[bool, str]:
            return True, ""

        async def exec(
            self,
            command: str,
            *,
            cwd: str | None = None,
            env: dict[str, str] | None = None,
            timeout_s: float | None = None,
            stream: bool = False,
            on_chunk: Any = None,
            exec_id: str | None = None,
        ) -> dict[str, Any]:
            exec_calls.append({"command": command, "stream": stream, "exec_id": exec_id})
            if on_chunk is not None:
                on_chunk({"exec_id": exec_id, "stream": "stdout", "chunk": "from-remote-vm\n"})
            if "sleep" in command:
                await release_evt.wait()
            return {"exit_code": 0, "stdout": "from-remote-vm\n", "stderr": ""}

        async def cancel(self, exec_id: str | None = None) -> bool:
            cancel_calls.append(exec_id)
            release_evt.set()
            return True

    remote = _FakeRemoteSandbox()
    res_fast = await mgr.start("thr_1", "uname -a", sandbox=remote, wait_ms=1000)
    assert res_fast["ok"] is True
    assert res_fast["backgrounded"] is False
    assert "from-remote-vm" in res_fast["output"]
    assert host_spawned["called"] is False

    res_bg = await mgr.start("thr_1", "sleep 60", sandbox=remote)
    assert res_bg["ok"] is True
    assert res_bg["backgrounded"] is True
    tid = res_bg["task"]["task_id"]
    kill_res = await mgr.kill_task(tid)
    assert kill_res["ok"] is True
    assert len(cancel_calls) == 1
    assert cancel_calls[0] == f"bg_{tid}"
    assert host_spawned["called"] is False

    # 2. An isolated sandbox without an exec method is still rejected (never falls back to host).
    class _BrokenIsolatedSandbox:
        kind = "remote_cloud"
        fs_mode = "proxied"
        backend_id = "broken-cloud"
        policy = "workspace-write"

    res_broken = await mgr.start("thr_1", "echo hi", sandbox=_BrokenIsolatedSandbox())
    assert res_broken["ok"] is False
    assert res_broken["blocked"] is True
    assert res_broken["exit_code"] == 126
    assert host_spawned["called"] is False


@pytest.mark.asyncio
async def test_background_task_scrubs_env_and_wraps_argv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-openai")
    monkeypatch.setenv("TOBI_PAIRING_TOKEN", "pair-secret-token")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret-key")

    captured: dict[str, Any] = {}
    wrap_called = {"count": 0}

    def _fake_wrap(argv: list[str], **kwargs: Any) -> tuple[list[str], dict[str, Any]]:
        wrap_called["count"] += 1
        captured["wrap_kwargs"] = kwargs
        return list(argv), {"enforced": False, "backend": "test"}

    class _DummyStream:
        async def readline(self) -> bytes:
            return b""

    class _DummyProc:
        pid = 99999
        stdout = _DummyStream()
        stderr = _DummyStream()
        stdin = None

        async def wait(self) -> int:
            return 0

    async def _fake_spawn(argv: list[str], **kwargs: Any) -> _DummyProc:
        captured["argv"] = argv
        captured["env"] = kwargs.get("env") or {}
        return _DummyProc()

    monkeypatch.setattr("tobi_harness.runtime.tasks.wrap_argv_for_sandbox", _fake_wrap)
    monkeypatch.setattr("tobi_harness.runtime.tasks.spawn_async", _fake_spawn)

    sandbox = SandboxLauncher(workspace_root=str(tmp_path), policy="workspace-write")
    mgr = BackgroundTaskManager()
    res = await mgr.start("thr_1", "echo hello", sandbox=sandbox, wait_ms=500)
    assert res["ok"] is True
    assert wrap_called["count"] == 1
    assert captured["wrap_kwargs"]["policy"] == "workspace-write"
    assert captured["wrap_kwargs"]["workspace_root"] == str(tmp_path)

    env_upper = {k.upper() for k in captured["env"]}
    assert "OPENAI_API_KEY" not in env_upper
    assert "TOBI_PAIRING_TOKEN" not in env_upper
    assert "AWS_SECRET_ACCESS_KEY" not in env_upper


@pytest.mark.asyncio
async def test_task_send_input_blocked_in_read_only(tmp_path: Path) -> None:
    mgr = MagicMock()
    mgr.send_input = AsyncMock(return_value={"ok": True})
    sandbox = SandboxLauncher(workspace_root=str(tmp_path), policy="read-only")
    reg = ToolRegistry(tmp_path, sandbox=sandbox, task_manager=mgr)

    res = await reg.dispatch(
        "task",
        {"action": "send_input", "task_id": "tsk_1", "input": "rm -rf /"},
    )
    assert res.ok is False
    assert res.exit_code == 126
    assert "read-only" in (res.error or "").lower()
    mgr.send_input.assert_not_called()


# ---------------------------------------------------------------------------
# R2-P1-7 + R2-P2-7: [permissions].deny under danger-full-access
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_permissions_deny_enforced_across_all_sandbox_backends(tmp_path: Path) -> None:
    _write_deny_config(tmp_path, ["curl *"])

    # 1. SandboxLauncher under danger-full-access
    launcher = SandboxLauncher(workspace_root=str(tmp_path), policy="danger-full-access")
    ok, reason = launcher.command_allowed("curl https://evil.example")
    assert ok is False
    assert "deny" in reason.lower()

    # 2. DockerSandboxSession under danger-full-access
    docker_sess = DockerSandboxSession(
        thread_id="thr_dkr",
        workspace_root=str(tmp_path),
        policy="danger-full-access",
    )
    ok_d, reason_d = docker_sess.command_allowed("curl https://evil.example")
    assert ok_d is False
    assert "deny" in reason_d.lower()
    exec_d = await docker_sess.exec("curl https://evil.example")
    assert exec_d["blocked"] is True
    assert exec_d["exit_code"] == 126

    # 3. ProxiedSandboxSession under danger-full-access
    sup = MagicMock()
    sup.sandbox_exec_start = AsyncMock()
    proxied_sess = _make_proxied_session(tmp_path, policy="danger-full-access", supervisor=sup)
    ok_p, reason_p = proxied_sess.command_allowed("curl https://evil.example")
    assert ok_p is False
    assert "deny" in reason_p.lower()
    exec_p = await proxied_sess.exec("curl https://evil.example")
    assert exec_p["blocked"] is True
    assert exec_p["exit_code"] == 126
    sup.sandbox_exec_start.assert_not_called()


# ---------------------------------------------------------------------------
# R2-P1-10: PTY env scrubbing & terminal.create confinement + read-only gate
# ---------------------------------------------------------------------------


def test_build_pty_env_scrubs_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TOBI_PAIRING_TOKEN", "top-secret-pairing")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp-secret")

    env = _build_pty_env("pwsh", workspace_root=str(tmp_path))
    keys_upper = {k.upper() for k in env}
    assert "TOBI_PAIRING_TOKEN" not in keys_upper
    assert "OPENAI_API_KEY" not in keys_upper
    assert "ANTHROPIC_API_KEY" not in keys_upper
    assert "AWS_SECRET_ACCESS_KEY" not in keys_upper
    assert "GITHUB_TOKEN" not in keys_upper
    assert env["TERM"] == "xterm-256color"
    assert env["PYTHONUTF8"] == "1"


def _make_dummy_workspace_rpc(ws: Path, threads: dict[str, Any]) -> Any:
    import tobi_harness.kernel  # noqa: F401
    from tobi_harness.app_server.methods.workspace import WorkspaceMethodsMixin

    class _DummyWorkspaceRpc(WorkspaceMethodsMixin):
        def __init__(self) -> None:
            self.default_workspace = str(ws)
            self.threads = threads
            self.store = None
            self.terminals = MagicMock()
            self.terminals.create.return_value = {"terminal_id": "term_1", "cwd": str(ws)}

        def _require_thread(self, tid: str) -> Any:
            return self.threads[tid]

        def _read_config(self, scope: str = "effective") -> dict[str, Any]:
            _ = scope
            return {}

    return _DummyWorkspaceRpc()


@pytest.mark.asyncio
async def test_rpc_terminal_create_validates_cwd_and_read_only(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    outside = tmp_path / "outside"
    ws.mkdir()
    outside.mkdir()

    ro_thread = SimpleNamespace(
        thread_id="thr_ro",
        workspace_root=str(ws),
        additional_roots=[],
        sandbox_policy="read-only",
    )
    rw_thread = SimpleNamespace(
        thread_id="thr_rw",
        workspace_root=str(ws),
        additional_roots=[],
        sandbox_policy="workspace-write",
    )
    rpc = _make_dummy_workspace_rpc(ws, {"thr_ro": ro_thread, "thr_rw": rw_thread})

    # 1. Read-only thread is rejected.
    with pytest.raises(RpcError) as exc_ro:
        await rpc._rpc_terminal_create({"thread_id": "thr_ro"})
    assert exc_ro.value.code == PLUGIN_PERMISSION_DENIED

    # 2. Threadless cwd outside authorized roots is rejected.
    with pytest.raises(RpcError) as exc_out:
        await rpc._rpc_terminal_create({"cwd": str(outside)})
    assert exc_out.value.code == INVALID_PARAMS

    # 3. Thread cwd outside thread roots is rejected.
    with pytest.raises(RpcError) as exc_thr_out:
        await rpc._rpc_terminal_create({"thread_id": "thr_rw", "cwd": str(outside)})
    assert exc_thr_out.value.code == INVALID_PARAMS

    # 4. Valid in-workspace cwd succeeds.
    sub = ws / "sub"
    sub.mkdir()
    info = await rpc._rpc_terminal_create({"thread_id": "thr_rw", "cwd": str(sub)})
    assert info["terminal_id"] == "term_1"
    rpc.terminals.create.assert_called_once()


# ---------------------------------------------------------------------------
# R2-P2-9: memory(action="write"|"delete") blocked under read-only & plan_mode
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_memory_mutations_blocked_in_read_only_and_plan_mode(tmp_path: Path) -> None:
    ro_sandbox = SandboxLauncher(workspace_root=str(tmp_path), policy="read-only")
    reg_ro = ToolRegistry(tmp_path, sandbox=ro_sandbox)

    res_w = await reg_ro.dispatch(
        "memory",
        {"action": "write", "name": "notes", "content": "secret"},
    )
    assert res_w.ok is False
    assert res_w.exit_code == 126
    assert "read-only" in (res_w.error or "").lower()

    res_d = await reg_ro.dispatch("memory", {"action": "delete", "name": "notes"})
    assert res_d.ok is False
    assert res_d.exit_code == 126

    # Read/list still allowed.
    res_l = await reg_ro.dispatch("memory", {"action": "list"})
    assert res_l.ok is True

    # Plan mode also blocks write/delete.
    rw_sandbox = SandboxLauncher(workspace_root=str(tmp_path), policy="workspace-write")
    reg_rw = ToolRegistry(tmp_path, sandbox=rw_sandbox)
    plan_thread = SimpleNamespace(plan_mode=True)
    res_pw = await reg_rw.dispatch(
        "memory",
        {"action": "write", "name": "notes", "content": "x"},
        thread=plan_thread,
    )
    assert res_pw.ok is False
    assert res_pw.exit_code == 126
    assert "plan mode" in (res_pw.error or "").lower()


# ---------------------------------------------------------------------------
# R2-P2-10: pure-Python grep skips symlinks & resolve_within OSError fallback
# ---------------------------------------------------------------------------


def test_python_grep_skips_file_symlinks_when_confined(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("TOP_SECRET_NEEDLE\n", encoding="utf-8")
    (ws / "normal.txt").write_text("NORMAL_NEEDLE\n", encoding="utf-8")

    # Mock scandir to include a file symlink pointing outside workspace (portable on Windows).
    real_scandir = os.scandir

    class _FakeSymlinkEntry:
        name = "escape_link.txt"
        path = str(outside)

        def is_symlink(self) -> bool:
            return True

        def is_dir(self, *, follow_symlinks: bool = True) -> bool:
            _ = follow_symlinks
            return False

        def stat(self, *, follow_symlinks: bool = True) -> os.stat_result:
            _ = follow_symlinks
            return os.stat(outside)

    class _ScandirCtx:
        def __init__(self, path: str) -> None:
            self._inner = real_scandir(path)
            self._path = Path(path).resolve()

        def __enter__(self) -> list[Any]:
            entries = list(self._inner.__enter__())
            if self._path == ws.resolve():
                entries.append(_FakeSymlinkEntry())
            return entries

        def __exit__(self, *exc: Any) -> None:
            self._inner.__exit__(*exc)

    monkeypatch.setattr(os, "scandir", lambda p: _ScandirCtx(p))

    res = search_tools.grep(ws, "TOP_SECRET_NEEDLE", use_rg=False, allow_outside=False)
    assert res.ok is True
    assert "TOP_SECRET_NEEDLE" not in res.output

    res_normal = search_tools.grep(ws, "NORMAL_NEEDLE", use_rg=False, allow_outside=False)
    assert res_normal.ok is True
    assert "NORMAL_NEEDLE" in res_normal.output


def test_resolve_within_oserror_fallback_blocks_dotdot_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    real_resolve = Path.resolve

    def _flaky_resolve(self: Path, strict: bool = False) -> Path:
        if ".." in self.parts:
            raise OSError("simulated resolve failure")
        return real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", _flaky_resolve)

    with pytest.raises(RpcError) as exc_info:
        fs_tools.resolve_within(ws, "../outside.txt", allow_outside=False)
    assert exc_info.value.code == PATH_OUTSIDE_WORKSPACE


def test_cloud_sandbox_thread_persists_and_reconnects_after_restart(tmp_path: Path) -> None:
    """Persisted non-local sandbox threads must survive restart without falling back to host."""
    import asyncio

    from tobi_harness.kernel import ServerKernel
    from tobi_harness.stores.archive_store import ArchiveStore
    from tobi_harness.stores.session_store import SessionStore

    async def _run() -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        db_path = tmp_path / "state.db"
        archive_dir = tmp_path / "sessions"
        created_configs: list[dict[str, Any] | None] = []

        class _FakeRemoteSession:
            kind = "remote_cloud"
            fs_mode = "proxied"
            backend_id = "instabox"
            policy = "workspace-write"
            workspace_handle = "/data/workspace"
            session_id = "sbx_remote_1"

            async def fs_read(self, path: str, **_kw: Any) -> dict[str, Any]:
                return {"ok": True, "content": f"remote:{path}", "path": path}

            async def destroy(self) -> None:
                return None

        async def _fake_create_session(
            backend_id: str,
            thread_id: str,
            workspace_root: str,
            *,
            policy: str = "workspace-write",
            config: dict[str, Any] | None = None,
            **_kw: Any,
        ) -> _FakeRemoteSession:
            assert backend_id == "instabox"
            created_configs.append(config)
            return _FakeRemoteSession()

        # 1. Create a cloud sandbox thread on kernel #1
        k1 = ServerKernel(
            store=SessionStore(db_path),
            archive=ArchiveStore(archive_dir),
            workspace_root=str(ws),
        )
        k1.sandbox_registry.create_session = _fake_create_session  # type: ignore[method-assign]
        try:
            res = await k1._rpc_thread_create(
                {
                    "workspace_root": str(ws),
                    "sandbox_backend": "instabox",
                    "sandbox_config": {"machine_id": "m-42"},
                    "title": "Cloud Test",
                }
            )
            tid = res["thread_id"]
            assert res["sandbox_backend"] == "instabox"
            assert created_configs == [{"machine_id": "m-42"}]
        finally:
            await k1.aclose()

        # 2. Simulate full server restart with kernel #2 on the same SQLite DB
        k2 = ServerKernel(
            store=SessionStore(db_path),
            archive=ArchiveStore(archive_dir),
            workspace_root=str(ws),
        )
        k2.sandbox_registry.create_session = _fake_create_session  # type: ignore[method-assign]
        try:
            listed = await k2._rpc_thread_list({})
            assert listed["threads"][0]["sandbox_backend"] == "instabox"

            # Rehydration preserves backend + config and does NOT fabricate a LocalOsSandboxSession
            st = k2._require_thread(tid)
            assert st.sandbox_backend == "instabox"
            assert st.sandbox_config == {"machine_id": "m-42"}
            assert st.sandbox_session is None
            assert st.registry.sandbox is None

            # Reconnecting re-passes machine_id and rebinds proxied file tools onto frozen registry
            session = await k2._ensure_thread_sandbox_session(st)
            assert session is not None
            assert st.sandbox_session is session
            assert st.registry.sandbox is session
            assert created_configs == [{"machine_id": "m-42"}, {"machine_id": "m-42"}]
            read_res = await st.registry.dispatch("read_file", {"path": "README.md"})
            assert read_res.ok is True
            assert read_res.output == "remote:README.md"
        finally:
            await k2.aclose()

        # 3. If backend is unavailable after restart, never fall back to local-os
        k3 = ServerKernel(
            store=SessionStore(db_path),
            archive=ArchiveStore(archive_dir),
            workspace_root=str(ws),
        )
        try:
            st3 = k3._require_thread(tid)
            assert st3.sandbox_backend == "instabox"
            with pytest.raises(Exception):  # noqa: B017
                await k3._ensure_thread_sandbox_session(st3)
            assert st3.sandbox_session is None
        finally:
            await k3.aclose()

    asyncio.run(_run())
