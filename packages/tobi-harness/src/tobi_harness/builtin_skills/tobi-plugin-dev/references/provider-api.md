# Tobi Provider Plugin API Reference (`plugin_api = "1"`)

Self-contained reference for authoring Stable Tier Provider Plugins (`[[capabilities.providers]]`) using `tobi_plugin_sdk`. No Tobi monorepo checkout or binary extraction required.

---

## 1. Locating `tobi_plugin_sdk` & Running Tests Offline

On packaged Desktop / CLI installs, inspect the on-disk SDK path without starting a server:

```bash
tobi plugin sdk-path          # prints the PYTHONPATH directory containing tobi_plugin_sdk/
tobi plugin sdk-path --json   # prints { pythonpath, package_dir, version, files }
```

Run plugin unit tests (`pytest`) against the packaged SDK:

```bash
# macOS / Linux (Bash/Zsh)
PYTHONPATH="$(tobi plugin sdk-path)" pytest

# Windows (PowerShell)
$env:PYTHONPATH = (tobi plugin sdk-path); pytest
```

> Never import `tobi_harness` or `tobi_core` inside a Stable Tier plugin (`tobi-plugin-host` isolates plugins to `tobi_plugin_sdk`, stdlib, and Pydantic v2).

---

## 2. Manifest Schema (`[[capabilities.providers]]` + `[permissions]`)

Provider registration requires `[permissions].provider_register = true`.

```toml
[permissions]
provider_register = true
network_hosts = ["api.example.com"]   # Optional: declare outbound hosts accessed by the plugin

[[capabilities.providers]]
entry = "my_pkg.provider:MyProvider"  # Required: module:Class subclassing ProviderPlugin
provider_id = "my-provider"           # Regex ^[a-z0-9][a-z0-9_-]*$; required unless protocol_id is set
label = "My Subscription"             # Human-readable label shown in UI / CLI
mode = "native_adapter"               # "native_adapter" | "custom_transport" | "agent_bridge"
protocol = "openai_responses"         # Built-in target protocol (or custom protocol hint)
# protocol_id = "my-wire"             # Regex ^[a-z0-9][a-z0-9_-]*$; required when register_wire_format = true
# protocol_label = "My Wire Format"
# register_wire_format = false        # True only for mode = "custom_transport" registering a new format
billing_mode = "subscription"         # "subscription" | "pay_as_you_go" | "self_hosted"
profile = "frontier-cloud"            # "frontier-cloud" | "midtier-fast" | "local-vllm"
auth_modes = ["oauth_pkce"]           # Any subset of: "oauth_pkce", "device_code", "api_key", "external_cli", "none"
default_model = "my-model"
default_api_base = "https://api.example.com/v1"
requires_api_key = false
docs_url = "https://docs.example.com"
supports_model_discovery = true
supports_custom_transport = false
```

### Manifest Validation Rules (`ProviderContributionSpec`)

| Field | Type / Literal | Default | Validation / Notes |
|---|---|---|---|
| `entry` | `str` | *(required)* | Dotted `module.path:ClassName` |
| `provider_id` | `str` | `""` | Lowercased; `^[a-z0-9][a-z0-9_-]*$`. Must not collide with built-in preset IDs (`openai`, `anthropic`, etc.). |
| `label` | `str` | `""` | Display label |
| `mode` | `"native_adapter" \| "custom_transport" \| "agent_bridge"` | `"native_adapter"` | Tier A (`native_adapter`) or Tier B (`custom_transport`); `agent_bridge` reserved |
| `protocol` | `str` | `"openai_responses"` | Native protocol target |
| `protocol_id` | `str \| None` | `None` | Lowercased; `^[a-z0-9][a-z0-9_-]*$`. Must not collide with `openai_responses`, `openai_chat`, `anthropic_messages`, `gemini`. |
| `protocol_label` | `str` | `""` | UI format dropdown label when `register_wire_format = true` |
| `register_wire_format` | `bool` | `false` | Requires `mode == "custom_transport"` and non-empty `protocol_id` |
| `billing_mode` | `"subscription" \| "pay_as_you_go" \| "self_hosted"` | `"pay_as_you_go"` | Cost-gating billing category |
| `profile` | `"frontier-cloud" \| "midtier-fast" \| "local-vllm"` | `"frontier-cloud"` | `ModelCapabilityProfile` default |
| `auth_modes` | `list[ProviderAuthMode]` | `["oauth_pkce"]` | `"oauth_pkce"`, `"device_code"`, `"api_key"`, `"external_cli"`, `"none"` |
| `default_model` | `str` | `""` | Fallback model ID |
| `default_api_base` | `str` | `""` | Default upstream base URL |
| `requires_api_key` | `bool` | `true` | Set `false` for OAuth/subscription presets |
| `docs_url` | `str` | `""` | Optional documentation URL |
| `supports_model_discovery` | `bool` | `true` | Enables `list_models` discovery |
| `supports_custom_transport` | `bool` | `false` | Tier B capability hint |

Note: Either `provider_id` or `protocol_id` MUST be non-empty.

---

## 3. SDK DTO Signatures (`tobi_plugin_sdk.provider`)

All DTOs inherit `SdkModel` (`ConfigDict(extra="ignore")`).

```python
ProviderMode = Literal["native_adapter", "custom_transport", "agent_bridge"]
ProviderAuthMode = Literal["oauth_pkce", "device_code", "api_key", "external_cli", "none"]
CallbackHost = Literal["127.0.0.1", "localhost"]
NativeProtocolName = Literal["openai_responses", "openai_chat", "anthropic_messages", "gemini"]
```

### Authentication DTOs

- **`AuthTokens`** *(persisted encrypted by Core under `__oauth__:<provider_id>`)*:
  - `access_token: str`
  - `refresh_token: str | None = None`
  - `expires_at: float | None = None` *(Unix epoch seconds; Core refreshes proactively within 60s skew)*
  - `account_id: str | None = None`
  - `account_label: str | None = None`
  - `extra: dict[str, Any] = {}`
- **`AuthStartRequest`**:
  - `provider_id: str`
  - `mode: ProviderAuthMode = "oauth_pkce"`
  - `callback_url: str | None = None` *(populated on 2nd pass if 1st pass returned `auth_url=None`)*
  - `settings: dict[str, Any] = {}`
- **`AuthStartResult`**:
  - `kind: ProviderAuthMode = "oauth_pkce"`
  - `auth_url: str | None = None`
  - `state: str | None = None`
  - `callback_mode: Literal["loopback", "manual_paste", "both"] = "both"`
  - `callback_host: CallbackHost = "127.0.0.1"` *(use `"localhost"` for dual-stack `127.0.0.1` + `::1` and `http://localhost:<port><path>`)*
  - `callback_port: int | None = None` *(`1024..65535`, or `None`/`0` for OS ephemeral port)*
  - `callback_path: str = "/auth/callback"`
  - `verification_uri: str | None = None` *(Device Code)*
  - `user_code: str | None = None` *(Device Code)*
  - `interval_s: int = 5`
  - `expires_in_s: int = 600` *(minimum clamped to 30s by Core)*
  - `flow_state: dict[str, Any] = {}` *(e.g., PKCE `code_verifier`, `device_code`, returned verbatim in `auth_complete` / `auth_poll`)*
  - `cli_hint: str | None = None`
- **`AuthCompleteRequest`**:
  - `provider_id: str`
  - `mode: ProviderAuthMode = "oauth_pkce"`
  - `code: str | None = None`
  - `state: str | None = None`
  - `redirect_url: str | None = None`
  - `callback_url: str | None = None` *(Core's effective callback URL, e.g., `http://localhost:1455/auth/callback`)*
  - `flow_state: dict[str, Any] = {}`
  - `settings: dict[str, Any] = {}`
- **`AuthPollRequest`**: `provider_id: str`, `flow_state: dict[str, Any] = {}`, `settings: dict[str, Any] = {}`
- **`AuthPollResult`**:
  - `status: Literal["pending", "completed", "failed", "expired"] = "pending"`
  - `tokens: AuthTokens | None = None`
  - `error: str | None = None`
  - `interval_s: int | None = None`
- **`AuthRefreshRequest`**: `provider_id: str`, `tokens: AuthTokens`, `settings: dict[str, Any] = {}`
- **`AuthRevokeRequest`**: `provider_id: str`, `tokens: AuthTokens | None = None`, `settings: dict[str, Any] = {}`
- **`AuthStatusRequest`**: `provider_id: str`, `settings: dict[str, Any] = {}`
- **`AuthStatusResult`**: `authenticated: bool = False`, `mode: str | None = None`, `account_id: str | None = None`, `account_label: str | None = None`, `expires_at: int | None = None`, `needs_reauth: bool = False`, `detail: str | None = None`

### Request Resolution, Model Discovery & Custom Transport DTOs

- **`ProviderResolveRequest`** *(strictly metadata-only — never includes `messages`)*:
  - `provider_id: str`
  - `model: str`
  - `tokens: AuthTokens | None = None`
  - `settings: dict[str, Any] = {}`
  - `thread_id: str = ""`
  - `cache_key: str | None = None`
- **`ResolvedProviderRequest`**:
  - `protocol: NativeProtocolName = "openai_responses"`
  - `api_base: str`
  - `headers: dict[str, str] = {}`
  - `extra_body: dict[str, Any] = {}`
  - `protocol_options: dict[str, Any] = {}`
  - `cache_ttl_s: int = 300` *(in-memory resolve cache TTL; set `0` to resolve per turn)*
- **`ModelListRequest`**:
  - `provider_id: str = ""`, `protocol_id: str = ""`, `tokens: AuthTokens | None = None`, `api_base: str = ""`, `api_key: str = ""`, `settings: dict[str, Any] = {}`
- **`ProviderModelInfo`**:
  - `id: str`, `name: str = ""`, `owned_by: str = ""`, `context_window: int | None = None`, `max_input_tokens: int | None = None`, `max_output_tokens: int | None = None`, `capabilities: dict[str, Any] | None = None`
- **`QuotaWindow`**:
  - `label: str`, `used_percent: float | None = None`, `remaining_percent: float | None = None`, `used: float | None = None`, `limit: float | None = None`, `unit: str = ""`, `reset_at: float | None = None`, `detail: str | None = None`
- **`ProviderQuotaRequest`**:
  - `provider_id: str`, `tokens: AuthTokens | None = None`, `settings: dict[str, Any] = {}`, `response_headers: dict[str, str] = {}` *(latest captured `x-codex-*` / `x-ratelimit-*` / `anthropic-ratelimit-*` / `retry-after` headers)*
- **`ProviderQuotaResult`**:
  - `supported: bool = True`, `plan_label: str | None = None`, `windows: list[QuotaWindow] = []`, `note: str | None = None`, `fetched_at: float | None = None`, `cache_ttl_s: int = 60`
- **`CustomTransportToolCall`**:
  - `id: str`, `name: str`, `arguments: dict[str, Any] = {}`, `thought_signature: str | None = None`, `raw_arguments: str | None = None`, `parse_error: str | None = None`
- **`CustomTransportRequest`**:
  - `request_id: str`, `provider_id: str = ""`, `protocol_id: str = ""`, `model: str`, `messages: list[dict[str, Any]] = []`, `system_prompt: str = ""`, `tools: list[dict[str, Any]] = []`, `max_tokens: int = 8192`, `temperature: float = 0.2`, `timeout_s: float = 180.0`, `cache_key: str | None = None`, `effort: str | None = None`, `disable_tools: bool = False`, `api_base: str = ""`, `api_key: str = ""`, `tokens: AuthTokens | None = None`, `extra_body: dict[str, Any] = {}`, `settings: dict[str, Any] = {}`, `stream: bool = True`
- **`CustomTransportResponse`**:
  - `text: str = ""`, `tool_calls: list[CustomTransportToolCall] = []`, `reasoning_content: str | None = None`, `content_blocks: list[dict[str, Any]] = []`, `prompt_tokens: int = 0`, `cached_tokens: int = 0`, `uncached_tokens: int = 0`, `cache_write_tokens: int = 0`, `completion_tokens: int = 0`, `stop_reason: str | None = None`, `truncated: bool = False`, `raw: dict[str, Any] = {}`

---

## 4. `ProviderPlugin` Lifecycle Methods

Subclass `ProviderPlugin`. Instance attributes injected by `tobi-plugin-host`: `self.provider_id`, `self.protocol_id`, `self.settings`, `self.secrets`, `self.permissions`, `self.host`.

- `async def auth_start(self, req: AuthStartRequest) -> AuthStartResult`
- `async def auth_complete(self, req: AuthCompleteRequest) -> AuthTokens`
- `async def auth_poll(self, req: AuthPollRequest) -> AuthPollResult` *(Device Code only)*
- `async def auth_refresh(self, req: AuthRefreshRequest) -> AuthTokens` *(called under Core `asyncio.Lock` single-flight)*
- `async def auth_revoke(self, req: AuthRevokeRequest) -> None`
- `async def auth_status(self, req: AuthStatusRequest) -> AuthStatusResult`
- `async def resolve_request(self, req: ProviderResolveRequest) -> ResolvedProviderRequest` *(Tier A `native_adapter`)*
- `async def list_models(self, req: ModelListRequest) -> list[ProviderModelInfo]`
- `async def get_quota(self, req: ProviderQuotaRequest) -> ProviderQuotaResult` *(optional subscription / rate-limit usage reporting; Core also captures `x-codex-*` / `x-ratelimit-*` / `anthropic-ratelimit-*` headers automatically as fallback)*
- `async def stream_complete(self, req: CustomTransportRequest) -> CustomTransportResponse` *(Tier B `custom_transport`)*
- Streaming helpers for Tier B:
  - `await self.emit_text_delta(req.request_id, text)`
  - `await self.emit_reasoning_delta(req.request_id, text)`

---

## 5. Whitelisted `protocol_options` Keys (Core Native Transports)

| Key | Type | Effect on Core Transport |
|---|---|---|
| `endpoint_path` | `str` | Overrides endpoint path (`openai_responses`, `openai_chat`, `anthropic_messages`): full `http(s)://...` URL, or relative path joined onto `api_base.rstrip("/")`. |
| `force_stream` | `bool` | Forces non-streaming `complete_sync()` calls through `complete_stream_sync()` SSE (all 4 native protocols). |
| `force_store_false` | `bool` | Sets `"store": False` in the outgoing JSON payload (`apply_protocol_payload_options`). |
| `instructions_from_system` | `bool` | Ensures `"instructions"` is populated from `req.system_prompt` (falling back to `"You are a helpful coding assistant."`) when absent. |
| `strip_body_keys` | `list[str]` | Pops named top-level keys from the outgoing JSON payload after merging `extra_body` (e.g., `["max_output_tokens", "temperature"]`). |
| `omit_x_api_key` | `bool` | Omits the default `x-api-key` header on `anthropic_messages` when using `Authorization: Bearer ...` headers instead. |

---

## 6. OAuth Loopback & Token Lifecycle Details

1. **Loopback Host & IPv6 Dual-Stack:**
   - Default `callback_host = "127.0.0.1"` binds IPv4 `127.0.0.1:<port>` and passes `http://127.0.0.1:<port><callback_path>` as `callback_url`.
   - Set `callback_host = "localhost"` when an OAuth client strictly requires `http://localhost:<port><callback_path>` (such as OpenAI/Codex public clients). Core binds `127.0.0.1:<port>` plus best-effort IPv6 `::1:<port>` so macOS/Windows `localhost` resolution connects cleanly.
2. **1-Phase vs 2-Phase Ephemeral Port Allocation:**
   - Fixed port (e.g., `callback_port = 1455`, `callback_host = "localhost"`): return `auth_url` directly on the first `auth_start()` call.
   - Ephemeral port (`callback_port = None` or `0`): return `auth_url = None` on the first `auth_start()` call; Core binds an ephemeral port and immediately calls `auth_start()` a second time with `req.callback_url` filled in so the plugin builds `auth_url` with the allocated `redirect_uri`.
3. **Storage, Refresh & 401 Retry:**
   - Tokens returned by `auth_complete` / `auth_poll` are saved encrypted in Core credential storage under `__oauth__:<provider_id>`.
   - `ensure_fresh_tokens()` automatically refreshes tokens within `expires_at - 60s` behind a per-provider `asyncio.Lock` and preserves existing `refresh_token` if the refresh response omits it.
   - Tier A `RetryingPluginNativeTransport` intercepts HTTP `401`, invalidates the resolve cache, calls `auth_refresh`, rebuilds headers/config, and retries the request once before marking `needs_reauth`.
