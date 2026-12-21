/**
 * CollapsedRailBar — compact header navigation controls shown when `LeftRail`
 * is collapsed.
 */
import { memo } from 'react';
import { useI18n } from '../../i18n';
import { IconButton, cx, isMacDesktop } from '../ui';

export interface RailControlsProps {
  onToggleCollapse?: () => void;
  canGoBack?: boolean;
  canGoForward?: boolean;
  onBack?: () => void;
  onForward?: () => void;
  onSearch?: () => void;
  onNewConversation?: () => void;
}

/** Render compact sidebar expand, history, search, and new-conversation buttons for collapsed mode. */
export const CollapsedRailBar = memo(function CollapsedRailBar({
  onToggleCollapse,
  canGoBack,
  canGoForward,
  onBack,
  onForward,
  onSearch,
  onNewConversation,
}: RailControlsProps) {
  const { t } = useI18n();
  return (
    <div
      className={cx(
        'app-no-drag flex items-center gap-0 pr-gutter-xs border-r border-hairline/70 mr-gutter-2xs',
        isMacDesktop() && 'pl-[68px]',
      )}
    >
      <IconButton icon="dock_to_right" label={t('nav.showSidebar')} tooltipSide="bottom" onClick={onToggleCollapse} />
      <IconButton icon="arrow_back" label={t('nav.back')} tooltipSide="bottom" onClick={onBack} disabled={!canGoBack} />
      <IconButton icon="arrow_forward" label={t('nav.forward')} tooltipSide="bottom" onClick={onForward} disabled={!canGoForward} />
      <IconButton icon="search" label={t('nav.commandsSearch')} tooltipSide="bottom" onClick={onSearch} />
      {onNewConversation && (
        <IconButton icon="chat_add_on" label={t('nav.newConversation')} tooltipSide="bottom" onClick={onNewConversation} />
      )}
    </div>
  );
});
