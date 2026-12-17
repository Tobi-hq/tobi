/**
 * MentionPalette — Unified `@` Mention popover supporting:
 *   - Empty `@` root menu with `Browse` (Files & Folders, Rules, Conversations,
 *     Skills, Archived Steps, uninstalled marketplace mention hints) and `Plugins`
 *     (enabled plugins + `@prefix:` drill-down providers).
 *   - Category & `@prefix:` drill-down with Backspace / back-button return.
 *   - Instant cross-group fuzzy search (`mention.search` + local file fallback)
 *     and live `@prefix:query` provider search.
 */
import {
  forwardRef,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from 'react';
import type { TobiRpcClient } from '../../rpc/client';
import type {
  FsEntry,
  MentionScope,
  MentionSearchResult,
  TurnAttachment,
} from '../../rpc/protocol';
import { useI18n } from '../i18n';
import { DelayedSkeleton, Icon, ScrollArea } from './ui';
import { MentionPaletteRow } from './palettes/MentionPaletteRow';
import {
  buildRootMentionActions,
  buildSearchMentionActions,
  normalizePluginEntries,
  scopeLabelKey,
  type BrowseScope,
  type MentionDrillState,
  type MentionPaletteHandle,
  type PaletteAction,
  type PluginsMetaState,
} from './palettes/mentionTypes';

export type { BrowseScope, MentionDrillState, MentionPaletteHandle };

interface Props {
  open: boolean;
  query: string;
  client?: TobiRpcClient;
  threadId?: string | null;
  workspaceRoot?: string | null;
  localFiles: FsEntry[];
  drill: MentionDrillState | null;
  onDrillChange: (next: MentionDrillState | null) => void;
  onSelectAttachment: (attachment: TurnAttachment) => void;
  onOpenPlugins?: () => void;
  onClose: () => void;
}

/** Unified `@` mention popover with root browse categories, drill-down, and live search. */
export const MentionPalette = forwardRef<MentionPaletteHandle, Props>(function MentionPalette(
  {
    open,
    query,
    client,
    threadId,
    workspaceRoot,
    localFiles,
    drill,
    onDrillChange,
    onSelectAttachment,
    onOpenPlugins,
    onClose,
  },
  ref,
) {
  const { t } = useI18n();
  const [activeIndex, setActiveIndex] = useState(0);
  const [loading, setLoading] = useState(false);
  const [searchRes, setSearchRes] = useState<MentionSearchResult | null>(null);
  const [pluginsMeta, setPluginsMeta] = useState<PluginsMetaState>({
    plugins: [],
    providers: [],
    marketplaceHints: [],
  });
  const itemRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const inlinePrefixMatch = useMemo(() => {
    if (drill) return null;
    const m = /^([a-z0-9_-]+):(.*)$/i.exec(query);
    if (!m) return null;
    return { prefix: m[1].toLowerCase(), subQuery: m[2] };
  }, [drill, query]);

  useEffect(() => {
    if (!open || !client) return undefined;
    let alive = true;
    void client
      .call('mention.search', {
        scope: 'plugins',
        thread_id: threadId ?? undefined,
        workspace_root: workspaceRoot ?? undefined,
        limit: 40,
      })
      .then((res) => {
        if (!alive) return;
        setPluginsMeta({
          plugins: normalizePluginEntries(res),
          providers: Array.isArray(res.providers) ? res.providers : [],
          marketplaceHints: Array.isArray(res.marketplace_hints) ? res.marketplace_hints : [],
        });
      })
      .catch(() => {
        /* ignore offline/older server */
      });
    return () => {
      alive = false;
    };
  }, [client, open, threadId, workspaceRoot]);

  useEffect(() => {
    if (!open || !client) {
      setSearchRes(null);
      setLoading(false);
      return undefined;
    }

    const effectiveScope: MentionScope | null = drill
      ? drill.type === 'plugin_provider'
        ? 'plugin_provider'
        : drill.scope
      : inlinePrefixMatch
        ? 'plugin_provider'
        : query.trim()
          ? 'all'
          : null;

    if (!effectiveScope) {
      setSearchRes(null);
      setLoading(false);
      return undefined;
    }

    const effectivePrefix =
      drill?.type === 'plugin_provider' ? drill.prefix : inlinePrefixMatch?.prefix;
    const effectivePluginId = drill?.type === 'plugin_provider' ? drill.pluginId : undefined;
    const effectiveQuery = inlinePrefixMatch ? inlinePrefixMatch.subQuery : query;

    let alive = true;
    setLoading(true);
    const timer = window.setTimeout(
      () => {
        void client
          .call('mention.search', {
            scope: effectiveScope,
            prefix: effectivePrefix,
            plugin_id: effectivePluginId,
            query: effectiveQuery,
            thread_id: threadId ?? undefined,
            workspace_root: workspaceRoot ?? undefined,
            limit: 40,
          })
          .then((res) => {
            if (alive) setSearchRes(res);
          })
          .catch(() => {
            if (alive) setSearchRes(null);
          })
          .finally(() => {
            if (alive) setLoading(false);
          });
      },
      effectiveQuery ? 80 : 0,
    );

    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [client, drill, inlinePrefixMatch, open, query, threadId, workspaceRoot]);

  const actions = useMemo<PaletteAction[]>(() => {
    if (!open) return [];
    if (!drill && !inlinePrefixMatch && !query.trim()) {
      return buildRootMentionActions({
        threadId,
        pluginsMeta,
        onDrillChange,
        onSelectAttachment,
        onOpenPlugins,
        onClose,
        t: t as never,
      });
    }
    return buildSearchMentionActions({
      query,
      drill,
      inlinePrefixMatch,
      searchRes,
      localFiles,
      pluginsMeta,
      onDrillChange,
      onSelectAttachment,
      t: t as never,
    });
  }, [
    drill,
    inlinePrefixMatch,
    localFiles,
    onClose,
    onDrillChange,
    onOpenPlugins,
    onSelectAttachment,
    open,
    pluginsMeta,
    query,
    searchRes,
    t,
    threadId,
  ]);

  const clampedIndex = actions.length > 0 ? Math.min(activeIndex, actions.length - 1) : 0;

  useEffect(() => {
    setActiveIndex(0);
  }, [drill, query, open]);

  useEffect(() => {
    if (!open) return;
    itemRefs.current[clampedIndex]?.scrollIntoView({ block: 'nearest' });
  }, [clampedIndex, open]);

  useImperativeHandle(
    ref,
    () => ({
      move: (delta: number) => {
        if (actions.length === 0) return;
        setActiveIndex((cur) => (cur + delta + actions.length) % actions.length);
      },
      activate: () => {
        const target = actions[clampedIndex];
        if (!target) return false;
        target.run();
        return true;
      },
      exitDrill: () => {
        if (!drill) return false;
        onDrillChange(null);
        return true;
      },
      hasItems: () => actions.length > 0,
    }),
    [actions, clampedIndex, drill, onDrillChange],
  );

  if (!open) return null;

  const isRoot = !drill && !inlinePrefixMatch && !query.trim();
  const browseActions = isRoot ? actions.filter((a) => a.section === 'browse') : [];
  const pluginActions = isRoot ? actions.filter((a) => a.section === 'plugins') : [];

  const headerTitle = drill
    ? drill.type === 'plugin_provider'
      ? `@${drill.prefix}:`
      : t(scopeLabelKey(drill.scope))
    : inlinePrefixMatch
      ? `@${inlinePrefixMatch.prefix}:`
      : t('composer.mentionHeader');

  return (
    <div
      role="listbox"
      aria-label={t('composer.mentionHeader')}
      style={{ '--tobi-origin': 'bottom left', '--tobi-enter-y': '6px' } as CSSProperties}
      className="tobi-popover-in absolute bottom-full left-0 right-0 z-30 mb-2 overflow-hidden rounded-lg border border-hairline bg-surface-container-lowest shadow-popover"
    >
      <div className="flex items-center justify-between gap-2 border-b border-hairline bg-surface-container-low/60 px-3 py-1">
        <div className="flex min-w-0 items-center gap-1">
          {drill && (
            <button
              type="button"
              aria-label={t('composer.ctxBack')}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => onDrillChange(null)}
              className="inline-flex h-5 w-5 items-center justify-center rounded text-on-surface-variant hover:bg-surface-container hover:text-on-surface"
            >
              <Icon name="arrow_back" size={14} />
            </button>
          )}
          <span className="truncate font-label text-label-sm text-on-surface-variant">
            {headerTitle}
          </span>
        </div>
        <span className="shrink-0 font-body text-label-sm text-on-surface-variant">
          {t('mention.hint')}
        </span>
      </div>

      <ScrollArea axis="y" variant="menu" viewportClassName="max-h-72 p-1">
        {isRoot ? (
          <div className="flex flex-col gap-2">
            <div className="flex flex-col gap-1">
              <div className="px-2 py-1 font-label text-label-sm text-on-surface-variant">
                {t('mention.sectionBrowse')}
              </div>
              {browseActions.map((act, idx) => (
                <MentionPaletteRow
                  key={act.key}
                  action={act}
                  selected={idx === clampedIndex}
                  buttonRef={(el) => {
                    itemRefs.current[idx] = el;
                  }}
                  onHover={() => setActiveIndex(idx)}
                />
              ))}
            </div>

            <div className="flex flex-col gap-1 border-t border-hairline pt-1">
              <div className="px-2 py-1 font-label text-label-sm text-on-surface-variant">
                {t('mention.sectionPlugins')}
              </div>
              {pluginActions.length === 0 ? (
                <span className="px-2 py-1 font-body text-body-sm text-on-surface-variant">
                  {t('mention.noPlugins')}
                </span>
              ) : (
                pluginActions.map((act, pIdx) => {
                  const globalIdx = browseActions.length + pIdx;
                  return (
                    <MentionPaletteRow
                      key={act.key}
                      action={act}
                      selected={globalIdx === clampedIndex}
                      buttonRef={(el) => {
                        itemRefs.current[globalIdx] = el;
                      }}
                      onHover={() => setActiveIndex(globalIdx)}
                    />
                  );
                })
              )}
            </div>
          </div>
        ) : loading && actions.length === 0 ? (
          <DelayedSkeleton loading rows={4} variant="mini" />
        ) : actions.length === 0 ? (
          <div className="px-3 py-2 font-body text-body-sm text-on-surface-variant">
            {drill ? t('mention.emptyScope') : t('composer.mentionNoMatch')}
          </div>
        ) : (
          <div className="flex flex-col gap-1">
            {actions.map((act, idx) => (
              <MentionPaletteRow
                key={act.key}
                action={act}
                selected={idx === clampedIndex}
                buttonRef={(el) => {
                  itemRefs.current[idx] = el;
                }}
                onHover={() => setActiveIndex(idx)}
              />
            ))}
          </div>
        )}
      </ScrollArea>
    </div>
  );
});
