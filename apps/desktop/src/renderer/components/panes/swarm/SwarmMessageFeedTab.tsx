/**
 * SwarmMessageFeedTab — clean editorial `@mention` message timeline with pill
 * search, sender/done filters, clickable thread handles, and pinned post composer.
 */
import { memo, useEffect, useMemo, useRef, useState } from 'react';
import type { SwarmMessageRecord } from '../../../../rpc/protocol';
import { useI18n } from '../../../i18n';
import { Markdown } from '../../stream/MarkdownView';
import { handleMarkdownCopyEvent } from '../../stream/selectionMarkdown';
import { Button, EmptyState, Icon, ScrollArea, cx, resolveDomGroupLabelAtRatio } from '../../ui';
import { SwarmAvatar } from './SwarmAvatar';
import type { SwarmMemberNode } from './swarmModel';

interface Props {
  rootThreadId: string;
  members: SwarmMemberNode[];
  messages: SwarmMessageRecord[];
  highlightSeq?: number | null;
  posting: boolean;
  onPostMessage: (text: string) => Promise<void>;
  onOpenThread: (threadId: string) => void;
}

/** Editorial message timeline tab matching Antigravity's Swarm board aesthetic. */
export const SwarmMessageFeedTab = memo(function SwarmMessageFeedTab({
  rootThreadId,
  members,
  messages,
  highlightSeq = null,
  posting,
  onPostMessage,
  onOpenThread,
}: Props) {
  const { t } = useI18n();
  const [query, setQuery] = useState('');
  const [filterOpen, setFilterOpen] = useState(false);
  const [senderFilter, setSenderFilter] = useState<string>('all');
  const [doneOnly, setDoneOnly] = useState(false);
  const [draft, setDraft] = useState('');
  const feedRef = useRef<HTMLDivElement>(null);
  const msgRefs = useRef<Map<number, HTMLDivElement>>(new Map());

  const knownSenders = useMemo(() => {
    const set = new Set<string>(['coordinator']);
    for (const m of members) set.add(m.handle);
    for (const msg of messages) set.add(msg.sender);
    return Array.from(set);
  }, [members, messages]);

  const filteredMessages = useMemo(() => {
    const q = query.trim().toLowerCase();
    return messages.filter((msg) => {
      if (senderFilter === '@all' && !msg.mentions.includes('all')) return false;
      if (senderFilter !== 'all' && senderFilter !== '@all' && msg.sender !== senderFilter) {
        return false;
      }
      if (doneOnly && !/^\s*\[done\]/i.test(msg.text)) return false;
      if (q) {
        const hay = `${msg.sender} ${msg.mentions.join(' ')} ${msg.text}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [doneOnly, messages, query, senderFilter]);

  useEffect(() => {
    if (highlightSeq != null) {
      const target = msgRefs.current.get(highlightSeq);
      if (target) {
        target.scrollIntoView({ behavior: 'smooth', block: 'center' });
        return;
      }
    }
    const el = feedRef.current;
    if (el && !query.trim() && senderFilter === 'all' && !doneOnly) {
      el.scrollTop = el.scrollHeight;
    }
  }, [doneOnly, filteredMessages.length, highlightSeq, query, senderFilter]);

  const insertMention = (handle: string) => {
    const tag = `@${handle} `;
    setDraft((prev) =>
      prev.includes(tag) ? prev : `${prev}${prev && !prev.endsWith(' ') ? ' ' : ''}${tag}`,
    );
  };

  const handleSubmit = async () => {
    const clean = draft.trim();
    if (!clean || posting) return;
    await onPostMessage(clean);
    setDraft('');
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* Search + Filter Strip */}
      <div className="flex flex-col gap-rel-related border-b border-hairline px-inset-md py-inset-sm">
        <div className="flex items-center gap-rel-related">
          <div className="flex min-w-0 flex-1 items-center gap-rel-related rounded-full border border-hairline bg-surface-container-low/70 px-inset-sm py-inset-micro focus-within:border-primary">
            <Icon name="search" size={14} className="shrink-0 text-on-surface-variant" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t('swarm.searchMessages')}
              className="min-w-0 flex-1 bg-transparent font-body text-body-sm text-on-surface placeholder:text-on-surface-variant focus:outline-none"
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery('')}
                className="text-on-surface-variant hover:text-on-surface"
                aria-label={t('common.dismiss')}
              >
                <Icon name="close" size={13} />
              </button>
            )}
          </div>
          <button
            type="button"
            onClick={() => setFilterOpen((v) => !v)}
            className={cx(
              'inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border transition-colors',
              filterOpen || senderFilter !== 'all' || doneOnly
                ? 'border-primary bg-surface-container text-primary'
                : 'border-hairline bg-surface-container-lowest text-on-surface-variant hover:bg-surface-container',
            )}
            aria-label={t('swarm.filterAllSenders')}
          >
            <Icon name="filter_list" size={16} />
          </button>
        </div>

        {filterOpen && (
          <div className="flex flex-wrap items-center gap-rel-tight">
            <button
              type="button"
              onClick={() => setSenderFilter('all')}
              className={cx(
                'rounded-full border px-inset-xs py-0 leading-5 font-label text-label-sm transition-colors',
                senderFilter === 'all'
                  ? 'border-primary bg-surface-container text-primary'
                  : 'border-hairline bg-surface-container-lowest text-on-surface-variant hover:text-on-surface',
              )}
            >
              {t('swarm.filterAllSenders')}
            </button>
            {knownSenders.map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => setSenderFilter((cur) => (cur === s ? 'all' : s))}
                className={cx(
                  'rounded-full border px-inset-xs py-0 leading-5 font-code text-code-sm transition-colors',
                  senderFilter === s
                    ? 'border-primary bg-surface-container text-primary'
                    : 'border-hairline bg-surface-container-lowest text-on-surface-variant hover:text-on-surface',
                )}
              >
                @{s}
              </button>
            ))}
            <button
              type="button"
              onClick={() => setSenderFilter((cur) => (cur === '@all' ? 'all' : '@all'))}
              className={cx(
                'rounded-full border px-inset-xs py-0 leading-5 font-code text-code-sm transition-colors',
                senderFilter === '@all'
                  ? 'border-primary bg-surface-container text-primary'
                  : 'border-hairline bg-surface-container-lowest text-on-surface-variant hover:text-on-surface',
              )}
            >
              @all
            </button>
            <button
              type="button"
              onClick={() => setDoneOnly((v) => !v)}
              className={cx(
                'rounded-full border px-inset-xs py-0 leading-5 font-code text-code-sm transition-colors',
                doneOnly
                  ? 'border-diff-add bg-diff-add-bg text-diff-add'
                  : 'border-hairline bg-surface-container-lowest text-on-surface-variant hover:text-on-surface',
              )}
            >
              [done]
            </button>
          </div>
        )}
      </div>

      {/* Editorial Message Timeline */}
      <ScrollArea
        axis="y"
        noEndClearance
        viewportRef={feedRef}
        onCopy={(e) => handleMarkdownCopyEvent(e, feedRef.current)}
        getGroupLabelAtRatio={resolveDomGroupLabelAtRatio}
        className="flex min-h-0 flex-1 flex-col"
        viewportClassName="flex min-h-0 flex-1 flex-col divide-y divide-hairline/60 px-inset-md py-inset-xs"
      >
        {messages.length === 0 ? (
          <EmptyState
            icon="forum"
            title={t('swarm.emptyTitle')}
            description={t('swarm.emptyDesc')}
          />
        ) : filteredMessages.length === 0 ? (
          <EmptyState
            icon="search_off"
            title={t('swarm.noMatchingMessages')}
            description={t('swarm.emptyDesc')}
          />
        ) : (
          filteredMessages.map((msg) => {
            const targetTid = msg.sender_thread_id || rootThreadId;
            const isHighlighted = highlightSeq === msg.seq;
            return (
              <div
                key={msg.seq}
                data-scroll-group={`@${msg.sender}`}
                ref={(el) => {
                  if (el) msgRefs.current.set(msg.seq, el);
                  else msgRefs.current.delete(msg.seq);
                }}
                className={cx(
                  'flex items-start gap-rel-sibling py-inset-sm transition-colors',
                  isHighlighted && '-mx-inset-xs rounded-xl bg-surface-container px-inset-xs ring-1 ring-primary/40',
                )}
              >
                <SwarmAvatar
                  handle={msg.sender}
                  isCoordinator={msg.sender === 'coordinator'}
                  size="md"
                />
                <div className="flex min-w-0 flex-1 flex-col gap-rel-tight">
                  <div className="flex flex-wrap items-baseline justify-between gap-rel-related">
                    <div className="flex min-w-0 flex-wrap items-center gap-rel-related">
                      <button
                        type="button"
                        onClick={() => onOpenThread(targetTid)}
                        className="font-code text-code-sm font-semibold text-on-surface hover:text-primary hover:underline"
                      >
                        @{msg.sender}
                      </button>
                      {msg.mentions.length > 0 && (
                        <span className="font-code text-code-sm text-on-surface-variant">
                          → {msg.mentions.map((m) => `@${m}`).join(', ')}
                        </span>
                      )}
                    </div>
                    <span className="shrink-0 font-code text-code-sm text-on-surface-variant tabular-nums">
                      #{msg.seq} ·{' '}
                      {new Date(msg.created_at * 1000).toLocaleTimeString([], {
                        hour: '2-digit',
                        minute: '2-digit',
                      })}
                    </span>
                  </div>
                  <div className="min-w-0 font-body text-body-sm text-on-surface selectable [overflow-wrap:anywhere]">
                    <Markdown text={msg.text} />
                  </div>
                </div>
              </div>
            );
          })
        )}
      </ScrollArea>

      {/* Pinned Quick-Post Bar */}
      <div className="border-t border-hairline bg-surface-container-low/50 p-inset-sm">
        <div className="mb-rel-related flex flex-wrap items-center gap-rel-tight">
          <button
            type="button"
            onClick={() => insertMention('all')}
            className="rounded-full border border-hairline bg-surface-container-lowest px-inset-xs py-0 leading-5 font-code text-code-sm text-on-surface-variant hover:border-primary hover:text-on-surface"
          >
            @all
          </button>
          {members
            .filter((m) => !m.isCoordinator)
            .map((m) => (
              <button
                key={m.runId || m.handle}
                type="button"
                onClick={() => insertMention(m.handle)}
                className="rounded-full border border-hairline bg-surface-container-lowest px-inset-xs py-0 leading-5 font-code text-code-sm text-on-surface-variant hover:border-primary hover:text-on-surface"
              >
                @{m.handle}
              </button>
            ))}
        </div>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void handleSubmit();
          }}
          className="flex items-center gap-rel-related"
        >
          <input
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder={t('swarm.postPlaceholder')}
            disabled={posting}
            className="min-w-0 flex-1 rounded-lg border border-hairline bg-surface-container-lowest px-inset-sm py-inset-xs font-body text-body-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none"
          />
          <Button
            type="submit"
            size="sm"
            variant="primary"
            loading={posting}
            disabled={!draft.trim() || posting}
          >
            {t('swarm.sendPost')}
          </Button>
        </form>
      </div>
    </div>
  );
});
