---
title: "Chapter 8: Testing, Reload, Marketplace & Kernel Tier"
description: 8.1 PluginApp unit test helpers -> 8.2 /reload vs /reload --apply -> 8.3 SHA-pinned Git marketplaces -> 8.4 Permission Diff reviews -> 8.5 When to enter Kernel Tier (PluginScope vs Cordis) -> 8.6 FAQ.
---

# Chapter 8: Testing, Reload, Marketplace & Kernel Tier

> **Languages:** **English** · [简体中文版](../../zh-CN/plugins/tutorials/marketplace.md)  
> **Series:** [Tobi Plugin Development](../index.md) · **Previous:** [← Chapter 7: Sandbox Backends](sandbox.md) · **Next:** [Plugin Reference →](../reference.md)

Now that you can build every plugin type, this closing chapter covers milliseconds-fast testing, hot-reloading, publishing to federated Git marketplaces, and knowing when to step into **Kernel Tier**.

---

## 8.1 Unit Testing Every Capability in Milliseconds

`PluginApp` ships built-in async test helpers so `pytest` tests run without starting `tobi-app-server` or a child process:

| Target | `PluginApp` Helper | Example |
|---|---|---|
| `@app.tool` | `await app.call_tool(name, args, ctx=...)` | `res = await app.call_tool("hello", {"name": "Tobi"})` |
| `@app.command` | `await app.call_command(name, args, ctx=...)` | `cmd = await app.call_command("release-note", "")` |
| `@app.rpc` | `await app.call_rpc(method, params, ctx=...)` | `out = await app.call_rpc("preview", {"v": "1.0"})` |
| `@app.view` | `await app.render_view(view_id, ctx=...)` | `tree = await app.render_view("build-status")` |
| `@app.view` action | `await app.handle_view_action(view_id, action, ctx=...)` | `resp = await app.handle_view_action("build-status", {"action_id": "refresh"})` |
| `@app.sink` | `await app.deliver_sink(sink_id, payload, config=...)` | `res = await app.deliver_sink("ci-comment", {"run_id": "r1"})` |
| `@app.mention_provider` | `await app.search_mentions(prefix, query)` / `resolve_mention(...)` | `items = await app.search_mentions("issue", "101")` |

---

## 8.2 Local Development & Hot-Reloading (`tobi -d plugins` & `/reload`)

1. **Install your local folder in dev mode:**
   ```bash
   tobi plugin install --local ./my-plugin -y
   ```
2. **Two clean reload modes:**
   - **`tobi plugin reload` or `/reload` (zero KV penalty):** Drains in-flight calls and cleanly restarts `tobi-plugin-host` (never relying on leaky `importlib.reload()`). Refreshes themes, UI views, commands, and existing tool bodies immediately with zero KV-cache impact.
   - **`/reload --apply` (calls `thread.reload`):** Whenever you *add/remove* `@app.tool` schemas or edit `SKILL.md` / `AGENTS.md`, `/reload --apply` forks a seamless continuation thread keeping full history, compacted context state, and your active sandbox while re-freezing the latest toolset. *(If your provider KV TTL already expired while coding, re-freezing is free!)*
3. **Inspect live structured plugin logs:**
   ```bash
   tobi -d plugins
   ```

---

## 8.3 Publishing to a Federated Git Marketplace

Tobi uses a decentralized Tap/Bucket model: **any Git repository with a root `index.json`** works as a plugin marketplace source — on GitHub or behind a corporate firewall.

**Minimal `index.json` (`schema_version = "1"`):**

```json
{
  "schema_version": "1",
  "source_name": "Acme Internal Plugins",
  "updated_at": "2026-12-14T00:00:00Z",
  "plugins": [
    {
      "id": "acme/release-helper",
      "name": "Acme Release Helper",
      "publisher": "acme",
      "summary": "Drafts and publishes release notes to Acme Release Tracker.",
      "license": "Apache-2.0",
      "trust_tier": "community",
      "capabilities": ["backend"],
      "tags": ["release", "workflow"],
      "homepage": "https://github.com/acme/tobi-release-helper",
      "icon": "assets/logo.svg",
      "latest": "0.1.0",
      "versions": {
        "0.1.0": {
          "plugin_api": "1",
          "tier": "stable",
          "python_requires": ">=3.11",
          "source": {
            "kind": "git",
            "url": "https://github.com/acme/tobi-release-helper.git",
            "commit": "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678",
            "subdir": "."
          },
          "sha256_manifest": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
          "permissions": {
            "network_hosts": ["releases.acme.example"],
            "rpc_read_thread": true
          }
        }
      }
    }
  ]
}
```

> [!CAUTION]
> **Immutable Pinning Required!**  
> `marketplace.sync` and `plugin.install` reject floating git branches (`"main"`) without a full **40-char hex `commit` SHA**. Artifact (`wheel` / `tarball`) entries must provide an HTTPS `url` and 64-char hex `sha256` checksum.

> [!TIP]
> **Optional Plugin Logo (`icon`)**: Add `icon = "assets/logo.svg"` under `[plugin]` in `tobi-plugin.toml` and `"icon": "assets/logo.svg"` in `index.json`. Square `.svg`/`.png` files ≤ 256 KiB work best (or `https://` URLs / Material icon names). Relative paths automatically resolve to GitHub/GitLab raw URLs at your pinned `commit` in the marketplace and base64 data URIs once installed locally.

Register, sync, search, and test-install your tap:

```bash
tobi marketplace add acme https://github.com/acme/tobi-marketplace.git
tobi marketplace sync acme
tobi marketplace search release --capability backend
tobi plugin install acme/release-helper --source acme -y
```

---

## 8.4 Permissions & Upgrade Permission Diffs

- Before installation, users review the full `[permissions]` and `[secrets.*]` declarations.
- On plugin upgrades, any **newly expanded permission** (such as a new `network_hosts` domain or `sandbox_exec = true`) triggers a **Permission Diff** confirmation prompt.

---

## 8.5 Advanced: When to Enter Kernel Tier (`tier = "kernel"`)

About **95%** of plugins belong on **Stable Tier** (Chapters 1–7) so Tobi core upgrades never break them. Only opt into **Kernel Tier** (`tier = "kernel"`) when you must replace or intercept Tobi microkernel seams directly:
- Emit zero-token task boundaries via `GoalSignalProvider`;
- Replace `ContextEngine`, `CostModel`, `ModelCapabilityProfile`, or `ProviderTransport`;
- Attach synchronous in-process `llm/before-request`, `llm/after-response`, or `tools/pre-execute` middleware hooks.

**Remember our [Cordis comparison on the overview page](../index.md)?**  
Tobi's **Kernel Tier** is directly modeled on Cordis's `apply(ctx)` / `Fiber` / `dispose()` pattern: [`PluginScope`](../../../packages/tobi-harness/src/tobi_harness/plugins/scope.py) backs every registration with `contextlib.AsyncExitStack` so teardown unwinds strictly in **LIFO** order:

```python
from __future__ import annotations

from typing import Any


async def apply(ctx: Any) -> None:
    """Kernel Tier entrypoint: mirrors Cordis apply(ctx) with LIFO PluginScope teardown."""

    async def before_request(payload: dict[str, Any], nxt: Any) -> Any:
        return await nxt(payload)

    ctx.register_hook("llm/before-request", before_request)
    ctx.on_close(lambda: None)  # Mirrors Cordis ctx.effect(() => cleanup)
```

Kernel Tier manifests must declare `tier = "kernel"`, `tobi_core_requires = ">=0.1,<0.2"`, and `[permissions].kernel_in_process = true`. See the built-in [`plugins/plan-mode/`](../../../plugins/plan-mode/) plugin and [PLUGINS.md §1.2](../../PLUGINS.md#12-two-explicit-runtime-tiers).

---

## 8.6 Quick FAQ

- **I ran `/reload` — why doesn't the model see my newly added tool?**  
  Active threads lock their toolset (Frozen Toolset per Thread) to keep KV caches warm. Run **`/reload --apply`** in chat to fork a continuation thread with the new tools while keeping history and your sandbox.
- **Why is `os.environ.get("OPENAI_API_KEY")` `None` inside my plugin?**  
  `tobi-plugin-host` scrubs host credentials. Declare required keys in `[secrets.*]` and read them via `ctx.get_secret("...")`.
- **Why does `fetch()` fail inside my WebView?**  
  WebViews enforce `connect-src 'none'` + `<iframe sandbox="allow-scripts">`. Move external HTTP requests to Python `@app.rpc` and bridge over `tobi:rpc`.
- **Why did `tobi marketplace sync` reject my `index.json`?**  
  Verify every `git` source has a full 40-char hex `commit` SHA (not just a branch name) and `[plugin].id` uses lowercase `<publisher>/<name>`.

---

**Previous:** [← Chapter 7: Sandbox Backends](sandbox.md) · **Next:** [Plugin Reference →](../reference.md)
