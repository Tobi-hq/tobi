"""Reversible plugin lifecycle: ``PluginScope`` + ``PluginContext``.

A native Python plugin exposes ``async def apply(ctx) -> None``. Every resource it
registers (hook middleware, ``GoalSignalProvider``, tool provider, close
callbacks, arbitrary ``AsyncExitStack`` resources) returns a cleanup handle that
is unwound in LIFO order when the scope closes — preventing dangling subprocesses,
leaked fds, or stale hooks.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

from tobi_core.seams import GoalSignalProvider
from tobi_core.seams import ToolRegistry as ToolRegistryProto

HookFn = Callable[..., Any]


@dataclass
class RegisteredProvider:
    """Named kernel-tier provider registration owned by a ``PluginScope``."""

    name: str
    impl: Any
    plugin: str


@dataclass
class PluginContext:
    """Registration surface handed to each plugin's ``apply(ctx)``.

    ``PluginContext`` wraps a single :class:`PluginScope`. Registrations are
    appended to the scope's collections *and* their teardown is pushed onto the
    shared ``AsyncExitStack``; ``scope.aclose()`` disposes everything LIFO.
    """

    plugin_name: str
    scope: PluginScope

    # -- hooks -------------------------------------------------------------
    def register_hook(self, event: str, fn: HookFn) -> None:
        """Register middleware on ``tools/pre-execute`` | ``llm/before-request``
        | ``llm/after-response`` (or any custom waterfall event name)."""
        self.scope.hooks.setdefault(event, []).append(fn)
        name = getattr(fn, "__name__", repr(fn))

        def _teardown() -> None:
            bucket = self.scope.hooks.get(event)
            if bucket and fn in bucket:
                bucket.remove(fn)

        self.scope._push_sync(_teardown, f"hook:{event}:{name}")

    # -- goal signal providers --------------------------------------------
    def register_goal_signal_provider(self, name: str, provider: GoalSignalProvider) -> None:
        """Register a ``GoalSignalProvider`` with automatic LIFO scope teardown."""
        self.scope.goal_signal_providers.append(
            RegisteredProvider(name, provider, self.plugin_name)
        )

        def _teardown() -> None:
            self.scope.goal_signal_providers = [
                p for p in self.scope.goal_signal_providers if p.impl is not provider
            ]

        self.scope._push_sync(_teardown, f"gsp:{name}")

    # -- tool providers ----------------------------------------------------
    def register_tool_provider(self, name: str, provider: ToolRegistryProto | Any) -> None:
        """Register a tool provider (applies to new threads only; active toolsets stay frozen)."""
        self.scope.tool_providers.append(RegisteredProvider(name, provider, self.plugin_name))

        def _teardown() -> None:
            self.scope.tool_providers = [
                p for p in self.scope.tool_providers if p.impl is not provider
            ]

        self.scope._push_sync(_teardown, f"tools:{name}")

    # -- generic close callbacks ------------------------------------------
    def on_close(self, fn: Callable[[], Any] | Callable[[], Awaitable[Any]]) -> None:
        """Register an arbitrary cleanup callback (sync or async)."""
        self.scope._push(fn, f"on_close:{getattr(fn, '__name__', 'callback')}")


@dataclass
class PluginScope:
    """Owns one plugin's registered resources and their LIFO teardown."""

    plugin_name: str = "anonymous"
    hooks: dict[str, list[HookFn]] = field(default_factory=dict)
    goal_signal_providers: list[RegisteredProvider] = field(default_factory=list)
    tool_providers: list[RegisteredProvider] = field(default_factory=list)
    _stack: AsyncExitStack = field(default_factory=AsyncExitStack)
    closed: bool = False
    registrations: list[str] = field(default_factory=list)

    # -- teardown helpers --------------------------------------------------
    def _push_sync(self, fn: Callable[[], Any], label: str) -> None:
        self.registrations.append(label)

        async def _wrap() -> None:
            fn()

        # ``AsyncExitStack.push_async_callback`` ensures LIFO ordering along
        # with any async resources pushed by the plugin directly.
        self._stack.push_async_callback(_wrap)

    def _push(self, fn: Callable[[], Any], label: str) -> None:
        self.registrations.append(label)
        if inspect.iscoroutinefunction(fn):
            self._stack.push_async_callback(fn)  # type: ignore[arg-type]
        else:

            async def _wrap() -> None:
                res = fn()
                if inspect.isawaitable(res):
                    await res

            self._stack.push_async_callback(_wrap)

    async def aenter_resource(self, resource: Any) -> Any:
        """Enter an async context manager and register its ``__aexit__`` LIFO."""
        return await self._stack.enter_async_context(resource)

    async def aclose(self) -> None:
        """Unwind all registered resources in LIFO order (idempotent)."""
        if self.closed:
            return
        self.closed = True
        try:
            await self._stack.aclose()
        finally:
            self.hooks.clear()
            self.goal_signal_providers.clear()
            self.tool_providers.clear()

    # -- health ------------------------------------------------------------
    def health(self) -> dict[str, Any]:
        return {
            "plugin": self.plugin_name,
            "closed": self.closed,
            "registrations": len(self.registrations),
            "hooks": {k: len(v) for k, v in self.hooks.items()},
            "goal_signal_providers": [p.name for p in self.goal_signal_providers],
            "tool_providers": [p.name for p in self.tool_providers],
        }


async def apply_plugin(plugin_module: Any, scope: PluginScope) -> None:
    """Invoke ``plugin_module.apply(ctx)`` against ``scope`` with teardown safety."""
    ctx = PluginContext(plugin_name=scope.plugin_name, scope=scope)
    apply = getattr(plugin_module, "apply", None)
    if apply is None:
        raise TypeError(f"Plugin {scope.plugin_name!r} has no async apply(ctx) entrypoint")
    try:
        result = apply(ctx)
        if inspect.isawaitable(result):
            await result
    except BaseException:
        await scope.aclose()
        raise
