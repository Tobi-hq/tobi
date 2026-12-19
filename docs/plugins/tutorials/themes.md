---
title: "Chapter 1: Pure-Data Theme Plugins & Wallpapers (Zero Python)"
description: 1.1 Why themes need no Python worker -> 1.2 Minimal dark theme -> 1.3 Terminal ansi & syntax palettes -> 1.4 Local wallpapers, rotation & frosted glass -> 1.5 48 allowlisted tokens & security guards -> 1.6 User themes, Appearance Gallery & portable bundles -> 1.7 Runtime theme_override -> 1.8 Install & /reload.
---

# Chapter 1: Pure-Data Theme Plugins (Zero Python)

> **Languages:** **English** · [简体中文版](../../zh-CN/plugins/tutorials/themes.md)  
> **Series:** [Tobi Plugin Development](../index.md) · **Previous:** [5-Minute Quickstart](../quickstart.md) · **Next:** [Chapter 2: Skills & `@` Mention Plugins →](skills-and-mentions.md)

**Chapter Goal:** Build a **"Kite Night"** theme package — starting from zero-Python pure JSON colors, then layering in terminal ANSI and code syntax palettes, and finally seeing when to opt into dynamic runtime `theme_override`.

```text
tobi-plugin.toml ([[capabilities.themes]])   OR   ~/.tobi/themes/<slug>.json
   └──► themes/kite-night.json
           ├── 1.2 Core UI tokens (--primary / --background / --surface ...)
           ├── 1.3 ansi + syntax palettes (embedded terminal & code blocks)
           ├── 1.4 Local wallpapers[] + rotation + opacity / blur / glass
           ├── 1.6 Appearance Gallery, Split-Pane Editor & Export/Import bundles
           └── 1.7 (Optional) [permissions].theme_override -> theme.override RPC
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

## 1.4 Local Wallpapers, Rotation & Frosted Glass

Themes can optionally bundle **local-only static images (`png`, `jpg`, `webp`, `avif`) or muted looping videos (`mp4`, `webm`)** without executing any JavaScript:

```json
{
  "name": "Kite Night",
  "appearance": "dark",
  "tokens": { "--primary": "#f59e0b", "--background": "#0f1419" },
  "wallpapers": [
    { "file": "assets/dusk.webp", "label": "Dusk" },
    { "file": "assets/stars.mp4", "label": "Night Sky" }
  ],
  "active_wallpaper_index": 0,
  "rotation_mode": "sequential",
  "rotation_minutes": 30,
  "opacity": 0.25,
  "blur": 4,
  "glass": true
}
```

- **Backward compatibility:** A single `"wallpaper": { "file": "assets/bg.png", "opacity": 0.25, "blur": 0, "glass": false }` object is still supported and automatically normalized alongside `wallpapers`.
- **Strict binary security:** `ThemeRegistry` checks file header **magic bytes** (`detect_wallpaper_magic`), enforces a **50 MiB** per-file limit, and rejects remote `http(s)://` URLs, path traversal (`../`), and `svg`/`svgz` files.
- **Serving & rotation:** `tobi-app-server` serves validated local assets at `/theme-wallpaper/<encoded_id>` and `/theme-wallpaper/<encoded_id>/<idx>` (alias `/plugins/themes/<encoded_id>/wallpaper/<idx>`). When `wallpapers` has multiple entries, Desktop rotates automatically on `rotation_mode` (`fixed` / `sequential` / `random`).

---

## 1.5 48 Allowlisted Tokens & CSS Injection Guards

Tobi enforces two strict guards before applying any theme:

1. **Allowlisted token names:** Only the **48 documented UI Design Tokens** (surfaces, ink hierarchy, typography/radius scale, semantic colors — see [Plugin Reference §4](../reference.md)) are injected. Unknown CSS variables are dropped.
2. **Unsafe CSS blocking:** Values containing `url(`, `expression(`, `javascript:`, `vbscript:`, `data:`, `@import`, `;`, `{`, `}`, or `/*` are rejected outright. Stick to plain hex (`#rrggbb`), `rgba(...)`, or clean length/scale units (`10px`, `1`).

---

## 1.6 User Themes, Appearance Gallery & Portable Bundles

In addition to plugin-contributed `[[capabilities.themes]]`, `ThemeRegistry` automatically scans user pure-data themes in **`~/.tobi/themes/*.json`** (with local assets under `~/.tobi/themes/assets/`):

- **Dedicated Appearance Page (`Settings → Appearance`):** Displays a responsive 2–3 column visual card gallery covering Built-in Light/Dark, installed plugin themes, and user themes. Clicking a card applies it immediately; clicking **Edit** (or **Duplicate & Edit** on read-only plugin/built-in themes) opens the **split-pane Theme Editor** with live preview and debounced auto-save.
- **Portable Export / Import (`theme.export` / `theme.import`):** From the Theme Editor's **Export scheme** menu, users can export either a **complete bundle (with wallpaper assets)** (`*.tobi-theme-bundle.json`, base64 assets capped at 25 MiB total) or **colors & fonts only** (`*.tobi-theme.json`). Importing via **Import scheme** re-validates every CSS token and wallpaper magic byte on the server before saving.
- **Pure-RPC Lifecycle:** Desktop never touches `~/.tobi/themes/` via Node `fs`; all mutations flow through `theme.save`, `theme.delete`, `theme.wallpaper.add`, `theme.wallpaper.remove`, `theme.export`, and `theme.import` (with automatic orphan asset cleanup on delete).

---

## 1.7 Advanced: Dynamic Runtime Overrides (`theme_override`)

If you want a "focus mode" toggle or live font-scale tuner (`--ui-font-scale`, `--radius-md`) rather than a static skin, add a Python backend (`[capabilities.backend]`) or WebView UI and request `[permissions].theme_override = true`:

```toml
[permissions]
theme_override = true
```

Once approved by the user, your plugin or sandboxed WebView can call `theme.override` and `theme.clear_override` to adjust tokens live with zero restart and zero KV-cache penalty. *(See [Chapter 5: Declarative UI & Slot Tree](declarative-ui.md) for placing controls inside `workbench.side_panel`.)*

---

## 1.8 Install, Reload & Golden Reference

1. **Install locally:**
   ```bash
   tobi plugin install --local ./kite-night-theme -y
   ```
2. **Zero-penalty live tweaks:** Edit `themes/kite-night.json` and run `/reload` (or `tobi plugin reload`). Because themes never touch frozen tool schemas, KV-cache penalty is zero.
3. **Verify:** Run `tobi plugin list` or preview immediately in **Tobi Desktop → Settings → Appearance** (where you can also click **Duplicate & Edit** to customize a copy visually).

> **Golden Reference Plugin:** See [`plugins/golden-v1/golden-theme-kite-night/`](../../../plugins/golden-v1/golden-theme-kite-night/).

---

**Previous:** [← 5-Minute Quickstart](../quickstart.md) · **Next:** [Chapter 2: Skills & `@` Mention Plugins →](skills-and-mentions.md)
