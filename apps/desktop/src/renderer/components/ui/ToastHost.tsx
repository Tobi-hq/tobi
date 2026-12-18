/**
 * ToastHost — top-center morphing toast pill supporting width-measured phase
 * transitions, pause-on-hover/focus, swipe dismissal, and modal-host portaling.
 */
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type TouchEvent,
} from 'react';
import { createPortal } from 'react-dom';
import { useI18n } from '../../i18n';
import type { ToastEntry } from './feedbackTypes';
import { useActiveModalHost, useAnimatedPresence } from './motion';
import { Icon, cx } from './primitives';
import { ToastIconTile } from './ToastRings';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

interface ToastHostProps {
  toast: ToastEntry | null;
  paused: boolean;
  onPausedChange: (paused: boolean) => void;
  onAction: (entry: ToastEntry) => void;
  onDismiss: (id: string) => void;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

/** Renders the active top-center toast pill inside the top layer or active modal. */
export function ToastHost({
  toast,
  paused,
  onPausedChange,
  onAction,
  onDismiss,
}: ToastHostProps) {
  const { t } = useI18n();
  const activeModalHost = useActiveModalHost();
  const popoverRef = useRef<HTMLDivElement>(null);
  const measureRef = useRef<HTMLDivElement>(null);
  const hoverStateRef = useRef(false);
  const focusStateRef = useRef(false);
  const touchStartXRef = useRef<number | null>(null);
  const [swipeDx, setSwipeDx] = useState(0);

  const lastEntryRef = useRef<ToastEntry | null>(null);
  const prevPhaseSnapshotRef = useRef<{ id: string; phase: number; entry: ToastEntry } | null>(
    null,
  );
  const [outgoingPhase, setOutgoingPhase] = useState<ToastEntry | null>(null);
  const [containerWidth, setContainerWidth] = useState<number | undefined>(undefined);
  const [wrapMessage, setWrapMessage] = useState(false);

  if (toast) lastEntryRef.current = toast;

  const presence = useAnimatedPresence(Boolean(toast), 220);
  const display = toast ?? (presence.mounted ? lastEntryRef.current : null);

  useEffect(() => {
    if (!toast) {
      setOutgoingPhase(null);
      prevPhaseSnapshotRef.current = null;
      return undefined;
    }
    const prev = prevPhaseSnapshotRef.current;
    if (prev && prev.id === toast.id && prev.phase !== toast.phase) {
      setOutgoingPhase(prev.entry);
      const timer = window.setTimeout(() => setOutgoingPhase(null), 210);
      prevPhaseSnapshotRef.current = { id: toast.id, phase: toast.phase, entry: toast };
      return () => window.clearTimeout(timer);
    }
    prevPhaseSnapshotRef.current = { id: toast.id, phase: toast.phase, entry: toast };
    return undefined;
  }, [toast]);

  useLayoutEffect(() => {
    const el = measureRef.current;
    if (!el || !display) {
      if (!presence.mounted) setContainerWidth(undefined);
      return undefined;
    }
    let cancelled = false;
    const measure = () => {
      if (cancelled) return;
      const target = measureRef.current;
      if (!target) return;
      const maxAllowed = Math.min(640, Math.max(240, window.innerWidth - 32));
      const rawW = Math.ceil(target.getBoundingClientRect().width) + 8;
      if (rawW > 8) {
        setWrapMessage(rawW > maxAllowed);
        setContainerWidth(Math.min(rawW, maxAllowed));
      }
    };
    measure();
    const fontSet = typeof document !== 'undefined' ? document.fonts : undefined;
    if (fontSet) {
      void fontSet.ready.then(measure);
      fontSet.addEventListener?.('loadingdone', measure);
      return () => {
        cancelled = true;
        fontSet.removeEventListener?.('loadingdone', measure);
      };
    }
    return () => {
      cancelled = true;
    };
  }, [display, presence.mounted]);

  useEffect(() => {
    setSwipeDx(0);
    touchStartXRef.current = null;
  }, [display?.id]);

  useEffect(() => {
    const clearPause = () => {
      if (!hoverStateRef.current && !focusStateRef.current) return;
      hoverStateRef.current = false;
      focusStateRef.current = false;
      onPausedChange(false);
    };
    if (!toast || !presence.mounted) {
      clearPause();
      return undefined;
    }
    window.addEventListener('blur', clearPause);
    document.documentElement.addEventListener('mouseleave', clearPause);
    return () => {
      window.removeEventListener('blur', clearPause);
      document.documentElement.removeEventListener('mouseleave', clearPause);
    };
  }, [toast, presence.mounted, onPausedChange]);

  const isInteractive = Boolean(display && (display.action || display.kind === 'action'));
  const modalPortalTarget = isInteractive ? activeModalHost : null;

  useEffect(() => {
    const el = popoverRef.current;
    if (!el || modalPortalTarget) return;
    try {
      const pop = el as HTMLElement & { showPopover?: () => void; hidePopover?: () => void };
      if (presence.mounted && display && !el.matches(':popover-open')) pop.showPopover?.();
      else if ((!presence.mounted || !display) && el.matches(':popover-open')) pop.hidePopover?.();
    } catch {
      /* fallback to fixed positioning when browser lacks Popover API */
    }
  }, [presence.mounted, display, modalPortalTarget]);

  if (!presence.mounted || !display) return null;

  const isExiting = presence.state === 'exiting';
  const showClose = display.progressStatus !== 'running';
  const canClickToDismiss = !display.action && display.progressStatus !== 'running';
  const hasControls = Boolean(display.action || showClose);

  const updatePause = () => {
    onPausedChange(hoverStateRef.current || focusStateRef.current);
  };

  const onTouchStart = (e: TouchEvent<HTMLDivElement>) => {
    touchStartXRef.current = e.touches[0]?.clientX ?? null;
  };
  const onTouchMove = (e: TouchEvent<HTMLDivElement>) => {
    if (touchStartXRef.current === null) return;
    const dx = (e.touches[0]?.clientX ?? touchStartXRef.current) - touchStartXRef.current;
    setSwipeDx(dx);
  };
  const onTouchEnd = () => {
    if (Math.abs(swipeDx) > 56) onDismiss(display.id);
    else setSwipeDx(0);
    touchStartXRef.current = null;
  };

  const pillNode = (
    <div
      onMouseEnter={() => {
        hoverStateRef.current = true;
        updatePause();
      }}
      onMouseLeave={() => {
        hoverStateRef.current = false;
        updatePause();
      }}
      onFocusCapture={() => {
        focusStateRef.current = true;
        updatePause();
      }}
      onBlurCapture={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
          focusStateRef.current = false;
          updatePause();
        }
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.stopPropagation();
          onDismiss(display.id);
        }
      }}
      onTouchStart={onTouchStart}
      onTouchMove={onTouchMove}
      onTouchEnd={onTouchEnd}
      onClick={
        canClickToDismiss
          ? (e) => {
              if ((e.target as HTMLElement).closest('button')) return;
              onDismiss(display.id);
            }
          : undefined
      }
      style={{
        width: containerWidth ? `${containerWidth}px` : undefined,
        transform: swipeDx !== 0 ? `translateX(${swipeDx}px)` : undefined,
        opacity: swipeDx !== 0 ? Math.max(0.25, 1 - Math.abs(swipeDx) / 140) : undefined,
      } as CSSProperties}
      className={cx(
        'tobi-toast-surface pointer-events-auto relative min-h-10 max-w-[min(640px,calc(100vw-32px))] rounded-xl py-2 backdrop-blur',
        canClickToDismiss && 'cursor-pointer',
        display.sheen && !isExiting && 'tobi-toast-sheen',
        isExiting ? 'tobi-toast-4a-out' : 'tobi-toast-4a-in',
      )}
    >
      {/* Hidden intrinsic measurer so width morphs smoothly across states */}
      <div
        ref={measureRef}
        aria-hidden="true"
        className={cx(
          'pointer-events-none invisible fixed -left-[10000px] top-0 inline-flex h-10 items-center gap-rel-related whitespace-nowrap border border-transparent pl-inset-xs',
          hasControls ? 'pr-inset-xs' : 'pr-inset-md',
        )}
      >
        <span className="h-6 w-6 shrink-0" />
        <span className="font-label text-[14px] leading-[20px]">{display.message}</span>
        {hasControls && (
          <span className="ml-rel-tight inline-flex items-center gap-rel-tight">
            {display.action && (
              <span className="px-inset-sm font-label text-[13px] font-medium">
                {display.action.label}
              </span>
            )}
            {showClose && <span className="h-7 w-7" />}
          </span>
        )}
      </div>

      {outgoingPhase && (
        <div
          key={`out-${outgoingPhase.phase}`}
          aria-hidden="true"
          className={cx(
            'pointer-events-none absolute inset-0 flex items-center gap-rel-related pl-inset-xs',
            hasControls ? 'pr-inset-xs' : 'pr-inset-md',
          )}
        >
          <ToastIconTile entry={outgoingPhase} paused={paused} animClass="tobi-toast-icon-out" />
          <div className="tobi-toast-morph-out flex min-w-0 flex-1 items-center gap-rel-related">
            <span className="truncate font-label text-[14px] leading-[20px] text-on-surface">
              {outgoingPhase.message}
            </span>
          </div>
        </div>
      )}

      <div
        key={`in-${display.id}-${display.phase}`}
        className={cx(
          'relative flex h-full items-center gap-rel-related pl-inset-xs',
          hasControls ? 'pr-inset-xs' : 'pr-inset-md',
        )}
      >
        <div className="relative h-6 w-6 shrink-0">
          <ToastIconTile
            entry={display}
            paused={paused}
            animClass={display.phase > 0 ? 'tobi-toast-icon-in' : undefined}
          />
        </div>

        <div
          className={cx(
            'flex min-w-0 flex-1 items-center gap-rel-related',
            display.phase > 0 && 'tobi-toast-morph-in',
          )}
        >
          <span
            className={cx(
              'font-label text-[14px] leading-[20px] text-on-surface',
              wrapMessage ? '[overflow-wrap:anywhere]' : 'whitespace-nowrap',
            )}
          >
            {display.message}
          </span>

          {hasControls && (
            <div className="ml-rel-tight flex shrink-0 items-center gap-rel-tight">
              {display.action && (
                <button
                  type="button"
                  onClick={() => onAction(display)}
                  className="rounded-[calc(var(--radius-xl)-6px)] h-7 px-inset-sm font-label text-[13px] font-medium text-primary transition-colors hover:bg-primary/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                >
                  {display.action.label}
                </button>
              )}
              {showClose && (
                <button
                  type="button"
                  aria-label={t('common.dismiss')}
                  onClick={() => onDismiss(display.id)}
                  className="inline-flex h-7 w-7 items-center justify-center rounded-[calc(var(--radius-xl)-6px)] text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                >
                  <Icon name="close" size={14} />
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );

  if (modalPortalTarget) {
    return createPortal(
      <div className="pointer-events-none fixed top-[60px] left-1/2 z-[140] -translate-x-1/2 app-no-drag">
        {pillNode}
      </div>,
      modalPortalTarget,
    );
  }

  return (
    <div
      ref={popoverRef}
      {...({ popover: 'manual' } as Record<string, string>)}
      className="tobi-top-layer tobi-toast-layer pointer-events-none z-[125] app-no-drag"
    >
      {pillNode}
    </div>
  );
}
