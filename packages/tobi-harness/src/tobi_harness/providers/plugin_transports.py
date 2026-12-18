"""Transport wrappers bridging Tobi core transports to Stable Tier Provider Plugins.

Includes:
  * ``RetryingPluginNativeTransport`` (Tier A: single-shot 401 refresh & rebind)
  * ``PluginCustomTransport`` (Tier B: ``plugin.provider.stream_complete`` + ``stream.chunk``)
  * ``DeferredPluginTransport`` (lazy resolution for synchronous ``make_summarize_fn`` hooks)
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from .retry import ProviderError
from .types import (
    ProviderConfig,
    ProviderRequest,
    ProviderResponse,
    ProviderTransport,
    ToolCallRequest,
)

if TYPE_CHECKING:
    from .plugin_bridge import PluginProviderManager


class RetryingPluginNativeTransport:
    """Wraps a Tier A native transport to perform single-shot 401 refresh & retry."""

    def __init__(
        self,
        bridge: PluginProviderManager,
        *,
        provider_id: str,
        model: str,
        initial_config: ProviderConfig,
        transport_factory: Callable[[ProviderConfig], ProviderTransport],
        thread_id: str = "",
        cache_key: str | None = None,
        workspace_root: str | None = None,
    ) -> None:
        self._bridge = bridge
        self._provider_id = provider_id
        self._model = model
        self._config = initial_config
        self._transport_factory = transport_factory
        self._transport = transport_factory(initial_config)
        self._thread_id = thread_id
        self._cache_key = cache_key
        self._workspace_root = workspace_root

    async def _refresh_and_rebind(self) -> ProviderTransport:
        self._bridge.invalidate_cache(self._provider_id)
        try:
            new_cfg = await self._bridge.resolve_native_adapter_config(
                self._provider_id,
                model=self._model,
                thread_id=self._thread_id,
                cache_key=self._cache_key,
                workspace_root=self._workspace_root,
                force_refresh=True,
            )
        except Exception as exc:
            self._bridge.mark_needs_reauth(self._provider_id)
            raise ProviderError(
                f"Authentication expired for {self._provider_id!r}; please sign in again: {exc}",
                status_code=401,
                retryable=False,
            ) from exc
        self._config = new_cfg
        self._transport = self._transport_factory(new_cfg)
        return self._transport

    def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
        loop = self._bridge._loop
        try:
            return self._transport.complete_sync(req)
        except ProviderError as exc:
            if exc.status_code != 401 or loop is None:
                raise
            fut = asyncio.run_coroutine_threadsafe(self._refresh_and_rebind(), loop)
            new_tr = fut.result(timeout=30.0)
            return new_tr.complete_sync(req)

    async def complete(self, req: ProviderRequest) -> ProviderResponse:
        try:
            return await self._transport.complete(req)
        except ProviderError as exc:
            if exc.status_code != 401:
                raise
            new_tr = await self._refresh_and_rebind()
            return await new_tr.complete(req)

    async def complete_stream(
        self,
        req: ProviderRequest,
        on_delta: Callable[[str], Any] | None = None,
        on_reasoning_delta: Callable[[str], Any] | None = None,
    ) -> ProviderResponse:
        try:
            return await self._transport.complete_stream(
                req,
                on_delta=on_delta,
                on_reasoning_delta=on_reasoning_delta,
            )
        except ProviderError as exc:
            if exc.status_code != 401:
                raise
            new_tr = await self._refresh_and_rebind()
            return await new_tr.complete_stream(
                req,
                on_delta=on_delta,
                on_reasoning_delta=on_reasoning_delta,
            )


class PluginCustomTransport:
    """Tier B ``ProviderTransport`` forwarding completions to ``plugin.provider.stream_complete``."""

    def __init__(
        self,
        bridge: PluginProviderManager,
        *,
        config: ProviderConfig,
        provider_id: str = "",
        protocol_id: str = "",
        workspace_root: str | None = None,
    ) -> None:
        self._bridge = bridge
        self.config = config
        self._provider_id = provider_id
        self._protocol_id = protocol_id or str(config.protocol or "")
        self._workspace_root = workspace_root

    async def _invoke(
        self,
        req: ProviderRequest,
        *,
        stream: bool,
        on_delta: Callable[[str], Any] | None = None,
        on_reasoning_delta: Callable[[str], Any] | None = None,
    ) -> ProviderResponse:
        self._bridge._capture_loop()
        tokens = None
        if self._provider_id:
            tokens = await self._bridge.ensure_fresh_tokens(self._provider_id)
        plugin_id = self._bridge._owner_for_provider_or_protocol(
            provider_id=self._provider_id,
            protocol_id=self._protocol_id,
        )
        settings = (
            self._bridge.kernel.marketplace.get_plugin_settings(plugin_id) if plugin_id else {}
        )
        request_id = f"prov_{uuid.uuid4().hex[:16]}"
        merged_extra = {**(self.config.extra_body or {}), **(req.extra_body or {})}
        payload: dict[str, Any] = {
            "request_id": request_id,
            "provider_id": self._provider_id,
            "protocol_id": self._protocol_id,
            "model": req.model or self.config.model,
            "messages": list(req.messages),
            "system_prompt": req.system_prompt,
            "tools": list(req.tools),
            "max_tokens": int(req.max_tokens),
            "temperature": float(req.temperature),
            "timeout_s": float(req.timeout_s),
            "cache_key": req.cache_key,
            "effort": req.effort,
            "disable_tools": bool(req.disable_tools),
            "api_base": self.config.api_base,
            "api_key": self.config.api_key,
            "tokens": tokens,
            "extra_body": merged_extra,
            "settings": settings,
            "stream": stream,
        }

        def _on_chunk(chunk: dict[str, Any]) -> None:
            channel = str(chunk.get("channel") or "text")
            data = str(chunk.get("data") or "")
            if not data:
                return
            if channel == "reasoning":
                if on_reasoning_delta is not None:
                    on_reasoning_delta(data)
            elif on_delta is not None:
                on_delta(data)

        raw = await self._bridge.kernel.plugin_host.provider_stream_complete(
            payload,
            on_chunk=_on_chunk if stream else None,
            timeout=max(float(req.timeout_s or 180.0), 30.0),
        )
        tcs: list[ToolCallRequest] = []
        for tc in raw.get("tool_calls") or ():
            if not isinstance(tc, dict):
                continue
            tcs.append(
                ToolCallRequest(
                    id=str(tc.get("id") or ""),
                    name=str(tc.get("name") or ""),
                    arguments=dict(tc.get("arguments") or {}),
                    thought_signature=tc.get("thought_signature"),
                    raw_arguments=tc.get("raw_arguments"),
                    parse_error=tc.get("parse_error"),
                )
            )
        prompt_tokens = int(raw.get("prompt_tokens") or 0)
        cached_tokens = int(raw.get("cached_tokens") or 0)
        cache_write_tokens = int(raw.get("cache_write_tokens") or 0)
        raw_uncached = raw.get("uncached_tokens")
        uncached_tokens = (
            max(0, prompt_tokens - cached_tokens - cache_write_tokens)
            if raw_uncached is None
            else int(raw_uncached)
        )
        return ProviderResponse(
            text=str(raw.get("text") or ""),
            tool_calls=tcs,
            reasoning_content=raw.get("reasoning_content"),
            content_blocks=list(raw.get("content_blocks") or []),
            prompt_tokens=prompt_tokens,
            cached_tokens=cached_tokens,
            uncached_tokens=uncached_tokens,
            cache_write_tokens=cache_write_tokens,
            completion_tokens=int(raw.get("completion_tokens") or 0),
            raw=dict(raw.get("raw") or {}),
            stop_reason=raw.get("stop_reason"),
            truncated=bool(raw.get("truncated", False)),
        )

    def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
        loop = self._bridge._loop
        if loop is None:
            return asyncio.run(self.complete(req))
        fut = asyncio.run_coroutine_threadsafe(self.complete(req), loop)
        return fut.result(timeout=max(float(req.timeout_s or 180.0), 30.0))

    async def complete(self, req: ProviderRequest) -> ProviderResponse:
        return await self._invoke(req, stream=False)

    async def complete_stream(
        self,
        req: ProviderRequest,
        on_delta: Callable[[str], Any] | None = None,
        on_reasoning_delta: Callable[[str], Any] | None = None,
    ) -> ProviderResponse:
        return await self._invoke(
            req,
            stream=True,
            on_delta=on_delta,
            on_reasoning_delta=on_reasoning_delta,
        )


class DeferredPluginTransport:
    """Synchronous-constructible wrapper resolving a plugin transport when needed by ``make_summarize_fn``."""

    def __init__(
        self,
        bridge: PluginProviderManager,
        *,
        model: str,
        protocol: str | None,
        provider: str | None,
        workspace_root: str | None,
        thread_id: str = "",
    ) -> None:
        self._bridge = bridge
        self._model = model
        self._protocol = protocol
        self._provider = provider
        self._workspace_root = workspace_root
        self._thread_id = thread_id

    async def _resolve_and_complete(self, req: ProviderRequest) -> ProviderResponse:
        resolved = await self._bridge.resolve_transport(
            model=req.model or self._model,
            protocol=self._protocol,
            provider=self._provider,
            workspace_root=self._workspace_root,
            thread_id=self._thread_id,
            cache_key=req.cache_key,
        )
        if resolved is None:
            raise ProviderError("No provider configured", status_code=401, retryable=False)
        _, tr = resolved
        return await tr.complete(req)

    def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
        loop = self._bridge._loop
        if loop is None:
            return asyncio.run(self._resolve_and_complete(req))
        fut = asyncio.run_coroutine_threadsafe(self._resolve_and_complete(req), loop)
        return fut.result(timeout=max(float(req.timeout_s or 60.0), 30.0))

    async def complete(self, req: ProviderRequest) -> ProviderResponse:
        return await self._resolve_and_complete(req)

    async def complete_stream(
        self,
        req: ProviderRequest,
        on_delta: Callable[[str], Any] | None = None,
        on_reasoning_delta: Callable[[str], Any] | None = None,
    ) -> ProviderResponse:
        resolved = await self._bridge.resolve_transport(
            model=req.model or self._model,
            protocol=self._protocol,
            provider=self._provider,
            workspace_root=self._workspace_root,
            thread_id=self._thread_id,
            cache_key=req.cache_key,
        )
        if resolved is None:
            raise ProviderError("No provider configured", status_code=401, retryable=False)
        _, tr = resolved
        return await tr.complete_stream(
            req,
            on_delta=on_delta,
            on_reasoning_delta=on_reasoning_delta,
        )
