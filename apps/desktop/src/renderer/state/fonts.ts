/**
 * Typography Presets, Stack Resolution & On-Demand Local Font Chunk Loader.
 *
 * Default pairing (Scheme B): Inter + JetBrains Mono (eagerly bundled) with
 * CJK `Noto Sans SC` deferred post-paint and optional presets (`Geist`,
 * `IBM Plex`) dynamically imported from local Vite chunks ONLY when selected.
 * Zero CDN calls — strictly `connect-src 'none'` compliant.
 */

export type UiFontPresetId = 'inter' | 'geist' | 'ibm-plex' | 'system';
export type CodeFontPresetId = 'jetbrains-mono' | 'geist-mono' | 'ibm-plex-mono' | 'system';

export interface FontPreset<T extends string> {
  id: T;
  labelKey: string;
  descKey: string;
  license: 'SIL OFL 1.1' | 'System';
  stack: string;
  isDefault?: boolean;
}

export const DEFAULT_UI_FONT_ID: UiFontPresetId = 'inter';
export const DEFAULT_CODE_FONT_ID: CodeFontPresetId = 'jetbrains-mono';

export const DEFAULT_UI_FONT_STACK =
  "'Inter Variable', 'Noto Sans SC Variable', 'PingFang SC', 'Microsoft YaHei UI', system-ui, sans-serif";

export const DEFAULT_CODE_FONT_STACK =
  "'JetBrains Mono Variable', 'Noto Sans SC Variable', 'Cascadia Code', ui-monospace, monospace";

export const UI_FONT_PRESETS: FontPreset<UiFontPresetId>[] = [
  {
    id: 'inter',
    labelKey: 'typography.ui.inter.label',
    descKey: 'typography.ui.inter.desc',
    license: 'SIL OFL 1.1',
    stack: DEFAULT_UI_FONT_STACK,
    isDefault: true,
  },
  {
    id: 'geist',
    labelKey: 'typography.ui.geist.label',
    descKey: 'typography.ui.geist.desc',
    license: 'SIL OFL 1.1',
    stack:
      "'Geist', 'Noto Sans SC Variable', 'PingFang SC', 'Microsoft YaHei UI', system-ui, sans-serif",
  },
  {
    id: 'ibm-plex',
    labelKey: 'typography.ui.ibm.label',
    descKey: 'typography.ui.ibm.desc',
    license: 'SIL OFL 1.1',
    stack:
      "'IBM Plex Sans', 'Noto Sans SC Variable', 'PingFang SC', 'Microsoft YaHei UI', system-ui, sans-serif",
  },
  {
    id: 'system',
    labelKey: 'typography.ui.system.label',
    descKey: 'typography.ui.system.desc',
    license: 'System',
    stack:
      "system-ui, -apple-system, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei UI', sans-serif",
  },
];

export const CODE_FONT_PRESETS: FontPreset<CodeFontPresetId>[] = [
  {
    id: 'jetbrains-mono',
    labelKey: 'typography.code.jetbrains.label',
    descKey: 'typography.code.jetbrains.desc',
    license: 'SIL OFL 1.1',
    stack: DEFAULT_CODE_FONT_STACK,
    isDefault: true,
  },
  {
    id: 'geist-mono',
    labelKey: 'typography.code.geist.label',
    descKey: 'typography.code.geist.desc',
    license: 'SIL OFL 1.1',
    stack:
      "'Geist Mono', 'Noto Sans SC Variable', 'Cascadia Code', ui-monospace, monospace",
  },
  {
    id: 'ibm-plex-mono',
    labelKey: 'typography.code.ibm.label',
    descKey: 'typography.code.ibm.desc',
    license: 'SIL OFL 1.1',
    stack:
      "'IBM Plex Mono', 'Noto Sans SC Variable', 'Cascadia Code', ui-monospace, monospace",
  },
  {
    id: 'system',
    labelKey: 'typography.code.system.label',
    descKey: 'typography.code.system.desc',
    license: 'System',
    stack: "'Cascadia Code', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace",
  },
];

// ---------------------------------------------------------------------------
// On-demand local font CSS chunk loading (deduplicated)
// ---------------------------------------------------------------------------

const loadedFontChunks = new Map<string, Promise<unknown>>();
let cjkDeferredScheduled = false;

function loadChunkOnce(key: string, loader: () => Promise<unknown>): Promise<unknown> {
  const existing = loadedFontChunks.get(key);
  if (existing) return existing;
  const promise = loader().catch(() => {
    loadedFontChunks.delete(key);
  });
  loadedFontChunks.set(key, promise);
  return promise;
}

/** Dynamically load the local bundled CSS for a non-default UI font preset. */
export function ensureUiFontLoaded(presetId: UiFontPresetId): Promise<unknown> {
  if (typeof window === 'undefined') return Promise.resolve();
  if (presetId === 'geist') {
    return loadChunkOnce('ui:geist', () =>
      Promise.all([
        import('@fontsource/geist-sans/latin-400.css'),
        import('@fontsource/geist-sans/latin-500.css'),
        import('@fontsource/geist-sans/latin-600.css'),
      ]),
    );
  }
  if (presetId === 'ibm-plex') {
    return loadChunkOnce('ui:ibm-plex', () =>
      Promise.all([
        import('@fontsource/ibm-plex-sans/latin-400.css'),
        import('@fontsource/ibm-plex-sans/latin-500.css'),
        import('@fontsource/ibm-plex-sans/latin-600.css'),
      ]),
    );
  }
  return Promise.resolve();
}

/** Dynamically load the local bundled CSS for a non-default code font preset. */
export function ensureCodeFontLoaded(presetId: CodeFontPresetId): Promise<unknown> {
  if (typeof window === 'undefined') return Promise.resolve();
  if (presetId === 'geist-mono') {
    return loadChunkOnce('code:geist-mono', () =>
      Promise.all([
        import('@fontsource/geist-mono/latin-400.css'),
        import('@fontsource/geist-mono/latin-500.css'),
        import('@fontsource/geist-mono/latin-600.css'),
      ]),
    );
  }
  if (presetId === 'ibm-plex-mono') {
    return loadChunkOnce('code:ibm-plex-mono', () =>
      Promise.all([
        import('@fontsource/ibm-plex-mono/latin-400.css'),
        import('@fontsource/ibm-plex-mono/latin-500.css'),
        import('@fontsource/ibm-plex-mono/latin-600.css'),
      ]),
    );
  }
  return Promise.resolve();
}

/** Dynamically load the local CJK variable font CSS chunk (`Noto Sans SC`). */
export function ensureCjkFontLoaded(): Promise<unknown> {
  if (typeof window === 'undefined') return Promise.resolve();
  return loadChunkOnce('cjk:noto-sans-sc', () => import('@fontsource-variable/noto-sans-sc/wght.css'));
}

function scheduleDeferredCjkLoad(): void {
  if (cjkDeferredScheduled || typeof window === 'undefined' || typeof document === 'undefined') {
    return;
  }
  cjkDeferredScheduled = true;
  const trigger = () => {
    const ric = (window as Window & { requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number })
      .requestIdleCallback;
    if (typeof ric === 'function') {
      ric(() => void ensureCjkFontLoaded(), { timeout: 2500 });
    } else {
      window.setTimeout(() => void ensureCjkFontLoaded(), 1200);
    }
  };
  if (typeof window.requestAnimationFrame === 'function') {
    window.requestAnimationFrame(() => window.setTimeout(trigger, 0));
  } else {
    trigger();
  }
}

// ---------------------------------------------------------------------------
// Stack resolution
// ---------------------------------------------------------------------------

function quoteCustomFamily(raw: string): string {
  const clean = raw.trim().replace(/[;{}]/g, '');
  if (!clean) return '';
  if (clean.includes(',') || clean.startsWith("'") || clean.startsWith('"')) {
    return clean;
  }
  return `'${clean.replace(/'/g, '')}'`;
}

/** Return true if `raw` matches a built-in UI font preset id. */
export function isUiFontPreset(raw?: string | null): raw is UiFontPresetId {
  const key = (raw ?? '').trim().toLowerCase();
  return UI_FONT_PRESETS.some((p) => p.id === key);
}

/** Return true if `raw` matches a built-in code font preset id. */
export function isCodeFontPreset(raw?: string | null): raw is CodeFontPresetId {
  const key = (raw ?? '').trim().toLowerCase();
  return CODE_FONT_PRESETS.some((p) => p.id === key);
}

/** Resolve a UI font setting to a CSS `font-family` stack, loading non-default chunks on demand. */
export function resolveUiFontStack(raw?: string | null): string {
  scheduleDeferredCjkLoad();
  const clean = (raw ?? '').trim();
  if (!clean) return DEFAULT_UI_FONT_STACK;
  const lower = clean.toLowerCase();
  const preset = UI_FONT_PRESETS.find((p) => p.id === lower);
  if (preset) {
    if (preset.id === 'geist' || preset.id === 'ibm-plex') {
      void ensureUiFontLoaded(preset.id);
    }
    return preset.stack;
  }
  const quoted = quoteCustomFamily(clean);
  return quoted ? `${quoted}, ${DEFAULT_UI_FONT_STACK}` : DEFAULT_UI_FONT_STACK;
}

/** Resolve a code font setting to a CSS `font-family` stack, loading non-default chunks on demand. */
export function resolveCodeFontStack(raw?: string | null): string {
  scheduleDeferredCjkLoad();
  const clean = (raw ?? '').trim();
  if (!clean) return DEFAULT_CODE_FONT_STACK;
  const lower = clean.toLowerCase();
  const preset = CODE_FONT_PRESETS.find((p) => p.id === lower);
  if (preset) {
    if (preset.id === 'geist-mono' || preset.id === 'ibm-plex-mono') {
      void ensureCodeFontLoaded(preset.id);
    }
    return preset.stack;
  }
  const quoted = quoteCustomFamily(clean);
  return quoted ? `${quoted}, ${DEFAULT_CODE_FONT_STACK}` : DEFAULT_CODE_FONT_STACK;
}
