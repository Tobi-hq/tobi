"""Capability-gated async client for plugin -> ``tobi-app-server`` calls.

Plugins interact with the host solely through :class:`HostClient` (streaming
chunks, reactive UI updates, structured logs, and permission-checked
``host.thread.read``) — never holding direct ``ServerKernel`` references.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Literal

from .ui import PluginUiTree

SenderFn = Callable[[str, dict[str, Any]], Awaitable[None]]
RequesterFn = Callable[[str, dict[str, Any]], Awaitable[Any]]


class HostClient:
    """Narrow async bridge handed to Stable Tier plugin handlers via ``ctx.host``."""

    def __init__(
        self,
        plugin_id: str,
        *,
        send_notification: SenderFn | None = None,
        send_request: RequesterFn | None = None,
        permissions: dict[str, Any] | None = None,
    ) -> None:
        self.plugin_id = plugin_id
        self._send_notification = send_notification
        self._send_request = send_request
        self._permissions = dict(permissions or {})

    async def emit_stream_chunk(
        self,
        chunk: str,
        *,
        stream: Literal["stdout", "stderr", "progress"] = "stdout",
        call_id: str | None = None,
        exec_id: str | None = None,
        thread_id: str | None = None,
    ) -> None:
        """Emit a streaming output chunk (`stream.chunk`) to the host."""
        if self._send_notification is None:
            return
        payload: dict[str, Any] = {
            "plugin_id": self.plugin_id,
            "stream": stream,
            "chunk": chunk,
        }
        if call_id is not None:
            payload["call_id"] = call_id
        if exec_id is not None:
            payload["exec_id"] = exec_id
        if thread_id is not None:
            payload["thread_id"] = thread_id
        await self._send_notification("stream.chunk", payload)

    async def notify_ui_updated(
        self,
        view_id: str,
        tree: PluginUiTree | dict[str, Any],
        *,
        thread_id: str | None = None,
    ) -> None:
        """Push a reactive ``PluginUiTree`` refresh (``ui.updated``) to clients."""
        if self._send_notification is None:
            return
        tree_dict = tree.model_dump() if isinstance(tree, PluginUiTree) else dict(tree)
        payload: dict[str, Any] = {
            "plugin_id": self.plugin_id,
            "view_id": view_id,
            "tree": tree_dict,
        }
        if thread_id is not None:
            payload["thread_id"] = thread_id
        await self._send_notification("ui.updated", payload)

    async def log(
        self,
        message: str,
        *,
        level: Literal["debug", "info", "warning", "error"] = "info",
        **fields: Any,
    ) -> None:
        """Emit a structured diagnostic log entry (``log.emit``)."""
        if self._send_notification is None:
            return
        await self._send_notification(
            "log.emit",
            {
                "plugin_id": self.plugin_id,
                "level": level,
                "message": message,
                "fields": fields,
            },
        )

    async def emit_trigger(
        self,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        dedup_key: str | None = None,
        workspace_root: str | None = None,
    ) -> None:
        """Emit an automation trigger event (``automation.trigger_event``) to the host."""
        if self._send_notification is None:
            return
        msg: dict[str, Any] = {
            "plugin_id": self.plugin_id,
            "event_type": event_type,
            "payload": dict(payload or {}),
        }
        if dedup_key is not None:
            msg["dedup_key"] = dedup_key
        if workspace_root is not None:
            msg["workspace_root"] = workspace_root
        await self._send_notification("automation.trigger_event", msg)

    async def notify_sandbox_sync_updated(
        self,
        status: Any,
        *,
        session_id: str | None = None,
        thread_id: str | None = None,
    ) -> None:
        """Push a real-time sandbox file sync status update (``sandbox.sync.updated``)."""
        if self._send_notification is None:
            return
        status_dict = status.model_dump() if hasattr(status, "model_dump") else dict(status or {})
        payload: dict[str, Any] = {
            "plugin_id": self.plugin_id,
            "status": status_dict,
        }
        if session_id is not None:
            payload["session_id"] = session_id
        elif status_dict.get("session_id"):
            payload["session_id"] = status_dict["session_id"]
        if thread_id is not None:
            payload["thread_id"] = thread_id
        elif status_dict.get("thread_id"):
            payload["thread_id"] = status_dict["thread_id"]
        await self._send_notification("sandbox.sync.updated", payload)

    async def notify_sandbox_pty_output(
        self,
        pty_id: str,
        data: str,
        *,
        session_id: str | None = None,
    ) -> None:
        """Push interactive PTY output bytes/text (``sandbox.pty.output``) to the host."""
        if self._send_notification is None:
            return
        payload: dict[str, Any] = {
            "plugin_id": self.plugin_id,
            "pty_id": pty_id,
            "data": data,
        }
        if session_id is not None:
            payload["session_id"] = session_id
        await self._send_notification("sandbox.pty.output", payload)

    async def notify_sandbox_pty_exit(
        self,
        pty_id: str,
        exit_code: int = 0,
        *,
        session_id: str | None = None,
    ) -> None:
        """Push interactive PTY termination (``sandbox.pty.exit``) to the host."""
        if self._send_notification is None:
            return
        payload: dict[str, Any] = {
            "plugin_id": self.plugin_id,
            "pty_id": pty_id,
            "exit_code": int(exit_code),
        }
        if session_id is not None:
            payload["session_id"] = session_id
        await self._send_notification("sandbox.pty.exit", payload)

    async def read_thread(self, thread_id: str) -> dict[str, Any]:
        """Request permission-gated thread metadata (``host.thread.read``)."""
        if not self._permissions.get("rpc_read_thread"):
            raise PermissionError(f"Plugin {self.plugin_id!r} lacks permission 'rpc_read_thread'")
        if self._send_request is None:
            raise RuntimeError("HostClient has no active reverse-RPC transport")
        res = await self._send_request(
            "host.thread.read",
            {"plugin_id": self.plugin_id, "thread_id": thread_id},
        )
        return dict(res or {})


__all__ = ["HostClient", "SenderFn", "RequesterFn"]
