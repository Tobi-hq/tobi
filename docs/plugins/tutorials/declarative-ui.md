---
title: "Chapter 5: Declarative UI & Hierarchical Slot Tree"
description: 5.1 Why Declarative UI first -> 5.2 Minimal @app.view -> 5.3 Layout & display primitives -> 5.4 Interactive forms, on_action & UiEffect -> 5.5 Proactive notify_ui_updated -> 5.6 Hierarchical Slot Tree (side_panel, settings.section, keyed/chain, core.* protection) -> 5.7 Testing.
---

# Chapter 5: Declarative UI & Hierarchical Slot Tree

> **Languages:** **English** · [简体中文版](../../zh-CN/plugins/tutorials/declarative-ui.md)  
> **Series:** [Tobi Plugin Development](../index.md) · **Previous:** [← Chapter 4: Automation Triggers & Sinks](automations.md) · **Next:** [Chapter 6: Sandboxed WebViews & Companions →](webview-and-companions.md)

**Chapter Goal:** Build a pure-Python **"Acme Build Monitor (`acme/build-monitor`)"** panel with zero HTML, CSS, or JavaScript — starting from a tiny status card, layering in tables and interactive controls, pushing reactive updates from background tools, and docking cleanly into `workbench.side_panel`, `settings.section`, and custom `conversation.tool_call` renderers.

```text
@app.view("build-status", slot=...)
   ├── 5.2 render(ctx) -> PluginUiTree                (minimal read-only card)
   ├── 5.3 stack / row / card / progress / table ...  (compose 19 closed primitives)
   ├── 5.4 on_action(ctx, action) -> UiActionResponse (form state + UiEffect toast)
   ├── 5.5 ctx.host.notify_ui_updated(...)            (push updates from a tool)
   └── 5.6 workbench.side_panel / settings.section / conversation.tool_call (keyed / chain)
```

---

## 5.1 Why Start with Declarative UI?

Inside Tobi's window compositor, **Declarative UI (`PluginUiTree` v1) is the native widget toolkit**:

- **Cross-client rendering for free:** Return one structured JSON tree from Python and **Tobi Desktop** (React) plus Remote-Control Web render it with live theme Design Tokens, while the `tobi` CLI degrades gracefully to readable terminal tables.
- **Zero Node.js / zero bundler:** No `package.json`, no Vite build step.
- **Style & security isolation vs. Cordis/DOM injection:** Instead of injecting raw CSS/HTML into the host DOM, plugins compose from **19 closed primitives** so views never clash or spoof host dialogs.

---

## 5.2 Step 1: Minimal `@app.view` Panel

Create `acme-build-monitor/`.

> [!IMPORTANT]
> **Always declare `[capabilities.backend].entry`!**  
> `tobi-plugin-host` imports your `PluginApp` (and every `@app.view` registered on it) through `[capabilities.backend].entry`. Keep `[capabilities.backend]` in `tobi-plugin.toml` even if your plugin defines zero tools or commands.

**`tobi-plugin.toml`:**

```toml
[plugin]
id = "acme/build-monitor"
name = "Acme Build Monitor"
version = "0.1.0"
description = "Interactive CI dashboard built in pure-Python Declarative UI."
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

**`acme_monitor/plugin.py` (v1: minimal static tree):**

```python
from __future__ import annotations

from tobi_plugin_sdk import PluginApp, PluginUiTree, ViewContext, badge, card, row, stack, text

app = PluginApp()


@app.view("build-status", slot="inspector.tabs", title="Builds", icon="widgets")
class BuildStatusView:
    async def render(self, ctx: ViewContext) -> PluginUiTree:
        return PluginUiTree(
            view_id="build-status",
            title="Build Monitor",
            root=stack(
                card(
                    row(
                        text("CI Pipeline", variant="title"),
                        badge("STAGING", tone="info"),
                        gap=8,
                    ),
                    title="Current Status",
                ),
                gap=12,
            ),
        )
```

---

## 5.3 Step 2: Layer Layout and Display Primitives

`tobi_plugin_sdk` exports **19 closed primitives**:
- **Layout (5):** `stack`, `row`, `card`, `tabs`, `divider`
- **Display (9):** `text`, `markdown`, `code_block`, `diff_view`, `table`, `badge`, `key_value`, `progress`, `empty_state`
- **Interactive (5):** `input_field`, `select`, `toggle`, `button`, `action_bar`

Add `progress`, `key_value`, `table`, and `divider` to turn the card into a real status dashboard:

```python
from tobi_plugin_sdk import divider, key_value, progress, table


class BuildStatusViewRich:
    def __init__(self) -> None:
        self.env = "staging"
        self.progress_pct = 75.0

    def _build_tree(self) -> PluginUiTree:
        return PluginUiTree(
            view_id="build-status",
            title="Build Monitor",
            root=stack(
                row(text("CI Pipeline", variant="title"), badge(self.env.upper(), tone="info"), gap=8),
                progress(self.progress_pct, max_value=100.0, label="Test Suite Progress"),
                card(
                    key_value({"Branch": "main", "Commit": "9f86d08", "Env": self.env}),
                    table(
                        columns=["Job", "Status", "Duration"],
                        rows=[
                            ["ruff", "passed", "1.2s"],
                            ["pytest", "running", "14.8s"],
                        ],
                    ),
                    title="Latest Build",
                ),
                divider(),
                gap=12,
            ),
        )
```

---

## 5.4 Step 3: Add Forms, `on_action` & `UiEffect`

Next, add `select`, `input_field`, and `action_bar` + `button`. When the user clicks a button, Tobi gathers current input values into `UiActionEvent.values` and invokes `on_action(ctx, action)`, expecting a `UiActionResponse` with the updated tree and optional `UiEffect` toasts:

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
            title="Build Monitor",
            root=stack(
                row(text("CI Pipeline", variant="title"), badge(self.env.upper(), tone="info"), gap=8),
                progress(self.progress_pct, max_value=100.0, label="Test Suite Progress"),
                card(
                    key_value({"Branch": "main", "Commit": "9f86d08", "Env": self.env}),
                    table(
                        columns=["Job", "Status", "Duration"],
                        rows=[["ruff", "passed", "1.2s"], ["pytest", "running", "14.8s"]],
                    ),
                    title="Latest Build",
                ),
                divider(),
                row(
                    select("env", ["staging", "production"], label="Target Env", value=self.env),
                    input_field("filter", label="Filter", value=self.filter_text, placeholder="pytest"),
                    gap=12,
                ),
                action_bar(
                    button("refresh", "Refresh", variant="secondary"),
                    button("deploy", "Deploy", variant="primary"),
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
                    payload={"message": f"Handled '{action.action_id}' (env={self.env})"},
                )
            ],
        )
```

*(Prefer functions over classes? Decorate `async def render(ctx)` with `@app.view(...)` and bind actions with `@render_fn.on_action` or `@app.view_action("build-status")`.)*

---

## 5.5 Step 4: Push Reactive Refreshes (`notify_ui_updated`)

When a background `@app.tool` completes a task and wants the panel to jump to 100% without polling, emit a reactive update via `ctx.host`:

```python
if ctx.host is not None:
    await ctx.host.notify_ui_updated(
        "build-status",
        view._build_tree(),
        thread_id=ctx.thread_id or None,
    )
```

---

## 5.6 Step 5: Target Hierarchical Slots & Composition Modes

`inspector.tabs` is just one of 16 canonical slots (short aliases like `side_panel` and `inspector_tab` are normalized automatically; full catalog in [Plugin Reference §3](../reference.md)):

1. **Right-edge docked drawer (`workbench.side_panel`):** Persists across conversations; set `default_pinned = true` to open docked by default.
2. **Settings integration (`settings.section`):** Injects a subsection directly inside `"plugins"`, `"appearance"`, or `"sandbox"` and integrates into settings search.
3. **Custom tool-call cards (`conversation.tool_call` + `slot_mode = "keyed"` / `"chain"`):**
   - `slot_mode = "keyed"` requires `slot_key = "<tool_name>"` (`-32602` if omitted) and replaces that tool's card.
   - `slot_mode = "chain"` walks views in order; returning `PluginUiTree(..., handled=False)` hands rendering cleanly back to the next plugin or Tobi's default card.

```toml
[[capabilities.frontend.declarative_views]]
id = "quick-tuner"
slot = "workbench.side_panel"
title = "Build Drawer"
default_pinned = true
order = 50

[[capabilities.frontend.declarative_views]]
id = "build-settings"
slot = "settings.section"
title = "Build Monitor"
settings_group = "plugins"

[[capabilities.frontend.declarative_views]]
id = "release-tool-card"
slot = "conversation.tool_call"
slot_mode = "keyed"
slot_key = "publish_release_note"
title = "Release Tool Card"
```

> [!CAUTION]
> **Protected Core Slots (`core.*`):** `core.approval_modal`, `core.permission_dialog`, `core.secrets_input`, and `core.auth_prompt` are permanently reserved by the kernel. Attempting to target `core.*` or another plugin's `ext.*` slot is rejected with `-32012 PLUGIN_PERMISSION_DENIED`.

---

## 5.7 Unit Testing, `/reload` & Golden Reference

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

Run `/reload` after UI edits for instant refresh with zero KV-cache penalty.

> **Golden Reference Plugin:** See [`plugins/golden-v1/golden-ui-declarative/`](../../../plugins/golden-v1/golden-ui-declarative/).

---

**Previous:** [← Chapter 4: Automation Triggers & Sinks](automations.md) · **Next:** [Chapter 6: Sandboxed WebViews & Companions →](webview-and-companions.md)
