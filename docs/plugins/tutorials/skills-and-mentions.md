---
title: "Chapter 2: Skills & @ Mention Plugins"
description: 2.1 Static skills vs @ mentions (KV-prefix safety) -> 2.2 [capabilities.skills] SKILL.md -> 2.3 [[capabilities.mentions]] + search() -> 2.4 resolve() -> 2.5 Settings & secrets -> 2.6 Testing & golden reference.
---

# Chapter 2: Skills & `@` Mention Plugins

> **Languages:** **English** · [简体中文版](../../zh-CN/plugins/tutorials/skills-and-mentions.md)  
> **Series:** [Tobi Plugin Development](../index.md) · **Previous:** [← Chapter 1: Pure-Data Theme Plugins](themes.md) · **Next:** [Chapter 3: Backend Tools, Commands & RPC →](backend.md)

**Chapter Goal:** Build an **"Acme Team Context & `@issue:` Mentions"** plugin — starting with zero-Python `SKILL.md` domain instructions, then stepping into live `@issue:<query>` search and on-demand context injection.

```text
Feeding team knowledge or external context to the model
   ├── Always-available team playbook ──► 2.2 [capabilities.skills] (SKILL.md)
   └── On-demand @ reference in chat  ──► 2.3 [[capabilities.mentions]] + @app.mention_provider
                                             ├── search(ctx, query)    -> list[MentionItem] (picker UI)
                                             └── resolve(ctx, item_id) -> MentionContent    (turn.start tail attachment)
```

---

## 2.1 Static Skills (`SKILL.md`) vs. On-Demand Mentions (`@prefix:`)

In Tobi's OS model, model context splits cleanly into **static read-only knowledge** and **on-demand turn attachments**:

- **Skills (`[capabilities.skills]`):** Best for coding standards, release checklists, and service architecture guides. Zero Python code required.
- **Unified `@` Mentions (`[[capabilities.mentions]]`):** Best when the user wants to pull in a *specific* Jira ticket, GitLab MR, or doc on demand (`@issue:101`) instead of bloating every prompt.

> [!IMPORTANT]
> **KV-Prefix Stability Guarantee:** When a user picks `@issue:ISS-101` and hits Send, `tobi-app-server` calls `mention.resolve` and attaches the returned `<attached_context>` via `turn.start` `attachments` **at the tail of the current user turn only** — never mutating the static prefix or Frozen Toolset.

---

## 2.2 Step 1: Bundle a Zero-Python Team Skill (`[capabilities.skills]`)

Create `acme-team-context/`:

```text
acme-team-context/
├── tobi-plugin.toml
└── skills/
    └── release-checklist/
        └── SKILL.md
```

Write `skills/release-checklist/SKILL.md`:

```markdown
---
name: acme-release-checklist
description: Mandatory Acme production release checklist; load before deployments or schema migrations.
---

# Acme Release Checklist

1. Run `ruff check` and `pytest` and confirm zero failures.
2. Database migrations must include rollback SQL.
3. Never push directly to `production` without an approved ticket ID.
```

Declare it in `tobi-plugin.toml` (no Python needed yet):

```toml
[plugin]
id = "acme/team-context"
name = "Acme Team Context"
version = "0.1.0"
description = "Bundles Acme release checklist Skill and @issue live mentions."
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.skills]
paths = ["skills/release-checklist/SKILL.md"]

[permissions]
```

Already, you have a valid, installable Skill plugin.

---

## 2.3 Step 2: Register a Live `@issue:` Search Provider (`search()`)

Now let users type `@issue:` in the composer to search live issues.

1. Add `[capabilities.backend]` (so `tobi-plugin-host` knows where to load `PluginApp`) and `[[capabilities.mentions]]` to `tobi-plugin.toml`:

```toml
[capabilities.backend]
entry = "acme_context.plugin:app"

[[capabilities.mentions]]
prefix = "issue"
title = "Acme Issues"
description = "Search and attach issue context via @issue:<query>."
icon = "bug_report"
```

2. Create `acme_context/plugin.py` implementing `search(ctx, query)` to return `MentionItem` rows for the `@` picker:

```python
from __future__ import annotations

from tobi_plugin_sdk import MentionContext, MentionItem, PluginApp

app = PluginApp()

_CATALOG = [
    ("ISS-101", "Fix Windows sandbox handle leak", "Status: Open · Priority: P1"),
    ("ISS-102", "Support remote checkpoints", "Status: In Progress · Priority: P2"),
]


@app.mention_provider(
    "issue",
    title="Acme Issues",
    description="Search and inject issue details",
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
> **Prefix normalization:** `prefix` is lowercased and validated against `^[a-z0-9][a-z0-9_-]*$` and must not collide with built-in reserved prefixes.

---

## 2.4 Step 3: Implement `resolve()` for Selected Items

When the user selects `ISS-101` and sends the message, Tobi calls `resolve(ctx, item_id)` to fetch the `MentionContent` text injected into that turn. Add `resolve` (and import `MentionContent`):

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
    ("ISS-101", "Fix Windows sandbox handle leak", "Status: Open · Priority: P1"),
    ("ISS-102", "Support remote checkpoints", "Status: In Progress · Priority: P2"),
]


@app.mention_provider(
    "issue",
    title="Acme Issues",
    description="Search and inject issue details",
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
            label=f"{item_id} Context",
            text=(
                f"Issue {item_id} (workspace: {ctx.workspace_root or 'local'}): "
                "Investigate Windows subprocess handle leaks and Job Object teardown."
            ),
            metadata={"source": "acme-issues"},
        )
```

> [!TIP]
> **Prefer functions over classes?** Decorate `async def search_issues(ctx, query)` with `@app.mention_provider("issue")` and pair it with `@search_issues.on_resolve` (or `@app.mention_resolver("issue")`).

---

## 2.5 Step 4: Wire Settings & Allowlisted Secrets for Real APIs

To query a live tracker (`issues.acme.example`), `MentionContext` exposes the exact same `ctx.get_setting(...)` and `ctx.get_secret(...)` helpers as `@app.tool`:

```toml
# Append to tobi-plugin.toml
[permissions]
network_hosts = ["issues.acme.example"]

[settings.project_key]
type = "string"
title = "Default Issue Project"
default = "TOBI"

[secrets.ISSUE_TRACKER_TOKEN]
title = "Issue Tracker Token"
required = true
```

Inside `search()` or `resolve()`, call `ctx.get_setting("project_key", "TOBI")` and `ctx.get_secret("ISSUE_TRACKER_TOKEN")` — never `os.environ`.

---

## 2.6 Unit Testing, `/reload` & Golden Reference

1. **Test locally with `PluginApp` helpers (no server required):**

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

2. **Reload tips:**
   - Run `/reload` after tweaking `search()` / `resolve()` — zero KV-cache penalty.
   - Run `/reload --apply` if you added a new Skill plugin and want it indexed in the **current** thread.
3. **Golden Reference Plugin:** See [`plugins/golden-v1/golden-backend/`](../../../plugins/golden-v1/golden-backend/) (includes a full `@golden:` mention provider).

---

**Previous:** [← Chapter 1: Pure-Data Theme Plugins](themes.md) · **Next:** [Chapter 3: Backend Tools, Commands & RPC →](backend.md)
