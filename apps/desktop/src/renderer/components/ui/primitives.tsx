/**
 * primitives — public barrel re-exporting low-level UI utilities, icons,
 * buttons, and the shared tooltip layer.
 */
export {
  ActionSpinIcon,
  Button,
  Icon,
  IconButton,
  IconTipButton,
  type ButtonProps,
  type IconButtonProps,
} from './Button';
export {
  MiddleTruncate,
  OverflowTooltip,
  formatCompactNumber,
  splitSmartPath,
} from './OverflowTooltip';
export { PropertyGrid, type PropertyGridItem } from './PropertyGrid';
export { Tooltip, TooltipLayer } from './Tooltip';
export { cx, useDismiss } from './utils';
