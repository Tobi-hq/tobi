/**
 * commandPaletteSearch — pure omnibox filtering and ranking builders for
 * `commands`, `files`, `threads`, `projects`, and `settings` scopes.
 */
import type { FsEntry, ThreadSummary } from '../../../rpc/protocol';
import { SETTING_ZH, tForLocale, type Locale, type MsgKey } from '../../i18n';
import type { WorkspaceOption } from '../NewConversationView';
import {
  CATEGORY_META,
  SETTINGS,
  SETTINGS_CATEGORY_ORDER,
} from '../settings/model';
import type { DesktopCommand, OmniboxEntry, PaletteScope } from './slashCommands';

/** Build filtered `OmniboxEntry[]` for the active `CommandPalette` scope and query. */
export function buildPaletteEntries({
  scope,
  query,
  desktopCommands,
  files,
  threads,
  archivedThreads,
  projects,
  locale,
  t,
}: {
  scope: PaletteScope;
  query: string;
  desktopCommands: DesktopCommand[];
  files: FsEntry[];
  threads: ThreadSummary[];
  archivedThreads: ThreadSummary[];
  projects: WorkspaceOption[];
  locale: Locale;
  t: (k: MsgKey) => string;
}): OmniboxEntry[] {
  const q = query.trim().toLowerCase();

  if (scope === 'commands') {
    const list = q
      ? desktopCommands.filter(
          (c) =>
            c.label.toLowerCase().includes(q) ||
            (c.keywords && c.keywords.toLowerCase().includes(q)) ||
            c.id.toLowerCase().includes(q) ||
            (c.shortcut && c.shortcut.toLowerCase().includes(q)),
        )
      : desktopCommands;
    return list.map((cmd) => ({ kind: 'command', key: `cmd:${cmd.id}`, cmd }));
  }

  if (scope === 'files') {
    const onlyFiles = files.filter((f) => f.kind !== 'dir');
    const filtered = q
      ? onlyFiles.filter(
          (f) => f.rel_path.toLowerCase().includes(q) || f.name.toLowerCase().includes(q),
        )
      : onlyFiles;
    return filtered.slice(0, 80).map((entry) => ({
      kind: 'file',
      key: `file:${entry.rel_path}`,
      entry,
    }));
  }

  if (scope === 'threads') {
    const seen = new Set<string>();
    const combined: { thread: ThreadSummary; archived: boolean }[] = [];
    for (const th of threads) {
      if (seen.has(th.thread_id)) continue;
      seen.add(th.thread_id);
      combined.push({ thread: th, archived: false });
    }
    for (const th of archivedThreads) {
      if (seen.has(th.thread_id)) continue;
      seen.add(th.thread_id);
      combined.push({ thread: th, archived: true });
    }
    const filtered = q
      ? combined.filter(
          ({ thread: th, archived }) =>
            (th.title || t('nav.untitledSession')).toLowerCase().includes(q) ||
            th.workspace_root.toLowerCase().includes(q) ||
            th.thread_id.toLowerCase().includes(q) ||
            (archived && ('archived'.includes(q) || '已归档'.includes(q))),
        )
      : combined;
    return filtered.slice(0, 60).map(({ thread, archived }) => ({
      kind: 'thread',
      key: `th:${thread.thread_id}`,
      thread,
      archived,
    }));
  }

  if (scope === 'projects') {
    const filtered = q
      ? projects.filter(
          (p) =>
            p.name.toLowerCase().includes(q) ||
            p.root.toLowerCase().includes(q) ||
            (p.subtitle && p.subtitle.toLowerCase().includes(q)),
        )
      : projects;
    return filtered.map((project) => ({
      kind: 'project',
      key: `proj:${project.projectId ?? project.root}`,
      project,
    }));
  }

  // settings scope: bilingual category sections + individual settings
  const out: OmniboxEntry[] = [];
  for (const catId of SETTINGS_CATEGORY_ORDER) {
    const meta = CATEGORY_META[catId];
    const catKey = `settings.cat.${catId}` as MsgKey;
    const descKey = `settings.cat.${catId}Desc` as MsgKey;
    const haystack = [
      catId,
      tForLocale('en', catKey),
      tForLocale('zh', catKey),
      tForLocale('en', descKey),
      tForLocale('zh', descKey),
    ]
      .join(' ')
      .toLowerCase();
    if (!q || haystack.includes(q)) {
      out.push({
        kind: 'setting',
        key: `cat:${catId}`,
        category: catId,
        title: t(catKey),
        subtitle: t('palette.categoryBadge'),
        icon: meta.icon,
        isCategory: true,
      });
    }
  }

  for (const s of SETTINGS) {
    const zhEntry = SETTING_ZH[s.key];
    const title = locale === 'zh' ? (zhEntry?.label ?? s.label) : s.label;
    const catMeta = CATEGORY_META[s.category];
    const catKey = `settings.cat.${s.category}` as MsgKey;
    const catName = t(catKey);
    const haystack = [
      s.key,
      s.label,
      s.section,
      s.hint ?? '',
      ...(s.keywords ?? []),
      tForLocale('en', catKey),
      tForLocale('zh', catKey),
      zhEntry?.label ?? '',
      zhEntry?.hint ?? '',
      zhEntry?.section ?? '',
    ]
      .join(' ')
      .toLowerCase();
    if (!q || haystack.includes(q)) {
      out.push({
        kind: 'setting',
        key: `set:${s.key}`,
        category: s.category,
        title,
        subtitle: `${catName} · ${s.key}`,
        icon: catMeta.icon,
        isCategory: false,
      });
    }
  }
  return out.slice(0, 60);
}
