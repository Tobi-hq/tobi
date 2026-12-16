/**
 * Lightweight WeakMap registry sharing measured/estimated virtual block offsets
 * between `StreamView` and `ConversationTimeline` without prop drilling.
 */

export interface VirtualScrollSnapshot {
  offsets: number[];
  blockIds: string[];
}

const virtualScrollSnapshots = new WeakMap<HTMLElement, VirtualScrollSnapshot>();

/** Publishes measured/estimated virtual block offsets keyed by the scroll container. */
export function setVirtualScrollSnapshot(
  scroller: HTMLElement,
  snapshot: VirtualScrollSnapshot,
): void {
  virtualScrollSnapshots.set(scroller, snapshot);
}

/** Reads the latest virtual block offsets for a scroll container, if virtualized. */
export function getVirtualScrollSnapshot(scroller: HTMLElement): VirtualScrollSnapshot | undefined {
  return virtualScrollSnapshots.get(scroller);
}
