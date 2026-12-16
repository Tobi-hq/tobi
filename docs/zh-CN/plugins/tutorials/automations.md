---
title: 第 4 章：自动化触发器与投递插件
description: 4.1 自动化事件闭环 → 4.2 [[capabilities.triggers]] 与 @app.trigger → 4.3 ctx.host.emit_trigger 防重唤醒 → 4.4 [[capabilities.sinks]] 与 @app.sink（含诚实花费报告）→ 4.5 绑定自动化任务 → 4.6 单测与参考插件。
---

# 第 4 章：自动化触发器与投递插件

> **语言版本：** **简体中文** · [English](../../../plugins/tutorials/automations.md)  
> **所属系列：** [Tobi 插件开发](../index.md) · **上一页：** [← 第 3 章：后端工具、命令与 RPC 插件](backend.md) · **下一页：** [第 5 章：纯 Python 声明式 UI 与插槽树插件 →](declarative-ui.md)

**本章实战目标：** 打造一个 **「CI 故障自动诊断与摘要回写（`acme/ci-hook`）」** 插件——当上游构建失败时发射 `plugin_event` 唤醒 Tobi 在隔离 Git 工作树里自动排查，跑完后再通过自定义接收器把 Diff 与开销摘要推回 CI 频道。

```text
外部告警 / @app.tool
   │
   ├── 4.2 [[capabilities.triggers]] + @app.trigger("acme.ci_failed")
   │
   ▼ 4.3 await ctx.host.emit_trigger(..., dedup_key=...)
Tobi 自动化引擎（在隔离 Git Worktree 中执行排查）
   │
   ▼ 4.4 [[capabilities.sinks]] + @app.sink("ci-comment")
回写 Slack / 飞书 / 企业微信 / CI 评论 (RunDeliveryPayload -> SinkResult)
```

---

## 4.1 自动化事件闭环：插件怎么和后台守护引擎配合？

与自己写一个 `while True` 轮询脚本不同，Tobi 的 **Automations**（规范见 [`docs/AUTOMATIONS.md`](../../../AUTOMATIONS.md)）把每一次后台运行都当作一条真实的 `Thread`（有独立 Git 工作树、Review Inbox 审阅流程、上下文压缩与费用账单）。

插件在里面扮演**两端接口**（类似操作系统里的“外部中断源” + “输出设备驱动”）：
- **输入端（Trigger）：** 定义事件类型并通过 `ctx.host.emit_trigger(...)` 唤醒匹配的后台自动化；
- **输出端（Sink）：** 实现 `@app.sink`，在自动化任务结束时接住结构化的 `RunDeliveryPayload` 投递出去。

---

## 4.2 第一步：声明并注册事件触发器（`@app.trigger`）

新建目录 `acme-ci-hook/`，先在 `tobi-plugin.toml` 中声明后端入口和 `[[capabilities.triggers]]`：

```toml
[plugin]
id = "acme/ci-hook"
name = "Acme CI Hook"
version = "0.1.0"
description = "上报 CI 失败事件唤醒自动化诊断，并回写运行摘要。"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.backend]
entry = "acme_ci.plugin:app"
tools = ["report_ci_failure"]

[[capabilities.triggers]]
event_type = "acme.ci_failed"
title = "CI 构建失败"
description = "当上游 CI 流水线失败时触发 Tobi 自动化诊断。"

[permissions]
network_hosts = ["ci.acme.example"]
```

在 `acme_ci/plugin.py` 中用 `@app.trigger` 补充 `payload_schema`，让前端创建自动化表单时知道这个事件会带哪些字段：

```python
from __future__ import annotations

from tobi_plugin_sdk import PluginApp

app = PluginApp()


@app.trigger(
    "acme.ci_failed",
    title="CI 构建失败",
    payload_schema={
        "type": "object",
        "properties": {
            "build_id": {"type": "string"},
            "branch": {"type": "string"},
        },
        "required": ["build_id"],
    },
)
async def on_ci_failed_schema() -> None:
    pass
```

---

## 4.3 第二步：发射防重触发事件（`ctx.host.emit_trigger`）

有了事件定义，接下来写一个能真正把事件打给 `tobi-app-server` 的工具（或者在你的轮询/Webhook 处理逻辑中调用同样的方法）：

```python
from tobi_plugin_sdk import ToolContext, ToolResult


@app.tool(
    name="report_ci_failure",
    description="将 CI 失败事件上报给 Tobi 自动化引擎。",
    input_schema={
        "type": "object",
        "properties": {"build_id": {"type": "string"}},
        "required": ["build_id"],
    },
)
async def report_ci_failure(ctx: ToolContext, args: dict) -> ToolResult:
    if ctx.host is not None:
        await ctx.host.emit_trigger(
            "acme.ci_failed",
            payload={"build_id": args["build_id"], "branch": "main"},
            dedup_key=f"ci:{args['build_id']}",
            workspace_root=ctx.workspace_root or None,
        )
    return ToolResult(ok=True, output=f"已触发 acme.ci_failed (build={args['build_id']})")
```

这里两个参数尤其关键：
- **`dedup_key`：** 幂等去重键。如果同一条 CI 告警短时间内重放了两次，自动化引擎会自动去重，避免同时起两条一模一样的后台修复线程。
- **`workspace_root`：** 指定该事件关联的仓库路径，便于只唤醒绑定在该项目下的自动化任务。

---

## 4.4 第三步：实现投递接收器（`@app.sink` 与诚实费用报告）

当自动化任务跑完（比如生成了一个补丁进入 `needs_review`），引擎会调用你注册的 `@app.sink` 把结果发出去。

1. 在 `tobi-plugin.toml` 中追加 `[[capabilities.sinks]]` 与默认渠道设置：

```toml
[[capabilities.sinks]]
sink_id = "ci-comment"
title = "回写 CI 摘要"
description = "将自动化运行摘要、Diff 统计与花费投递回 CI 评论。"

[settings.default_channel]
type = "string"
title = "默认通知频道"
default = "#ci-alerts"
```

2. 在 `acme_ci/plugin.py` 中接入 `SinkContext`、`RunDeliveryPayload` 与 `SinkResult`：

```python
from tobi_plugin_sdk import RunDeliveryPayload, SinkContext, SinkResult


@app.sink("ci-comment", title="回写 CI 摘要")
async def deliver_ci_comment(ctx: SinkContext, payload: RunDeliveryPayload) -> SinkResult:
    # 优先读取单条自动化任务的 sink 配置，缺省时回落到插件全局设置
    channel = ctx.config.get("channel") or ctx.get_setting("default_channel", "#ci-alerts")

    # 诚实费用报告：当 pricing_source 回落到 estimated_ratio 时 cost_usd 为 None，切勿编造美元数字
    cost_note = (
        f"${payload.cost_usd:.4f}"
        if payload.cost_usd is not None
        else f"未估算 ({payload.pricing_source or 'n/a'})"
    )

    return SinkResult(
        ok=True,
        message=(
            f"已投递 run {payload.run_id} ({payload.status}) 到 {channel} · "
            f"+{payload.diff_add}/-{payload.diff_del} · {cost_note}"
        ),
    )
```

> [!IMPORTANT]
> **诚实花费与遥测原则：** Tobi 在无法确认精确计价（如 `pricing_source == "estimated_ratio"`）时，会把 `payload.cost_usd` 设为 `None`。请在你的 Sink 模版里始终判断 `is not None`，不要自己按 Token 数瞎乘一个 `$` 金额写进外部评论里。

---

## 4.5 第四步：在自动化配置中把触发器和投递器串起来

插件装好并启用后，用户或团队就可以在 Tobi Desktop 的 **自动化（Automations）** 页面，或在仓库的 `.tobi/automations/*.toml`（需经 SHA-256 信任确认后生效）里把这两端连上：

```toml
name = "CI 失败自动排查"
prompt = "根据触发载荷拉取失败日志，定位根因并在隔离工作树中给出最小修复补丁。"

[trigger]
kind = "plugin_event"
event_type = "acme.ci_failed"

[[delivery.sinks]]
sink_id = "ci-comment"
config = { channel = "#ci-alerts" }
```

---

## 4.6 本地单测与参考插件

不需要启动完整守护进程，直接在本地验证 `@app.sink` 逻辑：

```python
import pytest
from acme_ci.plugin import app


@pytest.mark.asyncio
async def test_deliver_ci_comment() -> None:
    res = await app.deliver_sink(
        "ci-comment",
        {
            "run_id": "run_42",
            "status": "needs_review",
            "summary": "已修复空指针问题",
            "diff_add": 12,
            "diff_del": 3,
            "cost_usd": None,
            "pricing_source": "estimated_ratio",
        },
        config={"channel": "#build-ops"},
    )
    assert res.ok
    assert "#build-ops" in res.message
    assert "未估算" in res.message
```

> **官方黄金参考插件：** 见 [`plugins/golden-v1/golden-automation-hook/`](../../../../plugins/golden-v1/golden-automation-hook/)，包含完整的触发器、投递接收器与自动化测试。

---

**上一页：** [← 第 3 章：后端工具、命令与 RPC 插件](backend.md) · **下一页：** [第 5 章：纯 Python 声明式 UI 与插槽树插件 →](declarative-ui.md)
