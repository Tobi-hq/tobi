"""Regression tests for Step 1 multi-agent fixes:

1. Real local 8-way concurrent HTTP/1.1 SSE streaming + immediate cancellation.
2. Failed turn retains the user's prompt in CompactContextEngine for follow-up turns.
3. subagent send_message queues while running and automatically drains on turn end.
"""

from __future__ import annotations

import asyncio
import http.server
import socketserver
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from tobi_harness.kernel import ServerKernel
from tobi_harness.providers.retry import RequestCancelScope, close_httpx_client, open_http_request
from tobi_harness.providers.sse import bridge_sync_stream
from tobi_harness.providers.types import ProviderResponse
from tobi_harness.runtime.subagents import SubagentManager
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


class _ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def test_real_concurrent_sse_streams_and_immediate_cancel() -> None:
    """Run 8 real concurrent SSE streams over pooled HTTP/1.1 and verify cancel aborts fast."""
    close_httpx_client()

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:  # noqa: N802
            if self.path == "/hang":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b"data: first\n\n")
                self.wfile.flush()
                # Hold stream open until client aborts or 5s elapses.
                for _ in range(50):
                    time.sleep(0.1)
                    try:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                    except OSError:
                        return
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for idx in range(5):
                self.wfile.write(f"data: chunk-{idx}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.01)

    server = _ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    try:
        # 1. 8 concurrent real SSE streams against the same host (no monkeypatching!)
        def _fetch_one(worker_id: int) -> str:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/stream/{worker_id}",
                data=b"{}",
                method="POST",
            )
            chunks: list[bytes] = []
            with open_http_request(req, timeout_s=5.0) as resp:
                for b in resp:
                    chunks.append(b)
            return b"".join(chunks).decode("utf-8")

        async def _run_concurrent_and_cancel() -> None:
            results = await asyncio.gather(*(asyncio.to_thread(_fetch_one, i) for i in range(8)))
            assert len(results) == 8
            for body in results:
                assert "data: chunk-0" in body
                assert "data: chunk-4" in body

            # 2. Immediate cancellation of a hung stream via stream_via_thread + RequestCancelScope
            got_first = asyncio.Event()

            def _hung_sync(emit: Any) -> ProviderResponse:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/hang",
                    data=b"{}",
                    method="POST",
                )
                with open_http_request(req, timeout_s=10.0) as resp:
                    for raw in resp:
                        text = raw.decode("utf-8", errors="ignore")
                        if emit and "first" in text:
                            emit("first")
                return ProviderResponse(text="done")

            async def _on_delta(chunk: str) -> None:
                if chunk == "first":
                    got_first.set()

            task = asyncio.create_task(bridge_sync_stream(_hung_sync, _on_delta))
            await asyncio.wait_for(got_first.wait(), timeout=3.0)
            t0 = time.perf_counter()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            elapsed = time.perf_counter() - t0
            assert elapsed < 1.0, f"cancel took too long: {elapsed:.2f}s"

        asyncio.run(_run_concurrent_and_cancel())
    finally:
        server.shutdown()
        server.server_close()
        close_httpx_client()


def test_failed_turn_retains_user_prompt_for_followup(tmp_path: Path) -> None:
    """When a turn fails with timeout/network error, the user prompt stays in context."""
    seen_rendered: list[list[dict[str, Any]]] = []
    calls = 0

    async def _runner(**kwargs: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        seen_rendered.append(list(kwargs["rendered"]))
        if calls == 1:
            raise TimeoutError("The read operation timed out")
        return {"assistant_text": "saw your previous request", "tool_calls": []}

    async def _run() -> None:
        kernel = ServerKernel(
            store=SessionStore(tmp_path / "state.sqlite"),
            archive=ArchiveStore(tmp_path / "sessions"),
            agent_runner=_runner,
        )
        try:
            created = await kernel.handle_rpc("thread.create", {"workspace_root": str(tmp_path)})
            tid = created.get("thread_id") or created["thread"]["thread_id"]
            st = kernel._require_thread(tid)

            await kernel.handle_rpc(
                "turn.start", {"thread_id": tid, "prompt": "Add 3-way merge and gc"}
            )
            if st.active_task is not None:
                await st.active_task

            await kernel.handle_rpc("turn.start", {"thread_id": tid, "prompt": "?"})
            if st.active_task is not None:
                await st.active_task

            assert len(seen_rendered) == 2
            second_ctx = " ".join(str(m.get("content") or "") for m in seen_rendered[1])
            assert "Add 3-way merge and gc" in second_ctx
            assert "TimeoutError" in second_ctx
        finally:
            await kernel.aclose()

    asyncio.run(_run())


def test_subagent_send_queues_while_running_and_drains_automatically(tmp_path: Path) -> None:
    """Calling subagent send while running queues the message and runs it next automatically."""
    gate = asyncio.Event()
    prompts_seen: list[str] = []

    async def _runner(**kwargs: Any) -> dict[str, Any]:
        prompt = str(kwargs["prompt"])
        prompts_seen.append(prompt)
        if len(prompts_seen) == 1:
            await gate.wait()
            return {"assistant_text": "first turn done", "tool_calls": []}
        return {"assistant_text": f"handled queued: {prompt}", "tool_calls": []}

    async def _run() -> None:
        kernel = ServerKernel(
            store=SessionStore(tmp_path / "state.sqlite"),
            archive=ArchiveStore(tmp_path / "sessions"),
            agent_runner=_runner,
        )
        try:
            created = await kernel.handle_rpc("thread.create", {"workspace_root": str(tmp_path)})
            parent_tid = created.get("thread_id") or created["thread"]["thread_id"]
            parent_st = kernel._require_thread(parent_tid)
            mgr: SubagentManager = kernel.subagent_manager

            spawned = await mgr.spawn(
                parent_st,
                profile="edit",
                role="SDK worker",
                goal="initial task",
                background=True,
                auto_wake_parent=False,
            )
            assert spawned["ok"] is True
            run_id = spawned["run"]["run_id"]

            # Wait briefly so turn 1 is actively running at gate.wait()
            for _ in range(50):
                if prompts_seen:
                    break
                await asyncio.sleep(0.01)
            assert prompts_seen == ["initial task"]

            # Sending a follow-up while running MUST queue instead of failing
            queued = await mgr.send_message(run_id, "steer: skip external plugins", background=True)
            assert queued["ok"] is True
            assert queued.get("queued") is True
            assert queued.get("queue_depth") == 1

            # Release turn 1 -> queued message automatically executes as turn 2
            gate.set()
            final = await mgr.wait_run(run_id, timeout_s=5.0)
            assert final["ok"] is True
            assert final["run"]["status"] == "completed"
            assert final["run"]["turns_count"] == 2
            assert prompts_seen == ["initial task", "steer: skip external plugins"]
            assert "skip external plugins" in final["run"]["result_text"]
        finally:
            await kernel.aclose()

    asyncio.run(_run())


def test_request_cancel_scope_unit() -> None:
    """Verify RequestCancelScope closes registered resources immediately on cancel."""
    closed: list[str] = []
    scope = RequestCancelScope()
    assert scope.register(lambda: closed.append("a")) is True
    scope.cancel()
    assert closed == ["a"]
    # Registering after cancel immediately closes and returns False
    assert scope.register(lambda: closed.append("b")) is False
    assert closed == ["a", "b"]
