/**
 * Overlay annotations rendered beside the vertical scrollbar track:
 * - Section 5: Search match marks + hover snippet preview card
 * - Section 6: Dock-magnified landmark ticks + hover landmark preview card
 * - Section 7: Dark group position pill while dragging grouped lists
 * - Section 8: Portal-mounted 330px hover card with viewport clamping & a11y
 */
import { memo, useMemo } from 'react';
import { createPortal } from 'react-dom';
import type { ScrollLandmark, ScrollSearchMatch } from './types';

export type HoverTarget =
  | {
      kind: 'match';
      match: ScrollSearchMatch;
      clientY: number;
    }
  | {
      kind: 'landmark';
      landmark: ScrollLandmark;
      clientY: number;
    };

export interface ScrollOverlaysProps {
  hasYOverflow: boolean;
  trackRightEdgeX: number;
  hoverCardViewportRect: DOMRect | null;
  searchMatches?: ScrollSearchMatch[];
  activeMatchIndex?: number;
  hoveredMatchId: string | null;
  onHoverMatch: (match: ScrollSearchMatch | null, clientY: number) => void;
  onSelectMatch?: (index: number, match: ScrollSearchMatch) => void;
  landmarks?: ScrollLandmark[];
  activeLandmarkId?: string | null;
  pointerLocalY: number | null;
  trackHeight: number;
  hoveredLandmarkId: string | null;
  onHoverLandmark: (landmark: ScrollLandmark | null, clientY: number) => void;
  onSelectLandmark?: (landmark: ScrollLandmark) => void;
  hoverTarget: HoverTarget | null;
  groupBubble: { label: string; clientY: number; rightX: number; fading: boolean } | null;
}

function clampCardY(targetY: number): number {
  if (typeof window === 'undefined') return targetY;
  const pad = 76;
  return Math.max(pad, Math.min(window.innerHeight - pad, targetY));
}

export const ScrollOverlays = memo(function ScrollOverlays({
  hasYOverflow,
  searchMatches,
  activeMatchIndex,
  hoveredMatchId,
  onHoverMatch,
  onSelectMatch,
  landmarks,
  activeLandmarkId,
  pointerLocalY,
  trackHeight,
  hoveredLandmarkId,
  onHoverLandmark,
  onSelectLandmark,
  hoverTarget,
  groupBubble,
  hoverCardViewportRect,
}: ScrollOverlaysProps) {
  const landmarkWidths = useMemo(() => {
    if (!landmarks || landmarks.length === 0) return [];
    const usableH = Math.max(1, trackHeight - 6);
    return landmarks.map((lm) => {
      if (pointerLocalY === null) return 8;
      const tickY = 3 + lm.ratio * usableH;
      const k = Math.max(0, 1 - Math.abs(pointerLocalY - tickY) / 100);
      return 6 + 20 * Math.pow(k, 1.6);
    });
  }, [landmarks, pointerLocalY, trackHeight]);

  const cardPortal = useMemo(() => {
    if (!hoverTarget || !hoverCardViewportRect) return null;
    const rightPx = Math.max(44, window.innerWidth - hoverCardViewportRect.right + 44);
    const topPx = clampCardY(hoverTarget.clientY);

    return createPortal(
      <div
        aria-hidden="true"
        className="tobi-scrollbar-hover-card"
        style={{ right: `${rightPx}px`, top: `${topPx}px` }}
      >
        {hoverTarget.kind === 'match' ? (
          <div className="flex flex-col gap-rel-related">
            {hoverTarget.match.tag && (
              <span className="inline-flex w-fit items-center rounded-sm bg-surface-container px-inset-xs py-0 font-label text-label-sm text-on-surface-variant">
                {hoverTarget.match.tag}
              </span>
            )}
            <p className="font-body text-body-sm leading-snug text-on-surface break-words">
              <span className="text-on-surface-variant">{hoverTarget.match.before}</span>
              <mark className="rounded-sm bg-tertiary-container px-inset-micro font-medium text-on-tertiary-container">
                {hoverTarget.match.match}
              </mark>
              <span className="text-on-surface-variant">{hoverTarget.match.after}</span>
            </p>
          </div>
        ) : (
          <div className="flex flex-col gap-rel-tight">
            <div className="font-title text-title-sm text-on-surface line-clamp-2">
              {hoverTarget.landmark.title}
            </div>
            {hoverTarget.landmark.snippet && (
              <p className="font-body text-body-sm text-on-surface-variant line-clamp-2">
                {hoverTarget.landmark.snippet}
              </p>
            )}
            {hoverTarget.landmark.tag && (
              <span className="mt-rel-tight inline-flex w-fit items-center rounded-sm bg-surface-container px-inset-xs py-0 font-label text-label-sm text-on-surface-variant">
                {hoverTarget.landmark.tag}
              </span>
            )}
          </div>
        )}
      </div>,
      document.body,
    );
  }, [hoverTarget, hoverCardViewportRect]);

  const bubblePortal = useMemo(() => {
    if (!groupBubble || !groupBubble.label) return null;
    const rightPx = Math.max(24, window.innerWidth - groupBubble.rightX + 20);
    const topPx = Math.max(32, Math.min(window.innerHeight - 32, groupBubble.clientY));
    return createPortal(
      <div
        aria-hidden="true"
        className="tobi-scrollbar-group-bubble"
        style={{
          right: `${rightPx}px`,
          top: `${topPx}px`,
          opacity: groupBubble.fading ? 0 : 1,
        }}
      >
        {groupBubble.label}
      </div>,
      document.body,
    );
  }, [groupBubble]);

  if (!hasYOverflow && !bubblePortal) return null;

  return (
    <>
      {hasYOverflow &&
        searchMatches &&
        searchMatches.map((m, idx) => (
          <div
            key={m.id}
            aria-hidden="true"
            className="tobi-scrollbar-mark"
            data-active={idx === activeMatchIndex ? 'true' : 'false'}
            data-hovered={hoveredMatchId === m.id ? 'true' : 'false'}
            style={{ top: `${(m.ratio * 100).toFixed(3)}%` }}
            onMouseEnter={(e) => onHoverMatch(m, e.clientY)}
            onMouseMove={(e) => onHoverMatch(m, e.clientY)}
            onMouseLeave={() => onHoverMatch(null, 0)}
            onClick={(e) => {
              e.stopPropagation();
              m.scrollTo();
              onSelectMatch?.(idx, m);
            }}
          />
        ))}

      {hasYOverflow &&
        landmarks &&
        landmarks.map((lm, idx) => (
          <div
            key={lm.id}
            aria-hidden="true"
            className="tobi-scrollbar-tick"
            data-active={lm.id === activeLandmarkId ? 'true' : 'false'}
            data-hovered={hoveredLandmarkId === lm.id ? 'true' : 'false'}
            style={
              {
                top: `${(lm.ratio * 100).toFixed(3)}%`,
                width: `${(landmarkWidths[idx] ?? 8).toFixed(1)}px`,
                '--tick-idx': idx,
              } as React.CSSProperties
            }
            onMouseEnter={(e) => onHoverLandmark(lm, e.clientY)}
            onMouseMove={(e) => onHoverLandmark(lm, e.clientY)}
            onMouseLeave={() => onHoverLandmark(null, 0)}
            onClick={(e) => {
              e.stopPropagation();
              lm.scrollTo();
              onSelectLandmark?.(lm);
            }}
          />
        ))}

      {cardPortal}
      {bubblePortal}
    </>
  );
});
