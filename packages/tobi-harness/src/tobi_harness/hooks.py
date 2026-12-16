"""Ordered async middleware waterfall.

The microkernel routes tool calls and LLM requests through a waterfall of
plugins/hooks registered via ``PluginScope``. Each middleware may inspect/mutate
the payload or short-circuit by returning a sentinel result.

Waterfall events:
  * ``tools/pre-execute`` — ``(thread, turn, tool_name, args) -> args | block``
  * ``llm/before-request`` — ``(request) -> request``
  * ``llm/after-response`` — ``(response) -> response`` (observation only)

Middleware signatures are intentionally flexible: a middleware may return a new
payload, ``None`` (meaning "no change"), or raise :class:`HookBlock` to abort.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

TOOLS_PRE_EXECUTE = "tools/pre-execute"
LLM_BEFORE_REQUEST = "llm/before-request"
LLM_AFTER_RESPONSE = "llm/after-response"


class HookBlock(Exception):
    """Raised by a ``tools/pre-execute`` middleware to block execution."""

    def __init__(self, reason: str, data: Any = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.data = data


@dataclass
class Waterfall:
    """A named, ordered list of async middleware."""

    event: str
    middlewares: list[Callable[..., Any]] = field(default_factory=list)

    async def run(self, payload: Any, *extra: Any) -> Any:
        """Pass ``payload`` through every middleware in registration order.

        A middleware returning ``None`` leaves the payload unchanged. Returning
        any other value replaces the payload for downstream middleware.
        """
        current = payload
        for mw in list(self.middlewares):
            try:
                res = mw(current, *extra)
            except TypeError:
                # Support simpler signatures like ``mw(payload)``.
                res = mw(current)
            if inspect.isawaitable(res):
                res = await res
            if res is not None:
                current = res
        return current


class HookRegistry:
    """Central registry of all waterfall event streams."""

    def __init__(self) -> None:
        self._events: dict[str, Waterfall] = {}

    def add(self, event: str, fn: Callable[..., Any]) -> None:
        wf = self._events.setdefault(event, Waterfall(event))
        wf.middlewares.append(fn)

    def remove(self, event: str, fn: Callable[..., Any]) -> None:
        wf = self._events.get(event)
        if wf and fn in wf.middlewares:
            wf.middlewares.remove(fn)

    def get(self, event: str) -> Waterfall:
        return self._events.get(event, Waterfall(event))

    async def run(self, event: str, payload: Any, *extra: Any) -> Any:
        wf = self._events.get(event)
        if wf is None:
            return payload
        return await wf.run(payload, *extra)

    def describe(self) -> list[dict[str, Any]]:
        out = []
        for event, wf in sorted(self._events.items()):
            out.append(
                {
                    "event": event,
                    "count": len(wf.middlewares),
                    "middlewares": [getattr(m, "__name__", repr(m)) for m in wf.middlewares],
                }
            )
        return out


class HookWaterfall:
    """Facade over :class:`HookRegistry` used by the ToolRegistry & kernel."""

    def __init__(self, registry: HookRegistry | None = None) -> None:
        self.registry = registry or HookRegistry()

    def register(self, event: str, fn: Callable[..., Any]) -> None:
        self.registry.add(event, fn)

    def unregister(self, event: str, fn: Callable[..., Any]) -> None:
        self.registry.remove(event, fn)

    async def tools_pre_execute(
        self, thread: Any, turn: Any, tool_name: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        result = await self.registry.run(TOOLS_PRE_EXECUTE, args, thread, turn, tool_name)
        return result if isinstance(result, dict) else args

    async def llm_before_request(self, request: dict[str, Any]) -> dict[str, Any]:
        result = await self.registry.run(LLM_BEFORE_REQUEST, request)
        return result if isinstance(result, dict) else request

    async def llm_after_response(self, response: dict[str, Any]) -> dict[str, Any]:
        result = await self.registry.run(LLM_AFTER_RESPONSE, response)
        return result if isinstance(result, dict) else response

    def describe(self) -> list[dict[str, Any]]:
        return self.registry.describe()
