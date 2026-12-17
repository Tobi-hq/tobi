# Tobi CLI 与斜杠命令参考

> **语言版本：** [English](../COMMANDS.md) · 简体中文

本文档规范了 Tobi **兼容 Claude Code 的 CLI（`tobi`）与斜杠命令接口面**，以及 Tobi 专属的 Context、Archive 与 Worktree 命令。

相关文档：
- [ARCHITECTURE.md](ARCHITECTURE.md) — 系统架构、`CompactContextEngine` 与通用命令注册表
- [PLUGINS.md](PLUGINS.md) — 统一插件清单、`tobi-plugin-sdk`、`tobi-plugin-host`、`SandboxSession`、前端 UI 与联邦 Git Marketplace
- [AUTOMATIONS.md](AUTOMATIONS.md) — 定时与手动自动化、Review Inbox、仓库信任钉固与 OS 后台守护进程规范
- [BROWSER.md](BROWSER.md) — 嵌入式 Electron `WebContentsView` + 纯 Python 无头 CDP 浏览器自动化、反向客户端 RPC 与源站安全
- [PROTOCOL.md](PROTOCOL.md) — `tobi-app-server` JSON-RPC 2.0 线缆 Schema（`command.list`、`command.execute`、`context.*`、`worktree.*` 等）
- [../../README.zh-CN.md](../../README.zh-CN.md) — 项目概览与快速开始
- [../../AGENTS.md](../../AGENTS.md) — 硬性不变量（KV 前缀稳定性、冻结工具集、纯 RPC 桌面端）
- [../../LICENSE](../../LICENSE) / [../../NOTICE](../../NOTICE) — Apache-2.0 许可证与第三方声明

---

## 1. 通用命令注册表架构

为确保 `tobi` CLI（`packages/tobi-cli`）、`Tobi Desktop`（`apps/desktop`）以及 Remote-Control Web 客户端之间行为完全一致，Tobi 在 `tobi-app-server` 内部实现了**服务端通用命令注册表（Universal Command Registry）**：

1. **单一事实来源（`command.list` / `command.execute`）**：
   - 所有核心命令与插件提供的斜杠命令均注册在 `tobi-app-server` 中（或直接映射到 [PROTOCOL.md](PROTOCOL.md) 文档化的强类型 JSON-RPC 方法）。
   - 客户端通过 `command.list` 获取当前生效的命令目录——包含名称、别名、参数 Schema、描述，以及是在服务端还是客户端执行。
   - 通过 `tobi acp` 运行的外部 ADE 会经由 ACP `available_commands_update` 自动接收这些相同的服务端斜杠命令。
   - 用户输入的斜杠命令通过 `command.execute`（或其专用的强类型 RPC）派发。
2. **客户端本地边界（严格纯 UI 集合）**：
   - 只有纯粹属于 UI/终端本地的操作在客户端本地执行：
     - `/help`（将客户端本地 UI 命令与来自 `tobi-app-server` 的 `command.list` 合并）
     - `/copy`（将上一条助手回复或所选代码块复制到本地操作系统剪贴板）
     - `/theme`（切换客户端 TUI/Desktop 配色主题）
     - `/vim`（切换客户端输入键位绑定）
     - `/exit` / `/quit`（分离/关闭当前客户端，同时不销毁已持久化的 Thread）
3. **KV 前缀与安全不变量**：
   - 斜杠命令**绝不**绕过 `Frozen Toolset per Thread`、`Layered Memory Boundary` 或 `No Mid-Task Container Switching`。工具集或静态前缀变更仅在新 Thread（或显式 `/clear`）时生效。

---

## 2. CLI 入口、子命令与参数标志（`packages/tobi-cli`）

### 2.1 交互式与会话入口

| 调用方式 | 行为 |
|---|---|
| `tobi` | 启动交互式 TUI 会话，通过回环 HTTP+WebSocket 连接到共享的本地 `tobi-app-server`（`~/.tobi/run/server.json`，若未运行则自动拉起），以与 `Tobi Desktop` 及其他客户端实时同步（除非传入 `--isolated`）。 |
| `tobi "<prompt>"` | 打开一个新的 `Thread`，并在交互模式下立即以 `"<prompt>"` 启动 Turn 1。 |
| `tobi -c` / `tobi --continue` | 连接（`thread.attach`）当前工作区最近更新的 `Thread`。 |
| `tobi -r [id\|name]` / `tobi --resume [id\|name]` | 按 `thread_id` 或标题恢复指定 `Thread`；省略参数时打开交互式 Thread 选择器。 |

### 2.2 无头与可管道化的打印模式

| 调用方式 / 标志 | 行为 |
|---|---|
| `tobi -p "<prompt>"` / `tobi --print "<prompt>"` | 运行单次非交互式 Turn，将结果打印到 `stdout` 后退出。支持 `stdin` 管道输入（例如 `cat file \| tobi -p "explain"` 或 `Get-Content file \| tobi -p "explain"`）。 |
| `--output-format <text\|json\|stream-json>` | 控制 `-p` 输出格式：纯文本 `text`（默认）、单个 `json` 摘要对象（含 Token/费用遥测），或换行分隔的 `stream-json` `Item` 事件流。 |
| `--stdio-rpc` | 直接通过 `stdio` JSONL 运行 `tobi-app-server`，用于无头自动化、CI 与基准测试（参见 [PROTOCOL.md](PROTOCOL.md)）。 |

### 2.3 管理子命令

| 子命令 | 用途 |
|---|---|
| `tobi serve` | 启动绑定到 `127.0.0.1` 并带有配对令牌的独立 `tobi-app-server`。 |
| `tobi acp` | 将 Tobi 作为**Agent Client Protocol（ACP）** JSON-RPC 2.0 适配器运行在 `stdio` 上，供外部 ADE（Zed、JetBrains、Neovim 等）接入，共享同一 `tobi-harness` 微内核与 `SessionStore`。 |
| `tobi attach <thread_id\|url>` | 将 CLI 客户端连接到现有的本地或隧道 `tobi-app-server` `Thread`（`since_seq` 重放 + 实时流）。 |
| `tobi remote-control`（别名 `tobi rc`） | 显示/配置 Remote-Control 配对信息（`remote.info`：配对令牌、回环/隧道 URL、`tobi attach` 命令及二维码）。 |
| `tobi mcp <list\|add\|remove\|status>` | 管理 MCP 服务器定义（官方 Python SDK）；变更应用于新创建的 Thread。 |
| `tobi plugin <list\|install\|uninstall\|enable\|disable\|configure\|reload\|init>` | 管理 Stable Tier（`tobi-plugin-host` / `tobi-plugin-sdk`）与 Kernel Tier（`PluginScope`）插件、配置/密钥以及干净的宿主重载；工具/后端变更应用于新 Thread。 |
| `tobi marketplace <sources\|add\|remove\|sync\|search>` | 管理联邦 Git 托管的 Marketplace 索引仓库（`~/.tobi/marketplaces/`）并搜索固定版本的插件包。 |
| `tobi automation <list\|run\|enable\|disable\|trust\|runs\|logs>` | 管理 SQLite 个人自动化与 SHA-256 信任钉固的 `.tobi/automations/*.toml` 工作流、触发隔离 worktree 运行并查看 Review Inbox 结果。 |
| `tobi daemon <install\|uninstall\|start\|stop\|status\|logs>` | 安装并管理每用户级的 OS 后台 `tobi-app-server` 服务（Windows Task Scheduler、macOS `launchd`、Linux `systemd --user`），使定时自动化在 Desktop 关闭时也能运行。 |
| `tobi doctor` | 运行 `doctor.check`，检查 Python `>= 3.11`、`git`、Windows Shell（`Git Bash` / `pwsh >= 7.3`）、`ripgrep`、OS 沙箱以及无头 CDP 浏览器二进制文件（Edge/Chrome/Chromium），并在 Windows 上提供 `winget`/便携版修复建议。 |
| `tobi connect [provider]` | 交互式引导配置向导（Pi/OpenCode 风格），写入 `~/.tobi/config.toml` 与权限为 `0600` 的 `~/.tobi/credentials.json`（`tobi auth login` 的别名）。 |
| `tobi auth <login\|logout\|status> [provider]` | 配置或检查非环境变量的多提供商设置（`config.toml` + `0600` `credentials.json`）。 |
| `tobi tui <list\|probe> [id] [--json]` | 列出发现的内置 Python 与可插拔原生 TUI 前端（`~/.tobi/plugins/registry.json`、工作区/仓库 `plugins/`、`TOBI_TUI_PLUGIN_DIRS`、`tobi.tui_frontends`），或探测原生前端二进制（`--probe`）。 |

面向 `tobi acp` 的 ADE 配置示例片段（例如 Zed `agent_servers` 或通用 ACP 客户端配置）：

```json
{
  "agent_servers": {
    "Tobi": {
      "command": "tobi",
      "args": ["acp"],
      "env": {}
    }
  }
}
```

### 2.4 关键 CLI 参数标志

| 标志 | 取值 / 行为 |
|---|---|
| `--provider <name>` | 从 `~/.tobi/config.toml` 中选择已配置的 `[providers.<name>]` 条目（或通过 `--model` 使用 `<provider>/<model>` 语法）。 |
| `--model <name>` | 为新 `Thread` 选择 LLM 模型标识符。 |
| `--profile <frontier-cloud\|midtier-fast\|local-vllm>` | 选择控制提示词缓存注解与压缩策略的 `ModelCapabilityProfile`。 |
| `--effort <low\|medium\|high\|max>` | 为支持的模型设置推理/搜索思考预算。 |
| `--plan` | 在启用 `plugins/plan-mode` 的情况下启动 `Thread`（`GoalSignalProvider` 会发出结构化计划边界）。 |
| `--sandbox <read-only\|workspace-write\|danger-full-access>` | 设置 Codex 风格的 `SandboxPolicy`（在 Thread 启动时绑定；绝不在任务中途切换）。 |
| `--sandbox-backend <id>` | 选择内置或插件提供的 `SandboxBackend`（本地 OS、容器或远程/云端；在 Thread 启动时随 `SandboxPolicy` 一并绑定）。 |
| `--permission-mode <ask\|auto\|full>` | 设置对应的 UI 安全层级（`Read-Only / Ask`、`Sandbox Auto`、`Full Access`）。 |
| `--worktree` | 在 Turn 1 之前为该 `Thread` 创建一个隔离的 Git worktree（`worktree.create`）。 |
| `--isolated` | 运行隔离的私有会话，不连接到共享的本地 `tobi-app-server`（为原生 TUI 前端设置 `TOBI_ISOLATED=1`）。 |
| `--bare` | 跳过插件、MCP 服务器、Skills 与 `AGENTS.md` 的自动发现，以实现快速、确定性的 CI 与基准测试运行。 |
| `--tui <auto\|fullscreen\|inline>` | 选择交互式 UI 模式：`fullscreen`（Codex/Pi 风格的 Textual 备用屏幕，带可点击折叠块与滚动条）、`inline`（回滚 REPL）或 `auto`（TTY 下为全屏；可通过 `~/.tobi/config.toml` 中的 `tui_mode` 覆盖）。 |
| `--tui-frontend <python\|native\|auto\|id>` | 选择 TUI 前端插件：`python`（默认内置 Textual/inline）、`native`（优先级最高的可用原生二进制，如 `native-cpp`）、`auto`（优先使用可用原生插件，回退至内置 Python）或显式前端 ID（可通过 `TOBI_TUI_FRONTEND` 或 `config.toml` 中的 `tui_frontend` / `[tui].frontend` 覆盖）。 |
| `--append-system-prompt <text>` | 在创建 Thread 时向静态系统前缀追加额外指令。 |
| `-d` / `--debug [filter]` | 在 `stderr` 上启用结构化诊断日志（可选按子系统过滤，例如 `rpc,compact,sandbox`）。 |

---

## 3. 兼容 Claude Code 的内置斜杠命令

### 3.1 上下文与会话

| 命令 | 别名 | RPC 映射 | 压缩与 KV 语义 |
|---|---|---|---|
| `/clear` | `/new`, `/reset` | `thread.create` | 在同一工作区启动全新的 `Thread`，干净地应用任何新配置的 MCP/插件/记忆变更。 |
| `/compact [instructions]` | `/fold` | `context.fold` | 触发上下文压缩，同时保持 `horizon_step` 单调前进并将原始步骤刷新落盘至 `ArchiveStore`。可选 `[instructions]` 用于引导压缩摘要。 |
| `/context` | — | `context.inspect` | 返回实时上下文预算、`horizon_step`、当前活动 `FoldedSegmentItem`、已归档步骤 ID、KV 命中率及 Cloud API `cache_ttl` 倒计时（显示何时可零惩罚折叠）。 |
| `/resume [id\|name]` | — | `thread.list` + `thread.attach` | 列出或连接到现有的 `Thread`，并通过 `since_seq` 重放事件。 |
| `/rewind [turn_id]` | `/checkpoint`, `/undo` | `turn.rollback` | 从 `turn_id` 之前捕获的轻量级 Git tree/ref 检查点恢复工作区状态，并干净地回滚/分叉 Thread 轮次。 |
| `/fork [name]` | — | `thread.fork` | 从当前规范账本与 `horizon_step` 分叉出新的 `Thread`，保留直到分叉点为止的温热 KV 前缀。 |
| `/rename <title>` | — | `thread.rename` | 在 `SessionStore` 中更新人类可读的 `Thread` 标题，不触动 LLM 提示消息。 |
| `/btw <question>` | — | `context.btw` | 执行**临时且 KV 温热的旁路查询**，复用完全相同的渲染前缀（`_rendered_cache`）与冻结工具集（`tool_choice="none"`），**不会**追加到规范账本或使主 KV 前缀失效。 |
| `/export [filename]` | — | `command.execute` (`export`) | 通过 `tobi-app-server` RPC 导出规范 Thread 交互记录、`FoldedSegmentItem` 摘要与遥测信息。 |
| `/copy` | — | *（客户端本地）* | 将最新的助手输出（或当前选区）复制到本地剪贴板。 |

### 3.2 模型、模式与设置

| 命令 | RPC 映射 | 行为与 KV 不变量 |
|---|---|---|
| `/plan [task]` | `command.execute` (`plan`) | 切换 `plugins/plan-mode`。结构化计划步骤会供给 `GoalSignalProvider`，使已完成的计划阶段成为干净的 `FoldedSegmentItem` 候选。 |
| `/model [model]` | `thread.configure` | 更新活动模型与 `ModelCapabilityProfile`。在尾部追加紧凑的状态标记，而非重写早先的静态前缀。 |
| `/effort [low\|medium\|high\|max]` | `thread.configure` | 为后续轮次调整推理思考预算。 |
| `/fast [on\|off]` | `thread.configure` | 切换快速档/低延迟 `ModelCapabilityProfile` 设置（`midtier-fast` 对比 `frontier-cloud`）。 |
| `/permissions` | `thread.configure` | 在轮次之间检查或调整 `ApprovalPolicy`（`ask` / `auto` / `full`）与 `execpolicy` 放行规则。 |
| `/sandbox` | `thread.configure` / `sandbox.session.status` | 检查绑定的 `SandboxBackend`、`SandboxSession` 健康状态以及 `SandboxPolicy`（`read-only`、`workspace-write`、`danger-full-access`）。策略/容器切换在 Thread 启动时绑定，绝不在任务中途应用。 |
| `/ports [list \| forward <remote> [local] \| stop <id\|remote>]` | `sandbox.port.list` / `sandbox.port.forward` / `sandbox.port.unforward` | 列出、创建或停止当前线程 `SandboxSession` 上的本地回环端口映射（`127.0.0.1`）。 |
| `/connect [provider\|list]` | `command.execute` (`connect`，别名 `/provider`) | 打开交互式提供商配置向导（在 TTY 中）或将当前 `Thread` 切换到已配置的提供商。 |
| `/config [key=val]` | `config.get` / `config.set` | 读取或更新持久化的 Tobi 配置（`~/.tobi/config.toml`）。 |
| `/init` | `command.execute` (`init`) | 为工作区生成或更新初始 `AGENTS.md` 与 `.tobi/rules/` 模板。 |
| `/memory` | `command.execute` (`memory`) | 检查或编辑 `AGENTS.md`、`.tobi/rules/` 与 `~/.tobi/memory/<repo>/`。**Thread 中途的编辑仅写入磁盘**，并在下一个 `Thread` 的静态前缀中生效。 |

### 3.3 工具、扩展与生态

| 命令 | 别名 | RPC 映射 | 行为与冻结工具集规则 |
|---|---|---|---|
| `/mcp` | — | `mcp.list` / `command.execute` (`mcp`) | 列出已连接的 MCP 服务器、健康状态与工具数量；添加/切换服务器。**工具 Schema 变更仅对新 Thread 或执行 `/clear` 后生效**，以维护每个 Thread 的冻结工具集。 |
| `/plugins` | `/plugin` | `plugin.list` / `marketplace.search` / `command.execute` (`plugin`) | 列出已安装插件（`tobi-plugin-host` 与 `PluginScope`）、搜索联邦 Git Marketplace、安装/配置/切换插件，并维护每个 Thread 的冻结工具集（工具集变更应用于新 Thread 或通过 `/reload --apply` 生效）。 |
| `/reload [--apply \| thread]` | `/reload-plugins` | `command.execute` (`reload`) -> `plugin.reload` / `thread.reload` | **默认（`/reload`）**：在当前活动 Thread 上以**零 KV 缓存惩罚**执行插件、主题、UI 插槽与命令的干净运行时重载（`plugin.reload`），并报告 `toolset_changed` / `static_prefix_changed` / `ttl_expired`。**带 `--apply`（`thread`）**：调用 `thread.reload` 分叉出一个无缝衔接的延续 Thread，保留规范历史、压缩上下文状态以及已绑定的 `SandboxSession`，重新冻结新安装的工具与 `AGENTS.md`（当 `ttl_expired` 或未发生变化时 `kv_penalty_free = true`）。 |
| `/skills` | — | `command.execute` (`skills`) | 列出已发现的 `SKILL.md` 技能及其静态/懒加载 Token 占用。 |
| `/agents` | — | `command.execute` (`agents`) | 列出 `plugins/subagent` 配置文件与 Thread 内实时运行的子智能体（不带参数运行时打开桌面端 Tasks & Subagents 标签页）。 |
| `/tasks` | `/bg` | `command.execute` (`tasks`) -> `task.*` | 列出、追踪日志（`logs <id>`）或停止（`kill <id>`）后台 Shell 任务（不带参数运行时打开桌面端 Tasks & Subagents 标签页）。 |
| `/hooks` | — | `command.execute` (`hooks`) | 检查跨 `tools/pre-execute`、`llm/before-request` 与 `llm/after-response` 注册的 `PluginScope` 中间件钩子。 |

### 3.4 检查、远程与诊断

| 命令 | 别名 | RPC 映射 | 行为 |
|---|---|---|---|
| `/diff` | — | `git.diff` | 通过 `tobi-app-server` 显示当前工作区差异（绝不通过桌面端本地 `fs`）。 |
| `/review [scope]` | — | `command.execute` (`review`) | 通过 `plugins/subagent` 或专用评审轮次对工作树差异或提交范围发起结构化代码评审。 |
| `/cost` | `/usage`, `/stats` | `context.inspect` / `TelemetryItem` | 汇总**完整**的 Token 账目（主轮次 + 压缩调用）、缓存命中 vs. 未命中 vs. 缓存写入 vs. 输出 Token、美元花费、`cache_saved_usd` 以及 `cache_ttl` 状态。 |
| `/status` | — | `command.execute` (`status`) | 显示 `Thread` ID、`seq_id`、模型配置档、沙箱模式、冻结工具集摘要及服务端连接状态。 |
| `/doctor` | — | `doctor.check` | 运行跨平台运行时健康检查（Python、`git`、Windows Shell 优先级、`ripgrep`、沙箱后端）。 |
| `/remote-control` | `/rc`, `/teleport` | `remote.info` | 返回配对令牌、`127.0.0.1` / 隧道 URL、可直接粘贴的 `tobi attach` 命令以及二维码载荷。 |
| `/help` | — | *（客户端本地 + `command.list`）* | 将客户端本地 UI 命令与来自 `command.list` 的服务端注册命令合并显示。 |
| `/theme` | — | *（客户端本地）* | 更改 TUI 或 `Tobi Desktop` 视觉主题。 |
| `/vim` | — | *（客户端本地）* | 在客户端输入框中切换 Vim 编辑模式。 |
| `/exit` | `/quit` | *（客户端本地）* | 退出 CLI 或关闭客户端窗口；已持久化的 Thread 仍可通过 `/resume` 或 `tobi -r` 恢复。 |

---

## 4. Tobi 专属增强斜杠命令

这些命令将 Tobi 的 `CompactContextEngine`、`ArchiveStore` 与隔离 Git worktree 原语直接暴露给每一个客户端：

| 命令 | RPC 映射 | 描述 |
|---|---|---|
| `/pin <segment_id\|step_range>` | `context.pin` (`pinned: true`) | 将某个 `ContextSegment`（或步骤范围）标记为 `pinned`，使其无论上下文容量压力如何都保持未压缩状态。 |
| `/unpin <segment_id>` | `context.pin` (`pinned: false`) | 清除手动固定标记，使 `CompactContextEngine` 可以在后续压缩过程中纳入该分段。 |
| `/archive <step_id...>` | `archive.get` | 从 `~/.tobi/sessions/<id>/steps/step_<N>.txt` 读取并显示原始、未删节的命令输入、退出码与输出，且不会将其插入实时 LLM 提示词中。 |
| `/worktree [new\|list\|apply\|remove]` | `worktree.create` / `worktree.list` / `worktree.apply` / `worktree.remove` | 创建、列出、合并/应用或清理绑定到 `Thread` 会话的隔离 Git worktree，使并行任务绝不会在同一工作目录上发生冲突。 |
| `/automations [run <id>\|runs]` *（别名 `/auto`）* | `automation.list` / `automation.run.trigger` / `automation.run.list` | 列出已配置/仓库共享的自动化（及其信任状态）、触发隔离 worktree 运行，或查看 Review Inbox 运行记录。 |
| `/browser [open <url>\|status\|takeover\|resume\|clear]` | `browser.*` / `client.browser.*` | 检查活动 `BrowserSession`（`electron_webcontents` 或 `headless_cdp`）、导航到 `http`/`https` URL（受源站 `PendingApproval` 约束）、移交或恢复用户控制权（`takeover`/`resume`），或清除隔离的 `persist:tobi-browser` 存储（`browser.session.clear_data`）。 |
