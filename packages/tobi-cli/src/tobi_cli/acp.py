"""``tobi acp`` — thin Agent Client Protocol (ACP) JSON-RPC 2.0 stdio adapter.

ARCHITECTURE invariant #9: ``tobi acp`` is a *thin adapter over the shared
``tobi-harness`` microkernel*. It never duplicates the agent loop, tool runtime,
or context compaction engine. Every ACP method is translated into native
``tobi-app-server`` RPCs (``thread.create`` / ``thread.attach`` / ``turn.start`` /
``turn.cancel`` / ``command.list`` / ``approval.resolve``) issued against the
*kernel*, and native ``thread.event`` notifications are translated back into ACP
``session/update`` notifications.

ACP <-> tobi-harness mapping (PROTOCOL.md section 9.1):

===========================  ==========================================
ACP method / notification    harness / app-server mapping
===========================  ==========================================
``initialize``               capability negotiation + ModelCapabilityProfile
``session/new``              ``thread.create``
``session/load``             ``thread.attach``
``session/prompt``           ``turn.start``
``session/cancel``           ``turn.cancel``
``session/update``           ``item.started`` / ``item.delta`` / ``item.completed``
``session/request_permission``  ``PendingApproval`` (``approval.requested`` /
                             ``approval.resolve``)
``available_commands_update``  ``command.list`` / ``command.execute``
===========================  ==========================================

Host ``fs/*`` and ``terminal/*`` capabilities advertised by the ADE during
``initialize`` are recorded as a *capability profile*; tool adapters that would
delegate to the host are registered only when the corresponding capability is
present, and every omitted capability (or batch op such as ``grep`` / ``glob`` /
``archive.get``) falls back transparently to the pure-Python core tools.
"""

from __future__ import annotations

import asyncio
import inspect
import itertools
import json
import sys
from collections.abc import Awaitable, Callable
from typing import Any, TextIO

PROTOCOL_VERSION = 1  # ACP protocol version this adapter speaks

# ---------------------------------------------------------------------------
# Host capabilities (fs/*, terminal/*) advertised by the ADE at initialize
# ---------------------------------------------------------------------------

FS_READ = "fs/read_text_file"
FS_WRITE = "fs/write_text_file"
TERMINAL = "terminal/*"
TERMINAL_CREATE = "terminal/create"
TERMINAL_OUTPUT = "terminal/output"
TERMINAL_RELEASE = "terminal/release"
TERMINAL_WAIT = "terminal/wait_for_exit"
TERMINAL_KILL = "terminal/kill"


class HostCapabilities:
    """Capability profile negotiated from an ACP ``initialize`` request."""

    def __init__(self) -> None:
        self.fs_read_text_file = False
        self.fs_write_text_file = False
        self.terminal = False
        self.raw: dict[str, Any] = {}

    @classmethod
    def from_initialize(cls, params: dict[str, Any]) -> HostCapabilities:
        caps = cls()
        client_caps = params.get("clientCapabilities") or params.get("capabilities") or {}
        caps.raw = client_caps
        fs = client_caps.get("fs") or {}
        if isinstance(fs, dict):
            caps.fs_read_text_file = bool(fs.get("readTextFile") or fs.get("read_text_file"))
            caps.fs_write_text_file = bool(fs.get("writeTextFile") or fs.get("write_text_file"))
        elif fs is True:
            caps.fs_read_text_file = caps.fs_write_text_file = True
        term = client_caps.get("terminal")
        caps.terminal = bool(term)
        return caps

    def supports(self, capability: str) -> bool:
        if capability == FS_READ:
            return self.fs_read_text_file
        if capability == FS_WRITE:
            return self.fs_write_text_file
        if capability in (
            TERMINAL,
            TERMINAL_CREATE,
            TERMINAL_OUTPUT,
            TERMINAL_RELEASE,
            TERMINAL_WAIT,
            TERMINAL_KILL,
        ):
            return self.terminal
        return False

    def as_dict(self) -> dict[str, Any]:
        return {
            "fs_read_text_file": self.fs_read_text_file,
            "fs_write_text_file": self.fs_write_text_file,
            "terminal": self.terminal,
        }


# ---------------------------------------------------------------------------
# Low-level JSON-RPC stdio framing (reused by both client and server roles)
# ---------------------------------------------------------------------------


class _StdioChannel:
    """Bidirectional newline-delimited JSON-RPC 2.0 over two text streams."""

    def __init__(self, reader: TextIO, writer: TextIO) -> None:
        self._reader = reader
        self._writer = writer
        self._write_lock = asyncio.Lock()

    async def read(self) -> dict[str, Any] | None:
        loop = asyncio.get_running_loop()
        while True:
            line = await loop.run_in_executor(None, self._reader.readline)
            if not line:
                return None
            line = line.strip()
            if line:
                return json.loads(line)

    async def write(self, message: dict[str, Any]) -> None:
        data = json.dumps(message, separators=(",", ":"), ensure_ascii=False) + "\n"
        async with self._write_lock:
            self._writer.write(data)
            self._writer.flush()

    async def write_many(self, messages: list[dict[str, Any]]) -> None:
        if not messages:
            return
        data = "".join(
            json.dumps(m, separators=(",", ":"), ensure_ascii=False) + "\n" for m in messages
        )
        async with self._write_lock:
            self._writer.write(data)
            self._writer.flush()


# ---------------------------------------------------------------------------
# ACP Adapter
# ---------------------------------------------------------------------------


class AcpAdapter:
    """Thin ACP stdio adapter over a ``tobi-harness`` kernel.

    ``kernel`` is the shared microkernel exposing async
    ``handle_rpc(method, params) -> Any`` (the same object the native
    ``tobi-app-server`` and in-process CLI use). No agent-loop logic lives here.
    """

    def __init__(
        self,
        kernel: Any,
        *,
        reader: TextIO | None = None,
        writer: TextIO | None = None,
        client_capability_requester: Callable[[str, dict[str, Any]], Awaitable[Any]] | None = None,
    ) -> None:
        self._kernel = kernel
        self._channel = _StdioChannel(reader or sys.stdin, writer or sys.stdout)
        self._ids = itertools.count(1)
        self._caps = HostCapabilities()
        self._sessions: dict[str, str] = {}  # acp_session_id -> thread_id
        self._thread_to_session: dict[str, str] = {}
        self._active_turn: dict[str, str] = {}  # acp_session_id -> turn_id
        self._pending_approvals: dict[str, dict[str, Any]] = {}  # thread_id -> approval
        self._pending_permission_requests: dict[
            int | str, tuple[str, str, str | None, asyncio.Future[dict[str, Any]]]
        ] = {}
        self._event_task: asyncio.Task[None] | None = None
        self._outbound_events: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._writer_task: asyncio.Task[None] | None = None
        self._initialized = False
        self._client_capability_requester = client_capability_requester

    # -- kernel RPC helper --------------------------------------------------

    async def _rpc(self, method: str, params: dict[str, Any] | None = None) -> Any:
        handler = getattr(self._kernel, "handle_rpc", None)
        if handler is None:
            raise RuntimeError("ACP kernel missing handle_rpc")
        try:
            result = handler(method, params or {})
        except TypeError:
            result = handler({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
        if inspect.isawaitable(result):
            result = await result
        if isinstance(result, dict) and "error" in result and result["error"]:
            err = result["error"]
            raise RuntimeError(f"[{err.get('code')}] {err.get('message')}")
        if (
            isinstance(result, dict)
            and "result" in result
            and set(result) <= {"jsonrpc", "id", "result", "error"}
        ):
            return result["result"]
        return result

    # -- main loop ----------------------------------------------------------

    async def run(self) -> int:
        try:
            while True:
                msg = await self._channel.read()
                if msg is None:
                    break
                if "method" in msg:
                    await self._handle_incoming(msg)
                elif "id" in msg and ("result" in msg or "error" in msg):
                    await self._handle_response(msg)
            return 0
        finally:
            for _rid, (_sid, _tid, _aid, fut) in list(self._pending_permission_requests.items()):
                if not fut.done():
                    fut.cancel()
            self._pending_permission_requests.clear()
            if self._writer_task is not None and not self._writer_task.done():
                self._writer_task.cancel()
                try:
                    await self._writer_task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
                self._writer_task = None

    def _subscribe_thread(self, thread_id: str) -> None:
        """Subscribe to live events for ``thread_id`` on the shared kernel."""
        subscribe = getattr(self._kernel, "subscribe", None)
        if callable(subscribe):
            try:
                subscribe(thread_id, self._on_kernel_event)
            except TypeError:
                pass

    async def _handle_incoming(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        rid = msg.get("id")
        is_request = rid is not None
        try:
            result = await self._dispatch(method, params)
            if is_request:
                await self._channel.write({"jsonrpc": "2.0", "id": rid, "result": result})
        except Exception as exc:  # noqa: BLE001 - map to JSON-RPC error
            if is_request:
                await self._channel.write(
                    {"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": str(exc)}}
                )

    async def _dispatch(self, method: str, params: dict[str, Any]) -> Any:
        if method == "initialize":
            return await self._on_initialize(params)
        if method == "session/new":
            return await self._on_session_new(params)
        if method == "session/load":
            return await self._on_session_load(params)
        if method == "session/prompt":
            return await self._on_session_prompt(params)
        if method == "session/cancel":
            return await self._on_session_cancel(params)
        if method == "session/set_mode":
            return await self._on_session_set_mode(params)
        if method in (
            "session/set_model",
            "session/update",
            "session/request_permission",
        ):
            # session/update & request_permission are normally server->client;
            # accept them gracefully for symmetric tooling.
            return {"ok": True}
        # Unknown ACP method.
        raise ValueError(f"method not found: {method}")

    # -- handlers -----------------------------------------------------------

    async def _on_initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        self._caps = HostCapabilities.from_initialize(params)
        self._initialized = True
        # Capability-gated host fs/terminal delegation profile. Pure-Python core
        # tools remain the fallback for any omitted capability.
        host_fs = {
            "read_text_file": self._caps.fs_read_text_file,
            "write_text_file": self._caps.fs_write_text_file,
        }
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "agentCapabilities": {
                "promptCapabilities": {"image": False, "audio": False, "embeddedContext": True},
                "mcpCapabilities": {"http": False, "sse": False},
                "loadSession": True,
            },
            "agentInfo": {"name": "Tobi", "version": _tobi_version()},
            "hostDelegation": {
                "fs": host_fs,
                "terminal": self._caps.terminal,
                "fallback": ["read_file", "apply_patch", "grep", "glob", "archive"],
            },
        }

    async def _on_session_new(self, params: dict[str, Any]) -> dict[str, Any]:
        self._require_initialized()
        workspace_root = (
            params.get("cwd") or params.get("workspace_root") or params.get("workspaceRoot") or "."
        )
        create_params: dict[str, Any] = {
            "workspace_root": workspace_root,
            "title": params.get("title"),
        }
        # Map sandbox/approval if the ADE supplied a mode.
        mode = params.get("mode")
        if isinstance(mode, dict):
            if mode.get("sandbox_policy"):
                create_params["sandbox_policy"] = mode["sandbox_policy"]
            if mode.get("approval_policy"):
                create_params["approval_policy"] = mode["approval_policy"]
        result = await self._rpc("thread.create", create_params)
        thread_id = _pick(result, "thread_id", "threadId", "id")
        acp_session_id = params.get("sessionId") or f"sess_{thread_id}"
        self._sessions[acp_session_id] = thread_id
        self._thread_to_session[thread_id] = acp_session_id
        self._subscribe_thread(thread_id)
        await self._emit_available_commands(acp_session_id, thread_id)
        return {"sessionId": acp_session_id, "threadId": thread_id}

    async def _on_session_load(self, params: dict[str, Any]) -> dict[str, Any]:
        self._require_initialized()
        acp_session_id = params.get("sessionId") or params.get("session_id")
        thread_id = params.get("threadId") or params.get("thread_id")
        if not thread_id and acp_session_id:
            thread_id = acp_session_id  # session id may already be the thread id
        if not thread_id:
            raise ValueError("session/load requires sessionId or threadId")
        snapshot = await self._rpc("thread.attach", {"thread_id": thread_id, "since_seq": 0})
        self._sessions[acp_session_id or thread_id] = thread_id
        self._thread_to_session[thread_id] = acp_session_id or thread_id
        self._subscribe_thread(thread_id)
        await self._emit_available_commands(acp_session_id or thread_id, thread_id)
        return {
            "sessionId": acp_session_id or thread_id,
            "threadId": thread_id,
            "snapshot": snapshot,
        }

    async def _on_session_prompt(self, params: dict[str, Any]) -> dict[str, Any]:
        self._require_initialized()
        acp_session_id = params.get("sessionId") or params.get("session_id")
        thread_id = self._sessions.get(acp_session_id) if acp_session_id else None
        if thread_id is None:
            raise ValueError(f"unknown session: {acp_session_id}")
        prompt = _extract_prompt(params)
        result = await self._rpc("turn.start", {"thread_id": thread_id, "prompt": prompt})
        turn_id = _pick(result, "turn_id", "turnId")
        if turn_id and acp_session_id:
            self._active_turn[acp_session_id] = turn_id
        return {"turnId": turn_id, "threadId": thread_id}

    async def _on_session_cancel(self, params: dict[str, Any]) -> dict[str, Any]:
        acp_session_id = params.get("sessionId") or params.get("session_id")
        thread_id = self._sessions.get(acp_session_id) if acp_session_id else None
        if thread_id is None:
            return {"ok": False}
        turn_id = self._active_turn.get(acp_session_id or "")
        cancel_params: dict[str, Any] = {"thread_id": thread_id}
        if turn_id:
            cancel_params["turn_id"] = turn_id
        await self._rpc("turn.cancel", cancel_params)
        return {"ok": True}

    async def _on_session_set_mode(self, params: dict[str, Any]) -> dict[str, Any]:
        self._require_initialized()
        acp_session_id = params.get("sessionId") or params.get("session_id")
        thread_id = self._sessions.get(acp_session_id) if acp_session_id else None
        if thread_id is None:
            raise ValueError(f"unknown session: {acp_session_id}")
        raw_mode = (
            params["modeId"]
            if "modeId" in params
            else (params["mode_id"] if "mode_id" in params else params.get("mode"))
        )
        cfg = _map_acp_mode_to_thread_config(raw_mode)
        await self._rpc("thread.configure", {"thread_id": thread_id, **cfg})
        return {"ok": True, "sessionId": acp_session_id, "threadId": thread_id, **cfg}

    async def _handle_response(self, msg: dict[str, Any]) -> None:
        """Handle an incoming JSON-RPC response to an outgoing adapter request."""
        rid = msg.get("id")
        if rid is None:
            return
        pending = self._pending_permission_requests.pop(rid, None)
        if pending is None:
            return
        _acp_session_id, thread_id, approval_id, fut = pending
        if not fut.done():
            fut.set_result(msg)
        last = getattr(self, "_last_permission_request", None)
        if last is not None and last[0] == rid:
            self._last_permission_request = None
        self._pending_approvals.pop(thread_id, None)
        if approval_id is not None:
            decision = _extract_permission_decision(msg)
            await self._rpc(
                "approval.resolve",
                {
                    "thread_id": thread_id,
                    "approval_id": approval_id,
                    "decision": decision,
                },
            )

    # -- kernel event -> ACP session/update --------------------------------

    def _on_kernel_event(self, envelope: dict[str, Any]) -> None:
        """Translate a native ``thread.event`` notification into ACP updates.

        Runs synchronously from the kernel's emitter; queues events for a single
        ordered writer task to preserve FIFO ordering and coalesce flushes.
        """
        self._outbound_events.put_nowait(envelope)
        try:
            if self._writer_task is None or self._writer_task.done():
                self._writer_task = asyncio.get_running_loop().create_task(
                    self._event_writer_loop()
                )
        except RuntimeError:
            pass

    async def _write_update_batch(self, batch: list[dict[str, Any]]) -> None:
        if not batch:
            return
        if isinstance(self._channel, _StdioChannel) and "write" not in self._channel.__dict__:
            await self._channel.write_many(batch)
        else:
            for msg in batch:
                await self._channel.write(msg)

    async def _event_writer_loop(self) -> None:
        while True:
            first = await self._outbound_events.get()
            pending = [first]
            while not self._outbound_events.empty():
                pending.append(self._outbound_events.get_nowait())

            batch: list[dict[str, Any]] = []
            for envelope in pending:
                params = envelope.get("params", envelope)
                thread_id = params.get("thread_id") or params.get("threadId")
                event = params.get("event") or params.get("method")
                payload = params.get("payload") or {}
                acp_session_id = self._thread_to_session.get(thread_id) if thread_id else None
                if acp_session_id is None:
                    continue

                if event == "approval.requested" or payload.get("kind") == "approval_request":
                    if batch:
                        await self._write_update_batch(batch)
                        batch.clear()
                    await self._emit_request_permission(acp_session_id, thread_id, payload)
                    continue

                update = _map_item_to_acp_update(event, payload)
                if update is not None:
                    batch.append(
                        {
                            "jsonrpc": "2.0",
                            "method": "session/update",
                            "params": {
                                "sessionId": acp_session_id,
                                "update": update,
                            },
                        }
                    )
            if batch:
                await self._write_update_batch(batch)

    async def _translate_and_emit(self, envelope: dict[str, Any]) -> None:
        params = envelope.get("params", envelope)
        thread_id = params.get("thread_id") or params.get("threadId")
        event = params.get("event") or params.get("method")
        payload = params.get("payload") or {}
        acp_session_id = self._thread_to_session.get(thread_id) if thread_id else None
        if acp_session_id is None:
            return

        if event == "approval.requested" or payload.get("kind") == "approval_request":
            await self._emit_request_permission(acp_session_id, thread_id, payload)
            return

        update = _map_item_to_acp_update(event, payload)
        if update is not None:
            await self._channel.write(
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "sessionId": acp_session_id,
                        "update": update,
                    },
                }
            )

    async def _emit_request_permission(
        self, acp_session_id: str, thread_id: str, payload: dict[str, Any]
    ) -> None:
        approval = payload.get("approval", payload)
        approval_id = approval.get("approval_id") or approval.get("approvalId")
        self._pending_approvals[thread_id] = approval
        rid = next(self._ids)
        request = {
            "jsonrpc": "2.0",
            "id": rid,
            "method": "session/request_permission",
            "params": {
                "sessionId": acp_session_id,
                "toolCall": {
                    "title": approval.get("tool_name", "tool"),
                    "content": approval.get("command_preview") or approval.get("reason", ""),
                },
                "options": [
                    {"optionId": "allow_once", "name": "Allow once", "kind": "allow_once"},
                    {"optionId": "allow_thread", "name": "Always allow", "kind": "allow_thread"},
                    {"optionId": "deny", "name": "Deny", "kind": "deny"},
                ],
            },
        }
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending_permission_requests[rid] = (acp_session_id, thread_id, approval_id, fut)
        self._last_permission_request = (rid, acp_session_id, thread_id, approval_id)
        await self._channel.write(request)

    async def resolve_permission(self, decision: str) -> dict[str, Any]:
        """Resolve the most recent permission request (maps to approval.resolve)."""
        req = getattr(self, "_last_permission_request", None)
        if req is None:
            return {"accepted": False, "reason": "no pending permission"}
        rid, _acp_session_id, thread_id, approval_id = req
        pending = self._pending_permission_requests.pop(rid, None)
        if pending is not None and not pending[3].done():
            pending[3].set_result({"result": {"decision": decision}})
        result = await self._rpc(
            "approval.resolve",
            {"thread_id": thread_id, "approval_id": approval_id, "decision": decision},
        )
        self._last_permission_request = None
        self._pending_approvals.pop(thread_id, None)
        return result

    async def _emit_available_commands(self, acp_session_id: str, thread_id: str) -> None:
        try:
            listed = await self._rpc("command.list", {"thread_id": thread_id})
        except Exception:  # noqa: BLE001 - command list is best-effort
            listed = []
        commands = (
            listed
            if isinstance(listed, list)
            else (listed.get("commands", []) if isinstance(listed, dict) else [])
        )
        mapped = []
        for c in commands:
            if not isinstance(c, dict):
                continue
            mapped.append(
                {
                    "name": str(c.get("name", "")).lstrip("/"),
                    "description": c.get("description", ""),
                    "input": c.get("args_schema"),
                }
            )
        await self._channel.write(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": acp_session_id,
                    "update": {
                        "sessionUpdate": "available_commands_update",
                        "availableCommands": mapped,
                    },
                },
            }
        )

    def _require_initialized(self) -> None:
        if not self._initialized:
            raise RuntimeError("initialize must be called before session operations")


# ---------------------------------------------------------------------------
# Translation helpers
# ---------------------------------------------------------------------------


def _map_item_to_acp_update(event: str | None, payload: dict[str, Any]) -> dict[str, Any] | None:
    """Map a native ``item.*`` event payload to an ACP ``session/update`` body."""
    kind = payload.get("kind")
    status = payload.get("status")
    if kind == "assistant_message":
        delta = payload.get("delta") or {}
        text = delta.get("text") or payload.get("text") or ""
        if not text:
            return None
        return {
            "sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": text},
        }
    if kind == "tool_call":
        return {
            "sessionUpdate": "tool_call",
            "toolCallId": payload.get("item_id") or payload.get("tool_call_id"),
            "title": payload.get("tool_name") or payload.get("name") or "tool",
            "status": _tool_status(status),
            "rawInput": payload.get("arguments"),
            "rawOutput": payload.get("result"),
        }
    if kind == "folded_segment":
        # Graceful degradation: attach compacted segment summary under _meta.
        seg = payload.get("segment", {})
        return {
            "sessionUpdate": "agent_message_chunk",
            "content": {
                "type": "text",
                "text": f"[Compacted: {seg.get('goal', '')} · {len(seg.get('archived_steps', []))} steps]",
            },
            "_meta": {"tobi": {"folded_segment": seg}},
        }
    if kind == "telemetry":
        return {
            "sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": ""},
            "_meta": {"tobi": {"telemetry": payload.get("telemetry", payload)}},
        }
    if kind == "error":
        return {
            "sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": f"error: {payload.get('message', payload)}"},
            "_meta": {"tobi": {"error": payload}},
        }
    return None


def _tool_status(status: str | None) -> str:
    return {
        "started": "in_progress",
        "delta": "in_progress",
        "completed": "completed",
    }.get(status or "", "pending")


def _extract_prompt(params: dict[str, Any]) -> str:
    prompt = params.get("prompt")
    if isinstance(prompt, str):
        return prompt
    if isinstance(prompt, list):
        parts = []
        for block in prompt:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    parts.append(block.get("text", ""))
                elif "text" in block:
                    parts.append(str(block["text"]))
            else:
                parts.append(str(block))
        return "\n".join(p for p in parts if p)
    return ""


def _pick(obj: Any, *keys: str) -> Any:
    if isinstance(obj, dict):
        for k in keys:
            if k in obj:
                return obj[k]
    return None


_VALID_SANDBOX_POLICIES = frozenset({"read-only", "workspace-write", "danger-full-access"})
_VALID_APPROVAL_POLICIES = frozenset({"always-ask", "on-request", "never"})

_ACP_MODE_PRESETS: dict[str, dict[str, Any]] = {
    "read-only": {
        "sandbox_policy": "read-only",
        "approval_policy": "always-ask",
        "plan_mode": False,
    },
    "readonly": {
        "sandbox_policy": "read-only",
        "approval_policy": "always-ask",
        "plan_mode": False,
    },
    "read_only": {
        "sandbox_policy": "read-only",
        "approval_policy": "always-ask",
        "plan_mode": False,
    },
    "ask": {
        "sandbox_policy": "read-only",
        "approval_policy": "always-ask",
        "plan_mode": False,
    },
    "plan": {
        "sandbox_policy": "read-only",
        "approval_policy": "always-ask",
        "plan_mode": True,
    },
    "plan-mode": {
        "sandbox_policy": "read-only",
        "approval_policy": "always-ask",
        "plan_mode": True,
    },
    "plan_mode": {
        "sandbox_policy": "read-only",
        "approval_policy": "always-ask",
        "plan_mode": True,
    },
    "architect": {
        "sandbox_policy": "read-only",
        "approval_policy": "always-ask",
        "plan_mode": True,
    },
    "auto": {
        "sandbox_policy": "workspace-write",
        "approval_policy": "on-request",
        "plan_mode": False,
    },
    "sandbox": {
        "sandbox_policy": "workspace-write",
        "approval_policy": "on-request",
        "plan_mode": False,
    },
    "sandbox-auto": {
        "sandbox_policy": "workspace-write",
        "approval_policy": "on-request",
        "plan_mode": False,
    },
    "workspace-write": {
        "sandbox_policy": "workspace-write",
        "approval_policy": "on-request",
        "plan_mode": False,
    },
    "code": {
        "sandbox_policy": "workspace-write",
        "approval_policy": "on-request",
        "plan_mode": False,
    },
    "default": {
        "sandbox_policy": "workspace-write",
        "approval_policy": "on-request",
        "plan_mode": False,
    },
    "full": {
        "sandbox_policy": "danger-full-access",
        "approval_policy": "never",
        "plan_mode": False,
    },
    "full-access": {
        "sandbox_policy": "danger-full-access",
        "approval_policy": "never",
        "plan_mode": False,
    },
    "danger-full-access": {
        "sandbox_policy": "danger-full-access",
        "approval_policy": "never",
        "plan_mode": False,
    },
    "bypass": {
        "sandbox_policy": "danger-full-access",
        "approval_policy": "never",
        "plan_mode": False,
    },
    "always-ask": {"approval_policy": "always-ask"},
    "on-request": {"approval_policy": "on-request"},
    "never": {"approval_policy": "never"},
}


def _map_acp_mode_to_thread_config(raw_mode: Any) -> dict[str, Any]:
    """Translate an ACP ``session/set_mode`` argument into ``thread.configure`` fields."""
    if isinstance(raw_mode, str):
        key = raw_mode.strip().lower()
        preset = _ACP_MODE_PRESETS.get(key)
        if preset is None:
            raise ValueError(f"unknown mode: {raw_mode!r}")
        return dict(preset)
    if isinstance(raw_mode, dict):
        cfg: dict[str, Any] = {}
        if "sandbox_policy" in raw_mode and raw_mode["sandbox_policy"] is not None:
            sp = str(raw_mode["sandbox_policy"]).strip()
            if sp not in _VALID_SANDBOX_POLICIES:
                raise ValueError(f"unknown sandbox_policy: {sp!r}")
            cfg["sandbox_policy"] = sp
        if "approval_policy" in raw_mode and raw_mode["approval_policy"] is not None:
            ap = str(raw_mode["approval_policy"]).strip()
            if ap not in _VALID_APPROVAL_POLICIES:
                raise ValueError(f"unknown approval_policy: {ap!r}")
            cfg["approval_policy"] = ap
        if "plan_mode" in raw_mode and raw_mode["plan_mode"] is not None:
            cfg["plan_mode"] = bool(raw_mode["plan_mode"])
        if not cfg:
            raise ValueError("session/set_mode requires a non-empty mode")
        return cfg
    raise ValueError(f"unknown mode: {raw_mode!r}")


def _extract_permission_decision(msg: dict[str, Any]) -> str:
    """Extract a canonical ``approval.resolve`` decision from an ACP permission response."""
    if msg.get("error") is not None:
        return "deny"
    result = msg.get("result")
    raw: Any = None
    if isinstance(result, str):
        raw = result
    elif isinstance(result, dict):
        outcome = result.get("outcome")
        if isinstance(outcome, dict):
            if outcome.get("outcome") == "cancelled":
                return "deny"
            raw = outcome.get("optionId") or outcome.get("option_id") or outcome.get("decision")
        elif isinstance(outcome, str):
            raw = outcome
        if raw is None:
            raw = result.get("optionId") or result.get("option_id") or result.get("decision")
    if not isinstance(raw, str):
        return "deny"
    norm = raw.strip().lower()
    if norm in ("allow_once", "allow"):
        return "allow_once"
    if norm in ("allow_thread", "allow_always"):
        return "allow_thread"
    if norm == "allow_prefix":
        return "allow_prefix"
    return "deny"


def _tobi_version() -> str:
    try:
        from . import __version__

        return __version__
    except Exception:  # noqa: BLE001
        return "0.1.0"


# ---------------------------------------------------------------------------
# Entry point used by `tobi acp`
# ---------------------------------------------------------------------------


def build_local_kernel() -> Any:  # pragma: no cover - depends on harness
    """Build the shared harness kernel for standalone ``tobi acp``.

    Reuses ``tobi_harness.kernel.ServerKernel`` (the same microkernel the native
    ``tobi-app-server`` uses). Raises a clear error if the harness is missing.
    """
    try:
        from tobi_harness.kernel import ServerKernel
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            "tobi-harness not available; cannot start ACP adapter standalone"
        ) from exc

    # Prefer the app_server bootstrap factory when importable.
    try:
        from tobi_harness.app_server import __main__ as app_main  # type: ignore

        factory = getattr(app_main, "build_kernel", None)
        if callable(factory):
            return factory()
    except Exception:  # noqa: BLE001 - fall through to direct construction
        pass
    return ServerKernel()


async def run_acp(kernel: Any | None = None) -> int:
    """Run the ACP JSON-RPC 2.0 stdio adapter over ``kernel`` (or a local kernel)."""
    if kernel is None:
        kernel = build_local_kernel()
    adapter = AcpAdapter(kernel)
    return await adapter.run()
