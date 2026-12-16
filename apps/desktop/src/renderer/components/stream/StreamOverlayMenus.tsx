/**
 * Portal overlay menus for `StreamView`: floating text-selection pill
 * (`Quote Ctrl+L | Side question Ctrl+E`) and message right-click context menu.
 */
import { memo, type CSSProperties, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { useI18n } from '../../i18n';
import { Icon, Tooltip, cx, type useSafeSubmenu } from '../ui';
import { StreamMenuItem } from './PromptBubble';
import { downloadBlob, downloadShareImage } from './shareImage';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface SelectionPillState {
  text: string;
  markdown?: string;
  x: number;
  y: number;
  above: boolean;
}

export interface StreamContextMenuState {
  x: number;
  y: number;
  selectedText: string;
  fullText: string;
  promptText: string;
}

// ---------------------------------------------------------------------------
// SelectionFloatingBar
// ---------------------------------------------------------------------------

/** Renders the floating selection pill above/below highlighted stream text. */
export const SelectionFloatingBar = memo(function SelectionFloatingBar({
  selectionPill,
  pillRef,
  onQuoteText,
  onSideQuestion,
  onClearSelection,
}: {
  selectionPill: SelectionPillState;
  pillRef: RefObject<HTMLDivElement>;
  onQuoteText?: (quotedText: string) => void;
  onSideQuestion?: (quotedText: string) => void;
  onClearSelection: () => void;
}) {
  const { t } = useI18n();
  if (typeof document === 'undefined') return null;

  return createPortal(
    <div
      ref={pillRef}
      role="toolbar"
      aria-label={t('stream.quote')}
      style={{
        position: 'fixed',
        left: selectionPill.x,
        top: selectionPill.y,
        transform: selectionPill.above
          ? 'translate(-50%, -100%)'
          : 'translate(-50%, 0)',
      }}
      className="app-no-drag z-[80] w-max whitespace-nowrap"
    >
      <div className="tobi-toolbar-surface tobi-toolbar-material inline-flex items-center overflow-hidden rounded-full border border-hairline bg-surface-container-lowest shadow-popover">
        <div className="tobi-toolbar-content inline-flex items-center">
          <button
            type="button"
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => {
              void navigator.clipboard?.writeText(selectionPill.markdown || selectionPill.text);
              window.getSelection()?.removeAllRanges();
              onClearSelection();
            }}
            className="tobi-toolbar-btn inline-flex shrink-0 items-center gap-1 whitespace-nowrap px-3 py-1 font-label text-label-md text-on-surface transition-colors hover:bg-surface-container"
          >
            <Icon name="content_copy" size={13} />
            <span>{t('stream.copy')}</span>
          </button>
          <span className="h-4 w-px shrink-0 bg-hairline" />
          <button
            type="button"
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => {
              onQuoteText?.(selectionPill.text);
              window.getSelection()?.removeAllRanges();
              onClearSelection();
            }}
            className="tobi-toolbar-btn inline-flex shrink-0 items-center gap-1 whitespace-nowrap px-3 py-1 font-label text-label-md text-on-surface transition-colors hover:bg-surface-container"
          >
            <span>{t('stream.quote')}</span>
            <span className="font-code text-code-sm text-on-surface-variant">Ctrl+L</span>
          </button>
          <span className="h-4 w-px shrink-0 bg-hairline" />
          <button
            type="button"
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => {
              onSideQuestion?.(selectionPill.text);
              window.getSelection()?.removeAllRanges();
              onClearSelection();
            }}
            className="tobi-toolbar-btn inline-flex shrink-0 items-center gap-1 whitespace-nowrap px-3 py-1 font-label text-label-md text-on-surface transition-colors hover:bg-surface-container"
          >
            <span>{t('stream.sideQuestion')}</span>
            <span className="font-code text-code-sm text-on-surface-variant">Ctrl+E</span>
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
});

// ---------------------------------------------------------------------------
// MessageContextMenu
// ---------------------------------------------------------------------------

/** Renders the right-click message context menu with quote, side-question, and share submenu. */
export const MessageContextMenu = memo(function MessageContextMenu({
  ctxMenu,
  ctxMenuRef,
  threadTitle,
  shareSubmenu,
  onClose,
  onQuoteText,
  onSideQuestion,
  onViewChanges,
}: {
  ctxMenu: StreamContextMenuState;
  ctxMenuRef: RefObject<HTMLDivElement>;
  threadTitle?: string;
  shareSubmenu: ReturnType<typeof useSafeSubmenu>;
  onClose: () => void;
  onQuoteText?: (quotedText: string) => void;
  onSideQuestion?: (quotedText: string) => void;
  onViewChanges?: () => void;
}) {
  const { t } = useI18n();
  if (typeof document === 'undefined') return null;

  const ctxMenuW = 212;
  const ctxMenuH = 228;
  const ctxLeft = Math.min(Math.max(16, ctxMenu.x), window.innerWidth - ctxMenuW - 16);
  const ctxTop = Math.min(Math.max(16, ctxMenu.y), window.innerHeight - ctxMenuH - 16);
  const ctxSubLeft = ctxLeft + ctxMenuW + 208 > window.innerWidth;

  return createPortal(
    <div
      ref={ctxMenuRef}
      role="menu"
      style={{
        position: 'fixed',
        left: ctxLeft,
        top: ctxTop,
        width: ctxMenuW,
        '--tobi-origin': 'top left',
        '--tobi-enter-y': '-6px',
      } as CSSProperties}
      className="tobi-popover-in app-no-drag z-[100] rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-popover"
    >
      <Tooltip label={t('stream.copy')} className="w-full">
        <button
          type="button"
          role="menuitem"
          aria-label={t('stream.copy')}
          onMouseEnter={shareSubmenu.onSiblingEnter}
          onMouseMove={shareSubmenu.onSiblingMove}
          onClick={() => {
            void navigator.clipboard?.writeText(ctxMenu.selectedText || ctxMenu.fullText);
            onClose();
          }}
          className="flex h-9 w-full items-center justify-center rounded-md bg-surface-container/60 text-on-surface transition-colors hover:bg-surface-container"
        >
          <Icon name="content_copy" size={16} />
        </button>
      </Tooltip>

      <div className="my-1 border-t border-hairline" />

      <StreamMenuItem
        icon="format_quote"
        label={t('stream.quoteFollowUp')}
        onMouseEnter={shareSubmenu.onSiblingEnter}
        onMouseMove={shareSubmenu.onSiblingMove}
        onClick={() => {
          const snippet = ctxMenu.selectedText || ctxMenu.fullText;
          onClose();
          onQuoteText?.(snippet);
        }}
      />
      <StreamMenuItem
        icon="chat_bubble_outline"
        label={t('stream.sideFollowUp')}
        onMouseEnter={shareSubmenu.onSiblingEnter}
        onMouseMove={shareSubmenu.onSiblingMove}
        onClick={() => {
          const snippet = ctxMenu.selectedText || ctxMenu.fullText;
          onClose();
          onSideQuestion?.(snippet);
        }}
      />
      {onViewChanges && (
        <StreamMenuItem
          icon="swap_vert"
          label={t('stream.viewTurnChanges')}
          onMouseEnter={shareSubmenu.onSiblingEnter}
          onMouseMove={shareSubmenu.onSiblingMove}
          onClick={() => {
            onClose();
            onViewChanges();
          }}
        />
      )}

      <div className="relative" {...shareSubmenu.triggerProps}>
        <StreamMenuItem
          icon="ios_share"
          label={t('stream.shareMenu')}
          hasSubmenu
          active={shareSubmenu.open}
          onKeyDown={(e) => shareSubmenu.onTriggerKeyDown(e, ctxSubLeft)}
          onClick={() => shareSubmenu.setOpen((v) => !v)}
        />
        {shareSubmenu.rendered && (
          <div
            className={cx(
              'absolute bottom-0 z-10',
              ctxSubLeft ? 'right-full pr-2' : 'left-full pl-2',
            )}
          >
            <div
              {...shareSubmenu.submenuProps}
              role="menu"
              onKeyDown={(e) => shareSubmenu.onSubmenuKeyDown(e, ctxSubLeft)}
              style={{
                '--tobi-origin': ctxSubLeft ? 'right center' : 'left center',
                '--tobi-enter-x': ctxSubLeft ? '8px' : '-8px',
              } as CSSProperties}
              className={cx(
                'w-48 rounded-lg border border-hairline bg-surface-container-lowest p-1 shadow-popover',
                shareSubmenu.closing ? 'tobi-submenu-out' : 'tobi-submenu-in',
              )}
            >
              <StreamMenuItem
                icon="ios_share"
                label={t('stream.generateShareImage')}
                onClick={() => {
                  const title = threadTitle || 'Tobi';
                  const pTxt = ctxMenu.promptText;
                  const rTxt = ctxMenu.fullText;
                  onClose();
                  downloadShareImage(title, pTxt, rTxt);
                }}
              />
              <StreamMenuItem
                icon="download"
                label={t('stream.exportMarkdown')}
                onClick={() => {
                  const parts: string[] = [];
                  if (threadTitle) parts.push(`# ${threadTitle}`);
                  if (ctxMenu.promptText.trim() && ctxMenu.promptText !== ctxMenu.fullText) {
                    parts.push(`## Prompt\n\n${ctxMenu.promptText.trim()}`);
                  }
                  parts.push(`## Response\n\n${ctxMenu.fullText.trim()}`);
                  const md = parts.join('\n\n') + '\n';
                  onClose();
                  downloadBlob(new Blob([md], { type: 'text/markdown;charset=utf-8' }), 'tobi-turn.md');
                }}
              />
            </div>
          </div>
        )}
      </div>
    </div>,
    document.body,
  );
});
