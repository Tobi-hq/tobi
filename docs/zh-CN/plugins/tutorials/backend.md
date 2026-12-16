---
title: 第 3 章：后端工具、命令与 RPC 插件
description: 3.1 后端三件套与 HostClient → 3.2 最小 @app.tool 与 TurnMeta → 3.3 [settings.*] 强类型表单 → 3.4 [secrets.*] 白名单密钥 → 3.5 ctx.host 流式与线程读取 → 3.6 @app.command 与 @app.rpc → 3.7 单测与热重载。
---

# 第 3 章：后端工具、命令与 RPC 插件

> **语言版本：** **简体中文** · [English](../../../plugins/tutorials/backend.md)  
> **所属系列：** [Tobi 插件开发](../index.md) · **上一页：** [← 第 2 章：知识包与 `@` 提及插件](skills-and-mentions.md) · **下一页：** [第 4 章：自动化触发器与投递插件 →](automations.md)

**本章实战目标：** 一步步写出一个真实可用的 **「Acme 发布助手（`acme/release-helper`）」**——从最简单的一个工具开始，依次挂上强类型配置、受控密钥、宿主系统调用（流式进度 + 日志 + 线程元信息），最后补齐人类斜杠命令与前端自定义 RPC。

```text
PluginApp()
   ├── 3.2 @app.tool      ──► 给大模型调用的动作（返回 ToolResult + 可选 TurnMeta）
   ├── 3.3 [settings.*]   ──► 自动生成的桌面端设置表单 + CLI configure
   ├── 3.4 [secrets.*]    ──► 应对宿主 Env 脱敏的白名单密钥注入
   ├── 3.5 ctx.host       ──► 调宿主“系统调用”：emit_stream_chunk / log / read_thread
   └── 3.6 @app.command & @app.rpc ──► 人类斜杠命令 + ext.<publisher>.<name>.* 接口
```

---

## 3.1 后端插件的心智模型：为什么都收口在 `PluginApp`？

在操作系统视角下，后端插件就是运行在独立子进程 `tobi-plugin-host` 中的**用户态守护服务**：

- **三个对外端口：** `@app.tool`（给 AI 模型用）、`@app.command`（给人类用，CLI / Desktop / Web / ACP 自动同步）、`@app.rpc`（给你自己的前端 UI 或脚本用）。
- **一条回到内核的系统调用通道：** `ctx.host`（`HostClient`），所有与主程序通信的动作（推送流式进度、打日志、只读当前线程）都必须经此受控通道完成。
- **与 Cordis 的对比：** 在 Cordis 里，你可能通过 `ctx.on(...)` 挂载命令并直接读写同一个进程里的变量；而在 Tobi 中，你把能力注册到 `PluginApp`，由 `tobi-plugin-host` 跨进程托管——就算第三方依赖把当前插件搞崩溃了，也不会拖垮用户正在进行的对话。

---

## 3.2 第一步：写一个最小 `@app.tool`（含 `TurnMeta` 提示）

先只关心一件事：注册一个能被模型调用的 `publish_release_note` 工具。

**`tobi-plugin.toml`（最小骨架）：**

```toml
[plugin]
id = "acme/release-helper"
name = "Acme Release Helper"
version = "0.1.0"
description = "生成发布说明并推送到内部发布系统。"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.backend]
entry = "acme_release.plugin:app"
tools = ["publish_release_note"]

[permissions]
```

**`acme_release/plugin.py`（v1：仅一个工具）：**

```python
from __future__ import annotations

from tobi_plugin_sdk import PluginApp, ToolContext, ToolResult

app = PluginApp()


@app.tool(
    name="publish_release_note",
    description="将版本发布说明提交到 Acme 发布系统。",
    input_schema={
        "type": "object",
        "properties": {
            "version": {"type": "string", "description": "SemVer 版本号，例如 1.4.0"},
            "summary": {"type": "string", "description": "Markdown 格式发布摘要"},
        },
        "required": ["version", "summary"],
    },
)
async def publish_release_note(ctx: ToolContext, args: dict) -> ToolResult:
    return ToolResult(
        ok=True,
        output=f"已准备 {args['version']} 的发布说明（工作区：{ctx.workspace_root or 'local'}）。",
        data={"version": args["version"]},
    )
```

> [!TIP]
> **如果工具修改了磁盘文件，记得传 `TurnMeta`：** 只要你的 `@app.tool` 改动了工作区文件，就在返回的 `ToolResult` 里加上 `is_edit=True, file_paths=["CHANGELOG.md"]`。Tobi 的 **`CompactContextEngine` 上下文引擎** 会直接记录这些结构化编辑轨迹，而不靠脆弱的命令行正则猜语义。

---

## 3.3 第二步：加上 `[settings.*]` 强类型配置与自动设置页

不同团队的默认发布通道（`staging` / `canary` / `production`）和最大条目数不一样，总不能写死在代码里。只需在 `tobi-plugin.toml` 添加 `[settings.*]`：

```toml
[settings.default_channel]
type = "string"
title = "默认发布通道"
description = "调用工具未指定通道时使用此默认值。"
default = "staging"
enum = ["staging", "canary", "production"]

[settings.max_items]
type = "integer"
title = "最大更新条目数"
default = 20
minimum = 1
maximum = 100
```

加完后 **无需写任何 UI 代码**：
1. **Tobi Desktop** 的插件设置页会自动渲染出下拉选框与数字校验框；
2. 用户也能在命令行直接配置：
   ```bash
   tobi plugin configure acme/release-helper default_channel=production max_items=50
   ```
   *(同样支持 `--set default_channel=production --set max_items=50`。)*
3. 在插件函数里用一行 `ctx.get_setting(...)` 读取，同时把 `"channel"` 加进可选入参让模型按需覆盖：

```python
channel = args.get("channel") or ctx.get_setting("default_channel", "staging")
```

---

## 3.4 第三步：加上 `[secrets.*]` 应对宿主环境变量脱敏

接下来我们要往 `releases.acme.example` 发请求，需要 Bearer Token。

> [!WARNING]
> **宿主环境变量脱敏（Host Env Scrubbing）：** `tobi-plugin-host` 启动插件前会主动清空宿主进程里的敏感环境变量（如 `OPENAI_API_KEY`、`ANTHROPIC_API_KEY`、`GEMINI_API_KEY`、`AWS_*`、`GITHUB_TOKEN` 等）。**不要依赖 `os.environ` 读取凭证**，请始终在 `[secrets.*]` 中显式声明！

1. 在 `tobi-plugin.toml` 中申请权限和密钥槽位：

```toml
[permissions]
network_hosts = ["releases.acme.example"]

[secrets.RELEASE_API_TOKEN]
title = "发布系统 Token"
description = "用于访问 releases.acme.example 的 Bearer Token。"
required = true
env_hint = "ACME_RELEASE_TOKEN"
```

2. 用户填写后，Tobi 会把值存进 `0600` 权限的 `~/.tobi/credentials.json`，并**仅注入给声明了该 key 的插件**（`plugin.secrets.status` 状态接口永远不返回明文）。你在函数开头这样安全取出并给出友好提示：

```python
token = ctx.get_secret("RELEASE_API_TOKEN")
if not token:
    return ToolResult(
        ok=False,
        error="缺少密钥 RELEASE_API_TOKEN，请在 Tobi Desktop 插件设置或通过 plugin.secrets.set 配置。",
        exit_code=1,
    )
```

---

## 3.5 第四步：接通 `ctx.host`（流式进度、日志与只读线程）

发布动作可能要跑几秒钟。我们通过 `ctx.host`（`HostClient`）向宿主发起三类“系统调用”：

1. **`emit_stream_chunk`**：在工具执行过程中向 CLI / Desktop 实时吐出进度流；
2. **`log`**：向 `tobi-app-server` 输出结构化调试日志（用 `tobi -d plugins` 可见）；
3. **`read_thread`**：读取当前对话线程标题等只读元信息（注意：**必须**先在 `[permissions]` 中把 `rpc_read_thread = true`，否则会抛出 `PermissionError`）。

更新 `[permissions]` 与依赖声明后：

```toml
[plugin]
dependencies = ["tobi-plugin-sdk>=1.0,<2.0", "httpx>=0.27,<1.0"]

[permissions]
network_hosts = ["releases.acme.example"]
rpc_read_thread = true
```

把刚才的 `publish_release_note` 串成完整版：

```python
@app.tool(
    name="publish_release_note",
    description="将版本发布说明提交到 Acme 发布系统。",
    input_schema={
        "type": "object",
        "properties": {
            "version": {"type": "string", "description": "SemVer 版本号，例如 1.4.0"},
            "summary": {"type": "string", "description": "Markdown 格式发布摘要"},
            "channel": {"type": "string", "description": "可选：覆盖默认发布通道"},
        },
        "required": ["version", "summary"],
    },
)
async def publish_release_note(ctx: ToolContext, args: dict) -> ToolResult:
    channel = args.get("channel") or ctx.get_setting("default_channel", "staging")
    token = ctx.get_secret("RELEASE_API_TOKEN")
    if not token:
        return ToolResult(
            ok=False,
            error="缺少密钥 RELEASE_API_TOKEN，请在 Tobi Desktop 插件设置或通过 plugin.secrets.set 配置。",
            exit_code=1,
        )

    if ctx.host is not None:
        await ctx.host.emit_stream_chunk(
            f"正在发布 {args['version']} 到 {channel}...\n",
            stream="progress",
            call_id=ctx.call_id or None,
            thread_id=ctx.thread_id or None,
        )
        await ctx.host.log("publish_release_note invoked", level="info", channel=channel)

    thread_meta = (
        await ctx.host.read_thread(ctx.thread_id)
        if ctx.host is not None and ctx.thread_id
        else {}
    )
    title = thread_meta.get("title") or ctx.thread_id or "local"

    return ToolResult(
        ok=True,
        output=f"已将 {args['version']} 发布到 '{channel}'（来源线程：{title}）。",
        data={"version": args["version"], "channel": channel},
    )
```

---

## 3.6 第五步：加上 `@app.command` 与 `@app.rpc`

同一个 `PluginApp` 上，再挂上给人类直接输入的 `/release-note`（别名 `/rn`）以及给后续前端面板调用的 JSON-RPC：

1. 在 `tobi-plugin.toml` 的 `[capabilities.backend]` 里补上 `commands` 和可选的 `rpc_namespace`：

```toml
[capabilities.backend]
entry = "acme_release.plugin:app"
tools = ["publish_release_note"]
commands = ["release-note"]
# 省略时默认就是 "ext.<publisher>.<name>" -> "ext.acme.release-helper"
rpc_namespace = "ext.acme.release-helper"
```

2. 在 `acme_release/plugin.py` 末尾追加两个装饰器（记得从 `tobi_plugin_sdk` 导入 `CommandContext`、`CommandResult`、`RpcContext`）：

```python
from tobi_plugin_sdk import CommandContext, CommandResult, RpcContext


@app.command(
    name="release-note",
    description="查看当前发布助手配置。",
    aliases=("rn",),
)
async def release_note_cmd(ctx: CommandContext, args: str = "") -> CommandResult:
    channel = ctx.get_setting("default_channel", "staging")
    max_items = ctx.get_setting("max_items", 20)
    has_token = bool(ctx.get_secret("RELEASE_API_TOKEN"))
    return CommandResult(
        ok=True,
        output=(
            f"Release Helper — channel={channel}, max_items={max_items}, "
            f"token_configured={has_token}, args={args!r}"
        ),
    )


@app.rpc("preview")
async def preview_rpc(ctx: RpcContext, params: dict) -> dict:
    """对外暴露为 ext.acme.release-helper.preview。"""
    return {
        "channel": ctx.get_setting("default_channel", "staging"),
        "max_items": ctx.get_setting("max_items", 20),
        "echo": params,
    }
```

---

## 3.7 单测、`/reload --apply` 与参考插件

1. **毫秒级本地测试：**

   ```python
   import pytest
   from acme_release.plugin import app


   @pytest.mark.asyncio
   async def test_release_helper() -> None:
       cmd = await app.call_command("release-note", "dry-run")
       assert cmd.ok
       rpc = await app.call_rpc("preview", {"version": "1.4.0"})
       assert rpc["channel"] == "staging"
   ```

2. **什么时候用 `/reload`，什么时候用 `/reload --apply`？**
   - 如果你**只改了工具或命令的函数体逻辑**，输入 `/reload` 即可生效（零 KV 惩罚）。
   - 如果你**新增了一个 `@app.tool` 或改了工具参数 schema**，希望它立刻出现在当前对话里，请执行 **`/reload --apply`**（保留对话记录与沙箱的同时重新冻结最新工具集）。
3. **官方黄金参考插件：** 见 [`plugins/golden-v1/golden-backend/`](../../../../plugins/golden-v1/golden-backend/)。

---

**上一页：** [← 第 2 章：知识包与 `@` 提及插件](skills-and-mentions.md) · **下一页：** [第 4 章：自动化触发器与投递插件 →](automations.md)
