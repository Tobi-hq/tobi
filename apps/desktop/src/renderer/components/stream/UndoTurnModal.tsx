/**
 * Confirmation modal for `turn.rollback` with file-change preview and optional
 * workspace checkpoint restoration.
 */
import { memo, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import type { TurnRollbackPreviewResult } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, Icon, IconButton, ScrollArea, useBackgroundRecede, useRegisterModalHost } from '../ui';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

interface Props {
  open: boolean;
  loading: boolean;
  busy: boolean;
  preview: TurnRollbackPreviewResult | null;
  error?: string | null;
  onCancel: () => void;
  onConfirm: (restoreWorkspace: boolean) => void;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders the modal dialog confirming turn rollback and optional workspace file restore. */
export const UndoTurnModal = memo(function UndoTurnModal({
  open,
  loading,
  busy,
  preview,
  error,
  onCancel,
  onConfirm,
}: Props) {
  const { t } = useI18n();
  const hasFileChanges = Boolean(preview?.has_checkpoint && preview?.has_file_changes);
  const [restoreFiles, setRestoreFiles] = useState(hasFileChanges);
  const portalHostRef = useRef<HTMLDivElement>(null);

  useBackgroundRecede(open);
  useRegisterModalHost(open, portalHostRef);

  useEffect(() => {
    setRestoreFiles(Boolean(preview?.has_checkpoint && preview?.has_file_changes));
  }, [preview?.has_checkpoint, preview?.has_file_changes, preview?.target_turn_id]);

  useEffect(() => {
    if (!open) return undefined;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) {
        e.preventDefault();
        onCancel();
      } else if (
        e.key === 'Enter' &&
        !loading &&
        !busy &&
        !e.shiftKey &&
        !e.ctrlKey &&
        !e.metaKey &&
        !e.altKey
      ) {
        const tag = (e.target as HTMLElement | null)?.tagName?.toLowerCase();
        if (tag === 'button') return;
        e.preventDefault();
        onConfirm(hasFileChanges ? restoreFiles : false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [busy, hasFileChanges, loading, onCancel, onConfirm, open, restoreFiles]);

  if (!open || typeof document === 'undefined') return null;

  const changedFiles = preview?.changed_files ?? [];

  return createPortal(
    <div
      ref={portalHostRef}
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget && !busy) onCancel();
      }}
      className="tobi-backdrop-in fixed inset-0 z-50 flex items-center justify-center bg-inverse-surface/35 backdrop-blur-[2px] p-4 app-no-drag"
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={t('undo.title')}
        className="tobi-dialog-in flex w-full max-w-md flex-col gap-gutter-md rounded-2xl border border-hairline bg-surface-container-lowest p-gutter-md shadow-popover"
      >
        <div className="flex items-center justify-between gap-gutter-sm">
          <h3 className="font-title text-title-md text-on-surface">{t('undo.title')}</h3>
          <IconButton
            icon="close"
            label={t('common.close')}
            onClick={() => {
              if (!busy) onCancel();
            }}
          />
        </div>

        {loading ? (
          <div className="flex items-center gap-gutter-xs py-2 text-on-surface-variant">
            <Icon name="progress_activity" size={15} spin />
            <span className="font-body text-body-md">{t('undo.checking')}</span>
          </div>
        ) : (
          <div className="flex flex-col gap-gutter-sm">
            <p className="font-body text-body-md text-on-surface-variant">
              {hasFileChanges
                ? t('undo.willRevertFiles', { count: changedFiles.length })
                : t('undo.noCodeChanges')}
            </p>

            {hasFileChanges && changedFiles.length > 0 && (
              <ScrollArea
                axis="y"
                variant="compact"
                className="rounded-lg border border-hairline bg-surface-container-low/60"
                viewportClassName="max-h-36 px-inset-sm py-inset-xs flex flex-col gap-rel-tight"
              >
                {changedFiles.slice(0, 12).map((cf) => (
                  <div key={`${cf.status}:${cf.path}`} className="flex items-center gap-2 font-code text-code-sm">
                    <span
                      className={
                        cf.status === 'D'
                          ? 'text-status-add font-semibold w-3'
                          : cf.status === 'A'
                            ? 'text-error font-semibold w-3'
                            : 'text-on-surface-variant font-semibold w-3'
                      }
                    >
                      {cf.status === 'A' ? '−' : cf.status === 'D' ? '+' : 'M'}
                    </span>
                    <span className="truncate text-on-surface">{cf.path}</span>
                  </div>
                ))}
                {changedFiles.length > 12 && (
                  <span className="font-label text-label-sm text-on-surface-variant">
                    +{changedFiles.length - 12}
                  </span>
                )}
              </ScrollArea>
            )}

            <label
              className={`flex items-center gap-2 select-none ${
                hasFileChanges ? 'cursor-pointer text-on-surface' : 'cursor-not-allowed opacity-60 text-on-surface-variant'
              }`}
            >
              <input
                type="checkbox"
                checked={hasFileChanges ? restoreFiles : false}
                disabled={!hasFileChanges || busy}
                onChange={(e) => setRestoreFiles(e.target.checked)}
                className="h-4 w-4 rounded border-outline-variant accent-primary"
              />
              <span className="font-label text-label-md">{t('undo.restoreFiles')}</span>
            </label>
          </div>
        )}

        {error && <p className="font-body text-body-sm text-error">{error}</p>}

        <div className="flex items-center justify-end gap-gutter-xs pt-1">
          <Button variant="ghost" size="md" disabled={busy} onClick={onCancel}>
            {t('common.cancel')}
          </Button>
          <Button
            variant="primary"
            size="md"
            loading={busy}
            disabled={loading || busy}
            onClick={() => onConfirm(hasFileChanges ? restoreFiles : false)}
          >
            {t('undo.confirmEnter')}
          </Button>
        </div>
      </div>
    </div>,
    document.body,
  );
});
