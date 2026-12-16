---
title: "Chapter 4: Automation Triggers & Sinks"
description: 4.1 Event loop overview -> 4.2 [[capabilities.triggers]] & @app.trigger -> 4.3 ctx.host.emit_trigger deduplication -> 4.4 [[capabilities.sinks]] & @app.sink (honest cost reporting) -> 4.5 Wiring automations -> 4.6 Testing & reference.
---

# Chapter 4: Automation Triggers & Sinks

> **Languages:** **English** · [简体中文版](../../zh-CN/plugins/tutorials/automations.md)  
> **Series:** [Tobi Plugin Development](../index.md) · **Previous:** [← Chapter 3: Backend Tools, Commands & RPC](backend.md) · **Next:** [Chapter 5: Declarative UI & Slot Tree →](declarative-ui.md)

**Chapter Goal:** Build an **"Acme CI Hook (`acme/ci-hook`)"** plugin — emit `plugin_event` alerts when upstream CI breaks so Tobi investigates in an isolated Git worktree, then format and deliver the run receipt (`RunDeliveryPayload`) back to a CI comment sink.

```text
External alert / @app.tool
   │
   ├── 4.2 [[capabilities.triggers]] + @app.trigger("acme.ci_failed")
   │
   ▼ 4.3 await ctx.host.emit_trigger(..., dedup_key=...)
Tobi Automations Engine (runs inside isolated Git worktree -> needs_review)
   │
   ▼ 4.4 [[capabilities.sinks]] + @app.sink("ci-comment")
Deliver summary + diff stats + honest cost receipt (SinkResult)
```

---

## 4.1 How Plugins Plug Into Tobi's Automations Engine

Rather than inventing an opaque cron runner, Tobi's **Automations** engine ([`docs/AUTOMATIONS.md`](../../AUTOMATIONS.md)) executes every background run as a real `Thread` with isolated Git worktrees, Review Inbox diff inspection, context compaction, and cost receipts.

Plugins act as the **two hardware ports** around that engine:
- **Trigger (`@app.trigger` + `emit_trigger`):** Inbound interrupt source waking matching `plugin_event` automations.
- **Sink (`@app.sink`):** Outbound delivery driver turning a structured `RunDeliveryPayload` into Slack, Discord, Feishu, WeCom, or CI PR comments.

---

## 4.2 Step 1: Declare and Register a Trigger (`@app.trigger`)

Create `acme-ci-hook/` and declare `[[capabilities.triggers]]` in `tobi-plugin.toml`:

```toml
[plugin]
id = "acme/ci-hook"
name = "Acme CI Hook"
version = "0.1.0"
description = "Wakes Tobi automations on CI failures and posts delivery receipts back."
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
title = "CI Build Failed"
description = "Triggers automated triage when upstream CI fails."

[permissions]
network_hosts = ["ci.acme.example"]
```

In `acme_ci/plugin.py`, attach `payload_schema` with `@app.trigger` so UI forms can document expected fields:

```python
from __future__ import annotations

from tobi_plugin_sdk import PluginApp

app = PluginApp()


@app.trigger(
    "acme.ci_failed",
    title="CI Build Failed",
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

## 4.3 Step 2: Emit Deduplicated Events (`ctx.host.emit_trigger`)

Now wire up a tool (or webhook/poller handler) that sends the trigger event to `tobi-app-server`:

```python
from tobi_plugin_sdk import ToolContext, ToolResult


@app.tool(
    name="report_ci_failure",
    description="Report a failed CI build to the Tobi Automations engine.",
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
    return ToolResult(ok=True, output=f"Triggered acme.ci_failed (build={args['build_id']})")
```

Two parameters matter here:
- **`dedup_key`:** Prevents duplicate automation threads if CI retries the same alert within a short window.
- **`workspace_root`:** Scopes matching to automations targeting that repository.

---

## 4.4 Step 3: Implement a Delivery Sink (`@app.sink` + Honest Cost Reporting)

When an automation run finishes, Tobi dispatches `RunDeliveryPayload` to every configured sink.

1. Add `[[capabilities.sinks]]` and a fallback channel setting to `tobi-plugin.toml`:

```toml
[[capabilities.sinks]]
sink_id = "ci-comment"
title = "Post CI Summary"
description = "Delivers run summary, diff stats, and cost receipt back to CI."

[settings.default_channel]
type = "string"
title = "Default Alert Channel"
default = "#ci-alerts"
```

2. Implement `@app.sink` in `acme_ci/plugin.py`:

```python
from tobi_plugin_sdk import RunDeliveryPayload, SinkContext, SinkResult


@app.sink("ci-comment", title="Post CI Summary")
async def deliver_ci_comment(ctx: SinkContext, payload: RunDeliveryPayload) -> SinkResult:
    channel = ctx.config.get("channel") or ctx.get_setting("default_channel", "#ci-alerts")

    # Honest Cost Rule: cost_usd is None when pricing_source falls back to estimated_ratio.
    # Never fabricate dollar figures.
    cost_note = (
        f"${payload.cost_usd:.4f}"
        if payload.cost_usd is not None
        else f"unpriced ({payload.pricing_source or 'n/a'})"
    )

    return SinkResult(
        ok=True,
        message=(
            f"Delivered run {payload.run_id} ({payload.status}) to {channel} · "
            f"+{payload.diff_add}/-{payload.diff_del} · {cost_note}"
        ),
    )
```

---

## 4.5 Step 4: Wire Both Sides in an Automation Definition

Users can bind your trigger and sink inside Tobi Desktop's **Automations** view or via a SHA-256 trust-pinned `.tobi/automations/*.toml` file:

```toml
name = "CI Failure Auto-Triage"
prompt = "Inspect the failing build log, locate root cause, and propose a minimal fix in an isolated worktree."

[trigger]
kind = "plugin_event"
event_type = "acme.ci_failed"

[[delivery.sinks]]
sink_id = "ci-comment"
config = { channel = "#ci-alerts" }
```

---

## 4.6 Unit Testing & Golden Reference

Test sink formatting directly with `app.deliver_sink(...)` — no daemon required:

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
            "summary": "Fixed null check",
            "diff_add": 12,
            "diff_del": 3,
            "cost_usd": None,
            "pricing_source": "estimated_ratio",
        },
        config={"channel": "#build-ops"},
    )
    assert res.ok
    assert "#build-ops" in res.message
    assert "unpriced" in res.message
```

> **Golden Reference Plugin:** See [`plugins/golden-v1/golden-automation-hook/`](../../../plugins/golden-v1/golden-automation-hook/).

---

**Previous:** [← Chapter 3: Backend Tools, Commands & RPC](backend.md) · **Next:** [Chapter 5: Declarative UI & Slot Tree →](declarative-ui.md)
