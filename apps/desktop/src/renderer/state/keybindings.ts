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
