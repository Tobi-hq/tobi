"""Lightweight MCP client bridge for plugin-declared ``mcp.json`` servers.

Connects Agent Plugins (v1.0 / v1.1) ``stdio`` and ``streamable-http`` MCP
servers without requiring extra third-party dependencies. All ``stdio``
subprocesses route through :mod:`tobi_harness.sandbox.subproc` with
``CREATE_NO_WINDOW`` and full process-tree cleanup on reload/shutdown.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..sandbox.process_tree import kill_process_tree
from ..sandbox.subproc import spawn_async
from ..tls import configure_tls
from ..tools.core import ToolResult
from ..tools.registry import ToolSpec
from .agent_plugins import (
    expand_plugin_placeholders,
    plugin_data_dir,
    resolve_command_executable,
    validate_and_resolve_cwd,
)

logger = logging.getLogger(__name__)

_MCP_PROTOCOL_VERSION = "2025-03-26"
_DEFAULT_CALL_TIMEOUT_S = 30.0
_DEFAULT_INIT_TIMEOUT_S = 15.0


def _sanitize_tool_segment(text: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9_-]+", "_", (text or "").strip()).strip("_")
    return clean or "tool"


def _format_mcp_tool_result(mcp_result: dict[str, Any], *, tool_name: str) -> ToolResult:
    is_error = bool(mcp_result.get("isError", False))
    content = mcp_result.get("content")
    parts: list[str] = []
    if isinstance(content, list):
        for blk in content:
            if isinstance(blk, dict):
                btype = blk.get("type")
                if btype == "text" and isinstance(blk.get("text"), str):
                    parts.append(blk["text"])
                elif btype == "resource" and isinstance(blk.get("resource"), dict):
                    res_text = blk["resource"].get("text")
                    if isinstance(res_text, str):
                        parts.append(res_text)
                else:
                    parts.append(json.dumps(blk, ensure_ascii=False))
            elif isinstance(blk, str):
                parts.append(blk)
    elif isinstance(content, str):
        parts.append(content)
    text = "\n".join(p for p in parts if p).strip()
    if not text:
        text = json.dumps(mcp_result, ensure_ascii=False)
    return ToolResult(
        ok=not is_error,
        output=text,
        error=text if is_error else None,
        exit_code=1 if is_error else 0,
        tool_name=tool_name,
    )


@dataclass
class _StdioMcpConnection:
    plugin_id: str
    server_name: str
    qualified_name: str
    command: str
    args: list[str]
    env: dict[str, str]
    cwd: str
    proc: asyncio.subprocess.Process | None = None
    tools: list[dict[str, Any]] = field(default_factory=list)
    connected: bool = False
    error: str | None = None
    _req_id: int = 0
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def start(self) -> None:
        async with self._lock:
            if self.proc is not None and self.proc.returncode is None:
                return
            self.proc = await spawn_async(
                [self.command, *self.args],
                cwd=self.cwd,
                env=self.env,
                stdin=asyncio.subprocess.PIPE,
            )
            try:
                await self._rpc_locked(
                    "initialize",
                    {
                        "protocolVersion": _MCP_PROTOCOL_VERSION,
                        "capabilities": {},
                        "clientInfo": {"name": "tobi-harness", "version": "1.0.0"},
                    },
                    timeout_s=_DEFAULT_INIT_TIMEOUT_S,
                )
                await self._notify_locked("notifications/initialized", {})
                tools_resp = await self._rpc_locked(
                    "tools/list", {}, timeout_s=_DEFAULT_INIT_TIMEOUT_S
                )
                raw_tools = tools_resp.get("tools") if isinstance(tools_resp, dict) else []
                self.tools = [t for t in raw_tools if isinstance(t, dict) and t.get("name")]
                self.connected = True
                self.error = None
            except Exception as exc:  # noqa: BLE001
                self.connected = False
                self.error = str(exc)
                await self._close_locked()
                raise

    async def _notify_locked(self, method: str, params: dict[str, Any]) -> None:
        if self.proc is None or self.proc.stdin is None:
            return
        line = json.dumps(
            {"jsonrpc": "2.0", "method": method, "params": params}, ensure_ascii=False
        )
        self.proc.stdin.write((line + "\n").encode("utf-8"))
        await self.proc.stdin.drain()

    async def _rpc_locked(
        self,
        method: str,
        params: dict[str, Any],
        *,
        timeout_s: float = _DEFAULT_CALL_TIMEOUT_S,
    ) -> dict[str, Any]:
        if self.proc is None or self.proc.stdin is None or self.proc.stdout is None:
            raise RuntimeError(f"MCP stdio server {self.qualified_name!r} is not running")
        self._req_id += 1
        rid = self._req_id
        req = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
        self.proc.stdin.write((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
        await self.proc.stdin.drain()

        async def _read_matching() -> dict[str, Any]:
            assert self.proc is not None and self.proc.stdout is not None
            while True:
                raw_line = await self.proc.stdout.readline()
                if not raw_line:
                    raise RuntimeError(f"MCP stdio server {self.qualified_name!r} closed stdout")
                text = raw_line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict) and msg.get("id") == rid:
                    if "error" in msg and msg["error"] is not None:
                        err = msg["error"]
                        emsg = err.get("message") if isinstance(err, dict) else str(err)
                        raise RuntimeError(f"MCP error ({method}): {emsg}")
                    res = msg.get("result")
                    return res if isinstance(res, dict) else {}

        return await asyncio.wait_for(_read_matching(), timeout=timeout_s)

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            if self.proc is None or self.proc.returncode is not None:
                raise RuntimeError(f"MCP stdio server {self.qualified_name!r} is disconnected")
            return await self._rpc_locked(
                "tools/call",
                {"name": tool_name, "arguments": arguments},
                timeout_s=_DEFAULT_CALL_TIMEOUT_S,
            )

    async def _close_locked(self) -> None:
        proc = self.proc
        self.proc = None
        self.connected = False
        if proc is not None:
            if proc.pid:
                await asyncio.to_thread(kill_process_tree, proc.pid)
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:  # noqa: BLE001
                pass

    async def aclose(self) -> None:
        async with self._lock:
            await self._close_locked()


@dataclass
class _HttpMcpConnection:
    plugin_id: str
    server_name: str
    qualified_name: str
    transport: str
    url: str
    headers: dict[str, str]
    session_id: str | None = None
    tools: list[dict[str, Any]] = field(default_factory=list)
    connected: bool = False
    error: str | None = None
    _req_id: int = 0

    def _post_sync(self, payload: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        configure_tls()
        hdrs = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": _MCP_PROTOCOL_VERSION,
            **self.headers,
        }
        if self.session_id:
            hdrs["Mcp-Session-Id"] = self.session_id
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.url, data=data, headers=hdrs, method="POST")
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310
            sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
            if sid:
                self.session_id = sid
            ctype = (resp.headers.get("Content-Type") or "").lower()
            raw = resp.read().decode("utf-8", errors="replace")
        if "text/event-stream" in ctype:
            for line in raw.splitlines():
                if line.startswith("data:"):
                    body = line[5:].strip()
                    if body:
                        try:
                            msg = json.loads(body)
                            if isinstance(msg, dict) and ("result" in msg or "error" in msg):
                                raw = body
                                break
                        except json.JSONDecodeError:
                            continue
        if not raw.strip():
            return {}
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and parsed.get("error") is not None:
            err = parsed["error"]
            emsg = err.get("message") if isinstance(err, dict) else str(err)
            raise RuntimeError(f"MCP HTTP error: {emsg}")
        res = parsed.get("result") if isinstance(parsed, dict) else None
        return res if isinstance(res, dict) else {}

    async def start(self) -> None:
        if self.transport == "sse":
            # Legacy SSE discovery requires a persistent GET stream; record as configured.
            self.connected = False
            self.error = "Legacy SSE MCP transport is listed but requires streamable-http for live tool calls"
            return
        try:
            self._req_id += 1
            await asyncio.to_thread(
                self._post_sync,
                {
                    "jsonrpc": "2.0",
                    "id": self._req_id,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": _MCP_PROTOCOL_VERSION,
                        "capabilities": {},
                        "clientInfo": {"name": "tobi-harness", "version": "1.0.0"},
                    },
                },
                _DEFAULT_INIT_TIMEOUT_S,
            )
            self._req_id += 1
            tools_resp = await asyncio.to_thread(
                self._post_sync,
                {"jsonrpc": "2.0", "id": self._req_id, "method": "tools/list", "params": {}},
                _DEFAULT_INIT_TIMEOUT_S,
            )
            raw_tools = tools_resp.get("tools") if isinstance(tools_resp, dict) else []
            self.tools = [t for t in raw_tools if isinstance(t, dict) and t.get("name")]
            self.connected = True
            self.error = None
        except Exception as exc:  # noqa: BLE001
            self.connected = False
            self.error = str(exc)
            raise

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self._req_id += 1
        return await asyncio.to_thread(
            self._post_sync,
            {
                "jsonrpc": "2.0",
                "id": self._req_id,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments},
            },
            _DEFAULT_CALL_TIMEOUT_S,
        )

    async def aclose(self) -> None:
        self.connected = False


class PluginMcpManager:
    """Manages MCP servers declared by enabled Agent Plugins (``mcp.json``)."""

    def __init__(self) -> None:
        self._connections: dict[str, _StdioMcpConnection | _HttpMcpConnection] = {}
        self._server_records: list[dict[str, Any]] = []

    async def aclose(self) -> None:
        conns = list(self._connections.values())
        self._connections.clear()
        self._server_records.clear()
        for conn in conns:
            try:
                await conn.aclose()
            except Exception:  # noqa: BLE001
                pass

    async def sync_from_plugins(
        self, plugin_entries: list[tuple[Any, Path]]
    ) -> list[dict[str, str]]:
        """Restart plugin-declared MCP servers from enabled ``(manifest, plugin_dir)`` pairs."""
        await self.aclose()
        errors: list[dict[str, str]] = []
        for manifest, plugin_dir in plugin_entries:
            mcp_map = getattr(manifest.capabilities, "mcp_servers", None)
            if not isinstance(mcp_map, dict) or not mcp_map:
                continue
            root = Path(plugin_dir).resolve()
            data_dir = plugin_data_dir(manifest.plugin_id)
            data_dir.mkdir(parents=True, exist_ok=True)
            short = manifest.plugin.short_name
            for sname, spec in mcp_map.items():
                qualified = f"{short}/{sname}"
                stype = getattr(spec, "type", None) or (
                    spec.get("type") if isinstance(spec, dict) else "stdio"
                )
                if stype == "stdio":
                    raw_cmd = getattr(spec, "command", None) or (
                        spec.get("command") if isinstance(spec, dict) else ""
                    )
                    raw_args = list(
                        getattr(spec, "args", None)
                        or (spec.get("args") if isinstance(spec, dict) else [])
                        or []
                    )
                    raw_env = dict(
                        getattr(spec, "env", None)
                        or (spec.get("env") if isinstance(spec, dict) else {})
                        or {}
                    )
                    raw_cwd = getattr(spec, "cwd", None) or (
                        spec.get("cwd") if isinstance(spec, dict) else None
                    )
                    exe = resolve_command_executable(str(raw_cmd), root)
                    args = [
                        expand_plugin_placeholders(str(a), plugin_root=root, data_dir=data_dir)
                        for a in raw_args
                    ]
                    env = dict(os.environ)
                    for ek, ev in raw_env.items():
                        env[str(ek)] = expand_plugin_placeholders(
                            str(ev), plugin_root=root, data_dir=data_dir
                        )
                    env["PLUGIN_ROOT"] = str(root)
                    env["PLUGIN_DATA"] = str(data_dir)
                    cwd = (
                        validate_and_resolve_cwd(
                            raw_cwd,
                            plugin_root=root,
                            data_dir=data_dir,
                            ctx=f"mcp.json[{sname!r}]",
                        )
                        if raw_cwd
                        else str(root)
                    )
                    conn: _StdioMcpConnection | _HttpMcpConnection = _StdioMcpConnection(
                        plugin_id=manifest.plugin_id,
                        server_name=sname,
                        qualified_name=qualified,
                        command=exe,
                        args=args,
                        env=env,
                        cwd=cwd,
                    )
                    rec: dict[str, Any] = {
                        "name": qualified,
                        "transport": "stdio",
                        "command": exe,
                        "args": args,
                        "env_keys": sorted(str(k) for k in raw_env.keys()),
                        "enabled": True,
                        "scope": "plugin",
                        "source": f"plugin:{manifest.plugin_id}",
                        "plugin_id": manifest.plugin_id,
                    }
                else:
                    url = str(
                        getattr(spec, "url", None)
                        or (spec.get("url") if isinstance(spec, dict) else "")
                    )
                    headers = dict(
                        getattr(spec, "headers", None)
                        or (spec.get("headers") if isinstance(spec, dict) else {})
                        or {}
                    )
                    conn = _HttpMcpConnection(
                        plugin_id=manifest.plugin_id,
                        server_name=sname,
                        qualified_name=qualified,
                        transport=str(stype),
                        url=url,
                        headers=headers,
                    )
                    rec = {
                        "name": qualified,
                        "transport": "http" if stype == "streamable-http" else str(stype),
                        "url": url,
                        "env_keys": [],
                        "enabled": True,
                        "scope": "plugin",
                        "source": f"plugin:{manifest.plugin_id}",
                        "plugin_id": manifest.plugin_id,
                    }

                try:
                    await conn.start()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Plugin MCP server %s failed to start: %s", qualified, exc)
                    errors.append(
                        {"plugin_id": manifest.plugin_id, "server": sname, "error": str(exc)}
                    )
                rec["connected"] = conn.connected
                rec["status"] = "connected" if conn.connected else "disconnected"
                if conn.error:
                    rec["error"] = conn.error
                self._connections[qualified] = conn
                self._server_records.append(rec)
        return errors

    def list_servers(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._server_records]

    def collect_tool_specs(self) -> list[ToolSpec]:
        """Return :class:`ToolSpec` entries for all connected plugin MCP servers."""
        specs: list[ToolSpec] = []
        used_names: set[str] = set()
        for qualified, conn in self._connections.items():
            if not conn.connected or not conn.tools:
                continue
            prefix = _sanitize_tool_segment(qualified)
            for t in conn.tools:
                raw_name = str(t.get("name") or "").strip()
                if not raw_name:
                    continue
                exposed = f"mcp_{prefix}_{_sanitize_tool_segment(raw_name)}"
                while exposed in used_names:
                    exposed += "_2"
                used_names.add(exposed)
                desc = str(t.get("description") or f"MCP tool {raw_name} ({qualified})")
                schema = (
                    t.get("inputSchema")
                    or t.get("input_schema")
                    or {
                        "type": "object",
                        "properties": {},
                    }
                )
                annotations = t.get("annotations") if isinstance(t.get("annotations"), dict) else {}
                read_only = bool(annotations.get("readOnlyHint", False))

                def _make_handler(
                    _conn: _StdioMcpConnection | _HttpMcpConnection = conn,
                    _remote: str = raw_name,
                    _exposed: str = exposed,
                ) -> Any:
                    async def _handler(**kwargs: Any) -> ToolResult:
                        try:
                            mcp_res = await _conn.call_tool(_remote, kwargs)
                            return _format_mcp_tool_result(mcp_res, tool_name=_exposed)
                        except Exception as exc:  # noqa: BLE001
                            return ToolResult(
                                ok=False,
                                output=str(exc),
                                error=str(exc),
                                exit_code=1,
                                tool_name=_exposed,
                            )

                    return _handler

                specs.append(
                    ToolSpec(
                        name=exposed,
                        description=desc,
                        input_schema=schema,
                        handler=_make_handler(),
                        source=f"mcp:{conn.plugin_id}:{conn.server_name}",
                        concurrency_safe=read_only,
                    )
                )
        return specs


__all__ = ["PluginMcpManager"]
