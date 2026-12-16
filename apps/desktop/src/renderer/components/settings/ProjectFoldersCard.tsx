/**
 * ProjectFoldersCard — folder list card inside ProjectSettingsPanel supporting
 * primary folder selection, readonly toggles, removal, and adding folders.
 */
import type { ProjectFolder } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, Icon, IconTipButton, Tag, cx } from '../ui';
import { folderBasename } from './projectSettingsHelpers';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface ProjectFoldersCardProps {
  folders: ProjectFolder[];
  busy: boolean;
  manualAddOpen: boolean;
  manualFolderPath: string;
  onManualFolderPathChange: (next: string) => void;
  onManualAddSubmit: () => void;
  onManualAddCancel: () => void;
  onAddFolder: () => void;
  onToggleReadonly: (folderPath: string) => void;
  onSetPrimary: (folderPath: string) => void;
  onRemoveFolder: (folderPath: string) => void;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders the multi-root folder list and inline add-folder controls. */
export function ProjectFoldersCard({
  folders,
  busy,
  manualAddOpen,
  manualFolderPath,
  onManualFolderPathChange,
  onManualAddSubmit,
  onManualAddCancel,
  onAddFolder,
  onToggleReadonly,
  onSetPrimary,
  onRemoveFolder,
}: ProjectFoldersCardProps) {
  const { t } = useI18n();
  return (
    <section className="flex flex-col gap-gutter-xs">
      <h2 className="font-label text-label-md text-on-surface-variant">
        {t('projectSettings.foldersTitle')}
      </h2>
      <div className="overflow-hidden rounded-xl border border-hairline bg-surface-container-lowest">
        <div className="divide-y divide-hairline">
          {folders.map((folder) => (
            <div
              key={folder.path}
              className="flex items-center justify-between gap-gutter-sm px-gutter-md py-gutter-sm"
            >
              <div className="flex min-w-0 flex-1 items-center gap-gutter-sm">
                <Icon
                  name="folder"
                  size={16}
                  className={folder.is_primary ? 'shrink-0 text-primary' : 'shrink-0 text-on-surface-variant'}
                />
                <div className="flex min-w-0 flex-1 flex-col">
                  <div className="flex items-center gap-gutter-xs">
                    <span className="truncate font-label text-label-md text-on-surface">
                      {folderBasename(folder.path)}/
                    </span>
                    {folder.is_primary && (
                      <Tag tone="add">{t('projectSettings.primaryBadge')}</Tag>
                    )}
                    {folder.readonly && !folder.is_primary && (
                      <Tag>{t('projectSettings.readonlyBadge')}</Tag>
                    )}
                  </div>
                  <span className="selectable truncate font-code text-code-sm text-on-surface-variant">
                    {folder.path}
                  </span>
                </div>
              </div>

              <div className="flex shrink-0 items-center gap-gutter-2xs">
                {!folder.is_primary && (
                  <>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onToggleReadonly(folder.path)}
                      title={t('projectSettings.readonlyToggle')}
                      className={cx(
                        'rounded px-2 py-1 font-label text-label-sm transition-colors disabled:opacity-40',
                        folder.readonly
                          ? 'bg-surface-container text-on-surface'
                          : 'text-on-surface-variant hover:bg-surface-container hover:text-on-surface',
                      )}
                    >
                      {t('projectSettings.readonlyBadge')}
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onSetPrimary(folder.path)}
                      className="rounded px-2 py-1 font-label text-label-sm text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface disabled:opacity-40"
                    >
                      {t('projectSettings.setPrimary')}
                    </button>
                  </>
                )}
                {folders.length > 1 && (
                  <IconTipButton
                    icon="close"
                    label={t('projectSettings.removeFolder')}
                    size={15}
                    disabled={busy}
                    onClick={() => onRemoveFolder(folder.path)}
                  />
                )}
              </div>
            </div>
          ))}
        </div>

        {manualAddOpen ? (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              onManualAddSubmit();
            }}
            className="flex items-center gap-gutter-xs border-t border-hairline bg-surface-container-low/50 px-gutter-md py-gutter-xs"
          >
            <input
              type="text"
              autoFocus
              value={manualFolderPath}
              onChange={(e) => onManualFolderPathChange(e.target.value)}
              placeholder={t('projectSettings.addFolderPlaceholder')}
              className="min-w-0 flex-1 rounded border border-hairline bg-surface-container-lowest px-gutter-sm py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
            />
            <Button type="submit" size="sm" variant="primary" disabled={!manualFolderPath.trim() || busy}>
              {t('onboarding.step4.add')}
            </Button>
            <Button type="button" size="sm" variant="secondary" onClick={onManualAddCancel}>
              {t('common.cancel')}
            </Button>
          </form>
        ) : (
          <button
            type="button"
            disabled={busy}
            onClick={onAddFolder}
            className="flex w-full items-center justify-center gap-gutter-xs border-t border-hairline bg-surface-container-low/50 px-gutter-md py-2 font-label text-label-md text-on-surface transition-colors hover:bg-surface-container disabled:opacity-40"
          >
            <Icon name="add" size={16} />
            <span>{t('projectSettings.addFolder')}</span>
          </button>
        )}
      </div>
      <span className="font-body text-body-sm text-on-surface-variant">
        {t('projectSettings.addFolderHint')}
      </span>
    </section>
  );
}
