# 路线 B：已经用过 Harness 类产品？Tobi 快速迁移指南

> **适用读者：** 你已经日常使用过 **Claude Code**、**Codex (CLI / Desktop)**、**OpenCode**、**Cursor / Windsurf Agent** 等产品，不需要科普什么是 Agent 循环或工具调用，只想用 **3 分钟**建立概念映射、避开跨工具习惯差异，并立刻用上 Tobi 独有的能力。  
> **如果是首次接触这类工具：** 建议先看更循序渐进的 **[路线 A：新手入门指南 →](beginners.md)**

---

## 1. 1 分钟概念与工作流对照表

| 你熟悉的 Harness 能力 | 在其他产品里常见的做法 | 在 Tobi 中的对应方案与关键增强 |
|---|---|---|
| **仓库规范 / 记忆文件** | `CLAUDE.md` / `.cursorrules` | **`AGENTS.md` + `.tobi/rules/` + `/init`**。静态前缀仅在新建 `Thread` 时加载；会话中用 `/memory` 修改只落盘，不破坏当前线程 KV Cache。 |
| **上下文压缩** | 到达窗口上限后截断或原地改写历史 | **`CompactContextEngine` + `ArchiveStore`**。`/compact [指导语]` 单调推进 `horizon_step`，原文无损归档至 `~/.tobi/sessions/<id>/steps/step_<N>.txt`，可随时点开折叠芯片或用 `/archive` 查原输出；支持 `/pin` 钉住关键段。 |
| **不污染主线的快问** | 新开一个窗口再问一遍 | **`/btw <问题>`（或右侧「旁路提问」标签页）**。直接复用当前线程已预热好的 KV 前缀做只读旁路推理（`tool_choice="none"`），零写入主账本。 |
| **改坏了撤回** | 手动 `git checkout` 或粗粒度回滚 | **`/rewind [turn_id]`（或 Review 面板 `turn.rollback`）**。每轮前自动捕获轻量 Git tree/ref 检查点，确定性回滚工作区。 |
| **多任务并行开发** | 手动复制多份仓库目录 | **`/worktree [new\|list\|apply\|remove]` + `/fork`**。`/fork` 继承已预热 KV 前缀分叉思路，`/worktree` 隔离文件系统互不踩脚。 |
| **权限与沙箱分级** | `ask / auto-edit / full-auto` | **3 档安全模型**（`只读 / 询问`、`沙箱自动`、`完全访问`）+ **诚实 `sandbox_enforcement` 检测** + `local-os` / `docker` 后端切换。 |
| **MCP 与插件重载** | 改了配置随时动态塞进当前对话 | **线程内工具集冻结（Frozen Toolset）**。区分 **`/reload`**（热刷 UI/主题/命令，零 KV 惩罚）与 **`/reload --apply`**（就地分叉延续线程并重新冻结新工具）。 |
| **Headless / CI 调用** | `claude -p --output-format stream-json` | **`tobi -p "<prompt>" --output-format <text\|json\|stream-json> --bare`**，支持标准输入管道。 |
| **外部 IDE 接入** | 各自独立的 IDE 插件协议 | **`tobi acp`**（Agent Client Protocol over `stdio`），直接让 Zed / JetBrains / Neovim 复用同一套 `tobi-harness` 微内核。 |
| **CLI 与桌面端协同** | 两个客户端各管各的会话 | **`tobi-app-server`（Loopback HTTP + WebSocket）**。Desktop 与 `tobi` CLI / 原生 C++ TUI / `tobi attach` 共享同一连接与单调 `seq_id` 事件流，审批全端镜像、先点先生效。 |

---

## 2. 最值得先知道的 6 个“Tobi 式设计”

很多老玩家刚上手 Tobi 时，会发现有几个地方和别的 Agent 不太一样——**它们几乎都是为了守住 KV-Cache 命中率、可逆性与安全诚实度而刻意设计的。**

### ① 为什么改了 MCP / 插件 / Memory 不会立刻在当前对话里生效？—— KV 前缀稳定与冻结工具集

在云端大模型上，把一段正在进行的长对话中途修改 System Prompt 或增删 Tool Schema，会导致整段 Prompt KV Cache 失效，首字延迟和成本同时飙升。因此 Tobi 把两条规则设为硬不变量：

- **Static Prefix Only at Start**：`AGENTS.md`、`.tobi/rules/`、记忆索引只在新建 `Thread` 时注入。会话中执行 `/memory` 修改规则只会写到磁盘，下一个线程（或 `/clear`）生效。
- **Frozen Toolset per Thread**：单个 `Thread` 生命周期内工具 schema 冻结不变。新增 MCP 或插件后，你可以按场景二选一：
  - 敲 **`/reload`**：热重载插件 UI、主题、斜杠命令，**完全零 KV-Cache 惩罚**；
  - 敲 **`/reload --apply`**：由 `thread.reload` 就地分叉出一个**无缝延续线程**——保留完整历史、已折叠状态和绑定的 `SandboxSession`，只在新线程里重新冻结工具列表；如果当前模型缓存 TTL 已过期，连切换本身也是零额外缓存惩罚（`kv_penalty_free = true`）。

### ② 可逆上下文管理：把“压缩”做成无损折叠，而不是永久删除

与其等上下文爆了被迫一刀切丢失报错堆栈，Tobi 的 `CompactContextEngine` 提供一整套细粒度控制：

- **带指令压缩**：`/compact 只保留与支付状态机重构相关的决策与测试结果`
- **保留原始输出**：所有被折叠出去的工具调用与命令行原始输出都落盘到 `~/.tobi/sessions/<id>/steps/step_<N>.txt`，**永远不真正丢失**。需要核对某条报错细节时，直接点对话里的 `[Folded: ...]` 芯片或输入 `/archive 12 13` 调阅（`archive.get`）而不把几万 token 重新塞回 LLM 上下文。
- **钉住与观察 TTL**：关键架构结论用 `/pin <id>` 钉住防止被折叠（`/unpin <id>` 解除）；输入 `/context` 可实时查看 `horizon_step`、KV 命中率以及云端 `cache_ttl` 倒计时——等 TTL 刚过期再折叠往往更划算。
- **智能错误段生命周期**：含错误的步骤留在最近窗口（`keep_recent_turns`）内时保持可见方便模型自愈，超出窗口后自动整洁折叠。

### ③ 诚实的沙箱隔离级别与费用遥测（绝不“假绿”和“编数字”）

- **沙箱隔离诚实标示（`sandbox_enforcement`）**：
  - 后端会如实报告 `isolation_level`：`os_enforced`、`process_job_only` 或 `none`。
  - 例如在没有开启容器的 Windows 本机上，`local-os` 实际运行的是受限进程/Job Object 与审批拦截，UI 会诚实显示 **「进程约束 + 审批拦截」**（而不是全绿的“OS 沙箱”）。
  - 本机装有 Docker 时，可在 **设置 › 通用 › 沙箱后端与命令权限** 切换为 **`Docker 容器`（`docker`）**，并细粒度配置镜像、是否允许联网、内存/CPU/进程数限额。
- **诚实计费（5 级 `PricingResolver`）**：
  - `TelemetryItem` 明确标出价格来源：`user_override` → `gateway_live` → `remote_cache` → `bundled` → `estimated_ratio`。当退回到 `estimated_ratio` 时，USD 金额严格置为 `null`（UI 显示 `n/a`），不靠猜数汇报账单。
- **工具状态与流式体验对齐**：
  - 中途取消或异常终止的 `tool_call` 会严格渲染为 `cancelled`（琥珀色）或 `failed`（红色），不再统统标成绿色完成；`shell` 工具采用并发增量流式输出，支持实时滚动查看。

### ④ 一套后端，多端同步 + 原生 TUI + `tobi acp`

- **共享服务发现**：`tobi serve`（或首个客户端自动拉起）监听 `127.0.0.1` 并写入 `~/.tobi/run/server.json`（带 pairing token）。打开 `/remote-control`（或 `tobi rc`）即可拿到连接 URL、token 与一键粘贴命令。
- **C++20 原生 TUI 与传统 Python TUI**：CLI 除了默认 Python Textual 界面，还内置可插拔原生二进制前端：`tobi --tui-frontend native`（或 `auto`）。想脱离共享服务做独立压测或隔离运行，加 `--isolated` 或 `--bare`。
- **外部 IDE 通过 ACP 接入**：在 Zed 等支持 ACP 的编辑器中添加如下配置即可共用 Tobi 内核与全部服务端斜杠命令：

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

### ⑤ 不想手改 `config.toml`？全部运行时参数已在 Settings 面板接通

Tobi 的配置落地在 `~/.tobi/config.toml`（以及项目级 `.tobi/config.toml`），但 **Desktop 的 Settings 面板已将核心 TOML 配置段全部做成可视化卡片**（走 `config.get` / `config.set`），你不需要手动打开任何 `.toml` 文件：

| Settings 位置 | 对应 `config.toml` 配置段 | 可直接在界面调的参数 |
|---|---|---|
| **通用 › 沙箱后端与命令权限** | `[permissions]`、`[sandbox.env]`、`[sandbox.docker]` | `local-os` / `docker` 切换 + 隔离徽章；`allow` / `ask` / `deny` 命令模式列表；环境变量白/黑名单；Docker 镜像、联网开关、内存/CPU/PIDs 限额 |
| **模型 › 供应商管理** | `[providers.*]` + 系统凭据库 | 多供应商协议（OpenAI Responses / Chat Completions、Anthropic Messages、Google Gemini 等）、缓存 TTL/阈值、真实 `credential_backend` 加密徽章（DPAPI / Keychain / Secret Service / 0600） |
| **上下文与记忆 › 智能体循环与上下文压缩** | `[agent]`、`[agent.subagents]`、`[compaction]` | `max_steps`、`max_tokens`、`temperature`、死循环重复调用预警与熔断阈值；子代理步数/超时；压缩触发比例、保留最近轮数、总预算 |
| **终端 Shell › 工具与代码搜索限制** | `[shell]`、`[tools]`、`[tools.search]` | 首选 Shell（Git Bash / `pwsh` / WSL2 / `zsh` / `fish`，Windows 黑名单禁用 `powershell.exe` 5.1 与 `cmd.exe`）；`read_max_lines`、命令默认超时、**编辑前必须先读取文件**开关；额外跳过目录与最大匹配数 |
| **高级 › 网络重试、离线计费与导出脱敏** | `[retry]`、`[pricing]`、`[trace]` | 最大重试次数与退避秒数；`[pricing].offline` 内网离线费率开关；Trace 导出自定义正则脱敏规则与敏感环境变量名单 |

> [!TIP]
> 在命令面板（`Ctrl+K`）或对话里输入 `/config [key=val]` 也能快速读写配置项；所有非 UI 斜杠命令（除 `/help` `/copy` `/theme` `/vim` `/exit` 外）全部托管在 `tobi-app-server` 服务端，CLI 与 Desktop 行为 100% 一致。

### ⑥ 后台自动化 Worktree 收件箱 & 安全隔离浏览器

- **Automations + `tobi daemon`**：用 `tobi daemon install` 安装系统后台服务（Windows Task Scheduler / macOS `launchd` / Linux `systemd --user`）后，即使关掉 Desktop，定时/文件监听/Git 事件/Webhook 自动化依然会在后台跑成真实 `Thread`；涉及文件变更的自动化默认在**独立 Git Worktree** 中运行，完成后落入 Review Inbox 等你审阅再合并。仓库内共享的 `.tobi/automations/*.toml` 在显式 SHA-256 信任锁定前默认保持禁用，防止恶意仓库提权。
- **双端隔离浏览器（`BrowserSession`）**：Desktop 使用独立分区 `persist:tobi-browser` 的内嵌视图，CLI/CI 使用纯 Python 无头 Edge/Chrome CDP；严格执行域名级授权弹窗，遇到登录、CAPTCHA 或支付时自动通过 `takeover` 交回人类亲手接管，不搞黑盒绕过。

---

## 3. 进阶实战工作流（直接抄作业）

### 场景 1：同时改两个互不相关的需求而不互相污染

```text
# 1. 在当前会话敲斜杠命令新建隔离工作树，或启动 CLI 时加 --worktree
/worktree new feature/auth-refactor

# 2. 如果想基于当前已经热好上下文的会话继续分叉尝试方案 B
/fork experiment-b
```

在 Desktop 右侧 **审查（Review）** 或终端 `/worktree apply` / `remove` 决定保留哪一版即可。

### 场景 2：脚本 / CI 流水线无头调用

```bash
# 跳过插件/MCP/AGENTS.md 自动加载（--bare），管道送入变更并输出结构化 JSON
git diff main | tobi -p "按阻塞项/风险/建议三类审查这份 diff" --output-format json --bare

# 需要流式事件用于上层编排：
tobi -p "运行测试并总结失败原因" --output-format stream-json --sandbox read-only
```

### 场景 3：排查奇怪的 Agent 行为 —— 黑匣子 `trace.export`

当某次长会话出现上下文意外折叠、工具耗时异常或 KV 命中率骤降时：
- 在 **Tobi Desktop** 点击顶部遥测区域打开 **Telemetry 抽屉**，底部直接点 **导出诊断 Trace › JSON / Markdown**；
- 导出的报告会自动依据 `[trace]` 规则脱敏密钥与敏感环境变量，完整保留工具耗时、折叠段与 KV-Cache 命中统计。

### 场景 4：管理 MCP、市场与自行扩展

```bash
tobi mcp list / add / status         # MCP 服务管理（新线程生效）
tobi marketplace sync && tobi marketplace search <关键词>
tobi plugin init                     # 生成脚手架；~95% 能力跑在隔离 tobi-plugin-host
```

想给团队定制专属 `@` 提及源、主题、工具卡或云沙箱后端？请继续看 **[Tobi 插件开发中文指南 →](../plugins/index.md)**（里面还有与 Cordis 微内核模型的详细对比）。

---

**继续查看：**
- **[一页速查卡（快捷键 / 命令 / Settings / CLI 参数）→](cheatsheet.md)**
- **[Tobi CLI & 斜杠命令完整参考 →](../../COMMANDS.md)**
