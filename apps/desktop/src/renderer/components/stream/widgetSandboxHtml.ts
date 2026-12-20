/**
 * widgetSandboxHtml — builds strictly offline, self-contained HTML documents
 * for Intelligent UI widgets (`<iframe sandbox="allow-scripts">`), injecting
 * Tobi Design Tokens (`--tobi-*`), live theme sync, ResizeObserver height
 * reporting, and the `window.tobi.sendPrompt(text)` bridge.
 */

export const WIDGET_CSP =
  "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; connect-src 'none'; form-action 'none';";

function mapHostTokensToCssVars(
  theme: 'light' | 'dark',
  tokens: Record<string, string>,
): Record<string, string> {
  const isDark = theme === 'dark';
  return {
    '--tobi-bg': tokens['--surface-container-lowest'] || (isDark ? '#141416' : '#ffffff'),
    '--tobi-surface': tokens['--surface-container-low'] || (isDark ? '#1c1d21' : '#f8f9fa'),
    '--tobi-surface-2': tokens['--surface-container'] || (isDark ? '#26282e' : '#f1f3f5'),
    '--tobi-text': tokens['--on-surface'] || (isDark ? '#e6e8ec' : '#18191b'),
    '--tobi-text-muted': tokens['--on-surface-variant'] || (isDark ? '#9ea4b0' : '#5f6368'),
    '--tobi-border': tokens['--hairline'] || (isDark ? 'rgba(255,255,255,0.12)' : 'rgba(0,0,0,0.1)'),
    '--tobi-accent': tokens['--primary'] || (isDark ? '#60a5fa' : '#2563eb'),
    '--tobi-accent-fg': tokens['--on-primary'] || '#ffffff',
    '--tobi-success': tokens['--diff-add'] || (isDark ? '#4ade80' : '#16a34a'),
    '--tobi-danger': tokens['--error'] || (isDark ? '#f87171' : '#dc2626'),
    '--tobi-font':
      tokens['--ui-font'] || 'Inter, "Noto Sans SC", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
    '--tobi-mono':
      tokens['--ui-code-font'] || '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace',
  };
}

function renderCssVarBlock(vars: Record<string, string>): string {
  const lines = Object.entries(vars).map(([k, v]) => `${k}: ${v};`);
  lines.push('font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans SC", sans-serif;');
  return `:root {\n  ${lines.join('\n  ')}\n}`;
}

function injectHeadAndBody(
  rawHtml: string,
  headInjection: string,
  theme: 'light' | 'dark',
): string {
  const trimmed = rawHtml.trim();
  const isFullDoc = /<!doctype|<html[\s>]/i.test(trimmed);
  if (!isFullDoc) {
    return `<!doctype html>
<html data-theme="${theme}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
${headInjection}
</head>
<body>
${trimmed}
</body>
</html>`;
  }

  let doc = trimmed;
  if (/<html\b/i.test(doc)) {
    doc = doc.replace(/<html\b([^>]*)>/i, (_m, attrs: string) => {
      if (/\bdata-theme=/.test(attrs)) return `<html${attrs}>`;
      return `<html data-theme="${theme}"${attrs}>`;
    });
  }
  if (/<head\b[^>]*>/i.test(doc)) {
    return doc.replace(/<head\b[^>]*>/i, (m) => `${m}\n${headInjection}`);
  }
  return doc.replace(/<html\b[^>]*>/i, (m) => `${m}\n<head>\n${headInjection}\n</head>`);
}

/** Build the sandboxed `srcDoc` HTML string for inline/inspector widget rendering. */
export function buildWidgetSrcDoc({
  widgetId,
  html,
  theme,
  tokens,
}: {
  widgetId: string;
  html: string;
  theme: 'light' | 'dark';
  tokens: Record<string, string>;
}): string {
  const mappedVars = mapHostTokensToCssVars(theme, tokens);
  const safeId = JSON.stringify(widgetId);
  const headInjection = `<meta http-equiv="Content-Security-Policy" content="${WIDGET_CSP}">
<meta name="color-scheme" content="${theme}">
<style>
${renderCssVarBlock(mappedVars)}
:root { color-scheme: ${theme}; }
* { box-sizing: border-box; }
html, body {
  margin: 0;
  padding: 0;
  background: transparent;
  color: var(--tobi-text);
  font-family: var(--tobi-font);
  font-size: 14px;
  line-height: 1.6;
  overflow-x: hidden;
}
body { padding: 4px 0; }
svg, canvas { max-width: 100%; }
button, input, select, textarea { font-family: inherit; color: inherit; }
</style>
<script>
(() => {
  const WIDGET_ID = ${safeId};
  const postResize = () => {
    try {
      const h = Math.max(
        document.documentElement ? document.documentElement.scrollHeight : 0,
        document.body ? document.body.scrollHeight : 0
      );
      if (h > 0 && window.parent) {
        window.parent.postMessage({ type: 'tobi:widget:resize', widgetId: WIDGET_ID, height: Math.ceil(h) }, '*');
      }
    } catch (_) {}
  };
  window.tobi = Object.freeze({
    sendPrompt(text) {
      if (typeof text !== 'string' || !text.trim() || !window.parent) return;
      window.parent.postMessage({ type: 'tobi:widget:send_prompt', widgetId: WIDGET_ID, text: text.trim() }, '*');
    },
    resize: postResize,
  });
  window.addEventListener('message', (ev) => {
    const d = ev && ev.data;
    if (!d || typeof d !== 'object') return;
    if (d.type === 'tobi:theme' && d.tokens && typeof d.tokens === 'object') {
      const root = document.documentElement;
      if (d.theme === 'dark' || d.theme === 'light') {
        root.setAttribute('data-theme', d.theme);
        root.style.colorScheme = d.theme;
      }
      for (const [k, v] of Object.entries(d.tokens)) {
        if (typeof k === 'string' && typeof v === 'string') {
          root.style.setProperty(k, v);
        }
      }
    }
  });
  const startResizeObserver = () => {
    postResize();
    if (typeof ResizeObserver !== 'undefined' && document.body) {
      const ro = new ResizeObserver(() => postResize());
      ro.observe(document.body);
      ro.observe(document.documentElement);
    }
  };
  if (document.readyState === 'loading') {
    window.addEventListener('DOMContentLoaded', startResizeObserver);
  } else {
    startResizeObserver();
  }
  window.addEventListener('load', postResize);
})();
</script>`;
  return injectHeadAndBody(html, headInjection, theme);
}

/** Map host theme tokens into `--tobi-*` CSS variables for live postMessage updates. */
export function buildWidgetThemePayload(
  theme: 'light' | 'dark',
  tokens: Record<string, string>,
): { theme: 'light' | 'dark'; tokens: Record<string, string> } {
  return {
    theme,
    tokens: mapHostTokensToCssVars(theme, tokens),
  };
}

/** Build a standalone `.html` file suitable for local download/export. */
export function buildExportableWidgetHtml({
  title,
  html,
  theme,
  tokens,
}: {
  title: string;
  html: string;
  theme: 'light' | 'dark';
  tokens: Record<string, string>;
}): string {
  const mappedVars = mapHostTokensToCssVars(theme, tokens);
  const safeTitle = title.replace(/[<>&]/g, '');
  const headInjection = `<title>${safeTitle || 'Tobi Widget'}</title>
<meta http-equiv="Content-Security-Policy" content="${WIDGET_CSP}">
<style>
${renderCssVarBlock(mappedVars)}
* { box-sizing: border-box; }
body {
  margin: 0 auto;
  max-width: 960px;
  padding: 24px;
  background: var(--tobi-bg);
  color: var(--tobi-text);
  font-size: 14px;
  line-height: 1.5;
}
svg, canvas { max-width: 100%; }
</style>`;
  return injectHeadAndBody(html, headInjection, theme);
}
