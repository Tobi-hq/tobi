/**
 * Shared types for Tobi Desktop's overlay scrollbar, search marks,
 * track landmarks, and grouped-list position bubble.
 */
import type { ClipboardEvent, CSSProperties, ReactNode, Ref, UIEvent } from 'react';

export type ScrollbarMode = 'classic' | 'overlay';

export type ScrollAxis = 'y' | 'x' | 'both';

export type ScrollAreaVariant = 'default' | 'menu' | 'compact';

export interface ScrollSearchMatch {
  id: string;
  /** Vertical position along the scroll content in [0, 1]. */
  ratio: number;
  /** ~30 characters preceding the match, trimmed on word boundaries. */
  before: string;
  /** Exact matched substring. */
  match: string;
  /** ~44 characters following the match, trimmed on word boundaries. */
  after: string;
  /** Optional structural context tag (e.g. "Table header", "Code block"). */
  tag?: string;
  /** Programmatic callback to scroll this match to ~35% of the viewport. */
  scrollTo: () => void;
}

export interface ScrollLandmark {
  id: string;
  /** Vertical position along the scroll content in [0, 1]. */
  ratio: number;
  /** Primary title (e.g. user question or heading text). */
  title: string;
  /** Optional secondary preview (e.g. answer excerpt or first line under heading). */
  snippet?: string;
  /** Optional structural summary tag (e.g. "Table with 17 rows"). */
  tag?: string;
  /** Programmatic callback to scroll this landmark to 24px from the top. */
  scrollTo: () => void;
}

export interface ScrollAreaProps {
  axis?: ScrollAxis;
  variant?: ScrollAreaVariant;
  /** Pins a wide block's horizontal scrollbar to the bottom of its vertical scroll ancestor. */
  stickyHorizontal?: boolean;
  /** Suppresses automatic right clearance padding when content already pads the right edge. */
  noEndClearance?: boolean;
  /** Search match markers rendered along the vertical track (Section 5). */
  searchMatches?: ScrollSearchMatch[];
  activeMatchIndex?: number;
  onSelectMatch?: (index: number) => void;
  /** Landmark ticks rendered beside the vertical track (Section 6). */
  landmarks?: ScrollLandmark[];
  activeLandmarkId?: string | null;
  onSelectLandmark?: (id: string) => void;
  /** Returns the current section/group label while dragging the vertical thumb (Section 7). */
  getGroupLabelAtRatio?: (ratio: number, viewport: HTMLElement) => string | null;
  /** Ref forwarded to the actual native scrolling element (`overflow-*-auto`). */
  viewportRef?: Ref<HTMLDivElement>;
  className?: string;
  style?: CSSProperties;
  viewportClassName?: string;
  viewportStyle?: CSSProperties;
  viewportRole?: string;
  viewportAriaLabel?: string;
  viewportTestId?: string;
  viewportTabIndex?: number;
  onScroll?: (event: UIEvent<HTMLDivElement>) => void;
  onCopy?: (event: ClipboardEvent<HTMLDivElement>) => void;
  onKeyDown?: (event: React.KeyboardEvent<HTMLDivElement>) => void;
  children: ReactNode;
}
