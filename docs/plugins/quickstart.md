---
title: Your First Plugin in 5 Minutes
description: Scaffold, install, test, and hot-reload your first Tobi plugin in Python, and understand why tobi-plugin-sdk + tobi-plugin-host stay upgrade-safe.
---

# Your First Plugin in 5 Minutes

Let's build and run a tiny plugin that adds a `/hello` slash command and a `hello` tool for the model. No boilerplate repos, no Node.js, and no manual server wiring required.

## 1. Scaffold the Plugin

Run `tobi plugin init` in a folder of your choice:

```bash
tobi plugin init my-hello-plugin
cd my-hello-plugin
```

That generates three clean files:

```text
my-hello-plugin/
├── tobi-plugin.toml
└── my_hello_plugin/
    ├── __init__.py
    └── plugin.py
```

## 2. Inspect the Manifest and Python Code

Open `tobi-plugin.toml`. It tells Tobi who your plugin is, which runtime tier it uses (`"stable"`), what capabilities it exposes, and which permissions it asks for:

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

Now look at `my_hello_plugin/plugin.py` — roughly 25 lines of readable async Python:

```python
from __future__ import annotations

from tobi_plugin_sdk import CommandContext, CommandResult, PluginApp, ToolContext, ToolResult

app = PluginApp()


@app.tool(
    name="hello",
    description="Greet someone by name from the starter plugin.",
    input_schema={
        "type": "object",
        "properties": {"name": {"type": "string", "description": "Who to greet"}},
    },
)
async def hello_tool(ctx: ToolContext, args: dict) -> ToolResult:
    target = args.get("name") or "world"
    return ToolResult(ok=True, output=f"Hello, {target}! (workspace: {ctx.workspace_root})")


@app.command(name="hello", description="Run the starter /hello command.")
async def hello_cmd(ctx: CommandContext, args: str = "") -> CommandResult:
    target = args.strip() or "world"
    return CommandResult(ok=True, output=f"Hello from my-hello-plugin, {target}!")
```

## 3. Install and Try It

Install the folder locally (`-y` accepts the declared `[permissions]`):

```bash
tobi plugin install --local . -y
tobi plugin list
```

Now launch a **fresh** Tobi session (`tobi`) and try both:

- `/hello Tobi` — executes your `@app.command` handler immediately (zero LLM tokens spent).
- Or ask the model: *"Use the `hello` tool to greet Ada."*

## 4. Reloading Without Losing Your Conversation (`/reload`)

Tobi freezes each thread's tool schema and static prompt prefix (`AGENTS.md`, `.tobi/rules/`) at thread creation so the LLM's KV cache stays warm (**Frozen Toolset per Thread**). When you edit or install plugins mid-session, you have two clean choices:

- **`/reload`** (alias `/reload-plugins`) — Reloads runtime plugins, themes, UI slots, and commands immediately with **zero KV-cache penalty** on your current thread. Perfect when tweaking UI views, themes, or existing tool implementations!
- **`/reload --apply`** (calls `thread.reload`) — When you added *new* tools or edited `AGENTS.md` and want them in your current conversation without wiping history via `/clear`, `/reload --apply` forks a seamless continuation thread carrying over all conversation history, compacted context state, and your active sandbox. *(Bonus: if your provider's KV cache TTL has already expired while you were editing code, `ttl_expired` is `true` and re-freezing is **free** — `kv_penalty_free: true`!)*

> [!TIP]
> In **Tobi Desktop**, you can also click **Apply to current thread** right inside the Plugins view whenever a thread is active.

---

## Why `tobi-plugin-sdk` + `tobi-plugin-host`?

*(Or: "Write once in Python, survive Tobi upgrades without breaking.")*

In many Python agent frameworks, plugins import internal engine classes and get `pip install`ed straight into the host app's environment. That creates two painful problems:

1. **Dependency collisions:** Your plugin needs `httpx==0.28`, Tobi upgrades to `httpx==0.29`, or another plugin pulls in an incompatible transitive dependency — suddenly nothing boots.
2. **Internal coupling:** Calling internal `ServerKernel` methods means every Tobi refactor breaks community plugins.

Tobi solves both with **two clean boundaries**:

```text
┌─────────────────────────────┐         Plugin Wire Protocol v1          ┌──────────────────────────────────┐
│  tobi-app-server            │ ◄───── (JSON-RPC 2.0 over stdio) ──────► │  tobi-plugin-host                │
│  Core Python Environment    │                                          │  Shared Env (~/.tobi/plugin-env/)│
│  (tobi-core, tobi-harness)  │   • Additive-only fields                 │  • ONLY tobi-plugin-sdk + plugin │
└─────────────────────────────┘   • Unknown fields safely ignored        │    dependencies                  │
                                  • Crashes restart without losing chats │  • Host LLM keys scrubbed        │
                                                                         └──────────────────────────────────┘
```

- **Two Python environments total — never one venv per plugin:** Tobi's core dependencies stay in the Core Runtime Environment, while Stable Tier plugins run inside `tobi-plugin-host` using one shared `~/.tobi/plugin-env/`.
- **Zero-dependency fast path + dry-run conflict guard:** Pure-Python plugins that only depend on `tobi-plugin-sdk` load straight onto `sys.path` with zero install overhead. Plugins with third-party PyPI dependencies are checked with a `--dry-run` conflict guard *before* touching `~/.tobi/plugin-env/`.
- **Crash & upgrade isolation:** Plugins import **only** `tobi_plugin_sdk` (stdlib + Pydantic v2). If a plugin raises an unhandled fatal error or `sys.exit()`, `tobi-plugin-host` restarts cleanly without dropping your conversation.

> [!TIP]
> Curious why Tobi splits user space from the microkernel and how it compares to **Cordis** (`Context` / `Service` / `effect` / `dispose`)? See [Tobi as a Microkernel OS & Cordis Comparison](index.md).

---

**Previous:** [← Tobi Plugin Development](index.md) · **Next:** [Chapter 1: Pure-Data Themes →](tutorials/themes.md)
