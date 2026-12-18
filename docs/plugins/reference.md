---
title: Plugin Reference
description: Scannable reference for tobi-plugin.toml, tobi_plugin_sdk APIs & DTOs, Hierarchical Slot Tree, 19 UI primitives, 48 theme tokens, Bridge v1, CLI, RPCs, and error codes.
---

# Tobi Plugin Reference

For full wire-protocol rationale and architecture diagrams, see [PLUGINS.md](../PLUGINS.md) and [PROTOCOL.md](../PROTOCOL.md).

---

## 1. `tobi-plugin.toml` Manifest Schema

| Section / Field | Type | Default / Req | Description |
|---|---|---|---|
| `[plugin].id` | `str` | **Required** | `<publisher>/<name>` in lowercase `[a-z0-9-]+/[a-z0-9-]+` |
| `[plugin].name` | `str` | `""` | Human display name |
| `[plugin].version` | `str` | **Required** | SemVer `MAJOR.MINOR.PATCH` |
| `[plugin].icon` | `str \| None` | `None` | Plugin logo: relative image path (`.svg`/`.png`/`.webp`/`.jpg`/`.gif`/`.ico`, ≤256 KiB), `https://` URL, safe `data:image/...;base64,...` URI, or Material icon name |
| `[plugin].license` | `str` | `"Apache-2.0"` | SPDX license identifier |
| `[plugin].tier` | `"stable" \| "kernel"` | `"stable"` | Runtime isolation tier |
| `[plugin].plugin_api` | `str` | `"1"` | Stable Tier wire protocol major version |
| `[plugin].python_requires` | `str` | `">=3.11"` | Minimum Python version |
| `[plugin].dependencies` | `list[str]` | `[]` | PEP 508 packages resolved into `~/.tobi/plugin-env/` |
| `[capabilities.backend]` | object | Optional | `entry` (`"mod:app"`), `tools`, `commands`, `rpc_namespace` |
| `[capabilities.sandbox]` | object | Optional | `entry`, `backend_id`, `kind`, `fs_mode`, `supported_policies`, `supports_*` |
| `[capabilities.frontend]` | object | Optional | `declarative_views[]` (`id`, `slot`, `slot_mode`, `slot_key`, `order`, `title`, `icon`, `default_pinned`, `settings_group`), `webview_slots[]` (`assets_dir`, `entry_html`, ...), and `tui_frontends[]` (`id`, `runtime`: `"python"\|"native"`, `modes`, `entry`/`command`) |
| `[[capabilities.themes]]` | list | Optional | Pure-data themes (`id`, `name`, `appearance`: `"light"\|"dark"`, `file`, `description`) |
| `[[capabilities.triggers]]` | list | Optional | Automation trigger events (`event_type`, `title`, `description`, `payload_schema`) |
| `[[capabilities.sinks]]` | list | Optional | Automation delivery sinks (`sink_id`, `title`, `description`, `config_schema`) |
| `[[capabilities.mentions]]` | list | Optional | `@prefix:` mention providers (`prefix` `[a-z0-9][a-z0-9_-]*`, `title`, `description`, `icon`) |
| `[[capabilities.providers]]` | list | Optional | Model providers & wire-format plugins (`entry`, `provider_id`, `label`, `mode`: `"native_adapter"\|"custom_transport"\|"agent_bridge"`, `protocol`, `protocol_id`, `protocol_label`, `register_wire_format`, `billing_mode`, `profile`, `auth_modes`, `default_model`, `default_api_base`, `requires_api_key`, `docs_url`, `supports_model_discovery`, `supports_custom_transport`) |
| `[capabilities.skills]` | object | Optional | `paths = ["skills/.../SKILL.md"]` |
| `[permissions]` | object | **Required** | `fs_read`, `fs_write`, `network_hosts`, `spawn_subprocesses`, `sandbox_exec`, `rpc_read_thread`, `rpc_write_thread`, `kernel_in_process`, `theme_override`, `provider_register` |
| `[settings.<key>]` | object | Optional | `type` (`string`\|`integer`\|`number`\|`boolean`), `title`, `description`, `default`, `enum`, `minimum`, `maximum` |
| `[secrets.<KEY>]` | object | Optional | `title`, `description`, `required`, `env_hint` |

---

## 2. `tobi_plugin_sdk` Public API (`>= 1.0, < 2.0`)

### `PluginApp` Decorators & Test Helpers

- `PluginApp(plugin_id=None, *, name=None, version=None)`
- `@app.tool(name=None, description="", input_schema=None)` — `(ctx: ToolContext, args: dict) -> ToolResult`
- `@app.command(name=None, description="", args_schema=None, aliases=())` — `(ctx: CommandContext, args: str | dict) -> CommandResult`
- `@app.rpc(method=None)` — `(ctx: RpcContext, params: dict) -> Any` (mounted at `ext.<pub>.<name>.<method>`)
- `@app.sandbox_backend(backend_id=None)` — decorates `SandboxBackend` subclass or factory
- `@app.view(view_id, slot="inspector_tab", *, title=None, icon=None, default_pinned=False, settings_group="plugins", slot_mode="list", slot_key=None, order=100)` — class (`render`, optional `on_action`) or async render function (`@fn.on_action` / `@app.view_action(view_id)`)
- `@app.trigger(event_type, *, title="", description="", payload_schema=None)` — declares an automation trigger event (`TriggerDefinition`)
- `@app.sink(sink_id=None, *, title="", description="", config_schema=None)` — `(ctx: SinkContext, payload: RunDeliveryPayload) -> SinkResult`
- `@app.mention_provider(prefix, *, title="", description="", icon="alternate_email")` — class (`search(ctx, query)` + `resolve(ctx, item_id)`) or search function (`@fn.on_resolve` / `@app.mention_resolver(prefix)`)
- `@app.on_startup` / `@app.on_shutdown`
- Direct test helpers: `await app.call_tool(...)`, `await app.call_command(...)`, `await app.call_rpc(...)`, `await app.render_view(...)`, `await app.handle_view_action(...)`, `await app.deliver_sink(...)`, `await app.search_mentions(...)`, `await app.resolve_mention(...)`

### Contexts, `HostClient`, Automation & Mention DTOs

- **Common Context Fields (`ToolContext`, `CommandContext`, `RpcContext`, `SinkContext`, `MentionContext`, `ViewContext`):** `plugin_id`, `thread_id`, `workspace_root`, `settings`, `secrets`, `permissions`, `host`, `get_setting(key, default=None)`, `get_secret(key, default=None)`
- **`HostClient` (`ctx.host` / `session.host`):**
  - `await emit_stream_chunk(chunk, *, stream="stdout"|"stderr"|"progress", call_id=None, exec_id=None, thread_id=None)`
  - `await emit_trigger(event_type, payload=None, *, dedup_key=None, workspace_root=None)` *(emits `automation.trigger_event`)*
  - `await notify_ui_updated(view_id, tree, *, thread_id=None)`
  - `await notify_sandbox_sync_updated(status)` *(emits `sandbox.sync.updated`)*
  - `await notify_sandbox_pty_output(pty_id, data, *, session_id=None)` *(emits `sandbox.pty.output`)*
  - `await notify_sandbox_pty_exit(pty_id, exit_code=0, *, session_id=None)` *(emits `sandbox.pty.exit`)*
  - `await log(message, *, level="debug"|"info"|"warning"|"error", **fields)`
  - `await read_thread(thread_id)` *(requires `permissions.rpc_read_thread = true`)*
- **Trigger & Sink DTOs:** `TriggerDefinition`, `SinkDefinition`, `RunDeliveryPayload(run_id, automation_id, automation_name, thread_id, status, summary, diff_add, diff_del, cost_usd, pricing_source, worktree_branch, error_message, config)`, `SinkContext(sink_id, config, ...)`, `SinkResult(ok, message, error, data)`
- **Mention DTOs:** `MentionDefinition(prefix, title, description, icon, has_resolver)`, `MentionItem(id, label, description, icon, kind, prefix, metadata)`, `MentionContent(id, label, text, kind, truncated, metadata)`, `MentionContext(prefix, ...)`

### Sandbox Base Classes & DTOs

- **`SandboxBackend`:** `backend_id`, `kind`, `fs_mode`, `supported_policies`, `supports_network_isolation`, `supports_ro_git`, `supports_native_checkpoint`, `supports_suspend_resume`, `supports_port_forward`, `supports_file_sync`, `supports_pty`, `supports_targets`, `capabilities() -> SandboxCapabilities`, optional `async list_targets(workspace_root=None) -> list[SandboxTarget]`, `async create_session(req: SessionCreateRequest) -> SandboxSession`
- **`SandboxSession`:** `status()`, `suspend()`, `resume()`, `destroy()`, `exec(ExecRequest) -> ExecResult`, `cancel(exec_id)`, `fs_list()`, `fs_stat()`, `fs_read()`, `fs_write()`, `fs_delete()`, optional `fs_apply_patch()`, `fs_grep()`, `fs_glob()`, `git_status()`, `git_diff()`, `checkpoint_create()`, `checkpoint_restore()`, optional `port_forward(PortForwardRequest) -> PortForwardInfo`, `port_unforward(forward_id) -> bool`, `port_list() -> list[PortForwardInfo]`, optional `sync_start(FileSyncRequest) -> FileSyncStatus`, `sync_stop(sync_id) -> bool`, `sync_now(sync_id, direction) -> FileSyncStatus`, `sync_status() -> FileSyncStatus`, optional `pty_open(PtyOpenRequest) -> PtyInfo`, `pty_write(pty_id, data) -> None`, `pty_resize(pty_id, cols, rows) -> None`, `pty_close(pty_id) -> bool`, plus helpers `emit_pty_output(pty_id, data)` and `emit_pty_exit(pty_id, exit_code=0)`
- **DTOs:** `SandboxCapabilities`, `SessionCreateRequest`, `SandboxSessionInfo`, `ExecRequest`, `ExecResult`, `FsEntry`, `FsStat`, `GrepMatch`, `PatchResult`, `GitStatus`, `GitDiff`, `CheckpointRef`, `PortForwardRequest`, `PortForwardInfo`, `FileSyncRequest`, `FileSyncStatus`, `PtyOpenRequest`, `PtyInfo`, `SandboxTarget`

### Provider Plugin Base Class & DTOs (`tobi_plugin_sdk.provider`)

- **`ProviderPlugin`:** Subclass referenced by `[[capabilities.providers]].entry`; receives `settings`, `secrets`, `permissions`, `host` (`self.settings`, etc.). Methods: `auth_start(AuthStartRequest) -> AuthStartResult`, `auth_complete(AuthCompleteRequest) -> AuthTokens`, `auth_poll(AuthPollRequest) -> AuthPollResult`, `auth_refresh(AuthRefreshRequest) -> AuthTokens`, `auth_revoke(AuthRevokeRequest) -> None`, `auth_status(AuthStatusRequest) -> AuthStatusResult`, `resolve_request(ProviderResolveRequest) -> ResolvedProviderRequest` *(metadata-only; never receives `messages`)*, `list_models(ModelListRequest) -> list[ProviderModelInfo]`, and Tier B `stream_complete(CustomTransportRequest) -> CustomTransportResponse` (using `await self.emit_text_delta(request_id, text)` / `await self.emit_reasoning_delta(request_id, text)`).
- **DTOs:** `AuthTokens(access_token, refresh_token?, expires_at?: float, account_id?, account_label?, extra)`, `AuthStartRequest`/`Result`, `AuthCompleteRequest`, `AuthPollRequest`/`Result`, `AuthRefreshRequest`, `AuthRevokeRequest`, `AuthStatusRequest`/`Result`, `ProviderResolveRequest`, `ResolvedProviderRequest(protocol, api_base, headers, extra_body, protocol_options, cache_ttl_s)`, `ModelListRequest`, `ProviderModelInfo`, `CustomTransportToolCall`, `CustomTransportRequest`, `CustomTransportResponse(text, tool_calls, reasoning_content, content_blocks, prompt_tokens, cached_tokens, uncached_tokens, cache_write_tokens, completion_tokens, stop_reason, truncated, raw)`.

---

## 3. Hierarchical Slot Tree & Protected Core Slots

### Canonical Slots & Short Aliases (`normalize_slot_path`)

| Canonical Slot | Short Alias | Description |
|---|---|---|
| `workbench.left_rail` | `left_rail_view` | Left Rail navigation pane |
| `workbench.right_rail` | — | Right-edge activity rail entry |
| `workbench.side_panel` | `side_panel` | Right-edge pinnable side panel (`default_pinned`) |
| `workbench.header.actions` | — | Workbench header action buttons |
| `workbench.overlay` | `floating_widget` | Bounded corner overlay widget |
| `workbench.companion_window` | `companion_window` | Electron host-managed frameless sandbox window |
| `conversation.header` | — | Thread conversation header banner |
| `conversation.composer.above` | `composer_companion` | Strip above message composer |
| `conversation.composer.actions` | — | Action chip/button in composer toolbar |
| `conversation.item` | `thread_item` | Inline card in conversation stream |
| `conversation.tool_call` | — | Custom tool card (`slot_mode="keyed"`, `slot_key=<tool_name>`) |
| `inspector.tabs` | `inspector_tab` | Right-hand Inspector tab |
| `settings.sections` | `settings_panel` | Plugin settings & secrets section |
| `settings.section` | `settings_section` | Row/section injected into `settings_group` (`plugins`\|`appearance`\|`sandbox`) |
| `status_bar.left` / `status_bar.right` | `status_hud` *(right)* | Status bar compact widgets |
| `ext.<publisher>.<name>.*` | — | Plugin-owned custom slot namespace |

- **Composition Modes (`slot_mode`):** `"list"` (sorted by `order`), `"keyed"` (requires `slot_key`), `"single"`, `"chain"` (supports `PluginUiTree.handled = False` fallback).
- **Protected Core Slots (`core.*`):** `core.approval_modal`, `core.permission_dialog`, `core.secrets_input`, `core.auth_prompt` — **strictly forbidden** (`-32012 PLUGIN_PERMISSION_DENIED`).

---

## 4. Declarative UI Primitives (`PluginUiTree` v1)

Import from `tobi_plugin_sdk`:
- **Tree & Action DTOs:** `PluginUiTree(schema_version="1", view_id="", title=None, root=..., state={}, handled=True)`, `UiActionEvent`, `UiActionResponse(tree=None, effects=[])`, `UiEffect(kind, payload={})`
- **Layout (5):** `stack`, `row`, `card`, `tabs`, `divider`
- **Display (9):** `text`, `markdown`, `code_block`, `diff_view`, `table`, `badge`, `key_value`, `progress`, `empty_state`
- **Interactive (5):** `input_field` (`type="input"`), `select`, `toggle`, `button`, `action_bar`

---

## 5. Theme Tokens (`ALLOWED_THEME_TOKENS`, 48 Tokens)

Pure-data themes (`[[capabilities.themes]]`) and `theme.override` allow only these 48 CSS custom properties (plus optional `ansi` and `syntax` palettes) and reject `url(`, `expression(`, `javascript:`, `vbscript:`, `data:`, `@import`, `;`, `{`, `}`, `/*`:

- **Brand / Semantic:** `--primary`, `--on-primary`, `--primary-container`, `--on-primary-container`, `--secondary`, `--on-secondary`, `--secondary-container`, `--on-secondary-container`, `--tertiary`, `--on-tertiary`, `--tertiary-container`, `--on-tertiary-container`, `--error`, `--on-error`, `--error-container`, `--on-error-container`
- **Surfaces & Ink:** `--background`, `--on-background`, `--surface`, `--surface-dim`, `--surface-bright`, `--surface-container-lowest`, `--surface-container-low`, `--surface-container`, `--surface-container-high`, `--surface-container-highest`, `--on-surface`, `--surface-variant`, `--on-surface-variant`, `--outline`, `--outline-variant`, `--inverse-surface`, `--inverse-on-surface`, `--inverse-primary`
- **Diff, Status & Chrome:** `--diff-add`, `--diff-add-bg`, `--diff-add-hl`, `--diff-del`, `--diff-del-bg`, `--diff-del-hl`, `--status-running`, `--hairline`
- **Typography & Shape:** `--ui-font-size`, `--ui-font-scale`, `--ui-code-font`, `--radius-sm`, `--radius-md`, `--radius-lg`

---

## 6. `postMessage` Bridge v1 (`<iframe sandbox="allow-scripts">`)

| Message `type` | Direction | Payload |
|---|---|---|
| `tobi:ready` | `iframe` -> Host | Signals readiness to receive theme/context/activity |
| `tobi:theme` | Host -> `iframe` | `{ theme: "light"\|"dark", tokens: Record<string, string> }` |
| `tobi:context` | Host -> `iframe` | `{ thread_id, slot, view_id, locale, plugin_id }` |
| `tobi:activity` | Host -> `iframe` | Sanitized `ActivityEvent`: `{ agent_state, tool_kind?, kv_hit_rate?, ttl_expired }` |
| `tobi:rpc` / `tobi:rpc:response` | `iframe` <-> Host | Scoped to `ext.<pub>.<name>.*` + read-only allowlist (`fs.list`, `fs.read`, `git.status`, `git.diff`, `context.inspect`, `sandbox.session.status`) |
| `tobi:notify` | `iframe` -> Host | `{ message, level?: "info"\|"success"\|"warn"\|"error" }` |
| `tobi:open_external` | `iframe` -> Host | `{ url }` (`https://` only, user-confirmed) |

---

## 7. CLI, Slash Commands, RPCs & Error Codes

- **CLI (`tobi`):** `tobi plugin init|list|install|uninstall|enable|disable|configure|reload|sdk-path`, `tobi marketplace sources|add|remove|sync|search|detail`, `tobi --sandbox-backend <id>`, `tobi -d plugins`
- **In-Chat Slash Commands:** `/plugins`, `/reload` (alias `/reload-plugins`), `/reload --apply` (continuation thread via `thread.reload`), `/clear`
- **Key RPCs:** `plugin.list`, `plugin.install`, `plugin.uninstall`, `plugin.enable`, `plugin.disable`, `plugin.configure`, `plugin.reload`, `plugin.secrets.*`, `plugin.ui.list|render|action|token`, `theme.list|get|override|clear_override`, `mention.search|resolve`, `provider.list`, `provider.quota`, `provider.auth.{start,poll,complete,cancel,logout,status}`, `turn.start` (`attachments`), `thread.reload`, `automation.*`, `daemon.*`, `marketplace.*`, `sandbox.*` (incl. `sandbox.port.*`), `ext.<pub>.<name>.*`
- **Extension Error Codes:** `-32006` `SANDBOX_SWITCH_FORBIDDEN`, `-32009` `PLUGIN_NOT_FOUND`, `-32010` `PLUGIN_API_INCOMPATIBLE`, `-32011` `PLUGIN_DEPENDENCY_CONFLICT`, `-32012` `PLUGIN_PERMISSION_DENIED`, `-32013` `PLUGIN_HOST_UNAVAILABLE`, `-32014` `SANDBOX_BACKEND_NOT_FOUND`, `-32015` `PROVIDER_NOT_FOUND` (host wire) / `AUTOMATION_NOT_FOUND` (app-server), `-32016`..`-32019` (`AUTOMATION_*`)

---

## 8. Golden Reference Suite (`plugins/golden-v1/`)

- [`golden-backend`](../../plugins/golden-v1/golden-backend/) · [`golden-sandbox`](../../plugins/golden-v1/golden-sandbox/) · [`golden-sandbox/minimal`](../../plugins/golden-v1/golden-sandbox/minimal/) · [`golden-ui-declarative`](../../plugins/golden-v1/golden-ui-declarative/) · [`golden-ui-webview`](../../plugins/golden-v1/golden-ui-webview/) · [`golden-theme-kite-night`](../../plugins/golden-v1/golden-theme-kite-night/) · [`golden-pet-tobi-kite`](../../plugins/golden-v1/golden-pet-tobi-kite/) · [`golden-automation-hook`](../../plugins/golden-v1/golden-automation-hook/)

---

**Previous:** [← Chapter 8: Testing, Reload, Marketplace & Kernel Tier](tutorials/marketplace.md) · **Up:** [Tobi Plugin Development](index.md)
