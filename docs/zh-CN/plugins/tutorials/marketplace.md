---
title: 第 8 章：测试、热重载、插件市场与 Kernel Tier
description: 8.1 PluginApp 本地单测速查 → 8.2 /reload 与 /reload --apply 排错 → 8.3 联邦 Git 插件市场与 SHA 锁定 → 8.4 权限变更 Diff 审核 → 8.5 何时进入 Kernel Tier（对照 Cordis 理解 PluginScope）→ 8.6 FAQ。
---

# 第 8 章：测试、热重载、插件市场与 Kernel Tier

> **语言版本：** **简体中文** · [English](../../../plugins/tutorials/marketplace.md)  
> **所属系列：** [Tobi 插件开发](../index.md) · **上一页：** [← 第 7 章：沙箱环境插件](sandbox.md) · **下一页：** [插件参考手册 →](../reference.md)

写完插件后，怎样在本地几毫秒测完所有能力、打包发布给社区，并在极少数需要深入微内核时切到 **Kernel Tier**？这是全系列的最后一章。

---

## 8.1 全能力 `PluginApp` 本地单元测试速查（无需启动服务端）

`PluginApp` 内置了完整的异步测试方法，配合 `pytest` 不需要起 `tobi-app-server` 也不需要拉起子进程：

| 测试对象 | 对应测试方法 | 示例 |
|---|---|---|
| `@app.tool` | `await app.call_tool(name, args, ctx=...)` | `res = await app.call_tool("hello", {"name": "Tobi"})` |
| `@app.command` | `await app.call_command(name, args, ctx=...)` | `cmd = await app.call_command("release-note", "")` |
| `@app.rpc` | `await app.call_rpc(method, params, ctx=...)` | `out = await app.call_rpc("preview", {"v": "1.0"})` |
| `@app.view` | `await app.render_view(view_id, ctx=...)` | `tree = await app.render_view("build-status")` |
| `@app.view` 动作 | `await app.handle_view_action(view_id, action, ctx=...)` | `resp = await app.handle_view_action("build-status", {"action_id": "refresh"})` |
| `@app.sink` | `await app.deliver_sink(sink_id, payload, config=...)` | `res = await app.deliver_sink("ci-comment", {"run_id": "r1"})` |
| `@app.mention_provider` | `await app.search_mentions(prefix, query)` / `resolve_mention(prefix, item_id)` | `items = await app.search_mentions("issue", "101")` |

---

## 8.2 本地联调与热重载工作流（`tobi -d plugins` & `/reload`）

1. **本地开发模式安装：**
   ```bash
   tobi plugin install --local ./my-plugin -y
   ```
2. **改完代码后的两种热重载姿势：**
   - **`tobi plugin reload` 或对话内 `/reload`（零 KV 惩罚）：** 先排空正在执行中的插件请求，再干净重启 `tobi-plugin-host` 子进程（绝不依赖易留脏状态的 `importlib.reload()`）。主题、UI 面板、斜杠命令、工具内部逻辑立刻生效，当前对话 KV Cache 纹丝不动。
   - **对话内 `/reload --apply`（调用 `thread.reload`）：** 当你**新增了工具、删改了工具参数 schema 或改了 `SKILL.md` / `AGENTS.md`**，执行它会原地分叉出一条无缝延续线程——完整继承历史对话、上下文压缩状态和当前沙箱会话，同时重新冻结最新工具集。（若云端 KV TTL 本身已过期，连这步也是零额外成本。）
3. **打开插件调试日志：**
   ```bash
   tobi -d plugins
   ```
   插件内调用 `await ctx.host.log("...", level="debug", step="fetch")` 的所有结构化日志都会集中出现在这里。

---

## 8.3 发布到联邦 Git 插件市场

Tobi 没有中心化单点商店，而是采用和 Homebrew Tap 一样的**联邦 Git 市场模式**：**任何根目录带有 `index.json` 的 Git 仓库**（无论在 GitHub 还是公司内网 GitLab）都能直接作为插件市场源。

**最小 `index.json`（`schema_version = "1"`）：**

```json
{
  "schema_version": "1",
  "source_name": "Acme 内部插件市场",
  "updated_at": "2026-12-14T00:00:00Z",
  "plugins": [
    {
      "id": "acme/release-helper",
      "name": "Acme Release Helper",
      "publisher": "acme",
      "summary": "生成发布说明并推送到内部发布系统。",
      "license": "Apache-2.0",
      "trust_tier": "community",
      "capabilities": ["backend"],
      "tags": ["release", "workflow"],
      "homepage": "https://github.com/acme/tobi-release-helper",
      "icon": "assets/logo.svg",
      "latest": "0.1.0",
      "versions": {
        "0.1.0": {
          "plugin_api": "1",
          "tier": "stable",
          "python_requires": ">=3.11",
          "source": {
            "kind": "git",
            "url": "https://github.com/acme/tobi-release-helper.git",
            "commit": "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678",
            "subdir": "."
          },
          "sha256_manifest": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
          "permissions": {
            "network_hosts": ["releases.acme.example"],
            "rpc_read_thread": true
          }
        }
      }
    }
  ]
}
```

> [!CAUTION]
> **每个发布版本必须不可变锁定（Pinning）！**  
> `marketplace.sync` 与 `plugin.install` 会直接拒绝只写了分支名（如 `"main"`）而缺少 **40 位十六进制 `commit` SHA** 的 Git 源；若使用 `wheel` / `tarball`，必须提供 HTTPS `url` 和 **64 位十六进制 `sha256`** 摘要，防止供应链静默篡改。

> [!TIP]
> **可选插件 Logo（`icon`）**：在 `tobi-plugin.toml` 的 `[plugin]` 中与 `index.json` 里均可配置 `icon = "assets/logo.svg"`，推荐方形 `.svg` / `.png`（≤ 256 KiB），也支持 `https://` URL 或 Material 图标名。相对路径在市场页会自动按固定的 `commit` SHA 解析为 GitHub/GitLab raw 图片地址，本地安装与检查时会转为安全的 base64 data URI。

用下面四条命令就能把你的市场源挂到 Tobi 上验证安装：

```bash
tobi marketplace add acme https://github.com/acme/tobi-marketplace.git
tobi marketplace sync acme
tobi marketplace search release --capability backend
tobi plugin install acme/release-helper --source acme -y
```

---

## 8.4 权限声明与升级审核（Permission Diff）

- 安装前，Tobi 会向用户展示完整的 `[permissions]` 清单与 `[secrets.*]` 说明。
- 插件发布新版本升级时，如果新增了权限（例如从不联网变成了要求访问某个 `network_hosts`，或开启 `sandbox_exec`），Tobi 会自动弹出**权限变更对比（Permission Diff）**要求用户二次审批，绝不静默提权。

---

## 8.5 进阶：什么时候才需要进入 Kernel Tier（`tier = "kernel"`）？

大约 **95%** 的插件用 **Stable Tier**（前面第 1~7 章的全部内容）就能写得又稳又长久——Tobi 升级时基本不会把你的插件搞坏。

只有当你真的要替换或挂钩 **Tobi 微内核自身的核心引擎** 时，才需要声明 `tier = "kernel"`：
- 注入自定义 `GoalSignalProvider`（在不消耗 Token 的前提下为 `CompactContextEngine` 提供任务阶段边界信号）；
- 扩展或替换 `ContextEngine`、`CostModel`、`ModelCapabilityProfile` 或 `ProviderTransport`；
- 在模型请求前后挂载进程内同步中间件钩子（`tools/pre-execute`、`llm/before-request`、`llm/after-response`）。

**还记得我们在 [目录页（OS 模型与 Cordis 对比）](../index.md) 梳理过的机制吗？**  
Tobi 的 **Kernel Tier** 正好就是 Cordis `apply(ctx)` / `Fiber` / `dispose()` 模型在 Python `asyncio` 中的严谨复现，由 [`PluginScope`](../../../../packages/tobi-harness/src/tobi_harness/plugins/scope.py)（基于 `contextlib.AsyncExitStack`）保证所有钩子、提供者和异步资源在卸载时按 **LIFO（后进先出）** 严格回收：

```python
from __future__ import annotations

from typing import Any


async def apply(ctx: Any) -> None:
    """Kernel Tier 入口：对应 Cordis 的 apply(ctx)，所有注册自动纳入 PluginScope 栈。"""

    async def before_request(payload: dict[str, Any], nxt: Any) -> Any:
        # 类似中间件洋葱圈，修改/记录请求后交给下一环
        return await nxt(payload)

    ctx.register_hook("llm/before-request", before_request)
    ctx.on_close(lambda: None)  # 对应 Cordis 的 ctx.effect(() => cleanup)
```

- 在 `tobi-plugin.toml` 中必须显式标注 `tier = "kernel"`、`tobi_core_requires = ">=0.1,<0.2"` 与 `[permissions].kernel_in_process = true`。
- 官方内置内核插件参考：[`plugins/plan-mode/`](../../../../plugins/plan-mode/)（利用 `PluginContext` 注册 `GoalSignalProvider` 与 `ToolProvider` 的完整范例），底层协议详情见 [PLUGINS.md §1.2](../../../PLUGINS.md#12-two-explicit-runtime-tiers)。

---

## 8.6 常见踩坑 FAQ

- **问：执行了 `/reload`，为什么当前对话里的模型还是没看到新加的工具？**  
  答：因为每个线程都会锁定工具集（Frozen Toolset per Thread）以保住 Prompt KV Cache。在对话里输 **`/reload --apply`** 即可不丢记录和沙箱立即启用新工具；或者开新会话 / `/clear`。
- **问：为什么插件里 `os.environ.get("OPENAI_API_KEY")` 是 `None`？**  
  答：`tobi-plugin-host` 启动前会清洗宿主密钥环境变量。请在 `[secrets.*]` 中声明需要用到的密钥并用 `ctx.get_secret("...")` 读取。
- **问：为什么 WebView 里的 `fetch()` 总是被拦截？**  
  答：WebView 强制运行在 `connect-src 'none'` 与 `<iframe sandbox="allow-scripts">` 下。把外部请求放进 Python `@app.rpc`，前端走 `tobi:rpc` 桥接即可。
- **问：为什么 `tobi marketplace sync` 报错说缺少锁定信息？**  
  答：检查 `git` 源是否填了完整的 40 位十六进制 `commit` SHA（不能只写 `"main"`），以及 `[plugin].id` 是否严格是小写的 `<publisher>/<name>`。

---

**上一页：** [← 第 7 章：沙箱环境插件](sandbox.md) · **下一页：** [插件参考手册 →](../reference.md)
