<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/tobi-icon-light.svg" />
    <source media="(prefers-color-scheme: light)" srcset="assets/brand/tobi-icon-dark.svg" />
    <img src="assets/brand/tobi-icon-dark.svg" alt="Tobi — 黑耳鸢 (Black-eared Kite)" width="96" height="96" />
  </picture>

  <h1>Tobi (鳶)</h1>

  <p>
    <strong>开源、模型无关的 Coding Agent 编程工作台</strong><br />
    熟悉的桌面交互、形象易懂的交互式 UI、打破算力边界的云端沙箱、稳定安全的插件架构与高度可定制的外观主题——底层由 Python <code>asyncio</code> 微内核与可逆上下文压缩引擎强力驱动。
  </p>

  <p>
    <a href="README.md">English</a> · <strong>简体中文</strong>
  </p>

  <p>
    <a href="#核心亮点">核心亮点</a> ·
    <a href="#快速开始">快速开始</a> ·
    <a href="https://github.com/Tobi-hq/tobi/releases">下载 Release</a> ·
    <a href="docs/zh-CN/guide/index.md">使用指南</a> ·
    <a href="docs/zh-CN/ARCHITECTURE.md">架构文档</a> ·
    <a href="docs/zh-CN/PROTOCOL.md">协议规范</a> ·
    <a href="docs/zh-CN/PLUGINS.md">插件规范</a> ·
    <a href="LICENSE">Apache-2.0</a>
  </p>
</div>

<p align="center">
  <img src="assets/screenshots/desktop-home.jpg" alt="Tobi Desktop 编程工作台主界面" width="900" />
</p>

> *得名于“黑耳鸢”（鳶 / tobi，**Milvus migrans lineatus**）：在庞大代码库上空保持敏锐视野，轻盈敏捷，专为长程工程任务而生而不丢失关键上下文。*

- **开箱即用：** 提供 **Windows、macOS（Apple Silicon）与 Linux** 预构建安装包，**无需安装 Python 或 Node.js**。
- **模型自由切换：** 原生支持 OpenAI Responses、Anthropic Messages、OpenAI Chat、Google Gemini、OpenRouter、本地 vLLM/SGLang 及插件扩展订阅。
- **开源协议：** [Apache-2.0](LICENSE)（[NOTICE](NOTICE) · [CREDITS](CREDITS.md)）

---

## 核心亮点

### 1. 熟悉的交互界面，零门槛上手
沿袭主流 Coding Agent Harness 的直觉交互布局，打开即可上手：左侧集中管理多工作区项目与会话，输入框一键切换模型、思考深度与执行环境；每轮代码修改后自动生成 **「N 个文件已修改」汇总卡片**，点击直达右侧 **Diff 审查工作台**（支持 `Uncommitted` / `Branch` / `Agent Edits` / `For Turn` 视图切换、分屏对比、隐藏空白、文件大纲与一键 Git 提交）。

### 2. 交互式 UI：用形象易懂的方式获得回答
面对复杂架构或抽象原理，Tobi 不只输出大段枯燥文字，而是直接在对话流中渲染受沙箱保护的 **交互式 UI（Intelligent UI）**——可点击的架构图、动态推演模拟器与可视化小组件，让你动手点一点就能把问题彻底看懂。

<p align="center">
  <img src="assets/screenshots/intelligent-ui.jpg" alt="Tobi 交互式 UI — Kubernetes 集群架构可交互图示" width="880" />
</p>

### 3. 独特的云端计算体验：云端算力，本机手感
借助统一的沙箱后端体系（本地 OS / Docker / **InstaBox 等云端沙箱**），轻松打破本机 CPU、内存与操作系统限制。云端运行的项目同样享有完整的本机开发体验：右侧面板一键开启 **实时文件同步** 与 **端口映射**（例如云端 `:8000` 直连本机 `http://127.0.0.1:8000`），配合远程文件浏览与内嵌云端终端，流畅得就像跑在自己电脑上。

<p align="center">
  <img src="assets/screenshots/cloud-sandbox.jpg" alt="Tobi 云端沙箱 — InstaBox 实时同步与端口映射实机演示" width="880" />
</p>

### 4. 稳定安全的插件架构：本体怎么更，体验始终在线
Tobi 从底层协议保障插件生态的长期稳定与安全：
- **隔离运行与稳定契约：** 社区插件面向增量兼容的 `tobi-plugin-sdk`（`plugin_api = "1"`），运行在自动脱敏宿主环境变量的隔离 `tobi-plugin-host` 子进程中；前端面板运行于受限 `<iframe sandbox="allow-scripts">`，密钥由服务端零知识加密托管。
- **联邦 Git 插件市场与开放标准：** 内置官方与第三方插件市场（涵盖模型订阅、云端沙箱、联网搜索、生态兼容层等，支持 SHA-256 信任校验），同时兼容 **MCP** 与开放的 **Agent Plugins (`agent-plugins.org`)** 标准。
- **不伤 KV 缓存的安全重载：** 安装或更新插件绝不在中途篡改活跃会话的冻结工具集；可按需一键应用到当前会话或所有空闲会话，稳稳保住前缀缓存命中率。

<p align="center">
  <img src="assets/screenshots/plugin-marketplace.jpg" alt="Tobi 插件市场与 KV 缓存安全的会话重载" width="880" />
</p>

### 5. 可定制的外观工作台：配色、字体、动态壁纸随心搭配
把你喜欢的配色、代码字体、甚至静态或静音动态视频壁纸都带进你的编程空间。内置独立 **「外观」画廊** 与 **左右双栏实时主题编辑器**，支持多图/视频（PNG/JPG/WEBP/AVIF/MP4/WEBM）轮播、可见度/模糊度/毛玻璃滑块调节与所见即所得预览，并支持将纯数据主题方案（**零第三方 JS**）一键导出分享。

<p align="center">
  <img src="assets/screenshots/theme-editor.jpg" alt="Tobi 外观画廊与双栏实时主题编辑器" width="880" />
</p>

---

## 快速开始

### 安装 Tobi Desktop（推荐）

前往 [**GitHub Releases**](https://github.com/Tobi-hq/tobi/releases) 下载对应系统的桌面端安装包即可开箱使用。`Tobi Desktop` 已内置 `tobi-app-server` 运行时，**无需单独安装 Python 或 Node.js**：

| 平台 | 架构 | 安装包 | 说明 |
|---|---|---|---|
| **Windows** | `x64` | `*-win-x64-setup.exe`、`*-win-x64-portable.zip` | 运行 NSIS 安装向导，或解压便携版压缩包 |
| **macOS** | `arm64`（Apple Silicon） | `*-mac-arm64.dmg` | 将 **Tobi Desktop** 拖入 **应用程序**。若首次打开未签名版本被系统拦截，可在终端运行一次 `xattr -cr "/Applications/Tobi Desktop.app"` |
| **Linux** | `x64` | `*-linux-x86_64.AppImage`、`*-linux-amd64.deb`、`*-linux-x64.tar.gz` | 赋予 AppImage 执行权限（`chmod +x`）、安装 `.deb` 或解压 `.tar.gz` |

首次启动后，跟随引导向导连接任意模型供应商即可开始使用。如果还想在终端里直接运行 `tobi` 命令：**Windows** 请在安装向导（Setup）中勾选 **将 `tobi` CLI 添加到 PATH**；**macOS / Linux** 可打开 **设置 → 终端 Shell → 将 `tobi` 安装到 PATH**。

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

## 底层核心架构

大多数 Coding Agent 把界面渲染、工具执行、模型厂商适配和提示词截断揉进同一个单体进程里。**Tobi** 将**本地优先的 Python 微内核（`tobi-harness` / `tobi-app-server`）**与**无状态 RPC 客户端**（`Tobi Desktop`、`tobi` CLI/TUI、Remote-Control 远程客户端及 `tobi acp` 外部编辑器）彻底解耦，并坚守以下工程不变量：

1. **纯 RPC 桌面端与多端实时同步（`tobi-app-server`）：** [`apps/desktop`](apps/desktop) 绝不通过 Node `fs` 或 `child_process` 直接读写工作区或执行 `git`。所有线程事件均以单调递增 `seq_id` 持久化于 SQLite，支持无损断线重放、多客户端并发挂载（Desktop / TUI / 远程）以及先到先得审批镜像。
2. **可逆上下文压缩与 KV 缓存稳定：** 内置 `CompactContextEngine` 维护只追加账本与单调推进的 `horizon_step`，折叠移出的原始步骤完整归档至 `ArchiveStore`（`~/.tobi/sessions/<id>/steps/step_<N>.txt`），随时可用 `/archive`、`/pin`、`/unpin` 回溯或保护关键信息；工具定义与静态前缀在会话内冻结，最大化上游 KV 缓存命中率。
3. **原生模型线协议与诚实遥测：** 独立实现 OpenAI Responses、Anthropic Messages、OpenAI Chat 与 Gemini 传输层，原样保留 `cache_control`、`thinking`/`thoughtSignature`、`reasoning_content` 与 `prompt_tokens_details`；`CostModel` 如实上报定价来源，未知价格时输出 `null`（`n/a`），绝不编造美元费用。
4. **三级安全策略、Worktree 自动化与浏览器控制：** 将正交的 `SandboxPolicy` × `ApprovalPolicy` 凝练为 **只读 / 询问**、**沙箱自动**、**完全访问**，配套 Git 回合检查点回溯（`turn.rollback`）、隔离 Worktree 后台自动化（`tobi daemon`）、双后端 CDP `BrowserSession`、纯 Python 核心工具与 Windows 进程树安全清理。
5. **后端贡献者零 Node/Electron 依赖：** `tobi-core`、`tobi-harness`、`tobi-cli`、`tobi-plugin-sdk` 与所有 Python 插件仅凭 **Python >= 3.11** 即可运行并跑通全部测试。

---

## 仓库结构

| 路径 | 职责 |
|---|---|
| [`packages/tobi-core`](packages/tobi-core) | 纯 Python 核心：`Protocol` 服务接口、内置 `CompactContextEngine`、`TurnMeta`、`ContextSegment`、`CloudApiCostModel` 与 `ModelCapabilityProfile`。 |
| [`packages/tobi-harness`](packages/tobi-harness) | Python 微内核：`tobi-app-server`（基于 `stdio` / `HTTP+WS` 的 JSON-RPC 2.0）、SQLite `SessionStore`、可逆 `ArchiveStore`、`PluginScope`、`tobi-plugin-host`、自动化调度、`BrowserSession`、系统沙箱与纯 Python 核心工具。 |
| [`packages/tobi-cli`](packages/tobi-cli) | 交互式与无头 `tobi` CLI/TUI、`tobi acp` 适配器、`tobi doctor`、`tobi connect`、`tobi plugin`、`tobi marketplace`、`tobi automation` 与 `tobi daemon`。 |
| [`packages/tobi-plugin-sdk`](packages/tobi-plugin-sdk) | 带版本契约的纯 Python 插件 SDK（`plugin_api = "1"`），供稳定层插件在隔离的 `tobi-plugin-host` 中运行。 |
| [`apps/desktop`](apps/desktop) | **Tobi Desktop**（`@tobi-hq/desktop`，Electron + React + Vite + Tailwind）——纯 JSON-RPC 客户端，集成每轮改动卡片、分屏 Diff 审查、交互式 UI、外观主题编辑器、插件市场及自动化管理界面。 |
| [`plugins/`](plugins) | 内置与参考插件：`plan-mode`、`subagent`、`golden-v1` 协议一致性测试集，以及零依赖 C++20 原生终端前端 `tui-native-cpp`。 |
| [`assets/`](assets) | 黑耳鸢品牌矢量标识（`assets/brand/`）与桌面端实机展示截图（`assets/screenshots/`）。 |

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
