---
title: Tobi 插件开发
description: 用纯 Python 为 Tobi 编写主题、技能与 @ 提及、工具/命令、自动化、声明式 UI、WebView 桌宠与沙箱插件——理解 Tobi 类微内核 OS 设计与 Cordis 的异同，按需挑一章一步步串联 API。
---

# Tobi 插件开发

> **语言版本：** **简体中文** · [English](../../plugins/index.md)  
> **给 AI 编程助手（Agent）：** 请直接加载 [`skills/tobi-plugin-dev/SKILL.md`](../../../skills/tobi-plugin-dev/SKILL.md)，内含高密度架构约束与可直接复制的插件骨架模板。  
> **底层架构与线协议规范：** [插件、沙箱、UI 与市场规范](../../PLUGINS.md)

## 1. 为什么 Tobi 插件看起来像一套微型操作系统？

第一次翻看 Tobi 插件文档，你可能会觉得它不像传统的“加几个 Tool 函数”，反而更像在看一套微型操作系统手册——进程隔离、虚拟文件系统、窗口插槽合成器、事件总线、权限钥匙串、甚至还有自己的包管理器。

这种直觉完全没错。因为一个编程 Agent 宿主同时要处理**第三方代码依赖冲突、宿主密钥安全、远端容器工作区、Prompt KV Cache 稳定性**以及 **Desktop / CLI / Web 多端同构界面**，Tobi 直接借用了微内核操作系统的分层思路：

| 操作系统概念 | 在 Tobi 中的对应部分 | 它帮你解决了什么问题 |
|---|---|---|
| **微内核（Microkernel）** | `tobi-app-server`（`tobi-core` + `tobi-harness`） | 守护对话账本（Ledger）、上下文压缩、审批门禁与统一 RPC 总线 |
| **用户态 + 系统调用 ABI** | **Stable Tier（`tier = "stable"`）**：`tobi-plugin-host` 独立子进程 + `tobi-plugin-sdk`（`plugin_api = "1"`） | ~95% 插件跑在共享 `~/.tobi/plugin-env/` 中；Tobi 升级内核或第三方依赖时，不会弄挂你的插件 |
| **内核模块（Kernel Drivers）** | **Kernel Tier（`tier = "kernel"`）**：进程内 `PluginScope` + `async def apply(ctx)` | 仅 ~5% 深度插件使用：挂载同步 `llm/*` 钩子、替换 `GoalSignalProvider` 或 `ContextEngine` |
| **VFS 与容器运行时** | `SandboxBackend` / `SandboxSession`（`exec` / `fs_*` / `git_*` / `checkpoint_*`） | 让 Tobi 把命令行与桌面文件浏览透明路由到 Docker、SSH 或云微虚机 |
| **窗口合成器（Compositor）** | `SlotRegistry` 层级插槽树 + `core.*` 零环禁区 + `ThemeRegistry` + 沙箱 `iframe` | 多个插件同时画 UI、装桌宠、改配色也不会互相打架，更绝不遮挡/伪造授权弹窗 |
| **能力权限与钥匙串（Keyring）** | `[permissions]` 声明 + `[secrets.*]` 白名单注入（清洗宿主环境变量） | 插件拿不到宿主的 `OPENAI_API_KEY`；每把密钥只给声明并获批的那个插件 |
| **包管理器（Tap / Registry）** | `tobi marketplace`（联邦 Git 市场，强制 commit SHA / SHA-256 锁定） | 团队或社区一条 Git 仓库就能发插件，且杜绝供应链静默漂移 |

> [!TIP]
> **好消息是：你完全不需要一次学完整个操作系统。**  
> 本套教程采用**「一种插件类型写一章，每章内部通过 `N.1 -> N.2 -> ...` 从十几行最小骨架出发，每次只叠一个新 API」**的写法。想做什么插件，直接跳去那一章即可。

---

## 2. 如果你用过 Cordis（Koishi / DeepSeek Harness），如何对照理解 Tobi？

社区里很多开发者熟悉 [**Cordis**](https://github.com/cordiverse/cordis)——一个非常优雅的 TypeScript 时空可组合（spatiotemporal composability）插件微内核，驱动了 Koishi 与 DeepSeek Harness 等项目。**Tobi 在微内核这一层的确吸取了 Cordis 的核心心智，只是为了适配 Python 与大模型 KV Cache 的硬约束，往上多加了一层“用户态进程隔离”：**

| 核心概念 | Cordis（TypeScript 进程内 IoC） | Tobi（Python 微内核 + Stable ABI） |
|---|---|---|
| **插件入口** | `export function apply(ctx: Context, config)` | **Kernel Tier：** `async def apply(ctx: PluginContext)`；<br>**Stable Tier（日常默认）：** 声明式装饰器 `app = PluginApp()`（`@app.tool` / `@app.view` 等） |
| **可逆副作用与资源回收** | `Fiber` + `ctx.effect(() => cleanup)`，卸载时 **LIFO** 调用 `dispose()` | `PluginScope` 封装 `contextlib.AsyncExitStack`，注册钩子或 `ctx.on_close(fn)` 在 `scope.aclose()` 时严格 **LIFO** 回滚（见 [`scope.py`](../../../packages/tobi-harness/src/tobi_harness/plugins/scope.py)） |
| **服务抽象** | `ctx.provide('database')` / `Service` 单例 | `tobi-core` `Protocol` 服务缝（`GoalSignalProvider`、`ContextEngine`、`CostModel`、`ProviderTransport`） |
| **依赖与并发安全** | `inject: ['database']`（服务卸载时响应式休眠/重挂载） | `Stable Tier` 靠 `tobi-plugin-sdk` + `tobi-plugin-host` **物理隔离**：子进程崩溃自动拉起，安装前用 `--dry-run` 拦截依赖冲突 |

重点在于 **Tobi 刻意没有完全照搬 Cordis 单进程模型的三个工程理由**：

1. **Python 生态需要 Stable ABI 隔离（为什么日常不用 `apply(ctx)`）：**  
   TypeScript / Node 可以靠模块图与类型合并在单进程内优雅热替换；而 Python 一旦让社区插件直接 `import tobi_harness` 或混装 `httpx` / `pydantic` 到主环境，主程序一升级就会引发依赖地狱和内部属性耦合。因此 Tobi 把 `apply(ctx)` 留给 5% 的 Kernel 模块，而把 95% 的常见能力放进 `tobi-plugin-host` 子进程 + 只增不减的 `plugin_api = "1"` 线协议里。
2. **大模型 Prompt KV Cache 需要“冻结工具集”（为什么热重载分 `/reload` 与 `/reload --apply`）：**  
   在 Cordis 中，插件随时注册/卸载能力会立刻改变全局上下文；但如果 Agent 对话进行到一半时动态增删模型工具列表，云端大模型的 Prompt KV Cache 会整段失效、暴增延迟和费用。因此 Tobi 规定单个 `Thread` 内 **Frozen Toolset**：`/reload` 立刻刷新 UI/主题/命令且零 KV 惩罚；只有你主动执行 `/reload --apply` 时，才会在原地分叉出延续线程（保留全部历史、上下文压缩状态与沙箱）并重新冻结新工具。
3. **零信任默认防线（为什么有 `Host Env Scrubbing` 与 `core.*` 禁区）：**  
   插件能接管 AI 工具和桌面 UI，因此 Tobi 默认清洗宿主 LLM 密钥环境变量、用 `[secrets.*]` 精确分发，并把审批弹框（`core.*`）与外网直连（`connect-src 'none'`）锁死在内核边界内。

---

## 3. 按你的目标挑一章（全 9 章目录）

不知道先看哪篇？先从 [5 分钟快速上手](quickstart.md) 跑通第一个 `/hello`，然后按你想开发的插件类型直接选一章：

| 章节 | 插件类型 | 你会做出什么 | 串联的核心 API / 声明 |
|---|---|---|---|
| **入门** | [5 分钟快速上手](quickstart.md) | 极简 `/hello` 工具与命令 | `tobi plugin init` → `@app.tool` → `@app.command` → `/reload` |
| **第 1 章** | [纯数据主题插件](tutorials/themes.md) | 黑耳鸢暗色/浅色主题（零 Python） | `[[capabilities.themes]]` → `tokens` → `ansi`/`syntax` → `theme.override` |
| **第 2 章** | [知识包与 `@` 提及插件](tutorials/skills-and-mentions.md) | 团队规范包 + `@issue:` 实时上下文搜索 | `[capabilities.skills]` → `[[capabilities.mentions]]` → `@app.mention_provider` (`search`/`resolve`) |
| **第 3 章** | [后端工具、命令与 RPC 插件](tutorials/backend.md) | 带配置与密钥的「发布助手」 | `@app.tool`（`TurnMeta`）→ `[settings.*]` → `[secrets.*]` → `ctx.host` → `@app.command` → `@app.rpc` |
| **第 4 章** | [自动化触发器与投递插件](tutorials/automations.md) | CI 失败自动唤醒诊断并回写摘要 | `[[capabilities.triggers]]` + `@app.trigger` → `ctx.host.emit_trigger` → `[[capabilities.sinks]]` + `@app.sink` |
| **第 5 章** | [纯 Python 声明式 UI 与插槽树插件](tutorials/declarative-ui.md) | 零 JS 交互看板、侧边栏、设置小节与定制工具卡 | `@app.view` → `PluginUiTree` 19 原语 → `on_action` + `UiEffect` → `notify_ui_updated` → `keyed`/`chain` 插槽 |
| **第 6 章** | [沙箱 WebView 与桌宠伴侣插件](tutorials/webview-and-companions.md) | 自定义 `<canvas>` 画布与响应 Agent 状态的黑耳鸢桌宠 | `webview_slots` → `tobi:ready`/`theme`/`context` → `tobi:rpc` → `conversation.composer.above` + `tobi:activity` |
| **第 7 章** | [沙箱环境插件](tutorials/sandbox.md) | 从 `host_shared` 渐进升级到完整 `proxied` 云沙箱 | `SandboxBackend` + `SandboxSession` → `exec`/`cancel` → 5 基础 `fs_*` → 3 单 RTT 原语 → `git_*` / `checkpoint_*` |
| **第 8 章** | [测试、热重载、插件市场与 Kernel Tier](tutorials/marketplace.md) | 本地单元测试、发布 Git 市场与进入内核态 | `PluginApp` 测试助手 → `/reload --apply` → 锁定 SHA `index.json` → `PluginScope` (`async def apply(ctx)`) |
| **第 9 章** | [模型供应商与协议格式插件](tutorials/provider-plugin.md) | OAuth PKCE / Device Code 供应商与自定义线协议 | `[[capabilities.providers]]` → `ProviderPlugin` → `resolve_request`（档位 A）→ `stream_complete`（档位 B） |

- **全量速查表：** 开发时忘了某个字段名、插槽路径、19 种 UI 原语、48 个主题 Token 或错误码？直接翻 [插件参考手册（Plugin Reference）](reference.md)。

---

**下一页：** [5 分钟快速上手 →](quickstart.md)
