# Tobi 自动化任务与后台守护进程规范

> **语言版本：** [English](../AUTOMATIONS.md) · 简体中文

本文档规范定义了 Tobi 的**自动化（Automations）**子系统（包括 `schedule`、`manual`、`file_watch`、`git_event`、HMAC 签名的 `webhook` 与 `plugin_event` 触发器、隔离的 Git worktree 执行环境、审阅收件箱（Review Inbox）、`.tobi/automations/*.toml` 信任固定（trust pinning）、预算护栏、插件 `[delivery].sinks` 以及跨平台操作系统后台守护进程 `tobi daemon`）。

相关文档：
- [ARCHITECTURE.md](ARCHITECTURE.md) — 系统拓扑、`tobi-core` 服务接缝、`CompactContextEngine` 与安全模型
- [PROTOCOL.md](PROTOCOL.md) — `tobi-app-server` JSON-RPC 2.0 传输协议、`Thread`/`Turn`/`Item` 模式及错误码
- [PLUGINS.md](PLUGINS.md) — 统一插件清单、`tobi-plugin-sdk`、`SandboxSession` 以及插件触发器/投递槽（sink）扩展
- [plugins/tutorials/automations.md](plugins/tutorials/automations.md) — 编写插件触发器（`@app.trigger`）与投递槽（`@app.sink`）
- [COMMANDS.md](COMMANDS.md) — `tobi automation` / `tobi daemon` CLI 子命令与 `/automations` 斜杠命令
- [README.zh-CN.md](../../README.zh-CN.md) — 项目概览与快速开始
- [AGENTS.md](../../AGENTS.md) — 硬性不变量与贡献者规范
- [LICENSE](../../LICENSE) / [NOTICE](../../NOTICE) — Apache-2.0 许可证与第三方声明

---

## 1. 设计原则与硬性不变量

Tobi **不会**构建一个独立且不透明的后台脚本运行器。相反，Automations 直接组合构筑在 Tobi 现有的微内核原语（`Thread`/`Turn`、`SessionStore`、`ArchiveStore`、`CompactContextEngine`、`CostModel`、`worktree.*` 与 `SandboxSession`）之上：

1. **每次运行都是一个真实的 `Thread`**：
   - 每次触发的自动化运行都会在 SQLite 中分配一个持久化的 `Thread`（`SessionStore`，并标记 `automation_id` 与 `run_id`）。
   - 运行会自动继承单调 `seq_id` 事件重放、`FoldedSegmentItem` 上下文压缩、`ArchiveStore` 步骤记录（`~/.tobi/sessions/<thread_id>/steps/step_<N>.txt`）、`TelemetryItem` 成本回执以及持久化的 `PendingApproval`。
   - 在 `Tobi Desktop` 中点击 **Open in conversation**（或运行 `tobi attach <thread_id>`）只需对该运行的 `Thread` 调用 `thread.attach`——即可将完整的执行上下文直接带入交互式会话中。
2. **变更性运行强制使用隔离 Worktree**：
   - 变更性自动化任务（`workspace-write` 或 `danger-full-access`）默认**必须**在隔离的 Git worktree（`auto/<automation_id>/<run_id>`）内执行（`worktree_isolation = "required"`），绝不静默修改用户当前检出的活动分支。
   - 产生文件变更的已完工变更性运行会在**审阅收件箱（Review Inbox）**中流转为 `needs_review`，用户可检视 diff 并显式点击 **Apply**（`worktree.apply`）、**Open in conversation**（`thread.attach`）或 **Discard**（`worktree.remove`）。
   - 只读自动化任务（`read-only`）在不修改文件的情况下检查目标工作区，并干净地结束为 `clean`（或 `done`）。
3. **零静默仓库自动执行（`.tobi/automations/*.toml` 信任固定）**：
   - `.tobi/automations/*.toml` 下的项目共享自动化模板/定义在被发现时默认处于**未受信任且禁用**状态。
   - 启用或运行仓库定义的自动化任务需要用户的显式审查，并在 SQLite（`automation_trust`）中进行 **SHA-256 内容哈希固定**。
   - 之后对该 `.toml` 文件的任何修改（例如通过 `git pull` 或切换分支）都会立即使信任失效，并以 `-32016 AUTOMATION_UNTRUSTED` 阻断执行，直到用户审查提示词/策略 diff 并重新授予信任。
4. **纯 RPC 与多客户端一致**：
   - 自动化定义、信任哈希、运行历史、diff 以及调度器状态仅保存在 `tobi-app-server`（`~/.tobi/state.sqlite` + `.tobi/automations/*.toml`）中——绝不保存在 `apps/desktop` 的 `localStorage` 中。
   - `Tobi Desktop`、`tobi` CLI 与 Remote-Control 客户端观察并控制完全相同的调度计划与审阅收件箱。
5. **冻结工具集与禁止任务中途切换沙盒**：
   - 每次运行在启动时冻结其 `ToolRegistry`、静态前缀（`AGENTS.md`、`.tobi/rules/`、记忆索引）以及 `SandboxSession`（`sandbox_backend` + `sandbox_policy`）。任务中途切换沙盒/容器将被拒绝（`-32006 SANDBOX_SWITCH_FORBIDDEN`）。

---

## 2. 自动化定义模式（`state.sqlite` 与 `.tobi/automations/*.toml`）

用户创建的个人自动化任务直接持久化在 SQLite（`automations` 表）中。项目共享的自动化任务使用相同的规范模式存放在 `.tobi/automations/<slug>.toml` 下。

### 2.1 规范 `.tobi/automations/*.toml` 示例

```toml
[automation]
id = "nightly-flake-hunter"
name = "Nightly Flake Hunter"
description = "Run the test suite overnight in an isolated worktree and propose minimal fixes for flaky tests."
icon = "bug_report"
prompt = """
Run the repository test suite, identify any flaky or failing tests, reproduce each failure,
and propose a minimal, well-tested patch without weakening existing assertions.
"""
tags = ["tests", "nightly"]

[trigger]
kind = "schedule"                 # "schedule" | "manual" | "file_watch" | "git_event" | "webhook" | "plugin_event"
cron = "0 2 * * 1-5"              # Standard 5-field cron (Mon-Fri 02:00)
timezone = "Asia/Shanghai"        # IANA timezone (via stdlib zoneinfo)
jitter_s = 30                     # Optional start jitter (0..300)
missed_run_policy = "run_once_on_wake"  # "skip" | "run_once_on_wake"

[execution]
model = "claude-sonnet-4-5"
provider = "anthropic"
profile = "midtier-fast"          # "frontier-cloud" | "midtier-fast" | "local-vllm"
billing_mode = "pay_as_you_go"    # "pay_as_you_go" | "subscription" | "self_hosted"
sandbox_backend = "local-os"      # Any registered SandboxBackend (local or remote cloud)
sandbox_policy = "workspace-write"
approval_policy = "on-request"
worktree_isolation = "required"   # "required" | "auto" | "none"
on_approval_required = "pause_and_notify"  # "pause_and_notify" | "deny_and_continue"
approval_timeout_s = 3600
bare = false

[guardrails]
max_cost_usd_per_run = 1.50
max_cost_usd_per_day = 5.00
max_tokens_per_run = 250000
max_turns = 25
timeout_s = 600
concurrency_policy = "skip_if_running"  # "skip_if_running" | "queue" | "cancel_previous"
cooldown_s = 60
dedup_key_template = "{{automation.id}}:{{trigger.tick}}"

[delivery]
desktop_notification = "on_review_or_error"  # "on_review_or_error" | "always" | "never"
# Plugin-contributed notification/action sinks ("<plugin_id>:<sink_id>" or sink entries):
sinks = []
```

### 2.2 字段参考与触发器可扩展性

| 节 / 字段 | 语义 |
|---|---|
| `[automation].id` | Slug 标识符（`[a-z0-9-]+`）；按 `(source, workspace_root, id)` 限定作用域。 |
| `[automation].name`, `description`, `icon`, `prompt`, `tags` | 展示元数据以及提交给 `Thread` 的初始 Turn 提示词。 |
| `[trigger].kind = "schedule"` | 5 字段 `cron`、IANA `timezone`、有界 `jitter_s` 以及 `missed_run_policy`（`"skip"` \| `"run_once_on_wake"`）。 |
| `[trigger].kind = "manual"` | 显式的用户或 CLI 调用（`automation.run.trigger`）。 |
| `[trigger].kind = "file_watch"` | 防抖动的工作区文件系统监听器（`globs`、`debounce_s`）。 |
| `[trigger].kind = "git_event"` | 防抖动的本地 Git ref/HEAD/status 事件触发器（`events`、`globs`、`debounce_s`）。 |
| `[trigger].kind = "webhook"` | 通过 HMAC-SHA256 验证的入站 HTTP `POST /automations/webhook/<automation_id>`（`secret_ref`、`hmac_header`）。 |
| `[trigger].kind = "plugin_event"` | 由插件贡献并通过 `ctx.host.emit_trigger(...)` 发出的触发事件（`plugin_id`、`event_type`、`filter`）。 |
| `[execution].sandbox_policy`, `approval_policy`, `sandbox_backend` | Codex 风格 3 层安全性 + 在运行启动时绑定的冻结 `SandboxSession`。 |
| `[execution].worktree_isolation` | `"required"`（变更性策略默认值；当仓库共享 `.toml` 为变更性时**强制要求**）、`"auto"`（若工作区为 Git 仓库且策略会变更则启用 worktree）、`"none"`（仅允许个人 `read-only` 或用户显式选择退出时使用）。 |
| `[execution].on_approval_required` | `"pause_and_notify"`（持久化 `PendingApproval`，通知客户端，并在 `approval_timeout_s` 后过期）或 `"deny_and_continue"`（自动拒绝高风险调用，并指示智能体改为提出补丁/报告）。 |
| `[guardrails].*` | 由内核强制执行的预算、轮次、超时、冷却、去重与重叠限制。 |
| `[delivery].desktop_notification` | 控制 OS/UI 通知发送策略（`"on_review_or_error"`、`"always"`、`"never"`）。 |
| `[delivery].sinks` | 由插件贡献的通知/动作投递槽（`tobi-plugin-sdk` 中的 `[[capabilities.sinks]]` / `@app.sink`），接收 `RunDeliveryPayload` 摘要。 |

### 2.3 仓库共享信任与 SHA-256 固定

当 `tobi-app-server` 扫描 `<workspace_root>/.tobi/automations/*.toml` 时：
1. 对每个发现的文件计算其规范的 SHA-256 摘要（`file_sha256`）。
2. `automation.list` 返回 `source = "repo"` 的条目，包含 `rel_path`、`sha256` 与 `trust_state`：
   - `"untrusted"`：从未被用户批准（`enabled` 强制为 `false`）。
   - `"stale"`：先前已信任，但磁盘上的 `file_sha256` 已发生变化（`enabled` 强制为 `false`，`automation.get` 中会包含与先前受信任快照的 diff）。
   - `"trusted"`：当前 `file_sha256` 与 SQLite 中的 `automation_trust` 匹配。
3. 调用 `automation.trust`（`{ workspace_root, id, sha256, granted_sandbox_policy }`）会在 `automation_trust` 中记录 `(workspace_root, rel_path, sha256, trusted_at, granted_policy)`。
4. `sandbox_policy != "read-only"` 的仓库共享自动化任务**绝不允许**接受 `worktree_isolation = "none"`，以保证仓库配置无法静默改写用户的活动工作树。

---

## 3. 运行生命周期、状态机与审阅收件箱

```mermaid
stateDiagram-v2
    [*] --> queued: "定时触发 / 手动触发"
    queued --> running: "已创建 Thread + SandboxSession + worktree"
    running --> awaiting_approval: "已持久化 PendingApproval"
    awaiting_approval --> running: "approval.resolve allow"
    awaiting_approval --> timed_out: "超出 approval_timeout_s"
    awaiting_approval --> cancelled: "automation.run.cancel"
    running --> needs_review: "完成且存在 worktree diff"
    running --> clean: "完成且零 diff"
    running --> budget_exceeded: "触及成本或 token 上限"
    running --> timed_out: "触及 timeout_s 或 max_turns"
    running --> failed: "运行框架或沙盒错误"
    running --> cancelled: "automation.run.cancel"
    needs_review --> applied: "automation.run.apply"
    needs_review --> discarded: "automation.run.discard"
```

### 3.1 审阅收件箱操作

处于 `needs_review` 状态的运行会保留其隔离 worktree（`worktree_id`、`worktree_path`、`branch`），并暴露通过该运行的 `SandboxSession` / `git.diff` 计算出的精确 diff 统计信息（`diff_files`、`diff_add`、`diff_del`）：

- **应用（`automation.run.apply`）**：委托给 `worktree.apply`（`mode: "merge" | "patch"`），可选地清理临时 worktree，并将运行状态流转为 `applied`。
- **在对话中打开（Open in Conversation）**：将任意客户端附着到 `run.thread_id`（`thread.attach`），使用户可以审阅 `FoldedSegmentItem`、检视 `archive.get` 步骤，或在同一 worktree 内发送后续轮次。
- **丢弃（`automation.run.discard`）**：委托给 `worktree.remove`（`force: true`），并将运行状态流转为 `discarded`。
- **批准 / 拒绝（`approval.resolve`）**：当运行处于 `awaiting_approval` 状态时，任意已连接的 Desktop、CLI 或 Remote-Control 客户端都可以幂等地解决已持久化的 `PendingApproval`。

### 3.2 SQLite 持久化（`~/.tobi/state.sqlite`）

`SessionStore` 与 `threads`/`turns`/`items` 并行持久化三张专用表：

| 表名 | 用途 |
|---|---|
| `automations` | 用户定义的自动化记录（`id`、`workspace_root`、`source`、`name`、`definition_json`、`enabled`、`next_run_at`、`last_run_at`、`daily_cost_usd`、`daily_cost_date`、`created_at`、`updated_at`）。 |
| `automation_trust` | `.tobi/automations/*.toml` 的 SHA-256 信任记录（`workspace_root`、`rel_path`、`automation_id`、`trusted_sha256`、`previous_definition_json`、`granted_policy`、`trusted_at`）。 |
| `automation_runs` | 持久化运行账本（`run_id`、`automation_id`、`thread_id`、`trigger_kind`、`dedup_key`、`status`、`worktree_id`、`worktree_path`、`diff_add`、`diff_del`、`cost_usd`、`pricing_source`、`total_tokens`、`started_at`、`finished_at`、`error_message`）。 |

---

## 4. 内置调度器与操作系统后台守护进程（`tobi daemon`）

进程内 `asyncio` 调度器与操作系统原生后台守护进程均在 **第 1 阶段（Phase 1）**交付，确保无论 `Tobi Desktop` 打开还是关闭，自动化任务都能可靠运行。

### 4.1 内置 `asyncio` 调度器（`tobi-app-server`）

1. **Cron 与时区求值**：使用 Python 标准库 `zoneinfo` 对标准 5 字段 cron 表达式求值（无第三方 GPL 调度器依赖），添加可选的有界 `jitter_s` 并在 SQLite 中持久化 `next_run_at`。
2. **休眠 / 唤醒错失运行追赶**：
   - 在服务器启动时以及周期性时钟漂移检查中（如果单调时钟与挂钟时间的差值表明操作系统曾休眠/冬眠），调度器会将 `now` 与持久化的 `next_run_at` 进行比较：
     - `missed_run_policy = "skip"`：将 `next_run_at` 推进到下一个未来 cron 刻度，而不触发过期的运行。
     - `missed_run_policy = "run_once_on_wake"`：将所有错失的刻度合并为**最多一次**追赶运行（受 `cooldown_s` 与 `concurrency_policy` 约束），并将 `next_run_at` 推进到下一个未来刻度——防止笔记本电脑唤醒后出现惊群效应。
3. **单主调度器锁**：
   - `~/.tobi/run/scheduler.lock` 下的独占 SQLite 租约 / 锁文件保证即使用户同时运行 `tobi serve` 和 CLI 调用，也只有主 `tobi-app-server` 领导者会触发定时运行。

### 4.2 操作系统原生后台守护进程（`tobi daemon`）

`tobi daemon` 管理一个每用户后台 `tobi-app-server` 实例（`tobi serve --daemon`），严格绑定到 `127.0.0.1` 并在 `~/.tobi/run/server.json` 中使用 `0600` 权限配对令牌——**无需任何管理员/root 权限**：

| 平台 | 每用户服务机制 | 运行时与 Windows 规则 |
|---|---|---|
| **Windows** | 每用户 Windows 任务计划程序任务（当前用户 SID 下的 `TobiAppServer`，`LogonTrigger` + 失败重启） | 通过 `tobi_harness.sandbox.subproc` 以 `CREATE_NO_WINDOW` 和 Windows Job Object 清理机制调用 `pythonw.exe -m tobi_cli serve --daemon`（或 `tobi.exe`）。**绝不**使用 `cmd.exe` 或 `powershell.exe`（5.1）。 |
| **macOS** | 每用户 `launchd` LaunchAgent（`~/Library/LaunchAgents/hq.tobi.app-server.plist`） | `RunAtLoad = true`，`KeepAlive = { SuccessfulExit = false }`，stdout/stderr 记录到 `~/.tobi/run/daemon.log`。 |
| **Linux** | 每用户 `systemd --user` 单元（`~/.config/systemd/user/tobi-app-server.service`） | `Restart=on-failure`，并通过 `tobi doctor` / `daemon.status` 提示可选的 `loginctl enable-linger` 引导信息。 |

### 4.3 `Tobi Desktop` <-> 守护进程附着

1. 当 `Tobi Desktop` 启动时，它会探测 `~/.tobi/run/server.json`（携带配对令牌访问 `/health`）。
2. 如果健康的 `tobi daemon`（或 `tobi serve`）已经在运行，Desktop 会**作为纯 RPC 客户端附着**，而不是再拉起一个重复的私有服务器。
3. 关闭 Desktop 窗口仅断开 UI 附着，而使 `tobi daemon` 与活跃的定时自动化任务不受干扰地继续运行。Desktop 在 **Automations** 与 **Settings** 中展示 `daemon.status`，让用户可以一键安装、启动或停止后台执行。

---

## 5. 无人值守安全性、预算护栏与初始模板

### 5.1 诚实的 `CostModel` 与预算强制执行

在自动化 `Thread` 的每次 `llm/after-response` 钩子之后，内核都会检查 `[guardrails]`：
- **当 `pricing_source != "estimated_ratio"` 时**：将累计运行成本与 `max_cost_usd_per_run` 比较，并将当日总和与 `max_cost_usd_per_day` 比较。
- **当 `pricing_source == "estimated_ratio"` 时**：为美元字段输出 `null`（遵守 `AGENTS.md` #10），并改用 `max_tokens_per_run` / `max_turns` 进行约束，而不是编造虚假的美元估算值。
- 超出任意上限时，通过完整进程树清理取消活跃轮次/子进程，并将运行标记为 `budget_exceeded`（对于 `timeout_s` / `max_turns` 则标记为 `timed_out`）。

### 5.2 并发控制、冷却与去重

- **`skip_if_running`** *（默认）*：若同一自动化任务已存在 `queued`、`running` 或 `awaiting_approval` 状态的运行，则忽略新触发。
- **`queue`**：将一次待处理运行入队（合并重复刻度），在当前活跃运行完成后立即启动。
- **`cancel_previous`**：在启动较新的触发前，先干净地取消当前活跃运行（`turn.cancel` + 进程树清理）。
- **`dedup_key_template` 与 `cooldown_s`**：防止相同的触发载荷或在 `cooldown_s` 窗口内的快速重复触发白白消耗配额。

### 5.3 服务端提供的初始模板（`automation.template.list`）

内置初始模板（例如 *Nightly Flake Hunter*、*Daily Dependency & Security Audit*、*PR First-Pass Review*、*Schema Docs Sync*）由 `tobi-app-server`（`automation.template.list`）提供，具备稳定的模板 ID 与 i18n 消息键，使 `Tobi Desktop`（`i18n.tsx`）、`tobi` CLI 与 Remote-Control 本地化并共享完全一致的初始模板目录。

---

## 6. `tobi-app-server` 自动化与守护进程 RPC 接口及错误码

所有请求/事件均遵循 [PROTOCOL.md](PROTOCOL.md) 的 JSON-RPC 2.0 信封格式以及 `Bearer` 配对令牌鉴权。

### 6.1 定义、信任与模板 RPC

| 方法 | 参数 | 返回值 / 行为 |
|---|---|---|
| `automation.list` | `{ workspace_root?, source?: "all" \| "user" \| "repo", enabled? }` | 列出用户 SQLite 自动化任务以及发现的 `.tobi/automations/*.toml` 条目（包含 `trust_state`、`sha256`、`next_run_at`、`last_run`）。 |
| `automation.get` | `{ automation_id, workspace_root? }` | 返回完整定义、信任记录、与先前受信任快照的 diff（若 `trust_state == "stale"`）以及近期运行摘要。 |
| `automation.create` | `{ workspace_root, name, prompt, trigger, execution?, guardrails?, delivery?, enabled? }` | 创建一个个人 SQLite 自动化任务并调度其初始 `next_run_at`。 |
| `automation.update` | `{ automation_id, ...fields }` | 更新个人自动化任务（仓库定义的 `.toml` 文件在 RPC 中为只读，需通过编辑工作区文件并重新信任来更新）。 |
| `automation.delete` | `{ automation_id }` | 删除个人自动化任务（除非显式清理，否则保留历史 `Thread`）。 |
| `automation.enable` / `automation.disable` | `{ automation_id }` | 启用或暂停调度；启用未受信任或哈希过期的仓库自动化任务将以 `-32016 AUTOMATION_UNTRUSTED` 失败。 |
| `automation.trust` | `{ workspace_root, automation_id, sha256, granted_sandbox_policy? }` | 在 `automation_trust` 中记录用户对某个 `.tobi/automations/*.toml` 内容哈希的批准（支持可选的立即启用）。 |
| `automation.template.list` | `{}` | 返回规范的初始模板（`template_id`、`i18n_key`、默认 `trigger`/`execution`/`guardrails`）。 |

### 6.2 运行与审阅收件箱 RPC

| 方法 | 参数 | 返回值 / 行为 |
|---|---|---|
| `automation.run.trigger` | `{ automation_id, workspace_root?, prompt_override?, dedup_key? }` | 执行信任、并发、冷却与每日预算检查；创建运行 `Thread` + 隔离 worktree（若需要）并启动 Turn 1。 |
| `automation.run.list` | `{ automation_id?, workspace_root?, status?, limit?, cursor? }` | 跨状态列出持久化的运行记录（`needs_review`、`awaiting_approval`、`running`、`clean`、`applied`、`discarded`、`failed`、`budget_exceeded`、`timed_out`、`cancelled`）。 |
| `automation.run.get` | `{ run_id }` | 返回运行元数据、绑定的 `thread_id`、worktree 信息、diff 统计、`CostBreakdown` 与近期条目。 |
| `automation.run.cancel` | `{ run_id }` | 取消活跃运行（`turn.cancel` + 完整进程树清理）并将其标记为 `cancelled`。 |
| `automation.run.apply` | `{ run_id, target_branch?, mode?: "merge" \| "patch", cleanup_worktree?: bool }` | 通过 `worktree.apply` 应用 `needs_review` 运行在隔离 worktree 中的变更，并将状态流转为 `applied`。 |
| `automation.run.discard` | `{ run_id }` | 通过 `worktree.remove` 移除该运行的临时 worktree，并将状态流转为 `discarded`。 |

### 6.3 守护进程生命周期 RPC 与服务端通知

| 方法 | 参数 | 返回值 / 行为 |
|---|---|---|
| `daemon.status` | `{}` | 返回 `{ installed, running, pid?, platform, service_name, server_url?, auto_start, scheduler_leader }`。 |
| `daemon.install` | `{ auto_start?: bool = true }` | 安装每用户 Windows 任务计划程序 / macOS `launchd` / Linux `systemd --user` 服务，并在请求时启动它。 |
| `daemon.uninstall` | `{}` | 停止并干净地移除每用户操作系统后台服务定义。 |
| `daemon.start` / `daemon.stop` | `{}` | 启动或优雅停止后台 `tobi-app-server` 守护进程。 |

服务端向客户端广播的通知（通过 WebSocket `/ws` 与 `stdio` 监听者投递）：
- `automation.updated`：在 create/update/delete/enable/disable/trust/repo-hash-change 时发出。
- `automation.run.started`：`{ run_id, automation_id, thread_id, trigger_kind, worktree_id? }`。
- `automation.run.updated`：`{ run_id, status, cost_usd?, pricing_source?, diff_add?, diff_del? }`。
- `automation.run.completed`：`{ run_id, automation_id, thread_id, status, needs_review }`。

### 6.4 自动化错误码（`-32015` .. `-32019`）

延续 [PROTOCOL.md](PROTOCOL.md) 中的 Tobi 标准 JSON-RPC 错误码范围：

| 错误码 | 名称 | 含义 |
|---|---|---|
| `-32015` | `AUTOMATION_NOT_FOUND` | 未知的 `automation_id`。 |
| `-32016` | `AUTOMATION_UNTRUSTED` | 尝试启用或触发未受信任或已修改（哈希过期）的 `.tobi/automations/*.toml` 自动化任务。 |
| `-32017` | `AUTOMATION_ALREADY_RUNNING` | 触发被 `concurrency_policy = "skip_if_running"` 或 `cooldown_s` 拒绝。 |
| `-32018` | `AUTOMATION_BUDGET_EXCEEDED` | 超出单次或每日成本/token/轮次护栏上限。 |
| `-32019` | `AUTOMATION_RUN_NOT_FOUND` | 未知的 `run_id`，或对 `apply` / `discard` / `cancel` 执行了无效的状态转换。 |

---

## 7. 已交付能力、一致性验证与桌面端对等性

Tobi 将完整的自动化、触发器、投递槽与守护进程技术栈作为一套统一架构交付于 `tobi-app-server`、`tobi` CLI、`Tobi Desktop` 与 `tobi-plugin-sdk` 之中：

- **核心调度器与持久化**：SQLite `automations` / `automation_trust` / `automation_runs` 表、单主锁（`~/.tobi/run/scheduler.lock`）、5 字段 `cron` + 标准库 `zoneinfo` + 休眠/唤醒合并追赶，以及 `.tobi/automations/*.toml` SHA-256 信任固定（哈希过期时返回 `-32016 AUTOMATION_UNTRUSTED`）。
- **触发器与入站钩子**：`schedule`、`manual`、防抖动的 `file_watch` 与 `git_event` 轮询器、经 HMAC-SHA256 校验的 `POST /automations/webhook/<automation_id>`，以及插件贡献的 `plugin_event` 触发器（`[[capabilities.triggers]]`，`ctx.host.emit_trigger(...)` -> `automation.trigger_event`）。
- **执行、护栏与审阅收件箱**：对变更性策略强制使用隔离 Git worktree（`auto/<automation_id>/<run_id>`）、诚实的 `CostModel` 强制执行（`max_cost_usd_per_run`/day，当 `pricing_source == "estimated_ratio"` 时回退至 `max_tokens_per_run`）、并发/冷却/去重保护、审阅收件箱（`apply` / `discard` / `thread.attach`）以及 `[delivery].sinks` 扇出（`[[capabilities.sinks]]` -> `RunDeliveryPayload`）。
- **OS 守护进程与纯 RPC 桌面端**：跨 Windows 任务计划程序（通过 `tobi_harness.sandbox.subproc` 启用 `CREATE_NO_WINDOW`）、macOS `launchd` 与 Linux `systemd --user` 的每用户 `tobi daemon`；`Tobi Desktop`（`AutomationsView.tsx`）通过 `~/.tobi/run/server.json` 干净附着，具备 100% `en`/`zh` `i18n.tsx` 对等性且零 `localStorage` 状态。
- **黄金一致性参考实现**：[`plugins/golden-v1/golden-automation-hook/`](../../plugins/golden-v1/golden-automation-hook/) 在 `test_golden_conformance.py` 中端到端演练了插件触发器（`@app.trigger("golden.ci_failed")`）与投递槽（`@app.sink("golden-notify")`）。
