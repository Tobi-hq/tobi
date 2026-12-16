/**
 * Renderer i18n — component-scoped YAML translations compiled at build time.
 *
 * Components call `t('some.key')`, backed by `locales/en/*.yaml` and
 * `locales/zh/*.yaml`. Build-time verification (`scripts/check-i18n.mjs`)
 * generates `generated/keys.d.ts` and enforces 100% EN/ZH key and `{var}`
 * placeholder parity without bundling YAML parsers or touching `node:fs`.
 */
import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import type { MsgKey } from './generated/keys';
import settingsZhRaw from './locales/settings_zh.yaml';

export type { MsgKey };
export type Locale = 'en' | 'zh';
export type SettingZhEntry = { label: string; hint?: string; section?: string };
export type Vars = Record<string, string | number>;

export interface I18n {
  locale: Locale;
  setLocale: (locale: Locale) => void;
  t: (key: MsgKey, vars?: Vars) => string;
}

const STORAGE_KEY = 'tobi.desktop.locale';

const settingsZhMeta = settingsZhRaw as {
  settings: Record<string, SettingZhEntry>;
  options: Record<string, string>;
};

export const SETTING_ZH: Record<string, SettingZhEntry> = settingsZhMeta.settings;
export const OPTION_ZH: Record<string, string> = settingsZhMeta.options;

const enModules = import.meta.glob<Record<string, string>>('./locales/en/*.yaml', {
  eager: true,
  import: 'default',
});
const zhModules = import.meta.glob<Record<string, string>>('./locales/zh/*.yaml', {
  eager: true,
  import: 'default',
});

function mergeCatalog(modules: Record<string, Record<string, string>>): Record<MsgKey, string> {
  const out: Record<string, string> = {};
  for (const mod of Object.values(modules)) {
    Object.assign(out, mod);
  }
  return out as Record<MsgKey, string>;
}

const en: Record<MsgKey, string> = mergeCatalog(enModules);
const zh: Record<MsgKey, string> = mergeCatalog(zhModules);
const DICTS: Record<Locale, Record<MsgKey, string>> = { en, zh };

const I18nContext = createContext<I18n | null>(null);

function readStoredLocale(): Locale {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (stored === 'en' || stored === 'zh') return stored;
  } catch {
    /* storage unavailable — fall through to default */
  }
  return 'en';
}

/** Resolve UI locale from a user setting label or `navigator.language`. */
export function resolveLocaleFromSetting(v: unknown): Locale {
  if (v === '简体中文') return 'zh';
  if (v === 'English') return 'en';
  if (typeof navigator !== 'undefined' && navigator.language?.toLowerCase().startsWith('zh')) {
    return 'zh';
  }
  return 'en';
}

/** Look up a translation key in a specific locale without React context. */
export function tForLocale(targetLocale: Locale, key: MsgKey): string {
  return DICTS[targetLocale][key] ?? en[key] ?? key;
}

/** Provide localized translation lookup and persisted locale switching. */
export function I18nProvider({ children }: { children: ReactNode }) {
  const [locale, setLocaleState] = useState<Locale>(readStoredLocale);

  const setLocale = useCallback((next: Locale) => {
    setLocaleState(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
    } catch {
      /* non-fatal */
    }
  }, []);

  const t = useCallback(
    (key: MsgKey, vars?: Vars) => {
      const raw = DICTS[locale][key] ?? en[key] ?? key;
      if (!vars) return raw;
      return raw.replace(/\{(\w+)\}/g, (match, name: string) =>
        name in vars ? String(vars[name]) : match,
      );
    },
    [locale],
  );

  const value = useMemo<I18n>(() => ({ locale, setLocale, t }), [locale, setLocale, t]);

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

/** Read the active `I18n` context (`locale`, `setLocale`, `t`). */
export function useI18n(): I18n {
  const ctx = useContext(I18nContext);
  if (!ctx) throw new Error('useI18n() must be used inside <I18nProvider>');
  return ctx;
}
