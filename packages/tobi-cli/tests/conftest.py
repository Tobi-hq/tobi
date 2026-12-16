"""Shared pytest fixtures for the tobi-cli test-suite.

Provides :class:`FakeKernel`, an in-process stand-in for the ``tobi-harness``
microkernel that speaks the native ``tobi-app-server`` RPC surface used by the
CLI/ACP adapter. When the real harness is installed the ACP roundtrip test also
runs against it (see ``test_acp.py``); otherwise this fake keeps the CLI testable.
"""

from __future__ import annotations

import itertools
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tobi_cli.client import THREAD_NOT_FOUND, RpcError

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


# Never collect transient scratch dirs (real-harness roundtrip artifacts, which
# may be ACL-locked by the DSH sandbox).
collect_ignore_glob: list[str] = ["_acp_*", "*/_acp_*"]


class FakeKernel:
    """Minimal native-RPC kernel used to exercise the CLI + ACP adapter.

    Emulates thread.create / thread.list / thread.attach / turn.start /
    turn.cancel / command.list / command.execute / context.* / doctor.check /
    approval.resolve and emits ``thread.event`` notifications through a
    subscription callback.
    """

    def __init__(self) -> None:
        self._seq = itertools.count(1)
        self._threads: dict[str, dict[str, Any]] = {}
        self._subscribers: dict[str, list[Callable[[dict[str, Any]], None]]] = {}
        self._turn_counter = itertools.count(1)
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.auto_complete_turns = True
        self.emit_approval_on_turn = False

    # -- subscription / event emission -------------------------------------

    def subscribe(self, thread_id: str, callback: Callable[[dict[str, Any]], None]) -> Callable:
        # Match the real harness: subscribe(thread_id, callback) -> unsubscribe.
        self._subscribers.setdefault(thread_id, []).append(callback)

        def _unsub() -> None:
            if callback in self._subscribers.get(thread_id, []):
                self._subscribers[thread_id].remove(callback)

        return _unsub

    def _emit(self, thread_id: str, event: str, payload: dict[str, Any]) -> None:
        seq = next(self._seq)
        envelope = {
            "jsonrpc": "2.0",
            "method": "thread.event",
            "params": {
                "thread_id": thread_id,
                "seq_id": seq,
                "replay": False,
                "event": event,
                "payload": payload,
            },
        }
        self._threads.setdefault(thread_id, {}).setdefault("events", []).append(envelope)
        for cb in list(self._subscribers.get(thread_id, [])):
            cb(envelope)

    # -- handle_rpc ---------------------------------------------------------

    async def handle_rpc(self, method: str, params: dict[str, Any]) -> Any:
        self.calls.append((method, params))
        handler = getattr(self, f"_rpc_{method.replace('.', '_').replace('/', '_')}", None)
        if handler is None:
            return {"error": {"code": -32601, "message": f"method not found: {method}"}}
        return await handler(params)

    # -- thread lifecycle ---------------------------------------------------

    async def _rpc_thread_create(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = f"thr_{len(self._threads) + 1:03d}"
        self._threads[tid] = {
            "thread_id": tid,
            "workspace_root": params.get("workspace_root", "."),
            "title": params.get("title"),
            "sandbox_policy": params.get("sandbox_policy", "workspace-write"),
            "approval_policy": params.get("approval_policy", "on-request"),
            "horizon_step": 0,
            "events": [],
        }
        return {"thread_id": tid, "head_seq": 0, "frozen_toolset_digest": "sha256:deadbeef"}

    async def _rpc_thread_list(self, params: dict[str, Any]) -> dict[str, Any]:
        out = []
        for tid, t in self._threads.items():
            out.append(
                {
                    "thread_id": tid,
                    "title": t.get("title"),
                    "workspace_root": t.get("workspace_root"),
                    "updated_at": "2026-12-10T00:00:00Z",
                    "active_turn_id": None,
                }
            )
        return {"threads": out}

    async def _rpc_thread_attach(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        thread = self._threads.get(tid)
        if thread is None:
            raise RpcError(THREAD_NOT_FOUND, f"thread not found: {tid}")
        since = params.get("since_seq")
        replay = thread.get("events", [])
        return {
            "thread_id": tid,
            "head_seq": len(replay),
            "sandbox_policy": thread.get("sandbox_policy"),
            "approval_policy": thread.get("approval_policy"),
            "pending_approvals": [],
            "replay_events": replay if since is not None else [],
        }

    async def _rpc_turn_start(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        if tid not in self._threads:
            return {"error": {"code": -32002, "message": "thread not found"}}
        turn_id = f"turn_{next(self._turn_counter):02d}"
        prompt = params.get("prompt", "")
        self._emit(
            tid,
            "item.started",
            {
                "turn_id": turn_id,
                "item_id": "itm_1",
                "kind": "assistant_message",
                "status": "started",
            },
        )
        if self.emit_approval_on_turn:
            approval = {
                "approval_id": "apr_1",
                "thread_id": tid,
                "turn_id": turn_id,
                "tool_name": "shell",
                "reason": "writes outside workspace",
                "command_preview": "pip install httpx",
                "status": "pending",
            }
            self._emit(
                tid, "approval.requested", {"kind": "approval_request", "approval": approval}
            )
        self._emit(
            tid,
            "item.delta",
            {
                "turn_id": turn_id,
                "item_id": "itm_1",
                "kind": "assistant_message",
                "status": "delta",
                "delta": {"text": f"echo:{prompt}"},
            },
        )
        if self.auto_complete_turns:
            self._emit(
                tid,
                "item.completed",
                {
                    "turn_id": turn_id,
                    "item_id": "itm_1",
                    "kind": "assistant_message",
                    "status": "completed",
                    "text": f"echo:{prompt}",
                },
            )
            self._emit(
                tid,
                "item.completed",
                {
                    "turn_id": turn_id,
                    "item_id": "itm_tel",
                    "kind": "telemetry",
                    "status": "completed",
                    "telemetry": {
                        "model": "claude-sonnet-4-5",
                        "kv_hit_rate": 0.9,
                        "cost": {"turn_cost_usd": 0.01},
                    },
                },
            )
            self._emit(tid, "turn.completed", {"turn_id": turn_id, "status": "completed"})
        return {"turn_id": turn_id, "thread_id": tid}

    async def _rpc_turn_cancel(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        self._emit(tid, "turn.cancelled", {"turn_id": params.get("turn_id"), "status": "cancelled"})
        return {"ok": True}

    # -- commands -----------------------------------------------------------

    async def _rpc_command_list(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            {
                "name": "/plan",
                "aliases": [],
                "description": "Toggle plan mode",
                "scope": "thread",
                "category": "mode",
            },
            {
                "name": "/export",
                "aliases": [],
                "description": "Export transcript",
                "scope": "thread",
                "category": "session",
            },
        ]

    async def _rpc_command_execute(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"kind": "message", "output": f"executed:{params.get('command')}"}

    # -- context / approvals / doctor --------------------------------------

    async def _rpc_context_inspect(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"horizon_step": 0, "segments": [], "telemetry": {"kv_hit_rate": 0.0}}

    async def _rpc_context_fold(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"action": "HOLD", "seq_id": next(self._seq)}

    async def _rpc_context_pin(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "pinned": params.get("pinned")}

    async def _rpc_approval_resolve(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"accepted": True, "decision": params.get("decision")}

    async def _rpc_doctor_check(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"checks": [{"name": "python", "status": "ok", "detail": "3.15"}]}

    async def _rpc_remote_info(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"url": "http://127.0.0.1:8765", "attach": "tobi attach thr_001"}


_CLI_HOME_COUNTER = itertools.count()


@pytest.fixture(autouse=True)
def _isolate_cli_tobi_home(monkeypatch) -> Path:
    root = (
        Path(__file__).resolve().parents[3]
        / ".pytest_work"
        / f"cli_home_{os.getpid()}_{next(_CLI_HOME_COUNTER)}"
    )
    os.makedirs(root, exist_ok=True)
    monkeypatch.setenv("TOBI_HOME", str(root))
    return root


@pytest.fixture
def fake_kernel() -> FakeKernel:
    return FakeKernel()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
