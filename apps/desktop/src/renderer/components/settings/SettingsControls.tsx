/**
 * SettingsControls — renders individual declarative setting rows and their
 * typed input widgets (switch, segmented, radio, select, text, stepper, range,
 * list editor, and role model selector).
 */
import { useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { OPTION_ZH, SETTING_ZH, useI18n } from '../../i18n';
import { ModelSelectorPopover } from '../ModelSelectorPopover';
import { IconButton, RadioGroup, Segmented, Select, Switch, Tag, cx } from '../ui';
import type { SettingDef, SettingValue } from './model';

// ---------------------------------------------------------------------------
// Constants & Pure Helpers
// ---------------------------------------------------------------------------

const ROLE_MODEL_KEYS = new Set([
  'models.default',
  'models.subagent',
  'models.approver',
  'models.title',
]);

function parseRoleModelValue(raw: SettingValue | undefined): { provider: string; model: string } {
  const s = typeof raw === 'string' ? raw.trim() : '';
  if (!s || s === 'Inherit default') return { provider: '', model: '' };
  const sepIdx = s.indexOf(' / ');
  if (sepIdx > 0) {
    return { provider: s.slice(0, sepIdx).trim(), model: s.slice(sepIdx + 3).trim() };
  }
  return { provider: '', model: s };
}

function formatRoleModelValue(key: string, next: { provider: string; model: string }): string {
  const m = next.model.trim();
  if (!m) return key === 'models.default' ? '' : 'Inherit default';
  const p = next.provider.trim();
  return p ? `${p} / ${m}` : m;
}

function labelText(def: SettingDef, locale: string): string {
  return (locale === 'zh' ? SETTING_ZH[def.key]?.label : undefined) ?? def.label;
}

// ---------------------------------------------------------------------------
// Subcomponents
// ---------------------------------------------------------------------------

function Stepper({
  label,
  value,
  min,
  max,
  step,
  unit,
  onChange,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  unit?: string;
  onChange: (v: number) => void;
}) {
  const clamp = (n: number) => Math.min(max, Math.max(min, n));
  return (
    <div className="flex items-center gap-gutter-sm">
      <span className="font-code text-code-md text-on-surface tabular-nums">
        {value}
        {unit ? ` ${unit}` : ''}
      </span>
      <div className="inline-flex items-center divide-x divide-hairline rounded border border-hairline">
        <button
          type="button"
          aria-label={`Decrease ${label}`}
          onClick={() => onChange(clamp(value - step))}
          className="px-gutter-xs py-gutter-2xs font-label text-label-md text-on-surface transition-colors duration-state-change ease-state-change hover:bg-surface-container"
        >
          -
        </button>
        <button
          type="button"
          aria-label={`Increase ${label}`}
          onClick={() => onChange(clamp(value + step))}
          className="px-gutter-xs py-gutter-2xs font-label text-label-md text-on-surface transition-colors duration-state-change ease-state-change hover:bg-surface-container"
        >
          +
        </button>
      </div>
    </div>
  );
}

function ListEditor({
  label,
  values,
  placeholder,
  onChange,
}: {
  label: string;
  values: string[];
  placeholder?: string;
  onChange: (v: string[]) => void;
}) {
  const [draft, setDraft] = useState('');
  const addDraft = () => {
    const clean = draft.trim();
    if (!clean) return;
    onChange([...values, clean]);
    setDraft('');
  };

  return (
    <div className="flex flex-col items-end gap-gutter-2xs">
      {values.map((v, i) => (
        <div key={`${v}-${i}`} className="flex items-center gap-gutter-2xs">
          <span className="font-code text-code-sm text-on-surface">{v}</span>
          <IconButton
            icon="delete"
            label={`Remove ${v}`}
            size={14}
            onClick={() => onChange(values.filter((_, j) => j !== i))}
          />
        </div>
      ))}
      <div className="flex items-center gap-gutter-2xs">
        <input
          type="text"
          aria-label={label}
          value={draft}
          placeholder={placeholder}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') addDraft();
          }}
          className="w-44 rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-2xs font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
        />
        <IconButton icon="add" label={`Add to ${label}`} size={15} onClick={addDraft} />
      </div>
    </div>
  );
}

function SettingControl({
  def,
  client,
  modelPickerRefreshToken = 0,
  ariaLabel,
  value,
  optionsOverride,
  onChange,
}: {
  def: SettingDef;
  client: TobiRpcClient;
  modelPickerRefreshToken?: number;
  ariaLabel?: string;
  value: SettingValue | undefined;
  optionsOverride?: string[];
  onChange: (next: SettingValue) => void;
}) {
  const { locale } = useI18n();
  const displayOption = (o: string) => (locale === 'zh' ? (OPTION_ZH[o] ?? o) : o);

  if (ROLE_MODEL_KEYS.has(def.key)) {
    const parsed = parseRoleModelValue(value);
    const isThreadTitle = def.key === 'models.title';
    return (
      <ModelSelectorPopover
        client={client}
        provider={parsed.provider}
        model={parsed.model}
        allowDefault={def.key !== 'models.default'}
        align="right"
        variant="pill"
        showClearButton={false}
        defaultLabel={
          isThreadTitle
            ? locale === 'zh'
              ? '跟随当前会话模型'
              : 'Follow current thread model'
            : locale === 'zh'
              ? '跟随默认主模型'
              : 'Inherit default'
        }
        defaultHint={
          isThreadTitle
            ? locale === 'zh'
              ? '未指定时使用当前会话的模型生成标题'
              : 'Use the current thread model when unset'
            : locale === 'zh'
              ? '使用上方设置的默认主模型'
              : 'Use the default model configured above'
        }
        refreshToken={modelPickerRefreshToken}
        ariaLabel={ariaLabel ?? def.label}
        onChange={(next) => onChange(formatRoleModelValue(def.key, next))}
      />
    );
  }

  const c = def.control;
  switch (c.type) {
    case 'switch':
      return <Switch checked={Boolean(value)} onChange={onChange} label={def.label} />;
    case 'segmented':
      return (
        <Segmented<string>
          label={def.label}
          value={String(value ?? c.options[0])}
          onChange={onChange}
          options={c.options.map((o) => ({ value: o, label: displayOption(o) }))}
        />
      );
    case 'radio':
      return (
        <RadioGroup<string>
          label={ariaLabel ?? labelText(def, locale)}
          value={String(value ?? c.options[0])}
          onChange={onChange}
          options={c.options.map((o) => ({
            value: o,
            label: displayOption(o),
            description: locale === 'zh' ? c.descriptions?.[o]?.zh : c.descriptions?.[o]?.en,
          }))}
        />
      );
    case 'select': {
      const opts = optionsOverride ?? c.options;
      return (
        <Select<string>
          label={ariaLabel ?? labelText(def, locale)}
          value={String(value ?? opts[0] ?? '')}
          options={opts.map((o) => ({ value: o, label: displayOption(o) }))}
          emptyText={locale === 'zh' ? '请先配置模型供应商' : 'No models configured'}
          searchPlaceholder={locale === 'zh' ? '搜索选项…' : 'Search options…'}
          onChange={onChange}
        />
      );
    }
    case 'text':
      return (
        <input
          type="text"
          aria-label={def.label}
          value={String(value ?? '')}
          placeholder={c.placeholder}
          onChange={(e) => onChange(e.target.value)}
          className={cx(
            'w-48 rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-2xs text-on-surface',
            'focus:border-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-primary',
            c.mono ? 'font-code text-code-sm' : 'font-body text-body-sm',
          )}
        />
      );
    case 'number':
      return (
        <Stepper
          label={def.label}
          value={Number(value ?? c.min)}
          min={c.min}
          max={c.max}
          step={c.step ?? 1}
          unit={c.unit}
          onChange={onChange}
        />
      );
    case 'range':
      return (
        <div className="flex items-center gap-gutter-sm">
          <input
            type="range"
            aria-label={def.label}
            min={c.min}
            max={c.max}
            step={c.step ?? 1}
            value={Number(value ?? c.min)}
            onChange={(e) => onChange(Number(e.target.value))}
            className="w-28 accent-primary"
          />
          <span className="font-code text-code-md text-on-surface tabular-nums">
            {Number(value ?? c.min)}
            {c.unit ?? ''}
          </span>
          <span className="font-body text-body-sm text-on-surface-variant tabular-nums">
            ({c.min}–{c.max})
          </span>
        </div>
      );
    case 'list':
      return (
        <ListEditor
          label={def.label}
          values={Array.isArray(value) ? (value as string[]) : []}
          placeholder={c.placeholder}
          onChange={onChange}
        />
      );
    default:
      return null;
  }
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders a single labeled setting row with optional scope/restart badge and control. */
export function SettingRow({
  def,
  client,
  modelPickerRefreshToken = 0,
  value,
  optionsOverride,
  onChange,
}: {
  def: SettingDef;
  client: TobiRpcClient;
  modelPickerRefreshToken?: number;
  value: SettingValue | undefined;
  optionsOverride?: string[];
  onChange: (next: SettingValue) => void;
}) {
  const { locale, t } = useI18n();
  const zhMeta = locale === 'zh' ? SETTING_ZH[def.key] : undefined;
  const label = zhMeta?.label ?? def.label;
  const hint = zhMeta?.hint ?? def.hint;
  const tag =
    def.applies === 'newThread'
      ? t('settings.tagNewThread')
      : def.applies === 'restart'
        ? t('settings.tagRestart')
        : undefined;

  const isStacked = def.control.type === 'radio';

  return (
    <div
      className={cx(
        'flex py-inset-sm',
        isStacked ? 'flex-col gap-rel-sibling' : 'items-center justify-between gap-rel-group',
      )}
    >
      <div className="flex min-w-0 flex-col gap-rel-tight">
        <div className="flex items-center gap-rel-related">
          <span className="font-body text-body-md text-on-surface">{label}</span>
          {tag && <Tag>{tag}</Tag>}
        </div>
        {hint && <span className="font-body text-body-sm text-on-surface-variant">{hint}</span>}
      </div>

      <div className={isStacked ? undefined : 'flex shrink-0 items-center gap-rel-sibling'}>
        <SettingControl
          def={def}
          client={client}
          modelPickerRefreshToken={modelPickerRefreshToken}
          ariaLabel={label}
          value={value}
          optionsOverride={optionsOverride}
          onChange={onChange}
        />
      </div>
    </div>
  );
}
