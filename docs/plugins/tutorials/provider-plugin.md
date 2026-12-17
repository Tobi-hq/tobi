---
title: "Chapter 9: Model Providers & Wire Formats"
description: 9.1 Architecture & 3 tiers -> 9.2 Manifest & collision guards -> 9.3 Tier A native_adapter (OAuth PKCE loopback, Device Code, metadata-only resolve_request) -> 9.4 Tier B custom_transport & Wire Format dropdown -> 9.5 OAuth token isolation & Desktop UI.
---

# Chapter 9: Model Providers & Wire Formats

> **Languages:** **English** · [简体中文版](../../zh-CN/plugins/tutorials/provider-plugin.md)  
> **Series:** [Tobi Plugin Development](../index.md) · **Previous:** [← Chapter 8: Testing, Reload, Marketplace & Kernel Tier](marketplace.md) · **Next:** [Plugin Reference →](../reference.md)

This chapter shows how to add subscription OAuth providers (PKCE or Device Code) and custom wire formats using `tobi_plugin_sdk.provider.ProviderPlugin` without compromising prompt KV caches or credential isolation.

---

## 9.1 Three Integration Tiers

| Tier | `mode` | How Inference Runs | Best For |
|---|---|---|---|
| **Tier A** | `native_adapter` | Reuses Tobi's built-in `openai_responses`, `openai_chat`, `anthropic_messages`, or `gemini` transports via metadata-only `resolve_request` | OAuth/subscription gateways speaking a native wire protocol — zero per-token proxy overhead & intact KV cache |
| **Tier B** | `custom_transport` | Streams deltas & tool calls over `tobi-plugin-host` (`stream_complete` + `emit_text_delta` / `emit_reasoning_delta`) | Custom/proprietary wire formats, optionally added to the Add Provider **Wire Format** dropdown (`register_wire_format = true`) |
| **Tier C** | `agent_bridge` *(Phase 2)* | Schema/UI reservation (`auth_modes = ["external_cli"]`); invocation currently returns `ProviderError` (`status_code = 501`) | Reserved for future local external-CLI agent bridges |

---

## 9.2 Manifest Declaration & Guards

```toml
[plugin]
id = "acme/mock-oauth-provider"
name = "Acme Subscription Provider"
version = "1.0.0"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[[capabilities.providers]]
entry = "acme_provider.plugin:AcmeProvider"
provider_id = "acme-sub"                 # Lowercase [a-z0-9][a-z0-9_-]*
label = "Acme Subscription"
mode = "native_adapter"                  # "native_adapter" | "custom_transport" | "agent_bridge"
protocol = "openai_responses"
billing_mode = "subscription"            # "subscription" | "pay_as_you_go" | "self_hosted"
profile = "frontier-cloud"
auth_modes = ["oauth_pkce", "device_code"]
default_model = "gpt-5.4"
default_api_base = "https://api.acme.example/v1"
requires_api_key = false
supports_model_discovery = true

[permissions]
provider_register = true
```

**Manifest & Host Guards:**
- Each `[[capabilities.providers]]` entry must declare `provider_id` or `protocol_id` (both when registering a custom transport that also exposes a standalone provider preset).
- If `mode = "custom_transport"` and `register_wire_format = true`, `protocol_id` is required.
- Built-in preset IDs (`openai`, `anthropic`, etc.) and built-in wire protocol IDs (`openai_responses`, `openai_chat`, `anthropic_messages`, `gemini`) are protected — collisions are rejected on load.

---

## 9.3 Tier A: `native_adapter` + OAuth PKCE / Device Code

Subclass `ProviderPlugin` from `tobi_plugin_sdk.provider`:

```python
from __future__ import annotations

from tobi_plugin_sdk import (
    AuthCompleteRequest,
    AuthPollRequest,
    AuthPollResult,
    AuthRefreshRequest,
    AuthStartRequest,
    AuthStartResult,
    AuthTokens,
    ModelListRequest,
    ProviderModelInfo,
    ProviderPlugin,
    ProviderResolveRequest,
    ResolvedProviderRequest,
)


class AcmeProvider(ProviderPlugin):
    async def auth_start(self, req: AuthStartRequest) -> AuthStartResult:
        if req.mode == "device_code":
            return AuthStartResult(
                kind="device_code",
                verification_uri="https://auth.acme.example/device",
                user_code="ABCD-EFGH",
                interval_s=5,
                expires_in_s=300,
                flow_state={"device_code": "..."},
            )
        # Core starts an ephemeral 127.0.0.1 HTTP server when callback_mode is
        # "loopback" or "both", validates state, and supports manual paste fallback.
        return AuthStartResult(
            kind="oauth_pkce",
            auth_url="https://auth.acme.example/authorize?...",
            state="csrf-state",
            callback_mode="loopback",
            callback_path="/auth/callback",
            flow_state={"verifier": "..."},
        )

    async def auth_complete(self, req: AuthCompleteRequest) -> AuthTokens:
        # Exchange req.code / req.redirect_url + req.flow_state["verifier"] for tokens
        return AuthTokens(
            access_token="access-...",
            refresh_token="refresh-...",
            expires_at=1800000000.0,
            account_id="acct_1",
            account_label="user@acme.example",
        )

    async def auth_poll(self, req: AuthPollRequest) -> AuthPollResult:
        return AuthPollResult(status="completed", tokens=AuthTokens(access_token="..."))

    async def auth_refresh(self, req: AuthRefreshRequest) -> AuthTokens:
        # Protected by per-provider asyncio.Lock in Core (single-flight refresh)
        return AuthTokens(access_token="new-access", refresh_token="new-refresh")

    async def resolve_request(self, req: ProviderResolveRequest) -> ResolvedProviderRequest:
        # Metadata only (provider_id, model, tokens, settings, thread_id, cache_key) — NO messages!
        token = req.tokens.access_token if req.tokens else ""
        return ResolvedProviderRequest(
            protocol="openai_responses",
            api_base="https://api.acme.example/v1",
            headers={"Authorization": f"Bearer {token}"},
            protocol_options={
                "force_stream": True,
                "force_store_false": True,
                "strip_body_keys": ["temperature"],
                "endpoint_path": "/codex/responses",
            },
            cache_ttl_s=60,
        )

    async def list_models(self, req: ModelListRequest) -> list[ProviderModelInfo]:
        return [ProviderModelInfo(id="gpt-5.4", name="GPT 5.4", context_window=200000)]
```

If an upstream request returns **HTTP 401**, `RetryingPluginNativeTransport` triggers one single-flight `auth_refresh`, invalidates the resolved metadata cache, rebinds the transport headers, and retries the completion automatically.

---

## 9.4 Tier B: `custom_transport` & Dynamic Wire Format Dropdown

Set `mode = "custom_transport"`, `protocol_id = "my_wire_v1"`, `protocol_label = "My Wire v1"`, and `register_wire_format = true` in `[[capabilities.providers]]`, then implement `stream_complete`:

```python
from tobi_plugin_sdk import CustomTransportRequest, CustomTransportResponse, ProviderPlugin


class MyWirePlugin(ProviderPlugin):
    async def stream_complete(self, req: CustomTransportRequest) -> CustomTransportResponse:
        await self.emit_reasoning_delta(req.request_id, "Planning...")
        await self.emit_text_delta(req.request_id, "Hello!")
        return CustomTransportResponse(
            text="Hello!",
            reasoning_content="Planning...",
            prompt_tokens=20,
            completion_tokens=4,
            stop_reason="stop",
        )
```

Once enabled, `provider.list()["protocols"]` includes `"my_wire_v1"`, making it selectable in the Desktop **Add Provider / API Settings** **Wire Format** dropdown. Disabling the backing plugin marks affected custom providers with `missing_protocol_plugin = true` and fails loudly when resolved.

---

## 9.5 OAuth Token Isolation & Lifecycle

- `tobi-app-server` persists plugin OAuth bundles separately inside OS-encrypted credential storage under `__oauth__:<provider>` encoded as ASCII `oauth_b64:...`.
- Ordinary `load_credentials()` calls never expose `__oauth__:*` entries, and saving/deleting normal API keys preserves OAuth tokens.
- `plugin.disable` keeps persisted OAuth tokens so re-enabling does not require signing in again; `provider.auth.logout` (invoking `auth_revoke`) and `plugin.uninstall` delete them.
- In Tobi Desktop, **Model Providers** renders OAuth / Device Code sign-in status alongside plugin badges linking directly to **Plugins**, while **Plugins** surfaces provider capabilities, auth status, and quick navigation back to provider settings.

---

**Previous:** [← Chapter 8: Testing, Reload, Marketplace & Kernel Tier](marketplace.md) · **Next:** [Plugin Reference →](../reference.md)
