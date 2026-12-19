/**
 * Shared keybinding registry, chord normalizer/matcher, and persistence helpers.
 *
 * Pure renderer code — stores user overrides in `localStorage` for instant
 * startup and broadcasts `KEYBINDINGS_CHANGED_EVENT` so `App.tsx` applies new
 * bindings immediately without restart.
 */
import type { MsgKey } from '../i18n';

export type CommandId =
  | 'ui.sidebar.toggle'
  | 'ui.drawer.toggle'
  | 'command.palette'
  | 'thread.new'
  | 'ui.settings'
  | 'ui.zoom.in'
  | 'ui.zoom.out'
  | 'ui.zoom.reset';

export interface KeybindingDef {
  id: CommandId;
  labelKey: MsgKey;
  defaultChord: string;
}

export type KeybindingMap = Record<CommandId, string>;

export const DEFAULT_KEYBINDINGS: readonly KeybindingDef[] = [
  { id: 'ui.sidebar.toggle', labelKey: 'kb.action.sidebarToggle', defaultChord: 'Ctrl+B' },
  { id: 'ui.drawer.toggle', labelKey: 'kb.action.drawerToggle', defaultChord: 'Ctrl+J' },
  { id: 'command.palette', labelKey: 'kb.action.commandPalette', defaultChord: 'Ctrl+K' },
  { id: 'thread.new', labelKey: 'kb.action.newThread', defaultChord: 'Ctrl+N' },
  { id: 'ui.settings', labelKey: 'kb.action.settings', defaultChord: 'Ctrl+,' },
  { id: 'ui.zoom.in', labelKey: 'kb.action.zoomIn', defaultChord: 'Ctrl+=' },
  { id: 'ui.zoom.out', labelKey: 'kb.action.zoomOut', defaultChord: 'Ctrl+-' },
  { id: 'ui.zoom.reset', labelKey: 'kb.action.zoomReset', defaultChord: 'Ctrl+0' },
];

export const KEYBINDINGS_STORAGE_KEY = 'tobi.desktop.keybindings.v1';
export const KEYBINDINGS_CHANGED_EVENT = 'tobi:keybindings-changed';
export const PLUGIN_KEYBINDINGS_STORAGE_KEY = 'tobi.desktop.plugin_keybindings.v1';
export const PLUGIN_KEYBINDINGS_CHANGED_EVENT = 'tobi:plugin-keybindings-changed';

/** Non-rebindable built-in desktop shortcuts that plugins may never preempt. */
export const FIXED_CORE_CHORDS: readonly string[] = [
  'Ctrl+Shift+P',
  'Ctrl+Shift+B',
  'Ctrl+Shift+/',
  'Ctrl+Shift+?',
  'Ctrl+[',
  'Ctrl+]',
  'Alt+ArrowDown',
  'Alt+ArrowUp',
  'Ctrl+T',
  'Alt+Shift+P',
  'Ctrl+Alt+A',
  'Ctrl+D',
  'Ctrl+Shift+D',
];

export type PluginShortcutScope = 'global' | 'thread' | 'webview';

export interface PluginKeybindingEntry {
  /** Globally unique identifier: `${pluginId}:${shortcutId}`. */
  fullId: string;
  pluginId: string;
  shortcutId: string;
  viewId: string;
  label: string;
  defaultChord: string;
  scope: PluginShortcutScope;
  onTrigger: () => void;
}

export type PluginKeybindingOverrides = Record<string, string>;

export type RegisterPluginKeybindingResult =
  | { ok: true; fullId: string; chord: string }
  | { ok: false; reason: 'conflict' | 'invalid' };

const pluginRegistry = new Map<string, PluginKeybindingEntry>();
let pluginOverridesCache: PluginKeybindingOverrides | null = null;

const MODIFIER_KEYS = new Set(['Control', 'Shift', 'Alt', 'Meta', 'OS', 'AltGraph']);
const FUNCTION_KEY_RE = /^F([1-9]|1[0-2])$/i;

function normalizeMainKey(key: string): string {
  if (!key) return '';
  if (key === ' ') return 'Space';
  if (key === '+') return '=';
  if (key.length === 1) return key.toUpperCase();
  if (key === 'Escape') return 'Esc';
  if (FUNCTION_KEY_RE.test(key)) return key.toUpperCase();
  return key;
}

/** Build a fresh keybinding map populated with factory default chords. */
export function buildDefaultKeybindingMap(): KeybindingMap {
  const out = {} as KeybindingMap;
  for (const def of DEFAULT_KEYBINDINGS) {
    out[def.id] = def.defaultChord;
  }
  return out;
}

/** Merge persisted or server-supplied overrides onto the default keybinding map. */
export function mergeKeybindings(overrides: unknown): KeybindingMap {
  const base = buildDefaultKeybindingMap();
  if (!overrides || typeof overrides !== 'object' || Array.isArray(overrides)) {
    return base;
  }
  const rec = overrides as Record<string, unknown>;
  for (const def of DEFAULT_KEYBINDINGS) {
    const raw = rec[def.id];
    if (typeof raw === 'string') {
      base[def.id] = raw.trim();
    }
  }
  return base;
}

/** Extract only the chords that differ from their factory defaults. */
export function extractKeybindingOverrides(map: KeybindingMap): Record<string, string> {
  const out: Record<string, string> = {};
  for (const def of DEFAULT_KEYBINDINGS) {
    const val = (map[def.id] ?? '').trim();
    if (val !== def.defaultChord) {
      out[def.id] = val;
    }
  }
  return out;
}

/** Load user keybindings from `localStorage`, falling back to defaults. */
export function loadKeybindings(): KeybindingMap {
  try {
    const raw = window.localStorage.getItem(KEYBINDINGS_STORAGE_KEY);
    if (!raw) return buildDefaultKeybindingMap();
    return mergeKeybindings(JSON.parse(raw));
  } catch {
    return buildDefaultKeybindingMap();
  }
}

/** Persist keybindings to `localStorage` and notify live listeners. */
export function persistKeybindings(map: KeybindingMap): void {
  try {
    window.localStorage.setItem(KEYBINDINGS_STORAGE_KEY, JSON.stringify(map));
  } catch {
    /* ignore storage errors */
  }
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new Event(KEYBINDINGS_CHANGED_EVENT));
  }
}

/** Split a shortcut chord string (including `Ctrl++`) into normalized parts. */
export function parseChordParts(chord: string): string[] {
  if (!chord || !chord.trim()) return [];
  const trimmed = chord.trim();
  if (trimmed.endsWith('++')) {
    const prefix = trimmed
      .slice(0, -2)
      .split('+')
      .map((s) => s.trim())
      .filter(Boolean);
    return [...prefix, '+'];
  }
  return trimmed
    .split('+')
    .map((s) => s.trim())
    .filter(Boolean);
}

/** Format a DOM `KeyboardEvent` into a canonical chord string, or `null` if incomplete. */
export function eventToChord(e: KeyboardEvent): string | null {
  if (MODIFIER_KEYS.has(e.key)) return null;
  const mainKey = normalizeMainKey(e.key);
  if (!mainKey) return null;

  const hasPrimaryModifier = e.ctrlKey || e.altKey || e.metaKey;
  if (!hasPrimaryModifier && !FUNCTION_KEY_RE.test(mainKey)) {
    return null;
  }

  const parts: string[] = [];
  if (e.ctrlKey) parts.push('Ctrl');
  if (e.altKey) parts.push('Alt');
  if (e.metaKey) parts.push('Meta');
  if (e.shiftKey) parts.push('Shift');
  parts.push(mainKey);
  return parts.join('+');
}

/** Return true if a DOM `KeyboardEvent` matches the configured chord string. */
export function matchesChord(e: KeyboardEvent, chord: string | undefined): boolean {
  if (!chord || !chord.trim()) return false;
  const parts = parseChordParts(chord);
  if (parts.length === 0) return false;

  let needCtrl = false;
  let needAlt = false;
  let needMeta = false;
  let needShift = false;
  let targetKey = '';

  for (const part of parts) {
    const low = part.toLowerCase();
    if (low === 'ctrl' || low === 'control') needCtrl = true;
    else if (low === 'alt') needAlt = true;
    else if (low === 'meta' || low === 'cmd' || low === 'win') needMeta = true;
    else if (low === 'shift') needShift = true;
    else targetKey = normalizeMainKey(part);
  }

  if (!targetKey) return false;
  if (e.ctrlKey !== needCtrl) return false;
  if (e.altKey !== needAlt) return false;
  if (e.metaKey !== needMeta) return false;
  if (e.shiftKey !== needShift) return false;

  const pressed = normalizeMainKey(e.key);
  if (pressed === targetKey) return true;
  if (targetKey === '=' && (e.key === '+' || e.key === '=')) return true;
  return false;
}

// ---------------------------------------------------------------------------
// Controlled Plugin Keybindings Registry
// ---------------------------------------------------------------------------

function emitPluginKeybindingsChanged(): void {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new Event(PLUGIN_KEYBINDINGS_CHANGED_EVENT));
  }
}

/**
 * Normalize an accelerator string (e.g. `CommandOrControl+Shift+L`, `Ctrl+Alt+K`, `F9`)
 * into Tobi's canonical chord format (`Ctrl+Alt+Meta+Shift+<Key>`), or `null` if invalid.
 */
export function normalizeAccelerator(raw: string | undefined | null): string | null {
  if (!raw || typeof raw !== 'string') return null;
  const parts = parseChordParts(raw);
  if (parts.length === 0) return null;

  let ctrl = false;
  let alt = false;
  let meta = false;
  let shift = false;
  let mainKey = '';

  for (const part of parts) {
    const low = part.toLowerCase();
    if (low === 'ctrl' || low === 'control' || low === 'cmdorctrl' || low === 'commandorcontrol') {
      ctrl = true;
    } else if (low === 'alt' || low === 'option') {
      alt = true;
    } else if (low === 'meta' || low === 'cmd' || low === 'command' || low === 'super' || low === 'win') {
      meta = true;
    } else if (low === 'shift') {
      shift = true;
    } else {
      if (mainKey) return null; // multiple non-modifier keys
      mainKey = normalizeMainKey(part);
    }
  }

  if (!mainKey) return null;
  const hasPrimaryModifier = ctrl || alt || meta;
  if (!hasPrimaryModifier && !FUNCTION_KEY_RE.test(mainKey)) {
    return null;
  }

  const out: string[] = [];
  if (ctrl) out.push('Ctrl');
  if (alt) out.push('Alt');
  if (meta) out.push('Meta');
  if (shift) out.push('Shift');
  out.push(mainKey);
  return out.join('+');
}

/** Return true if `chord` collides with any active or fixed core desktop shortcut. */
export function isCoreChordConflict(chord: string, coreMap?: KeybindingMap): boolean {
  const normalized = normalizeAccelerator(chord);
  if (!normalized) return false;
  const target = normalized.toLowerCase();
  const activeCore = coreMap ?? loadKeybindings();
  for (const bound of Object.values(activeCore)) {
    const normBound = normalizeAccelerator(bound);
    if (normBound && normBound.toLowerCase() === target) {
      return true;
    }
  }
  for (const fixed of FIXED_CORE_CHORDS) {
    const normFixed = normalizeAccelerator(fixed);
    if (normFixed && normFixed.toLowerCase() === target) {
      return true;
    }
  }
  return false;
}

/** Load persisted user overrides for plugin keybindings from `localStorage`. */
export function loadPluginKeybindingOverrides(): PluginKeybindingOverrides {
  try {
    const raw = window.localStorage.getItem(PLUGIN_KEYBINDINGS_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        const out: PluginKeybindingOverrides = {};
        for (const [k, v] of Object.entries(parsed as Record<string, unknown>)) {
          if (typeof v === 'string') out[k] = v.trim();
        }
        pluginOverridesCache = out;
        return { ...out };
      }
    }
  } catch {
    /* ignore storage errors and fall back to in-memory cache */
  }
  return pluginOverridesCache ? { ...pluginOverridesCache } : {};
}

/** Persist user overrides for plugin keybindings and notify live listeners. */
export function persistPluginKeybindingOverrides(overrides: PluginKeybindingOverrides): void {
  pluginOverridesCache = { ...overrides };
  try {
    window.localStorage.setItem(PLUGIN_KEYBINDINGS_STORAGE_KEY, JSON.stringify(overrides));
  } catch {
    /* ignore storage errors */
  }
  emitPluginKeybindingsChanged();
}

/** Set or disable (`''`) a user override for a plugin shortcut. */
export function setPluginKeybindingOverride(fullId: string, chord: string): void {
  const overrides = loadPluginKeybindingOverrides();
  overrides[fullId] = chord.trim();
  persistPluginKeybindingOverrides(overrides);
}

/** Reset a single plugin shortcut back to its plugin-declared default chord. */
export function resetPluginKeybindingOverride(fullId: string): void {
  const overrides = loadPluginKeybindingOverrides();
  if (Object.prototype.hasOwnProperty.call(overrides, fullId)) {
    delete overrides[fullId];
    persistPluginKeybindingOverrides(overrides);
  }
}

/** Reset all user overrides for plugin shortcuts. */
export function resetAllPluginKeybindingOverrides(): void {
  persistPluginKeybindingOverrides({});
}

/** Resolve the effective active chord for a plugin shortcut (empty string if disabled or blocked by core). */
export function getEffectivePluginChord(
  entry: PluginKeybindingEntry,
  overrides?: PluginKeybindingOverrides,
  coreMap?: KeybindingMap,
): string {
  const map = overrides ?? loadPluginKeybindingOverrides();
  const hasOverride = Object.prototype.hasOwnProperty.call(map, entry.fullId);
  const raw = hasOverride ? map[entry.fullId] : entry.defaultChord;
  if (!raw || !raw.trim()) return '';
  const normalized = normalizeAccelerator(raw);
  if (!normalized) return '';
  if (isCoreChordConflict(normalized, coreMap)) return '';
  return normalized;
}

/** Register a controlled plugin shortcut; rejects core or cross-plugin conflicts. */
export function registerPluginKeybinding(params: {
  pluginId: string;
  viewId: string;
  id: string;
  accelerator: string;
  label?: string;
  scope?: string;
  onTrigger: () => void;
}): RegisterPluginKeybindingResult {
  const shortcutId = typeof params.id === 'string' ? params.id.trim() : '';
  if (!shortcutId || shortcutId.length > 128) {
    return { ok: false, reason: 'invalid' };
  }
  const normalized = normalizeAccelerator(params.accelerator);
  if (!normalized) {
    return { ok: false, reason: 'invalid' };
  }

  const coreMap = loadKeybindings();
  if (isCoreChordConflict(normalized, coreMap)) {
    return { ok: false, reason: 'conflict' };
  }

  const fullId = `${params.pluginId}:${shortcutId}`;
  const overrides = loadPluginKeybindingOverrides();

  for (const existing of pluginRegistry.values()) {
    if (existing.fullId === fullId) continue;
    const existingChord = getEffectivePluginChord(existing, overrides, coreMap);
    if (existingChord && existingChord.toLowerCase() === normalized.toLowerCase()) {
      return { ok: false, reason: 'conflict' };
    }
  }

  const scope: PluginShortcutScope =
    params.scope === 'thread' || params.scope === 'webview' ? params.scope : 'global';

  const entry: PluginKeybindingEntry = {
    fullId,
    pluginId: params.pluginId,
    shortcutId,
    viewId: params.viewId,
    label: (params.label ?? '').trim() || shortcutId,
    defaultChord: normalized,
    scope,
    onTrigger: params.onTrigger,
  };

  pluginRegistry.set(fullId, entry);
  emitPluginKeybindingsChanged();

  return {
    ok: true,
    fullId,
    chord: getEffectivePluginChord(entry, overrides, coreMap),
  };
}

/** Unregister a single plugin shortcut by `(pluginId, shortcutId)`. */
export function unregisterPluginKeybinding(pluginId: string, shortcutId: string): boolean {
  const fullId = `${pluginId}:${shortcutId.trim()}`;
  const deleted = pluginRegistry.delete(fullId);
  if (deleted) emitPluginKeybindingsChanged();
  return deleted;
}

/** Unregister all shortcuts owned by a plugin view (e.g. on WebView unmount/reload). */
export function unregisterPluginKeybindingsForView(pluginId: string, viewId: string): void {
  let changed = false;
  for (const [key, entry] of pluginRegistry.entries()) {
    if (entry.pluginId === pluginId && entry.viewId === viewId) {
      pluginRegistry.delete(key);
      changed = true;
    }
  }
  if (changed) emitPluginKeybindingsChanged();
}

/** Return a stable sorted snapshot of all live plugin keybindings. */
export function getPluginKeybindings(): PluginKeybindingEntry[] {
  return Array.from(pluginRegistry.values()).sort((a, b) => a.fullId.localeCompare(b.fullId));
}

/** Match a DOM `KeyboardEvent` against live plugin keybindings (strictly lower priority than core). */
export function matchPluginKeybinding(
  e: KeyboardEvent,
  coreMap: KeybindingMap,
  ctx: { hasThread: boolean; paletteOpen: boolean },
): PluginKeybindingEntry | null {
  if (pluginRegistry.size === 0) return null;
  const overrides = loadPluginKeybindingOverrides();
  for (const entry of pluginRegistry.values()) {
    if (entry.scope === 'thread' && (!ctx.hasThread || ctx.paletteOpen)) {
      continue;
    }
    const chord = getEffectivePluginChord(entry, overrides, coreMap);
    if (!chord) continue;
    if (matchesChord(e, chord)) {
      return entry;
    }
  }
  return null;
}

/** Clear all live plugin keybindings (intended for unit tests). */
export function clearPluginKeybindingRegistry(): void {
  pluginRegistry.clear();
}
