<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/tobi-icon-light.svg" />
    <source media="(prefers-color-scheme: light)" srcset="assets/brand/tobi-icon-dark.svg" />
    <img src="assets/brand/tobi-icon-dark.svg" alt="Tobi — 黑耳鸢 (Black-eared Kite)" width="96" height="96" />
  </picture>

  <h1>Tobi (鳶)</h1>

  <p>
    <strong>开源、模型无关的 Coding Agent Harness 与编程工作台</strong><br />
    基于 Python <code>asyncio</code> 微内核、双向 JSON-RPC 2.0 应用服务端（<code>tobi-app-server</code>）、可逆上下文压缩与纯 RPC 桌面端构建。
  </p>

  <p>
    <a href="README.md">English</a> · <strong>简体中文</strong>
  </p>

  <p>
    <a href="#快速开始">快速开始</a> ·
    <a href="https://github.com/Tobi-hq/tobi/releases">下载 Release</a> ·
    <a href="docs/zh-CN/guide/index.md">使用指南</a> ·
    <a href="docs/zh-CN/ARCHITECTURE.md">架构文档</a> ·
    <a href="docs/zh-CN/PROTOCOL.md">协议规范</a> ·
    <a href="docs/zh-CN/COMMANDS.md">命令参考</a> ·
    <a href="docs/zh-CN/PLUGINS.md">插件规范</a> ·
    <a href="docs/zh-CN/AUTOMATIONS.md">自动化</a> ·
    <a href="docs/zh-CN/BROWSER.md">浏览器</a> ·
    <a href="LICENSE">Apache-2.0</a>
  </p>
</div>

<!--
  TODO: 在此处放一张 Tobi Desktop 实机截图或 15~20 秒演示 GIF（建议同框展示：主对话流 + 折叠存档卡片 / 遥测 HUD + 右侧 Diff 审查抽屉）。
  将图片放入 `assets/screenshots/desktop-overview.png`（或 `.gif`）后取消下方注释即可展示：

<p align="center">
  <img src="assets/screenshots/desktop-overview.png" alt="Tobi Desktop 编程工作台" width="900" />
</p>
-->

> *得名于“黑耳鸢”（鳶 / tobi，**Milvus migrans lineatus**）：在庞大代码库上空保持敏锐视野，轻盈敏捷，专为长程工程任务而生而不丢失关键上下文。*

- **代码仓库：** [`github.com/Tobi-hq/tobi`](https://github.com/Tobi-hq/tobi)
- **CLI 命令：** `tobi`（`packages/tobi-cli`）
- **桌面客户端：** `Tobi Desktop`（`apps/desktop`，`@tobi-hq/desktop`）
- **插件 SDK：** `tobi-plugin-sdk`（`packages/tobi-plugin-sdk`）
- **开源协议：** [Apache-2.0](LICENSE)（[NOTICE](NOTICE) · [CREDITS](CREDITS.md)）

---

## 为什么选择 Tobi？

大多数 Coding Agent 把界面渲染、工具执行、模型厂商适配和提示词截断揉进同一个单体进程里。**Tobi** 将**本地优先的 Python 微内核（`tobi-harness` / `tobi-app-server`）**与**无状态 RPC 客户端**（`Tobi Desktop`、`tobi` CLI/TUI、Remote-Control 远程接入客户端，以及通过 `tobi acp` 接入的外部编辑器）彻底解耦，并把 KV 缓存前缀稳定性、可逆上下文压缩和系统级安全沙箱作为一等硬不变量：

- **纯 RPC 桌面端：** [`apps/desktop`](apps/desktop)（Electron + React + Vite + Tailwind）绝不通过 Node `fs` 或 `child_process` 直接读写工作区文件、执行 `git` 或访问步骤归档。本地桌面会话与远程接入会话走完全相同的 JSON-RPC 2.0 接口。
- **后端贡献者无需 Node / Electron：** `tobi-core`、`tobi-harness`、`tobi-cli`、`tobi-plugin-sdk` 以及所有 Python 插件仅凭 **Python >= 3.11** 即可运行并跑通全部测试。
- **原生保障 KV 缓存与前缀稳定：** 每个 `Thread` 在初始化时冻结工具列表与静态上下文前缀（`AGENTS.md`、`.tobi/rules/`）；`/reload --apply`（`thread.reload`）会在原地分叉出延续线程来加载新工具，绝不在对话中途篡改活动工具定义导致前缀缓存失效。

---

## 快速开始

### 安装 Tobi Desktop（推荐）

前往 [**GitHub Releases**](https://github.com/Tobi-hq/tobi/releases) 下载对应系统的桌面端安装包即可开箱使用。`Tobi Desktop` 已内置 `tobi-app-server` 运行时，**无需单独安装 Python 或 Node.js**：

| 平台 | 架构 | 安装包 | 说明 |
|---|---|---|---|
| **Windows** | `x64` | `*-win-x64-setup.exe`、`*-win-x64-portable.zip` | 运行 NSIS 安装向导，或解压便携版压缩包 |
| **macOS** | `arm64`（Apple Silicon） | `*-mac-arm64.dmg` | 将 **Tobi Desktop** 拖入 **应用程序**。若打开未签名的 Nightly 版本时系统弹窗拦截，可在终端运行一次 `xattr -cr "/Applications/Tobi Desktop.app"` |
| **Linux** | `x64` | `*-linux-x86_64.AppImage`、`*-linux-amd64.deb`、`*-linux-x64.tar.gz` | 赋予 AppImage 执行权限（`chmod +x`）、安装 `.deb` 或解压 `.tar.gz` |

首次启动后，跟随引导向导连接模型供应商即可开始使用。如果还想在终端里直接运行 `tobi` 命令：**Windows** 请在安装向导（Setup）中勾选 **将 `tobi` CLI 添加到 PATH**；**macOS / Linux** 可打开 **设置 → 终端 Shell → 将 `tobi` 安装到 PATH**。

### 从源码运行（开发者）

#### Python 微内核与 CLI（Python >= 3.11，无需 Node.js）

```bash
# 在仓库根目录执行（各包采用 src 布局）；
# 在 Windows PowerShell 中请使用分号 ; 分隔路径。
export PYTHONPATH="packages/tobi-core/src:packages/tobi-harness/src:packages/tobi-cli/src:packages/tobi-plugin-sdk/src"

# 1. 运行环境体检（Python、git、Windows Shell、ripgrep、沙箱、浏览器 CDP）
python -m tobi_cli doctor

# 2. 配置模型供应商与密钥（~/.tobi/config.toml & ~/.tobi/credentials.json）
python -m tobi_cli connect

# 3. 无头单次执行（支持 text | json | stream-json，可配合标准输入管道）
echo "explain this repo" | python -m tobi_cli -p "explain" --output-format json --bare

# 4. 启动交互式 TUI，或单独启动 tobi-app-server（127.0.0.1 + 配对令牌）
python -m tobi_cli
python -m tobi_cli serve

# 5. 通过 ACP 协议接入外部编辑器 / ADE（Zed、JetBrains、Neovim）
python -m tobi_cli acp
```

> **无需真实大模型 API Key 即可启动与测试微内核。** `ServerKernel` 支持注入自定义 `agent_runner`；未提供密钥时会启用确定性兜底实现，完整跑通回合生命周期、遥测、上下文压缩与协议边界。

#### Tobi Desktop 开发（`apps/desktop`，Node.js >= 20）

```bash
cd apps/desktop
npm install
npm run dev        # 启动接入本地 tobi-app-server 的 Electron + Vite 开发版
npm run verify     # 纯 RPC 不变量守卫 + JSON-RPC Schema 校验 + i18n YAML 守卫
npm run typecheck  # 渲染进程与主进程/预加载脚本 TypeScript 类型检查
npm run build      # 构建 Electron / Vite 生产产物
```

#### 验证命令一览

| 命令 | 检查范围 |
|---|---|
| `python scripts/verify.py` | 端到端检查：模块导入、`ruff`、`pytest` 全量测试，以及静态架构不变量守卫 |
| `ruff check packages plugins` | 覆盖 core、harness、CLI、SDK 与内置插件的 Python Lint 检查 |
| `pytest packages plugins -q -p no:cacheprovider -p no:tmpdir` | Python 全量测试套件 |
| `npm run verify && npm run typecheck && npm run build` *（在 `apps/desktop` 目录）* | 桌面端纯 RPC 守卫、Schema 校验、双语 i18n 对齐检查、TypeScript 检查与生产构建 |

---

## 仓库结构

| 路径 | 职责 |
|---|---|
| [`packages/tobi-core`](packages/tobi-core) | 纯 Python 核心：`Protocol` 服务接口、内置 `CompactContextEngine`、`TurnMeta`、`ContextSegment`、`CloudApiCostModel`（`PricingResolver`）与 `ModelCapabilityProfile`。 |
| [`packages/tobi-harness`](packages/tobi-harness) | Python 微内核：`tobi-app-server`（基于 `stdio` / `HTTP+WS` 的 JSON-RPC 2.0）、SQLite `SessionStore`、可逆 `ArchiveStore`、`PluginScope`（`AsyncExitStack`）、`tobi-plugin-host`、自动化调度、`BrowserSession`、系统沙箱与纯 Python 核心工具。 |
| [`packages/tobi-cli`](packages/tobi-cli) | 交互式与无头 `tobi` CLI/TUI、`tobi acp` 适配器、`tobi doctor`、`tobi connect`、`tobi plugin`、`tobi marketplace`、`tobi automation` 与 `tobi daemon`。 |
| [`packages/tobi-plugin-sdk`](packages/tobi-plugin-sdk) | 带版本契约的纯 Python 插件 SDK（`plugin_api = "1"`），供稳定层插件在隔离的 `tobi-plugin-host` 中运行。 |
| [`apps/desktop`](apps/desktop) | **Tobi Desktop**（`@tobi-hq/desktop`，Electron + React + Vite + Tailwind）——纯 JSON-RPC 客户端，集成工作区文件浏览、Diff 审查抽屉、Inspector 面板、计费与缓存 HUD、插件市场及自动化管理界面。 |
| [`plugins/`](plugins) | 内置与参考插件：`plan-mode`、`subagent`、`golden-v1` 协议一致性测试集，以及零依赖 C++20 原生终端前端 `tui-native-cpp`（`WebSocket` + `stdio`）。 |
| [`assets/brand/`](assets/brand) | 黑耳鸢品牌矢量标识（`tobi-mark.svg`）与自适应浅/深色应用图标（`tobi-icon-dark.svg`、`tobi-icon-light.svg`）。 |

---

## 核心架构

### 1. `tobi-app-server` 与 ACP 适配器（`tobi acp`）
- **双传输层：** 默认使用本机 `127.0.0.1` HTTP + WebSocket（通过 `~/.tobi/run/server.json` 自动发现并校验配对令牌，支持按需拉起共享服务端），同时服务交互式 **`tobi` TUI**（Python 与原生 C++ 版）、**Tobi Desktop** 以及通过 SSH / Tailscale / 隧道接入的 **Remote-Control**，实现多端实时同步对话与审批镜像；`stdio` JSONL（`--stdio-rpc` / `--isolated` / `--stdio`）则面向无头 CLI、CI、基准评测与隔离会话。
- **单调 `seq_id` 回放与多端挂载：** 每个线程事件（`item.started` → `item.delta` → `item.completed`）都以严格单调递增的 `seq_id` 写入 SQLite（`SessionStore`），支持无损 `since_seq` 断线重放与多客户端并发 `thread.attach`。
- **先到先得审批：** `PendingApproval` 审批请求会广播给所有已连接客户端，并通过 `approval.resolve` 幂等落盘。
- **薄 ACP 适配器（`tobi acp`）：** 将外部 ADE（Zed、JetBrains、Neovim 等）桥接到同一套 `tobi-harness` 微内核，在宿主声明支持时委派 `fs/*` 与 `terminal/*` 能力，同时保留原生 `tobi-app-server` RPC 作为完整回放与 UI 特性的主通道。

### 2. 微内核服务接缝与双层插件生态
- **强类型 `Protocol` 接缝：** 为 `ContextEngine`、`GoalSignalProvider`、`CostModel`、`ModelCapabilityProfile`、`ProviderTransport`、`ToolRegistry`、`SandboxBackend`/`SandboxSession`、`ArchiveStore` 与 `SessionStore` 提供清晰接口。
- **稳定层 vs. 内核层：** 约 95% 的社区插件面向 `tobi-plugin-sdk`（`PluginApp`、`@app.tool`、`@app.command`、`@app.view`、`@app.mention_provider`、`@app.trigger`、`@app.sink`、`@app.sandbox_backend`），运行在隔离的 `tobi-plugin-host` 子进程中，自动脱敏宿主环境变量，前端卡片运行于受限 `<iframe sandbox="allow-scripts">`；内核层插件（`PluginScope` / `AsyncExitStack`）则用于扩展核心引擎接缝及同步 `llm/*`、`tools/*` 钩子（如 `plugins/plan-mode` 与 `plugins/subagent`）。
- **联邦 Git 插件市场：** `tobi marketplace` 支持多源 Git 索引仓库（[官方市场仓 `Tobi-hq/marketplace`](https://github.com/Tobi-hq/marketplace)，基于提交 SHA 与 SHA-256 校验和锁定），并与基于官方 Python SDK 的 MCP 服务器协同工作。

### 3. 可逆上下文压缩、原生模型协议与诚实遥测
- **内置 `CompactContextEngine`：** 维护只追加的规范对话账本、单调推进的 `horizon_step`、角色安全的就地摘要投影，以及直接采集自工具执行的 `TurnMeta`（而非脆弱的 bash 正则猜测）。
- **可逆 `ArchiveStore`：** 折叠或移出工作窗口的原始工具输出会完整保留到 `~/.tobi/sessions/<id>/steps/step_<N>.txt`，随时可通过前端折叠芯片、`archive.get` 或 `/archive` 展开回看；配合 `/compact [指令]` 与 `/pin` / `/unpin` 精细保护关键上下文。
- **原生大模型线协议：** 独立实现 `OpenAIResponsesTransport`、`AnthropicMessagesTransport`、`OpenAIChatTransport` 与 `GeminiTransport`，原样保留 `cache_control` 断点、`thinking`/`thoughtSignature`、`reasoning_content` 与 `prompt_tokens_details`，不被中间层黑盒抹除。
- **诚实 5 级 `CostModel`：** `PricingResolver` 按 `user_override` → `gateway_live` → `remote_cache` → `bundled` → `estimated_ratio` 逐级解析价格；若退回 `estimated_ratio`，`TelemetryItem` 会如实输出 `null` 美元字段（界面显示 `n/a`），绝不伪造账单金额。

### 4. 安全沙箱、Worktree、自动化与浏览器控制
- **Codex 风格三级安全策略：** 将正交的 `SandboxPolicy` × `ApprovalPolicy` 凝练为 **只读 / 询问（Read-Only / Ask）**、**沙箱自动（Sandbox Auto）** 与 **完全访问（Full Access）** 三档，并搭配轻量 Git 回合检查点（`turn.rollback`）。
- **自动化与后台守护进程（`tobi daemon`）：** 定时、文件监听、Git 事件、Webhook 与插件触发器均以真实 `Thread` 运行；涉及文件改动的自动化任务默认在隔离 Git Worktree 中执行，结果落入审查收件箱（Review Inbox），仓库内的 `.tobi/automations/*.toml` 在首次运行前必须经 SHA-256 哈希信任确认。
- **双后端 `BrowserSession`：** 桌面端使用 Electron `WebContentsView` + CDP，CLI / 守护进程 / CI 自动切换至纯 Python 无头 Edge/Chrome CDP，运行于隔离分区 `persist:tobi-browser`，具备域名级审批弹窗与登录/验证码用户接管（`browser_wait_for_user`）。
- **纯 Python 核心工具与 Windows 优先安全：** `read_file`、`apply_patch`、`grep`、`glob`、`archive` 均由纯 Python 实现，零 POSIX `base64` 管道黑客做法；Windows Shell 按 `用户偏好 > Git Bash > pwsh >= 7.3 > WSL2` 解析，明确禁用 `powershell.exe` (5.1) 与 `cmd.exe`，所有子进程均经 `CREATE_NO_WINDOW` 启动并通过 Windows Job Object / `psutil` 清理整棵进程树。

---

## CLI 与斜杠命令

所有非纯界面斜杠命令统一注册在 `tobi-app-server`（`command.list` / `command.execute`），确保 `tobi` CLI、`Tobi Desktop` 与 Remote-Control 行为完全一致：

- **上下文与会话：** `/clear`、`/compact [指令]`、`/context`、`/resume [id|名称]`、`/rewind [turn_id]`、`/fork [名称]`、`/rename <标题>`、`/btw <问题>`、`/export [文件名]`、`/pin <id|范围>`、`/unpin <id>`、`/archive <step_id...>`
- **模式、扩展与工作区：** `/plan [任务]`、`/model [模型]`、`/permissions`、`/sandbox`、`/connect [供应商]`、`/memory`、`/mcp`、`/plugins`、`/reload [--apply]`、`/worktree`、`/automations`、`/browser`、`/cost`、`/doctor`、`/status`、`/remote-control`
- **客户端本地 UI 命令：** `/help`、`/copy`、`/theme`、`/vim`、`/exit`

完整参数与 RPC 映射请参见 [命令参考 (`docs/COMMANDS.md`)](docs/COMMANDS.md)。

---

## 文档索引

- **[用户使用指南（新手入门 & 进阶迁移）(`docs/zh-CN/guide/index.md`)](docs/zh-CN/guide/index.md)** · [English User Guide (`docs/guide/index.md`)](docs/guide/index.md) — **初次接触 Harness**（[新手入门](docs/zh-CN/guide/beginners.md)）、**已用过同类产品**（[迁移指南](docs/zh-CN/guide/migrating.md)）与 [一页速查卡](docs/zh-CN/guide/cheatsheet.md)。
- **[插件开发指南（简体中文）(`docs/zh-CN/plugins/index.md`)](docs/zh-CN/plugins/index.md)** · [English Plugin Guide (`docs/plugins/index.md`)](docs/plugins/index.md) · [插件规范 (`docs/zh-CN/PLUGINS.md`)](docs/zh-CN/PLUGINS.md) · [English Spec (`docs/PLUGINS.md`)](docs/PLUGINS.md) · [API Reference (`docs/plugins/reference.md`)](docs/plugins/reference.md) · [Agent Skill (`skills/tobi-plugin-dev/SKILL.md`)](skills/tobi-plugin-dev/SKILL.md)
- [架构规范 (`docs/zh-CN/ARCHITECTURE.md`)](docs/zh-CN/ARCHITECTURE.md) · [English (`ARCHITECTURE.md`)](ARCHITECTURE.md) — 系统拓扑、`Protocol` 接缝、`CompactContextEngine`、`CostModel`、安全模型与路线图。
- [App-Server 协议 (`docs/zh-CN/PROTOCOL.md`)](docs/zh-CN/PROTOCOL.md) · [English (`docs/PROTOCOL.md`)](docs/PROTOCOL.md) — `tobi-app-server` JSON-RPC 2.0 规范（`Thread`/`Turn`/`Item`、`seq_id` 回放、审批、工作区与上下文 RPC）。
- [命令参考 (`docs/zh-CN/COMMANDS.md`)](docs/zh-CN/COMMANDS.md) · [English (`docs/COMMANDS.md`)](docs/COMMANDS.md) — CLI 标志、服务端命令注册表与斜杠命令。
- [自动化与守护进程规范 (`docs/zh-CN/AUTOMATIONS.md`)](docs/zh-CN/AUTOMATIONS.md) · [English (`docs/AUTOMATIONS.md`)](docs/AUTOMATIONS.md) — 触发器、隔离 Worktree 审查收件箱、SHA-256 信任锁定与 `tobi daemon`。
- [浏览器自动化规范 (`docs/zh-CN/BROWSER.md`)](docs/zh-CN/BROWSER.md) · [English (`docs/BROWSER.md`)](docs/BROWSER.md) — `BrowserSession` CDP 架构（`WebContentsView` + 无头 Edge/Chrome）与域名安全策略。
- [Tobi Desktop 开发指南 (`apps/desktop/README.md`)](apps/desktop/README.md) — Electron / React 纯 RPC 客户端架构与开发脚本。
- [Agent 与贡献者指南 (`AGENTS.md`)](AGENTS.md) — 仓库索引、核心架构硬不变量与验证门禁。
- [开源协议 (`LICENSE`)](LICENSE)、[第三方声明 (`NOTICE`)](NOTICE) 与 [开源致谢 (`CREDITS.md`)](CREDITS.md) — Apache License 2.0、第三方版权归属与社区致谢。
