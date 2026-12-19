/**
 * overlays — shared portal `Modal`, frameless `WindowControls`, `EmptyState`,
 * and confirmation `ConfirmDialog` components.
 */
import { memo, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import {
  computeClampedOrigin,
  getLastClickPoint,
  useAnimatedPresence,
  useBackgroundRecede,
  useRegisterModalHost,
  type ClickPoint,
} from './motion';
import { NotificationBell } from './NotificationCenter';
import { Icon, IconButton, Tooltip, cx } from './primitives';
import { ScrollArea } from './scroll';

/** Accessible centered or click-origin preview modal dialog rendered into `document.body`. */
export const Modal = memo(function Modal({
  open,
  onClose,
  title,
  subtitle,
  icon,
  children,
  width = 'max-w-lg',
  headerExtra,
  footer,
  variant = 'centered',
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  icon?: string;
  children: ReactNode;
  width?: string;
  headerExtra?: ReactNode;
  footer?: ReactNode;
  variant?: 'centered' | 'preview';
}) {
  const ref = useRef<HTMLDivElement>(null);
  const portalHostRef = useRef<HTMLDivElement>(null);
  const [bodyScrolled, setBodyScrolled] = useState(false);
  const { mounted, state } = useAnimatedPresence(open, 150);
  const clickPtRef = useRef<ClickPoint | null>(null);
  const [previewOrigin, setPreviewOrigin] = useState<string>('center center');

  useBackgroundRecede(open);
  useRegisterModalHost(mounted && open, portalHostRef);

  useEffect(() => {
    if (open && variant === 'preview') {
      clickPtRef.current = getLastClickPoint();
    }
  }, [open, variant]);

  useLayoutEffect(() => {
    if (!mounted || !open || variant !== 'preview') {
      if (!mounted) setPreviewOrigin('center center');
      return;
    }
    const el = ref.current;
    if (!el) return;
    setPreviewOrigin(computeClampedOrigin(el.getBoundingClientRect(), clickPtRef.current));
  }, [mounted, open, variant]);

  useEffect(() => {
    if (!open) {
      setBodyScrolled(false);
      return;
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!mounted || typeof document === 'undefined') return null;

  const isExiting = state === 'exiting';
  const dialogClass = isExiting
    ? 'tobi-dialog-out'
    : variant === 'preview'
      ? 'tobi-preview-in'
      : 'tobi-dialog-in';

  return createPortal(
    <div
      ref={portalHostRef}
      className={cx(
        'fixed inset-0 z-50 flex items-center justify-center bg-inverse-surface/35 backdrop-blur-[2px] p-float-edge app-no-drag',
        isExiting ? 'tobi-backdrop-out' : 'tobi-backdrop-in',
      )}
      onMouseDown={(e) => {
        if (!isExiting && e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        style={variant === 'preview' && !isExiting ? { transformOrigin: previewOrigin } : undefined}
        className={cx(
          'w-full rounded-2xl border border-hairline bg-surface-container-lowest shadow-popover',
          'flex max-h-[calc(100vh-32px)] flex-col overflow-hidden',
          dialogClass,
          width,
        )}
      >
        <div
          className={cx(
            'flex shrink-0 items-center justify-between gap-rel-sibling px-inset-md py-inset-sm border-b transition-[border-color,box-shadow] duration-state-change ease-state-change',
            bodyScrolled
              ? 'border-outline-variant shadow-[0_1px_0_var(--hairline)]'
              : 'border-hairline',
          )}
        >
          <div className="flex items-center gap-rel-related min-w-0">
            {icon && <Icon name={icon} size={16} className="text-on-surface-variant" />}
            <div className="flex flex-col min-w-0">
              <span className="font-title text-title-md text-on-surface truncate">{title}</span>
              {subtitle && (
                <span className="font-body text-body-sm text-on-surface-variant truncate">
                  {subtitle}
                </span>
              )}
            </div>
          </div>
          <div
            className={cx(
              'flex items-center gap-rel-tight shrink-0',
              variant === 'preview' && !isExiting && 'tobi-preview-btn',
            )}
          >
            {headerExtra}
            <IconButton icon="close" label="Close modal" onClick={onClose} size={16} />
          </div>
        </div>
        <ScrollArea
          axis="y"
          onScroll={(e) => setBodyScrolled(e.currentTarget.scrollTop > 2)}
          className="flex min-h-0 flex-1 flex-col"
          viewportClassName="flex min-h-0 flex-1 flex-col gap-rel-group p-inset-md"
        >
          {children}
        </ScrollArea>
        {footer && (
          <div className="flex shrink-0 items-center justify-end gap-rel-related border-t border-hairline px-inset-md py-inset-sm">
            {footer}
          </div>
        )}
      </div>
    </div>,
    document.body,
  );
});

// ---------------------------------------------------------------------------
// Window chrome (frameless title bar controls).
// ---------------------------------------------------------------------------

/** Return true when running inside the macOS Electron app (native top-left traffic lights). */
export function isMacDesktop(): boolean {
  return typeof window !== 'undefined' && window.tobi?.platform === 'darwin';
}

/** Return 'win32' | 'darwin' | 'linux' for OS-specific UI choices (Electron bridge first, UA fallback). */
export function getHostPlatform(): 'win32' | 'darwin' | 'linux' {
  const p = typeof window !== 'undefined' ? window.tobi?.platform : undefined;
  if (p === 'win32' || p === 'darwin' || p === 'linux') return p;
  if (typeof navigator !== 'undefined') {
    const ua = `${navigator.platform ?? ''} ${navigator.userAgent ?? ''}`.toLowerCase();
    if (ua.includes('win')) return 'win32';
    if (ua.includes('mac')) return 'darwin';
  }
  return 'linux';
}

/** Frameless titlebar controls (NotificationBell, Minimize, Maximize/Restore, Close). */
export function WindowControls({ showNotifications = true }: { showNotifications?: boolean } = {}) {
  const macDesktop = isMacDesktop();
  const [maximized, setMaximized] = useState(false);

  useEffect(() => {
    if (macDesktop) return;
    let alive = true;
    void window.tobi?.windowIsMaximized?.().then((v) => {
      if (alive) setMaximized(Boolean(v));
    });
    const off = window.tobi?.onWindowMaximizedChange?.((v) => setMaximized(v));
    return () => {
      alive = false;
      off?.();
    };
  }, [macDesktop]);

  if (macDesktop) {
    if (!showNotifications) return null;
    return (
      <div className="flex shrink-0 items-center gap-rel-tight pr-inset-xs app-no-drag">
        <NotificationBell />
      </div>
    );
  }

  const onMin = () => void window.tobi?.windowMinimize?.();
  const onMax = () => void window.tobi?.windowToggleMaximize?.();
  const onClose = () => void window.tobi?.windowClose?.();

  // Caption buttons match IconButton's 32x32 rounded-md (8px) geometry for uniform toolbar rhythm.
  const base =
    'app-no-drag inline-flex h-8 w-8 items-center justify-center rounded-md transition-colors duration-state-change ease-state-change';

  return (
    <>
      <span aria-hidden="true" className="tobi-win-controls-spacer hidden shrink-0" />
      <div className="tobi-win-controls flex shrink-0 items-center gap-rel-tight pr-inset-xs app-no-drag">
      {showNotifications && <NotificationBell />}
      <Tooltip label="Minimize" side="bottom">
        <button
          type="button"
          aria-label="Minimize window"
          onClick={onMin}
          className={cx(base, 'text-on-surface-variant hover:text-on-surface hover:bg-surface-container')}
        >
          <Icon name="remove" size={16} weight={375} animated={false} />
        </button>
      </Tooltip>
      <Tooltip label={maximized ? 'Restore' : 'Maximize'} side="bottom">
        <button
          type="button"
          aria-label={maximized ? 'Restore window' : 'Maximize window'}
          onClick={onMax}
          className={cx(base, 'text-on-surface-variant hover:text-on-surface hover:bg-surface-container')}
        >
          {/* filter_none draws the overlapping-squares "restore" glyph. */}
          <Icon name={maximized ? 'filter_none' : 'crop_square'} size={15} weight={375} animated={false} />
        </button>
      </Tooltip>
      <Tooltip label="Close" side="bottom">
        <button
          type="button"
          aria-label="Close window"
          onClick={onClose}
          className={cx(base, 'text-on-surface-variant hover:bg-error-container hover:text-on-error-container')}
        >
          <Icon name="close" size={16} weight={375} animated={false} />
        </button>
      </Tooltip>
    </div>
    </>
  );
}

// ---------------------------------------------------------------------------
// Empty state
// ---------------------------------------------------------------------------

export type EmptyStateSize = 'page' | 'card' | 'row' | 'menu';

/**
 * Multi-size empty-state placeholder (`page` | `card` | `row` | `menu`) with
 * optional inline SVG wireframe, secondary action, `aria-live="polite"`, and
 * collapsible raw error details.
 */
export function EmptyState({
  icon,
  illustration,
  title,
  description,
  action,
  secondaryAction,
  size = 'page',
  live = false,
  details,
  detailsLabel = 'Details',
}: {
  icon?: string;
  illustration?: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
  secondaryAction?: ReactNode;
  size?: EmptyStateSize;
  live?: boolean;
  details?: string;
  detailsLabel?: string;
}) {
  const [showDetails, setShowDetails] = useState(false);
  const liveProps = live ? ({ role: 'status', 'aria-live': 'polite' } as const) : {};

  if (size === 'menu') {
    return (
      <div
        {...liveProps}
        className="px-2 py-2 font-body text-body-sm text-on-surface-variant"
      >
        {title}
      </div>
    );
  }

  if (size === 'row') {
    return (
      <div
        {...liveProps}
        className="flex items-center justify-between gap-2 py-1 font-body text-body-sm text-on-surface-variant"
      >
        <span className="min-w-0 truncate">{title}</span>
        {action && <div className="shrink-0">{action}</div>}
      </div>
    );
  }

  if (size === 'card') {
    return (
      <div
        {...liveProps}
        className="flex items-center justify-between gap-3 rounded-xl bg-surface-container-low/60 p-3"
      >
        <div className="flex min-w-0 items-center gap-3">
          {icon && (
            <div
              aria-hidden="true"
              className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-[#7a869d]/15 text-[#7a869d] dark:bg-[#9aa4b8]/18 dark:text-[#9aa4b8]"
            >
              <Icon name={icon} size={22} />
            </div>
          )}
          <span className="min-w-0 truncate font-label text-label-md text-on-surface">
            {title}
          </span>
        </div>
        {action && <div className="shrink-0">{action}</div>}
      </div>
    );
  }

  return (
    <div
      {...liveProps}
      className="tobi-view-in flex flex-col items-center justify-center gap-gutter-sm py-gutter-xl text-center"
    >
      {illustration ? (
        illustration
      ) : icon ? (
        <div
          aria-hidden="true"
          className="flex h-12 w-12 items-center justify-center rounded-xl bg-[#7a869d]/14 text-[#7a869d] dark:bg-[#9aa4b8]/18 dark:text-[#9aa4b8]"
        >
          <Icon name={icon} size={26} />
        </div>
      ) : null}
      <div className="flex flex-col items-center gap-gutter-2xs">
        <span className="font-title text-title-md text-on-surface">{title}</span>
        {description && (
          <span className="max-w-sm font-body text-body-sm text-on-surface-variant">
            {description}
          </span>
        )}
      </div>
      {(action || secondaryAction) && (
        <div className="flex flex-wrap items-center justify-center gap-gutter-xs pt-1">
          {action}
          {secondaryAction}
        </div>
      )}
      {details && (
        <div className="flex max-w-md flex-col items-center gap-1 pt-1">
          <button
            type="button"
            onClick={() => setShowDetails((v) => !v)}
            className="font-label text-label-sm text-on-surface-variant hover:text-on-surface hover:underline"
          >
            {detailsLabel}
          </button>
          {showDetails && (
            <pre className="max-h-28 max-w-full overflow-auto rounded-lg bg-surface-container-low p-2 text-left font-code text-code-sm text-on-surface-variant whitespace-pre-wrap break-all">
              {details}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Confirmation modal dialog
// ---------------------------------------------------------------------------

/** Accessible confirmation modal with primary/danger tone and busy lock state. */
export const ConfirmDialog = memo(function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel,
  cancelLabel,
  tone = 'primary',
  busy = false,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  description: string;
  confirmLabel: string;
  cancelLabel: string;
  tone?: 'primary' | 'danger';
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const portalHostRef = useRef<HTMLDivElement>(null);
  const { mounted, state } = useAnimatedPresence(open, 150);
  useBackgroundRecede(open);
  useRegisterModalHost(mounted && open, portalHostRef);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) onCancel();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [busy, onCancel, open]);

  if (!mounted || typeof document === 'undefined') return null;
  const isExiting = state === 'exiting';

  return createPortal(
    <div
      ref={portalHostRef}
      className={cx(
        'fixed inset-0 z-[120] flex items-center justify-center bg-black/30 p-4 app-no-drag',
        isExiting ? 'tobi-backdrop-out' : 'tobi-backdrop-in',
      )}
      onMouseDown={(e) => {
        if (!isExiting && e.target === e.currentTarget && !busy) onCancel();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className={cx(
          'w-full max-w-[420px] rounded-2xl border border-hairline bg-surface-container-lowest p-6 shadow-popover',
          isExiting ? 'tobi-dialog-out' : 'tobi-dialog-in',
        )}
      >
        <div className="flex items-center justify-between gap-3">
          <h2 className="font-title text-title-md text-on-surface">{title}</h2>
          <button
            type="button"
            aria-label={cancelLabel}
            disabled={busy}
            onClick={onCancel}
            className="inline-flex h-8 w-8 items-center justify-center rounded-full text-on-surface-variant transition-[background-color,color,transform] duration-press ease-press active:scale-[0.94] hover:bg-surface-container hover:text-on-surface disabled:opacity-40"
          >
            <Icon name="close" size={18} />
          </button>
        </div>

        <p className="mt-3 font-body text-body-md leading-relaxed text-on-surface-variant">
          {description}
        </p>

        <div className="mt-6 flex items-center justify-end gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={onCancel}
            className="rounded-full bg-surface-container px-4 py-2 font-label text-label-md text-on-surface transition-[background-color,transform] duration-press ease-press active:translate-y-[1px] hover:bg-surface-container-high disabled:opacity-40"
          >
            {cancelLabel}
          </button>
          <button
            type="button"
            autoFocus
            disabled={busy}
            onClick={onConfirm}
            className={cx(
              'rounded-full px-5 py-2 font-label text-label-md transition-[opacity,transform] duration-press ease-press active:translate-y-[1px] disabled:opacity-50',
              tone === 'danger'
                ? 'bg-error text-on-error hover:opacity-90'
                : 'bg-primary text-on-primary hover:opacity-90',
            )}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
});

// ---------------------------------------------------------------------------
// Horizontal sidebar / workbench resize hook (pointer-capture + anti-stick)
// ---------------------------------------------------------------------------
