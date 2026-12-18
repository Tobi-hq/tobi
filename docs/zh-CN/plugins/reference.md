---
title: 插件参考手册
description: 速查 tobi-plugin.toml 完整字段、tobi_plugin_sdk API 与 DTO、层级化插槽树与 core.*、PluginUiTree 19 种原语、48 个主题 Token、postMessage Bridge v1、CLI/RPC 命令与错误码。
---

# Tobi 插件参考手册（Plugin Reference）

本页汇总 Stable Tier（`plugin_api = "1"`）开发与运维所需的全部精确字段、API 签名、插槽路径、Token 白名单与错误码。完整架构图与底层线协议细则请参阅 [PLUGINS.md](../../PLUGINS.md) 与 [PROTOCOL.md](../../PROTOCOL.md)。

---

## 1. `tobi-plugin.toml` 完整字段表

| 配置节 / 字段 | 类型 | 必填 / 默认值 | 说明 |
|---|---|---|---|
| `[plugin].id` | `str` | **必填** | 全局唯一标识 `<publisher>/<name>`（仅允许小写 `[a-z0-9-]+/[a-z0-9-]+`） |
| `[plugin].name` | `str` | `""` | 人类可读展示名称 |
| `[plugin].version` | `str` | **必填** | SemVer 版本号（`MAJOR.MINOR.PATCH`） |
| `[plugin].description` | `str` | `""` | 简明功能描述 |
| `[plugin].icon` | `str \| None` | `None` | 插件 Logo：相对图片路径（`.svg`/`.png`/`.webp`/`.jpg`/`.gif`/`.ico`，≤256 KiB）、`https://` URL、安全 `data:image/...;base64,...` URI 或 Material 图标名 |
| `[plugin].license` | `str` | `"Apache-2.0"` | SPDX 许可证标识 |
| `[plugin].homepage` / `repository` | `str \| None` | `None` | 项目主页与源码仓库 URL |
| `[plugin].tier` | `"stable" \| "kernel"` | `"stable"` | 运行时隔离层级 |
| `[plugin].plugin_api` | `str` | `"1"` | Stable Tier 线协议主版本号 |
| `[plugin].min_tobi_version` | `str \| None` | `None` | 最低兼容 Tobi 版本 |
| `[plugin].tobi_core_requires` | `str \| None` | `None` | 仅 Kernel Tier 使用的 `tobi-core` 版本约束 |
| `[plugin].python_requires` | `str` | `">=3.11"` | 最低 Python 版本要求 |
| `[plugin].dependencies` | `list[str]` | `[]` | PEP 508 依赖列表（解析进共享的 `~/.tobi/plugin-env/`） |
| `[capabilities.backend]` | object | 可选 | `entry`（`"mod:app"`）、`tools`、`commands`、`rpc_namespace` |
| `[capabilities.sandbox]` | object | 可选 | `entry`、`backend_id`、`kind`（`local_os` \| `local_container` \| `remote_cloud`）、`fs_mode`（`host_shared` \| `proxied`）、`supported_policies`、`supports_network_isolation`、`supports_ro_git`、`supports_native_checkpoint`、`supports_suspend_resume`、`supports_port_forward` |
| `[capabilities.frontend]` | object | 可选 | `declarative_views[]`（`id`, `slot`, `slot_mode`, `slot_key`, `order`, `title`, `icon`, `default_pinned`, `settings_group`）、`webview_slots[]`（同上并含 `assets_dir`, `entry_html`）与 `tui_frontends[]`（`id`, `runtime`: `"python" \| "native"`, `modes`, `entry`/`command`） |
| `[[capabilities.themes]]` | list | 可选 | 纯数据主题数组（`id`, `name`, `appearance`: `"light" \| "dark"`, `file`, `description`） |
| `[[capabilities.triggers]]` | list | 可选 | 自动化事件触发器声明（`event_type`, `title`, `description`, `payload_schema`） |
| `[[capabilities.sinks]]` | list | 可选 | 自动化结果投递接收器声明（`sink_id`, `title`, `description`, `config_schema`） |
| `[[capabilities.mentions]]` | list | 可选 | 统一 `@prefix:` 提及提供者声明（`prefix`: `[a-z0-9][a-z0-9_-]*`, `title`, `description`, `icon`） |
| `[[capabilities.providers]]` | list | 可选 | 模型供应商与协议格式插件（`entry`, `provider_id`, `label`, `mode`: `"native_adapter"\|"custom_transport"\|"agent_bridge"`, `protocol`, `protocol_id`, `protocol_label`, `register_wire_format`, `billing_mode`, `profile`, `auth_modes`, `default_model`, `default_api_base`, `requires_api_key`, `docs_url`, `supports_model_discovery`, `supports_custom_transport`） |
| `[capabilities.skills]` | object | 可选 | `paths = ["skills/<name>/SKILL.md"]` |
| `[permissions]` | object | **必填** | `fs_read`、`fs_write`、`network_hosts`、`spawn_subprocesses`、`sandbox_exec`、`rpc_read_thread`、`rpc_write_thread`、`kernel_in_process`、`theme_override`、`provider_register` |
| `[settings.<key>]` | object | 可选 | `type`（`string` \| `integer` \| `number` \| `boolean`）、`title`、`description`、`default`、`enum`、`minimum`、`maximum` |
| `[secrets.<KEY>]` | object | 可选 | `title`、`description`、`required`、`env_hint` |

---

## 2. `tobi_plugin_sdk` 公共 API 与 DTO（`>= 1.0, < 2.0`）

所有模型均继承自 `SdkModel`（默认开启 `ConfigDict(extra="ignore")` 以保障线协议向后兼容）。

### `PluginApp` 装饰器与本地测试方法

- `PluginApp(plugin_id=None, *, name=None, version=None)`
- `@app.tool(name=None, description="", input_schema=None)` —— 处理函数签名 `(ctx: ToolContext, args: dict) -> ToolResult`
- `@app.command(name=None, description="", args_schema=None, aliases=())` —— 处理函数签名 `(ctx: CommandContext, args: str | dict) -> CommandResult`
- `@app.rpc(method=None)` —— 处理函数签名 `(ctx: RpcContext, params: dict) -> Any`（挂载于 `ext.<publisher>.<name>.<method>`）
- `@app.trigger(event_type, *, title="", description="", payload_schema=None)` / `app.register_trigger(...)` —— 注册自动化触发器事件元数据
- `@app.sink(sink_id=None, *, title="", description="", config_schema=None)` —— 处理函数签名 `(ctx: SinkContext, payload: RunDeliveryPayload | dict) -> SinkResult | dict | str | bool | None`
- `@app.mention_provider(prefix, *, title="", description="", icon="alternate_email")` —— 装饰含 `search(ctx, query)` / `resolve(ctx, item_id)` 的类，或搜索函数（配合 `@fn.on_resolve` / `@app.mention_resolver(prefix)`）
- `@app.sandbox_backend(backend_id=None)` —— 装饰 `SandboxBackend` 子类或工厂函数
- `@app.view(view_id, slot="inspector_tab", *, title=None, icon=None, default_pinned=False, settings_group="plugins", slot_mode="list", slot_key=None, order=100)` —— 装饰包含 `render` / 可选 `on_action` 方法的类，或异步渲染函数（配合 `@render_fn.on_action` 或 `@app.view_action(view_id)`）
- `@app.on_startup` / `@app.on_shutdown`
- **本地单元测试方法：** `await app.call_tool(...)`、`await app.call_command(...)`、`await app.call_rpc(...)`、`await app.deliver_sink(sink_id, payload, ctx=None, *, config=None)`、`await app.search_mentions(prefix, query="", ctx=None)`、`await app.resolve_mention(prefix, item_id, ctx=None)`、`await app.render_view(...)`、`await app.handle_view_action(...)`

### 上下文（Context）、结果（Result）与 `HostClient`

- **公共上下文字段（`ToolContext`、`CommandContext`、`RpcContext`、`SinkContext`、`MentionContext`、`ViewContext`）：** `plugin_id`、`thread_id`、`workspace_root`、`settings`、`secrets`、`permissions`、`host`、`get_setting(key, default=None)`、`get_secret(key, default=None)`
- **专属上下文字段：** `ToolContext`（`tool_name`, `turn_id`, `call_id`）、`CommandContext`（`command`, `args`, `parsed_args`）、`RpcContext`（`method`）、`SinkContext`（`sink_id`, `config`）、`MentionContext`（`prefix`）、`ViewContext`（`view_id`, `slot`）
- **返回值与事件 DTO：**
  - `ToolResult(ok=True, output="", error=None, exit_code=0, is_edit=False, file_paths=[], data=None)`
  - `CommandResult(ok=True, output="", error=None, data=None)`
  - `TriggerDefinition(event_type, title="", description="", payload_schema={})`、`SinkDefinition(sink_id, title="", description="", config_schema={})`、`MentionDefinition(prefix, title="", description="", icon="alternate_email", has_resolver=False)`
  - `RunDeliveryPayload(run_id="", automation_id="", automation_name="", thread_id="", status="", summary="", diff_add=0, diff_del=0, cost_usd=None, pricing_source=None, worktree_branch=None, error_message=None, config={})`
  - `SinkResult(ok=True, message="", error=None, data=None)`
  - `MentionItem(id, label, description="", icon="description", kind="plugin_item", prefix="", metadata={})`、`MentionContent(id, label, text, kind="plugin_item", truncated=False, metadata={})`
  - `UiActionEvent(plugin_id="", view_id="", action_id, values={}, thread_id=None)`
  - `ActivityEvent(agent_state="idle"|"thinking"|"running_tool"|"awaiting_approval"|"folding"|"completed"|"error", tool_kind="read"|"edit"|"shell"|"search"|"other"|None=None, kv_hit_rate=None, ttl_expired=False)`
- **`HostClient`（`ctx.host` / `backend.host` / `session.host`）：**
  - `await emit_stream_chunk(chunk, *, stream="stdout"|"stderr"|"progress", call_id=None, exec_id=None, thread_id=None)`
  - `await notify_ui_updated(view_id, tree, *, thread_id=None)`
  - `await notify_sandbox_sync_updated(status)` *(向宿主发送 `sandbox.sync.updated` 通知)*
  - `await notify_sandbox_pty_output(pty_id, data, *, session_id=None)` *(向宿主发送 `sandbox.pty.output` 通知)*
  - `await notify_sandbox_pty_exit(pty_id, exit_code=0, *, session_id=None)` *(向宿主发送 `sandbox.pty.exit` 通知)*
  - `await log(message, *, level="debug"|"info"|"warning"|"error", **fields)`
  - `await emit_trigger(event_type, payload=None, *, dedup_key=None, workspace_root=None)` *(向宿主发送 `automation.trigger_event` 通知)*
  - `await read_thread(thread_id)` *(需在清单中声明 `permissions.rpc_read_thread = true`)*

### 沙箱基类与 DTO

- **`SandboxBackend`：** 属性 `backend_id`、`kind`、`fs_mode`、`supported_policies`、`supports_network_isolation`、`supports_ro_git`、`supports_native_checkpoint`、`supports_suspend_resume`、`supports_port_forward`、`supports_file_sync`、`supports_pty`、`supports_targets`、`supports_grep`、`supports_glob`、`supports_apply_patch`；方法 `capabilities() -> SandboxCapabilities`、可选 `async list_targets(workspace_root=None) -> list[SandboxTarget]`、`async create_session(req: SessionCreateRequest) -> SandboxSession`
- **`SandboxSession`：** `status()`、`suspend()`、`resume()`、`destroy()`、`exec(ExecRequest) -> ExecResult`、`cancel(exec_id)`、`fs_list()`、`fs_stat()`、`fs_read()`、`fs_write()`、`fs_delete()`、可选单 RTT 批量方法 `fs_apply_patch()` / `fs_grep()` / `fs_glob()`、`git_status()`、`git_diff()`、`checkpoint_create()`、`checkpoint_restore()`、可选端口映射方法 `port_forward(PortForwardRequest) -> PortForwardInfo` / `port_unforward(forward_id) -> bool` / `port_list() -> list[PortForwardInfo]`、可选实时文件同步方法 `sync_start(FileSyncRequest) -> FileSyncStatus` / `sync_stop(sync_id) -> bool` / `sync_now(sync_id, direction) -> FileSyncStatus` / `sync_status() -> FileSyncStatus`、可选交互终端 PTY 转发方法 `pty_open(PtyOpenRequest) -> PtyInfo` / `pty_write(pty_id, data) -> None` / `pty_resize(pty_id, cols, rows) -> None` / `pty_close(pty_id) -> bool` 及辅助推送方法 `emit_pty_output(pty_id, data)` / `emit_pty_exit(pty_id, exit_code=0)`
- **沙箱 DTO：** `SandboxCapabilities`、`SessionCreateRequest`、`SandboxSessionInfo`、`ExecRequest`、`ExecResult`、`FsEntry`、`FsStat`、`GrepMatch`、`PatchResult`、`GitStatus`、`GitDiff`、`CheckpointRef`、`PortForwardRequest`、`PortForwardInfo`、`FileSyncRequest`、`FileSyncStatus`、`PtyOpenRequest`、`PtyInfo`、`SandboxTarget`

### 模型供应商基类与 DTO（`tobi_plugin_sdk.provider`）

- **`ProviderPlugin`：** 由 `[[capabilities.providers]].entry` 引用的子类；实例挂载 `self.settings`、`self.secrets`、`self.permissions`、`self.host`。方法：`auth_start(AuthStartRequest) -> AuthStartResult`、`auth_complete(AuthCompleteRequest) -> AuthTokens`、`auth_poll(AuthPollRequest) -> AuthPollResult`、`auth_refresh(AuthRefreshRequest) -> AuthTokens`、`auth_revoke(AuthRevokeRequest) -> None`、`auth_status(AuthStatusRequest) -> AuthStatusResult`、`resolve_request(ProviderResolveRequest) -> ResolvedProviderRequest` *（仅接收元数据，绝不传入 `messages`）*、`list_models(ModelListRequest) -> list[ProviderModelInfo]`，以及档位 B `stream_complete(CustomTransportRequest) -> CustomTransportResponse`（支持 `await self.emit_text_delta(request_id, text)` / `await self.emit_reasoning_delta(request_id, text)`）。
- **供应商 DTO：** `AuthTokens(access_token, refresh_token?, expires_at?: float, account_id?, account_label?, extra)`、`AuthStartRequest`/`Result`、`AuthCompleteRequest`、`AuthPollRequest`/`Result`、`AuthRefreshRequest`、`AuthRevokeRequest`、`AuthStatusRequest`/`Result`、`ProviderResolveRequest`、`ResolvedProviderRequest(protocol, api_base, headers, extra_body, protocol_options, cache_ttl_s)`、`ModelListRequest`、`ProviderModelInfo`、`CustomTransportToolCall`、`CustomTransportRequest`、`CustomTransportResponse(text, tool_calls, reasoning_content, content_blocks, prompt_tokens, cached_tokens, uncached_tokens, cache_write_tokens, completion_tokens, stop_reason, truncated, raw)`。

---

## 3. 层级化插槽树（`CANONICAL_SLOTS` / `SLOT_ALIASES` / `core.*`）

可通过 `normalize_slot_path(slot)` 将短别名归一化为规范点号路径，同时校验禁止 `core.*`：

| 规范插槽路径（`CANONICAL_SLOTS`） | 短别名（`SLOT_ALIASES`） | 界面位置说明 |
|---|---|---|
| `workbench.left_rail` | `left_rail_view` | 左侧导航栏一级视图 |
| `workbench.right_rail` | — | 右侧边缘活动条入口 |
| `workbench.side_panel` | `side_panel` | 右侧边缘可固定侧边栏（支持 `default_pinned`） |
| `workbench.header.actions` | — | 顶部工作台标题栏操作按钮 |
| `workbench.overlay` | `floating_widget` | 工作区角落有界悬浮小部件 |
| `workbench.companion_window` | `companion_window` | 可选 Electron 宿主托管无边框沙箱伴侣窗 |
| `conversation.header` | — | 对话流顶部横幅条 |
| `conversation.composer.above` | `composer_companion` | 紧贴输入框上方的陪伴条 |
| `conversation.composer.actions` | — | 输入框工具栏动作按钮/芯片 |
| `conversation.item` | `thread_item` | 嵌入对话流中的内联卡片（`Item.kind = "plugin_ui"`） |
| `conversation.tool_call` | — | 定制指定工具的渲染卡片（常用 `slot_mode="keyed"`, `slot_key=<tool_name>`） |
| `inspector.tabs` | `inspector_tab` | 右侧 Inspector 面板标签页 |
| `settings.sections` | `settings_panel` | 独立插件设置与密钥配置页 |
| `settings.section` | `settings_section` | 注入现有设置分组（`settings_group`: `"plugins"` \| `"appearance"` \| `"sandbox"`） |
| `status_bar.left` | — | 底部状态栏左侧紧凑微件 |
| `status_bar.right` | `status_hud` | 底部状态栏右侧紧凑微件 |
| `ext.<publisher>.<name>.*` | — | 归属插件自身的自定义插槽命名空间（禁止跨插件注册） |

- **组合模式（`SlotMode`）：** `"list"`（默认，按 `(order, plugin_id, view_id)` 排序）、`"keyed"`（必须提供非空 `slot_key`）、`"single"`（独占，冲突时产生 `conflicts` 诊断）、`"chain"`（支持返回 `PluginUiTree(handled=False)` 向后回退）。
- **受保护核心插槽（`PROTECTED_CORE_SLOTS`）：** `core.approval_modal`、`core.permission_dialog`、`core.secrets_input`、`core.auth_prompt` —— 任何插件目标路径匹配 `core` / `core.*` 均被拒绝（`-32012 PLUGIN_PERMISSION_DENIED`）。

---

## 4. `PluginUiTree` v1：19 种封闭原语

全部从 `tobi_plugin_sdk` 导入，根节点容器为 `PluginUiTree(schema_version="1", view_id="", title=None, root=..., state={}, handled=True)`，交互返回 `UiActionResponse(tree=None, effects=[UiEffect(kind=..., payload={})])`：

| 分类 | 原语名称（`CLOSED_UI_NODE_TYPES`） | Python Builder 与核心参数 |
|---|---|---|
| **布局（5）** | `stack` | `stack(*children, gap=8, id=None, **props)` |
| | `row` | `row(*children, gap=8, align="center", id=None, **props)` |
| | `card` | `card(*children, title=None, subtitle=None, id=None, **props)` |
| | `tabs` | `tabs(items, *, active=None, id=None, **props)` |
| | `divider` | `divider(*, id=None, **props)` |
| **展示（9）** | `text` | `text(content, *, variant="body", id=None, **props)` |
| | `markdown` | `markdown(content, *, id=None, **props)` |
| | `code_block` | `code_block(code, *, language="text", id=None, **props)` |
| | `diff_view` | `diff_view(diff, *, filename=None, id=None, **props)` |
| | `table` | `table(columns, rows, *, id=None, **props)` |
| | `badge` | `badge(label, *, tone="neutral", id=None, **props)` |
| | `key_value` | `key_value(items, *, id=None, **props)` |
| | `progress` | `progress(value, *, max_value=100.0, label=None, id=None, **props)` |
| | `empty_state` | `empty_state(title, *, description="", id=None, **props)` |
| **交互（5）** | `input` | `input_field(name, *, label="", value="", placeholder="", id=None, **props)` |
| | `select` | `select(name, options, *, label="", value=None, id=None, **props)` |
| | `toggle` | `toggle(name, *, label="", checked=False, id=None, **props)` |
| | `button` | `button(action_id, label, *, variant="secondary", disabled=False, id=None, **props)` |
| | `action_bar` | `action_bar(*buttons, id=None, **props)` |

---

## 5. 48 个主题 Token 白名单（`ALLOWED_THEME_TOKENS`）

纯数据主题（`[[capabilities.themes]]`）与 `theme.override` 仅允许使用以下 48 个 CSS 自定义属性（以及可选 `ansi`、`syntax` 调色板），并严格拦截 `url(`、`expression(`、`javascript:`、`vbscript:`、`data:`、`@import`、`;`、`{`、`}`、`/*` 等不安全 CSS 片段：

- **品牌与语义色（16）：** `--primary`、`--on-primary`、`--primary-container`、`--on-primary-container`、`--secondary`、`--on-secondary`、`--secondary-container`、`--on-secondary-container`、`--tertiary`、`--on-tertiary`、`--tertiary-container`、`--on-tertiary-container`、`--error`、`--on-error`、`--error-container`、`--on-error-container`
- **背景、表面与文本（18）：** `--background`、`--on-background`、`--surface`、`--surface-dim`、`--surface-bright`、`--surface-container-lowest`、`--surface-container-low`、`--surface-container`、`--surface-container-high`、`--surface-container-highest`、`--on-surface`、`--surface-variant`、`--on-surface-variant`、`--outline`、`--outline-variant`、`--inverse-surface`、`--inverse-on-surface`、`--inverse-primary`
- **Diff、状态与分割线（8）：** `--diff-add`、`--diff-add-bg`、`--diff-add-hl`、`--diff-del`、`--diff-del-bg`、`--diff-del-hl`、`--status-running`、`--hairline`
- **字体与圆角（6）：** `--ui-font-size`、`--ui-font-scale`、`--ui-code-font`、`--radius-sm`、`--radius-md`、`--radius-lg`

---

## 6. `postMessage` Bridge v1 事件表（`<iframe sandbox="allow-scripts">`）

| 消息 `type` | 方向 | 载荷（Payload）与安全规则 |
|---|---|---|
| `tobi:ready` | `iframe` -> 宿主 | 通知宿主页面就绪，触发推送主题、上下文与活动脉冲 |
| `tobi:theme` | 宿主 -> `iframe` | `{ theme: "light" \| "dark", tokens: Record<string, string> }` |
| `tobi:context` | 宿主 -> `iframe` | `{ context: { thread_id, slot, view_id, locale, plugin_id }, ... }` |
| `tobi:activity` | 宿主 -> `iframe` | 脱敏 `ActivityEvent`：`{ activity: { agent_state, tool_kind?, kv_hit_rate?, ttl_expired }, ... }` |
| `tobi:rpc` / `tobi:rpc:response` | `iframe` <-> 宿主 | 仅限插件自身 `ext.<publisher>.<name>.*` 及只读核心白名单（`fs.list`、`fs.read`、`git.status`、`git.diff`、`context.inspect`、`sandbox.session.status`） |
| `tobi:notify` | `iframe` -> 宿主 | `{ message, level?: "info" \| "success" \| "warn" \| "error" }` |
| `tobi:open_external` | `iframe` -> 宿主 | `{ url }`（仅限 `https://`，须经用户二次确认） |

---

## 7. CLI、斜杠命令、RPC 与错误码

### CLI 与对话斜杠命令

- **`tobi plugin`：** `init <dir>`、`sdk-path [--json]`、`list`、`install [--local <dir> | --url <url> | <id> --source <alias> --version <ver>] [-y]`、`uninstall <id>`、`enable <id>`、`disable <id>`、`configure <id> key=value ...`（或 `--set key=value`）、`reload`
- **`tobi marketplace`：** `sources`、`add <alias> <url> [--branch <branch>]`、`remove <alias>`、`sync [alias]`、`search [query] [--capability ...] [--trust-tier ...] [--source ...]`、`detail <plugin_id> [--source ...]`
- **其他常用参数：** `tobi --sandbox-backend <backend_id>`、`tobi -d plugins`
- **对话内斜杠命令：** `/plugins`（别名 `/plugin`）、`/reload`（别名 `/reload-plugins`，零 KV 惩罚热重载）、`/reload --apply`（或 `/reload thread`，调用 `thread.reload` 在新延续线程中应用新工具与静态前缀并保留上下文/沙箱）、`/clear`

### 服务端 JSON-RPC 方法

- **市场：** `marketplace.source.list`、`marketplace.source.add`、`marketplace.source.remove`、`marketplace.sync`、`marketplace.search`、`marketplace.detail`
- **生命周期与配置：** `plugin.list`、`plugin.install`、`plugin.uninstall`、`plugin.enable`、`plugin.disable`、`plugin.configure`、`plugin.reload`、`plugin.secrets.set`、`plugin.secrets.delete`、`plugin.secrets.status`、`thread.reload`
- **UI 与主题：** `plugin.ui.list`、`plugin.ui.render`、`plugin.ui.action`、`plugin.ui.token`、`theme.list`、`theme.get`、`theme.override`、`theme.clear_override`、`ext.<publisher>.<name>.*`
- **沙箱、供应商与自动化：** `sandbox.backend.list`、`sandbox.session.status`、`sandbox.session.suspend`、`sandbox.session.resume`、`sandbox.port.list`、`sandbox.port.forward`、`sandbox.port.unforward`、`provider.list`、`provider.quota`、`provider.auth.{start,poll,complete,cancel,logout,status}`、`automation.*`、`daemon.*`
- **统一 `@` 提及与附件：** `mention.search`（`scope`: `"all"|"files"|"rules"|"conversations"|"skills"|"archive"|"plugins"|"plugin_provider"`）、`mention.resolve`（`kind`: `"file"|"rule"|"conversation"|"skill"|"archive_step"|"plugin"|"plugin_item"`，默认 `max_bytes=32768`、上限 `65536`）、`turn.start` `attachments`（不改写静态前缀与 Frozen Toolset）

### 扩展错误码

| 错误码 | 名称 | 触发场景 |
|---|---|---|
| `-32009` | `PLUGIN_NOT_FOUND` | 已安装注册表或指定市场源中找不到该 `plugin_id` |
| `-32010` | `PLUGIN_API_INCOMPATIBLE` | 插件声明了不支持的 `plugin_api` 或不兼容的 `tobi-core` 版本范围 |
| `-32011` | `PLUGIN_DEPENDENCY_CONFLICT` | `~/.tobi/plugin-env/` 的 `--dry-run` 预检发现与现有插件或 `tobi-plugin-sdk` 依赖冲突 |
| `-32012` | `PLUGIN_PERMISSION_DENIED` | 越权调用（未授权的 `host` RPC、未批准 `[permissions]`、注册 `core.*` 或跨插件 `ext.*`、或沙箱策略不满足） |
| `-32013` | `PLUGIN_HOST_UNAVAILABLE` | `tobi-plugin-host` 子进程正在重启、超时或初始化失败 |
| `-32014` | `SANDBOX_BACKEND_NOT_FOUND` | `thread.create` 指定的 `sandbox_backend` 未注册、已禁用或缺少必填配置/密钥 |
| *相关错误码* | `-32003` / `-32006` / `-32015`..`-32019` / `-32601` / `-32602` | `-32003 TURN_ALREADY_RUNNING`（活跃 Turn 期间拒绝 `thread.reload`）；`-32006 SANDBOX_SWITCH_FORBIDDEN`（禁止中途切换沙箱）；`-32015`（`tobi-plugin-host` 线协议内为 `PROVIDER_NOT_FOUND`，app-server 面为 `AUTOMATION_NOT_FOUND`）..`-32019`（`AUTOMATION_*` 自动化相关错误）；`-32601`（省略可选 `fs_grep`/`fs_glob`/`fs_apply_patch` 触发降级）；`-32602`（`slot_mode="keyed"` 缺少 `slot_key` 等参数错误） |

---

## 8. 官方黄金参考插件集（`plugins/golden-v1/`）

- [`golden-backend`](../../../plugins/golden-v1/golden-backend/) · [`golden-automation-hook`](../../../plugins/golden-v1/golden-automation-hook/) · [`golden-sandbox`](../../../plugins/golden-v1/golden-sandbox/) · [`golden-sandbox/minimal`](../../../plugins/golden-v1/golden-sandbox/minimal/) · [`golden-ui-declarative`](../../../plugins/golden-v1/golden-ui-declarative/) · [`golden-ui-webview`](../../../plugins/golden-v1/golden-ui-webview/) · [`golden-theme-kite-night`](../../../plugins/golden-v1/golden-theme-kite-night/) · [`golden-pet-tobi-kite`](../../../plugins/golden-v1/golden-pet-tobi-kite/)

---

**上一页：** [← 第 8 章：测试、热重载、插件市场与 Kernel Tier](tutorials/marketplace.md) · **返回目录：** [Tobi 插件开发](index.md)
