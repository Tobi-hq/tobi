/**
 * SwarmBoardPane — Antigravity-inspired 4-tab Agent Swarm Workbench
 * (Overview, Message Board, Members, and Timeline/Mention Graph) inside
 * Inspector's right-hand workbench.
 */
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { SubagentRunRecord, SwarmMessageRecord } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { DelayedSkeleton, Icon, cx } from '../ui';
import { SwarmGraphTab } from './swarm/SwarmGraphTab';
import { SwarmMembersTab } from './swarm/SwarmMembersTab';
import { SwarmMessageFeedTab } from './swarm/SwarmMessageFeedTab';
import { SwarmOverviewTab } from './swarm/SwarmOverviewTab';
import { buildSwarmMembers, type SwarmTab } from './swarm/swarmModel';

interface Props {
  client: TobiRpcClient;
  rootThreadId: string;
  activeThreadId: string;
  threadTitle?: string;
  coordinatorModel?: string;
  refreshToken?: number;
  onOpenThread: (threadId: string) => void;
  onCancelRun?: (runId: string) => Promise<void> | void;
  onSendFollowUp?: (runId: string, message: string) => Promise<void> | void;
}

/** Multi-tab Agent Swarm workbench scoped to a parent coordinator thread. */
export const SwarmBoardPane = memo(function SwarmBoardPane({
  client,
  rootThreadId,
  activeThreadId: _activeThreadId,
  threadTitle,
  coordinatorModel,
  refreshToken = 0,
  onOpenThread,
  onCancelRun,
  onSendFollowUp,
}: Props) {
  const { t } = useI18n();
  const [tab, setTab] = useState<SwarmTab>('overview');
  const userPickedTabRef = useRef(false);
  const [members, setMembers] = useState<SubagentRunRecord[]>([]);
  const [messages, setMessages] = useState<SwarmMessageRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [posting, setPosting] = useState(false);
  const [highlightSeq, setHighlightSeq] = useState<number | null>(null);
  const highlightTimerRef = useRef<number | null>(null);

  const loadSwarm = useCallback(async () => {
    setError(null);
    try {
      const res = await client.call('swarm.status', {
        thread_id: rootThreadId,
        message_limit: 200,
      });
      const nextMembers = Array.isArray(res.members) ? res.members : [];
      const nextMessages = Array.isArray(res.messages) ? res.messages : [];
      setMembers(nextMembers);
      setMessages(nextMessages);
      if (!userPickedTabRef.current && nextMembers.length === 0 && nextMessages.length > 0) {
        setTab('board');
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [client, rootThreadId]);

  useEffect(() => {
    setLoading(true);
    void loadSwarm();
  }, [loadSwarm, refreshToken]);

  const anyRunning = useMemo(
    () => members.some((m) => m.status === 'running'),
    [members],
  );

  useEffect(() => {
    if (!anyRunning) return undefined;
    const timer = window.setInterval(() => {
      void loadSwarm();
    }, 3000);
    return () => window.clearInterval(timer);
  }, [anyRunning, loadSwarm]);

  useEffect(() => {
    return () => {
      if (highlightTimerRef.current !== null) {
        window.clearTimeout(highlightTimerRef.current);
      }
    };
  }, []);

  const memberNodes = useMemo(
    () => buildSwarmMembers(members, messages, rootThreadId, coordinatorModel),
    [coordinatorModel, members, messages, rootThreadId],
  );

  const activeMemberCount = useMemo(
    () => 1 + members.filter((m) => m.status === 'running').length,
    [members],
  );

  const selectTab = (next: SwarmTab) => {
    userPickedTabRef.current = true;
    setTab(next);
    if (next !== 'board') {
      setHighlightSeq(null);
    }
  };

  const jumpToSeq = useCallback((seq: number) => {
    userPickedTabRef.current = true;
    setTab('board');
    setHighlightSeq(seq);
    if (highlightTimerRef.current !== null) {
      window.clearTimeout(highlightTimerRef.current);
    }
    highlightTimerRef.current = window.setTimeout(() => {
      setHighlightSeq(null);
    }, 2400);
  }, []);

  const handleCancelRun = useCallback(
    async (runId: string) => {
      setError(null);
      try {
        if (onCancelRun) {
          await onCancelRun(runId);
        } else {
          await client.call('subagent.cancel', { run_id: runId });
        }
        await loadSwarm();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    },
    [client, loadSwarm, onCancelRun],
  );

  const handleSendFollowUp = useCallback(
    async (runId: string, message: string) => {
      setError(null);
      try {
        if (onSendFollowUp) {
          await onSendFollowUp(runId, message);
        } else {
          await client.call('subagent.send', { run_id: runId, message, background: true });
        }
        await loadSwarm();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    },
    [client, loadSwarm, onSendFollowUp],
  );

  const handlePostMessage = useCallback(
    async (text: string) => {
      setPosting(true);
      setError(null);
      try {
        await client.call('swarm.post', {
          thread_id: rootThreadId,
          text,
          sender: 'user',
          auto_wake: true,
        });
        await loadSwarm();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        setPosting(false);
      }
    },
    [client, loadSwarm, rootThreadId],
  );

  if (loading && members.length === 0 && messages.length === 0) {
    return <DelayedSkeleton loading rows={4} variant="list" />;
  }

  const tabs: { id: SwarmTab; label: string; count?: number }[] = [
    { id: 'overview', label: t('swarm.tabOverview') },
    { id: 'board', label: t('swarm.tabBoard'), count: messages.length },
    { id: 'members', label: t('swarm.tabMembers'), count: activeMemberCount },
    { id: 'graph', label: t('swarm.tabGraph') },
  ];

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-surface-container-lowest">
      {/* Swarm Header & Underline Navigation */}
      <div className="border-b border-hairline px-inset-md pt-inset-sm">
        <div className="flex items-center justify-between gap-rel-related pb-inset-xs">
          <h2 className="min-w-0 truncate font-title text-title-sm font-semibold text-on-surface">
            {threadTitle?.trim() || t('swarm.defaultTitle')}
          </h2>
          <div className="flex shrink-0 items-center gap-rel-related">
            <span
              className={cx(
                'inline-flex items-center gap-rel-tight font-label text-label-sm',
                anyRunning ? 'text-diff-add' : 'text-on-surface-variant',
              )}
            >
              <span
                className={cx(
                  'h-1.5 w-1.5 rounded-full',
                  anyRunning ? 'bg-diff-add' : 'bg-on-surface-variant/60',
                )}
              />
              <span>{anyRunning ? t('swarm.liveBadge') : t('swarm.idleBadge')}</span>
            </span>
            <button
              type="button"
              onClick={() => void loadSwarm()}
              aria-label={t('swarm.refresh')}
              title={t('swarm.refresh')}
              className="inline-flex h-6 w-6 items-center justify-center rounded-md border border-hairline bg-surface-container-lowest text-on-surface-variant hover:bg-surface-container hover:text-on-surface"
            >
              <Icon name="refresh" size={13} />
            </button>
          </div>
        </div>

        <div className="flex items-center gap-rel-group">
          {tabs.map((item) => {
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => selectTab(item.id)}
                className={cx(
                  'relative flex items-center gap-rel-tight pb-inset-xs font-label text-label-md transition-colors',
                  active
                    ? 'font-medium text-on-surface'
                    : 'text-on-surface-variant hover:text-on-surface',
                )}
              >
                <span>{item.label}</span>
                {item.count !== undefined && (
                  <span className="font-code text-code-sm tabular-nums text-on-surface-variant">
                    {item.count}
                  </span>
                )}
                {active && (
                  <span aria-hidden="true" className="absolute inset-x-0 bottom-0 h-[2px] bg-on-surface" />
                )}
              </button>
            );
          })}
        </div>
      </div>

      {error && (
        <div className="border-b border-hairline bg-diff-del-bg px-inset-md py-inset-xs font-body text-body-sm text-diff-del">
          {error}
        </div>
      )}

      {tab === 'overview' && (
        <SwarmOverviewTab
          members={memberNodes}
          onOpenThread={onOpenThread}
          onOpenMembers={() => selectTab('members')}
        />
      )}

      {tab === 'board' && (
        <SwarmMessageFeedTab
          rootThreadId={rootThreadId}
          members={memberNodes}
          messages={messages}
          highlightSeq={highlightSeq}
          posting={posting}
          onPostMessage={handlePostMessage}
          onOpenThread={onOpenThread}
        />
      )}

      {tab === 'members' && (
        <SwarmMembersTab
          members={memberNodes}
          onOpenThread={onOpenThread}
          onJumpToSeq={jumpToSeq}
          onCancelRun={handleCancelRun}
          onSendFollowUp={handleSendFollowUp}
        />
      )}

      {tab === 'graph' && (
        <SwarmGraphTab
          members={memberNodes}
          messages={messages}
          onOpenThread={onOpenThread}
          onJumpToSeq={jumpToSeq}
        />
      )}
    </div>
  );
});
