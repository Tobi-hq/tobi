---
title: "Chapter 3: Backend Tools, Commands & RPC"
description: 3.1 Backend trio & HostClient -> 3.2 Minimal @app.tool + TurnMeta -> 3.3 Typed [settings.*] -> 3.4 Allowlisted [secrets.*] -> 3.5 ctx.host streaming/logging/thread read -> 3.6 @app.command & @app.rpc -> 3.7 Testing & /reload --apply.
---

# Chapter 3: Backend Tools, Commands & RPC

> **Languages:** **English** · [简体中文版](../../zh-CN/plugins/tutorials/backend.md)  
> **Series:** [Tobi Plugin Development](../index.md) · **Previous:** [← Chapter 2: Skills & `@` Mention Plugins](skills-and-mentions.md) · **Next:** [Chapter 4: Automation Triggers & Sinks →](automations.md)

**Chapter Goal:** Build a realistic **"Acme Release Helper (`acme/release-helper`)"** — starting from one minimal `@app.tool`, then layering on typed `[settings.*]`, allowlisted `[secrets.*]`, `HostClient` syscalls (`emit_stream_chunk`, `log`, `read_thread`), and finally human `/slash` commands plus custom `ext.*` JSON-RPC methods.

```text
PluginApp()
   ├── 3.2 @app.tool      ──► Model-callable action (ToolResult + optional TurnMeta)
   ├── 3.3 [settings.*]   ──► Auto-generated Desktop form + `tobi plugin configure`
   ├── 3.4 [secrets.*]    ──► Allowlisted credentials surviving host env scrubbing
   ├── 3.5 ctx.host       ──► Kernel syscalls: emit_stream_chunk / log / read_thread
   └── 3.6 @app.command & @app.rpc ──► Human /slash command + ext.<pub>.<name>.* RPC
```

---

## 3.1 Mental Model: One User-Space `PluginApp`, Three Ports

In OS terms, a Backend plugin is a **user-space service worker** running inside `tobi-plugin-host`:

- **Three outbound ports:** `@app.tool` (for the LLM), `@app.command` (for humans across CLI, Desktop, Web, and ACP), and `@app.rpc` (for your custom UI or scripts).
- **One inbound syscall bridge:** `ctx.host` (`HostClient`) for progress streaming, structured logging, and permission-checked read-only thread metadata.
- **Compared to Cordis:** Instead of running inside the host process where a conflicting `httpx` version or uncaught exception breaks everything, `tobi-plugin-host` isolates dependencies and auto-restarts crashes without dropping the user's conversation.

---

## 3.2 Step 1: Minimal `@app.tool` (and `TurnMeta`)

Start with just one tool: `publish_release_note`.

**`tobi-plugin.toml` (minimal):**

```toml
[plugin]
id = "acme/release-helper"
name = "Acme Release Helper"
version = "0.1.0"
description = "Drafts and publishes release notes to the internal release tracker."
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

**`acme_release/plugin.py` (v1: single tool):**

```python
from __future__ import annotations

from tobi_plugin_sdk import PluginApp, ToolContext, ToolResult

app = PluginApp()


@app.tool(
    name="publish_release_note",
    description="Publish release notes to the Acme release tracker.",
    input_schema={
        "type": "object",
        "properties": {
            "version": {"type": "string", "description": "SemVer release tag, e.g. 1.4.0"},
            "summary": {"type": "string", "description": "Markdown summary"},
        },
        "required": ["version", "summary"],
    },
)
async def publish_release_note(ctx: ToolContext, args: dict) -> ToolResult:
    return ToolResult(
        ok=True,
        output=f"Prepared release notes for {args['version']} (workspace: {ctx.workspace_root or 'local'}).",
        data={"version": args["version"]},
    )
```

> [!TIP]
> **Record `TurnMeta` on workspace edits:** If your `@app.tool` edits files on disk, set `is_edit=True` and `file_paths=["CHANGELOG.md"]` on `ToolResult`. Tobi's `CompactContextEngine` uses this structured metadata directly instead of fragile bash-regex heuristics.

---

## 3.3 Step 2: Add Typed `[settings.*]` + Auto-Generated Forms

Hardcoding `staging` or `20` breaks when teams customize workflows. Declare `[settings.*]` in `tobi-plugin.toml`:

```toml
[settings.default_channel]
type = "string"
title = "Default Release Channel"
description = "Fallback channel when the tool call omits one."
default = "staging"
enum = ["staging", "canary", "production"]

[settings.max_items]
type = "integer"
title = "Max Changelog Entries"
default = 20
minimum = 1
maximum = 100
```

Tobi automatically:
1. Renders a validated dropdown and number input in **Tobi Desktop** plugin settings;
2. Enables CLI configuration:
   ```bash
   tobi plugin configure acme/release-helper default_channel=production max_items=50
   ```
   *(Also accepts `--set default_channel=production --set max_items=50`.)*
3. Exposes typed values via `ctx.get_setting(...)`:

```python
channel = args.get("channel") or ctx.get_setting("default_channel", "staging")
```

---

## 3.4 Step 3: Add `[secrets.*]` (Surviving Host Env Scrubbing)

Next, your tool needs a Bearer token for `releases.acme.example`.

> [!WARNING]
> **Host Env Scrubbing:** Before launching `tobi-plugin-host`, Tobi strips sensitive host environment variables (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `AWS_*`, `GITHUB_TOKEN`, etc.). **Never rely on `os.environ` for credentials.** Always declare secrets under `[secrets.*]`.

1. Declare the network host permission and secret slot in `tobi-plugin.toml`:

```toml
[permissions]
network_hosts = ["releases.acme.example"]

[secrets.RELEASE_API_TOKEN]
title = "Release Tracker Token"
description = "Bearer token for releases.acme.example."
required = true
env_hint = "ACME_RELEASE_TOKEN"
```

2. User-provided secrets live in `0600` `~/.tobi/credentials.json`, are injected *only* into plugins that declared those keys, and are never returned by `plugin.secrets.status`. Read yours cleanly:

```python
token = ctx.get_secret("RELEASE_API_TOKEN")
if not token:
    return ToolResult(
        ok=False,
        error="Missing RELEASE_API_TOKEN. Configure it in Tobi Desktop or via plugin.secrets.set.",
        exit_code=1,
    )
```

---

## 3.5 Step 4: Call Kernel Syscalls via `ctx.host` (`HostClient`)

Long-running API calls feel much better when they stream progress, emit structured debug logs (`tobi -d plugins`), and optionally read thread metadata (`rpc_read_thread = true` required, otherwise `HostClient.read_thread` raises `PermissionError`):

```toml
[plugin]
dependencies = ["tobi-plugin-sdk>=1.0,<2.0", "httpx>=0.27,<1.0"]

[permissions]
network_hosts = ["releases.acme.example"]
rpc_read_thread = true
```

Putting Steps 2–4 together inside `publish_release_note`:

```python
@app.tool(
    name="publish_release_note",
    description="Publish release notes to the Acme release tracker.",
    input_schema={
        "type": "object",
        "properties": {
            "version": {"type": "string", "description": "SemVer release tag, e.g. 1.4.0"},
            "summary": {"type": "string", "description": "Markdown summary"},
            "channel": {"type": "string", "description": "Optional channel override"},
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
            error="Missing RELEASE_API_TOKEN. Configure it in Tobi Desktop or via plugin.secrets.set.",
            exit_code=1,
        )

    if ctx.host is not None:
        await ctx.host.emit_stream_chunk(
            f"Publishing {args['version']} to {channel}...\n",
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
        output=f"Published {args['version']} to '{channel}' (thread: {title}).",
        data={"version": args["version"], "channel": channel},
    )
```

---

## 3.6 Step 5: Add `@app.command` and `@app.rpc`

On the same `PluginApp`, expose a `/release-note` (`/rn`) human command and a custom `ext.acme.release-helper.preview` RPC endpoint:

1. Update `[capabilities.backend]` in `tobi-plugin.toml`:

```toml
[capabilities.backend]
entry = "acme_release.plugin:app"
tools = ["publish_release_note"]
commands = ["release-note"]
# Optional; defaults to "ext.<publisher>.<name>" -> "ext.acme.release-helper"
rpc_namespace = "ext.acme.release-helper"
```

2. Add both handlers to `acme_release/plugin.py`:

```python
from tobi_plugin_sdk import CommandContext, CommandResult, RpcContext


@app.command(
    name="release-note",
    description="Inspect current Release Helper settings.",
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
    """Exposed as ext.acme.release-helper.preview."""
    return {
        "channel": ctx.get_setting("default_channel", "staging"),
        "max_items": ctx.get_setting("max_items", 20),
        "echo": params,
    }
```

---

## 3.7 Unit Testing, `/reload --apply` & Golden Reference

1. **Test in milliseconds without starting `tobi-app-server`:**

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

2. **`/reload` vs `/reload --apply`:**
   - Edited a command or existing tool body? Run `/reload` (zero KV penalty).
   - Added a new `@app.tool` or changed an `input_schema`? Run `/reload --apply` to fork a seamless continuation thread and re-freeze tools without losing history or your active sandbox.
3. **Golden Reference Plugin:** See [`plugins/golden-v1/golden-backend/`](../../../plugins/golden-v1/golden-backend/).

---

**Previous:** [← Chapter 2: Skills & `@` Mention Plugins](skills-and-mentions.md) · **Next:** [Chapter 4: Automation Triggers & Sinks →](automations.md)
