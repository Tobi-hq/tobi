/**
 * PluginsViewModals — add-plugin header popover menu and post-install
 * confirmation modal used by `PluginsView`.
 */
import type { CSSProperties } from 'react';
import { useI18n } from '../../i18n';
import { Button, Icon, Modal } from '../ui';
import type { PendingInstallTarget } from './pluginsHelpers';

// ---------------------------------------------------------------------------
// Components
// ---------------------------------------------------------------------------

/** Popover menu attached to the "+" button in PluginsView for URL/local/sources. */
export function AddPluginPopoverMenu({
  onInstallUrl,
  onInstallLocal,
  onManageSources,
}: {
  onInstallUrl: (target: PendingInstallTarget) => void;
  onInstallLocal: (target: PendingInstallTarget) => void;
  onManageSources: () => void;
}) {
  const { t } = useI18n();
  return (
    <div
      role="menu"
      style={{ '--tobi-origin': 'top right', '--tobi-enter-y': '-6px' } as CSSProperties}
      className="tobi-popover-in absolute right-0 top-9 z-20 w-56 rounded-lg border border-hairline bg-surface-container-lowest p-gutter-2xs shadow-popover"
    >
      <button
        type="button"
        role="menuitem"
        onClick={() => onInstallUrl({ mode: 'url', url: '' })}
        className="flex w-full items-center gap-gutter-xs rounded-md px-gutter-xs py-gutter-xs text-left transition-colors hover:bg-surface-container"
      >
        <Icon name="link" size={15} className="text-on-surface-variant" />
        <span className="font-label text-label-md text-on-surface">
          {t('plugins.installFromUrl')}
        </span>
      </button>
      <button
        type="button"
        role="menuitem"
        onClick={() => onInstallLocal({ mode: 'local', local_path: '' })}
        className="flex w-full items-center gap-gutter-xs rounded-md px-gutter-xs py-gutter-xs text-left transition-colors hover:bg-surface-container"
      >
        <Icon name="folder_open" size={15} className="text-on-surface-variant" />
        <span className="font-label text-label-md text-on-surface">
          {t('plugins.installFromLocal')}
        </span>
      </button>
      <button
        type="button"
        role="menuitem"
        onClick={onManageSources}
        className="flex w-full items-center gap-gutter-xs rounded-md px-gutter-xs py-gutter-xs text-left transition-colors hover:bg-surface-container"
      >
        <Icon name="hub" size={15} className="text-on-surface-variant" />
        <span className="font-label text-label-md text-on-surface">
          {t('plugins.manageSources')}
        </span>
      </button>
    </div>
  );
}

/** Modal summarizing a completed plugin installation with quick Configure action. */
export function InstallCompletedModal({
  installDone,
  onClose,
  onConfigure,
  onConfigureProvider,
}: {
  installDone: { plugin_id: string; version: string; first_provider_id?: string | null } | null;
  onClose: () => void;
  onConfigure: (pluginId: string) => void;
  onConfigureProvider?: (providerId: string) => void;
}) {
  const { t } = useI18n();
  return (
    <Modal
      open={installDone !== null}
      onClose={onClose}
      title={
        installDone
          ? t('plugins.installedModal.title', { id: installDone.plugin_id })
          : t('plugins.installedBadge')
      }
      icon="check_circle"
      width="max-w-md"
    >
      {installDone && (
        <>
          <ul className="divide-y divide-hairline rounded border border-hairline bg-surface-container-low">
            <li className="flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs">
              <Icon name="check" size={15} className="text-diff-add" />
              <span className="font-body text-body-sm text-on-surface">
                {t('plugins.installedModal.versionLine', { version: installDone.version })}
              </span>
            </li>
            <li className="flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs">
              <Icon name="lock_clock" size={15} className="text-on-surface-variant" />
              <span className="font-body text-body-sm text-on-surface">
                {t('plugins.installedModal.frozenLine')}
              </span>
            </li>
          </ul>
          <div className="flex items-center justify-end gap-gutter-xs border-t border-hairline pt-gutter-xs">
            <Button
              variant="secondary"
              onClick={() => {
                const id = installDone.plugin_id;
                onClose();
                onConfigure(id);
              }}
            >
              {t('plugins.installedModal.configureBtn')}
            </Button>
            {installDone.first_provider_id && onConfigureProvider ? (
              <Button
                variant="primary"
                onClick={() => {
                  const provId = installDone.first_provider_id!;
                  onClose();
                  onConfigureProvider(provId);
                }}
              >
                {t('plugins.installedModal.configureProviderBtn')}
              </Button>
            ) : (
              <Button variant="primary" onClick={onClose}>
                {t('plugins.installedModal.done')}
              </Button>
            )}
          </div>
        </>
      )}
    </Modal>
  );
}
