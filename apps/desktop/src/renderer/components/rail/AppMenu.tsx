/**
 * AppMenuButton — top-left Tobi application menu trigger and portal popover
 * with File, Zoom, Server Restart, Version, and Check Updates actions.
 */
import { memo, useCallback, useEffect, useRef, useState, type CSSProperties } from 'react';
import { createPortal } from 'react-dom';
import { useI18n } from '../../i18n';
import { Icon, TobiLogoMark, Tooltip, cx, useSafeSubmenu } from '../ui';
import { AppMenuAction } from './ProjectGroupRow';

export interface AppMenuButtonProps {
  collapsed: boolean;
  appVersion: string;
  canRestartServer: boolean;
  restartingServer: boolean;
  onNewConversation: () => void;
  onAddProject: () => void;
  onOpenCommandPalette?: () => void;
  onSearch?: () => void;
  onZoom?: (action: 'in' | 'out' | 'reset') => void;
  onRestartServer?: () => void;
  onCheckUpdates?: () => void;
}

/** Render the LeftRail application menu button and its floating portal menu. */
export const AppMenuButton = memo(function AppMenuButton({
  collapsed,
  appVersion,
  canRestartServer,
  restartingServer,
  onNewConversation,
  onAddProject,
  onOpenCommandPalette,
  onSearch,
  onZoom,
  onRestartServer,
  onCheckUpdates,
}: AppMenuButtonProps) {
  const { t } = useI18n();
  const [appMenuOpen, setAppMenuOpen] = useState(false);
  const [appMenuPos, setAppMenuPos] = useState<{ left: number; top: number } | null>(null);
  const fileSubmenu = useSafeSubmenu();
  const zoomSubmenu = useSafeSubmenu();
  const appMenuTriggerRef = useRef<HTMLDivElement>(null);
  const appMenuPortalRef = useRef<HTMLDivElement>(null);

  const { cancelAll: cancelFileSubmenu } = fileSubmenu;
  const { cancelAll: cancelZoomSubmenu } = zoomSubmenu;

  const closeAppMenu = useCallback(() => {
    cancelFileSubmenu();
    cancelZoomSubmenu();
    setAppMenuOpen(false);
  }, [cancelFileSubmenu, cancelZoomSubmenu]);

  useEffect(() => {
    if (collapsed) closeAppMenu();
  }, [collapsed, closeAppMenu]);

  useEffect(() => {
    if (!appMenuOpen) {
      setAppMenuPos((prev) => (prev === null ? prev : null));
      return;
    }
    const updatePos = () => {
      const rect = appMenuTriggerRef.current?.getBoundingClientRect();
      if (!rect) return;
      const nextLeft = rect.left;
      const nextTop = rect.bottom + 8;
      setAppMenuPos((prev) =>
        prev && prev.left === nextLeft && prev.top === nextTop
          ? prev
          : { left: nextLeft, top: nextTop },
      );
    };
    updatePos();
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (
        appMenuTriggerRef.current?.contains(target) ||
        appMenuPortalRef.current?.contains(target)
      ) {
        return;
      }
      closeAppMenu();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') closeAppMenu();
    };
    window.addEventListener('resize', updatePos);
    window.addEventListener('scroll', updatePos, true);
    document.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('resize', updatePos);
      window.removeEventListener('scroll', updatePos, true);
      document.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [appMenuOpen, closeAppMenu]);

  return (
    <div ref={appMenuTriggerRef} className="relative app-no-drag">
      <Tooltip label={t('appMenu.label')} side="bottom" disabled={appMenuOpen}>
        <button
          type="button"
          aria-label={t('appMenu.label')}
          aria-expanded={appMenuOpen}
          aria-haspopup="menu"
          onClick={() => {
            setAppMenuOpen((v) => {
              const next = !v;
              if (!next) {
                cancelFileSubmenu();
                cancelZoomSubmenu();
              }
              return next;
            });
          }}
          className={cx(
            'inline-flex h-8 items-center gap-1 rounded-md px-2 text-on-surface transition-colors duration-state-change ease-state-change hover:bg-surface-container',
            appMenuOpen && 'bg-surface-container',
          )}
        >
          <TobiLogoMark size={20} className="shrink-0" />
          <Icon name="keyboard_arrow_down" size={14} className="text-on-surface-variant shrink-0" />
        </button>
      </Tooltip>
      {appMenuOpen &&
        appMenuPos &&
        typeof document !== 'undefined' &&
        createPortal(
          <div
            ref={appMenuPortalRef}
            role="menu"
            style={
              {
                position: 'fixed',
                left: appMenuPos.left,
                top: appMenuPos.top,
                '--tobi-origin': 'top left',
                '--tobi-enter-y': '-6px',
              } as CSSProperties
            }
            className="tobi-popover-in app-no-drag z-[70] w-44 rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-popover"
          >
            {/* File submenu */}
            <div
              ref={fileSubmenu.triggerProps.ref}
              className="relative"
              onMouseEnter={(e) => {
                zoomSubmenu.onSiblingEnter(e);
                fileSubmenu.triggerProps.onMouseEnter(e);
              }}
              onMouseMove={(e) => {
                zoomSubmenu.onSiblingMove(e);
                fileSubmenu.triggerProps.onMouseMove(e);
              }}
              onMouseLeave={fileSubmenu.triggerProps.onMouseLeave}
            >
              <button
                type="button"
                role="menuitem"
                aria-haspopup="menu"
                aria-expanded={fileSubmenu.open}
                onKeyDown={(e) => fileSubmenu.onTriggerKeyDown(e, false)}
                onClick={() => {
                  zoomSubmenu.cancelAll();
                  fileSubmenu.setOpen((cur) => !cur);
                }}
                className={cx(
                  'flex w-full items-center justify-between rounded-md px-2 py-2 text-left font-label text-label-md text-on-surface transition-colors',
                  fileSubmenu.open ? 'bg-surface-container' : 'hover:bg-surface-container',
                )}
              >
                <span>{t('appMenu.file')}</span>
                <Icon name="chevron_right" size={14} className="text-on-surface-variant shrink-0" />
              </button>
              {fileSubmenu.rendered && (
                <div className="app-no-drag absolute left-full -top-1 z-50 pl-2">
                  <div
                    {...fileSubmenu.submenuProps}
                    role="menu"
                    onKeyDown={(e) => fileSubmenu.onSubmenuKeyDown(e, false)}
                    style={{ '--tobi-origin': 'left center', '--tobi-enter-x': '-8px' } as CSSProperties}
                    className={cx(
                      'w-60 rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-popover',
                      fileSubmenu.closing ? 'tobi-submenu-out' : 'tobi-submenu-in',
                    )}
                  >
                    <AppMenuAction
                      label={t('appMenu.newConversation')}
                      shortcut="Ctrl+N"
                      onClick={() => {
                        closeAppMenu();
                        onNewConversation();
                      }}
                    />
                    <AppMenuAction
                      label={t('appMenu.openProject')}
                      onClick={() => {
                        closeAppMenu();
                        onAddProject();
                      }}
                    />
                    <AppMenuAction
                      label={t('appMenu.commandPalette')}
                      shortcut="Ctrl+Shift+P"
                      onClick={() => {
                        closeAppMenu();
                        (onOpenCommandPalette ?? onSearch)?.();
                      }}
                    />
                  </div>
                </div>
              )}
            </div>

            {/* Zoom submenu */}
            <div
              ref={zoomSubmenu.triggerProps.ref}
              className="relative"
              onMouseEnter={(e) => {
                fileSubmenu.onSiblingEnter(e);
                zoomSubmenu.triggerProps.onMouseEnter(e);
              }}
              onMouseMove={(e) => {
                fileSubmenu.onSiblingMove(e);
                zoomSubmenu.triggerProps.onMouseMove(e);
              }}
              onMouseLeave={zoomSubmenu.triggerProps.onMouseLeave}
            >
              <button
                type="button"
                role="menuitem"
                aria-haspopup="menu"
                aria-expanded={zoomSubmenu.open}
                onKeyDown={(e) => zoomSubmenu.onTriggerKeyDown(e, false)}
                onClick={() => {
                  fileSubmenu.cancelAll();
                  zoomSubmenu.setOpen((cur) => !cur);
                }}
                className={cx(
                  'flex w-full items-center justify-between rounded-md px-2 py-2 text-left font-label text-label-md text-on-surface transition-colors',
                  zoomSubmenu.open ? 'bg-surface-container' : 'hover:bg-surface-container',
                )}
              >
                <span>{t('appMenu.zoom')}</span>
                <Icon name="chevron_right" size={14} className="text-on-surface-variant shrink-0" />
              </button>
              {zoomSubmenu.rendered && (
                <div className="app-no-drag absolute left-full -top-1 z-50 pl-2">
                  <div
                    {...zoomSubmenu.submenuProps}
                    role="menu"
                    onKeyDown={(e) => zoomSubmenu.onSubmenuKeyDown(e, false)}
                    style={{ '--tobi-origin': 'left center', '--tobi-enter-x': '-8px' } as CSSProperties}
                    className={cx(
                      'w-52 rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-popover',
                      zoomSubmenu.closing ? 'tobi-submenu-out' : 'tobi-submenu-in',
                    )}
                  >
                    <AppMenuAction
                      label={t('appMenu.zoomIn')}
                      shortcut="Ctrl++"
                      onClick={() => {
                        closeAppMenu();
                        onZoom?.('in');
                      }}
                    />
                    <AppMenuAction
                      label={t('appMenu.zoomOut')}
                      shortcut="Ctrl+-"
                      onClick={() => {
                        closeAppMenu();
                        onZoom?.('out');
                      }}
                    />
                    <AppMenuAction
                      label={t('appMenu.zoomReset')}
                      shortcut="Ctrl+0"
                      onClick={() => {
                        closeAppMenu();
                        onZoom?.('reset');
                      }}
                    />
                  </div>
                </div>
              )}
            </div>

            {canRestartServer && onRestartServer && (
              <>
                <div className="my-1 h-px bg-hairline" />
                <div
                  onMouseEnter={(e) => {
                    fileSubmenu.onSiblingEnter(e);
                    zoomSubmenu.onSiblingEnter(e);
                  }}
                  onMouseMove={(e) => {
                    fileSubmenu.onSiblingMove(e);
                    zoomSubmenu.onSiblingMove(e);
                  }}
                >
                  <AppMenuAction
                    label={restartingServer ? t('server.restarting') : t('server.restartBackend')}
                    onClick={() => {
                      closeAppMenu();
                      onRestartServer();
                    }}
                  />
                </div>
              </>
            )}

            <div
              onMouseEnter={(e) => {
                fileSubmenu.onSiblingEnter(e);
                zoomSubmenu.onSiblingEnter(e);
              }}
              onMouseMove={(e) => {
                fileSubmenu.onSiblingMove(e);
                zoomSubmenu.onSiblingMove(e);
              }}
              className="px-2 py-2 font-body text-body-sm text-on-surface-variant select-none"
            >
              {t('appMenu.version', { version: appVersion })}
            </div>

            <div
              onMouseEnter={(e) => {
                fileSubmenu.onSiblingEnter(e);
                zoomSubmenu.onSiblingEnter(e);
              }}
              onMouseMove={(e) => {
                fileSubmenu.onSiblingMove(e);
                zoomSubmenu.onSiblingMove(e);
              }}
            >
              <AppMenuAction
                label={t('appMenu.checkUpdates')}
                onClick={() => {
                  closeAppMenu();
                  onCheckUpdates?.();
                }}
              />
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
});
