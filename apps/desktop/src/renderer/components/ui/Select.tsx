/**
 * Select — accessible portal value picker with check mark, keyboard navigation,
 * viewport-aware positioning, and automatic search when options exceed 8 items.
 */
import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
} from 'react';
import { createPortal } from 'react-dom';
import { useI18n } from '../../i18n';
import { useActiveModalHost } from './motion';
import { Icon, cx } from './primitives';
import { ScrollArea } from './scroll';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

/** Single selectable option rendered inside `Select`. */
export interface SelectOption<T extends string> {
  value: T;
  label: string;
  description?: string;
  keywords?: string;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function computeSelectMenuStyle(
  rect: DOMRect,
  align: 'left' | 'right',
  inModal: boolean,
): CSSProperties {
  const inset = 16;
  const topBound = inModal ? inset : 56;
  const offset = 8;
  const minW = Math.min(Math.max(rect.width, 200), Math.max(200, window.innerWidth - inset * 2));
  const maxW = Math.min(360, window.innerWidth - inset * 2);
  const spaceBelow = Math.max(120, window.innerHeight - rect.bottom - offset - inset);
  const spaceAbove = Math.max(120, rect.top - offset - topBound);
  const openDown = spaceBelow >= 220 || spaceBelow >= spaceAbove;
  const rawLeft = align === 'left' ? rect.left : rect.right - minW;
  const left = Math.max(inset, Math.min(rawLeft, window.innerWidth - minW - inset));
  const maxHeight = Math.min(320, Math.floor(openDown ? spaceBelow : spaceAbove));

  const verticalStyle = openDown
    ? {
        top: rect.bottom + offset,
        maxHeight,
        '--tobi-origin': align === 'left' ? 'top left' : 'top right',
        '--tobi-enter-y': '-6px',
      }
    : {
        bottom: window.innerHeight - rect.top + offset,
        maxHeight,
        '--tobi-origin': align === 'left' ? 'bottom left' : 'bottom right',
        '--tobi-enter-y': '6px',
      };

  return {
    position: 'fixed',
    left,
    minWidth: minW,
    maxWidth: maxW,
    ...verticalStyle,
  } as CSSProperties;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

/** Accessible dropdown picker supporting keyboard navigation and optional search. */
export function Select<T extends string>({
  id,
  options,
  value,
  onChange,
  label,
  placeholder,
  searchable = 'auto',
  searchPlaceholder,
  emptyText,
  noMatchText,
  disabled,
  align = 'right',
  className,
  buttonClassName,
}: {
  id?: string;
  options: SelectOption<T>[];
  value: T;
  onChange: (next: T) => void;
  label: string;
  placeholder?: string;
  searchable?: boolean | 'auto';
  searchPlaceholder?: string;
  emptyText?: string;
  noMatchText?: (query: string) => string;
  disabled?: boolean;
  align?: 'left' | 'right';
  className?: string;
  buttonClassName?: string;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [activeIdx, setActiveIdx] = useState(0);
  const rootRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const modalHost = useActiveModalHost();
  const [menuStyle, setMenuStyle] = useState<CSSProperties | null>(null);

  const showSearch = searchable === true || (searchable === 'auto' && options.length > 8);
  const currentOpt = options.find((o) => o.value === value);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return options;
    return options.filter(
      (o) =>
        o.label.toLowerCase().includes(q) ||
        o.value.toLowerCase().includes(q) ||
        (o.description && o.description.toLowerCase().includes(q)) ||
        (o.keywords && o.keywords.toLowerCase().includes(q)),
    );
  }, [options, query]);

  useEffect(() => {
    if (!open) return;
    const selectedIdx = filtered.findIndex((o) => o.value === value);
    setActiveIdx(selectedIdx >= 0 ? selectedIdx : 0);
  }, [filtered, open, value]);

  useLayoutEffect(() => {
    if (!open) {
      setMenuStyle(null);
      return;
    }
    const trigger = triggerRef.current;
    if (!trigger) return;
    setMenuStyle(computeSelectMenuStyle(trigger.getBoundingClientRect(), align, Boolean(modalHost)));
  }, [align, modalHost, open]);

  useEffect(() => {
    if (!open) return undefined;
    const closeMenu = () => {
      setOpen(false);
      setQuery('');
    };
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (rootRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      closeMenu();
    };
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation();
      closeMenu();
      triggerRef.current?.focus();
    };
    const onResize = () => {
      const trigger = triggerRef.current;
      if (!trigger || !trigger.isConnected) {
        closeMenu();
        return;
      }
      setMenuStyle(
        computeSelectMenuStyle(trigger.getBoundingClientRect(), align, Boolean(modalHost)),
      );
    };
    const onScroll = (e: Event) => {
      if (e.target instanceof Node && menuRef.current?.contains(e.target)) {
        return;
      }
      closeMenu();
    };
    document.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey, true);
    window.addEventListener('resize', onResize);
    window.addEventListener('scroll', onScroll, true);
    return () => {
      document.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey, true);
      window.removeEventListener('resize', onResize);
      window.removeEventListener('scroll', onScroll, true);
    };
  }, [align, modalHost, open]);

  useEffect(() => {
    if (!open || !showSearch) return undefined;
    const animId = window.requestAnimationFrame(() => searchInputRef.current?.focus());
    return () => window.cancelAnimationFrame(animId);
  }, [open, showSearch]);

  const commit = (next: T) => {
    onChange(next);
    setOpen(false);
    setQuery('');
    triggerRef.current?.focus();
  };

  const handleListKey = (e: KeyboardEvent<HTMLElement>) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      setOpen(false);
      setQuery('');
      triggerRef.current?.focus();
      return;
    }
    if (filtered.length === 0) return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActiveIdx((i) => (i + 1) % filtered.length);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActiveIdx((i) => (i - 1 + filtered.length) % filtered.length);
    } else if (e.key === 'Home') {
      e.preventDefault();
      setActiveIdx(0);
    } else if (e.key === 'End') {
      e.preventDefault();
      setActiveIdx(filtered.length - 1);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const target = filtered[activeIdx];
      if (target) commit(target.value);
    }
  };

  const noMatch = noMatchText?.(query) ?? t('common.noOptionsMatch', { query });
  const portalTarget = modalHost ?? (typeof document !== 'undefined' ? document.body : null);

  return (
    <div ref={rootRef} className={cx('relative', className)}>
      <button
        id={id}
        ref={triggerRef}
        type="button"
        aria-label={label}
        aria-expanded={open}
        aria-haspopup="listbox"
        disabled={disabled || options.length === 0}
        onClick={() => {
          setOpen((v) => {
            if (v) setQuery('');
            return !v;
          });
        }}
        onKeyDown={(e) => {
          if (!open && (e.key === 'ArrowDown' || e.key === 'Enter' || e.key === ' ')) {
            e.preventDefault();
            setOpen(true);
          } else if (open) {
            handleListKey(e);
          }
        }}
        className={cx(
          'inline-flex max-w-[280px] items-center justify-between gap-gutter-xs rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-2xs font-label text-label-md text-on-surface',
          'transition-colors duration-state-change ease-state-change hover:bg-surface-container disabled:opacity-60',
          'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary',
          buttonClassName,
        )}
      >
        <span className="min-w-0 truncate">
          {currentOpt?.label || (value ? value : placeholder || emptyText || '')}
        </span>
        <Icon name="keyboard_arrow_down" size={14} className="shrink-0 text-on-surface-variant" />
      </button>

      {open &&
        options.length > 0 &&
        portalTarget &&
        menuStyle &&
        createPortal(
          <div
            ref={menuRef}
            role="listbox"
            aria-label={label}
            onMouseDown={(e) => e.stopPropagation()}
            onKeyDown={handleListKey}
            style={menuStyle}
            className="tobi-popover-in z-[70] flex flex-col gap-1 rounded-lg border border-hairline bg-surface-container-lowest p-gutter-2xs shadow-popover"
          >
            {showSearch && (
              <input
                ref={searchInputRef}
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={searchPlaceholder || t('common.searchOptions')}
                aria-label={searchPlaceholder || t('common.searchOptions')}
                className="w-full rounded border border-hairline bg-surface-container-low px-gutter-xs py-1 font-body text-body-sm text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none"
              />
            )}
            <ScrollArea axis="y" variant="menu" noEndClearance viewportClassName="max-h-60">
              {filtered.length === 0 ? (
                <div className="px-gutter-xs py-gutter-sm text-center font-body text-body-sm text-on-surface-variant">
                  {noMatch}
                </div>
              ) : (
                filtered.map((o, idx) => {
                  const selected = o.value === value;
                  const active = idx === activeIdx;
                  return (
                    <button
                      key={o.value}
                      type="button"
                      role="option"
                      aria-selected={selected}
                      onMouseEnter={() => setActiveIdx(idx)}
                      onClick={(e) => {
                        e.stopPropagation();
                        commit(o.value);
                      }}
                      className={cx(
                        'flex w-full items-center justify-between gap-gutter-xs rounded-md px-gutter-xs py-gutter-xs text-left transition-colors duration-state-change ease-state-change',
                        active ? 'bg-surface-container' : 'hover:bg-surface-container',
                      )}
                    >
                      <span className="flex min-w-0 flex-col">
                        <span className="truncate font-label text-label-md text-on-surface">
                          {o.label}
                        </span>
                        {o.description && (
                          <span className="truncate font-body text-body-sm text-on-surface-variant">
                            {o.description}
                          </span>
                        )}
                      </span>
                      {selected && (
                        <Icon name="check" size={15} className="shrink-0 text-on-surface" />
                      )}
                    </button>
                  );
                })
              )}
            </ScrollArea>
          </div>,
          portalTarget,
        )}
    </div>
  );
}
