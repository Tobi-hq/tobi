---
title: 第 5 章：纯 Python 声明式 UI 与插槽树插件
description: 5.1 为什么优先声明式 UI → 5.2 最小 @app.view 面板 → 5.3 布局与展示原语 → 5.4 表单交互 on_action 与 UiEffect → 5.5 后台主动推送 notify_ui_updated → 5.6 层级化插槽树（side_panel / settings.section / keyed / chain / core.* 禁区）→ 5.7 单测与参考插件。
---

# 第 5 章：纯 Python 声明式 UI 与插槽树插件

> **语言版本：** **简体中文** · [English](../../../plugins/tutorials/declarative-ui.md)  
> **所属系列：** [Tobi 插件开发](../index.md) · **上一页：** [← 第 4 章：自动化触发器与投递插件](automations.md) · **下一页：** [第 6 章：沙箱 WebView 与桌宠伴侣插件 →](webview-and-companions.md)

**本章实战目标：** 用纯 Python（零 HTML/CSS/JS）写出一个 **「构建监控面板（`acme/build-monitor`）」**——从最简单的几行状态卡片出发，逐步加上表格/进度条、表单按钮交互、后台主动推送刷新，最后学会把它挂载到右侧固定栏、系统设置分组或定制指定工具卡片，同时避开受保护核心插槽。

```text
@app.view("build-status", slot=...)
   ├── 5.2 render(ctx) -> PluginUiTree               (最小只读界面)
   ├── 5.3 stack / row / card / progress / table ... (组合 19 种封闭原语)
   ├── 5.4 on_action(ctx, action) -> UiActionResponse(表单状态 + UiEffect 提示)
   ├── 5.5 ctx.host.notify_ui_updated(...)           (工具跑完后主动推送刷新)
   └── 5.6 workbench.side_panel / settings.section / conversation.tool_call (keyed / chain)
```

---

## 5.1 为什么 90% 的界面优先选声明式 UI？

在 Tobi 的类 OS 窗口体系中，**声明式 UI（`PluginUiTree` v1）就像系统原生控件库**：

- **三端同构免费得：** 你只在 Python 里吐出一棵 JSON 控件树，**Tobi Desktop**（React）和 Remote-Control Web 会用当前主题的 Design Tokens 原生渲染它，`tobi` CLI 也能自动降级排版为终端文本和表格。
- **零 Node.js / 零前端构建：** 不需要建 `package.json`，也不需要配 Vite。
- **与 Cordis / 传统扩展的区别：** 很多框架把插件 HTML 直接塞进主界面 DOM，导致样式互相污染甚至遮盖授权框；Tobi 则规定界面原语是**封闭白名单（19 种）**，既轻快又安全。

---

## 5.2 第一步：最简 `@app.view` 面板

新建 `acme-build-monitor/`，写一个在右侧检查面板（`inspector_tab`）里只显示一行状态文字的最小视图。

> [!IMPORTANT]
> **踩坑提醒：一定要声明 `[capabilities.backend].entry`！**  
> `tobi-plugin-host` 是通过 `[capabilities.backend].entry` 去导入 `PluginApp`（以及你注册在上面的 `@app.view`）的。就算插件一个 `@app.tool` 都没有，也必须保留 `[capabilities.backend]`。

**`tobi-plugin.toml`：**

```toml
[plugin]
id = "acme/build-monitor"
name = "Acme Build Monitor"
version = "0.1.0"
description = "用纯 Python 声明式 UI 展示 CI 状态与交互控制。"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.backend]
entry = "acme_monitor.plugin:app"

[[capabilities.frontend.declarative_views]]
id = "build-status"
slot = "inspector.tabs"
title = "Builds"
icon = "widgets"

[permissions]
```

**`acme_monitor/plugin.py`（v1：最小静态树）：**

```python
from __future__ import annotations

from tobi_plugin_sdk import PluginApp, PluginUiTree, ViewContext, badge, card, row, stack, text

app = PluginApp()


@app.view("build-status", slot="inspector.tabs", title="Builds", icon="widgets")
class BuildStatusView:
    async def render(self, ctx: ViewContext) -> PluginUiTree:
        return PluginUiTree(
            view_id="build-status",
            title="构建监控",
            root=stack(
                card(
                    row(
                        text("CI 流水线", variant="title"),
                        badge("STAGING", tone="info"),
                        gap=8,
                    ),
                    title="当前状态",
                ),
                gap=12,
            ),
        )
```

---

## 5.3 第二步：叠加上进度条、键值摘要与任务表格

`PluginUiTree` 一共提供 **19 种封闭原语**（全部可从 `tobi_plugin_sdk` 导入）：
- **布局类（5）：** `stack`、`row`、`card`、`tabs`、`divider`
- **展示类（9）：** `text`、`markdown`、`code_block`、`diff_view`、`table`、`badge`、`key_value`、`progress`、`empty_state`
- **交互类（5）：** `input_field`、`select`、`toggle`、`button`、`action_bar`

现在我们把 `BuildStatusView` 丰富成真正的构建看板（新增 `progress`、`key_value`、`table`、`divider`）：

```python
from tobi_plugin_sdk import divider, key_value, progress, table


class BuildStatusViewRich:
    def __init__(self) -> None:
        self.env = "staging"
        self.progress_pct = 75.0

    def _build_tree(self) -> PluginUiTree:
        return PluginUiTree(
            view_id="build-status",
            title="构建监控",
            root=stack(
                row(text("CI 流水线", variant="title"), badge(self.env.upper(), tone="info"), gap=8),
                progress(self.progress_pct, max_value=100.0, label="测试套件进度"),
                card(
                    key_value({"分支": "main", "提交": "9f86d08", "环境": self.env}),
                    table(
                        columns=["任务", "状态", "耗时"],
                        rows=[
                            ["ruff", "passed", "1.2s"],
                            ["pytest", "running", "14.8s"],
                        ],
                    ),
                    title="最近一次构建",
                ),
                divider(),
                gap=12,
            ),
        )
```

---

## 5.4 第三步：接入交互表单、`on_action` 与 `UiEffect`

静态看板只能看，现在我们在看板下方加一个环境选择框（`select`）、筛选输入框（`input_field`）和按钮栏（`action_bar` + `button`）。

当用户在前端点按钮时，Tobi 会通过 `plugin.ui.action` 把所有表单当前值放进 `UiActionEvent.values`，再回调你的 `on_action(ctx, action)`，期待返回一个携带新界面树与轻量反馈效果（`UiEffect`）的 `UiActionResponse`：

```python
from tobi_plugin_sdk import (
    PluginApp,
    PluginUiTree,
    UiActionEvent,
    UiActionResponse,
    UiEffect,
    ViewContext,
    action_bar,
    badge,
    button,
    card,
    divider,
    input_field,
    key_value,
    progress,
    row,
    select,
    stack,
    table,
    text,
)

app = PluginApp()


@app.view("build-status", slot="inspector.tabs", title="Builds", icon="widgets")
class BuildStatusView:
    def __init__(self) -> None:
        self.env = "staging"
        self.filter_text = ""
        self.progress_pct = 75.0

    def _build_tree(self) -> PluginUiTree:
        return PluginUiTree(
            view_id="build-status",
            title="构建监控",
            root=stack(
                row(text("CI 流水线", variant="title"), badge(self.env.upper(), tone="info"), gap=8),
                progress(self.progress_pct, max_value=100.0, label="测试套件进度"),
                card(
                    key_value({"分支": "main", "提交": "9f86d08", "环境": self.env}),
                    table(
                        columns=["任务", "状态", "耗时"],
                        rows=[["ruff", "passed", "1.2s"], ["pytest", "running", "14.8s"]],
                    ),
                    title="最近一次构建",
                ),
                divider(),
                row(
                    select("env", ["staging", "production"], label="目标环境", value=self.env),
                    input_field("filter", label="筛选任务", value=self.filter_text, placeholder="pytest"),
                    gap=12,
                ),
                action_bar(
                    button("refresh", "刷新状态", variant="secondary"),
                    button("deploy", "触发部署", variant="primary"),
                ),
                gap=12,
            ),
        )

    async def render(self, ctx: ViewContext) -> PluginUiTree:
        return self._build_tree()

    async def on_action(self, ctx: ViewContext, action: UiActionEvent) -> UiActionResponse:
        if "env" in action.values:
            self.env = str(action.values["env"])
        if "filter" in action.values:
            self.filter_text = str(action.values["filter"])
        if action.action_id == "refresh":
            self.progress_pct = 100.0

        return UiActionResponse(
            tree=self._build_tree(),
            effects=[
                UiEffect(
                    kind="notify",
                    payload={"message": f"已执行 '{action.action_id}'（当前环境：{self.env}）"},
                )
            ],
        )
```

*(更喜欢函数式写法？也可以用 `@app.view("build-status", ...)` 装饰 `async def render(ctx)`，再用 `@render_fn.on_action` 或 `@app.view_action("build-status")` 绑定动作处理器。)*

---

## 5.5 第四步：后台工具运行后主动刷新界面（`notify_ui_updated`）

很多时候界面变化不是用户点按钮触发的，而是**模型刚调用了你的 `@app.tool` 跑完测试**，希望旁边的看板立刻跳到 100%。

这时只需在工具函数里向宿主发一个反向通知，面板无需轮询就能瞬间重绘：

```python
if ctx.host is not None:
    await ctx.host.notify_ui_updated(
        "build-status",
        view._build_tree(),
        thread_id=ctx.thread_id or None,
    )
```

---

## 5.6 第五步：把视图挂进层级化插槽树（与安全护栏）

`slot = "inspector.tabs"` 只是 16 个规范插槽之一。Tobi 把整个桌面工作台组织成一棵**层级化插槽树**（如 `workbench.side_panel`、`settings.section`、`conversation.tool_call`，也兼容 `side_panel` / `inspector_tab` 等短别名；完整列表见 [参考手册 §3](../reference.md)）。

在实际产品里最常用到的三个高级挂法：

1. **右侧常驻固定侧栏（`workbench.side_panel`）：** 切对话也不消失，设置 `default_pinned = true` 可默认展开。
2. **注入系统设置页分组（`settings.section`）：** 把配置卡塞进现有的 `"plugins"`、`"appearance"` 或 `"sandbox"` 设置分组，并自动支持设置搜索。
3. **定制专属工具卡片（`conversation.tool_call` + `slot_mode = "keyed"` / `"chain"`）：**
   - `slot_mode = "keyed"` 必须配 `slot_key = "<工具名>"`（否则报 `-32602`），只替换指定工具的展示卡片；
   - `slot_mode = "chain"` 允许多个插件排队尝试渲染：如果当前视图判断不匹配，返回 `PluginUiTree(..., handled=False)` 就会优雅把渲染权交还给下一个插件或系统默认卡片！

```toml
[[capabilities.frontend.declarative_views]]
id = "quick-tuner"
slot = "workbench.side_panel"
title = "构建快捷栏"
default_pinned = true
order = 50

[[capabilities.frontend.declarative_views]]
id = "build-settings"
slot = "settings.section"
title = "构建监视器"
settings_group = "plugins"

[[capabilities.frontend.declarative_views]]
id = "release-tool-card"
slot = "conversation.tool_call"
slot_mode = "keyed"
slot_key = "publish_release_note"
title = "发布工具卡片"
```

> [!CAUTION]
> **受保护核心插槽（`core.*`）：** `core.approval_modal`、`core.permission_dialog`、`core.secrets_input`、`core.auth_prompt` 永久属于内核零环独占。任何插件尝试挂载 `core.*` 或他人名下的 `ext.*` 都会被直接拒绝（`-32012 PLUGIN_PERMISSION_DENIED`）。

---

## 5.7 本地单元测试、`/reload` 与参考插件

```python
import pytest
from acme_monitor.plugin import app


@pytest.mark.asyncio
async def test_build_status_view_interaction() -> None:
    tree = await app.render_view("build-status")
    assert tree.view_id == "build-status"

    resp = await app.handle_view_action(
        "build-status",
        {"action_id": "refresh", "values": {"env": "production"}},
    )
    assert resp.tree is not None
    assert "production" in resp.effects[0].payload["message"]
```

修改视图布局或按钮行为后，直接在聊天窗输入 `/reload` 即可秒级更新 UI（零 KV 惩罚）。

> **官方黄金参考插件：** 见 [`plugins/golden-v1/golden-ui-declarative/`](../../../../plugins/golden-v1/golden-ui-declarative/)。

---

**上一页：** [← 第 4 章：自动化触发器与投递插件](automations.md) · **下一页：** [第 6 章：沙箱 WebView 与桌宠伴侣插件 →](webview-and-companions.md)
