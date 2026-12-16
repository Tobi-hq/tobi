"""JSON-RPC 2.0 envelope construction and parsing.

Covers request / notification / success-response / error-response envelopes on
both directions (client->server RPCs and server->client notifications).
"""

from __future__ import annotations

import itertools
import json
from typing import Any

from ..errors import INVALID_REQUEST, PARSE_ERROR, RpcError

_id_counter = itertools.count(1)


def next_id() -> int:
    """Return the next monotonically increasing JSON-RPC request id."""
    return next(_id_counter)


def request(method: str, params: dict[str, Any] | None = None, id: Any = None) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 request envelope."""
    env: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        env["params"] = params
    env["id"] = next_id() if id is None else id
    return env


def notification(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 notification envelope (no ``id`` field)."""
    env: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        env["params"] = params
    return env


def success(id: Any, result: Any) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 success response envelope."""
    return {"jsonrpc": "2.0", "id": id, "result": result}


def error(id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 error response envelope."""
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": id, "error": err}


def error_from_exception(id: Any, exc: Exception) -> dict[str, Any]:
    """Convert an exception into a JSON-RPC 2.0 error envelope."""
    if isinstance(exc, RpcError):
        return {"jsonrpc": "2.0", "id": id, "error": exc.to_dict()}
    from ..errors import INTERNAL_ERROR

    return error(id, INTERNAL_ERROR, f"{type(exc).__name__}: {exc}")


def is_request(env: Any) -> bool:
    """Return True if ``env`` is a valid JSON-RPC 2.0 request dict."""
    return isinstance(env, dict) and env.get("jsonrpc") == "2.0" and "method" in env and "id" in env


def is_notification(env: Any) -> bool:
    """Return True if ``env`` is a valid JSON-RPC 2.0 notification dict."""
    return (
        isinstance(env, dict)
        and env.get("jsonrpc") == "2.0"
        and "method" in env
        and "id" not in env
    )


def parse(data: str) -> dict[str, Any]:
    """Parse and validate a JSON-RPC 2.0 envelope string."""
    try:
        env = json.loads(data)
    except json.JSONDecodeError as exc:
        raise RpcError(PARSE_ERROR, f"Invalid JSON: {exc}") from None
    if not isinstance(env, dict) or env.get("jsonrpc") != "2.0":
        raise RpcError(INVALID_REQUEST, "Not a JSON-RPC 2.0 envelope")
    return env


def dumps(env: dict[str, Any]) -> str:
    """Serialize a JSON-RPC envelope to compact UTF-8 JSON."""
    return json.dumps(env, ensure_ascii=False, separators=(",", ":"))


__all__ = [
    "dumps",
    "error",
    "error_from_exception",
    "is_notification",
    "is_request",
    "next_id",
    "notification",
    "parse",
    "request",
    "success",
]
