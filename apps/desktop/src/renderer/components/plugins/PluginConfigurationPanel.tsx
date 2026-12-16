/**
 * PluginConfigurationPanel — schema-driven settings form, write-only
 * allowlisted secret manager, and optional `settings_panel` declarative UI
 * for an installed plugin.
 */
import { useCallback, useEffect, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  InstalledPluginInfo,
  PluginSecretSchema,
  PluginSecretStatusEntry,
  PluginSettingSchema,
  PluginUiViewDescriptor,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, Checkbox, Select, Tag, useFeedback } from '../ui';
import { DeclarativeUiRenderer } from './DeclarativeUiRenderer';
import { pluginDisplayId } from './pluginsHelpers';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface PluginConfigurationPanelProps {
  client: TobiRpcClient;
  plugin: InstalledPluginInfo;
  settingsSchema?: Record<string, PluginSettingSchema>;
  secretsSchema?: Record<string, PluginSecretSchema>;
  settingsUiView: PluginUiViewDescriptor | null;
  onSaved: () => Promise<void>;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders settings, write-only secrets, and custom settings UI for a plugin. */
export function PluginConfigurationPanel({
  client,
  plugin,
  settingsSchema,
  secretsSchema,
  settingsUiView,
  onSaved,
}: PluginConfigurationPanelProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();
  const pluginId = pluginDisplayId(plugin);
  const [settingsDraft, setSettingsDraft] = useState<Record<string, unknown>>(() => {
    const init: Record<string, unknown> = {};
    if (settingsSchema) {
      for (const [k, s] of Object.entries(settingsSchema)) {
        init[k] = plugin.settings?.[k] ?? s.default ?? (s.type === 'boolean' ? false : '');
      }
    }
    return { ...init, ...(plugin.settings ?? {}) };
  });
  const [savingSettings, setSavingSettings] = useState(false);
  const [settingsMsg, setSettingsMsg] = useState<string | null>(null);

  const [secretStatuses, setSecretStatuses] = useState<PluginSecretStatusEntry[]>([]);
  const [secretDrafts, setSecretDrafts] = useState<Record<string, string>>({});
  const [savingSecretKey, setSavingSecretKey] = useState<string | null>(null);
  const [secretsMsg, setSecretsMsg] = useState<string | null>(null);

  const loadSecretsStatus = useCallback(async () => {
    try {
      const res = await client.call('plugin.secrets.status', { plugin_id: pluginId });
      setSecretStatuses(Array.isArray(res.keys) ? res.keys : []);
    } catch {
      const fallback: PluginSecretStatusEntry[] = secretsSchema
        ? Object.entries(secretsSchema).map(([key, decl]) => ({
            key,
            configured: false,
            required: Boolean(decl.required),
            title: decl.title,
            description: decl.description,
            env_hint: decl.env_hint,
          }))
        : [];
      setSecretStatuses(fallback);
    }
  }, [client, pluginId, secretsSchema]);

  useEffect(() => {
    void loadSecretsStatus();
  }, [loadSecretsStatus]);

  const saveSettings = async () => {
    setSavingSettings(true);
    setSettingsMsg(null);
    try {
      await client.call('plugin.configure', {
        plugin_id: pluginId,
        settings: settingsDraft,
      });
      setSettingsMsg(t('plugins.config.settingsSaved'));
      toast(t('common.saved'));
      await onSaved();
    } catch (e) {
      setSettingsMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingSettings(false);
    }
  };

  const saveSecret = async (key: string) => {
    const val = (secretDrafts[key] ?? '').trim();
    if (!val) return;
    setSavingSecretKey(key);
    setSecretsMsg(null);
    try {
      await client.call('plugin.secrets.set', {
        plugin_id: pluginId,
        secrets: { [key]: val },
      });
      setSecretDrafts((prev) => ({ ...prev, [key]: '' }));
      setSecretsMsg(t('plugins.config.secretSaved', { key }));
      toast(t('common.saved'));
      await loadSecretsStatus();
      await onSaved();
    } catch (e) {
      setSecretsMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingSecretKey(null);
    }
  };

  const deleteSecret = async (key: string) => {
    setSavingSecretKey(key);
    setSecretsMsg(null);
    try {
      await client.call('plugin.secrets.delete', {
        plugin_id: pluginId,
        keys: [key],
      });
      setSecretsMsg(t('plugins.config.secretRemoved', { key }));
      await loadSecretsStatus();
      await onSaved();
    } catch (e) {
      setSecretsMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingSecretKey(null);
    }
  };

  const settingEntries = Object.entries(settingsSchema ?? {});

  return (
    <div className="flex flex-col gap-gutter-lg">
      <section className="flex flex-col gap-gutter-sm rounded-md border border-hairline bg-surface-container-lowest p-gutter-md">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h2 className="font-title text-title-md text-on-surface">
              {t('plugins.config.settingsTitle')}
            </h2>
            <p className="font-body text-body-sm text-on-surface-variant">
              {t('plugins.config.settingsDesc')}
            </p>
          </div>
          {settingEntries.length > 0 && (
            <Button variant="primary" loading={savingSettings} onClick={() => void saveSettings()}>
              {t('plugins.config.saveSettings')}
            </Button>
          )}
        </div>

        {settingEntries.length === 0 ? (
          <p className="font-body text-body-sm text-on-surface-variant">
            {t('plugins.config.noSettings')}
          </p>
        ) : (
          <div className="flex flex-col divide-y divide-hairline">
            {settingEntries.map(([key, schema]) => {
              const cur = settingsDraft[key];
              const label = schema.title ?? key;
              return (
                <div
                  key={key}
                  className="flex flex-wrap items-center justify-between gap-gutter-md py-gutter-sm"
                >
                  <div className="flex min-w-[200px] flex-1 flex-col gap-1">
                    <span className="font-label text-label-md text-on-surface">{label}</span>
                    {schema.description && (
                      <span className="font-body text-body-sm text-on-surface-variant">
                        {schema.description}
                      </span>
                    )}
                  </div>
                  <div className="min-w-[200px] shrink-0">
                    {schema.type === 'boolean' ? (
                      <Checkbox
                        checked={Boolean(cur)}
                        label=""
                        onChange={(next) => setSettingsDraft((p) => ({ ...p, [key]: next }))}
                      />
                    ) : Array.isArray(schema.enum) && schema.enum.length > 0 ? (
                      <Select<string>
                        label={label}
                        value={String(cur ?? schema.enum[0])}
                        onChange={(next) => setSettingsDraft((p) => ({ ...p, [key]: next }))}
                        align="left"
                        buttonClassName="w-full max-w-none"
                        options={schema.enum.map((opt) => ({
                          value: String(opt),
                          label: String(opt),
                        }))}
                      />
                    ) : (
                      <input
                        type={
                          schema.type === 'integer' || schema.type === 'number' ? 'number' : 'text'
                        }
                        min={schema.minimum}
                        max={schema.maximum}
                        value={cur === undefined || cur === null ? '' : String(cur)}
                        onChange={(e) => {
                          const raw = e.target.value;
                          const val =
                            schema.type === 'integer'
                              ? raw === ''
                                ? ''
                                : parseInt(raw, 10)
                              : schema.type === 'number'
                                ? raw === ''
                                  ? ''
                                  : Number(raw)
                                : raw;
                          setSettingsDraft((p) => ({ ...p, [key]: val }));
                        }}
                        className="w-full rounded border border-hairline bg-surface-container-low px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
                      />
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
        {settingsMsg && (
          <p className="font-body text-body-sm text-on-surface-variant">{settingsMsg}</p>
        )}
      </section>

      <section className="flex flex-col gap-gutter-sm rounded-md border border-hairline bg-surface-container-lowest p-gutter-md">
        <div>
          <h2 className="font-title text-title-md text-on-surface">
            {t('plugins.config.secretsTitle')}
          </h2>
          <p className="font-body text-body-sm text-on-surface-variant">
            {t('plugins.config.secretsDesc')}
          </p>
        </div>

        {secretStatuses.length === 0 ? (
          <p className="font-body text-body-sm text-on-surface-variant">
            {t('plugins.config.noSecrets')}
          </p>
        ) : (
          <div className="flex flex-col divide-y divide-hairline">
            {secretStatuses.map((entry) => {
              const decl = secretsSchema?.[entry.key];
              const draft = secretDrafts[entry.key] ?? '';
              const busy = savingSecretKey === entry.key;
              return (
                <div key={entry.key} className="flex flex-col gap-2 py-gutter-sm">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-code text-code-sm text-on-surface">{entry.key}</span>
                      {(entry.title ?? decl?.title) && (
                        <span className="font-label text-label-md text-on-surface-variant">
                          ({entry.title ?? decl?.title})
                        </span>
                      )}
                      {entry.required && <Tag tone="neutral">{t('plugins.config.required')}</Tag>}
                    </div>
                    <Tag tone={entry.configured ? 'add' : 'neutral'}>
                      {entry.configured
                        ? t('plugins.config.configured')
                        : t('plugins.config.notSet')}
                    </Tag>
                  </div>
                  {(entry.description ?? decl?.description) && (
                    <p className="font-body text-body-sm text-on-surface-variant">
                      {entry.description ?? decl?.description}
                    </p>
                  )}
                  <div className="flex items-center gap-2">
                    <input
                      type="password"
                      value={draft}
                      onChange={(e) =>
                        setSecretDrafts((prev) => ({ ...prev, [entry.key]: e.target.value }))
                      }
                      placeholder={
                        entry.configured
                          ? t('plugins.config.rotatePlaceholder')
                          : t('plugins.config.enterPlaceholder')
                      }
                      className="min-w-0 flex-1 rounded border border-hairline bg-surface-container-low px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
                    />
                    <Button
                      variant="primary"
                      loading={busy}
                      disabled={!draft.trim()}
                      onClick={() => void saveSecret(entry.key)}
                    >
                      {t('plugins.config.setSecret')}
                    </Button>
                    {entry.configured && (
                      <Button
                        variant="danger"
                        loading={busy}
                        onClick={() => void deleteSecret(entry.key)}
                      >
                        {t('plugins.config.clearSecret')}
                      </Button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
        {secretsMsg && (
          <p className="font-body text-body-sm text-on-surface-variant">{secretsMsg}</p>
        )}
      </section>

      {settingsUiView && (
        <section className="flex flex-col gap-gutter-sm rounded-md border border-hairline bg-surface-container-lowest p-gutter-md">
          <h2 className="font-title text-title-md text-on-surface">{settingsUiView.title}</h2>
          <DeclarativeUiRenderer
            client={client}
            pluginId={settingsUiView.plugin_id}
            viewId={settingsUiView.view_id}
          />
        </section>
      )}
    </div>
  );
}
