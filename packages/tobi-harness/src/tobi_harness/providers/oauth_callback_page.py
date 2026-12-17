"""Self-contained HTML card renderer for Core's local OAuth loopback callback."""

from __future__ import annotations

import base64
import html

# Tobi black-eared kite (Milvus migrans lineatus) single-path mark from assets/brand/tobi-mark.svg.
_TOBI_MARK_PATH = (
    "M 224 116 C 292 116, 336 128, 376 150 C 418 158, 456 176, 462 208 "
    "C 465 224, 460 238, 452 248 C 450 251, 446 250, 444 246 "
    "C 434 226, 414 218, 392 220 C 358 223, 335 242, 330 272 "
    "C 326 298, 335 326, 344 362 C 347 376, 343 388, 332 394 "
    "C 318 402, 292 406, 260 406 C 192 406, 128 392, 70 370 "
    "C 54 364, 46 350, 50 334 C 56 310, 66 274, 80 234 "
    "C 104 166, 152 116, 224 116 Z "
    "M 328 155 C 272 138, 194 142, 148 178 C 114 205, 114 250, 150 273 "
    "C 182 293, 228 291, 268 271 C 275 267, 271 258, 264 260 "
    "C 228 271, 188 270, 166 253 C 142 235, 143 207, 169 189 "
    "C 208 162, 272 157, 324 168 C 332 170, 335 157, 328 155 Z "
    "M 271.5 196 A 20.5 20.5 0 1 0 312.5 196 A 20.5 20.5 0 1 0 271.5 196 Z "
    "M 283.5 197 A 10.5 10.5 0 1 0 304.5 197 A 10.5 10.5 0 1 0 283.5 197 Z "
    "M 374 167 C 388 171, 398 182, 398 194 C 398 202, 392 206, 382 207 "
    "C 358 209, 334 214, 310 222 C 303 224, 300 216, 307 213 "
    "C 330 202, 352 197, 366 194 C 372 192, 372 182, 366 174 "
    "C 363 169, 368 165, 374 167 Z"
)

_TOBI_MARK_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" '
    'width="22" height="22" aria-hidden="true">'
    f'<path fill="currentColor" fill-rule="evenodd" d="{_TOBI_MARK_PATH}"/></svg>'
)

_FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">'
    '<rect width="512" height="512" rx="112" fill="#111318"/>'
    f'<path fill="#f5f7fa" fill-rule="evenodd" d="{_TOBI_MARK_PATH}"/></svg>'
)
_FAVICON_DATA_URI = "data:image/svg+xml;base64," + base64.b64encode(
    _FAVICON_SVG.encode("utf-8")
).decode("ascii")

_CHECK_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24" '
    'fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" '
    'stroke-linejoin="round" aria-hidden="true">'
    '<path d="M20 6 9 17l-5-5"/></svg>'
)

_ALERT_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24" '
    'fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" '
    'stroke-linejoin="round" aria-hidden="true">'
    '<path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>'
)

_LOCK_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="13" height="13" '
    'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
    'stroke-linejoin="round" aria-hidden="true">'
    '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/>'
    '<path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>'
)


def prefers_zh(accept_language: str | None) -> bool:
    """Return True when the HTTP ``Accept-Language`` header prefers Chinese (``zh*``)."""
    if not accept_language:
        return False
    best_lang = ""
    best_q = -1.0
    for part in accept_language.split(","):
        segs = [s.strip() for s in part.split(";") if s.strip()]
        if not segs:
            continue
        tag = segs[0].lower()
        q = 1.0
        for param in segs[1:]:
            if param.lower().startswith("q="):
                try:
                    q = max(0.0, min(1.0, float(param[2:].strip())))
                except ValueError:
                    q = 0.0
        if q <= 0.0 or tag == "*":
            continue
        if q > best_q:
            best_q = q
            best_lang = tag
    return best_lang == "zh" or best_lang.startswith("zh-")


def render_oauth_callback_html(
    *,
    status: int,
    title: str,
    heading: str,
    message: str,
    provider_id: str = "",
    zh: bool = False,
) -> bytes:
    """Render a zero-dependency light/dark Tobi OAuth callback HTML page as UTF-8 bytes."""
    is_ok = 200 <= status < 300
    badge_cls = "badge ok" if is_ok else "badge err"
    badge_svg = _CHECK_SVG if is_ok else _ALERT_SVG
    lang_attr = "zh-CN" if zh else "en"
    footer_text = "Tobi · 本地安全回调" if zh else "Tobi · Local OAuth Callback"

    esc_title = html.escape(title, quote=True)
    esc_heading = html.escape(heading, quote=True)
    esc_message = html.escape(message, quote=True)
    prov_clean = provider_id.strip()
    prov_pill = (
        f'<span class="pill">{html.escape(prov_clean, quote=True)}</span>' if prov_clean else ""
    )

    doc = f"""<!doctype html>
<html lang="{lang_attr}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark">
<link rel="icon" type="image/svg+xml" href="{_FAVICON_DATA_URI}">
<title>Tobi - {esc_title}</title>
<style>
:root {{
  --bg: #f6f7f9;
  --card: #ffffff;
  --border: rgba(15, 23, 42, 0.09);
  --shadow: 0 12px 36px rgba(15, 23, 42, 0.08), 0 1px 3px rgba(15, 23, 42, 0.04);
  --ink: #111318;
  --muted: #5c6370;
  --pill-bg: #f0f2f6;
  --pill-ink: #3e4552;
  --ok-bg: rgba(16, 185, 129, 0.12);
  --ok-ink: #059669;
  --err-bg: rgba(244, 63, 94, 0.12);
  --err-ink: #e11d48;
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --bg: #0e1014;
    --card: #161920;
    --border: rgba(255, 255, 255, 0.09);
    --shadow: 0 16px 40px rgba(0, 0, 0, 0.45);
    --ink: #f2f4f8;
    --muted: #9aa2b1;
    --pill-bg: rgba(255, 255, 255, 0.07);
    --pill-ink: #cfd5e0;
    --ok-bg: rgba(52, 211, 153, 0.14);
    --ok-ink: #34d399;
    --err-bg: rgba(251, 113, 133, 0.14);
    --err-ink: #fb7185;
  }}
}}
* {{ box-sizing: border-box; }}
html, body {{
  height: 100%;
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Microsoft YaHei", sans-serif;
  background: var(--bg);
  color: var(--ink);
  -webkit-font-smoothing: antialiased;
}}
body {{
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
}}
main.card {{
  width: 100%;
  max-width: 420px;
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 16px;
  box-shadow: var(--shadow);
  padding: 28px 28px 22px;
  display: flex;
  flex-direction: column;
  gap: 20px;
  animation: tobi-pop 220ms cubic-bezier(0.2, 0.8, 0.2, 1) both;
}}
@keyframes tobi-pop {{
  from {{ opacity: 0; transform: translateY(6px) scale(0.985); }}
  to {{ opacity: 1; transform: translateY(0) scale(1); }}
}}
@media (prefers-reduced-motion: reduce) {{
  main.card {{ animation: none; }}
}}
.brand-row {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}}
.brand {{
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
  font-size: 14px;
  letter-spacing: -0.01em;
  color: var(--ink);
}}
.pill {{
  display: inline-flex;
  align-items: center;
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding: 3px 9px;
  border-radius: 999px;
  background: var(--pill-bg);
  color: var(--pill-ink);
  font-size: 12px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}}
.status-block {{
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 12px;
}}
.badge {{
  width: 48px;
  height: 48px;
  border-radius: 12px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}}
.badge.ok {{ background: var(--ok-bg); color: var(--ok-ink); }}
.badge.err {{ background: var(--err-bg); color: var(--err-ink); }}
h1 {{
  margin: 0;
  font-size: 19px;
  line-height: 1.3;
  font-weight: 650;
  letter-spacing: -0.015em;
}}
p.desc {{
  margin: 0;
  font-size: 14px;
  line-height: 1.6;
  color: var(--muted);
  word-break: break-word;
}}
.footer {{
  border-top: 1px solid var(--border);
  padding-top: 14px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--muted);
}}
</style>
</head>
<body>
  <main class="card">
    <div class="brand-row">
      <div class="brand">{_TOBI_MARK_SVG}<span>Tobi</span></div>
      {prov_pill}
    </div>
    <div class="status-block">
      <div class="{badge_cls}">{badge_svg}</div>
      <h1>{esc_heading}</h1>
      <p class="desc">{esc_message}</p>
    </div>
    <div class="footer">{_LOCK_SVG}<span>{html.escape(footer_text, quote=True)}</span></div>
  </main>
</body>
</html>
"""
    return doc.encode("utf-8")


__all__ = ["prefers_zh", "render_oauth_callback_html"]
