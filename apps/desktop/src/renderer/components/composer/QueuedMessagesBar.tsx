/**
 * QueuedMessagesBar — collapsible tray showing messages queued while a turn
 * is actively running, with send-now, edit, remove, and recall actions.
 */
import { memo, useState } from 'react';
import type { TurnAttachment } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { formatAttachmentToken, iconForMentionKind } from '../InlineComposerEditor';
import { ExpandChevron, Expandable, Icon, IconButton, ScrollArea, cx } from '../ui';

export interface QueuedMessage {
  id: string;
  text: string;
  attachments?: TurnAttachment[];
  createdAt: number;
}

function stripAttachmentTokens(text: string, attachments?: TurnAttachment[]): string {
  let result = text;
  if (attachments && attachments.length > 0) {
    for (const att of attachments) {
      const token = formatAttachmentToken(att);
      if (token) {
        result = result.split(token).join(' ');
      }
    }
  }
  return result.replace(/\s+/g, ' ').trim();
}

/** Render the expandable queued follow-up messages bar above Composer. */
export const QueuedMessagesBar = memo(function QueuedMessagesBar({
  messages,
  running,
  onSendNow,
  onEdit,
  onRemove,
  onRecallLast,
}: {
  messages: QueuedMessage[];
  running: boolean;
  onSendNow: (id: string) => void;
  onEdit: (id: string) => void;
  onRemove: (id: string) => void;
  onRecallLast: () => void;
}) {
  const { t } = useI18n();
  const [expanded, setExpanded] = useState(true);

  if (messages.length === 0) return null;

  return (
    <div
      className="mb-2 overflow-hidden rounded-xl border border-hairline bg-surface-container-lowest/95 shadow-xs"
      role="region"
      aria-label={t('composer.queuedTitle')}
    >
      <div className="flex items-center justify-between gap-rel-related px-inset-sm py-inset-xs">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
          className="flex min-w-0 flex-1 items-center gap-rel-related text-left cursor-pointer"
        >
          <span className="shrink-0 font-label text-label-sm text-on-surface">
            {t('composer.queuedTitle')}
          </span>
          <span className="shrink-0 rounded-full bg-surface-container px-inset-xs py-0 font-code text-[11px] tabular-nums text-on-surface-variant">
            {messages.length}
          </span>
          <span className="min-w-0 truncate text-[11px] text-on-surface-variant">
            {t(running ? 'composer.queuedHintRunning' : 'composer.queuedHintPaused')}
          </span>
        </button>

        <div className="flex shrink-0 items-center gap-rel-tight">
          <IconButton
            icon="undo"
            label={t('composer.queuedRecallLast')}
            onClick={onRecallLast}
            size={14}
            className="h-6 w-6"
          />
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            aria-expanded={expanded}
            aria-label={t('composer.queuedTitle')}
            className="inline-flex h-6 w-6 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface cursor-pointer"
          >
            <ExpandChevron open={expanded} size={14} />
          </button>
        </div>
      </div>

      <Expandable open={expanded}>
        <ScrollArea
          axis="y"
          variant="compact"
          noEndClearance
          className="border-t border-hairline/60"
          viewportClassName="max-h-40 divide-y divide-hairline/50"
        >
          {messages.map((msg) => {
            const atts = msg.attachments ?? [];
            const shownAtts = atts.slice(0, 2);
            const overflowCount = atts.length - shownAtts.length;
            const previewText = stripAttachmentTokens(msg.text, atts);

            return (
              <div
                key={msg.id}
                className="group flex items-center gap-rel-related px-inset-sm py-inset-xs transition-colors hover:bg-surface-container-low/60"
              >
                {shownAtts.length > 0 && (
                  <div className="flex shrink-0 items-center gap-rel-tight">
                    {shownAtts.map((att, idx) => (
                      <span
                        key={`${msg.id}:att:${idx}`}
                        title={att.label || att.ref}
                        className="inline-flex max-w-[120px] items-center gap-rel-tight rounded border border-hairline bg-surface-container-low px-inset-xs py-0 leading-5 font-label text-[11px] text-on-surface-variant"
                      >
                        <Icon
                          name={att.icon || iconForMentionKind(att.kind)}
                          size={12}
                          className="shrink-0"
                        />
                        <span className="truncate">{att.label || att.ref}</span>
                      </span>
                    ))}
                    {overflowCount > 0 && (
                      <span className="rounded bg-surface-container px-inset-xs py-0 leading-5 font-code text-[11px] tabular-nums text-on-surface-variant">
                        +{overflowCount}
                      </span>
                    )}
                  </div>
                )}

                <span
                  className={cx(
                    'min-w-0 flex-1 truncate font-body text-body-sm',
                    previewText ? 'text-on-surface' : 'italic text-on-surface-variant',
                  )}
                >
                  {previewText || t('composer.queuedAttachmentsOnly')}
                </span>

                <div className="flex shrink-0 items-center gap-rel-tight">
                  <IconButton
                    icon="arrow_forward"
                    label={t('composer.queuedSendNow')}
                    onClick={() => onSendNow(msg.id)}
                    size={14}
                    className="h-6 w-6"
                  />
                  <IconButton
                    icon="edit"
                    label={t('composer.queuedEdit')}
                    onClick={() => onEdit(msg.id)}
                    size={14}
                    className="h-6 w-6"
                  />
                  <IconButton
                    icon="delete_outline"
                    label={t('composer.queuedRemove')}
                    onClick={() => onRemove(msg.id)}
                    size={14}
                    className="h-6 w-6"
                  />
                </div>
              </div>
            );
          })}
        </ScrollArea>
      </Expandable>
    </div>
  );
});
