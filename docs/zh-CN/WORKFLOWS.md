# Tobi Workflows 设计规范（RFC）

> **状态：** 设计草案（v1）  
> **语言：** [English](../WORKFLOWS.md) · 简体中文

本文档定义 **Tobi Workflows**——将现有的 [Tobi Automations](AUTOMATIONS.md) 从“单线程后台任务”平滑升级为基于 `tobi-app-server` 微内核原语的**持久化、多阶段、确定性脚本 + 多 Agent 混合编排引擎**。

相关文档：
- [ENVIRONMENT.md](ENVIRONMENT.md) — 可扩展沙箱环境规范（`.tobi/env.yaml`、三级文件分层、`sandbox-oci` 与 Scale API —— 前置基础设施底座）
- [AUTOMATIONS.md](AUTOMATIONS.md) — 现有单步 Automations、触发器、Review Inbox、SHA-256 信任锁定与 `tobi daemon`
- [ARCHITECTURE.md](ARCHITECTURE.md) — 系统拓扑、`CompactContextEngine` 与安全模型
- [PROTOCOL.md](PROTOCOL.md) — `tobi-app-server` JSON-RPC 2.0 传输协议、`Thread`/`Turn`/`Item` 与错误码
- [PLUGINS.md](PLUGINS.md) — `SandboxSession`、插件触发器与交付 Sink
- [BROWSER.md](BROWSER.md) — 用于探索式 QA 阶段的内置与无头 `BrowserSession`
- [../../AGENTS.md](../../AGENTS.md) — 不可违背的架构红线

---

## 1. 动机与核心理念

单步自动化把整个流程（规划 → 写码 → 测试 → 润色）全塞进同一个 `Thread`、同一个模型和同一个沙箱权限里，在真实工程任务中会遇到 5 个瓶颈：

1. **上下文与权限互相污染**：规划阶段大量翻代码的探索噪音会污染写码和测试的 KV 窗口；同时规划理应用强推理模型 + `read-only`，写码用 `workspace-write`，而 lint / 单测理应用确定性脚本零 Token 执行。
2. **环境准备与产物交接**：真实研发流水线往往需要先确定性准备好环境（`setup`），交给写码 Agent，再把改动后的确定性状态分发给多个隔离的验证环境（本地规范检查、云沙箱重型单测、浏览器探索式测试）。
3. **有界打回闭环（Bounded Loop）**：验证失败不应直接中止任务，而应携带最小复现证据打回写码阶段修复，在次数和预算上限内收敛，超出上限再交给 Review Inbox 人工裁决。
4. **默认隔离、按需透明（零沟通损耗）**：人类团队在交接时要反复口头沟通；而在 Tobi 里，每个 Agent 阶段都是持久化在 `SessionStore` + `ArchiveStore` 中的真实 `Thread`。下游阶段默认保持上下文干净，需要排查时可以直接“扒开”上游执行轨迹检索。
5. **多事件并发冲突**：当一批 Issue 或 Slack 提及同时涌入、且其中几个碰巧涉及同一个软件组件时，无脑并发派发会导致重复劳动与严重的合并冲突。

Tobi Workflows 直接复用现有微内核原语解决上述问题，不另起炉灶，也不破坏任何 `AGENTS.md` 硬不变量。

---

## 2. 硬不变量与向后兼容

1. **对现有 Automations 100% 向后兼容**：
   - 现有单步 Automation（`.tobi/automations/*.toml` 或 SQLite `automations` 表）等价于仅含 1 个 `agent` 阶段的退化 Workflow。
   - 现有 `automation.*` RPC、全部触发器（`schedule`、`manual`、`file_watch`、`git_event`、`webhook`、`plugin_event`）、`tobi daemon` 与 Review Inbox 流程完全兼容。
2. **每个 `agent` Stage 独占一个 `Thread`（守住 Frozen Toolset 与禁止中途切沙箱）**：
   - 每个 `agent` 阶段拥有独立的持久化 `Thread`，在启动时冻结各自的 `model`、`ToolRegistry`、静态前缀、`sandbox_backend` 与 `sandbox_policy`。
   - 当下游 `verify` 失败打回 `code` 时，引擎**复用原有 `code` 阶段的 `Thread` 发起新一轮 `Turn`**——既保留前面读代码的 KV Cache 命中，又严格遵守 `-32005` / `-32006` 不变量。
3. **阶段级 Git Checkpoint Commit 与沙箱 Snapshot**：
   - 每个可能修改文件的阶段结束时，引擎在隔离 worktree（`wf/<workflow_id>/<run_id>`）内打一个内部 Git Checkpoint Commit（`refs/tobi/wf/<run_id>/<stage_id>/<attempt>`），记录确定性代码状态。
   - 若涉及重依赖或服务环境准备（如 InstaBox 云沙箱），`setup` 或 `code` 阶段可额外保存 `SandboxBackend` 快照，供下游测试节点或调试环境直接复用，避免重复 `setup`。
4. **`parallel` 并行分支严格隔离**：
   - `parallel` 内的分支**严禁共享可写目录或本地端口**。每个分支必须拿到基于上游 Checkpoint SHA 检出的独立临时 worktree，或独立的 `SandboxSession` 实例/fork。
5. **外部副作用隔离**：
   - 可重试循环体（`plan`、`code`、`verify`）严格限制在隔离 worktree / 沙箱内，**禁止直接对外推分支、提 PR、发评论或调外部 Webhook**。对外交付统一收口到末尾 `[delivery]` 阶段或在 Review Inbox 人工确认后执行。
6. **仓库配置 SHA-256 信任锁定**：
   - 仓库共享的 `.tobi/workflows/*.yaml` 沿用与 `.tobi/automations/*.toml` 完全一致的 SHA-256 信任锁定机制（默认禁用、未信任不可执行、磁盘任意改动立即失效）。
7. **拒绝把 YAML 做成图灵完备编程语言**：
   - 编排层仅保留极简静态结构：线性序列、并行扇出、有界 `on_fail` 打回、人工卡点 `gate`。复杂条件判断一律下沉到确定性 `shell` 脚本（exit code + JSON）或 `agent` 节点的结构化结论中。

---

## 3. 架构总览

```mermaid
flowchart TD
    Events["外部事件（Issue / Slack / Webhook / Cron / 手动）"] --> Window["聚合窗口（可选 debounce）"]
    Window --> Triage["只读分诊调度 Agent（可选 Intake Dispatcher）"]
    Triage -->|"dispatch_new / queue_behind"| Queue["内核并发队列（concurrency_group 硬锁）"]
    Triage -->|"merge_or_dedup"| Queue
    Triage -->|"escalate_to_human"| Inbox["Review Inbox"]

    Queue --> Setup["阶段 setup（shell / 沙箱快照）"]
    Setup --> Plan["阶段 plan（agent, read-only）-> plan.md + test_charter.json"]
    Plan --> Gate1{"可选人工卡点 Gate"}
    Gate1 --> Code["阶段 code（agent, workspace-write）-> checkpoint + change_notes"]
    Code --> Verify["阶段 verify（parallel 并行验证）"]

    subgraph VerifyGroup["并行验证（独立 Worktree / 独立沙箱）"]
        Hard["硬门禁（shell）：lint / 类型检查 / 单元测试"]
        Soft["软门禁（agent）：探索式 QA / 浏览器测试"]
    end

    Verify --> Hard
    Verify --> Soft
    Hard --> Eval{"全部通过？"}
    Soft --> Eval
    Eval -->|"失败且未达 max_loops（续跑原 code Thread）"| Code
    Eval -->|"通过或达到 max_loops"| Draft["轻量草稿捕获 -> Draft Pool"]
    Draft --> Inbox
    Draft -.->|"异步 / 定期"| Curator["旁路整理 Agent（跨 Run 横向蒸馏）"]
    Curator -->|"高质量 .tobi/tools 与 .tobi/rules 提案"| Inbox
```

---

## 4. 阶段原语与验收契约机制

### 4.1 四种最小阶段原语

| `kind` | 职责 | 底层执行机制 |
|---|---|---|
| `shell` | 确定性环境准备、lint、类型检查、单元测试、规范校验（零 Token） | `SandboxSession.run`（本地走 `tobi_harness.sandbox.subproc`）；输出退出码与可选 JSON 报告 |
| `agent` | 规划、写码、探索式 QA、浏览器交互验证 | 独立持久化 `Thread`，按阶段配置 `model`、`sandbox_backend`、`sandbox_policy`、`ptc_enabled`、`browser_enabled`、`trace_access` |
| `parallel` | 并发扇出多个独立的 `shell` / `agent` 分支 | 每个分支基于上游 Checkpoint SHA 运行在独立临时 worktree 或独立沙箱实例中 |
| `gate` | 人工审批 / 干预卡点（例如规划完人工审过再写码） | 持久化 `PendingApproval` / 阶段暂停；人可 `thread.attach` 修改上游产物后放行或中止 |

### 4.2 验收契约（`test_charter`）与硬/软双门禁

为了同时避免 **Coder 与 QA 上下文没对齐** 以及 **Coder 迎合测试或滥用“异议甩锅”出口**：

1. **权威验收契约由 `plan` 阶段钉死（`test_charter.json`）**：
   - 在写代码之前，`plan` 阶段同时产出两份文件：
     - `plan.md`：给 `code` 阶段看的实现方案；
     - `test_charter.json`：给 `code` 和 `verify` **共同对齐的权威验收目标**（如 `feat: xxx 功能在 yyy 输入下的预期行为`、`fix: xxx 场景下不再触发 yyy 报错`）。
   - `code` 阶段无权篡改 `test_charter.json`。
2. **`code` 阶段只补充可测性线索（`change_notes.md`）**：
   - 写完代码后，Coder 补充“改了哪些入口、怎么触发新功能、涉及哪些边界假设”——实现“间接参与测试目标”，帮 QA 快速定位入口，但绝不自当裁判。
3. **`verify` 拆分硬门禁与软门禁**：
   - **硬门禁（`shell`）**：确定性单测、类型检查、代码规范检查；非零退出无条件打回。
   - **软门禁（`agent`）**：探索式 QA 或 `BrowserSession` 交互测试，依据 `test_charter.json` + `git diff` + `change_notes.md` 独立验证；失败时**必须附带最小复现证据**（复现命令、日志、断言或截屏）才允许打回。
   - **自然兜底**：不给 Coder 暴露容易被偷懒滥用的 `dispute` 开关；若确实因需求歧义或难题在 `max_loops` 内未收敛，自动中止循环进入 **Review Inbox** 由人裁决。

---

## 5. 默认隔离、按需透明（`workflow_inspect_stage`）

每个 `agent` 阶段启动时默认只收到紧凑的交接产物（`inputs` + `git diff`）以及一份轻量**上游轨迹索引表**（`stage_id -> { thread_id, attempt, status, checkpoint_sha }`），避免上下文膨胀。

当下游 Agent 需要深挖原因（例如 QA 怀疑 Coder 为什么绕开某个分支，或 Coder 被打回后想看 QA 到底点崩了哪一步），可按需调用内置工具 **`workflow_inspect_stage`**：

```json
{
  "stage_id": "code",
  "attempt": 1,
  "mode": "summary | tool_calls | errors_only | step",
  "step_id": 14,
  "query": "可选关键字或正则过滤"
}
```

- 底层直接读取 `SessionStore` 与 `ArchiveStore`（`~/.tobi/sessions/<thread_id>/steps/step_<N>.txt`），且支持在 **`ptc_exec`** 中编程过滤（内宽外窄），避免把上游几十万字原样塞进自己上下文。
- **防锚定偏差策略（`trace_access`）**：防止测试节点过早读到 Coder 的推理过程而被带偏：
  - `"none"`：禁止翻看上游 Agent 轨迹（严格黑盒）；
  - `"blackbox_first"` *（QA / 审查节点默认）*：要求先依据 `test_charter.json` 完成独立黑盒验证，仅在测出异常或复现失败时再调用 `workflow_inspect_stage` 定位根因；
  - `"full"` *（被打回的 `code` 与 `curator` 节点默认）*：可直接检索上游完整轨迹。

---

## 6. 多事件冲突：只读分诊调度 Agent + 内核级 `concurrency_group` 锁

当一批 Issue 或 Slack 提及集中涌入，其中部分任务可能修改软件的同一个组件时，采用**两层并发控制**：

1. **语义层 — 只读 Intake Dispatcher Agent（可选 `[intake]` 配置）**：
   - 支持短时间聚合窗口（`batch_window_s`，如 `30s`），把突发事件攒成小批统一分诊。
   - 轻量的 **`read-only` 分诊 Agent** 结合仓库组件结构与当前处于 `queued` / `running` / `needs_review` 的活跃 Run 列表，对每条/每组事件输出 4 种决策之一：
     - `dispatch_new`：与在跑任务模块无关 → 立即分配独立 worktree 并行开跑；
     - `queue_behind`：会动到同一个组件（如 `auth`）→ 标上相同的 `concurrency_group`（如 `component:auth`），排在活跃任务后面串行执行；
     - `merge_or_dedup`：本质重复或强耦合 → 合并为一个综合任务（关联全部原始事件 ID），避免重复烧钱；
     - `escalate_to_human`：需求互相矛盾或意图不明 → 直接进 Review Inbox 让人拍板。
2. **内核层 — SQLite `concurrency_group` 硬互斥锁（`tobi-app-server`）**：
   - 分诊 Agent 只负责语义打标，**真正的串行排队由服务端内核强制执行**：同一个 `(workspace_root, concurrency_group)` 同一时刻只允许一个变更型 Run 持有执行租约，其余按队列顺序自动接力。
   - **后置兜底**：即使分诊预判偶发失误，隔离 worktree 也能保证绝不静默覆盖代码，合入前由 `worktree.apply` 在 Review Inbox 清晰暴露冲突。

---

## 7. CircleCI 风格「进入调试环境」与任意阶段续跑

多阶段长流水线必须支持精准排障，绝不能挂在最后一步就从头重跑：

1. **进入阶段调试环境（`workflow.stage.debug`）**：
   - 对任意失败、暂停或已完成的阶段，点击 **进入调试环境**（或运行 `tobi workflow debug <run_id> <stage_id>`）。
   - `tobi-app-server` 基于该阶段持久化的 **Git Checkpoint Commit**（以及云沙箱的 **Snapshot**，若已保存）瞬间还原现场，并 `thread.attach` 打开交互会话（搭配右侧栏终端、文件树与沙箱性能监控）。
   - 人既可以在终端里手动排查，也可以直接让 Agent 在还原好的现场修复。
2. **从此阶段继续 / 重跑（`workflow.run.resume_from`）**：
   - 在调试环境修完并生成新 Checkpoint（或调整该阶段 prompt）后，点击 **从此阶段继续**。
   - 状态机跳过前面已成功的阶段，复用其持久化的产物与 Checkpoint SHA，直接从指定 `stage_id` 继续往后跑。
3. **崩溃与断网续跑**：
   - 每个阶段状态均在 SQLite 持久化。服务端重启、限流或断网恢复后，精确从最后一个未完成阶段续跑，不重跑已通过阶段，也不重复触发外部交付。

---

## 8. 旁路整理 Agent（Sidecar Curator，防规则/工具垃圾堆）

若每次 Workflow 跑完都直接往 `.tobi/rules/` 或 `.tobi/tools/` 写东西，模型很容易把一次性偶发抖动总结成永久铁律，污染后续所有会话的静态前缀。

Tobi 将**草稿采集**与**正式沉淀**彻底解耦：

1. **主线只做轻量草稿采集**：
   - 单次 Workflow 结束时（尤其经历过 ≥ 1 次打回的 Run），仅将本次踩坑摘要、临时排查脚本和轨迹索引写入 SQLite **候选草稿池（`workflow_drafts`）**。
   - 主线 Review Inbox 保持干净，只看本次任务的代码 diff。
2. **旁路 Curator Agent 跨 Run 横向评估**：
   - 一个独立的旁路 Workflow（按周期或草稿攒够 N 条触发）横向比对**跨多次 Run 的草稿与原始轨迹**。
   - 过滤掉一次性偶发问题，只把**反复出现、具备通用性**的模式提炼成正式提案：
     - 可复用脚本 → `.tobi/tools/<name>.py`（仍受人工 SHA-256 信任锁定保护）；
     - 稳定开发规范 → `.tobi/rules/<topic>.md`。
   - 提案作为独立 worktree diff 进 **Review Inbox**，人工勾选合并后才正式生效。

---

## 9. `.tobi/workflows/*.yaml` 规范示例

```yaml
id: issue-to-verified-patch
name: Issue 自动实现与多路验证
description: 先产出验收契约再编码，并行执行硬/软门禁验证，失败有界打回，最终进入 Review Inbox。
icon: account_tree

trigger:
  kind: webhook              # 与 Automations 触发器完全一致
  batch_window_s: 30         # 可选突发事件聚合窗口

intake:
  enabled: true
  model: midtier-fast
  sandbox_policy: read-only
  prompt: 按代码组件对批量事件分诊：分配 concurrency_group、合并重复项或上报冲突。

guardrails:
  max_cost_usd_per_run: 3.00
  max_cost_usd_per_day: 15.00
  max_tokens_per_run: 600000
  max_loops: 3               # verify -> code 最大打回次数
  timeout_s: 2400

workspace:
  worktree_isolation: required
  snapshot_after_setup: true # 云沙箱支持时复用环境快照

stages:
  - id: setup
    kind: shell
    run: python -m pytest --collect-only

  - id: plan
    kind: agent
    model: frontier-reasoning
    sandbox_policy: read-only
    outputs: [plan.md, test_charter.json]
    prompt: 分析 Issue 与代码库，产出 plan.md 与权威验收契约 test_charter.json。

  - id: plan-gate
    kind: gate
    mode: optional_review    # always | optional_review | never
    inputs: [plan.md, test_charter.json]

  - id: code
    kind: agent
    sandbox_policy: workspace-write
    inputs: [plan.md, test_charter.json]
    outputs: [change_notes.md]
    trace_access: full       # 被打回时可直接查看 QA 失败轨迹
    prompt: 按 plan.md 与 test_charter.json 实现改动，并输出可测性说明 change_notes.md。

  - id: verify
    kind: parallel
    on_fail:
      goto: code
      pass_outputs: true
    branches:
      - id: hard-checks
        kind: shell
        run: ruff check packages/ && pytest packages/tobi-harness
      - id: exploratory-qa
        kind: agent
        sandbox_backend: instabox
        sandbox_policy: workspace-write
        browser_enabled: true
        ptc_enabled: true
        trace_access: blackbox_first
        inputs: [test_charter.json, change_notes.md]
        prompt: 依据 test_charter.json 独立做探索式测试；如失败必须附最小复现步骤与证据。

distill:
  capture_drafts: true       # 轻量写入候选草稿池

delivery:
  desktop_notification: on_review_or_error
  sinks: []                  # 仅在流水线终态 / 审批通过后触发
```

---

## 10. SQLite 持久化、JSON-RPC 接口与错误码

### 10.1 SQLite 表结构（`~/.tobi/state.sqlite`）

在现有 `automations*` 表旁扩展：

| 表名 | 用途 |
|---|---|
| `workflows` | 用户级 Workflow 定义（单步 Automations 自动无缝投影进同一视图）。 |
| `workflow_trust` | `.tobi/workflows/*.yaml` 的 SHA-256 信任锁定记录（语义同 `automation_trust`）。 |
| `workflow_runs` | 持久化运行状态机（`run_id`、`workflow_id`、`concurrency_group`、`status`、`current_stage_id`、`loop_count`、`worktree_id`、`base_sha`、`head_sha`、`cost_usd`、`pricing_source`、`total_tokens` 等）。 |
| `workflow_stage_runs` | 每个阶段/分支/重试轮次的执行记录（`stage_run_id`、`run_id`、`stage_id`、`branch_id?`、`attempt`、`kind`、`status`、`thread_id?`、`sandbox_backend?`、`sandbox_snapshot_id?`、`checkpoint_sha?`、`artifacts_json`、`verdict`、`cost_usd` 等）。 |
| `workflow_drafts` | 工作区级候选草稿池（`draft_id`、`workspace_root`、`run_id`、`stage_run_id`、`category`、`summary`、`evidence_json`、`status`、`created_at`）。 |

### 10.2 JSON-RPC 2.0 接口（`workflow.*`）

| 方法 | 参数 | 说明 |
|---|---|---|
| `workflow.list` / `workflow.get` | `{ workspace_root?, workflow_id? }` | 查询用户与仓库 Workflow（含单步自动化投影）、信任状态与近期运行记录。 |
| `workflow.create` / `workflow.update` / `workflow.delete` | `{ workspace_root, definition, ... }` | 个人 Workflow CRUD。 |
| `workflow.trust` | `{ workspace_root, workflow_id, sha256, granted_sandbox_policy? }` | 信任锁定 `.tobi/workflows/*.yaml`。 |
| `workflow.run.trigger` | `{ workflow_id, workspace_root?, event_payload?, concurrency_group? }` | 触发运行（若配置了 `[intake]` 则先经只读分诊调度）。 |
| `workflow.run.list` / `workflow.run.get` | `{ run_id?, workflow_id?, status?, limit? }` | 获取运行总览及完整 `stages[]` 执行图、打回次数、Checkpoint 与费用明细。 |
| `workflow.run.cancel` | `{ run_id }` | 取消运行（全进程树清理）并释放 `concurrency_group` 锁。 |
| `workflow.run.resume_from` | `{ run_id, stage_id, checkpoint_sha? }` | 基于上游持久化产物与 Checkpoint SHA 从指定阶段续跑。 |
| `workflow.stage.debug` | `{ run_id, stage_id, attempt? }` | 按 CircleCI 范式从阶段 Checkpoint/快照还原现场并返回 `{ thread_id, worktree_path, sandbox_id? }` 供立即 `thread.attach`。 |
| `workflow.stage.approve` | `{ run_id, stage_id, decision: "continue" \| "abort", edited_artifacts? }` | 处理 `gate` 人工卡点。 |
| `workflow.run.apply` / `workflow.run.discard` | `{ run_id, ... }` | Review Inbox 合并/丢弃动作，语义同 `automation.run.apply` / `discard`。 |
| `workflow.draft.list` / `workflow.curator.run` | `{ workspace_root, status? }` | 查看草稿池或手动触发旁路 Curator。 |

服务端广播通知：`workflow.updated`、`workflow.run.updated`、`workflow.stage.updated`、`workflow.run.completed`。

### 10.3 Workflow 专属错误码（`-32025` .. `-32030`）

顺延 [PROTOCOL.md](PROTOCOL.md) 现有错误码段：

| 错误码 | 名称 | 含义 |
|---|---|---|
| `-32025` | `WORKFLOW_NOT_FOUND` | 未知的 `workflow_id` 或 `run_id`。 |
| `-32026` | `WORKFLOW_UNTRUSTED` | 尝试启用或运行未信任或已篡改的 `.tobi/workflows/*.yaml`。 |
| `-32027` | `WORKFLOW_INVALID_GRAPH` | 非法阶段图（非有界 `on_fail` 的环、无效 `goto` 目标或阶段定义错误）。 |
| `-32028` | `WORKFLOW_LOOP_LIMIT_EXCEEDED` | 打回次数达到 `max_loops` 上限（Run 已转入 `needs_review`）。 |
| `-32029` | `WORKFLOW_STAGE_NOT_RESUMABLE` | 缺少 Checkpoint SHA / 快照或状态不允许 `resume_from` / `stage.debug`。 |
| `-32030` | `WORKFLOW_CONCURRENCY_CONFLICT` | 非排队策略下无法获取 `concurrency_group` 租约。 |

---

## 11. Desktop 界面与分阶段实施路线

### 11.1 `Tobi Desktop` 体验（纯 RPC）

- **统一入口**：将现有侧边栏「自动化」平滑升级为「工作流」，单步自动化作为“快速单阶段工作流”保留，不增加概念重复。
- **流水线运行视图**：点进一次 Run 展示类似 CI 的阶段流水线卡片（阶段状态、模型/沙箱标签、耗时、费用、打回徽章 `Attempt 2/3`）。
- **一键下钻与调试**：
  - 点击任意 `agent` 阶段直接 `thread.attach` 查看完整推理、工具调用与折叠段；
  - 点击 **进入调试环境** 调 `workflow.stage.debug` 还原现场；
  - 点击 **从此阶段继续** 调 `workflow.run.resume_from`。
- **V1 不做拖拽节点画布**：编排定义采用声明式 YAML + AI 辅助编写/修改，UI 先聚焦于高可读性的运行态流水线观测与交互排障。

### 11.2 分阶段实施路线

- **V1（核心引擎 + 流水线视图）**：
  - SQLite `workflow_*` 表 + 现有 `automations` 无缝兼容适配；
  - 持久化阶段状态机：`shell`、`agent`、`parallel`（独立临时 worktree）、`gate`、有界 `on_fail` 打回（复用原 `code` `Thread`）、阶段 Git Checkpoint Commit；
  - `workflow_inspect_stage` 工具 + `trace_access` 防锚定策略 + PTC 集成；
  - `workflow.stage.debug` 与 `workflow.run.resume_from`（本地 worktree 快照还原）；
  - Desktop 流水线运行视图与 Review Inbox 打通。
- **V2（并发分诊、云快照与自演进闭环）**：
  - 只读 `[intake]` 分诊调度 Agent + `batch_window_s` + 内核级 `concurrency_group` 队列；
  - 跨沙箱快照流转（InstaBox `save_snapshot` / `create --snapshot` 用于 `setup` 后复用与 `stage.debug`）；
  - 候选草稿池（`workflow_drafts`）+ 旁路 **Sidecar Curator** 定期向 Review Inbox 提单 `.tobi/tools/` 与 `.tobi/rules/`。
