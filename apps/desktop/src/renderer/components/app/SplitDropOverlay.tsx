/**
 * Translucent drop-zone overlay shown while dragging a sidebar thread onto the
 * main conversation viewport to trigger horizontal/vertical split or replace.
 */
import { memo } from 'react';
import { useI18n } from '../../i18n';
import { Icon, cx } from '../ui';

export type SplitDropZone = 'left' | 'right' | 'top' | 'bottom' | 'replace' | null;

const ZONE_META: Record<
  Exclude<SplitDropZone, null>,
  { boxClass: string; icon: string; labelKey: 'thread.dropSplitLeft' | 'thread.dropSplitRight' | 'thread.dropSplitTop' | 'thread.dropSplitDown' | 'thread.dropReplace' }
> = {
  left: {
    boxClass: 'inset-y-2 left-2 w-1/2',
    icon: 'split_right',
    labelKey: 'thread.dropSplitLeft',
  },
  right: {
    boxClass: 'inset-y-2 right-2 w-1/2',
    icon: 'split_right',
    labelKey: 'thread.dropSplitRight',
  },
  top: {
    boxClass: 'inset-x-2 top-2 h-1/2',
    icon: 'split_down',
    labelKey: 'thread.dropSplitTop',
  },
  bottom: {
    boxClass: 'inset-x-2 bottom-2 h-1/2',
    icon: 'split_down',
    labelKey: 'thread.dropSplitDown',
  },
  replace: {
    boxClass: 'inset-2',
    icon: 'chat_bubble_outline',
    labelKey: 'thread.dropReplace',
  },
};

/** Render a translucent directional drop-zone highlight over the chat area. */
export const SplitDropOverlay = memo(function SplitDropOverlay({
  zone,
}: {
  zone: SplitDropZone;
}) {
  const { t } = useI18n();
  if (!zone) return null;
  const meta = ZONE_META[zone];

  return (
    <div
      aria-hidden="true"
      className={cx(
        'pointer-events-none absolute z-30 flex items-center justify-center rounded-xl border-2 border-primary/50 bg-primary/10 backdrop-blur-[1px] transition-all duration-100',
        meta.boxClass,
      )}
    >
      <div className="flex items-center gap-2 rounded-full border border-primary/40 bg-surface-container-lowest/95 px-3 py-2 shadow-popover">
        <Icon name={meta.icon} size={16} className="text-primary" />
        <span className="font-label text-label-md text-on-surface">{t(meta.labelKey)}</span>
      </div>
    </div>
  );
});
