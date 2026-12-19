/**
 * NativeWidgetRenderer — renders Tobi Intelligent UI declarative `spec` nodes
 * directly with Tobi's native React typography, colors, and interactive state
 * (zero iframe chrome, zero eval, strict 4px spacing grid).
 */
import { useCallback, useMemo, useState } from 'react';
import type { NativeWidgetNode, NativeWidgetSpec, WidgetTone } from '../../../rpc/protocol';
import { Icon, cx } from '../ui';

type StateValue = string | number | boolean;
type WidgetState = Record<string, StateValue>;

// ---------------------------------------------------------------------------
// Safe, eval-free arithmetic & template expression evaluator
// ---------------------------------------------------------------------------

type ExprToken =
  | { kind: 'num'; value: number }
  | { kind: 'id'; value: string }
  | { kind: 'op'; value: string }
  | { kind: 'paren'; value: '(' | ')' }
  | { kind: 'comma' };

function tokenizeExpr(src: string): ExprToken[] | null {
  const out: ExprToken[] = [];
  let i = 0;
  while (i < src.length) {
    const ch = src[i];
    if (/\s/.test(ch)) {
      i += 1;
      continue;
    }
    if (/[0-9.]/.test(ch)) {
      let j = i;
      while (j < src.length && /[0-9.]/.test(src[j])) j += 1;
      const n = Number(src.slice(i, j));
      if (!Number.isFinite(n)) return null;
      out.push({ kind: 'num', value: n });
      i = j;
      continue;
    }
    if (/[a-zA-Z_]/.test(ch)) {
      let j = i;
      while (j < src.length && /[a-zA-Z0-9_.]/.test(src[j])) j += 1;
      out.push({ kind: 'id', value: src.slice(i, j) });
      i = j;
      continue;
    }
    if (ch === '+' || ch === '-' || ch === '*' || ch === '/') {
      out.push({ kind: 'op', value: ch });
      i += 1;
      continue;
    }
    if (ch === '(' || ch === ')') {
      out.push({ kind: 'paren', value: ch });
      i += 1;
      continue;
    }
    if (ch === ',') {
      out.push({ kind: 'comma' });
      i += 1;
      continue;
    }
    return null;
  }
  return out;
}

const MATH_FNS: Record<string, (...args: number[]) => number> = {
  round: (x, digits = 0) => {
    const factor = 10 ** Math.max(0, Math.min(6, Math.trunc(digits)));
    return Math.round(x * factor) / factor;
  },
  floor: (x) => Math.floor(x),
  ceil: (x) => Math.ceil(x),
  abs: (x) => Math.abs(x),
  min: (...xs) => Math.min(...xs),
  max: (...xs) => Math.max(...xs),
};

export function evalNumericExpr(expr: string, state: WidgetState): number | null {
  const tokens = tokenizeExpr(expr.trim());
  if (!tokens || tokens.length === 0) return null;
  let pos = 0;

  const peek = (): ExprToken | undefined => tokens[pos];
  const consume = (): ExprToken => tokens[pos++];

  const parseAdd = (): number | null => {
    let left = parseMul();
    if (left === null) return null;
    while (peek()?.kind === 'op' && (peek() as { value: string }).value.match(/^[+-]$/)) {
      const op = (consume() as { value: string }).value;
      const right = parseMul();
      if (right === null) return null;
      left = op === '+' ? left + right : left - right;
    }
    return left;
  };

  const parseMul = (): number | null => {
    let left = parseUnary();
    if (left === null) return null;
    while (peek()?.kind === 'op' && (peek() as { value: string }).value.match(/^[*/]$/)) {
      const op = (consume() as { value: string }).value;
      const right = parseUnary();
      if (right === null) return null;
      if (op === '/') {
        if (right === 0) return 0;
        left = left / right;
      } else {
        left = left * right;
      }
    }
    return left;
  };

  const parseUnary = (): number | null => {
    const tk = peek();
    if (tk?.kind === 'op' && (tk.value === '+' || tk.value === '-')) {
      consume();
      const val = parseUnary();
      if (val === null) return null;
      return tk.value === '-' ? -val : val;
    }
    return parsePrimary();
  };

  const parsePrimary = (): number | null => {
    const tk = peek();
    if (!tk) return null;
    if (tk.kind === 'num') {
      consume();
      return tk.value;
    }
    if (tk.kind === 'paren' && tk.value === '(') {
      consume();
      const inner = parseAdd();
      if (inner === null) return null;
      const close = peek();
      if (!close || close.kind !== 'paren' || close.value !== ')') return null;
      consume();
      return inner;
    }
    if (tk.kind === 'id') {
      consume();
      const next = peek();
      if (next?.kind === 'paren' && next.value === '(') {
        const fn = MATH_FNS[tk.value];
        if (!fn) return null;
        consume();
        const args: number[] = [];
        if (peek()?.kind !== 'paren' || (peek() as { value?: string }).value !== ')') {
          while (true) {
            const arg = parseAdd();
            if (arg === null) return null;
            args.push(arg);
            if (peek()?.kind === 'comma') {
              consume();
            } else {
              break;
            }
          }
        }
        const close = peek();
        if (!close || close.kind !== 'paren' || close.value !== ')') return null;
        consume();
        const res = fn(...args);
        return Number.isFinite(res) ? res : null;
      }
      const raw = state[tk.value];
      if (typeof raw === 'number') return raw;
      if (typeof raw === 'boolean') return raw ? 1 : 0;
      if (typeof raw === 'string' && raw.trim() !== '') {
        const parsed = Number(raw);
        return Number.isFinite(parsed) ? parsed : null;
      }
      return null;
    }
    return null;
  };

  const val = parseAdd();
  if (val === null || pos !== tokens.length || !Number.isFinite(val)) return null;
  return val;
}

function formatNumber(n: number): string {
  if (Number.isInteger(n)) return String(n);
  return String(Number(n.toFixed(2)));
}

export function interpolateText(raw: unknown, state: WidgetState): string {
  if (raw === null || raw === undefined) return '';
  const text = String(raw);
  if (!text.includes('{{')) return text;
  return text.replace(/\{\{([^}]+)\}\}/g, (_match, inner: string) => {
    const key = inner.trim();
    if (Object.prototype.hasOwnProperty.call(state, key)) {
      const v = state[key];
      if (typeof v === 'number') return formatNumber(v);
      return String(v);
    }
    const num = evalNumericExpr(key, state);
    if (num !== null) return formatNumber(num);
    return '';
  });
}

function resolveNumber(raw: unknown, state: WidgetState, fallback = 0): number {
  if (typeof raw === 'number' && Number.isFinite(raw)) return raw;
  if (typeof raw === 'string') {
    const trimmed = raw.trim();
    const unwrapped =
      trimmed.startsWith('{{') && trimmed.endsWith('}}') ? trimmed.slice(2, -2).trim() : trimmed;
    const direct = Number(unwrapped);
    if (Number.isFinite(direct)) return direct;
    const evaluated = evalNumericExpr(unwrapped, state);
    if (evaluated !== null) return evaluated;
  }
  return fallback;
}

function toneTextClass(tone?: string): string {
  switch (tone as WidgetTone | undefined) {
    case 'positive':
      return 'text-diff-add';
    case 'danger':
      return 'text-diff-del';
    case 'warning':
      return 'text-warning';
    case 'accent':
      return 'text-primary';
    default:
      return 'text-on-surface';
  }
}

function toneBarClass(tone?: string): string {
  switch (tone as WidgetTone | undefined) {
    case 'positive':
      return 'bg-diff-add';
    case 'danger':
      return 'bg-diff-del';
    case 'warning':
      return 'bg-warning';
    case 'neutral':
      return 'bg-on-surface-variant/60';
    case 'accent':
    default:
      return 'bg-primary';
  }
}

function toneBadgeClass(tone?: string): string {
  switch (tone as WidgetTone | undefined) {
    case 'positive':
      return 'border-diff-add/30 bg-diff-add/10 text-diff-add';
    case 'danger':
      return 'border-diff-del/30 bg-diff-del/10 text-diff-del';
    case 'warning':
      return 'border-warning/30 bg-warning/10 text-warning';
    case 'accent':
      return 'border-primary/30 bg-primary/10 text-primary';
    default:
      return 'border-hairline bg-surface-container text-on-surface-variant';
  }
}

function isSafeImageUrl(raw: unknown): string | null {
  if (typeof raw !== 'string') return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  if (trimmed.startsWith('https://')) return trimmed;
  if (/^data:image\/(?:png|jpeg|jpg|webp|gif|svg\+xml);base64,/i.test(trimmed)) return trimmed;
  return null;
}

function toneStrokeColor(tone?: string): string {
  switch (tone as WidgetTone | undefined) {
    case 'positive':
      return 'var(--diff-add, #16a34a)';
    case 'danger':
      return 'var(--error, #dc2626)';
    case 'warning':
      return 'var(--warning, #d97706)';
    case 'neutral':
      return 'var(--on-surface-variant, #6b7280)';
    case 'accent':
    default:
      return 'var(--primary, #2563eb)';
  }
}

// ---------------------------------------------------------------------------
// Interactive sub-components (Tabs, Accordion, Checklist)
// ---------------------------------------------------------------------------

function TabsNodeView({
  node,
  renderChildren,
}: {
  node: NativeWidgetNode;
  renderChildren: (children: unknown) => React.ReactNode;
}) {
  const tabs = Array.isArray(node.tabs)
    ? (node.tabs as Array<{ label?: unknown; children?: unknown }>)
    : [];
  const [active, setActive] = useState(0);
  if (tabs.length === 0) return null;
  const safeIdx = Math.min(active, tabs.length - 1);
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap gap-1 border-b border-hairline/70 pb-2">
        {tabs.map((tab, idx) => (
          <button
            key={idx}
            type="button"
            onClick={() => setActive(idx)}
            className={cx(
              'rounded-md px-3 py-1 font-label text-label-md transition-colors',
              idx === safeIdx
                ? 'bg-surface-container text-on-surface'
                : 'text-on-surface-variant hover:bg-surface-container-low hover:text-on-surface',
            )}
          >
            {String(tab.label ?? `Tab ${idx + 1}`)}
          </button>
        ))}
      </div>
      <div>{renderChildren(tabs[safeIdx]?.children)}</div>
    </div>
  );
}

function AccordionNodeView({
  node,
  state,
  renderChildren,
}: {
  node: NativeWidgetNode;
  state: WidgetState;
  renderChildren: (children: unknown) => React.ReactNode;
}) {
  const [open, setOpen] = useState(Boolean(node.default_open));
  return (
    <div className="rounded-lg border border-hairline/70 bg-surface-container-low/40">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left font-label text-label-md text-on-surface transition-colors hover:bg-surface-container-low/70"
      >
        <span>{interpolateText(node.title, state)}</span>
        <Icon name={open ? 'expand_less' : 'expand_more'} size={15} className="text-on-surface-variant" />
      </button>
      {open && (
        <div className="border-t border-hairline/60 px-3 py-3">{renderChildren(node.children)}</div>
      )}
    </div>
  );
}

function ChecklistNodeView({
  node,
  state,
}: {
  node: NativeWidgetNode;
  state: WidgetState;
}) {
  const rawItems = Array.isArray(node.items)
    ? (node.items as Array<{ id?: unknown; label?: unknown; checked?: unknown }>)
    : [];
  const [checkedMap, setCheckedMap] = useState<Record<string, boolean>>(() => {
    const init: Record<string, boolean> = {};
    rawItems.forEach((it, idx) => {
      const k = String(it.id ?? idx);
      init[k] = Boolean(it.checked);
    });
    return init;
  });
  if (rawItems.length === 0) return null;
  const doneCount = rawItems.filter((it, idx) => checkedMap[String(it.id ?? idx)]).length;
  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center justify-between font-label text-label-sm text-on-surface-variant">
        <span>{interpolateText(node.label ?? '', state)}</span>
        <span className="tabular-nums">
          {doneCount}/{rawItems.length}
        </span>
      </div>
      <div className="flex flex-col gap-1">
        {rawItems.map((it, idx) => {
          const k = String(it.id ?? idx);
          const isChecked = Boolean(checkedMap[k]);
          return (
            <label
              key={k}
              className="flex cursor-pointer items-center gap-2 rounded-md px-2 py-1 font-body text-body-md text-on-surface transition-colors hover:bg-surface-container-low/70"
            >
              <input
                type="checkbox"
                checked={isChecked}
                onChange={() => setCheckedMap((prev) => ({ ...prev, [k]: !prev[k] }))}
                className="h-4 w-4 rounded border-hairline accent-primary"
              />
              <span className={cx(isChecked && 'text-on-surface-variant line-through')}>
                {interpolateText(it.label, state)}
              </span>
            </label>
          );
        })}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main NativeWidgetRenderer
// ---------------------------------------------------------------------------

export interface NativeWidgetRendererProps {
  spec: NativeWidgetSpec;
  onSendWidgetPrompt?: (text: string) => void;
}

export function NativeWidgetRenderer({ spec, onSendWidgetPrompt }: NativeWidgetRendererProps) {
  const initialState = useMemo<WidgetState>(() => {
    const out: WidgetState = {};
    if (spec.state && typeof spec.state === 'object') {
      for (const [k, v] of Object.entries(spec.state)) {
        if (typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean') {
          out[k] = v;
        }
      }
    }
    return out;
  }, [spec.state]);

  const [state, setState] = useState<WidgetState>(initialState);

  const updateKey = useCallback((key: string, value: StateValue) => {
    setState((prev) => (prev[key] === value ? prev : { ...prev, [key]: value }));
  }, []);

  const renderNode = useCallback(
    (node: NativeWidgetNode, key: string, depth: number): React.ReactNode => {
      if (!node || typeof node !== 'object' || depth > 12) return null;
      const type = String(node.type || '').trim();

      const renderChildren = (raw: unknown) => {
        if (!Array.isArray(raw)) return null;
        return (
          <div className="flex flex-col gap-3">
            {(raw as NativeWidgetNode[]).map((child, idx) =>
              renderNode(child, `${key}-${idx}`, depth + 1),
            )}
          </div>
        );
      };

      switch (type) {
        case 'stack': {
          const horiz = node.direction === 'horizontal';
          const gapCls =
            node.gap === 'sm' ? 'gap-2' : node.gap === 'lg' ? 'gap-4' : 'gap-3';
          const kids = Array.isArray(node.children) ? (node.children as NativeWidgetNode[]) : [];
          return (
            <div
              key={key}
              className={cx(
                'flex',
                horiz ? 'flex-wrap items-center' : 'flex-col',
                gapCls,
              )}
            >
              {kids.map((child, idx) => renderNode(child, `${key}-${idx}`, depth + 1))}
            </div>
          );
        }

        case 'grid': {
          const cols = Math.max(1, Math.min(4, Number(node.columns) || 2));
          const colCls =
            cols === 1
              ? 'grid-cols-1'
              : cols === 2
                ? 'grid-cols-1 sm:grid-cols-2'
                : cols === 3
                  ? 'grid-cols-1 sm:grid-cols-3'
                  : 'grid-cols-2 sm:grid-cols-4';
          const kids = Array.isArray(node.children) ? (node.children as NativeWidgetNode[]) : [];
          return (
            <div key={key} className={cx('grid gap-3', colCls)}>
              {kids.map((child, idx) => renderNode(child, `${key}-${idx}`, depth + 1))}
            </div>
          );
        }

        case 'card': {
          return (
            <div
              key={key}
              className="flex flex-col gap-2 rounded-lg border border-hairline/70 bg-surface-container-low/45 p-3"
            >
              {(node.title || node.subtitle) ? (
                <div className="flex flex-col gap-1">
                  {node.title ? (
                    <div className="font-title text-title-sm text-on-surface">
                      {interpolateText(node.title, state)}
                    </div>
                  ) : null}
                  {node.subtitle ? (
                    <div className="font-body text-body-sm text-on-surface-variant">
                      {interpolateText(node.subtitle, state)}
                    </div>
                  ) : null}
                </div>
              ) : null}
              {renderChildren(node.children)}
            </div>
          );
        }

        case 'tabs':
          return <TabsNodeView key={key} node={node} renderChildren={renderChildren} />;

        case 'accordion':
          return (
            <AccordionNodeView
              key={key}
              node={node}
              state={state}
              renderChildren={renderChildren}
            />
          );

        case 'divider':
          return <hr key={key} className="border-0 border-t border-hairline/70" />;

        case 'heading': {
          const level = Number(node.level) || 3;
          const cls =
            level <= 2
              ? 'font-title text-title-md text-on-surface'
              : 'font-title text-title-sm text-on-surface';
          return (
            <div key={key} className={cls}>
              {interpolateText(node.text, state)}
            </div>
          );
        }

        case 'text': {
          return (
            <p
              key={key}
              className={cx(
                node.mono ? 'font-code text-code-sm' : 'font-body text-body-md',
                node.muted ? 'text-on-surface-variant' : 'text-on-surface',
              )}
            >
              {interpolateText(node.text, state)}
            </p>
          );
        }

        case 'metric': {
          return (
            <div
              key={key}
              className="flex flex-col gap-1 rounded-lg border border-hairline/60 bg-surface-container-low/45 p-3"
            >
              <span className="font-label text-label-sm text-on-surface-variant">
                {interpolateText(node.label, state)}
              </span>
              <div className="flex items-baseline gap-2">
                <span
                  className={cx(
                    'font-title text-title-lg tabular-nums',
                    toneTextClass(typeof node.tone === 'string' ? node.tone : undefined),
                  )}
                >
                  {interpolateText(node.value, state)}
                </span>
                {node.delta ? (
                  <span className="font-label text-label-sm tabular-nums text-on-surface-variant">
                    {interpolateText(node.delta, state)}
                  </span>
                ) : null}
              </div>
            </div>
          );
        }

        case 'badge': {
          return (
            <span
              key={key}
              className={cx(
                'inline-flex w-fit items-center rounded-md border px-2 py-0 font-label text-label-sm',
                toneBadgeClass(typeof node.tone === 'string' ? node.tone : undefined),
              )}
            >
              {interpolateText(node.text, state)}
            </span>
          );
        }

        case 'callout': {
          const tone = typeof node.tone === 'string' ? node.tone : 'accent';
          const borderCls =
            tone === 'danger'
              ? 'border-l-diff-del bg-diff-del/5'
              : tone === 'warning'
                ? 'border-l-warning bg-warning/5'
                : tone === 'positive'
                  ? 'border-l-diff-add bg-diff-add/5'
                  : 'border-l-primary bg-surface-container-low/50';
          return (
            <div
              key={key}
              className={cx(
                'flex flex-col gap-1 rounded-r-lg border border-hairline/60 border-l-2 px-3 py-2',
                borderCls,
              )}
            >
              {node.title ? (
                <div className="font-label text-label-md text-on-surface">
                  {interpolateText(node.title, state)}
                </div>
              ) : null}
              <div className="font-body text-body-sm text-on-surface-variant">
                {interpolateText(node.text, state)}
              </div>
            </div>
          );
        }

        case 'kv': {
          const items = Array.isArray(node.items)
            ? (node.items as Array<{ label?: unknown; value?: unknown }>)
            : [];
          return (
            <dl
              key={key}
              className="grid grid-cols-1 gap-2 rounded-lg border border-hairline/60 bg-surface-container-low/35 p-3 sm:grid-cols-2"
            >
              {items.map((it, idx) => (
                <div key={idx} className="flex flex-col gap-0">
                  <dt className="font-label text-label-sm text-on-surface-variant">
                    {interpolateText(it.label, state)}
                  </dt>
                  <dd className="font-body text-body-md text-on-surface">
                    {interpolateText(it.value, state)}
                  </dd>
                </div>
              ))}
            </dl>
          );
        }

        case 'table': {
          const cols = Array.isArray(node.columns) ? node.columns : [];
          const rows = Array.isArray(node.rows) ? node.rows : [];
          return (
            <div key={key} className="overflow-x-auto rounded-lg border border-hairline/70">
              <table className="w-full border-collapse text-left">
                {cols.length > 0 && (
                  <thead>
                    <tr className="border-b border-hairline/70 bg-surface-container-low/60">
                      {cols.map((c, idx) => (
                        <th
                          key={idx}
                          className="px-3 py-2 font-label text-label-sm text-on-surface-variant"
                        >
                          {interpolateText(c, state)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                )}
                <tbody>
                  {rows.map((r, rIdx) => (
                    <tr
                      key={rIdx}
                      className="border-b border-hairline/50 last:border-b-0 hover:bg-surface-container-low/35"
                    >
                      {(Array.isArray(r) ? r : []).map((cell, cIdx) => (
                        <td
                          key={cIdx}
                          className="px-3 py-2 font-body text-body-sm text-on-surface"
                        >
                          {interpolateText(cell, state)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }

        case 'progress': {
          const val = resolveNumber(node.value, state, 0);
          const max = Math.max(1, resolveNumber(node.max, state, 100));
          const pct = Math.max(0, Math.min(100, (val / max) * 100));
          return (
            <div key={key} className="flex flex-col gap-1">
              <div className="flex items-center justify-between font-label text-label-sm">
                <span className="text-on-surface-variant">
                  {interpolateText(node.label ?? '', state)}
                </span>
                <span className="tabular-nums text-on-surface">{Math.round(pct)}%</span>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-surface-container">
                <div
                  className={cx(
                    'h-full rounded-full transition-all duration-150',
                    toneBarClass(typeof node.tone === 'string' ? node.tone : 'accent'),
                  )}
                  style={{ width: `${pct}%` }}
                />
              </div>
            </div>
          );
        }

        case 'bar_chart': {
          const items = Array.isArray(node.items)
            ? (node.items as Array<{
                label?: unknown;
                value?: unknown;
                display?: unknown;
                tone?: unknown;
              }>)
            : [];
          const resolved = items.map((it) => ({
            label: interpolateText(it.label, state),
            val: Math.max(0, resolveNumber(it.value, state, 0)),
            display: it.display !== undefined ? interpolateText(it.display, state) : undefined,
            tone: typeof it.tone === 'string' ? it.tone : 'accent',
          }));
          const explicitMax = node.max !== undefined ? resolveNumber(node.max, state, 0) : 0;
          const maxVal =
            explicitMax > 0
              ? explicitMax
              : Math.max(1, ...resolved.map((r) => r.val));
          return (
            <div key={key} className="flex flex-col gap-2">
              {resolved.map((it, idx) => {
                const pct = Math.max(0, Math.min(100, (it.val / maxVal) * 100));
                return (
                  <div key={idx} className="flex flex-col gap-1">
                    <div className="flex items-center justify-between gap-2 font-label text-label-sm">
                      <span className="truncate text-on-surface">{it.label}</span>
                      <span className="shrink-0 tabular-nums text-on-surface-variant">
                        {it.display ?? formatNumber(it.val)}
                      </span>
                    </div>
                    <div className="h-2 w-full overflow-hidden rounded-full bg-surface-container">
                      <div
                        className={cx(
                          'h-full rounded-full transition-all duration-150',
                          toneBarClass(it.tone),
                        )}
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          );
        }

        case 'line_chart': {
          const items = Array.isArray(node.items)
            ? (node.items as Array<{ label?: unknown; value?: unknown; display?: unknown }>)
            : [];
          const pts = items.map((it) => ({
            label: interpolateText(it.label, state),
            val: resolveNumber(it.value, state, 0),
            display: it.display !== undefined ? interpolateText(it.display, state) : undefined,
          }));
          if (pts.length < 2) return null;
          const minV = Math.min(...pts.map((p) => p.val));
          const maxV = Math.max(...pts.map((p) => p.val));
          const span = maxV - minV || 1;
          const w = 480;
          const h = 110;
          const padX = 24;
          const padTop = 24;
          const padBottom = 24;
          const innerW = w - padX * 2;
          const innerH = h - padTop - padBottom;
          const coords = pts.map((p, idx) => ({
            ...p,
            x: padX + (innerW * idx) / (pts.length - 1),
            y: padTop + innerH - ((p.val - minV) / span) * innerH,
          }));
          const linePath = coords
            .map((c, idx) => `${idx === 0 ? 'M' : 'L'} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`)
            .join(' ');
          const areaPath = `${linePath} L ${coords[coords.length - 1].x.toFixed(1)} ${(h - padBottom).toFixed(1)} L ${coords[0].x.toFixed(1)} ${(h - padBottom).toFixed(1)} Z`;
          const stroke = toneStrokeColor(typeof node.tone === 'string' ? node.tone : 'accent');
          return (
            <div key={key} className="flex flex-col gap-1">
              {node.label ? (
                <span className="font-label text-label-sm text-on-surface-variant">
                  {interpolateText(node.label, state)}
                </span>
              ) : null}
              <svg
                viewBox={`0 0 ${w} ${h}`}
                className="h-auto w-full overflow-visible"
                role="img"
                aria-label={interpolateText(node.label ?? 'Trend chart', state)}
              >
                {node.fill !== false && <path d={areaPath} fill={stroke} fillOpacity={0.12} />}
                <path
                  d={linePath}
                  fill="none"
                  stroke={stroke}
                  strokeWidth={2}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
                {coords.map((c, idx) => (
                  <g key={idx}>
                    <circle cx={c.x} cy={c.y} r={3.5} fill={stroke} />
                    <text
                      x={c.x}
                      y={c.y - 8}
                      textAnchor="middle"
                      fontSize="11"
                      fill="currentColor"
                      className="text-on-surface"
                    >
                      {c.display ?? formatNumber(c.val)}
                    </text>
                    {c.label ? (
                      <text
                        x={c.x}
                        y={h - 6}
                        textAnchor="middle"
                        fontSize="10"
                        fill="currentColor"
                        className="text-on-surface-variant"
                      >
                        {c.label}
                      </text>
                    ) : null}
                  </g>
                ))}
              </svg>
            </div>
          );
        }

        case 'image_grid': {
          const cols = Math.max(1, Math.min(4, Number(node.columns) || 3));
          const colCls =
            cols === 1
              ? 'grid-cols-1'
              : cols === 2
                ? 'grid-cols-2'
                : cols === 3
                  ? 'grid-cols-2 sm:grid-cols-3'
                  : 'grid-cols-2 sm:grid-cols-4';
          const items = Array.isArray(node.items)
            ? (node.items as Array<{
                url?: unknown;
                title?: unknown;
                subtitle?: unknown;
                alt?: unknown;
              }>)
            : [];
          const valid = items
            .map((it) => ({
              url: isSafeImageUrl(interpolateText(it.url, state)),
              title: it.title !== undefined ? interpolateText(it.title, state) : '',
              subtitle: it.subtitle !== undefined ? interpolateText(it.subtitle, state) : '',
              alt: interpolateText(it.alt ?? it.title ?? 'Reference image', state),
            }))
            .filter((it): it is { url: string; title: string; subtitle: string; alt: string } =>
              Boolean(it.url),
            );
          if (valid.length === 0) return null;
          return (
            <div key={key} className={cx('grid gap-3', colCls)}>
              {valid.map((it, idx) => (
                <figure key={idx} className="flex flex-col gap-2">
                  <div className="aspect-[4/3] w-full overflow-hidden rounded-lg border border-hairline/60 bg-surface-container-low">
                    <img
                      src={it.url}
                      alt={it.alt}
                      loading="lazy"
                      referrerPolicy="no-referrer"
                      className="h-full w-full object-cover"
                    />
                  </div>
                  {(it.title || it.subtitle) && (
                    <figcaption className="flex flex-col gap-0 text-center">
                      {it.title && (
                        <span className="font-label text-label-md text-on-surface">{it.title}</span>
                      )}
                      {it.subtitle && (
                        <span className="font-body text-body-sm text-on-surface-variant">
                          {it.subtitle}
                        </span>
                      )}
                    </figcaption>
                  )}
                </figure>
              ))}
            </div>
          );
        }

        case 'slider': {
          const bind = String(node.bind || '').trim();
          const min = Number(node.min ?? 0);
          const max = Number(node.max ?? 100);
          const step = Number(node.step ?? 1) || 1;
          const unit = typeof node.unit === 'string' ? node.unit : '';
          const cur =
            typeof state[bind] === 'number'
              ? (state[bind] as number)
              : resolveNumber(node.value ?? min, state, min);
          return (
            <label key={key} className="flex flex-col gap-1">
              <div className="flex items-center justify-between gap-2 font-label text-label-sm">
                <span className="text-on-surface">{interpolateText(node.label, state)}</span>
                <span className="font-code text-code-sm tabular-nums text-primary">
                  {formatNumber(cur)}
                  {unit}
                </span>
              </div>
              <input
                type="range"
                min={min}
                max={max}
                step={step}
                value={cur}
                aria-label={interpolateText(node.label, state)}
                onChange={(e) => {
                  const n = Number(e.target.value);
                  if (bind && Number.isFinite(n)) updateKey(bind, n);
                }}
                className="h-2 w-full cursor-pointer accent-primary"
              />
            </label>
          );
        }

        case 'toggle': {
          const bind = String(node.bind || '').trim();
          const checked = Boolean(state[bind]);
          return (
            <label
              key={key}
              className="flex cursor-pointer items-center justify-between gap-3 rounded-lg border border-hairline/60 bg-surface-container-low/40 px-3 py-2"
            >
              <div className="flex flex-col">
                <span className="font-label text-label-md text-on-surface">
                  {interpolateText(node.label, state)}
                </span>
                {node.description ? (
                  <span className="font-body text-body-sm text-on-surface-variant">
                    {interpolateText(node.description, state)}
                  </span>
                ) : null}
              </div>
              <input
                type="checkbox"
                checked={checked}
                onChange={(e) => {
                  if (bind) updateKey(bind, e.target.checked);
                }}
                className="h-4 w-4 shrink-0 accent-primary"
              />
            </label>
          );
        }

        case 'segmented': {
          const bind = String(node.bind || '').trim();
          const options = Array.isArray(node.options)
            ? (node.options as Array<{ label?: unknown; value?: unknown }>)
            : [];
          const cur = state[bind];
          return (
            <div key={key} className="flex flex-col gap-1">
              {node.label ? (
                <span className="font-label text-label-sm text-on-surface-variant">
                  {interpolateText(node.label, state)}
                </span>
              ) : null}
              <div className="inline-flex w-fit flex-wrap gap-1 rounded-lg border border-hairline/70 bg-surface-container-low/60 p-1">
                {options.map((opt, idx) => {
                  const optVal =
                    typeof opt.value === 'number' || typeof opt.value === 'boolean'
                      ? opt.value
                      : String(opt.value ?? opt.label ?? idx);
                  const active = cur === optVal;
                  return (
                    <button
                      key={idx}
                      type="button"
                      onClick={() => {
                        if (bind) updateKey(bind, optVal);
                      }}
                      className={cx(
                        'rounded-md px-3 py-1 font-label text-label-sm transition-colors',
                        active
                          ? 'bg-surface-container-lowest text-on-surface shadow-sm'
                          : 'text-on-surface-variant hover:text-on-surface',
                      )}
                    >
                      {interpolateText(opt.label ?? optVal, state)}
                    </button>
                  );
                })}
              </div>
            </div>
          );
        }

        case 'checklist':
          return <ChecklistNodeView key={key} node={node} state={state} />;

        case 'button': {
          const variant = node.variant === 'primary' ? 'primary' : 'secondary';
          const action = String(node.action || 'send_prompt');
          return (
            <button
              key={key}
              type="button"
              onClick={() => {
                if (action === 'set_state' && typeof node.state_key === 'string') {
                  const sv = node.state_value;
                  if (typeof sv === 'string' || typeof sv === 'number' || typeof sv === 'boolean') {
                    updateKey(node.state_key, sv);
                  }
                  return;
                }
                const promptText = interpolateText(node.prompt ?? node.label ?? '', state).trim();
                if (promptText) onSendWidgetPrompt?.(promptText);
              }}
              className={cx(
                'inline-flex w-fit items-center gap-1 rounded-lg px-3 py-2 font-label text-label-md transition-colors',
                variant === 'primary'
                  ? 'bg-primary text-on-primary hover:opacity-90'
                  : 'border border-hairline bg-surface-container-low text-on-surface hover:bg-surface-container',
              )}
            >
              {interpolateText(node.label, state)}
            </button>
          );
        }

        default:
          return null;
      }
    },
    [onSendWidgetPrompt, state, updateKey],
  );

  return (
    <div className="flex flex-col gap-3">
      {(spec.body ?? []).map((node, idx) => renderNode(node, `root-${idx}`, 0))}
    </div>
  );
}
