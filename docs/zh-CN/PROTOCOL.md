# `tobi-app-server` JSON-RPC 2.0 协议规范

> **语言版本：** [English](../PROTOCOL.md) · 简体中文

本文档规定了由 `tobi-app-server`（`packages/tobi-harness`）向所有 Tobi 客户端暴露的双向 **JSON-RPC 2.0** 线协议：
- `apps/desktop`（**Tobi Desktop**，Electron + React）
- `packages/tobi-cli`（`tobi` CLI 及无头基准测试运行器）
- 通过 SSH、Tailscale 或加密隧道连接的远程控制 / Web 客户端

相关文档：
- [ARCHITECTURE.md](ARCHITECTURE.md) — 系统拓扑、`tobi-core` 服务边界、`CompactContextEngine` 与安全模型
- [PLUGINS.md](PLUGINS.md) — 统一插件清单、`tobi-plugin-sdk`、`tobi-plugin-host`、`SandboxSession`、前端 UI 及 Git 托管市场规范
- [AUTOMATIONS.md](AUTOMATIONS.md) — 定时与手动自动化、审阅收件箱（Review Inbox）、仓库信任固定（trust pinning）及操作系统后台守护进程规范
- [BROWSER.md](BROWSER.md) — 内嵌 Electron `WebContentsView` + 纯 Python 无头 CDP 浏览器自动化、反向客户端 RPC 与源安全
- [COMMANDS.md](COMMANDS.md) — 通用命令注册表、CLI 标志及兼容 Claude Code 的斜杠命令
- [../../README.zh-CN.md](../../README.zh-CN.md) — 项目概览
- [../../AGENTS.md](../../AGENTS.md) — 硬性不变量（纯 RPC 桌面端、冻结工具集、KV 前缀稳定性）
- [../../LICENSE](../../LICENSE) / [../../NOTICE](../../NOTICE) — Apache-2.0 许可证与第三方声明

---

## 1. 设计目标与架构不变量

1. **纯 RPC 客户端（Pure-RPC Clients）**：每个客户端——包括运行在同一台本地机器上的 `Tobi Desktop`——都严格作为 JSON-RPC 2.0 客户端运行。**客户端绝不能通过 Node `fs` 或本地子进程直接读取工作区文件、执行 `git` 或检查 `~/.tobi/sessions/<id>/steps/`。**
2. **双向服务端/客户端请求**：客户端到服务端的 RPC（例如 `turn.start`、`fs.read`）以及服务端到客户端的通知/反向请求（例如 `item.delta`、`approval.requested`）均使用标准 JSON-RPC 2.0 信封格式。
3. **持久化重放与多客户端一致性**：`Thread` 上的每一个状态变更事件在广播前都会被分配一个严格单调递增的 `seq_id` 并持久化到 SQLite（`SessionStore`）中，从而支持无损的 `since_seq` 断线重连重放与多客户端并发附加（`thread.attach`）。

---

## 2. 传输方式与安全性

### 2.1 `stdio` JSONL（无头 CLI / CI / 隔离回退模式）
- 每条 JSON-RPC 2.0 消息在 `stdin`/`stdout` 上编码为以 `\n`（LF）结尾的单行 UTF-8 JSON 对象；诊断日志严格输出到 `stderr`。
- 适用于单客户端无头调用（`tobi -p`、`tobi run --stdio-rpc`）、CI 运行器、自动化基准测试、显式 `--isolated` / `--stdio` 启动，以及无法连接本地共享服务器时的自动回退。
- 传输安全性依赖操作系统的父进程隔离；`stdio` 模式下不需要配对令牌（pairing token）。

### 2.2 `HTTP + WebSocket`（交互式 TUI、桌面端与远程控制）
- **默认绑定地址**：`127.0.0.1:<port>`（仅限环回地址）。除非显式配置了 TLS/隧道认证，否则 `tobi-app-server` 拒绝绑定到 `0.0.0.0`。
- **共享服务器自动发现（`~/.tobi/run/server.json`）**：启动时，`tobi-app-server` 会以 `0600` 权限将其环回 URL、端口、PID 和高熵配对令牌写入 `~/.tobi/run/server.json`。交互式 **`tobi` TUI**（Python 与原生 C++）和 **`Tobi Desktop`** 会探测 `~/.tobi/run/server.json`（`GET /health`）——若无运行中的实例则按需在后台拉起共享 `tobi-app-server`——并通过 `/ws` 连接，使多个本地客户端能够无缝共享线程并同步镜像实时消息与审批请求。
- **认证请求头与配对**：
  - HTTP 端点（`/rpc`、以及除未认证环回存活探测外的 `/health`）要求在 RPC 调用时携带 `Authorization: Bearer <pairing_token>`。
  - WebSocket 端点（`/ws`）在升级握手阶段通过 `Authorization: Bearer <pairing_token>` 请求头进行认证（对于无法设置 WS 请求头的浏览器客户端，需在 5 秒内发送首帧 `session.authenticate` RPC 认证，之后才接受其他方法）。
- **远程控制（SSH / Tailscale / 隧道）**：
  - 远程客户端通过 `ssh -L`、Tailscale Serve/VPN 或已认证的反向隧道连接到同一端口转发的 `127.0.0.1:<port>` 服务器，并出示配对令牌。
  - 由于工作区检查（`fs.*`、`git.*`、`archive.get`）和审批（`approval.resolve`）100% 由 RPC 驱动，远程控制客户端具备与 `Tobi Desktop` 完全一致的功能对等性。

---

## 3. 核心原语与事件排序

### 3.1 `Thread`、`Turn` 与 `Item` 层级结构

| 原语 | 描述 |
|---|---|
| **`Thread`** | 长生命周期的对话与工作区会话（`thread_id`、`workspace_root`、`sandbox_backend`、`sandbox_policy`、`approval_policy`、`model_profile`、`frozen_toolset_digest`、`horizon_step`、`pending_approvals`）。 |
| **`Turn`** | 从单次用户意图发起直至完成或取消的执行轮次（`turn_id`、`thread_id`、`status`：`"running" \| "completed" \| "cancelled" \| "failed"`、`checkpoint_ref`）。 |
| **`Item`** | `Turn` 内部带类型的输出或状态单元（`item_id`、`turn_id`、`kind`、`status`：`"started" \| "delta" \| "completed"`）。 |

支持的 `Item.kind` 取值包括：
- `assistant_message`（流式传输的助手文本 / 推理内容；`item.completed` 携带 `is_final: bool`，用于区分工具调用或自动续写前的中间进度播报与本轮真正的最终回复）
- `tool_call`（工具名称、结构化参数、stdout/stderr/result、退出状态）
- `folded_segment`（`FoldedSegmentItem` — 压缩后的上下文摘要与归档指针）
- `telemetry`（`TelemetryItem` — 实时 KV 命中率、token 计数、费用/节省金额、TTL 状态）
- `plugin_ui`（`PluginUiItem` — 声明式 `PluginUiTree` 或沙盒化 `iframe` 插件卡片）
- `approval_request`（`PendingApproval` 生命周期的镜像）
- `error`（结构化的 harness 或模型提供商错误）

### 3.2 `Item` 生命周期（`started` -> `delta` -> `completed`）

每个 `Item` 都遵循三阶段流式状态机，并以 JSON-RPC 通知的形式广播：

1. **`item.started`**：分配 `item_id` 并附带初始元数据（`kind`、`turn_id`、初始字段）。
2. **`item.delta`**：追加增量数据块（`text_delta`、`stdout_delta`、`patch_delta` 或更新后的遥测计数器）。
3. **`item.completed`**：将 Item 标记为终态并携带其规范的最终载荷（客户端可以用权威的 completed 快照替换 delta 缓冲区，或追加最终字段）。

### 3.3 单调 `seq_id`、SQLite 持久化与 `since_seq` 重放

- 每个 `Thread` 拥有独立的、无间隙、严格递增的 64 位整数 `seq_id`（`1, 2, 3, ...`），与序列化后的事件载荷一同原子持久化在 SQLite（`SessionStore`）中。
- **多客户端并发 `thread.attach`**：
  - 多个客户端（例如 `Tobi Desktop` + 交互式 `tobi` TUI + 远程控制 WebSocket）可通过 `thread.attach` 同时附加到同一个 `thread_id`。
  - 请求参数：
    ```json
    {
      "jsonrpc": "2.0",
      "id": 10,
      "method": "thread.attach",
      "params": {
        "thread_id": "thr_01J...",
        "since_seq": 142
      }
    }
    ```
  - **重放 + 实时交接（Replay + Live Handoff）**：
    1. 服务端返回当前 `Thread` 快照（包括 `head_seq`、活跃 `Turn`、冻结的 `sandbox_policy`/`approval_policy` 以及任何活跃的 `pending_approvals`）。
    2. 服务端按升序流式推送所有 `seq_id > since_seq` 的已持久化事件（`replay: true`），随后无缝将 WebSocket/客户端订阅切换至实时广播（`seq_id > head_seq`），确保零遗漏、零重复事件。
    3. 省略 `since_seq`（或传 `null`）将仅接收当前快照加实时事件；传入 `0` 则从线程开头完整重放。

通知信封示例：

```json
{
  "jsonrpc": "2.0",
  "method": "thread.event",
  "params": {
    "thread_id": "thr_01J...",
    "seq_id": 143,
    "replay": false,
    "timestamp": "2026-12-10T17:30:00Z",
    "event": "item.delta",
    "payload": {
      "turn_id": "turn_04",
      "item_id": "itm_29",
      "kind": "assistant_message",
      "delta": { "text": "Updating the Tobi cost model..." }
    }
  }
}
```

---

## 4. 反向请求与 `PendingApproval`

当 `tools/pre-execute` 触发 `ApprovalPolicy`（`always-ask`，或针对沙盒外/破坏性/网络操作的 `on-request`）时，当前 Turn 会干净地暂停并等待用户授权。

### 4.1 持久化 `PendingApproval` 模型
`tobi-app-server` 不会将审批提示绑定在会在断线或多客户端附加时失效的单个瞬态套接字请求上，而是在 SQLite 的 `Thread` 状态中持久化一个 **`PendingApproval` 对象**：

```json
{
  "approval_id": "apr_01J...",
  "thread_id": "thr_01J...",
  "turn_id": "turn_04",
  "step": 18,
  "tool_name": "shell",
  "reason": "Command writes outside workspace or invokes network",
  "command_preview": "pip install httpx",
  "affected_paths": [],
  "status": "pending",
  "created_at": "2026-12-10T17:31:00Z",
  "resolved_at": null,
  "resolved_by_client_id": null,
  "decision": null
}
```

- 创建时，服务端向**所有**当前已附加的客户端广播一条反向通知/请求（`approval.requested`，携带其单调 `seq_id`），并在后续每一次 `thread.attach` 快照中包含所有未处理的 `pending_approvals`。

### 4.2 先写先胜的幂等 `approval.resolve`

任何已附加的客户端均可裁决一个 `PendingApproval`：

```json
{
  "jsonrpc": "2.0",
  "id": 44,
  "method": "approval.resolve",
  "params": {
    "thread_id": "thr_01J...",
    "approval_id": "apr_01J...",
    "decision": "allow_once",
    "client_id": "desktop-main-window"
  }
}
```

- 允许的 `decision` 取值：`"allow_once" | "allow_thread" | "deny"`。
- **SQLite 原子 CAS（`WHERE status = 'pending'`）**：
  - **首个**写入者将 `status` 从 `"pending"` 转换至 `"resolved"`，并恢复（或拒绝）暂停中的 Turn。
  - 针对同一 `approval_id` 的后续或并发竞态 `approval.resolve` 调用具有**幂等性 / 非破坏性**：它们会返回 `{ "accepted": false, "already_resolved": true, "decision": "<winning_decision>" }`，而不会重复触发工具执行。
- **广播关闭弹窗**：一旦裁决完成，`tobi-app-server` 会立即向**所有**已附加的客户端广播（按 `seq_id` 排序的）`approval.resolved`，使所有桌面窗口、CLI 和远程控制会话同步关闭审批弹窗。

### 4.3 交互式用户提问（`question.requested` / `question.resolve`）

当模型在交互式 `Thread` 中调用 `ask_user_question` 时，微内核会挂起该工具调用、在线程快照上记录 `pending_question`，并广播携带结构化问题（`id`、可选 `header`、`question`、`options[{ label, description? }]`、`multi_select`、`allow_other`）的 `question.requested` 事件。

任意已附加的客户端均可通过 `question.resolve`（`{ thread_id, question_id, answers?, cancelled?, client_id? }`）提交答案或跳过。首个写入者先写先胜（`accepted: true`）并向所有客户端广播 `question.resolved`；非交互式或无人值守会话（`non_interactive=true`、自动化运行或子代理线程）会立即返回 `non_interactive_session` 而不会无限等待人工响应。

### 4.4 零知识插件密钥表单（`plugin.secret_prompt.requested` / `plugin.secret_prompt.resolve`）

当模型在交互式 `Thread` 中调用 `plugin(action="request_secrets", plugin_id=...)` 时，微内核会严格按已安装插件清单中的 `[secrets]` 白名单校验字段，在线程快照上记录 `pending_secret_prompt`，并广播携带字段元数据（`key`、`title`、`description`、`required`、`configured`）的 `plugin.secret_prompt.requested` 事件。

客户端通过 `plugin.secret_prompt.resolve`（`{ thread_id, prompt_id, plugin_id?, secrets?, cancelled?, reload_plugin?, client_id? }`）提交密钥或取消。微内核将白名单内非空密钥直接写入 `SecretStore`，仅广播**脱敏状态**（`updated_keys`、`configured_keys`、`missing_required_keys`、`reloaded`）的 `plugin.secret_prompt.resolved` 事件，并仅向模型返回脱敏回执——密钥明文绝不进入模型上下文、事件流、账本或 `ArchiveStore`。

---

## 5. 一等上下文压缩与遥测项

### 5.1 `FoldedSegmentItem`

当 `CompactContextEngine` 提交 `CompactionPlan` 或分段（segment）的 `pinned` 状态发生变化时发出。

```json
{
  "item_id": "itm_fold_03",
  "turn_id": "turn_07",
  "kind": "folded_segment",
  "status": "completed",
  "segment": {
    "segment_id": "seg_02",
    "goal": "Diagnose failing Windows Job Object cleanup test",
    "status": "done",
    "folded": true,
    "summary": "Identified missing JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE flag in launcher.py:84; verified fix passes pytest.",
    "start_step": 5,
    "end_step": 11,
    "archived_steps": [5, 6, 7, 8, 9, 10, 11],
    "pinned": false,
    "raw_tokens": 14820,
    "summary_tokens": 215
  }
}
```

- **点击展开**：当用户在 `Tobi Desktop` 中点击 `FoldedSegmentItem` 胶囊标签时，UI 会发起携带 `{ "thread_id": "...", "step_ids": [5, 6, 7, 8, 9, 10, 11] }` 的 `archive.get` 请求，从 `~/.tobi/sessions/<id>/steps/step_<N>.txt` 流式读取精确的原始输出。
- **用户上下文控制**（直接馈入 `GoalSignalProvider`）：
  - `context.pin`：固定或取消固定某个 `segment_id`（或 `start_step..end_step`）。
    ```json
    { "thread_id": "thr_01J...", "segment_id": "seg_02", "pinned": true }
    ```
    已固定的分段会在未来的 `CompactionPlan` 评估中逐字保留。
  - `context.fold`：显式触发手动压缩（`force=true`，可选附带用于指导摘要生成的 `instructions`）或固定某个分段。
    ```json
    { "thread_id": "thr_01J...", "segment_id": "seg_04", "action": "fold", "instructions": "Preserve failing test output" }
    ```

### 5.2 `TelemetryItem`

在每次 `llm/after-response` 钩子之后（包括压缩摘要调用，以确保完整的 token 核算）以及定期或 TTL 状态转换时发出：

```json
{
  "item_id": "itm_tel_18",
  "turn_id": "turn_07",
  "kind": "telemetry",
  "status": "completed",
  "telemetry": {
    "source": "main",
    "model": "claude-sonnet-4-5",
    "profile": "frontier-cloud",
    "prompt_tokens": 42100,
    "cached_tokens": 36800,
    "uncached_tokens": 5300,
    "cache_write_tokens": 0,
    "output_tokens": 640,
    "kv_hit_rate": 0.874,
    "horizon_step": 11,
    "est_active_tokens": 42100,
    "context_budget": 200000,
    "cost": {
      "pricing_source": "remote_cache",
      "billing_mode": "pay_as_you_go",
      "turn_cost_usd": 0.0365,
      "session_cost_usd": 0.4120,
      "cache_saved_usd": 0.1890,
      "long_context_cliff": {
        "threshold": 200000,
        "multiplier": 2.0,
        "tokens_to_cliff": 157900
      }
    },
    "cache_ttl": {
      "cache_ttl_s": 300.0,
      "seconds_remaining": 241.5,
      "ttl_expired": false
    },
    "compaction_totals": {
      "compaction_calls": 2,
      "compaction_prompt_tokens": 18400,
      "compaction_cached_tokens": 17100,
      "compaction_completion_tokens": 690
    }
  }
}
```

- 当 `cache_ttl.ttl_expired` 翻转为 `true`（`now - last_llm_call_ts > cache_ttl_s`）时，`tobi-app-server` 可发出一条 `telemetry` 更新，指示提供商侧 KV 缓存已过期。
- `cost.pricing_source` 必须如实报告 `"user_override" | "gateway_live" | "remote_cache" | "bundled" | "estimated_ratio"`。当 `pricing_source == "estimated_ratio"` 时，`turn_cost_usd`、`session_cost_usd` 和 `cache_saved_usd` 必须为 `null`（绝不伪造美元金额）。
- `cost.billing_mode` 报告 `"pay_as_you_go" | "subscription" | "self_hosted"`；当模型没有阶梯长上下文阈值时，省略 `cost.long_context_cliff` 或将其设为 `null`。

### 5.3 `WidgetItem`（智能交互界面）

当 `ui.intelligent_ui != "off"` 且模型调用 `render_widget(title, html, summary?, height?)` 时发出：

```json
{
  "item_id": "itm_wgt_01",
  "turn_id": "turn_08",
  "kind": "widget",
  "status": "completed",
  "widget": {
    "widget_id": "wgt_01",
    "title": "KV Cache 命中率模拟器",
    "html": "<div>...</div>",
    "summary": "交互式演示不同上下文预算下的缓存命中变化。",
    "height": 360
  }
}
```

- `Tobi Desktop` 在严格离线的 `<iframe sandbox="allow-scripts">`（`default-src 'none'; connect-src 'none'`）中渲染 `WidgetItem`，自动注入 `--tobi-*` 设计令牌并支持 `window.tobi.sendPrompt(text)` 回传消息；CLI/TUI 则平滑降级打印 `[interactive widget] <title> — <summary>`。

---

## 6. 工作区、归档与检查点 RPC

> [!IMPORTANT]
> **桌面端磁盘隔离规则：** `apps/desktop`（`Tobi Desktop`）绝不能针对工作区或 `~/.tobi/sessions/` 调用 Node `fs`、`child_process`（`git`）或直接读取 SQLite。所有文件树、文件内容、diff、已归档步骤展开和轮次回滚都必须通过以下 RPC 执行。在绑定到 `proxied` `SandboxSession`（例如隔离容器或远程/云端沙盒）的线程上，`fs.*`、`git.*` 和 `turn.rollback` 会透明地经由该线程的 `SandboxSession` 路由（参见 [PLUGINS.md](PLUGINS.md#5-sandbox-plugin-specification-local-os-containers--remotecloud)）。

| 方法 | 参数 | 返回值 / 行为 |
|---|---|---|
| `fs.list` | `{ thread_id, path?, max_depth?, include_hidden? }` | 严格限定在线程 `workspace_root` 内的目录条目（`name`、`rel_path`、`kind`：`"file" \| "dir"`、`size_bytes`、`mtime`）。 |
| `fs.read` | `{ thread_id, path, start_line?, end_line?, max_bytes? }` | UTF-8 文本（当 `encoding: "binary"` 时为 base64）、`total_lines`、`truncated`、`sha256`。拒绝越出 `workspace_root` 的路径遍历。 |
| `git.status` | `{ thread_id }` | 分支名称、`head_sha`、已暂存/未暂存/未跟踪路径，以及活跃 Turn 的检查点 ref 列表。 |
| `git.diff` | `{ thread_id, path?, staged?, base_ref?, target_ref? }` | 统一 diff 文本（对超大二进制/生成文件带有截断保护）及文件摘要统计。 |
| `archive.get` | `{ thread_id, step_ids: int[], offset?, limit_bytes? }` | 从 `ArchiveStore` 读取 `~/.tobi/sessions/<thread_id>/steps/step_<N>.txt`，返回 `{ steps: [{ step_id, commands, exit_code, content, truncated }] }`。 |
| `turn.rollback` | `{ thread_id, target_turn_id, restore_workspace?: bool }` | 从 `target_turn_id` 之前捕获的轻量级 Git 检查点 ref 恢复工作区文件树（当 `restore_workspace=true` 时），并在 `SessionStore` 中干净地截断/分叉后续轮次，同时记录带 `seq_id` 的 `thread.rolled_back` 事件。 |

---

## 7. Thread、命令、上下文与配置 RPC

为确保 `tobi` CLI、`Tobi Desktop` 与远程控制之间斜杠命令的行为一致性（参见 [COMMANDS.md](COMMANDS.md)），`tobi-app-server` 暴露了以下 RPC：

### 7.1 Thread 与 Turn 生命周期

| 方法 | 参数 | 返回值 / 行为 |
|---|---|---|
| `thread.create` | `{ workspace_root, title?, model?, provider_protocol?, profile?, billing_mode?, sandbox_backend?, sandbox_config?, sandbox_policy?, approval_policy?, bare?, worktree? }` | 创建新 `Thread`，绑定 `provider_protocol`（`"openai_responses" \| "anthropic_messages" \| "openai_chat" \| "gemini"`）、`ModelCapabilityProfile`、`billing_mode` 和冻结的 `SandboxSession`（`sandbox_backend` + `sandbox_policy`），冻结其工具集（`ToolRegistry`），将 `AGENTS.md`/规则/记忆索引加载至静态前缀，并返回 `{ thread_id, head_seq, frozen_toolset_digest }`。 |
| `thread.list` | `{ workspace_root?, limit?, cursor? }` | 列出已持久化的线程（`thread_id`、`title`、`workspace_root`、`updated_at`、`active_turn_id`）。 |
| `thread.attach` | `{ thread_id, since_seq? }` | 将客户端附加到 `thread_id`，可选传入 `since_seq` 以获得无损重放 + 实时事件流。 |
| `thread.detach` | `{ thread_id }` | 取消客户端对 `thread_id` 实时事件的订阅。 |
| `thread.fork` | `{ thread_id, title?, from_turn_id? }` | 分叉出一个新 `Thread`，共享截至 `from_turn_id`（或当前头部）的规范账本与 `horizon_step`，保留温暖的 KV 前缀，并返回 `{ thread_id, parent_thread_id, horizon_step }`。 |
| `thread.reload` | `{ thread_id, reload_plugins?: bool = true, reload_static_prefix?: bool = true, title? }` | 若有活跃 Turn 则以 `-32003 TURN_ALREADY_RUNNING` 拒绝。可选重新加载运行时插件/主题/插槽，随后分叉出一个无缝衔接的续接 `Thread`，保留规范历史、已压缩上下文状态及绑定的 `SandboxSession`，同时重新冻结新启用的工具与静态前缀（`AGENTS.md`、`.tobi/rules/`）。发出 `thread.reloaded` 并返回 `{ thread_id, parent_thread_id, horizon_step, frozen_toolset_digest, toolset_changed, static_prefix_changed, ttl_expired, kv_penalty_free, sandbox_backend, sandbox_policy }`。 |
| `thread.rename` | `{ thread_id, title }` | 在 `SessionStore` 中持久化新的 `Thread` 标题，并发出按 `seq_id` 排序的 `thread.renamed` 事件，不修改提示词历史。 |
| `thread.configure` | `{ thread_id, model?, provider_protocol?, profile?, billing_mode?, effort?, fast?, approval_policy?, sandbox_policy? }` | 更新可变的 Turn 级设置（模型、`provider_protocol`、`ModelCapabilityProfile`、`billing_mode`、`effort`、`fast`、`ApprovalPolicy`）。追加紧凑的尾部状态标记而非重写静态前缀；拒绝任务中途切换 `SandboxPolicy`/容器（`-32006`）。 |
| `turn.start` | `{ thread_id, prompt, attachments?, plan_mode? }` | 提交用户消息，通过 `mention.resolve` 自动将任何结构化 `attachments`（`[{ kind, ref, label?, content?, plugin_id?, prefix?, metadata? }]`）解析到当前 Turn 的用户消息尾部（保留 `static_prefix` 和 `frozen_toolset_digest`），并将上传的外部或二进制文件（`kind: "file"` 且 `metadata.upload_b64: true`，单文件上限 20 MiB、单轮最多 10 个）暂存至 `~/.tobi/sessions/<id>/attachments/`，捕获 Turn 前 Git 检查点，并开始执行。 |
| `turn.cancel` | `{ thread_id, turn_id? }` | 取消活跃的 `Turn`，触发确定性的操作系统进程树清理（Job Object / `psutil`），并发出 `turn.cancelled`。 |

### 7.2 通用命令注册表

| 方法 | 参数 | 返回值 / 行为 |
|---|---|---|
| `command.list` | `{ thread_id? }` | 返回所有服务端注册的斜杠命令（核心命令 + 活跃 `PluginScope` 插件）：`[{ name, aliases, args_schema, description, scope: "thread" \| "global", category }]`。客户端 `/help` 会将该列表与本地 UI 命令（`/help`、`/copy`、`/theme`、`/vim`、`/exit`）合并。 |
| `command.execute` | `{ thread_id?, command, args?: string, raw_input?: string }` | 执行已注册的服务端斜杠命令（例如 `/plan`、`/export`、`/init`、`/memory`、`/review`、`/skills`、`/agents`、`/hooks`、`/status`）并返回 `{ kind: "message" \| "items" \| "action", output?, items?, seq_id? }`。 |

### 7.3 上下文检查、临时 `/btw` 与审批

| 方法 | 参数 | 返回值 / 行为 |
|---|---|---|
| `context.inspect` | `{ thread_id }` | 返回当前上下文压缩状态：`context_budget`、`horizon_step`、`segments`（`FoldedSegmentItem[]`）、已归档 `step_id` 列表、`TelemetryItem` 快照（KV 命中率、主循环 + 压缩 token、美元花费、`cache_saved_usd`、`cache_ttl`）以及已固定分段 ID 列表。 |
| `context.btw` | `{ thread_id, question, max_tokens? }` | 执行**临时 KV 预热旁路查询**，复用精确的已渲染前缀（`_rendered_cache`）与冻结工具集（`tool_choice: "none"`）。流式推送/返回 `{ answer, usage }`，**不会**修改规范线程账本或推进 `horizon_step`。 |
| `context.pin` | `{ thread_id, segment_id?, step_range?: [int, int], pinned: bool }` | 固定或取消固定某个分段/步骤范围，使其在压缩时保持原样保留。 |
| `context.fold` | `{ thread_id, segment_id?, action?, instructions? }` | 触发上下文压缩（`force=true`，可选通过 `instructions` 引导摘要生成）。 |
| `approval.requested` | *（服务端 -> 客户端）* | 向所有已附加的客户端广播新持久化的 `PendingApproval`。 |
| `approval.resolve` | `{ thread_id, approval_id, decision, client_id? }` | 先写先胜的幂等裁决（`allow_once \| allow_thread \| deny`），同步关闭所有客户端的弹窗。 |
| `question.requested` | *（服务端 -> 客户端）* | 广播来自 `ask_user_question` 的 `PendingQuestion` 提问负载（断线重连时通过 `thread.attach` 的 `pending_question` 恢复）。 |
| `question.resolve` | `{ thread_id, question_id, answers?, cancelled?, client_id? }` | 先写先胜提交结构化答案或取消状态（`cancelled: true`），并向所有客户端广播 `question.resolved`。 |
| `plugin.secret_prompt.requested` | *（服务端 -> 客户端）* | 广播来自 `plugin(action="request_secrets")` 的零知识密钥表单 `PendingSecretPrompt`（断线重连时通过 `pending_secret_prompt` 恢复）。 |
| `plugin.secret_prompt.resolve` | `{ thread_id, prompt_id, plugin_id?, secrets?, cancelled?, reload_plugin?, client_id? }` | 零知识密钥表单提交：将白名单密钥直写 `SecretStore`，仅向模型返回已配置/缺失键名列表。 |

### 7.4 配置、扩展、远程控制与 Worktree

| 方法 | 参数 | 返回值 / 行为 |
|---|---|---|
| `config.get` | `{ key?, scope?: "effective" \| "user" \| "workspace" }` | 返回生效中或特定作用域的 Tobi 配置值（密钥已脱敏）。 |
| `config.set` | `{ key, value, scope?: "user" \| "workspace" }` | 持久化配置变更（`~/.tobi/config.toml` 或 `.tobi/config.toml`）并返回 `{ key, value, requires_new_thread }`。 |
| `mcp.list` | `{ thread_id? }` | 列出已配置的 MCP 服务器、传输状态、健康状态与暴露的工具名称（标明变更是否待新线程生效或已在 `thread_id` 上冻结）。 |
| `plugin.list` | `{ thread_id? }` | 列出已安装的插件（`tobi-plugin-host` 中的 `Stable Tier` 与 `PluginScope` 中的 `Kernel Tier`）、`version`、`tier`、`plugin_api`、启用状态、声明的 `providers` 与实时 `provider_auth_states`、健康状态以及 `thread_id` 是否持有较旧的冻结快照（`requires_new_thread`）。 |
| `provider.list` | `{ workspace_root? }` | 列出内置、自定义及插件（`source: "plugin"`）模型供应商，同时返回动态 `protocols[]`（内置格式 + `register_wire_format = true` 的自定义传输插件）、OAuth `auth_state`，以及当依赖插件被禁用/卸载时的 `missing_protocol_plugin` 警告。 |
| `provider.auth.*`（`start`、`poll`、`complete`、`cancel`、`logout`、`status`） | `{ provider?, mode?, flow_id?, code?, redirect_url? }` | 启动由 Core 拥有的临时 `127.0.0.1` 环回 HTTP 回调服务（支持手动粘贴回调 URL/授权码与 Device Code 轮询），将加密 OAuth 令牌隔离保存至 `__oauth__:<provider>`（`oauth_b64:...`），并支持注销与吊销。对话补全时自动透明触发单飞令牌刷新与 401 重试。 |
| `provider.quota` | `{ provider?, thread_id?, force_refresh?, workspace_root? }` | 返回 `{ provider_id, supported, source, plan_label?, windows, note?, fetched_at }`：优先查询 `ProviderPlugin.get_quota()`，并在未实现或失败时自动回退到 Core 原生传输捕获的 `x-codex-*` / `x-ratelimit-*` / `anthropic-ratelimit-*` HTTP 响应头配额快照。 |
| `plugin.install` / `uninstall` / `enable` / `disable` / `configure` / `reload` | 参见 [PLUGINS.md](PLUGINS.md#82-plugin-lifecycle-configuration--secrets-rpcs) | 服务端托管安装（在 `~/.tobi/plugin-env/` 中进行演练依赖检查）、权限确认、非密钥配置以及干净的 `tobi-plugin-host` / `PluginScope` 重载（保留冻结工具集）。 |
| `plugin.secrets.set` / `delete` / `status` | `{ plugin_id, ... }` | 仅写密钥存储（`0600` 凭据）与密钥键状态检查；密钥按插件允许列表注入，绝不回显。 |
| `plugin.ui.list` / `render` / `action` / `token` | 参见 [PLUGINS.md](PLUGINS.md#83-frontend-ui--extension-rpcs) | 分层插槽树（Slot Tree）发现（`plugin.ui.list` 返回跨规范点分路径如 `workbench.side_panel`、`conversation.composer.above`、`conversation.tool_call`、`inspector.tabs`、`settings.section` 的 `{ views, entries, conflicts }`，支持 `list`/`keyed`/`single`/`chain` 组合模式及 `core.*` 受保护核心插槽强制约束）、声明式 `PluginUiTree` v1 渲染（支持 `handled` 回退）、短时效 `/plugin-ui/...` 能力令牌，以及经过净化的 `tobi:activity` 桥接脉冲事件。 |
| `theme.list` / `get` / `save` / `delete` / `wallpaper.add` / `wallpaper.remove` / `export` / `import` / `override` / `clear_override` | 参见 [PLUGINS.md](PLUGINS.md#83-frontend-ui--extension-rpcs) | 枚举插件与用户（`~/.tobi/themes/*.json`）纯数据主题，管理本地多壁纸资产与便携方案导入/导出，并应用/清除受权限门控的实时设计令牌覆写（`theme_override`）。 |
| `mention.search` | `{ thread_id?, workspace_root?, scope?: "all" \| "files" \| "rules" \| "conversations" \| "skills" \| "archive" \| "plugins" \| "plugin_provider", prefix?, plugin_id?, query?, limit? }` | 聚合内置数据源（`files`、`rules`、`conversations`、`skills`、`archive`、`plugins` + `marketplace_hints`）及 `@prefix:` `plugin_provider` 插件的 `@` 提及项（`{ scope, query, prefix, items, groups, providers, marketplace_hints }`）。 |
| `mention.resolve` | `{ kind: "file" \| "rule" \| "conversation" \| "skill" \| "archive_step" \| "plugin" \| "plugin_item", ref, plugin_id?, prefix?, thread_id?, workspace_root?, max_bytes? }` | 为 `@` 提及和 `turn.start` `attachments` 解析有界附件内容（`{ kind, ref, label, content, truncated, metadata }`），不修改线程的静态前缀或冻结工具集。 |
| `ext.<publisher>.<name>.*` | `object` | 带命名空间的插件扩展 RPC，由 `tobi-app-server` 路由至 `tobi-plugin-host` 中的所属插件。 |
| `marketplace.source.*` / `sync` / `search` / `detail` | 参见 [PLUGINS.md](PLUGINS.md#81-marketplace-rpcs) | 管理联邦式 Git 托管市场索引仓库（`~/.tobi/marketplaces/<alias>/`）、固定的 commit/SHA-256 元数据以及权限预览。 |
| `sandbox.backend.list` / `session.status` / `suspend` / `resume` / `port.list` / `port.forward` / `port.unforward` | 参见 [PLUGINS.md](PLUGINS.md#84-sandbox-backend-rpcs) | 枚举操作系统/容器/远程 `SandboxBackend`，管理绑定线程的 `SandboxSession` 挂起/恢复生命周期，并将沙箱端口安全映射到本地回环地址。 |
| `automation.*` / `automation.run.*` | 参见 [AUTOMATIONS.md](AUTOMATIONS.md#6-tobi-app-server-automations--daemon-rpc-surface--error-codes) | 管理个人 SQLite 调度及 SHA-256 信任固定的 `.tobi/automations/*.toml` 调度，触发隔离 worktree 运行（`Thread`），并处理审阅收件箱操作（`apply` / `discard` / `cancel`）。 |
| `daemon.*`（`status`、`install`、`uninstall`、`start`、`stop`） | 参见 [AUTOMATIONS.md](AUTOMATIONS.md#63-daemon-lifecycle-rpcs--server-notifications) | 管理每用户级别的操作系统后台 `tobi-app-server` 服务（Windows 任务计划程序、macOS `launchd`、Linux `systemd --user`）。 |
| `task.list` / `task.logs` / `task.send_input` / `task.kill` | `{ thread_id?, task_id?, tail_lines?, offset?, input? }` | 检查、追踪尾部输出、写入 stdin 或终止通过 `shell(background=true \| wait_ms)` 启动的后台 shell 任务（`task.updated` 事件广播状态转换）。 |
| `subagent.list` / `subagent.status` / `subagent.cancel` | `{ thread_id?, run_id?, include_finished? }` | 检查或取消通过 `subagent(action="spawn")` 启动的线程内异步子代理（`subagent.updated` 事件广播状态转换）。 |
| `client.capabilities.register` / `browser.*` / *（反向）* `client.browser.*` | 参见 [BROWSER.md](BROWSER.md#6-browser-rpc-surface--error-codes--32020---32024) | 注册已附加桌面端的 `embedded_cdp` 能力，调度 `client.browser.*`（`navigate`、`snapshot`、`screenshot`、`click`、`type`、`scroll`、`console_network`、`wait_for_user`、`close`）或回退至 `HeadlessCdpBackend`，并暴露 `browser.status`/`takeover`/`resume`/`session.clear_data`。 |
| `remote.info` | `{ thread_id? }` | 返回远程控制连接详情：环回/隧道 URL、脱敏/临时配对令牌状态、可直接运行的 `tobi attach` 命令以及二维码载荷。 |
| `worktree.list` | `{ workspace_root? }` | 列出由 Tobi 管理的 Git worktree 及其绑定的 `thread_id` 和分支/干净状态。 |
| `worktree.create` | `{ workspace_root, branch?, name?, thread_id? }` | 在 `.tobi/worktrees/<name>`（或配置路径）下创建隔离的 Git worktree，并返回 `{ worktree_id, path, branch }`。 |
| `worktree.apply` | `{ worktree_id, target_branch?, mode?: "merge" \| "patch" }` | 将隔离 worktree 中的变更干净地应用/合并回目标工作区分支。 |
| `worktree.remove` | `{ worktree_id, force?: bool }` | 移除隔离的 Git worktree 并清理过期的 Git worktree 元数据。 |
| `doctor.check` | `{ fix?: bool }` | 运行跨平台运行时诊断（Python、`git`、`Git Bash`/`pwsh >= 7.3`、`ripgrep`、沙盒可用性）并返回修复建议。 |

---

## 8. 标准错误码

除标准 JSON-RPC 2.0 错误码（`-32700` Parse error、`-32600` Invalid Request、`-32601` Method not found、`-32602` Invalid params、`-32603` Internal error）外，`tobi-app-server` 还定义了以下错误码：

| 错误码 | 名称 | 含义 |
|---|---|---|
| `-32001` | `UNAUTHORIZED` | 缺失或无效的配对令牌。 |
| `-32002` | `THREAD_NOT_FOUND` | 未知的 `thread_id`。 |
| `-32003` | `TURN_ALREADY_RUNNING` | 当线程上已有活跃 `Turn` 时拒绝并发 `turn.start`。 |
| `-32004` | `PATH_OUTSIDE_WORKSPACE` | `fs.*` / `git.*` 目标路径越出 `workspace_root`。 |
| `-32005` | `TOOLSET_FROZEN` | 试图修改已启动 `Thread` 上的工具集。 |
| `-32006` | `SANDBOX_SWITCH_FORBIDDEN` | 试图在任务中途切换容器或沙盒边界。 |
| `-32007` | `CHECKPOINT_NOT_FOUND` | `turn.rollback` 目标检查点 ref 缺失，或工作区不是 Git 仓库。 |
| `-32008` | `ARCHIVE_STEP_MISSING` | 请求的 `step_id` 尚未归档或从 `ArchiveStore` 中缺失。 |
| `-32009` | `PLUGIN_NOT_FOUND` | 在已安装注册表或所请求的市场源中存在未知的 `plugin_id`。 |
| `-32010` | `PLUGIN_API_INCOMPATIBLE` | 插件要求不受支持的 `plugin_api` 版本或不兼容的 `tobi-core` 范围。 |
| `-32011` | `PLUGIN_DEPENDENCY_CONFLICT` | 在 `~/.tobi/plugin-env/` 中进行的演练依赖解析检测到与现有插件或 `tobi-plugin-sdk` 存在冲突。 |
| `-32012` | `PLUGIN_PERMISSION_DENIED` | 请求的操作、宿主调用或沙盒策略违反了声明的 `[permissions]` 或缺少用户批准。 |
| `-32013` | `PLUGIN_HOST_UNAVAILABLE` | `tobi-plugin-host` 子进程正在重启、已超时或初始化失败。 |
| `-32014` | `SANDBOX_BACKEND_NOT_FOUND` | `thread.create` 中请求的 `sandbox_backend` 未注册、已禁用或缺少必需的配置/密钥。 |
| `-32015` | `AUTOMATION_NOT_FOUND` | 主 app-server RPC 面上存在未知的 `automation_id`。*（在 `tobi-plugin-host` 内部线调用中，`-32015` 表示 `PROVIDER_NOT_FOUND`。）* |
| `-32016` | `AUTOMATION_UNTRUSTED` | 试图启用或触发未受信任或已修改（哈希过期）的 `.tobi/automations/*.toml` 自动化任务。 |
| `-32017` | `AUTOMATION_ALREADY_RUNNING` | 触发请求被 `concurrency_policy = "skip_if_running"` 或 `cooldown_s` 拒绝。 |
| `-32018` | `AUTOMATION_BUDGET_EXCEEDED` | 超出单次运行或每日费用/token/轮次护栏上限。 |
| `-32019` | `AUTOMATION_RUN_NOT_FOUND` | 未知的 `run_id`，或针对 `apply` / `discard` / `cancel` 的状态转换无效。 |
| `-32020` | `BROWSER_UNAVAILABLE` | 既没有已附加的 Electron `WebContentsView` 宿主，也没有可用的本地 Edge/Chrome/Chromium 二进制文件。 |
| `-32021` | `BROWSER_ORIGIN_DENIED` | URL 协议被阻止（非 `http`/`https`）、源审批被拒绝或触发宿主安全限制。 |
| `-32022` | `BROWSER_REF_NOT_FOUND` | 来自 `browser_snapshot` 的元素 `ref` 在实时 DOM 中已不存在（请重新运行 `browser_snapshot`）。 |
| `-32023` | `BROWSER_USER_TAKEOVER` | 用户在代理执行期间手动接管了控制权（`browser.takeover`）。 |
| `-32024` | `BROWSER_NAVIGATION_FAILED` | 页面导航超时、崩溃或在网络/TLS 层失败。 |

---

## 9. ACP 适配器（`tobi acp`）

为了在不复制任何微内核逻辑的前提下将 Tobi 干净地集成到外部代理式开发环境（ADE，如 Zed、JetBrains 和 Neovim）中，`tobi acp` 基于完全相同的 `tobi-harness` 微内核实现了 **Agent Client Protocol (ACP)** 的 JSON-RPC 2.0 `stdio` 适配器。

原生的 `tobi-app-server` 协议（第 1–8 节）仍是 `Tobi Desktop`、`tobi` CLI 与远程控制的主协议。`tobi acp` 将 ACP 会话生命周期方法直接映射到 `tobi-harness` 原语：

### 9.1 ACP <-> `tobi-harness` 协议映射

| ACP 方法 / 通知 | `tobi-harness` / `tobi-app-server` 映射 | 语义与不变量 |
|---|---|---|
| `initialize` | 能力协商 + `ModelCapabilityProfile` | 协商 ACP 客户端能力（包括可选的宿主 `fs/*` 与 `terminal/*` 支持），并绑定 Tobi 的 `ModelCapabilityProfile` 与 `SandboxPolicy`。 |
| `session/new` / `session/load` | `thread.create` / `thread.attach` | 共享完全相同的 SQLite `SessionStore` 与 `ArchiveStore`；在第 1 轮开始前冻结线程工具集（`ToolRegistry`）与静态前缀（`AGENTS.md` / `.tobi/rules/`）。 |
| `session/prompt` / `session/cancel` | `turn.start` / `turn.cancel` | 启动一个 Turn（捕获 Turn 前 Git 检查点），或通过确定性的操作系统进程树清理（Windows Job Object / `psutil`）取消它。 |
| `session/update` | `item.started` / `item.delta` / `item.completed` | 直接转换标准助手文本、推理/思考内容、工具调用及 `plan` 更新；将 `FoldedSegmentItem` 与 `TelemetryItem` 快照附加在 `_meta` 下，以便在未渲染自定义 Tobi 卡片的 ACP 客户端中实现优雅降级。 |
| `session/request_permission` | `PendingApproval`（`approval.requested` / `approval.resolve`） | 将 `ApprovalPolicy` 提示桥接到 ADE 的权限 UI，同时在 Codex 风格三层安全模型下将 `PendingApproval` 记录持久化在 `SessionStore` 中。 |
| `available_commands_update` | `command.list` / `command.execute` | 将 `tobi-app-server` 通用命令注册表中由服务端注册的斜杠命令发布至 ADE 命令面板，并通过 `command.execute` 路由调用。 |

### 9.2 宿主 `fs/*` 与 `terminal/*` 委托规则

1. **按能力门控的委托**：如果 ADE 在 `initialize` 期间声明支持 `fs/read_text_file`、`fs/write_text_file` 或 `terminal/*`，`tobi acp` 会在 `ToolRegistry`（在 `session/new` 时冻结）中注册由宿主支撑的工具适配器，从而使读取能捕获未保存的编辑器缓冲区，编辑能利用 IDE 原生的行内 diff 与撤销栈。
2. **无缝纯 Python 回退**：ADE 未声明的任何能力——或任何批量/搜索操作（如 `grep`、`glob` 或 `archive.get`）——都会透明地回退至 Tobi 的纯 Python 核心工具（`read_file`、`apply_patch`、`grep`、`glob`、`archive`）。
3. **不变量强制执行**：委托给宿主的文件与终端调用仍须通过 `tools/pre-execute` 钩子、`SandboxPolicy` 路径作用域检查（`workspace_root`、只读 `.git`）、`ApprovalPolicy` 以及 `TurnMeta` / `ArchiveStore` 记录。
