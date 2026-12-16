/**
 * declarativeUiNodes — recursive closed-primitive node renderer (`UiNodeView`)
 * and `PluginUiTree` normalization / initial-form-value extraction helpers.
 */
import type { PluginUiNode } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, EmptyState, Select, Switch, Tag, cx } from '../ui';
import { SafeMarkdown } from './declarativeUiMarkdown';
import {
  CodeBlockPrimitive,
  DiffViewPrimitive,
  TablePrimitive,
  TabsPrimitive,
  collectInitialValues,
  mergeNodeProps,
  normalizeRootNode,
} from './declarativeUiPrimitives';

export { collectInitialValues, normalizeRootNode };

// ---------------------------------------------------------------------------
// Constants & Pure Helpers
// ---------------------------------------------------------------------------

const GAP_CLS: Record<string, string> = {
  none: 'gap-0',
  xs: 'gap-gutter-2xs',
  sm: 'gap-gutter-xs',
  md: 'gap-gutter-sm',
  lg: 'gap-gutter-md',
};

const ALIGN_CLS: Record<string, string> = {
  start: 'items-start',
  center: 'items-center',
  end: 'items-end',
  stretch: 'items-stretch',
};

const JUSTIFY_CLS: Record<string, string> = {
  start: 'justify-start',
  center: 'justify-center',
  end: 'justify-end',
  between: 'justify-between',
};

const TEXT_VARIANT_CLS: Record<string, string> = {
  headline: 'font-headline text-headline-md text-on-surface',
  title: 'font-title text-title-sm text-on-surface',
  code: 'font-code text-code-sm text-on-surface',
  caption: 'font-body text-body-sm text-on-surface-variant',
  muted: 'font-body text-body-sm text-on-surface-variant',
};

function resolveGapClass(gap: PluginUiNode['gap']): string {
  const key =
    typeof gap === 'number'
      ? gap <= 0
        ? 'none'
        : gap <= 4
          ? 'xs'
          : gap <= 8
            ? 'sm'
            : gap <= 14
              ? 'md'
              : 'lg'
      : (gap ?? 'sm');
  return GAP_CLS[key] ?? 'gap-gutter-xs';
}

function resolveBadgeTone(node: PluginUiNode): 'add' | 'del' | 'running' | 'neutral' {
  if (node.tone === 'add' || node.tone === 'success' || node.variant === 'success') return 'add';
  if (
    node.tone === 'del' ||
    node.tone === 'error' ||
    node.variant === 'danger' ||
    node.variant === 'error'
  ) {
    return 'del';
  }
  if (node.tone === 'running' || node.tone === 'info' || node.variant === 'primary') {
    return 'running';
  }
  return 'neutral';
}

function extractKeyValuePairs(node: PluginUiNode): { key: string; label: string; value: string }[] {
  if (Array.isArray(node.items)) {
    return node.items.map((it) => ({
      key: it.key,
      label: it.label ?? it.key,
      value: it.value == null ? '—' : String(it.value),
    }));
  }
  if (node.entries && typeof node.entries === 'object') {
    return Object.entries(node.entries).map(([k, v]) => ({
      key: k,
      label: k,
      value: v == null ? '—' : String(v),
    }));
  }
  return [];
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Recursively renders a single closed `PluginUiNode` primitive. */
export function UiNodeView({
  node: rawNode,
  values,
  busyAction,
  compact,
  onValueChange,
  onAction,
}: {
  node: PluginUiNode;
  values: Record<string, unknown>;
  busyAction: string | null;
  compact: boolean;
  onValueChange: (key: string, val: unknown, actionId?: string) => void;
  onAction: (actionId: string) => void;
}) {
  const { t } = useI18n();
  const node = mergeNodeProps(rawNode);
  const children = Array.isArray(node.children) ? node.children : [];
  const gap = resolveGapClass(node.gap);

  const renderChild = (child: PluginUiNode, key: string | number) => (
    <UiNodeView
      key={key}
      node={child}
      values={values}
      busyAction={busyAction}
      compact={compact}
      onValueChange={onValueChange}
      onAction={onAction}
    />
  );

  switch (node.type) {
    case 'stack':
      return (
        <div className={cx('flex flex-col', gap, ALIGN_CLS[node.align ?? 'stretch'] ?? '')}>
          {children.map((c, idx) => renderChild(c, c.id ?? idx))}
        </div>
      );

    case 'row':
      return (
        <div
          className={cx(
            'flex',
            node.wrap !== false && 'flex-wrap',
            gap,
            ALIGN_CLS[node.align ?? 'center'] ?? 'items-center',
            JUSTIFY_CLS[node.justify ?? 'start'] ?? 'justify-start',
          )}
        >
          {children.map((c, idx) => renderChild(c, c.id ?? idx))}
        </div>
      );

    case 'card':
      return (
        <section
          className={cx(
            'flex flex-col gap-gutter-xs rounded-lg border border-hairline bg-surface-container-lowest',
            compact ? 'p-2' : 'p-gutter-sm',
          )}
        >
          {(node.title || node.subtitle) && (
            <div className="flex flex-col gap-1">
              {node.title && (
                <h3 className="font-title text-title-sm text-on-surface">{node.title}</h3>
              )}
              {node.subtitle && (
                <p className="font-body text-body-sm text-on-surface-variant">{node.subtitle}</p>
              )}
            </div>
          )}
          {children.map((c, idx) => renderChild(c, c.id ?? idx))}
        </section>
      );

    case 'tabs':
      return <TabsPrimitive node={node} renderNode={renderChild} />;

    case 'divider':
      return <hr className="my-1 border-t border-hairline" />;

    case 'text': {
      const text = String(node.text ?? node.value ?? '');
      const cls = TEXT_VARIANT_CLS[node.variant ?? ''] ?? 'font-body text-body-md text-on-surface';
      return <span className={cx(cls, 'selectable whitespace-pre-wrap')}>{text}</span>;
    }

    case 'markdown':
      return <SafeMarkdown text={String(node.content ?? node.text ?? node.value ?? '')} />;

    case 'code_block':
      return (
        <CodeBlockPrimitive
          code={String(node.code ?? node.text ?? '')}
          lang={node.lang ?? node.language}
        />
      );

    case 'diff_view':
      return <DiffViewPrimitive diff={String(node.diff ?? node.text ?? '')} filename={node.filename} />;

    case 'table':
      return <TablePrimitive columns={node.columns ?? []} rows={node.rows ?? []} />;

    case 'badge':
      return (
        <Tag tone={resolveBadgeTone(node)}>
          {String(node.text ?? node.label ?? node.value ?? '')}
        </Tag>
      );

    case 'key_value': {
      const pairs = extractKeyValuePairs(node);
      return (
        <dl className="flex flex-col gap-1 rounded border border-hairline bg-surface-container-low/60 px-3 py-2">
          {pairs.map((p) => (
            <div key={p.key} className="flex items-baseline justify-between gap-3">
              <dt className="font-label text-label-sm text-on-surface-variant">{p.label}</dt>
              <dd className="selectable truncate font-code text-code-sm text-on-surface">
                {p.value}
              </dd>
            </div>
          ))}
        </dl>
      );
    }

    case 'progress': {
      const max = typeof node.max === 'number' && node.max > 0 ? node.max : 100;
      const rawVal =
        typeof node.percent === 'number'
          ? node.percent
          : typeof node.value === 'number'
            ? (node.value / max) * 100
            : 0;
      const pct = Math.max(0, Math.min(100, rawVal));
      return (
        <div className="flex flex-col gap-1">
          {(node.label || node.text) && (
            <div className="flex items-center justify-between font-label text-label-sm text-on-surface-variant">
              <span>{node.label ?? node.text}</span>
              <span className="font-code tabular-nums">{Math.round(pct)}%</span>
            </div>
          )}
          <div className="h-2 w-full overflow-hidden rounded-full bg-surface-container">
            <div
              className="h-full bg-primary transition-all duration-state-change"
              style={{ width: `${pct}%` }}
            />
          </div>
        </div>
      );
    }

    case 'empty_state':
      return (
        <EmptyState
          icon={node.icon ?? 'widgets'}
          title={node.title ?? t('pluginUi.emptyLabel')}
          description={node.description ?? node.text}
        />
      );

    case 'input': {
      const key = node.name ?? node.id ?? 'input';
      const cur = values[key] !== undefined ? String(values[key]) : '';
      return (
        <label className="flex min-w-[140px] flex-col gap-1">
          {node.label && (
            <span className="font-label text-label-sm text-on-surface-variant">{node.label}</span>
          )}
          <input
            type={node.input_type ?? 'text'}
            value={cur}
            disabled={node.disabled}
            placeholder={node.placeholder}
            onChange={(e) => onValueChange(key, e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && node.action_id) {
                e.preventDefault();
                onAction(node.action_id);
              }
            }}
            className="w-full rounded-md border border-hairline bg-surface-container-low px-2 py-1 font-body text-body-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none disabled:opacity-50"
          />
        </label>
      );
    }

    case 'select': {
      const key = node.name ?? node.id ?? 'select';
      const opts = (node.options ?? []).map((o) =>
        typeof o === 'string' ? { value: o, label: o } : o,
      );
      const cur = values[key] !== undefined ? String(values[key]) : (opts[0]?.value ?? '');
      return (
        <div className="flex min-w-[140px] flex-col gap-1">
          {node.label && (
            <span className="font-label text-label-sm text-on-surface-variant">{node.label}</span>
          )}
          <Select<string>
            label={node.label || key}
            value={cur}
            disabled={node.disabled}
            onChange={(next) => onValueChange(key, next, node.action_id)}
            align="left"
            buttonClassName="w-full max-w-none"
            options={opts.map((o) => ({ value: o.value, label: o.label }))}
          />
        </div>
      );
    }

    case 'toggle': {
      const key = node.name ?? node.id ?? 'toggle';
      return (
        <div className="flex items-center justify-between gap-3">
          {node.label && (
            <span className="font-body text-body-sm text-on-surface">{node.label}</span>
          )}
          <Switch
            checked={Boolean(values[key])}
            disabled={node.disabled}
            label={node.label ?? key}
            onChange={(next) => onValueChange(key, next, node.action_id)}
          />
        </div>
      );
    }

    case 'button': {
      const actionId = node.action_id ?? node.id ?? 'submit';
      const variant =
        node.variant === 'primary' || node.variant === 'danger' || node.variant === 'ghost'
          ? node.variant
          : 'secondary';
      return (
        <Button
          variant={variant}
          size="sm"
          icon={node.icon}
          loading={busyAction === actionId}
          disabled={node.disabled}
          onClick={() => onAction(actionId)}
        >
          {node.label ?? node.text ?? actionId}
        </Button>
      );
    }

    case 'action_bar':
      return (
        <div className="flex flex-wrap items-center justify-end gap-gutter-xs border-t border-hairline pt-2">
          {children.map((c, idx) => renderChild(c, c.id ?? idx))}
        </div>
      );

    default:
      return null;
  }
}
