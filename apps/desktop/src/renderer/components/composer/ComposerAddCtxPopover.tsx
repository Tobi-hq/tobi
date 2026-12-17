/**
 * ComposerAddCtxPopover — portal menu for adding files, folders, `@` mentions,
 * slash actions, or browser context into the active prompt.
 */
import { memo, type CSSProperties, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import type { FsEntry } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { DelayedSkeleton, Icon, ScrollArea, Tooltip } from '../ui';

export interface PopoverPos {
  left: number;
  top?: number;
  bottom?: number;
  width: number;
  maxHeight: number;
}

/** Render the Composer `+` Add-to-Context floating portal menu. */
export const ComposerAddCtxPopover = memo(function ComposerAddCtxPopover({
  addCtxOpen,
  addPopoverStyle,
  addPopoverRef,
  addCtxMode,
  setAddCtxMode,
  addCtxQuery,
  setAddCtxQuery,
  loadCtxEntries,
  setAddCtxOpen,
  onOpenMention,
  compact,
  hasCommands,
  onOpenSlashMenu,
  onOpenBrowser,
  ctxLoading,
  ctxError,
  filteredPickerEntries,
  onInsertMention,
  onAttach,
}: {
  addCtxOpen: boolean;
  addPopoverStyle: PopoverPos | null;
  addPopoverRef: RefObject<HTMLDivElement>;
  addCtxMode: 'root' | 'files' | 'folders';
  setAddCtxMode: (mode: 'root' | 'files' | 'folders') => void;
  addCtxQuery: string;
  setAddCtxQuery: (q: string) => void;
  loadCtxEntries: (force?: boolean) => void;
  setAddCtxOpen: (open: boolean) => void;
  onOpenMention: () => void;
  compact: boolean;
  hasCommands: boolean;
  onOpenSlashMenu: () => void;
  onOpenBrowser?: () => void;
  ctxLoading: boolean;
  ctxError: string | null;
  filteredPickerEntries: FsEntry[];
  onInsertMention: (relPath: string, isDir: boolean) => void;
  onAttach?: () => void;
}) {
  const { t } = useI18n();
  if (!addCtxOpen || !addPopoverStyle || typeof document === 'undefined') return null;

  return createPortal(
                <div
                  ref={addPopoverRef}
                  role="menu"
                  aria-label={t('composer.addToContext')}
                  style={{
                    position: 'fixed',
                    left: addPopoverStyle.left,
                    top: addPopoverStyle.top,
                    bottom: addPopoverStyle.bottom,
                    width: addPopoverStyle.width,
                    maxHeight: addPopoverStyle.maxHeight,
                    '--tobi-origin': addPopoverStyle.bottom !== undefined ? 'bottom left' : 'top left',
                    '--tobi-enter-y': addPopoverStyle.bottom !== undefined ? '6px' : '-6px',
                  } as CSSProperties}
                  className="tobi-popover-in app-no-drag z-[90] flex flex-col overflow-hidden rounded-lg border border-hairline bg-surface-container-lowest shadow-popover"
                >
                  {addCtxMode === 'root' ? (
                    <div className="flex flex-col p-1">
                      <div className="px-2 py-1 font-label text-label-sm text-on-surface-variant">
                        {t('composer.addToContext')}
                      </div>
                      <button
                        type="button"
                        role="menuitem"
                        onClick={() => {
                          setAddCtxMode('files');
                          setAddCtxQuery('');
                          loadCtxEntries(false);
                        }}
                        className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left text-on-surface transition-colors hover:bg-surface-container"
                      >
                        <Icon name="attach_file" size={16} className="shrink-0 text-on-surface-variant" />
                        <span className="font-label text-label-md">{t('composer.ctxFiles')}</span>
                      </button>
                      <button
                        type="button"
                        role="menuitem"
                        onClick={() => {
                          setAddCtxMode('folders');
                          setAddCtxQuery('');
                          loadCtxEntries(false);
                        }}
                        className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left text-on-surface transition-colors hover:bg-surface-container"
                      >
                        <Icon name="folder" size={16} className="shrink-0 text-on-surface-variant" />
                        <span className="font-label text-label-md">{t('composer.ctxFolders')}</span>
                      </button>
                      <button
                        type="button"
                        role="menuitem"
                        onClick={onOpenMention}
                        className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left text-on-surface transition-colors hover:bg-surface-container"
                      >
                        <Icon name="alternate_email" size={16} className="shrink-0 text-on-surface-variant" />
                        <span className="font-label text-label-md">{t('composer.ctxMention')}</span>
                      </button>
                      {!compact && hasCommands && (
                        <button
                          type="button"
                          role="menuitem"
                          onClick={onOpenSlashMenu}
                          className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left text-on-surface transition-colors hover:bg-surface-container"
                        >
                          <Icon name="edit_note" size={16} className="shrink-0 text-on-surface-variant" />
                          <span className="font-label text-label-md">{t('composer.ctxActions')}</span>
                        </button>
                      )}
                      {onOpenBrowser && (
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => {
                            setAddCtxOpen(false);
                            onOpenBrowser();
                          }}
                          className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left text-on-surface transition-colors hover:bg-surface-container"
                        >
                          <Icon name="public" size={16} className="shrink-0 text-on-surface-variant" />
                          <span className="font-label text-label-md">{t('composer.ctxBrowser')}</span>
                        </button>
                      )}
                    </div>
                  ) : (
                    <>
                      <div className="flex shrink-0 items-center gap-2 border-b border-hairline px-2 py-1">
                        <Tooltip label={t('composer.ctxBack')}>
                          <button
                            type="button"
                            aria-label={t('composer.ctxBack')}
                            onClick={() => {
                              setAddCtxMode('root');
                              setAddCtxQuery('');
                            }}
                            className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-on-surface-variant hover:bg-surface-container hover:text-on-surface"
                          >
                            <Icon name="arrow_back" size={16} />
                          </button>
                        </Tooltip>
                        <input
                          type="search"
                          autoFocus
                          value={addCtxQuery}
                          onChange={(e) => setAddCtxQuery(e.target.value)}
                          placeholder={
                            addCtxMode === 'folders'
                              ? t('composer.ctxSearchFolders')
                              : t('composer.ctxSearchFiles')
                          }
                          className="min-w-0 flex-1 rounded border border-hairline bg-surface-container-low px-2 py-1 font-body text-body-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none"
                        />
                      </div>

                      <ScrollArea
                        axis="y"
                        variant="menu"
                        className="flex min-h-0 flex-1 flex-col"
                        viewportClassName="flex min-h-0 flex-1 flex-col gap-1 p-1"
                      >
                        <DelayedSkeleton
                          loading={ctxLoading && filteredPickerEntries.length === 0}
                          rows={4}
                          variant="mini"
                        />
                        {ctxError ? (
                          <span className="px-2 py-3 font-body text-body-sm text-error">
                            {ctxError}
                          </span>
                        ) : !ctxLoading && filteredPickerEntries.length === 0 ? (
                          <span className="px-2 py-3 font-body text-body-sm text-on-surface-variant">
                            {t('composer.ctxNoFiles')}
                          </span>
                        ) : (
                          filteredPickerEntries.map((entry) => (
                            <button
                              key={`${entry.kind}:${entry.rel_path}`}
                              type="button"
                              role="menuitem"
                              onClick={() => onInsertMention(entry.rel_path, entry.kind === 'dir')}
                              className="flex w-full items-center gap-2 rounded-md px-2 py-1 text-left transition-colors hover:bg-surface-container"
                            >
                              <Icon
                                name={entry.kind === 'dir' ? 'folder' : 'description'}
                                size={15}
                                className="shrink-0 text-on-surface-variant"
                              />
                              <span className="min-w-0 flex-1 truncate font-code text-code-sm text-on-surface">
                                {entry.rel_path}
                                {entry.kind === 'dir' ? '/' : ''}
                              </span>
                            </button>
                          ))
                        )}
                      </ScrollArea>

                      {addCtxMode === 'folders' && onAttach && (
                        <div className="shrink-0 border-t border-hairline p-1">
                          <button
                            type="button"
                            role="menuitem"
                            onClick={() => {
                              setAddCtxOpen(false);
                              onAttach();
                            }}
                            className="flex w-full items-center gap-2 rounded-md px-2 py-1 text-left font-label text-label-sm text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
                          >
                            <Icon name="create_new_folder" size={15} />
                            <span>{t('composer.ctxAddExternalFolder')}</span>
                          </button>
                        </div>
                      )}
                    </>
                  )}
                </div>,
    document.body,
  );
});
