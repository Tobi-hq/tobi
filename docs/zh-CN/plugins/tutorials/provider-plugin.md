---
title: 第 9 章：模型供应商与协议格式插件
description: 9.1 架构与三档集成模式 → 9.2 清单声明与冲突守卫 → 9.3 档位 A native_adapter（OAuth PKCE 本地环回、Device Code 与仅元数据 resolve_request）→ 9.4 档位 B custom_transport 与动态协议下拉框 → 9.5 OAuth 令牌隔离与桌面端集成。
---

# 第 9 章：模型供应商与协议格式插件

> **语言版本：** **简体中文** · [English](../../../plugins/tutorials/provider-plugin.md)  
> **所属系列：** [Tobi 插件开发](../index.md) · **上一页：** [← 第 8 章：测试、热重载、插件市场与 Kernel Tier](marketplace.md) · **下一页：** [插件参考手册 →](../reference.md)

本章介绍如何基于 `tobi_plugin_sdk.provider.ProviderPlugin` 为 Tobi 新增订阅制 OAuth 模型供应商（PKCE / Device Code）以及自定义线协议传输器，同时守住 Prompt KV Cache 稳定性与宿主凭据隔离防线。

---

## 9.1 三档集成架构

| 档位 | `mode` | 推理请求路径 | 适用场景 |
|---|---|---|---|
| **档位 A** | `native_adapter` | 仅通过仅含元数据的 `resolve_request` 提供端点与认证头，复用内置 `openai_responses` / `openai_chat` / `anthropic_messages` / `gemini` 传输层 | 采用原生协议的 OAuth/订阅网关——零逐 Token 代理开销，完整保留 KV Cache |
| **档位 B** | `custom_transport` | 通过 `tobi-plugin-host` 转发 `stream_complete` 并经 `emit_text_delta` / `emit_reasoning_delta` 流式回传增量 | 私有/自定义线协议，可通过 `register_wire_format = true` 自动出现在「新增供应商 → 协议格式」下拉框中 |
| **档位 C** | `agent_bridge` *(第 2 阶段)* | 仅保留清单与 UI 架构字段（`auth_modes = ["external_cli"]`），运行期调用返回 `501 ProviderError` | 预留用于后续外接外部 CLI Agent 桥接 |

---

## 9.2 清单声明与冲突守卫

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
provider_id = "acme-sub"                 # 小写 [a-z0-9][a-z0-9_-]*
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

**清单与宿主守卫规则：**
- 每条 `[[capabilities.providers]]` 必须至少声明 `provider_id` 或 `protocol_id`（自定义传输插件如同时提供预设供应商则两者兼备）。
- 当 `mode = "custom_transport"` 且 `register_wire_format = true` 时，必须声明 `protocol_id`。
- 内置预设（`openai`、`anthropic` 等）与内置协议（`openai_responses`、`openai_chat`、`anthropic_messages`、`gemini`）受冲突守卫保护，插件尝试覆盖时加载阶段直接拒绝。

---

## 9.3 档位 A：`native_adapter` + OAuth PKCE / Device Code

继承 `tobi_plugin_sdk.provider.ProviderPlugin`：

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
        # Core 在 callback_mode 为 "loopback" 或 "both" 时自动拉起临时 127.0.0.1 HTTP 服务，
        # 校验 state 参数，并同时提供手动粘贴回调 URL/授权码兜底。
        return AuthStartResult(
            kind="oauth_pkce",
            auth_url="https://auth.acme.example/authorize?...",
            state="csrf-state",
            callback_mode="loopback",
            callback_path="/auth/callback",
            flow_state={"verifier": "..."},
        )

    async def auth_complete(self, req: AuthCompleteRequest) -> AuthTokens:
        # 使用 req.code / req.redirect_url + req.flow_state["verifier"] 换取令牌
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
        # 由 Core 按 provider 粒度的 asyncio.Lock 保障单飞（single-flight）刷新
        return AuthTokens(access_token="new-access", refresh_token="new-refresh")

    async def resolve_request(self, req: ProviderResolveRequest) -> ResolvedProviderRequest:
        # 仅含元数据（provider_id, model, tokens, settings, thread_id, cache_key）——绝不传入 messages！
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

若上游返回 **HTTP 401**，`RetryingPluginNativeTransport` 会自动触发一次单飞 `auth_refresh`、使元数据缓存失效、重绑请求头并重发一次补全请求。

---

## 9.4 档位 B：`custom_transport` 与动态协议下拉框

在 `[[capabilities.providers]]` 中配置 `mode = "custom_transport"`、`protocol_id = "my_wire_v1"`、`protocol_label = "My Wire v1"` 与 `register_wire_format = true`，并实现 `stream_complete`：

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

启用该插件后，`provider.list()["protocols"]` 会动态包含 `"my_wire_v1"`，用户在桌面端「新增供应商 / API 设置」的 **协议格式** 下拉菜单中即可直接选用。若依赖插件被禁用或卸载，受影响的自定义供应商会标记 `missing_protocol_plugin = true`，解析时明确报错提示恢复插件。

---

## 9.5 OAuth 令牌隔离与生命周期

- `tobi-app-server` 将插件 OAuth 凭据独立写入加密凭据存储的 `__oauth__:<provider>` 键下，并以纯 ASCII `oauth_b64:...` 编码（保证 macOS Keychain 等后端兼容）。
- 普通 `load_credentials()` 绝不暴露 `__oauth__:*` 条目；增删普通 API Key 也不会覆盖或破坏已存储的 OAuth 令牌。
- `plugin.disable` 会保留持久化 OAuth 令牌以便重新启用时免重新登录；`provider.auth.logout`（调用 `auth_revoke`）与 `plugin.uninstall` 会彻底清理相关令牌。
- 在 Tobi Desktop 中，「模型供应商」面板直接提供 OAuth / Device Code 登录态管理及跳转所属插件的入口；「插件」面板则展示插件注册的供应商徽标、实时登录状态与一键配置跳转。

---

**上一页：** [← 第 8 章：测试、热重载、插件市场与 Kernel Tier](marketplace.md) · **下一页：** [插件参考手册 →](../reference.md)
