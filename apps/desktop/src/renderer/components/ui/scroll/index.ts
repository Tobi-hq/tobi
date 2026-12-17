/**
 * Public barrel for Tobi Desktop's shared ScrollArea, ScrollableTextarea,
 * system scrollbar mode probe, smooth-scroll helpers, search marks, and
 * landmark builders.
 */
export { ScrollArea } from './ScrollArea';
export { ScrollableTextarea, type ScrollableTextareaProps } from './ScrollableTextarea';
export { useExternalOverlayScrollbar } from './VerticalScrollbarOverlay';
export { InPageFindBar, type InPageFindBarProps } from './InPageFindBar';
export {
  useDomInPageSearch,
  useStreamInPageSearch,
  extractSnippetAround,
  type SearchContextTagLabels,
} from './useInPageSearch';
export {
  buildChatLandmarks,
  buildHeadingLandmarks,
  resolveActiveLandmarkId,
  resolveDomGroupLabelAtRatio,
  type LandmarkTagFormatters,
} from './landmarkBuilders';
export {
  animateScrollTo,
  getScrollbarMode,
  subscribeScrollbarMode,
} from './scrollEngine';
export type {
  ScrollbarMode,
  ScrollAxis,
  ScrollAreaVariant,
  ScrollAreaProps,
  ScrollSearchMatch,
  ScrollLandmark,
} from './types';
