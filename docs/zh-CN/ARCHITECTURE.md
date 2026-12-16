# Tobi 架构设计

> **语言版本：** [English](../../ARCHITECTURE.md) · 简体中文

**Tobi**（*Black-eared Kite* / 黑耳鸢 · `github.com/tobi-hq/tobi`）是一个围绕 Python 微内核、双向 JSON-RPC 2.0 应用服务器（`tobi-app-server`）、Codex 风格沙盒执行以及内置 `CompactContextEngine` 构建的智能体运行框架（agent harness）与桌面/CLI 工作台。

相关文档：
- [README.zh-CN.md](../../README.zh-CN.md) — 项目概览与快速开始
- [AGENTS.md](../../AGENTS.md) — 仓库不变量与贡献者规范
- [docs/PROTOCOL.md](PROTOCOL.md) — `tobi-app-server` JSON-RPC 2.0 传输协议、线程/条目（thread/item）模式及工作区 RPC
- [docs/PLUGINS.md](PLUGINS.md) — 统一插件清单、`tobi-plugin-sdk`、`tobi-plugin-host`、`SandboxSession`、前端 UI 及联邦式 Git 插件市场
- [docs/AUTOMATIONS.md](AUTOMATIONS.md) — 定时与手动自动化任务、审阅收件箱（Review Inbox）、`.tobi/automations/*.toml` 信任固定（trust pinning）及操作系统后台守护进程
- [docs/BROWSER.md](BROWSER.md) — 嵌入式 Electron `WebContentsView` + 纯 Python 无头 CDP 浏览器自动化、反向客户端 RPC 与来源安全
- [docs/COMMANDS.md](COMMANDS.md) — 兼容 Claude Code 的 CLI 参数、斜杠命令与通用命令注册表
- [LICENSE](../../LICENSE) / [NOTICE](../../NOTICE) / [CREDITS.md](../../CREDITS.md) — Apache-2.0 许可证、第三方声明与开源致谢

---

## 1. 系统概览与纯 RPC 拓扑结构

Tobi 将**运行时微内核**（Python 实现的 `tobi-app-server`）与所有**表现层客户端**（`Tobi Desktop`、`tobi` CLI 以及 Remote-Control Web/移动端客户端）彻底分离。

**核心边界不变量：** `apps/desktop`（`Tobi Desktop`，Electron + React）是一个**纯 RPC 客户端**。它**绝不**通过 Node `fs` 或 Electron IPC 读取工作区文件、运行 `git` 或读取归档的步骤日志。每一次工作区目录列举、文件读取、差异对比（diff）、步骤展开与回滚都必须通过 `tobi-app-server`，从而保证本地桌面会话与 Remote-Control 会话的行为完全一致。

```mermaid
flowchart LR
    subgraph Clients["纯 RPC 与外部 ADE 客户端"]
        Desktop["apps/desktop\nTobi Desktop (Electron + React)"]
        CLI["packages/tobi-cli\n`tobi` CLI / 交互式 TUI\n(Python 与原生 C++)"]
        Remote["Remote-Control / Web\n(SSH / Tailscale / Tunnel)"]
        ADE["外部 ADE\n(Zed, JetBrains, Neovim 等)"]
    end

    subgraph Transport["双向 JSON-RPC 2.0"]
        WS["HTTP + WebSocket\n(127.0.0.1 共享服务器 + 配对令牌)"]
        Stdio["stdio JSONL\n(无头模式 / CI / --isolated)"]
        ACPStdio["ACP JSON-RPC 2.0\n(stdio)"]
    end

    subgraph Server["packages/tobi-harness"]
        RPC["tobi-app-server 路由器与定序器\n(seq_id, PendingApproval, 多客户端扇出)"]
        ACPAdapter["`tobi acp`\n薄 ACP 适配器"]
        Kernel["Python 微内核 (>= 3.11, asyncio)\nPluginScope (AsyncExitStack) + 钩子瀑布流"]
    end

    subgraph Seams["服务接缝与 packages/tobi-core"]
        CE["ContextEngine\n(内置: CompactContextEngine)"]
        GSP["GoalSignalProvider\n(Plan / Subagent / UI)"]
        CM["CostModel & ModelCapabilityProfile"]
        Tools["ToolRegistry & 纯 Python 核心工具\n(read_file, apply_patch, grep, glob, archive)"]
        Sandbox["SandboxBackend & SandboxSession\n(exec, fs, git, checkpoint, lifecycle)"]
        Stores["SessionStore (SQLite) & ArchiveStore\n(~/.tobi/sessions/<id>/steps/step_<N>.txt)"]
    end

    subgraph Plugins["扩展系统"]
        PluginHost["tobi-plugin-host (共享插件环境)\nStable Tier: 后端、沙盒、UI 与 tobi-plugin-sdk v1"]
        PyPlugins["Kernel Tier Python 插件\n(PluginScope, entry_points / ~/.tobi/plugins/)"]
        MCP["MCP 服务器\n(官方 Python SDK)"]
    end

    Desktop --> WS
    Remote --> WS
    CLI --> Stdio
    CLI --> WS
    ADE --> ACPStdio
    WS --> RPC
    Stdio --> RPC
    ACPStdio --> ACPAdapter
    RPC --> Kernel
    ACPAdapter --> Kernel
    Kernel --> CE
    Kernel --> GSP
    Kernel --> CM
    Kernel --> Tools
    Kernel --> Sandbox
    Kernel --> Stores
    Kernel <-->|"Plugin Wire Protocol v1"| PluginHost
    PluginHost --> Sandbox
    PluginHost --> Tools
    PyPlugins --> Kernel
    MCP --> Tools
```

### 1.1 双协议、单内核边界（原生 RPC 与 `tobi acp`）

Tobi **通过同一个共享的 `tobi-harness` 微内核暴露两种线协议**——绝不重复实现智能体循环、`ContextEngine` 逻辑或工具运行时：

- **主协议（`tobi-app-server`）**：始终作为 `Tobi Desktop`、`tobi` CLI 与 Remote-Control 的规范且功能完备的传输协议。只有 `tobi-app-server` 暴露完整的原生能力面：SQLite 持久化的单调 `seq_id` 重放、多客户端并发 `thread.attach`、通过 `archive.get` 点击展开 `FoldedSegmentItem`、实时 `TelemetryItem` 成本/TTL HUD 以及 `worktree.*` 管理（见 [docs/PROTOCOL.md](PROTOCOL.md)）。
- **ACP 适配器（`tobi acp`）**：基于 `stdio` 的薄 **Agent Client Protocol (ACP)** JSON-RPC 2.0 适配器，允许外部 ADE（Zed、JetBrains、Neovim 等）驱动完全相同的 `tobi-harness` 内核、SQLite `SessionStore`、`CompactContextEngine` 与 Codex 风格 3 层安全不变量。
  - **宿主能力委托**：当外部 ADE 在 ACP `initialize` 期间宣告支持 `fs/*` 或 `terminal/*` 能力时，`tobi acp` 会将文件读写与终端命令委托给宿主 ADE——从而捕获未保存的编辑器缓冲区与原生行内 diff——同时无缝回退到 Tobi 的纯 Python 核心工具（`read_file`、`apply_patch`、`grep`、`glob`、`archive`）并严格执行 `SandboxPolicy`。
  - **未来 ACP 客户端模式**：在后续阶段，`Tobi Desktop` 可选地作为 **ACP 客户端**运行，将外部第三方 ACP 智能体与 Tobi 原生的 `tobi-app-server` 会话并排挂载。

---

## 2. Monorepo 目录布局与语言划分

Tobi 保持 Python 运行时严格独立于 Node.js 和 Electron，使 Python 贡献者无需安装任何前端工具链即可开发、测试和基准测试运行框架。

```text
tobi/
├── ARCHITECTURE.md                 # This document
├── AGENTS.md                       # Hard invariants & contributor guidelines
├── README.md
├── LICENSE
├── NOTICE
├── CREDITS.md
├── docs/
│   ├── AUTOMATIONS.md              # Automations scheduler, Review Inbox, repo trust & OS daemon spec
│   ├── BROWSER.md                  # Embedded WebContentsView & headless CDP browser automation spec
│   ├── COMMANDS.md                 # Claude Code-compatible CLI & slash command reference
│   ├── PLUGINS.md                  # Plugin, SandboxSession, Frontend UI & Git Marketplace spec
│   └── PROTOCOL.md                 # Bidirectional JSON-RPC 2.0 specification
├── packages/
│   ├── tobi-core/                  # Pure Python >= 3.11 core: Service Seam Protocols,
│   │                               # CompactContextEngine, CostModel, TurnMeta,
│   │                               # ModelCapabilityProfile, hook & plugin primitives
│   ├── tobi-harness/               # Python >= 3.11 runtime: tobi-app-server, SQLite
│   │                               # SessionStore, ArchiveStore, ToolRegistry,
│   │                               # SandboxLauncher, pure-Python core tools, MCP host
│   ├── tobi-plugin-sdk/            # Thin versioned Python SDK (plugin_api v1)
│   │                               # for Stable Tier community plugins in tobi-plugin-host
│   └── tobi-cli/                   # `tobi` CLI entrypoint (headless `-p`, TUI, `serve`,
│                                   # `attach`, `remote-control`, `doctor`; see docs/COMMANDS.md)
├── apps/
│   └── desktop/                    # Tobi Desktop (Electron + React + Vite + Tailwind,
│                                   # npm @tobi-hq/desktop) — pure RPC client
└── plugins/
    ├── plan-mode/                  # Native Python plugin: structured plans -> GoalSignalProvider
    ├── subagent/                   # Native Python plugin: isolated subagent runs -> summaries
    ├── golden-v1/                  # Plugin SDK conformance fixtures
    └── tui-native-cpp/             # Optional zero-dependency C++20 native terminal UI (WS + stdio)
```

### 运行时与工具链标准
- **Python 包（`tobi-core`、`tobi-harness`、`tobi-cli`）**：Python `>= 3.11`、`asyncio`、`pydantic` v2、`ruff`、`pytest`。运行或测试 Python 包零 Node/Electron 依赖。
- **桌面端（`apps/desktop`）**：Electron + React + TypeScript（`@tobi-hq/*`）。严格通过 JSON-RPC 2.0 HTTP+WebSocket 与 `tobi-app-server` 通信（通过 `~/.tobi/run/server.json` 或远程 URL 附着到共享本地服务器，并支持 `stdio` 拉起回退）。

---

## 3. Python 微内核、服务接缝与插件架构

### 3.1 Python `Protocol` 服务接缝（`packages/tobi-core`）

`tobi-core` 不将某一种上下文管理器、计价公式或沙盒后端硬编码到智能体循环中，而是定义结构化的 `typing.Protocol` 接口：

| 服务接缝（`Protocol`） | 职责 | 默认实现 |
|---|---|---|
| `ContextEngine` | 维护仅追加的轮次账本（turn ledger），构建渲染后的提示视图（`render()`），执行压缩，并上报遥测数据 | 内置 `CompactContextEngine` |
| `GoalSignalProvider` | 向 `ContextEngine` 发出分段边界、状态与固定提示（`done` / `active` / `abandoned`、固定分段） | 合并 Plan Mode、Subagents 与 UI pin/compact 事件的复合提供者 |
| `CostModel` | 计算单轮美元成本、缓存命中节省、重算惩罚 $D$、阶梯悬崖风险（cliff risk）及 TTL 过期状态 | `CloudApiCostModel` + `PricingResolver`（5 级瀑布流） |
| `ModelCapabilityProfile` | 声明提供方缓存语义（`anthropic_ephemeral`、`openai_auto`、`vllm_prefill`）、上下文窗口与结构化输出能力 | `FrontierCloudProfile`、`MidtierFastProfile`、`LocalVllmProfile` |
| `ProviderTransport` | 直接使用原生 LLM 线协议通信，避免不透明代理封装层剥离 KV 或推理元数据 | `OpenAIResponsesTransport`、`AnthropicMessagesTransport`、`OpenAIChatTransport`、`GeminiTransport` |
| `ToolRegistry` | 注册按线程冻结的工具模式（schema），并通过前后置钩子瀑布流分发工具调用 | 内置纯 Python 核心工具 + 按线程冻结的 MCP 与插件工具 |
| `SandboxBackend` / `SandboxSession` *（演进自 `SandboxLauncher`）* | 为每个线程配置冻结的执行环境（`exec`、`fs`、`git`、`checkpoint`、`lifecycle`），覆盖本地 OS、容器与远程/云沙盒 | 平台 OS 启动器（`bwrap`、`sandbox-exec`、Windows Write-Restricted Token）+ 插件支持的容器/云虚拟机 |
| `ArchiveStore` | 在折叠前持久化完整的原始步骤观测结果，并提供 `archive.get` 展开查询 | 基于文件的存储，位于 `~/.tobi/sessions/<id>/steps/step_<N>.txt` |
| `SessionStore` | 持久化 `Thread`、`Turn`、单调 `seq_id` `Item` 日志及 `PendingApproval` 状态 | 位于 `~/.tobi/state.sqlite` 的 SQLite WAL 存储 |

### 3.2 `PluginScope` 与可逆生命周期

每个原生插件都暴露一个单一的异步注册入口：

```python
async def apply(ctx: PluginContext) -> None:
    ...
```

`PluginContext` 封装了一个由 `contextlib.AsyncExitStack` 支持的 `PluginScope`。每当插件注册钩子中间件、`GoalSignalProvider`、工具提供者或外部 MCP 客户端连接时，注册操作都会返回一个异步/同步清理句柄并压入该作用域的 `AsyncExitStack`。卸载插件、关闭线程或从失败的插件加载中恢复时，清理栈按后进先出（LIFO）顺序回退展开——防止残留孤立子进程、泄漏文件描述符或保留过期钩子。

### 3.3 钩子中间件瀑布流

微内核通过有序的异步中间件瀑布流路由工具调用与 LLM 请求：

1. **`tools/pre-execute`**：检查 `(thread, turn, tool_name, args)`，执行 `SandboxPolicy` / `ApprovalPolicy`（`PendingApproval`），规范化路径，并可改写或阻断执行。
2. **`llm/before-request`**：调用 `ContextEngine.render()`，应用 `ModelCapabilityProfile` 提供方缓存注解（例如 Anthropic 的 `cache_control` 断点），校验预检上下文预算，并冻结消息结构以保持 KV 稳定性。
3. **`llm/after-response`**：记录权威的服务端 token 用量（`prompt_tokens`、`cached_tokens`、`cache_write_tokens`、`completion_tokens`），更新 `CostModel` 的 TTL 时间戳（`last_llm_call_ts`），发出 `TelemetryItem` 增量，并通知 `ContextEngine.on_turn()`。

### 3.4 插件分层、前端扩展与联邦式插件市场

Tobi 在单一统一的 Python 优先包清单（`tobi-plugin.toml`，见 [docs/PLUGINS.md](PLUGINS.md)）下，围绕四个正交能力切片（`backend`、`sandbox`、`frontend`、`skills`）组织扩展，同时保持清晰的隔离边界：

- **Stable Tier（`tobi-plugin-host` + `tobi-plugin-sdk` v1，约占 95% 插件）**：社区 Backend、Sandbox、Frontend UI 与 Skill 插件在共享的 `tobi-plugin-host` 工作进程内以进程外方式运行，共用同一个共享插件环境（`~/.tobi/plugin-env/`）。插件仅导入基于 Pydantic 的轻量级 `tobi-plugin-sdk`，通过仅增量演进的 JSON-RPC 线协议（`plugin_api = "1"`）通信，确保核心依赖升级和重构在版本间保持向后兼容。
- **Kernel Tier（`PluginScope`，约占 5% 插件）**：进程内 Python 包（`entry_points` / `~/.tobi/plugins/`），严格保留给深层微内核接缝（`ContextEngine`、`GoalSignalProvider`、`CostModel`、`ModelCapabilityProfile`、`ProviderTransport` 或同步 `llm/*` 钩子），例如 `plugins/plan-mode` 与 `plugins/subagent`。
- **MCP 服务器（官方 Python SDK）**：与微内核隔离的进程外 stdio / SSE / Streamable-HTTP 工具与资源服务器。
- **前端 UI 插件（两层共存）**：
  1. **声明式 UI（`PluginUiTree` v1）**：纯 Python 视图处理器，映射到固定宿主插槽（`inspector_tab`、`thread_item`、`left_rail_view`、`status_hud`、`settings_panel`），具备自动 Design Token 主题适配与 CLI 文本回退。
  2. **沙盒化 `iframe` WebView**：由 `tobi-app-server` 在短时作用域令牌（scoped tokens）、严格 CSP（`connect-src 'none'`）、`<iframe sandbox="allow-scripts">`（绝不启用 `allow-same-origin`）以及强类型 `postMessage` 桥接保护下提供预构建的静态 `ui_dist/` 资源包——在保持纯 RPC 桌面端与 Remote-Control 一致性的同时，确保 Python 贡献者无需依赖 Node。
- **Git 托管的联邦式市场**：官方及企业自定义 Git 索引仓库（`index.json` 中包含固定的 commit SHA 或 SHA-256 产物摘要）由 `tobi-app-server` 在本地同步，并由集中式清单白名单控制密钥注入（`~/.tobi/credentials.json`）。完整规范见 [docs/PLUGINS.md](PLUGINS.md)。

### 3.5 按线程冻结工具集（KV 前缀红线）

> [!IMPORTANT]
> **冻结工具集不变量：** `Thread` 的工具模式与系统/记忆前缀在线程初始化时（第 1 轮 Turn 之前）即被冻结。热安装、启用或重新配置 MCP 服务器或原生 Python 插件**绝不会**改变已激活 `Thread` 的工具列表；变更仅对新建线程或在用户显式触发线程重启/分支（fork）后生效。

在线程中途变更工具定义会使整个 LLM KV 缓存前缀从第 0 个 token 起全部失效。按线程冻结工具集可在整个线程生命周期内保持前缀的单调性。

### 3.6 通用命令注册表（`command.list` / `command.execute`）

为了在 `tobi` CLI、`Tobi Desktop` 与 Remote-Control Web 之间无缝提供**与 Claude Code 对等的命令体验**，且不在 TypeScript 和 Python 中重复编写命令逻辑，`tobi-app-server` 托管了一个服务端**通用命令注册表**：

- **发现与分发**：客户端在连接时（以及插件作用域变更后）查询 `command.list` 以填充自动补全面板和 `/help` 菜单，并通过 `command.execute`（或专用强类型 RPC，如 `context.fold`、`context.pin`、`context.btw`、`turn.rollback`、`thread.fork`）分发斜杠命令。
- **严格的客户端本地边界**：只有纯 UI/终端操作（`/help`、`/copy`、`/theme`、`/vim`、`/exit` / `/quit`）在客户端本地执行（`/help` 会将本地 UI 命令与 `command.list` 合并）。
- **KV 与安全合规**：每个服务端注册命令（`/compact`、`/context`、`/cost`、`/btw`、`/rewind`、`/plan`、`/mcp`、`/plugins`、`/memory`、`/pin`、`/archive`、`/worktree`）都遵守 Tobi 的冻结工具集、分层记忆边界与单调 `horizon_step` 不变量（见 [docs/COMMANDS.md](COMMANDS.md)）。

### 3.7 原生 LLM API 线协议（`ProviderTransport` 接缝）

不透明的代理/封装层经常会丢弃 `prompt_tokens_details`、剥离 `cache_control` 断点或抹去加密推理签名。Tobi 通过在 `ProviderTransport` 接缝后实现 **4 种一等原生线协议**来避免这些损失：

1. **OpenAI Responses API（`/v1/responses`）** — OpenAI GPT-5 / o 系列 / Codex：保留 `prompt_cache_key` 路由亲和性、跨轮次的不透明推理条目以及 `input_tokens_details.cached_tokens`。
2. **Anthropic Messages API（`/v1/messages`）** — Claude 与兼容 Anthropic 的端点：放置显式 `cache_control: {"type": "ephemeral"}` 断点（最多 4 处：`tools`、`system`、`horizon_step` 与活跃尾部），捕获 `cache_read_input_tokens` 与 `cache_creation_input_tokens`，并原样透传 `thinking` 块与 `signature`。
3. **OpenAI Chat Completions API（`/v1/chat/completions`）** — DeepSeek、OpenRouter、Qwen、Kimi、GLM、Together、vLLM、SGLang、Ollama：保留 `reasoning_content`，读取 `prompt_tokens_details.cached_tokens`，并转发 `extra_body`（`continue_final_message`、`chat_template_kwargs`）以支持 KV 预热的本地/vLLM 分支。
4. **Google Gemini API（`generateContent` / GenAI）** — Gemini Pro/Flash：在 1M+ 上下文窗口中利用隐式前缀缓存（`cachedContentTokenCount`）、可选显式 Context Caching 句柄以及原样 `thoughtSignature` 透传。

云托管的企业端点（AWS Bedrock、Google Vertex AI、Azure OpenAI）通过薄鉴权/端点适配器复用这四种规范消息格式；其他提供方协议可通过 `ProviderTransport` 干净地接入。

---

## 4. 内置 `CompactContextEngine` 与上下文架构

`CompactContextEngine` 是 Tobi 位于 `packages/tobi-core` 中的内置单次会话压缩 `ContextEngine`，专为 KV 前缀稳定性、可逆归档以及 IDE/CLI 交互性而设计。

### 4.1 核心原语（`tobi-core`）

| 符号 | 在 `tobi-core` 中的职责 |
|---|---|
| `CompactConfig(BaseModel)` | 配置 `context_budget`、`compact_trigger_ratio`（默认 `0.72`）、`compact_target_low_ratio`、`keep_recent_turns`（默认 `3`）以及 `max_segment_steps`（默认 `8`）。 |
| `TurnMeta(BaseModel)` | 直接从 `ToolRegistry` 执行结果捕获的结构化单轮元数据（`step`、`tool_name`、`ok`、`is_edit`、`file_paths`、`commands`、`returncodes`、`raw_chars`、`has_error`），而非依赖 bash 命令正则表达式推断。 |
| `ContextSegment(BaseModel)` | 连续的轮次切片（`id`、`start_step`、`end_step`、`goal`、`status`、`summary`、`folded`、`pinned`、`raw_tokens`、`summary_tokens`），直接通过 JSON-RPC 以 `FoldedSegmentItem` 形式暴露。 |
| `CompactionPlan(BaseModel)` | 由 `CompactContextEngine.decide()` / `compact()` 发出（`action: Literal["HOLD", "COMPACT"]`、`segments`、`instructions`、`reason`），并通过 `commit_fold()` 应用。 |
| `CompactContextEngine` | 维护仅追加的规范账本、单调 `horizon_step`、角色安全的就地 `render()` 缓存（`_rendered_cache`）以及 `compaction_totals` 统计。 |

### 4.2 仅追加账本、单调 `horizon_step` 与可逆 `ArchiveStore`

1. **仅追加规范账本**：`SessionStore` 中的底层线程消息绝不就地修改。`ContextEngine.render()` 在不改变规范历史的情况下构建投影视图。
2. **单调 `horizon_step`**：压缩仅向前推进 `horizon_step`；先前已提交的压缩摘要块保持逐字节一致，从而使上游 KV 前缀单调增长直至下一次压缩边界。
3. **可逆 `ArchiveStore`**：在将较早的未固定轮次替换为摘要块之前，其完整的未编辑观测内容与结构化元数据会先刷写至：
   ```text
   ~/.tobi/sessions/<session_id>/steps/step_<N>.txt
   ```
   用户可以在 `Tobi Desktop` 中点击任意 `FoldedSegmentItem` 或运行 `archive.get` 查看精确的归档原始输出，而不会膨胀实时 LLM 上下文。
4. **近期窗口与错误保护**：位于 `keep_recent_turns` 范围内的近期轮次（以及通过 `context.pin` 固定的轮次）在活跃上下文中保持未压缩状态，使最新的堆栈追踪和当前编辑内容持续可见。

### 4.3 `GoalSignalProvider`：统一分段信号源

`GoalSignalProvider` 将显式的用户与插件信号清晰地整合在一起：

1. **手动 UI 固定 / 压缩（`context.pin`、`context.fold`）**：最高优先级。固定一个分段会锁定 `pinned=True`，使自动和手动压缩均跳过它；触发 `/compact [instructions]` 会按可选的聚焦指令压缩较早的未固定分段。
2. **Plan Mode（`plugins/plan-mode`）**：结构化的任务步骤/检查清单会发出确定性的边界以及 `done`/`active`/`abandoned` 状态转换。
3. **Subagents（`plugins/subagent`）**：子智能体调用边界自然映射到返回给父线程的自包含 `ContextSegment` 摘要。
4. **启发式轮次分段**：基于 `TurnMeta` 边界（`PLAN:`/`GOAL:`、错误状态转换以及 `max_segment_steps`）的环境分组。

### 4.4 `ModelCapabilityProfile`：前沿模型与小模型的灵活性

`ModelCapabilityProfile` 预先声明端点的缓存与结构化输出能力——消除反复试错的 HTTP 400 回退循环：

| 配置档类别 | 目标模型 | 缓存与压缩策略 |
|---|---|---|
| `frontier-cloud` | Claude、GPT-5/o 系列、Gemini Frontier | 使用提供方原生前缀缓存（Anthropic 在静态前缀与压缩边界处设置显式 `cache_control` 断点；OpenAI 自动前缀缓存）；压缩时使用复用前缀的单次摘要（`summarize_fn`）。 |
| `midtier-fast` | 快速云模型 / 蒸馏代码模型 | 更低的压缩触发比例（`0.65`）与重复读取去重；在压缩调用期间复用已渲染的 KV 前缀。 |
| `local-vllm` | 自托管 vLLM / SGLang（`Qwen`、`DeepSeek` 等） | 启用 `continue_final_message` 预填充（`supports_prefill=True`），并针对本地 HBM KV 容量而非云端美元计费调整触发阈值。 |

### 4.5 渐进式 GUI 信息披露

`Tobi Desktop` 采用渐进式披露，使上下文压缩保持克制且不喧宾夺主：
- **默认视图**：干净的对话 + 工具 diff 流；已压缩分段显示为紧凑的单行标签（`[Compacted: <goal> · 6 steps]`）。
- **按需检视**：点击标签通过 `archive.get` 展开已归档的步骤；点击 `Pin`（`context.pin`）可保护关键上下文免受未来压缩影响。
- **高级 / 遥测抽屉**：实时 KV 缓存命中率、已缓存/未缓存 token 明细、缓存节省以及 `CostModel` TTL 倒计时（`TelemetryItem`）均位于可展开的上下文检视抽屉中。

---

## 5. 云端 API `CostModel` 与诚实遥测

Tobi 通过 `CostModel` 服务接缝将定价解析与压缩循环解耦：

```python
class CloudCostRates(BaseModel):
    p_cached: float        # $/MTok for KV cache read hits
    p_uncached: float      # $/MTok for uncached input prefill
    p_cache_write: float   # $/MTok for cache creation (e.g. Anthropic 1.25x / 2x)
    p_output: float        # $/MTok for generated output tokens
    cache_ttl_s: float     # Server-side KV cache TTL in seconds (e.g. 300s Anthropic, 300-600s OpenAI)
    long_context_threshold: int | None = None  # e.g. 200_000 tokens where tiered pricing jumps
    long_context_multiplier: float = 1.0       # e.g. 2.0x above threshold
    billing_mode: Literal["pay_as_you_go", "subscription", "self_hosted"] = "pay_as_you_go"
```

### 5.1 5 级定价瀑布流（`PricingResolver`）

为了避免脆弱的硬编码价格表，同时确保在离线状态及零日（day-zero）新模型发布时 100% 可用，`PricingResolver` 通过严格的 5 级瀑布流解析 `CloudCostRates` 与 `pricing_source`：

1. **`user_override`**：在 `~/.tobi/config.toml` 或 `.tobi/config.toml` 中显式配置的用户、企业或中转站定价覆盖及 `billing_mode`。
2. **`gateway_live`**：由 OpenRouter（`/models`）或 LiteLLM Proxy（`usage.cost`）等网关直接上报的实时单模型元数据或单轮成本透传。
3. **`remote_cache`**：从社区定价注册表（`models.dev`、LiteLLM 定价 JSON 或 `tobi-hq` 镜像）进行的非阻塞后台异步刷新（24 小时 HTTP `ETag`），缓存在本地 `~/.tobi/cache/pricing.json`。解析过程离线安全，并应用模糊模型名称规范化（剥离提供方前缀与日期后缀，例如 `claude-sonnet-4-5-20250929` -> `claude-sonnet-4-5`）。
4. **`bundled`**：打包在 `tobi-core` 中的发布快照 `bundled_pricing.json`，用于无网络首次安装。
5. **`estimated_ratio`**：协议级比例回退（`pricing_source = "estimated_ratio"`）。当针对全新或未收录模型触发回退时，`TelemetryItem` 为美元字段输出 `null`，而绝不凭空捏造美元金额。

### 5.2 KV 缓存 TTL 与阶梯长上下文感知

- **KV 缓存 TTL 感知**：`CostModel` 持续追踪 `last_llm_call_ts` 与 `cache_ttl_s` 的对比（`ttl_remaining_s`、`ttl_expired`），以便遥测数据准确提示空闲提供方缓存何时在下一次请求前已过期。
- **长上下文阶梯悬崖保护**：前沿模型提供方通常在超过特定 token 悬崖后实施阶跃式加价（例如 `long_context_threshold = 200_000`、`long_context_multiplier = 2.0`），`CostModel` 会在计算单轮美元成本时应用该乘数，并在 `TelemetryItem` 中以 `cliff_risk` 显式标出。
- **3 种 `billing_mode` 预设**：
  1. `pay_as_you_go`：完整按量美元计费 + 缓存命中节省 + 长上下文阶梯追踪。
  2. `subscription`：面向固定费率订阅计划、聚焦配额与清晰度的预设。
  3. `self_hosted`：面向本地/专用 vLLM/SGLang 的模式，聚焦于 HBM 容量与延迟而非云端美元计费。

---

## 6. Codex 风格安全性、沙盒与轮次检查点

Tobi 采用 Codex 风格的正交 `SandboxPolicy` $\times$ `ApprovalPolicy` 原语，并将其收敛为 **3 种清晰的 UI 模式**：

| UI 模式 | `SandboxPolicy` | `ApprovalPolicy` | 行为 |
|---|---|---|---|
| **1. 只读 / 询问（Read-Only / Ask）** | `read-only` | `always-ask` | 允许读取工作区；任何文件编辑、补丁应用或变更性命令都需要用户通过 `PendingApproval` 显式批准。 |
| **2. 沙盒自动（Sandbox Auto）** *（默认）* | `workspace-write` | `on-request` | 在工作区根目录内自动执行编辑/构建/测试（`.git` 保持只读）；网络访问、工作区外写入或高风险命令会暂停并请求 `PendingApproval`。 |
| **3. 完全访问（Full Access）** | `danger-full-access` | `never` | 无交互提示的无限制宿主机执行（适用于隔离的 CI/容器或专家显式启用）。 |

> [!CAUTION]
> **禁止任务中途切换容器：** `Thread` 的沙盒边界（`SandboxPolicy` / 容器目标）在线程启动时即被绑定，绝不会在任务中途热切换。中途切换容器会带来文件系统分叉、孤立进程以及使 KV 前缀中持有的工作区假设失效的风险。

### 6.1 轮次检查点（轻量级 Git Tree/Ref 快照）

在每个变更性 `Turn` 开始前，`tobi-harness` 都会捕获一个轻量级 Git 快照（`git write-tree` / 位于 `refs/tobi/checkpoints/<thread_id>/<turn_id>` 下的影子引用），而不修改 `HEAD`、用户的暂存区索引或当前工作分支历史。
- 如果某轮 Turn 出现偏差，`turn.rollback` 会将工作区树恢复到任意先前的 Turn 检查点，并干净地推进或分支该线程。

### 6.2 统一 `SandboxBackend` / `SandboxSession` 与操作系统沙盒路线图

原生操作系统沙盒、本地容器（Docker/Podman）与远程/云沙盒全部实现统一的 `SandboxBackend` / `SandboxSession` 接缝（[docs/PLUGINS.md](PLUGINS.md)），支持 `exec`、`fs`（`host_shared` 或带单次往返 `apply_patch`/`grep`/`glob` 的 `proxied`）、`git` / `checkpoint` 以及 `suspend`/`resume` 生命周期钩子：

| 平台 / 类型 | 机制 | 核心隔离特性 |
|---|---|---|
| **macOS** (`local_os`) | `sandbox-exec`（Seatbelt 配置文件） | 工作区写入白名单、只读 `.git` 保护、可配置的网络拒绝（`host_shared`）。 |
| **Linux** (`local_os`) | `bwrap`（Bubblewrap 用户命名空间） | 读写绑定挂载工作区、`.git` 只读覆盖、隔离 `/tmp`、非特权 PID/网络命名空间（`host_shared`）。 |
| **Windows** (`local_os`) | 写受限令牌（Write-Restricted Token）+ 合成 SID ACL 辅助二进制（Apache-2.0） | 原生 Win32 受限令牌辅助程序，仅向工作区根目录授予写入 ACL，同时保持 `.git` 与系统路径只读（`host_shared`）——零 Docker Desktop 或 Hyper-V 开销。 |
| **容器与远程云** (`local_container` / `remote_cloud`) | 通过 `tobi-plugin-host` 运行的沙盒插件（`SandboxSession`） | 支持 `proxied` 文件系统/Git/检查点路由、原生容器/微虚拟机快照以及 `suspend`/`resume`，同时遵守 `thread.create` 绑定与 3 层策略诚实原则。 |

### 6.3 后台自动化任务与操作系统守护进程（`tobi daemon`）

后台自动化任务通过 `tobi-app-server` 内置的 `asyncio` 调度器（5 字段 cron + `zoneinfo` + 休眠/唤醒追赶）及可选的每用户操作系统后台守护进程（`tobi daemon`：Windows 任务计划程序、macOS `launchd`、Linux `systemd --user`）作为持久化 `Thread` 运行。变更性运行默认在隔离的 Git worktree 内执行并进入审阅收件箱（`needs_review` -> `apply` / `discard` / `thread.attach`），而仓库共享的 `.tobi/automations/*.toml` 文件在通过 SHA-256 哈希显式信任之前始终保持禁用（见 [docs/AUTOMATIONS.md](AUTOMATIONS.md)）。

### 6.4 嵌入式与无头浏览器自动化（`BrowserSession`）

智能体浏览器工具（`browser_*`，在 `thread.create` 时冻结）通过由共享 CDP 核心支持的统一 `BrowserSession` 接缝进行路由：当连接 `Tobi Desktop` 时，`tobi-app-server` 将 `client.browser.*` 反向 RPC 委托给 Electron 的原生 `WebContentsView`（运行在隔离的 `persist:tobi-browser` 分区中的 `webContents.debugger` CDP，零 Electron IPC 或配对令牌访问权限）；当以无头模式运行时（`tobi` CLI、`tobi daemon`、CI），`tobi-harness` 透明回退到基于系统 Edge/Chrome/Chromium 的纯 Python `HeadlessCdpBackend`（通过 `tobi_harness.sandbox.subproc` 启动并具备完整进程树清理能力）。导航操作强制执行严格的 `http`/`https` 白名单、基于来源的 `PendingApproval`，以及针对登录/CAPTCHA/支付的强制性 `browser_wait_for_user` 人工接管移交（见 [docs/BROWSER.md](BROWSER.md)）。

---

## 7. Windows 与跨平台工具链

Tobi 将 Windows 与 macOS、Linux 同等视为一等平台，消除了脆弱的 POSIX shell 假设：

1. **纯 Python 核心工具（`packages/tobi-harness`）**：
   - `read_file`、`apply_patch`、`grep`、`glob` 与 `archive` 均采用纯 Python 实现（`pathlib`、`aiofiles` / asyncio 执行器、Python `re` / 内置 `rg` 回退）。
   - **零 POSIX shell 变通方案**（不使用 `cat`、`sed`、`awk` 或 `base64` 管道进行文件读写或编辑）。
2. **Windows Shell 解析优先级**：
   1. 用户显式偏好（`tobi.toml` / 配置档覆盖）
   2. `Git Bash`（来自 Git for Windows 的 `bash.exe`）
   3. PowerShell Core（`pwsh.exe >= 7.3`），以 `-NoProfile -NonInteractive` 启动并强制使用 UTF-8（`[Console]::OutputEncoding = [System.Text.Encoding]::UTF8`, `PYTHONUTF8=1`）
   4. `WSL2`（`wsl.exe`）
3. **显式 Shell 黑名单**：
   - 明确将 **`powershell.exe`（Windows PowerShell 5.1）** 与 **`cmd.exe`** 列入黑名单，因其存在遗留代码页乱码、损坏的引号转义语义及不一致的退出码传播问题。
4. **首次运行诊断检查（`tobi doctor`）**：
   - 校验 Python `>= 3.11`、`git`、shell 可用性（`Git Bash` 或 `pwsh >= 7.3`）以及可选的 `ripgrep`。
   - 当缺少依赖时，在 Windows 上通过 `winget` 或便携版二进制下载提供一键式 / CLI 引导修复。
5. **确定性进程树清理**：
   - 每次 shell 调用都在隔离的进程组 / **Windows 作业对象（Job Object）**（`CREATE_BREAKAWAY_FROM_JOB` / `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`）中运行，并辅以 `psutil` 进程树遍历回退，确保在 Turn 取消或超时时干净地终止所有后代进程。

---

## 8. 分层记忆边界（KV 前缀保护）

Tobi 在**静态会话指令**与**线程中途习得的记忆**之间强制执行严格边界：

1. **线程启动（静态前缀）**：
   - 全局及仓库级 `AGENTS.md`、`.tobi/rules/*.md` 以及紧凑的**记忆索引**（指向持久化记忆文件的标题/指针）在 `Thread` 启动时**一次性加载**并放入不可变的静态前缀中。
2. **线程中途写入（仅限磁盘）**：
   - 当智能体或记忆插件在线程中途发现新事实或用户偏好时，它**仅将其写入磁盘**（例如 `.tobi/memory/`）。
   - 它**绝不**改写或追加到当前活跃线程早先的静态前缀中——从而确保对话中途零 KV 缓存失效。新写入的记忆会在后续线程的静态前缀中自动出现。

---

## 9. 第 1–4 阶段路线图

| 阶段 | 里程碑 | 核心交付物 |
|---|---|---|
| **第 1 阶段（Phase 1）** | **核心微内核与无头运行框架** | `packages/tobi-core`（`Protocol` 接缝、`CompactContextEngine`、`CloudApiCostModel`、`ModelCapabilityProfile`）；`packages/tobi-harness`（基于 `stdio` + `127.0.0.1` HTTP/WS 的 `tobi-app-server`、SQLite `SessionStore`、`ArchiveStore`、纯 Python 核心工具、Windows shell 解析器 + Job Object 清理）；`packages/tobi-cli`（`tobi` 无头模式、TUI、`tobi doctor`）。 |
| **第 2 阶段（Phase 2）** | **插件、检查点与 ACP** | `PluginScope`（`AsyncExitStack`）、MCP 官方 Python SDK 宿主、冻结工具集强制执行；`plugins/plan-mode`、`plugins/subagent`、`plugins/golden-v1`、`plugins/tui-native-cpp`；Git tree/ref 轮次检查点（`turn.rollback`）；面向外部 ADE（Zed、JetBrains、Neovim）的 `tobi acp` 薄适配器。 |
| **第 3 阶段（Phase 3）** | **Tobi Desktop、Remote-Control 与 OS 沙盒** | `apps/desktop`（`Tobi Desktop` Electron + React 纯 RPC 客户端，含紧凑上下文标签、`archive.get` 抽屉、`TelemetryItem` 检视器、`PendingApproval` 模态框）；基于 SSH/Tailscale/Tunnel 的 Remote-Control 配对；原生 OS 沙盒（`sandbox-exec`、`bwrap`、Windows Write-Restricted Token 辅助程序）。 |
| **第 4 阶段（Phase 4）** | **生态与可扩展性** | 可插拔 `ContextEngine` / `GoalSignalProvider` SDK 扩展、多客户端并发协作工作流以及联邦式 Git 插件市场。 |
