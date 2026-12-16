"""stdio JSONL transport.

Each JSON-RPC message is one UTF-8 JSON object + ``\\n`` on stdin/stdout.
Diagnostics go strictly to stderr. Intended for ``tobi --stdio-rpc``, headless
CI, benchmarks, and the ACP adapter.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from . import jsonrpc

Handler = Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]]


class StdioTransport:
    """Line-delimited JSON-RPC 2.0 server over stdin/stdout (or custom streams)."""

    def __init__(
        self,
        handler: Handler,
        *,
        reader: asyncio.StreamReader | None = None,
        writer: Any = None,
    ) -> None:
        self.handler = handler
        self._reader = reader
        self._writer = writer
        self._write_lock = asyncio.Lock()

    def _out(self, line: str) -> None:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()

    async def send(self, env: dict[str, Any]) -> None:
        """Serialize and write a single JSON-RPC envelope line safely under lock."""
        line = jsonrpc.dumps(env)
        async with self._write_lock:
            if self._writer is not None:
                self._writer.write((line + "\n").encode("utf-8"))
                await self._writer.drain()
            else:
                self._out(line)

    async def send_notification(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Send a JSON-RPC 2.0 notification envelope."""
        await self.send(jsonrpc.notification(method, params))

    async def serve(self) -> None:
        """Read JSONL lines from stdin until EOF, dispatching each envelope."""
        loop = asyncio.get_running_loop()
        reader = self._reader
        while True:
            if reader is not None:
                raw = await reader.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
            else:
                line = await loop.run_in_executor(None, sys.stdin.readline)
                if not line:
                    break
                line = line.strip()
            if not line:
                continue
            await self._handle_line(line)

    async def _handle_line(self, line: str) -> None:
        try:
            env = jsonrpc.parse(line)
        except Exception as exc:  # noqa: BLE001
            from ..errors import PARSE_ERROR

            await self.send(jsonrpc.error(None, PARSE_ERROR, str(exc)))
            return
        req_id = env.get("id")
        try:
            result = await self.handler(env)
        except Exception as exc:  # noqa: BLE001
            if req_id is not None:
                await self.send(jsonrpc.error_from_exception(req_id, exc))
            return
        if req_id is not None and result is not None:
            await self.send(result)


__all__ = ["Handler", "StdioTransport"]
