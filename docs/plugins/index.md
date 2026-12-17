---
title: Tobi Plugin Development
description: Build themes, skills & @ mentions, backend tools/commands, automations, declarative UI, sandboxed WebViews & pets, and execution sandboxes step by step in Python — plus how Tobi's microkernel OS design compares to Cordis.
---

# Tobi Plugin Development

> **Languages:** **English** · [简体中文版](../zh-CN/plugins/index.md)  
> **For AI coding agents:** Load [`skills/tobi-plugin-dev/SKILL.md`](../../skills/tobi-plugin-dev/SKILL.md) for a compact, high-signal spec and copy-paste templates.  
> **Deep-dive architecture & wire protocol:** [Plugin, Sandbox, UI & Marketplace Specification](../PLUGINS.md)

## 1. Why Does Tobi's Plugin System Feel Like a Microkernel OS?

At first glance, Tobi's plugin architecture looks less like a typical "register a few functions" callback API and more like a miniature operating system — it has process isolation, a virtual filesystem proxy, a compositor with protected surfaces, an event bus, a credential keyring, and its own package manager.

That resemblance is intentional. A coding-agent harness has to juggle **third-party Python dependency conflicts, host API key isolation, remote container workspaces, LLM prompt KV-cache stability**, and **identical rendering across Desktop, CLI, and Web**. Borrowed from microkernel OS design, every layer has one clear job:

| OS Concept | Tobi Equivalent | Problem It Solves |
|---|---|---|
| **Microkernel** | `tobi-app-server` (`tobi-core` + `tobi-harness`) | Owns the canonical `Thread` ledger, context compaction, approval gate, and JSON-RPC bus |
| **User Space & Stable Syscall ABI** | **Stable Tier (`tier = "stable"`)**: `tobi-plugin-host` subprocess + `tobi-plugin-sdk` (`plugin_api = "1"`) | ~95% of plugins run in a shared `~/.tobi/plugin-env/`; Tobi upgrades do not break your plugins |
| **Kernel Modules / Drivers** | **Kernel Tier (`tier = "kernel"`)**: in-process `PluginScope` + `async def apply(ctx)` | Only ~5% of plugins need this: sync `llm/*` hooks or custom `GoalSignalProvider` / `ContextEngine` |
| **VFS & Container Runtime** | `SandboxBackend` / `SandboxSession` (`exec`, `fs_*`, `git_*`, `checkpoint_*`) | Routes shell execution and file/git tools transparently into Docker, SSH, or cloud microVMs |
| **Window Manager / Compositor** | `SlotRegistry` Hierarchical Slot Tree + Ring-0 `core.*` slots + `ThemeRegistry` + sandboxed `iframe` | Multiple plugins can add panels, custom tool cards, and companions without overlapping or spoofing approvals |
| **Capabilities & Keyring** | `[permissions]` manifest + allowlisted `[secrets.*]` (host env scrubbed) | Plugins never read your host `OPENAI_API_KEY`; each secret reaches only the plugin that declared it |
| **Package Manager** | `tobi marketplace` (federated Git taps pinned by commit SHA / SHA-256) | Share plugins from any Git repo with supply-chain pinning built in |

> [!TIP]
> **Good news: you never have to learn the whole OS at once.**  
> Every tutorial chapter below covers **one plugin type** and uses numbered subsections (**`N.1 -> N.2 -> ...`**) to build one working plugin incrementally — adding just **one API per step**. Pick the chapter you need and jump straight in.

---

## 2. How Tobi Compares to Cordis (Koishi / DeepSeek Harness)

If you come from the TypeScript ecosystem, you may know [**Cordis**](https://github.com/cordiverse/cordis) — the spatiotemporal composability plugin framework behind Koishi and DeepSeek Harness. **Tobi's microkernel layer shares direct DNA with Cordis, then adds a user-space process ABI on top to handle Python packaging and LLM KV-cache physics:**

| Concept | Cordis (In-Process TS IoC) | Tobi (Python Microkernel + Stable ABI) |
|---|---|---|
| **Entrypoint** | `export function apply(ctx: Context, config)` | **Kernel Tier:** `async def apply(ctx: PluginContext)`<br>**Stable Tier (default):** declarative `app = PluginApp()` decorators (`@app.tool`, `@app.view`, …) |
| **Revertible Effects & Teardown** | `Fiber` + `ctx.effect(() => cleanup)` unwound **LIFO** on `dispose()` | `PluginScope` wrapping `contextlib.AsyncExitStack`; hooks and `ctx.on_close(fn)` unwind **LIFO** on `scope.aclose()` (see [`scope.py`](../../packages/tobi-harness/src/tobi_harness/plugins/scope.py)) |
| **Service Seams** | `ctx.provide('database')` / typed `Service` | `tobi-core` `Protocol` seams (`GoalSignalProvider`, `ContextEngine`, `CostModel`, `ProviderTransport`) |
| **Dependency & Fault Isolation** | Reactive `inject: [...]` dormancy & re-mount in one JS runtime | **Physical process boundary** (`tobi-plugin-host`): crashes auto-restart without losing chats; `--dry-run` guards `~/.tobi/plugin-env/` |

Why did Tobi deliberately add three extra guardrails instead of running every plugin as an in-process Cordis fiber?

1. **Python needs a Stable ABI (`Stable Tier` vs single-process IoC):**  
   Node/TypeScript can isolate module graphs and do declaration merging inside one process. In Python, letting every plugin `import tobi_harness` and `pip install` into the core environment turns every Tobi upgrade into dependency hell. Tobi reserves `apply(ctx)` for Kernel Tier modules (~5%) and puts everything else behind `tobi-plugin-sdk` + additive-only `plugin_api = "1"` over stdio JSON-RPC (~95%).
2. **LLM Prompt KV Caches require a Frozen Toolset (`/reload` vs `/reload --apply`):**  
   In Cordis, hot-reloading a service swaps capabilities live for everyone. In an LLM agent, mutating tool schemas or static system prefixes mid-conversation invalidates upstream prompt KV caches and spikes cost/latency. Tobi splits reloading into **`/reload`** (updates UI, themes, and commands immediately with zero KV penalty) and **`/reload --apply`** (`thread.reload`, forking a seamless continuation thread that keeps conversation history, compacted context state, and sandbox alive while re-freezing tools).
3. **Zero-Trust OS Capabilities:**  
   Because agent plugins run arbitrary tools and render desktop widgets, `tobi-plugin-host` scrubs host LLM keys from `os.environ`, locks approval modals inside Ring-0 `core.*` slots, and serves WebViews inside `<iframe sandbox="allow-scripts">` with `connect-src 'none'`.

---

## 3. Pick a Chapter (All 9 Plugin Types)

Start with the [5-Minute Quickstart](quickstart.md) to run your first `/hello` plugin, then jump straight to the chapter matching what you want to build:

| Chapter | Plugin Type | What You Build | APIs Chained Step by Step |
|---|---|---|---|
| **Start** | [5-Minute Quickstart](quickstart.md) | Minimal `/hello` tool + command | `tobi plugin init` → `@app.tool` → `@app.command` → `/reload` |
| **Ch 1** | [Pure-Data Themes](tutorials/themes.md) | Kite Night dark/light theme (zero Python) | `[[capabilities.themes]]` → `tokens` → `ansi`/`syntax` → `theme.override` |
| **Ch 2** | [Skills & `@` Mentions](tutorials/skills-and-mentions.md) | Team rules pack + live `@issue:` lookup | `[capabilities.skills]` → `[[capabilities.mentions]]` → `@app.mention_provider` (`search`/`resolve`) |
| **Ch 3** | [Backend Tools, Commands & RPC](tutorials/backend.md) | Configurable Release Helper | `@app.tool` (`TurnMeta`) → `[settings.*]` → `[secrets.*]` → `ctx.host` → `@app.command` → `@app.rpc` |
| **Ch 4** | [Automation Triggers & Sinks](tutorials/automations.md) | CI failure auto-triage & summary sink | `[[capabilities.triggers]]` + `@app.trigger` → `ctx.host.emit_trigger` → `[[capabilities.sinks]]` + `@app.sink` |
| **Ch 5** | [Declarative UI & Slot Tree](tutorials/declarative-ui.md) | Zero-JS dashboard, side panel, settings & tool card | `@app.view` → 19 `PluginUiTree` primitives → `on_action` + `UiEffect` → `notify_ui_updated` → `keyed`/`chain` slots |
| **Ch 6** | [Sandboxed WebViews & Pets](tutorials/webview-and-companions.md) | Custom `<canvas>` & Black-Eared Kite pet | `webview_slots` → `tobi:ready`/`theme`/`context` → `tobi:rpc` → `conversation.composer.above` + `tobi:activity` |
| **Ch 7** | [Sandbox Backends](tutorials/sandbox.md) | `host_shared` starter upgraded to full `proxied` cloud VM | `SandboxBackend` + `SandboxSession` → `exec`/`cancel` → 5 base `fs_*` → 3 single-RTT ops → `git_*` / `checkpoint_*` |
| **Ch 8** | [Testing, Reload, Marketplace & Kernel Tier](tutorials/marketplace.md) | Unit tests, Git taps, and entering Kernel Tier | `PluginApp` helpers → `/reload --apply` → SHA-pinned `index.json` → `PluginScope` (`async def apply(ctx)`) |
| **Ch 9** | [Model Providers & Wire Formats](tutorials/provider-plugin.md) | OAuth PKCE / Device Code providers & custom wire protocols | `[[capabilities.providers]]` → `ProviderPlugin` → `resolve_request` (Tier A) → `stream_complete` (Tier B) |

- **Complete Lookup Table:** Need every `tobi-plugin.toml` key, canonical slot path, 19 UI primitives, 48 theme tokens, or error code? Jump to [Plugin Reference](reference.md).

---

**Next:** [5-Minute Quickstart →](quickstart.md)
