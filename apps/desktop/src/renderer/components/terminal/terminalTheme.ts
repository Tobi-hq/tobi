/**
 * Light and dark xterm.js color palettes synchronized with Tobi Desktop themes.
 */
import type { ITheme } from '@xterm/xterm';

export const LIGHT_THEME: ITheme = {
  background: '#ffffff',
  foreground: '#1c1b1c',
  cursor: '#1c1b1c',
  cursorAccent: '#ffffff',
  selectionBackground: 'rgba(37, 99, 235, 0.22)',
  black: '#1c1b1c',
  red: '#b91c1c',
  green: '#15803d',
  yellow: '#a16207',
  blue: '#1d4ed8',
  magenta: '#7e22ce',
  cyan: '#0e7490',
  white: '#e5e7eb',
  brightBlack: '#6b7280',
  brightRed: '#dc2626',
  brightGreen: '#16a34a',
  brightYellow: '#ca8a04',
  brightBlue: '#2563eb',
  brightMagenta: '#9333ea',
  brightCyan: '#0891b2',
  brightWhite: '#ffffff',
};

export const DARK_THEME: ITheme = {
  background: '#0a0a0b',
  foreground: '#e8e4e8',
  cursor: '#e8e4e8',
  cursorAccent: '#0a0a0b',
  selectionBackground: 'rgba(96, 165, 250, 0.28)',
  black: '#18181b',
  red: '#f87171',
  green: '#4ade80',
  yellow: '#facc15',
  blue: '#60a5fa',
  magenta: '#c084fc',
  cyan: '#22d3ee',
  white: '#e4e4e7',
  brightBlack: '#71717a',
  brightRed: '#fca5a5',
  brightGreen: '#86efac',
  brightYellow: '#fde047',
  brightBlue: '#93c5fd',
  brightMagenta: '#d8b4fe',
  brightCyan: '#67e8f9',
  brightWhite: '#fafafa',
};

/** Return the xterm theme matching the current `<html>` dark/light class. */
export function currentTerminalTheme(): ITheme {
  return typeof document !== 'undefined' && document.documentElement.classList.contains('dark')
    ? DARK_THEME
    : LIGHT_THEME;
}
