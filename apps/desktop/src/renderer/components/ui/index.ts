/**
 * ui/index — public barrel exporting all shared UI primitives, controls,
 * overlays, feedback system, motion utilities, and icon helpers.
 */
export * from './primitives';
export * from './brandIcons';
export * from './controls';
export * from './overlays';
export {
  AutomationsWireframe,
  PluginsWireframe,
  SearchNoResultsWireframe,
  friendlyErrorMessage,
} from './EmptyIllustrations';
export { AnchoredPopover, type AnchoredPopoverProps } from './AnchoredPopover';
export * from './usePanelResize';
export * from './useSafeSubmenu';
export * from './hoverIntent';
export * from './motion';
export * from './messageFlight';
export { MessageFlightLayer } from './MessageFlightLayer';
export * from './useDelayedFlag';
export * from './useOptimisticAction';
export * from './FeedbackProvider';
export { NotificationBell } from './NotificationCenter';
export * from './scroll';
