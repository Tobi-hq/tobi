/**
 * mentionTypes — shared types, icon/badge helpers, and root/search action
 * builders for `MentionPalette`.
 */
import type {
  FsEntry,
  MentionItem,
  MentionKind,
  MentionMarketplaceHint,
  MentionPluginSummary,
  MentionProviderSummary,
  MentionSearchResult,
  TurnAttachment,
} from '../../../rpc/protocol';
import type { MsgKey } from '../../i18n';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

/** Built-in browse category scope inside `@` Mention root menu. */
export type BrowseScope = 'files' | 'rules' | 'conversations' | 'skills' | 'archive';

/** Active drill-down level inside `MentionPalette`. */
export type MentionDrillState =
  | { type: 'scope'; scope: BrowseScope }
  | { type: 'plugin_provider'; pluginId: string; prefix: string; title: string };

/** Imperative keyboard control handle exposed by `MentionPalette`. */
export interface MentionPaletteHandle {
  move: (delta: number) => void;
  activate: () => boolean;
  exitDrill: () => boolean;
  hasItems: () => boolean;
}

/** Normalized actionable row displayed in `MentionPalette`. */
export interface PaletteAction {
  key: string;
  section: 'browse' | 'plugins' | 'results';
  icon: string;
  title: string;
  subtitle?: string;
  badge?: string;
  chevron?: boolean;
  run: () => void;
}

export interface PluginsMetaState {
  plugins: MentionPluginSummary[];
  providers: MentionProviderSummary[];
  marketplaceHints: MentionMarketplaceHint[];
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/** Return the i18n badge key for a `MentionKind`. */
export function kindBadgeKey(kind: MentionKind): MsgKey {
  return `mention.kind.${kind}` as MsgKey;
}

/** Return the fallback Kubai icon name for a `MentionKind`. */
export function defaultIconForKind(kind: MentionKind): string {
  switch (kind) {
    case 'file':
      return 'description';
    case 'rule':
      return 'gavel';
    case 'conversation':
      return 'forum';
    case 'skill':
      return 'auto_stories';
    case 'archive_step':
      return 'inventory_2';
    case 'plugin':
      return 'extension';
    case 'quote':
      return 'format_quote';
    case 'plugin_item':
    default:
      return 'alternate_email';
  }
}

/** Return the i18n title key for a `BrowseScope`. */
export function scopeLabelKey(scope: BrowseScope): MsgKey {
  switch (scope) {
    case 'files':
      return 'mention.cat.files';
    case 'rules':
      return 'mention.cat.rules';
    case 'conversations':
      return 'mention.cat.conversations';
    case 'skills':
      return 'mention.cat.skills';
    case 'archive':
      return 'mention.cat.archive';
  }
}

/** Deduplicate and flatten `mention.search` result items across all groups. */
export function collectResultItems(res: MentionSearchResult | null): MentionItem[] {
  if (!res) return [];
  const combined: MentionItem[] = [];
  const seen = new Set<string>();
  const push = (item: MentionItem) => {
    const key = `${item.kind}:${item.prefix ?? ''}:${item.ref || item.id || ''}`;
    if (seen.has(key)) return;
    seen.add(key);
    combined.push(item);
  };
  for (const list of [
    res.items,
    res.groups?.files,
    res.groups?.rules,
    res.groups?.conversations,
    res.groups?.skills,
    res.groups?.archive,
    res.groups?.plugins,
    res.groups?.plugin_provider,
    res.files,
    res.rules,
    res.conversations,
    res.skills,
    res.archive,
  ]) {
    if (Array.isArray(list)) {
      for (const it of list) push(it);
    }
  }
  return combined;
}

/** Normalize installed plugin descriptors returned from `mention.search`. */
export function normalizePluginEntries(res: MentionSearchResult): MentionPluginSummary[] {
  const out: MentionPluginSummary[] = [];
  const seen = new Set<string>();
  const add = (p: MentionPluginSummary) => {
    if (!p.plugin_id || seen.has(p.plugin_id)) return;
    seen.add(p.plugin_id);
    out.push(p);
  };
  if (Array.isArray(res.groups?.plugins)) {
    for (const item of res.groups.plugins) {
      const pid = item.plugin_id || item.ref || item.id || '';
      add({ plugin_id: pid, name: item.label || pid, description: item.description, icon: item.icon });
    }
  }
  if (Array.isArray(res.items)) {
    for (const item of res.items) {
      if (item.kind !== 'plugin') continue;
      const pid = item.plugin_id || item.ref || item.id || '';
      add({ plugin_id: pid, name: item.label || pid, description: item.description, icon: item.icon });
    }
  }
  if (Array.isArray(res.plugins)) {
    for (const p of res.plugins) add(p);
  }
  return out;
}

/** Build the root `@` menu actions (Browse categories, marketplace hints, plugins). */
export function buildRootMentionActions({
  threadId,
  pluginsMeta,
  onDrillChange,
  onSelectAttachment,
  onOpenPlugins,
  onClose,
  t,
}: {
  threadId?: string | null;
  pluginsMeta: PluginsMetaState;
  onDrillChange: (next: MentionDrillState | null) => void;
  onSelectAttachment: (attachment: TurnAttachment) => void;
  onOpenPlugins?: () => void;
  onClose: () => void;
  t: (k: MsgKey, vars?: Record<string, string | number>) => string;
}): PaletteAction[] {
  const browseCats: { scope: BrowseScope; icon: string; titleKey: MsgKey; descKey: MsgKey }[] = [
    { scope: 'files', icon: 'folder', titleKey: 'mention.cat.files', descKey: 'mention.cat.filesDesc' },
    { scope: 'rules', icon: 'gavel', titleKey: 'mention.cat.rules', descKey: 'mention.cat.rulesDesc' },
    { scope: 'conversations', icon: 'forum', titleKey: 'mention.cat.conversations', descKey: 'mention.cat.conversationsDesc' },
    { scope: 'skills', icon: 'auto_stories', titleKey: 'mention.cat.skills', descKey: 'mention.cat.skillsDesc' },
  ];
  if (threadId) {
    browseCats.push({
      scope: 'archive',
      icon: 'inventory_2',
      titleKey: 'mention.cat.archive',
      descKey: 'mention.cat.archiveDesc',
    });
  }

  const out: PaletteAction[] = browseCats.map((cat) => ({
    key: `browse:${cat.scope}`,
    section: 'browse',
    icon: cat.icon,
    title: t(cat.titleKey),
    subtitle: t(cat.descKey),
    chevron: true,
    run: () => onDrillChange({ type: 'scope', scope: cat.scope }),
  }));

  for (const hint of pluginsMeta.marketplaceHints) {
    const prefix = hint.mention_prefixes?.[0] ?? hint.prefix ?? hint.prefixes?.[0] ?? hint.plugin_id;
    const name = hint.name ?? hint.plugin_id;
    out.push({
      key: `hint:${hint.plugin_id}:${prefix}`,
      section: 'browse',
      icon: 'extension',
      title: t('mention.marketplaceHint', { name, prefix }),
      badge: t('mention.openPlugins'),
      run: () => {
        onClose();
        onOpenPlugins?.();
      },
    });
  }

  for (const prov of pluginsMeta.providers) {
    out.push({
      key: `prov:${prov.plugin_id}:${prov.prefix}`,
      section: 'plugins',
      icon: prov.icon || 'alternate_email',
      title: prov.title || prov.prefix,
      subtitle: prov.description || `@${prov.prefix}:`,
      badge: `@${prov.prefix}:`,
      chevron: true,
      run: () =>
        onDrillChange({
          type: 'plugin_provider',
          pluginId: prov.plugin_id,
          prefix: prov.prefix,
          title: prov.title || prov.prefix,
        }),
    });
  }

  for (const p of pluginsMeta.plugins) {
    const pLabel = p.name || p.label || p.plugin_id;
    out.push({
      key: `plugin:${p.plugin_id}`,
      section: 'plugins',
      icon: p.icon || 'extension',
      title: pLabel,
      subtitle: p.description,
      badge: t('mention.kind.plugin'),
      run: () =>
        onSelectAttachment({
          kind: 'plugin',
          ref: p.plugin_id,
          label: pLabel,
          plugin_id: p.plugin_id,
          icon: p.icon || 'extension',
        }),
    });
  }

  return out;
}

/** Build merged search/drill-down `PaletteAction[]` with local file fallback. */
export function buildSearchMentionActions({
  query,
  drill,
  inlinePrefixMatch,
  searchRes,
  localFiles,
  pluginsMeta,
  onDrillChange,
  onSelectAttachment,
  t,
}: {
  query: string;
  drill: MentionDrillState | null;
  inlinePrefixMatch: { prefix: string; subQuery: string } | null;
  searchRes: MentionSearchResult | null;
  localFiles: FsEntry[];
  pluginsMeta: PluginsMetaState;
  onDrillChange: (next: MentionDrillState | null) => void;
  onSelectAttachment: (attachment: TurnAttachment) => void;
  t: (k: MsgKey, vars?: Record<string, string | number>) => string;
}): PaletteAction[] {
  const items = collectResultItems(searchRes);
  const qLower = query.trim().toLowerCase();
  const seenKeys = new Set(items.map((it) => `${it.kind}:${it.prefix ?? ''}:${it.ref || it.id || ''}`));
  const merged: MentionItem[] = [...items];

  if ((drill?.type === 'scope' && drill.scope === 'files') || (!drill && !inlinePrefixMatch && qLower)) {
    const matchingLocal = qLower
      ? localFiles.filter(
          (f) => f.rel_path.toLowerCase().includes(qLower) || f.name.toLowerCase().includes(qLower),
        )
      : localFiles;
    for (const f of matchingLocal.slice(0, 30)) {
      const refVal = f.kind === 'dir' ? `${f.rel_path}/` : f.rel_path;
      if (seenKeys.has(`file::${refVal}`) || seenKeys.has(`file::${f.rel_path}`)) continue;
      seenKeys.add(`file::${refVal}`);
      merged.push({
        id: refVal,
        kind: 'file',
        ref: refVal,
        label: refVal,
        icon: f.kind === 'dir' ? 'folder' : 'description',
      });
    }
  }

  const extraPluginActions: PaletteAction[] = [];
  if (!drill && !inlinePrefixMatch && qLower) {
    for (const prov of pluginsMeta.providers) {
      if (
        prov.prefix.toLowerCase().includes(qLower) ||
        (prov.title ?? '').toLowerCase().includes(qLower) ||
        prov.plugin_id.toLowerCase().includes(qLower)
      ) {
        extraPluginActions.push({
          key: `search-prov:${prov.plugin_id}:${prov.prefix}`,
          section: 'results',
          icon: prov.icon || 'alternate_email',
          title: prov.title || prov.prefix,
          subtitle: prov.description,
          badge: `@${prov.prefix}:`,
          chevron: true,
          run: () =>
            onDrillChange({
              type: 'plugin_provider',
              pluginId: prov.plugin_id,
              prefix: prov.prefix,
              title: prov.title || prov.prefix,
            }),
        });
      }
    }
    for (const p of pluginsMeta.plugins) {
      const pLabel = p.name || p.label || p.plugin_id;
      const already = merged.some((it) => it.kind === 'plugin' && it.ref === p.plugin_id);
      if (
        !already &&
        (pLabel.toLowerCase().includes(qLower) ||
          p.plugin_id.toLowerCase().includes(qLower) ||
          (p.description ?? '').toLowerCase().includes(qLower))
      ) {
        extraPluginActions.push({
          key: `search-plugin:${p.plugin_id}`,
          section: 'results',
          icon: p.icon || 'extension',
          title: pLabel,
          subtitle: p.description,
          badge: t('mention.kind.plugin'),
          run: () =>
            onSelectAttachment({
              kind: 'plugin',
              ref: p.plugin_id,
              label: pLabel,
              plugin_id: p.plugin_id,
              icon: p.icon || 'extension',
            }),
        });
      }
    }
  }

  const itemActions: PaletteAction[] = merged.slice(0, 40).map((it) => {
    const refVal = it.ref || it.id || '';
    const labelVal = it.label || refVal;
    return {
      key: `${it.kind}:${it.prefix ?? ''}:${refVal}`,
      section: 'results',
      icon: it.icon || defaultIconForKind(it.kind),
      title: labelVal,
      subtitle: it.description,
      badge: it.prefix ? `@${it.prefix}:` : t(kindBadgeKey(it.kind)),
      run: () =>
        onSelectAttachment({
          kind: it.kind,
          ref: refVal,
          label: labelVal,
          plugin_id: it.plugin_id,
          prefix: it.prefix,
          icon: it.icon || defaultIconForKind(it.kind),
          metadata: it.metadata,
        }),
    };
  });

  return [...extraPluginActions, ...itemActions];
}
