/**
 * TypographySection — interactive open-source font preset switcher (SIL OFL 1.1)
 * with custom code font override and a real-time Tobi UI preview card.
 */
import { useEffect, useState } from 'react';
import {
  CODE_FONT_PRESETS,
  DEFAULT_CODE_FONT_ID,
  DEFAULT_UI_FONT_ID,
  UI_FONT_PRESETS,
  isCodeFontPreset,
  isUiFontPreset,
  resolveCodeFontStack,
  resolveUiFontStack,
} from '../../state/fonts';
import { useI18n, type MsgKey } from '../../i18n';
import { Icon, Tag, cx } from '../ui';
import { TypographyPreviewCard } from './TypographyPreviewCard';
import { useFontPreviewIntent } from './useFontPreviewIntent';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface TypographySectionProps {
  uiFontValue: string;
  codeFontValue: string;
  fontSize: number;
  onUiFontChange: (next: string) => void;
  onCodeFontChange: (next: string) => void;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Font preset picker and live specimen preview for Settings › General. */
export function TypographySection({
  uiFontValue,
  codeFontValue,
  fontSize,
  onUiFontChange,
  onCodeFontChange,
}: TypographySectionProps) {
  const { t } = useI18n();
  const uiHover = useFontPreviewIntent();
  const codeHover = useFontPreviewIntent();

  const normalizedUi = uiFontValue.trim().toLowerCase();
  const activeUiId = isUiFontPreset(normalizedUi)
    ? normalizedUi
    : normalizedUi === ''
      ? DEFAULT_UI_FONT_ID
      : null;

  const trimmedCode = codeFontValue.trim();
  const lowerCode = trimmedCode.toLowerCase();
  const activeCodeId = isCodeFontPreset(lowerCode)
    ? lowerCode
    : trimmedCode === ''
      ? DEFAULT_CODE_FONT_ID
      : null;

  const [customCodeInput, setCustomCodeInput] = useState(
    activeCodeId === null ? trimmedCode : '',
  );

  useEffect(() => {
    setCustomCodeInput(activeCodeId === null ? trimmedCode : '');
  }, [activeCodeId, trimmedCode]);

  const previewUiStack = resolveUiFontStack(uiHover.previewId ?? uiFontValue);
  const previewCodeStack = resolveCodeFontStack(codeHover.previewId ?? codeFontValue);
  const clampedSize =
    Number.isFinite(fontSize) && fontSize >= 12 && fontSize <= 18 ? fontSize : 14;

  const applyCustomCode = () => {
    const clean = customCodeInput.trim();
    onCodeFontChange(clean || DEFAULT_CODE_FONT_ID);
  };

  return (
    <section className="flex flex-col gap-gutter-sm">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div className="flex flex-col gap-1">
          <h2 className="font-label text-label-md text-on-surface-variant">
            {t('typography.sectionTitle')}
          </h2>
          <p className="font-body text-body-sm text-on-surface-variant">
            {t('typography.sectionDesc')}
          </p>
        </div>
        {(activeUiId !== DEFAULT_UI_FONT_ID || activeCodeId !== DEFAULT_CODE_FONT_ID) && (
          <button
            type="button"
            onClick={() => {
              onUiFontChange(DEFAULT_UI_FONT_ID);
              onCodeFontChange(DEFAULT_CODE_FONT_ID);
            }}
            className="inline-flex items-center gap-1 rounded-md border border-hairline bg-surface-container-lowest px-2 py-1 font-label text-label-sm text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
          >
            <Icon name="restart_alt" size={14} />
            <span>{t('typography.resetDefault')}</span>
          </button>
        )}
      </div>

      <div className="flex flex-col gap-4 rounded-xl border border-hairline bg-surface-container-lowest p-4">
        <div className="flex flex-col gap-2">
          <div className="flex items-center justify-between gap-2">
            <span className="font-label text-label-md text-on-surface">
              {t('typography.uiFontLabel')}
            </span>
            <span className="font-body text-body-sm text-on-surface-variant">
              {t('typography.hoverHint')}
            </span>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {UI_FONT_PRESETS.map((preset) => {
              const selected = activeUiId === preset.id;
              return (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => onUiFontChange(preset.id)}
                  onMouseEnter={(e) => uiHover.onEnter(preset.id, e.clientX, e.clientY)}
                  onMouseMove={(e) => uiHover.onMove(preset.id, e.clientX, e.clientY)}
                  onMouseLeave={uiHover.onLeave}
                  onFocus={() => uiHover.onFocus(preset.id)}
                  onBlur={uiHover.onLeave}
                  className={cx(
                    'flex flex-col items-start gap-1 rounded-md border px-3 py-2 text-left transition-colors duration-state-change ease-state-change',
                    selected
                      ? 'border-outline bg-surface-container'
                      : 'border-hairline bg-surface-container-low/50 hover:bg-surface-container',
                  )}
                >
                  <div className="flex w-full items-center justify-between gap-2">
                    <span
                      style={{ fontFamily: preset.stack }}
                      className="truncate text-[13.5px] font-medium text-on-surface"
                    >
                      {t(preset.labelKey as MsgKey)}
                    </span>
                    <div className="flex shrink-0 items-center gap-1">
                      {preset.isDefault && <Tag tone="add">{t('typography.recommended')}</Tag>}
                      <Tag>{preset.license}</Tag>
                      {selected && <Icon name="check" size={14} className="text-on-surface" />}
                    </div>
                  </div>
                  <span
                    style={{ fontFamily: preset.stack }}
                    className="w-full truncate text-[12px] text-on-surface-variant"
                  >
                    {t(preset.descKey as MsgKey)}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        <div className="flex flex-col gap-2 border-t border-hairline pt-3">
          <span className="font-label text-label-md text-on-surface">
            {t('typography.codeFontLabel')}
          </span>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {CODE_FONT_PRESETS.map((preset) => {
              const selected = activeCodeId === preset.id;
              return (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => onCodeFontChange(preset.id)}
                  onMouseEnter={(e) => codeHover.onEnter(preset.id, e.clientX, e.clientY)}
                  onMouseMove={(e) => codeHover.onMove(preset.id, e.clientX, e.clientY)}
                  onMouseLeave={codeHover.onLeave}
                  onFocus={() => codeHover.onFocus(preset.id)}
                  onBlur={codeHover.onLeave}
                  className={cx(
                    'flex flex-col items-start gap-1 rounded-md border px-3 py-2 text-left transition-colors duration-state-change ease-state-change',
                    selected
                      ? 'border-outline bg-surface-container'
                      : 'border-hairline bg-surface-container-low/50 hover:bg-surface-container',
                  )}
                >
                  <div className="flex w-full items-center justify-between gap-2">
                    <span className="truncate font-label text-label-md text-on-surface">
                      {t(preset.labelKey as MsgKey)}
                    </span>
                    <div className="flex shrink-0 items-center gap-1">
                      {preset.isDefault && <Tag tone="add">{t('typography.recommended')}</Tag>}
                      <Tag>{preset.license}</Tag>
                      {selected && <Icon name="check" size={14} className="text-on-surface" />}
                    </div>
                  </div>
                  <div className="flex w-full items-center justify-between gap-2">
                    <span className="truncate font-body text-body-sm text-on-surface-variant">
                      {t(preset.descKey as MsgKey)}
                    </span>
                    <span
                      style={{ fontFamily: preset.stack }}
                      className="shrink-0 text-[12px] text-on-surface tabular-nums"
                    >
                      0O 1lI =&gt; !==
                    </span>
                  </div>
                </button>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center gap-2 pt-1">
            <label className="shrink-0 font-label text-label-sm text-on-surface-variant">
              {t('typography.customCodeLabel')}
            </label>
            <input
              type="text"
              value={customCodeInput}
              onChange={(e) => setCustomCodeInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  applyCustomCode();
                }
              }}
              placeholder={t('typography.customCodePlaceholder')}
              aria-label={t('typography.customCodeLabel')}
              style={{ fontFamily: previewCodeStack }}
              className="h-7 min-w-[200px] flex-1 rounded-md border border-hairline bg-surface-container-low px-2 text-[12px] text-on-surface placeholder:text-on-surface-variant focus:border-outline focus:outline-none"
            />
            <button
              type="button"
              onClick={applyCustomCode}
              className="h-7 rounded-md border border-hairline bg-surface-container-low px-2 font-label text-label-sm text-on-surface transition-colors hover:bg-surface-container"
            >
              {t('typography.applyCustom')}
            </button>
          </div>
        </div>

        <TypographyPreviewCard
          uiStack={previewUiStack}
          codeStack={previewCodeStack}
          fontSizePx={clampedSize}
          isHoverPreview={Boolean(uiHover.previewId || codeHover.previewId)}
        />
      </div>
    </section>
  );
}
