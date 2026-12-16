---
title: "Chapter 1: Pure-Data Theme Plugins (Zero Python)"
description: 1.1 Why themes need no Python worker -> 1.2 Minimal dark theme -> 1.3 Adding terminal ansi and syntax palettes -> 1.4 48 allowlisted tokens & CSS guards -> 1.5 Runtime theme_override -> 1.6 Install & /reload.
---

# Chapter 1: Pure-Data Theme Plugins (Zero Python)

> **Languages:** **English** · [简体中文版](../../zh-CN/plugins/tutorials/themes.md)  
> **Series:** [Tobi Plugin Development](../index.md) · **Previous:** [5-Minute Quickstart](../quickstart.md) · **Next:** [Chapter 2: Skills & `@` Mention Plugins →](skills-and-mentions.md)

**Chapter Goal:** Build a **"Kite Night"** theme package — starting from zero-Python pure JSON colors, then layering in terminal ANSI and code syntax palettes, and finally seeing when to opt into dynamic runtime `theme_override`.

```text
tobi-plugin.toml ([[capabilities.themes]])
   └──► themes/kite-night.json
           ├── 1.2 Core UI tokens (--primary / --background / --surface ...)
           ├── 1.3 ansi + syntax palettes (embedded terminal & code blocks)
           └── 1.5 (Optional) [permissions].theme_override -> theme.override RPC
```

---

## 1.1 Why Don't Theme Plugins Spawn a Python Process?

Thinking of Tobi as a microkernel OS, **`ThemeRegistry` is a static resource table inside the window compositor** — not a background user-space daemon:

- **Zero worker overhead:** If a plugin only declares `[[capabilities.themes]]`, Tobi does not start `tobi-plugin-host` or install anything into `~/.tobi/plugin-env/`.
- **Zero Flash of Unstyled Content (Zero FOUC):** Computing themes asynchronously in Python would flash the default light palette on Desktop startup. Instead, Tobi caches a validated token snapshot and injects CSS variables **synchronously in `index.html` before React boots**.
- **Compared to Cordis:** Whereas in-process JS plugin frameworks often mutate DOM `<style>` tags during plugin mount, Tobi validates themes up front in `ThemeRegistry` and distributes safe data to both **Tobi Desktop** and Remote-Control Web.

---

## 1.2 Create a Minimal Dark Theme

Create a directory `kite-night-theme/`:

```text
kite-night-theme/
├── tobi-plugin.toml
└── themes/
    └── kite-night.json
```

**Step 1 — `tobi-plugin.toml`** (no `[capabilities.backend]` needed):

```toml
[plugin]
id = "acme/kite-night-theme"
name = "Kite Night Theme"
version = "0.1.0"
description = "High-contrast dark theme inspired by the Black-Eared Kite silhouette."
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"

[[capabilities.themes]]
id = "kite-night"
name = "Kite Night"
appearance = "dark"
file = "themes/kite-night.json"
description = "Deep slate surfaces paired with warm amber accents."

[permissions]
```

**Step 2 — `themes/kite-night.json` (minimal core `tokens`)**:

```json
{
  "name": "Kite Night",
  "appearance": "dark",
  "tokens": {
    "--primary": "#f59e0b",
    "--on-primary": "#1c1917",
    "--background": "#0f1419",
    "--on-background": "#e7edf3",
    "--surface": "#151b23",
    "--surface-container-low": "#1b232d",
    "--on-surface": "#e7edf3",
    "--hairline": "#2a3441",
    "--diff-add": "#34d399",
    "--diff-del": "#f87171"
  }
}
```

With just these 10 tokens, Tobi Desktop updates its canvas, cards, borders, primary buttons, and diff colors while inheriting sensible dark defaults for the rest.

---

## 1.3 Add Terminal `ansi` and Code `syntax` Palettes

Next, give the integrated terminal and code highlighters matching colors by appending optional `ansi` and `syntax` objects to `themes/kite-night.json`:

```json
{
  "name": "Kite Night",
  "appearance": "dark",
  "tokens": {
    "--primary": "#f59e0b",
    "--on-primary": "#1c1917",
    "--background": "#0f1419",
    "--on-background": "#e7edf3",
    "--surface": "#151b23",
    "--surface-container-low": "#1b232d",
    "--on-surface": "#e7edf3",
    "--hairline": "#2a3441",
    "--diff-add": "#34d399",
    "--diff-del": "#f87171"
  },
  "ansi": {
    "black": "#0f1419",
    "red": "#f87171",
    "green": "#34d399",
    "yellow": "#f59e0b"
  },
  "syntax": {
    "keyword": "#f59e0b",
    "string": "#34d399",
    "comment": "#64748b"
  }
}
```

> [!TIP]
> **Ship Light + Dark variants together:** Add a second `[[capabilities.themes]]` block in the same `tobi-plugin.toml` (`id = "kite-day"`, `appearance = "light"`, `file = "themes/kite-day.json"`) to bundle a matched pair.

---

## 1.4 48 Allowlisted Tokens & CSS Injection Guards

Tobi enforces two strict guards before applying any theme:

1. **Allowlisted token names:** Only the **48 documented UI Design Tokens** (surfaces, ink hierarchy, typography/radius scale, semantic colors — see [Plugin Reference §4](../reference.md)) are injected. Unknown CSS variables are dropped.
2. **Unsafe CSS blocking:** Values containing `url(`, `expression(`, `javascript:`, `vbscript:`, `data:`, `@import`, `;`, `{`, `}`, or `/*` are rejected outright. Stick to plain hex (`#rrggbb`), `rgba(...)`, or clean length/scale units (`10px`, `1`).

---

## 1.5 Advanced: Dynamic Runtime Overrides (`theme_override`)

If you want a "focus mode" toggle or live font-scale tuner (`--ui-font-scale`, `--radius-md`) rather than a static skin, add a Python backend (`[capabilities.backend]`) and request `[permissions].theme_override = true`:

```toml
[permissions]
theme_override = true
```

Once approved by the user, your plugin or UI can call `theme.override` and `theme.clear_override` to adjust tokens live with zero restart and zero KV-cache penalty. *(See [Chapter 5: Declarative UI & Slot Tree](declarative-ui.md) for placing controls inside `workbench.side_panel`.)*

---

## 1.6 Install, Reload & Golden Reference

1. **Install locally:**
   ```bash
   tobi plugin install --local ./kite-night-theme -y
   ```
2. **Zero-penalty live tweaks:** Edit `themes/kite-night.json` and run `/reload` (or `tobi plugin reload`). Because themes never touch frozen tool schemas, KV-cache penalty is zero.
3. **Verify:** Run `tobi plugin list` or preview immediately in **Tobi Desktop → Settings → Appearance**.

> **Golden Reference Plugin:** See [`plugins/golden-v1/golden-theme-kite-night/`](../../../plugins/golden-v1/golden-theme-kite-night/).

---

**Previous:** [← 5-Minute Quickstart](../quickstart.md) · **Next:** [Chapter 2: Skills & `@` Mention Plugins →](skills-and-mentions.md)
