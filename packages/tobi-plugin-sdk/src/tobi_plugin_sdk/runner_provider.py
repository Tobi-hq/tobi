"""ProviderPlugin JSON-RPC proxy handlers for ``PluginHostWorker``."""

from __future__ import annotations

from typing import Any

from .protocol import (
    INVALID_PARAMS,
    PROVIDER_NOT_FOUND,
    ProtocolError,
    ProviderAuthCompleteParams,
    ProviderAuthPollParams,
    ProviderAuthRefreshParams,
    ProviderAuthRevokeParams,
    ProviderAuthStartParams,
    ProviderAuthStatusParams,
    ProviderModelsParams,
    ProviderQuotaParams,
    ProviderResolveParams,
    ProviderStreamParams,
)
from .provider import (
    AuthCompleteRequest,
    AuthPollRequest,
    AuthRefreshRequest,
    AuthRevokeRequest,
    AuthStartRequest,
    AuthStatusRequest,
    AuthTokens,
    CustomTransportRequest,
    ModelListRequest,
    ProviderPlugin,
    ProviderQuotaRequest,
    ProviderResolveRequest,
)


class ProviderWorkerMixin:
    """Mixin implementing ``provider.*`` JSON-RPC handlers for ``PluginHostWorker``."""

    def _resolve_provider_plugin(
        self,
        *,
        provider_id: str = "",
        protocol_id: str = "",
    ) -> tuple[str, Any, ProviderPlugin]:
        if provider_id:
            entry = self._providers.get(provider_id)
            if entry is not None:
                pid, inst = entry
                return pid, self._resolve_plugin(pid), inst
        if protocol_id:
            entry = self._custom_protocols.get(protocol_id)
            if entry is not None:
                pid, inst = entry
                return pid, self._resolve_plugin(pid), inst
        target = provider_id or protocol_id or "<empty>"
        raise ProtocolError(PROVIDER_NOT_FOUND, f"Unknown plugin provider/protocol: {target!r}")

    async def _provider_auth_start(self, params: dict[str, Any]) -> dict[str, Any]:
        req = ProviderAuthStartParams.model_validate(params)
        _, loaded, plugin = self._resolve_provider_plugin(provider_id=req.provider_id)
        dto = AuthStartRequest(
            provider_id=req.provider_id,
            mode=req.mode,  # type: ignore[arg-type]
            callback_url=req.callback_url,
            settings=dict(req.settings if req.settings is not None else loaded.settings),
        )
        res = await plugin.auth_start(dto)
        return res.model_dump()

    async def _provider_auth_complete(self, params: dict[str, Any]) -> dict[str, Any]:
        req = ProviderAuthCompleteParams.model_validate(params)
        _, loaded, plugin = self._resolve_provider_plugin(provider_id=req.provider_id)
        dto = AuthCompleteRequest(
            provider_id=req.provider_id,
            mode=req.mode,  # type: ignore[arg-type]
            code=req.code,
            state=req.state,
            redirect_url=req.redirect_url,
            callback_url=req.callback_url,
            flow_state=dict(req.flow_state),
            settings=dict(req.settings if req.settings is not None else loaded.settings),
        )
        res = await plugin.auth_complete(dto)
        return res.model_dump()

    async def _provider_auth_poll(self, params: dict[str, Any]) -> dict[str, Any]:
        req = ProviderAuthPollParams.model_validate(params)
        _, loaded, plugin = self._resolve_provider_plugin(provider_id=req.provider_id)
        dto = AuthPollRequest(
            provider_id=req.provider_id,
            flow_state=dict(req.flow_state),
            settings=dict(req.settings if req.settings is not None else loaded.settings),
        )
        res = await plugin.auth_poll(dto)
        return res.model_dump()

    async def _provider_auth_refresh(self, params: dict[str, Any]) -> dict[str, Any]:
        req = ProviderAuthRefreshParams.model_validate(params)
        _, loaded, plugin = self._resolve_provider_plugin(provider_id=req.provider_id)
        dto = AuthRefreshRequest(
            provider_id=req.provider_id,
            tokens=AuthTokens.model_validate(req.tokens),
            settings=dict(req.settings if req.settings is not None else loaded.settings),
        )
        res = await plugin.auth_refresh(dto)
        return res.model_dump()

    async def _provider_auth_revoke(self, params: dict[str, Any]) -> dict[str, Any]:
        req = ProviderAuthRevokeParams.model_validate(params)
        _, loaded, plugin = self._resolve_provider_plugin(provider_id=req.provider_id)
        dto = AuthRevokeRequest(
            provider_id=req.provider_id,
            tokens=AuthTokens.model_validate(req.tokens) if req.tokens else None,
            settings=dict(req.settings if req.settings is not None else loaded.settings),
        )
        await plugin.auth_revoke(dto)
        return {"revoked": True, "provider_id": req.provider_id}

    async def _provider_auth_status(self, params: dict[str, Any]) -> dict[str, Any]:
        req = ProviderAuthStatusParams.model_validate(params)
        _, loaded, plugin = self._resolve_provider_plugin(provider_id=req.provider_id)
        dto = AuthStatusRequest(
            provider_id=req.provider_id,
            settings=dict(req.settings if req.settings is not None else loaded.settings),
        )
        res = await plugin.auth_status(dto)
        return res.model_dump()

    async def _provider_resolve_request(self, params: dict[str, Any]) -> dict[str, Any]:
        req = ProviderResolveParams.model_validate(params)
        _, loaded, plugin = self._resolve_provider_plugin(provider_id=req.provider_id)
        dto = ProviderResolveRequest(
            provider_id=req.provider_id,
            model=req.model,
            tokens=AuthTokens.model_validate(req.tokens) if req.tokens else None,
            settings=dict(req.settings if req.settings is not None else loaded.settings),
            thread_id=req.thread_id,
            cache_key=req.cache_key,
        )
        res = await plugin.resolve_request(dto)
        return res.model_dump()

    async def _provider_list_models(self, params: dict[str, Any]) -> dict[str, Any]:
        req = ProviderModelsParams.model_validate(params)
        _, loaded, plugin = self._resolve_provider_plugin(
            provider_id=req.provider_id,
            protocol_id=req.protocol_id,
        )
        dto = ModelListRequest(
            provider_id=req.provider_id,
            protocol_id=req.protocol_id,
            tokens=AuthTokens.model_validate(req.tokens) if req.tokens else None,
            api_base=req.api_base,
            api_key=req.api_key,
            settings=dict(req.settings if req.settings is not None else loaded.settings),
        )
        models = await plugin.list_models(dto)
        return {"models": [m.model_dump() for m in models]}

    async def _provider_get_quota(self, params: dict[str, Any]) -> dict[str, Any]:
        req = ProviderQuotaParams.model_validate(params)
        _, loaded, plugin = self._resolve_provider_plugin(provider_id=req.provider_id)
        dto = ProviderQuotaRequest(
            provider_id=req.provider_id,
            tokens=AuthTokens.model_validate(req.tokens) if req.tokens else None,
            settings=dict(req.settings if req.settings is not None else loaded.settings),
            response_headers=dict(req.response_headers),
        )
        res = await plugin.get_quota(dto)
        return res.model_dump()

    async def _provider_stream_complete(self, params: dict[str, Any]) -> dict[str, Any]:
        req = ProviderStreamParams.model_validate(params)
        if not req.provider_id and not req.protocol_id:
            raise ProtocolError(INVALID_PARAMS, "provider_id or protocol_id is required")
        _, loaded, plugin = self._resolve_provider_plugin(
            provider_id=req.provider_id,
            protocol_id=req.protocol_id,
        )
        dto = CustomTransportRequest(
            request_id=req.request_id,
            provider_id=req.provider_id,
            protocol_id=req.protocol_id,
            model=req.model,
            messages=list(req.messages),
            system_prompt=req.system_prompt,
            tools=list(req.tools),
            max_tokens=req.max_tokens,
            temperature=req.temperature,
            timeout_s=req.timeout_s,
            cache_key=req.cache_key,
            effort=req.effort,
            disable_tools=req.disable_tools,
            api_base=req.api_base,
            api_key=req.api_key,
            tokens=AuthTokens.model_validate(req.tokens) if req.tokens else None,
            extra_body=dict(req.extra_body),
            settings=dict(req.settings if req.settings is not None else loaded.settings),
            stream=req.stream,
        )
        res = await plugin.stream_complete(dto)
        return res.model_dump()


__all__ = ["ProviderWorkerMixin"]
