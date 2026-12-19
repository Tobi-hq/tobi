# Tobi 插件、沙箱、UI 与市场规范

> **语言版本：** [English](../PLUGINS.md) · 简体中文

本文档规范了 Tobi 的统一扩展架构，涵盖**后端插件（Backend Plugins）**、**沙箱插件（Sandbox Plugins）**（本地操作系统、本地容器与远程/云端执行环境）、**前端 UI 插件（Frontend UI Plugins）**（纯 Python 声明式 UI 与沙箱 `iframe` WebView）以及**联邦 Git 托管插件市场（Federated Git-Hosted Plugin Marketplace）**。

相关文档：
- [plugins/index.md](plugins/index.md) · [plugins/reference.md](plugins/reference.md) — 多页面插件开发指南与 API 参考
- [../plugins/index.md](../plugins/index.md) — Plugin Developer Guide（英文多页面指南）
- [../../skills/tobi-plugin-dev/SKILL.md](../../skills/tobi-plugin-dev/SKILL.md) — 面向构建 Tobi 插件的 AI 编程助手的 Agent Skill
- [ARCHITECTURE.md](ARCHITECTURE.md) — 系统拓扑、`tobi-core` 服务缝、`CompactContextEngine` 与安全模型
- [PROTOCOL.md](PROTOCOL.md) — `tobi-app-server` JSON-RPC 2.0 线协议模式（`Thread`/`Turn`/`Item`、工作区 RPC 及插件/市场方法）
- [COMMANDS.md](COMMANDS.md) — 通用命令注册表、CLI 标志与兼容 Claude Code 的斜杠命令
- [../../README.zh-CN.md](../../README.zh-CN.md) — 项目概览与快速上手
- [../../AGENTS.md](../../AGENTS.md) — 核心不变量与贡献者规范
- [../../LICENSE](../../LICENSE) / [../../NOTICE](../../NOTICE) — Apache-2.0 许可证与第三方声明

---

## 1. 设计目标、向后兼容契约与不变量

Tobi 的扩展生态围绕一项核心要求构建：**升级 Tobi 必须尽可能避免破坏社区插件**。Tobi 不会将插件与 `tobi-harness` 内部实现耦合，也不会为每个插件创建脆弱的独立虚拟环境，而是在微内核与插件运行时之间强制执行严格隔离。

### 1.1 保障社区插件稳定性的四道防线

1. **进程与依赖边界（`tobi-plugin-host`）**：
   Tobi 总共只维护**两个 Python 环境**——绝不为每个插件单独创建 venv：
   - **核心运行时环境（Core Runtime Environment）**：运行 `tobi-app-server` 与 Python 微内核（`tobi-core`、`tobi-harness`、`tobi-cli`）。Tobi 可以自由升级其内部依赖。
   - **单一共享插件环境（`~/.tobi/plugin-env/`）**：在隔离的 `tobi-plugin-host` 工作子进程中运行第三方 Stable Tier 插件。核心升级不会干扰社区插件的依赖，而插件依赖（如云 SDK、`boto3`、`docker`）也无法污染 `tobi-app-server`。
2. **轻量级版本化 SDK（`tobi-plugin-sdk`）**：
   社区插件**仅**导入 `tobi_plugin_sdk`（仅依赖标准库 + `pydantic` v2），绝不导入 `tobi_harness.*` 内部模块。物理进程隔离从根本上杜绝了对内部 `ServerKernel` 或 `ThreadState` 类的海勒姆定律（Hyrum's Law）式耦合。
3. **版本化只增不减线协议（`plugin_api = "1"`）**：
   `tobi-app-server` 与 `tobi-plugin-host` 通过版本化的 JSON-RPC 2.0 契约（`plugin_api = "1"`）通信。在同一个主 `plugin_api` 版本内：
   - 新增请求/响应字段与方法**严格仅作增量添加**（现有字段语义永不改变）。
   - 双方解析载荷时均容忍未知字段（`extra="ignore"`）。
   - 握手能力协商允许在旧插件省略较新的可选方法（例如 `grep`、`glob` 或原生检查点）时实现优雅降级。
   - 任何被弃用的 v1 字段都会跨越多个次要版本发出结构化弃用警告，之后才会在未来的 `plugin_api = "2"` 中移除。
4. **CI Golden 插件一致性套件**：
   仓库中内置了冻结的 v1 参考插件（覆盖后端工具/命令、沙箱会话代理、声明式 UI 和 `iframe` WebView），并在每次 Tobi PR 和发布时的 CI 中直接运行，绝不修改冻结的插件源码。破坏 v1 兼容性将阻止合并。

### 1.2 两个显式运行时层级

| 层级 | `tier` 值 | 运行位置 | 允许的能力 | 兼容性契约 |
|---|---|---|---|---|
| **Stable Tier** *（默认，约 95% 的插件）* | `"stable"` | 隔离的 `tobi-plugin-host` 子进程（共享 `~/.tobi/plugin-env/`） | 后端工具、斜杠命令、`ext.*` RPC、沙箱后端（OS / 容器 / 远程云）、前端 UI（声明式与 WebView）、Skills | 通过 `tobi-plugin-sdk` 在 `plugin_api = "1"` 下提供**跨版本强向后兼容性**。 |
| **Kernel Tier** *（按需启用，约 5% 的插件）* | `"kernel"` | 通过 `PluginScope`（`async def apply(ctx)`）在 `tobi-app-server` 进程内运行 | 深度 `tobi-core` 服务缝（`ContextEngine`、`GoalSignalProvider`、`CostModel`、`ModelCapabilityProfile`、`ProviderTransport`、同步 `llm/*` 钩子） | 绑定到显式的 `tobi-core` 版本范围（`[plugin].tobi_core_requires`）；需要更高的用户信任授权。 |

### 1.3 与 Tobi 硬性不变量的对齐

| Tobi 不变量 | 在插件、沙箱、UI 与市场设计中的强制约束 |
|---|---|
| **KV 前缀稳定性与冻结工具集** | 安装、启用、禁用或重载插件（`plugin.reload` / `/reload`）绝不会修改活跃 `Thread` 的冻结工具模式或静态前缀（零 KV 惩罚）；变更仅作用于新创建的线程、执行 `/clear` 之后，或通过 `/reload --apply`（`thread.reload`，分叉出一个保留历史记录与压缩上下文状态的延续线程）。 |
| **禁止任务中途切换沙箱** | `SandboxBackend` 选择与 `SandboxSession` 绑定在 `thread.create` 时一次性完成，并在线程整个生命周期内保持不可变（`-32006 SANDBOX_SWITCH_FORBIDDEN`）。 |
| **纯 RPC 桌面端与远程端对等** | `apps/desktop` 绝不通过 Node `fs` 访问本地 `~/.tobi/plugins/`、`~/.tobi/marketplaces/` 或远程沙箱。所有市场、插件配置、UI 以及代理的 `fs.*`/`git.*` 调用均流经 `tobi-app-server`，使 Desktop、CLI 与 Remote-Control 行为完全一致。 |
| **Python 生态零 Node/Electron 依赖** | 所有插件均使用 Python（`>= 3.11`）编写。声明式 UI 完全无需 JavaScript；可选的 WebView 插件会随包分发预构建的静态 `ui_dist/` 产物，因此用户与 Python 贡献者均无需安装 Node/Electron。 |
| **Windows 一等安全保障** | `tobi-plugin-host` 与本地子进程通过 `tobi_harness.sandbox.subproc` 启动（`stdin=DEVNULL`、`CREATE_NO_WINDOW`、Windows Job Objects / `psutil` 进程树清理），绝不调用被列入黑名单的 `powershell.exe`（5.1）或 `cmd.exe`。 |
| **Apache-2.0 合规性** | 核心框架、`tobi-plugin-sdk` 与官方市场元数据均保持 Apache-2.0 兼容；每个插件清单必须显式声明其 `license`。 |

---

## 2. 统一插件包与清单（`tobi-plugin.toml`）

用户、CLI 子命令与市场共同管理单一类型的制品：由包根目录下的 `tobi-plugin.toml` 清单标识的 **Tobi 插件**。单个插件包使用 **Python（`>= 3.11`）** 编写，且可组合一个或多个正交的能力切片（`backend`、`sandbox`、`frontend`、`skills`）。

### 2.1 标准 `tobi-plugin.toml` 示例

```toml
[plugin]
id = "acme/cloud-devbox"
name = "Acme Cloud DevBox"
version = "1.2.0"
description = "Ephemeral cloud microVM sandbox with live port inspector and devbox tools."
icon = "assets/logo.svg"          # 相对 SVG/PNG 路径、HTTPS URL、data URI 或 Material 图标名
license = "Apache-2.0"
homepage = "https://github.com/acme/tobi-cloud-devbox"
repository = "https://github.com/acme/tobi-cloud-devbox"
tier = "stable"                  # "stable" (default) | "kernel"
plugin_api = "1"                 # Wire protocol version for Stable Tier
min_tobi_version = "0.2.0"
python_requires = ">=3.11"
dependencies = [
  "tobi-plugin-sdk>=1.0,<2.0",
  "httpx>=0.27,<1.0",
]

[capabilities.backend]
entry = "acme_devbox.plugin:app"
tools = ["devbox_ports", "devbox_snapshot"]
commands = ["devbox"]
rpc_namespace = "ext.acme.cloud-devbox"

[capabilities.sandbox]
entry = "acme_devbox.sandbox:CloudDevboxBackend"
backend_id = "acme-cloud-devbox"
kind = "remote_cloud"            # "local_os" | "local_container" | "remote_cloud"
fs_mode = "proxied"              # "host_shared" | "proxied"
supported_policies = ["read-only", "workspace-write", "danger-full-access"]
supports_network_isolation = true
supports_ro_git = true
supports_native_checkpoint = true
supports_suspend_resume = true
supports_port_forward = true
supports_file_sync = true
supports_pty = true
supports_targets = true

[capabilities.frontend]
[[capabilities.frontend.declarative_views]]
id = "devbox-status"
slot = "inspector.tabs"          # Canonical dotted path or short alias (see §6.1)
slot_mode = "list"               # "list" | "keyed" | "single" | "chain"
# slot_key = "devbox_ports"      # Required when slot_mode = "keyed" (e.g. conversation.tool_call)
order = 100
title = "DevBox"
icon = "cloud"
default_pinned = false
settings_group = "plugins"       # "plugins" | "appearance" | "sandbox" (for settings.section)

[[capabilities.frontend.webview_slots]]
id = "devbox-topology"
slot = "inspector_tab"
title = "Topology"
assets_dir = "acme_devbox/ui_dist"
entry_html = "index.html"

[[capabilities.themes]]
id = "devbox-night"
name = "DevBox Night"
appearance = "dark"              # "light" | "dark"
file = "themes/devbox-night.json"
description = "Optional pure-data Design Token theme bundled with the plugin."

[[capabilities.mentions]]
prefix = "devbox"
title = "DevBox Instances"
description = "Search running microVMs via @devbox:<query>."
icon = "cloud"

[capabilities.skills]
paths = ["skills/cloud-debugging/SKILL.md"]

[[capabilities.providers]]
entry = "acme_provider.plugin:AcmeOAuthProvider"
provider_id = "acme-sub"
label = "Acme Subscription"
mode = "native_adapter"                     # "native_adapter" | "custom_transport" | "agent_bridge"（第 2 阶段预留）
protocol = "openai_responses"
billing_mode = "subscription"               # "subscription" | "pay_as_you_go" | "self_hosted"
profile = "frontier-cloud"
auth_modes = ["oauth_pkce", "device_code"]
default_model = "gpt-5.4"
default_api_base = "https://api.acme.example/v1"
requires_api_key = false

[permissions]
fs_read = false
fs_write = false
network_hosts = ["api.devbox.acme.example"]
spawn_subprocesses = false
sandbox_exec = true
rpc_read_thread = true
rpc_write_thread = false
kernel_in_process = false
theme_override = false
provider_register = true

[settings.region]
type = "string"
title = "Default Region"
default = "us-east-1"
enum = ["us-east-1", "eu-central-1", "ap-northeast-1"]

[settings.auto_suspend_minutes]
type = "integer"
title = "Idle Auto-Suspend (minutes)"
default = 15
minimum = 1
maximum = 240

[secrets.ACME_API_KEY]
title = "Acme DevBox API Key"
description = "Used to provision and manage remote microVM sandboxes."
required = true
env_hint = "ACME_DEVBOX_API_KEY"
```

### 2.2 清单字段参考

| 节 / 字段 | 必填 | 语义 |
|---|---|---|
| `[plugin].id` | 是 | 全局唯一的 `<publisher>/<name>` 标识符（小写 `[a-z0-9-]+/[a-z0-9-]+`）。 |
| `[plugin].version` | 是 | 语义化版本字符串（`MAJOR.MINOR.PATCH`）。 |
| `[plugin].icon` | 否 | 可选插件 Logo：包内相对图片路径（`.svg`/`.png`/`.webp`/`.jpg`/`.gif`/`.ico`，上限 256 KiB）、`https://` URL、安全 `data:image/...;base64,...` URI 或 Material 图标名。 |
| `[plugin].tier` | 否 | `"stable"`（默认，运行在 `tobi-plugin-host` 中）或 `"kernel"`（进程内 `PluginScope`）。 |
| `[plugin].plugin_api` | 是（stable） | 目标插件线协议主版本号（`"1"`）。 |
| `[plugin].dependencies` | 否 | 解析安装到 `~/.tobi/plugin-env/` 中的 PEP 508 依赖列表（纯 Python 零依赖插件可省略，或仅列出 `tobi-plugin-sdk`）。 |
| `[capabilities.backend]` | 否 | 注册 Python 工具、服务端斜杠命令及命名空间 RPC（`ext.<publisher>.<name>.*`）。 |
| `[capabilities.sandbox]` | 否 | 注册一个 `SandboxBackend`（`local_os`、`local_container` 或 `remote_cloud`），并附带显式的 `fs_mode` 与安全能力标志。 |
| `[capabilities.frontend]` | 否 | 声明纯 Python `declarative_views`、预构建 `webview_slots`（`ui_dist/`）和/或可插拔 `tui_frontends`（`python` 或 `native`），包括 `default_pinned`（`side_panel`）和 `settings_group`（`settings_section`）。 |
| `[capabilities.themes]` | 否 | 纯数据 `[[capabilities.themes]]` 令牌包数组（`id`、`name`、`appearance`、`file`、`description`）；运行零 Python 宿主开销。 |
| `[capabilities.mentions]` | 否 | 绑定到 `@app.mention_provider` 的 `[[capabilities.mentions]]` `@prefix:` 提供者数组（`prefix`、`title`、`description`、`icon`）。 |
| `[capabilities.skills]` | 否 | 随包附带的 `SKILL.md` 指令文件的相对路径。 |
| `[[capabilities.providers]]` | 否 | 自定义模型供应商和/或线协议适配器数组（`entry`、`provider_id`、`label`、`mode`：`"native_adapter"` \| `"custom_transport"` \| `"agent_bridge"`、`protocol`、`protocol_id`、`protocol_label`、`register_wire_format`、`billing_mode`、`profile`、`auth_modes`、`default_model`、`default_api_base`、`requires_api_key`、`supports_model_discovery`）。拒绝与内置预设或内置协议冲突。 |
| `[permissions]` | 是 | 在安装或升级权限扩展前由用户审核的显式能力请求声明（包含用于实时令牌覆盖的 `theme_override` 与用于声明 `[[capabilities.providers]]` 的 `provider_register`）。 |
| `[settings.*]` | 否 | 类 JSON-Schema 的类型化配置字段，存储于 Tobi 配置中并由 Desktop/CLI 自动渲染。 |
| `[secrets.*]` | 否 | 具名密钥声明；其值绝不会存储于 `config.toml` 或明文插件目录中。 |

### 2.3 集中式白名单密钥与环境清洗

插件——尤其是云沙箱驱动和外部 API 集成——绝不应读取任意宿主环境变量（其中可能包含 LLM API 密钥、SSH agent 指针或无关的云凭据）。

1. **托管密钥存储**：`tobi-app-server` 将插件密钥保存在 `0600` 权限的凭据存储（`~/.tobi/credentials.json` 或平台钥匙串）中，按 `(plugin_id, secret_key)` 索引。
2. **白名单注入**：在 `tobi-plugin-host` 内初始化插件时，`tobi-app-server` **仅**传入该插件自身 `[secrets]` 清单中声明且由用户显式配置的 `secrets` 键。
3. **宿主环境清洗**：`tobi-plugin-host` 在执行插件代码前会剥离敏感的全局宿主环境变量（例如 `OPENAI_API_KEY`、`ANTHROPIC_API_KEY`、`GEMINI_API_KEY`、`AWS_*`、`GITHUB_TOKEN`，除非针对该特定插件显式列入白名单）。

---

## 3. 运行时拓扑、`tobi-plugin-host` 与单一共享插件环境

```mermaid
flowchart LR
    subgraph Clients["纯 RPC 客户端"]
        Desktop["apps/desktop\nTobi Desktop"]
        CLI["packages/tobi-cli\n`tobi` CLI"]
        Remote["Remote-Control Web"]
    end

    subgraph Core["tobi-app-server（核心 Python 环境）"]
        Router["JSON-RPC 2.0 路由器\n+ /plugin-ui 静态托管"]
        Kernel["ServerKernel\n（Thread、冻结 ToolRegistry、ArchiveStore）"]
        KernelPlugins["Kernel Tier PluginScope\n（ContextEngine、CostModel、llm/* 钩子）"]
        HostMgr["PluginHost 监管器\n（subproc + Job Object / 进程组）"]
    end

    subgraph PluginHost["tobi-plugin-host（共享环境：~/.tobi/plugin-env/）"]
        SDK["tobi-plugin-sdk (v1)"]
        Backend["Stable 后端插件\n（Tools、Commands、ext.* RPC）"]
        Sandbox["沙箱插件\n（OS / 容器 / 远程云）"]
        DeclUI["声明式 UI 处理器\n（纯 Python 视图）"]
        WebAssets["预构建 ui_dist/ 静态包"]
    end

    Desktop --> Router
    CLI --> Router
    Remote --> Router
    Router --> Kernel
    Kernel --> KernelPlugins
    Kernel --> HostMgr
    HostMgr <-->|"插件线协议 v1\n（基于 stdio/pipe 的 JSON-RPC 2.0）"| SDK
    SDK --> Backend
    SDK --> Sandbox
    SDK --> DeclUI
    Router -. "短期插件令牌\nCSP + sandbox=allow-scripts" .- WebAssets
```

### 3.1 磁盘目录布局

```text
~/.tobi/
├── config.toml                       # 已配置的市场源 + 非敏感插件设置
├── credentials.json                  # 0600 权限密钥存储（按插件白名单隔离）
├── plugin-env/                       # Stable Tier 插件的单一共享 Python 环境
├── marketplaces/
│   └── <alias>/                      # 联邦市场索引仓库的浅克隆（shallow Git clone）
│       └── index.json
└── plugins/
    ├── installed/
    │   └── <publisher>/<name>/<version>/
    │       ├── tobi-plugin.toml
    │       └── ...                   # 插件 Python 包 + 可选 ui_dist/ + skills/
    └── registry.json                 # 已安装版本、commit/SHA-256 来源信息、启用标志
```

### 3.2 单一共享插件环境管理

- **零依赖快速路径**：`dependencies` 仅包含 `tobi-plugin-sdk` 的插件会直接挂载到 `tobi-plugin-host` 的 `sys.path`，零包管理器开销。
- **试运行（Dry-Run）冲突防护**：安装或升级带有第三方 PEP 508 `dependencies` 的插件时，`tobi-app-server` 会使用 `uv pip install --dry-run`（若不可用则回退到 `pip install --dry-run`）针对 `~/.tobi/plugin-env/` 进行依赖解析，并受所有当前已启用插件的声明需求与 `tobi-plugin-sdk` 固定主版本范围的约束。
- **冲突时原子拒绝**：如果检测到任何依赖冲突，安装会干净中止并返回 `-32011 PLUGIN_DEPENDENCY_CONFLICT`，同时报告冲突的包/插件，绝不修改 `~/.tobi/plugin-env/` 或破坏现有插件。
- **核心隔离**：`tobi-plugin-sdk` 是唯一安装在 `~/.tobi/plugin-env/` 中的 Tobi 包；`tobi-core` 与 `tobi-harness` 严格保留在核心运行时环境中。

### 3.3 `tobi-plugin-host` 进程生命周期与干净热重载

1. **跨平台启动**：`tobi-app-server` 通过 `tobi_harness.sandbox.subproc` 启动 `tobi-plugin-host`（`stdin=PIPE`、`stdout=PIPE`、`stderr` 转发至结构化日志、Windows 上设置 `CREATE_NO_WINDOW`），置于 Windows Job Object / POSIX 进程组下管理。
2. **握手与健康检查**：启动时执行 `host.initialize`（报告 `plugin_api` 版本、核心能力与活跃插件列表），随后定期执行 `host.ping` 健康检查。
3. **崩溃隔离与恢复**：如果某个 Stable Tier 插件触发阻塞性原生崩溃或 `sys.exit()`，`tobi-app-server` 会保持在线，将受影响的待处理插件调用标记为失败，保留所有用户的 `Thread`，并以有界指数退避重启 `tobi-plugin-host`（在支持的情况下通过 `sandbox.session.resume` / `status` 重新绑定活跃的 `SandboxSession`）。
4. **干净热重载（`plugin.reload` / `/reload` 与 `thread.reload`）**：Tobi 不采用在已修改模块全局状态上脆弱地执行 `importlib.reload()` 的做法，而是在重载 Stable Tier 插件时排空在途调用、干净终止旧的 `tobi-plugin-host` 进程树，并启动全新的 `tobi-plugin-host`——从而保证干净的内存与全新的模块状态，同时依然遵守**单线程冻结工具集（Frozen Toolset per Thread）**（现有线程保留其冻结的工具定义，零 KV 缓存惩罚）。当用户希望在对话中途应用新安装的工具或更新后的 `AGENTS.md` 时，`/reload --apply`（`thread.reload`）会分叉出一个延续线程，继承历史记录、压缩后的上下文状态以及活跃的 `SandboxSession`（当服务商 KV TTL 已过期时 `kv_penalty_free = true`）。

---

## 4. `tobi-plugin-sdk` 与插件线协议 v1

### 4.1 `packages/tobi-plugin-sdk` 开发接口

`tobi-plugin-sdk` 是一个轻量级纯 Python 包（`>= 3.11`，最小依赖：标准库 + `pydantic` v2），提供声明式注册装饰器与类型化 DTO 契约：

- `PluginApp`：插件模块实例化的顶层容器（例如 `app = PluginApp()`）。
- `@app.tool(name, description, input_schema)`：注册异步工具处理器，接收经过校验的参数并返回 `ToolResult`。
- `@app.command(name, description, args_schema=None, aliases=())`：注册斜杠命令，通过 `command.list` / `command.execute` 自动暴露给 CLI、Desktop、Remote-Control 与 ACP。
- `@app.rpc(method)`：在 `ext.<publisher>.<name>.<method>` 下注册处理器，供前端/插件 RPC 调用。
- `@app.sandbox_backend(backend_id)`：注册一个生成 `SandboxSession` 实例的 `SandboxBackend` 实现。
- `@app.view(view_id, slot)`：注册声明式 UI 视图处理器（`render(ctx) -> PluginUiTree`、`on_action(ctx, action) -> PluginUiTree | None`）。
- `@app.mention_provider(prefix, *, title="", description="", icon="alternate_email")`：注册 `@prefix:` 搜索/解析提供者（`search(ctx, query) -> list[MentionItem]`、`resolve(ctx, item_id) -> MentionContent`）。
- `ProviderPlugin` *（来自 `tobi_plugin_sdk.provider`）*：模型供应商与线协议适配器基类（`auth_start`、`auth_complete`、`auth_poll`、`auth_refresh`、`auth_revoke`、`auth_status`、`resolve_request` [仅元数据，绝不传入 `messages`]、`list_models`，以及供档位 B `custom_transport` 使用的 `stream_complete` + `emit_text_delta` / `emit_reasoning_delta`）。
- `HostClient` *（通过上下文传入）*：受限且受权限门控的异步客户端，允许插件读取自身的 `settings`/`secrets`、发送日志/进度分块、推送 UI 更新（`notify_ui_updated`）或请求宿主批准的线程元数据（需要 `rpc_read_thread` 权限）——**绝不**暴露原始 `ServerKernel` 或 `ThreadState` 内存引用。

### 4.2 插件线协议 v1（`tobi-app-server` <-> `tobi-plugin-host`）

所有消息均在 `stdio`/管道上使用换行分隔的 JSON-RPC 2.0。每个请求/响应模型均使用 Pydantic `ConfigDict(extra="ignore")`，以确保增量字段绝不会破坏较旧或较新的对端。

| 类别 | 方法 | 方向 | 用途 |
|---|---|---|---|
| **Host 生命周期** | `host.initialize` | Server -> Host | 协商 `plugin_api`（`"1"`）、服务端版本与特性标志。 |
| | `host.ping` | Server -> Host | 存活性检查与内存/工作进程诊断。 |
| | `host.load_plugin` | Server -> Host | 加载插件包，并注入经校验的 `settings`、白名单 `secrets` 与已授予的 `permissions`。 |
| | `host.unload_plugin` | Server -> Host | 运行插件清理钩子并移除插件处理器。 |
| | `host.shutdown` | Server -> Host | 优雅排空并退出进程。 |
| **后端（Backend）** | `tool.invoke` | Server -> Host | 执行已注册的插件工具（`thread_id`、`turn_id`、`call_id`、`args`）。 |
| | `command.invoke` | Server -> Host | 执行已注册的插件斜杠命令。 |
| | `rpc.invoke` | Server -> Host | 分发 `ext.<publisher>.<name>.*` RPC 调用。 |
| | `mention.search` / `mention.resolve` | Server -> Host | 查询并解析来自 `@app.mention_provider` 插件的 `@prefix:` 条目。 |
| **供应商（Provider）** | `plugin.provider.auth_start` / `complete` / `poll` / `refresh` / `revoke` / `status` | Server -> Host | 编排 PKCE / Device Code / API Key 登录、单飞（single-flight）令牌刷新、注销与认证状态查询。 |
| | `plugin.provider.resolve_request` | Server -> Host | 档位 A（`native_adapter`）仅元数据请求解析（返回 `protocol`、`api_base`、`headers`、`extra_body`、`protocol_options`；**不包含 `messages`**），复用内核原生传输并保持 Prompt KV Cache 温暖。 |
| | `plugin.provider.list_models` | Server -> Host | 发现插件供应商或已注册 `protocol_id` 支持的模型与能力列表。 |
| | `plugin.provider.get_quota` | Server -> Host | 查询订阅或速率配额窗口（`ProviderQuotaResult`），向插件传入当前凭据与最新捕获的 HTTP 响应头。 |
| | `plugin.provider.stream_complete` | Server -> Host | 档位 B（`custom_transport`）自定义线协议补全执行，通过 `stream.chunk` 流式回传 `provider_llm` 增量。 |
| **沙箱（Sandbox）** | `sandbox.backend.targets` | Server -> Host | 可选目标实例发现（`SandboxBackend.list_targets`），返回可选 `SandboxTarget[]` 实例/配置项及其 `sandbox_config` 供前端二级下拉选择。 |
| | `sandbox.session.create` | Server -> Host | 实例化并启动绑定到新 `Thread` 的 `SandboxSession`。 |
| | `sandbox.session.status` / `suspend` / `resume` / `destroy` | Server -> Host | 管理远程/容器/本地会话生命周期。 |
| | `sandbox.exec.start` / `sandbox.exec.cancel` | Server -> Host | 在沙箱内执行命令，支持流式输出与进程树取消。 |
| | `sandbox.fs.list` / `stat` / `read` / `write` / `delete` | Server -> Host | 基础文件系统代理操作（`fs_mode = "proxied"`）。 |
| | `sandbox.fs.apply_patch` / `grep` / `glob` | Server -> Host | 在沙箱内执行高层单次 RTT 批量工作区操作。 |
| | `sandbox.git.status` / `git.diff` | Server -> Host | 在沙箱内检查工作区 VCS 状态。 |
| | `sandbox.checkpoint.create` / `checkpoint.restore` | Server -> Host | 回合前检查点捕获与确定性 `turn.rollback` 恢复。 |
| | `sandbox.port.forward` / `port.unforward` / `port.list` | Server -> Host | 将沙箱端口安全映射到本地回环 `127.0.0.1:<local_port>`（或托管 HTTPS 预览链接），并在会话销毁时自动拆除隧道。 |
| | `sandbox.sync.start` / `sync.stop` / `sync.now` / `sync.status` | Server -> Host | 可选原生文件同步钩子（`proxied` 会话省略时由 Tobi Core 自动提供 `WorkspaceFileSyncEngine` 回退）。 |
| | `sandbox.pty.open` / `pty.write` / `pty.resize` / `pty.close` | Server -> Host | 可选交互式终端 PTY 转发（`PtyOpenRequest` -> `PtyInfo`），使内置终端直接附着到沙箱 Shell。 |
| **前端 UI** | `ui.render` | Server -> Host | 渲染声明式 UI 插槽的初始/刷新后的 `PluginUiTree`。 |
| | `ui.action` | Server -> Host | 分发用户按钮/表单/标签页交互并接收更新后的 UI 树/副作用。 |
| **反向流（Reverse Streams）** | `stream.chunk` | Host -> Server | 为活跃的 `exec` 或 `tool.invoke` 流式传输 `stdout`/`stderr`/进度分块，以及为档位 B `custom_transport` 传输 `stream_kind = "provider_llm"`（`text` / `reasoning` 增量）。 |
| | `ui.updated` | Host -> Server | 向已连接的客户端推送响应式 `PluginUiTree` 更新。 |
| | `sandbox.sync.updated` | Host -> Server | 在后台文件同步期间推送响应式 `FileSyncStatus` 状态更新。 |
| | `sandbox.pty.output` / `sandbox.pty.exit` | Host -> Server | 推送交互式 PTY 实时输出与退出码（`HostClient.notify_sandbox_pty_output` / `notify_sandbox_pty_exit`）。 |
| | `log.emit` | Host -> Server | 将结构化插件诊断日志路由至 `tobi-app-server` 日志。 |
| | `host.thread.read` | Host -> Server | 受权限门控的线程元数据读取（需要 `rpc_read_thread = true`）。 |

---

## 5. 沙箱插件规范（本地 OS、容器与远程/云端）

由于 Tobi 从第一天起就同时支持**远程与云端容器**以及原生操作系统沙箱（`sandbox-exec`、`bwrap`、Windows 写受限令牌）和本地 Docker/Podman 容器，旧版仅支持 Shell 的 `SandboxLauncher` 服务缝已扩展为两级 **`SandboxBackend` + `SandboxSession`** 架构。

### 5.1 两级服务缝（`SandboxBackend` 与 `SandboxSession`）

1. **`SandboxBackend`（全局描述符与工厂）**：
   - 由内置 OS 后端或 `[capabilities.sandbox]` 插件注册。
   - 声明 `backend_id`、`kind`（`"local_os" | "local_container" | "remote_cloud"`）、`fs_mode`（`"host_shared" | "proxied"`）、`supported_policies`、`supports_network_isolation`、`supports_ro_git`、`supports_native_checkpoint`、`supports_suspend_resume`、`supports_port_forward`、`supports_file_sync`、`supports_pty`、`supports_targets` 以及可选的配置/密钥要求。
   - 可选重写 `async def list_targets(self, workspace_root: str | None = None) -> list[SandboxTarget]`（重写后自动上报 `supports_targets = true`），让用户在「新建会话」和「自动化」中直接下拉选择具体云沙箱实例/配置；选中项的 `config` 字典会作为 `sandbox_config` 透传给 `thread.create`。
2. **`SandboxSession`（绑定至 `ThreadState`）**：
   - 在 `thread.create` 期间使用选定的 `sandbox_backend`（默认为本地 OS 后端）与 `sandbox_policy` 创建一次。
   - 在 `Thread` 的整个生命周期内冻结。任何在任务中途更改 `sandbox_policy` 或 `sandbox_backend` 的尝试都会失败并返回 `-32006 SANDBOX_SWITCH_FORBIDDEN`。

### 5.2 四个 `SandboxSession` 子协议

1. **生命周期（`create`、`status`、`suspend`、`resume`、`destroy`、`health`）**：
   - `create(thread_id, workspace_root, policy, config)` 预配或附着到执行环境（例如启动远程容器/微虚机、克隆或挂载工作区状态，并返回 `session_id`、`state`：`"ready" | "starting" | "suspended" | "error"` 以及可选的 `workspace_handle`）。
   - `suspend` / `resume` 支持空闲自动暂停，并在下一次 `turn.start` 或 `fs.*` 检查时无缝唤醒，而不丢失线程状态。
   - `destroy` 在删除线程或显式清理时干净销毁临时容器/虚拟机。
2. **命令执行（`exec`、`cancel`）**：
   - 接收 `ExecRequest`（`command` 或 `argv`、`cwd`、`env`、`timeout_s`、`stream`）并返回 `ExecResult`（`exit_code`、`stdout`、`stderr`、`timed_out`、`duration_s`、`blocked`）。
   - 流式执行发送 `stream.chunk` 事件并映射为 `tool_call` 的 `item.delta` 通知。
   - `turn.cancel` 调用 `cancel(exec_id)`（并在本地通过 Windows Job Objects / POSIX 进程组完成全进程树清理，或在容器/远程端传播信号）。
3. **文件系统代理（`fs_mode`：`"host_shared"` 与 `"proxied"`）**：
   - **`host_shared` 快速路径**：本地 OS 沙箱与绑定挂载的本地容器直接与宿主共享 `workspace_root`。Tobi 的纯 Python 核心工具（`read_file`、`apply_patch`、`grep`、`glob`）与 `fs.list`/`fs.read` 直接在 `tobi-harness` 中执行，零额外 RPC 跳数。
   - **`proxied` 远程/容器路径**：隔离容器与远程/云端沙箱拥有规范的工作区文件系统。`tobi-harness` 将 Agent 核心工具（`read_file`、`apply_patch`、`grep`、`glob`）**以及**客户端 RPC（`fs.list`、`fs.read`）一并路由通过 `SandboxSession.fs`：
     - **基础原语**：`list_dir`、`stat`、`read_bytes`、`write_bytes`、`delete`。
     - **高层批量原语**：`apply_patch`、`grep`、`glob`。远程插件实现这些原语，使多文件搜索与原子补丁在容器内通过**单次网络往返**即可完成。
     - **优雅能力回退**：如果较旧或极简的 `proxied` 插件省略了 `grep`、`glob` 或 `apply_patch`，`tobi-harness` 会自动回退为执行辅助脚本或组合基础 `fs` 原语，而不会导致 Turn 失败。
4. **Git 与回合检查点（`git` 与 `checkpoint`）**：
   - `git_status` 与 `git_diff` 将 `git.*` RPC 路由进活跃的 `SandboxSession`，确保 `Tobi Desktop`、`tobi` CLI、Remote-Control 与 `tobi acp` 查看到准确的远程差异。
   - `checkpoint_create(turn_id)` 与 `checkpoint_restore(checkpoint_id)` 驱动回合前快照与 `turn.rollback`：
     - 默认策略：在沙箱内部执行的轻量级 Git tree/ref 快照（`git write-tree` + `refs/tobi/checkpoints/<thread_id>/<turn_id>`）。
     - 原生策略（当 `supports_native_checkpoint = true` 时）：同时捕获未提交文件**与**环境/依赖变更的容器/磁盘/微虚机快照。
5. **端口转发（`port_forward`、`port_unforward`、`port_list`）**：
   - 当 `supports_port_forward = true`（或重写了 `SandboxSession.port_forward`）时，云端/容器沙箱可将远程监听端口映射到本地回环地址（`127.0.0.1` / `localhost` / `::1`），接收 `PortForwardRequest` 并返回 `PortForwardInfo`（`forward_id`、`remote_port`、`local_host`、`local_port`、`protocol`、`local_url`、`preview_url`、`label`、`state`）。
   - **仅限回环安全不变量**：`tobi-harness` 会拒绝任何非回环 `local_host`（如 `"0.0.0.0"`）或非 `http(s)` 的 `preview_url`，并返回 `-32012 PLUGIN_PERMISSION_DENIED`。
   - **无泄漏生命周期清理**：`tobi-plugin-host` 在执行 `sandbox.session.destroy` 或卸载插件前会自动遍历活跃端口并调用 `port_unforward` 清理隧道。
6. **工作区实时文件同步（`sync_start`、`sync_stop`、`sync_now`、`sync_status`）**：
   - **原生 + Core 回退混合架构**：重写 `SandboxSession.sync_start` / `sync_stop` / `sync_now`（或声明 `supports_file_sync = true`）的远程/云端插件执行原生高速同步驱动（`engine = "native"`，可选通过 `HostClient.notify_sandbox_sync_updated` 推送更新）；未实现这些方法的 `proxied` 沙箱插件会自动继承 Tobi Core 的纯 Python `WorkspaceFileSyncEngine`（`engine = "core_fallback"`），基于 `fs_list` / `fs_read` / `fs_write` / `fs_delete` 监听并同步 `workspace_root`（带路径穿越防护与 `.git`、`node_modules`、`__pycache__`、`.venv` 默认忽略规则）。
   - **生命周期清理**：在 `suspend`、`destroy` 及 `tobi-plugin-host` 会话清理时自动停止后台监听。
7. **交互式终端 PTY 转发（`pty_open`、`pty_write`、`pty_resize`、`pty_close`）**：
   - 当 `supports_pty = true`（或重写了 `SandboxSession.pty_open`）时，`tobi-harness` 会将绑定到该沙箱线程的 `pty.open` / `pty.write` / `pty.resize` / `pty.close` 路由进插件的 `SandboxSession`（`PtyOpenRequest` -> `PtyInfo`），使 Tobi Desktop 内置终端直接附着到远程/容器 Shell，而非宿主机本地 Shell。
   - 插件通过 `await self.emit_pty_output(pty_id, data)` 与 `await self.emit_pty_exit(pty_id, exit_code)`（底层对应 `HostClient.notify_sandbox_pty_output` / `notify_sandbox_pty_exit`）向宿主终端推送实时输出与退出码。
   - **优雅回退**：当 `supports_pty = false`（默认）时，`pty.open` 自动回退到本地宿主机 PTY，不影响现有插件。

### 5.3 诚实的 3 层安全强制执行

沙箱插件必须如实声明其强制执行能力，绝不能静默忽略策略约束：
- 如果用户创建 `Thread` 时请求 `read-only` 或 `workspace-write`（`.git` 只读 + 网络隔离），而所选的 `SandboxBackend` 不支持该 `SandboxPolicy` 或 `supports_ro_git = false` / `supports_network_isolation = false`，`tobi-app-server` 必须拒绝创建并返回 `-32012 PLUGIN_PERMISSION_DENIED`（或显式策略不兼容错误），或者在降级前要求显式用户确认——绝不能将未隔离的远程 Shell 伪装成沙箱。

---

## 6. 前端插件规范（声明式 UI、沙箱 `iframe` 与纯数据主题）

Tobi 的前端可扩展性支持严格通过 `tobi-app-server` 路由的**两个共存 UI 层**以及**纯数据主题包（Theme bundles）**，从而保持 **Pure-RPC Desktop**、**Remote-Control Web 对等性**以及面向 Python 贡献者的**零 Node/Electron 依赖**。

### 6.1 层级插槽树、组合模式与受保护核心插槽

插件将 UI 挂载到以点分隔规范路径建模的**层级插槽树（Hierarchical Slot Tree）**中（`SlotRegistry`、`normalize_slot_path`）。简短的 v1 别名依然完全受支持，并会自动规范化为其规范路径：

| 规范插槽路径 | 短别名 | 宿主放置位置 | 支持的 UI 层 | 默认 / 典型模式 |
|---|---|---|---|---|
| `workbench.left_rail` | `left_rail_view` | 左侧栏顶级导航视图 | 声明式 UI、沙箱 `iframe` | `list` |
| `workbench.right_rail` | — | 右侧边缘活动栏入口 | 声明式 UI、沙箱 `iframe` | `list` |
| `workbench.side_panel` | `side_panel` | 右侧边缘可固定侧边面板（`default_pinned`） | 声明式 UI、沙箱 `iframe` | `list` |
| `workbench.header.actions` | — | 工作台顶部标题栏操作按钮 | 声明式 UI | `list` |
| `workbench.overlay` | `floating_widget` | 工作区框架内的有界角落浮窗组件 | 声明式 UI、沙箱 `iframe` | `list` |
| `workbench.companion_window` | `companion_window` | 可选的由 Electron 宿主管理的无边框沙箱窗口 | 沙箱 `iframe` | `list` |
| `conversation.header` | — | 线程对话顶部横幅/条带 | 声明式 UI、沙箱 `iframe` | `list` |
| `conversation.composer.above` | `composer_companion` | 紧邻输入框上方的紧凑条带（桌宠与伴侣组件） | 声明式 UI、沙箱 `iframe` | `list` |
| `conversation.composer.actions` | — | 输入框工具栏内的紧凑操作按钮/胶囊 | 声明式 UI | `list` |
| `conversation.item` | `thread_item` | `Thread` 消息流中的内联卡片（`Item.kind = "plugin_ui"`） | 声明式 UI、沙箱 `iframe` | `list` |
| `conversation.tool_call` | — | 具名工具的自定义渲染器（`slot_key = <tool_name>`） | 声明式 UI、沙箱 `iframe` | `keyed` / `chain` |
| `inspector.tabs` | `inspector_tab` | 右侧 Inspector 面板标签页 | 声明式 UI、沙箱 `iframe` | `list` |
| `settings.sections` | `settings_panel` | Tobi 设置中独立的插件设置/密钥区块 | 自动生成 `[settings]`/`[secrets]` + 声明式 UI / WebView | `list` |
| `settings.section` | `settings_section` | 注入现有设置分组（`settings_group`：`"plugins"` \| `"appearance"` \| `"sandbox"`）的键值行/子区块 | 声明式 UI、沙箱 `iframe` | `list` / `keyed` |
| `status_bar.left` | — | 线程状态栏左侧 | 声明式 UI | `list` |
| `status_bar.right` | `status_hud` | 线程状态栏右侧（紧凑遥测/状态徽章） | 声明式 UI | `list` |
| `ext.<publisher>.<name>.*` | — | 插件自有的自定义插槽命名空间（强制匹配所属 `plugin_id`） | 声明式 UI、沙箱 `iframe` | `list` / `keyed` |

#### 四种安全组合模式（`slot_mode`）与冲突检测

每个视图声明都可指定 `slot_mode`（默认为 `"list"`）、可选的 `slot_key` 以及数值 `order`（默认 `100`）：

1. **`list`** *（默认）*：多个插件按 `(order, plugin_id, view_id)` 确定性排序并追加到同一插槽中。
2. **`keyed`**：按 `slot_key` 分发（必填；缺少 `slot_key` 将被拒绝并返回 `-32602 INVALID_PARAMS`）。非常适合 `conversation.tool_call` 自定义工具渲染器（`slot_key = "golden_echo"`）或 `settings.section` 键值行。
3. **`single`**：同一时间最多由一个活跃视图独占该插槽。
4. **`chain`**：有序回退链；渲染器可返回 `PluginUiTree(handled=False, ...)` 将渲染权干净地传递给下一个插件或 Tobi 内置的回退视图（例如 Tobi 的默认工具卡片）。

- **确定性冲突解决**：当两个插件竞争同一 `single` 插槽或相同的 `(keyed, slot_key)` 时，`SlotRegistry` 会应用已配置的 `winner_overrides`，或确定性地选择最先注册的胜出者，同时在 `plugin.ui.list` 中输出结构化的 `conflicts` 诊断信息——绝不会静默劫持其他插件的 UI。

#### 受保护核心插槽（`core.*`）与 Z-Index 防护

- **受保护核心插槽**：`core.*`（`core.approval_modal`、`core.permission_dialog`、`core.secrets_input`、`core.auth_prompt`）永久保留给 Tobi 可信宿主。任何尝试注册 `core.*` 插槽（或其自身 `<publisher>.<name>` 之外的跨插件 `ext.*` 插槽）的插件都会被拒绝并返回 `-32012 PLUGIN_PERMISSION_DENIED`。
- **Z-Index 与点击劫持防护（`workbench.overlay`、`conversation.composer.above`、`workbench.companion_window`）**：伴侣浮层与浮动微件必须严格渲染在 Tobi 安全 `PendingApproval` 及确认模态层之下，且绝不能拦截、遮挡或伪造审批提示。

### 6.2 第 1 层：声明式 UI（`PluginUiTree` v1 — 纯 Python，默认）

声明式 UI 让 Python 插件无需编写 HTML、CSS 或 JavaScript 即可构建丰富的交互界面：

1. **编写方式**：`@app.view(view_id, slot)` 处理器返回一个类型化的 JSON 节点树（`PluginUiTree`，`schema_version = "1"`）。
2. **封闭组件原语（v1）**：
   - 布局：`stack`、`row`、`card`、`tabs`、`divider`
   - 展示：`text`、`markdown`、`code_block`、`diff_view`、`table`、`badge`、`key_value`、`progress`、`empty_state`
   - 交互：`input`、`select`、`toggle`、`button`、`action_bar`
3. **动作循环**：点击按钮或提交表单会通过 `tobi-app-server` -> `tobi-plugin-host`（`ui.action`）触发 `plugin.ui.action`（`{ plugin_id, view_id, action_id, values, thread_id? }`）。插件也可以通过 `ui.updated` -> `thread.event`（`plugin.ui.updated`）推送响应式状态刷新。
4. **优势**：零 XSS 攻击面、原生对齐 Tobi Design Tokens（浅色/深色/高对比度）、在 Desktop 与 Remote-Control 中渲染完全一致，并在 `tobi` CLI 中自动回退为文本/表格渲染。

### 6.3 第 2 层：沙箱 `iframe` WebView（预构建静态包）

适用于需要自定义画布、图表或交互式拓扑图的插件：

1. **预构建分发（零运行时打包器）**：插件在其 Python wheel/仓库的 `assets_dir` 下打包预编译的静态文件（例如 `ui_dist/index.html` + JS/CSS）。`tobi-app-server`、`apps/desktop` 和 Python 贡献者在安装或运行时都绝不会运行 Vite/npm/Node。
2. **作用域受限的资源托管**：`tobi-app-server` 在 `/plugin-ui/<publisher>/<name>/<view_id>/<asset_path>` 下提供静态资源服务，并由通过 `plugin.ui.token` 签发的**短期、插件作用域受限的能力令牌**进行访问控制（绝不使用主服务端配对令牌）。
3. **严格沙箱与 CSP**：
   - 宿主客户端在如下标签内渲染视图：
     ```html
     <iframe sandbox="allow-scripts" referrerpolicy="no-referrer" ...></iframe>
     ```
   - **严格禁止** `allow-same-origin` 与 `allow-top-navigation`。该 `iframe` 拥有不透明源（opaque origin），对宿主 DOM、Electron `ipcRenderer` 或 Node `fs` 零访问权限，且无法读取主配对令牌。
   - 服务端响应强制执行严格响应头：
     `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'none'; object-src 'none'; frame-ancestors 'self' http://127.0.0.1:* https://*`
     （通过 `connect-src 'none'` 防止未经中介的数据外泄——网络访问均在受 `[permissions].network_hosts` 约束的 Python 后端中进行）。
4. **Tobi UI Bridge v1（`window.postMessage`）**：
   宿主客户端与 `iframe` 之间桥接类型化消息信封：
   - `tobi:theme`（Host -> `iframe`）：Tobi Design Tokens 的实时 CSS 自定义属性值（`--surface-*`、`--on-surface*`、`--primary`、`--hairline`、字体族）。
   - `tobi:context`（Host -> `iframe`）：只读 `{ thread_id, slot, view_id, locale, plugin_id }`。
   - `tobi:activity`（Host -> `iframe`）：脱敏后的 `ActivityEvent` 脉冲（`{ agent_state, tool_kind?, kv_hit_rate?, ttl_expired }`，其中 `agent_state` 为 `"idle" | "thinking" | "running_tool" | "awaiting_approval" | "folding" | "completed" | "error"`，`tool_kind` 为 `"read" | "edit" | "shell" | "search" | "other" | null`），使桌宠与伴侣组件能够做出响应，而不会接收原始提示词、文件内容或密钥。
   - `tobi:rpc`（`iframe` -> Host -> `tobi-app-server`）：严格限制在插件自身 `ext.<publisher>.<name>.*` 命名空间，以及 `[permissions]` 中声明且经用户授权的核心只读方法：`fs.list`、`fs.read`、`git.status`、`git.diff`（需 `fs_read = true`），以及 `thread.list`、`thread.get`、`context.inspect`、`sandbox.session.status`（需 `rpc_read_thread = true`）。其中 `thread.list` / `thread.get` 仅返回只读元数据摘要（`thread_id`、`title`、`updated_at`、`workspace`、`workspace_root`、`project_id`、`sandbox_backend`、`active_turn_id`），绝不暴露密钥或写权限；未授权时严格返回 `-32012`。
   - `tobi:shortcut:register` / `tobi:shortcut:unregister`（`iframe` -> Host）与 `tobi:shortcut:result` / `tobi:shortcut:triggered`（Host -> `iframe`）：受控插件快捷键（`{ id, accelerator, label, scope? }`）。核心快捷键优先级永远最高，冲突时返回 `{ type: "tobi:shortcut:result", id, ok: false, reason: "conflict" }` 拒绝抢占；未冲突的快捷键会登记进「设置 -> 快捷键」供用户改键或禁用，触发时向对应 `iframe` 回传 `{ type: "tobi:shortcut:triggered", id }`。
   - `tobi:navigate_thread`（`iframe` -> Host）：请求宿主将主视图切换到指定会话 `{ thread_id }`（零安全风险，适用于通知卡片与桌宠气泡）。
   - `tobi:composer:insert`（`iframe` -> Host）：将 `{ text, mode?: "append" | "replace" }` 填入当前输入框草稿（仅填草稿，**绝不**自动发送）。
   - `tobi:composer:register_action` / `tobi:composer:unregister_action`（`iframe` -> Host）与 `tobi:composer:action_triggered`（Host -> `iframe`）：在聊天输入框工具栏安全挂载原生风格声明式按钮（`{ id, label, icon?, tooltip?, disabled? }`），零宿主 DOM 暴露；点击时向对应 `iframe` 回传 `{ type: "tobi:composer:action_triggered", id, draft }`，WebView 卸载时自动反注册。
   - `tobi:side_panel:open`（Host -> `iframe`）：当用户在对话流中点击插件工具返回的声明式 `ToolResult.cards`（如 `{ kind: "file_card", title, subtitle?, path?, action: { type: "open_side_panel", plugin_id, view_id, params? } }`）时，自动唤起右侧栏对应插件视图并将 `{ plugin_id, view_id, params }` 传给该 `iframe`。
   - `tobi:notify`（`iframe` -> Host）：非侵入式 Toast/横幅通知请求。
   - `tobi:open_external`（`iframe` -> Host）：由宿主中介的外部 URL 确认提示（仅限 `https://`）。
5. **后端只读生命周期事件总线（`@app.on_event`）**：
   Python 稳定层插件（`tobi-plugin-sdk`）可通过 `@app.on_event("turn.started" | "turn.completed" | "turn.error" | "approval.requested" | "question.requested" | "tool.after" | "*")` 订阅非阻塞、脱敏后的只读生命周期事件。事件载荷仅包含安全元数据（`thread_id`、`turn_id`、`thread_title`、`workspace`、`tool_name`、`ok`、脱敏后的 `error_message`/`reason` 等），绝不暴露密钥、原始工具参数或命令输出。

### 6.4 纯数据主题插件（`[[capabilities.themes]]`）

插件无需编写 Python 代码或启动 `tobi-plugin-host` 即可分发浅色/深色 Design Token 主题：

1. **清单声明**：声明 `[[capabilities.themes]]` 条目（`id`、`name`、`appearance`：`"light" | "dark"`、`file`、可选 `description`）。
2. **令牌与 CSS 安全校验**：`ThemeRegistry` 会对照与 Tobi CSS 自定义属性匹配的 48 个 `ALLOWED_THEME_TOKENS`（`--primary`、`--surface*`、`--on-surface*`、`--diff-*`、`--ui-font-*`、`--radius-*` 等）以及可选的 `ansi` 与 `syntax` 调色板校验每个令牌名称，拒绝未知令牌及不安全的 CSS 载荷（`url(`、`expression(`、`javascript:`、`vbscript:`、`data:`、`@import`、`;`、`{`、`}`、`/*`）。
3. **同步首屏绘制引导、多壁纸轮播、用户主题目录与实时覆盖**：桌面端客户端会缓存用户选择的白名单 CSS 令牌与壁纸快照，以便在 `index.html` 中于 React 挂载前同步恢复（零 FOUC 闪烁），随后再对照 `theme.list` / `theme.get` 进行水合。`ThemeRegistry` 会同时扫描 `~/.tobi/themes/*.json` 下的用户纯数据主题（标注 `source: "user"`、`removable: true`，本地壁纸资产存放在 `~/.tobi/themes/assets/`）。主题支持向后兼容的单 `wallpaper` 与多壁纸 `wallpapers[]`（`png/jpg/webp/avif/mp4/webm`，魔数校验、单文件上限 50 MiB、禁外链与 SVG）以及 `active_wallpaper_index`、`rotation_mode`（`fixed` / `sequential` / `random`）、`rotation_minutes`、`opacity`、`blur`、`glass`，由 `/theme-wallpaper/<encoded_id>` 与 `/theme-wallpaper/<encoded_id>/<idx>`（别名 `/plugins/themes/<encoded_id>/wallpaper/<idx>`）只读下发。Tobi Desktop 提供独立的 **「设置 → 外观」** 卡片画廊与左右双栏主题编辑器，全部操作通过纯 RPC（`theme.save`、`theme.delete`、`theme.wallpaper.add`、`theme.wallpaper.remove`、`theme.export`、`theme.import`）完成并在删除时自动清理孤儿壁纸资产。交互式外观工作室插件仅在获得 `[permissions].theme_override = true` 授权时，才可通过 WebView `tobi:rpc` 调用 `theme.override` / `theme.clear_override`。

### 6.5 可插拔 TUI 前端（`[[capabilities.frontend.tui_frontends]]`）

除了 Tobi 内置的 Python TUI（基于 Textual 的 `python-fullscreen` 与基于 Rich/REPL 的 `python-inline`）之外，插件还可以在 `tobi-plugin.toml` 中使用 `[[capabilities.frontend.tui_frontends]]` 声明替代终端 UI 前端——既可以是纯 Python（`runtime = "python"`），也可以是编译后的原生二进制文件（`runtime = "native"`，例如通过 WebSocket（`ws`，默认共享本地服务端）或 `stdio` 讲 `tobi-app-server` JSON-RPC 2.0 协议的 C++/Rust 程序）：

```toml
[[capabilities.frontend.tui_frontends]]
id = "native-cpp"                      # Slug matching ^[a-z0-9][a-z0-9_-]*$
name = "Tobi Native C++ TUI"
description = "Zero-dependency C++20 native TUI frontend."
runtime = "native"                     # "python" (default) | "native"
modes = ["fullscreen", "inline"]       # Supported terminal modes
priority = 100                         # Higher wins in --tui-frontend auto / native
entry = ""                             # Python module:callable when runtime = "python"
command = ["bin/tobi-tui-native"]      # Relative executable path inside plugin_dir
transports = ["ws", "stdio"]           # Supported transports: "ws" | "stdio"

[capabilities.frontend.tui_frontends.platform_commands]
win32 = ["bin/tobi-tui-native.exe"]
linux = ["bin/tobi-tui-native"]
darwin = ["bin/tobi-tui-native"]
```

#### 路径限制与安全不变量

- `command[0]` 与 `platform_commands.<platform>[0]` 中的可执行文件路径必须是**插件目录（`plugin_dir`）内的相对路径**。绝对路径（POSIX `/...`、Windows `C:\...`、UNC `\\...`）与 `..` 路径穿越段会在清单校验和启动阶段被拒绝。
- 用户可通过 `--tui-frontend <python|native|auto|id>`、`TOBI_TUI_FRONTEND` 或 `config.toml`（`tui_frontend` / `[tui].frontend`）显式选择前端，默认值为 `"python"`。

#### 原生 TUI CLI 与协议契约（`runtime = "native"`）

原生 TUI 可执行文件作为纯 JSON-RPC 2.0 客户端运行，默认通过回环 WebSocket 附着到共享的本地 `tobi-app-server`（`~/.tobi/run/server.json`，按需拉起），或回退到私有的 `stdio` 子进程（`tobi-app-server --stdio`），而无需在 UI 进程中引入 Textual 或进程内内核：

| 标志 / 环境变量 | 语义 |
|---|---|
| `--version` | 打印 `<name> <version>` 并以状态码 `0` 退出。 |
| `--probe` | 打印单行 JSON 元数据（`{"plugin_api":"1","id":"...","version":"...","runtime":"native","modes":[...],"transports":[...]}`）并以状态码 `0` 退出。 |
| `--workspace <dir>` | 由 `tobi` CLI 传入的目标工作区目录。 |
| `--thread <id>` | 附着到现有的线程 ID。 |
| `--continue` | 附着到最近更新的线程。 |
| `--since-seq <n>` | 重放序列号 `n` 之后缓存的线程事件。 |
| `--mode <fullscreen\|inline\|auto>` | 请求的终端模式。 |
| `--prompt <text>` | 可选的初始提示词，立即作为 `turn.start` 发送。 |
| `--server-cmd <cmd>` | 可选的服务端命令覆盖（使用 `stdio` 传输）。 |
| `--stdio` | 强制使用私有 `stdio` 子服务端，而不附着到共享 WebSocket 服务端。 |
| `--isolated` | 不附着到共享本地服务端（使用私有 `stdio`；亦可通过 `TOBI_ISOLATED=1` 启用）。 |
| `--ws-url <url>` | 直接附着到运行中的回环 `tobi-app-server` WebSocket 端点（`/ws`）。 |
| `--ws-token <token>` | 用于 `--ws-url` 的 Bearer 配对令牌。 |
| `TOBI_SERVER_ARGV` | 用于 `stdio` 模式和按需启动共享本地服务端的 argv 字符串 JSON 数组（例如 `["python", "-m", "tobi_harness.app_server", "--stdio"]`），并保留 `PYTHONPATH`。 |

---

## 7. 联邦 Git 托管插件市场

市场状态、搜索、安装与权限治理均驻留在 **`tobi-app-server`** 内部——绝不存放在 Desktop `localStorage` 中——使 `Tobi Desktop`、`tobi` CLI 与 Remote-Control 共享单一权威插件目录。

### 7.1 联邦 Git 源（Tap / Bucket 模型）

- 用户在 `~/.tobi/config.toml` 中（或通过 `marketplace.source.add` / `tobi marketplace add`）配置一个或多个 Git 仓库：
  ```toml
  [[marketplace.sources]]
  alias = "official"
  url = "https://github.com/tobi-hq/marketplace.git"
  branch = "main"
  enabled = true

  [[marketplace.sources]]
  alias = "corp-internal"
  url = "https://git.corp.example/ai/tobi-plugins.git"
  branch = "main"
  enabled = true
  ```
- `tobi-app-server` 在 `~/.tobi/marketplaces/<alias>/` 下维护浅克隆（`git clone --depth 1` / `git fetch`），支持即时离线搜索与检查。

### 7.2 注册表布局与 `index.json` 模式（v1）

每个 Git 市场仓库在其根目录包含一个规范的 `index.json`：

```json
{
  "schema_version": "1",
  "source_name": "Tobi Official Marketplace",
  "updated_at": "2026-12-13T00:00:00Z",
  "plugins": [
    {
      "id": "acme/cloud-devbox",
      "name": "Acme Cloud DevBox",
      "publisher": "acme",
      "summary": "Ephemeral cloud microVM sandbox with live port inspector.",
      "license": "Apache-2.0",
      "trust_tier": "verified",
      "capabilities": ["backend", "sandbox", "frontend", "skills"],
      "tags": ["sandbox", "cloud", "microvm"],
      "homepage": "https://github.com/acme/tobi-cloud-devbox",
      "icon": "assets/logo.svg",
      "latest": "1.2.0",
      "versions": {
        "1.2.0": {
          "plugin_api": "1",
          "tier": "stable",
          "python_requires": ">=3.11",
          "source": {
            "kind": "git",
            "url": "https://github.com/acme/tobi-cloud-devbox.git",
            "commit": "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678",
            "subdir": "."
          },
          "sha256_manifest": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
          "permissions": {
            "network_hosts": ["api.devbox.acme.example"],
            "sandbox_exec": true,
            "rpc_read_thread": true,
            "kernel_in_process": false
          }
        }
      }
    }
  ]
}
```

> [!NOTE]
> **插件 Logo（`icon` / 别名 `logo`）**：`tobi-plugin.toml` 的 `[plugin].icon` 与 `index.json` 的 `"icon"`（或 `"logo"`）均为可选字段，支持四种形式：
> 1. **包内相对图片路径**（支持 `.svg`/`.png`/`.webp`/`.jpg`/`.jpeg`/`.gif`/`.ico`，最大 256 KiB，拒绝路径穿越与 `..`）——本地缓存或安装时会自动编码为 base64 `data:image/...` URI；通过 HTTP 拉取纯 `index.json` 时会自动按固定的 `commit` SHA 拼接为 GitHub/GitLab raw HTTPS 地址；
> 2. **`https://` 外链图片 URL**；
> 3. **安全的 `data:image/...;base64,...` URI**；或
> 4. **Material 图标名**（如 `cloud_queue`、`travel_explore`）。
>
> Tobi Desktop 统一通过受控 `<img>` 标签渲染图片 Logo（SVG 内脚本不会执行），覆盖插件商店卡片、插件详情页、已安装列表及安装权限弹窗；图片加载失败时自动回退为默认 `extension` 图标。

### 7.3 版本锁定、完整性与信任层级

1. **不可变来源锁定（Immutable Source Pinning）**：每个市场版本条目必须指定以下之一：
   - `"kind": "git"` 并附带完整的 40 位十六进制 `commit` SHA（以及可选的 `subdir`），**或者**
   - `"kind": "wheel"` / `"tarball"` 并附带 HTTPS `url` 与强制的 `sha256` 摘要。
   未锁定的分支名称（例如不含 commit SHA 的 `"ref": "main"`）会被 `marketplace.sync` / `plugin.install` 拒绝，以防止静默的供应链漂移。
2. **信任层级（Trust Tiers）**：
   - `official`：由 `tobi-hq` 在默认官方源中维护。
   - `verified`：官方精选注册表中经过审核并验证过仓库所有权的发布者条目。
   - `community`：第三方或企业 Git 注册表中经过清单/锁定校验的条目。
   - `local` / `unverified`：通过本地路径或注册表索引之外的临时 Git URL 直接安装（在 UI/CLI 中会明确标注徽章）。
3. **安装与升级闭环**：
   1. 客户端调用 `marketplace.search` / `marketplace.detail`（或提交本地/Git URL）。
   2. UI/CLI 展示插件的 `trust_tier`、`tier`（`stable` 与 `kernel`）、请求的 `[permissions]`，并在升级时展示突出显示新请求权限的**权限差异（permission diff）**。
   3. 用户确认 `plugin.install`（`accepted_permissions: true`）。
   4. `tobi-app-server` 拉取锁定的 commit/制品、校验 `sha256` / `tobi-plugin.toml` 完整性、检查 `plugin_api` 兼容性、运行 `~/.tobi/plugin-env/` 试运行依赖解析器、安装至 `~/.tobi/plugins/installed/<publisher>/<name>/<version>/`，并执行干净的 `tobi-plugin-host` 重载。
   5. 活跃线程保持不变（`requires_new_thread: true`）；新创建的线程或 `/clear` 会立即加载新工具/后端。

---

## 8. `tobi-app-server` 插件、沙箱、UI 与市场 RPC 接口

完整的线协议信封语义（`seq_id`、`thread.event`、Bearer 配对鉴权）遵循 [PROTOCOL.md](PROTOCOL.md)。本规范定义标准的扩展 RPC 方法与错误码：

### 8.1 市场 RPC

| 方法 | 参数 | 返回 / 行为 |
|---|---|---|
| `marketplace.source.list` | `{}` | 列出已配置的 Git 市场源（`alias`、`url`、`branch`、`last_synced_at`、`enabled`、`plugin_count`）。 |
| `marketplace.source.add` | `{ alias, url, branch?, enabled? }` | 在 `~/.tobi/config.toml` 中注册一个 Git 市场源并执行初始浅克隆。 |
| `marketplace.source.remove` | `{ alias }` | 注销自定义源并清理 `~/.tobi/marketplaces/<alias>/`。 |
| `marketplace.sync` | `{ alias? }` | 对一个或全部已启用的源运行 `git fetch`，校验 `index.json` 模式与 commit/SHA-256 锁定，并返回同步摘要。 |
| `marketplace.search` | `{ query?, capability?, trust_tier?, source?, limit?, cursor? }` | 搜索本地缓存的市场索引（`backend`、`sandbox`、`frontend`、`skills`）。 |
| `marketplace.detail` | `{ plugin_id, source?, version? }` | 返回完整元数据、版本列表、变更日志/README 摘要、`permissions`、`settings` 模式及 `secrets` 声明。 |

### 8.2 插件生命周期、配置与密钥 RPC

| 方法 | 参数 | 返回 / 行为 |
|---|---|---|
| `plugin.list` | `{ thread_id? }` | 列出已安装的插件（`tobi-plugin-host` 中的 `Stable Tier` + `PluginScope` 中的 `Kernel Tier`）、`version`、`tier`、`plugin_api`、`enabled`、`capabilities`、声明的 `providers` 与实时 `provider_auth_states`、健康状态，以及 `thread_id` 是否正运行较旧的冻结快照（`requires_new_thread`）。 |
| `plugin.install` | `{ plugin_id?, source?, version?, url?, local_path?, accepted_permissions: bool }` | 安装锁定的市场插件（或显式指定的开发 URL/路径），校验哈希与依赖，并返回 `{ plugin_id, version, requires_new_thread: true }`。 |
| `plugin.uninstall` | `{ plugin_id }` | 卸载并移除插件文件及该插件所拥有供应商的持久化 OAuth 令牌；保留 `~/.tobi/plugin-env/` 供其他插件使用。 |
| `plugin.enable` / `plugin.disable` | `{ plugin_id }` | 切换启用状态并重载 `tobi-plugin-host`（不修改活跃线程的冻结工具集）；禁用时保留已持久化 OAuth 令牌，便于重新启用后免重登。 |
| `plugin.configure` | `{ plugin_id, settings: object }` | 对照 `[settings]` 模式校验，持久化非敏感设置，并在插件运行时通知插件。 |
| `plugin.secrets.set` | `{ plugin_id, secrets: Record<string, string> }` | 对照 `[secrets]` 清单校验键名并将值存入 `0600` 凭据存储（只写不回显）。 |
| `plugin.secrets.delete` | `{ plugin_id, keys: string[] }` | 移除插件指定的密钥键。 |
| `plugin.secrets.status` | `{ plugin_id }` | 返回 `{ keys: [{ key, configured: bool, required: bool }] }`，绝不返回密钥值。 |
| `plugin.reload` | `{}` | 执行干净的 `tobi-plugin-host` 排空与重启（以及针对 Kernel Tier 的 `PluginScope` LIFO 重载），同时保留单线程冻结工具集。 |

### 8.3 前端 UI 与扩展 RPC

| 方法 | 参数 | 返回 / 行为 |
|---|---|---|
| `plugin.ui.list` | `{ slot?, slot_key?, thread_id?, include_suppressed? }` | 查询 `SlotRegistry` 并返回 `{ views, entries, conflicts }`：已规范化为 `canonical_slot` 的活跃声明式 UI 视图与 WebView 插槽，附带 `slot_mode`、`slot_key`、`order`、`default_pinned`、`settings_group` 及确定性冲突诊断信息。 |
| `plugin.ui.render` | `{ plugin_id, view_id, thread_id? }` | 返回 `PluginUiTree` v1 JSON 载荷（包含用于 `chain` 回退的 `handled` 标志）。 |
| `plugin.ui.action` | `{ plugin_id, view_id, action_id, values?, thread_id? }` | 将用户交互分发给 Python 插件并返回更新后的 `PluginUiTree` 和/或客户端副作用。 |
| `plugin.ui.token` | `{ plugin_id, view_id, thread_id? }` | 签发短期、插件作用域受限的能力令牌 + 作用域受限的 `/plugin-ui/...` URL，用于渲染沙箱 `iframe`。 |
| `theme.list` | `{}` | 列出已启用插件与 `~/.tobi/themes/*.json` 提供的可用纯数据主题（含 `wallpapers`、`preview_tokens`、`source`、`removable`）及活跃覆盖状态。 |
| `theme.get` | `{ theme_id }` | 返回完整的已校验主题定义（`tokens`、`ansi`、`syntax`、`wallpaper`、`wallpapers`、轮播与毛玻璃元数据）及活跃覆盖。 |
| `theme.save` | `{ id?, name, appearance, tokens?, wallpapers?, active_wallpaper_index?, rotation_mode?, rotation_minutes?, opacity?, blur?, glass? }` | 校验并原子写入/更新 `~/.tobi/themes/<slug>.json` 用户纯数据主题。 |
| `theme.delete` | `{ theme_id }` | 删除 `~/.tobi/themes/` 下的可删除用户主题并清理 `~/.tobi/themes/assets/` 中无引用的孤儿资产；若为当前激活主题则回退默认 `light`/`dark`。 |
| `theme.wallpaper.add` | `{ theme_id?, filename?, data_base64, label? }` | 经魔数校验（`png/jpg/webp/avif/mp4/webm`，上限 50 MiB）写入 `~/.tobi/themes/assets/` 并可选挂载到指定用户主题。 |
| `theme.wallpaper.remove` | `{ theme_id, index?, file? }` | 从用户主题移除指定壁纸条目，并在无其他主题引用时清理对应资产文件。 |
| `theme.export` | `{ theme_id, include_assets? }` | 导出便携纯数据主题方案（`include_assets = true` 时打包内联壁纸资产，上限 25 MiB；为 `false` 时仅导出纯配色与字体 JSON）。 |
| `theme.import` | `{ bundle, overwrite? }` | 校验并导入 `tobi-theme-bundle`（重新复检全部内联资产魔数）或纯主题 JSON 到 `~/.tobi/themes/`。 |
| `theme.override` | `{ tokens, plugin_id?, replace?, clear? }` | 校验并应用实时 Design Token 覆盖（代表插件调用时强制校验 `[permissions].theme_override = true`）。 |
| `theme.clear_override` | `{ plugin_id? }` | 清除活跃的实时 Design Token 覆盖（由插件调用时强制校验 `theme_override` 权限）。 |
| `mention.search` | `{ thread_id?, workspace_root?, scope?, prefix?, plugin_id?, query?, limit? }` | 跨 `files`、`rules`、`conversations`、`skills`、`archive`、`plugins`（外加 `marketplace_hints`）以及实时 `plugin_provider` `@prefix:` 提供者聚合 `@` 提及候选，而不修改静态前缀或冻结工具集。 |
| `mention.resolve` | `{ kind, ref, plugin_id?, prefix?, thread_id?, workspace_root?, max_bytes? }` | 为 `turn.start` 的 `attachments` 解析有界（`max_bytes`，上限 65536）附件内容（`file`、`rule`、`conversation`、`skill`、`archive_step`、`plugin` 或 `plugin_item`）。 |
| `provider.list` | `{ workspace_root? }` | 列出已配置的内置、自定义及插件（`source: "plugin"`）供应商，同时返回动态 `protocols[]`（内置格式 + `register_wire_format = true` 的插件 `protocol_id`）、OAuth `auth_state`，以及当依赖的自定义传输插件被禁用/卸载时的 `missing_protocol_plugin` 标记。 |
| `provider.auth.start` / `poll` / `complete` / `cancel` / `logout` / `status` | `{ provider?, mode?, flow_id?, code?, redirect_url? }` | 启动由 Core 拥有的临时 `127.0.0.1` 环回 HTTP 回调服务——当插件声明 `callback_host = "localhost"` 时额外以双栈（`127.0.0.1` + `::1`）监听并返回 `http://localhost:...`——（或手动粘贴回调 URL/授权码与 Device Code 轮询），将隔离的加密 OAuth 凭据写入 `__oauth__:<provider>`（`oauth_b64:...`），并处理注销/吊销。并发单飞 `asyncio.Lock` 刷新与 401 自动重试在对话轮次中透明执行。 |
| `provider.quota` | `{ provider?, thread_id?, force_refresh?, workspace_root? }` | 返回归一化的订阅 / 速率配额窗口（`QuotaWindow[]`）：优先调用 `ProviderPlugin.get_quota()`（按供应商缓存），若未实现或不可用则自动回退到 Core 原生传输被动捕获的 `x-codex-*` / `x-ratelimit-*` / `anthropic-ratelimit-*` HTTP 响应头快照。 |
| `ext.<publisher>.<name>.*` | `object` | 由 `tobi-app-server` 路由至 `tobi-plugin-host` 中对应插件的命名空间插件 RPC（强制执行声明的权限）。 |

### 8.4 沙箱后端 RPC

| 方法 | 参数 | 返回 / 行为 |
|---|---|---|
| `sandbox.backend.list` | `{ workspace_root? }` | 列出内置与插件提供的 `SandboxBackend`，包含 `kind`、`fs_mode`、`supported_policies`、`supports_ro_git`、`supports_network_isolation`、`supports_native_checkpoint`、`supports_port_forward`、`supports_file_sync`、`supports_pty`、`supports_targets`、`configured: bool`，以及按 `[sandbox]` 解析的项目默认 `default_backend`。 |
| `sandbox.backend.targets` | `{ backend_id, workspace_root? }` | 查询支持 `supports_targets` 的沙箱插件，返回可选的 `SandboxTarget[]`（`target_id`、`label`、`description`、`status`、`config`、`is_default`）以填充二级实例选择器。 |
| `sandbox.session.status` | `{ thread_id }` | 返回已绑定的 `SandboxSession` 状态（`backend_id`、`session_id`、`state`、`fs_mode`、健康指标）。 |
| `sandbox.session.suspend` | `{ thread_id }` | 请求干净暂停支持 `supports_suspend_resume` 的沙箱会话（若有 Turn 正在运行则拒绝）。 |
| `sandbox.session.resume` | `{ thread_id }` | 在检查或下一 Turn 开始前恢复已暂停的 `SandboxSession`。 |
| `sandbox.port.list` | `{ thread_id }` | 列出当前线程绑定 `SandboxSession` 的活跃端口映射（`PortForwardInfo[]`）与 `supports_port_forward` 能力标记。 |
| `sandbox.port.forward` | `{ thread_id, remote_port, local_port?, protocol?, label?, public_preview? }` | 将沙箱端口映射到本地回环地址（`127.0.0.1` / `localhost` / `::1`），返回 `{ thread_id, port, ...PortForwardInfo }`。 |
| `sandbox.port.unforward` | `{ thread_id, forward_id? \| remote_port? }` | 停止并清理指定的沙箱端口映射隧道。 |
| `sandbox.sync.status` | `{ thread_id }` | 返回当前 `FileSyncStatus`（`engine`：`"native" \| "core_fallback"`、`state`、`files_uploaded`、`files_downloaded`、`files_deleted`、`recent_changes`）。 |
| `sandbox.sync.start` | `{ thread_id, local_path?, remote_path?, direction?, watch?, ignore?, delete?, interval_ms?, conflict? }` | 启动一次性（`watch=false`）或持续实时（`watch=true`）文件同步，并推送 `sandbox.sync.updated` 事件。 |
| `sandbox.sync.now` | `{ thread_id, sync_id?, direction? }` | 立即触发一次同步并返回最新 `FileSyncStatus`。 |
| `sandbox.sync.stop` | `{ thread_id, sync_id? }` | 停止活跃的后台文件监听并返回 `{ thread_id, sync_id, stopped }`。 |

### 8.5 扩展错误码（`-32009` .. `-32014`）

延续 [PROTOCOL.md](PROTOCOL.md#8-standard-error-codes) 中的 Tobi 标准 JSON-RPC 错误码范围：

| 错误码 | 名称 | 含义 |
|---|---|---|
| `-32009` | `PLUGIN_NOT_FOUND` | 已安装注册表或请求的市场源中不存在该 `plugin_id`。 |
| `-32010` | `PLUGIN_API_INCOMPATIBLE` | 插件要求不受支持的 `plugin_api` 版本或不兼容的 `tobi-core` 范围。 |
| `-32011` | `PLUGIN_DEPENDENCY_CONFLICT` | 向 `~/.tobi/plugin-env/` 进行试运行依赖解析时检测到与现有插件或 `tobi-plugin-sdk` 发生冲突。 |
| `-32012` | `PLUGIN_PERMISSION_DENIED` | 请求的操作、宿主调用或沙箱策略违反了声明的 `[permissions]` 或缺少用户授权。 |
| `-32013` | `PLUGIN_HOST_UNAVAILABLE` | `tobi-plugin-host` 子进程正在重启、超时或初始化失败。 |
| `-32014` | `SANDBOX_BACKEND_NOT_FOUND` | `thread.create` 中请求的 `sandbox_backend` 未注册、已禁用或缺少所需的配置/密钥。 |
| `-32015` | `PROVIDER_NOT_FOUND` | 在 `tobi-plugin-host` 内部线调用（`plugin.provider.*`）中，请求的 `provider_id` 或 `protocol_id` 未由已启用的 `ProviderPlugin` 注册。*（注：主 app-server RPC 面的 `-32015` 为 `AUTOMATION_NOT_FOUND`。）* |

---

## 9. CI Golden 一致性与兼容性治理

为了将向后兼容性从“尽力而为的承诺”转化为自动化工程门禁：

1. **冻结的 Golden v1 插件套件**：
   仓库维护涵盖所有能力切片的冻结参考 v1 插件：
   - `golden-backend`：工具、斜杠命令、`ext.*` RPC 以及 `settings`/`secrets` 注入。
   - `golden-sandbox`：实现 `exec`、`fs`、`git` 与原生 `checkpoint` 的 `proxied` `SandboxSession`（另附最小能力变体用于测试 `grep`/`glob` 自动回退）。
   - `golden-ui-declarative`：`PluginUiTree` v1 渲染 + `plugin.ui.action` + 响应式 `ui.updated`。
   - `golden-ui-webview`：预构建 `ui_dist/` + 作用域受限的 `/plugin-ui/...` 令牌 + `postMessage` Bridge v1。
   - `golden-theme-kite-night`：纯数据 `[[capabilities.themes]]` 令牌包（`tokens`、`ansi`、`syntax`），在零 Python 宿主进程下校验。
   - `golden-pet-tobi-kite`：黑耳鸢（Black-Eared Kite）伴侣组件（`conversation.composer.above` + `tobi:activity` 桥接）、`workbench.side_panel` 控制面板以及键控 `conversation.tool_call`（`slot_key = "golden_echo"`）自定义工具卡片。
2. **发布门禁**：
   任何修改 `tobi-plugin-sdk`、`tobi-plugin-host`、`SandboxSession` 或 `plugin.*` RPC 的 PR 在合并前都必须原封不动地通过冻结的 Golden v1 插件测试套件。
3. **弃用与 `plugin_api` 演进**：
   - 所有增量增强均在 `plugin_api = "1"` 内交付，不提升主版本号。
   - 如果未来引入破坏性的 `plugin_api = "2"`，`tobi-plugin-host` 必须在至少一个完整主版本周期内保留对 `plugin_api = "1"` 的并行支持或适配器支持。

---

## 10. Agent Plugins 开放标准（`agent-plugins.org` v1.0 / v1.1）

除原生的 `tobi-plugin.toml` 清单外，Tobi 原生支持加载和安装遵循 **Agent Plugins** 开放标准（`https://agent-plugins.org/`，`1.0.0` 与 `1.1.0` 版本）的跨客户端插件。

### 10.1 发现与清单校验（`plugin.json`）

当插件根目录不含 `tobi-plugin.toml` 时，`load_manifest()` 与 `MarketplaceManager`（支持本地目录、Git URL 或压缩包的 `plugin.inspect` / `plugin.install`）会自动识别并加载 `plugin.json`：

- `$schema` 必须匹配受支持的规范地址（`https://agent-plugins.org/schemas/1.1.0/plugin.schema.json` 或 `1.0.0`）。
- `name` 按规范严格校验（1–64 字符、`[a-z0-9.-]`、首尾为字母或数字、禁止 `--` 与 `..`），内部映射为 `agent-plugins/<slug>`，同时保留 `spec_format = "agent-plugins"` 与 `spec_version`。
- `plugin.json` 中无法识别的顶层字段会按规范记录警告并忽略；其余所有 schema 违规则作为致命错误拒绝加载。

### 10.2 组件桥接与安全映射

| 标准组件 | Tobi 中的行为 |
|---|---|
| `skills/` | 自动发现并映射为 `capabilities.skills.paths = ["skills"]`（标准 `SKILL.md`）。 |
| `mcp.json` | 校验 `$schema` 版本与 `plugin.json` 一致（`1.0.0` / `1.1.0`）。支持 `stdio`、`streamable-http`、`sse` 声明；在 `args`、`env`、`cwd` 中展开 `${PLUGIN_ROOT}` 与 `${PLUGIN_DATA}` 并做严格目录越界检查；禁止 `command` 使用 shell 字符串及在 `env` 中覆盖保留键 `PLUGIN_ROOT`/`PLUGIN_DATA`。连接的工具遵循“每会话冻结工具集”并在 `mcp.list` 中展示。 |
| `hooks.json` *(v1.1.0)* | 校验 `https://agent-plugins.org/schemas/1.1.0/hooks.schema.json`。通过 `tobi_harness.sandbox.subproc` 执行 `SessionStart`、`UserPromptSubmit`、`PreToolUse`、`PostToolUse`、`Stop` 五个标准生命周期钩子，使用 `stdin`/`stdout` JSON 通信、提供可移植 `tool_profile`（`shell`、`file.read`、`file.modify`、`web.fetch`、`web.search`、`mcp`），并在超时或取消时清理完整进程树。`additional_context` 仅附加到当前轮次消息或工具结果中，不破坏静态 KV 前缀缓存。 |
| 权限推导 | 自动根据 `mcp.json` 与 `hooks.json` 推导所需权限（`spawn_subprocesses`、`network_hosts`），并纳入 Tobi 标准安装权限审批流。 |
