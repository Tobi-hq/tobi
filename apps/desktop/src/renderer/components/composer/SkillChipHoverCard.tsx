/**
 * SkillChipHoverCard — portal-rendered preview popover shown when hovering a
 * Skill chip in the Composer or PromptBubble, with a clickable title button to
 * open `SKILL.md` in the Inspector file viewer.
 */
import { memo, useState, type CSSProperties } from 'react';
import { createPortal } from 'react-dom';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import { Icon } from '../ui';

export interface SkillChipHoverCardProps {
  name: string;
  description?: string;
  skillPath?: string;
  anchorRect: DOMRect | null;
  client?: TobiRpcClient;
  threadId?: string | null;
  onOpenFile?: (path: string) => void;
  onClose?: () => void;
  onMouseEnter?: () => void;
  onMouseLeave?: () => void;
}

const CARD_WIDTH_PX = 340;
const EDGE_MARGIN_PX = 12;
const GAP_PX = 8;

/** Render an anchored hover preview card for an inline skill chip. */
export const SkillChipHoverCard = memo(function SkillChipHoverCard({
  name,
  description,
  skillPath,
  anchorRect,
  client,
  threadId,
  onOpenFile,
  onClose,
  onMouseEnter,
  onMouseLeave,
}: SkillChipHoverCardProps) {
  const { t } = useI18n();
  const [resolving, setResolving] = useState(false);
  if (!anchorRect || typeof document === 'undefined') return null;

  const vw = typeof window !== 'undefined' ? window.innerWidth : 1024;
  const vh = typeof window !== 'undefined' ? window.innerHeight : 768;
  const maxWidth = Math.min(CARD_WIDTH_PX, Math.max(240, vw - EDGE_MARGIN_PX * 2));
  const left = Math.max(
    EDGE_MARGIN_PX,
    Math.min(anchorRect.left, vw - maxWidth - EDGE_MARGIN_PX),
  );
  const placeBelow = anchorRect.top < 180;
  const style: CSSProperties = placeBelow
    ? {
        position: 'fixed',
        top: Math.round(anchorRect.bottom + GAP_PX),
        left: Math.round(left),
        width: Math.round(maxWidth),
      }
    : {
        position: 'fixed',
        bottom: Math.round(vh - anchorRect.top + GAP_PX),
        left: Math.round(left),
        width: Math.round(maxWidth),
      };

  const bodyText = (description || '').trim() || skillPath || '';
  const canOpen = Boolean(onOpenFile && (skillPath || client));

  const handleOpenSkill = async () => {
    if (!onOpenFile || resolving) return;
    if (skillPath) {
      onOpenFile(skillPath);
      onClose?.();
      return;
    }
    if (!client) return;
    setResolving(true);
    try {
      const res = await client.call('mention.resolve', {
        kind: 'skill',
        ref: name,
        thread_id: threadId ?? undefined,
      });
      const meta = res?.metadata as Record<string, unknown> | undefined;
      const resolvedPath = typeof meta?.path === 'string' ? meta.path : '';
      if (resolvedPath) {
        onOpenFile(resolvedPath);
        onClose?.();
      }
    } catch {
      /* ignore failed skill resolution */
    } finally {
      setResolving(false);
    }
  };

  return createPortal(
    <div
      role="dialog"
      aria-label={name}
      style={style}
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
      className="z-50 rounded-xl border border-hairline bg-surface-container-lowest p-3 shadow-popover"
    >
      <div className="flex items-center justify-between gap-2">
        {canOpen ? (
          <button
            type="button"
            disabled={resolving}
            aria-label={t('composer.openSkillFile')}
            title={t('composer.openSkillFile')}
            onMouseDown={(e) => e.preventDefault()}
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              void handleOpenSkill();
            }}
            className="inline-flex max-w-full cursor-pointer items-center gap-1 rounded-md px-1 py-0 text-left font-label text-label-lg font-semibold text-on-surface transition-colors hover:bg-surface-container hover:text-primary"
          >
            <span className="truncate">{name}</span>
            <Icon name="open_in_new" size={14} className="shrink-0 text-on-surface-variant" />
          </button>
        ) : (
          <span className="truncate font-label text-label-lg font-semibold text-on-surface">
            {name}
          </span>
        )}
      </div>
      {bodyText && (
        <p className="mt-2 line-clamp-6 font-body text-body-sm leading-relaxed text-on-surface-variant">
          {bodyText}
        </p>
      )}
    </div>,
    document.body,
  );
});
