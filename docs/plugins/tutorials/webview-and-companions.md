---
title: "Chapter 6: Sandboxed WebViews & Companions"
description: 6.1 When to step up to WebViews & security rules -> 6.2 Minimal ui_dist handshake -> 6.3 Calling @app.rpc over tobi:rpc -> 6.4 Black-Eared Kite pet via tobi:activity -> 6.5 Pluggable TUI frontends -> 6.6 Golden references.
---

# Chapter 6: Sandboxed WebViews & Companions

> **Languages:** **English** · [简体中文版](../../zh-CN/plugins/tutorials/webview-and-companions.md)  
> **Series:** [Tobi Plugin Development](../index.md) · **Previous:** [← Chapter 5: Declarative UI & Slot Tree](declarative-ui.md) · **Next:** [Chapter 7: Sandbox Backends →](sandbox.md)

**Chapter Goal:** Use **pre-built static `ui_dist/` + `postMessage` Bridge v1** to build the two experiences Declarative UI cannot cover: a **custom HTML/Canvas panel** calling your Python backend via `tobi:rpc`, and an animated **Black-Eared Kite desktop pet** perched above the composer reacting live to `tobi:activity`.

```text
iframe (<iframe sandbox="allow-scripts" referrerpolicy="no-referrer">, connect-src 'none')
   │
   ├── 6.2 tobi:ready ──► Host pushes tobi:theme (tokens) + tobi:context (read-only)
   ├── 6.3 tobi:rpc   ──► Python @app.rpc (ext.*) ──► tobi:rpc:response / tobi:notify
   └── 6.4 conversation.composer.above ──► sanitized tobi:activity drives Kite animation
```

---

## 6.1 When to Use WebViews + Two Non-Negotiable Rules

Stick to Declarative UI for forms and tables; step up to a **WebView** when you genuinely need **`<canvas>` / WebGL, custom animated SVGs, D3/ECharts graphs**, or bespoke browser interactions.

Two invariants keep every WebView fast and safe:

1. **Zero runtime bundler / zero Node requirement:** Build any React/Vite UI into static `ui_dist/` files *before* publishing (or write plain HTML/CSS/JS). End users and Python contributors never need Node.js installed.
2. **Strict sandbox + CSP:** `tobi-app-server` mints short-lived capability tokens (`plugin.ui.token`), serves `/plugin-ui/...`, and embeds your page inside:
   ```html
   <iframe sandbox="allow-scripts" referrerpolicy="no-referrer"></iframe>
   ```
   with `connect-src 'none'`. **The iframe cannot touch Electron IPC, Node APIs, or external `fetch()`.** Route all external HTTP calls through Python `@app.rpc` (governed by `[permissions].network_hosts`) and talk to it over `postMessage`.

---

## 6.2 Step 1: Minimal WebView Handshake (`tobi:ready`, `theme`, `context`)

Create `acme-kite-webview/`:

```text
acme-kite-webview/
├── tobi-plugin.toml
└── ui_dist/
    └── index.html
```

Declare `[[capabilities.frontend.webview_slots]]` in `tobi-plugin.toml`:

```toml
[plugin]
id = "acme/kite-webview"
name = "Acme Kite WebView"
version = "0.1.0"
description = "Sandboxed WebView and Black-Eared Kite companion demo."
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[[capabilities.frontend.webview_slots]]
id = "topology"
slot = "inspector.tabs"
title = "Topology"
assets_dir = "ui_dist"
entry_html = "index.html"

[permissions]
```

Create a minimal `ui_dist/index.html` that sends `tobi:ready` on boot and applies `tobi:theme` + `tobi:context`:

```html
<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <style>
      body {
        margin: 0;
        padding: 12px;
        font-family: var(--ui-font-family, system-ui, sans-serif);
        background: var(--surface, #fff);
        color: var(--on-surface, #111);
      }
    </style>
  </head>
  <body>
    <h3 id="title">Waiting for host handshake...</h3>
    <script>
      window.addEventListener("message", (event) => {
        const msg = event.data;
        if (!msg || typeof msg !== "object") return;
        if (msg.type === "tobi:theme" && msg.tokens) {
          for (const [k, v] of Object.entries(msg.tokens)) {
            document.documentElement.style.setProperty(k, v);
          }
        } else if (msg.type === "tobi:context") {
          const ctx = msg.context || msg;
          document.getElementById("title").textContent =
            `Plugin ${ctx.plugin_id} · Thread: ${ctx.thread_id || "none"}`;
        }
      });
      window.parent.postMessage({ type: "tobi:ready" }, "*");
    </script>
  </body>
</html>
```

*(Note: purely static WebViews that do not call `@app.rpc` don't even need `[capabilities.backend]`.)*

---

## 6.3 Step 2: Call Python `@app.rpc` Over `tobi:rpc`

Because `connect-src 'none'` blocks outbound `fetch()`, declare `[capabilities.backend]` in `tobi-plugin.toml`:

```toml
[capabilities.backend]
entry = "acme_webview.plugin:app"
```

Then wrap `window.parent.postMessage` into a Promise helper inside `ui_dist/index.html`:

```html
<button id="ping">Call Plugin RPC</button>
<pre id="output"></pre>
<script>
  let rpcSeq = 0;
  const pending = new Map();

  function callTobiRpc(method, params = {}) {
    const id = ++rpcSeq;
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
      window.parent.postMessage({ type: "tobi:rpc", id, method, params }, "*");
    });
  }

  window.addEventListener("message", (event) => {
    const msg = event.data;
    if (msg?.type === "tobi:rpc:response" && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(msg.error.message));
      else resolve(msg.result);
    }
  });

  document.getElementById("ping").addEventListener("click", async () => {
    try {
      const res = await callTobiRpc("ext.acme.kite-webview.status", { from: "webview" });
      document.getElementById("output").textContent = JSON.stringify(res, null, 2);
      window.parent.postMessage({ type: "tobi:notify", level: "success", message: "RPC succeeded!" }, "*");
    } catch (err) {
      window.parent.postMessage({ type: "tobi:notify", level: "error", message: err.message }, "*");
    }
  });
</script>
```

Besides your plugin's own `ext.<publisher>.<name>.*` methods, `tobi:rpc` exposes a small read-only core allowlist (`fs.list`, `fs.read`, `git.status`, `git.diff`, `context.inspect`, `sandbox.session.status`). Use `{ type: "tobi:open_external", url: "https://..." }` to open external HTTPS links after user confirmation.

---

## 6.4 Step 3: Build a Black-Eared Kite Companion (`conversation.composer.above` + `tobi:activity`)

Mount a WebView into a companion slot so Tobi's mascot **Black-Eared Kite (黑耳鸢)** soars while thinking, dives when tools run, and settles when context compaction finishes:

- `conversation.composer.above` *(alias `composer_companion`)* — compact strip directly above the composer;
- `workbench.overlay` *(alias `floating_widget`)* — bounded corner widget;
- `workbench.companion_window` — optional Electron-hosted frameless companion window.

> [!IMPORTANT]
> **Privacy & Z-Order Guardrails:**  
> 1. **`tobi:activity` is strictly sanitized:** It emits coarse pulses (`agent_state`, `tool_kind`, `kv_hit_rate`, `ttl_expired`) and **never** leaks prompts, file paths, source code, or secrets.  
> 2. **Anti-clickjacking Z-order:** Companion overlays always render strictly *below* `PendingApproval`, permission, and secrets modals.

Add a companion slot to `tobi-plugin.toml`:

```toml
[[capabilities.frontend.webview_slots]]
id = "kite-runway"
slot = "conversation.composer.above"
title = "Black-Eared Kite"
assets_dir = "kite_ui"
entry_html = "index.html"
```

And listen for `tobi:activity` in `kite_ui/index.html`:

```html
<div id="kite" style="font-size: 13px; padding: 4px 8px; color: var(--on-surface, #222);">
  🦅 Kite perched (idle)
</div>
<script>
  const LABELS = {
    idle: "🦅 Kite perched calmly",
    thinking: "🦅 Kite soaring high (thinking...)",
    running_tool: "🦅 Kite diving for tool execution",
    awaiting_approval: "🦅 Kite waiting for your approval",
    folding: "🦅 Kite preening context (compacting)",
    completed: "🦅 Smooth landing — turn complete!",
    error: "🦅 Headwind — check the error"
  };

  window.addEventListener("message", (event) => {
    const msg = event.data;
    if (!msg || typeof msg !== "object" || msg.type !== "tobi:activity") return;
    const ev = msg.activity || msg;
    const state = ev.agent_state || "idle";
    const tool = ev.tool_kind ? ` [${ev.tool_kind}]` : "";
    const kv = typeof ev.kv_hit_rate === "number"
      ? ` · KV hit ${Math.round(ev.kv_hit_rate * 100)}%`
      : "";
    document.getElementById("kite").textContent = `${LABELS[state] || state}${tool}${kv}`;
  });

  window.parent.postMessage({ type: "tobi:ready" }, "*");
</script>
```

---

## 6.5 Going Further: Pluggable TUI Frontends (`[[capabilities.frontend.tui_frontends]]`)

Beyond Desktop/Web slots, `[capabilities.frontend]` also supports alternative terminal frontends (`runtime = "python"` or compiled `"native"` binaries speaking `tobi-app-server` JSON-RPC 2.0 over WebSocket or `stdio`), selectable via `tobi --tui-frontend <id>`. See [PLUGINS.md §6.5](../../PLUGINS.md#65-pluggable-tui-frontends-capabilitiesfrontendtui_frontends).

---

## 6.6 Troubleshooting & Golden References

- **Blank view / unstyled text?** Verify your page posts `{ type: "tobi:ready" }` on load so the host pushes the initial `tobi:theme` and `tobi:context`.
- **`fetch()` blocked by CSP?** Expected under `connect-src 'none'` — move external requests to Python `@app.rpc` and call via `tobi:rpc`.
- **Golden Reference Plugins:**
  - Sandboxed WebView + RPC bridge: [`plugins/golden-v1/golden-ui-webview/`](../../../plugins/golden-v1/golden-ui-webview/)
  - Animated SVG Black-Eared Kite + `workbench.side_panel` controls + `keyed` tool card: [`plugins/golden-v1/golden-pet-tobi-kite/`](../../../plugins/golden-v1/golden-pet-tobi-kite/)

---

**Previous:** [← Chapter 5: Declarative UI & Slot Tree](declarative-ui.md) · **Next:** [Chapter 7: Sandbox Backends →](sandbox.md)
