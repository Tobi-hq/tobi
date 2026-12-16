---
title: 5 分钟快速上手
description: 从零初始化、安装、测试并热重载你的第一个 Python 插件，理解 tobi-plugin-sdk 与 tobi-plugin-host 的升级隔离边界及 /reload 双模式机制。
---

# 5 分钟快速上手

我们来从零做一个极简插件：给 Tobi 增加一个 `/hello` 斜杠命令和一个供模型调用的 `hello` 工具。全程不需要折腾脚手架仓库，不需要安装 Node.js，也不用手动写服务连接代码。

## 1. 生成插件骨架

在你喜欢的目录下执行 `tobi plugin init`：

```bash
tobi plugin init my-hello-plugin
cd my-hello-plugin
```

命令会自动创建 3 个干净的文件：

```text
my-hello-plugin/
├── tobi-plugin.toml
└── my_hello_plugin/
    ├── __init__.py
    └── plugin.py
```

## 2. 查看清单与插件代码

打开 `tobi-plugin.toml`。它负责告诉 Tobi 插件的身份信息、运行层级（`"stable"`）、暴露的能力以及申请的权限：

```toml
[plugin]
id = "local/my-hello-plugin"
name = "My Hello Plugin"
version = "0.1.0"
description = "Starter Tobi plugin"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.backend]
entry = "my_hello_plugin.plugin:app"
tools = ["hello"]
commands = ["hello"]

[permissions]
fs_read = false
fs_write = false
network_hosts = []
spawn_subprocesses = false
sandbox_exec = false
rpc_read_thread = false
rpc_write_thread = false
kernel_in_process = false
```

再看看 `my_hello_plugin/plugin.py` —— 大约 25 行清晰的异步 Python 代码：

```python
from __future__ import annotations

from tobi_plugin_sdk import CommandContext, CommandResult, PluginApp, ToolContext, ToolResult

app = PluginApp()


@app.tool(
    name="hello",
    description="Greet someone by name from the starter plugin.",
    input_schema={
        "type": "object",
        "properties": {"name": {"type": "string", "description": "要问候的对象名字"}},
    },
)
async def hello_tool(ctx: ToolContext, args: dict) -> ToolResult:
    target = args.get("name") or "world"
    return ToolResult(ok=True, output=f"Hello, {target}! (workspace: {ctx.workspace_root})")


@app.command(name="hello", description="运行入门插件的 /hello 命令。")
async def hello_cmd(ctx: CommandContext, args: str = "") -> CommandResult:
    target = args.strip() or "world"
    return CommandResult(ok=True, output=f"Hello from my-hello-plugin, {target}!")
```

## 3. 本地安装并试用

用 `--local` 安装当前目录（`-y` 表示确认授予 `[permissions]` 中声明的权限）：

```bash
tobi plugin install --local . -y
tobi plugin list
```

接着启动一个**新会话**（运行 `tobi`），试试两种交互方式：

- 输入 `/hello Tobi` —— 直接执行 `@app.command` 处理函数（不消耗 LLM Token）。
- 或者对模型说：*“用 `hello` 工具向 Ada 问好。”*

## 4. 不丢对话上下文的热重载（`/reload`）

为了保持大模型 Prompt KV Cache 稳定不失效，Tobi 会在创建线程（`Thread`）时冻结工具列表和静态前缀（`AGENTS.md`、`.tobi/rules/`），即 **Frozen Toolset per Thread** 机制。当你修改或安装了插件后，有两种零心智负担的刷新方式：

- **`/reload`**（别名 `/reload-plugins`）—— 立即干净重启插件运行时，同步主题、UI 插槽与命令，且对当前会话的 KV Cache **零惩罚（Zero KV Penalty）**。在微调主题、UI 视图或现有工具的内部实现时最省成本。
- **`/reload --apply`**（内部调用 `thread.reload`）—— 当你新增了工具或修改了 `AGENTS.md`，希望它们在**当前对话**中立刻生效，又不想用 `/clear` 清空聊天记录时，执行 `/reload --apply` 会无缝分叉出一个延续线程（Continuation Thread）：完整保留历史对话、上下文压缩状态以及当前绑定的沙箱会话，同时重新冻结最新的工具集与静态前缀（原线程保持不可变）。
  *(小彩蛋：如果你写代码期间云端模型的 KV Cache TTL 已经自然过期，`ttl_expired` 为 `true`，此时重新冻结也是零额外成本——`kv_penalty_free: true`！)*

> [!TIP]
> 在 **Tobi Desktop** 的插件管理页（Plugins）中，只要当前有激活线程，你也可以直接点击 **Apply to current thread** 按钮一键完成 `thread.reload`。

---

## 为什么 Tobi 要拆出 `tobi-plugin-sdk` + `tobi-plugin-host`？

*(一句话总结：“写一次 Python 代码，Tobi 后续升级不容易把你的插件搞挂。”)*

很多 Python Agent 框架会让插件直接 `import` 内部引擎类，并直接 `pip install` 进主程序环境里。这很快会引发两个痛点：

1. **依赖地狱：** 你的插件依赖 `httpx==0.28`，Tobi 下个版本升到了 `0.29`，或者另一个插件拉入了冲突的间接依赖，整个环境直接无法启动。
2. **内部耦合：** 一旦插件碰了 `ServerKernel` 等内部类，主程序每次架构重构都可能把社区插件弄坏。

Tobi 用**两道清晰边界**彻底解决了这个问题：

```text
┌─────────────────────────────┐         Plugin Wire Protocol v1          ┌──────────────────────────────────┐
│  tobi-app-server            │ ◄───── (基于 stdio 的 JSON-RPC 2.0) ────► │  tobi-plugin-host                │
│  核心 Python 运行环境        │                                          │  共享插件环境 (~/.tobi/plugin-env/)│
│  (tobi-core, tobi-harness)  │   • 协议字段只增不减                      │  • 只装 tobi-plugin-sdk 和插件依赖 │
└─────────────────────────────┘   • 双方自动忽略未知字段                  │  • 宿主 LLM 密钥默认清洗隔离      │
                                  • 进程崩溃可自动重启，不丢用户对话        └──────────────────────────────────┘
```

- **全局总共只有两套 Python 环境——绝不为每个插件建一个 venv：** 核心内核依赖留在核心环境里；所有 Stable Tier 插件统一跑在独立子进程 `tobi-plugin-host`（共享 `~/.tobi/plugin-env/`）中。
- **零依赖极速通道 + 安装前冲突预检：** 如果你的插件只依赖 `tobi-plugin-sdk`，Tobi 会直接将其加入 `sys.path`，零安装耗时；如果声明了第三方 PyPI 包，安装前会自动运行 `--dry-run` 冲突检测，发现冲突立即拒绝，绝不污染现有环境。
- **崩溃与升级隔离：** 插件只允许导入 `tobi_plugin_sdk`（仅依赖标准库 + Pydantic v2）。就算插件不小心触发致命异常或 `sys.exit()`，`tobi-plugin-host` 也会自动拉起恢复，用户当前对话安然无恙。

> [!TIP]
> 想从更高视角理解这套微内核 OS 分层，以及它与社区 **Cordis**（`Context` / `Service` / `effect` / `dispose`）的异同？请参阅目录页 [Tobi 微内核 OS 心智模型与 Cordis 对比](index.md)。

---

**上一页：** [← Tobi 插件开发](index.md) · **下一页：** [第 1 章：纯数据主题插件 →](tutorials/themes.md)
