"""Provider plugin base classes and DTOs for Tobi Stable Tier plugins.

Supports Tier A (``native_adapter``: OAuth/Device-Code/API auth + endpoint/header
resolution reusing Core native wire transports) and Tier B (``custom_transport``:
custom wire-format streaming & tool-calling over ``tobi-plugin-host``), while
reserving Tier C (``agent_bridge``) fields for Phase 2.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from .models import SdkModel

if TYPE_CHECKING:
    from .host_client import HostClient

ProviderMode = Literal["native_adapter", "custom_transport", "agent_bridge"]
ProviderAuthMode = Literal["oauth_pkce", "device_code", "api_key", "external_cli", "none"]
CallbackHost = Literal["127.0.0.1", "localhost"]
NativeProtocolName = Literal[
    "openai_responses",
    "openai_chat",
    "anthropic_messages",
    "gemini",
]


class AuthTokens(SdkModel):
    """Structured credential bundle persisted encrypted by ``tobi-app-server``."""

    access_token: str
    refresh_token: str | None = None
    expires_at: float | None = None
    account_id: str | None = None
    account_label: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class AuthStartRequest(SdkModel):
    provider_id: str
    mode: ProviderAuthMode = "oauth_pkce"
    callback_url: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)


class AuthStartResult(SdkModel):
    kind: ProviderAuthMode = "oauth_pkce"
    auth_url: str | None = None
    state: str | None = None
    callback_mode: Literal["loopback", "manual_paste", "both"] = "both"
    callback_host: CallbackHost = "127.0.0.1"
    callback_port: int | None = None
    callback_path: str = "/auth/callback"
    verification_uri: str | None = None
    user_code: str | None = None
    interval_s: int = 5
    expires_in_s: int = 600
    flow_state: dict[str, Any] = Field(default_factory=dict)
    cli_hint: str | None = None


class AuthCompleteRequest(SdkModel):
    provider_id: str
    mode: ProviderAuthMode = "oauth_pkce"
    code: str | None = None
    state: str | None = None
    redirect_url: str | None = None
    callback_url: str | None = None
    flow_state: dict[str, Any] = Field(default_factory=dict)
    settings: dict[str, Any] = Field(default_factory=dict)


class AuthPollRequest(SdkModel):
    provider_id: str
    flow_state: dict[str, Any] = Field(default_factory=dict)
    settings: dict[str, Any] = Field(default_factory=dict)


class AuthPollResult(SdkModel):
    status: Literal["pending", "completed", "failed", "expired"] = "pending"
    tokens: AuthTokens | None = None
    error: str | None = None
    interval_s: int | None = None


class AuthRefreshRequest(SdkModel):
    provider_id: str
    tokens: AuthTokens
    settings: dict[str, Any] = Field(default_factory=dict)


class AuthRevokeRequest(SdkModel):
    provider_id: str
    tokens: AuthTokens | None = None
    settings: dict[str, Any] = Field(default_factory=dict)


class AuthStatusRequest(SdkModel):
    provider_id: str
    settings: dict[str, Any] = Field(default_factory=dict)


class AuthStatusResult(SdkModel):
    authenticated: bool = False
    mode: str | None = None
    account_id: str | None = None
    account_label: str | None = None
    expires_at: int | None = None
    needs_reauth: bool = False
    detail: str | None = None


class ProviderResolveRequest(SdkModel):
    """Metadata-only request passed to Tier A ``resolve_request`` (never contains messages)."""

    provider_id: str
    model: str
    tokens: AuthTokens | None = None
    settings: dict[str, Any] = Field(default_factory=dict)
    thread_id: str = ""
    cache_key: str | None = None


class ResolvedProviderRequest(SdkModel):
    protocol: NativeProtocolName = "openai_responses"
    api_base: str
    headers: dict[str, str] = Field(default_factory=dict)
    extra_body: dict[str, Any] = Field(default_factory=dict)
    protocol_options: dict[str, Any] = Field(default_factory=dict)
    cache_ttl_s: int = 300


class ModelListRequest(SdkModel):
    provider_id: str = ""
    protocol_id: str = ""
    tokens: AuthTokens | None = None
    api_base: str = ""
    api_key: str = ""
    settings: dict[str, Any] = Field(default_factory=dict)


class ProviderModelInfo(SdkModel):
    id: str
    name: str = ""
    owned_by: str = ""
    context_window: int | None = None
    max_input_tokens: int | None = None
    max_output_tokens: int | None = None
    capabilities: dict[str, Any] | None = None


class QuotaWindow(SdkModel):
    """Normalized usage / rate-limit window reported by a subscription or provider."""

    label: str
    used_percent: float | None = None
    remaining_percent: float | None = None
    used: float | None = None
    limit: float | None = None
    unit: str = ""
    reset_at: float | None = None
    detail: str | None = None


class ProviderQuotaRequest(SdkModel):
    """Request passed to ``ProviderPlugin.get_quota`` with latest credentials & response headers."""

    provider_id: str
    tokens: AuthTokens | None = None
    settings: dict[str, Any] = Field(default_factory=dict)
    response_headers: dict[str, str] = Field(default_factory=dict)


class ProviderQuotaResult(SdkModel):
    """Quota/rate-limit snapshot returned by ``ProviderPlugin.get_quota``."""

    supported: bool = True
    plan_label: str | None = None
    windows: list[QuotaWindow] = Field(default_factory=list)
    note: str | None = None
    fetched_at: float | None = None
    cache_ttl_s: int = 60


class CustomTransportToolCall(SdkModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    thought_signature: str | None = None
    raw_arguments: str | None = None
    parse_error: str | None = None


class CustomTransportRequest(SdkModel):
    request_id: str
    provider_id: str = ""
    protocol_id: str = ""
    model: str
    messages: list[dict[str, Any]] = Field(default_factory=list)
    system_prompt: str = ""
    tools: list[dict[str, Any]] = Field(default_factory=list)
    max_tokens: int = 8192
    temperature: float = 0.2
    timeout_s: float = 180.0
    cache_key: str | None = None
    effort: str | None = None
    disable_tools: bool = False
    api_base: str = ""
    api_key: str = ""
    tokens: AuthTokens | None = None
    extra_body: dict[str, Any] = Field(default_factory=dict)
    settings: dict[str, Any] = Field(default_factory=dict)
    stream: bool = True


class CustomTransportResponse(SdkModel):
    text: str = ""
    tool_calls: list[CustomTransportToolCall] = Field(default_factory=list)
    reasoning_content: str | None = None
    content_blocks: list[dict[str, Any]] = Field(default_factory=list)
    prompt_tokens: int = 0
    cached_tokens: int = 0
    uncached_tokens: int = 0
    cache_write_tokens: int = 0
    completion_tokens: int = 0
    stop_reason: str | None = None
    truncated: bool = False
    raw: dict[str, Any] = Field(default_factory=dict)


class ProviderPlugin:
    """Base class for Stable Tier model provider and custom wire-format plugins."""

    provider_id: str = ""
    protocol_id: str = ""
    settings: dict[str, Any]
    secrets: dict[str, str]
    permissions: dict[str, Any]
    host: HostClient | None

    def __init__(
        self,
        *,
        settings: dict[str, Any] | None = None,
        secrets: dict[str, str] | None = None,
        permissions: dict[str, Any] | None = None,
        host: HostClient | None = None,
    ) -> None:
        self.settings = dict(settings or {})
        self.secrets = dict(secrets or {})
        self.permissions = dict(permissions or {})
        self.host = host

    async def auth_start(self, req: AuthStartRequest) -> AuthStartResult:
        raise NotImplementedError(f"{type(self).__name__} does not implement auth_start")

    async def auth_complete(self, req: AuthCompleteRequest) -> AuthTokens:
        raise NotImplementedError(f"{type(self).__name__} does not implement auth_complete")

    async def auth_poll(self, req: AuthPollRequest) -> AuthPollResult:
        raise NotImplementedError(f"{type(self).__name__} does not implement auth_poll")

    async def auth_refresh(self, req: AuthRefreshRequest) -> AuthTokens:
        raise NotImplementedError(f"{type(self).__name__} does not implement auth_refresh")

    async def auth_revoke(self, req: AuthRevokeRequest) -> None:
        return None

    async def auth_status(self, req: AuthStatusRequest) -> AuthStatusResult:
        return AuthStatusResult()

    async def resolve_request(self, req: ProviderResolveRequest) -> ResolvedProviderRequest:
        raise NotImplementedError(f"{type(self).__name__} does not implement resolve_request")

    async def list_models(self, req: ModelListRequest) -> list[ProviderModelInfo]:
        return []

    async def get_quota(self, req: ProviderQuotaRequest) -> ProviderQuotaResult:
        return ProviderQuotaResult(supported=False)

    async def stream_complete(self, req: CustomTransportRequest) -> CustomTransportResponse:
        raise NotImplementedError(f"{type(self).__name__} does not implement stream_complete")

    async def emit_text_delta(self, request_id: str, text: str) -> None:
        """Emit a streaming text delta chunk for a ``custom_transport`` completion."""
        if self.host is None or not text or self.host._send_notification is None:
            return
        await self.host._send_notification(
            "stream.chunk",
            {
                "plugin_id": self.host.plugin_id,
                "stream_kind": "provider_llm",
                "request_id": request_id,
                "channel": "text",
                "data": text,
            },
        )

    async def emit_reasoning_delta(self, request_id: str, text: str) -> None:
        """Emit a streaming reasoning delta chunk for a ``custom_transport`` completion."""
        if self.host is None or not text or self.host._send_notification is None:
            return
        await self.host._send_notification(
            "stream.chunk",
            {
                "plugin_id": self.host.plugin_id,
                "stream_kind": "provider_llm",
                "request_id": request_id,
                "channel": "reasoning",
                "data": text,
            },
        )


__all__ = [
    "AuthCompleteRequest",
    "AuthPollRequest",
    "AuthPollResult",
    "AuthRefreshRequest",
    "AuthRevokeRequest",
    "AuthStartRequest",
    "AuthStartResult",
    "AuthStatusRequest",
    "AuthStatusResult",
    "AuthTokens",
    "CallbackHost",
    "CustomTransportRequest",
    "CustomTransportResponse",
    "CustomTransportToolCall",
    "ModelListRequest",
    "NativeProtocolName",
    "ProviderAuthMode",
    "ProviderMode",
    "ProviderModelInfo",
    "ProviderPlugin",
    "ProviderQuotaRequest",
    "ProviderQuotaResult",
    "ProviderResolveRequest",
    "QuotaWindow",
    "ResolvedProviderRequest",
]
