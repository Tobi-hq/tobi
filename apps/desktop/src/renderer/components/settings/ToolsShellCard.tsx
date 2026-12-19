/**
 * ToolsShellCard — TOML-backed Settings card managing `[shell].preferred`,
 * `[tools]` (`read_max_lines`, `shell_timeout_s`, `require_read_before_edit`),
 * and `[tools.search]` (`extra_skip_dirs`, `max_matches`).
 */
import { useCallback, useEffect, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n, type MsgKey } from '../../i18n';
import { Select, Switch, Tag, getHostPlatform, useFeedback } from '../ui';
import type { SettingsScope } from './model';
import {
  asFiniteNumber,
  asStringList,
  isPlainRecord,
  mergeAndSaveTomlSection,
  readTomlSection,
} from './tomlConfigHelpers';
import { PatternListEditor, TomlNumberField } from './TomlFieldControls';

// ---------------------------------------------------------------------------
// Types & Constants
// ---------------------------------------------------------------------------

export interface ToolsShellCardProps {
  client: TobiRpcClient;
  scope: SettingsScope;
  onNotice: (msg: string | null) => void;
}

const WINDOWS_BACKEND_SHELL_OPTIONS = [
  { value: '', labelKey: 'settings.toolsCard.shellAuto' as const },
  { value: 'bash', labelRaw: 'Git Bash (bash)' },
  { value: 'pwsh', labelRaw: 'PowerShell 7 (pwsh)' },
  { value: 'wsl', labelRaw: 'WSL2 (wsl)' },
];

const POSIX_BACKEND_SHELL_OPTIONS = [
  { value: '', labelKey: 'settings.toolsCard.shellAuto' as const },
  { value: 'zsh', labelRaw: 'zsh' },
  { value: 'bash', labelRaw: 'bash' },
  { value: 'fish', labelRaw: 'fish' },
];

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Settings card for `[shell].preferred`, `[tools]`, and `[tools.search]`. */
export function ToolsShellCard({ client, scope, onNotice }: ToolsShellCardProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const [shellPreferred, setShellPreferred] = useState<string>('');
  const [readMaxLines, setReadMaxLines] = useState<number | undefined>(undefined);
  const [shellTimeoutS, setShellTimeoutS] = useState<number | undefined>(undefined);
  const [requireReadBeforeEdit, setRequireReadBeforeEdit] = useState(false);
  const [allowPluginManagement, setAllowPluginManagement] = useState(true);
  const [allowContextManagement, setAllowContextManagement] = useState(true);
  const [extraSkipDirs, setExtraSkipDirs] = useState<string[]>([]);
  const [maxMatches, setMaxMatches] = useState<number | undefined>(undefined);

  useEffect(() => {
    let active = true;
    void (async () => {
      const [shellCfg, toolsCfg] = await Promise.all([
        readTomlSection(client, 'shell', scope),
        readTomlSection(client, 'tools', scope),
      ]);
      if (!active) return;

      setShellPreferred(
        typeof shellCfg.preferred === 'string' ? shellCfg.preferred.trim() : '',
      );
      setReadMaxLines(asFiniteNumber(toolsCfg.read_max_lines));
      setShellTimeoutS(asFiniteNumber(toolsCfg.shell_timeout_s));
      setRequireReadBeforeEdit(Boolean(toolsCfg.require_read_before_edit));
      setAllowPluginManagement(
        typeof toolsCfg.allow_plugin_management === 'boolean'
          ? toolsCfg.allow_plugin_management
          : true,
      );
      setAllowContextManagement(
        typeof toolsCfg.allow_context_management === 'boolean'
          ? toolsCfg.allow_context_management
          : true,
      );

      const searchTbl = isPlainRecord(toolsCfg.search) ? toolsCfg.search : {};
      setExtraSkipDirs(asStringList(searchTbl.extra_skip_dirs));
      setMaxMatches(asFiniteNumber(searchTbl.max_matches));
    })();
    return () => {
      active = false;
    };
  }, [client, scope]);

  const saveSection = useCallback(
    async (sectionKey: 'shell' | 'tools', patch: Record<string, unknown>) => {
      const res = await mergeAndSaveTomlSection(client, sectionKey, patch, scope);
      if (!res.ok) {
        onNotice(t('settings.savedLocallyRejected', { error: res.error ?? 'unknown error' }));
        return;
      }
      if (res.requiresNewThread) {
        onNotice(t('settings.appliesNewThread' as MsgKey));
      } else {
        toast(t('common.saved'), { tone: 'success' });
      }
    },
    [client, onNotice, scope, t, toast],
  );

  const backendShellOptions =
    getHostPlatform() === 'win32'
      ? WINDOWS_BACKEND_SHELL_OPTIONS
      : POSIX_BACKEND_SHELL_OPTIONS;
  const shellSelectOptions = [
    ...backendShellOptions.map((opt) => ({
      value: opt.value,
      label: opt.labelKey ? t(opt.labelKey as MsgKey) : opt.labelRaw!,
    })),
    ...(shellPreferred && !backendShellOptions.some((o) => o.value === shellPreferred)
      ? [{ value: shellPreferred, label: shellPreferred }]
      : []),
  ];

  return (
    <section className="flex flex-col gap-gutter-xs">
      <div className="flex items-center gap-gutter-xs">
        <h2 className="font-label text-label-md text-on-surface-variant">
          {t('settings.toolsCard.title' as MsgKey)}
        </h2>
        <Tag>{t('settings.tagNewThread')}</Tag>
      </div>

      <div className="flex flex-col divide-y divide-hairline rounded-xl border border-hairline bg-surface-container-lowest px-gutter-md py-gutter-xs">
        <div className="flex flex-wrap items-center justify-between gap-rel-group py-inset-sm">
          <div className="flex min-w-0 flex-col gap-rel-tight">
            <span className="font-body text-body-md text-on-surface">
              {t('settings.toolsCard.shellPreferred' as MsgKey)}
            </span>
            <span className="font-body text-body-sm text-on-surface-variant">
              {t('settings.toolsCard.shellPreferredHint' as MsgKey)}
            </span>
          </div>
          <Select<string>
            label={t('settings.toolsCard.shellPreferred' as MsgKey)}
            value={shellPreferred}
            onChange={(next) => {
              setShellPreferred(next);
              void saveSection('shell', { preferred: next || null });
            }}
            align="right"
            buttonClassName="min-w-[200px]"
            options={shellSelectOptions}
          />
        </div>

        <TomlNumberField
          label={t('settings.toolsCard.readMaxLines' as MsgKey)}
          value={readMaxLines}
          placeholder="400"
          min={20}
          step={50}
          onCommit={(next) => {
            setReadMaxLines(next);
            void saveSection('tools', { read_max_lines: Math.max(1, Math.round(next)) });
          }}
        />

        <TomlNumberField
          label={t('settings.toolsCard.shellTimeout' as MsgKey)}
          value={shellTimeoutS}
          placeholder="60"
          min={5}
          step={10}
          onCommit={(next) => {
            setShellTimeoutS(next);
            void saveSection('tools', { shell_timeout_s: Math.max(1, next) });
          }}
        />

        <div className="flex items-center justify-between gap-rel-group py-inset-sm">
          <div className="flex min-w-0 flex-col gap-rel-tight">
            <span className="font-body text-body-md text-on-surface">
              {t('settings.toolsCard.requireReadBeforeEdit' as MsgKey)}
            </span>
            <span className="font-body text-body-sm text-on-surface-variant">
              {t('settings.toolsCard.requireReadBeforeEditHint' as MsgKey)}
            </span>
          </div>
          <Switch
            checked={requireReadBeforeEdit}
            label={t('settings.toolsCard.requireReadBeforeEdit' as MsgKey)}
            onChange={(next) => {
              setRequireReadBeforeEdit(next);
              void saveSection('tools', { require_read_before_edit: next });
            }}
          />
        </div>

        <div className="flex items-center justify-between gap-rel-group py-inset-sm">
          <div className="flex min-w-0 flex-col gap-rel-tight">
            <span className="font-body text-body-md text-on-surface">
              {t('settings.toolsCard.allowPluginManagement' as MsgKey)}
            </span>
            <span className="font-body text-body-sm text-on-surface-variant">
              {t('settings.toolsCard.allowPluginManagementHint' as MsgKey)}
            </span>
          </div>
          <Switch
            checked={allowPluginManagement}
            label={t('settings.toolsCard.allowPluginManagement' as MsgKey)}
            onChange={(next) => {
              setAllowPluginManagement(next);
              void saveSection('tools', { allow_plugin_management: next });
            }}
          />
        </div>

        <div className="flex items-center justify-between gap-rel-group py-inset-sm">
          <div className="flex min-w-0 flex-col gap-rel-tight">
            <span className="font-body text-body-md text-on-surface">
              {t('settings.toolsCard.allowContextManagement' as MsgKey)}
            </span>
            <span className="font-body text-body-sm text-on-surface-variant">
              {t('settings.toolsCard.allowContextManagementHint' as MsgKey)}
            </span>
          </div>
          <Switch
            checked={allowContextManagement}
            label={t('settings.toolsCard.allowContextManagement' as MsgKey)}
            onChange={(next) => {
              setAllowContextManagement(next);
              void saveSection('tools', { allow_context_management: next });
            }}
          />
        </div>

        <div className="flex flex-col gap-gutter-xs py-gutter-sm">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('settings.toolsCard.searchTitle' as MsgKey)}
          </span>
          <PatternListEditor
            label={t('settings.toolsCard.extraSkipDirs' as MsgKey)}
            hint={t('settings.toolsCard.extraSkipDirsHint' as MsgKey)}
            items={extraSkipDirs}
            placeholder=".cache, target"
            addLabel={t('settings.tomlCommon.add' as MsgKey)}
            emptyLabel={t('settings.tomlCommon.empty' as MsgKey)}
            onChange={(next) => {
              setExtraSkipDirs(next);
              void saveSection('tools', { search: { extra_skip_dirs: next } });
            }}
          />
          <TomlNumberField
            label={t('settings.toolsCard.maxMatches' as MsgKey)}
            value={maxMatches}
            placeholder="500"
            min={10}
            step={50}
            onCommit={(next) => {
              setMaxMatches(next);
              void saveSection('tools', {
                search: { max_matches: Math.max(1, Math.round(next)) },
              });
            }}
          />
        </div>
      </div>
    </section>
  );
}
