/**
 * ComposerSlashPopover — slash-command & skill autocomplete dropdown rendered
 * above the Composer input, visually grouped into Commands vs Skills.
 */
import { memo, type CSSProperties, type MutableRefObject } from 'react';
import type { CommandDescriptor } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { CLIENT_LOCAL_COMMANDS, COMMAND_ARG_HINT } from '../CommandPalette';
import { Icon, ScrollArea, cx } from '../ui';

interface IndexedCommand {
  cmd: CommandDescriptor;
  idx: number;
}

/** Render the filtered slash-command and skill autocomplete menu. */
export const ComposerSlashPopover = memo(function ComposerSlashPopover({
  slashOpen,
  filteredCommands,
  clampedSlashIndex,
  hasActiveThread,
  slashItemRefs,
  onHoverIndex,
  onSelectCommand,
}: {
  slashOpen: boolean;
  filteredCommands: CommandDescriptor[];
  clampedSlashIndex: number;
  hasActiveThread: boolean;
  slashItemRefs: MutableRefObject<(HTMLButtonElement | null)[]>;
  onHoverIndex: (idx: number) => void;
  onSelectCommand: (cmd: CommandDescriptor) => void;
}) {
  const { t } = useI18n();
  if (!slashOpen) return null;

  const commandItems: IndexedCommand[] = [];
  const skillItems: IndexedCommand[] = [];
  filteredCommands.forEach((cmd, idx) => {
    if (cmd.category === 'skill') skillItems.push({ cmd, idx });
    else commandItems.push({ cmd, idx });
  });

  const renderItem = ({ cmd, idx }: IndexedCommand) => {
    const active = idx === clampedSlashIndex;
    const isSkill = cmd.category === 'skill';
    const isLocal = !isSkill && CLIENT_LOCAL_COMMANDS.some((l) => l.name === cmd.name);
    const argHint = isSkill ? undefined : COMMAND_ARG_HINT[cmd.name];
    const badgeText = isSkill
      ? t('composer.slashSkillBadge')
      : isLocal
        ? t('palette.local')
        : !hasActiveThread && cmd.scope === 'thread'
          ? t('composer.slashInThread')
          : cmd.category || t('palette.server');
    return (
      <li key={`${isSkill ? 'skill' : 'cmd'}:${cmd.name}`}>
        <button
          ref={(el) => {
            slashItemRefs.current[idx] = el;
          }}
          type="button"
          role="option"
          aria-selected={active}
          onMouseDown={(e) => e.preventDefault()}
          onMouseEnter={() => onHoverIndex(idx)}
          onClick={() => onSelectCommand(cmd)}
          className={cx(
            'flex w-full items-center gap-2 rounded-md px-2 py-1 text-left transition-colors duration-state-change ease-state-change',
            active ? 'bg-surface-container' : 'hover:bg-surface-container',
          )}
        >
          <Icon
            name={isSkill ? 'auto_stories' : 'terminal'}
            size={14}
            className={cx(
              'shrink-0',
              isSkill ? 'text-on-tertiary-container' : 'text-on-surface-variant',
            )}
          />
          <span className="shrink-0 font-code text-code-md font-medium text-on-surface">
            /{cmd.name}
          </span>
          {argHint && (
            <span className="shrink-0 font-code text-code-sm text-on-surface-variant">
              {argHint}
            </span>
          )}
          {cmd.aliases.length > 0 && (
            <span className="shrink-0 font-code text-code-sm text-on-surface-variant">
              ({cmd.aliases.map((a) => `/${a}`).join(', ')})
            </span>
          )}
          <span className="min-w-0 flex-1 truncate font-body text-body-sm text-on-surface-variant">
            {cmd.description}
          </span>
          <span
            className={cx(
              'ml-auto shrink-0 rounded-full px-2 py-0 font-label text-label-sm',
              isSkill
                ? 'bg-tertiary-container/60 text-on-tertiary-container'
                : isLocal
                  ? 'bg-diff-add-bg text-diff-add'
                  : !hasActiveThread && cmd.scope === 'thread'
                    ? 'bg-surface-container-low text-on-surface-variant'
                    : 'bg-surface-container text-on-surface-variant',
            )}
          >
            {badgeText}
          </span>
        </button>
      </li>
    );
  };

  return (
    <div
      role="dialog"
      aria-label={t('composer.slashHeader')}
      style={{ '--tobi-origin': 'bottom left', '--tobi-enter-y': '6px' } as CSSProperties}
      className="tobi-popover-in absolute bottom-full left-0 right-0 z-30 mb-2 overflow-hidden rounded-lg border border-hairline bg-surface-container-lowest shadow-popover"
    >
      <div className="flex items-center justify-between gap-2 border-b border-hairline bg-surface-container-low/60 px-3 py-1">
        <span className="font-label text-label-sm text-on-surface-variant">
          {t('composer.slashHeader')}
        </span>
        <span className="font-body text-label-sm text-on-surface-variant">
          {t('composer.slashHint')}
        </span>
      </div>
      <ScrollArea axis="y" variant="menu" viewportClassName="max-h-72 p-1">
        <ul role="listbox">
          {filteredCommands.length > 0 ? (
          <>
            {commandItems.length > 0 && (
              <li
                role="presentation"
                className="flex items-center justify-between px-2 py-1 font-label text-label-sm text-on-surface-variant"
              >
                <span>{t('composer.slashGroupCommands')}</span>
                <span className="tabular-nums">{commandItems.length}</span>
              </li>
            )}
            {commandItems.map(renderItem)}
            {skillItems.length > 0 && (
              <li
                role="presentation"
                className={cx(
                  'flex items-center justify-between px-2 py-1 font-label text-label-sm text-on-surface-variant',
                  commandItems.length > 0 && 'mt-1 border-t border-hairline pt-2',
                )}
              >
                <span>{t('composer.slashGroupSkills')}</span>
                <span className="tabular-nums">{skillItems.length}</span>
              </li>
            )}
            {skillItems.map(renderItem)}
          </>
        ) : (
          <li className="px-3 py-2 font-body text-body-sm text-on-surface-variant">
            {t('composer.slashNoMatch')}
          </li>
        )}
        </ul>
      </ScrollArea>
    </div>
  );
});
