/**
 * AnchoredPopover — viewport-aware portal popover primitive.
 *
 * Keeps menus and popovers inside the window minus 16px on each side (and
 * clears the 48px sticky header unless inside a modal), flips vertically when
 * preferred side lacks room, shifts horizontally, caps height with internal
 * scrolling, repositions on resize / size change, and closes on outside scroll.
 */
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
  type RefObject,
} from 'react';
import { createPortal } from 'react-dom';
import { useActiveModalHost } from './motion';
import { cx } from './utils';

const VIEWPORT_INSET = 16;
const HEADER_SAFE_TOP = 56;
const DEFAULT_OFFSET = 8;

export interface AnchoredPopoverProps {
  open: boolean;
  anchorRef: RefObject<HTMLElement | null>;
  onClose: () => void;
  preferredSide?: 'bottom' | 'top';
  align?: 'start' | 'end';
  offset?: number;
  role?: 'menu' | 'dialog' | 'listbox';
  ariaLabel?: string;
  className?: string;
  children: ReactNode;
}

interface ComputedLayout {
  left: number;
  top: number;
  maxHeight: number;
  side: 'bottom' | 'top';
  origin: string;
}

function computePopoverLayout(
  anchorRect: DOMRect,
  popRect: { width: number; height: number },
  preferredSide: 'bottom' | 'top',
  align: 'start' | 'end',
  offset: number,
  inModal: boolean,
): ComputedLayout {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const topBound = inModal ? VIEWPORT_INSET : HEADER_SAFE_TOP;
  const bottomBound = vh - VIEWPORT_INSET;

  const roomBelow = Math.max(80, bottomBound - (anchorRect.bottom + offset));
  const roomAbove = Math.max(80, anchorRect.top - offset - topBound);

  const desiredH = Math.max(popRect.height, 120);
  let side: 'bottom' | 'top' = preferredSide;
  if (preferredSide === 'bottom' && roomBelow < desiredH && roomAbove > roomBelow) {
    side = 'top';
  } else if (preferredSide === 'top' && roomAbove < desiredH && roomBelow > roomAbove) {
    side = 'bottom';
  }

  const maxHeight = Math.max(120, Math.floor(side === 'bottom' ? roomBelow : roomAbove));
  const effectiveH = Math.min(popRect.height || maxHeight, maxHeight);

  const top =
    side === 'bottom'
      ? Math.min(anchorRect.bottom + offset, Math.max(topBound, bottomBound - effectiveH))
      : Math.max(topBound, anchorRect.top - offset - effectiveH);

  const effectiveW = Math.min(popRect.width || 240, Math.max(160, vw - VIEWPORT_INSET * 2));
  const rawLeft = align === 'end' ? anchorRect.right - effectiveW : anchorRect.left;
  const left = Math.max(
    VIEWPORT_INSET,
    Math.min(rawLeft, vw - effectiveW - VIEWPORT_INSET),
  );

  const originY = side === 'bottom' ? 'top' : 'bottom';
  const originX = align === 'end' ? 'right' : 'left';
  return { left, top, maxHeight, side, origin: `${originY} ${originX}` };
}

/** Viewport-clamped, auto-flipping portal popover anchored to a trigger element. */
export function AnchoredPopover({
  open,
  anchorRef,
  onClose,
  preferredSide = 'bottom',
  align = 'start',
  offset = DEFAULT_OFFSET,
  role = 'menu',
  ariaLabel,
  className,
  children,
}: AnchoredPopoverProps) {
  const popRef = useRef<HTMLDivElement>(null);
  const modalHost = useActiveModalHost();
  const [layout, setLayout] = useState<ComputedLayout | null>(null);

  useLayoutEffect(() => {
    if (!open) {
      setLayout(null);
      return undefined;
    }
    const update = () => {
      const anchor = anchorRef.current;
      if (!anchor || !anchor.isConnected) {
        onClose();
        return;
      }
      const rect = anchor.getBoundingClientRect();
      // If trigger has real geometry and scrolled above/under the sticky header, hide with it.
      if (!modalHost && rect.height > 0 && rect.bottom < 44 && rect.top < 0) {
        onClose();
        return;
      }
      const pop = popRef.current;
      const popSize = pop
        ? { width: pop.offsetWidth, height: pop.offsetHeight }
        : { width: 260, height: 220 };
      setLayout(
        computePopoverLayout(
          rect,
          popSize,
          preferredSide,
          align,
          offset,
          Boolean(modalHost),
        ),
      );
    };

    update();
    const raf = window.requestAnimationFrame(update);
    const pop = popRef.current;
    let ro: ResizeObserver | null = null;
    if (pop && typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(update);
      ro.observe(pop);
    }
    window.addEventListener('resize', update);
    return () => {
      window.cancelAnimationFrame(raf);
      ro?.disconnect();
      window.removeEventListener('resize', update);
    };
  }, [align, anchorRef, modalHost, offset, onClose, open, preferredSide]);

  useEffect(() => {
    if (!open) return undefined;
    const onMouseDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (popRef.current?.contains(target) || anchorRef.current?.contains(target)) return;
      onClose();
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        onClose();
        anchorRef.current?.focus();
      }
    };
    const onScroll = (e: Event) => {
      if (e.target instanceof Node && popRef.current?.contains(e.target)) return;
      onClose();
    };
    document.addEventListener('mousedown', onMouseDown);
    window.addEventListener('keydown', onKeyDown, true);
    window.addEventListener('scroll', onScroll, true);
    return () => {
      document.removeEventListener('mousedown', onMouseDown);
      window.removeEventListener('keydown', onKeyDown, true);
      window.removeEventListener('scroll', onScroll, true);
    };
  }, [anchorRef, onClose, open]);

  if (!open || typeof document === 'undefined') return null;

  const style: CSSProperties = layout
    ? ({
        position: 'fixed',
        left: layout.left,
        top: layout.top,
        maxHeight: layout.maxHeight,
        maxWidth: 'calc(100vw - 32px)',
        '--tobi-origin': layout.origin,
        '--tobi-enter-y': layout.side === 'bottom' ? '-4px' : '4px',
      } as CSSProperties)
    : {
        position: 'fixed',
        left: -9999,
        top: -9999,
        visibility: 'hidden',
      };

  return createPortal(
    <div
      ref={popRef}
      role={role}
      aria-label={ariaLabel}
      style={style}
      className={cx(
        'tobi-popover-in z-[70] flex flex-col overflow-y-auto rounded-xl border border-hairline bg-surface-container-lowest shadow-popover app-no-drag',
        className,
      )}
    >
      {children}
    </div>,
    modalHost ?? document.body,
  );
}
