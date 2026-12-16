/**
 * PluginSettingsCard — schema-driven settings and allowlisted secrets card
 * for an installed plugin, shared by ExtensionsSettingsSection and SearchResults.
 */
import { useCallback, useEffect, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  InstalledPluginInfo,
  PluginSecretStatusEntry,
  PluginSettingSchema,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, Checkbox, Icon, Select, Tag, useFeedback } from '../ui';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface PluginSettingsCardProps {
  client: TobiRpcClient;
  plugin: InstalledPluginInfo;
  onNotice: (msg: string | null) => void;
  onSaved?: () => Promise<void>;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders configurable settings fields and write-only secret controls for a plugin. */
export function PluginSettingsCard({
  client,
  plugin,
  onNotice,
  onSaved,
}: PluginSettingsCardProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();
  const pluginId = plugin.plugin_id || plugin.id || plugin.name || 'plugin';
  const settingsSchema: Record<string, PluginSettingSchema> = plugin.settings_schema ?? {};
  const secretsSchema = plugin.secrets_schema ?? {};

  const [draft, setDraft] = useState<Record<string, unknown>>(() => {
    const init: Record<string, unknown> = {};
    for (const [k, s] of Object.entries(settingsSchema)) {
      init[k] = plugin.settings?.[k] ?? s.default ?? (s.type === 'boolean' ? false : '');
    }
    return { ...init, ...(plugin.settings ?? {}) };
  });
  const [saving, setSaving] = useState(false);
  const [secretStatuses, setSecretStatuses] = useState<PluginSecretStatusEntry[]>([]);
  const [secretDrafts, setSecretDrafts] = useState<Record<string, string>>({});

  const refreshSecrets = useCallback(async () => {
    if (Object.keys(secretsSchema).length === 0) return;
    try {
      const res = await client.call('plugin.secrets.status', { plugin_id: pluginId });
      setSecretStatuses(Array.isArray(res.keys) ? res.keys : []);
    } catch {
      setSecretStatuses([]);
    }
  }, [client, pluginId, secretsSchema]);

  useEffect(() => {
    void refreshSecrets();
  }, [refreshSecrets]);

  const settingKeys = Object.entries(settingsSchema);

  return (
    <section className="flex flex-col gap-gutter-sm rounded-xl border border-hairline bg-surface-container-low/40 p-gutter-md">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Icon name="extension" size={16} className="text-on-surface-variant" />
          <span className="font-title text-title-sm text-on-surface">{plugin.name ?? pluginId}</span>
          <span className="font-code text-code-sm text-on-surface-variant">v{plugin.version}</span>
        </div>
        {settingKeys.length > 0 && (
          <Button
            variant="primary"
            size="sm"
            loading={saving}
            onClick={() => {
              setSaving(true);
              void client
                .call('plugin.configure', { plugin_id: pluginId, settings: draft })
                .then(async () => {
                  toast(t('common.saved'));
                  await onSaved?.();
                })
                .catch((e) => onNotice(e instanceof Error ? e.message : String(e)))
                .finally(() => setSaving(false));
            }}
          >
            {t('settings.save')}
          </Button>
        )}
      </div>

      {settingKeys.length > 0 && (
        <div className="divide-y divide-hairline border-t border-hairline">
          {settingKeys.map(([key, schema]) => (
            <div key={key} className="flex flex-wrap items-center justify-between gap-3 py-2">
              <div className="flex flex-col">
                <span className="font-body text-body-sm text-on-surface">{schema.title ?? key}</span>
                {schema.description && (
                  <span className="font-body text-body-sm text-on-surface-variant">
                    {schema.description}
                  </span>
                )}
              </div>
              {schema.type === 'boolean' ? (
                <Checkbox
                  checked={Boolean(draft[key])}
                  label=""
                  onChange={(next) => setDraft((p) => ({ ...p, [key]: next }))}
                />
              ) : Array.isArray(schema.enum) && schema.enum.length > 0 ? (
                <Select<string>
                  label={schema.title ?? key}
                  value={String(draft[key] ?? schema.enum[0])}
                  onChange={(next) => setDraft((p) => ({ ...p, [key]: next }))}
                  align="right"
                  buttonClassName="bg-surface-container-lowest"
                  options={schema.enum.map((opt) => ({ value: String(opt), label: String(opt) }))}
                />
              ) : (
                <input
                  type={schema.type === 'integer' || schema.type === 'number' ? 'number' : 'text'}
                  value={draft[key] == null ? '' : String(draft[key])}
                  onChange={(e) => setDraft((p) => ({ ...p, [key]: e.target.value }))}
                  className="w-48 rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
                />
              )}
            </div>
          ))}
        </div>
      )}

      {secretStatuses.length > 0 && (
        <div className="flex flex-col gap-2 border-t border-hairline pt-2">
          <span className="font-label text-label-sm text-on-surface-variant">
            {t('plugins.config.secretsTitle')}
          </span>
          {secretStatuses.map((st) => {
            const val = secretDrafts[st.key] ?? '';
            return (
              <div key={st.key} className="flex flex-wrap items-center gap-2">
                <span className="min-w-[140px] font-code text-code-sm text-on-surface">{st.key}</span>
                <Tag tone={st.configured ? 'add' : 'neutral'}>
                  {st.configured ? t('plugins.config.configured') : t('plugins.config.notSet')}
                </Tag>
                <input
                  type="password"
                  value={val}
                  onChange={(e) => setSecretDrafts((p) => ({ ...p, [st.key]: e.target.value }))}
                  placeholder={st.configured ? t('settings.rotateSecret') : t('settings.enterSecret')}
                  className="min-w-[160px] flex-1 rounded border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface"
                />
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={!val.trim()}
                  onClick={() => {
                    void client
                      .call('plugin.secrets.set', {
                        plugin_id: pluginId,
                        secrets: { [st.key]: val.trim() },
                      })
                      .then(async () => {
                        setSecretDrafts((p) => ({ ...p, [st.key]: '' }));
                        toast(t('settings.extSecretSaved', { key: st.key, id: pluginId }), {
                          tone: 'success',
                        });
                        await refreshSecrets();
                      })
                      .catch((e) => onNotice(e instanceof Error ? e.message : String(e)));
                  }}
                >
                  {t('plugins.config.setSecret')}
                </Button>
                {st.configured && (
                  <Button
                    variant="danger"
                    size="sm"
                    onClick={() => {
                      void client
                        .call('plugin.secrets.delete', { plugin_id: pluginId, keys: [st.key] })
                        .then(async () => {
                          toast(t('settings.extSecretDeleted', { key: st.key, id: pluginId }), {
                            tone: 'success',
                          });
                          await refreshSecrets();
                        })
                        .catch((e) => onNotice(e instanceof Error ? e.message : String(e)));
                    }}
                  >
                    {t('plugins.config.clearSecret')}
                  </Button>
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
