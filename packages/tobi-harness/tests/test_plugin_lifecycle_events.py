"""Tests for backend read-only lifecycle event bus (`@app.on_event` & kernel sanitization)."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from unittest import TestCase

from tobi_plugin_sdk import EventContext, PluginApp
from tobi_plugin_sdk.runner import PluginHostWorker, _LoadedPlugin

from tobi_harness.kernel import ServerKernel
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


class TestPluginLifecycleEventBus(TestCase):
    def test_sdk_on_event_registration_validation_and_dispatch(self) -> None:
        app = PluginApp("acme/notify")
        received: list[tuple[str, str, dict]] = []

        @app.on_event("turn.completed", "turn.error")
        async def on_finish(ctx: EventContext, payload: dict) -> None:
            received.append((ctx.event, ctx.thread_id, payload))

        @app.on_event("*")
        def on_any(payload: dict) -> None:
            received.append(("wildcard", str(payload.get("thread_id", "")), payload))

        with self.assertRaises(ValueError):

            @app.on_event("not.a.real.event")
            def _bad(_payload: dict) -> None:
                pass

        desc = app.describe()
        assert desc["event_subscriptions"] == ["*", "turn.completed", "turn.error"]

        count = asyncio.run(
            app.dispatch_event("turn.completed", {"thread_id": "thr_1", "turn_id": "trn_1"})
        )
        assert count == 2
        assert received[0][0] == "turn.completed"
        assert received[0][1] == "thr_1"
        assert received[1][0] == "wildcard"

    def test_kernel_lifecycle_event_mapping_and_secret_redaction(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_str:
            tmp = Path(tmp_str)
            store = SessionStore(tmp / "sessions.sqlite")
            kernel = ServerKernel(
                store=store,
                archive=ArchiveStore(tmp / "archive"),
                workspace_root=str(tmp),
            )
            try:
                # turn.error redacts secrets
                mapped_err = kernel._build_plugin_lifecycle_event(
                    "thr_1",
                    "error",
                    {
                        "turn_id": "trn_1",
                        "error": {
                            "type": "AuthError",
                            "message": "Failed with sk-1234567890abcdef and api_key=supersecret",
                        },
                    },
                    "2026-12-19T00:00:00Z",
                    None,
                )
                assert mapped_err is not None
                ev_name, ev_payload = mapped_err
                assert ev_name == "turn.error"
                assert "sk-1234567890abcdef" not in ev_payload["error_message"]
                assert "supersecret" not in ev_payload["error_message"]
                assert "[REDACTED]" in ev_payload["error_message"]

                # tool.after excludes raw args and stdout/secrets
                mapped_tool = kernel._build_plugin_lifecycle_event(
                    "thr_1",
                    "item.completed",
                    {
                        "turn_id": "trn_1",
                        "item_id": "itm_1",
                        "kind": "tool_call",
                        "tool_name": "run_command",
                        "args": {"command": "echo SECRET_ENV=abc"},
                        "result": {"ok": True, "exit_code": 0, "stdout": "SECRET_ENV=abc"},
                    },
                    "2026-12-19T00:00:00Z",
                    None,
                )
                assert mapped_tool == (
                    "tool.after",
                    {
                        "thread_id": "thr_1",
                        "thread_title": None,
                        "workspace": None,
                        "timestamp": "2026-12-19T00:00:00Z",
                        "turn_id": "trn_1",
                        "item_id": "itm_1",
                        "tool_name": "run_command",
                        "ok": True,
                        "exit_code": 0,
                    },
                )

                # approval.requested and question.requested
                mapped_appr = kernel._build_plugin_lifecycle_event(
                    "thr_1",
                    "approval.requested",
                    {
                        "approval": {
                            "approval_id": "apr_1",
                            "turn_id": "trn_1",
                            "tool_name": "run_command",
                            "reason": "Needs shell access",
                            "command_preview": "curl -H 'Bearer secret_tok_99999'",
                        }
                    },
                    "2026-12-19T00:00:00Z",
                    None,
                )
                assert mapped_appr is not None
                assert mapped_appr[0] == "approval.requested"
                assert "command_preview" not in mapped_appr[1]

                mapped_q = kernel._build_plugin_lifecycle_event(
                    "thr_1",
                    "question.requested",
                    {
                        "question": {
                            "question_id": "q_1",
                            "turn_id": "trn_1",
                            "title": "Choose mode",
                            "questions": [{"id": "q1"}],
                        }
                    },
                    "2026-12-19T00:00:00Z",
                    None,
                )
                assert mapped_q is not None
                assert mapped_q[0] == "question.requested"
                assert mapped_q[1]["question_count"] == 1
            finally:
                asyncio.run(kernel.aclose())
                store.close()

    def test_worker_event_dispatch_isolates_handler_errors(self) -> None:
        async def _run() -> None:
            worker = PluginHostWorker()
            app = PluginApp("acme/pet")
            seen: list[str] = []

            @app.on_event("turn.started")
            async def _boom(_ctx: EventContext, _payload: dict) -> None:
                raise RuntimeError("transient webhook failure")

            @app.on_event("turn.started")
            async def _ok(ctx: EventContext, payload: dict) -> None:
                seen.append(f"{ctx.event}:{payload.get('thread_id')}")

            host_client = worker._make_host_client("acme/pet", {})
            worker._plugins["acme/pet"] = _LoadedPlugin(
                plugin_id="acme/pet",
                plugin_dir=".",
                app=app,
                host=host_client,
            )

            res = await worker._event_dispatch(
                {"event": "turn.started", "payload": {"thread_id": "thr_9", "turn_id": "trn_9"}}
            )
            assert res["dispatched"] == 1
            assert seen == ["turn.started:thr_9"]

        asyncio.run(_run())
