/**
 * declarativeUiPrimitives — standalone closed UI primitives (`code_block`,
 * `diff_view`, `table`, and `tabs`) rendered by `DeclarativeUiRenderer`.
 */
import { useMemo, useState, type ReactNode } from 'react';
import type { PluginUiNode, PluginUiTree } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Icon, ScrollArea, cx } from '../ui';

// ---------------------------------------------------------------------------
// Pure Helpers
// ---------------------------------------------------------------------------

/** Merge optional `node.props` onto top-level node fields without overriding identity. */
export function mergeNodeProps(node: PluginUiNode): PluginUiNode {
  if (!node.props || typeof node.props !== 'object') return node;
  return { ...node, ...node.props, type: node.type, id: node.id, children: node.children };
}

/** Normalize a `PluginUiTree` into a single root `PluginUiNode`. */
export function normalizeRootNode(tree: PluginUiTree | null | undefined): PluginUiNode | null {
  if (!tree) return null;
  if (tree.root && typeof tree.root === 'object') return tree.root;
  if (Array.isArray(tree.nodes)) {
    return { type: 'stack', gap: 'sm', children: tree.nodes };
  }
  return null;
}

/** Recursively collect initial input/toggle/select values from a `PluginUiNode` tree. */
export function collectInitialValues(
  rawNode: PluginUiNode | null,
  acc: Record<string, unknown> = {},
): Record<string, unknown> {
  if (!rawNode) return acc;
  const node = mergeNodeProps(rawNode);
  const fieldKey = node.name ?? node.id;
  if (fieldKey) {
    if (node.type === 'toggle') {
      if (typeof node.checked === 'boolean') acc[fieldKey] = node.checked;
      else if (typeof node.value === 'boolean') acc[fieldKey] = node.value;
    } else if (node.type === 'input' || node.type === 'select') {
      if (node.value !== undefined) acc[fieldKey] = node.value;
    }
  }
  if (Array.isArray(node.children)) {
    for (const child of node.children) collectInitialValues(child, acc);
  }
  if (Array.isArray(node.tabs)) {
    for (const tab of node.tabs) {
      if (!tab.content) continue;
      const content = Array.isArray(tab.content) ? tab.content : [tab.content];
      for (const child of content) collectInitialValues(child, acc);
    }
  }
  return acc;
}

function alignClass(align: 'left' | 'center' | 'right'): string {
  if (align === 'right') return 'text-right';
  if (align === 'center') return 'text-center';
  return 'text-left';
}

function diffLineClass(line: string): string {
  if (line.startsWith('@@')) {
    return 'bg-surface-container-low text-on-surface-variant border-y border-hairline/60';
  }
  if (line.startsWith('+') && !line.startsWith('+++')) return 'bg-diff-add-bg text-diff-add';
  if (line.startsWith('-') && !line.startsWith('---')) return 'bg-diff-del-bg text-diff-del';
  return 'text-on-surface';
}

// ---------------------------------------------------------------------------
// Primitives
// ---------------------------------------------------------------------------

/** Copyable fenced code block primitive. */
export function CodeBlockPrimitive({ code, lang }: { code: string; lang?: string }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);

  return (
    <div className="overflow-hidden rounded-lg border border-hairline bg-surface-container-low">
      <div className="flex items-center justify-between border-b border-hairline bg-surface-container px-3 py-1">
        <span className="font-code text-code-sm text-on-surface-variant">{lang || 'text'}</span>
        <button
          type="button"
          onClick={() => {
            void navigator.clipboard?.writeText(code);
            setCopied(true);
            window.setTimeout(() => setCopied(false), 1200);
          }}
          className="inline-flex items-center gap-1 rounded-sm px-2 py-0 font-label text-label-sm text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface"
        >
          <Icon name={copied ? 'check' : 'content_copy'} size={13} />
          <span>{copied ? t('pluginUi.copied') : t('pluginUi.copy')}</span>
        </button>
      </div>
      <ScrollArea axis="both" variant="compact" noEndClearance viewportClassName="max-h-72 p-3">
        <pre className="selectable font-code text-code-sm text-on-surface">
          <code>{code}</code>
        </pre>
      </ScrollArea>
    </div>
  );
}

/** Unified diff viewer primitive. */
export function DiffViewPrimitive({ diff, filename }: { diff: string; filename?: string }) {
  const lines = useMemo(() => diff.replace(/\r\n/g, '\n').split('\n'), [diff]);
  return (
    <div className="overflow-hidden rounded-lg border border-hairline bg-surface-container-lowest">
      {filename && (
        <div className="border-b border-hairline bg-surface-container-low px-3 py-1 font-code text-code-sm text-on-surface-variant">
          {filename}
        </div>
      )}
      <ScrollArea axis="both" variant="compact" noEndClearance viewportClassName="max-h-72 font-code text-code-sm">
        {lines.map((line, i) => (
          <div
            key={i}
            className={cx('selectable break-all whitespace-pre-wrap px-inset-sm py-0 leading-5', diffLineClass(line))}
          >
            {line || ' '}
          </div>
        ))}
      </ScrollArea>
    </div>
  );
}

/** Structured data table primitive. */
export function TablePrimitive({
  columns,
  rows,
}: {
  columns: Array<string | { key: string; label: string; align?: 'left' | 'center' | 'right' }>;
  rows: Array<Array<string | number | boolean | null> | Record<string, unknown>>;
}) {
  const cols = columns.map((c, idx) =>
    typeof c === 'string'
      ? { key: String(idx), label: c, align: 'left' as const }
      : { key: c.key, label: c.label, align: c.align ?? ('left' as const) },
  );
  return (
    <ScrollArea
      axis="x"
      stickyHorizontal
      noEndClearance
      className="w-full rounded-lg border border-hairline bg-surface-container-lowest"
      viewportClassName="w-full rounded-lg"
    >
      <table className="w-full border-collapse text-left font-body text-body-sm">
        {cols.length > 0 && (
          <thead className="border-b border-hairline bg-surface-container-low/80">
            <tr>
              {cols.map((col) => (
                <th
                  key={col.key}
                  className={cx(
                    'px-3 py-2 font-label text-label-sm text-on-surface-variant',
                    alignClass(col.align),
                  )}
                >
                  {col.label}
                </th>
              ))}
            </tr>
          </thead>
        )}
        <tbody className="divide-y divide-hairline/70">
          {rows.map((row, ri) => (
            <tr key={ri} className="hover:bg-surface-container-low/40">
              {cols.map((col, ci) => {
                const raw = Array.isArray(row) ? row[ci] : row[col.key];
                return (
                  <td
                    key={col.key}
                    className={cx('selectable px-3 py-2 text-on-surface', alignClass(col.align))}
                  >
                    {raw == null ? '—' : String(raw)}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </ScrollArea>
  );
}

/** Tabbed container primitive delegating tab panel rendering via renderNode. */
export function TabsPrimitive({
  node: rawNode,
  renderNode,
}: {
  node: PluginUiNode;
  renderNode: (child: PluginUiNode, key: string | number) => ReactNode;
}) {
  const node = mergeNodeProps(rawNode);
  const tabs = node.tabs ?? [];
  const [activeId, setActiveId] = useState<string>(
    node.active ?? node.default_tab ?? tabs[0]?.id ?? '',
  );
  const current = tabs.find((t) => t.id === activeId) ?? tabs[0];
  if (tabs.length === 0) return null;

  const rawContent = current?.content;
  const contentNodes = rawContent
    ? Array.isArray(rawContent)
      ? rawContent
      : [rawContent]
    : [];

  return (
    <div className="flex flex-col gap-gutter-xs">
      <div role="tablist" className="flex items-center gap-gutter-md border-b border-hairline">
        {tabs.map((tab) => {
          const active = tab.id === current?.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setActiveId(tab.id)}
              className={cx(
                'border-b-2 pb-1 font-label text-label-md transition-colors duration-state-change',
                active
                  ? 'border-primary text-on-surface'
                  : 'border-transparent text-on-surface-variant hover:text-on-surface',
              )}
            >
              {tab.label}
            </button>
          );
        })}
      </div>
      <div className="flex flex-col gap-gutter-xs pt-1">
        {contentNodes.map((child, idx) => renderNode(child, child.id ?? idx))}
      </div>
    </div>
  );
}
