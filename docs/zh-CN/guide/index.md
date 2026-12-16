# Tobi 使用指南（User Guide）

> **语言版本：** 简体中文 · [English](../../guide/index.md) · 面向日常使用 **Tobi Desktop** 与 **`tobi` CLI** 的开发者与初学者  
> **想开发插件或对接协议？** 可继续查看 [插件开发指南](../plugins/index.md)、[CLI 与斜杠命令全表](../COMMANDS.md)、[自动化规范](../AUTOMATIONS.md) 与 [系统架构](../ARCHITECTURE.md)

**Tobi（黑耳鸢 / 鳶，*Milvus migrans lineatus*）** 是一个开源、模型无关的 **Coding Agent Harness（编程智能体工作台）**。它把 AI 对话、代码读写、命令执行、Diff 审查、沙箱隔离和上下文管理整合到同一套本地微内核里，你既可以在桌面端 **Tobi Desktop** 里可视化点选操作，也可以在终端用 **`tobi` CLI** 驱动，甚至让外部 IDE（如 Zed、JetBrains、Neovim）通过 `tobi acp` 直接接入。

无论你之前有没有用过这类工具，挑一条最适合你的路线开始，**5 分钟就能上手**。

---

## 30 秒分流：你属于哪一类用户？

| 你的背景 | 推荐阅读 | 你将学到什么 |
|---|---|---|
| **初次接触 Harness 类产品**<br>平时只用过网页聊天（如 ChatGPT/Claude 网页版）或编辑器自动补全，没用过终端/桌面编程 Agent | **[路线 A：新手入门指南（零门槛）→](beginners.md)** | 30 秒看懂 Harness 是什么、Desktop 首次 4 步引导、界面三栏认路、3 档安全护栏、一键回滚与防踩坑技巧 |
| **已经用过 Harness 类产品**<br>用过 Claude Code、Codex CLI/Desktop、OpenCode、Cursor / Windsurf Agent 等同类产品 | **[路线 B：老玩家快速迁移指南 →](migrating.md)** | 1 分钟概念对照、Tobi 独有的 KV 前缀冻结与可逆归档机制、诚实沙箱与费用遥测、无配置文件 GUI 全量设置、ACP 与 Worktree 实战 |
| **已经会用了，只想临时查一下** | **[一页速查卡（Cheatsheet）→](cheatsheet.md)** | Desktop 快捷键、高频斜杠命令、Settings 12 大分类定位、CLI 参数表 |

---

## 先选你的使用入口

Tobi 的桌面端、终端客户端和外部 IDE 插件共享同一个本地后台引擎（`tobi-app-server`），操作体验、命令列表和权限规则完全一致。

| 入口方式 | 适合人群与场景 | 核心特点 |
|---|---|---|
| **Tobi Desktop**（桌面应用，推荐日常主力） | 大多数开发者与新手 | 三栏工作台（线程导航 / 对话流 / Diff·文件·终端·浏览器侧栏），全图形化设置，无需记命令或手写 `config.toml` |
| **`tobi` CLI / TUI**（命令行与终端界面） | 终端重度用户、SSH 远程开发、CI 脚本 | 支持全屏 TUI、纯流式管道 `tobi -p`、`tobi attach` 多端实时同步与 `tobi daemon` 后台守护 |
| **`tobi acp`**（外部编辑器适配） | 习惯留在 Zed / JetBrains / Neovim 的用户 | 通过标准 Agent Client Protocol 接入同一套上下文与安全内核 |

> [!TIP]
> **Desktop 与 CLI 可以同时开着协同工作。**  
> 默认情况下，Tobi Desktop 和交互式 `tobi` 终端会自动连接本机共享的 `tobi-app-server`。你在终端跑着的任务，打开 Desktop 也能实时看到同一段流式输出和审批弹窗，两边谁先点确认都即时生效。

---

## 延伸阅读

- **写插件 / 扩展 Tobi：** [Tobi 插件开发中文教程](../plugins/index.md) · [插件参考手册](../plugins/reference.md)
- **完整技术规范：** [CLI 与命令参考 (`COMMANDS.md`)](../COMMANDS.md) · [通信协议 (`PROTOCOL.md`)](../PROTOCOL.md) · [自动化与守护进程 (`AUTOMATIONS.md`)](../AUTOMATIONS.md) · [内置浏览器安全 (`BROWSER.md`)](../BROWSER.md)
- **项目设计理念：** [README](../../../README.zh-CN.md) · [ARCHITECTURE](../ARCHITECTURE.md)
