/**
 * CommandPaletteRow — renders a single omnibox result item across all
 * `CommandPalette` scopes (`command`, `file`, `thread`, `project`, `setting`).
 */
import { useI18n } from '../../i18n';
import { folderName, relativeTime } from '../LeftRail';
import { Icon, cx } from '../ui';
import type { OmniboxEntry } from './slashCommands';

/** Single selectable row rendered inside `CommandPalette`. */
export function CommandPaletteRow({
  entry,
  active,
  activeThreadId,
  buttonRef,
  onHover,
  onActivate,
}: {
  entry: OmniboxEntry;
  active: boolean;
  activeThreadId: string | null;
  buttonRef: (el: HTMLButtonElement | null) => void;
  onHover: () => void;
  onActivate: () => void;
}) {
  const { t } = useI18n();
  const rowClass = cx(
    'flex w-full items-center gap-2 rounded-md px-3 py-2 text-left transition-colors',
    active ? 'bg-surface-container' : 'hover:bg-surface-container/60',
  );

  if (entry.kind === 'command') {
    const { cmd } = entry;
    return (
      <li>
        <button ref={buttonRef} type="button" onMouseEnter={onHover} onClick={onActivate} className={rowClass}>
          <Icon name={cmd.icon} size={16} className="shrink-0 text-on-surface-variant" />
          <span className="min-w-0 flex-1 truncate font-body text-body-md text-on-surface">{cmd.label}</span>
          {cmd.shortcut && (
            <span className="shrink-0 font-label text-label-sm text-on-surface-variant">
              {cmd.shortcut}
            </span>
          )}
        </button>
      </li>
    );
  }

  if (entry.kind === 'file') {
    const f = entry.entry;
    const slashIdx = Math.max(f.rel_path.lastIndexOf('/'), f.rel_path.lastIndexOf('\\'));
    const dirPart = slashIdx >= 0 ? f.rel_path.slice(0, slashIdx) : '';
    return (
      <li>
        <button ref={buttonRef} type="button" onMouseEnter={onHover} onClick={onActivate} className={rowClass}>
          <Icon name="description" size={16} className="shrink-0 text-on-surface-variant" />
          <span className="shrink-0 font-label text-label-md text-on-surface">{f.name}</span>
          {dirPart && (
            <span className="min-w-0 flex-1 truncate font-code text-code-sm text-on-surface-variant">
              {dirPart}
            </span>
          )}
        </button>
      </li>
    );
  }

  if (entry.kind === 'thread') {
    const th = entry.thread;
    const isCurrent = th.thread_id === activeThreadId;
    return (
      <li>
        <button ref={buttonRef} type="button" onMouseEnter={onHover} onClick={onActivate} className={rowClass}>
          <Icon
            name={entry.archived ? 'archive' : 'chat_bubble_outline'}
            size={16}
            className="shrink-0 text-on-surface-variant"
          />
          <span className="min-w-0 flex-1 truncate font-body text-body-md text-on-surface">
            {th.title || t('nav.untitledSession')}
          </span>
          <span className="flex shrink-0 items-center gap-2 font-label text-label-sm text-on-surface-variant">
            {isCurrent && (
              <span className="rounded-full bg-primary/12 px-2 py-0 text-primary">
                {t('palette.currentBadge')}
              </span>
            )}
            {entry.archived && (
              <span className="rounded-full bg-surface-container px-2 py-0 text-on-surface-variant">
                {t('palette.archivedBadge')}
              </span>
            )}
            <span className="rounded-sm bg-surface-container-low px-2 py-0 font-code text-code-sm">
              {folderName(th.workspace_root)}
            </span>
            <span className="tabular-nums">{relativeTime(th.updated_at)}</span>
          </span>
        </button>
      </li>
    );
  }

  if (entry.kind === 'project') {
    const p = entry.project;
    return (
      <li>
        <button ref={buttonRef} type="button" onMouseEnter={onHover} onClick={onActivate} className={rowClass}>
          <Icon name="folder" size={16} className="shrink-0 text-on-surface-variant" />
          <span className="shrink-0 font-label text-label-md text-on-surface">{p.name}</span>
          <span className="min-w-0 flex-1 truncate font-code text-code-sm text-on-surface-variant">
            {p.root}
          </span>
        </button>
      </li>
    );
  }

  return (
    <li>
      <button ref={buttonRef} type="button" onMouseEnter={onHover} onClick={onActivate} className={rowClass}>
        <Icon name={entry.icon} size={16} className="shrink-0 text-on-surface-variant" />
        <span className="shrink-0 font-body text-body-md text-on-surface">{entry.title}</span>
        <span className="min-w-0 flex-1 truncate font-label text-label-sm text-on-surface-variant">
          {entry.subtitle}
        </span>
      </button>
    </li>
  );
}
