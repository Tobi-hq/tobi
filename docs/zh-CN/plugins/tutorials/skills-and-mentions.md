---
title: 第 2 章：知识包与 @ 提及插件
description: 2.1 静态知识 vs @ 动态提及（KV-Prefix 护栏）→ 2.2 [capabilities.skills] 零代码打包 SKILL.md → 2.3 [[capabilities.mentions]] + search() → 2.4 resolve() → 2.5 接密钥拉真实工单 → 2.6 单测与参考插件。
---

# 第 2 章：知识包与 `@` 提及插件

> **语言版本：** **简体中文** · [English](../../../plugins/tutorials/skills-and-mentions.md)  
> **所属系列：** [Tobi 插件开发](../index.md) · **上一页：** [← 第 1 章：纯数据主题插件](themes.md) · **下一页：** [第 3 章：后端工具、命令与 RPC 插件 →](backend.md)

**本章实战目标：** 制作一个 **「团队工程规范 & `@issue:` 工单提及」** 插件——先用零 Python 的 `SKILL.md` 给 Agent 注入领域规范，再一步步加上 `@issue:<关键字>` 实时搜索与上下文注入。

```text
用户需求：把团队知识或外部上下文喂给模型
   ├── 长期稳定的规范流程 ──► 2.2 [capabilities.skills] (SKILL.md)
   └── 对话中按需 @ 引用   ──► 2.3 [[capabilities.mentions]] + @app.mention_provider
                                   ├── search(ctx, query)   -> list[MentionItem]   (下拉列表)
                                   └── resolve(ctx, item_id)-> MentionContent      (turn.start 尾部附件)
```

---

## 2.1 静态知识（`SKILL.md`）vs 动态上下文（`@prefix:`）

在类 OS 的 Tobi 里，**输入给模型的上下文分成“静态只读盘”和“按需挂载附件”两类**：

- **Skill 知识包（`[capabilities.skills]`）：** 适合存放编码规范、发版 Checklist、内部服务架构说明书。Skill 索引随线程初始化加载，零 Python 代码即可分发。
- **统一 `@` 提及源（`[[capabilities.mentions]]`）：** 当用户想临时引用某个 Jira 工单、GitLab MR 或设计文档（例如输入 `@issue:101`）时，用实时搜索代替全量塞进提示词。

> [!IMPORTANT]
> **KV-Prefix 稳定性硬规则：** 用户选中 `@issue:ISS-101` 后，`tobi-app-server` 会调用 `mention.resolve` 并通过 `turn.start` 的 `attachments` **附加到当前这一轮用户消息的末尾**，绝不修改静态系统前缀，也不破坏 Frozen Toolset。

---

## 2.2 第一步：零代码打包团队规范（`[capabilities.skills]`）

新建目录 `acme-team-context/`：

```text
acme-team-context/
├── tobi-plugin.toml
└── skills/
    └── release-checklist/
        └── SKILL.md
```

先写 `skills/release-checklist/SKILL.md`（带标准 YAML frontmatter）：

```markdown
---
name: acme-release-checklist
description: Acme 团队生产发布前强制自检流程，凡涉及部署或迁移脚本时加载。
---

# Acme 发布前自检规范

1. 先运行 `ruff check` 与 `pytest`，确认全部通过。
2. 数据库迁移脚本必须附带回滚 SQL。
3. 严禁在未审批工单前直接推送 `production` 分支。
```

再在 `tobi-plugin.toml` 中声明它（此时还不需要任何 Python 文件）：

```toml
[plugin]
id = "acme/team-context"
name = "Acme Team Context"
version = "0.1.0"
description = "打包团队发布规范 Skill 与 @issue 工单实时提及。"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.skills]
paths = ["skills/release-checklist/SKILL.md"]

[permissions]
```

到这里为止，一个纯知识包插件就已经可以打包安装了！

---

## 2.3 第二步：注册 `@issue:` 实时搜索列表（`search()`）

现在，我们希望用户在聊天框敲出 `@issue:` 时，实时搜出工单候选列表。

1. 在 `tobi-plugin.toml` 中追加 `[capabilities.backend]`（告诉 `tobi-plugin-host` 从哪里加载 `PluginApp`）以及 `[[capabilities.mentions]]`：

```toml
[capabilities.backend]
entry = "acme_context.plugin:app"

[[capabilities.mentions]]
prefix = "issue"
title = "Acme 工单"
description = "输入 @issue:<关键字> 搜索并引用工单详情。"
icon = "bug_report"
```

2. 新建 `acme_context/plugin.py`，先只实现搜索端 `search(ctx, query)`，返回 `MentionItem` 列表供前端 `@` 浮窗展示：

```python
from __future__ import annotations

from tobi_plugin_sdk import MentionContext, MentionItem, PluginApp

app = PluginApp()

_CATALOG = [
    ("ISS-101", "修复 Windows 沙箱句柄泄漏", "状态: Open · 优先级: P1"),
    ("ISS-102", "支持远端检查点", "状态: In Progress · 优先级: P2"),
]


@app.mention_provider(
    "issue",
    title="Acme 工单",
    description="搜索并注入工单详情",
    icon="bug_report",
)
class IssueMentionProvider:
    async def search(self, ctx: MentionContext, query: str) -> list[MentionItem]:
        q = query.strip().lower()
        return [
            MentionItem(
                id=issue_id,
                label=f"{issue_id}: {title}",
                description=desc,
                icon="bug_report",
                prefix=ctx.prefix,
            )
            for issue_id, title, desc in _CATALOG
            if not q or q in issue_id.lower() or q in title.lower()
        ]
```

> [!NOTE]
> **Prefix 校验规则：** `prefix` 会被自动转成小写，且必须匹配 `^[a-z0-9][a-z0-9_-]*$`；不能与内置保留前缀撞车。

---

## 2.4 第三步：补上详情解析 `resolve()`（生成附件文本）

用户从 `@` 下拉浮窗选中 `ISS-101` 并发送消息时，Tobi 会调用 `resolve(ctx, item_id)` 取回完整正文 `MentionContent`，再安全拼到当前 Turn 的 `<attached_context>` 里。

我们在 `IssueMentionProvider` 类里补上 `resolve` 方法（记得同步导入 `MentionContent`）：

```python
from __future__ import annotations

from tobi_plugin_sdk import (
    MentionContent,
    MentionContext,
    MentionItem,
    PluginApp,
)

app = PluginApp()

_CATALOG = [
    ("ISS-101", "修复 Windows 沙箱句柄泄漏", "状态: Open · 优先级: P1"),
    ("ISS-102", "支持远端检查点", "状态: In Progress · 优先级: P2"),
]


@app.mention_provider(
    "issue",
    title="Acme 工单",
    description="搜索并注入工单详情",
    icon="bug_report",
)
class IssueMentionProvider:
    async def search(self, ctx: MentionContext, query: str) -> list[MentionItem]:
        q = query.strip().lower()
        return [
            MentionItem(
                id=issue_id,
                label=f"{issue_id}: {title}",
                description=desc,
                icon="bug_report",
                prefix=ctx.prefix,
            )
            for issue_id, title, desc in _CATALOG
            if not q or q in issue_id.lower() or q in title.lower()
        ]

    async def resolve(self, ctx: MentionContext, item_id: str) -> MentionContent:
        return MentionContent(
            id=item_id,
            label=f"{item_id} 上下文",
            text=(
                f"工单 {item_id}（工作区：{ctx.workspace_root or 'local'}）："
                "请排查 Windows 子进程句柄释放与 Job Object 清理路径。"
            ),
            metadata={"source": "acme-issues"},
        )
```

> [!TIP]
> **更偏好函数式写法？** 不用 class 也可以：用 `@app.mention_provider("issue")` 装饰 `async def search_issues(ctx, query)`，再用 `@search_issues.on_resolve`（或 `@app.mention_resolver("issue")`）装饰 `async def resolve_issue(ctx, item_id)` 即可。

---

## 2.5 第四步：按需接入配置与白名单密钥

如果要从真实的外部系统（例如 `issues.acme.example`）拉取工单，`MentionContext` 同样自带和后端工具一模一样的 `ctx.get_setting(...)` 与 `ctx.get_secret(...)`：

```toml
# 追加到 tobi-plugin.toml
[permissions]
network_hosts = ["issues.acme.example"]

[settings.project_key]
type = "string"
title = "默认工单项目"
default = "TOBI"

[secrets.ISSUE_TRACKER_TOKEN]
title = "工单系统 Token"
required = true
```

这样，在 `search()` 或 `resolve()` 中直接写 `project = ctx.get_setting("project_key", "TOBI")` 和 `token = ctx.get_secret("ISSUE_TRACKER_TOKEN")`，就能把搜索范围限定在用户配好的项目下，而绝不泄露宿主环境变量。

---

## 2.6 本地单元测试、`/reload` 与参考插件

1. **直接用 `PluginApp` 测试（无需起服务）：**

   ```python
   import pytest
   from acme_context.plugin import app


   @pytest.mark.asyncio
   async def test_issue_mention_flow() -> None:
       items = await app.search_mentions("issue", "101")
       assert len(items) == 1
       assert items[0].id == "ISS-101"

       content = await app.resolve_mention("issue", "ISS-101")
       assert "ISS-101" in content.text
   ```

2. **热重载要点：**
   - 修改 `search()` / `resolve()` 或图标文案后，执行 `/reload` 即可立刻刷新，**零 KV-Cache 惩罚**。
   - 若新装或启用了带 `SKILL.md` 的插件并希望它进入**当前会话**的静态能力索引，执行 `/reload --apply` 即可平滑延续。
3. **官方黄金参考插件：** 见 [`plugins/golden-v1/golden-backend/`](../../../../plugins/golden-v1/golden-backend/)（同时包含了 `[[capabilities.mentions]]` `@golden:` 的完整参考实现）。

---

**上一页：** [← 第 1 章：纯数据主题插件](themes.md) · **下一页：** [第 3 章：后端工具、命令与 RPC 插件 →](backend.md)
