/**
 * ProviderRail — searchable left-hand list of configured/preset providers
 * with remove buttons and an Add Provider trigger.
 */
import { memo, useMemo, useState } from 'react';
import { useI18n } from '../../i18n';
import {
  ProviderAvatar,
  resolveProviderAvatar,
  resolveProviderDisplayName,
  type ProviderProfilesMap,
} from '../ProviderAvatar';
import { Icon, ScrollArea, SearchField, Tooltip, cx } from '../ui';
import { PluginLogo } from '../plugins/PluginLogo';
import type { ProviderEntry } from './providerHelpers';

/** Left-hand provider navigation rail inside `ProviderManager`. */
export const ProviderRail = memo(function ProviderRail({
  providersError,
  visibleProviders,
  adding,
  activeName,
  providerProfiles,
  onSelectProvider,
  onRequestRemove,
  onStartAdd,
  onOpenPluginDetail,
  onOpenProviderPlugins,
}: {
  providersError: string | null;
  visibleProviders: ProviderEntry[];
  adding: boolean;
  activeName: string | null;
  providerProfiles: ProviderProfilesMap;
  onSelectProvider: (name: string) => void;
  onRequestRemove: (entry: ProviderEntry) => void;
  onStartAdd: () => void;
  onOpenPluginDetail?: (pluginId: string) => void;
  onOpenProviderPlugins?: () => void;
}) {
  const { t } = useI18n();
  const [query, setQuery] = useState('');

  const filteredProviders = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return visibleProviders;
    return visibleProviders.filter((p) => {
      const display = resolveProviderDisplayName(p.name, p.label, providerProfiles).toLowerCase();
      return (
        p.name.toLowerCase().includes(q) ||
        p.label.toLowerCase().includes(q) ||
        display.includes(q) ||
        p.wire.toLowerCase().includes(q)
      );
    });
  }, [providerProfiles, query, visibleProviders]);

  return (
    <div className="flex min-h-0 flex-col gap-gutter-xs border-b border-hairline bg-surface-container-low p-gutter-sm md:border-b-0 md:border-r">
      <div className="shrink-0">
        <SearchField
          size="sm"
          label={t('providers.searchPlaceholder')}
          placeholder={t('providers.searchPlaceholder')}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="bg-surface"
        />
      </div>
      <ScrollArea
        axis="y"
        variant="menu"
        className="flex min-h-0 flex-1 flex-col"
        viewportClassName="flex min-h-0 flex-1 flex-col gap-gutter-2xs"
      >
        {providersError && (
          <span className="px-gutter-xs py-gutter-2xs font-body text-body-sm text-error">
            {t('onboarding.step2.listFailed', { error: providersError })}
          </span>
        )}
        {filteredProviders.length === 0 && query.trim() ? (
          <span className="px-gutter-xs py-gutter-sm font-body text-body-sm text-on-surface-variant">
            {t('providers.searchEmpty', { query: query.trim() })}
          </span>
        ) : null}
        {filteredProviders.map((p) => {
          const isSelected = !adding && p.name === activeName;
          return (
            <div
              key={p.name}
              className={cx(
                'group relative flex items-center rounded transition-colors duration-state-change ease-state-change',
                isSelected
                  ? 'bg-surface-container text-on-surface'
                  : 'text-on-surface hover:bg-surface-container',
              )}
            >
              <button
                type="button"
                onClick={() => onSelectProvider(p.name)}
                className="flex min-w-0 flex-1 items-center justify-between gap-gutter-xs px-gutter-xs py-gutter-xs text-left font-label text-label-md"
              >
                <span className="flex min-w-0 items-center gap-gutter-xs">
                  {p.pluginIcon ? (
                    <PluginLogo
                      icon={p.pluginIcon}
                      name={resolveProviderDisplayName(p.name, p.label, providerProfiles)}
                      size="sm"
                    />
                  ) : (
                    <ProviderAvatar
                      name={p.name}
                      displayName={resolveProviderDisplayName(p.name, p.label, providerProfiles)}
                      fallbackIcon={p.icon}
                      avatar={resolveProviderAvatar(p.name, providerProfiles)}
                      size={18}
                      active={isSelected}
                    />
                  )}
                  <span className="truncate">
                    {resolveProviderDisplayName(p.name, p.label, providerProfiles)}
                  </span>
                </span>
                <span className="flex shrink-0 items-center gap-1 transition-opacity group-hover:opacity-0 group-focus-within:opacity-0 tobi-touch-hide">
                  {p.source === 'plugin' ? (
                    <span className="font-label text-label-sm text-on-surface-variant">
                      {t('providers.pluginSourceBadge')}
                    </span>
                  ) : p.custom ? (
                    <span className="font-label text-label-sm text-on-surface-variant">
                      {t('onboarding.step4.custom')}
                    </span>
                  ) : null}
                  {p.authState?.needs_reauth ? (
                    <span
                      className="h-2 w-2 rounded-full bg-diff-del"
                      title={t('providers.oauth.reauthRequired')}
                    />
                  ) : p.isDefault ? (
                    <span
                      className="h-2 w-2 rounded-full bg-diff-add"
                      title={t('onboarding.step2.default')}
                    />
                  ) : null}
                </span>
              </button>
              <span className="app-no-drag absolute right-1 inline-flex">
                {p.source === 'plugin' && p.pluginId && onOpenPluginDetail ? (
                  <Tooltip label={t('providers.managePlugin')}>
                    <button
                      type="button"
                      aria-label={t('providers.managePlugin')}
                      onClick={(e) => {
                        e.stopPropagation();
                        onOpenPluginDetail(p.pluginId!);
                      }}
                      className="inline-flex h-6 w-6 items-center justify-center rounded text-on-surface-variant opacity-0 transition-opacity hover:bg-surface-container group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 tobi-touch-visible"
                    >
                      <Icon name="extension" size={14} />
                    </button>
                  </Tooltip>
                ) : (
                  <Tooltip label={t('providers.remove')}>
                    <button
                      type="button"
                      aria-label={t('providers.remove')}
                      onClick={(e) => {
                        e.stopPropagation();
                        onRequestRemove(p);
                      }}
                      className="inline-flex h-6 w-6 items-center justify-center rounded text-error opacity-0 transition-opacity hover:bg-error-container/40 group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 tobi-touch-visible"
                    >
                      <Icon name="delete" size={14} />
                    </button>
                  </Tooltip>
                )}
              </span>
            </div>
          );
        })}
      </ScrollArea>
      <button
        type="button"
        onClick={onStartAdd}
        className={cx(
          'flex shrink-0 items-center justify-center gap-gutter-2xs rounded px-gutter-sm py-gutter-xs font-label text-label-md',
          'transition-colors duration-state-change ease-state-change',
          adding
            ? 'bg-surface-container text-on-surface'
            : 'text-on-surface-variant hover:bg-surface-container hover:text-on-surface',
        )}
      >
        <Icon name="add" size={15} />
        {t('onboarding.step2.addProvider')}
      </button>
      {onOpenProviderPlugins && (
        <button
          type="button"
          onClick={onOpenProviderPlugins}
          className="flex shrink-0 items-center justify-center gap-gutter-2xs rounded px-gutter-sm py-gutter-2xs font-label text-label-sm text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
        >
          <Icon name="extension" size={14} />
          <span className="truncate">{t('providers.browseProviderPlugins')}</span>
        </button>
      )}
    </div>
  );
});
