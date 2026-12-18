"""Targeted unit tests for Batch 1 sandbox, plugin host, Windows runtime, and Anthropic fixes."""

from __future__ import annotations

import asyncio
import base64
import ctypes
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from tobi_core.types import SandboxBackendInfo, SandboxCapabilities

from tobi_harness.errors import (
    INVALID_PARAMS,
    PLUGIN_PERMISSION_DENIED,
    SANDBOX_BACKEND_NOT_FOUND,
    RpcError,
)
from tobi_harness.plugins.host import PluginHostSupervisor
from tobi_harness.plugins.host_process import (
    HostSandboxProxyMixin,
    _discover_repo_sdk_src,
    _WindowsJobObject,
)
from tobi_harness.providers.anthropic import build_anthropic_payload
from tobi_harness.providers.types import ProviderRequest
from tobi_harness.sandbox.file_sync import WorkspaceFileSyncEngine, _write_local_bytes_sync
from tobi_harness.sandbox.proxied_session import ProxiedSandboxSession
from tobi_harness.sandbox.subproc import run_sync
from tobi_harness.stores.session_store import _is_pid_alive

_SDK_SRC = _discover_repo_sdk_src()
if _SDK_SRC is not None and str(_SDK_SRC) not in sys.path:
    sys.path.insert(0, str(_SDK_SRC))

from tobi_plugin_sdk.runner_sandbox import SandboxWorkerMixin, _ActiveSession  # noqa: E402


def _make_backend_info(*, supports_suspend_resume: bool = False) -> SandboxBackendInfo:
    return SandboxBackendInfo(
        backend_id="test-proxied",
        display_name="Test Proxied",
        kind="remote_cloud",
        fs_mode="proxied",
        plugin_id="acme/test-sbx",
        supported_policies=["workspace-write", "read-only"],
        supports_suspend_resume=supports_suspend_resume,
        supports_port_forward=True,
        supports_file_sync=False,
        capabilities=SandboxCapabilities(
            supports_port_forward=True,
            supports_file_sync=False,
        ),
    )


# ---------------------------------------------------------------------------
# P1-4: ProxiedSandboxSession.port_forward cleans up leaked tunnel on reject
# ---------------------------------------------------------------------------
async def test_port_forward_unforwards_on_validation_failure(tmp_path: Path) -> None:
    unforwarded: list[str] = []

    class _BadHostSupervisor:
        async def sandbox_port_forward(self, session_id: str, **kwargs: Any) -> dict[str, Any]:
            return {
                "forward_id": "fwd_leaked_1",
                "remote_port": kwargs["remote_port"],
                "local_host": "0.0.0.0",
                "local_port": 18080,
                "protocol": "http",
            }

        async def sandbox_port_unforward(self, session_id: str, forward_id: str) -> bool:
            unforwarded.append(forward_id)
            return True

    sess = ProxiedSandboxSession(
        supervisor=_BadHostSupervisor(),
        info=_make_backend_info(),
        session_id="sbx_1",
        thread_id="thr_1",
        workspace_root=str(tmp_path),
        policy="workspace-write",
    )

    with pytest.raises(RpcError) as ei:
        await sess.port_forward(remote_port=8080, local_port=18080)
    assert ei.value.code == PLUGIN_PERMISSION_DENIED
    assert unforwarded == ["fwd_leaked_1"]


# ---------------------------------------------------------------------------
# P1-5: No double base64 encoding in ProxiedSandboxSession.fs_write
# ---------------------------------------------------------------------------
async def test_proxied_fs_write_binary_string_and_bytes_single_base64_roundtrip(
    tmp_path: Path,
) -> None:
    written_payloads: dict[str, bytes | str] = {}

    class _FakeSdkSession:
        async def fs_write(self, path: str, content: bytes | str) -> None:
            written_payloads[path] = content

    class _FakeWorker(SandboxWorkerMixin):
        def __init__(self) -> None:
            self._sessions = {
                "sbx_bin": _ActiveSession(
                    session_id="sbx_bin",
                    plugin_id="acme/test-sbx",
                    backend_id="test-proxied",
                    session=_FakeSdkSession(),  # type: ignore[arg-type]
                )
            }

        def _resolve_session(self, session_id: str) -> _ActiveSession:
            return self._sessions[session_id]

    worker = _FakeWorker()

    class _BridgeSupervisor(HostSandboxProxyMixin):
        async def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
            assert method == "sandbox.fs.write"
            return await worker._sandbox_fs_write(params or {})

    sess = ProxiedSandboxSession(
        supervisor=_BridgeSupervisor(),
        info=_make_backend_info(),
        session_id="sbx_bin",
        thread_id="thr_bin",
        workspace_root=str(tmp_path),
        policy="workspace-write",
    )

    raw = b"\x00\x01\x02\xfe\xffhello-binary"
    b64_str = base64.b64encode(raw).decode("ascii")

    await sess.fs_write("from_b64.bin", b64_str, encoding="binary")
    await sess.fs_write("from_bytes.bin", raw)
    await sess.fs_write("from_text.txt", "plain utf-8 text", encoding="text")

    assert written_payloads["from_b64.bin"] == raw
    assert written_payloads["from_bytes.bin"] == raw
    assert written_payloads["from_text.txt"] == "plain utf-8 text"


# ---------------------------------------------------------------------------
# P1-6: WorkspaceFileSyncEngine.start() clears stale baselines on path change
# ---------------------------------------------------------------------------
async def test_file_sync_clears_baselines_when_paths_change(tmp_path: Path) -> None:
    dir_a = tmp_path / "dir_a"
    dir_b = tmp_path / "dir_b"
    dir_a.mkdir()
    dir_b.mkdir()
    (dir_a / "shared.txt").write_text("from dir a", encoding="utf-8")
    (dir_b / "shared.txt").write_text("from dir b - must not be deleted", encoding="utf-8")

    remote_files: dict[str, bytes] = {}

    class _FakeSyncSession:
        session_id = "sbx_sync"
        thread_id = "thr_sync"
        backend_id = "test-proxied"
        workspace_root = str(tmp_path)

        async def fs_list(self, path: str = ".", **kwargs: Any) -> dict[str, Any]:
            prefix = "" if path in (".", "") else path.strip("/") + "/"
            entries = []
            for k, v in remote_files.items():
                if not k.startswith(prefix):
                    continue
                rest = k[len(prefix) :]
                if "/" not in rest:
                    entries.append(
                        {
                            "name": rest,
                            "rel_path": k,
                            "kind": "file",
                            "size_bytes": len(v),
                            "mtime": 1.0,
                        }
                    )
            return {"entries": entries}

        async def fs_read(self, path: str, **kwargs: Any) -> dict[str, Any]:
            data = remote_files[path]
            return {"ok": True, "path": path, "content": base64.b64encode(data).decode("ascii")}

        async def fs_write(self, path: str, content: bytes | str) -> dict[str, Any]:
            remote_files[path] = content if isinstance(content, bytes) else content.encode("utf-8")
            return {"ok": True}

        async def fs_stat(self, path: str) -> dict[str, Any]:
            data = remote_files.get(path)
            return {"exists": data is not None, "size_bytes": len(data or b""), "mtime": 1.0}

        async def fs_delete(self, path: str) -> dict[str, Any]:
            return {"deleted": remote_files.pop(path, None) is not None}

    engine = WorkspaceFileSyncEngine(_FakeSyncSession())
    # Sync dir_a -> remote_a
    await engine.start(local_path="dir_a", remote_path="remote_a", watch=False, delete=True)
    assert remote_files["remote_a/shared.txt"] == b"from dir a"
    assert "shared.txt" in engine._baselines

    # Now switch to dir_b -> remote_b (remote_b is initially empty).
    # Without clearing _baselines, dir_b/shared.txt would be seen as "deleted remotely" and unlinked!
    await engine.start(local_path="dir_b", remote_path="remote_b", watch=False, delete=True)
    assert (dir_b / "shared.txt").exists()
    assert (dir_b / "shared.txt").read_text(encoding="utf-8") == "from dir b - must not be deleted"
    assert remote_files["remote_b/shared.txt"] == b"from dir b - must not be deleted"


def test_write_local_bytes_cleans_up_tmp_on_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "locked.txt"
    tmp_file = tmp_path / ".locked.txt.tobi-sync.tmp"

    def _fail_replace(src: Any, dst: Any) -> None:
        raise PermissionError("simulated Windows lock")

    monkeypatch.setattr(os, "replace", _fail_replace)
    with pytest.raises(PermissionError):
        _write_local_bytes_sync(target, b"payload")
    assert not tmp_file.exists()


# ---------------------------------------------------------------------------
# P1-7: Host crash invalidates ProxiedSandboxSessions & stops watch loops
# ---------------------------------------------------------------------------
async def test_supervisor_invalidation_marks_session_dead_and_stops_watch_loop(
    tmp_path: Path,
) -> None:
    sup = PluginHostSupervisor(heartbeat_interval_s=0.0)
    sess = ProxiedSandboxSession(
        supervisor=sup,
        info=_make_backend_info(),
        session_id="sbx_crash_1",
        thread_id="thr_crash",
        workspace_root=str(tmp_path),
        policy="workspace-write",
    )

    # Simulate an active watch engine on the session
    engine = sess._get_or_create_sync_engine()
    engine.watch = True
    engine.state = "watching"
    engine._watch_task = asyncio.create_task(asyncio.sleep(60))

    await sup._invalidate_sandbox_sessions("tobi-plugin-host exited unexpectedly (code=-9)")

    st = await sess.status()
    assert st.state == "error"
    assert "exited unexpectedly" in str(st.health.get("error", ""))
    assert engine.watch is False
    assert engine._watch_task is None

    with pytest.raises(RpcError) as ei:
        await sess.exec("echo hi")
    assert ei.value.code == SANDBOX_BACKEND_NOT_FOUND


async def test_file_sync_watch_loop_stops_on_fatal_session_error(tmp_path: Path) -> None:
    attempts = 0
    updates: list[dict[str, Any]] = []

    class _DeadSession:
        session_id = "sbx_gone"
        thread_id = "thr_gone"
        backend_id = "test-proxied"
        workspace_root = str(tmp_path)

        async def fs_list(self, path: str = ".", **kwargs: Any) -> dict[str, Any]:
            nonlocal attempts
            attempts += 1
            raise RpcError(SANDBOX_BACKEND_NOT_FOUND, "Unknown sandbox session")

    engine = WorkspaceFileSyncEngine(_DeadSession(), on_update=updates.append)
    engine.watch = True
    engine.state = "watching"
    engine.interval_ms = 100

    await asyncio.wait_for(engine._watch_loop(), timeout=2.0)
    assert attempts == 1
    assert engine.watch is False
    assert engine.state == "error"
    assert updates and updates[-1]["state"] == "error"


async def test_suspend_checks_capability_before_stopping_sync(tmp_path: Path) -> None:
    class _DummySup:
        pass

    sess = ProxiedSandboxSession(
        supervisor=_DummySup(),
        info=_make_backend_info(supports_suspend_resume=False),
        session_id="sbx_nosuspend",
        thread_id="thr_1",
        workspace_root=str(tmp_path),
        policy="workspace-write",
    )
    engine = sess._get_or_create_sync_engine()
    engine.watch = True
    engine.state = "watching"

    with pytest.raises(RpcError) as ei:
        await sess.suspend()
    assert ei.value.code == INVALID_PARAMS
    assert engine.watch is True
    assert engine.state == "watching"


# ---------------------------------------------------------------------------
# P1-15: subproc.run_sync(text=True) defaults to UTF-8 + errors="replace"
# ---------------------------------------------------------------------------
def test_run_sync_text_defaults_to_utf8_and_replace() -> None:
    script = "import sys; sys.stdout.buffer.write('héllo 你好 🚀\\n'.encode('utf-8'))"
    res = run_sync([sys.executable, "-c", script], text=True)
    assert res.returncode == 0
    assert "héllo 你好 🚀" in res.stdout

    # Invalid UTF-8 bytes should not raise UnicodeDecodeError under errors="replace"
    bad_utf8 = "import sys; sys.stdout.buffer.write(b'ok\\xff\\xfeend')"
    res_bad = run_sync([sys.executable, "-c", bad_utf8], text=True)
    assert res_bad.returncode == 0
    assert "ok" in res_bad.stdout and "end" in res_bad.stdout

    # text=False must remain raw bytes
    res_bin = run_sync([sys.executable, "-c", bad_utf8], text=False)
    assert res_bin.returncode == 0
    assert res_bin.stdout == b"ok\xff\xfeend"


# ---------------------------------------------------------------------------
# P1-16: Win64 ctypes.WinDLL("kernel32", use_last_error=True) HANDLE safety
# ---------------------------------------------------------------------------
def test_win64_kernel32_handle_types_and_pid_liveness() -> None:
    assert _is_pid_alive(os.getpid()) is True
    assert _is_pid_alive(999_999_99) is False

    if sys.platform == "win32":
        from ctypes import wintypes

        from tobi_harness.plugins.host_process import _load_kernel32
        from tobi_harness.stores.session_store import _get_kernel32

        k32_host = _load_kernel32()
        assert k32_host.CreateJobObjectW.restype is wintypes.HANDLE
        assert k32_host.OpenProcess.restype is wintypes.HANDLE
        assert k32_host.AssignProcessToJobObject.argtypes == [wintypes.HANDLE, wintypes.HANDLE]
        assert k32_host.CloseHandle.argtypes == [wintypes.HANDLE]

        job = _WindowsJobObject()
        try:
            assert job._handle is not None
        finally:
            job.close()
            assert job._handle is None

        k32_store = _get_kernel32()
        assert k32_store.OpenProcess.restype is wintypes.HANDLE
        assert k32_store.GetExitCodeProcess.argtypes == [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.DWORD),
        ]
        assert k32_store.CloseHandle.argtypes == [wintypes.HANDLE]


# ---------------------------------------------------------------------------
# P1-17: Anthropic horizon_msg_idx mapping & skipping thinking blocks
# ---------------------------------------------------------------------------
def test_anthropic_horizon_breakpoint_maps_across_system_and_merged_tools() -> None:
    req = ProviderRequest(
        model="claude-sonnet-4-5",
        system_prompt="You are Tobi.",
        messages=[
            {"role": "system", "content": "ignored system"},  # 0 (skipped)
            {"role": "user", "content": "run two tools"},  # 1 -> out[0]
            {
                "role": "assistant",
                "content": "calling",
                "tool_calls": [
                    {"id": "t1", "function": {"name": "a", "arguments": "{}"}},
                    {"id": "t2", "function": {"name": "b", "arguments": "{}"}},
                ],
            },  # 2 -> out[1]
            {"role": "tool", "tool_call_id": "t1", "content": "r1"},  # 3 -> out[2]
            {
                "role": "tool",
                "tool_call_id": "t2",
                "content": "r2",
            },  # 4 -> merged into out[2] (HORIZON)
            {"role": "assistant", "content": "done tools"},  # 5 -> out[3]
            {"role": "user", "content": "live tail question"},  # 6 -> out[4]
        ],
        horizon_msg_idx=4,
    )
    payload = build_anthropic_payload(req)
    msgs = payload["messages"]
    assert len(msgs) == 5

    # Horizon breakpoint must land on out[2] (merged tool results), NOT out[4] or shifted into out[3]
    assert msgs[2]["content"][-1].get("cache_control") == {"type": "ephemeral"}
    # Live tail out[4] also gets its own tail breakpoint
    assert msgs[4]["content"][-1].get("cache_control") == {"type": "ephemeral"}
    # Intermediate assistant out[3] must NOT have a breakpoint
    assert all("cache_control" not in b for b in msgs[3]["content"])


def test_anthropic_breakpoints_skip_thinking_and_redacted_thinking_blocks() -> None:
    # Case 1: assistant message ends with a thinking block after text
    req = ProviderRequest(
        model="claude-sonnet-4-5",
        system_prompt="You are Tobi.",
        messages=[
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "content_blocks": [
                    {"type": "text", "text": "answer"},
                    {"type": "thinking", "thinking": "secret", "signature": "sig_ok"},
                    {"type": "redacted_thinking", "data": "opaque"},
                ],
            },
        ],
    )
    payload = build_anthropic_payload(req)
    blocks = payload["messages"][-1]["content"]
    assert blocks[0]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in blocks[1]
    assert "cache_control" not in blocks[2]

    # Case 2: assistant message has ONLY thinking blocks -> skip safely without attaching cache_control
    req_only_thinking = ProviderRequest(
        model="claude-sonnet-4-5",
        system_prompt="You are Tobi.",
        messages=[
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "content_blocks": [
                    {"type": "thinking", "thinking": "only thought", "signature": "sig_only"},
                ],
            },
        ],
    )
    payload2 = build_anthropic_payload(req_only_thinking)
    assert "cache_control" not in payload2["messages"][-1]["content"][0]


# ---------------------------------------------------------------------------
# P2-3 helper: PluginHostSupervisor.render_ui forwards params
# ---------------------------------------------------------------------------
async def test_supervisor_render_ui_forwards_params() -> None:
    captured: list[tuple[str, dict[str, Any]]] = []

    class _RecordingSupervisor(PluginHostSupervisor):
        async def call(
            self,
            method: str,
            params: dict[str, Any] | None = None,
            *,
            timeout: float | None = None,
        ) -> Any:
            captured.append((method, dict(params or {})))
            return {"tree": {"root": {"type": "text", "props": {"text": "ok"}}}}

    sup = _RecordingSupervisor(heartbeat_interval_s=0.0)
    await sup.render_ui(
        "acme/ui",
        "tool-card",
        thread_id="thr_1",
        workspace_root="/repo",
        params={"tool_name": "read_file", "call_id": "c1"},
    )
    assert captured == [
        (
            "ui.render",
            {
                "plugin_id": "acme/ui",
                "view_id": "tool-card",
                "thread_id": "thr_1",
                "workspace_root": "/repo",
                "params": {"tool_name": "read_file", "call_id": "c1"},
            },
        )
    ]
