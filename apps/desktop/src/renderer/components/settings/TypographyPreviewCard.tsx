/**
 * TypographyPreviewCard — live Tobi UI specimen showing the currently
 * selected or hover-previewed UI and monospace code fonts.
 */
import { useI18n } from '../../i18n';
import { Icon, ScrollArea, Tag } from '../ui';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface TypographyPreviewCardProps {
  uiStack: string;
  codeStack: string;
  fontSizePx: number;
  isHoverPreview: boolean;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders a live specimen of telemetry, mixed prose, and code using active font stacks. */
export function TypographyPreviewCard({
  uiStack,
  codeStack,
  fontSizePx,
  isHoverPreview,
}: TypographyPreviewCardProps) {
  const { t } = useI18n();
  return (
    <div
      style={{ fontFamily: uiStack, fontSize: `${fontSizePx}px` }}
      className="flex flex-col gap-3 rounded-lg border border-hairline bg-surface-container-low/65 p-2"
    >
      <div className="flex items-center justify-between gap-2 border-b border-hairline pb-2">
        <div className="flex min-w-0 items-center gap-2">
          <Icon name="visibility" size={15} className="shrink-0 text-on-surface-variant" />
          <span className="font-medium text-on-surface" style={{ fontSize: '0.95em' }}>
            {t('typography.previewTitle')}
          </span>
          {isHoverPreview && <Tag tone="add">{t('typography.previewingBadge')}</Tag>}
        </div>
        <span
          style={{ fontFamily: codeStack, fontSize: '0.84em' }}
          className="truncate text-on-surface-variant tabular-nums"
        >
          {fontSizePx}px · auto/deepseek-v4.1-flash
        </span>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 rounded-sm border border-hairline bg-surface-container-lowest px-3 py-2">
        <div className="flex items-center gap-3">
          <span className="font-semibold text-on-surface" style={{ fontSize: '0.95em' }}>
            {t('typography.previewMetricTitle')}
          </span>
          <span
            style={{ fontFamily: codeStack, fontSize: '0.86em' }}
            className="text-on-surface-variant tabular-nums"
          >
            14.3K / 1.0M tokens
          </span>
        </div>
        <div
          style={{ fontFamily: codeStack, fontSize: '0.86em' }}
          className="flex items-center gap-3 text-on-surface-variant tabular-nums"
        >
          <span>KV 94.2%</span>
          <span className="font-medium text-diff-add">$0.0890</span>
        </div>
      </div>

      <p className="leading-relaxed text-on-surface" style={{ fontSize: '1em' }}>
        {t('typography.previewProseBefore')}{' '}
        <span className="tobi-inline-chip">
          <Icon
            name="auto_stories"
            size={13}
            animated={false}
            className="tobi-inline-chip__icon"
          />
          <span className="tobi-inline-chip__label">@skill-creator</span>
        </span>{' '}
        {t('typography.previewProseAfter')}
      </p>

      <ScrollArea
        axis="x"
        variant="compact"
        noEndClearance
        className="rounded-sm border border-hairline bg-surface-container-lowest"
        viewportClassName="px-3 py-2"
      >
        <pre
          style={{ fontFamily: codeStack, fontSize: '0.88em' }}
          className="selectable leading-relaxed text-on-surface tabular-nums"
        >
          {'0O 1lI {} [] () => !== -> >=\nconst hitRate = 0.942; // ' +
            t('typography.previewCodeComment')}
        </pre>
      </ScrollArea>
    </div>
  );
}
