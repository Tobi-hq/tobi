---
name: intelligent-ui
description: Reference guide for Tobi Intelligent UI (`render_widget`), covering both the preferred native declarative `spec` format and the offline HTML/SVG/Canvas fallback mode.
---

# Intelligent UI — Seamless Inline Visual & Interactive Responses

Use `render_widget` **proactively** whenever visual cards, trend curves, comparisons, image galleries, interactive controls, or diagrams make an answer easier to grasp at a glance—including everyday questions like weather comparisons, product sizing, or science explainers. Skip it only when a brief plain-text reply is genuinely clearer.

### Composing Multi-Widget Responses
- **Multiple widgets per response are encouraged**: Each `render_widget` call renders inline at the exact point you emit it (with zero tool-call clutter once rendered).
- **Interleave prose and focused visuals**: For multi-part explanations, tutorials, or comparisons, emit **2–4 focused, single-purpose widgets** interleaved with short connecting prose (e.g., *intro prose → overview/KPIs widget → deeper explanation → interactive diagram or chart widget → takeaway → checklist/follow-up buttons*) rather than stopping after one widget or cramming everything into a single overcrowded box.
- **Avoid bloat**: Keep each widget focused on one clear visual job; don't emit redundant widgets that just repeat surrounding prose.

---

## 1. Preferred Mode: Native Declarative `spec`

Native `spec` widgets render directly inside the conversation stream using Tobi's native React typography, colors, and spacing—zero iframe chrome, zero theme mismatch, and 60–80% fewer tokens than HTML.

```json
{
  "title": "KV Cache Savings Estimator",
  "summary": "Interactive estimator comparing cached vs uncached token cost.",
  "spec": {
    "state": { "turns": 20, "hitRate": 85 },
    "body": [
      {
        "type": "grid",
        "columns": 2,
        "children": [
          { "type": "slider", "bind": "turns", "label": "Turns", "min": 5, "max": 60, "step": 5 },
          { "type": "slider", "bind": "hitRate", "label": "KV Hit Rate", "min": 0, "max": 99, "step": 1, "unit": "%" }
        ]
      },
      {
        "type": "grid",
        "columns": 2,
        "children": [
          { "type": "metric", "label": "Effective Hit Rate", "value": "{{hitRate}}%", "tone": "positive" },
          { "type": "metric", "label": "Est. Cached Turns", "value": "{{round(turns * hitRate / 100)}} / {{turns}}" }
        ]
      },
      {
        "type": "progress",
        "label": "Prefix cache efficiency",
        "value": "{{hitRate}}",
        "max": 100
      }
    ]
  }
}
```

### Supported Native Node Types
- **Layout**: `stack` (`direction`: `vertical`|`horizontal`, `gap`, `children`), `grid` (`columns`: 1–4, `children`), `card` (`title?`, `subtitle?`, `children`), `tabs` (`tabs: [{label, children}]`), `accordion` (`title`, `default_open?`, `children`), `divider`.
- **Display**: `heading` (`text`, `level?`), `text` (`text`, `muted?`, `mono?`), `metric` (`label`, `value`, `delta?`, `tone?`), `badge` (`text`, `tone?`), `callout` (`title?`, `text`, `tone?`), `kv` (`items: [{label, value}]`), `table` (`columns`, `rows`), `progress` (`label?`, `value`, `max?`), `bar_chart` (`items: [{label, value, display?, tone?}]`, `max?`), `line_chart` (`label?`, `items: [{label, value, display?}]`, `tone?`, `fill?`), `image_grid` (`columns?`, `items: [{url, title?, subtitle?, alt?}]`, HTTPS images only).
- **Interactive Controls** (update `state` locally with zero model round-trips):
  - `slider` (`bind`, `label`, `min`, `max`, `step?`, `unit?`)
  - `toggle` (`bind`, `label`, `description?`)
  - `segmented` (`bind`, `label?`, `options: [{label, value}]`)
  - `checklist` (`items: [{id, label, checked?}]`)
  - `button` (`label`, `variant?`, `action: "send_prompt" | "set_state"`, `prompt?`, `state_key?`, `state_value?`)
- **Live Expressions**: Any text or numeric value supports `{{stateKey}}` and safe arithmetic expressions (`+ - * / ( )`, `round`, `floor`, `ceil`, `min`, `max`, `abs`).

---

## 2. Custom Visual Mode: Offline `html` (SVG / Canvas)

Use `html` only when you need custom SVG architecture diagrams, Canvas plots, or bespoke interactive simulations that native components cannot express.

- **Seamless styling**: `body` has transparent background and inherits host typography (`14px`, `var(--tobi-font)`). Avoid adding redundant outer boxes, heavy borders, or duplicate title bars—blend directly into the conversation stream.
- **Strictly offline**: Zero external `<script>`, `<link>`, `<img>`, or `fetch()` URLs (blocked by `default-src 'none'; connect-src 'none'`).
- **Theme variables**: Use `var(--tobi-text)`, `var(--tobi-text-muted)`, `var(--tobi-surface)`, `var(--tobi-surface-2)`, `var(--tobi-border)`, `var(--tobi-accent)`, `var(--tobi-success)`, `var(--tobi-danger)`, `var(--tobi-font)`, `var(--tobi-mono)`.
- **Conversational bridge**: `window.tobi.sendPrompt(text)` sends a follow-up prompt into the conversation; `window.tobi.resize()` hints a height update.
