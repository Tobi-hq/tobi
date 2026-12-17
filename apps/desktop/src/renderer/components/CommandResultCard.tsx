/**
 * CommandResultCard — cohesive visual cards for slash-command inspection results
 * (`/context`, `/cost`, `/doctor`, `/status`, `/skills`, `/agents`, `/hooks`,
 * `/sandbox`, `/worktree`, `/archive`, `/pin`, `/unpin`, `/mcp`, `/plugins`,
 * `/memory`, `/diff`), with an on-demand `Raw` toggle and graceful `<pre>` fallback.
 */
import { memo, useState, type ReactNode } from 'react';
import type { CommandExecuteResult } from '../../rpc/protocol';
import { useI18n } from '../i18n';
import { Icon, ScrollArea, Tooltip, cx } from './ui';
import { TITLE_KEYS, canonicalCommandKey, iconForCommand } from './commandCardHelpers';
import { ContextBody, CostBody, SegmentsList } from './cards/CommandContextCostBodies';
import {
  AgentsBody,
  DoctorBody,
  SkillsBody,
  StatusBody,
  TasksBody,
} from './cards/CommandDiagnosticsBodies';
import {
  ArchiveBody,
  DiffBody,
  HooksBody,
  McpBody,
  MemoryBody,
  PluginsBody,
  SandboxBody,
  WorktreeBody,
} from './cards/CommandInfraBodies';

interface Props {
  command: string;
  text: string;
  data?: CommandExecuteResult;
  onPin?: (segmentId: string, pinned: boolean) => void;
  onRunCommand?: (rawCmd: string) => void;
  onDismiss?: () => void;
  embedded?: boolean;
}

/** Visual card wrapper for structured slash-command outputs with Raw fallback. */
export const CommandResultCard = memo(function CommandResultCard({
  command,
  text,
  data,
  onPin,
  onRunCommand,
  onDismiss,
  embedded = false,
}: Props) {
  const { t } = useI18n();
  const [showRaw, setShowRaw] = useState(false);
  const [copied, setCopied] = useState(false);
  const [pinnedOverrides, setPinnedOverrides] = useState<Record<string, boolean>>({});

  const canon = canonicalCommandKey(command);
  const titleKey = TITLE_KEYS[canon];
  const cardTitle = titleKey ? t(titleKey) : t('commandOutput.title');

  const handleCopy = () => {
    void navigator.clipboard?.writeText(text).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    });
  };

  const togglePin = onPin
    ? (segId: string, nextPinned: boolean) => {
        setPinnedOverrides((prev) => ({ ...prev, [segId]: nextPinned }));
        onPin(segId, nextPinned);
      }
    : undefined;

  const renderVisualBody = (): ReactNode => {
    switch (canon) {
      case 'context':
        return <ContextBody data={data} pinnedOverrides={pinnedOverrides} onTogglePin={togglePin} />;
      case 'pin':
      case 'unpin':
        return Array.isArray(data?.segments) ? (
          <SegmentsList
            segments={data.segments}
            pinnedOverrides={pinnedOverrides}
            onTogglePin={togglePin}
          />
        ) : null;
      case 'cost':
        return <CostBody data={data} />;
      case 'doctor':
        return <DoctorBody data={data} />;
      case 'status':
        return <StatusBody text={text} />;
      case 'skills':
        return <SkillsBody data={data} />;
      case 'agents':
        return <AgentsBody data={data} />;
      case 'tasks':
        return <TasksBody data={data} />;
      case 'hooks':
        return <HooksBody data={data} />;
      case 'sandbox':
        return <SandboxBody data={data} text={text} />;
      case 'worktree':
        return <WorktreeBody data={data} />;
      case 'archive':
        return <ArchiveBody data={data} text={text} onRunCommand={onRunCommand} />;
      case 'mcp':
        return <McpBody data={data} />;
      case 'plugins':
        return <PluginsBody data={data} />;
      case 'memory':
        return <MemoryBody data={data} />;
      case 'diff':
        return <DiffBody data={data} />;
      default:
        return null;
    }
  };

  const visualBody = renderVisualBody();
  const hasVisual = visualBody !== null;
  const showingVisual = hasVisual && !showRaw;

  return (
    <div
      className={cx(
        'overflow-hidden',
        !embedded && 'rounded-xl border border-hairline bg-surface-container-lowest',
      )}
    >
      <div
        className={cx(
          'flex items-center justify-between gap-2 px-3 py-2',
          !embedded && 'border-b border-hairline bg-surface-container-low/70',
          embedded && 'border-b border-hairline px-0 pt-0 pb-2',
        )}
      >
        <div className="flex items-center gap-2 min-w-0">
          <Icon
            name={iconForCommand(canon)}
            size={15}
            className="shrink-0 text-on-surface-variant"
          />
          <span className="font-title text-title-sm text-on-surface truncate">{cardTitle}</span>
          <span className="rounded-full bg-surface-container px-2 py-0 font-code text-[11px] text-on-surface-variant shrink-0">
            /{command}
          </span>
        </div>
        <div className="flex items-center gap-1 shrink-0">
          {hasVisual && (
            <button
              type="button"
              onClick={() => setShowRaw((v) => !v)}
              className="rounded px-2 py-0 font-label text-label-sm text-on-surface-variant hover:bg-surface-container hover:text-on-surface"
            >
              {showRaw ? t('commandOutput.visual') : t('commandOutput.raw')}
            </button>
          )}
          <button
            type="button"
            onClick={handleCopy}
            className="inline-flex items-center gap-1 rounded px-2 py-0 font-label text-label-sm text-on-surface-variant hover:bg-surface-container hover:text-on-surface"
          >
            <Icon name={copied ? 'check' : 'content_copy'} size={12} />
            <span>{copied ? t('commandOutput.copied') : t('commandOutput.copy')}</span>
          </button>
          {onDismiss && (
            <Tooltip label={t('commandOutput.dismiss')}>
              <button
                type="button"
                aria-label={t('commandOutput.dismiss')}
                onClick={onDismiss}
                className="inline-flex h-6 w-6 items-center justify-center rounded text-on-surface-variant hover:bg-surface-container hover:text-on-surface"
              >
                <Icon name="close" size={14} />
              </button>
            </Tooltip>
          )}
        </div>
      </div>

      {showingVisual ? (
        <div className={cx(embedded ? 'pt-3' : 'p-3')}>{visualBody}</div>
      ) : (
        <ScrollArea
          axis="both"
          variant="compact"
          noEndClearance
          viewportClassName={cx('max-h-96', embedded ? 'pt-3' : 'px-3 py-2')}
        >
          <pre className="whitespace-pre-wrap break-words font-code text-code-sm text-on-surface selectable">
            {text}
          </pre>
        </ScrollArea>
      )}
    </div>
  );
});
