/**
 * useAnchoredPopover — shared viewport-aware popover positioning and outside
 * click / Escape dismissal hook for Composer popovers.
 */
import { useEffect, useLayoutEffect, useState, type RefObject } from 'react';
import type { PopoverPos } from './ComposerAddCtxPopover';

export interface AnchoredPopoverOptions {
  open: boolean;
  triggerRef: RefObject<HTMLElement | null>;
  popoverRef: RefObject<HTMLElement | null>;
  computeWidth: () => number;
  maxCapHeight: number;
  minAboveToFlip: number;
  minHeight?: number;
  onDismiss: () => void;
  extraDeps?: unknown[];
}

/** Measure and track fixed coordinates + outside/Escape dismissal for an anchored popover. */
export function useAnchoredPopover({
  open,
  triggerRef,
  popoverRef,
  computeWidth,
  maxCapHeight,
  minAboveToFlip,
  minHeight = 160,
  onDismiss,
  extraDeps = [],
}: AnchoredPopoverOptions): PopoverPos | null {
  const [style, setStyle] = useState<PopoverPos | null>(null);

  useLayoutEffect(() => {
    if (!open) {
      setStyle(null);
      return;
    }
    const updatePosition = () => {
      const trigger = triggerRef.current;
      if (!trigger) return;
      const rect = trigger.getBoundingClientRect();
      const width = computeWidth();
      const left = Math.min(Math.max(12, rect.left), Math.max(12, window.innerWidth - width - 12));
      const topSafe = 56;
      const bottomSafe = window.innerHeight - 12;
      const availAbove = Math.max(minHeight, rect.top - 8 - topSafe);
      const availBelow = Math.max(minHeight, bottomSafe - (rect.bottom + 8));
      const place = availAbove >= minAboveToFlip || availAbove >= availBelow ? 'top' : 'bottom';
      const maxHeight = Math.min(maxCapHeight, place === 'top' ? availAbove : availBelow);
      setStyle({
        left,
        width,
        maxHeight,
        ...(place === 'top'
          ? { bottom: Math.max(12, window.innerHeight - rect.top + 8) }
          : { top: rect.bottom + 8 }),
      });
    };
    updatePosition();
    const onScroll = (e: Event) => {
      const target = e.target;
      if (target instanceof Node && popoverRef.current?.contains(target)) {
        return;
      }
      updatePosition();
    };
    window.addEventListener('resize', updatePosition);
    window.addEventListener('scroll', onScroll, true);
    return () => {
      window.removeEventListener('resize', updatePosition);
      window.removeEventListener('scroll', onScroll, true);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, maxCapHeight, minAboveToFlip, minHeight, ...extraDeps]);

  useEffect(() => {
    if (!open) return;
    const onPointer = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (!target) return;
      if (triggerRef.current?.contains(target) || popoverRef.current?.contains(target)) {
        return;
      }
      onDismiss();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onDismiss();
    };
    document.addEventListener('mousedown', onPointer);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onPointer);
      document.removeEventListener('keydown', onKey);
    };
  }, [onDismiss, open, popoverRef, triggerRef]);

  return style;
}
