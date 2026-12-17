---
name: tobi-plugin-dev
description: Author, test, reload, and package Tobi Stable Tier plugins (`tobi-plugin.toml` + `tobi_plugin_sdk`) across backend tools/commands/RPCs, proxied sandboxes, Declarative UI, sandboxed WebViews, pure-data themes, Hierarchical Slot Tree companions, and Git marketplaces. Load whenever creating, modifying, debugging, or reviewing a Tobi plugin.
---

# Tobi Plugin Development Skill (`plugin_api = "1"`)

## 1. Capability Decision Matrix

| Need | Manifest Section | Entry / SDK API |
|---|---|---|
| LLM tool | `[capabilities.backend]` | `@app.tool(name, description, input_schema)` -> `ToolResult` |
| Human `/slash` command | `[capabilities.backend]` | `@app.command(name, description, args_schema, aliases)` -> `CommandResult` |
| Plugin RPC (`ext.<pub>.<name>.<m>`) | `[capabilities.backend]` | `@app.rpc(method)` -> `dict` / JSON-serializable |
| Container / Cloud / OS sandbox | `[capabilities.sandbox]` | `SandboxBackend` + `SandboxSession` (or `@app.sandbox_backend`) |
| Pure-Python UI | `[capabilities.frontend.declarative_views]` + `[capabilities.backend]` | `@app.view(view_id, slot, ...)` -> `PluginUiTree` |
| Custom HTML/JS/Canvas UI | `[capabilities.frontend.webview_slots]` | Pre-built `ui_dist/` + `window.postMessage` Bridge v1 |
| Pure-data color theme | `[[capabilities.themes]]` | JSON token file (zero Python host process) |
| Automation event trigger | `[[capabilities.triggers]]` | `@app.trigger(event_type)` + `await ctx.host.emit_trigger(...)` |
| Automation delivery sink | `[[capabilities.sinks]]` | `@app.sink(sink_id)` -> `SinkResult` |
| Unified `@prefix:` mention provider | `[[capabilities.mentions]]` | `@app.mention_provider(prefix)` -> `MentionItem[]` / `MentionContent` |
| Model Provider / Wire Format | `[[capabilities.providers]]` | `ProviderPlugin` (`resolve_request` for Tier A `native_adapter`; `stream_complete` for Tier B `custom_transport`) |
| Bundled Agent Skill | `[capabilities.skills]` | `paths = ["skills/<name>/SKILL.md"]` |

---

## 2. Hard Invariants Checklist

- **Zero Core/Harness Imports:** Import **only** `tobi_plugin_sdk` (stdlib + Pydantic v2). NEVER import `tobi_harness` or `tobi_core`.
- **Forward Compatibility:** Every custom DTO inherits `SdkModel` (`ConfigDict(extra="ignore")`).
- **Declarative UI Loader Rule:** `tobi-plugin-host` loads `PluginApp` from `[capabilities.backend].entry` — always declare `[capabilities.backend].entry` when using `@app.view`.
- **Sandboxed WebView Rule:** Ship pre-built static `ui_dist/` (zero runtime Node/Vite). Expect `<iframe sandbox="allow-scripts" referrerpolicy="no-referrer">` with `connect-src 'none'` — route all external HTTP calls through Python `@app.rpc` + `tobi:rpc`. NEVER rely on `allow-same-origin` or `allow-top-navigation`.
- **Protected Core Slots:** NEVER target `core.*` (`core.approval_modal`, `core.permission_dialog`, `core.secrets_input`, `core.auth_prompt`) or another plugin's `ext.*` slot — rejected with `-32012 PLUGIN_PERMISSION_DENIED`.
- **Keyed Slots:** `slot_mode = "keyed"` REQUIRES a non-empty `slot_key` (`-32602` otherwise).
- **Allowlisted Secrets Only:** `tobi-plugin-host` scrubs `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `AWS_*`, `GITHUB_TOKEN`. Declare secrets in `[secrets.*]` and read via `ctx.get_secret("KEY")`.
- **Provider Plugin Rules (`[[capabilities.providers]]`):** Requires `[permissions].provider_register = true`. Keep Tier A `resolve_request` strictly metadata-only (Core never passes `messages`; reuse native transports so KV caches stay warm). Declare `protocol_id` when `mode = "custom_transport"` and `register_wire_format = true`. Never collide with built-in preset names (`openai`, `anthropic`, etc.) or built-in protocol IDs (`openai_responses`, `openai_chat`, `anthropic_messages`, `gemini`). Core owns ephemeral `127.0.0.1` loopback HTTP callbacks — or dual-stack `127.0.0.1` + `::1` when `AuthStartResult(callback_host="localhost")` — and persists encrypted OAuth tokens isolated under `__oauth__:<provider>`.
- **Honest Sandbox Capabilities:** Only list policies in `supported_policies` that the sandbox genuinely enforces; set `supports_network_isolation` / `supports_ro_git` to `true` only if enforced.
- **Marketplace Pinning:** `index.json` `git` sources MUST include a full 40-char hex `commit` SHA; `wheel`/`tarball` MUST include a 64-char `sha256`. Branch tips without a commit SHA are rejected.
- **Frozen Toolset & `/reload`:** `plugin.reload` / `/reload` reloads runtime plugins/themes/slots with zero KV-cache penalty; active threads keep their frozen toolset until `/reload --apply` (`thread.reload`), `/clear`, or a new thread.

---

## 3. Canonical `tobi-plugin.toml` Template

```toml
[plugin]
id = "publisher/plugin-name"        # lowercase [a-z0-9-]+/[a-z0-9-]+
name = "Human Readable Name"
version = "0.1.0"                   # SemVer MAJOR.MINOR.PATCH
description = "Concise summary."
# icon = "assets/logo.svg"          # Optional logo: relative .svg/.png/.webp/.jpg/.gif/.ico (<=256 KiB), https://, data:image/...;base64,..., or Material icon name
license = "Apache-2.0"
tier = "stable"                     # "stable" (default) | "kernel"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.backend]
entry = "pkg_name.plugin:app"
tools = ["my_tool"]
commands = ["my-cmd"]
# rpc_namespace = "ext.publisher.plugin-name"

[permissions]
fs_read = false
fs_write = false
network_hosts = []
spawn_subprocesses = false
sandbox_exec = false
rpc_read_thread = false
rpc_write_thread = false
kernel_in_process = false
theme_override = false
provider_register = false
```

---

## 4. Copy-Pasteable Minimal Skeletons

### Backend (`tools`, `commands`, `rpcs`, `settings`, `secrets`)

```python
from __future__ import annotations

from tobi_plugin_sdk import (
    CommandContext,
    CommandResult,
    PluginApp,
    RpcContext,
    ToolContext,
    ToolResult,
)

app = PluginApp()


@app.tool(
    name="my_tool",
    description="Describe when the model should call this tool.",
    input_schema={
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
    },
)
async def my_tool(ctx: ToolContext, args: dict) -> ToolResult:
    api_key = ctx.get_secret("MY_API_KEY")
    mode = ctx.get_setting("mode", "fast")
    if ctx.host is not None:
        await ctx.host.log("running my_tool", level="info", mode=mode)
    return ToolResult(ok=True, output=f"query={args['query']} mode={mode} key={bool(api_key)}")


@app.command(name="my-cmd", description="Slash command.", aliases=("mc",))
async def my_cmd(ctx: CommandContext, args: str = "") -> CommandResult:
    return CommandResult(ok=True, output=f"args={args!r}")


@app.rpc("status")
async def status_rpc(ctx: RpcContext, params: dict) -> dict:
    return {"ok": True, "params": params}
```

### Automation Triggers & Delivery Sinks

```python
from __future__ import annotations

from tobi_plugin_sdk import PluginApp, RunDeliveryPayload, SinkContext, SinkResult

app = PluginApp()


@app.trigger("acme.ci_failed", title="CI Failed")
def ci_failed_trigger() -> None:
    pass


@app.sink("acme-notify", title="Acme Notifier")
async def notify_sink(ctx: SinkContext, payload: RunDeliveryPayload) -> SinkResult:
    # Emit triggers from any async handler via:
    # await ctx.host.emit_trigger("acme.ci_failed", {"branch": "main"}, dedup_key="ci:main")
    return SinkResult(ok=True, message=f"[{payload.status}] {payload.automation_name}")
```

### `@` Mention Provider (`[[capabilities.mentions]]`)

```python
from __future__ import annotations

from tobi_plugin_sdk import MentionContent, MentionContext, MentionItem, PluginApp

app = PluginApp()


@app.mention_provider("docs", title="Docs", description="Search via @docs:<query>.")
class DocsMentionProvider:
    async def search(self, ctx: MentionContext, query: str) -> list[MentionItem]:
        return [MentionItem(id="intro", label="Intro Guide", prefix=ctx.prefix)]

    async def resolve(self, ctx: MentionContext, item_id: str) -> MentionContent:
        return MentionContent(id=item_id, label="Intro Guide", text="Resolved markdown content.")
```

### Proxied Sandbox (`SandboxBackend` + `SandboxSession`)

*(See bundled [references/sandbox-api.md](references/sandbox-api.md) for complete `SandboxBackend` + `SandboxSession` + `port_forward` + `workbench.left_rail` / `settings.section` / `inspector.tabs` management view skeletons.)*

```python
from __future__ import annotations

import uuid
from tobi_plugin_sdk import (
    CheckpointRef,
    ExecRequest,
    ExecResult,
    FsEntry,
    FsStat,
    GitDiff,
    GitStatus,
    PortForwardInfo,
    PortForwardRequest,
    SandboxBackend,
    SandboxSession,
    SandboxSessionInfo,
    SessionCreateRequest,
)


class MySession(SandboxSession):
    def __init__(self, session_id: str, backend_id: str) -> None:
        self.session_id = session_id
        self.backend_id = backend_id
        self.fs_mode = "proxied"

    async def status(self) -> SandboxSessionInfo:
        return SandboxSessionInfo(
            session_id=self.session_id,
            backend_id=self.backend_id,
            state="ready",
            fs_mode=self.fs_mode,
            **self.detected_fs_capabilities(),
        )

    async def exec(self, req: ExecRequest) -> ExecResult:
        return ExecResult(exit_code=0, stdout="", stderr="")

    async def fs_list(self, path: str = ".") -> list[FsEntry]: ...
    async def fs_stat(self, path: str) -> FsStat: ...
    async def fs_read(self, path: str, *, binary: bool = False) -> bytes | str: ...
    async def fs_write(self, path: str, content: bytes | str) -> None: ...
    async def fs_delete(self, path: str) -> bool: ...
    async def git_status(self) -> GitStatus: ...
    async def git_diff(
        self, *, staged: bool = False, path: str | None = None, base: str | None = None
    ) -> GitDiff: ...
    async def checkpoint_create(self, turn_id: str) -> CheckpointRef: ...
    async def checkpoint_restore(self, checkpoint_id: str) -> bool: ...
    async def port_forward(self, req: PortForwardRequest) -> PortForwardInfo: ...
    async def port_unforward(self, forward_id: str) -> bool: ...
    async def port_list(self) -> list[PortForwardInfo]: ...


class MyBackend(SandboxBackend):
    backend_id = "my-sandbox"
    kind = "remote_cloud"
    fs_mode = "proxied"
    supported_policies = ["workspace-write"]
    supports_port_forward = True

    async def create_session(self, req: SessionCreateRequest) -> SandboxSession:
        return MySession(f"sbx_{uuid.uuid4().hex[:10]}", self.backend_id)
```

*(Omit `fs_apply_patch`, `fs_grep`, `fs_glob` to use `tobi-harness` automatic fallback, or implement them for single-RTT performance. `port_forward` MUST bind to loopback `127.0.0.1` / `localhost` / `::1`, and `tobi-plugin-host` automatically unforwards active tunnels on `destroy`.)*

### Declarative UI (`PluginUiTree` v1 + Slot Tree)

```python
from __future__ import annotations

from tobi_plugin_sdk import (
    PluginApp,
    PluginUiTree,
    UiActionEvent,
    UiActionResponse,
    UiEffect,
    ViewContext,
    button,
    card,
    stack,
    text,
)

app = PluginApp()


@app.view("panel", slot="workbench.side_panel", title="Panel", default_pinned=True, order=50)
class PanelView:
    async def render(self, ctx: ViewContext) -> PluginUiTree:
        return PluginUiTree(
            view_id="panel",
            title="Panel",
            root=stack(card(text("Ready", variant="body"), title="Status"), button("ping", "Ping")),
        )

    async def on_action(self, ctx: ViewContext, action: UiActionEvent) -> UiActionResponse:
        return UiActionResponse(
            tree=await self.render(ctx),
            effects=[UiEffect(kind="notify", payload={"message": f"Handled {action.action_id}"})],
        )
```

- **Keyed Tool Renderer:** `@app.view("my-card", slot="conversation.tool_call", slot_mode="keyed", slot_key="my_tool")` (use `slot_mode="chain"` + `PluginUiTree(..., handled=False)` to delegate fallback).
- **Primitives (19):** `stack`, `row`, `card`, `tabs`, `divider`, `text`, `markdown`, `code_block`, `diff_view`, `table`, `badge`, `key_value`, `progress`, `empty_state`, `input_field`, `select`, `toggle`, `button`, `action_bar`.

### WebView Bridge v1 (`ui_dist/index.html`) + Pure-Data Themes

- **WebView (`window.postMessage`):** Emit `{ type: "tobi:ready" }` on load; listen for `tobi:theme`, `tobi:context`, `tobi:activity` (`agent_state`, `tool_kind`, `kv_hit_rate`, `ttl_expired`), `tobi:rpc:response`; send `tobi:rpc`, `tobi:notify`, `tobi:open_external` (`https://` only).
- **Pure-Data Theme (`[[capabilities.themes]]`):** Point `file = "themes/my-theme.json"` with `{"name", "appearance": "light"|"dark", "tokens": {"--primary": "#...", ...}, "ansi": {...}, "syntax": {...}}`. Only 48 allowlisted `--*` tokens and safe CSS values (no `url(`, `expression(`, `javascript:`, `@import`, `;`, `{`, `}`).

### Model Provider & Custom Wire Format (`[[capabilities.providers]]`)

*(See bundled [references/provider-api.md](references/provider-api.md) for complete DTO schemas, `[[capabilities.providers]]` manifest fields, and all `protocol_options` keys.)*

```python
from tobi_plugin_sdk import (
    AuthCompleteRequest,
    AuthRefreshRequest,
    AuthStartRequest,
    AuthStartResult,
    AuthTokens,
    CustomTransportRequest,
    CustomTransportResponse,
    ProviderPlugin,
    ProviderResolveRequest,
    ResolvedProviderRequest,
)


class MyProvider(ProviderPlugin):
    async def auth_start(self, req: AuthStartRequest) -> AuthStartResult:
        return AuthStartResult(
            kind="oauth_pkce",
            auth_url="https://...",
            state="csrf",
            callback_host="localhost",  # "127.0.0.1" (default) | "localhost" (dual-stack 127.0.0.1 + ::1)
            callback_port=1455,  # optional fixed port (1024..65535); omit for ephemeral + 2-phase auth_url
        )

    async def auth_complete(self, req: AuthCompleteRequest) -> AuthTokens:
        return AuthTokens(access_token="...", refresh_token="...", account_label="user@example.com")

    async def auth_refresh(self, req: AuthRefreshRequest) -> AuthTokens:
        return AuthTokens(access_token="new-...", refresh_token="new-ref")

    # Tier A (native_adapter): metadata only (NO messages)
    async def resolve_request(self, req: ProviderResolveRequest) -> ResolvedProviderRequest:
        tok = req.tokens.access_token if req.tokens else ""
        return ResolvedProviderRequest(
            protocol="openai_responses",
            api_base="https://api.example/v1",
            headers={"Authorization": f"Bearer {tok}"},
            protocol_options={"force_stream": True, "strip_body_keys": ["temperature"]},
        )

    # Tier B (custom_transport): implement stream_complete + register_wire_format=true
    async def stream_complete(self, req: CustomTransportRequest) -> CustomTransportResponse:
        await self.emit_text_delta(req.request_id, "Hi")
        return CustomTransportResponse(text="Hi", prompt_tokens=10, completion_tokens=2)
```

---

## 5. Testing, Installing & Reloading

```bash
# Scaffold & locate the bundled tobi_plugin_sdk (works even in packaged Desktop installs)
tobi plugin init my-plugin
tobi plugin sdk-path --json

# Run unit tests via PluginApp helpers (call_tool, call_command, call_rpc, render_view, handle_view_action)
PYTHONPATH="$(tobi plugin sdk-path)" pytest   # PowerShell: $env:PYTHONPATH = (tobi plugin sdk-path); pytest

# Install locally & inspect
tobi plugin install --local ./my-plugin -y
tobi plugin list
tobi -d plugins

# Reload cleanly (CLI or in-chat slash commands)
tobi plugin reload
# In chat:
#   /reload          -> runtime reload (plugins, themes, slots, commands; 0 KV penalty)
#   /reload --apply  -> calls thread.reload: forks continuation thread preserving history + compacted context + sandbox
```

---

## 6. Further Reference

- Self-contained Sandbox Plugin, Port Forwarding & Management UI reference (bundled next to `SKILL.md`): [references/sandbox-api.md](references/sandbox-api.md)
- Self-contained Provider Plugin & `protocol_options` API reference (bundled next to `SKILL.md`): [references/provider-api.md](references/provider-api.md)
- On-disk `tobi_plugin_sdk` sources & file list on any install: `tobi plugin sdk-path --json`
- Full schema, SDK DTOs, 16 canonical slots, 48 theme tokens & error codes *(source checkouts)*: [docs/plugins/reference.md](../../docs/plugins/reference.md)
- Specification *(source checkouts)*: [docs/PLUGINS.md](../../docs/PLUGINS.md)
- Frozen conformance examples *(source checkouts)*: [plugins/golden-v1/](../../plugins/golden-v1/)
