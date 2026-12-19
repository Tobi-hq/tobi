/**
 * SettingsCategoryContent — renders the grouped declarative rows and
 * category-specific specialized sections for the active Settings category.
 */
import type { TobiRpcClient, TransportStatus } from '../../../rpc/client';
import type {
  InstalledPluginInfo,
  PluginThemeDefinition,
  PluginUiViewDescriptor,
  SlotConflict,
  ThreadSummary,
} from '../../../rpc/protocol';
import { SETTING_ZH, useI18n } from '../../i18n';
import { applyPluginThemeById } from '../../state/theme';
import { ProviderManager } from '../ProviderManager';
import { PluginSlotHost } from '../plugins/PluginSlotHost';
import { useFeedback } from '../ui';
import { AgentCompactionCard } from './AgentCompactionCard';
import { ArchivedThreadsSection } from './ArchivedThreadsSection';
import { AutomationsSettingsSection } from './AutomationsSettingsSection';
import { CliPathCard } from './CliPathCard';
import { CreditsSection } from './CreditsSection';
import { MemoryManagerCard } from './MemoryManagerCard';
import { NetworkResilienceCard } from './NetworkResilienceCard';
import { PermissionsSandboxCard } from './PermissionsSandboxCard';
import { AdvancedSection, KeybindingsSection } from './SettingsAdvancedSections';
import { SettingRow } from './SettingsControls';
import { AutoApprovalRulesRow } from './SettingsHeaderControls';
import {
  ExtensionsSettingsSection,
  PluginThemeSelectorSection,
  ServerRuntimeSection,
} from './SettingsSections';
import { ToolsShellCard } from './ToolsShellCard';
import { TypographySection } from './TypographySection';
import {
  DEFAULT_VALUES,
  SETTINGS,
  pushSetting,
  type SettingDef,
  type SettingValue,
  type SettingsCategory,
  type SettingsScope,
} from './model';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface SettingsCategoryContentProps {
  client: TobiRpcClient;
  category: SettingsCategory;
  scope: SettingsScope;
  values: Record<string, SettingValue>;
  grouped: [string, SettingDef[]][];
  modelPickerRefreshToken: number;
  providerRefreshToken: number;
  pluginThemes: PluginThemeDefinition[];
  onRefreshThemes?: () => Promise<void>;
  selectedThemeId: string;
  installedPlugins: InstalledPluginInfo[];
  slotEntries: PluginUiViewDescriptor[];
  settingsSectionEntries: PluginUiViewDescriptor[];
  slotConflicts: SlotConflict[];
  transportStatus?: TransportStatus;
  restartingServer: boolean;
  doctor: Record<string, unknown> | null;
  doctorBusy: boolean;
  archivedThreads: ThreadSummary[];
  workspaceFolders?: string[];
  resolveSettingOptions: (def: SettingDef) => string[];
  onSetValue: (def: SettingDef, next: SettingValue) => void;
  onSelectThemeId: (themeId: string) => void;
  onThemeChange: (next: 'system' | 'light' | 'dark') => void;
  onThemeApplied?: () => void;
  onNotice: (msg: string | null) => void;
  onProvidersChanged: () => void;
  initialProviderName?: string | null;
  onOpenProviderPlugins?: () => void;
  onOpenPluginDetail?: (pluginId: string) => void;
  onReloadPlugins: () => Promise<void>;
  onRestartServer?: () => void;
  onRunDoctor: () => void;
  onExportDiagnostics: () => void;
  onResetSettings: () => void;
  onOpenArchivedThread?: (threadId: string) => void;
  onUnarchiveThread?: (threadId: string) => void;
  onDeleteThread?: (threadId: string) => void;
  onRestoreAllArchived?: () => void;
  onDeleteAllArchived?: (threadIds: string[]) => void;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders the body sections for the currently selected Settings category. */
export function SettingsCategoryContent({
  client,
  category,
  scope,
  values,
  grouped,
  modelPickerRefreshToken,
  providerRefreshToken,
  pluginThemes,
  onRefreshThemes,
  selectedThemeId,
  installedPlugins,
  slotEntries,
  settingsSectionEntries,
  slotConflicts,
  transportStatus,
  restartingServer,
  doctor,
  doctorBusy,
  archivedThreads,
  workspaceFolders,
  resolveSettingOptions,
  onSetValue,
  onSelectThemeId,
  onThemeChange,
  onThemeApplied,
  onNotice,
  onProvidersChanged,
  initialProviderName = null,
  onOpenProviderPlugins,
  onOpenPluginDetail,
  onReloadPlugins,
  onRestartServer,
  onRunDoctor,
  onExportDiagnostics,
  onResetSettings,
  onOpenArchivedThread,
  onUnarchiveThread,
  onDeleteThread,
  onRestoreAllArchived,
  onDeleteAllArchived,
}: SettingsCategoryContentProps) {
  const { locale, t } = useI18n();
  const { toast } = useFeedback();

  const appearancePlugins = settingsSectionEntries.filter(
    (e) => e.settings_group === 'appearance' || e.settings_group === 'sandbox',
  );

  return (
    <>
      {category === 'shell' && <CliPathCard />}

      {category === 'automations' && (
        <AutomationsSettingsSection client={client} onNotice={onNotice} />
      )}

      {grouped.map(([section, defs]) => {
        const zhKey = defs.find((d) => SETTING_ZH[d.key]?.section)?.key;
        const secTitle =
          locale === 'zh' && zhKey ? (SETTING_ZH[zhKey]?.section ?? section) : section;
        return (
          <section key={section} className="flex flex-col gap-gutter-xs">
            <h2 className="font-label text-label-md text-on-surface-variant">{secTitle}</h2>
            <div className="divide-y divide-hairline border-t border-hairline">
              {defs.map((def) => (
                <SettingRow
                  key={def.key}
                  def={def}
                  client={client}
                  modelPickerRefreshToken={modelPickerRefreshToken}
                  value={values[def.key]}
                  optionsOverride={
                    def.control.type === 'select' ? resolveSettingOptions(def) : undefined
                  }
                  onChange={(v) => onSetValue(def, v)}
                />
              ))}
              {category === 'general' && section === 'Startup & Security' && (
                <AutoApprovalRulesRow client={client} />
              )}
            </div>
          </section>
        );
      })}

      {category === 'general' && (
        <>
          <PermissionsSandboxCard client={client} scope={scope} onNotice={onNotice} />
          <TypographySection
            uiFontValue={String(
              values['ui.font_family'] ?? DEFAULT_VALUES['ui.font_family'] ?? 'inter',
            )}
            codeFontValue={String(
              values['ui.code_font'] ?? DEFAULT_VALUES['ui.code_font'] ?? 'jetbrains-mono',
            )}
            fontSize={Number(values['ui.font_size'] ?? DEFAULT_VALUES['ui.font_size'] ?? 14)}
            onUiFontChange={(next) => {
              const def = SETTINGS.find((s) => s.key === 'ui.font_family');
              if (def) onSetValue(def, next);
            }}
            onCodeFontChange={(next) => {
              const def = SETTINGS.find((s) => s.key === 'ui.code_font');
              if (def) onSetValue(def, next);
            }}
          />
          <PluginThemeSelectorSection
            themes={pluginThemes}
            selectedThemeId={selectedThemeId}
            onSelectTheme={(themeId) => {
              onSelectThemeId(themeId);
              void applyPluginThemeById(client, themeId || null, onThemeChange)
                .then(() => {
                  onThemeApplied?.();
                  return pushSetting(client, 'ui.theme_id', themeId, scope);
                })
                .then(() => {
                  toast(
                    themeId
                      ? t('settings.themeApplied', { id: themeId })
                      : t('settings.themeRestored'),
                    { tone: 'success' },
                  );
                })
                .catch((e) => {
                  onNotice(
                    t('settings.themeFailed', {
                      error: e instanceof Error ? e.message : String(e),
                    }),
                  );
                });
            }}
            onDeleteTheme={async (theme) => {
              try {
                const res = await client.call('theme.delete', { theme_id: theme.id });
                await onRefreshThemes?.();
                if (selectedThemeId === theme.id || res.was_active) {
                  const fallbackMode = res.fallback_appearance === 'light' ? 'light' : 'dark';
                  onSelectThemeId('');
                  await applyPluginThemeById(client, fallbackMode, onThemeChange);
                  onThemeApplied?.();
                  await pushSetting(client, 'ui.theme_id', '', scope);
                }
                toast(t('settings.themeDeleted', { name: theme.name }), { tone: 'success' });
              } catch (e) {
                onNotice(
                  t('settings.themeDeleteFailed', {
                    error: e instanceof Error ? e.message : String(e),
                  }),
                );
              }
            }}
          />
          {appearancePlugins.length > 0 && (
            <section className="flex flex-col gap-gutter-xs">
              <h2 className="font-label text-label-md text-on-surface-variant">
                {t('settings.extAppearanceSandbox')}
              </h2>
              <PluginSlotHost
                client={client}
                entries={appearancePlugins}
                conflicts={slotConflicts}
                slot="settings.section"
                mode="list"
              />
            </section>
          )}
        </>
      )}

      {category === 'context' && (
        <>
          <MemoryManagerCard
            client={client}
            workspaceFolders={workspaceFolders}
            onNotice={onNotice}
          />
          <AgentCompactionCard client={client} scope={scope} onNotice={onNotice} />
        </>
      )}

      {category === 'shell' && (
        <ToolsShellCard client={client} scope={scope} onNotice={onNotice} />
      )}

      {category === 'models' && (
        <section className="flex flex-col gap-gutter-xs">
          <h2 className="font-label text-label-md text-on-surface-variant">
            {t('providers.sectionTitle')}
          </h2>
          <ProviderManager
            client={client}
            refreshToken={providerRefreshToken}
            initialProviderName={initialProviderName}
            onProvidersChanged={onProvidersChanged}
            onOpenProviderPlugins={onOpenProviderPlugins}
            onOpenPluginDetail={onOpenPluginDetail}
            heightClass="md:h-[640px]"
          />
        </section>
      )}

      {category === 'server' && (
        <ServerRuntimeSection
          transportStatus={transportStatus}
          restarting={restartingServer}
          onRestart={onRestartServer}
        />
      )}

      {category === 'keyboard' && <KeybindingsSection client={client} />}

      {category === 'extensions' && (
        <ExtensionsSettingsSection
          client={client}
          plugins={installedPlugins}
          slotEntries={slotEntries}
          slotConflicts={slotConflicts}
          onNotice={onNotice}
          onReloadPlugins={onReloadPlugins}
        />
      )}

      {category === 'archived' && (
        <ArchivedThreadsSection
          archivedThreads={archivedThreads}
          onOpenThread={(id) => onOpenArchivedThread?.(id)}
          onUnarchiveThread={(id) => onUnarchiveThread?.(id)}
          onDeleteThread={(id) => onDeleteThread?.(id)}
          onRestoreAll={() => onRestoreAllArchived?.()}
          onDeleteAll={(ids) => onDeleteAllArchived?.(ids)}
        />
      )}

      {category === 'advanced' && (
        <>
          <NetworkResilienceCard client={client} scope={scope} onNotice={onNotice} />
          <AdvancedSection
            doctor={doctor}
            busy={doctorBusy}
            onRunDoctor={onRunDoctor}
            onExportDiagnostics={onExportDiagnostics}
            onResetSettings={onResetSettings}
          />
        </>
      )}

      {category === 'credits' && <CreditsSection />}
    </>
  );
}
