/**
 * TerminalMenu — toolbar action menu for clearing, copying, pasting,
 * restarting, and switching shells inside `TerminalPane`.
 */
import { memo, useState, type CSSProperties } from 'react';
import type { TerminalShellOption } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Icon, Tooltip, cx, useDismiss } from '../ui';

export interface TerminalMenuProps {
  shellPath: string;
  availableShells: TerminalShellOption[];
  onClear: () => void;
  onCopy: () => void;
  onPaste: () => void;
  onRestart: () => void;
  onSwitchShell: (executable: string) => void;
}

/** Render the terminal pane menu button and dropdown actions. */
export const TerminalMenu = memo(function TerminalMenu({
  shellPath,
  availableShells,
  onClear,
  onCopy,
  onPaste,
  onRestart,
  onSwitchShell,
}: TerminalMenuProps) {
  const { t } = useI18n();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useDismiss(menuOpen, () => setMenuOpen(false));

  return (
    <div ref={menuRef} className="relative shrink-0">
      <Tooltip label={t('terminal.menu')} disabled={menuOpen} side="bottom">
        <button
          type="button"
          aria-label={t('terminal.menu')}
          aria-haspopup="menu"
          aria-expanded={menuOpen}
          onClick={() => setMenuOpen((v) => !v)}
          className={cx(
            'inline-flex h-6 w-6 items-center justify-center rounded-md text-on-surface-variant transition-colors',
            menuOpen
              ? 'bg-surface-container text-on-surface'
              : 'hover:bg-surface-container hover:text-on-surface',
          )}
        >
          <Icon name="menu" size={16} />
        </button>
      </Tooltip>

      {menuOpen && (
        <div
          role="menu"
          style={{ '--tobi-origin': 'top right', '--tobi-enter-y': '-6px' } as CSSProperties}
          className="tobi-popover-in app-no-drag absolute right-0 top-7 z-40 w-56 rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-popover"
        >
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setMenuOpen(false);
              onClear();
            }}
            className="flex w-full items-center gap-2 rounded-md px-2 py-1 text-left font-label text-label-md text-on-surface hover:bg-surface-container"
          >
            <Icon name="clear_all" size={15} className="text-on-surface-variant" />
            <span>{t('terminal.clear')}</span>
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setMenuOpen(false);
              onCopy();
            }}
            className="flex w-full items-center gap-2 rounded-md px-2 py-1 text-left font-label text-label-md text-on-surface hover:bg-surface-container"
          >
            <Icon name="content_copy" size={15} className="text-on-surface-variant" />
            <span>{t('terminal.copy')}</span>
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setMenuOpen(false);
              onPaste();
            }}
            className="flex w-full items-center gap-2 rounded-md px-2 py-1 text-left font-label text-label-md text-on-surface hover:bg-surface-container"
          >
            <Icon name="content_paste" size={15} className="text-on-surface-variant" />
            <span>{t('terminal.paste')}</span>
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setMenuOpen(false);
              onRestart();
            }}
            className="flex w-full items-center gap-2 rounded-md px-2 py-1 text-left font-label text-label-md text-on-surface hover:bg-surface-container"
          >
            <Icon name="refresh" size={15} className="text-on-surface-variant" />
            <span>{t('terminal.restart')}</span>
          </button>

          {availableShells.length > 0 && (
            <>
              <div className="my-1 border-t border-hairline" />
              <div className="px-2 py-1 font-label text-label-sm text-on-surface-variant">
                {t('terminal.switchShell')}
              </div>
              {availableShells.map((sh) => {
                const isCur = sh.executable === shellPath;
                return (
                  <button
                    key={sh.executable}
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      onSwitchShell(sh.executable);
                    }}
                    className="flex w-full items-center justify-between gap-2 rounded-md px-2 py-1 text-left font-label text-label-md text-on-surface hover:bg-surface-container"
                  >
                    <span className="truncate">{sh.label}</span>
                    {isCur && <Icon name="check" size={14} className="shrink-0 text-primary" />}
                  </button>
                );
              })}
            </>
          )}
        </div>
      )}
    </div>
  );
});
