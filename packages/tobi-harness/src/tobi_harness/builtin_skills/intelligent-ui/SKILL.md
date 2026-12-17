---
name: intelligent-ui
description: Design and render offline, self-contained interactive HTML/SVG/JS widgets (diagrams, charts, simulators, calculators, comparison cards, visual explainers) via `render_widget`. Read this skill BEFORE calling `render_widget`.
---

# Intelligent UI — Interactive Inline Widget Guidelines

Call `render_widget(title, html, summary?, height?)` when an **interactive diagram, live chart, simulator, calculator, timeline, or comparison layout** communicates far better than static prose or ASCII art.

Do **not** call `render_widget` for ordinary Q&A, short code snippets, or simple markdown lists.

---

## 1. Strict Offline & Self-Contained Rules

Tobi renders widgets inside a zero-network sandboxed iframe (`sandbox="allow-scripts"`, CSP `default-src 'none'; connect-src 'none'`).

- **Inline everything**: Write clean vanilla HTML + `<style>` + `<script>` + inline `<svg>` / `<canvas>` directly in the `html` string.
- **Zero external URLs**: NEVER load CDN scripts (`cdn.jsdelivr.net`, `unpkg.com`), external fonts, external images, `fetch()`, or WebSockets — they are blocked by CSP.
- **Self-contained state**: Drive sliders, toggles, SVG charts, canvas animations, tabs, and filters with compact local JavaScript.

---

## 2. Automatic Tobi Theme Variables (Light & Dark Ready)

Tobi injects CSS custom properties onto `:root` and sets `data-theme="light"` or `data-theme="dark"` on `<html>` (updating live when the user switches themes):

| Variable | Role |
|---|---|
| `--tobi-bg` | Host surface background |
| `--tobi-surface` | Primary card background |
| `--tobi-surface-2` | Elevated / control surface |
| `--tobi-text` | Primary foreground text |
| `--tobi-text-muted` | Secondary / label text |
| `--tobi-border` | Subtle 1px hairline border color |
| `--tobi-accent` | Primary brand/accent color |
| `--tobi-accent-fg` | High-contrast text on `--tobi-accent` |
| `--tobi-success` | Positive / addition / healthy state |
| `--tobi-danger` | Error / destructive / warning state |
| `--tobi-font` | Host UI sans-serif font stack |
| `--tobi-mono` | Host monospace code font stack |

**Theme rules:**
- Use `background: transparent;` on `body` (Tobi Desktop supplies the outer card container & header bar).
- Always style text/surfaces using `var(--tobi-text)`, `var(--tobi-surface)`, `var(--tobi-border)`, and `var(--tobi-accent)` so both Light and Dark themes look native.
- Use clear semantic accents for SVG strokes/fills (avoid pure `#000` or `#fff` hardcoded colors that clash when theme toggles).

---

## 3. Conversational Bridge API (`window.tobi`)

Inside scripts, Tobi exposes `window.tobi`:

- `window.tobi.sendPrompt(text)`: Sends `text` back into the conversation as the user's next prompt (e.g., `"Explain step 3 of the KV-cache pipeline in detail"` or `"Use plan B and start editing"`). Great for interactive choice cards or drill-down buttons.
- `window.tobi.resize()`: Manually hints a height recalculation (automatic `ResizeObserver` also runs continuously).

---

## 4. Layout & Craft

- **No duplicate title header**: Tobi already renders the widget `title` above the frame. Start directly with the interactive diagram/controls.
- **Responsive width**: Fit smoothly inside `100%` width without horizontal scrollbars (`box-sizing: border-box`, flexible CSS grid, `max-width: 100%` on `<svg>`/`<canvas>`).
- **Compact & crisp**: Prefer `padding: 12px`–`16px`, clean 8px/12px radii, tabular numerals (`font-variant-numeric: tabular-nums`) on live numbers, and short `summary` text so CLI/TUI fallbacks stay readable.
- **Keep markup concise**: Keep the self-contained HTML/CSS/JS compact (typically under ~250–350 lines) so it renders quickly and avoids hitting output token limits.
