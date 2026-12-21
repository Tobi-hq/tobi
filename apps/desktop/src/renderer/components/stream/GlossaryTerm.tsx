/**
 * Inline glossary / term annotation trigger with floating popover explanation.
 */
import { memo, useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useI18n } from '../../i18n';
import { cx } from '../ui';

interface GlossaryTermProps {
  term: string;
  explanation: string;
  children: ReactNode;
}

const POPOVER_MAX_WIDTH = 320;
const VIEWPORT_MARGIN = 12;
const GAP = 8;

export const GlossaryTerm = memo(function GlossaryTerm({
  term,
  explanation,
  children,
}: GlossaryTermProps) {
  const { t } = useI18n();
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);
  const hoverTimerRef = useRef<number | null>(null);
  const closeTimerRef = useRef<number | null>(null);

  const [open, setOpen] = useState(false);
  const [pinned, setPinned] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number; above: boolean } | null>(null);

  const clearTimers = useCallback(() => {
    if (hoverTimerRef.current !== null) {
      window.clearTimeout(hoverTimerRef.current);
      hoverTimerRef.current = null;
    }
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
  }, []);

  const updatePosition = useCallback(() => {
    const el = triggerRef.current;
    if (!el || typeof window === 'undefined') return;
    const rect = el.getBoundingClientRect();
    const popW = Math.min(POPOVER_MAX_WIDTH, window.innerWidth - VIEWPORT_MARGIN * 2);
    const popH = popoverRef.current?.offsetHeight || 112;
    const spaceBelow = window.innerHeight - rect.bottom;
    const above = spaceBelow < popH + GAP + VIEWPORT_MARGIN && rect.top > popH + GAP + VIEWPORT_MARGIN;
    const top = above ? Math.max(VIEWPORT_MARGIN, rect.top - popH - GAP) : rect.bottom + GAP;
    const idealLeft = rect.left + rect.width / 2 - popW / 2;
    const left = Math.max(
      VIEWPORT_MARGIN,
      Math.min(idealLeft, window.innerWidth - popW - VIEWPORT_MARGIN),
    );
    setPos({ top, left, above });
  }, []);

  useEffect(() => {
    if (!open) return;
    updatePosition();
    const raf = window.requestAnimationFrame(updatePosition);
    const onScrollOrResize = () => updatePosition();
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false);
        setPinned(false);
      }
    };
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (
        target &&
        !triggerRef.current?.contains(target) &&
        !popoverRef.current?.contains(target)
      ) {
        setOpen(false);
        setPinned(false);
      }
    };
    window.addEventListener('resize', onScrollOrResize);
    window.addEventListener('scroll', onScrollOrResize, true);
    window.addEventListener('keydown', onKeyDown);
    document.addEventListener('mousedown', onPointerDown);
    return () => {
      window.cancelAnimationFrame(raf);
      window.removeEventListener('resize', onScrollOrResize);
      window.removeEventListener('scroll', onScrollOrResize, true);
      window.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('mousedown', onPointerDown);
    };
  }, [open, updatePosition]);

  useEffect(() => () => clearTimers(), [clearTimers]);

  const scheduleOpen = () => {
    clearTimers();
    if (open) return;
    hoverTimerRef.current = window.setTimeout(() => {
      setOpen(true);
    }, 120);
  };

  const scheduleClose = () => {
    clearTimers();
    if (pinned) return;
    closeTimerRef.current = window.setTimeout(() => {
      setOpen(false);
    }, 180);
  };

  const handleToggleClick = (e: React.MouseEvent) => {
    e.stopPropagation();
    clearTimers();
    if (open && pinned) {
      setOpen(false);
      setPinned(false);
    } else {
      setOpen(true);
      setPinned(true);
    }
  };

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        aria-expanded={open}
        aria-label={t('stream.glossaryAria', { term })}
        onClick={handleToggleClick}
        onMouseEnter={scheduleOpen}
        onMouseLeave={scheduleClose}
        className={cx(
          'inline cursor-pointer border-b border-dotted p-0 text-left font-inherit transition-colors',
          open
            ? 'border-primary text-primary'
            : 'border-outline-variant text-inherit hover:border-primary',
        )}
      >
        {children}
        <sup className="ml-rel-tight select-none font-label text-[0.72em] font-medium text-on-surface-variant">
          ?
        </sup>
      </button>

      {open &&
        typeof document !== 'undefined' &&
        createPortal(
          <div
            ref={popoverRef}
            role="dialog"
            aria-label={term}
            onMouseEnter={clearTimers}
            onMouseLeave={scheduleClose}
            style={{
              position: 'fixed',
              top: pos?.top ?? -9999,
              left: pos?.left ?? -9999,
              maxWidth: POPOVER_MAX_WIDTH,
              zIndex: 120,
            }}
            className="w-max min-w-[220px] rounded-xl border border-hairline bg-surface-container-high p-3 text-on-surface shadow-lg backdrop-blur-md"
          >
            <div className="font-body text-body-sm leading-relaxed text-on-surface">
              <span className="font-semibold text-on-surface">{term}</span>
              <span className="text-on-surface-variant">{` — ${explanation}`}</span>
            </div>
          </div>,
          document.body,
        )}
    </>
  );
});
